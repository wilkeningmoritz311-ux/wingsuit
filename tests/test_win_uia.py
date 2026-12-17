"""Tests fuer Windows UI Automation Mapping, Datenschutz-Filter & Live-Smoke."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from freefall_desktop.win_uia import (  # noqa: E402
    WinUIAScanner,
    build_element_table_payload,
    build_focused_element_dict,
    map_control_type,
    map_screen_rect_to_frame,
)


class WinUiaTests(unittest.TestCase):
    def test_control_type_and_rect_mapping(self):
        self.assertEqual(map_control_type(50000), "button")
        self.assertEqual(map_control_type(50004), "field")
        self.assertEqual(map_control_type(50003), "combobox")
        self.assertEqual(map_control_type(50030), "document")
        self.assertEqual(map_control_type(99999), "group")

        # 3840x2160 Display -> 1280x720 Frame (Faktor 1/3)
        rect = map_screen_rect_to_frame(
            (300, 150, 600, 240),
            (0.0, 0.0, 3840.0, 2160.0),
            (1280, 720),
        )
        self.assertEqual(rect, (100, 50, 100, 30))

        # Ausserhalb des Frames / leeres Rechteck -> None
        self.assertIsNone(
            map_screen_rect_to_frame((5000, 100, 5200, 200), (0.0, 0.0, 3840.0, 2160.0), (1280, 720))
        )
        self.assertIsNone(
            map_screen_rect_to_frame((100, 100, 100, 200), (0.0, 0.0, 3840.0, 2160.0), (1280, 720))
        )

    def test_build_table_filters_passwords_offscreen_and_orders_actionable_first(self):
        nodes = [
            # Statischer Text zuerst in Eingabeliste
            {
                "control_type": 50020,
                "name": "Titel",
                "enabled": True,
                "is_password": False,
                "is_offscreen": False,
                "rect": (60, 60, 360, 120),
            },
            # Passwortfeld -> darf NIE in Element-Tabelle landen
            {
                "control_type": 50004,
                "name": "Passwort",
                "enabled": True,
                "is_password": True,
                "is_offscreen": False,
                "rect": (60, 150, 360, 210),
            },
            # Offscreen-Button -> raus
            {
                "control_type": 50000,
                "name": "Versteckt",
                "enabled": True,
                "is_password": False,
                "is_offscreen": True,
                "rect": (60, 240, 360, 300),
            },
            # Aktivierter Button -> kommt vor Text
            {
                "control_type": 50000,
                "name": "Speichern",
                "automation_id": "btnSave",
                "help_text": "Speichern",
                "enabled": True,
                "is_password": False,
                "is_offscreen": False,
                "rect": (300, 300, 600, 390),
            },
            # Vollbild-Container -> raus
            {
                "control_type": 50032,
                "name": "Hauptfenster",
                "enabled": True,
                "is_password": False,
                "is_offscreen": False,
                "rect": (0, 0, 3840, 2160),
            },
        ]
        payload = build_element_table_payload(
            nodes,
            table_id="t-1",
            frame_seq=7,
            display_rect=(0.0, 0.0, 3840.0, 2160.0),
            frame_size=(1280, 720),
            max_elements=10,
        )
        self.assertEqual(payload["table"], "t-1")
        self.assertEqual(payload["frame_seq"], 7)
        self.assertEqual(payload["frame"], [1280, 720])
        self.assertFalse(payload["truncated"])
        els = payload["elements"]
        self.assertEqual(len(els), 2)
        self.assertEqual(els[0]["n"], 1)
        self.assertEqual(els[0]["role"], "button")
        self.assertEqual(els[0]["title"], "Speichern")
        self.assertEqual(els[1]["n"], 2)
        self.assertEqual(els[1]["role"], "text")

    def test_focused_password_masks_title(self):
        foc = build_focused_element_dict(
            {
                "control_type": 50004,
                "name": "Geheimes Feld",
                "is_password": True,
                "enabled": True,
                "rect": (300, 300, 600, 360),
            },
            display_rect=(0.0, 0.0, 3840.0, 2160.0),
            frame_size=(1280, 720),
        )
        self.assertIsNotNone(foc)
        self.assertEqual(foc["role"], "field")
        self.assertEqual(foc["title"], "password")
        self.assertNotIn("value", foc)

        # Nicht-Passwort-Combobox behaelt ihren Wert; Passwort-Feld mit value wird verworfen
        payload = build_element_table_payload(
            [
                {
                    "control_type": 50003,
                    "name": "Dateiname:",
                    "value": "Unbenannt.txt",
                    "enabled": True,
                    "is_password": False,
                    "is_offscreen": False,
                    "rect": (300, 300, 900, 360),
                },
                {
                    "control_type": 50004,
                    "name": "Pin",
                    "value": "geheim123",
                    "enabled": True,
                    "is_password": True,
                    "is_offscreen": False,
                    "rect": (300, 400, 900, 460),
                },
            ],
            table_id="t-val",
            frame_seq=2,
            display_rect=(0.0, 0.0, 3840.0, 2160.0),
            frame_size=(1280, 720),
        )
        self.assertEqual(len(payload["elements"]), 1)
        self.assertEqual(payload["elements"][0]["value"], "Unbenannt.txt")

    @unittest.skipUnless(os.name == "nt", "Windows UIA Live-Smoke nur unter Windows")
    def test_live_windows_uia_smoke(self):
        scanner = WinUIAScanner()
        try:
            self.assertTrue(scanner.available)
            tbl, _foc = scanner.scan_foreground((0.0, 0.0, 3840.0, 2160.0), (1280, 720), 1)
            # Mindestens das aktuelle Vordergrundfenster liefert typischerweise Elemente
            if tbl is not None:
                self.assertIn("elements", tbl)
                self.assertEqual(tbl["frame"], [1280, 720])
        finally:
            scanner.close()


if __name__ == "__main__":
    unittest.main()
