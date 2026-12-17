"""Natuerliche Windows-OneCore-Sprachausgabe (z. B. Microsoft Katja) ueber SAPI COM.

Reine Hilfsfunktionen (`clean_speech_text`, `pick_voice_token`) laufen unter jedem OS.
Die COM-Wiedergabe nutzt `win32com.client` (in freefalls `.venv` via pywin32 vorhanden)
auf einem eigenen STA-Worker-Thread und blockiert niemals den Agenten.
"""

from __future__ import annotations

import os
import queue
import re
import threading
from typing import Any

ONECORE_TOKENS_KEY = r"SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens"
SAPI_TOKENS_KEY = r"SOFTWARE\Microsoft\Speech\Voices\Tokens"

_URL_RE = re.compile(r"https?://\S+", re.I)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_WHITESPACE_RE = re.compile(r"\s+")

_PREFERRED_DE = ("katja", "stefan", "hedda", "vicki")
_PREFERRED_EN = ("zira", "aria", "jenny", "guy", "mark", "david")


def clean_speech_text(text: str, max_chars: int = 500) -> str:
    """Bereitet Antworttext fuer angenehme Sprachausgabe vor (ohne Markdown/URLs)."""
    if not isinstance(text, str):
        return ""
    s = text.strip()
    if not s:
        return ""
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _URL_RE.sub("Link", s)
    s = s.replace("`", "").replace("**", "").replace("__", "")
    s = re.sub(r"[#*•→]+", " ", s)
    s = _WHITESPACE_RE.sub(" ", s).strip()
    if len(s) > max_chars:
        cut = s[: max_chars - 1].rsplit(" ", 1)[0].strip()
        s = (cut or s[: max_chars - 1]) + "…"
    return s


def pick_voice_token(available_tokens: list[tuple[str, str]], language: str = "de") -> str | None:
    """Waehlt das beste (token_id, description)-Paar passend zur Sprache.

    Bevorzugt natuerlichere OneCore-Stimmen (Katja > Stefan > Hedda fuer `de`).
    """
    if not available_tokens:
        return None
    lang = (language or "de").strip().lower()
    prefs = _PREFERRED_EN if lang.startswith("en") else _PREFERRED_DE
    lang_markers = ("en-", "enus", "engb", "english") if lang.startswith("en") else ("de-", "dede", "german", "deutsch")

    def score(item: tuple[str, str]) -> tuple[int, int, str]:
        tid, desc = item
        low_tid = tid.lower()
        low_desc = desc.lower()
        combined = f"{low_tid} {low_desc}"
        is_onecore = 1 if "speech_onecore" in low_tid else 0
        lang_match = 1 if any(m in combined for m in lang_markers) else 0
        pref_rank = len(prefs) + 1
        for idx, name in enumerate(prefs):
            if name in combined:
                pref_rank = idx
                break
        # Negativer Rang damit min/max sauber sortiert (kleinerer rank = besser -> hoeher)
        return (lang_match, is_onecore, f"{99 - pref_rank:02d}")

    best = max(available_tokens, key=score)
    return best[0]


def enumerate_windows_voice_tokens() -> list[tuple[str, str]]:
    """Liest OneCore- und SAPI-Stimmen-Tokens aus der Windows-Registry."""
    if os.name != "nt":
        return []
    import winreg

    tokens: list[tuple[str, str]] = []
    for root_key in (ONECORE_TOKENS_KEY, SAPI_TOKENS_KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root_key) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    sub_name = winreg.EnumKey(key, i)
                    full_id = f"HKEY_LOCAL_MACHINE\\{root_key}\\{sub_name}"
                    desc = sub_name
                    try:
                        with winreg.OpenKey(key, sub_name) as sub:
                            val, _ = winreg.QueryValueEx(sub, None)
                            if isinstance(val, str) and val.strip():
                                desc = val.strip()
                    except OSError:
                        pass
                    tokens.append((full_id, desc))
        except OSError:
            continue
    return tokens


class WinTTS:
    """Nicht-blockierende Windows OneCore/SAPI-Sprachausgabe auf eigenem STA-Thread."""

    _SVS_FLAGS_ASYNC = 1
    _SVS_FLAGS_PURGE_BEFORE_SPEAK = 2

    def __init__(self, language: str = "de") -> None:
        self._language = language or "de"
        self._queue: queue.Queue = queue.Queue(maxsize=16)
        self._ready = threading.Event()
        self._closed = False
        self._available = False
        self._voice_name = ""
        self._tokens: list[tuple[str, str]] = []
        self._current_token_id = ""
        self._thread: threading.Thread | None = None
        if os.name == "nt":
            self._thread = threading.Thread(target=self._loop, daemon=True, name="win-tts")
            self._thread.start()
            self._ready.wait(timeout=3.0)

    @property
    def available(self) -> bool:
        return bool(self._available and not self._closed)

    @property
    def voice_name(self) -> str:
        return self._voice_name

    def _apply_voice(self, sp: Any, win32_mod: Any, language: str) -> None:
        tid = pick_voice_token(self._tokens, language=language)
        if not tid or tid == self._current_token_id:
            return
        try:
            tok = win32_mod.Dispatch("SAPI.SpObjectToken")
            tok.SetId(tid)
            sp.Voice = tok
            self._current_token_id = tid
            self._voice_name = str(tok.GetDescription() or tid.rsplit("\\", 1)[-1])
        except Exception:
            pass

    def _loop(self) -> None:
        pythoncom = None
        sp = None
        try:
            import pythoncom as _pc
            import win32com.client as _w32

            pythoncom = _pc
            pythoncom.CoInitialize()
            self._tokens = enumerate_windows_voice_tokens()
            sp = _w32.Dispatch("SAPI.SpVoice")
            self._apply_voice(sp, _w32, self._language)
            if not self._voice_name:
                try:
                    self._voice_name = str(sp.Voice.GetDescription() or "Windows SAPI")
                except Exception:
                    self._voice_name = "Windows SAPI"
            self._available = True
        except Exception:
            self._available = False
            _w32 = None  # type: ignore[assignment]
        finally:
            self._ready.set()

        flags = self._SVS_FLAGS_ASYNC | self._SVS_FLAGS_PURGE_BEFORE_SPEAK
        while not self._closed:
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                break
            cmd, text, lang = item
            if not self._available or sp is None:
                continue
            try:
                if cmd == "stop":
                    sp.Speak("", flags)
                elif cmd == "speak":
                    if lang and _w32 is not None:
                        self._apply_voice(sp, _w32, lang)
                    sp.Speak(text, flags)
            except Exception:
                pass

        if sp is not None:
            try:
                sp.Speak("", flags)
            except Exception:
                pass
        if pythoncom is not None:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass

    def speak(self, text: str, language: str = "de") -> bool:
        """Spricht `text` asynchron vor und bricht laufende Ausgabe vorher ab."""
        if not self.available:
            return False
        cleaned = clean_speech_text(text)
        if not cleaned:
            return False
        try:
            self._queue.put_nowait(("speak", cleaned, language))
            return True
        except queue.Full:
            return False

    def stop(self) -> None:
        if not self.available:
            return
        # Alte Warteschlange verwerfen und sofort stummschalten
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        try:
            self._queue.put_nowait(("stop", "", ""))
        except queue.Full:
            pass

    def close(self) -> None:
        self._closed = True
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)
