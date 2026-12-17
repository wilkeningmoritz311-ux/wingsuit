"""Einstiegspunkt: startet Overlay, warmen Worker, lokalen Server und Browser."""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from .config import PROJECT_ROOT, Settings, load_settings, public_config
from .runner import FreefallRunner, OverlayClient
from .server import AppServer
from .tray import SystemTray


def _pick_free_udp_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def find_app_browser() -> str | None:
    """Findet Microsoft Edge oder Google Chrome fuer den schlanken `--app=` Fenstermodus."""
    if os.name != "nt":
        return None
    for cand in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ):
        if Path(cand).exists():
            return cand
    for name in ("msedge.exe", "msedge", "chrome.exe", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def open_ui_window(url: str, *, app_window: bool = True) -> bool:
    """Oeffnet die UI als Edge/Chrome-App-Fenster oder im Standardbrowser."""
    if app_window and os.name == "nt":
        browser = find_app_browser()
        if browser:
            try:
                flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                subprocess.Popen(
                    [browser, f"--app={url}", "--window-size=1180,840"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags,
                )
                return True
            except Exception:
                pass
    return bool(webbrowser.open(url))


def _spawn_overlay(port: int, api_url: str, hotkey: str, snip_hotkey: str) -> subprocess.Popen | None:
    overlay_py = Path(__file__).with_name("overlay.py")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    cmd = [
        sys.executable,
        str(overlay_py),
        "--port",
        str(port),
        "--parent-pid",
        str(os.getpid()),
        "--api-url",
        api_url,
    ]
    if hotkey:
        cmd += ["--hotkey", hotkey]
    if snip_hotkey:
        cmd += ["--snip-hotkey", snip_hotkey]
    try:
        return subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), creationflags=creationflags)
    except Exception as exc:
        print(f"[overlay] konnte nicht gestartet werden: {exc}")
        return None


