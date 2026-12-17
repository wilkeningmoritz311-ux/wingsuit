"""Tests fuer deutsche/englische Sofortbefehle und sicheres Windows-open."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from freefall_desktop.instant_de import (  # noqa: E402
    is_voice_stop,
    match_instant,
    resolve_windows_open_target,
)


class InstantDeTests(unittest.TestCase):
    def test_german_and_english_scroll(self):
        p = match_instant("Bitte scroll runter 4")
        self.assertIsNotNone(p)
        self.assertEqual(p.commands, ["scroll 640 360 0 480"])
        self.assertEqual(p.scroll_delta, (0, 480))

        p_up = match_instant("etwas hoch scrollen")
        self.assertIsNotNone(p_up)
        self.assertTrue(p_up.commands[0].startswith("scroll 640 360 0 -"))

        p_page = match_instant("halbe seite runter", frame_size=(1280, 1000))
        self.assertIsNotNone(p_page)
        self.assertEqual(p_page.commands, ["scroll 640 500 0 425"])

        p_rep = match_instant("nochmal", last_scroll=(100.0, 0, 360), now=105.0)
        self.assertIsNotNone(p_rep)
        self.assertEqual(p_rep.commands, ["scroll 640 360 0 360"])

        p_half = match_instant("ein bisschen mehr", last_scroll=(100.0, 0, 360), now=105.0)
        self.assertIsNotNone(p_half)
        self.assertEqual(p_half.commands, ["scroll 640 360 0 180"])

        self.assertIsNone(match_instant("nochmal", last_scroll=(100.0, 0, 360), now=125.0))

    def test_tabs_zoom_and_keys(self):
        self.assertEqual(match_instant("nächster tab").commands, ["press control+tab"])
        self.assertEqual(match_instant("vorheriger tab").commands, ["press control+shift+tab"])
        self.assertEqual(match_instant("neuer tab").commands, ["press control+t"])
        self.assertEqual(match_instant("tab schließen").commands, ["press control+w"])
        self.assertEqual(match_instant("zoom rein").commands, ["press control+="])
        self.assertEqual(match_instant("zoom raus").commands, ["press control+-"])
        self.assertEqual(match_instant("drücke Strg+Shift+T").commands, ["press control+shift+t"])
        self.assertEqual(match_instant("drücke Eingabe").commands, ["press return"])
        self.assertEqual(match_instant("press win+e").commands, ["press cmd+e"])

    def test_clicks_require_pointer(self):
        self.assertIsNone(match_instant("klick", pointer=None))
        self.assertEqual(match_instant("klick", pointer=(300, 400)).commands, ["click 300 400"])
        self.assertEqual(match_instant("rechtsklick", pointer=(300, 400)).commands, ["click 300 400 right"])
        self.assertEqual(match_instant("doppelklick", pointer=(300, 400)).commands, ["double 300 400"])

    def test_type_and_multistep_rejection(self):
        p = match_instant('tippe "Hallo Welt, 123"')
        self.assertIsNotNone(p)
        self.assertEqual(p.commands, ['type "Hallo Welt, 123"'])

        # Sichere 2-Schritt-Editor-Kette laeuft lokal ohne LLM
        p_ed = match_instant("Öffne Notepad und schreibe Hallo Welt")
        self.assertIsNotNone(p_ed)
        self.assertEqual(p_ed.commands, ['open "Notepad"', "wait 900", 'type "Hallo Welt"'])

        # Komplexe mehrstufige Aufgaben muessen an den Vision-Planner gehen (None)
        self.assertIsNone(match_instant("Scroll runter und klicke auf Anmelden"))
        self.assertIsNone(match_instant("Schreibe eine Antwort an Anna"))

    def test_web_search_window_snap_and_media(self):
        pg = match_instant("Suche bei Google nach Wetter Berlin")
        self.assertIsNotNone(pg)
        self.assertEqual(pg.commands, ['open "https://www.google.com/search?q=Wetter+Berlin"'])

        py = match_instant("Suche auf YouTube nach Lofi")
        self.assertIsNotNone(py)
        self.assertEqual(py.commands, ['open "https://www.youtube.com/results?search_query=Lofi"'])

        pw = match_instant("Suche bei Wikipedia nach Python")
        self.assertIsNotNone(pw)
        self.assertEqual(pw.commands, ['open "https://de.wikipedia.org/w/index.php?search=Python"'])

        self.assertEqual(match_instant("Fenster links").commands, ["press cmd+left"])
        self.assertEqual(match_instant("Fenster rechts").commands, ["press cmd+right"])
        self.assertEqual(match_instant("lauter").commands, ["press volumeup"])
        self.assertEqual(match_instant("stumm").commands, ["press mute"])
        self.assertEqual(match_instant("Öffne Ordner Downloads").commands, ['open "Downloads"'])

    def test_open_targets_and_security(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            p = match_instant("öffne Downloads")
            self.assertIsNotNone(p)
            self.assertEqual(p.commands, ['open "Downloads"'])

            p_url = match_instant("open github.com")
            self.assertIsNotNone(p_url)
            self.assertEqual(p_url.commands, ['open "github.com"'])

            self.assertEqual(
                resolve_windows_open_target("Downloads", home=home),
                ("startfile", str(home / "Downloads")),
            )
            self.assertEqual(
                resolve_windows_open_target("Notepad", home=home),
                ("popen", ["notepad.exe"]),
            )
            self.assertEqual(
                resolve_windows_open_target("github.com", home=home),
                ("startfile", "https://github.com"),
            )
            # Gefaehrliche Ziele werden blockiert
            self.assertIsNone(resolve_windows_open_target("cmd.exe", home=home))
            self.assertIsNone(resolve_windows_open_target("powershell", home=home))
            self.assertIsNone(resolve_windows_open_target("javascript:alert(1)", home=home))
            self.assertIsNone(resolve_windows_open_target("file:///C:/Windows/System32", home=home))
            self.assertIsNone(resolve_windows_open_target("../secret", home=home))

    def test_voice_stop(self):
        self.assertTrue(is_voice_stop("Stopp"))
        self.assertTrue(is_voice_stop("abbrechen!"))
        self.assertTrue(is_voice_stop("stop please."))
        self.assertFalse(is_voice_stop("stoppe das Video im Browser"))


if __name__ == "__main__":
    unittest.main()
