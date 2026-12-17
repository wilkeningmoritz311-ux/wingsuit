"""Tests fuer Windows OneCore TTS-Helfer & System-Tray-Icon-Pixel."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from freefall_desktop.overlay import (  # noqa: E402
    POPUP_DESPAWN_S,
    _compute_answer_popup_geometry,
    _compute_fade_alpha,
    _compute_feed_corner_geometry,
    _compute_ui_scale,
    _format_feed_entry,
    _hex_to_colorref,
    _match_pointer_action,
    _rounded_rect_points,
)
from freefall_desktop.tray import SystemTray, build_status_icon_bgra  # noqa: E402
from freefall_desktop.win_tts import clean_speech_text, pick_voice_token  # noqa: E402


class WinTtsAndTrayTests(unittest.TestCase):
    def test_clean_speech_text_removes_markdown_and_urls(self):
        raw = "**Ergebnis**: Klicke auf [Einstellungen](https://example.com) oder `Ctrl+S` → fertig!"
        cleaned = clean_speech_text(raw)
        self.assertNotIn("**", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertNotIn("`", cleaned)
        self.assertIn("Einstellungen", cleaned)
        self.assertIn("Ctrl+S", cleaned)

        long_txt = "Wort " * 200
        cut = clean_speech_text(long_txt, max_chars=80)
        self.assertLessEqual(len(cut), 80)
        self.assertTrue(cut.endswith("…"))

    def test_pick_voice_token_prefers_onecore_katja_for_german(self):
        tokens = [
            (r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\Tokens\TTS_MS_EN-US_ZIRA_11.0", "Microsoft Zira Desktop"),
            (r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\Tokens\TTS_MS_DE-DE_HEDDA_11.0", "Microsoft Hedda Desktop"),
            (r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_deDE_HeddaM", "Microsoft Hedda"),
            (r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_deDE_StefanM", "Microsoft Stefan"),
            (r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_deDE_KatjaM", "Microsoft Katja"),
        ]
        self.assertTrue(pick_voice_token(tokens, "de").endswith("KatjaM"))
        self.assertTrue(pick_voice_token(tokens, "en").endswith("ZIRA_11.0"))
        self.assertIsNone(pick_voice_token([], "de"))

    def test_build_status_icon_bgra_dimensions_and_colors(self):
        idle_px = build_status_icon_bgra("idle", size=16)
        live_px = build_status_icon_bgra("live", size=16)
        guide_px = build_status_icon_bgra("guide", size=16)
        self.assertEqual(len(idle_px), 16 * 16 * 4)
        self.assertEqual(len(live_px), 16 * 16 * 4)
        self.assertNotEqual(idle_px, live_px)
        self.assertNotEqual(live_px, guide_px)

    @unittest.skipUnless(os.name == "nt", "Windows Tray Live-Smoke nur unter Windows")
    def test_live_system_tray_start_and_stop(self):
        tray = SystemTray()
        try:
            self.assertGreater(tray._hwnd, 0)
            tray.update_status("guide", "Freefall Test", running=True, overlay_enabled=True, tts_enabled=True)
        finally:
            tray.stop()
        self.assertEqual(tray._hwnd, 0)

    def test_overlay_scale_and_pointer_action(self):
        self.assertAlmostEqual(_compute_ui_scale(1080), 1.0, places=3)
        self.assertAlmostEqual(_compute_ui_scale(1440), 1440 / 1080.0, places=3)
        self.assertAlmostEqual(_compute_ui_scale(2160), 2.0, places=3)
        self.assertEqual(_match_pointer_action('Klick · button "Speichern"'), "click")
        self.assertEqual(_match_pointer_action("Rechtsklick"), "right")
        self.assertEqual(_match_pointer_action("Mittelklick · Link"), "middle")
        self.assertEqual(_match_pointer_action("Doppelklick · Datei"), "double")
        self.assertEqual(_match_pointer_action("Scroll"), "scroll")
        self.assertEqual(_match_pointer_action("Drag"), "drag")
        self.assertEqual(_match_pointer_action("Bewegung"), "move")

    def test_answer_popup_and_feed_corner_geometry_no_overlap(self):
        for work_area, scale in [((0, 0, 1920, 1040), 1.0), ((0, 0, 3840, 2100), 2.0)]:
            px, py, pw, ph = work_area
            aw, ah, ax, ay = _compute_answer_popup_geometry(work_area, 420, 140, scale)
            fw, fh, fx, fy = _compute_feed_corner_geometry(work_area, 300, 160, scale)
            # Antwort-Popup mittig und direkt über Taskbar
            self.assertAlmostEqual(ax + aw / 2, px + pw / 2, delta=2.0)
            self.assertLess(ay + ah, py + ph)
            self.assertGreater(ay, py + ph // 2)
            # Aktionskette unten rechts über Taskbar und ohne Überlappung mit Antwort-Popup
            self.assertLess(fy + fh, py + ph)
            self.assertGreater(fx, px + pw // 2)
            self.assertLessEqual(ax + aw, fx)

    def test_format_feed_entry_filters_noise(self):
        self.assertIsNone(_format_feed_entry("gate", "allow risk=0.00"))
        self.assertIsNone(_format_feed_entry("session", "Session started"))
        self.assertIsNone(_format_feed_entry("config", "Planner: ..."))
        cmd = _format_feed_entry("command", 'open "Notepad"', 1.2)
        self.assertEqual(cmd, ("cmd", ' 1.2s ⌘ open "Notepad"'))
        trn = _format_feed_entry("turn", "turn 2: frame #352 age 100 ms -> nim", 2.0)
        self.assertEqual(trn, ("turn", " 2.0s ◎ turn 2"))
        drw = _format_feed_entry("draw", "arrow 10 20 30 40", 3.5)
        self.assertEqual(drw, ("draw", " 3.5s ✎ arrow 10 20 30 40"))

    def test_hex_to_colorref_and_rounded_rect_points(self):
        self.assertEqual(_hex_to_colorref("#38bdf8"), 0x00F8BD38)
        self.assertEqual(_hex_to_colorref("#12141a"), 0x001A1412)
        pts = _rounded_rect_points(10, 20, 210, 60, 12)
        self.assertEqual(len(pts) % 2, 0)
        self.assertGreaterEqual(len(pts), 16)
        xs = pts[0::2]
        ys = pts[1::2]
        self.assertTrue(all(10.0 <= x <= 210.0 for x in xs))
        self.assertTrue(all(20.0 <= y <= 60.0 for y in ys))
        # Zu großer Radius auf kleiner Box wird sauber begrenzt
        small = _rounded_rect_points(5, 5, 25, 15, 50)
        self.assertTrue(all(5.0 <= x <= 25.0 for x in small[0::2]))
        self.assertTrue(all(5.0 <= y <= 15.0 for y in small[1::2]))

    def test_popup_despawn_and_fade_alpha(self):
        self.assertEqual(POPUP_DESPAWN_S, 20.0)
        self.assertAlmostEqual(_compute_fade_alpha(10.0, 0.88, 0.30), 0.88, places=4)
        self.assertAlmostEqual(_compute_fade_alpha(0.30, 0.88, 0.30), 0.88, places=4)
        self.assertAlmostEqual(_compute_fade_alpha(0.15, 0.88, 0.30), 0.44, places=4)
        self.assertAlmostEqual(_compute_fade_alpha(0.0, 0.88, 0.30), 0.0, places=4)
        self.assertAlmostEqual(_compute_fade_alpha(-1.0, 0.88, 0.30), 0.0, places=4)


if __name__ == "__main__":
    unittest.main()
