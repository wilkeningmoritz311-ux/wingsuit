"""Windows UI Automation (UIA) Scanner via reinem ctypes-COM (keine externen Pakete).

Liest Vordergrund-Elemente (Buttons, Felder, Links, Menues, Tabs) sowie das
aktuell fokussierte Element fuer Freefalls `#N`-Element-Tabellen und SafetyGate.
Alle Passwort-Felder (`is_password=True`) werden aus Sicherheitsgruenden
niemals in Element-Tabellen aufgenommen.
"""

from __future__ import annotations

import ctypes
import os
import queue
import threading
import time
from typing import Any

# UIA ControlType IDs -> Freefall-Rollen (konform zu freefall/clients/windows/src/uia.rs & TEXT_ROLES)
_CONTROL_TYPE_ROLES: dict[int, str] = {
    50000: "button",
    50002: "checkbox",
    50003: "combobox",
    50004: "field",
    50005: "link",
    50006: "image",
    50007: "row",
    50011: "menuitem",
    50013: "radio",
    50015: "slider",
    50016: "slider",
    50019: "tab",
    50020: "text",
    50024: "row",
    50029: "cell",
    50030: "document",
    50031: "button",
    50032: "window",
}

ACTIONABLE_ROLES = frozenset(
    {
        "button",
        "field",
        "combobox",
        "link",
        "menuitem",
        "tab",
        "checkbox",
        "radio",
        "slider",
        "row",
        "cell",
    }
)

_SKIP_UNNAMED_ROLES = frozenset({"group", "window", "document", "text", "image"})

CLSID_CUIAUTOMATION = "{FF48DBA4-60EF-4201-AA87-54103EEF594E}"
IID_IUIAUTOMATION = "{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}"
IID_IUIAUTOMATION_VALUE_PATTERN = "{A94CD8B1-0844-4CD6-9D2D-640537AB39E9}"
UIA_VALUE_PATTERN_ID = 10002
_VALUE_CONTROL_TYPES = frozenset({50003, 50004})  # ComboBox, Edit

# Cache-Property-IDs (FindAllBuildCache)
_CACHE_PROPS = (
    30001,  # BoundingRectangle
    30002,  # ProcessId
    30003,  # ControlType
    30005,  # Name
    30010,  # IsEnabled
    30011,  # AutomationId
    30013,  # HelpText
    30019,  # IsPassword
    30022,  # IsOffscreen
)


def map_control_type(control_type: int) -> str:
    """Ordnet eine UIA ControlTypeId der normierten Freefall-Rolle zu."""
    return _CONTROL_TYPE_ROLES.get(int(control_type), "group")


def _clean_text(value: Any, limit: int = 120) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = "".join(ch if ch.isprintable() else " " for ch in value).strip()
    cleaned = " ".join(cleaned.split())
    return cleaned[:limit]


