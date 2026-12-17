"""Skydive-Overlay + schwebendes Interaktions-HUD fuer Freefall Desktop.

Laeuft als eigener Prozess (tkinter). Der Controller schickt per UDP JSON:
  {"cmd": "show", "task": "...", "mode": "live"|"dry-run"|"guide"}
  {"cmd": "state", "state": "thinking"|"working"|"instant"|"done"|"error", "label": "...", ...}
  {"cmd": "pointer", "events": [...], "label": "Klick", "simulated": bool}
  {"cmd": "keystroke", "text": "control+t", "simulated": bool}
  {"cmd": "draw", "shape": "box"|"circle"|"ellipse"|"arrow"|"line"|"step"|"label"|"card"|"text"|"stroke"|"pen"|"marker"|"point", ...}
  {"cmd": "erase_draw", "id": "..."}
  {"cmd": "clear_draw"}
  {"cmd": "answer", "text": "...", "short": bool}
  {"cmd": "confirm", "prompt": "...", "timeout_s": 60}
  {"cmd": "confirm_clear"}
  {"cmd": "hide"}

Alle Fenster setzen (unter Windows) WDA_EXCLUDEFROMCAPTURE, damit Screenshots
fuer das Vision-Modell sauber bleiben.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import queue
import socket
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import urllib.request
from ctypes import wintypes
from typing import Any

# --- Windows-Konstanten -----------------------------------------------------
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

POPUP_DESPAWN_S = 20.0
POPUP_FADE_S = 0.30
ALPHA_ANSWER = 0.56
ALPHA_FEED = 0.52
ALPHA_CHIP = 0.56
ALPHA_MODAL = 0.64

TRANSPARENT = "#010203"
BG_DARK = "#1b334b"
BG_CARD = "#1b334b"
BG_WELL = "#14273b"
BG_GLOSS = "#7dd3fc"
BG_BTN = "#264666"
BG_BTN_HOVER = "#345d85"
BORDER_SUBTLE = "#60b8f5"
BORDER_RIM = "#a5d8ff"
BORDER_HAIRLINE = "#2d4f70"
TEXT_PRIMARY = "#f0f8ff"
TEXT_SECONDARY = "#cbdcf0"
TEXT_MUTED = "#8fb4d6"
ACCENT = "#38bdf8"
ACCENT_LIVE = "#fb923c"
ACCENT_DRY = "#38bdf8"
ACCENT_GUIDE = "#7dd3fc"
ACCENT_DONE = "#34d399"
ACCENT_ERR = "#fb7185"
ACCENT_WARN = "#fbbf24"
COLOR_CLICK = "#38bdf8"
COLOR_RIGHT = "#fb923c"
COLOR_MIDDLE = "#a78bfa"
COLOR_SCROLL = "#34d399"
COLOR_DRAG = "#c084fc"
COLOR_MOVE = "#7dd3fc"

NAMED_COLORS = {
    "red": "#fb7185",
    "orange": "#fb923c",
    "yellow": "#fbbf24",
    "green": "#34d399",
    "mint": "#2dd4bf",
    "teal": "#14b8a6",
    "cyan": "#38bdf8",
    "blue": "#60a5fa",
    "indigo": "#818cf8",
    "purple": "#a78bfa",
    "pink": "#f472b6",
    "brown": "#d97706",
    "gray": "#94a3b8",
    "white": "#f8fafc",
    "black": "#0f172a",
}


def resolve_color(color: str | None, default: str = ACCENT) -> str:
    if not color:
        return default
    c = str(color).strip().lower()
    if c in NAMED_COLORS:
        return NAMED_COLORS[c]
    if c.startswith("#"):
        if len(c) == 9:
            return c[:7]
        if len(c) == 7:
            return c
    return default


def set_dpi_aware() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _exclude_from_capture(win: tk.Misc) -> None:
    if os.name != "nt" or os.environ.get("FREEFALL_OVERLAY_CAPTURE_VISIBLE") == "1":
        return
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass


def _apply_ex_style(
    win: tk.Misc,
    *,
    click_through: bool,
    no_activate: bool,
    layered: bool = False,
) -> None:
    if os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        get_long = user32.GetWindowLongW
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        get_long.restype = ctypes.c_long
        set_long = user32.SetWindowLongW
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        set_long.restype = ctypes.c_long
        style = get_long(hwnd, GWL_EXSTYLE)
        style |= WS_EX_TOOLWINDOW
        if click_through or layered:
            style |= WS_EX_LAYERED
        if click_through:
            style |= WS_EX_TRANSPARENT
        if no_activate:
            style |= WS_EX_NOACTIVATE
        set_long(hwnd, GWL_EXSTYLE, style)
    except Exception:
        pass
    _exclude_from_capture(win)


def _parse_hotkey_win32(spec: str) -> tuple[int, int] | None:
    """Parst z. B. 'ctrl+alt+k' in (modifiers, vk_code)."""
    if not spec:
        return None
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        return None
    mods = 0x4000  # MOD_NOREPEAT
    vk: int | None = None
    for p in parts:
        if p in ("ctrl", "control", "strg"):
            mods |= 0x0002
        elif p in ("alt", "option"):
            mods |= 0x0001
        elif p in ("shift", "umschalt"):
            mods |= 0x0004
        elif p in ("win", "windows", "super", "cmd"):
            mods |= 0x0008
        elif len(p) == 1 and p.isalnum():
            vk = ord(p.upper())
        elif p == "space":
            vk = 0x20
        elif p.startswith("f") and p[1:].isdigit():
            n = int(p[1:])
            if 1 <= n <= 12:
                vk = 0x6F + n
    if vk is None or mods == 0x4000:
        return None
    return mods, vk


def _compute_ui_scale(primary_height: int) -> float:
    """Skalierungsfaktor für das Overlay (1080p -> 1.0, 1440p -> 1.33, 2160p -> 2.0)."""
    try:
        h = int(primary_height)
    except (TypeError, ValueError):
        return 1.0
    if h <= 0:
        return 1.0
    return max(1.0, min(2.4, float(h) / 1080.0))


def _match_pointer_action(label: str) -> str:
    """Klassifiziert Overlay-Pointer-Labels per Präfix (z. B. 'Klick · button')."""
    low = (label or "").strip().lower()
    if low.startswith("rechtsklick"):
        return "right"
    if low.startswith("mittelklick"):
        return "middle"
    if low.startswith("doppelklick"):
        return "double"
    if low.startswith("klick"):
        return "click"
    if low.startswith("scroll"):
        return "scroll"
    if low.startswith("drag"):
        return "drag"
    return "move"


def _compute_answer_popup_geometry(
    work_area: tuple[int, int, int, int],
    req_w: int,
    req_h: int,
    ui_scale: float = 1.0,
) -> tuple[int, int, int, int]:
    """Berechnet (w, h, x, y) für das kompakte Antwort-Popup: mittig direkt über der Taskbar."""
    px, py, pw, ph = work_area
    s = max(1.0, min(1.5, float(ui_scale)))
    margin_bottom = int(round(14 * s))
    max_w = max(300, int(pw * 0.34))
    min_w = min(max_w, int(round(380 * s)))
    w = max(min_w, min(int(req_w), max_w))
    max_h = max(130, int(ph * 0.25))
    min_h = min(max_h, int(round(92 * s)))
    h = max(min_h, min(int(req_h), max_h))
    x = int(px + (pw - w) / 2)
    y = max(py + 12, int(py + ph - h - margin_bottom))
    return w, h, x, y


def _compute_feed_corner_geometry(
    work_area: tuple[int, int, int, int],
    req_w: int,
    req_h: int,
    ui_scale: float = 1.0,
) -> tuple[int, int, int, int]:
    """Berechnet (w, h, x, y) für die kompakte Aktionskette in der Ecke unten rechts."""
    px, py, pw, ph = work_area
    s = max(1.0, min(1.5, float(ui_scale)))
    margin = int(round(12 * s))
    max_w = max(220, int(pw * 0.18))
    min_w = min(max_w, int(round(250 * s)))
    w = max(min_w, min(int(req_w), max_w))
    max_h = max(130, int(ph * 0.22))
    min_h = min(max_h, int(round(115 * s)))
    h = max(min_h, min(int(req_h), max_h))
    x = max(px + margin, int(px + pw - w - margin))
    y = max(py + margin, int(py + ph - h - margin))
    return w, h, x, y


def _format_feed_entry(kind: str, text: str, t: float | None = None) -> tuple[str, str] | None:
    """Formatiert ein Event für die Aktionskette als (tag, zeile) oder None falls internes Rauschen."""
    k = (kind or "").strip().lower()
    raw = " ".join((text or "").split())
    if not raw:
        return None
    if k in {"session", "config", "gate", "log", "info"}:
        return None

    if k == "turn":
        prefix_part = raw.split(":", 1)[0]
        body = prefix_part if prefix_part.lower().startswith("turn ") else raw
        tag, icon = "turn", "◎"
    elif k == "task":
        body = raw
        tag, icon = "task", "▶"
    elif k == "command":
        body = raw
        tag, icon = "cmd", "⌘"
    elif k == "action":
        body = raw
        tag, icon = "act", "▸"
    elif k == "draw":
        body = raw
        tag, icon = "draw", "✎"
    elif k in {"say", "answer"}:
        body = raw
        tag, icon = "ans", "💬"
    elif k in {"confirm", "warning"}:
        body = raw
        tag, icon = "warn", "⚠"
    elif k == "error":
        body = raw
        tag, icon = "err", "✖"
    elif k in {"result", "finished"}:
        body = raw
        low = body.lower()
        is_err = any(tok in low for tok in ("stuck", "fehler", "error", "exit-code", "gestoppt")) and "exit-code 0" not in low
        tag, icon = ("err" if is_err else "done"), ("✖" if is_err else "✓")
    else:
        return None

    if len(body) > 56:
        body = body[:53] + "…"
    ts = f"{float(t):4.1f}s " if isinstance(t, (int, float)) and float(t) >= 0.0 else ""
    return tag, f"{ts}{icon} {body}"


def _hex_to_colorref(color: str) -> int:
    """Konvertiert '#RRGGBB' in Win32 COLORREF (0x00BBGGRR)."""
    s = (color or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return 0x003C2E28
    try:
        r = int(s[0:2], 16)
        g = int(s[2:4], 16)
        b = int(s[4:6], 16)
    except ValueError:
        return 0x003C2E28
    return (b << 16) | (g << 8) | r


def _rounded_rect_points(x0: float, y0: float, x1: float, y1: float, radius: float) -> list[float]:
    """Erzeugt glatte Polygonpunkte für abgerundete Canvas-Pills (`smooth=True`)."""
    ax0, ax1 = (float(x0), float(x1)) if x0 <= x1 else (float(x1), float(x0))
    ay0, ay1 = (float(y0), float(y1)) if y0 <= y1 else (float(y1), float(y0))
    r = max(0.0, min(float(radius), (ax1 - ax0) / 2.0, (ay1 - ay0) / 2.0))
    return [
        ax0 + r, ay0,
        ax0 + r, ay0,
        ax1 - r, ay0,
        ax1 - r, ay0,
        ax1, ay0,
        ax1, ay0 + r,
        ax1, ay0 + r,
        ax1, ay1 - r,
        ax1, ay1 - r,
        ax1, ay1,
        ax1 - r, ay1,
        ax1 - r, ay1,
        ax0 + r, ay1,
        ax0 + r, ay1,
        ax0, ay1,
        ax0, ay1 - r,
        ax0, ay1 - r,
        ax0, ay0 + r,
        ax0, ay0 + r,
        ax0, ay0,
    ]


def _compute_fade_alpha(
    remaining_s: float,
    base_alpha: float = 0.88,
    fade_duration_s: float = POPUP_FADE_S,
) -> float:
    """Berechnet die Fenster-Deckkraft während des sanften Fade-outs vor dem Despawn."""
    try:
        rem = float(remaining_s)
        base = max(0.0, min(1.0, float(base_alpha)))
        fade = float(fade_duration_s)
    except (TypeError, ValueError):
        return 0.0
    if rem <= 0.0:
        return 0.0
    if fade <= 0.0 or rem >= fade:
        return base
    return max(0.0, min(base, base * (rem / fade)))


def _apply_glass_alpha(win: tk.Misc, alpha: float) -> None:
    """Setzt Colorkey-Transparenz + Aero-Durchsichtigkeit ohne harte Ecken."""
    clamped = max(0.0, min(1.0, float(alpha)))
    if os.name == "nt":
        try:
            u32 = ctypes.windll.user32
            hwnd = u32.GetParent(win.winfo_id()) or win.winfo_id()
            b_alpha = int(round(clamped * 255.0))
            if u32.SetLayeredWindowAttributes(hwnd, _hex_to_colorref(TRANSPARENT), b_alpha, 0x3):
                return
        except Exception:
            pass
    try:
        win.attributes("-alpha", max(0.05, clamped))
    except tk.TclError:
        pass


def _apply_dwm_style(
    win: tk.Misc,
    *,
    border_hex: str = BORDER_SUBTLE,
    small_radius: bool = False,
    alpha: float = 0.88,
) -> None:
    """Kompatibilitäts-Helfer für transparente Glas-Deckkraft."""
    _ = (border_hex, small_radius)
    _apply_glass_alpha(win, alpha)


def _make_pill_button(
    parent: tk.Misc,
    text: str,
    command,
    *,
    bg: str = BG_BTN,
    hover_bg: str = BG_BTN_HOVER,
    fg: str = TEXT_PRIMARY,
    font=None,
    padx: int = 11,
    pady: int = 4,
) -> tk.Button:
    """Moderner flacher Button mit sanftem Hover-Zustand."""
    btn = tk.Button(
        parent,
        text=text,
        font=font,
        fg=fg,
        bg=bg,
        activeforeground=fg,
        activebackground=hover_bg,
        bd=0,
        relief="flat",
        highlightthickness=0,
        padx=padx,
        pady=pady,
        cursor="hand2",
        command=command,
    )
    btn._base_bg = bg  # type: ignore[attr-defined]
    btn._hover_bg = hover_bg  # type: ignore[attr-defined]
    btn.bind("<Enter>", lambda _e: btn.configure(bg=btn._hover_bg))  # type: ignore[attr-defined]
    btn.bind("<Leave>", lambda _e: btn.configure(bg=btn._base_bg))  # type: ignore[attr-defined]
    return btn


def _bind_smooth_wheel(widget: tk.Text) -> None:
    """Mausrad-Scrolling ohne graue Standard-Scrollbar."""
    def _on_wheel(ev) -> str:
        delta = getattr(ev, "delta", 0)
        if delta:
            steps = -1 if delta > 0 else 1
            widget.yview_scroll(steps * 2, "units")
        return "break"

    widget.bind("<MouseWheel>", _on_wheel)


class Overlay:
    def __init__(
        self,
        port: int,
        parent_pid: int | None = None,
        *,
        api_url: str = "http://127.0.0.1:8770",
        hotkey: str = "ctrl+alt+k",
        snip_hotkey: str = "ctrl+alt+s",
    ) -> None:
        set_dpi_aware()
        self.api_url = api_url.rstrip("/")
        self.hotkey_spec = hotkey
        self.snip_hotkey_spec = snip_hotkey
        self.parent_handle = None
        self._last_parent_check = 0.0
        if parent_pid and os.name == "nt":
            try:
                k32 = ctypes.windll.kernel32
                k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                k32.OpenProcess.restype = wintypes.HANDLE
                k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                k32.WaitForSingleObject.restype = wintypes.DWORD
                handle = k32.OpenProcess(0x00100000 | 0x1000, False, int(parent_pid))
                self.parent_handle = handle or None
            except Exception:
                self.parent_handle = None

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", port))
        self.sock.setblocking(False)

        if os.name == "nt":
            user32 = ctypes.windll.user32
            self.vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
            self.vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
            self.vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
            self.vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        else:
            self.vx, self.vy, self.vw, self.vh = 0, 0, 1920, 1080
        self.ui_scale = _compute_ui_scale(self._primary_screen_height())

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.geometry(f"{self.vw}x{self.vh}+{self.vx}+{self.vy}")
        self.root.configure(bg=TRANSPARENT)
        try:
            self.root.attributes("-transparentcolor", TRANSPARENT)
        except tk.TclError:
            pass
        try:
            self.root.attributes("-topmost", True)
        except tk.TclError:
            pass

        self.canvas = tk.Canvas(
            self.root,
            width=self.vw,
            height=self.vh,
            bg=TRANSPARENT,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill="both", expand=True)

        s_font = max(1.0, min(1.5, self.ui_scale))
        self.font_bold = tkfont.Font(family="Segoe UI Semibold", size=max(9, int(round(9 * s_font))))
        self.font_small = tkfont.Font(family="Segoe UI Semibold", size=max(8, int(round(8 * s_font))))
        self.font_body = tkfont.Font(family="Segoe UI", size=max(9, int(round(9 * s_font))))
        self.font_key = tkfont.Font(family="Cascadia Code", size=max(9, int(round(10 * s_font))), weight="bold")
        self.font_mono = tkfont.Font(family="Cascadia Code", size=max(7, int(round(8 * max(1.0, min(1.3, s_font))))))
        self.font_step = tkfont.Font(family="Segoe UI Semibold", size=max(9, int(round(9 * s_font))))

        self.root.update_idletasks()
        _apply_ex_style(self.root, click_through=True, no_activate=True)
        self.root.withdraw()

        # Zustand
        self.active = False
        self.mode = "live"
        self.task = ""
        self.run_state = "idle"  # idle | thinking | working | instant | confirm | done | error
        self.state_label = ""
        self.state_auto_hide_at = 0.0
        self.cursor_visible = False
        self.pos_x = float(self.vx + self.vw / 2)
        self.pos_y = float(self.vy + self.vh / 2)
        self.target_x = self.pos_x
        self.target_y = self.pos_y
        self.anim: dict | None = None
        self.pending_action: dict | None = None
        self.label_hide_at = 0.0
        self.keystroke_hide_at = 0.0

        # Canvas-Items (Status-Pill, Cursor, Comet-Trail, Keystroke-HUD)
        bw = max(2, int(round(2.5 * self.ui_scale)))
        self.ring = self.canvas.create_oval(0, 0, 0, 0, outline=ACCENT, width=bw, state="hidden")
        self.ring2 = self.canvas.create_oval(
            0, 0, 0, 0, outline="#e0f2fe", width=max(1, int(round(1.5 * self.ui_scale))), state="hidden"
        )
        self.arrow = self.canvas.create_polygon(
            0, 0, 0, 0, 0, 0, fill=ACCENT, outline="#ffffff", width=max(2, int(round(2.0 * self.ui_scale))), state="hidden"
        )
        self.center_dot = self.canvas.create_oval(0, 0, 0, 0, fill="#ffffff", outline="", state="hidden")
        self.cursor_badge_rect = self.canvas.create_polygon(
            0, 0, 0, 0, 0, 0, fill=BG_DARK, outline=BORDER_SUBTLE, width=max(1, int(round(1.5 * self.ui_scale))),
            smooth=True, splinesteps=28, state="hidden",
        )
        self.cursor_badge_text = self.canvas.create_text(
            0, 0, text="AGENT", fill=TEXT_PRIMARY, font=self.font_small, anchor="w", state="hidden"
        )
        self.comet_dots: list[int] = [
            self.canvas.create_oval(0, 0, 0, 0, fill=ACCENT, outline="", state="hidden")
            for _ in range(5)
        ]
        self.comet_pts: list[tuple[float, float]] = []

        self.pill_rect = self.canvas.create_polygon(
            0, 0, 0, 0, 0, 0, fill=BG_DARK, outline=BORDER_SUBTLE, width=max(1, int(round(1.5 * self.ui_scale))),
            smooth=True, splinesteps=28, state="hidden",
        )
        self.pill_dot = self.canvas.create_oval(0, 0, 0, 0, fill=ACCENT, outline="", state="hidden")
        self.pill_text = self.canvas.create_text(
            0, 0, text="", fill=TEXT_PRIMARY, font=self.font_bold, anchor="w", state="hidden"
        )
        self.label_rect = self.canvas.create_polygon(
            0, 0, 0, 0, 0, 0, fill=BG_DARK, outline=BORDER_SUBTLE, width=max(1, int(round(1.5 * self.ui_scale))),
            smooth=True, splinesteps=28, state="hidden",
        )
        self.label_text = self.canvas.create_text(
            0, 0, text="", fill=TEXT_PRIMARY, font=self.font_bold, anchor="w", state="hidden"
        )
        self.key_rect = self.canvas.create_polygon(
            0, 0, 0, 0, 0, 0, fill=BG_DARK, outline=BORDER_SUBTLE, width=max(1, int(round(1.5 * self.ui_scale))),
            smooth=True, splinesteps=28, state="hidden",
        )
        self.key_text = self.canvas.create_text(
            0, 0, text="", fill=TEXT_PRIMARY, font=self.font_key, anchor="center", state="hidden"
        )

        self.ripples: list[dict] = []
        self.trail_items: list[tuple[int, float]] = []
        # Draw-Annotationen: [{"id": str|None, "items": [canvas_ids], "keep": bool, "exp": float|None}]
        self.drawings: list[dict] = []

        # Interaktive HUD-Fenster
        self._confirm_deadline = 0.0
        self._confirm_total = 60.0
        self._chip_win: tk.Toplevel | None = None
        self._chip_btn: tk.Button | None = None
        self._chip_mode = ""
        self._confirm_win: tk.Toplevel | None = None
        self._confirm_prompt_lbl: tk.Label | None = None
        self._confirm_bar_canvas: tk.Canvas | None = None
        self._confirm_bar_rect: int | None = None
        self._answer_win: tk.Toplevel | None = None
        self._answer_txt: tk.Text | None = None
        self._answer_copy_btn: tk.Button | None = None
        self._answer_copy_reset_id: str | None = None
        self._answer_timer_lbl: tk.Label | None = None
        self._answer_auto_hide_at = 0.0
        self._answer_shown_at = 0.0
        self._answer_hovered = False
        self._answer_paused_rem = 0.0
        self._answer_last_sec = -1
        self._answer_content = ""
        self._feed_win: tk.Toplevel | None = None
        self._feed_txt: tk.Text | None = None
        self._feed_status_lbl: tk.Label | None = None
        self._feed_dot_lbl: tk.Label | None = None
        self._feed_timer_lbl: tk.Label | None = None
        self._feed_entries: list[tuple[str, str]] = []
        self._feed_dismissed = False
        self._feed_auto_hide_at = 0.0
        self._feed_shown_at = 0.0
        self._feed_hovered = False
        self._feed_paused_rem = 0.0
        self._feed_last_sec = -1
        self._drawings_auto_hide_at = 0.0
        self._glass_cfg: dict[int, tuple[str, int, float, bool, str, tk.Canvas]] = {}
        self._quick_win: tk.Toplevel | None = None
        self._quick_entry: tk.Entry | None = None
        self._quick_mode = "live"
        self._quick_mode_btns: dict[str, tk.Button] = {}
        self._hotkey_queue: queue.Queue[str] = queue.Queue()
        self._snip_win: tk.Toplevel | None = None
        self._snip_prompt_win: tk.Toplevel | None = None
        self._snip_entry: tk.Entry | None = None
        self._snip_region: tuple[int, int, int, int] | None = None

        self._init_hud_windows()
        self._start_hotkey_thread()
        self.last_tick = time.monotonic()
        self.root.after(16, self._tick)

    # -- Schwebende Aero-Glas HUD-Fenster --------------------------------------
    def _redraw_glass_shell(self, win: tk.Toplevel) -> None:
        cfg = self._glass_cfg.get(id(win))
        if cfg is None:
            return
        border_hex, radius, _alpha, _na, bg_hex, bg_cv = cfg
        w = int(bg_cv.winfo_width())
        h = int(bg_cv.winfo_height())
        if w < 10 or h < 10:
            return
        bg_cv.delete("glass")
        r = max(4.0, min(float(radius), (w - 4.0) / 2.0, (h - 4.0) / 2.0))
        # 1. Transluzente Aero-Eisblau-Fläche + feine himmelblaue Kontur
        bg_cv.create_polygon(
            *_rounded_rect_points(1.0, 1.0, w - 2.0, h - 2.0, r),
            fill=bg_hex,
            outline=border_hex,
            width=1.5,
            smooth=True,
            splinesteps=32,
            tags=("glass",),
        )
        # 2. Innerer heller Aero/macOS-Glanzrand (1px weiß)
        bg_cv.create_polygon(
            *_rounded_rect_points(2.5, 2.5, w - 3.5, h - 3.5, max(4.0, r - 1.5)),
            fill="",
            outline=BORDER_RIM,
            width=1.0,
            smooth=True,
            splinesteps=32,
            tags=("glass",),
        )
        # 3. Dezenter Top-Gloss-Reflex
        sheen_x0 = min(w * 0.25, max(10.0, r + 4.0))
        sheen_x1 = max(sheen_x0, w - sheen_x0)
        if sheen_x1 > sheen_x0 + 12.0:
            bg_cv.create_line(
                sheen_x0, 3.5, sheen_x1, 3.5,
                fill=BG_GLOSS, width=1.5, capstyle="round", tags=("glass",),
            )

    def _make_glass_popup(
        self,
        *,
        no_activate: bool = True,
        border_hex: str = BORDER_SUBTLE,
        radius: int = 20,
        alpha: float = 0.88,
        bg_hex: str = BG_CARD,
        pad_x: int = 16,
        pad_y: int = 12,
    ) -> tuple[tk.Toplevel, tk.Frame]:
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.configure(bg=TRANSPARENT, highlightthickness=0, bd=0)
        try:
            win.attributes("-transparentcolor", TRANSPARENT)
        except tk.TclError:
            pass
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        bg_cv = tk.Canvas(win, bg=TRANSPARENT, highlightthickness=0, bd=0)
        bg_cv.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        body = tk.Frame(win, bg=bg_hex, highlightthickness=0, bd=0)
        body.pack(fill="both", expand=True, padx=pad_x, pady=pad_y)
        self._glass_cfg[id(win)] = (border_hex, int(radius), float(alpha), bool(no_activate), bg_hex, bg_cv)
        bg_cv.bind("<Configure>", lambda _e, w=win: self._redraw_glass_shell(w))
        win.update_idletasks()
        _apply_ex_style(win, click_through=False, no_activate=no_activate, layered=True)
        _apply_glass_alpha(win, alpha)
        win.withdraw()
        return win, body

    def _present_hud_window(self, win: tk.Toplevel | None, *, alpha_override: float | None = None) -> None:
        if win is None:
            return
        cfg = self._glass_cfg.get(id(win))
        if cfg is not None:
            _b, _r, alpha, no_activate, _bg, _cv = cfg
        else:
            alpha, no_activate = 0.88, True
        use_alpha = float(alpha) if alpha_override is None else float(alpha_override)
        win.deiconify()
        win.update_idletasks()
        self._redraw_glass_shell(win)
        _apply_ex_style(win, click_through=False, no_activate=no_activate, layered=True)
        _apply_glass_alpha(win, use_alpha)
        win.lift()
        self._ensure_win_topmost(win)
        _exclude_from_capture(win)

    def _pointer_inside_win(self, win: tk.Toplevel | None) -> bool:
        if win is None:
            return False
        try:
            rx = win.winfo_rootx()
            ry = win.winfo_rooty()
            rw = win.winfo_width()
            rh = win.winfo_height()
            mx, my = self._system_cursor_pos()
            return (rx <= mx <= rx + rw) and (ry <= my <= ry + rh)
        except Exception:
            return False

    def _primary_screen_height(self) -> int:
        if os.name == "nt":
            try:
                h = int(ctypes.windll.user32.GetSystemMetrics(1))
                if h > 0:
                    return h
            except Exception:
                pass
        return int(self.vh)

    def _primary_work_area(self) -> tuple[int, int, int, int]:
        """Nutzbereich des primaeren Monitors ohne Windows-Taskleiste."""
        if os.name == "nt":
            try:
                u32 = ctypes.windll.user32
                rect = wintypes.RECT()
                if u32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
                    rw = int(rect.right - rect.left)
                    rh = int(rect.bottom - rect.top)
                    if rw > 0 and rh > 0:
                        return int(rect.left), int(rect.top), rw, rh
                w = u32.GetSystemMetrics(0)
                h = u32.GetSystemMetrics(1)
                if w > 0 and h > 0:
                    return 0, 0, w, h
            except Exception:
                pass
        return self.vx, self.vy, self.vw, self.vh

    def _post_api(self, path: str, body: dict) -> None:
        def _send():
            try:
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(
                    self.api_url + path,
                    data=data,
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(req, timeout=3.0):
                    pass
            except Exception as exc:
                print(f"[overlay] API {path} Fehler: {exc}", file=sys.stderr, flush=True)

        threading.Thread(target=_send, daemon=True).start()

    def _init_hud_windows(self) -> None:
        # 1. Kompakter Stopp / Zeichnungen-loeschen Chip (oben rechts neben Pill)
        self._chip_win, chip_body = self._make_glass_popup(
            no_activate=True,
            border_hex="#fb7185",
            radius=12,
            alpha=ALPHA_CHIP,
            bg_hex="#4c1d2b",
            pad_x=8,
            pad_y=3,
        )
        self._chip_btn = _make_pill_button(
            chip_body,
            "■ Stopp",
            self._on_chip_click,
            bg="#4c1d2b",
            hover_bg="#6b2439",
            fg="#ffe4e6",
            font=self.font_small,
            padx=5,
            pady=1,
        )
        self._chip_btn.pack()

        # 2. On-Screen Confirm Toast (bei Safety-Gate-Rueckfragen)
        self._confirm_win, c_frame = self._make_glass_popup(
            no_activate=True,
            border_hex="#fbbf24",
            radius=16,
            alpha=ALPHA_MODAL,
            bg_hex=BG_CARD,
            pad_x=14,
            pad_y=11,
        )
        tk.Label(
            c_frame,
            text="●  Bestätigung nötig",
            font=self.font_bold,
            fg="#fde68a",
            bg=BG_CARD,
            anchor="w",
        ).pack(fill="x")
        c_well = tk.Frame(c_frame, bg=BORDER_HAIRLINE, padx=1, pady=1)
        c_well.pack(fill="x", pady=(8, 8))
        self._confirm_prompt_lbl = tk.Label(
            c_well,
            text="",
            font=self.font_mono,
            fg=TEXT_PRIMARY,
            bg=BG_WELL,
            justify="left",
            wraplength=340,
            padx=10,
            pady=8,
            anchor="w",
        )
        self._confirm_prompt_lbl.pack(fill="x")
        self._confirm_bar_canvas = tk.Canvas(
            c_frame, width=340, height=3, bg=BORDER_HAIRLINE, highlightthickness=0, bd=0
        )
        self._confirm_bar_canvas.pack(fill="x", pady=(0, 9))
        self._confirm_bar_rect = self._confirm_bar_canvas.create_rectangle(0, 0, 340, 3, fill=ACCENT_WARN, outline="")
        btn_row = tk.Frame(c_frame, bg=BG_CARD)
        btn_row.pack(fill="x")
        _make_pill_button(
            btn_row,
            "Ablehnen",
            lambda: self._send_confirm(False),
            bg="#4c1d2b",
            hover_bg="#6b2439",
            fg="#ffe4e6",
            font=self.font_small,
            padx=11,
            pady=4,
        ).pack(side="right")
        _make_pill_button(
            btn_row,
            "Erlauben",
            lambda: self._send_confirm(True),
            bg="#10b981",
            hover_bg="#059669",
            fg="#04201a",
            font=self.font_small,
            padx=11,
            pady=4,
        ).pack(side="right", padx=(0, 6))

        # 3. Floating Answer Card (Dunkles Rauchglas Hellblau — mittig über Taskbar, 20s Auto-Despawn)
        self._answer_win, a_frame = self._make_glass_popup(
            no_activate=True,
            border_hex=BORDER_SUBTLE,
            radius=18,
            alpha=ALPHA_ANSWER,
            bg_hex=BG_CARD,
            pad_x=12,
            pad_y=9,
        )
        a_top = tk.Frame(a_frame, bg=BG_CARD)
        a_top.pack(fill="x", pady=(0, 5))
        tk.Label(
            a_top,
            text="●",
            font=self.font_small,
            fg=ACCENT,
            bg=BG_CARD,
        ).pack(side="left", padx=(0, 5))
        tk.Label(
            a_top,
            text="Freefall Guide",
            font=self.font_bold,
            fg="#e0f2fe",
            bg=BG_CARD,
        ).pack(side="left")
        self._answer_timer_lbl = tk.Label(
            a_top,
            text="20s",
            font=self.font_small,
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self._answer_timer_lbl.pack(side="left", padx=(8, 0))
        _make_pill_button(
            a_top,
            "✕",
            self._hide_answer,
            bg=BG_BTN,
            hover_bg="#6b2439",
            fg=TEXT_MUTED,
            font=self.font_small,
            padx=7,
            pady=2,
        ).pack(side="right")
        self._answer_copy_btn = _make_pill_button(
            a_top,
            "Kopieren",
            self._copy_answer,
            bg=BG_BTN,
            hover_bg=BG_BTN_HOVER,
            fg=TEXT_PRIMARY,
            font=self.font_small,
            padx=8,
            pady=2,
        )
        self._answer_copy_btn.pack(side="right", padx=(0, 5))
        _make_pill_button(
            a_top,
            "Vorlesen",
            self._speak_answer,
            bg="#0ea5e9",
            hover_bg="#0284c7",
            fg="#ffffff",
            font=self.font_small,
            padx=8,
            pady=2,
        ).pack(side="right", padx=(0, 5))
        tk.Frame(a_frame, bg=BORDER_HAIRLINE, height=1).pack(fill="x", pady=(0, 5))
        self._answer_txt = tk.Text(
            a_frame,
            width=44,
            height=4,
            wrap="word",
            font=self.font_body,
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
            bd=0,
            padx=2,
            pady=1,
            spacing1=1,
            spacing2=2,
            spacing3=1,
            highlightthickness=0,
        )
        self._answer_txt.pack(fill="both", expand=True)
        _bind_smooth_wheel(self._answer_txt)
        self._answer_txt.configure(state="disabled")
        self._answer_win.bind("<Enter>", lambda _e: self._on_answer_hover(True))
        self._answer_win.bind("<Leave>", lambda _e: self._on_answer_hover(False))

        # 3b. Kompakte Live-Aktionskette (Dunkles Rauchglas Hellblau — Ecke unten rechts, 20s Auto-Despawn)
        self._feed_win, f_frame = self._make_glass_popup(
            no_activate=True,
            border_hex=BORDER_SUBTLE,
            radius=16,
            alpha=ALPHA_FEED,
            bg_hex=BG_CARD,
            pad_x=10,
            pad_y=8,
        )
        f_top = tk.Frame(f_frame, bg=BG_CARD)
        f_top.pack(fill="x", pady=(0, 5))
        self._feed_dot_lbl = tk.Label(
            f_top,
            text="●",
            font=self.font_small,
            fg=ACCENT,
            bg=BG_CARD,
        )
        self._feed_dot_lbl.pack(side="left", padx=(0, 4))
        tk.Label(
            f_top,
            text="Aktionskette",
            font=self.font_small,
            fg="#bae6fd",
            bg=BG_CARD,
        ).pack(side="left")
        self._feed_timer_lbl = tk.Label(
            f_top,
            text="",
            font=self.font_small,
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self._feed_timer_lbl.pack(side="left", padx=(6, 0))
        _make_pill_button(
            f_top,
            "✕",
            self._dismiss_feed,
            bg=BG_BTN,
            hover_bg="#6b2439",
            fg=TEXT_MUTED,
            font=self.font_small,
            padx=6,
            pady=1,
        ).pack(side="right")
        self._feed_status_lbl = tk.Label(
            f_top,
            text="LIVE",
            font=self.font_small,
            fg=ACCENT_LIVE,
            bg=BG_BTN,
            padx=6,
            pady=1,
        )
        self._feed_status_lbl.pack(side="right", padx=(0, 5))
        tk.Frame(f_frame, bg=BORDER_HAIRLINE, height=1).pack(fill="x", pady=(0, 5))
        self._feed_txt = tk.Text(
            f_frame,
            width=32,
            height=6,
            wrap="word",
            font=self.font_mono,
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
            bd=0,
            padx=2,
            pady=1,
            spacing1=1,
            spacing3=1,
            highlightthickness=0,
        )
        self._feed_txt.pack(fill="both", expand=True)
        _bind_smooth_wheel(self._feed_txt)
        self._feed_txt.tag_configure("ts", foreground="#7aa2c7")
        self._feed_txt.tag_configure("task", foreground="#f0f8ff")
        self._feed_txt.tag_configure("turn", foreground="#9ec0de")
        self._feed_txt.tag_configure("cmd", foreground="#7dd3fc")
        self._feed_txt.tag_configure("act", foreground="#6ee7b7")
        self._feed_txt.tag_configure("draw", foreground="#c4b5fd")
        self._feed_txt.tag_configure("ans", foreground="#bae6fd")
        self._feed_txt.tag_configure("warn", foreground="#fcd34d")
        self._feed_txt.tag_configure("err", foreground="#fda4af")
        self._feed_txt.tag_configure("done", foreground="#6ee7b7")
        self._feed_txt.configure(state="disabled")
        self._feed_win.bind("<Enter>", lambda _e: self._on_feed_hover(True))
        self._feed_win.bind("<Leave>", lambda _e: self._on_feed_hover(False))

        # 4. Skydive Quick-Command Spotlight Bar (Dunkles Aero Rauchglas)
        self._quick_win, q_frame = self._make_glass_popup(
            no_activate=False,
            border_hex=BORDER_SUBTLE,
            radius=18,
            alpha=ALPHA_MODAL,
            bg_hex=BG_CARD,
            pad_x=14,
            pad_y=11,
        )
        q_top = tk.Frame(q_frame, bg=BG_CARD)
        q_top.pack(fill="x", pady=(0, 7))
        tk.Label(
            q_top,
            text="●",
            font=self.font_small,
            fg=ACCENT,
            bg=BG_CARD,
        ).pack(side="left", padx=(0, 5))
        tk.Label(
            q_top,
            text="Freefall",
            font=self.font_bold,
            fg="#e0f2fe",
            bg=BG_CARD,
        ).pack(side="left")
        tk.Label(
            q_top,
            text="Enter = Live · Strg+Enter = Guide · Esc",
            font=self.font_small,
            fg=TEXT_MUTED,
            bg=BG_CARD,
        ).pack(side="right")
        q_well = tk.Frame(q_frame, bg="#3b6b96", padx=1, pady=1)
        q_well.pack(fill="x", pady=(0, 9))
        self._quick_entry = tk.Entry(
            q_well,
            width=44,
            font=self.font_body,
            fg=TEXT_PRIMARY,
            bg=BG_WELL,
            insertbackground=ACCENT,
            relief="flat",
            bd=6,
        )
        self._quick_entry.pack(fill="x")
        self._quick_entry.bind("<Return>", lambda _e: self._submit_quick())
        self._quick_entry.bind("<Control-Return>", lambda _e: self._submit_quick("guide"))
        self._quick_entry.bind("<Escape>", lambda _e: self._hide_quick_bar())

        q_bar = tk.Frame(q_frame, bg=BG_CARD)
        q_bar.pack(fill="x")
        for m, label in (("live", "Live"), ("guide", "Guide (Zeichnen)"), ("dry-run", "Dry-Run")):
            btn = tk.Button(
                q_bar,
                text=label,
                font=self.font_small,
                bd=0,
                relief="flat",
                highlightthickness=0,
                padx=9,
                pady=3,
                cursor="hand2",
                command=lambda mode=m: self._set_quick_mode(mode),
            )
            btn.pack(side="left", padx=(0, 5))
            self._quick_mode_btns[m] = btn
        _make_pill_button(
            q_bar,
            "Starten",
            lambda: self._submit_quick(),
            bg=ACCENT,
            hover_bg="#0ea5e9",
            fg="#04111f",
            font=self.font_small,
            padx=12,
            pady=3,
        ).pack(side="right")
        self._set_quick_mode("live")

    def _set_quick_mode(self, mode: str) -> None:
        self._quick_mode = mode
        for m, btn in self._quick_mode_btns.items():
            if m == mode:
                bg = ACCENT_LIVE if m == "live" else ACCENT if m == "guide" else ACCENT_DRY
                btn.configure(bg=bg, fg="#04111f")
            else:
                btn.configure(bg=BG_BTN, fg=TEXT_SECONDARY)

    def _show_quick_bar(self) -> None:
        if self._quick_win is None:
            return
        px, py, pw, ph = self._primary_work_area()
        self._quick_win.update_idletasks()
        w = max(420, self._quick_win.winfo_reqwidth())
        h = max(104, self._quick_win.winfo_reqheight())
        x = int(px + (pw - w) / 2)
        y = int(py + ph * 0.24)
        self._quick_win.geometry(f"{w}x{h}+{x}+{y}")
        self._present_hud_window(self._quick_win)
        try:
            self._quick_win.focus_force()
            if self._quick_entry is not None:
                self._quick_entry.focus_set()
                self._quick_entry.selection_range(0, "end")
        except Exception:
            pass

    def _toggle_quick_bar(self) -> None:
        if self._quick_win is None:
            return
        if self._quick_win.state() != "withdrawn":
            self._hide_quick_bar()
            return
        self._show_quick_bar()

    def _hide_quick_bar(self) -> None:
        if self._quick_win is not None:
            try:
                self._quick_win.withdraw()
            except tk.TclError:
                pass

    def _submit_quick(self, override_mode: str | None = None) -> None:
        if self._quick_entry is None:
            return
        text = self._quick_entry.get().strip()
        if not text:
            return
        mode = override_mode or self._quick_mode
        self._quick_entry.delete(0, "end")
        self._hide_quick_bar()
        self._post_api("/api/task", {"text": text, "mode": mode})

    def _on_chip_click(self) -> None:
        if self._chip_mode == "stop":
            self._post_api("/api/stop", {})
        elif self._chip_mode == "clear":
            self._clear_drawings()
            self._hide_answer()
            self._update_chip()

    def _send_confirm(self, allow: bool) -> None:
        self._hide_confirm()
        self._post_api("/api/confirm", {"allow": bool(allow)})

    def _show_confirm(self, prompt: str, timeout_s: float = 60.0) -> None:
        if self._confirm_win is None or self._confirm_prompt_lbl is None:
            return
        self._confirm_prompt_lbl.configure(text=prompt)
        self._confirm_total = max(1.0, float(timeout_s))
        self._confirm_deadline = time.monotonic() + self._confirm_total
        px, py, pw, _ph = self._primary_work_area()
        self._confirm_win.update_idletasks()
        w = max(360, self._confirm_win.winfo_reqwidth())
        h = max(135, self._confirm_win.winfo_reqheight())
        x = int(px + (pw - w) / 2)
        y = int(py + 64)
        self._confirm_win.geometry(f"{w}x{h}+{x}+{y}")
        self._present_hud_window(self._confirm_win)

    def _hide_confirm(self) -> None:
        self._confirm_deadline = 0.0
        if self._confirm_win is not None:
            try:
                self._confirm_win.withdraw()
            except tk.TclError:
                pass

    def _show_answer(self, text: str) -> None:
        if self._answer_win is None or self._answer_txt is None:
            return
        self._answer_content = text
        lines = max(
            2,
            min(7, sum(max(1, (len(ln) // 48) + 1) for ln in (text.splitlines() or [""]))),
        )
        self._answer_txt.configure(height=lines)
        self._answer_txt.configure(state="normal")
        self._answer_txt.delete("1.0", "end")
        self._answer_txt.insert("1.0", text)
        self._answer_txt.configure(state="disabled")
        self._answer_win.update_idletasks()
        w, h, x, y = _compute_answer_popup_geometry(
            self._primary_work_area(),
            self._answer_win.winfo_reqwidth(),
            self._answer_win.winfo_reqheight(),
            self.ui_scale,
        )
        self._answer_win.geometry(f"{w}x{h}+{x}+{y}")
        now = time.monotonic()
        self._answer_shown_at = now
        self._answer_auto_hide_at = now + POPUP_DESPAWN_S
        self._answer_hovered = False
        self._answer_paused_rem = 0.0
        self._answer_last_sec = int(POPUP_DESPAWN_S)
        if self._answer_timer_lbl is not None:
            self._answer_timer_lbl.configure(text=f"{int(POPUP_DESPAWN_S)}s")
        self._present_hud_window(self._answer_win)

    def _on_answer_hover(self, entering: bool) -> None:
        if self._answer_win is None:
            return
        now = time.monotonic()
        if entering:
            if (now - self._answer_shown_at) < 0.45:
                return
            self._answer_hovered = True
            if self._answer_auto_hide_at > 0.0:
                self._answer_paused_rem = max(3.0, self._answer_auto_hide_at - now)
            _apply_glass_alpha(self._answer_win, 0.74)
            if self._answer_timer_lbl is not None:
                self._answer_timer_lbl.configure(text="❚❚")
        else:
            if self._pointer_inside_win(self._answer_win):
                return
            self._answer_hovered = False
            if self._answer_paused_rem > 0.0:
                self._answer_auto_hide_at = now + max(5.0, self._answer_paused_rem)
                self._answer_paused_rem = 0.0
                self._answer_last_sec = -1
            _apply_glass_alpha(self._answer_win, ALPHA_ANSWER)

    def _hide_answer(self) -> None:
        self._answer_auto_hide_at = 0.0
        self._answer_hovered = False
        self._answer_paused_rem = 0.0
        self._answer_last_sec = -1
        if self._answer_win is not None:
            try:
                self._answer_win.withdraw()
            except tk.TclError:
                pass

    def _copy_answer(self) -> None:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self._answer_content)
        except Exception:
            return
        if self._answer_copy_btn is not None:
            if self._answer_copy_reset_id is not None:
                try:
                    self.root.after_cancel(self._answer_copy_reset_id)
                except Exception:
                    pass
            self._answer_copy_btn.configure(text="✓ Kopiert", fg="#6ee7b7")
            self._answer_copy_reset_id = self.root.after(1600, self._reset_copy_btn)

    def _reset_copy_btn(self) -> None:
        self._answer_copy_reset_id = None
        if self._answer_copy_btn is not None:
            try:
                self._answer_copy_btn.configure(text="Kopieren", fg=TEXT_PRIMARY)
            except tk.TclError:
                pass

    def _speak_answer(self) -> None:
        if self._answer_content.strip():
            self._post_api("/api/tts-speak", {"text": self._answer_content})

    # -- Live-Aktionskette (Ecke unten rechts) ---------------------------------
    def _update_feed_status(self) -> None:
        if self._feed_status_lbl is None:
            return
        mode_txt = "GUIDE" if self.mode == "guide" else "DRY-RUN" if self.mode == "dry-run" else "LIVE"
        if self.run_state == "done":
            lbl, col = f"{mode_txt} · ✓", ACCENT_DONE
        elif self.run_state == "error":
            lbl, col = f"{mode_txt} · ✖", ACCENT_ERR
        elif self.run_state == "confirm":
            lbl, col = f"{mode_txt} · ⚠", ACCENT_WARN
        else:
            col = ACCENT_GUIDE if self.mode == "guide" else ACCENT_DRY if self.mode == "dry-run" else ACCENT_LIVE
            lbl = mode_txt
        self._feed_status_lbl.configure(text=lbl, fg=col)
        if self._feed_dot_lbl is not None:
            self._feed_dot_lbl.configure(fg=col)

    def _on_feed_hover(self, entering: bool) -> None:
        if self._feed_win is None:
            return
        now = time.monotonic()
        if entering:
            if (now - self._feed_shown_at) < 0.45:
                return
            self._feed_hovered = True
            if self._feed_auto_hide_at > 0.0:
                self._feed_paused_rem = max(3.0, self._feed_auto_hide_at - now)
            _apply_glass_alpha(self._feed_win, 0.72)
            if self._feed_timer_lbl is not None and self._feed_auto_hide_at > 0.0:
                self._feed_timer_lbl.configure(text="❚❚")
        else:
            if self._pointer_inside_win(self._feed_win):
                return
            self._feed_hovered = False
            if self._feed_paused_rem > 0.0:
                self._feed_auto_hide_at = now + max(5.0, self._feed_paused_rem)
                self._feed_paused_rem = 0.0
                self._feed_last_sec = -1
            _apply_glass_alpha(self._feed_win, ALPHA_FEED)

    def _render_feed(self) -> None:
        if self._feed_win is None or self._feed_txt is None or self._feed_dismissed:
            return
        self._feed_txt.configure(state="normal")
        self._feed_txt.delete("1.0", "end")
        for idx, (tag, line) in enumerate(self._feed_entries):
            prefix = "\n" if idx > 0 else ""
            if prefix:
                self._feed_txt.insert("end", prefix)
            # Optionalen Zeitstempel (" 1.2s ") dezent hervorheben
            if len(line) > 6 and line[4:6] == "s ":
                self._feed_txt.insert("end", line[:6], ("ts",))
                self._feed_txt.insert("end", line[6:], (tag,))
            else:
                self._feed_txt.insert("end", line, (tag,))
        self._feed_txt.see("end")
        self._feed_txt.configure(state="disabled")
        self._update_feed_status()
        self._feed_win.update_idletasks()
        w, h, x, y = _compute_feed_corner_geometry(
            self._primary_work_area(),
            self._feed_win.winfo_reqwidth(),
            self._feed_win.winfo_reqheight(),
            self.ui_scale,
        )
        self._feed_win.geometry(f"{w}x{h}+{x}+{y}")
        self._present_hud_window(self._feed_win)

    def _reset_feed(self, mode: str, task: str) -> None:
        self._feed_entries = []
        self._feed_dismissed = False
        self._feed_auto_hide_at = 0.0
        self._feed_shown_at = time.monotonic()
        self._feed_hovered = False
        self._feed_paused_rem = 0.0
        self._feed_last_sec = -1
        if self._feed_timer_lbl is not None:
            self._feed_timer_lbl.configure(text="")
        entry = _format_feed_entry("task", task or "Auftrag gestartet", 0.0)
        if entry is not None:
            self._feed_entries.append(entry)
        self._render_feed()

    def _append_feed(self, kind: str, text: str, t: float | None = None) -> None:
        entry = _format_feed_entry(kind, text, t)
        if entry is None:
            return
        self._feed_entries.append(entry)
        if len(self._feed_entries) > 18:
            del self._feed_entries[:-18]
        if not self._feed_dismissed:
            self._render_feed()

    def _dismiss_feed(self) -> None:
        self._hide_feed(dismiss=True)

    def _hide_feed(self, *, dismiss: bool = False) -> None:
        self._feed_auto_hide_at = 0.0
        self._feed_hovered = False
        self._feed_paused_rem = 0.0
        self._feed_last_sec = -1
        if self._feed_timer_lbl is not None:
            self._feed_timer_lbl.configure(text="")
        if dismiss:
            self._feed_dismissed = True
        if self._feed_win is not None:
            try:
                self._feed_win.withdraw()
            except tk.TclError:
                pass

    def _update_chip(self, pill_right_x: float | None = None) -> None:
        if self._chip_win is None or self._chip_btn is None:
            return
        running = self.run_state in {"thinking", "working", "instant", "confirm"}
        has_draws = bool(self.drawings)
        cfg = self._glass_cfg.get(id(self._chip_win))
        if running:
            self._chip_mode = "stop"
            self._chip_btn._base_bg = "#4c1d2b"  # type: ignore[attr-defined]
            self._chip_btn._hover_bg = "#6b2439"  # type: ignore[attr-defined]
            self._chip_btn.configure(text="■ Stopp", fg="#ffe4e6", bg="#4c1d2b", activebackground="#6b2439")
            if cfg is not None:
                self._glass_cfg[id(self._chip_win)] = ("#fb7185", cfg[1], ALPHA_CHIP, cfg[3], "#4c1d2b", cfg[5])
                self._chip_btn.master.configure(bg="#4c1d2b")
        elif has_draws:
            self._chip_mode = "clear"
            self._chip_btn._base_bg = BG_CARD  # type: ignore[attr-defined]
            self._chip_btn._hover_bg = BG_BTN  # type: ignore[attr-defined]
            self._chip_btn.configure(text="✕ Zeichnungen", fg=TEXT_PRIMARY, bg=BG_CARD, activebackground=BG_BTN)
            if cfg is not None:
                self._glass_cfg[id(self._chip_win)] = (BORDER_SUBTLE, cfg[1], ALPHA_CHIP, cfg[3], BG_CARD, cfg[5])
                self._chip_btn.master.configure(bg=BG_CARD)
        else:
            self._chip_mode = ""
            try:
                self._chip_win.withdraw()
            except tk.TclError:
                pass
            return

        self._chip_win.update_idletasks()
        cw = self._chip_win.winfo_reqwidth()
        ch = self._chip_win.winfo_reqheight()
        px, py, pw, _ph = self._primary_work_area()
        x = int((pill_right_x + 10) if pill_right_x is not None else (px + pw - cw - 24))
        x = min(x, px + pw - cw - 12)
        y = int(py + 23)
        self._chip_win.geometry(f"{cw}x{ch}+{x}+{y}")
        self._present_hud_window(self._chip_win)

    def _close_snip_dimmer(self) -> None:
        if self._snip_win is not None:
            try:
                self._snip_win.destroy()
            except tk.TclError:
                pass
            self._snip_win = None

    def _close_snip_prompt(self, *, clear_box: bool = False) -> None:
        if self._snip_prompt_win is not None:
            try:
                self._snip_prompt_win.destroy()
            except tk.TclError:
                pass
            self._snip_prompt_win = None
            self._snip_entry = None
        if clear_box:
            self._erase_draw_by_id("snip_region")
            self._update_chip()

    def _start_snip(self) -> None:
        self._hide_quick_bar()
        self._close_snip_dimmer()
        self._close_snip_prompt(clear_box=True)

        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.geometry(f"{self.vw}x{self.vh}+{self.vx}+{self.vy}")
        win.configure(bg="#020617", cursor="crosshair")
        try:
            win.attributes("-topmost", True)
            win.attributes("-alpha", 0.22)
        except tk.TclError:
            pass
        win.update_idletasks()
        _apply_ex_style(win, click_through=False, no_activate=False)
        self._snip_win = win

        cv = tk.Canvas(win, width=self.vw, height=self.vh, bg="#020617", highlightthickness=0, bd=0, cursor="crosshair")
        cv.pack(fill="both", expand=True)

        px, py, pw, _ph = self._primary_work_area()
        banner = "Bereich aufziehen (Snip & Guide) · Esc oder Rechtsklick = Abbruch"
        bw = self.font_bold.measure(banner) + int(round(36 * self.ui_scale))
        bh = self.font_bold.metrics("linespace") + int(round(16 * self.ui_scale))
        bx = (px - self.vx) + pw / 2
        by = (py - self.vy) + int(round(34 * self.ui_scale))
        cv.create_polygon(
            *_rounded_rect_points(bx - bw / 2, by - bh / 2, bx + bw / 2, by + bh / 2, bh / 2),
            fill=BG_DARK, outline=BORDER_SUBTLE, width=1.5, smooth=True, splinesteps=24,
        )
        cv.create_text(
            bx,
            by,
            text=banner,
            fill=TEXT_PRIMARY,
            font=self.font_bold,
        )

        drag = {"x0": 0, "y0": 0, "active": False, "rect": None, "dim_lbl": None}

        def _cancel(_ev=None) -> None:
            self._close_snip_dimmer()

        def _on_press(ev) -> None:
            drag["x0"], drag["y0"], drag["active"] = int(ev.x), int(ev.y), True
            if drag["rect"] is None:
                drag["rect"] = cv.create_rectangle(
                    ev.x, ev.y, ev.x, ev.y, outline="#38bdf8", fill="#0ea5e9", stipple="gray25", width=2
                )
                drag["dim_lbl"] = cv.create_text(
                    ev.x, ev.y - 12, text="", fill="#f8fafc", font=self.font_bold, anchor="sw"
                )

        def _on_move(ev) -> None:
            if not drag["active"] or drag["rect"] is None:
                return
            x0, y0 = drag["x0"], drag["y0"]
            x1, y1 = int(ev.x), int(ev.y)
            lx, rx = min(x0, x1), max(x0, x1)
            ty, by_ = min(y0, y1), max(y0, y1)
            cv.coords(drag["rect"], lx, ty, rx, by_)
            if drag["dim_lbl"] is not None:
                cv.coords(drag["dim_lbl"], lx + 4, max(20, ty - 6))
                cv.itemconfigure(drag["dim_lbl"], text=f"{rx - lx} × {by_ - ty} px")

        def _on_release(ev) -> None:
            if not drag["active"]:
                return
            drag["active"] = False
            x0, y0 = drag["x0"], drag["y0"]
            x1, y1 = int(ev.x), int(ev.y)
            lx, rx = min(x0, x1), max(x0, x1)
            ty, by_ = min(y0, y1), max(y0, y1)
            gw, gh = int(rx - lx), int(by_ - ty)
            gx, gy = int(self.vx + lx), int(self.vy + ty)
            self._close_snip_dimmer()
            if gw >= 24 and gh >= 24:
                self._open_snip_prompt(gx, gy, gw, gh)

        cv.bind("<ButtonPress-1>", _on_press)
        cv.bind("<B1-Motion>", _on_move)
        cv.bind("<ButtonRelease-1>", _on_release)
        cv.bind("<ButtonPress-3>", _cancel)
        win.bind("<Escape>", _cancel)
        try:
            win.deiconify()
            win.lift()
            self._ensure_win_topmost(win)
            win.focus_force()
        except Exception:
            pass

    def _open_snip_prompt(self, gx: int, gy: int, gw: int, gh: int) -> None:
        self._snip_region = (gx, gy, gw, gh)
        if not self.active:
            self._show_window()
        self._render_draw(
            {
                "shape": "box",
                "id": "snip_region",
                "x": gx,
                "y": gy,
                "w": gw,
                "h": gh,
                "color": "cyan",
                "width": 2,
                "label": f"Ausschnitt {gw}×{gh}",
            },
            time.monotonic(),
        )
        self._update_chip()

        win, frame = self._make_glass_popup(
            no_activate=False,
            border_hex=BORDER_SUBTLE,
            radius=16,
            alpha=ALPHA_MODAL,
            bg_hex=BG_CARD,
            pad_x=13,
            pad_y=10,
        )
        self._snip_prompt_win = win
        top = tk.Frame(frame, bg=BG_CARD)
        top.pack(fill="x", pady=(0, 6))
        tk.Label(
            top,
            text=f"●  Snip & Guide · {gw}×{gh} px",
            font=self.font_bold,
            fg="#e0f2fe",
            bg=BG_CARD,
        ).pack(side="left")
        _make_pill_button(
            top,
            "✕",
            lambda: self._close_snip_prompt(clear_box=True),
            bg=BG_BTN,
            hover_bg="#6b2439",
            fg=TEXT_MUTED,
            font=self.font_small,
            padx=7,
            pady=2,
        ).pack(side="right")

        e_well = tk.Frame(frame, bg="#3b6b96", padx=1, pady=1)
        e_well.pack(fill="x", pady=(0, 8))
        entry = tk.Entry(
            e_well,
            width=36,
            font=self.font_body,
            fg=TEXT_PRIMARY,
            bg=BG_WELL,
            insertbackground=ACCENT,
            relief="flat",
            bd=6,
        )
        entry.pack(fill="x")
        self._snip_entry = entry

        def _submit(mode: str) -> None:
            raw = entry.get().strip() if entry else ""
            prompt = raw or "Erkläre mir kurz diesen markierten Bereich"
            reg = [gx, gy, gw, gh]
            self._close_snip_prompt(clear_box=False)
            self._post_api("/api/task", {"text": prompt, "mode": mode, "region": reg})

        entry.bind("<Return>", lambda _e: _submit("guide"))
        entry.bind("<Control-Return>", lambda _e: _submit("live"))
        win.bind("<Escape>", lambda _e: self._close_snip_prompt(clear_box=True))

        row = tk.Frame(frame, bg=BG_CARD)
        row.pack(fill="x")
        tk.Label(
            row,
            text="Enter = Guide · Strg+Enter = Live",
            font=self.font_small,
            fg=TEXT_MUTED,
            bg=BG_CARD,
        ).pack(side="left")
        _make_pill_button(
            row,
            "Live",
            lambda: _submit("live"),
            bg=ACCENT_LIVE,
            hover_bg="#f97316",
            fg="#04111f",
            font=self.font_small,
            padx=10,
            pady=3,
        ).pack(side="right")
        _make_pill_button(
            row,
            "Guide fragen",
            lambda: _submit("guide"),
            bg=ACCENT,
            hover_bg="#0ea5e9",
            fg="#04111f",
            font=self.font_small,
            padx=10,
            pady=3,
        ).pack(side="right", padx=(0, 6))

        px, py, pw, ph = self._primary_work_area()
        win.update_idletasks()
        w = max(360, win.winfo_reqwidth())
        h = max(106, win.winfo_reqheight())
        wx = max(px + 12, min(gx, px + pw - w - 12))
        wy = gy + gh + 10
        if wy + h > py + ph - 12:
            wy = max(py + 12, gy - h - 10)
        win.geometry(f"{w}x{h}+{wx}+{wy}")
        self._present_hud_window(win)
        try:
            win.focus_force()
            entry.focus_set()
        except Exception:
            pass

    # -- Globaler Hotkey fuer Quick-Bar & Snip ---------------------------------
    def _start_hotkey_thread(self) -> None:
        if os.name != "nt":
            return
        hk_quick = _parse_hotkey_win32(self.hotkey_spec)
        hk_snip = _parse_hotkey_win32(self.snip_hotkey_spec)
        if hk_quick is None and hk_snip is None:
            return

        def _loop() -> None:
            try:
                u32 = ctypes.windll.user32
                reg_q = bool(hk_quick and u32.RegisterHotKey(None, 1, hk_quick[0], hk_quick[1]))
                reg_s = bool(hk_snip and u32.RegisterHotKey(None, 2, hk_snip[0], hk_snip[1]))
                if not reg_q and not reg_s:
                    return
                msg = wintypes.MSG()
                while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == 0x0312:  # WM_HOTKEY
                        if msg.wParam == 1:
                            self._hotkey_queue.put("toggle_quick")
                        elif msg.wParam == 2:
                            self._hotkey_queue.put("start_snip")
                if reg_q:
                    u32.UnregisterHotKey(None, 1)
                if reg_s:
                    u32.UnregisterHotKey(None, 2)
            except Exception:
                pass

        threading.Thread(target=_loop, daemon=True, name="overlay-hotkey").start()

    # -- Nachrichten -----------------------------------------------------------
    def _poll_socket(self) -> None:
        for _ in range(80):
            try:
                data, _addr = self.sock.recvfrom(65535)
            except (BlockingIOError, OSError):
                return
            try:
                msg = json.loads(data.decode("utf-8"))
            except Exception:
                continue
            if isinstance(msg, dict):
                self._handle(msg)

    def _handle(self, msg: dict) -> None:
        cmd = msg.get("cmd")
        now = time.monotonic()
        if cmd == "show":
            self.mode = str(msg.get("mode") or "live")
            self.task = str(msg.get("task") or "")
            self.run_state = "thinking"
            self.state_label = ""
            self.state_auto_hide_at = 0.0
            self._drawings_auto_hide_at = 0.0
            self._show_window()
            self._reset_feed(self.mode, self.task)
            gx, gy = self._system_cursor_pos()
            self.pos_x, self.pos_y = gx, gy
            self.cursor_visible = True
            self._draw_cursor(now)
            pill_right = self._draw_pill()
            self._update_chip(pill_right)
        elif cmd == "state":
            self.run_state = str(msg.get("state") or "working")
            if msg.get("mode"):
                self.mode = str(msg.get("mode"))
            if msg.get("task"):
                self.task = str(msg.get("task"))
            self.state_label = str(msg.get("label") or "")
            if self.run_state in ("done", "error"):
                self._hide_cursor()
                self.state_auto_hide_at = now + (2.5 if self.run_state == "done" else 3.5)
                self._feed_shown_at = now
                self._feed_auto_hide_at = now + POPUP_DESPAWN_S
                self._feed_paused_rem = 0.0
                self._feed_last_sec = int(POPUP_DESPAWN_S)
                if self._feed_timer_lbl is not None and not self._feed_hovered:
                    self._feed_timer_lbl.configure(text=f"{int(POPUP_DESPAWN_S)}s")
                if self._feed_win is not None and not self._feed_dismissed:
                    _apply_glass_alpha(self._feed_win, ALPHA_FEED)
                if self.drawings:
                    self._drawings_auto_hide_at = now + POPUP_DESPAWN_S
            else:
                self.state_auto_hide_at = 0.0
                self._feed_auto_hide_at = 0.0
                self._drawings_auto_hide_at = 0.0
            if not self.active:
                self._show_window()
            else:
                self._ensure_topmost()
            if self.run_state in ("thinking", "working", "instant") and not self.cursor_visible:
                gx, gy = self._system_cursor_pos()
                self.pos_x, self.pos_y = gx, gy
                self.cursor_visible = True
            if self.cursor_visible:
                self._draw_cursor(now)
            pill_right = self._draw_pill()
            self._update_chip(pill_right)
            self._update_feed_status()
        elif cmd == "feed":
            self._append_feed(
                str(msg.get("kind") or ""),
                str(msg.get("text") or ""),
                msg.get("t"),
            )
        elif cmd == "hide":
            self._hide_all(keep_feed=False)
        elif cmd == "pointer":
            events = msg.get("events") or []
            if not isinstance(events, list) or not events:
                return
            if not self.active:
                self._show_window()
            else:
                self._ensure_topmost()
            last = None
            for ev in events:
                if isinstance(ev, dict) and isinstance(ev.get("x"), (int, float)):
                    last = ev
            if last is None:
                return
            tx, ty = float(last["x"]), float(last["y"])
            if not self.cursor_visible:
                gx, gy = self._system_cursor_pos()
                self.pos_x, self.pos_y = gx, gy
                self.cursor_visible = True
            self.pending_action = {
                "label": msg.get("label") or "",
                "events": events,
                "fired": False,
            }
            self._animate_to(tx, ty)
        elif cmd == "keystroke":
            txt = str(msg.get("text") or "").strip()
            if txt:
                if not self.active:
                    self._show_window()
                self._show_keystroke(txt, bool(msg.get("simulated")), now)
        elif cmd == "draw":
            self._drawings_auto_hide_at = 0.0
            if not self.active:
                self._show_window()
            else:
                self._ensure_topmost()
            self._render_draw(msg, now)
            self._update_chip()
        elif cmd == "erase_draw":
            if "id" in msg:
                self._erase_draw_by_id(str(msg["id"]))
            else:
                self._clear_drawings()
            self._update_chip()
        elif cmd == "clear_draw":
            self._clear_drawings()
            self._update_chip()
        elif cmd == "answer":
            txt = str(msg.get("text") or "").strip()
            if self.mode == "guide":
                self._hide_cursor()
            if txt:
                self._show_answer(txt)
        elif cmd == "confirm":
            self.run_state = "confirm"
            self._show_confirm(str(msg.get("prompt") or ""), float(msg.get("timeout_s") or 60.0))
            if self.active:
                pill_right = self._draw_pill()
                self._update_chip(pill_right)
        elif cmd == "confirm_clear":
            self._hide_confirm()
        elif cmd == "start_snip":
            self._start_snip()
        elif cmd == "open_quick":
            self._show_quick_bar()
        elif cmd == "ping":
            pass

    def _ensure_win_topmost(self, win: tk.Misc | None) -> None:
        if win is None or os.name != "nt":
            return
        try:
            u32 = ctypes.windll.user32
            hwnd = u32.GetParent(win.winfo_id()) or win.winfo_id()
            # HWND_TOPMOST (-1), SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW (0x0053)
            u32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0053)
        except Exception:
            pass

    def _ensure_topmost(self) -> None:
        self._ensure_win_topmost(self.root)

    def _show_window(self) -> None:
        self.active = True
        try:
            self.root.deiconify()
            self.root.update_idletasks()
            _apply_ex_style(self.root, click_through=True, no_activate=True)
            self._ensure_topmost()
            self.root.lift()
            self.root.attributes("-topmost", True)
        except tk.TclError:
            pass
        _exclude_from_capture(self.root)

    def _hide_cursor(self) -> None:
        self.cursor_visible = False
        self.anim = None
        self.pending_action = None
        self.comet_pts.clear()
        self.label_hide_at = 0.0
        for item in (
            self.ring,
            self.ring2,
            self.arrow,
            self.center_dot,
            self.cursor_badge_rect,
            self.cursor_badge_text,
            self.label_rect,
            self.label_text,
            *self.comet_dots,
        ):
            self.canvas.itemconfigure(item, state="hidden")

    def _hide_all(self, *, keep_feed: bool = False) -> None:
        self.active = False
        self.run_state = "idle"
        self.state_auto_hide_at = 0.0
        self._hide_cursor()
        for item in (
            self.pill_rect,
            self.pill_dot,
            self.pill_text,
            self.key_rect,
            self.key_text,
        ):
            self.canvas.itemconfigure(item, state="hidden")
        for ripple in self.ripples:
            self.canvas.delete(ripple["id"])
        self.ripples.clear()
        for item, _exp in self.trail_items:
            self.canvas.delete(item)
        self.trail_items.clear()
        self._clear_drawings()
        self._hide_confirm()
        if not keep_feed:
            self._hide_feed(dismiss=False)
        self._update_chip()
        try:
            self.root.withdraw()
        except tk.TclError:
            pass

    def _system_cursor_pos(self) -> tuple[float, float]:
        if os.name == "nt":
            try:
                pt = wintypes.POINT()
                if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                    return float(pt.x), float(pt.y)
            except Exception:
                pass
        return self.pos_x, self.pos_y

    # -- Draw-Annotationen -----------------------------------------------------
    def _erase_draw_by_id(self, draw_id: str) -> None:
        kept = []
        for d in self.drawings:
            if d.get("id") == draw_id:
                for cid in d["items"]:
                    self.canvas.delete(cid)
            else:
                kept.append(d)
        self.drawings = kept

    def _clear_drawings(self) -> None:
        for d in self.drawings:
            for cid in d["items"]:
                self.canvas.delete(cid)
        self.drawings.clear()

    def _canvas_pt(self, gx: float, gy: float) -> tuple[float, float]:
        return float(gx) - self.vx, float(gy) - self.vy

    def _render_draw(self, msg: dict, now: float) -> None:
        draw_id = msg.get("id")
        if draw_id:
            self._erase_draw_by_id(str(draw_id))
        shape = str(msg.get("shape") or "box")
        color = resolve_color(msg.get("color"), ACCENT_LIVE if self.mode != "guide" else ACCENT_GUIDE)
        width = max(1, min(20, int(msg.get("width") or 3)))
        label = str(msg.get("label") or msg.get("text") or "").strip()
        keep = bool(msg.get("keep"))
        ttl = 16.0 if self.mode == "guide" else 8.0
        exp = None if keep else (now + ttl)
        items: list[int] = []

        if shape == "point" and "x" in msg and "y" in msg:
            gx, gy = float(msg["x"]), float(msg["y"])
            if not self.cursor_visible:
                self.pos_x, self.pos_y = self._system_cursor_pos()
                self.cursor_visible = True
            self.pending_action = {"label": label or "Punkt", "events": [{"kind": "mouse_move", "x": gx, "y": gy}], "fired": False}
            self._animate_to(gx, gy)
            cx, cy = self._canvas_pt(gx, gy)
            items.append(self.canvas.create_oval(cx - 18, cy - 18, cx + 18, cy + 18, outline=color, width=3))
            if label:
                items.extend(self._draw_tag(cx + 22, cy - 12, label, color))
        elif shape in ("box", "highlight") and all(k in msg for k in ("x", "y", "w", "h")):
            cx, cy = self._canvas_pt(float(msg["x"]), float(msg["y"]))
            bw, bh = float(msg["w"]), float(msg["h"])
            items.append(
                self.canvas.create_rectangle(cx - 2, cy - 2, cx + bw + 2, cy + bh + 2, outline="#020617", width=width + 2)
            )
            items.append(self.canvas.create_rectangle(cx, cy, cx + bw, cy + bh, outline=color, width=width))
            if label:
                items.extend(self._draw_tag(cx, max(8.0, cy - 26), label, color))
        elif shape == "ellipse" and all(k in msg for k in ("x", "y", "w", "h")):
            cx, cy = self._canvas_pt(float(msg["x"]), float(msg["y"]))
            bw, bh = float(msg["w"]), float(msg["h"])
            items.append(self.canvas.create_oval(cx, cy, cx + bw, cy + bh, outline=color, width=width))
            if label:
                items.extend(self._draw_tag(cx, max(8.0, cy - 26), label, color))
        elif shape == "circle" and all(k in msg for k in ("x", "y", "r")):
            cx, cy = self._canvas_pt(float(msg["x"]), float(msg["y"]))
            r = float(msg["r"])
            items.append(self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=color, width=width))
            if label:
                items.extend(self._draw_tag(cx - r, max(8.0, cy - r - 26), label, color))
        elif shape in ("line", "arrow") and all(k in msg for k in ("x1", "y1", "x2", "y2")):
            x1, y1 = self._canvas_pt(float(msg["x1"]), float(msg["y1"]))
            x2, y2 = self._canvas_pt(float(msg["x2"]), float(msg["y2"]))
            kw: dict[str, Any] = {"fill": color, "width": width, "capstyle": "round"}
            if shape == "arrow":
                kw["arrow"] = "last"
                kw["arrowshape"] = (14, 16, 6)
            if shape == "arrow" and not msg.get("straight"):
                mx, my = (x1 + x2) / 2, (y1 + y2) / 2
                dx, dy = x2 - x1, y2 - y1
                ctrl_x = mx - dy * 0.16
                ctrl_y = my + dx * 0.16
                pts: list[float] = []
                for step_i in range(13):
                    t = step_i / 12.0
                    bx = (1 - t) ** 2 * x1 + 2 * (1 - t) * t * ctrl_x + t**2 * x2
                    by = (1 - t) ** 2 * y1 + 2 * (1 - t) * t * ctrl_y + t**2 * y2
                    pts.extend([bx, by])
                items.append(self.canvas.create_line(*pts, smooth=True, **kw))
            else:
                items.append(self.canvas.create_line(x1, y1, x2, y2, **kw))
            if label:
                items.extend(self._draw_tag((x1 + x2) / 2, (y1 + y2) / 2 - 14, label, color))
        elif shape == "step" and all(k in msg for k in ("x", "y")):
            cx, cy = self._canvas_pt(float(msg["x"]), float(msg["y"]))
            n = int(msg.get("n") or 1)
            r = 15.0
            items.append(self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=color, outline="#ffffff", width=2))
            items.append(self.canvas.create_text(cx, cy, text=str(n), fill="#04111f", font=self.font_step))
            if label:
                items.extend(self._draw_tag(cx + r + 8, cy - 12, label, color))
        elif shape in ("label", "card", "text") and all(k in msg for k in ("x", "y")):
            cx, cy = self._canvas_pt(float(msg["x"]), float(msg["y"]))
            if label:
                items.extend(self._draw_tag(cx, cy, label, color))
        elif shape in ("stroke", "pen", "marker") and isinstance(msg.get("pts"), list):
            pts_flat: list[float] = []
            for p in msg["pts"]:
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    px, py = self._canvas_pt(float(p[0]), float(p[1]))
                    pts_flat.extend([px, py])
            if len(pts_flat) >= 4:
                w = max(width, 10) if shape == "marker" else width
                items.append(
                    self.canvas.create_line(*pts_flat, fill=color, width=w, smooth=True, capstyle="round", joinstyle="round")
                )

        if items:
            self.drawings.append({"id": str(draw_id) if draw_id else None, "items": items, "keep": keep, "exp": exp})

    def _draw_tag(self, x: float, y: float, text: str, color: str) -> list[int]:
        lines = text.splitlines()[:4]
        shown = "\n".join(line[:60] for line in lines)
        n_lines = len(shown.splitlines()) or 1
        tw = max(self.font_bold.measure(line) for line in shown.splitlines())
        pad_x = int(round(10 * self.ui_scale))
        lh = self.font_bold.metrics("linespace") * n_lines + int(round(8 * self.ui_scale))
        w = tw + pad_x * 2
        lx = max(8.0, min(x, float(self.vw - w - 8)))
        ly = max(8.0, min(y, float(self.vh - lh - 8)))
        rad = min(14.0 * self.ui_scale, lh / 2.0)
        rect = self.canvas.create_polygon(
            *_rounded_rect_points(lx, ly, lx + w, ly + lh, rad),
            fill=BG_DARK, outline=color, width=1.5, smooth=True, splinesteps=28,
        )
        txt = self.canvas.create_text(
            lx + pad_x, ly + lh / 2, text=shown, fill=TEXT_PRIMARY, font=self.font_bold, anchor="w"
        )
        return [rect, txt]

    # -- Animation -------------------------------------------------------------
    def _animate_to(self, tx: float, ty: float) -> None:
        now = time.monotonic()
        self.anim = {
            "from_x": self.pos_x,
            "from_y": self.pos_y,
            "to_x": tx,
            "to_y": ty,
            "t0": now,
            "dur": 0.22,
        }
        self.target_x, self.target_y = tx, ty

    @staticmethod
    def _ease(t: float) -> float:
        t = max(0.0, min(1.0, t))
        return 1 - (1 - t) ** 3

    def _tick(self) -> None:
        try:
            self._poll_socket()
            while not self._hotkey_queue.empty():
                act = self._hotkey_queue.get_nowait()
                if act == "toggle_quick":
                    self._toggle_quick_bar()
                elif act == "start_snip":
                    self._start_snip()

            now = time.monotonic()
            self.last_tick = now
            if self.parent_handle and now - self._last_parent_check > 1.0 and os.name == "nt":
                self._last_parent_check = now
                if ctypes.windll.kernel32.WaitForSingleObject(self.parent_handle, 0) == 0:
                    self.root.destroy()
                    return

            if self.state_auto_hide_at and now >= self.state_auto_hide_at:
                self.state_auto_hide_at = 0.0
                if self.drawings:
                    self.run_state = "idle"
                    self._hide_cursor()
                    self.canvas.itemconfigure(self.pill_rect, state="hidden")
                    self.canvas.itemconfigure(self.pill_dot, state="hidden")
                    self.canvas.itemconfigure(self.pill_text, state="hidden")
                    self._update_chip()
                else:
                    self._hide_all(keep_feed=True)

            # 20s Auto-Despawn für Antwort-Popup (pausiert beim Hover, fadet sanft aus)
            if self._answer_auto_hide_at and not self._answer_hovered and self._answer_win is not None:
                rem = self._answer_auto_hide_at - now
                if rem <= 0.0:
                    self._hide_answer()
                else:
                    sec = int(math.ceil(rem))
                    if sec != self._answer_last_sec and self._answer_timer_lbl is not None:
                        self._answer_last_sec = sec
                        self._answer_timer_lbl.configure(text=f"{sec}s")
                    if rem < POPUP_FADE_S:
                        _apply_glass_alpha(self._answer_win, _compute_fade_alpha(rem, ALPHA_ANSWER, POPUP_FADE_S))

            # 20s Auto-Despawn für Aktionskette (pausiert beim Hover, fadet sanft aus)
            if self._feed_auto_hide_at and not self._feed_hovered and self._feed_win is not None:
                rem = self._feed_auto_hide_at - now
                if rem <= 0.0:
                    self._hide_feed(dismiss=False)
                else:
                    sec = int(math.ceil(rem))
                    if sec != self._feed_last_sec and self._feed_timer_lbl is not None:
                        self._feed_last_sec = sec
                        self._feed_timer_lbl.configure(text=f"{sec}s")
                    if rem < POPUP_FADE_S:
                        _apply_glass_alpha(self._feed_win, _compute_fade_alpha(rem, ALPHA_FEED, POPUP_FADE_S))

            # 20s Auto-Despawn für Guide-Zeichnungen & Chip
            if self._drawings_auto_hide_at and now >= self._drawings_auto_hide_at:
                self._drawings_auto_hide_at = 0.0
                self._clear_drawings()
                self._update_chip()
                if not self.cursor_visible and self.run_state == "idle":
                    self._hide_all(keep_feed=True)

            if self.anim is not None:
                a = self.anim
                k = self._ease((now - a["t0"]) / a["dur"])
                self.pos_x = a["from_x"] + (a["to_x"] - a["from_x"]) * k
                self.pos_y = a["from_y"] + (a["to_y"] - a["from_y"]) * k
                self.comet_pts.append((self.pos_x, self.pos_y))
                if len(self.comet_pts) > len(self.comet_dots):
                    self.comet_pts = self.comet_pts[-len(self.comet_dots) :]
                if k >= 1.0:
                    self.pos_x, self.pos_y = a["to_x"], a["to_y"]
                    self.anim = None
                    self._fire_pending(now)
            elif self.comet_pts:
                self.comet_pts.pop(0)

            if self.active and self.cursor_visible:
                self._draw_cursor(now)

            # Ripples
            for ripple in list(self.ripples):
                age = now - ripple["t0"]
                p = age / ripple["dur"]
                if p >= 1.0 or p < 0:
                    self.canvas.delete(ripple["id"])
                    self.ripples.remove(ripple)
                    continue
                r = ripple["r0"] + (ripple["r1"] - ripple["r0"]) * self._ease(p)
                cx, cy = self._canvas_pt(ripple["x"], ripple["y"])
                self.canvas.coords(ripple["id"], cx - r, cy - r, cx + r, cy + r)
                self.canvas.itemconfigure(
                    ripple["id"], width=max(2, int(round(5 * self.ui_scale * (1 - p)) + 1))
                )

            # Trail ausblenden
            for item, exp in list(self.trail_items):
                if now >= exp:
                    self.canvas.delete(item)
                    self.trail_items.remove((item, exp))

            # Abgelaufene Zeichnungen entfernen
            expired = [d for d in self.drawings if d.get("exp") and now >= d["exp"]]
            if expired:
                for d in expired:
                    for cid in d["items"]:
                        self.canvas.delete(cid)
                    self.drawings.remove(d)
                self._update_chip()

            if self.label_hide_at and now >= self.label_hide_at:
                self.label_hide_at = 0.0
                self.canvas.itemconfigure(self.label_rect, state="hidden")
                self.canvas.itemconfigure(self.label_text, state="hidden")

            if self.keystroke_hide_at and now >= self.keystroke_hide_at:
                self.keystroke_hide_at = 0.0
                self.canvas.itemconfigure(self.key_rect, state="hidden")
                self.canvas.itemconfigure(self.key_text, state="hidden")

            # Confirm-Countdown aktualisieren
            if self._confirm_deadline and self._confirm_bar_canvas is not None and self._confirm_bar_rect is not None:
                rem = max(0.0, self._confirm_deadline - now)
                frac = max(0.0, min(1.0, rem / self._confirm_total))
                self._confirm_bar_canvas.coords(self._confirm_bar_rect, 0, 0, int(340 * frac), 3)
                if rem <= 0.0:
                    self._hide_confirm()
        except tk.TclError:
            return
        except Exception as exc:
            print(f"[overlay] tick error: {exc}", file=sys.stderr, flush=True)
        self.root.after(16, self._tick)

    def _fire_pending(self, now: float) -> None:
        action = self.pending_action
        if not action or action.get("fired"):
            return
        action["fired"] = True
        events = action["events"]
        label = action["label"] or ""
        x, y = self.pos_x, self.pos_y
        kind = _match_pointer_action(label)
        color = COLOR_CLICK
        if kind == "right":
            color = COLOR_RIGHT
            self._spawn_ripple(x, y, now, color)
        elif kind == "middle":
            color = COLOR_MIDDLE
            self._spawn_ripple(x, y, now, color)
        elif kind == "double":
            color = COLOR_CLICK
            self._spawn_ripple(x, y, now, color)
            self._spawn_ripple(x, y, now + 0.12, color)
        elif kind == "click":
            color = COLOR_CLICK
            self._spawn_ripple(x, y, now, color)
        elif kind == "scroll":
            color = COLOR_SCROLL
            self._spawn_ripple(x, y, now, color, r0=14.0 * self.ui_scale, r1=44.0 * self.ui_scale, dur=0.5)
        elif kind == "drag":
            color = COLOR_DRAG
            self._spawn_drag_trail(events, now, color)
        else:
            color = COLOR_MOVE
            self._spawn_ripple(x, y, now, color, r0=10.0 * self.ui_scale, r1=32.0 * self.ui_scale, dur=0.3)

        if label:
            self._show_label(label, color, now)

    def _spawn_ripple(
        self,
        x: float,
        y: float,
        t0: float,
        color: str,
        r0: float | None = None,
        r1: float | None = None,
        dur: float = 0.6,
    ) -> None:
        r0_val = float(r0) if r0 is not None else 12.0 * self.ui_scale
        r1_val = float(r1) if r1 is not None else 56.0 * self.ui_scale
        cx, cy = self._canvas_pt(x, y)
        item = self.canvas.create_oval(
            cx - r0_val, cy - r0_val, cx + r0_val, cy + r0_val,
            outline=color,
            width=max(2, int(round(4.5 * self.ui_scale))),
        )
        self.ripples.append({"id": item, "x": x, "y": y, "t0": t0, "dur": dur, "r0": r0_val, "r1": r1_val})
        self.canvas.tag_raise(item)
        if self.active and self.cursor_visible:
            for special in (self.ring, self.ring2, self.arrow, self.center_dot):
                self.canvas.tag_raise(special)

    def _spawn_drag_trail(self, events: list, now: float, color: str) -> None:
        pts: list[float] = []
        for ev in events:
            if isinstance(ev, dict) and isinstance(ev.get("x"), (int, float)):
                cx, cy = self._canvas_pt(float(ev["x"]), float(ev["y"]))
                if not pts or abs(cx - pts[-2]) > 1 or abs(cy - pts[-1]) > 1:
                    pts.extend([cx, cy])
        if len(pts) >= 4:
            item = self.canvas.create_line(*pts, fill=color, width=max(3, int(round(3.5 * self.ui_scale))), dash=(6, 4), capstyle="round")
            self.trail_items.append((item, now + 0.7))

    def _draw_cursor(self, now: float) -> None:
        s = self.ui_scale
        x, y = self._canvas_pt(self.pos_x, self.pos_y)
        pulse = math.sin(now * 5.0) * 3.0 * s
        r = 22.0 * s + pulse
        accent = ACCENT_GUIDE if self.mode == "guide" else ACCENT_LIVE if self.mode == "live" else ACCENT_DRY

        # Comet-Trail
        for idx, dot_id in enumerate(self.comet_dots):
            if idx < len(self.comet_pts):
                gx, gy = self.comet_pts[idx]
                cx, cy = self._canvas_pt(gx, gy)
                dr = (2.2 + idx * 0.9) * s
                self.canvas.itemconfigure(dot_id, fill=accent, state="normal")
                self.canvas.coords(dot_id, cx - dr, cy - dr, cx + dr, cy + dr)
            else:
                self.canvas.itemconfigure(dot_id, state="hidden")

        self.canvas.itemconfigure(self.ring, outline=accent, state="normal")
        self.canvas.coords(self.ring, x - r, y - r, x + r, y + r)
        r2 = 6.0 * s
        self.canvas.itemconfigure(self.ring2, state="normal")
        self.canvas.coords(self.ring2, x - r2, y - r2, x + r2, y + r2)
        cd = 3.0 * s
        self.canvas.itemconfigure(self.center_dot, state="normal")
        self.canvas.coords(self.center_dot, x - cd, y - cd, x + cd, y + cd)

        sa = 1.45 * s
        pts = [(0, 0), (0, 20), (5, 15.5), (8.5, 23), (11.5, 21.5), (8, 14), (14, 14)]
        flat: list[float] = []
        for px, py in pts:
            flat.extend([x + px * sa, y + py * sa])
        self.canvas.itemconfigure(self.arrow, fill=accent, state="normal")
        self.canvas.coords(self.arrow, *flat)

        if not self.label_hide_at:
            badge_txt = "FREEFALL"
            if self.state_label:
                short_lbl = self.state_label.strip()
                badge_txt = short_lbl[:22] + ("…" if len(short_lbl) > 22 else "")
            btw = self.font_small.measure(badge_txt)
            bpad = int(round(6 * s))
            bw = btw + bpad * 2
            bh = self.font_small.metrics("linespace") + int(round(7 * s))
            bx = max(8.0, min(x + 24.0 * s, float(self.vw - bw - 8)))
            by = max(8.0, min(y + 20.0 * s, float(self.vh - bh - 8)))
            self.canvas.coords(
                self.cursor_badge_rect,
                *_rounded_rect_points(bx, by, bx + bw, by + bh, bh / 2.0),
            )
            self.canvas.itemconfigure(self.cursor_badge_rect, outline=accent, state="normal")
            self.canvas.coords(self.cursor_badge_text, bx + bpad, by + bh / 2)
            self.canvas.itemconfigure(self.cursor_badge_text, text=badge_txt, state="normal")
        else:
            self.canvas.itemconfigure(self.cursor_badge_rect, state="hidden")
            self.canvas.itemconfigure(self.cursor_badge_text, state="hidden")

        for item in (
            *self.comet_dots,
            self.ring,
            self.ring2,
            self.arrow,
            self.center_dot,
            self.cursor_badge_rect,
            self.cursor_badge_text,
        ):
            self.canvas.tag_raise(item)

        if self.label_hide_at:
            self._place_label(x, y)

    # -- Pill, Keystroke & Label -----------------------------------------------
    def _draw_pill(self) -> float:
        if self.mode == "guide":
            title = "FREEFALL GUIDE"
            accent = ACCENT_GUIDE
        elif self.mode == "dry-run":
            title = "FREEFALL DRY-RUN"
            accent = ACCENT_DRY
        else:
            title = "FREEFALL LIVE"
            accent = ACCENT_LIVE

        if self.run_state == "done":
            accent = ACCENT_DONE
        elif self.run_state == "error":
            accent = ACCENT_ERR
        elif self.run_state == "confirm":
            accent = ACCENT_WARN
        elif self.run_state == "instant":
            accent = ACCENT_DRY

        detail = self.state_label or " ".join(self.task.split())
        if len(detail) > 56:
            detail = detail[:53] + "…"
        text = f"{title} · {detail}" if detail else title
        s = self.ui_scale
        width = self.font_bold.measure(text)
        pad = int(round(12 * s))
        dot_r = int(round(4 * s))
        dot_gap = int(round(16 * s))
        h = self.font_bold.metrics("linespace") + int(round(10 * s))
        box_w = width + pad * 2 + dot_gap
        px, py, pw, _ph = self._primary_work_area()
        cx0 = (px - self.vx) + (pw - box_w) / 2
        cy0 = (py - self.vy) + int(round(18 * s))
        self.canvas.coords(
            self.pill_rect,
            *_rounded_rect_points(cx0, cy0, cx0 + box_w, cy0 + h, h / 2.0),
        )
        self.canvas.itemconfigure(self.pill_rect, fill=BG_DARK, outline=BORDER_SUBTLE, width=max(1, int(round(1.5 * s))), state="normal")
        self.canvas.coords(self.pill_dot, cx0 + pad, cy0 + h / 2 - dot_r, cx0 + pad + dot_r * 2, cy0 + h / 2 + dot_r)
        self.canvas.itemconfigure(self.pill_dot, fill=accent, state="normal")
        self.canvas.coords(self.pill_text, cx0 + pad + dot_gap, cy0 + h / 2)
        self.canvas.itemconfigure(self.pill_text, text=text, state="normal")
        for item in (self.pill_rect, self.pill_dot, self.pill_text):
            self.canvas.tag_raise(item)
        return float(px + (pw - box_w) / 2 + box_w)

    def _show_keystroke(self, text: str, simulated: bool, now: float) -> None:
        prefix = "⌨ Vorschau: " if simulated else "⌨ "
        shown = prefix + text
        s = self.ui_scale
        tw = self.font_key.measure(shown)
        w = tw + int(round(22 * s))
        h = self.font_key.metrics("linespace") + int(round(10 * s))
        px, py, pw, ph = self._primary_work_area()
        cx = (px - self.vx) + pw / 2
        cy = (py - self.vy) + ph - int(round(72 * s))
        self.canvas.coords(
            self.key_rect,
            *_rounded_rect_points(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2, h / 2.0),
        )
        self.canvas.itemconfigure(
            self.key_rect,
            fill=BG_DARK,
            outline=ACCENT_DRY if simulated else ACCENT_LIVE,
            width=max(1, int(round(1.5 * s))),
            state="normal",
        )
        self.canvas.coords(self.key_text, cx, cy)
        self.canvas.itemconfigure(self.key_text, text=shown, state="normal")
        self.canvas.tag_raise(self.key_rect)
        self.canvas.tag_raise(self.key_text)
        self.keystroke_hide_at = now + 1.6

    def _show_label(self, label: str, color: str, now: float) -> None:
        self.canvas.itemconfigure(self.label_text, text=label, state="normal")
        self.canvas.itemconfigure(self.label_rect, outline=color, state="normal")
        cx, cy = self._canvas_pt(self.pos_x, self.pos_y)
        self._place_label(cx, cy)
        self.label_hide_at = now + 1.5
        self.canvas.tag_raise(self.label_rect)
        self.canvas.tag_raise(self.label_text)

    def _place_label(self, x: float, y: float) -> None:
        s = self.ui_scale
        text = self.canvas.itemcget(self.label_text, "text") or ""
        tw = self.font_bold.measure(text)
        pad = int(round(9 * s))
        w = tw + pad * 2
        h = self.font_bold.metrics("linespace") + int(round(9 * s))
        lx = x + 26 * s
        ly = y + 20 * s
        lx = max(8.0, min(lx, float(self.vw - w - 8)))
        ly = max(8.0, min(ly, float(self.vh - h - 8)))
        self.canvas.coords(
            self.label_rect,
            *_rounded_rect_points(lx, ly, lx + w, ly + h, h / 2.0),
        )
        self.canvas.coords(self.label_text, lx + pad, ly + h / 2)

    def run(self) -> None:
        self.root.mainloop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Freefall Desktop Overlay")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--parent-pid", type=int, default=None)
    parser.add_argument("--api-url", default="http://127.0.0.1:8770")
    parser.add_argument("--hotkey", default="ctrl+alt+k")
    parser.add_argument("--snip-hotkey", default="ctrl+alt+s")
    args = parser.parse_args(argv)
    try:
        overlay = Overlay(
            args.port,
            parent_pid=args.parent_pid,
            api_url=args.api_url,
            hotkey=args.hotkey,
            snip_hotkey=args.snip_hotkey,
        )
    except Exception as exc:
        print(f"[overlay] Start fehlgeschlagen: {exc}", file=sys.stderr, flush=True)
        return 2
    try:
        overlay.run()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
