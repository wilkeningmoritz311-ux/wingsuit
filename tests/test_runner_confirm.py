"""Tests fuer Rueckfragen (Safety-Gate-Bestaetigungen) im FreefallRunner.

Nutzt einen Fake-Prozess statt echtem freefall: Marker-Zeile aus stdout ->
`confirm` in /api/state + Event, `answer_confirm` schreibt confirm y/n auf
stdin, Stop/Abschluss leert die offene Rueckfrage.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from freefall_desktop.config import Settings  # noqa: E402
from freefall_desktop.parser import CONFIRM_MARKER  # noqa: E402
from freefall_desktop.runner import FreefallRunner, OverlayClient  # noqa: E402


class _FakeStdin(io.StringIO):
    def __init__(self) -> None:
        super().__init__()
        self.flushed = False

    def flush(self) -> None:
        super().flush()
        self.flushed = True


class _FakeProc:
    def __init__(self) -> None:
        self.stdin = _FakeStdin()
        self.pid = 4242

    def poll(self) -> None:
        return None


def _marker(prompt: str) -> str:
    return "\n" + CONFIRM_MARKER + " " + json.dumps({"prompt": prompt}, ensure_ascii=False) + "\n"


class RunnerConfirmTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        settings = Settings(data_dir=Path(self._tmp.name), bypass_permissions=False)
        self.runner = FreefallRunner(settings, OverlayClient())

    def tearDown(self) -> None:
        self.runner.overlay.close()
        self._tmp.cleanup()

    def _mark_running(self) -> _FakeProc:
        proc = _FakeProc()
        self.runner._task = {
            "id": "t1",
            "text": "test",
            "mode": "live",
            "started_at": time.time(),
            "elapsed_ms": 0,
            "session": None,
            "log_file": None,
            "pid": proc.pid,
            "exit_code": None,
            "finished_at": None,
        }
        self.runner._status = "running"
        self.runner._proc = proc
        return proc

    def test_marker_sets_pending_and_yes_answer(self) -> None:
        proc = self._mark_running()
        prompt = "[confirm] press return (the focused element is unknown). Run it? [y/N]"
        self.runner._handle_output_line("\n")
        self.assertIsNone(self.runner.snapshot()["confirm"])
        self.runner._handle_output_line(_marker(prompt))

        snap = self.runner.snapshot()
        self.assertEqual(snap["confirm"]["prompt"], prompt)
        confirm_events = [e for e in snap["events"] if e["kind"] == "confirm"]
        self.assertEqual(len(confirm_events), 1)
        self.assertEqual(confirm_events[0]["text"], prompt)

        self.assertTrue(self.runner.answer_confirm(True))
        self.assertIn("confirm y\n", proc.stdin.getvalue())
        self.assertTrue(proc.stdin.flushed)
        self.assertIsNone(self.runner.snapshot()["confirm"])

        # Ohne offene Rueckfrage wird keine zweite Antwort gesendet.
        self.assertFalse(self.runner.answer_confirm(False))
        self.assertEqual(proc.stdin.getvalue(), "confirm y\n")

    def test_no_answer(self) -> None:
        proc = self._mark_running()
        self.runner._handle_output_line(_marker("Allow?"))
        self.assertTrue(self.runner.answer_confirm(False))
        self.assertEqual(proc.stdin.getvalue(), "confirm n\n")
        self.assertIsNone(self.runner.snapshot()["confirm"])

    def test_marker_ignored_when_idle(self) -> None:
        self.runner._handle_output_line(_marker("Allow?"))
        self.assertIsNone(self.runner.snapshot()["confirm"])
        self.assertFalse(self.runner.answer_confirm(True))

    def test_finish_clears_pending(self) -> None:
        self._mark_running()
        self.runner._handle_output_line(_marker("Allow?"))
        self.assertIsNotNone(self.runner.snapshot()["confirm"])
        self.runner._finish_task("t1", 1)
        snap = self.runner.snapshot()
        self.assertIsNone(snap["confirm"])
        self.assertEqual(snap["status"], "idle")


if __name__ == "__main__":
    unittest.main()
