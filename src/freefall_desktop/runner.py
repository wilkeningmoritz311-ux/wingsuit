"""Startet und beobachtet `freefall` (warmer Worker oder Boot-Fallback) und haelt den UI-Zustand."""

from __future__ import annotations

import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .config import (
    Settings,
    available_provider_presets,
    child_env,
    prewarm_ollama_model,
    public_config,
    save_settings,
)
from .instant_de import is_voice_stop
from .parser import classify_line, parse_confirm_marker

EVENTS_LIMIT = 600
HISTORY_LIMIT = 15
ALLOWED_MODES = {"live", "dry-run", "guide"}
OVERLAY_FEED_KINDS = frozenset(
    {"turn", "command", "action", "draw", "say", "answer", "confirm", "warning", "error", "result", "finished"}
)


class RunnerError(RuntimeError):
    """Allgemeiner Runner-Fehler."""


class BusyError(RunnerError):
    """Es laeuft bereits ein Auftrag."""


class SetupError(RunnerError):
    """freefall.exe oder Umgebung fehlt."""


class OverlayClient:
    """Kleine UDP-Schnittstelle zum Overlay-Prozess."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addr: tuple[str, int] | None = None
        self._lock = threading.Lock()
        self._closed = False

    def set_port(self, port: int) -> None:
        with self._lock:
            self.addr = ("127.0.0.1", int(port))

    def send(self, payload: dict) -> None:
        with self._lock:
            if self._closed or self.addr is None:
                return
            addr = self.addr
        try:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.sock.sendto(data, addr)
        except OSError:
            pass

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self.sock.close()
            except OSError:
                pass


class _WorkerClient:
    """Verwaltet den persistenten warmen Worker-Prozess (`freefall_worker.py`)."""

    def __init__(self, runner: "FreefallRunner") -> None:
        self.runner = runner
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._ready = threading.Event()
        self._stopped = False
        self._restarts = 0
        self._status = "offline"  # offline | starting | ready | fallback

    @property
    def status(self) -> str:
        with self._lock:
            return self._status

    def start(self, wait_ready: float = 0.0) -> bool:
        settings = self.runner.settings
        if not settings.warm_worker:
            with self._lock:
                self._status = "fallback"
            return False
        exe = settings.resolve_freefall_exe()
        ff_python = exe.with_name("python.exe") if os.name == "nt" else exe.with_name("python")
        if not ff_python.exists():
            ff_python = exe.with_name("python3")
        worker_script = Path(__file__).with_name("freefall_worker.py")
        if not ff_python.exists() or not worker_script.exists() or not settings.freefall_dir.exists():
            with self._lock:
                self._status = "fallback"
            return False

        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            if self._stopped:
                return False
            self._ready.clear()
            self._status = "starting"
            popen_cmd = [str(ff_python), "-u", str(worker_script), str(settings.freefall_dir)]
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            try:
                proc = subprocess.Popen(
                    popen_cmd,
                    cwd=str(settings.freefall_dir),
                    env=child_env(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    creationflags=creationflags,
                )
            except Exception as exc:
                self._status = "fallback"
                print(f"[worker] Konnte warmen Worker nicht starten: {exc}")
                return False
            self._proc = proc
        self.runner._notify_subscribers()
        threading.Thread(
            target=self._read_loop, args=(proc,), daemon=True, name="freefall-worker-reader"
        ).start()
        if wait_ready > 0:
            self._ready.wait(timeout=wait_ready)
        return True

    def is_alive(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def send(self, payload: dict) -> bool:
        with self._lock:
            proc = self._proc
        if proc is None or proc.poll() is not None or proc.stdin is None or proc.stdin.closed:
            return False
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            return True
        except Exception:
            return False

    def _read_loop(self, proc: subprocess.Popen) -> None:
        try:
            if proc.stdout is not None:
                for raw in proc.stdout:
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except Exception:
                        self.runner._on_worker_log(line)
                        continue
                    if isinstance(msg, dict):
                        self._handle_msg(msg)
        except Exception:
            pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass
        restart = False
        with self._lock:
            if self._proc is proc:
                self._proc = None
                if not self._stopped:
                    self._status = "offline"
                    if self._restarts < 3:
                        self._restarts += 1
                        restart = True
        self.runner._on_worker_exited()
        if restart:
            time.sleep(0.3)
            self.start()

    def _handle_msg(self, msg: dict) -> None:
        mtype = msg.get("type")
        if mtype == "ready":
            with self._lock:
                self._status = "ready"
                self._restarts = 0
            self.runner._on_worker_ready(msg)
            self._ready.set()
            self.runner._notify_subscribers()
        elif mtype == "event":
            self.runner._on_worker_event(msg)
        elif mtype == "overlay":
            payload = msg.get("payload")
            if isinstance(payload, dict):
                self.runner._on_worker_overlay(payload)
        elif mtype == "confirm":
            prompt = str(msg.get("prompt") or "Bestätigung angefordert")
            self.runner._handle_confirm_request(prompt)
        elif mtype == "done":
            self.runner._on_worker_done(msg)

    def shutdown(self) -> None:
        with self._lock:
            self._stopped = True
            proc = self._proc
            self._proc = None
            self._status = "offline"
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.write(json.dumps({"cmd": "shutdown"}) + "\n")
                    proc.stdin.flush()
            except Exception:
                pass
            try:
                proc.wait(timeout=2.5)
            except Exception:
                FreefallRunner._kill_tree(proc)


class FreefallRunner:
    def __init__(self, settings: Settings, overlay: OverlayClient) -> None:
        self.settings = settings
        self.overlay = overlay
        self._lock = threading.RLock()
        self._status = "idle"  # idle | starting | running | stopping
        self._proc: subprocess.Popen | None = None
        self._active_backend: str = "none"  # none | worker | boot
        self._task: dict | None = None
        self._task_seq = 0
        self._event_seq = 0
        self._events: list[dict] = []
        self._pending_input = ""
        self._input_rev = 0
        self._confirm: dict | None = None
        self._overlay_enabled = bool(settings.overlay_enabled)
        self._public_config = public_config(settings)
        self._history = self._load_history()
        self._last_answer = ""
        self._tts_voice = ""
        self._uia_available: bool | None = None
        self._stats: dict[str, Any] = {
            "last_ttft_ms": None,
            "last_total_ms": None,
            "instant_count": 0,
            "last_elements_count": None,
        }
        self._subscribers: set[queue.Queue] = set()
        self._sub_lock = threading.Lock()
        self._status_listener = None
        self._worker = _WorkerClient(self)

    def set_status_listener(self, callback) -> None:
        with self._lock:
            self._status_listener = callback

    def _on_worker_ready(self, msg: dict) -> None:
        with self._lock:
            self._tts_voice = str(msg.get("tts_voice") or "").strip()
            if "uia_available" in msg:
                self._uia_available = bool(msg.get("uia_available"))

    # -- SSE Pub/Sub -----------------------------------------------------------
    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=64)
        with self._sub_lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._sub_lock:
            self._subscribers.discard(q)

    def _notify_subscribers(self) -> None:
        snap = self.snapshot()
        with self._sub_lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                if q.full():
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        pass
                q.put_nowait(snap)
            except Exception:
                pass
        listener = self._status_listener
        if listener is not None:
            try:
                st = snap.get("status") or "idle"
                task = snap.get("task") or {}
                mode = task.get("mode") or "live"
                confirm = snap.get("confirm")
                running = st in {"starting", "running"}
                if running and confirm:
                    t_state = "confirm"
                    tip = "Freefall Desktop · Bestätigung nötig"
                elif running:
                    t_state = "guide" if mode == "guide" else "dry-run" if mode == "dry-run" else "live"
                    tip = f"Freefall Desktop · {mode.upper()}"
                elif st == "stopping":
                    t_state = "stopping"
                    tip = "Freefall Desktop · Stoppt …"
                else:
                    t_state = "idle"
                    tip = "Freefall Desktop · Bereit"
                cfg = snap.get("config") or {}
                listener(
                    t_state,
                    tip,
                    running=running,
                    overlay_enabled=bool(snap.get("overlay_enabled", True)),
                    tts_enabled=bool(cfg.get("tts_enabled", False)),
                    bypass_permissions=bool(cfg.get("bypass_permissions", False)),
                )
            except Exception:
                pass

    def start_warm_worker(self) -> bool:
        if self.settings.provider_override.lower().startswith("ollama:"):
            threading.Thread(
                target=prewarm_ollama_model,
                args=(self.settings.provider_override,),
                daemon=True,
            ).start()
        return self._worker.start(wait_ready=0.0)

    # -- History ---------------------------------------------------------------
    @property
    def _history_path(self) -> Path:
        return self.settings.data_dir / "history.json"

    def _load_history(self) -> list[dict]:
        try:
            with open(self._history_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)][:HISTORY_LIMIT]
        except Exception:
            pass
        return []

    def _save_history_locked(self) -> None:
        try:
            self.settings.data_dir.mkdir(parents=True, exist_ok=True)
            tmp = self._history_path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._history, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self._history_path)
        except Exception as exc:
            print(f"[runner] Verlauf konnte nicht gespeichert werden: {exc}")

    # -- Events ----------------------------------------------------------------
    def _elapsed_locked(self) -> float:
        if self._task and self._task.get("started_at"):
            return max(0.0, time.time() - float(self._task["started_at"]))
        return 0.0

    def _emit_locked(self, kind: str, text: str, t: float | None = None, **extra) -> dict:
        self._event_seq += 1
        event: dict = {
            "id": self._event_seq,
            "t": round(self._elapsed_locked() if t is None else t, 2),
            "kind": kind,
            "text": text,
        }
        event.update(extra)
        self._events.append(event)
        if len(self._events) > EVENTS_LIMIT:
            del self._events[: len(self._events) - EVENTS_LIMIT]
        return event

    def _overlay_send(self, payload: dict) -> None:
        with self._lock:
            enabled = self._overlay_enabled
        if enabled:
            self.overlay.send(payload)

    def _overlay_send_feed(self, kind: str, text: str, t: float | None = None) -> None:
        if kind not in OVERLAY_FEED_KINDS or not text:
            return
        self._overlay_send({"cmd": "feed", "kind": kind, "text": text[:180], "t": t})

    # -- Snapshot --------------------------------------------------------------
    def _effective_config_locked(self) -> dict:
        cfg = dict(self._public_config)
        cfg["tts_voice"] = self._tts_voice
        cfg["native_tts"] = bool(self._tts_voice)
        cfg["uia_available"] = self._uia_available
        return cfg

    def snapshot(self) -> dict:
        with self._lock:
            now = time.time()
            task = dict(self._task) if self._task else None
            if task:
                end = task.get("finished_at") or now
                task["elapsed_ms"] = int(max(0.0, end - float(task["started_at"])) * 1000)
            return {
                "status": self._status,
                "worker_status": self._worker.status,
                "task": task,
                "events": list(self._events),
                "history": list(self._history[:10]),
                "pending_input": self._pending_input,
                "input_rev": self._input_rev,
                "confirm": dict(self._confirm) if self._confirm else None,
                "overlay_enabled": self._overlay_enabled,
                "last_answer": self._last_answer,
                "stats": dict(self._stats),
                "config": self._effective_config_locked(),
                "server_time": now,
            }

    # -- Einstellungen / Modelle -----------------------------------------------
    def refresh_models(self) -> list[dict]:
        presets = available_provider_presets(self.settings, refresh_ollama=True)
        with self._lock:
            self._public_config = public_config(self.settings, refresh_ollama=False)
        self._notify_subscribers()
        return presets

    def update_settings(self, patch: dict) -> dict:
        if not isinstance(patch, dict):
            raise ValueError("Einstellungen müssen ein JSON-Objekt sein.")
        with self._lock:
            s = self.settings
            if "max_turns" in patch:
                s.max_turns = max(1, min(60, int(patch["max_turns"])))
            if "provider_override" in patch:
                s.provider_override = str(patch["provider_override"] or "").strip()
            if "fast_decider" in patch:
                s.fast_decider = bool(patch["fast_decider"])
            if "disable_thinking" in patch:
                s.disable_thinking = bool(patch["disable_thinking"])
            if "bypass_permissions" in patch:
                s.bypass_permissions = bool(patch["bypass_permissions"])
            if "language" in patch:
                lang = str(patch["language"] or "").strip().lower()
                if lang not in {"de", "en", ""}:
                    raise ValueError("Ungültige Sprache (erlaubt: de, en, '').")
                s.language = lang
            if "tts_enabled" in patch:
                s.tts_enabled = bool(patch["tts_enabled"])
                if not s.tts_enabled:
                    self._worker.send({"cmd": "tts_stop"})
            if "uia_enabled" in patch:
                s.uia_enabled = bool(patch["uia_enabled"])
            if "app_window" in patch:
                s.app_window = bool(patch["app_window"])
            if "tray_enabled" in patch:
                s.tray_enabled = bool(patch["tray_enabled"])
            if "snip_hotkey" in patch:
                s.snip_hotkey = str(patch["snip_hotkey"] or "").strip().lower()
            if "overlay_enabled" in patch:
                self._overlay_enabled = bool(patch["overlay_enabled"])
                s.overlay_enabled = self._overlay_enabled
            try:
                save_settings(s)
            except Exception as exc:
                print(f"[runner] config.toml konnte nicht gespeichert werden: {exc}")
            self._public_config = public_config(s)
            cfg = self._effective_config_locked()
        if "overlay_enabled" in patch and not patch["overlay_enabled"]:
            self.overlay.send({"cmd": "hide"})
        if "provider_override" in patch and str(patch["provider_override"]).lower().startswith("ollama:"):
            threading.Thread(
                target=prewarm_ollama_model,
                args=(str(patch["provider_override"]),),
                daemon=True,
            ).start()
        self._notify_subscribers()
        return cfg

    def clear_drawings(self) -> None:
        self.overlay.send({"cmd": "clear_draw"})

    def start_snip(self) -> bool:
        if not self._overlay_enabled or self.overlay.addr is None:
            return False
        self.overlay.send({"cmd": "start_snip"})
        return True

    def open_quick_bar(self) -> bool:
        if self.overlay.addr is None:
            return False
        self.overlay.send({"cmd": "open_quick"})
        return True

    def speak_text(self, text: str) -> bool:
        cleaned = (text or "").strip()
        if not cleaned:
            return False
        return self._worker.send({"cmd": "tts_speak", "text": cleaned, "language": self.settings.language or "de"})

    def stop_tts(self) -> bool:
        return self._worker.send({"cmd": "tts_stop"})

    def clear_memory(self) -> bool:
        ok = self._worker.send({"cmd": "clear_memory"})
        with self._lock:
            self._last_answer = ""
        self._notify_subscribers()
        return ok

    # -- Task starten ----------------------------------------------------------
    def start_task(self, text: str, mode: str = "live", *, region: list[int] | tuple[int, ...] | None = None) -> dict:
        text = (text or "").strip()
        mode = (mode or "live").strip()
        if not text:
            raise ValueError("Bitte einen Auftrag eingeben.")
        if len(text) > 4000:
            raise ValueError("Auftrag ist zu lang (max. 4000 Zeichen).")
        if mode not in ALLOWED_MODES:
            raise ValueError("Unbekannter Modus (erlaubt: live, dry-run, guide).")
        region_clean: list[int] | None = None
        if region is not None:
            if not isinstance(region, (list, tuple)) or len(region) != 4:
                raise ValueError("Ungültiger Bildbereich (erwartet [x, y, w, h]).")
            try:
                rx, ry, rw, rh = (int(region[0]), int(region[1]), int(region[2]), int(region[3]))
            except (TypeError, ValueError) as exc:
                raise ValueError("Bildbereich muss Ganzzahlen enthalten.") from exc
            if rw < 16 or rh < 16 or rw > 16384 or rh > 16384 or abs(rx) > 32768 or abs(ry) > 32768:
                raise ValueError("Bildbereich außerhalb der gültigen Grenzen (min. 16×16 px).")
            region_clean = [rx, ry, rw, rh]
        exe = self.settings.resolve_freefall_exe()
        if not exe.exists():
            raise SetupError(f"freefall.exe nicht gefunden: {exe}")
        if not self.settings.freefall_dir.exists():
            raise SetupError(f"freefall-Ordner nicht gefunden: {self.settings.freefall_dir}")

        self.stop_tts()

        with self._lock:
            if self._status != "idle":
                raise BusyError("Es läuft bereits ein Auftrag.")
            self._status = "starting"
            self._task_seq += 1
            now = time.time()
            task = {
                "id": f"{int(now)}-{self._task_seq}",
                "text": text,
                "mode": mode,
                "region": region_clean,
                "started_at": now,
                "elapsed_ms": 0,
                "session": None,
                "log_file": None,
                "pid": None,
                "exit_code": None,
                "finished_at": None,
            }
            self._task = task
            self._events = []
            self._event_seq = 0
            self._confirm = None
            self._last_answer = ""
            mode_label = "LIVE" if mode == "live" else "GUIDE" if mode == "guide" else "DRY-RUN"
            self._emit_locked("task", f"Auftrag gestartet ({mode_label}): {text}", t=0.0)
            provider_override = self.settings.provider_override
            max_turns = self.settings.max_turns
            fast_decider = self.settings.fast_decider
            disable_thinking = self.settings.disable_thinking
            language = self.settings.language
            uia_enabled = self.settings.uia_enabled
            tts_enabled = self.settings.tts_enabled
            bypass_permissions = self.settings.bypass_permissions
            use_warm = self.settings.warm_worker

        self._notify_subscribers()

        # 1. Bevorzugter Weg: warmer Worker (0 ms Kaltstart, Guide/Draw, Instant-DE, UIA, Snip)
        if use_warm:
            if not self._worker.is_alive():
                self._worker.start(wait_ready=3.0)
            run_msg: dict[str, Any] = {
                "cmd": "run",
                "task_id": task["id"],
                "text": text,
                "mode": mode,
                "max_turns": max_turns,
                "provider": provider_override,
                "fast_decider": fast_decider,
                "disable_thinking": disable_thinking,
                "language": language,
                "uia_enabled": uia_enabled,
                "tts_enabled": tts_enabled,
                "bypass_permissions": bypass_permissions,
            }
            if region_clean is not None:
                run_msg["region"] = region_clean
            sent = self._worker.send(run_msg)
            if sent:
                with self._lock:
                    if self._task and self._task["id"] == task["id"]:
                        self._status = "running"
                        self._active_backend = "worker"
                self._overlay_send({"cmd": "show", "task": text, "mode": mode})
                self._notify_subscribers()
                return {"ok": True, "task_id": task["id"]}

        # 2. Fallback: klassischer Subprozess ueber freefall_boot.py / freefall.exe
        if mode == "guide":
            with self._lock:
                self._emit_locked("warning", "Guide-Modus läuft im Fallback als Dry-Run.")
        args = [str(exe), "run"]
        if mode == "live":
            args += ["--live", "--yes-live"]
        else:
            args += ["--dry-run", "--no-tap"]
        if provider_override:
            args += ["--provider", provider_override]
        if fast_decider:
            args += ["--decider", "local"]
        args += ["--text", text, "--max-turns", str(max_turns)]

        use_boot = os.name == "nt"
        boot_script = Path(__file__).with_name("freefall_boot.py")
        ff_python = exe.with_name("python.exe")
        if use_boot and boot_script.exists() and ff_python.exists():
            popen_cmd = [str(ff_python), "-u", str(boot_script), *args[1:]]
            creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE
            popen_stdin = subprocess.PIPE
        else:
            popen_cmd = args
            creationflags = 0
            startupinfo = None
            popen_stdin = subprocess.DEVNULL
        try:
            proc = subprocess.Popen(
                popen_cmd,
                cwd=str(self.settings.freefall_dir),
                env=child_env(),
                stdin=popen_stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
                startupinfo=startupinfo,
            )
        except Exception as exc:
            with self._lock:
                if self._task and self._task["id"] == task["id"]:
                    self._task["finished_at"] = time.time()
                    self._task["exit_code"] = -1
                    self._emit_locked("error", f"freefall konnte nicht gestartet werden: {exc}")
                    self._status = "idle"
                    self._proc = None
                    self._active_backend = "none"
            self._notify_subscribers()
            raise SetupError(f"freefall konnte nicht gestartet werden: {exc}") from exc

        with self._lock:
            if self._task and self._task["id"] == task["id"]:
                self._task["pid"] = proc.pid
                self._status = "running"
                self._proc = proc
                self._active_backend = "boot"
        self._overlay_send({"cmd": "show", "task": text, "mode": mode})
        self._notify_subscribers()
        threading.Thread(
            target=self._read_loop,
            args=(proc, task["id"]),
            daemon=True,
            name="freefall-reader",
        ).start()
        return {"ok": True, "task_id": task["id"]}

    # -- Worker-Callbacks ------------------------------------------------------
    def _on_worker_log(self, line: str) -> None:
        with self._lock:
            if self._task and self._status in {"starting", "running", "stopping"}:
                self._emit_locked("info", line)
            else:
                return
        self._notify_subscribers()

    def _on_worker_event(self, msg: dict) -> None:
        kind = str(msg.get("kind") or "info")
        text = str(msg.get("text") or "")
        t = msg.get("t")
        extra = {k: v for k, v in msg.items() if k not in {"type", "kind", "text", "t"}}
        with self._lock:
            if self._task is None:
                return
            if kind == "session" and extra.get("session"):
                self._task["session"] = extra.get("session")
            if kind == "log":
                path = str(extra.get("path") or text)
                log_file = str((self.settings.freefall_dir / path).resolve()) if not os.path.isabs(path) else path
                self._task["log_file"] = log_file
                extra["full_path"] = log_file
            if kind in {"answer", "say"} and text:
                self._last_answer = text
            self._emit_locked(kind, text, t=t, **extra)
        self._overlay_send_feed(kind, text, t)
        self._notify_subscribers()

    def _on_worker_overlay(self, payload: dict) -> None:
        self._overlay_send(payload)

    def _on_worker_done(self, msg: dict) -> None:
        task_id = str(msg.get("task_id") or "")
        code = int(msg.get("exit_code") if msg.get("exit_code") is not None else (0 if msg.get("ok") else 1))
        if msg.get("instant"):
            with self._lock:
                self._stats["instant_count"] = int(self._stats.get("instant_count") or 0) + 1
        ttft = msg.get("ttft_ms")
        total = msg.get("total_ms")
        el_count = msg.get("elements_count")
        with self._lock:
            self._stats["last_ttft_ms"] = ttft
            self._stats["last_total_ms"] = total
            self._stats["last_elements_count"] = el_count
            if self._task and self._task["id"] == task_id and msg.get("log_file"):
                self._task["log_file"] = msg["log_file"]
        self._finish_task(task_id, code, instant=bool(msg.get("instant")))

    def _on_worker_exited(self) -> None:
        task_id = None
        with self._lock:
            if self._active_backend == "worker" and self._task and self._status in {"starting", "running", "stopping"}:
                task_id = self._task["id"]
                self._emit_locked("error", "Warmer Worker unerwartet beendet.")
        if task_id:
            self._finish_task(task_id, 1)
        else:
            self._notify_subscribers()

    # -- Ausgabe lesen (Boot-Fallback) -----------------------------------------
    def _read_loop(self, proc: subprocess.Popen, task_id: str) -> None:
        try:
            if proc.stdout is not None:
                for raw in proc.stdout:
                    self._handle_output_line(raw)
        except Exception as exc:
            with self._lock:
                if self._task and self._task["id"] == task_id:
                    self._emit_locked("error", f"Lesefehler: {exc}")
        try:
            code = proc.wait()
        except Exception:
            code = -1
        if code == 0xC000013A:  # Windows-Launcher-Stub wurde von Strg+Break beendet
            code = 130
        self._finish_task(task_id, code)

    def _handle_output_line(self, raw: str) -> None:
        prompt = parse_confirm_marker(raw)
        if prompt is not None:
            self._handle_confirm_request(prompt)
            return
        parsed = classify_line(raw)
        if parsed is None:
            return
        kind = parsed.pop("kind")
        text = parsed.pop("text")
        t = parsed.pop("t")
        event = None
        with self._lock:
            if self._task is None:
                return
            if kind == "session":
                self._task["session"] = parsed.get("session")
            if kind == "log":
                path = parsed.get("path") or text
                log_file = str((self.settings.freefall_dir / path).resolve())
                self._task["log_file"] = log_file
                parsed = {**parsed, "full_path": log_file}
            if kind in {"answer", "say"} and text:
                self._last_answer = text
            event = self._emit_locked(kind, text, t=t, **parsed)
        if event and event.get("kind") == "action" and event.get("events"):
            self._overlay_send(
                {
                    "cmd": "pointer",
                    "events": event["events"],
                    "label": event.get("label") or "",
                    "simulated": bool(event.get("simulated")),
                }
            )
        self._overlay_send_feed(kind, text, t)
        self._notify_subscribers()

    # -- Rueckfragen aus freefalls Safety-Gate ---------------------------------
    def _handle_confirm_request(self, prompt: str) -> None:
        auto_approve = False
        backend = "none"
        proc: subprocess.Popen | None = None
        with self._lock:
            if self._task is None or self._status not in {"running", "starting"}:
                return
            if self.settings.bypass_permissions:
                auto_approve = True
                backend = self._active_backend
                proc = self._proc
                self._confirm = None
                self._emit_locked("info", f"Auto-Bypass: Bestätigung automatisch erlaubt ({prompt})")
            else:
                self._confirm = {"prompt": prompt, "requested_at": time.time()}
                self._emit_locked("confirm", prompt)
        if auto_approve:
            if backend == "worker":
                self._worker.send({"cmd": "confirm", "allow": True})
            elif proc is not None:
                try:
                    if proc.stdin is not None and not proc.stdin.closed:
                        proc.stdin.write("confirm y\n")
                        proc.stdin.flush()
                except Exception:
                    pass
            self._notify_subscribers()
            return
        self._overlay_send({"cmd": "confirm", "prompt": prompt, "timeout_s": 60})
        self._overlay_send_feed("confirm", prompt)
        self._notify_subscribers()

    def answer_confirm(self, allow: bool) -> bool:
        """Beantwortet die offene Rueckfrage (Worker oder freefall_boot.py)."""
        with self._lock:
            proc = self._proc
            backend = self._active_backend
            if self._confirm is None or self._status != "running":
                return False
            if backend != "worker" and proc is None:
                return False
            self._confirm = None
            self._emit_locked(
                "info",
                "Bestätigung erteilt – Befehl wird ausgeführt."
                if allow
                else "Bestätigung abgelehnt – Befehl wird nicht ausgeführt.",
            )
        self._overlay_send({"cmd": "confirm_clear"})
        self._notify_subscribers()

        if backend == "worker":
            return self._worker.send({"cmd": "confirm", "allow": bool(allow)})

        try:
            assert proc is not None
            if proc.stdin is None or proc.stdin.closed:
                return False
            proc.stdin.write("confirm y\n" if allow else "confirm n\n")
            proc.stdin.flush()
        except Exception as exc:
            with self._lock:
                self._emit_locked(
                    "warning", f"Bestätigung konnte nicht gesendet werden: {exc}"
                )
            self._notify_subscribers()
            return False
        return True

    def _finish_task(self, task_id: str, code: int, *, instant: bool = False) -> None:
        overlay_msg: dict | None = None
        with self._lock:
            if not self._task or self._task["id"] != task_id:
                return
            task = self._task
            mode = task.get("mode") or "live"
            finished_at = time.time()
            task["finished_at"] = finished_at
            task["exit_code"] = code
            last_result = ""
            for event in reversed(self._events):
                if event.get("kind") == "result":
                    last_result = event.get("text", "")
                    break
            stopped = code == 130
            ok = code == 0
            if stopped:
                text = "Gestoppt (Strg+C) – gehaltene Eingaben freigegeben"
                if last_result:
                    text += f" · {last_result}"
            elif ok:
                text = "Fertig" + (f" · {last_result}" if last_result else "")
            else:
                text = f"Beendet mit Exit-Code {code}" + (
                    f" · {last_result}" if last_result else ""
                )
            self._emit_locked(
                "finished",
                text,
                t=finished_at - float(task["started_at"]),
                exit_code=code,
                ok=ok,
                stopped=stopped,
            )
            entry = {
                "id": task["id"],
                "text": task["text"],
                "mode": mode,
                "started_at": task["started_at"],
                "finished_at": finished_at,
                "exit_code": code,
                "ok": ok,
                "stopped": stopped,
                "instant": instant,
                "result": last_result,
                "session": task.get("session"),
                "log_file": task.get("log_file"),
            }
            self._history.insert(0, entry)
            del self._history[HISTORY_LIMIT:]
            self._save_history_locked()
            self._status = "idle"
            self._proc = None
            self._active_backend = "none"
            self._confirm = None
            if mode == "guide" and ok:
                overlay_msg = {"cmd": "state", "state": "done", "label": "Guide fertig"}
            elif stopped:
                overlay_msg = {"cmd": "hide"}
            elif ok:
                overlay_msg = {"cmd": "state", "state": "done", "label": "Fertig ✓"}
            else:
                overlay_msg = {"cmd": "state", "state": "error", "label": "Fehler"}
        self._overlay_send({"cmd": "confirm_clear"})
        self._overlay_send_feed("finished", text, round(finished_at - float(task["started_at"]), 2))
        if overlay_msg is not None:
            self._overlay_send(overlay_msg)
        self._notify_subscribers()

    # -- Stopp -----------------------------------------------------------------
    def stop(self) -> bool:
        self.stop_tts()
        with self._lock:
            proc = self._proc
            backend = self._active_backend
            if self._status not in {"running", "starting"}:
                return False
            if backend != "worker":
                if proc is None or proc.poll() is not None:
                    return False
            self._status = "stopping"
            self._confirm = None
            self._emit_locked(
                "info", "Stopp angefordert – unterbreche freefall per Strg+C …"
            )
        self._overlay_send({"cmd": "confirm_clear"})
        self._notify_subscribers()
        if backend == "worker":
            self._worker.send({"cmd": "stop"})
            return True
        assert proc is not None
        threading.Thread(
            target=self._do_stop, args=(proc,), daemon=True
        ).start()
        return True

    @staticmethod
    def _send_stop(proc: subprocess.Popen) -> None:
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.write("stop\n")
                proc.stdin.flush()
        except Exception:
            pass

    @staticmethod
    def _kill_tree(proc: subprocess.Popen) -> None:
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=5,
                )
            except Exception:
                pass
        try:
            proc.wait(timeout=2.0)
            return
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
            return
        except Exception:
            pass
        try:
            proc.kill()
        except Exception:
            pass

    def _do_stop(self, proc: subprocess.Popen) -> None:
        self._send_stop(proc)
        try:
            proc.wait(timeout=4.0)
            return
        except subprocess.TimeoutExpired:
            pass
        self._kill_tree(proc)

    # -- Externes Diktat (Whisper / STT -> /api/dictate) -----------------------
    def submit_dictation(self, text: str, autostart: bool = True) -> dict:
        text = (text or "").strip()
        if not text:
            raise ValueError("Leerer Diktat-Text.")
        self.stop_tts()
        with self._lock:
            active = self._status in {"starting", "running"}
        if active and is_voice_stop(text):
            stopped = self.stop()
            return {
                "ok": True,
                "started": False,
                "stopped": stopped,
                "text": text,
                "reason": "stopped",
            }
        with self._lock:
            self._pending_input = text
            self._input_rev += 1
            can_start = bool(autostart) and self._status == "idle"
            busy = self._status != "idle"
        self._notify_subscribers()
        started = False
        if can_start:
            try:
                self.start_task(text, mode="live")
                started = True
            except Exception:
                started = False
        reason = ""
        if not started:
            reason = "busy" if busy else "nicht gestartet"
        return {"ok": True, "started": started, "text": text, "reason": reason}

    # -- Overlay-Schalter ------------------------------------------------------
    def set_overlay(self, enabled: bool) -> bool:
        enabled = bool(enabled)
        task_info = None
        with self._lock:
            self._overlay_enabled = enabled
            self.settings.overlay_enabled = enabled
            try:
                save_settings(self.settings)
            except Exception:
                pass
            self._public_config = public_config(self.settings)
            if enabled and self._task and self._task.get("finished_at") is None:
                task_info = {
                    "task": self._task["text"],
                    "mode": self._task["mode"],
                }
        if enabled and task_info:
            self.overlay.send({"cmd": "show", **task_info})
        elif not enabled:
            self.overlay.send({"cmd": "hide"})
        self._notify_subscribers()
        return enabled

    def shutdown(self) -> None:
        self._worker.shutdown()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            self._send_stop(proc)
            try:
                proc.wait(timeout=3.0)
            except Exception:
                self._kill_tree(proc)
        self._overlay_send({"cmd": "hide"})