def map_screen_rect_to_frame(
    rect: tuple[int, int, int, int],
    display_rect: tuple[float, float, float, float],
    frame_size: tuple[int, int],
) -> tuple[int, int, int, int] | None:
    """Bildet einen Bildschirm-Rect (left, top, right, bottom) auf Frame-Pixel (x, y, w, h) ab."""
    left, top, right, bottom = (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
    if right <= left or bottom <= top:
        return None
    dx, dy, dw, dh = (float(display_rect[0]), float(display_rect[1]), float(display_rect[2]), float(display_rect[3]))
    fw, fh = int(frame_size[0]), int(frame_size[1])
    if dw <= 0 or dh <= 0 or fw <= 0 or fh <= 0:
        return None

    sx = fw / dw
    sy = fh / dh
    x = int(round((left - dx) * sx))
    y = int(round((top - dy) * sy))
    w = max(1, int(round((right - left) * sx)))
    h = max(1, int(round((bottom - top) * sy)))

    cx = x + w // 2
    cy = y + h // 2
    if not (0 <= cx < fw and 0 <= cy < fh):
        return None

    # Auf Frame clampen, sofern Zentrum sichtbar bleibt
    x_clamped = max(0, min(fw - 1, x))
    y_clamped = max(0, min(fh - 1, y))
    w_clamped = max(1, min(fw - x_clamped, w - max(0, -x)))
    h_clamped = max(1, min(fh - y_clamped, h - max(0, -y)))
    return x_clamped, y_clamped, w_clamped, h_clamped


def build_focused_element_dict(
    raw_node: dict[str, Any] | None,
    *,
    display_rect: tuple[float, float, float, float],
    frame_size: tuple[int, int],
) -> dict[str, Any] | None:
    """Konvertiert das fokussierte UIA-Element fuer Brain.client_focus() / SafetyGate."""
    if not isinstance(raw_node, dict):
        return None
    rect = raw_node.get("rect")
    mapped = (
        map_screen_rect_to_frame(rect, display_rect, frame_size)
        if isinstance(rect, (tuple, list)) and len(rect) == 4
        else None
    )
    if raw_node.get("is_password"):
        el: dict[str, Any] = {
            "role": "field",
            "title": "password",
            "enabled": bool(raw_node.get("enabled", True)),
        }
        if mapped:
            el["x"], el["y"], el["w"], el["h"] = mapped
        else:
            el["x"], el["y"], el["w"], el["h"] = 0, 0, 1, 1
        return el

    role = map_control_type(int(raw_node.get("control_type") or 0))
    title = _clean_text(raw_node.get("name"))
    aid = _clean_text(raw_node.get("automation_id"), 80)
    help_txt = _clean_text(raw_node.get("help_text"), 100)
    val_txt = _clean_text(raw_node.get("value"), 80)
    if not (title or aid or help_txt) and role in {"group", "window", "document"}:
        return None
    out: dict[str, Any] = {"role": role}
    if title:
        out["title"] = title
    if aid:
        out["id"] = aid
    if help_txt:
        out["help"] = help_txt
    if val_txt and val_txt != title:
        out["value"] = val_txt
    if raw_node.get("enabled") is False:
        out["enabled"] = False
    if mapped:
        out["x"], out["y"], out["w"], out["h"] = mapped
    else:
        out["x"], out["y"], out["w"], out["h"] = 0, 0, 1, 1
    return out


def build_element_table_payload(
    raw_nodes: list[dict[str, Any]],
    *,
    table_id: str,
    frame_seq: int,
    display_rect: tuple[float, float, float, float],
    frame_size: tuple[int, int],
    max_elements: int = 120,
) -> dict[str, Any]:
    """Erstellt ein valides `ax.elements`-Payload (konform zu freefall.elements.parse_table)."""
    fw, fh = max(1, int(frame_size[0])), max(1, int(frame_size[1]))
    cap = max(1, min(150, int(max_elements)))

    actionable_enabled: list[dict[str, Any]] = []
    other_named: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int, int, int, int]] = set()

    for node in raw_nodes:
        if not isinstance(node, dict):
            continue
        # Passwortfelder strikt herausfiltern
        if node.get("is_password") or node.get("is_offscreen"):
            continue
        rect = node.get("rect")
        if not isinstance(rect, (tuple, list)) or len(rect) != 4:
            continue
        mapped = map_screen_rect_to_frame((rect[0], rect[1], rect[2], rect[3]), display_rect, (fw, fh))
        if mapped is None:
            continue
        x, y, w, h = mapped
        # Riesen-Container wie ganze Fensterflaechen ausfiltern
        if w >= int(fw * 0.96) and h >= int(fh * 0.96):
            continue

        role = map_control_type(int(node.get("control_type") or 0))
        title = _clean_text(node.get("name"))
        aid = _clean_text(node.get("automation_id"), 80)
        help_txt = _clean_text(node.get("help_text"), 100)
        val_txt = _clean_text(node.get("value"), 80)
        enabled = node.get("enabled") is not False

        if not (title or aid or help_txt) and role in _SKIP_UNNAMED_ROLES:
            continue
        if not (title or aid) and role not in {"field", "combobox", "slider", "checkbox", "radio"}:
            continue

        sig = (role, title or aid, x, y, w, h)
        if sig in seen:
            continue
        seen.add(sig)

        el: dict[str, Any] = {"role": role, "x": x, "y": y, "w": w, "h": h}
        if title:
            el["title"] = title
        if aid:
            el["id"] = aid
        if help_txt and help_txt != title:
            el["help"] = help_txt
        if val_txt and val_txt != title:
            el["value"] = val_txt
        if not enabled:
            el["enabled"] = False

        if role in ACTIONABLE_ROLES and enabled:
            actionable_enabled.append(el)
        else:
            other_named.append(el)

    ordered = actionable_enabled + other_named
    truncated = len(ordered) > cap
    chosen = ordered[:cap]
    numbered = [{"n": idx, **el} for idx, el in enumerate(chosen, 1)]
    return {
        "table": table_id[:64] or "win-uia",
        "frame_seq": max(0, int(frame_seq)),
        "frame": [fw, fh],
        "elements": numbered,
        "truncated": truncated,
    }


