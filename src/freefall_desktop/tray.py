"""Windows System-Tray-Icon (reine Standardbibliothek + ctypes Shell_NotifyIconW).

Bietet Status-Farbanzeige neben der Uhr, Schnellzugriff auf UI/Quick-Bar/Snip,
Stopp, Overlay- & Sprach-Schalter sowie sauberes Beenden (ohne Konsolenfenster).
"""

from __future__ import annotations

import ctypes
import math
import os
import threading
from typing import Callable

TRAY_STATE_COLORS: dict[str, tuple[int, int, int]] = {
    "idle": (56, 189, 248),       # Cyan
    "starting": (56, 189, 248),
    "running": (249, 115, 22),    # Live-Orange
    "live": (249, 115, 22),
    "guide": (167, 139, 250),     # Violett
    "dry-run": (56, 189, 248),    # Cyan
    "stopping": (251, 191, 36),   # Amber
    "confirm": (251, 191, 36),    # Amber
    "error": (251, 113, 133),     # Rose
}


def build_status_icon_bgra(state: str, size: int = 16) -> bytes:
    """Erzeugt ein 32-Bit-BGRA-Pixelarray (bottom-up/symmetrisch) fuer ein rundes Status-Badge."""
    sz = max(8, int(size))
    r_col, g_col, b_col = TRAY_STATE_COLORS.get((state or "idle").lower(), TRAY_STATE_COLORS["idle"])
    bg_r, bg_g, bg_b = (11, 18, 32)  # #0b1220

    buf = bytearray(sz * sz * 4)
    center = (sz - 1) / 2.0
    outer_r = sz * 0.46
    ring_inner = sz * 0.28
    dot_r = sz * 0.16

    for y in range(sz):
        for x in range(sz):
            dist = math.hypot(x - center, y - center)
            idx = (y * sz + x) * 4
            if dist > outer_r + 0.6:
                continue  # transparent (0, 0, 0, 0)
            if dist <= dot_r or (ring_inner <= dist <= outer_r - 0.5):
                alpha = 255
                if dist > outer_r - 0.5:
                    alpha = max(0, min(255, int(255 * (outer_r + 0.6 - dist) / 1.1)))
                buf[idx] = b_col
                buf[idx + 1] = g_col
                buf[idx + 2] = r_col
                buf[idx + 3] = alpha
            else:
                buf[idx] = bg_b
                buf[idx + 1] = bg_g
                buf[idx + 2] = bg_r
                buf[idx + 3] = 255
    return bytes(buf)


if os.name == "nt":
    from ctypes import wintypes

    LRESULT = ctypes.c_ssize_t
    WM_DESTROY = 0x0002
    WM_COMMAND = 0x0111
    WM_APP = 0x8000
    WM_TRAYICON = WM_APP + 1
    WM_TRAY_UPDATE = WM_APP + 2
    WM_TRAY_QUIT = WM_APP + 3
    WM_LBUTTONUP = 0x0202
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205
    WM_CONTEXTMENU = 0x007B

    NIM_ADD = 0x00000000
    NIM_MODIFY = 0x00000001
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004

    MF_STRING = 0x0000
    MF_SEPARATOR = 0x0800
    MF_CHECKED = 0x0008
    MF_GRAYED = 0x0001
    TPM_RIGHTALIGN = 0x0008
    TPM_BOTTOMALIGN = 0x0020
    TPM_RIGHTBUTTON = 0x0002

    _ID_OPEN_UI = 1001
    _ID_OPEN_QUICK = 1002
    _ID_START_SNIP = 1003
    _ID_STOP_TASK = 1004
    _ID_CLEAR_DRAW = 1005
    _ID_TOGGLE_OVERLAY = 1006
    _ID_TOGGLE_TTS = 1007
    _ID_QUIT = 1008
    _ID_TOGGLE_BYPASS = 1009

    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HANDLE),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_ubyte * 16),
            ("hBalloonIcon", wintypes.HICON),
        ]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class _ICONINFO(ctypes.Structure):
        _fields_ = [
            ("fIcon", wintypes.BOOL),
            ("xHotspot", wintypes.DWORD),
            ("yHotspot", wintypes.DWORD),
            ("hbmMask", wintypes.HBITMAP),
            ("hbmColor", wintypes.HBITMAP),
        ]

    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    _k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _k32.GetModuleHandleW.restype = wintypes.HMODULE
    _u32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    _u32.RegisterClassExW.restype = wintypes.ATOM
    _u32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    _u32.UnregisterClassW.restype = wintypes.BOOL
    _u32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    _u32.CreateWindowExW.restype = wintypes.HWND
    _u32.DestroyWindow.argtypes = [wintypes.HWND]
    _u32.DestroyWindow.restype = wintypes.BOOL
    _u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _u32.DefWindowProcW.restype = LRESULT
    _u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _u32.GetMessageW.restype = wintypes.BOOL
    _u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _u32.TranslateMessage.restype = wintypes.BOOL
    _u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _u32.DispatchMessageW.restype = LRESULT
    _u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _u32.PostMessageW.restype = wintypes.BOOL
    _u32.PostQuitMessage.argtypes = [ctypes.c_int]
    _u32.PostQuitMessage.restype = None
    _u32.CreatePopupMenu.argtypes = []
    _u32.CreatePopupMenu.restype = wintypes.HMENU
    _u32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR]
    _u32.AppendMenuW.restype = wintypes.BOOL
    _u32.DestroyMenu.argtypes = [wintypes.HMENU]
    _u32.DestroyMenu.restype = wintypes.BOOL
    _u32.TrackPopupMenu.argtypes = [
        wintypes.HMENU,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        ctypes.c_void_p,
    ]
    _u32.TrackPopupMenu.restype = wintypes.BOOL
    _u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _u32.GetCursorPos.restype = wintypes.BOOL
    _u32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _u32.SetForegroundWindow.restype = wintypes.BOOL
    _u32.CreateIconIndirect.argtypes = [ctypes.POINTER(_ICONINFO)]
    _u32.CreateIconIndirect.restype = wintypes.HICON
    _u32.DestroyIcon.argtypes = [wintypes.HICON]
    _u32.DestroyIcon.restype = wintypes.BOOL
    _gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.POINTER(_BITMAPINFOHEADER),
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    _gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    _gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
    _gdi32.CreateBitmap.restype = wintypes.HBITMAP
    _gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    _gdi32.DeleteObject.restype = wintypes.BOOL
    _shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL


