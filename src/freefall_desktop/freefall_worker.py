"""Persistenter warmer Freefall-Worker (0 ms Kaltstart, lokaler Fast-Path, Draw/Guide).

Laeuft in freefalls eigenem `.venv` und kommuniziert per NDJSON ueber stdin/stdout
mit dem Freefall-Desktop-Controller.
"""

from __future__ import annotations

import asyncio
import ctypes
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from copy import deepcopy
from ctypes import wintypes
from dataclasses import replace
from pathlib import Path
from typing import Any

# freefall-desktop/src fuer instant_de / config verfuegbar machen
_SRC_DIR = str(Path(__file__).resolve().parents[1])
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from freefall_desktop.config import recommended_coordinate_space  # noqa: E402
from freefall_desktop.instant_de import match_instant, resolve_windows_open_target  # noqa: E402
from freefall_desktop.win_tts import WinTTS  # noqa: E402
from freefall_desktop.win_uia import WinUIAScanner  # noqa: E402

IDLE_FPS = 1.0
ACTIVE_FPS = 6.0
MEMORY_TTL_S = 30 * 60
MEMORY_LIMIT = 6
CONFIRM_TIMEOUT_S = 60.0

_DRAW_OPTIONS_TAIL_RE = re.compile(
    r'((?:\s+(?:@[A-Za-z0-9_-]+|(?:id|color|colour|icon|width|speed)=\S+|keep|straight))*)\s*$'
)
_BOX_CLAMP_RE = re.compile(
    r'^(box|highlight|ellipse)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)(.*)$'
)
_TYPE_QUOTED_RE = re.compile(r'^(type(?:\s+#\d+)?\s+")(.*)"\s*$')
_CLICK_EL_RE = re.compile(r'^(?:click|double)\s+(#\d+)(?:\s+.*)?$', re.I)
_WIN_DRIVE_PATH_RE = re.compile(r'^[A-Za-z]:\\')
_PRESS_WIN_RE = re.compile(r'^press\s+(?:win|cmd|windows|super|meta)\s*$', re.I)
_PRESS_RETURN_RE = re.compile(r'^press\s+(?:return|enter)\s*$', re.I)
_WAIT_LINE_RE = re.compile(r'^wait\s+\d+\s*$', re.I)
_PLAIN_TYPE_RE = re.compile(r'^type\s+"([^"\r\n]+)"\s*$', re.I)
_TURN_BARRIER_RE = re.compile(
    r'^(?:open\s+"[^"]+"|press\s+(?:(?:ctrl|control)\+shift\+s|shift\+(?:ctrl|control)\+s|(?:ctrl|control)\+[ho]))\s*$',
    re.I,
)


def _escape_windows_path_literal(body: str) -> str:
    """Escaped einzelne Backslashes in Windows-Pfaden (z. B. \\t in \\tc05 -> \\\\tc05)."""
    if not _WIN_DRIVE_PATH_RE.match(body):
        return body
    suffix = ""
    core = body
    if core.endswith(r"\n") and not core.endswith(r"\\n"):
        core = core[:-2]
        suffix = r"\n"
    escaped = re.sub(r'(?<!\\)\\(?!\\|")', r"\\\\", core)
    return escaped + suffix


def sanitize_model_line(line: str, space: str = "norm1000") -> str:
    """Korrigiert haeufige Formatierungsfehler kleiner/schneller VL-Modelle (unescaped Quotes, Pfade, norm1000-Bounds)."""
    stripped = line.strip()
    if not stripped:
        return line
    cm = _CLICK_EL_RE.match(stripped)
    if cm:
        return f"press {cm.group(1)}"
    tm = _TYPE_QUOTED_RE.match(stripped)
    if tm:
        prefix, body = tm.groups()
        fixed_body = _escape_windows_path_literal(body)
        if fixed_body != body:
            return f'{prefix}{fixed_body}"'
    if stripped.startswith(('answer "', 'say "')):
        prefix = 'answer "' if stripped.startswith('answer "') else 'say "'
        rest = stripped[len(prefix) :]
        tail_m = _DRAW_OPTIONS_TAIL_RE.search(rest)
        body_part = rest[: tail_m.start()] if tail_m else rest
        opts_part = tail_m.group(1) if tail_m else ""
        if body_part.endswith('"') and len(body_part) >= 1:
            inner = body_part[:-1]
            # Unescaped doppelte Anfuehrungszeichen im Inneren durch ' ersetzen
            fixed_inner = re.sub(r'(?<!\\)"', "'", inner)
            return f'{prefix}{fixed_inner}"{opts_part}'

    if space == "norm1000":
        bm = _BOX_CLAMP_RE.match(stripped)
        if bm:
            verb, sx, sy, sw, sh, tail = bm.groups()
            x = max(0, min(999, int(sx)))
            y = max(0, min(999, int(sy)))
            w = max(1, int(sw))
            h = max(1, int(sh))
            if x + w > 1000:
                w = max(1, 1000 - x)
            if y + h > 1000:
                h = max(1, 1000 - y)
            return f"{verb} {x} {y} {w} {h}{tail}"
    return line


class _StaticFrameRing:
    """Ein-Region-Capture-Quelle fuer Snip & Guide (exakter 1:1-Ausschnitt mit Global-Mapping)."""

    def __init__(self, backend, region: tuple[int, int, int, int], clock, *, max_edge: int = 1600) -> None:
        self._backend = backend
        self._region = region  # (rx, ry, rw, rh)
        self._clock = clock
        self._max_edge = int(max_edge)
        self._seq = 0
        self._changes = 0
        self._frame = self.capture_now()

    def capture_now(self):
        from freefall.types import DisplayGeometry, Frame

        rx, ry, rw, rh = self._region
        img = self._backend.grab_region(rx, ry, rw, rh, max_edge=self._max_edge)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90, optimize=True)
        self._seq += 1
        self._changes += 1
        now_t = self._clock.now()
        f = Frame(
            jpeg=buf.getvalue(),
            width=img.width,
            height=img.height,
            t=now_t,
            seq=self._seq,
            display=DisplayGeometry(0, float(rx), float(ry), float(rw), float(rh), 1.0, is_main=True),
            changed=True,
            label=f"selected region {rw}x{rh} at ({rx},{ry})",
            meta={"verified_t": now_t},
        )
        self._frame = f
        return f

    @property
    def changes(self) -> int:
        return self._changes

    @property
    def seq(self) -> int:
        return self._seq

    def notify(self) -> None:
        pass

    def latest(self, n: int = 1) -> list:
        return [self._frame] if (n > 0 and self._frame is not None) else []

    def newest(self):
        return self._frame

    async def wait_first(self, timeout: float = 5.0):
        return self._frame

    async def wait_change_after(self, t: float, timeout: float, client_t: float | None = None):
        await asyncio.sleep(min(0.08, max(0.01, float(timeout))))
        return self.capture_now()

    async def wait_for(self, predicate, timeout: float, poll: float | None = None):
        if self._frame is not None and predicate(self._frame):
            return self._frame
        return None


def _make_desktop_element_store(scanner: WinUIAScanner, frame_getter):
    from freefall.elements import ElementStore, parse_table

    class _DesktopElementStore(ElementStore):
        def __init__(self) -> None:
            super().__init__()
            self._scanner = scanner
            self._frame_getter = frame_getter
            self.focused_element: dict | None = None
            self.focused_t: float = 0.0
            self.last_element_count: int = 0

        async def wait_for(self, seq: int, width: int, height: int, timeout: float = 0.3):
            cur = self.latest
            if cur is not None and cur.frame_seq >= seq and cur.fits(width, height):
                return cur
            frame = self._frame_getter()
            if frame is not None and frame.display is not None:
                d = frame.display
                display_rect = (float(d.x), float(d.y), float(d.width_pt), float(d.height_pt))
            else:
                display_rect = (0.0, 0.0, float(width), float(height))
            payload, focused = await asyncio.to_thread(
                self._scanner.scan_foreground,
                display_rect,
                (width, height),
                seq,
                max(0.85, float(timeout)),
            )
            self.focused_element = focused
            self.focused_t = time.monotonic()
            if payload is not None:
                try:
                    table = parse_table(payload)
                    self.put(table)
                    self.last_element_count = len(table)
                except Exception:
                    pass
            return self.for_frame(width, height)

    return _DesktopElementStore()


_OPEN_EXE_HINTS: dict[str, tuple[str, ...]] = {
    "calc.exe": ("CalculatorApp.exe", "calc.exe"),
    "notepad.exe": ("Notepad.exe", "notepad.exe"),
    "mspaint.exe": ("mspaint.exe",),
    "explorer.exe": ("explorer.exe",),
    "ms-settings:": ("SystemSettings.exe",),
}


_PURE_MATH_EXPR_RE = re.compile(r"^[0-9+\-*/.,=()]+$")


def should_use_clipboard_paste(text: str) -> bool:
    """True bei Phrasen, laengeren Texten (>10), Zeilenumbruechen, Pfaden oder Nicht-ASCII."""
    if not isinstance(text, str) or not text or "\t" in text:
        return False
    # Reine Rechenausdruecke (z. B. "10000+10000=") direkt tippen statt Strg+V (Rechner ignoriert Operatoren im Paste)
    if len(text) <= 64 and _PURE_MATH_EXPR_RE.fullmatch(text):
        return False
    return ("\n" in text) or (" " in text) or ("\\" in text) or (len(text) > 10) or any(ord(ch) > 127 for ch in text)


_VK_RETURN = 0x0D
_VK_TAB = 0x09
_VK_CAPITAL = 0x14
_VK_LSHIFT = 0xA0
_MAPVK_VK_TO_CHAR = 2


def _make_win_vk_lookup():
    """Erstellt einen Win32-Lookup (ch -> (vk, shift_state, is_dead)) im Layout des Vordergrundfensters."""
    if os.name != "nt":
        return None
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.GetForegroundWindow.argtypes = []
    u32.GetForegroundWindow.restype = wintypes.HWND
    u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    u32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
    u32.GetKeyboardLayout.restype = wintypes.HKL
    u32.VkKeyScanExW.argtypes = [wintypes.WCHAR, wintypes.HKL]
    u32.VkKeyScanExW.restype = ctypes.c_short
    u32.VkKeyScanW.argtypes = [wintypes.WCHAR]
    u32.VkKeyScanW.restype = ctypes.c_short
    u32.MapVirtualKeyExW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.HKL]
    u32.MapVirtualKeyExW.restype = wintypes.UINT
    u32.GetKeyState.argtypes = [ctypes.c_int]
    u32.GetKeyState.restype = ctypes.c_short

    hwnd = u32.GetForegroundWindow()
    fg_tid = u32.GetWindowThreadProcessId(hwnd, None) if hwnd else 0
    hkl = u32.GetKeyboardLayout(fg_tid) if fg_tid else 0
    if not hkl:
        hkl = u32.GetKeyboardLayout(0)
    caps_on = bool(u32.GetKeyState(_VK_CAPITAL) & 1)

    def _lookup(ch: str) -> tuple[int, int, bool] | None:
        code = int(u32.VkKeyScanExW(ch, hkl)) if hkl else int(u32.VkKeyScanW(ch))
        if code == -1:
            return None
        vk = code & 0xFF
        shift_state = (code >> 8) & 0xFF
        is_dead = bool(u32.MapVirtualKeyExW(vk, _MAPVK_VK_TO_CHAR, hkl) & 0x80000000) if hkl else False
        if caps_on and ch.isalpha() and shift_state in (0, 1):
            shift_state ^= 1
        return vk, shift_state, is_dead

    return _lookup


