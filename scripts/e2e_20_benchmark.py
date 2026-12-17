"""20 verschiedene mehrstufige Live- & Guide-Testcases fuer Freefall Desktop.

Nutzung:
  python scripts/e2e_20_benchmark.py --list
  python scripts/e2e_20_benchmark.py --ids 1,2,4
  python scripts/e2e_20_benchmark.py --all --json-out data/e2e_20_report.json

Alle Dateisystem-Tests laufen isoliert in %TEMP%\\freefall_e2e_bench,
alle Web-Tests gegen einen eingebetteten lokalen HTTP-Server (keine Cookie-Banner/CAPTCHAs).
"""

from __future__ import annotations

import argparse
import ctypes
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from ctypes import wintypes
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from freefall_desktop.freefall_worker import (  # noqa: E402
    WinFrontApp,
    _clipboard_get_text,
    _clipboard_set_text,
)
from freefall_desktop.win_uia import WinUIAScanner  # noqa: E402

_FRONT = WinFrontApp()

DEFAULT_API = "http://127.0.0.1:8770"
SANDBOX = Path(tempfile.gettempdir()) / "freefall_e2e_bench"


# --------------------------------------------------------------------------- #
# Eingebetteter lokaler Test-Webserver fuer deterministische Browser-Cases    #
# --------------------------------------------------------------------------- #

_FORM_HTML = """<!doctype html>
<html lang="de"><head><meta charset="utf-8"><title>Freefall Testformular</title>
<style>
body{font-family:Segoe UI,sans-serif;max-width:560px;margin:48px auto;padding:24px;background:#f8fafc;color:#0f172a}
h1{font-size:24px;margin-bottom:20px}
label{display:block;margin:14px 0 6px;font-weight:600}
input[type=text],input[type=email]{width:100%;padding:12px;font-size:16px;border:2px solid #94a3b8;border-radius:8px;box-sizing:border-box}
.chk{display:flex;align-items:center;gap:10px;margin:18px 0;font-size:16px}
.chk input{width:22px;height:22px}
button{padding:12px 24px;font-size:16px;background:#2563eb;color:#fff;border:none;border-radius:8px;cursor:pointer}
#status{margin-top:18px;font-weight:700;color:#15803d}
</style></head><body>
<h1>Freefall Testformular</h1>
<form id="f">
  <label for="name">Name</label>
  <input id="name" name="name" type="text" placeholder="Dein Name" autocomplete="off">
  <label for="email">E-Mail</label>
  <input id="email" name="email" type="email" placeholder="name@example.com" autocomplete="off">
  <label class="chk"><input id="agree" name="agree" type="checkbox"> Zustimmen</label>
  <button type="submit" id="submitBtn">Absenden</button>
</form>
<div id="status"></div>
<script>
document.getElementById('f').addEventListener('submit', async (e) => {
  e.preventDefault();
  const payload = {
    name: document.getElementById('name').value.trim(),
    email: document.getElementById('email').value.trim(),
    agree: document.getElementById('agree').checked
  };
  await fetch('/ack/form', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
  document.getElementById('status').textContent = 'GESENDET: ' + payload.name + ' / ' + payload.email;
});
</script></body></html>"""

_SEARCH_HTML = """<!doctype html>
<html lang="de"><head><meta charset="utf-8"><title>Freefall Projektverzeichnis</title>
<style>
body{font-family:Segoe UI,sans-serif;max-width:640px;margin:40px auto;padding:24px;background:#f8fafc;color:#0f172a}
input{width:100%;padding:12px;font-size:16px;border:2px solid #94a3b8;border-radius:8px;margin-bottom:16px;box-sizing:border-box}
.item{display:block;width:100%;text-align:left;padding:12px 16px;margin:6px 0;background:#fff;border:1px solid #cbd5e1;border-radius:8px;font-size:16px;cursor:pointer}
.item:hover{background:#eff6ff;border-color:#3b82f6}
#detail{margin-top:20px;padding:18px;background:#dcfce7;border:2px solid #16a34a;border-radius:10px;font-size:20px;font-weight:700;display:none}
</style></head><body>
<h1>Projektverzeichnis</h1>
<label for="q">Projekte durchsuchen</label>
<input id="q" type="text" placeholder="Projektname eingeben..." autocomplete="off">
<div id="list"></div>
<div id="detail"></div>
<script>
const items = [
  ['Projekt Apollo', 'APOLLO-1101'], ['Projekt Borealis', 'BOREALIS-2204'],
  ['Projekt Cetus', 'CETUS-3310'], ['Projekt Draco', 'DRACO-4402'],
  ['Projekt Eridanus', 'ERIDANUS-5519'], ['Projekt Fornax', 'FORNAX-6620'],
  ['Projekt Gemini', 'GEMINI-7731'], ['Projekt Helios', 'HELIOS-9021'],
  ['Projekt Icarus', 'ICARUS-8842'], ['Projekt Juno', 'JUNO-9915'],
  ['Projekt Lyra', 'LYRA-1024'], ['Projekt Orion', 'ORION-2048']
];
const list = document.getElementById('list');
const detail = document.getElementById('detail');
function render(q){
  list.innerHTML = '';
  const low = (q||'').toLowerCase();
  for(const [name, code] of items){
    if(low && !name.toLowerCase().includes(low)) continue;
    const b = document.createElement('button');
    b.className = 'item';
    b.textContent = name;
    b.onclick = () => {
      detail.style.display = 'block';
      detail.textContent = name + ' — Bestätigungscode: ' + code;
      fetch('/ack/search', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name, code})});
    };
    list.appendChild(b);
  }
}
document.getElementById('q').addEventListener('input', e => render(e.target.value));
render('');
</script></body></html>"""

