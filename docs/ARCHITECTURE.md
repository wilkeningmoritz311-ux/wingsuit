# Architecture — Wingsuit (`freefall-desktop`)

## System Overview

Wingsuit runs as a multi-process desktop runtime bound strictly to loopback (`127.0.0.1`), keeping upstream [`freefall`](https://github.com/walidboulanouar/freefall) unmodified while replacing slow per-run CLI cold starts with persistent shared services.

```text
 Browser / Edge --app (index.html, app.js: SSE /api/events + Polling Fallback)
        │  HTTP 127.0.0.1:8770 (Host & Origin/Sec-Fetch-Site validated)
        ▼
 app.py -> freefall_desktop.main
 ├─ SystemTray (tray.py: Win32 status icon + context menu, start_tray.vbs)
 ├─ AppServer (ThreadingHTTPServer in server.py)
 │    GET  /api/state, /api/events (SSE), /api/models, /api/health, /
 │    POST /api/task (+ region), /api/stop, /api/confirm, /api/dictate,
 │         /api/overlay, /api/settings, /api/snip, /api/open-quick,
 │         /api/tts-speak, /api/tts-stop, /api/open-ui, /api/quit,
 │         /api/clear-drawings, /api/clear-memory, /api/open-runs
 ├─ FreefallRunner (runner.py)
 │    ├─ Primary: _WorkerClient -> freefall_worker.py (warm subprocess in freefall .venv)
 │    │            NDJSON stdin/stdout, FastMSS, WinUIAScanner, WinTTS, instant_de, Turn-Barriers
 │    ├─ Fallback: freefall_boot.py (isolated hidden-console subprocess per run)
 │    └─ OverlayClient (UDP localhost -> dynamic ephemeral port)
 └─ Overlay Watchdog (restarts overlay.py up to 3x on unexpected exit)
          │
          ▼
 overlay.py (standalone tkinter process)
   - Transparent fullscreen click-through canvas (WDA_EXCLUDEFROMCAPTURE)
   - 4K DPI-scaled agent cursor, action-chain corner HUD, 20 s auto-despawn answer popups
   - Global hotkeys: Ctrl+Alt+K (Quick-Bar), Ctrl+Alt+S (Snip selector)
```

---

## Module Responsibilities

| Module | Role |
| --- | --- |
| `app.py` | Adds `src/` to `sys.path` and invokes `freefall_desktop.main.main()`. |
| `src/freefall_desktop/main.py` | Parses CLI flags (`--config`, `--port`, `--no-browser`, `--no-overlay`, `--no-tray`, `--browser-tab`), binds HTTP server, spawns overlay + watchdog, initializes system tray, starts warm worker, and coordinates graceful shutdown. |
| `src/freefall_desktop/config.py` | Loads/saves `config.toml` atomically, resolves relative `[freefall].dir` paths, discovers local Ollama models (`/api/tags`), pre-warms Ollama VRAM, reads Windows Registry env vars (`HKCU\Environment`) without logging secrets, and exposes `public_config()`. |
| `src/freefall_desktop/server.py` | `ThreadingHTTPServer` serving static UI assets and JSON/SSE API endpoints. Enforces loopback `Host`, `Origin`, and `Sec-Fetch-Site` guards to prevent DNS-rebinding and cross-site CSRF. |
| `src/freefall_desktop/runner.py` | Thread-safe state machine (`idle`, `starting`, `running`, `stopping`), event log ring buffer, `data/history.json` persistence, warm worker NDJSON transport, boot-fallback bridge, and overlay feed forwarding. |
| `src/freefall_desktop/freefall_worker.py` | Long-lived worker running inside `freefall`'s `.venv`: `FastMSSBackend` thread-local GDI capture, `_SessionRingView` synchronous fresh frames, `_FastOpenAICompatibleWrapper` (`enable_thinking` toggle + HTTP 400/422 fallback), `_SanitizedStreamProvider` (quote/bounds/path fixes + Turn-Barrier enforcement), `DesktopExecutor` (UIA elements, `VkKeyScanExW` VK typing, clipboard paste, Save-As `Ctrl+A`), and `_BypassSafetyGate`. |
| `src/freefall_desktop/win_uia.py` | Pure `ctypes` COM `UIAutomationCore` client collecting foreground `#N` interactive elements (skipping password fields and offscreen controls) and `client_focus()`. |
| `src/freefall_desktop/win_tts.py` | Windows OneCore speech synthesizer preferring `Microsoft Katja` (German) / local system voice via `SAPI.SpVoice`. |
| `src/freefall_desktop/instant_de.py` | Zero-latency (`< 5 ms`) deterministic command parser for scrolling, tab/window shortcuts, media keys, safe app/URL launching (with shell denylist), web searches, and 2-step `Open Notepad and type ...` chains. |
| `src/freefall_desktop/overlay.py` | Standalone `tkinter` HUD process with Win32 layered transparency (`LWA_COLORKEY | LWA_ALPHA`), global hotkey registration, smoked Aero-Glass popups with hover-pause + 20 s auto-despawn fade, and 1:1 region snipping. |
| `src/freefall_desktop/tray.py` | Native Win32 `Shell_NotifyIconW` tray icon with color-coded status badges and context menu (Open UI, Quick-Bar, Snip, Stop, Clear Drawings, Overlay toggle, TTS toggle, Opt-in Permissions toggle, Quit). |
| `src/freefall_desktop/freefall_boot.py` | Classic subprocess bootstrap wrapper used when `warm_worker = false`, bridging `input()` confirmation prompts and `CTRL_BREAK_EVENT` clean cancellation. |
| `src/freefall_desktop/parser.py` | Parses stdout lines and `@@FREEFALL_CONFIRM@@` markers for the subprocess fallback path. |

---

## Execution Pipeline

1. **Preflight & Instant Dispatch (`< 5 ms`)**: Unless a region snip is provided, `WarmWorker._try_instant()` matches safe single/two-step commands via `instant_de.py` and executes them immediately without invoking any LLM.
2. **Fresh Frame & Window Focus**: `_SessionRingView` grabs an up-to-date JPEG frame synchronously (`< 30 ms`), while `WinFrontApp` resolves foreground UWP `ApplicationFrameWindow` child processes (e.g., Windows Calculator, Settings) so UIA targets the real app surface.
3. **UIA Element Grounding**: `WinUIAScanner` emits a numbered `#N` table (`button "Plus"`, `combobox "Dateiname:"`, etc.) attached directly to the planner turn context.
4. **Streaming Sanitization & Hard Turn Barriers**: `_SanitizedStreamProvider` cleans quotes/bounds/Windows paths per streamed line and **ends the turn immediately** after `open "..."`, `press win+e`, `press win+r`, `press ctrl+s`, `press ctrl+h`, `press ctrl+o`, or Save/Open button presses so the planner never emits blind follow-up actions against stale screenshots.
5. **Input Injection**:
   - **Short ASCII / math expressions / control sequences**: Native Windows VK strokes via `VkKeyScanExW` + `MapVirtualKeyW` (handling German QWERTZ Shift, AltGr, and dead keys).
   - **Unicode, multiline text, spaces, paths, or long strings**: Atomic clipboard swap (`Ctrl+V`) preserving prior clipboard contents (`Clipboard` restore after settle delay), preceded by `Ctrl+A` in `Dateiname:` / `File name:` / search comboboxes.
6. **Emergency Stop**: `Esc × 2` (hardware low-level hook via `KillSwitch`) or `POST /api/stop` cancels active asyncio tasks, runs `executor.release_all()` in `finally` so no modifiers remain stuck, and resets overlay cursor state.

---

## HTTP & SSE API (`127.0.0.1:8770`)

All JSON endpoints enforce `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, and loopback `Host`/`Origin` validation (`403` on non-loopback requests).

| Method & Path | Purpose | Payload / Notes |
| --- | --- | --- |
| `GET /api/state` | Full runner snapshot | `{status, worker_status, task, events, history, confirm, overlay_enabled, last_answer, stats, config, server_time}` |
| `GET /api/events` | Server-Sent Events stream | Pushes `event: state` on updates; `event: ping` every `15 s` |
| `GET /api/models` | Refresh & list model presets | Queries Ollama `/api/tags` + NIM presets |
| `GET /api/health` | Liveness check | `{"ok": true}` |
| `POST /api/task` | Start a task | `{"text": "...", "mode": "live"|"dry-run"|"guide", "region": [x,y,w,h]?}` (`409` if busy) |
| `POST /api/stop` | Cancel active run | Triggers `KillSwitch` + key release |
| `POST /api/confirm` | Answer opt-in prompt | `{"allow": true|false}` |
| `POST /api/settings` | Persist settings patch | Updates `config.toml` & broadcasts new state |
| `POST /api/dictate` | External dictation bridge | `{"text": "...", "autostart": true}` (`"Stopp"` cancels active runs) |
| `POST /api/snip` | Trigger Snip & Guide selector | Opens fullscreen region selector |
| `POST /api/open-quick` | Toggle Quick-Bar | Opens floating command bar |
| `POST /api/overlay` | Show/hide overlay HUD | `{"enabled": bool}` |
| `POST /api/clear-drawings` | Clear Guide annotations | Removes arrows/boxes/popups |
| `POST /api/clear-memory` | Reset short session memory | Clears recent task context hints |
| `POST /api/tts-speak` / `POST /api/tts-stop` | Control speech output | Speaks text via `WinTTS` or stops active playback |
| `POST /api/open-ui` / `POST /api/open-runs` / `POST /api/quit` | Desktop utility actions | Opens browser app window, `<freefall_dir>/runs`, or exits cleanly |