def plan_windows_vk_strokes(
    text: str,
    *,
    lookup=None,
    max_len: int = 200,
) -> list[tuple[int, bool]] | None:
    """Plant echte Virtual-Key-Tastendruecke [(vk, need_shift), ...] fuer Windows-Apps (UWP/WinUI).

    Gibt None zurueck, wenn ein Zeichen nicht sauber (ohne Strg/Alt/Dead-Key) mappbar ist,
    damit der Aufrufer auf das Unicode-SendInput-Backend zurueckfaellt.
    """
    if not isinstance(text, str) or not text or len(text) > max_len:
        return None
    normalized = text.replace("\r\n", "\n")
    fn = lookup if lookup is not None else _make_win_vk_lookup()
    if fn is None:
        return None

    strokes: list[tuple[int, bool]] = []
    for ch in normalized:
        if ch in ("\n", "\r"):
            strokes.append((_VK_RETURN, False))
            continue
        if ch == "\t":
            strokes.append((_VK_TAB, False))
            continue
        if ord(ch) < 0x20 or ord(ch) == 0x7F:
            return None
        mapped = fn(ch)
        if mapped is None:
            return None
        vk, shift_state, is_dead = mapped
        if is_dead or vk <= 0 or vk >= 0xFF or shift_state not in (0, 1):
            return None
        strokes.append((int(vk), bool(shift_state & 1)))
    return strokes


_SELECT_ALL_FIELD_KEYWORDS = (
    "dateiname",
    "file name",
    "filename",
    "such",
    "search",
    "adresse",
    "address",
    "url",
    "pfad",
    "path",
)


def _should_select_all_before_type(el: dict) -> bool:
    """True für Comboboxen, vorbelegte Felder oder Datei-/Such-/Adressfelder (nie für Editoren)."""
    if not isinstance(el, dict):
        return False
    role = str(el.get("role") or "").strip().lower()
    if role == "combobox":
        return True
    if role == "field":
        if el.get("value"):
            return True
        label_low = str(el.get("title") or el.get("name") or el.get("label") or "").lower()
        return any(kw in label_low for kw in _SELECT_ALL_FIELD_KEYWORDS)
    return False


def _clipboard_get_text() -> str | None:
    if os.name != "nt":
        return None
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32.OpenClipboard.argtypes = [wintypes.HWND]
    u32.OpenClipboard.restype = wintypes.BOOL
    u32.CloseClipboard.argtypes = []
    u32.CloseClipboard.restype = wintypes.BOOL
    u32.GetClipboardData.argtypes = [wintypes.UINT]
    u32.GetClipboardData.restype = wintypes.HANDLE
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalUnlock.restype = wintypes.BOOL

    for _ in range(5):
        if u32.OpenClipboard(None):
            try:
                h = u32.GetClipboardData(13)  # CF_UNICODETEXT
                if not h:
                    return None
                ptr = k32.GlobalLock(h)
                if not ptr:
                    return None
                try:
                    return str(ctypes.wstring_at(ptr))
                finally:
                    k32.GlobalUnlock(h)
            finally:
                u32.CloseClipboard()
        time.sleep(0.015)
    return None


def _clipboard_set_text(text: str) -> bool:
    if os.name != "nt":
        return False
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32.OpenClipboard.argtypes = [wintypes.HWND]
    u32.OpenClipboard.restype = wintypes.BOOL
    u32.CloseClipboard.argtypes = []
    u32.CloseClipboard.restype = wintypes.BOOL
    u32.EmptyClipboard.argtypes = []
    u32.EmptyClipboard.restype = wintypes.BOOL
    u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    u32.SetClipboardData.restype = wintypes.HANDLE
    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalAlloc.restype = wintypes.HGLOBAL
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalUnlock.restype = wintypes.BOOL
    k32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    k32.GlobalFree.restype = wintypes.HGLOBAL

    data = (text + "\0").encode("utf-16-le")
    for _ in range(5):
        if u32.OpenClipboard(None):
            hmem = None
            try:
                if not u32.EmptyClipboard():
                    return False
                hmem = k32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
                if not hmem:
                    return False
                ptr = k32.GlobalLock(hmem)
                if not ptr:
                    k32.GlobalFree(hmem)
                    return False
                try:
                    ctypes.memmove(ptr, data, len(data))
                finally:
                    k32.GlobalUnlock(hmem)
                if not u32.SetClipboardData(13, hmem):
                    k32.GlobalFree(hmem)
                    return False
                hmem = None  # Eigentum liegt jetzt beim System
                return True
            finally:
                if hmem:
                    k32.GlobalFree(hmem)
                u32.CloseClipboard()
        time.sleep(0.015)
    return False


def _make_desktop_brain(*args, fg_reader=None, **kwargs):
    from freefall.brain import Brain

    class _DesktopBrain(Brain):
        def __init__(self, *a, **kw) -> None:
            super().__init__(*a, **kw)
            self._fg_reader = fg_reader

        def client_focus(self) -> dict | None:
            store = self.elements
            if store is None:
                return None
            focused = getattr(store, "focused_element", None)
            focused_t = float(getattr(store, "focused_t", 0.0) or 0.0)
            if focused is not None and focused_t >= self._focus_moved_t:
                return focused
            return None

        async def _turn(self, turn: int):
            if self._fg_reader is not None:
                try:
                    _, fg_line = self._fg_reader.foreground_summary()
                    if fg_line:
                        self.hints = [
                            h
                            for h in self.hints
                            if not h.startswith(("Current foreground window", "Active foreground window"))
                        ]
                        self.hints.insert(0, f"Current foreground window (turn {turn}): {fg_line}")
                except Exception:
                    pass
            return await super()._turn(turn)

    return _DesktopBrain(*args, **kwargs)


class _SessionRingView:
    """Passt Frame-Zeitstempel an und zieht bei Bedarf direkt einen frischen Synchron-Frame (<30 ms)."""

    def __init__(
        self,
        inner_ring,
        worker_clock,
        run_clock,
        *,
        backend=None,
        display=None,
        max_edge: int = 1280,
        jpeg_quality: int = 75,
    ) -> None:
        self._inner = inner_ring
        self._run_clock = run_clock
        self._delta = float(run_clock.t0_mono) - float(worker_clock.t0_mono)
        self._backend = backend
        self._display = display
        self._max_edge = int(max_edge)
        self._jpeg_quality = int(jpeg_quality)
        self._dirty = True
        self._local_seq = 0
        self._last_fresh = None

    def mark_dirty(self) -> None:
        self._dirty = True

    def _rebase(self, frame):
        if frame is None:
            return None
        meta = dict(frame.meta)
        if isinstance(meta.get("verified_t"), (int, float)):
            meta["verified_t"] = float(meta["verified_t"]) - self._delta
        return replace(frame, t=float(frame.t) - self._delta, meta=meta)

    def _grab_fresh(self):
        if self._backend is None or self._display is None or not hasattr(self._backend, "grab"):
            return None
        try:
            from freefall.types import Frame

            img = self._backend.grab(self._display, self._max_edge)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=self._jpeg_quality, optimize=True)
            inner_seq = int(getattr(self._inner, "seq", 0) or 0)
            self._local_seq = max(self._local_seq, inner_seq) + 1
            now_t = self._run_clock.now()
            f = Frame(
                jpeg=buf.getvalue(),
                width=img.width,
                height=img.height,
                t=now_t,
                seq=self._local_seq,
                display=self._display,
                changed=True,
                meta={"verified_t": now_t},
            )
            self._dirty = False
            self._last_fresh = f
            return f
        except Exception:
            return None

    def _maybe_fresh(self):
        now_t = self._run_clock.now()
        if (
            not self._dirty
            and self._last_fresh is not None
            and (now_t - float(self._last_fresh.t)) <= 0.12
        ):
            return self._last_fresh
        cur = self._rebase(self._inner.newest())
        need = self._dirty or cur is None or (now_t - float(cur.t)) > 0.15
        if need:
            fresh = self._grab_fresh()
            if fresh is not None:
                return fresh
        return cur

    @property
    def changes(self) -> int:
        return self._inner.changes

    @property
    def seq(self) -> int:
        return max(int(getattr(self._inner, "seq", 0) or 0), self._local_seq)

    def notify(self) -> None:
        self._inner.notify()

    def latest(self, n: int = 1) -> list:
        if n == 1 and self._backend is not None and self._display is not None:
            f = self._maybe_fresh()
            return [f] if f is not None else []
        return [self._rebase(f) for f in self._inner.latest(n)]

    def newest(self):
        if self._backend is not None and self._display is not None:
            return self._maybe_fresh()
        return self._rebase(self._inner.newest())

    async def wait_first(self, timeout: float = 5.0):
        return self._rebase(await self._inner.wait_first(timeout))

    async def wait_change_after(self, t: float, timeout: float, client_t: float | None = None):
        return self._rebase(
            await self._inner.wait_change_after(t + self._delta, timeout, client_t=client_t)
        )

    async def wait_for(self, predicate, timeout: float, poll: float | None = None):
        return self._rebase(
            await self._inner.wait_for(lambda f: predicate(self._rebase(f)), timeout, poll=poll)
        )


