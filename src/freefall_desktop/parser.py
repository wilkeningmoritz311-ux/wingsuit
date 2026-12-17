"""Parst die CLI-Ausgabe von `freefall run` in UI- und Overlay-Ereignisse.

Reine Funktionen ohne Seiteneffekte, damit sie einzeln testbar sind.
"""

from __future__ import annotations

import json
import re

TIMESTAMP_RE = re.compile(r"^\s*\[\s*([0-9]+(?:\.[0-9]+)?)\]\s?(.*)$")
ANY_EVENT_RE = re.compile(r"([a-z_]+)\(([^)]*)\)")

POINTER_KINDS = {"mouse_move", "mouse_down", "mouse_up", "mouse_drag", "scroll"}
CONFIRM_MARKER = "@@FREEFALL_CONFIRM@@"


def parse_confirm_marker(raw: str) -> str | None:
    """Erkennt die Marker-Zeile des Boot-Proxys fuer eine UI-Bestaetigung.

    freefall_boot.py schreibt `@@FREEFALL_CONFIRM@@ {"prompt": "..."}` auf
    stdout, wenn freefalls Safety-Gate eine Rueckfrage stellt. Rueckgabe:
    Prompt-Text oder None, wenn die Zeile kein Marker ist.
    """
    line = raw.strip()
    if not line.startswith(CONFIRM_MARKER):
        return None
    rest = line[len(CONFIRM_MARKER) :].strip()
    try:
        data = json.loads(rest)
        prompt = str(data.get("prompt") or "") if isinstance(data, dict) else rest
    except Exception:
        prompt = rest
    return prompt.strip() or "Bestätigung angefordert"