if os.name == "nt":
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    _ole32 = ctypes.OleDLL("ole32")
    _oleaut32 = ctypes.OleDLL("oleaut32")
    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    _ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _ole32.CoInitializeEx.restype = ctypes.c_long
    _ole32.CoUninitialize.argtypes = []
    _ole32.CoUninitialize.restype = None
    _ole32.CLSIDFromString.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_GUID)]
    _ole32.CLSIDFromString.restype = ctypes.c_long
    _ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _ole32.CoCreateInstance.restype = ctypes.c_long
    _oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
    _oleaut32.SysFreeString.restype = None
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND


def _vcall(ptr: Any, idx: int, restype: Any, *args: tuple[Any, Any]) -> Any:
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *[t for t, _ in args])
    fn = fn_type(vtbl[idx])
    return fn(ptr, *[v for _, v in args])


def _com_release(ptr: Any) -> None:
    if ptr and getattr(ptr, "value", None):
        try:
            _vcall(ptr, 2, ctypes.c_ulong)
        except Exception:
            pass
        ptr.value = None


def _read_bstr(ptr: Any, idx: int) -> str:
    b = ctypes.c_void_p()
    try:
        hr = _vcall(ptr, idx, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(b)))
        if hr == 0 and b.value:
            return str(ctypes.wstring_at(b.value))
    except Exception:
        pass
    finally:
        if b.value:
            try:
                _oleaut32.SysFreeString(b)
            except Exception:
                pass
    return ""


def _read_int(ptr: Any, idx: int, default: int = 0) -> int:
    v = ctypes.c_int(default)
    try:
        hr = _vcall(ptr, idx, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(v)))
        return int(v.value) if hr == 0 else default
    except Exception:
        return default


def _read_rect(ptr: Any, idx: int) -> tuple[int, int, int, int] | None:
    rc = wintypes.RECT()
    try:
        hr = _vcall(ptr, idx, ctypes.c_long, (ctypes.POINTER(wintypes.RECT), ctypes.byref(rc)))
        if hr == 0:
            return int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)
    except Exception:
        pass
    return None


def _read_value_pattern(ptr: Any, iid_val: Any) -> str:
    """Liest ValuePattern.CurrentValue (niemals fuer Passwort-Felder aufrufen)."""
    pat = ctypes.c_void_p()
    try:
        hr = _vcall(
            ptr,
            14,  # IUIAutomationElement::GetCurrentPatternAs
            ctypes.c_long,
            (ctypes.c_int, UIA_VALUE_PATTERN_ID),
            (ctypes.POINTER(_GUID), ctypes.byref(iid_val)),
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(pat)),
        )
        if hr == 0 and pat.value:
            return _clean_text(_read_bstr(pat, 4), 80)  # IUIAutomationValuePattern::get_CurrentValue
    except Exception:
        pass
    finally:
        _com_release(pat)
    return ""