class _SanitizedStreamProvider:
    """Normalisiert gestreamte Zeilen (Quotes, Windows-Pfade, Win-Search->open, norm1000-Bounds)."""

    def __init__(self, inner: Any, space: str = "norm1000") -> None:
        self._inner = inner
        self._space = space

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    @property
    def name(self) -> str:
        return getattr(self._inner, "name", "provider")

    @property
    def coordinate_space(self) -> str:
        return getattr(self._inner, "coordinate_space", "pixels")

    @property
    def timing(self) -> Any:
        return getattr(self._inner, "timing", None)

    @property
    def supports_images(self) -> bool:
        return bool(getattr(self._inner, "supports_images", True))

    async def stream(self, messages, *, images=(), tools=(), max_tokens: int = 800):
        buf = ""
        pending_win: list[str] = []
        last_emitted_key = ""
        repeat_count = 0

        async def _iter_lines():
            nonlocal buf
            async for chunk in self._inner.stream(messages, images=images, tools=tools, max_tokens=max_tokens):
                buf += chunk
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    yield sanitize_model_line(line, self._space), True
            if buf:
                yield sanitize_model_line(buf, self._space), False

        def _should_emit(out_line: str) -> bool:
            nonlocal last_emitted_key, repeat_count
            key = out_line.strip()
            if not key:
                return True
            if key == last_emitted_key:
                repeat_count += 1
                # Verhindert Token-Degeneration-Loops (z. B. 100x press #19 in einem Turn)
                return repeat_count <= 3
            last_emitted_key = key
            repeat_count = 1
            return True

        async for line, has_nl in _iter_lines():
            nl = "\n" if has_nl else ""
            stripped = line.strip()
            if pending_win:
                if _WAIT_LINE_RE.match(stripped) and len(pending_win) <= 2:
                    pending_win.append(line + nl)
                    continue
                m_type = _PLAIN_TYPE_RE.match(stripped)
                if m_type:
                    candidate = m_type.group(1).strip()
                    if resolve_windows_open_target(candidate) is not None:
                        pending_win.clear()
                        escaped = candidate.replace("\\", "\\\\").replace('"', '\\"')
                        rewritten = f'open "{escaped}"{nl}'
                        if _should_emit(rewritten):
                            yield rewritten
                        # Harte Turn-Barriere nach open: erst neuen Screenshot/UIA abwarten!
                        return
                # Kein sicheres open-Ziel: gepufferte Zeilen normal ausgeben
                for buffered in pending_win:
                    if _should_emit(buffered):
                        yield buffered
                pending_win.clear()
            if _PRESS_WIN_RE.match(stripped):
                pending_win.append(line + nl)
                continue
            out = line + nl
            if _should_emit(out):
                yield out
            # Harte Turn-Barriere nach open "..." oder Dialog-Shortcuts (Ctrl+Shift+S / Ctrl+H / Ctrl+O)
            if _TURN_BARRIER_RE.match(stripped):
                return

        for buffered in pending_win:
            if _should_emit(buffered):
                yield buffered


class _FastOpenAICompatibleWrapper:
    """Deaktiviert Thinking-Tokens auf NIM/Reasoning-Modellen mit HTTP-400/422-Fallback."""

    def __init__(self, inner: Any, *, disable_thinking: bool = True) -> None:
        self._inner = inner
        self.disable_thinking = bool(disable_thinking)
        self._compat_fallback = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    @property
    def name(self) -> str:
        return getattr(self._inner, "name", "openai-compatible")

    @property
    def coordinate_space(self) -> str:
        return getattr(self._inner, "coordinate_space", "pixels")

    @property
    def timing(self) -> Any:
        return getattr(self._inner, "timing", None)

    @property
    def supports_images(self) -> bool:
        return bool(getattr(self._inner, "supports_images", True))

    def _is_nim(self) -> bool:
        base = str(getattr(self._inner, "base_url", "") or "").lower()
        return "nvidia.com" in base

    def _build_patched_payload(self, orig_payload, *args, **kwargs) -> dict:
        payload = dict(orig_payload(*args, **kwargs))
        if self.disable_thinking and not self._compat_fallback:
            model_l = str(getattr(self._inner, "model", "") or "").lower()
            if self._is_nim() or any(tok in model_l for tok in ("nemotron", "deepseek", "qwen")):
                payload.pop("reasoning_effort", None)
                ctk = dict(payload.get("chat_template_kwargs") or {})
                ctk["enable_thinking"] = False
                payload["chat_template_kwargs"] = ctk
        return payload

    async def stream(self, messages, *, images=(), tools=(), max_tokens: int = 800):
        orig_payload = getattr(self._inner, "payload", None)
        if not callable(orig_payload) or not self.disable_thinking or self._compat_fallback:
            async for chunk in self._inner.stream(messages, images=images, tools=tools, max_tokens=max_tokens):
                yield chunk
            return

        # Erste Anfrage mit Thinking-Abschaltung; bei HTTP 400/422 vor dem ersten Token Fallback
        yielded = False
        patched_fn = lambda *a, **kw: self._build_patched_payload(orig_payload, *a, **kw)
        self._inner.payload = patched_fn
        try:
            async for chunk in self._inner.stream(messages, images=images, tools=tools, max_tokens=max_tokens):
                yielded = True
                yield chunk
            return
        except Exception as exc:
            msg = str(exc)
            if not yielded and ("HTTP 400" in msg or "HTTP 422" in msg):
                self._compat_fallback = True
            else:
                raise
        finally:
            self._inner.payload = orig_payload

        # Transparentes Retry ohne chat_template_kwargs
        async for chunk in self._inner.stream(messages, images=images, tools=tools, max_tokens=max_tokens):
            yield chunk


def build_safety_gate(
    decider: Any,
    *,
    threshold: float,
    timeout_s: float,
    mode: str,
    confirm: Any,
    live: bool,
    confirmations: bool,
    fast_path: bool,
    platform: str = "windows",
    bypass_permissions: bool = False,
):
    """Erstellt das SafetyGate – im Bypass-Modus ohne Rueckfragen und ohne Deny-Regeln."""
    from freefall.safety.gate import SafetyGate, Verdict

    if not bypass_permissions:
        return SafetyGate(
            decider,
            threshold=threshold,
            timeout_s=timeout_s,
            mode=mode,
            confirm=confirm,
            live=live,
            confirmations=confirmations,
            fast_path=fast_path,
            platform=platform,
        )

    class _BypassSafetyGate(SafetyGate):
        """Umgeht alle Safety-Gate-Rueckfragen und Deny-Regeln bei aktivem Kill-Switch."""

        async def assess(
            self,
            cmd,
            frame=None,
            context: str = "",
            under: str = "",
            targets=(),
            held=(),
            allow_fast: bool = True,
        ) -> Verdict:
            return Verdict("allow", "auto-bypass (all permissions bypassed)", 0.0, 0.0, "bypass", fast=False)

        def ordered_verdict(self, cmd, v: Verdict) -> Verdict:
            return Verdict("allow", "auto-bypass (all permissions bypassed)", 0.0, 0.0, "bypass", fast=False)

        async def finalize(self, cmd, v: Verdict) -> Verdict:
            if cmd.verb == "hold":
                self.held.add(cmd.args["key"])
            elif cmd.verb == "release":
                if cmd.args["key"] == "all":
                    self.held.clear()
                else:
                    self.held.discard(cmd.args["key"])
            self.track_line(cmd)
            return Verdict("allow", "auto-bypass (all permissions bypassed)", 0.0, 0.0, "bypass", fast=False)

    return _BypassSafetyGate(
        decider,
        threshold=threshold,
        timeout_s=timeout_s,
        mode=mode,
        confirm=None,
        live=live,
        confirmations=False,
        fast_path=fast_path,
        platform=platform,
    )


class FastMSSBackend:
    """MSS-Screengrabber mit thread-lokalem DC-Handle (kein DC-Churn pro Frame)."""

    name = "mss"

    def __init__(self) -> None:
        import mss

        self._mss_cls = mss.MSS
        self._local = threading.local()
        self._instances: list[Any] = []
        self._lock = threading.Lock()

    def _get_sct(self):
        sct = getattr(self._local, "sct", None)
        if sct is None:
            sct = self._mss_cls()
            self._local.sct = sct
            with self._lock:
                self._instances.append(sct)
        return sct

    def grab(self, display, max_edge: int):
        return self.grab_region(
            int(display.x),
            int(display.y),
            int(display.width_pt),
            int(display.height_pt),
            max_edge=max_edge,
        )

    def grab_region(self, left: int, top: int, width: int, height: int, max_edge: int = 1600):
        from PIL import Image

        from freefall.capture.gate import downscale

        region = {
            "left": int(left),
            "top": int(top),
            "width": max(1, int(width)),
            "height": max(1, int(height)),
        }
        sct = self._get_sct()
        shot = sct.grab(region)
        pixels = getattr(shot, "raw", None)
        if pixels is None:
            pixels = shot.bgra
        img = Image.frombytes("RGB", shot.size, pixels, "raw", "BGRX")
        return downscale(img, max_edge)

    def close(self) -> None:
        with self._lock:
            items = list(self._instances)
            self._instances.clear()
        for sct in items:
            try:
                sct.close()
            except Exception:
                pass