def _num(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def parse_pointer_events(text: str) -> list[dict]:
    """Zieht Maus-/Scroll-Ereignisse aus einer `posted:`/`would post:` Zeile.

    freefall druckt z.B.:
      mouse_move(1921.5,1081.5) scroll(1921.5,1081.5 dx=0 dy=-2)
      mouse_move(100.0,200.0) mouse_down(100.0,200.0) left n=2 mouse_up(...)
    """
    matches = list(ANY_EVENT_RE.finditer(text))
    events: list[dict] = []
    for idx, match in enumerate(matches):
        kind = match.group(1)
        if kind not in POINTER_KINDS:
            continue
        body = match.group(2).strip()
        next_start = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        tail = text[match.end() : min(next_start, match.end() + 40)]

        if kind == "scroll":
            sm = re.match(r"\s*([-0-9.]+)\s*,\s*([-0-9.]+)(.*)$", body, re.S)
            if not sm:
                continue
            x, y = _num(sm.group(1)), _num(sm.group(2))
            if x is None or y is None:
                continue
            dx_m = re.search(r"dx=(-?\d+)", sm.group(3))
            dy_m = re.search(r"dy=(-?\d+)", sm.group(3))
            events.append(
                {
                    "kind": "scroll",
                    "x": x,
                    "y": y,
                    "dx": int(dx_m.group(1)) if dx_m else 0,
                    "dy": int(dy_m.group(1)) if dy_m else 0,
                }
            )
            continue

        cm = re.match(r"\s*([-0-9.]+)\s*,\s*([-0-9.]+)", body)
        if not cm:
            continue
        x, y = _num(cm.group(1)), _num(cm.group(2))
        if x is None or y is None:
            continue
        item: dict = {"kind": kind, "x": x, "y": y}
        if kind in {"mouse_down", "mouse_up"}:
            button_m = re.search(r"\b(left|right|middle)\b", tail)
            item["button"] = button_m.group(1) if button_m else "left"
            count_m = re.search(r"\bn=(\d+)", tail)
            item["count"] = int(count_m.group(1)) if count_m else 1
        events.append(item)
    return events


def pointer_label(events: list[dict]) -> str:
    """Kurzes deutsches Label fuer das Overlay (Klick, Scroll, ...)."""
    if not events:
        return ""
    kinds = [e["kind"] for e in events]
    if "scroll" in kinds:
        return "Scroll"
    if "mouse_drag" in kinds:
        return "Drag"
    downs = [e for e in events if e["kind"] == "mouse_down"]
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


def classify_line(raw: str) -> dict | None:
    """Wandelt eine Zeile der freefall-CLI-Ausgabe in ein Event-Dict um.

    Rueckgabe: {t, kind, text, **data} oder None fuer Rauschen (leer, Tabelle).
    """
    line = raw.rstrip("\r\n")
    if not line.strip():
        return None
    match = TIMESTAMP_RE.match(line)
    if not match:
        stripped = line.strip()
        m = re.match(r"^log:\s*(.*)$", stripped)
        if m:
            return {"t": None, "kind": "log", "text": m.group(1), "path": m.group(1)}
        if stripped.startswith(("error:", "refusing", "nothing to do", "aborted", "Traceback")):
            return {"t": None, "kind": "error", "text": stripped}
        if stripped.startswith("stopped (Ctrl+C)"):
            return {"t": None, "kind": "info", "text": stripped}
        return None
    t = float(match.group(1))
    body = match.group(2).strip()

    m = re.match(r"^freefall\s+(\S+)\s+\|\s+mode=([^|]+?)\s+\|\s+session\s+(\S+)", body)
    if m:
        version, mode, session = m.groups()
        return {
            "t": t,
            "kind": "session",
            "text": f"Session {session} · {mode.strip()}",
            "version": version,
            "mode": mode.strip(),
            "session": session,
        }

    m = re.match(r"^provider=(\S+)\s+decider=(\S+)", body)
    if m:
        return {
            "t": t,
            "kind": "config",
            "text": f"Planner: {m.group(1)} · Decider: {m.group(2)}",
            "provider": m.group(1),
            "decider": m.group(2),
        }

    if body.startswith("capture:"):
        return {"t": t, "kind": "info", "text": body}

    m = re.match(r"^input tap on:\s*(.*)", body)
    if m:
        return {"t": t, "kind": "info", "text": f"Input-Tap aktiv: {m.group(1)}"}

    m = re.match(r"^task:\s*(.*)", body)
    if m:
        return {"t": t, "kind": "task", "text": m.group(1)}

    m = re.match(r"^turn\s+(\d+):\s*frame\s+#(\d+)(.*)$", body)
    if m:
        turn, frame = int(m.group(1)), int(m.group(2))
        tail = m.group(3)
        res_m = re.search(r"(\d+x\d+)", tail)
        res = f" · {res_m.group(1)}" if res_m else ""
        return {
            "t": t,
            "kind": "turn",
            "text": f"Turn {turn} · Frame #{frame}{res}",
            "turn": turn,
            "frame": frame,
        }

    m = re.match(r"^cmd\s+(\d+\.\d+)\s+(.*)$", body)
    if m:
        return {
            "t": t,
            "kind": "command",
            "text": m.group(2),
            "cid": m.group(1),
            "command": m.group(2),
        }

    m = re.match(r"^(would post|posted):\s*(.*)$", body)
    if m:
        simulated = m.group(1) == "would post"
        rest = m.group(2)
        events = parse_pointer_events(rest)
        label = pointer_label(events)
        text = f"{label} · {rest}" if label else rest
        return {
            "t": t,
            "kind": "action",
            "text": text,
            "simulated": simulated,
            "events": events,
            "label": label,
            "raw": rest,
        }

    m = re.match(r"^gate:\s*(.*)$", body)
    if m:
        detail = m.group(1)
        decision_m = re.match(r"^(\w+)", detail)
        decision = decision_m.group(1) if decision_m else ""
        return {
            "t": t,
            "kind": "gate",
            "text": detail,
            "decision": decision,
        }

    m = re.match(r"^result:\s*(.*)$", body)
    if m:
        rest = m.group(1)
        status = rest.split(" ", 1)[0] if rest else ""
        return {
            "t": t,
            "kind": "result",
            "text": rest,
            "status": status,
        }

    m = re.match(r"^rejected:\s*(.*)$", body)
    if m:
        return {"t": t, "kind": "warning", "text": f"Abgelehnt: {m.group(1)}"}

    m = re.match(r"^ignored after done:\s*(.*)$", body)
    if m:
        return {"t": t, "kind": "warning", "text": f"Nach done ignoriert: {m.group(1)}"}

    if " failed:" in body or body.startswith("decide ") and "failed" in body:
        return {"t": t, "kind": "warning", "text": body}

    m = re.match(r"^log:\s*(.*)$", body)
    if m:
        return {"t": t, "kind": "log", "text": m.group(1), "path": m.group(1)}

    if body.startswith("released held input") or body.startswith("interrupted:") or body.startswith("early "):
        return {"t": t, "kind": "info", "text": body}

    m = re.match(r"^say:\s*(.*)$", body)
    if m:
        return {"t": t, "kind": "say", "text": m.group(1)}

    m = re.match(r"^answer:\s*(.*)$", body)
    if m:
        return {"t": t, "kind": "answer", "text": m.group(1)}

    return {"t": t, "kind": "info", "text": body}