_SCROLL_HTML = """<!doctype html>
<html lang="de"><head><meta charset="utf-8"><title>Freefall Scroll-Test</title>
<style>
body{font-family:Segoe UI,sans-serif;max-width:680px;margin:30px auto;padding:24px;background:#f8fafc;color:#0f172a}
.block{height:260px;margin:20px 0;padding:20px;background:#e2e8f0;border-radius:10px;font-size:20px}
button{padding:16px 28px;font-size:20px;background:#16a34a;color:#fff;border:none;border-radius:10px;cursor:pointer;margin:30px 0}
#done{font-size:22px;font-weight:700;color:#15803d}
</style></head><body>
<h1>Langes Dokument — Bitte ganz nach unten scrollen</h1>
""" + "\n".join(f'<div class="block">Abschnitt {i} — weiter nach unten scrollen …</div>' for i in range(1, 13)) + """
<button id="confirmBtn" onclick="confirmScroll()">Aufgabe bestätigen</button>
<div id="done"></div>
<script>
async function confirmScroll(){
  await fetch('/ack/scroll', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({ok:true})});
  document.getElementById('done').textContent = 'BESTÄTIGT!';
}
</script></body></html>"""

_WIZARD_HTML = """<!doctype html>
<html lang="de"><head><meta charset="utf-8"><title>Freefall 3-Schritte-Assistent</title>
<style>
body{font-family:Segoe UI,sans-serif;max-width:560px;margin:48px auto;padding:24px;background:#f8fafc;color:#0f172a}
.step{display:none;background:#fff;padding:24px;border:1px solid #cbd5e1;border-radius:12px}
.step.active{display:block}
input[type=text]{width:100%;padding:12px;font-size:16px;border:2px solid #94a3b8;border-radius:8px;margin:12px 0;box-sizing:border-box}
label.opt{display:flex;align-items:center;gap:10px;padding:12px;margin:10px 0;border:1px solid #cbd5e1;border-radius:8px;font-size:16px;cursor:pointer}
button{margin-top:16px;padding:12px 24px;font-size:16px;background:#2563eb;color:#fff;border:none;border-radius:8px;cursor:pointer}
#wizDone{margin-top:18px;font-size:20px;font-weight:700;color:#15803d}
</style></head><body>
<h1>3-Schritte-Assistent</h1>
<div id="s1" class="step active">
  <h2>Schritt 1 von 3: Teamname</h2>
  <label for="team">Teamname</label>
  <input id="team" type="text" placeholder="Teamname eingeben" autocomplete="off">
  <button id="next1" onclick="go(2)">Weiter</button>
</div>
<div id="s2" class="step">
  <h2>Schritt 2 von 3: Modus wählen</h2>
  <label class="opt"><input type="radio" name="mode" value="standard" checked> Standard-Modus</label>
  <label class="opt"><input type="radio" name="mode" value="turbo"> Turbo-Modus</label>
  <label class="opt"><input type="radio" name="mode" value="eco"> Eco-Modus</label>
  <button id="next2" onclick="go(3)">Weiter</button>
</div>
<div id="s3" class="step">
  <h2>Schritt 3 von 3: Bestätigung</h2>
  <p id="summary"></p>
  <button id="finishBtn" onclick="finishWiz()">Fertigstellen</button>
  <div id="wizDone"></div>
</div>
<script>
function go(n){
  document.querySelectorAll('.step').forEach(el => el.classList.remove('active'));
  document.getElementById('s'+n).classList.add('active');
  if(n===3){
    const team = document.getElementById('team').value.trim();
    const mode = (document.querySelector('input[name=mode]:checked')||{}).value || '';
    document.getElementById('summary').textContent = 'Team: ' + team + ' | Modus: ' + mode;
  }
}
async function finishWiz(){
  const team = document.getElementById('team').value.trim();
  const mode = (document.querySelector('input[name=mode]:checked')||{}).value || '';
  await fetch('/ack/wizard', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({team, mode})});
  document.getElementById('wizDone').textContent = 'FERTIG: ' + team + ' (' + mode + ')';
}
</script></body></html>"""


class FixtureServer:
    """Leichtgewichtiger lokaler HTTP-Server fuer Browser-Testcases."""

    def __init__(self) -> None:
        self.acks: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def reset_acks(self) -> None:
        with self._lock:
            self.acks.clear()

    def get_acks(self, key: str) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.acks.get(key, []))

    def start(self) -> str:
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                pages = {
                    "/form": _FORM_HTML,
                    "/search": _SEARCH_HTML,
                    "/scroll": _SCROLL_HTML,
                    "/wizard": _WIZARD_HTML,
                }
                path = urllib.parse.urlsplit(self.path).path
                body = pages.get(path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                data = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                path = urllib.parse.urlsplit(self.path).path
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8", errors="replace"))
                except Exception:
                    payload = {"raw": raw.decode("utf-8", errors="replace")}
                if path.startswith("/ack/"):
                    key = path.split("/ack/", 1)[1]
                    with parent._lock:
                        parent.acks.setdefault(key, []).append(payload)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name="e2e-fixture-http")
        self._thread.start()
        return f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass


# --------------------------------------------------------------------------- #
# Windows-Hilfsfunktionen fuer Setup, Verifikation & Cleanup                  #
# --------------------------------------------------------------------------- #

def _clear_notepad_tabstate() -> None:
    """Leert den Crash-Recovery-TabState von Windows-11-Notepad, damit Testcases keine alten Tabs erben."""
    local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    pkgs = local_app / "Packages"
    if not pkgs.exists():
        return
    for pkg in pkgs.glob("Microsoft.WindowsNotepad_*"):
        tab_dir = pkg / "LocalState" / "TabState"
        if tab_dir.is_dir():
            for f in tab_dir.iterdir():
                try:
                    if f.is_file():
                        f.unlink()
                except Exception:
                    pass


