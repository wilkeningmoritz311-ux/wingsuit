"""Integrationstests fuer AppServer HTTP-API + SSE-Stream auf Ephemeral-Port."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from freefall_desktop.config import Settings  # noqa: E402
from freefall_desktop.runner import FreefallRunner, OverlayClient  # noqa: E402
from freefall_desktop.server import AppServer  # noqa: E402


class ServerApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._cfg_path = Path(self._tmp.name) / "config.toml"
        self.settings = Settings(
            freefall_dir=Path(self._tmp.name),
            data_dir=Path(self._tmp.name) / "data",
            config_path=self._cfg_path,
            warm_worker=False,
        )
        self.overlay = OverlayClient()
        self.runner = FreefallRunner(self.settings, self.overlay)
        self.server = AppServer(("127.0.0.1", 0), self.runner, self.settings)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.overlay.close()
        self._tmp.cleanup()

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(self.base + path, timeout=3.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post(self, path: str, body: dict) -> dict:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self.base + path,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_health_state_settings_and_clear_drawings(self):
        self.assertEqual(self._get("/api/health"), {"ok": True})
        st = self._get("/api/state")
        self.assertEqual(st["status"], "idle")
        self.assertIn("worker_status", st)
        self.assertIn("provider_presets", st["config"])
        self.assertTrue(st["config"]["bypass_permissions"])

        res = self._post(
            "/api/settings",
            {
                "max_turns": 10,
                "fast_decider": False,
                "disable_thinking": True,
                "bypass_permissions": False,
                "language": "en",
                "provider_override": "ollama:lfm3-omni:2b",
                "uia_enabled": False,
                "app_window": False,
                "tray_enabled": False,
                "snip_hotkey": "ctrl+alt+u",
            },
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["config"]["max_turns"], 10)
        self.assertFalse(res["config"]["fast_decider"])
        self.assertFalse(res["config"]["bypass_permissions"])
        self.assertFalse(res["config"]["uia_enabled"])
        self.assertFalse(res["config"]["app_window"])
        self.assertFalse(res["config"]["tray_enabled"])
        self.assertEqual(res["config"]["snip_hotkey"], "ctrl+alt+u")
        self.assertEqual(res["config"]["provider_override"], "ollama:lfm3-omni:2b")
        self.assertEqual(res["config"]["coordinate_space"], "pixels")

        self.assertEqual(self._post("/api/clear-drawings", {}), {"ok": True})
        self.assertEqual(self._post("/api/tts-stop", {}), {"ok": True, "stopped": False})
        snip_res = self._post("/api/snip", {})
        self.assertTrue(snip_res["ok"])
        self.assertFalse(snip_res["started"])

    def test_task_region_validation(self):
        # Fake freefall_exe anlegen, damit nur Region-Validierung greift
        exe_dir = Path(self._tmp.name) / ".venv" / "Scripts"
        exe_dir.mkdir(parents=True, exist_ok=True)
        (exe_dir / "freefall.exe").write_text("", encoding="utf-8")

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post("/api/task", {"text": "Erkläre", "mode": "guide", "region": [0, 0, 5, 5]})
        self.assertEqual(ctx.exception.code, 400)
        ctx.exception.close()

        # Gueltige Region startet Task (mit Mock-Worker)
        sent: list[dict] = []
        self.runner.settings.warm_worker = True
        self.runner.settings.bypass_permissions = True
        self.runner._worker.is_alive = lambda: True  # type: ignore[method-assign]
        self.runner._worker.send = lambda p: (sent.append(p) or True)  # type: ignore[method-assign]
        res = self._post("/api/task", {"text": "Erkläre", "mode": "guide", "region": [10, 20, 400, 300]})
        self.assertTrue(res["ok"])
        run_msgs = [m for m in sent if m.get("cmd") == "run"]
        self.assertEqual(len(run_msgs), 1)
        self.assertEqual(run_msgs[0]["region"], [10, 20, 400, 300])
        self.assertTrue(run_msgs[0]["bypass_permissions"])

    def test_dictate_voice_stop_while_running(self):
        stopped_calls = []
        self.runner._worker.send = lambda p: (stopped_calls.append(p) or True)  # type: ignore[method-assign]
        with self.runner._lock:
            self.runner._status = "running"
            self.runner._active_backend = "worker"
            self.runner._task = {
                "id": "t1",
                "text": "test",
                "mode": "live",
                "started_at": time.time(),
                "elapsed_ms": 0,
            }
        res = self._post("/api/dictate", {"text": "Stopp", "autostart": True})
        self.assertTrue(res["ok"])
        self.assertTrue(res.get("stopped"))
        self.assertEqual(res.get("reason"), "stopped")
        self.assertIn({"cmd": "stop"}, stopped_calls)

    def test_sse_events_stream(self):
        req = urllib.request.Request(self.base + "/api/events")
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.headers.get("Content-Type", ""))
            lines = []
            for _ in range(3):
                line = resp.readline().decode("utf-8")
                lines.append(line)
                if line == "\n":
                    break
            joined = "".join(lines)
            self.assertIn("event: state", joined)
            self.assertIn("data: ", joined)

    def test_blocks_dns_rebinding_and_cross_origin_posts(self):
        # 1. Fremder Host-Header (DNS-Rebinding) auf GET und POST blockiert
        for method in ("GET", "POST"):
            req = urllib.request.Request(
                self.base + ("/api/state" if method == "GET" else "/api/stop"),
                data=b"{}" if method == "POST" else None,
                method=method,
                headers={"Host": f"evil.example:{self.port}", "Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=3.0)
            self.assertEqual(ctx.exception.code, 403)
            ctx.exception.close()

        # 2. Cross-Origin Origin-Header & Sec-Fetch-Site: cross-site blockiert
        for extra_hdr in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}, {"Origin": "null"}):
            hdrs = {"Content-Type": "application/json", **extra_hdr}
            req = urllib.request.Request(self.base + "/api/stop", data=b"{}", method="POST", headers=hdrs)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=3.0)
            self.assertEqual(ctx.exception.code, 403)
            ctx.exception.close()

        # 3. Erlaubter Loopback-Origin wird normal verarbeitet
        req = urllib.request.Request(
            self.base + "/api/stop",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json", "Origin": self.base, "Sec-Fetch-Site": "same-origin"},
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(resp.read().decode("utf-8")), {"ok": True, "stopping": False})


if __name__ == "__main__":
    unittest.main()
