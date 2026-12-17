"""Schnelle deutsche & englische Instant-Befehle + sicheres Windows-open.

Reine Standardbibliothek – laeuft unter Linux (Tests) und Windows ohne Abhaengigkeiten.
Komplexe/mehrstufige Anfragen geben None zurueck und gehen an den Vision-Planner.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

REPEAT_WINDOW_S = 15.0
NOTCH_PX = 120
DEFAULT_NOTCHES = 3
MAX_NOTCHES = 30
PAGE_FRACTION = 0.85
MAX_PAGES = 10
MAX_TYPE_CHARS = 500
MAX_OPEN_CHARS = 200

_POLITE_PREFIX_RE = re.compile(
    r"^(?:bitte\s+|hey\s+freefall[,:\s]+|freefall[,:\s]+|kannst\s+du(?:\s+bitte)?\s+|"
    r"k[öo]nntest\s+du(?:\s+bitte)?\s+|please\s+|can\s+you\s+|could\s+you\s+)+",
    re.I,
)
_POLITE_SUFFIX_RE = re.compile(r"(?:\s*,?\s*(?:bitte|please))+\s*[.!]*$", re.I)

# Konnektoren, die auf mehrstufige Aufgaben hinweisen (dann an den Planner).
_MULTI_STEP_RE = re.compile(
    r"\b(?:und|dann|danach|anschlie[ßs]end|sowie|au[ßs]erdem|weil|damit|falls|wenn|"
    r"and|then|afterwards|into|onto|with|for|from|until|because|if)\b|[,;!?]",
    re.I,
)
_PREPOSITION_TASK_RE = re.compile(r"\b(?:in|im|ins|auf|auf's|an|am|zu|zum|zur|mit|f[üu]r|nach|unter)\b", re.I)

_VOICE_STOP_RE = re.compile(
    r"^(?:stop+|halt|abbrechen|beenden|cancel|abort|stopp(?:en)?)(?:\s+(?:bitte|please|now|jetzt))?[.!]*$",
    re.I,
)

# Scroll
_DE_SCROLL_RE = re.compile(
    r"^(?:(?:bitte\s+)?(?:scroll(?:e|en)?)\s+(runter|hoch|nach\s+unten|nach\s+oben)"
    r"|nach\s+(unten|oben)\s+scrollen)"
    r"(?:\s+(?:um\s+)?(\d{1,2}|ein(?:en?)?|zwei|drei|vier|f[üu]nf)"
    r"(?:\s*(?:mal|schritte?|zeilen?|notches?))?|\s+(etwas|ein\s+st[üu]ck|ein\s+bisschen|wenig|stark|viel))?$",
    re.I,
)
_DE_SHORT_SCROLL_RE = re.compile(
    r"^(?:etwas|ein\s+st[üu]ck|ein\s+bisschen)\s+(runter|hoch|nach\s+unten|nach\s+oben)(?:\s+scrollen)?$",
    re.I,
)
_DE_PAGE_SCROLL_RE = re.compile(
    r"^(?:(?:scroll(?:e|en)?|geh(?:e|en)?|bl[äa]tter(?:e|n)?)\s+)?"
    r"(?:(eine?\s+halbe|halbe)\s+)?(?:(\d{1,2}|eine?|zwei|drei|vier|f[üu]nf)\s+(?:ganze\s+)?)?"
    r"seite[n]?\s+(?:nach\s+)?(runter|hoch|unten|oben)$"
    r"|^(?:scroll(?:e|en)?\s+)?(runter|hoch|nach\s+unten|nach\s+oben)\s+"
    r"(?:um\s+)?(?:(eine?\s+halbe|halbe)\s+|(?:(\d{1,2}|eine?|zwei|drei|vier|f[üu]nf)\s+)?)(?:ganze\s+)?seite[n]?$",
    re.I,
)
_EN_SCROLL_RE = re.compile(
    r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,2}|one|two|three|four|five)"
    r"(?:\s+(?:times|notches|steps|lines))?|\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$",
    re.I,
)
_REPEAT_RE = re.compile(
    r"^(?:(nochmal|noch\s+einmal|weiter|weiter\s+scrollen|again|once\s+more|keep\s+going|keep\s+scrolling|more)"
    r"|((?:ein\s+)?(?:bisschen|wenig|st[üu]ck)\s+mehr|(?:a\s+)?(?:little|tiny|bit)(?:\s+bit)?\s+more))$",
    re.I,
)

# Shortcuts / Navigation
_FIXED_SHORTCUTS: list[tuple[re.Pattern[str], tuple[str, ...], str]] = [
    (re.compile(r"^(?:n[äa]chster\s+tab|tab\s+weiter|next\s+tab)$", re.I), ("control", "tab"), "Nächster Tab"),
    (
        re.compile(r"^(?:vorheriger\s+tab|letzter\s+tab|tab\s+zur[üu]ck|previous\s+tab|prev\s+tab)$", re.I),
        ("control", "shift", "tab"),
        "Vorheriger Tab",
    ),
    (re.compile(r"^(?:neuer\s+tab|neuen\s+tab(?:\s+[öo]ffnen)?|new\s+tab)$", re.I), ("control", "t"), "Neuer Tab"),
    (re.compile(r"^(?:tab\s+schlie[ßs]en|schlie[ßs]e?\s+(?:den\s+)?tab|close\s+tab)$", re.I), ("control", "w"), "Tab schließen"),
    (
        re.compile(r"^(?:seite\s+)?(?:neu\s+laden|aktualisieren|reload|refresh)(?:\s+(?:page|seite))?$", re.I),
        ("control", "r"),
        "Neu laden",
    ),
    (re.compile(r"^(?:zur[üu]ck|go\s+back)$", re.I), ("alt", "left"), "Zurück"),
    (re.compile(r"^(?:vorw[äa]rts|weiter\s+vor|go\s+forward)$", re.I), ("alt", "right"), "Vorwärts"),
    (
        re.compile(r"^(?:zoom\s+rein|rein\s*zoomen|heranzoomen|gr[öo][ßs]er|zoom\s+in)$", re.I),
        ("control", "="),
        "Zoom rein",
    ),
    (
        re.compile(r"^(?:zoom\s+raus|raus\s*zoomen|herauszoomen|kleiner|zoom\s+out)$", re.I),
        ("control", "-"),
        "Zoom raus",
    ),
    (re.compile(r"^(?:suchen|auf\s+der\s+seite\s+suchen|find(?:\s+on\s+page)?)$", re.I), ("control", "f"), "Suchen"),
    (re.compile(r"^(?:r[üu]ckg[äa]ngig|undo)$", re.I), ("control", "z"), "Rückgängig"),
    (re.compile(r"^(?:wiederherstellen|redo)$", re.I), ("control", "y"), "Wiederholen"),
    (re.compile(r"^(?:kopieren|copy)$", re.I), ("control", "c"), "Kopieren"),
    (re.compile(r"^(?:einf[üu]gen|paste)$", re.I), ("control", "v"), "Einfügen"),
    (re.compile(r"^(?:alles\s+markieren|alles\s+ausw[äa]hlen|select\s+all)$", re.I), ("control", "a"), "Alles markieren"),
    (re.compile(r"^(?:speichern|save)$", re.I), ("control", "s"), "Speichern"),
    # Fenster & Medien (Windows)
    (re.compile(r"^(?:fenster\s+(?:nach\s+)?links(?:\s+anheften)?|snap\s+left)$", re.I), ("cmd", "left"), "Fenster links"),
    (re.compile(r"^(?:fenster\s+(?:nach\s+)?rechts(?:\s+anheften)?|snap\s+right)$", re.I), ("cmd", "right"), "Fenster rechts"),
    (re.compile(r"^(?:fenster\s+maximieren|vollbild|maximize\s+window)$", re.I), ("cmd", "up"), "Fenster maximieren"),
    (re.compile(r"^(?:fenster\s+minimieren|minimize\s+window)$", re.I), ("cmd", "down"), "Fenster minimieren"),
    (re.compile(r"^(?:desktop\s+zeigen|schreibtisch\s+zeigen|show\s+desktop)$", re.I), ("cmd", "d"), "Desktop zeigen"),
    (re.compile(r"^(?:fenster\s+wechseln|n[äa]chstes\s+fenster|switch\s+window)$", re.I), ("option", "tab"), "Fenster wechseln"),
    (re.compile(r"^(?:screenshot|bildschirmfoto)(?:\s+machen)?$", re.I), ("cmd", "shift", "s"), "Screenshot"),
    (re.compile(r"^(?:tab\s+wiederherstellen|letzten\s+tab\s+wieder\s*[öo]ffnen|reopen\s+tab)$", re.I), ("control", "shift", "t"), "Tab wiederherstellen"),
    (re.compile(r"^(?:neues\s+fenster|new\s+window)$", re.I), ("control", "n"), "Neues Fenster"),
    (re.compile(r"^(?:lauter|ton\s+lauter|volume\s+up)$", re.I), ("volumeup",), "Lauter"),
    (re.compile(r"^(?:leiser|ton\s+leiser|volume\s+down)$", re.I), ("volumedown",), "Leiser"),
    (re.compile(r"^(?:stummschalten|stumm|ton\s+aus|mute)$", re.I), ("mute",), "Stumm"),
]

_EDITOR_CHAIN_RE = re.compile(
    r"^(?:[öo]ffne(?:n)?|starte(?:n)?|open)\s+(notepad|editor|texteditor|textdokument)"
    r"\s+(?:und|and)(?:\s+(?:dann|then))?\s+(?:tipp(?:e|en)?|schreib(?:e|en)?|type|write)\s+(.+)$",
    re.I,
)
_GOOGLE_SEARCH_RE = re.compile(
    r"^(?:suche?\s+(?:bei|auf)\s+google\s+nach|google\s+nach|googel?e)\s+(.+)$",
    re.I,
)
_YOUTUBE_SEARCH_RE = re.compile(
    r"^(?:suche?\s+(?:bei|auf)\s+youtube\s+nach|youtube(?:\s+suche)?)\s+(.+)$",
    re.I,
)
_WIKI_SEARCH_RE = re.compile(
    r"^(?:suche?\s+(?:bei|auf)\s+wikipedia\s+nach|wikipedia)\s+(.+)$",
    re.I,
)

_PRESS_RE = re.compile(r"^(?:dr[üu]ck(?:e|en)?|press)\s+(.+)$", re.I)
_CLICK_RE = re.compile(
    r"^(?:(doppel|double|rechts|right|mittel|middle)[\s-]*)?(?:klick(?:en)?|click)(?:\s+(?:hier|da|here|there))?$",
    re.I,
)
_TYPE_RE = re.compile(r"^(?:tipp(?:e|en)?|schreib(?:e|en)?|type)\s+(.+)$", re.I)
_OPEN_RE = re.compile(r"^(?:[öo]ffne(?:n)?|starte(?:n)?|open)\s+(.+)$", re.I)

_NUM_WORDS = {
    "ein": 1,
    "eine": 1,
    "einen": 1,
    "one": 1,
    "a": 1,
    "zwei": 2,
    "two": 2,
    "drei": 3,
    "three": 3,
    "vier": 4,
    "four": 4,
    "fünf": 5,
    "fuenf": 5,
    "five": 5,
}

# Deutsche & englische Tastennamen -> kanonische freefall-Tastennamen.
_KEY_ALIASES: dict[str, str] = {
    "strg": "control",
    "ctrl": "control",
    "steuerung": "control",
    "control": "control",
    "alt": "option",
    "option": "option",
    "altgr": "rightoption",
    "win": "cmd",
    "windows": "cmd",
    "super": "cmd",
    "meta": "cmd",
    "cmd": "cmd",
    "shift": "shift",
    "umschalt": "shift",
    "enter": "return",
    "eingabe": "return",
    "eingabetaste": "return",
    "return": "return",
    "leertaste": "space",
    "leer": "space",
    "space": "space",
    "tab": "tab",
    "tabulator": "tab",
    "esc": "escape",
    "escape": "escape",
    "entf": "forwarddelete",
    "entfernen": "forwarddelete",
    "del": "forwarddelete",
    "forwarddelete": "forwarddelete",
    "rückschritt": "delete",
    "rueckschritt": "delete",
    "löschen": "delete",
    "loeschen": "delete",
    "backspace": "delete",
    "delete": "delete",
    "hoch": "up",
    "oben": "up",
    "up": "up",
    "runter": "down",
    "unten": "down",
    "down": "down",
    "links": "left",
    "left": "left",
    "rechts": "right",
    "right": "right",
    "pos1": "home",
    "home": "home",
    "ende": "end",
    "end": "end",
    "bildhoch": "pageup",
    "pageup": "pageup",
    "bildrunter": "pagedown",
    "pagedown": "pagedown",
    "plus": "=",
    "minus": "-",
}
_VALID_SINGLE_KEYS = set("abcdefghijklmnopqrstuvwxyz0123456789=-[]'\\,./`") | {
    f"f{i}" for i in range(1, 13)
} | {"volumeup", "volumedown", "mute", "capslock", "help"}

# Sicherheits-Allowlist fuer `open`: niemals cmd, powershell, regedit, usw.
_DENIED_OPEN_NAMES = frozenset(
    {
        "cmd",
        "cmd.exe",
        "powershell",
        "powershell.exe",
        "pwsh",
        "pwsh.exe",
        "regedit",
        "regedit.exe",
        "wscript",
        "cscript",
        "mshta",
        "rundll32",
        "certutil",
        "bitsadmin",
    }
)

_SAFE_FOLDER_MAP = {
    "downloads": "Downloads",
    "download": "Downloads",
    "desktop": "Desktop",
    "schreibtisch": "Desktop",
    "dokumente": "Documents",
    "documents": "Documents",
    "bilder": "Pictures",
    "pictures": "Pictures",
    "musik": "Music",
    "music": "Music",
    "videos": "Videos",
}

_SAFE_APP_MAP: dict[str, tuple[str, list[str]]] = {
    "notepad": ("exe", ["notepad.exe"]),
    "editor": ("exe", ["notepad.exe"]),
    "textdokument": ("exe", ["notepad.exe"]),
    "texteditor": ("exe", ["notepad.exe"]),
    "rechner": ("exe", ["calc.exe"]),
    "taschenrechner": ("exe", ["calc.exe"]),
    "calculator": ("exe", ["calc.exe"]),
    "calc": ("exe", ["calc.exe"]),
    "explorer": ("exe", ["explorer.exe"]),
    "dateimanager": ("exe", ["explorer.exe"]),
    "dateien": ("exe", ["explorer.exe"]),
    "paint": ("exe", ["mspaint.exe"]),
    "mspaint": ("exe", ["mspaint.exe"]),
    "task manager": ("exe", ["taskmgr.exe"]),
    "taskmanager": ("exe", ["taskmgr.exe"]),
    "taskmgr": ("exe", ["taskmgr.exe"]),
    "snipping tool": ("exe", ["snippingtool.exe"]),
    "einstellungen": ("uri", ["ms-settings:"]),
    "settings": ("uri", ["ms-settings:"]),
    "chrome": ("which", ["chrome", "chrome.exe"]),
    "google chrome": ("which", ["chrome", "chrome.exe"]),
    "edge": ("which", ["msedge", "msedge.exe"]),
    "microsoft edge": ("which", ["msedge", "msedge.exe"]),
    "firefox": ("which", ["firefox", "firefox.exe"]),
    "vscode": ("which", ["code", "code.cmd"]),
    "vs code": ("which", ["code", "code.cmd"]),
    "visual studio code": ("which", ["code", "code.cmd"]),
    "terminal": ("which", ["wt.exe", "wt"]),
    "windows terminal": ("which", ["wt.exe", "wt"]),
}

_BARE_DOMAIN_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:com|de|org|net|io|ai|dev|edu|gov|app|co|uk|ch|at)(?:/[^\s]*)?$",
    re.I,
)


@dataclass(frozen=True)
class InstantPlan:
    commands: list[str]
    label: str
    scroll_delta: tuple[int, int] | None = None


def is_voice_stop(text: str) -> bool:
    """True bei alleinigem Sprach-Stopp-Befehl ('stopp', 'abbrechen', ...)."""
    if not isinstance(text, str):
        return False
    return bool(_VOICE_STOP_RE.match(text.strip()))


def _strip_quotes(s: str) -> str | None:
    s = s.strip()
    if len(s) >= 2 and (
        (s[0] == s[-1] and s[0] in "\"'„“")
        or (s[0] == "“" and s[-1] == "”")
        or (s[0] == "„" and s[-1] == "“")
    ):
        return s[1:-1]
    return None


def _quote_cmd(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def _parse_int_word(tok: str | None, default: int) -> int:
    if not tok:
        return default
    low = tok.strip().lower()
    if low in _NUM_WORDS:
        return _NUM_WORDS[low]
    return int(low)


def _normalize_key_combo(raw: str) -> list[str] | None:
    cleaned = re.sub(r"^(?:die\s+|den\s+|das\s+|the\s+)", "", raw.strip(), flags=re.I)
    cleaned = re.sub(r"\s+(?:taste|tasten|key|keys)$", "", cleaned, flags=re.I).strip()
    parts = [p for p in re.split(r"[\s+]+", cleaned) if p]
    if not parts or len(parts) > 5:
        return None
    out: list[str] = []
    for p in parts:
        low = p.lower()
        key = _KEY_ALIASES.get(low, low)
        if key in _KEY_ALIASES.values() or key in _VALID_SINGLE_KEYS:
            if key not in out:
                out.append(key)
        else:
            return None
    return out


def _sanitize_open_phrase(raw: str) -> str:
    q = _strip_quotes(raw)
    if q is not None:
        return q.strip()
    s = raw.strip().rstrip(".!")
    s = re.sub(r"^(?:den|die|das|ein|eine|einen|the|my|a|an)\s+", "", s, flags=re.I).strip()
    s = re.sub(r"^(?:ordner|folder|app|programm)\s+", "", s, flags=re.I).strip()
    s = re.sub(r"\s+(?:ordner|folder|app|programm|anwendung)$", "", s, flags=re.I).strip()
    return s


def resolve_windows_open_target(
    name: str,
    *,
    home: Path | None = None,
    which_fn: Callable[[str], str | None] | None = None,
) -> tuple[str, str | list[str]] | None:
    """Loest ein sicheres open-Ziel auf (ohne shell=True).

    Rueckgabe:
      ("startfile", "<path or https://... or ms-settings:>")
      ("popen", ["notepad.exe", ...])
      None, wenn nicht eindeutig/sicher erlaubt.
    """
    if not isinstance(name, str):
        return None
    target = name.strip()
    if not target or len(target) > MAX_OPEN_CHARS:
        return None
    if any(ord(ch) < 32 for ch in target) or ".." in target:
        return None
    low = target.lower()
    if low in _DENIED_OPEN_NAMES or any(d in low for d in ("javascript:", "vbscript:", "file:", "cmd.exe", "powershell")):
        return None

    # Explizite HTTP(S)-URL
    if low.startswith(("http://", "https://")):
        parsed = urllib.parse.urlsplit(target)
        if parsed.scheme in ("http", "https") and parsed.netloc and not parsed.username and not parsed.password:
            return ("startfile", target)
        return None

    # nackte Domain (z. B. github.com)
    if " " not in target and _BARE_DOMAIN_RE.match(target):
        return ("startfile", f"https://{target}")

    base_home = home or Path.home()
    if low in _SAFE_FOLDER_MAP:
        folder = base_home / _SAFE_FOLDER_MAP[low]
        return ("startfile", str(folder))

    if low in _SAFE_APP_MAP:
        kind, candidates = _SAFE_APP_MAP[low]
        if kind == "uri":
            return ("startfile", candidates[0])
        if kind == "exe":
            return ("popen", [candidates[0]])
        finder = which_fn or shutil.which
        for cand in candidates:
            found = finder(cand)
            if found:
                return ("popen", [found])
        # Windows App Paths fallback fuer gaengige Browser/Tools
        if os.name == "nt":
            if low in ("chrome", "google chrome"):
                for p in (
                    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                ):
                    if Path(p).exists():
                        return ("popen", [p])
            if low in ("edge", "microsoft edge"):
                for p in (
                    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                ):
                    if Path(p).exists():
                        return ("popen", [p])
            if low in ("firefox",):
                for p in (r"C:\Program Files\Mozilla Firefox\firefox.exe",):
                    if Path(p).exists():
                        return ("popen", [p])
            if low in ("vscode", "vs code", "visual studio code"):
                local_app = os.environ.get("LOCALAPPDATA", "")
                if local_app:
                    p = Path(local_app) / "Programs" / "Microsoft VS Code" / "Code.exe"
                    if p.exists():
                        return ("popen", [str(p)])
        return None

    return None


def match_instant(
    text: str,
    *,
    last_scroll: tuple[float, int, int] | None = None,
    now: float | None = None,
    app: str | None = None,
    frame_size: tuple[int, int] = (1280, 720),
    pointer: tuple[int, int] | None = None,
    freefall_match: Callable[..., object] | None = None,
    freefall_plan: Callable[..., list[str]] | None = None,
) -> InstantPlan | None:
    """Prueft, ob `text` ein einzelner Instant-Befehl ist (<5 ms ohne Modell)."""
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or "\n" in raw or len(raw) > MAX_TYPE_CHARS + 32:
        return None

    w, h = frame_size
    if w <= 0 or h <= 0:
        w, h = 1280, 720
    if pointer is not None and (0 <= pointer[0] < w and 0 <= pointer[1] < h):
        px, py = int(pointer[0]), int(pointer[1])
    else:
        px, py = w // 2, h // 2

    # Zuerst explizit `tippe "..."` mit Anfuehrungszeichen pruefen (darf Kommas enthalten)
    cleaned = _POLITE_PREFIX_RE.sub("", raw).strip()
    cleaned = _POLITE_SUFFIX_RE.sub("", cleaned).strip()
    if not cleaned:
        return None

    tm = _TYPE_RE.match(cleaned)
    if tm:
        rest = tm.group(1).strip()
        q = _strip_quotes(rest)
        if q is not None:
            if q and len(q) <= MAX_TYPE_CHARS and "\n" not in q and q.isprintable():
                return InstantPlan([f"type {_quote_cmd(q)}"], "Tippen")
            return None
        # Unquoted nur ein einzelnes kurzes Wort ohne Task-Woerter
        if (
            rest
            and not _MULTI_STEP_RE.search(rest)
            and not _PREPOSITION_TASK_RE.search(rest)
            and len(rest.split()) <= 2
            and len(rest) <= 40
            and rest.isprintable()
        ):
            return InstantPlan([f"type {_quote_cmd(rest)}"], "Tippen")
        return None

    # Ab hier: mehrstufige Saetze immer an den Vision-Planner weitergeben
    s = cleaned.rstrip(" .!").strip()
    if not s:
        return None

    # Sichere 2-Schritt-Editor-Kette (z. B. "Öffne Notepad und schreibe Hallo Welt")
    em = _EDITOR_CHAIN_RE.match(s)
    if em:
        app_raw = em.group(1).strip()
        txt_raw = em.group(2).strip()
        q_txt = _strip_quotes(txt_raw)
        txt = q_txt if q_txt is not None else txt_raw
        if (
            txt
            and len(txt) <= MAX_TYPE_CHARS
            and "\n" not in txt
            and txt.isprintable()
            and resolve_windows_open_target(app_raw) is not None
        ):
            return InstantPlan(
                [f"open {_quote_cmd(app_raw)}", "wait 900", f"type {_quote_cmd(txt)}"],
                f"Öffnen & Tippen: {app_raw}",
            )

    # Sichere Websuche (Google, YouTube, Wikipedia) ueber `open "https://..."`
    for rx, label, base_url in (
        (_GOOGLE_SEARCH_RE, "Google-Suche", "https://www.google.com/search?q="),
        (_YOUTUBE_SEARCH_RE, "YouTube-Suche", "https://www.youtube.com/results?search_query="),
        (_WIKI_SEARCH_RE, "Wikipedia-Suche", "https://de.wikipedia.org/w/index.php?search="),
    ):
        wm = rx.match(s)
        if wm:
            q_raw = wm.group(1).strip().rstrip("?!.")
            q_unq = _strip_quotes(q_raw)
            query = (q_unq if q_unq is not None else q_raw).strip()
            if query and len(query) <= 100 and not _MULTI_STEP_RE.search(query):
                url = base_url + urllib.parse.quote_plus(query)
                if len(url) <= MAX_OPEN_CHARS:
                    return InstantPlan([f"open {_quote_cmd(url)}"], f"{label}: {query[:30]}")

    # `öffne <ziel>` vor Multi-Step-Check nur bei erlaubten Einzielen
    om = _OPEN_RE.match(s)
    if om:
        rest = om.group(1).strip()
        if not _MULTI_STEP_RE.search(rest):
            candidate = _sanitize_open_phrase(rest)
            if resolve_windows_open_target(candidate) is not None:
                return InstantPlan([f"open {_quote_cmd(candidate)}"], f"Öffnen: {candidate}")
        return None

    if _MULTI_STEP_RE.search(s):
        return None

    # Feste Shortcuts
    for rx, keys, label in _FIXED_SHORTCUTS:
        if rx.match(s):
            return InstantPlan(["press " + "+".join(keys)], label)

    # `drücke <combo>` / `press <combo>`
    pm = _PRESS_RE.match(s)
    if pm:
        keys = _normalize_key_combo(pm.group(1))
        if keys:
            return InstantPlan(["press " + "+".join(keys)], "Taste: " + "+".join(keys))
        return None

    # Klicks am aktuellen Cursor
    cm = _CLICK_RE.match(s)
    if cm:
        if pointer is None:
            # Ohne bekannten Cursor lieber ueberlassen oder Zentrum vermeiden
            return None
        mod = (cm.group(1) or "").lower()
        if mod in ("doppel", "double"):
            return InstantPlan([f"double {px} {py}"], "Doppelklick")
        if mod in ("rechts", "right"):
            return InstantPlan([f"click {px} {py} right"], "Rechtsklick")
        if mod in ("mittel", "middle"):
            return InstantPlan([f"click {px} {py} middle"], "Mittelklick")
        return InstantPlan([f"click {px} {py}"], "Klick")

    # Seiten-Scroll (Deutsch)
    psm = _DE_PAGE_SCROLL_RE.match(s)
    if psm:
        half = bool(psm.group(1) or psm.group(5))
        num_raw = psm.group(2) or psm.group(6)
        direction = (psm.group(3) or psm.group(4) or "").lower()
        sign = -1 if ("hoch" in direction or "oben" in direction) else 1
        pages = 0.5 if half else float(_parse_int_word(num_raw, 1))
        if 0.5 <= pages <= MAX_PAGES:
            dy = int(math.copysign(max(NOTCH_PX, round(pages * h * PAGE_FRACTION)), sign))
            return InstantPlan([f"scroll {px} {py} 0 {dy}"], "Scroll", scroll_delta=(0, dy))

    # Normaler Scroll (Deutsch)
    dsm = _DE_SCROLL_RE.match(s) or _DE_SHORT_SCROLL_RE.match(s)
    if dsm:
        groups = dsm.groups()
        direction = (groups[0] or (groups[1] if len(groups) > 1 else "") or "").lower()
        sign = -1 if ("hoch" in direction or "oben" in direction) else 1
        notches = DEFAULT_NOTCHES
        if len(groups) > 2 and groups[2]:
            notches = _parse_int_word(groups[2], DEFAULT_NOTCHES)
        elif len(groups) > 3 and groups[3]:
            word = groups[3].lower()
            notches = 7 if ("stark" in word or "viel" in word) else 2
        if 1 <= notches <= MAX_NOTCHES:
            dy = sign * notches * NOTCH_PX
            return InstantPlan([f"scroll {px} {py} 0 {dy}"], "Scroll", scroll_delta=(0, dy))

    # Scroll (Englisch)
    esm = _EN_SCROLL_RE.match(s)
    if esm:
        sign = -1 if esm.group(1).lower() == "up" else 1
        notches = DEFAULT_NOTCHES
        if esm.group(2):
            notches = _parse_int_word(esm.group(2), DEFAULT_NOTCHES)
        elif esm.group(3):
            word = esm.group(3).lower()
            notches = 8 if "lot" in word else DEFAULT_NOTCHES if word == "more" else 1
        if 1 <= notches <= MAX_NOTCHES:
            dy = sign * notches * NOTCH_PX
            return InstantPlan([f"scroll {px} {py} 0 {dy}"], "Scroll", scroll_delta=(0, dy))

    # Wiederholen (`nochmal`, `ein bisschen mehr`, `again`)
    rm = _REPEAT_RE.match(s)
    if rm and last_scroll is not None and now is not None:
        t0, dx0, dy0 = last_scroll
        if 0 <= now - t0 <= REPEAT_WINDOW_S and (dx0 or dy0):
            scale = 0.5 if rm.group(2) else 1.0
            dx = int(math.copysign(max(40, round(abs(dx0) * scale)), dx0)) if dx0 else 0
            dy = int(math.copysign(max(40, round(abs(dy0) * scale)), dy0)) if dy0 else 0
            return InstantPlan([f"scroll {px} {py} {dx} {dy}"], "Scroll", scroll_delta=(dx, dy))

    # Optional: Fallback auf freefalls eingebautes instant.match (z. B. englische Phrasen)
    if freefall_match is not None and freefall_plan is not None:
        try:
            intent = freefall_match(
                raw,
                last_scroll=last_scroll,
                now=now,
                platform="windows",
                app=app,
            )
            if intent is not None:
                lines = freefall_plan(intent, w, h, pointer=pointer)
                if lines:
                    scroll_delta = None
                    if getattr(intent, "kind", "") in ("scroll", "repeat") and lines[0].startswith("scroll "):
                        parts = lines[0].split()
                        if len(parts) == 5:
                            scroll_delta = (int(parts[3]), int(parts[4]))
                    return InstantPlan(lines, getattr(intent, "kind", "Aktion").title(), scroll_delta=scroll_delta)
        except Exception:
            pass

    return None