def _kill_proc(*names: str) -> None:
    killed_notepad = False
    for name in names:
        subprocess.run(["taskkill", "/IM", name, "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if name.lower() == "notepad.exe":
            killed_notepad = True
    if killed_notepad:
        time.sleep(0.25)
        _clear_notepad_tabstate()


def _activate_any(*exe_names: str, timeout_s: float = 3.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        for exe in exe_names:
            if _FRONT.activate_exe(exe):
                time.sleep(0.35)
                return True
        time.sleep(0.1)
    return False


def _open_notepad_file(path: Path) -> None:
    subprocess.Popen(["notepad.exe", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _activate_any("Notepad.exe", timeout_s=3.5)
    time.sleep(0.3)


def _open_calc() -> None:
    os.startfile("calc.exe")  # type: ignore[attr-defined]
    _activate_any("CalculatorApp.exe", timeout_s=3.5)
    time.sleep(0.3)


def _open_browser_url(url: str) -> None:
    os.startfile(url)  # type: ignore[attr-defined]
    _activate_any("chrome.exe", "msedge.exe", "firefox.exe", timeout_s=3.5)
    time.sleep(0.7)


def _close_fixture_browser_tabs() -> None:
    # Schliesst Test-Tabs im Browser nicht blind, da User-Tabs offen sein koennen;
    # stattdessen reicht Fokus-Reset oder gezieltes Schliessen eigener Fenster.
    pass


def _find_visible_window_rects(exe_names: set[str], title_substr: str = "") -> list[tuple[str, str, tuple[int, int, int, int]]]:
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
    found: list[tuple[str, str, tuple[int, int, int, int]]] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _pname(pid: int) -> str:
        h = k32.OpenProcess(0x1000, False, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            sz = wintypes.DWORD(len(buf))
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
                return Path(buf.value).name.lower()
        finally:
            k32.CloseHandle(h)
        return ""

    def _cb(hwnd, _lp):
        if not u32.IsWindowVisible(hwnd):
            return True
        cloaked = wintypes.DWORD(0)
        if dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), 4) == 0 and cloaked.value:
            return True
        tlen = u32.GetWindowTextLengthW(hwnd)
        if tlen <= 0:
            return True
        tbuf = ctypes.create_unicode_buffer(min(tlen + 1, 256))
        u32.GetWindowTextW(hwnd, tbuf, len(tbuf))
        title = tbuf.value.strip()
        pid = wintypes.DWORD(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pname = _pname(int(pid.value)) if pid.value else ""
        if exe_names and pname not in exe_names:
            return True
        if title_substr and title_substr.lower() not in title.lower():
            return True
        rect = wintypes.RECT()
        u32.GetWindowRect(hwnd, ctypes.byref(rect))
        found.append((pname, title, (rect.left, rect.top, rect.right, rect.bottom)))
        return True

    u32.EnumWindows(WNDENUMPROC(_cb), 0)
    return found


def _read_calc_display_texts() -> list[str]:
    uia = WinUIAScanner()
    payload, _ = uia.scan_foreground((0.0, 0.0, 3840.0, 2160.0), (1280, 720), 1, 1.5)
    if not payload:
        return []
    out = []
    for el in payload.get("elements", []):
        t = str(el.get("title") or "")
        if any(k in t for k in ("Anzeige", "Ausdruck", "Display", "Expression")):
            out.append(t)
    return out


def _events_of(state: dict[str, Any], *kinds: str) -> list[dict[str, Any]]:
    return [e for e in state.get("events", []) if e.get("kind") in kinds]


def _summary_text(state: dict[str, Any]) -> str:
    parts = [str(state.get("last_answer") or "")]
    for e in _events_of(state, "result", "finished", "answer", "say", "command"):
        parts.append(str(e.get("text") or ""))
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# Testcase-Definitionen (20 mehrstufige Cases ueber 7 Kategorien)             #
# --------------------------------------------------------------------------- #

@dataclass
class TestCase:
    tc_id: int
    code: str
    category: str
    title: str
    mode: str  # "live" | "guide"
    prompt_fn: Callable[[str], str]
    verify_fn: Callable[[dict[str, Any], FixtureServer], tuple[bool, str]]
    setup_fn: Callable[[FixtureServer, str], None] | None = None
    cleanup_fn: Callable[[], None] | None = None
    timeout_s: float = 95.0


def build_testcases() -> list[TestCase]:
    def _clean_sandbox_file(name: str) -> Path:
        SANDBOX.mkdir(parents=True, exist_ok=True)
        p = SANDBOX / name
        if p.exists():
            p.unlink()
        return p

    def _verify_calc_result(st: dict[str, Any], pattern: str) -> tuple[bool, str]:
        _FRONT.activate_exe("CalculatorApp.exe")
        time.sleep(0.15)
        disp = _read_calc_display_texts()
        ok = (st.get("task") or {}).get("exit_code") == 0 and any(re.search(pattern, d) for d in disp)
        return ok, f"exit={(st.get('task') or {}).get('exit_code')}, calc={disp}"

    # --- Kategorie A: Rechner / UWP & VK-Typing ---
    tc01 = TestCase(
        tc_id=1,
        code="TC01",
        category="Rechner/UWP",
        title="Große Addition (>10 Zeichen Math-Expression)",
        mode="live",
        prompt_fn=lambda _u: "Öffne den Taschenrechner, rechne 12500 plus 37500 und nenne das Ergebnis.",
        setup_fn=lambda _s, _u: _kill_proc("CalculatorApp.exe"),
        verify_fn=lambda st, _s: _verify_calc_result(st, r"(?:lautet|is)\s+50[.,]?000\b"),
        cleanup_fn=lambda: _kill_proc("CalculatorApp.exe"),
    )

    tc02 = TestCase(
        tc_id=2,
        code="TC02",
        category="Rechner/UWP",
        title="Multiplikation mit Shift-Operator (* und =)",
        mode="live",
        prompt_fn=lambda _u: "Öffne den Taschenrechner, berechne 137 mal 42 und schließe ab sobald das Ergebnis sichtbar ist.",
        setup_fn=lambda _s, _u: _kill_proc("CalculatorApp.exe"),
        verify_fn=lambda st, _s: _verify_calc_result(st, r"(?:lautet|is)\s+5[.,]?754\b"),
        cleanup_fn=lambda: _kill_proc("CalculatorApp.exe"),
    )

    tc03 = TestCase(
        tc_id=3,
        code="TC03",
        category="Rechner/UWP",
        title="Zweistufige Kettenrechnung (144 / 12 - 5 = 7)",
        mode="live",
        prompt_fn=lambda _u: "Öffne den Taschenrechner, berechne zuerst 144 geteilt durch 12, ziehe danach 5 ab und nenne das Endergebnis.",
        setup_fn=lambda _s, _u: _kill_proc("CalculatorApp.exe"),
        verify_fn=lambda st, _s: _verify_calc_result(st, r"(?:lautet|is)\s+7\b"),
        cleanup_fn=lambda: _kill_proc("CalculatorApp.exe"),
    )

    # --- Kategorie B: Notepad & Dateisystem ---
    tc04_path = SANDBOX / "tc04_notiz.txt"
    tc04 = TestCase(
        tc_id=4,
        code="TC04",
        category="Notepad/Datei",
        title="Notepad öffnen, Text schreiben & unter Zielpfad speichern",
        mode="live",
        prompt_fn=lambda _u: f'Öffne Notepad, schreibe "Hallo Freefall Benchmark" und speichere die Datei unter {tc04_path}.',
        setup_fn=lambda _s, _u: (_kill_proc("Notepad.exe"), _clean_sandbox_file("tc04_notiz.txt")),
        verify_fn=lambda st, _s: (
            tc04_path.exists() and "Hallo Freefall Benchmark" in tc04_path.read_text(encoding="utf-8", errors="replace"),
            f"exists={tc04_path.exists()}, content={tc04_path.read_text(encoding='utf-8', errors='replace')[:80]!r}" if tc04_path.exists() else "Datei nicht erstellt",
        ),
        cleanup_fn=lambda: _kill_proc("Notepad.exe"),
    )

    tc05_path = SANDBOX / "tc05_umlaute.txt"
    tc05 = TestCase(
        tc_id=5,
        code="TC05",
        category="Notepad/Datei",
        title="Mehrzeilige Umlaute & ß schreiben und speichern",
        mode="live",
        prompt_fn=lambda _u: (
            f'Öffne Notepad, schreibe genau drei Zeilen untereinander: "Äpfel", "Öl", "Größe 42" '
            f"und speichere die Datei unter {tc05_path}."
        ),
        setup_fn=lambda _s, _u: (_kill_proc("Notepad.exe"), _clean_sandbox_file("tc05_umlaute.txt")),
        verify_fn=lambda st, _s: (
            tc05_path.exists()
            and all(w in tc05_path.read_text(encoding="utf-8", errors="replace") for w in ("Äpfel", "Öl", "Größe 42"))
            and len([ln for ln in tc05_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]) >= 3,
            f"exists={tc05_path.exists()}, content={tc05_path.read_text(encoding='utf-8', errors='replace')[:100]!r}" if tc05_path.exists() else "Datei nicht erstellt",
        ),
        cleanup_fn=lambda: _kill_proc("Notepad.exe"),
    )

    tc06_path = SANDBOX / "tc06_append.txt"

    def _setup_tc06(_s, _u):
        _kill_proc("Notepad.exe")
        SANDBOX.mkdir(parents=True, exist_ok=True)
        tc06_path.write_text("Startzeile", encoding="utf-8")
        _open_notepad_file(tc06_path)

    tc06 = TestCase(
        tc_id=6,
        code="TC06",
        category="Notepad/Datei",
        title="Bestehende Datei ergänzen (neue Zeile am Ende) & speichern",
        mode="live",
        prompt_fn=lambda _u: 'Füge im geöffneten Notepad-Dokument in einer neuen Zeile am Ende "Zweite Zeile OK" hinzu und speichere mit Strg+S.',
        setup_fn=_setup_tc06,
        verify_fn=lambda st, _s: (
            tc06_path.exists()
            and "Startzeile" in tc06_path.read_text(encoding="utf-8", errors="replace")
            and "Zweite Zeile OK" in tc06_path.read_text(encoding="utf-8", errors="replace"),
            f"content={tc06_path.read_text(encoding='utf-8', errors='replace')[:120]!r}",
        ),
        cleanup_fn=lambda: _kill_proc("Notepad.exe"),
    )

    tc07_path = SANDBOX / "tc07_replace.txt"

    def _setup_tc07(_s, _u):
        _kill_proc("Notepad.exe")
        SANDBOX.mkdir(parents=True, exist_ok=True)
        tc07_path.write_text("Das Projekt heisst BETA und BETA laeuft.", encoding="utf-8")
        _open_notepad_file(tc07_path)

    tc07 = TestCase(
        tc_id=7,
        code="TC07",
        category="Notepad/Datei",
        title="Suchen & Ersetzen (Strg+H, Alle ersetzen) und speichern",
        mode="live",
        prompt_fn=lambda _u: 'Ersetze im geöffneten Notepad-Dokument alle Vorkommen von "BETA" durch "SKYDIVE" und speichere die Datei.',
        setup_fn=_setup_tc07,
        verify_fn=lambda st, _s: (
            tc07_path.exists()
            and tc07_path.read_text(encoding="utf-8", errors="replace").count("SKYDIVE") == 2
            and "BETA" not in tc07_path.read_text(encoding="utf-8", errors="replace"),
            f"content={tc07_path.read_text(encoding='utf-8', errors='replace')[:120]!r}",
        ),
        cleanup_fn=lambda: _kill_proc("Notepad.exe"),
    )

    # --- Kategorie C: Cross-App & Zwischenablage ---
    tc08_path = SANDBOX / "tc08_ergebnis.txt"
    tc08 = TestCase(
        tc_id=8,
        code="TC08",
        category="Cross-App",
        title="Rechner (256 * 8) -> Ergebnis in Notepad speichern",
        mode="live",
        prompt_fn=lambda _u: (
            f"Öffne den Taschenrechner, rechne 256 mal 8, öffne danach Notepad, "
            f"schreibe das Ergebnis dort hinein und speichere es unter {tc08_path}."
        ),
        setup_fn=lambda _s, _u: (_kill_proc("CalculatorApp.exe", "Notepad.exe"), _clean_sandbox_file("tc08_ergebnis.txt")),
        verify_fn=lambda st, _s: (
            tc08_path.exists()
            and bool(re.search(r"2[.,]?048", tc08_path.read_text(encoding="utf-8", errors="replace"))),
            f"exists={tc08_path.exists()}, content={tc08_path.read_text(encoding='utf-8', errors='replace')[:80]!r}" if tc08_path.exists() else "Datei nicht erstellt",
        ),
        cleanup_fn=lambda: _kill_proc("CalculatorApp.exe", "Notepad.exe"),
        timeout_s=110.0,
    )

    tc09_path = SANDBOX / "tc09_quelle.txt"

    def _setup_tc09(_s, _u):
        _kill_proc("Notepad.exe")
        SANDBOX.mkdir(parents=True, exist_ok=True)
        tc09_path.write_text("GEHEIMCODE-7749", encoding="utf-8")
        _clipboard_set_text("VORHER_LEER")
        _open_notepad_file(tc09_path)

    tc09 = TestCase(
        tc_id=9,
        code="TC09",
        category="Cross-App",
        title="Text aus Notepad markieren & in Zwischenablage kopieren",
        mode="live",
        prompt_fn=lambda _u: "Markiere den gesamten Text im geöffneten Notepad-Dokument, kopiere ihn in die Zwischenablage und beende die Aufgabe.",
        setup_fn=_setup_tc09,
        verify_fn=lambda st, _s: (
            "GEHEIMCODE-7749" in str(_clipboard_get_text() or ""),
            f"clipboard={(_clipboard_get_text() or '')[:60]!r}",
        ),
        cleanup_fn=lambda: _kill_proc("Notepad.exe"),
    )

    tc10 = TestCase(
        tc_id=10,
        code="TC10",
        category="Cross-App/Web",
        title="Web-Formular ausfüllen (Name, E-Mail mit @, Checkbox, Absenden)",
        mode="live",
        prompt_fn=lambda base: (
            f'Öffne {base}/form, trage bei Name "Alex Test" und bei E-Mail "alex@example.com" ein, '
            f'aktiviere die Checkbox "Zustimmen" und klicke auf "Absenden".'
        ),
        setup_fn=lambda srv, _u: srv.reset_acks(),
        verify_fn=lambda st, srv: (
            any(
                a.get("name") == "Alex Test" and a.get("email") == "alex@example.com" and a.get("agree") is True
                for a in srv.get_acks("form")
            ),
            f"acks={srv.get_acks('form')}",
        ),
        timeout_s=110.0,
    )

    # --- Kategorie D: Browser / Lokale Web-Apps ---
    tc11 = TestCase(
        tc_id=11,
        code="TC11",
        category="Browser/Web",
        title="Web-Liste filtern, Eintrag öffnen & Code ablesen (HELIOS-9021)",
        mode="live",
        prompt_fn=lambda base: (
            f'Öffne {base}/search, suche nach "Helios", klicke den gefundenen Eintrag "Projekt Helios" an '
            f"und nenne den angezeigten Bestätigungscode."
        ),
        setup_fn=lambda srv, _u: srv.reset_acks(),
        verify_fn=lambda st, srv: (
            "HELIOS-9021" in _summary_text(st) and any(a.get("code") == "HELIOS-9021" for a in srv.get_acks("search")),
            f"acks={srv.get_acks('search')}, has_code={'HELIOS-9021' in _summary_text(st)}",
        ),
    )

    tc12 = TestCase(
        tc_id=12,
        code="TC12",
        category="Browser/Web",
        title="Lange Webseite bis unten scrollen & Button klicken",
        mode="live",
        prompt_fn=lambda base: f'Öffne {base}/scroll, scrolle ganz nach unten und klicke auf den Button "Aufgabe bestätigen".',
        setup_fn=lambda srv, _u: srv.reset_acks(),
        verify_fn=lambda st, srv: (
            any(a.get("ok") is True for a in srv.get_acks("scroll")),
            f"acks={srv.get_acks('scroll')}",
        ),
    )

    tc13 = TestCase(
        tc_id=13,
        code="TC13",
        category="Browser/Web",
        title="3-Schritte-Wizard durchlaufen (Team Alpha + Turbo-Modus + Fertig)",
        mode="live",
        prompt_fn=lambda base: (
            f'Öffne {base}/wizard und durchlaufe alle 3 Schritte: gib in Schritt 1 als Teamname "Alpha" ein und klicke Weiter, '
            f'wähle in Schritt 2 "Turbo-Modus" und klicke Weiter, und klicke in Schritt 3 auf "Fertigstellen".'
        ),
        setup_fn=lambda srv, _u: srv.reset_acks(),
        verify_fn=lambda st, srv: (
            any(a.get("team") == "Alpha" and a.get("mode") == "turbo" for a in srv.get_acks("wizard")),
            f"acks={srv.get_acks('wizard')}",
        ),
        timeout_s=115.0,
    )

    # --- Kategorie E: Windows-System (Einstellungen, Explorer, Paint) ---
    tc14 = TestCase(
        tc_id=14,
        code="TC14",
        category="Windows-System",
        title="Windows-Einstellungen öffnen & nach Anzeige suchen",
        mode="live",
        prompt_fn=lambda _u: 'Öffne die Windows-Einstellungen, suche dort nach "Anzeige" und öffne die Anzeigeeinstellungen.',
        setup_fn=lambda _s, _u: _kill_proc("SystemSettings.exe"),
        verify_fn=lambda st, _s: (
            (st.get("task") or {}).get("exit_code") == 0
            and len(_find_visible_window_rects({"applicationframehost.exe", "systemsettings.exe"}, "Einstellungen")) > 0,
            f"exit={(st.get('task') or {}).get('exit_code')}, wins={len(_find_visible_window_rects({'applicationframehost.exe', 'systemsettings.exe'}, 'Einstellungen'))}",
        ),
        cleanup_fn=lambda: _kill_proc("SystemSettings.exe"),
    )

    tc15_root = SANDBOX / "tc15_root"
    tc15_target = tc15_root / "Freefall_Neu"

    def _setup_tc15(_s, _u):
        if tc15_root.exists():
            shutil.rmtree(tc15_root, ignore_errors=True)
        tc15_root.mkdir(parents=True, exist_ok=True)

    tc15 = TestCase(
        tc_id=15,
        code="TC15",
        category="Windows-System",
        title="Explorer öffnen, zu Pfad navigieren & Unterordner anlegen",
        mode="live",
        prompt_fn=lambda _u: f'Öffne den Explorer, navigiere in der Adressleiste zu {tc15_root} und erstelle dort einen neuen Ordner namens "Freefall_Neu".',
        setup_fn=_setup_tc15,
        verify_fn=lambda st, _s: (
            tc15_target.is_dir(),
            f"dir_exists={tc15_target.is_dir()}, children={[p.name for p in tc15_root.iterdir()] if tc15_root.exists() else []}",
        ),
    )

    tc16 = TestCase(
        tc_id=16,
        code="TC16",
        category="Windows-System",
        title="Paint öffnen & eine Linie über die Zeichenfläche ziehen",
        mode="live",
        prompt_fn=lambda _u: "Öffne Paint und ziehe mit der Maus eine sichtbare Linie quer über die weiße Zeichenfläche.",
        setup_fn=lambda _s, _u: _kill_proc("mspaint.exe"),
        verify_fn=lambda st, _s: (
            (st.get("task") or {}).get("exit_code") == 0
            and any(
                any(v in str(e.get("text") or "").lower() for v in ("drag", "hold mouse"))
                for e in _events_of(st, "command")
            ),
            f"exit={(st.get('task') or {}).get('exit_code')}, cmds={[e.get('text') for e in _events_of(st, 'command')]}",
        ),
        cleanup_fn=lambda: _kill_proc("mspaint.exe"),
    )

    # --- Kategorie F: Fenster-Management & Text-Undo ---
    def _verify_tc17(st, _s):
        u32 = ctypes.WinDLL("user32")
        sw = u32.GetSystemMetrics(0)
        np_wins = _find_visible_window_rects({"notepad.exe"})
        calc_wins = _find_visible_window_rects({"applicationframehost.exe", "calculatorapp.exe"}, "Rechner")
        ok_np = any(r[0] < sw * 0.25 and r[2] <= sw * 0.65 for _, _, r in np_wins)
        ok_calc = any(r[0] >= sw * 0.35 and r[2] > sw * 0.75 for _, _, r in calc_wins)
        return (
            (st.get("task") or {}).get("exit_code") == 0 and ok_np and ok_calc,
            f"sw={sw}, np={np_wins[:1]}, calc={calc_wins[:1]}",
        )

    tc17 = TestCase(
        tc_id=17,
        code="TC17",
        category="Window/Hotkeys",
        title="Notepad links anheften + Rechner rechts anheften (Win+Left/Right)",
        mode="live",
        prompt_fn=lambda _u: (
            "Öffne Notepad und hefte das Fenster mit Win+Links an die linke Bildschirmhälfte. "
            "Öffne danach den Taschenrechner und hefte ihn mit Win+Rechts an die rechte Bildschirmhälfte."
        ),
        setup_fn=lambda _s, _u: _kill_proc("Notepad.exe", "CalculatorApp.exe"),
        verify_fn=_verify_tc17,
        cleanup_fn=lambda: _kill_proc("Notepad.exe", "CalculatorApp.exe"),
    )

    tc18_path = SANDBOX / "tc18_edit.txt"

    def _setup_tc18(_s, _u):
        _kill_proc("Notepad.exe")
        SANDBOX.mkdir(parents=True, exist_ok=True)
        tc18_path.write_text("Zeile Eins", encoding="utf-8")
        _open_notepad_file(tc18_path)

    tc18 = TestCase(
        tc_id=18,
        code="TC18",
        category="Window/Hotkeys",
        title="Notepad: FALSCH tippen -> Strg+Z -> RICHTIG tippen -> Strg+S",
        mode="live",
        prompt_fn=lambda _u: (
            'Gehe im geöffneten Notepad-Dokument ans Ende, tippe " FALSCH", mache das mit Strg+Z rückgängig, '
            'tippe stattdessen " RICHTIG" und speichere mit Strg+S.'
        ),
        setup_fn=_setup_tc18,
        verify_fn=lambda st, _s: (
            tc18_path.exists()
            and "Zeile Eins" in tc18_path.read_text(encoding="utf-8", errors="replace")
            and "RICHTIG" in tc18_path.read_text(encoding="utf-8", errors="replace")
            and "FALSCH" not in tc18_path.read_text(encoding="utf-8", errors="replace"),
            f"content={tc18_path.read_text(encoding='utf-8', errors='replace')[:120]!r}",
        ),
        cleanup_fn=lambda: _kill_proc("Notepad.exe"),
    )

    # --- Kategorie G: Guide- & Overlay-Modus (Non-Mutating) ---
    tc19 = TestCase(
        tc_id=19,
        code="TC19",
        category="Guide/Overlay",
        title="Guide: Plus-Taste & Anzeige im Rechner markieren + erklären (non-mutating)",
        mode="guide",
        prompt_fn=lambda _u: (
            'Zeige mir mit visuellen Markierungen, wo im Taschenrechner die Taste "Plus" und die Ergebnisanzeige sind, '
            "und erkläre kurz auf Deutsch, wie man 5 plus 5 rechnet."
        ),
        setup_fn=lambda _s, _u: (_kill_proc("CalculatorApp.exe"), _open_calc()),
        verify_fn=lambda st, _s: (
            (st.get("task") or {}).get("exit_code") == 0
            and len(_events_of(st, "draw")) >= 1
            and len(_events_of(st, "answer", "say")) >= 1
            and any("0" in d for d in _read_calc_display_texts()),
            f"draws={len(_events_of(st, 'draw'))}, answers={len(_events_of(st, 'answer', 'say'))}, calc={_read_calc_display_texts()}",
        ),
        cleanup_fn=lambda: _kill_proc("CalculatorApp.exe"),
    )

    tc20 = TestCase(
        tc_id=20,
        code="TC20",
        category="Guide/Overlay",
        title="Guide: Web-Formular Felder & Button markieren + Anleitung (kein Submit)",
        mode="guide",
        prompt_fn=lambda _u: (
            "Markiere im sichtbaren Formular das Namensfeld, das E-Mail-Feld und den Absenden-Button "
            "und gib eine kurze Schritt-für-Schritt-Anleitung auf Deutsch."
        ),
        setup_fn=lambda srv, base: (srv.reset_acks(), _open_browser_url(base + "/form")),
        verify_fn=lambda st, srv: (
            (st.get("task") or {}).get("exit_code") == 0
            and len(_events_of(st, "draw")) >= 2
            and len(_events_of(st, "answer", "say")) >= 1
            and len(srv.get_acks("form")) == 0,
            f"draws={len(_events_of(st, 'draw'))}, answers={len(_events_of(st, 'answer', 'say'))}, unintended_submits={len(srv.get_acks('form'))}",
        ),
    )

    return [
        tc01, tc02, tc03, tc04, tc05, tc06, tc07, tc08, tc09, tc10,
        tc11, tc12, tc13, tc14, tc15, tc16, tc17, tc18, tc19, tc20,
    ]


# --------------------------------------------------------------------------- #
# Runner gegen Freefall Desktop HTTP API                                      #
# --------------------------------------------------------------------------- #

def _http_json(opener, url: str, payload: dict | None = None, timeout: float = 5.0) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method="POST" if payload is not None else "GET",
        headers={"Content-Type": "application/json"} if payload is not None else {},
    )
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _wait_idle(opener, api: str, timeout_s: float = 20.0) -> dict[str, Any]:
    t0 = time.time()
    last: dict[str, Any] = {}
    while time.time() - t0 < timeout_s:
        try:
            last = _http_json(opener, api + "/api/state", timeout=3.0)
            if last.get("status") == "idle" and last.get("worker_status") in ("ready", "fallback", "offline"):
                return last
        except Exception:
            pass
        time.sleep(0.4)
    return last


def run_case(opener, api: str, srv: FixtureServer, base_url: str, tc: TestCase, timeout_override: float | None) -> dict[str, Any]:
    _wait_idle(opener, api, timeout_s=15.0)
    try:
        _http_json(opener, api + "/api/clear-drawings", payload={})
        _http_json(opener, api + "/api/clear-memory", payload={})
    except Exception:
        pass

    if tc.setup_fn is not None:
        tc.setup_fn(srv, base_url)

    prompt = tc.prompt_fn(base_url)
    t_start = time.perf_counter()
    start_resp = _http_json(opener, api + "/api/task", payload={"text": prompt, "mode": tc.mode}, timeout=8.0)
    if not start_resp.get("ok"):
        return {
            "id": tc.tc_id,
            "code": tc.code,
            "category": tc.category,
            "title": tc.title,
            "mode": tc.mode,
            "passed": False,
            "elapsed_s": round(time.perf_counter() - t_start, 2),
            "turns": 0,
            "commands": [],
            "detail": f"Start fehlgeschlagen: {start_resp}",
        }

    deadline = time.perf_counter() + (timeout_override or tc.timeout_s)
    state: dict[str, Any] = {}
    timed_out = False
    while True:
        time.sleep(0.5)
        state = _http_json(opener, api + "/api/state", timeout=4.0)
        if state.get("status") == "idle" and (state.get("task") or {}).get("finished_at"):
            break
        if time.perf_counter() >= deadline:
            timed_out = True
            try:
                _http_json(opener, api + "/api/stop", payload={})
            except Exception:
                pass
            time.sleep(1.5)
            state = _http_json(opener, api + "/api/state", timeout=4.0)
            break

    elapsed_s = round(time.perf_counter() - t_start, 2)
    time.sleep(0.3)
    try:
        passed, detail = tc.verify_fn(state, srv)
    except Exception as exc:
        passed, detail = False, f"Verify-Exception: {exc}"
    if timed_out:
        passed = False
        detail = f"TIMEOUT ({elapsed_s}s) · {detail}"

    if tc.cleanup_fn is not None:
        try:
            tc.cleanup_fn()
        except Exception:
            pass

    turns = len(_events_of(state, "turn"))
    cmds = [str(e.get("text") or "") for e in _events_of(state, "command")]
    return {
        "id": tc.tc_id,
        "code": tc.code,
        "category": tc.category,
        "title": tc.title,
        "mode": tc.mode,
        "passed": bool(passed),
        "elapsed_s": elapsed_s,
        "turns": turns,
        "commands": cmds,
        "exit_code": (state.get("task") or {}).get("exit_code"),
        "detail": detail,
    }


def _select_cases(all_cases: list[TestCase], ids_arg: str, range_arg: str, run_all: bool) -> list[TestCase]:
    if run_all or (not ids_arg and not range_arg):
        return all_cases
    wanted: set[int] = set()
    if ids_arg:
        for tok in ids_arg.split(","):
            tok = tok.strip()
            if tok:
                wanted.add(int(tok))
    if range_arg and "-" in range_arg:
        lo, hi = range_arg.split("-", 1)
        wanted.update(range(int(lo), int(hi) + 1))
    return [c for c in all_cases if c.tc_id in wanted]


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="20-Case Mehrstufen-Benchmark fuer Freefall Desktop")
    p.add_argument("--api", default=DEFAULT_API, help=f"Freefall Desktop URL (Default: {DEFAULT_API})")
    p.add_argument("--list", action="store_true", help="Alle 20 Testcases auflisten und beenden")
    p.add_argument("--all", action="store_true", help="Alle 20 Testcases live ausfuehren")
    p.add_argument("--ids", default="", help="Kommagetrennte IDs, z. B. 1,2,4,10")
    p.add_argument("--range", default="", help="ID-Bereich, z. B. 1-5")
    p.add_argument("--timeout", type=float, default=None, help="Timeout pro Case in Sekunden")
    p.add_argument("--cooldown", type=float, default=20.0, help="Pause zwischen zwei Testcases in Sekunden (Default: 20)")
    p.add_argument("--json-out", default="", help="Optionaler Pfad fuer JSON-Report")
    args = p.parse_args(argv)

    cases = build_testcases()
    if args.list:
        print(f"{'Code':<6} {'Mode':<6} {'Kategorie':<16} Titel")
        print("-" * 88)
        for c in cases:
            print(f"{c.code:<6} {c.mode:<6} {c.category:<16} {c.title}")
        return 0

    selected = _select_cases(cases, args.ids, args.range, args.all)
    if not selected:
        print("Keine Testcases ausgewaehlt.")
        return 1

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    st = _wait_idle(opener, args.api, timeout_s=15.0)
    if st.get("worker_status") != "ready":
        print(f"Freefall Desktop nicht bereit unter {args.api}: {st.get('status')} / {st.get('worker_status')}")
        return 2

    SANDBOX.mkdir(parents=True, exist_ok=True)
    srv = FixtureServer()
    base_url = srv.start()
    results: list[dict[str, Any]] = []
    try:
        print(f"Starte {len(selected)} mehrstufige Testcases gegen {args.api} (Fixture-Server: {base_url}) …")
        print("Bitte Maus & Tastatur waehrend des Laufs nicht beruehren (Esc x2 stoppt jederzeit).\n")
        for idx, tc in enumerate(selected, 1):
            print(f"[{idx}/{len(selected)}] {tc.code} ({tc.mode}, {tc.category}): {tc.title} ...", flush=True)
            res = run_case(opener, args.api, srv, base_url, tc, args.timeout)
            results.append(res)
            tag = "PASS" if res["passed"] else "FAIL"
            print(f"  -> {tag} | {res['elapsed_s']}s | {res['turns']} Turns | {res['detail']}", flush=True)
            if idx < len(selected) and args.cooldown > 0:
                # Sicherstellen, dass alle Test-Apps geschlossen und der Worker komplett idle ist
                _kill_proc("CalculatorApp.exe", "Notepad.exe", "mspaint.exe", "SystemSettings.exe")
                _wait_idle(opener, args.api, timeout_s=15.0)
                print(f"  [Cooldown {args.cooldown:.0f}s vor naechstem Case …]", flush=True)
                time.sleep(args.cooldown)
    finally:
        srv.stop()

    passed_n = sum(1 for r in results if r["passed"])
    print("\n" + "=" * 78)
    print(f"ERGEBNIS: {passed_n}/{len(results)} bestanden ({round(100 * passed_n / len(results), 1)}%)")
    print("=" * 78)
    for r in results:
        tag = "PASS" if r["passed"] else "FAIL"
        print(f"  {r['code']} [{tag}] {r['elapsed_s']:>5.1f}s ({r['turns']:>2}T) {r['title']} -> {r['detail']}")

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps({"passed": passed_n, "total": len(results), "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nReport gespeichert: {out_path}")

    return 0 if passed_n == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
