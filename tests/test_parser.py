from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from freefall_desktop.parser import (  # noqa: E402
    classify_line,
    parse_confirm_marker,
    parse_pointer_events,
    pointer_label,
)


class ParserTests(unittest.TestCase):
    def test_session_line(self):
        ev = classify_line(
            "[  0.002] freefall 0.2.0 | mode=LIVE | session 20261216-163842-7b709a"
        )
        self.assertEqual(ev["kind"], "session")
        self.assertEqual(ev["mode"], "LIVE")
        self.assertEqual(ev["session"], "20261216-163842-7b709a")

    def test_dry_run_mode(self):
        ev = classify_line(
            "[  0.002] freefall 0.2.0 | mode=dry-run (nothing is injected) | session 20261216-163327-45fd6b"
        )
        self.assertEqual(ev["kind"], "session")
        self.assertIn("dry-run", ev["mode"])

    def test_command_line(self):
        ev = classify_line("[  6.343] cmd 1.1  scroll 640 360 0 100")
        self.assertEqual(ev["kind"], "command")
        self.assertEqual(ev["cid"], "1.1")
        self.assertEqual(ev["command"], "scroll 640 360 0 100")

    def test_scroll_action(self):
        ev = classify_line(
            "[  6.343]   would post: mouse_move(1921.5,1081.5) scroll(1921.5,1081.5 dx=0 dy=-2)"
        )
        self.assertEqual(ev["kind"], "action")
        self.assertTrue(ev["simulated"])
        self.assertEqual(ev["label"], "Scroll")
        self.assertEqual(len(ev["events"]), 2)
        self.assertEqual(ev["events"][0], {"kind": "mouse_move", "x": 1921.5, "y": 1081.5})
        self.assertEqual(
            ev["events"][1],
            {"kind": "scroll", "x": 1921.5, "y": 1081.5, "dx": 0, "dy": -2},
        )

    def test_click_action(self):
        raw = (
            "mouse_move(311.0,364.0) mouse_down(311.0,364.0) left "
            "mouse_up(311.0,364.0) left"
        )
        events = parse_pointer_events(raw)
        self.assertEqual(pointer_label(events), "Klick")
        self.assertEqual(events[1]["button"], "left")

    def test_right_click_and_double_click(self):
        events = parse_pointer_events(
            "mouse_down(10.0,20.0) right mouse_up(10.0,20.0) right"
        )
        self.assertEqual(pointer_label(events), "Rechtsklick")
        events = parse_pointer_events(
            "mouse_move(10.0,20.0) mouse_down(10.0,20.0) left mouse_up(10.0,20.0) left "
            "mouse_down(10.0,20.0) left n=2 mouse_up(10.0,20.0) left n=2"
        )
        self.assertEqual(pointer_label(events), "Doppelklick")
        self.assertEqual(max(e.get("count", 1) for e in events), 2)

    def test_drag_label(self):
        events = parse_pointer_events(
            "mouse_move(1.0,2.0) mouse_down(1.0,2.0) left sleep(50ms) "
            "mouse_drag(5.0,6.0) mouse_drag(9.0,10.0) mouse_up(9.0,10.0) left"
        )
        self.assertEqual(pointer_label(events), "Drag")
        self.assertTrue(any(e["kind"] == "mouse_drag" for e in events))

    def test_key_only_action_has_no_pointer_events(self):
        ev = classify_line(
            "[ 16.521]   posted: key_down(cmd=0x37) flags=0x100000 key_down(e=0x0e) flags=0x100000"
        )
        self.assertEqual(ev["kind"], "action")
        self.assertEqual(ev["events"], [])
        self.assertEqual(ev["label"], "")

    def test_gate_and_result(self):
        gate = classify_line(
            "[ 25.533]   gate: allow risk=0.00 (structured:openai-compatible:x, 11084 ms) | obs=250 net=2176"
        )
        self.assertEqual(gate["kind"], "gate")
        self.assertEqual(gate["decision"], "allow")
        result = classify_line(
            "[ 33.562] result: done after 1 turn(s), 2 command(s): summary"
        )
        self.assertEqual(result["kind"], "result")
        self.assertEqual(result["status"], "done")

    def test_confirm_marker(self):
        prompt = parse_confirm_marker(
            '@@FREEFALL_CONFIRM@@ {"prompt": "[confirm] press return (the focused element is unknown). Run it? [y/N]"}'
        )
        self.assertEqual(
            prompt, "[confirm] press return (the focused element is unknown). Run it? [y/N]"
        )
        self.assertIsNone(parse_confirm_marker("irgendeine normale Zeile"))
        self.assertIsNone(parse_confirm_marker(""))
        self.assertEqual(parse_confirm_marker("@@FREEFALL_CONFIRM@@ "), "Bestätigung angefordert")
        self.assertEqual(
            parse_confirm_marker("@@FREEFALL_CONFIRM@@ kein json"), "kein json"
        )

    def test_log_line_and_noise(self):
        log = classify_line("log: runs\\20261216-163327-45fd6b.jsonl")
        self.assertEqual(log["kind"], "log")
        self.assertIsNone(log["t"])
        self.assertEqual(log["path"], "runs\\20261216-163327-45fd6b.jsonl")
        err = classify_line("error: something broke")
        self.assertEqual(err["kind"], "error")
        stop = classify_line("stopped (Ctrl+C); held keys released")
        self.assertEqual(stop["kind"], "info")
        self.assertIsNone(stop["t"])
        self.assertIsNone(classify_line(""))
        self.assertIsNone(classify_line("Per-action clocks (ms): ..."))
        self.assertIsNone(classify_line("1.1    scroll 640 360 0 100   295 2772 3084"))


if __name__ == "__main__":
    unittest.main()
