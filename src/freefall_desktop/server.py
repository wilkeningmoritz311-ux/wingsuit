"""Lokaler HTTP-Server fuer die Freefall-Desktop-UI (nur Loopback, inkl. SSE)."""

from __future__ import annotations

import json
import os
import queue
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import Settings
from .runner import BusyError, FreefallRunner, RunnerError, SetupError

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    "/static/app.js": ("app.js", "application/javascript; charset=utf-8"),
}
MAX_BODY = 1_000_000
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _extract_hostname(raw_host: str) -> str:
    """Extrahiert den Hostnamen (ohne Port / IPv6-Klammern) fuer Loopback-Pruefung."""
    val = (raw_host or "").strip().lower()
    if not val:
        return ""
    if val.startswith("["):
        end = val.find("]")
        return val[1:end] if end != -1 else ""
    if val.count(":") == 1:
        val = val.split(":", 1)[0]
    return val


def _is_loopback_host(raw_host: str) -> bool:
    """True nur fuer lokale Loopback-Hosts (Schutz gegen DNS-Rebinding & CSRF)."""
    return _extract_hostname(raw_host) in _LOOPBACK_HOSTS


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(
        self,
        addr: tuple[str, int],
        runner: FreefallRunner,
        settings: Settings,
        *,
        on_open_ui=None,
        on_quit=None,
    ):
        self.runner = runner
        self.settings = settings
        self.on_open_ui = on_open_ui
        self.on_quit = on_quit
        super().__init__(addr, Handler)