def _create_hicon_for_state(state: str, size: int = 16) -> int:
    pixels = build_status_icon_bgra(state, size=size)
    bmi = _BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    bmi.biWidth = size
    bmi.biHeight = size
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = 0  # BI_RGB
    bits = ctypes.c_void_p()
    hbm_color = _gdi32.CreateDIBSection(None, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    hbm_mask = _gdi32.CreateBitmap(size, size, 1, 1, None)
    if not hbm_color or not bits.value or not hbm_mask:
        if hbm_color:
            _gdi32.DeleteObject(hbm_color)
        if hbm_mask:
            _gdi32.DeleteObject(hbm_mask)
        return 0
    ctypes.memmove(bits.value, pixels, len(pixels))
    ii = _ICONINFO(fIcon=True, xHotspot=0, yHotspot=0, hbmMask=hbm_mask, hbmColor=hbm_color)
    hicon = _u32.CreateIconIndirect(ctypes.byref(ii))
    _gdi32.DeleteObject(hbm_color)
    _gdi32.DeleteObject(hbm_mask)
    return int(hicon or 0)


class SystemTray:
    """Windows System-Tray-Menue auf einem eigenen Win32-Nachrichten-Thread."""

    def __init__(
        self,
        *,
        on_open_ui: Callable[[], None] | None = None,
        on_open_quick: Callable[[], None] | None = None,
        on_snip: Callable[[], None] | None = None,
        on_stop: Callable[[], None] | None = None,
        on_clear_draw: Callable[[], None] | None = None,
        on_toggle_overlay: Callable[[], None] | None = None,
        on_toggle_tts: Callable[[], None] | None = None,
        on_toggle_bypass: Callable[[], None] | None = None,
        on_quit: Callable[[], None] | None = None,
    ) -> None:
        self._callbacks = {
            "open_ui": on_open_ui,
            "open_quick": on_open_quick,
            "snip": on_snip,
            "stop": on_stop,
            "clear_draw": on_clear_draw,
            "toggle_overlay": on_toggle_overlay,
            "toggle_tts": on_toggle_tts,
            "toggle_bypass": on_toggle_bypass,
            "quit": on_quit,
        }
        self._lock = threading.Lock()
        self._state = "idle"
        self._tooltip = "Freefall Desktop · Bereit"
        self._running = False
        self._overlay_enabled = True
        self._tts_enabled = False
        self._bypass_permissions = True
        self._hwnd: int = 0
        self._hicon: int = 0
        self._current_icon_state = ""
        self._stopped = False
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._wndproc_ref = None
        if os.name == "nt":
            self._thread = threading.Thread(target=self._run_loop, daemon=True, name="freefall-tray")
            self._thread.start()
            self._ready.wait(timeout=3.0)

    def _invoke(self, key: str) -> None:
        fn = self._callbacks.get(key)
        if fn is None:
            return
        threading.Thread(target=fn, daemon=True).start()

    def _apply_notify(self, msg_code: int) -> None:
        if not self._hwnd:
            return
        with self._lock:
            state = self._state
            tip = self._tooltip[:127]
        if state != self._current_icon_state or not self._hicon:
            new_icon = _create_hicon_for_state(state)
            if new_icon:
                if self._hicon:
                    _u32.DestroyIcon(self._hicon)
                self._hicon = new_icon
                self._current_icon_state = state
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon
        nid.szTip = tip
        _shell32.Shell_NotifyIconW(msg_code, ctypes.byref(nid))

    def _show_menu(self) -> None:
        with self._lock:
            running = self._running
            ov = self._overlay_enabled
            tts = self._tts_enabled
            bp = self._bypass_permissions
        menu = _u32.CreatePopupMenu()
        if not menu:
            return
        try:
            _u32.AppendMenuW(menu, MF_STRING, _ID_OPEN_UI, "Freefall UI öffnen")
            _u32.AppendMenuW(menu, MF_STRING, _ID_OPEN_QUICK, "Quick-Bar öffnen (Strg+Alt+K)")
            _u32.AppendMenuW(menu, MF_STRING, _ID_START_SNIP, "Bereich markieren (Strg+Alt+S)")
            _u32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            _u32.AppendMenuW(menu, MF_STRING | (0 if running else MF_GRAYED), _ID_STOP_TASK, "Auftrag stoppen")
            _u32.AppendMenuW(menu, MF_STRING, _ID_CLEAR_DRAW, "Zeichnungen löschen")
            _u32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if ov else 0), _ID_TOGGLE_OVERLAY, "Overlay aktiv")
            _u32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if tts else 0), _ID_TOGGLE_TTS, "Sprachausgabe (Katja)")
            _u32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if not bp else 0), _ID_TOGGLE_BYPASS, "Permission-Abfrage (Opt-in)")
            _u32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            _u32.AppendMenuW(menu, MF_STRING, _ID_QUIT, "Beenden")

            pt = wintypes.POINT()
            _u32.GetCursorPos(ctypes.byref(pt))
            _u32.SetForegroundWindow(self._hwnd)
            _u32.TrackPopupMenu(menu, TPM_RIGHTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON, pt.x, pt.y, 0, self._hwnd, None)
            _u32.PostMessageW(self._hwnd, 0, 0, 0)
        finally:
            _u32.DestroyMenu(menu)

    def _run_loop(self) -> None:
        hinst = _k32.GetModuleHandleW(None)
        cls_name = f"FreefallDesktopTray_{id(self)}"

        @WNDPROC
        def _wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                ev = int(lparam) & 0xFFFF
                if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._invoke("open_ui")
                elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_menu()
                return 0
            if msg == WM_COMMAND:
                cmd_id = int(wparam) & 0xFFFF
                mapping = {
                    _ID_OPEN_UI: "open_ui",
                    _ID_OPEN_QUICK: "open_quick",
                    _ID_START_SNIP: "snip",
                    _ID_STOP_TASK: "stop",
                    _ID_CLEAR_DRAW: "clear_draw",
                    _ID_TOGGLE_OVERLAY: "toggle_overlay",
                    _ID_TOGGLE_TTS: "toggle_tts",
                    _ID_TOGGLE_BYPASS: "toggle_bypass",
                    _ID_QUIT: "quit",
                }
                if cmd_id in mapping:
                    self._invoke(mapping[cmd_id])
                return 0
            if msg == WM_TRAY_UPDATE:
                self._apply_notify(NIM_MODIFY)
                return 0
            if msg == WM_TRAY_QUIT:
                _u32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                nid = _NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
                nid.hWnd = hwnd
                nid.uID = 1
                _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                _u32.PostQuitMessage(0)
                return 0
            return _u32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = _wnd_proc
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = _wnd_proc
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        atom = _u32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            self._ready.set()
            return
        hwnd = _u32.CreateWindowExW(0, cls_name, "Freefall Desktop Tray", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            _u32.UnregisterClassW(cls_name, hinst)
            self._ready.set()
            return
        self._hwnd = int(hwnd)
        self._apply_notify(NIM_ADD)
        self._ready.set()

        msg_struct = wintypes.MSG()
        while _u32.GetMessageW(ctypes.byref(msg_struct), None, 0, 0) > 0:
            _u32.TranslateMessage(ctypes.byref(msg_struct))
            _u32.DispatchMessageW(ctypes.byref(msg_struct))

        if self._hicon:
            _u32.DestroyIcon(self._hicon)
            self._hicon = 0
        self._hwnd = 0
        _u32.UnregisterClassW(cls_name, hinst)

    def update_status(
        self,
        state: str,
        tooltip: str,
        *,
        running: bool,
        overlay_enabled: bool,
        tts_enabled: bool,
        bypass_permissions: bool = True,
    ) -> None:
        with self._lock:
            self._state = state or "idle"
            self._tooltip = tooltip or "Freefall Desktop"
            self._running = bool(running)
            self._overlay_enabled = bool(overlay_enabled)
            self._tts_enabled = bool(tts_enabled)
            self._bypass_permissions = bool(bypass_permissions)
            hwnd = self._hwnd
        if os.name == "nt" and hwnd and not self._stopped:
            _u32.PostMessageW(hwnd, WM_TRAY_UPDATE, 0, 0)

    def stop(self) -> None:
        self._stopped = True
        hwnd = self._hwnd
        if os.name == "nt" and hwnd:
            _u32.PostMessageW(hwnd, WM_TRAY_QUIT, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=1.5)