def _overlay_watchdog(
    holder: dict,
    port: int,
    api_url: str,
    hotkey: str,
    snip_hotkey: str,
    stop_event: threading.Event,
) -> None:
    restarts = 0
    while not stop_event.wait(1.5):
        proc = holder.get("proc")
        if proc is not None and proc.poll() is None:
            continue
        if restarts >= 3:
            continue
        restarts += 1
        print("[overlay] Prozess beendet – starte neu …")
        new_proc = _spawn_overlay(port, api_url, hotkey, snip_hotkey)
        if new_proc is not None:
            holder["proc"] = new_proc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Freefall Desktop – Windows UI fuer freefall")
    parser.add_argument("--config", help="Pfad zu einer config.toml")
    parser.add_argument("--port", type=int, help="HTTP-Port (Default aus config.toml)")
    parser.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch oeffnen")
    parser.add_argument("--no-overlay", action="store_true", help="Agent-Cursor-Overlay nicht starten")
    parser.add_argument("--no-tray", action="store_true", help="System-Tray-Icon nicht starten")
    parser.add_argument("--browser-tab", action="store_true", help="Normales Browser-Tab statt App-Fenster")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings: Settings = load_settings(Path(args.config) if args.config else None)
    if args.port:
        settings.port = int(args.port)
    if args.no_browser:
        settings.auto_open_browser = False
    if args.browser_tab:
        settings.app_window = False
    base_url = f"http://{settings.host}:{settings.port}"
    url = base_url + "/"

    shutdown_event = threading.Event()
    overlay_client = OverlayClient()
    runner = FreefallRunner(settings, overlay_client)
    try:
        server = AppServer(
            (settings.host, settings.port),
            runner,
            settings,
            on_open_ui=lambda: open_ui_window(url, app_window=settings.app_window),
            on_quit=shutdown_event.set,
        )
    except OSError as exc:
        code = getattr(exc, "winerror", None) or exc.errno
        if code in {48, 98, 10048}:
            print(f"Freefall Desktop laeuft anscheinend bereits: {url}")
            if settings.auto_open_browser:
                open_ui_window(url, app_window=settings.app_window)
            overlay_client.close()
            return 0
        print(f"[server] konnte nicht starten: {exc}")
        overlay_client.close()
        return 2

    overlay_holder: dict = {"proc": None}
    overlay_port: int | None = None
    stop_event = threading.Event()
    if not args.no_overlay:
        overlay_port = _pick_free_udp_port()
        overlay_client.set_port(overlay_port)
        overlay_holder["proc"] = _spawn_overlay(
            overlay_port, base_url, settings.quick_bar_hotkey, settings.snip_hotkey
        )
        threading.Thread(
            target=_overlay_watchdog,
            args=(overlay_holder, overlay_port, base_url, settings.quick_bar_hotkey, settings.snip_hotkey, stop_event),
            daemon=True,
            name="overlay-watchdog",
        ).start()

    tray: SystemTray | None = None
    if os.name == "nt" and settings.tray_enabled and not args.no_tray:
        def _toggle_overlay():
            cur = bool(runner.snapshot().get("overlay_enabled", True))
            runner.set_overlay(not cur)

        def _toggle_tts():
            cfg = runner.snapshot().get("config") or {}
            runner.update_settings({"tts_enabled": not bool(cfg.get("tts_enabled", False))})

        def _toggle_bypass():
            cfg = runner.snapshot().get("config") or {}
            runner.update_settings({"bypass_permissions": not bool(cfg.get("bypass_permissions", False))})

        tray = SystemTray(
            on_open_ui=lambda: open_ui_window(url, app_window=settings.app_window),
            on_open_quick=runner.open_quick_bar,
            on_snip=runner.start_snip,
            on_stop=runner.stop,
            on_clear_draw=runner.clear_drawings,
            on_toggle_overlay=_toggle_overlay,
            on_toggle_tts=_toggle_tts,
            on_toggle_bypass=_toggle_bypass,
            on_quit=shutdown_event.set,
        )
        runner.set_status_listener(tray.update_status)

    server_thread = threading.Thread(
        target=server.serve_forever, daemon=True, name="http-server"
    )
    server_thread.start()

    if settings.warm_worker:
        runner.start_warm_worker()

    pub = public_config(settings)
    print("=" * 62)
    print("  Freefall Desktop (Skydive-Modus)")
    print("=" * 62)
    print(f"  UI:        {url} ({'App-Fenster' if settings.app_window else 'Browser-Tab'})")
    print(f"  Freefall:  {pub['freefall_exe']}")
    print(f"  Planner:   {pub['effective_provider']} ({pub['coordinate_space']})")
    print(f"  Decider:   {pub['decider']} · UIA={'an' if settings.uia_enabled else 'aus'} · Thinking={'aus' if settings.disable_thinking else 'an'} · Permissions={'BYPASS (Fully Auto)' if settings.bypass_permissions else 'Confirm'}")
    print(f"  Worker:    {'warm' if settings.warm_worker else 'fallback'} · max. {settings.max_turns} Turns · Tray={'an' if tray else 'aus'}")
    print(f"  Hotkeys:   Quick-Bar {settings.quick_bar_hotkey or 'aus'} · Snip {settings.snip_hotkey or 'aus'}")
    print("  Diktat:    Win+Alt (flow, normal) · Strg+Alt+Space (flow -> Freefall live)")
    print("  Beenden:   Tray -> Beenden oder Strg+C in diesem Fenster")
    print("=" * 62, flush=True)

    if settings.auto_open_browser:
        threading.Thread(
            target=lambda: open_ui_window(url, app_window=settings.app_window), daemon=True
        ).start()

    try:
        while not shutdown_event.wait(0.4):
            pass
    except KeyboardInterrupt:
        print("\n[app] beende …")
    finally:
        stop_event.set()
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass
        try:
            runner.shutdown()
        except Exception:
            pass
        proc = overlay_holder.get("proc")
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass
        overlay_client.close()
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
