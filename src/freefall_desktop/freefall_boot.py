"""Bootstrap: startet die freefall-CLI im selben Prozess mit sauberem Stopp.

Wird mit dem Python aus freefalls eigenem venv gestartet (statt freefall.exe):

  python -u freefall_boot.py run --live --yes-live --text "..." ...

Stopp/EOF:
Der Controller startet diesen Prozess in einer eigenen, versteckten Konsole
(CREATE_NEW_CONSOLE + SW_HIDE). Kommt auf stdin die Zeile "stop" (oder EOF,
falls die App unerwartet endet), loest ein Thread per
GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, 0) ein Strg+Break an die eigene
Konsole aus. Der hier installierte SIGBREAK-Handler reicht das an den
aktuellen SIGINT-Handler weiter (waehrend asyncio.run ist das der
Cancel-Handler des asyncio-Runners) - wie echtes Strg+C:

  - asyncio bricht die Haupt-Task sauber ab, finally-Bloecke laufen
  - freefalls cmd_run faengt KeyboardInterrupt, gibt gehaltene Tasten frei
    und beendet sich mit Exit-Code 130

sofort auch waehrend eines laufenden Modell-Requests.

Rueckfragen (Bestaetigungen):
Das Safety-Gate von freefall fragt bei einem `confirm`-Verdict per input()
im Terminal nach. In der versteckten Konsole gibt es kein Terminal; deshalb
ersetzt _install_bridge() builtins.input: Die Rueckfrage geht als Marker-Zeile
an den Controller (@@FREEFALL_CONFIRM@@ {"prompt": "..."}), der sie in der UI
anzeigt. Die Antwort kommt als Zeile "confirm y" oder "confirm n" auf stdin.
Waehrend eine Rueckfrage offen ist, wartet der input()-Aufruf (max. 60 s, wie
freefalls Timeout); "stop" oder EOF wecken ihn sofort auf.
"""

from __future__ import annotations

import builtins
import ctypes
import json
import os
import queue
import signal
import sys
import threading

CTRL_BREAK_EVENT = 1
CONFIRM_MARKER = "@@FREEFALL_CONFIRM@@"
CONFIRM_TIMEOUT_S = 60.0

_answers: "queue.Queue[str]" = queue.Queue()
_waiting = threading.Event()
_stopping = threading.Event()


def _send_ctrl_break() -> None:
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GenerateConsoleCtrlEvent.argtypes = [ctypes.c_uint, ctypes.c_uint]
        k.GenerateConsoleCtrlEvent.restype = ctypes.c_int
        k.GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, 0)
    except Exception:
        pass


def _bridge_input(prompt: str = "") -> str:
    """Wie input(), aber Rueckfragen laufen ueber Controller und UI."""
    text = str(prompt or "").strip()
    if _stopping.is_set():
        raise EOFError("Run wird gestoppt")
    # Spaete Antworten einer frueheren (abgelaufenen) Rueckfrage verwerfen.
    while True:
        try:
            _answers.get_nowait()
        except queue.Empty:
            break
    _waiting.set()
    try:
        try:
            payload = json.dumps({"prompt": text}, ensure_ascii=False)
            sys.stdout.write(f"\n{CONFIRM_MARKER} {payload}\n")
            sys.stdout.flush()
        except Exception:
            raise EOFError("Rueckfrage konnte nicht gesendet werden") from None
        try:
            answer = _answers.get(timeout=CONFIRM_TIMEOUT_S)
        except queue.Empty:
            raise EOFError("Rueckfrage abgelaufen") from None
        if _stopping.is_set() or not answer:
            raise EOFError("Keine Antwort erhalten")
        return answer
    finally:
        _waiting.clear()


def _watch_stdin() -> None:
    # Bewusst os.read auf dem Roh-Filehandle statt sys.stdin.buffer: ein
    # blockierter BufferedReader-Daemon-Thread fuehrt beim Interpreter-
    # Shutdown zu "Fatal Python error: _enter_buffered_busy" (0xC0000005).
    try:
        fd = sys.stdin.fileno()
        buf = b""
        while True:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                cmd = line.strip().lower()
                if cmd == b"stop":
                    _stopping.set()
                    _answers.put("")  # offene Rueckfrage sofort beenden
                    _send_ctrl_break()
                    return
                if cmd in (b"confirm y", b"confirm n") and _waiting.is_set():
                    _answers.put("y" if cmd.endswith(b"y") else "n")
            if len(buf) > 4096:
                buf = buf[-4096:]
    except Exception:
        pass
    # stdin zu = Controller weg: freefall nicht verwaist weiterlaufen lassen.
    _stopping.set()
    _answers.put("")
    _send_ctrl_break()


def _install_bridge() -> None:
    """input() auf UI-Rueckfragen umbiegen und stdin-Kanal starten."""
    builtins.input = _bridge_input
    threading.Thread(target=_watch_stdin, name="boot-stdin", daemon=True).start()


def _on_break(signum, frame) -> None:
    """Strg+Break wie Strg+C behandeln (asyncio-Cancel bzw. KeyboardInterrupt)."""
    current = None
    try:
        current = signal.getsignal(signal.SIGINT)
    except Exception:
        pass
    if callable(current):
        current(signal.SIGINT, frame)
    else:
        raise KeyboardInterrupt


def main() -> int:
    if os.name == "nt":
        try:
            signal.signal(signal.SIGBREAK, _on_break)
        except Exception:
            pass
    _install_bridge()

    from freefall.cli import main as freefall_main

    try:
        return int(freefall_main(sys.argv[1:]) or 0)
    except KeyboardInterrupt:
        print("\nstopped (Ctrl+C); held keys released")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