class WinUIAScanner:
    """Thread-sicherer Windows UIA-Scanner auf einem eigenen STA-COM-Worker-Thread."""

    def __init__(self, *, max_raw_nodes: int = 400, max_elements: int = 120) -> None:
        self._available = os.name == "nt"
        self._max_raw_nodes = int(max_raw_nodes)
        self._max_elements = int(max_elements)
        self._table_seq = 0
        self._queue: queue.Queue = queue.Queue(maxsize=4)
        self._ready = threading.Event()
        self._init_ok = False
        self._closed = False
        self._thread: threading.Thread | None = None
        if self._available:
            self._thread = threading.Thread(target=self._com_loop, daemon=True, name="win-uia-scanner")
            self._thread.start()
            self._ready.wait(timeout=3.0)

    @property
    def available(self) -> bool:
        return bool(self._available and self._init_ok and not self._closed)

    def _com_loop(self) -> None:
        uia = ctypes.c_void_p()
        cond = ctypes.c_void_p()
        cache_req = ctypes.c_void_p()
        iid_val = _GUID()
        com_inited = False
        try:
            hr = _ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
            if hr in (0, 1):  # S_OK or S_FALSE
                com_inited = True
            clsid = _GUID()
            iid = _GUID()
            _ole32.CLSIDFromString(CLSID_CUIAUTOMATION, ctypes.byref(clsid))
            _ole32.CLSIDFromString(IID_IUIAUTOMATION, ctypes.byref(iid))
            _ole32.CLSIDFromString(IID_IUIAUTOMATION_VALUE_PATTERN, ctypes.byref(iid_val))
            hr_inst = _ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(uia))
            if hr_inst == 0 and uia.value:
                _vcall(uia, 21, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(cond)))
                _vcall(uia, 20, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(cache_req)))
                if cache_req.value:
                    for pid in _CACHE_PROPS:
                        _vcall(cache_req, 3, ctypes.c_long, (ctypes.c_int, pid))
                self._init_ok = bool(uia.value and cond.value and cache_req.value)
        except Exception:
            self._init_ok = False
        finally:
            self._ready.set()

        while not self._closed:
            try:
                job = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if job is None:
                break
            display_rect, frame_size, frame_seq, reply_q = job
            res = (None, None)
            if self._init_ok:
                try:
                    res = self._scan_com(uia, cond, cache_req, iid_val, display_rect, frame_size, frame_seq)
                except Exception:
                    res = (None, None)
            try:
                reply_q.put_nowait(res)
            except Exception:
                pass

        _com_release(cache_req)
        _com_release(cond)
        _com_release(uia)
        if com_inited:
            try:
                _ole32.CoUninitialize()
            except Exception:
                pass

    def _scan_com(
        self,
        uia: Any,
        cond: Any,
        cache_req: Any,
        iid_val: Any,
        display_rect: tuple[float, float, float, float],
        frame_size: tuple[int, int],
        frame_seq: int,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        focused_dict = None
        # 1. Fokussiertes Element lesen (Current-Properties: 21, 23, 28, 29, 31, 35, 43)
        focused = ctypes.c_void_p()
        try:
            hr_f = _vcall(uia, 8, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(focused)))
            if hr_f == 0 and focused.value:
                f_ct = _read_int(focused, 21)
                f_pw = bool(_read_int(focused, 35, 0))
                f_val = _read_value_pattern(focused, iid_val) if (not f_pw and f_ct in _VALUE_CONTROL_TYPES) else ""
                f_node = {
                    "control_type": f_ct,
                    "name": _read_bstr(focused, 23),
                    "enabled": bool(_read_int(focused, 28, 1)),
                    "automation_id": _read_bstr(focused, 29),
                    "help_text": _read_bstr(focused, 31),
                    "is_password": f_pw,
                    "value": f_val,
                    "rect": _read_rect(focused, 43),
                }
                focused_dict = build_focused_element_dict(
                    f_node, display_rect=display_rect, frame_size=frame_size
                )
        except Exception:
            focused_dict = None
        finally:
            _com_release(focused)

        # 2. Vordergrundfenster gecacht traversieren (FindAllBuildCache = Index 8)
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return None, focused_dict

        root = ctypes.c_void_p()
        arr = ctypes.c_void_p()
        raw_nodes: list[dict[str, Any]] = []
        val_reads = 0
        try:
            hr_r = _vcall(
                uia,
                6,
                ctypes.c_long,
                (wintypes.HWND, hwnd),
                (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(root)),
            )
            if hr_r != 0 or not root.value:
                return None, focused_dict
            hr_fa = _vcall(
                root,
                8,
                ctypes.c_long,
                (ctypes.c_int, 4),  # TreeScope_Subtree
                (ctypes.c_void_p, cond),
                (ctypes.c_void_p, cache_req),
                (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(arr)),
            )
            if hr_fa != 0 or not arr.value:
                return None, focused_dict
            total = _read_int(arr, 3, 0)
            limit = min(total, self._max_raw_nodes)
            for idx in range(limit):
                el = ctypes.c_void_p()
                try:
                    hr_g = _vcall(
                        arr,
                        4,
                        ctypes.c_long,
                        (ctypes.c_int, idx),
                        (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(el)),
                    )
                    if hr_g != 0 or not el.value:
                        continue
                    # Cached-Indices (+32): 53=ControlType, 55=Name, 60=IsEnabled,
                    # 61=AutomationId, 63=HelpText, 67=IsPassword, 70=IsOffscreen, 75=BoundingRectangle
                    is_pw = bool(_read_int(el, 67, 0))
                    is_off = bool(_read_int(el, 70, 0))
                    if is_pw or is_off:
                        continue
                    rect = _read_rect(el, 75)
                    if rect is None:
                        continue
                    ct = _read_int(el, 53, 0)
                    val_txt = ""
                    if ct in _VALUE_CONTROL_TYPES and val_reads < 25:
                        val_txt = _read_value_pattern(el, iid_val)
                        val_reads += 1
                    raw_nodes.append(
                        {
                            "control_type": ct,
                            "name": _read_bstr(el, 55),
                            "enabled": bool(_read_int(el, 60, 1)),
                            "automation_id": _read_bstr(el, 61),
                            "help_text": _read_bstr(el, 63),
                            "value": val_txt,
                            "is_password": False,
                            "is_offscreen": False,
                            "rect": rect,
                        }
                    )
                finally:
                    _com_release(el)
        except Exception:
            return None, focused_dict
        finally:
            _com_release(arr)
            _com_release(root)

        self._table_seq += 1
        table = build_element_table_payload(
            raw_nodes,
            table_id=f"win-uia-{self._table_seq}",
            frame_seq=frame_seq,
            display_rect=display_rect,
            frame_size=frame_size,
            max_elements=self._max_elements,
        )
        return table, focused_dict

    def scan_foreground(
        self,
        display_rect: tuple[float, float, float, float],
        frame_size: tuple[int, int],
        frame_seq: int,
        timeout_s: float = 0.45,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Scannt Vordergrund-Elemente + Fokus (fail-soft)."""
        if not self.available:
            return None, None
        reply_q: queue.Queue = queue.Queue(maxsize=1)
        try:
            self._queue.put_nowait((display_rect, frame_size, frame_seq, reply_q))
        except queue.Full:
            return None, None
        try:
            return reply_q.get(timeout=max(0.1, float(timeout_s)))
        except queue.Empty:
            return None, None

    def close(self) -> None:
        self._closed = True
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)