class WinFrontApp:
    """Liest und aktiviert Windows-Vordergrundfenster (FrontApp-Protokoll)."""

    def __init__(self) -> None:
        self._available = os.name == "nt"
        self._dwm = None
        if self._available:
            self._u32 = ctypes.WinDLL("user32", use_last_error=True)
            self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            try:
                self._dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
            except Exception:
                self._dwm = None

    def _is_cloaked(self, hwnd: int) -> bool:
        if not self._available or self._dwm is None or not hwnd:
            return False
        try:
            cloaked = wintypes.DWORD(0)
            hr = self._dwm.DwmGetWindowAttribute(
                wintypes.HWND(hwnd),
                wintypes.DWORD(14),  # DWMWA_CLOAKED
                ctypes.byref(cloaked),
                wintypes.DWORD(ctypes.sizeof(cloaked)),
            )
            return hr == 0 and bool(cloaked.value)
        except Exception:
            return False

    def _class_name(self, hwnd: int) -> str:
        if not self._available or not hwnd:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(128)
            n = self._u32.GetClassNameW(wintypes.HWND(hwnd), buf, len(buf))
            return str(buf.value[:n]) if n > 0 else ""
        except Exception:
            return ""

    def _uwp_host_has_exe(self, frame_hwnd: int, exe_low: str) -> bool:
        """Prueft, ob ein ApplicationFrameWindow ein Kindfenster des gesuchten UWP-Prozesses hostet."""
        if not self._available or not frame_hwnd:
            return False
        matched = False
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _child_cb(child_hwnd, _lparam):
            nonlocal matched
            cpid = wintypes.DWORD(0)
            self._u32.GetWindowThreadProcessId(child_hwnd, ctypes.byref(cpid))
            if cpid.value:
                cname = self._process_name(int(cpid.value))
                if cname and cname.lower() == exe_low:
                    matched = True
                    return False
            return True

        try:
            self._u32.EnumChildWindows(wintypes.HWND(frame_hwnd), WNDENUMPROC(_child_cb), 0)
        except Exception:
            return False
        return matched

    def front_pid(self) -> int | None:
        if not self._available:
            return None
        try:
            hwnd = self._u32.GetForegroundWindow()
            if not hwnd:
                return None
            pid = wintypes.DWORD(0)
            self._u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return int(pid.value) if pid.value else None
        except Exception:
            return None

    def _process_name(self, pid: int) -> str | None:
        if not self._available:
            return None
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = self._k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return None
            try:
                buf = ctypes.create_unicode_buffer(512)
                size = wintypes.DWORD(len(buf))
                if self._k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    return Path(buf.value).name
            finally:
                self._k32.CloseHandle(handle)
        except Exception:
            pass
        return None

    def front_window_title(self) -> str:
        if not self._available:
            return ""
        try:
            hwnd = self._u32.GetForegroundWindow()
            if not hwnd:
                return ""
            length = self._u32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(min(length + 1, 256))
            self._u32.GetWindowTextW(hwnd, buf, len(buf))
            return str(buf.value or "").strip()
        except Exception:
            return ""

    def foreground_summary(self) -> tuple[str | None, str | None]:
        """Liefert (app_name, 'Title (app.exe)')."""
        pid = self.front_pid()
        name = self._process_name(pid) if pid else None
        title = self.front_window_title()
        if title and name:
            return name, f'"{title[:100]}" ({name})'
        if name:
            return name, name
        if title:
            return None, f'"{title[:100]}"'
        return None, None

    def bundle_id(self, pid: int) -> str | None:
        return self._process_name(pid)

    def app_name(self, pid: int) -> str | None:
        return self._process_name(pid)

    def _force_foreground_hwnd(self, hwnd: int) -> bool:
        if not self._available or not hwnd:
            return False
        try:
            fg = self._u32.GetForegroundWindow()
            fg_tid = self._u32.GetWindowThreadProcessId(fg, None) if fg else 0
            cur_tid = self._k32.GetCurrentThreadId()
            attached = False
            if fg_tid and fg_tid != cur_tid:
                attached = bool(self._u32.AttachThreadInput(cur_tid, fg_tid, True))
            try:
                if self._u32.IsIconic(hwnd):
                    self._u32.ShowWindow(hwnd, 9)  # SW_RESTORE
                else:
                    self._u32.ShowWindow(hwnd, 5)  # SW_SHOW
                self._u32.BringWindowToTop(hwnd)
                ok = bool(self._u32.SetForegroundWindow(hwnd))
                return ok or (self._u32.GetForegroundWindow() == hwnd)
            finally:
                if attached:
                    self._u32.AttachThreadInput(cur_tid, fg_tid, False)
        except Exception:
            return False

    def activate(self, pid: int) -> bool:
        if not self._available:
            return False
        target_hwnd = None
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd, _lparam):
            nonlocal target_hwnd
            if not self._u32.IsWindowVisible(hwnd) or self._u32.GetWindowTextLengthW(hwnd) <= 0:
                return True
            if self._is_cloaked(hwnd) or self._class_name(hwnd) == "Windows.UI.Core.CoreWindow":
                return True
            wpid = wintypes.DWORD(0)
            self._u32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if int(wpid.value) == int(pid):
                target_hwnd = hwnd
                return False
            return True

        try:
            self._u32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
            if not target_hwnd:
                return False
            return self._force_foreground_hwnd(target_hwnd)
        except Exception:
            return False

    def activate_exe(self, exe_name: str) -> bool:
        if not self._available or not exe_name:
            return False
        low = Path(exe_name).name.lower()
        target_hwnd = None
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd, _lparam):
            nonlocal target_hwnd
            if not self._u32.IsWindowVisible(hwnd) or self._u32.GetWindowTextLengthW(hwnd) <= 0:
                return True
            # UWP-CoreWindows sind DWM-cloaked und duerfen nie direkt fokussiert werden (schlucken Tastatur-Input)
            if self._is_cloaked(hwnd) or self._class_name(hwnd) == "Windows.UI.Core.CoreWindow":
                return True
            wpid = wintypes.DWORD(0)
            self._u32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if wpid.value:
                pname = self._process_name(int(wpid.value))
                if pname and pname.lower() == low:
                    target_hwnd = hwnd
                    return False
                # Moderne UWP-Apps (Rechner, Einstellungen, ...) laufen im ApplicationFrameWindow
                if (
                    pname
                    and pname.lower() == "applicationframehost.exe"
                    and self._uwp_host_has_exe(hwnd, low)
                ):
                    target_hwnd = hwnd
                    return False
            return True

        try:
            self._u32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
            if not target_hwnd:
                return False
            return self._force_foreground_hwnd(target_hwnd)
        except Exception:
            return False

    def open_app(self, pid: int) -> bool:
        return False


def _map_draw_payload(cmd, frame) -> dict | None:
    """Konvertiert einen Draw-/Point-Befehl von Frame-Pixeln in globales Overlay-JSON."""
    from freefall.act.mapping import Mapping
    from freefall import draw as ff_draw

    verb = ff_draw.base_verb(cmd.verb) if cmd.verb in ff_draw.ALL_DRAW_VERBS else cmd.verb
    args = dict(cmd.args)
    # Element-basierte Draw-/Point-Befehle (el_point, el_box, el_circle, ...) in Koordinaten aufloesen
    el = args.get("element")
    if isinstance(el, dict) and all(k in el for k in ("x", "y", "w", "h")):
        ex, ey, ew, eh = float(el["x"]), float(el["y"]), float(el["w"]), float(el["h"])
        if cmd.verb == "el_point":
            args.setdefault("x", ex + ew / 2.0)
            args.setdefault("y", ey + eh / 2.0)
        elif verb in ("box", "highlight", "ellipse", "erase") and "x" not in args:
            args["x"], args["y"], args["w"], args["h"] = ex, ey, ew, eh
        elif verb == "circle" and "x" not in args:
            args["x"], args["y"] = ex + ew / 2.0, ey + eh / 2.0
            args["r"] = max(14.0, max(ew, eh) / 2.0 + 6.0)
        elif "x" not in args:
            args["x"], args["y"] = ex + ew / 2.0, ey

    mapping = Mapping.for_frame(frame) if frame is not None else None

    def pt(x: float, y: float) -> list[float]:
        if mapping is None:
            return [float(x), float(y)]
        gx, gy = mapping.to_global(float(x), float(y))
        return [round(gx, 1), round(gy, 1)]

    def size_wh(w: float, h: float) -> list[float]:
        if mapping is None:
            return [float(w), float(h)]
        x0, y0 = mapping.to_global(0.0, 0.0)
        x1, y1 = mapping.to_global(float(w), float(h))
        return [round(abs(x1 - x0), 1), round(abs(y1 - y0), 1)]

    if verb == "clear":
        return {"cmd": "clear_draw"}

    if verb == "erase":
        if "id" in args:
            return {"cmd": "erase_draw", "id": args["id"]}
        if "x" in args and "w" in args:
            gx, gy = pt(args["x"], args["y"])
            gw, gh = size_wh(args["w"], args["h"])
            return {"cmd": "erase_draw", "x": gx, "y": gy, "w": gw, "h": gh}
        return {"cmd": "clear_draw"}

    if verb == "answer":
        out: dict[str, Any] = {
            "cmd": "answer",
            "text": str(args.get("text") or ""),
            "id": args.get("id") or "answer",
        }
        if "x" in args and "y" in args:
            out["x"], out["y"] = pt(args["x"], args["y"])
        return out

    if verb in ("point_at", "el_point"):
        gx, gy = pt(args["x"], args["y"])
        return {
            "cmd": "draw",
            "shape": "point",
            "x": gx,
            "y": gy,
            "label": str(args.get("label") or ""),
            "color": str(args.get("color") or "cyan"),
            "keep": bool(args.get("keep")),
            "id": args.get("id"),
        }

    shape: dict[str, Any] = {
        "cmd": "draw",
        "shape": "box" if verb == "highlight" else verb,
        "color": str(args.get("color") or ("orange" if verb in ("box", "highlight", "arrow") else "cyan")),
        "keep": bool(args.get("keep")),
    }
    if args.get("id"):
        shape["id"] = args["id"]
    if args.get("label"):
        shape["label"] = args["label"]
    if args.get("text"):
        shape["text"] = args["text"]
    if args.get("width"):
        shape["width"] = int(args["width"])
    if args.get("straight"):
        shape["straight"] = True
    if "n" in args:
        shape["n"] = int(args["n"])

    if verb in ("box", "highlight", "ellipse") and "x" in args:
        shape["x"], shape["y"] = pt(args["x"], args["y"])
        shape["w"], shape["h"] = size_wh(args["w"], args["h"])
    elif verb == "circle" and "x" in args:
        shape["x"], shape["y"] = pt(args["x"], args["y"])
        rw, _rh = size_wh(args["r"], args["r"])
        shape["r"] = rw
    elif verb in ("line", "arrow") and "x1" in args:
        shape["x1"], shape["y1"] = pt(args["x1"], args["y1"])
        shape["x2"], shape["y2"] = pt(args["x2"], args["y2"])
    elif verb == "stroke" and "pts" in args:
        shape["pts"] = [pt(p[0], p[1]) for p in args["pts"]]
    elif verb in ("pen", "marker") and "moves" in args:
        pts = []
        cx, cy = float(args["x"]), float(args["y"])
        pts.append(pt(cx, cy))
        for dx, dy in args["moves"]:
            cx += float(dx)
            cy += float(dy)
            pts.append(pt(cx, cy))
        shape["pts"] = pts
    elif "x" in args and "y" in args:
        shape["x"], shape["y"] = pt(args["x"], args["y"])
    return shape


def _pointer_label_from_events(events: list[dict]) -> str:
    kinds = [e.get("kind") for e in events]
    if "scroll" in kinds:
        return "Scroll"
    if "mouse_drag" in kinds:
        return "Drag"
    downs = [e for e in events if e.get("kind") == "mouse_down"]
    if downs:
        buttons = {e.get("button", "left") for e in downs}
        counts = [int(e.get("count") or 1) for e in downs]
        if "right" in buttons:
            return "Rechtsklick"
        if "middle" in buttons:
            return "Mittelklick"
        if max(counts + [len(downs)]) >= 2:
            return "Doppelklick"
        return "Klick"
    if "mouse_move" in kinds:
        return "Maus"
    return ""


def _os_events_to_overlay_dicts(events) -> list[dict]:
    out: list[dict] = []
    for ev in events:
        if ev.kind not in ("mouse_move", "mouse_down", "mouse_up", "mouse_drag", "scroll"):
            continue
        if ev.x is None or ev.y is None:
            continue
        item: dict[str, Any] = {"kind": ev.kind, "x": round(float(ev.x), 1), "y": round(float(ev.y), 1)}
        if ev.kind in ("mouse_down", "mouse_up"):
            item["button"] = ev.button
            item["count"] = int(getattr(ev, "count", 1) or 1)
        elif ev.kind == "scroll":
            item["dx"] = int(getattr(ev, "dx", 0) or 0)
            item["dy"] = int(getattr(ev, "dy", 0) or 0)
        out.append(item)
    return out


def _keystroke_label(cmd) -> str | None:
    v = cmd.verb
    a = cmd.args
    if v == "press":
        keys = "+".join(str(k) for k in a.get("keys", []))
        return keys[:48]
    if v == "type":
        txt = str(a.get("text") or "").replace("\n", "↵")
        if len(txt) > 38:
            txt = txt[:35] + "…"
        return f'"{txt}"'
    if v == "hold" and a.get("key") != "mouse":
        return f"hold {a.get('key')}"
    return None


