"""Tests fuer die Rueckfrage-Bridge in freefall_boot.py (ohne echtes freefall).

Der Testprozess laeuft in einem Kindprozess mit Pipe-stdin/stdout, wie ihn der
Controller startet. Statt freefall ruft das Skript input() auf; die Bridge
muss den Marker an stdout schicken und die Antwort "confirm y/n" von stdin
als Rueckgabewert liefern. "stop" oder EOF muessen den Aufruf per EOFError
beenden.
"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import textwrap
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = str(ROOT / "src")
MARKER = "@@FREEFALL_CONFIRM@@"

SCRIPT = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {src!r})
    from freefall_desktop import freefall_boot
    freefall_boot._send_ctrl_break = lambda: None
    freefall_boot._install_bridge()
    print("READY", flush=True)
    try:
        answer = input("Befehl ausfuehren?")
        print("ANSWER=" + answer, flush=True)
    except EOFError:
        print("EOF", flush=True)
    """
)


class _Lines:
    def __init__(self, proc: subprocess.Popen):
        self.proc = proc
        self.queue: "queue.Queue[str | None]" = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.queue.put(line)
        self.queue.put(None)

    def next(self, timeout: float = 10.0) -> str:
        try:
            item = self.queue.get(timeout=timeout)
        except queue.Empty:
            raise AssertionError("keine Ausgabe innerhalb des Timeouts") from None
        if item is None:
            raise AssertionError("Prozess hat stdout geschlossen")
        return item

    def until_marker(self) -> dict:
        for _ in range(10):
            line = self.next()
            if MARKER in line:
                payload = line.strip().split(MARKER, 1)[1].strip()
                return json.loads(payload)
        raise AssertionError("kein Bestätigungs-Marker erhalten")

    def until_line(self, expected: str) -> None:
        for _ in range(10):
            line = self.next().strip()
            if line == expected:
                return
        raise AssertionError(f"Zeile {expected!r} nicht erhalten")


class BootBridgeTests(unittest.TestCase):
    def _start(self) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-u", "-c", SCRIPT.format(src=SRC)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def _stop_proc(self, proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            proc.kill()
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        for stream in (proc.stdin, proc.stdout):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass

    def _exchange(self, answer: str, expected: str) -> None:
        proc = self._start()
        try:
            lines = _Lines(proc)
            self.assertEqual(lines.next().strip(), "READY")
            payload = lines.until_marker()
            self.assertEqual(payload.get("prompt"), "Befehl ausfuehren?")
            assert proc.stdin is not None
            proc.stdin.write(f"confirm {answer}\n")
            proc.stdin.flush()
            lines.until_line(expected)
        finally:
            self._stop_proc(proc)

    def test_confirm_yes(self) -> None:
        self._exchange("y", "ANSWER=y")

    def test_confirm_no(self) -> None:
        self._exchange("n", "ANSWER=n")

    def test_stop_unblocks_input(self) -> None:
        proc = self._start()
        try:
            lines = _Lines(proc)
            self.assertEqual(lines.next().strip(), "READY")
            lines.until_marker()
            assert proc.stdin is not None
            proc.stdin.write("stop\n")
            proc.stdin.flush()
            lines.until_line("EOF")
        finally:
            self._stop_proc(proc)

    def test_eof_unblocks_input(self) -> None:
        proc = self._start()
        try:
            lines = _Lines(proc)
            self.assertEqual(lines.next().strip(), "READY")
            lines.until_marker()
            assert proc.stdin is not None
            proc.stdin.close()
            lines.until_line("EOF")
        finally:
            self._stop_proc(proc)


if __name__ == "__main__":
    unittest.main()