class Handler(BaseHTTPRequestHandler):
    server: AppServer
    protocol_version = "HTTP/1.1"

    # Brennende Polling-Logs vermeiden
    def log_message(self, fmt: str, *args) -> None:
        pass

    def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            raise ValueError("Ungültige Request-Größe.")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError("Ungültiges JSON.") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON-Objekt erwartet.")
        return data

    def _check_request_origin(self, *, is_post: bool) -> bool:
        """Blockiert DNS-Rebinding (fremder Host) und Cross-Site-POSTs (Origin / Sec-Fetch-Site)."""
        host = self.headers.get("Host")
        if host and not _is_loopback_host(host):
            self._send_json(403, {"ok": False, "error": "Anfrage blockiert (nur lokaler Loopback erlaubt)."})
            return False
        if is_post:
            sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_fetch_site == "cross-site":
                self._send_json(403, {"ok": False, "error": "Anfrage blockiert (Cross-Site POST nicht erlaubt)."})
                return False
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                netloc = urllib.parse.urlsplit(origin).netloc if "://" in origin else ""
                if origin.lower() == "null" or not _is_loopback_host(netloc):
                    self._send_json(403, {"ok": False, "error": "Anfrage blockiert (fremder Origin)."})
                    return False
        return True

    def _handle_sse(self) -> None:
        runner = self.server.runner
        sub = runner.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()

        def write_sse(event_name: str, data_obj: dict) -> None:
            payload = json.dumps(data_obj, ensure_ascii=False)
            chunk = f"event: {event_name}\ndata: {payload}\n\n".encode("utf-8")
            self.wfile.write(chunk)
            self.wfile.flush()

        try:
            write_sse("state", runner.snapshot())
            while True:
                try:
                    snap = sub.get(timeout=15.0)
                    # Neuesten Zustand aus der Queue zusammenfassen, falls mehrere aufgelaufen sind
                    while True:
                        try:
                            snap = sub.get_nowait()
                        except queue.Empty:
                            break
                    write_sse("state", snap)
                except queue.Empty:
                    write_sse("ping", {"ok": True})
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            pass
        finally:
            runner.unsubscribe(sub)
            self.close_connection = True

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_request_origin(is_post=False):
            return
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/state":
            self._send_json(200, self.server.runner.snapshot())
            return
        if path == "/api/events":
            self._handle_sse()
            return
        if path == "/api/models":
            presets = self.server.runner.refresh_models()
            snap = self.server.runner.snapshot()
            cfg = snap.get("config") or {}
            self._send_json(
                200,
                {
                    "ok": True,
                    "presets": presets,
                    "provider_override": cfg.get("provider_override") or "",
                    "effective_provider": cfg.get("effective_provider") or "",
                },
            )
            return
        if path == "/api/health":
            self._send_json(200, {"ok": True})
            return
        if path in STATIC_FILES:
            filename, ctype = STATIC_FILES[path]
            try:
                body = (STATIC_DIR / filename).read_bytes()
            except OSError:
                self._send_json(404, {"ok": False, "error": "Datei fehlt."})
                return
            self._send_bytes(200, body, ctype)
            return
        if path == "/favicon.ico":
            self._send_bytes(204, b"", "image/x-icon")
            return
        self._send_json(404, {"ok": False, "error": "Nicht gefunden."})

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_request_origin(is_post=True):
            return
        path = urllib.parse.urlsplit(self.path).path
        runner = self.server.runner
        try:
            data = self._read_json()
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        if path == "/api/task":
            try:
                result = runner.start_task(
                    str(data.get("text") or ""),
                    str(data.get("mode") or "live"),
                    region=data.get("region"),
                )
            except BusyError as exc:
                self._send_json(409, {"ok": False, "error": str(exc)})
                return
            except (ValueError, SetupError) as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            except RunnerError as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, {"ok": True, **result})
            return

        if path == "/api/stop":
            stopping = runner.stop()
            self._send_json(200, {"ok": True, "stopping": stopping})
            return

        if path == "/api/confirm":
            allow = data.get("allow")
            if not isinstance(allow, bool):
                self._send_json(400, {"ok": False, "error": "allow muss true oder false sein."})
                return
            sent = runner.answer_confirm(allow)
            self._send_json(200, {"ok": True, "sent": sent})
            return

        if path == "/api/dictate":
            try:
                autostart = bool(data.get("autostart", True))
                result = runner.submit_dictation(str(data.get("text") or ""), autostart)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, result)
            return

        if path == "/api/overlay":
            enabled = runner.set_overlay(bool(data.get("enabled", True)))
            self._send_json(200, {"ok": True, "overlay_enabled": enabled})
            return

        if path == "/api/settings":
            try:
                cfg = runner.update_settings(data)
            except (ValueError, TypeError) as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, {"ok": True, "config": cfg})
            return

        if path == "/api/clear-drawings":
            runner.clear_drawings()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/clear-memory":
            cleared = runner.clear_memory()
            self._send_json(200, {"ok": True, "cleared": cleared})
            return

        if path == "/api/snip":
            started = runner.start_snip()
            self._send_json(200, {"ok": True, "started": started})
            return

        if path == "/api/open-quick":
            opened = runner.open_quick_bar()
            self._send_json(200, {"ok": True, "opened": opened})
            return

        if path == "/api/tts-speak":
            spoken = runner.speak_text(str(data.get("text") or ""))
            self._send_json(200, {"ok": True, "spoken": spoken})
            return

        if path == "/api/tts-stop":
            stopped = runner.stop_tts()
            self._send_json(200, {"ok": True, "stopped": stopped})
            return

        if path == "/api/open-ui":
            cb = getattr(self.server, "on_open_ui", None)
            if cb is not None:
                cb()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/quit":
            self._send_json(200, {"ok": True})
            cb = getattr(self.server, "on_quit", None)
            if cb is not None:
                cb()
            return

        if path == "/api/open-runs":
            runs_dir = self.server.settings.freefall_dir / "runs"
            try:
                runs_dir.mkdir(parents=True, exist_ok=True)
                os.startfile(str(runs_dir))  # type: ignore[attr-defined]
                self._send_json(200, {"ok": True})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
            return

        self._send_json(404, {"ok": False, "error": "Unbekannter Endpunkt."})