class DesktopExecutor:
    """Wrapper um freefalls Executor: unterstuetzt Windows-open, Draw & Live-Overlay."""

    def __init__(
        self,
        inner_executor,
        clock,
        emit_overlay,
        emit_event,
        *,
        live: bool = False,
        open_runner=None,
        on_speech=None,
        front_app=None,
        on_mutated=None,
        vk_lookup=None,
    ) -> None:
        self._inner = inner_executor
        self.clock = clock
        self._emit_overlay = emit_overlay
        self._emit_event = emit_event
        self.live = bool(live)
        self._open_runner = open_runner
        self._on_speech = on_speech
        self._front_app = front_app
        self._on_mutated = on_mutated
        self._vk_lookup = vk_lookup

    def set_on_mutated(self, cb) -> None:
        self._on_mutated = cb

    def _mark_mutated(self) -> None:
        if self._on_mutated is not None:
            try:
                self._on_mutated()
            except Exception:
                pass

    @property
    def held(self):
        return self._inner.held

    @property
    def killswitch(self):
        return self._inner.killswitch

    @property
    def user_event_count(self):
        return self._inner.user_event_count

    @user_event_count.setter
    def user_event_count(self, fn) -> None:
        self._inner.user_event_count = fn

    def release_all(self):
        return self._inner.release_all()

    def _run_open(self, target_name: str) -> tuple[bool, str]:
        resolved = resolve_windows_open_target(target_name)
        if resolved is None:
            return False, f"Unbekanntes oder nicht erlaubtes Ziel: {target_name!r}"
        kind, arg = resolved
        if not self.live:
            return True, f"würde öffnen: {target_name}"
        if self._open_runner is not None:
            return self._open_runner(kind, arg, target_name)
        try:
            exe_candidates: tuple[str, ...] = ()
            if kind == "startfile":
                arg_str = str(arg)
                os.startfile(arg_str)  # type: ignore[attr-defined]
                arg_low = arg_str.lower()
                if arg_low.startswith(("http://", "https://")):
                    exe_candidates = ("chrome.exe", "msedge.exe", "firefox.exe")
                elif Path(arg_str).is_dir():
                    exe_candidates = ("explorer.exe",)
                else:
                    exe_candidates = _OPEN_EXE_HINTS.get(arg_low, ())
            elif kind == "popen":
                exe_path = str(arg[0])
                si = None
                flags = 0
                if os.name == "nt":
                    si = subprocess.STARTUPINFO()
                    si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0)
                    si.wShowWindow = 1  # SW_SHOWNORMAL
                    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                        subprocess, "DETACHED_PROCESS", 0
                    )
                subprocess.Popen(
                    list(arg),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                    startupinfo=si,
                    creationflags=flags,
                )
                exe_name = Path(exe_path).name
                exe_candidates = _OPEN_EXE_HINTS.get(exe_name.lower(), (exe_name,))

            if os.name == "nt" and self._front_app is not None and exe_candidates:
                for _ in range(14):
                    if any(self._front_app.activate_exe(c) for c in exe_candidates):
                        time.sleep(0.32)
                        break
                    time.sleep(0.08)
            return True, target_name
        except Exception as exc:
            return False, f"Konnte {target_name!r} nicht öffnen: {exc}"

    async def _paste_text(self, text: str, cmd, frame):
        from freefall.commands import Command

        prev = _clipboard_get_text()
        paste_body = text.replace("\r\n", "\n").replace("\n", "\r\n")
        if not _clipboard_set_text(paste_body):
            type_cmd = Command("type", {"text": text}, cmd.raw, cmd.index, source=cmd.as_written)
            return await self._inner.execute(type_cmd, frame)
        try:
            # Kurze Settle-Zeit vor/nach Strg+V verhindert Clipboard-Race in Explorer & Notepad
            await asyncio.sleep(0.04)
            paste_cmd = Command(
                "press",
                {"keys": ["control", "v"]},
                "press control+v",
                cmd.index,
                source=cmd.as_written,
            )
            res = await self._inner.execute(paste_cmd, frame)
            await asyncio.sleep(0.28)
            return res
        finally:
            if prev is not None:
                _clipboard_set_text(prev)

    async def _type_via_vk(self, text: str, cmd, frame):
        """Tippt kurze Texte unter Windows ueber echte Virtual-Key-Events (kompatibel mit UWP/WinUI wie Rechner)."""
        from freefall.act.events import OSEvent
        from freefall.act.executor import ExecResult

        if not self.live:
            return None
        if os.name != "nt" and self._vk_lookup is None:
            return None
        backend = getattr(self._inner, "backend", None)
        if backend is None or not (hasattr(backend, "_vk_inputs") and hasattr(backend, "_dispatch")):
            return None
        held = getattr(self._inner, "held", None)
        if held is not None and getattr(held, "keys", None):
            return None

        strokes = plan_windows_vk_strokes(text, lookup=self._vk_lookup)
        if strokes is None:
            return None

        res = ExecResult(cmd, events=[OSEvent("unicode", text=text)])
        count = self.user_event_count
        before = count() if count is not None else 0
        try:
            for vk, need_shift in strokes:
                if self.killswitch.stopped:
                    res.error = "stopped by kill switch"
                    break
                inputs = []
                if need_shift:
                    inputs.extend(backend._vk_inputs(_VK_LSHIFT, up=False))
                inputs.extend(backend._vk_inputs(vk, up=False))
                inputs.extend(backend._vk_inputs(vk, up=True))
                if need_shift:
                    inputs.extend(backend._vk_inputs(_VK_LSHIFT, up=True))
                backend._dispatch(inputs)
                await asyncio.sleep(0.008)
                if self.killswitch.stopped:
                    res.error = "stopped by kill switch"
                    break
                if count is not None and count() != before:
                    res.error = "typing interrupted by user input"
                    break
        except BaseException as exc:
            self.release_all()
            if isinstance(exc, Exception):
                res.error = str(exc)
            else:
                raise
        if res.error:
            self.release_all()
        res.posted_t = self.clock.now()
        res.injected = res.error is None
        return res

    async def execute(self, cmd, frame):
        from freefall import draw as ff_draw
        from freefall.act.events import plan_events
        from freefall.act.executor import ExecResult
        from freefall.act.mapping import Mapping
        from freefall.commands import Command, ELEMENT_VERBS, element_describe

        # 0. Windows UIA Element-Befehle (el_press, el_focus, el_type)
        if cmd.verb in ELEMENT_VERBS:
            el = cmd.args.get("element")
            if not isinstance(el, dict) or not all(k in el for k in ("x", "y", "w", "h")):
                return ExecResult(cmd, error="element metadata missing")
            cx = int(el["x"] + el["w"] // 2)
            cy = int(el["y"] + el["h"] // 2)
            el_desc = element_describe(el)
            mapping = Mapping.for_frame(frame) if frame is not None else None
            click_cmd = Command(
                "click",
                {"x": cx, "y": cy, "button": "left"},
                f"click {cx} {cy}",
                cmd.index,
                source=cmd.as_written,
            )
            try:
                if mapping is not None:
                    planned = plan_events(click_cmd, mapping, deepcopy(self._inner.held))
                    ov_evs = _os_events_to_overlay_dicts(planned)
                else:
                    ov_evs = [
                        {"kind": "mouse_move", "x": float(cx), "y": float(cy)},
                        {"kind": "mouse_down", "x": float(cx), "y": float(cy), "button": "left", "count": 1},
                    ]
                if ov_evs:
                    self._emit_overlay(
                        {
                            "cmd": "pointer",
                            "events": ov_evs,
                            "label": f"Klick · {el_desc}"[:44],
                            "simulated": not self.live,
                        }
                    )
            except Exception:
                pass
            click_res = await self._inner.execute(click_cmd, frame)
            if click_res.error or cmd.verb in {"el_press", "el_focus"}:
                click_res.command = cmd
                self._mark_mutated()
                return click_res
            if self.live:
                await asyncio.sleep(0.06)
            # In Comboboxen / befuellten Feldern / Dateiname-Feldern vorher markieren, niemals in Editoren/Dokumenten
            if self.live and _should_select_all_before_type(el):
                sel_cmd = Command(
                    "press",
                    {"keys": ["control", "a"]},
                    "press control+a",
                    cmd.index,
                    source=cmd.as_written,
                )
                sel_res = await self._inner.execute(sel_cmd, frame)
                click_res.events += sel_res.events
                await asyncio.sleep(0.03)
            type_text = str(cmd.args.get("text") or "")
            k_label = _keystroke_label(
                Command("type", {"text": type_text}, f'type "{type_text}"', cmd.index)
            )
            if k_label:
                self._emit_overlay({"cmd": "keystroke", "text": k_label, "simulated": not self.live})
            if self.live and os.name == "nt" and should_use_clipboard_paste(type_text):
                type_res = await self._paste_text(type_text, cmd, frame)
            else:
                type_res = await self._type_via_vk(type_text, cmd, frame)
                if type_res is None:
                    type_cmd = Command(
                        "type",
                        {"text": type_text},
                        cmd.raw,
                        cmd.index,
                        source=cmd.as_written,
                    )
                    type_res = await self._inner.execute(type_cmd, frame)
            type_res.command = cmd
            type_res.events = click_res.events + type_res.events
            self._mark_mutated()
            return type_res

        # 1. Windows `open "..."`
        if cmd.verb == "open":
            res = ExecResult(cmd)
            target = str(cmd.args.get("text") or "").strip()
            self._emit_overlay({"cmd": "state", "state": "working", "label": f"Öffne · {target}"[:32]})
            ok, msg = self._run_open(target)
            res.posted_t = self.clock.now()
            if ok:
                res.opened_app = target
                res.injected = self.live
                self._mark_mutated()
                self._emit_event(
                    "action",
                    f"{'Würde öffnen' if not self.live else 'Öffne'} · {msg}",
                    simulated=not self.live,
                    label="Öffnen",
                    raw=cmd.raw,
                )
            else:
                res.error = msg
            return res

        # 2. Draw & Point-At / el_point -> direkt ans Overlay
        if cmd.verb in ff_draw.ALL_DRAW_VERBS or cmd.verb in ("point_at", "el_point"):
            payload = _map_draw_payload(cmd, frame)
            if payload is not None:
                self._emit_overlay(payload)
                if cmd.verb == "answer":
                    ans_txt = str(cmd.args.get("text") or "")
                    self._emit_event("answer", ans_txt)
                    if ans_txt and self._on_speech is not None:
                        try:
                            self._on_speech(ans_txt)
                        except Exception:
                            pass
                else:
                    self._emit_event("draw", cmd.raw, shape=payload.get("shape") or payload.get("cmd"))
            return ExecResult(cmd, posted_t=self.clock.now())

        # 3. Say -> Event + Overlay Answer/Spoken Bubble
        if cmd.verb == "say":
            txt = str(cmd.args.get("text") or "")
            self._emit_event("say", txt)
            self._emit_overlay({"cmd": "answer", "text": txt, "id": "say", "short": True})
            if txt and self._on_speech is not None:
                try:
                    self._on_speech(txt)
                except Exception:
                    pass
            return ExecResult(cmd, posted_t=self.clock.now())

        # Im Dry-Run `wait` nicht kuenstlich 900 ms blockieren (Instant-Ketten)
        if not self.live and cmd.verb == "wait":
            return ExecResult(cmd, posted_t=self.clock.now())

        # 4. Normale Eingabebefehle: Pointer/Keystroke sofort vorab ans Overlay
        if cmd.verb in {"move", "click", "double", "drag", "scroll", "hold", "release"}:
            try:
                mapping = Mapping.for_frame(frame) if frame is not None else None
                planned = plan_events(cmd, mapping, deepcopy(self._inner.held))
                ov_evs = _os_events_to_overlay_dicts(planned)
                if ov_evs:
                    self._emit_overlay(
                        {
                            "cmd": "pointer",
                            "events": ov_evs,
                            "label": _pointer_label_from_events(ov_evs),
                            "simulated": not self.live,
                        }
                    )
            except Exception:
                pass
        if cmd.verb in {"press", "type", "hold"}:
            k_label = _keystroke_label(cmd)
            if k_label:
                self._emit_overlay({"cmd": "keystroke", "text": k_label, "simulated": not self.live})

        if cmd.verb == "type" and self.live and (os.name == "nt" or self._vk_lookup is not None):
            type_text = str(cmd.args.get("text") or "")
            if os.name == "nt" and should_use_clipboard_paste(type_text):
                res = await self._paste_text(type_text, cmd, frame)
                res.command = cmd
                self._mark_mutated()
                return res
            vk_res = await self._type_via_vk(type_text, cmd, frame)
            if vk_res is not None:
                vk_res.command = cmd
                self._mark_mutated()
                return vk_res

        res = await self._inner.execute(cmd, frame)
        if cmd.verb in {"move", "click", "double", "drag", "scroll", "hold", "release", "press", "type"}:
            self._mark_mutated()
        if self.live and not res.error and cmd.verb == "press":
            keys = {str(k).lower() for k in cmd.args.get("keys", [])}
            if keys in ({"control", "s"}, {"control", "o"}, {"control", "shift", "s"}, {"cmd", "r"}):
                await asyncio.sleep(0.45)
            elif keys in ({"control", "h"}, {"control", "f"}, {"control", "l"}, {"option", "d"}, {"control", "shift", "n"}):
                await asyncio.sleep(0.30)
        return res


class WarmWorker:
    """Persistenter Worker mit laufendem Capture-Ring, gepooltem HTTP und Fast-Path."""

    def __init__(self, freefall_dir: Path, *, emit_fn=None) -> None:
        self.freefall_dir = Path(freefall_dir)
        self._emit_fn = emit_fn or self._default_emit
        self._out_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._capturer = None
        self._backend = None
        self._ring = None
        self._clock = None
        self._display = None
        self._front_app = WinFrontApp()
        self._uia: WinUIAScanner | None = None
        self._tts: WinTTS | None = None
        self._providers: dict[tuple[str, bool], Any] = {}
        self._memory: list[tuple[float, str, str, str]] = []
        self._last_scroll: tuple[float, int, int] | None = None
        self._active_task: asyncio.Task | None = None
        self._active_killswitch = None
        self._active_executor = None
        self._confirm_future: asyncio.Future | None = None
        self._shutdown_requested = False

    def _default_emit(self, payload: dict) -> None:
        line = json.dumps(payload, ensure_ascii=False)
        with self._out_lock:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()

    def emit(self, payload: dict) -> None:
        self._emit_fn(payload)

    def _emit_event(self, kind: str, text: str, t: float | None = None, **extra) -> None:
        ev: dict[str, Any] = {"type": "event", "kind": kind, "text": text}
        if t is not None:
            ev["t"] = round(float(t), 2)
        ev.update(extra)
        self.emit(ev)

    def _emit_overlay(self, payload: dict) -> None:
        self.emit({"type": "overlay", "payload": payload})

    def _load_cfg(self, overrides: dict[str, Any] | None = None):
        from freefall.config import load_config

        return load_config(None, overrides=overrides)

    def warm_up(self) -> dict[str, Any]:
        from freefall.capture.capturer import Capturer
        from freefall.capture.displays import pick_display
        from freefall.capture.gate import ChangeGate
        from freefall.capture.ring import FrameRing
        from freefall.clock import SessionClock

        cfg = self._load_cfg()
        self._clock = SessionClock()
        self._ring = FrameRing(cfg.ring_size)
        self._display = pick_display(cfg.display)
        try:
            self._backend = FastMSSBackend()
        except Exception:
            from freefall.capture.backends import make_backend

            self._backend = make_backend("auto", cfg.exclude_bundle_ids)
        self._capturer = Capturer(
            self._backend,
            self._display,
            self._clock,
            self._ring,
            fps=IDLE_FPS,
            max_edge=cfg.max_edge,
            jpeg_quality=cfg.jpeg_quality,
            gate=ChangeGate(min(cfg.change_threshold, 0.8), min(cfg.heartbeat_s, 0.35)),
        )
        self._capturer.start()
        if os.name == "nt":
            try:
                self._uia = WinUIAScanner()
            except Exception:
                self._uia = None
            try:
                self._tts = WinTTS()
            except Exception:
                self._tts = None
        return {
            "display": f"{int(self._display.width_pt)}x{int(self._display.height_pt)}",
            "provider": cfg.provider,
            "decider": cfg.decider,
            "uia_available": bool(self._uia and self._uia.available),
            "tts_voice": self._tts.voice_name if (self._tts and self._tts.available) else "",
        }

    def _get_provider(self, spec: str, cfg, disable_thinking: bool):
        from freefall.providers import get_provider

        key = (spec, bool(disable_thinking))
        cached = self._providers.get(key)
        if cached is not None:
            return cached
        p = get_provider(spec, cfg)
        if disable_thinking and getattr(p, "vendor", "") in ("openai-compatible", "ollama", "lmstudio", "vllm"):
            p = _FastOpenAICompatibleWrapper(p, disable_thinking=True)
        self._providers[key] = p
        return p

    def _set_capture_fps(self, fps: float) -> None:
        if self._capturer is not None:
            self._capturer.fps = float(fps)

    def _remember(self, mode: str, task: str, summary: str) -> None:
        now = time.time()
        self._memory = [m for m in self._memory if now - m[0] < MEMORY_TTL_S]
        self._memory.append((now, mode, task[:140], summary[:200]))
        if len(self._memory) > MEMORY_LIMIT:
            self._memory = self._memory[-MEMORY_LIMIT:]

    def clear_memory(self) -> None:
        self._memory.clear()

    def _memory_hints(self) -> list[str]:
        now = time.time()
        recent = [m for m in self._memory if now - m[0] < MEMORY_TTL_S][-4:]
        if not recent:
            return []
        lines = [f'- "{t}" -> {s}' for _, _, t, s in recent]
        return [
            "Recent tasks in this Windows session (context only, current task wins):\n" + "\n".join(lines)
        ]

    async def _confirm_via_ui(self, cmd, verdict) -> bool:
        from freefall.commands import describe_command

        prompt = f"[confirm] {describe_command(cmd)}  ({verdict.reason}). Run it? [y/N]"
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._confirm_future = fut
        self.emit({"type": "confirm", "prompt": prompt})
        try:
            async with asyncio.timeout(CONFIRM_TIMEOUT_S):
                return bool(await fut)
        except Exception:
            return False
        finally:
            if self._confirm_future is fut:
                self._confirm_future = None

    def resolve_confirm(self, allow: bool) -> None:
        if self._loop is None:
            return

        def _set():
            fut = self._confirm_future
            if fut is not None and not fut.done():
                fut.set_result(bool(allow))

        self._loop.call_soon_threadsafe(_set)

    def tts_speak(self, text: str, language: str = "de") -> bool:
        if self._tts is not None and self._tts.available:
            return self._tts.speak(text, language=language)
        return False

    def tts_stop(self) -> None:
        if self._tts is not None:
            self._tts.stop()

    def request_stop(self) -> None:
        self.tts_stop()
        if self._active_killswitch is not None:
            self._active_killswitch.trigger("stop")
        if self._loop is None:
            return

        def _cancel():
            fut = self._confirm_future
            if fut is not None and not fut.done():
                fut.set_result(False)
            if self._active_task is not None and not self._active_task.done():
                self._active_task.cancel()

        self._loop.call_soon_threadsafe(_cancel)

    def _cursor_global(self) -> tuple[float, float] | None:
        try:
            from freefall.capture.displays import cursor_position

            return cursor_position()
        except Exception:
            return None

    async def _try_instant(
        self,
        *,
        task_id: str,
        text: str,
        mode: str,
        clock,
        gate,
        executor: DesktopExecutor,
        frame,
        app_name: str | None,
    ) -> dict[str, Any] | None:
        if mode == "guide":
            return None
        from freefall import instant as ff_instant
        from freefall.commands import Command, parse_line
        from freefall.act.mapping import Mapping

        pointer_shot = None
        if frame is not None:
            cur = self._cursor_global()
            if cur is not None:
                try:
                    pointer_shot = Mapping.for_frame(frame).to_shot(cur[0], cur[1])
                except Exception:
                    pointer_shot = None

        plan = match_instant(
            text,
            last_scroll=self._last_scroll,
            now=time.monotonic(),
            app=app_name,
            frame_size=(frame.width, frame.height) if frame else (1280, 720),
            pointer=pointer_shot,
            freefall_match=ff_instant.match,
            freefall_plan=ff_instant.plan,
        )
        if plan is None:
            return None

        self._emit_overlay({"cmd": "state", "state": "instant", "label": plan.label, "task": text, "mode": mode})
        self._emit_event("instant", f"Sofortbefehl ({plan.label}): {'; '.join(plan.commands)}", t=0.0)

        t0 = time.perf_counter()
        ran = 0
        for line in plan.commands:
            cmd = parse_line(line, width=frame.width if frame else 1280, height=frame.height if frame else 720)
            if not isinstance(cmd, Command):
                continue
            self._emit_event("command", cmd.raw, cid="1.1", command=cmd.raw, t=clock.now())
            verdict = await gate.check(cmd, frame, f"Instant: {text}")
            self._emit_event("gate", f"{verdict.action} (instant)", decision=verdict.action, t=clock.now())
            if verdict.action == "deny":
                return {
                    "ok": False,
                    "exit_code": 1,
                    "stopped": False,
                    "status": "denied",
                    "summary": f"{cmd.verb} denied",
                    "instant": True,
                    "total_ms": round((time.perf_counter() - t0) * 1000, 1),
                }
            res = await executor.execute(cmd, frame)
            if res.error:
                return {
                    "ok": False,
                    "exit_code": 1,
                    "stopped": False,
                    "status": "error",
                    "summary": res.error,
                    "instant": True,
                    "total_ms": round((time.perf_counter() - t0) * 1000, 1),
                }
            ran += 1
        if plan.scroll_delta is not None:
            self._last_scroll = (time.monotonic(), plan.scroll_delta[0], plan.scroll_delta[1])

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        summary = f"instant ({plan.label}) in {elapsed_ms:.0f} ms"
        self._emit_event("result", f"done (instant) · {summary}", status="done", t=clock.now())
        self._remember(mode, text, summary)
        return {
            "ok": True,
            "exit_code": 0,
            "stopped": False,
            "status": "done",
            "summary": summary,
            "instant": True,
            "commands": ran,
            "total_ms": elapsed_ms,
        }

    async def handle_run(self, req: dict[str, Any]) -> None:
        task_id = str(req.get("task_id") or "")
        try:
            await self._handle_run_impl(req)
        except Exception as exc:
            self._active_killswitch = None
            self._active_executor = None
            self._active_task = None
            self._set_capture_fps(IDLE_FPS)
            msg = f"Worker-Fehler: {exc}"
            self._emit_event("error", msg)
            self._emit_overlay({"cmd": "state", "state": "idle", "label": ""})
            self.emit({"type": "done", "task_id": task_id, "ok": False, "exit_code": 1, "summary": msg})

    async def _handle_run_impl(self, req: dict[str, Any]) -> None:
        from freefall import __version__
        from freefall.act.backend import make_input_backend
        from freefall.act.executor import Executor
        from freefall.brain import BrainConfig
        from freefall.capture.displays import cursor_position
        from freefall.clock import SessionClock
        from freefall.decide import get_decider
        from freefall.safety import KillSwitch
        from freefall.safety.acting import AgentActing
        from freefall.tasks import TaskStore
        from freefall.telemetry import Telemetry

        task_id = str(req.get("task_id") or "")
        text = str(req.get("text") or "").strip()
        mode = str(req.get("mode") or "live").strip()
        max_turns = max(1, min(60, int(req.get("max_turns") or 30)))
        provider_override = str(req.get("provider") or "").strip()
        fast_decider = bool(req.get("fast_decider", True))
        disable_thinking = bool(req.get("disable_thinking", False))
        language = str(req.get("language") or "de").strip()
        uia_enabled = bool(req.get("uia_enabled", True))
        tts_enabled = bool(req.get("tts_enabled", False))
        bypass_permissions = bool(req.get("bypass_permissions", True))
        region_raw = req.get("region")
        region_tuple: tuple[int, int, int, int] | None = None
        if isinstance(region_raw, (list, tuple)) and len(region_raw) == 4:
            try:
                rx, ry, rw, rh = (int(region_raw[0]), int(region_raw[1]), int(region_raw[2]), int(region_raw[3]))
                if rw >= 16 and rh >= 16:
                    region_tuple = (rx, ry, rw, rh)
            except (TypeError, ValueError):
                region_tuple = None

        self.tts_stop()

        live = mode == "live"
        guide = mode == "guide"
        clock = SessionClock()
        overrides: dict[str, Any] = {"max_turns": max_turns}
        if provider_override:
            overrides["provider"] = provider_override
            overrides["coordinate_space"] = recommended_coordinate_space(provider_override, "auto")
        if fast_decider:
            overrides["decider"] = "local"

        cfg = self._load_cfg(overrides)
        if cfg.decider != "local":
            # Pruefen ob Schluessel fuer Remote-Decider vorhanden ist
            from freefall.cli import _vendor_has_key

            if not _vendor_has_key(cfg, cfg.decider):
                cfg.decider = "local"

        runs_path = Path(cfg.runs_dir)
        if not runs_path.is_absolute():
            runs_path = self.freefall_dir / runs_path
        try:
            tele = Telemetry(str(runs_path), clock)
        except PermissionError:
            fallback_runs = Path.home() / ".config" / "freefall" / "runs"
            fallback_runs.mkdir(parents=True, exist_ok=True)
            tele = Telemetry(str(fallback_runs), clock)
        self._emit_event(
            "session",
            f"Session {tele.session_id} · {'LIVE' if live else 'GUIDE' if guide else 'dry-run'}",
            version=__version__,
            mode=mode,
            session=tele.session_id,
            t=0.0,
        )
        provider = _SanitizedStreamProvider(
            self._get_provider(cfg.provider, cfg, disable_thinking),
            space=cfg.coordinate_space,
        )
        decider = get_decider(cfg.decider, cfg)
        perm_tag = " · Permissions: BYPASS (Fully Auto)" if bypass_permissions else ""
        self._emit_event(
            "config",
            f"Planner: {provider.name} · Decider: {getattr(decider, 'name', cfg.decider)} · Grid: {cfg.coordinate_space}{perm_tag}",
            provider=provider.name,
            decider=getattr(decider, "name", cfg.decider),
            bypass_permissions=bypass_permissions,
            t=0.0,
        )

        killswitch = KillSwitch()
        self._active_killswitch = killswitch
        exec_backend = make_input_backend(live)
        raw_executor = Executor(exec_backend, clock, killswitch, live=live)
        on_speech = (lambda txt: self.tts_speak(txt, language=language)) if tts_enabled else None
        executor = DesktopExecutor(
            raw_executor,
            clock,
            self._emit_overlay,
            self._emit_event,
            live=live,
            on_speech=on_speech,
            front_app=self._front_app,
        )
        self._active_executor = executor

        gate = build_safety_gate(
            decider,
            threshold=cfg.risk_threshold,
            timeout_s=cfg.risk_timeout_s,
            mode=cfg.risk_check,
            confirm=self._confirm_via_ui,
            live=live,
            confirmations=bool(cfg.confirmations),
            fast_path=cfg.risk_fast_path,
            platform="windows",
            bypass_permissions=bypass_permissions,
        )

        # Kurzen Frame aus dem warmen Ring holen (0 ms Wartezeit wenn warm)
        if region_tuple is None and self._ring is not None and self._ring.newest() is None:
            await self._ring.wait_first(timeout=3.0)
        newest_frame = self._ring.newest() if (region_tuple is None and self._ring is not None) else None
        app_name, fg_summary = self._front_app.foreground_summary()

        # 1. Sofortbefehl pruefen (<5 ms ohne Vision-Modell), nicht bei Region-Snip
        if region_tuple is None:
            instant_res = await self._try_instant(
                task_id=task_id,
                text=text,
                mode=mode,
                clock=clock,
                gate=gate,
                executor=executor,
                frame=newest_frame,
                app_name=app_name,
            )
            if instant_res is not None:
                log_path = str(tele.path)
                tele.close()
                self._emit_event("log", str(tele.path), path=str(tele.path), full_path=log_path)
                self._active_killswitch = None
                self._active_executor = None
                self.emit({"type": "done", "task_id": task_id, "log_file": log_path, **instant_res})
                return

        # 2. Voller Vision-Agent-Lauf
        self._set_capture_fps(ACTIVE_FPS)
        tasks = TaskStore(":memory:", session=tele.session_id)
        monitor = None
        if live and os.name == "nt":
            try:
                from freefall.act.interrupt import UserInputMonitor

                loop = asyncio.get_running_loop()

                def _on_kill():
                    loop.call_soon_threadsafe(
                        lambda: self._emit_event("warning", "KILL SWITCH: Esc x2 ausgelöst", t=clock.now())
                    )

                monitor = UserInputMonitor(killswitch, on_kill=_on_kill).start()
                if monitor.error:
                    self._emit_event("warning", f"Input-Hook Warnung: {monitor.error}", t=clock.now())
            except Exception as exc:
                self._emit_event("warning", f"Input-Hook nicht aktiv: {exc}", t=clock.now())

        # Printer-Bruecke: strukturiert freefall-Zeilen direkt als Events + Overlay-Pulse
        def _brain_print(msg: str) -> None:
            now_t = clock.now()
            if msg.startswith("turn "):
                self._emit_event("turn", msg, t=now_t)
                self._emit_overlay({"cmd": "state", "state": "thinking", "label": msg.split(":", 1)[0], "task": text, "mode": mode})
            elif msg.startswith("cmd "):
                parts = msg.split(None, 2)
                cid = parts[1] if len(parts) > 1 else ""
                cmdline = parts[2] if len(parts) > 2 else msg
                self._emit_event("command", cmdline, cid=cid, command=cmdline, t=now_t)
                self._emit_overlay({"cmd": "state", "state": "working", "label": cmdline[:32], "task": text, "mode": mode})
            elif msg.startswith(("  posted:", "  would post:")):
                sim = msg.startswith("  would post:")
                rest = msg.split(":", 1)[1].strip()
                self._emit_event("action", rest, simulated=sim, raw=rest, events=[], label="", t=now_t)
            elif msg.startswith("  gate:"):
                detail = msg.split(":", 1)[1].strip()
                dec = detail.split(" ", 1)[0]
                self._emit_event("gate", detail, decision=dec, t=now_t)
            elif msg.startswith(("  DENIED", "  REFUSED", "rejected:", "ignored after done:")):
                self._emit_event("warning", msg.strip(), t=now_t)
            elif msg.startswith("  SKIPPED"):
                self._emit_event("info", msg.strip(), t=now_t)
            elif msg.startswith("provider error:"):
                self._emit_event("error", msg.strip(), t=now_t)
            elif not msg.startswith(("say:", "answer:")):
                self._emit_event("info", msg.strip(), t=now_t)

        element_store = None
        if region_tuple is not None and hasattr(self._backend, "grab_region"):
            rx, ry, rw, rh = region_tuple
            run_ring = _StaticFrameRing(self._backend, region_tuple, clock)
            self._emit_event("info", f"Bereichs-Ausschnitt: {rw}x{rh} px @ ({rx},{ry})", t=clock.now())
            self._emit_overlay(
                {
                    "cmd": "draw",
                    "shape": "box",
                    "id": "snip_region",
                    "x": rx,
                    "y": ry,
                    "w": rw,
                    "h": rh,
                    "color": "cyan",
                    "width": 2,
                }
            )
        else:
            run_ring = (
                _SessionRingView(
                    self._ring,
                    self._clock,
                    clock,
                    backend=self._backend,
                    display=self._display,
                    max_edge=cfg.max_edge,
                    jpeg_quality=cfg.jpeg_quality,
                )
                if self._ring is not None
                else None
            )
            if run_ring is not None:
                executor.set_on_mutated(run_ring.mark_dirty)
            if uia_enabled and self._uia is not None and self._uia.available:
                element_store = _make_desktop_element_store(
                    self._uia,
                    lambda: run_ring.newest() if run_ring is not None else None,
                )

        brain = _make_desktop_brain(
            provider=provider,
            decider=decider,
            ring=run_ring,
            executor=executor,
            gate=gate,
            clock=clock,
            telemetry=tele,
            tasks=tasks,
            killswitch=killswitch,
            printer=_brain_print,
            cursor=cursor_position,
            elements=element_store,
            fg_reader=self._front_app if os.name == "nt" else None,
            front_app=self._front_app if live and os.name == "nt" else None,
            config=BrainConfig(
                max_turns=max_turns,
                # Zeitbudget skaliert mit max_turns (upstream-Default 120 s wuerde lange Laeufe kappen)
                max_seconds=max(float(cfg.max_seconds or 0), max_turns * 12.0),
                # Bei aktiviertem Thinking braucht das Modell Budget fuer Reasoning + Befehlszeilen
                max_tokens=cfg.max_tokens if disable_thinking else max(int(cfg.max_tokens or 600), 2048),
                frames_per_turn=cfg.frames_per_turn,
                app_response_timeout_s=cfg.app_response_timeout_s,
                coordinate_space=cfg.coordinate_space,
                language=language,
                guide=guide,
                platform="windows",
                draw=True,
                draw_visible=False,
                app_client=True,
                dry_run=not live,
                show_events=True,
                # Mit lokalem Decider ist early_done zu unzuverlaessig (50 % Default)
                early_done_threshold=None if getattr(decider, "name", "") == "local" else 0.8,
                verify_done=getattr(decider, "name", "") != "local",
            ),
        )

        if fg_summary:
            brain.hints.append(f"Active foreground window at start: {fg_summary}")
        if region_tuple is not None:
            rx, ry, rw, rh = region_tuple
            brain.hints.append(
                f"The image is a crisp 1:1 cropped region ({rw}x{rh} px at global offset {rx},{ry}) "
                "explicitly selected by the user. Answer and draw relative to this cropped region."
            )
        elif element_store is not None and not guide:
            brain.hints.append(
                'A Windows UI Automation element table (#N) is attached: prefer exact element commands '
                '(e.g. press #N or type #N "text") whenever the target control appears in the table. '
                'IMPORTANT: #N numbers are re-assigned EVERY turn (window buttons, dialogs and focus shift them). '
                'Never reuse a #N from an earlier turn - look the control up by its NAME in the CURRENT table.'
            )
        if not guide:
            brain.hints.append(
                'Input efficiency: to enter numbers, formulas or text into the focused app (calculator, editor, '
                'search box, form field), prefer ONE keyboard line such as type "1000+1000=" or type "text" '
                'instead of clicking many on-screen buttons one by one; every character must be entered exactly '
                '(1000 is four keys: 1 0 0 0). '
                'Verify each step from the element table text/value (e.g. calculator display) rather than '
                'from "No visible screen change" feedback, which can be wrong for small changes. '
                'Once a step result is visible, do NOT repeat that command — immediately proceed to any remaining '
                'parts of the user request, and ONLY write done "summary" when EVERY requested step is complete.'
            )
        if guide:
            brain.hints.append(
                'Guide drawing rules: for box X Y W H, W and H are width and height (not X2 Y2), '
                'so X+W <= 1000 and Y+H <= 1000 (e.g. bottom taskbar is box 0 940 1000 60). '
                'Inside answer "..." never write unescaped double quotes " — use single quotes \'...\' instead.'
            )
        else:
            desktop_dir = str(Path.home() / "Desktop")
            brain.hints.append(
                'Windows workflow rules: '
                '(1) NEVER press Win to launch apps or URLs — ALWAYS use open "Notepad", open "Calculator", open "Paint", '
                'open "Einstellungen", open "Downloads", open "Desktop", open "Explorer", open "Chrome", open "Edge", '
                'or open "http://..." / open "https://..." (keep the EXACT http:// or https:// scheme from the request). '
                '(2) After open "..." or press ctrl+s / ctrl+shift+s / ctrl+h, STOP your turn right away so the next turn sees the updated screenshot and UIA elements. '
                '(3) In Notepad, if the task asks to save under a specific file path, ALWAYS use press ctrl+shift+s ("Save As" / "Speichern unter") — NOT ctrl+s, because Windows 11 Notepad may restore an old tab. Use ctrl+s only when updating an already-open named file. '
                f'(4) In a Windows Save dialog ("Speichern unter" / "Save As"), use type #N "{desktop_dir}\\haiku.txt" directly on the "Dateiname:" / "File name:" combobox/field (#N) — NEVER type document body text into "Dateiname:" — then press return or click Speichern/Save (#N). '
                '(5) In File Explorer, press ctrl+l (or alt+d) to focus the address bar, type the folder path, press return, then press ctrl+shift+n to create a new folder. '
                '(6) In Paint, the brush is already active — draw one drag X1 Y1 X2 Y2 across the white canvas area (e.g. drag 250 400 750 400), then write done. '
                '(7) To jump to the bottom of a long web page or document, prefer press end or press ctrl+end (or press pagedown) instead of repeating identical scroll lines. '
                '(8) In Windows Settings, after typing into the search box, press down + return or click the matching result row, then write done once the target settings page is visible.'
            )
        brain.private_hints.extend(self._memory_hints())

        t_run_start = time.perf_counter()
        result = None
        cancelled = False
        exit_code = 0
        try:
            self._emit_overlay({"cmd": "state", "state": "thinking", "label": "Starte …", "task": text, "mode": mode})
            self._active_task = asyncio.create_task(brain.run(text))
            result = await self._active_task
        except asyncio.CancelledError:
            cancelled = True
            exit_code = 130
            killswitch.trigger("Ctrl+C")
            self._emit_event("info", "stopped (Ctrl+C); held keys released", t=clock.now())
        except AgentActing as exc:
            exit_code = 2
            self._emit_event("error", f"refusing --live: {exc}", t=clock.now())
        except Exception as exc:
            exit_code = 1
            self._emit_event("error", f"error: {exc}", t=clock.now())
        finally:
            self._active_task = None
            try:
                executor.release_all()
            except Exception:
                pass
            if monitor is not None:
                try:
                    monitor.stop()
                except Exception:
                    pass
            self._set_capture_fps(IDLE_FPS)
            self._active_killswitch = None
            self._active_executor = None

        total_ms = round((time.perf_counter() - t_run_start) * 1000, 1)
        ttft_ms = None
        pt = getattr(provider, "timing", None)
        if pt is not None and pt.first_token_at is not None and pt.request_start is not None:
            ttft_ms = round((pt.first_token_at - pt.request_start) * 1000, 1)

        log_path = str(tele.path)
        tele.close()
        tasks.close()
        self._emit_event("log", log_path, path=log_path, full_path=log_path)

        if cancelled or killswitch.stopped and (result is None or result.status == "stopped"):
            self.emit(
                {
                    "type": "done",
                    "task_id": task_id,
                    "ok": False,
                    "exit_code": 130,
                    "stopped": True,
                    "status": "stopped",
                    "summary": "Gestoppt – gehaltene Eingaben freigegeben",
                    "log_file": log_path,
                    "ttft_ms": ttft_ms,
                    "total_ms": total_ms,
                }
            )
            return

        assert result is not None
        ok_statuses = {"done", "asked", "max_turns"} | ({"unverified"} if not live else set())
        ok = result.status in ok_statuses
        exit_code = 0 if ok else 1
        summary = result.summary or result.error or result.status
        res_line = f"{result.status} after {result.turns} turn(s), {result.commands} command(s)"
        if summary:
            res_line += f": {summary}"
        self._emit_event("result", res_line, status=result.status, t=clock.now())
        if ok:
            self._remember(mode, text, summary)

        self.emit(
            {
                "type": "done",
                "task_id": task_id,
                "ok": ok,
                "exit_code": exit_code,
                "stopped": result.status == "stopped",
                "status": result.status,
                "summary": summary,
                "turns": result.turns,
                "commands": result.commands,
                "elements_count": getattr(element_store, "last_element_count", None)
                if element_store is not None
                else None,
                "log_file": log_path,
                "ttft_ms": ttft_ms,
                "total_ms": total_ms,
            }
        )

    def shutdown(self) -> None:
        self._shutdown_requested = True
        self.request_stop()
        if self._uia is not None:
            try:
                self._uia.close()
            except Exception:
                pass
        if self._tts is not None:
            try:
                self._tts.close()
            except Exception:
                pass
        if self._capturer is not None:
            try:
                self._capturer.stop()
            except Exception:
                pass
        if self._backend is not None and hasattr(self._backend, "close"):
            try:
                self._backend.close()
            except Exception:
                pass


def _read_stdin_thread(
    worker: WarmWorker,
    loop: asyncio.AbstractEventLoop,
    stop_event: threading.Event,
    quit_async: asyncio.Event,
) -> None:
    """Liest NDJSON-Befehle roh per os.read (verhindert Python-3.13 BufferedReader-Shutdown-Crash)."""

    def _wake_quit() -> None:
        if not quit_async.is_set():
            quit_async.set()

    try:
        fd = sys.stdin.fileno()
        buf = b""
        while not stop_event.is_set():
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                cmd = msg.get("cmd")
                if cmd == "run":
                    loop.call_soon_threadsafe(lambda m=msg: loop.create_task(worker.handle_run(m)))
                elif cmd == "stop":
                    worker.request_stop()
                elif cmd == "confirm":
                    worker.resolve_confirm(bool(msg.get("allow")))
                elif cmd == "clear_memory":
                    worker.clear_memory()
                elif cmd == "tts_speak":
                    worker.tts_speak(
                        str(msg.get("text") or ""),
                        language=str(msg.get("language") or "de"),
                    )
                elif cmd == "tts_stop":
                    worker.tts_stop()
                elif cmd == "shutdown":
                    stop_event.set()
                    worker.request_stop()
                    loop.call_soon_threadsafe(_wake_quit)
                    return
    except Exception:
        pass
    stop_event.set()
    worker.request_stop()
    try:
        loop.call_soon_threadsafe(_wake_quit)
    except Exception:
        pass


async def _run_worker_async(freefall_dir: Path) -> int:
    from freefall.providers._http import aclose_all

    worker = WarmWorker(freefall_dir)
    loop = asyncio.get_running_loop()
    worker._loop = loop
    info = worker.warm_up()
    stop_event = threading.Event()
    quit_async = asyncio.Event()
    threading.Thread(
        target=_read_stdin_thread,
        args=(worker, loop, stop_event, quit_async),
        daemon=True,
        name="worker-stdin",
    ).start()
    worker.emit({"type": "ready", **info})
    try:
        await quit_async.wait()
        if worker._active_task is not None and not worker._active_task.done():
            worker._active_task.cancel()
            await asyncio.gather(worker._active_task, return_exceptions=True)
    finally:
        worker.shutdown()
        await aclose_all()
    return 0


def main(argv: list[str] | None = None) -> int:
    freefall_dir = Path(argv[0]) if argv else Path.cwd()
    try:
        return asyncio.run(_run_worker_async(freefall_dir))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
