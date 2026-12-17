"""Konfiguration, Modell-Erkennung und Umgebungs-Helfer fuer Freefall Desktop."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import tomllib
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "config.toml"
USER_FREEFALL_CONFIG = Path.home() / ".config" / "freefall" / "config.toml"

# Env-Variablen, die freefall fuer den NIM-Provider braucht. Werte werden
# niemals geloggt oder an die UI ausgeliefert.
FREEFALL_ENV_NAMES = (
    "OPENAI_COMPATIBLE_API_KEY",
    "FREEFALL_OPENAI_COMPATIBLE_BASE_URL",
)

OLLAMA_DEFAULT_URL = "http://127.0.0.1:11434"
_OLLAMA_CACHE_TTL_S = 15.0
_ollama_cache_lock = threading.Lock()
_ollama_cache: dict[str, Any] = {"ts": 0.0, "models": []}

_VISION_NAME_RE = re.compile(
    r"(?:omni|vision|-vl\b|_vl\b|vl:|llava|minicpm-v|moondream|bakllava|granite-vision|pixtral|internvl|qwen[0-9.]*-vl|nemotron.*vl)",
    re.I,
)


@dataclass
class Settings:
    freefall_dir: Path = PROJECT_ROOT.parent / "freefall"
    freefall_exe: Path | None = None
    host: str = "127.0.0.1"
    port: int = 8770
    max_turns: int = 30
    auto_open_browser: bool = True
    overlay_enabled: bool = True
    provider_override: str = ""
    fast_decider: bool = True
    disable_thinking: bool = False
    bypass_permissions: bool = True
    language: str = "de"
    warm_worker: bool = True
    quick_bar_hotkey: str = "ctrl+alt+k"
    snip_hotkey: str = "ctrl+alt+s"
    uia_enabled: bool = True
    tts_enabled: bool = False
    app_window: bool = True
    tray_enabled: bool = True
    data_dir: Path = PROJECT_ROOT / "data"
    config_path: Path = CONFIG_PATH

    def resolve_freefall_exe(self) -> Path:
        if self.freefall_exe is not None:
            return self.freefall_exe
        return self.freefall_dir / ".venv" / "Scripts" / "freefall.exe"


def _expand(path: str | Path, base_dir: Path | None = None) -> Path:
    expanded = Path(os.path.expandvars(os.path.expanduser(str(path))))
    if not expanded.is_absolute() and base_dir is not None:
        return (base_dir / expanded).resolve()
    return expanded


def load_settings(path: Path | None = None) -> Settings:
    """Laedt config.toml (falls vorhanden) ueber die Defaults."""
    config_path = path or CONFIG_PATH
    settings = Settings(config_path=config_path)
    if not config_path.exists():
        return settings
    try:
        with open(config_path, "rb") as fh:
            raw = tomllib.load(fh)
    except Exception as exc:  # kaputte Config soll den Start nicht verhindern
        print(f"[config] Warnung: {config_path} nicht lesbar: {exc}")
        return settings

    app = raw.get("app", {}) if isinstance(raw.get("app"), dict) else {}
    ff = raw.get("freefall", {}) if isinstance(raw.get("freefall"), dict) else {}
    if "host" in app:
        settings.host = str(app["host"])
    if "port" in app:
        settings.port = int(app["port"])
    if "max_turns" in app:
        settings.max_turns = max(1, min(60, int(app["max_turns"])))
    if "auto_open_browser" in app:
        settings.auto_open_browser = bool(app["auto_open_browser"])
    if "overlay_enabled" in app:
        settings.overlay_enabled = bool(app["overlay_enabled"])
    if "provider_override" in app:
        settings.provider_override = str(app["provider_override"] or "").strip()
    if "fast_decider" in app:
        settings.fast_decider = bool(app["fast_decider"])
    if "disable_thinking" in app:
        settings.disable_thinking = bool(app["disable_thinking"])
    if "bypass_permissions" in app:
        settings.bypass_permissions = bool(app["bypass_permissions"])
    if "language" in app:
        lang = str(app["language"] or "").strip().lower()
        settings.language = lang if lang in {"de", "en", ""} else "de"
    if "warm_worker" in app:
        settings.warm_worker = bool(app["warm_worker"])
    if "quick_bar_hotkey" in app:
        settings.quick_bar_hotkey = str(app["quick_bar_hotkey"] or "").strip().lower()
    if "snip_hotkey" in app:
        settings.snip_hotkey = str(app["snip_hotkey"] or "").strip().lower()
    if "uia_enabled" in app:
        settings.uia_enabled = bool(app["uia_enabled"])
    if "tts_enabled" in app:
        settings.tts_enabled = bool(app["tts_enabled"])
    if "app_window" in app:
        settings.app_window = bool(app["app_window"])
    if "tray_enabled" in app:
        settings.tray_enabled = bool(app["tray_enabled"])
    if "dir" in ff:
        settings.freefall_dir = _expand(ff["dir"], base_dir=config_path.parent)
    if ff.get("exe"):
        settings.freefall_exe = _expand(ff["exe"], base_dir=config_path.parent)
    return settings


def _toml_str(value: str) -> str:
    escaped = str(value).replace("\\", "/").replace('"', '\\"')
    return f'"{escaped}"'


def save_settings(settings: Settings, path: Path | None = None) -> None:
    """Speichert Einstellungen atomar in config.toml (ohne Secrets)."""
    target = path or settings.config_path or CONFIG_PATH
    try:
        rel_default = (target.parent.parent / "freefall").resolve()
        dir_out = "../freefall" if settings.freefall_dir.resolve() == rel_default else str(settings.freefall_dir)
    except Exception:
        dir_out = str(settings.freefall_dir)
    lines = [
        "# Freefall Desktop – lokale Konfiguration",
        "#",
        "# Pfade mit / oder \\\\ schreiben. Wird von UI-Einstellungen aktualisiert.",
        "",
        "[app]",
        f"host = {_toml_str(settings.host)}",
        f"port = {int(settings.port)}",
        f"max_turns = {max(1, min(60, int(settings.max_turns)))}",
        f"auto_open_browser = {'true' if settings.auto_open_browser else 'false'}",
        f"overlay_enabled = {'true' if settings.overlay_enabled else 'false'}",
        f"provider_override = {_toml_str(settings.provider_override)}",
        f"fast_decider = {'true' if settings.fast_decider else 'false'}",
        f"disable_thinking = {'true' if settings.disable_thinking else 'false'}",
        f"bypass_permissions = {'true' if settings.bypass_permissions else 'false'}",
        f"language = {_toml_str(settings.language)}",
        f"warm_worker = {'true' if settings.warm_worker else 'false'}",
        f"quick_bar_hotkey = {_toml_str(settings.quick_bar_hotkey)}",
        f"snip_hotkey = {_toml_str(settings.snip_hotkey)}",
        f"uia_enabled = {'true' if settings.uia_enabled else 'false'}",
        f"tts_enabled = {'true' if settings.tts_enabled else 'false'}",
        f"app_window = {'true' if settings.app_window else 'false'}",
        f"tray_enabled = {'true' if settings.tray_enabled else 'false'}",
        "",
        "[freefall]",
        f"dir = {_toml_str(dir_out)}",
    ]
    if settings.freefall_exe is not None:
        lines.append(f"exe = {_toml_str(str(settings.freefall_exe))}")
    else:
        lines.append('# exe = "../freefall/.venv/Scripts/freefall.exe"')
    content = "\n".join(lines) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".toml.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp, target)


def read_freefall_config() -> dict:
    """Liest ~/.config/freefall/config.toml nur zur Anzeige in der UI."""
    try:
        with open(USER_FREEFALL_CONFIG, "rb") as fh:
            data = tomllib.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def winreg_get_user_env(name: str) -> str | None:
    """Liest eine persistente User-Env-Variable aus der Registry (Windows)."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _kind = winreg.QueryValueEx(key, name)
        if isinstance(value, str) and value:
            return value
    except Exception:
        pass
    return None


def env_value(name: str) -> str | None:
    """Prozess-Env mit Fallback auf die persistente User-Env."""
    value = os.environ.get(name)
    if value:
        return value
    return winreg_get_user_env(name)


def child_env() -> dict[str, str]:
    """Umgebung fuer den freefall-Subprozess (UTF-8 + NIM-Variablen)."""
    env = dict(os.environ)
    for name in FREEFALL_ENV_NAMES:
        if not env.get(name):
            value = winreg_get_user_env(name)
            if value:
                env[name] = value
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def recommended_coordinate_space(provider_spec: str, fallback: str = "auto") -> str:
    """Waehlt norm1000 vs pixels passend zum aktiven Modell."""
    spec = (provider_spec or "").strip().lower()
    if not spec:
        return fallback
    if any(tok in spec for tok in ("nemotron", "qwen3-vl", "qwen3_vl", "qwen4", "gemini")):
        return "norm1000"
    if any(
        tok in spec
        for tok in ("lfm", "qwen2.5-vl", "qwen2.5vl", "llava", "minicpm", "moondream", "pixtral")
    ):
        return "pixels"
    if spec.startswith("ollama:"):
        return "pixels"
    return fallback


def _resolve_ollama_base_url(base_url: str | None = None) -> str:
    if base_url:
        return base_url.rstrip("/")
    env_url = os.environ.get("FREEFALL_OLLAMA_BASE_URL", "").strip()
    if env_url:
        u = env_url.rstrip("/")
        return u[:-3] if u.endswith("/v1") else u
    return OLLAMA_DEFAULT_URL


def discover_ollama_models(
    base_url: str | None = None,
    timeout: float = 0.4,
    *,
    force: bool = False,
) -> list[dict]:
    """Erkennt lokale Ollama-Modelle ueber Loopback (Proxy umgangen, gecacht)."""
    resolved_url = _resolve_ollama_base_url(base_url)
    now = time.monotonic()
    with _ollama_cache_lock:
        if not force and _ollama_cache.get("url") == resolved_url and (now - float(_ollama_cache["ts"])) < _OLLAMA_CACHE_TTL_S:
            return [dict(m) for m in _ollama_cache["models"]]

    models: list[dict] = []
    url = resolved_url + "/api/tags"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, method="GET")
        with opener.open(req, timeout=timeout) as resp:
            if resp.status == 200:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                raw_models = payload.get("models") if isinstance(payload, dict) else []
                if isinstance(raw_models, list):
                    for item in raw_models:
                        if not isinstance(item, dict):
                            continue
                        name = str(item.get("name") or item.get("model") or "").strip()
                        if not name:
                            continue
                        caps = item.get("capabilities")
                        cap_list = [str(c).lower() for c in caps] if isinstance(caps, list) else []
                        details = item.get("details") if isinstance(item.get("details"), dict) else {}
                        params = str(details.get("parameter_size") or "").strip()
                        quant = str(details.get("quantization_level") or "").strip()
                        size_bytes = item.get("size")
                        size_gb = round(float(size_bytes) / (1024**3), 2) if isinstance(size_bytes, (int, float)) else None
                        vision = ("vision" in cap_list) or bool(_VISION_NAME_RE.search(name))
                        models.append(
                            {
                                "spec": f"ollama:{name}",
                                "name": name,
                                "vision": vision,
                                "capabilities": cap_list,
                                "params": params,
                                "quant": quant,
                                "size_gb": size_gb,
                                "coordinate_space": recommended_coordinate_space(f"ollama:{name}", "pixels"),
                            }
                        )
    except Exception:
        models = []

    with _ollama_cache_lock:
        _ollama_cache["ts"] = now
        _ollama_cache["url"] = resolved_url
        _ollama_cache["models"] = [dict(m) for m in models]
    return models


def prewarm_ollama_model(provider_spec: str, timeout: float = 90.0) -> bool:
    """Laedt ein lokales Ollama-Modell vorab in den Speicher (verhindert 60s Cold-Start-Timeout)."""
    spec = (provider_spec or "").strip()
    if not spec.lower().startswith("ollama:"):
        return False
    model = spec.split(":", 1)[1].strip()
    if not model:
        return False
    url = _resolve_ollama_base_url() + "/api/generate"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(
            url,
            data=json.dumps({"model": model, "prompt": "", "keep_alive": "10m"}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with opener.open(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


NIM_VISION_PRESETS: tuple[tuple[str, str, str], ...] = (
    (
        "openai-compatible:qwen/qwen4-35b-a3b",
        "OpenAI-Compat · Qwen4 35B VL (Empfohlen)",
        "Standard mit Thinking an: 90 % strict / 100 % Zielzustand im Benchmark (Endpoint frei über Base-URL wählbar)",
    ),
    (
        "openai-compatible:nvidia/nemotron-3.5-super-vl-120b-a12b",
        "OpenAI-Compat · Nemotron 3.5 Super VL 120B",
        "Starkes 120B-Vision-Modell (z. B. via NIM oder anderen OpenAI-kompatiblen Endpoint)",
    ),
)


def available_provider_presets(settings: Settings, *, refresh_ollama: bool = False) -> list[dict]:
    """Liefert Vision-Modell-Presets fuer die UI-Auswahl (OpenAI-kompatibler Endpoint + lokales Ollama)."""
    user_cfg = read_freefall_config()
    base_provider = str(user_cfg.get("provider") or NIM_VISION_PRESETS[0][0])
    nim_ready = bool(env_value("OPENAI_COMPATIBLE_API_KEY"))

    presets: list[dict] = []
    for spec, label, note in NIM_VISION_PRESETS:
        presets.append(
            {
                "spec": spec,
                "effective_spec": spec,
                "label": label,
                "kind": "nim",
                "vision": True,
                "local": False,
                "ready": nim_ready,
                "coordinate_space": recommended_coordinate_space(spec, "norm1000"),
                "note": note,
            }
        )

    presets.append(
        {
            "spec": "",
            "effective_spec": base_provider,
            "label": f"Config-Standard · {base_provider.split(':', 1)[-1]}",
            "kind": "default",
            "vision": True,
            "local": False,
            "ready": nim_ready or not base_provider.startswith("openai-compatible:"),
            "coordinate_space": recommended_coordinate_space(
                base_provider, str(user_cfg.get("coordinate_space") or "norm1000")
            ),
            "note": "Wert aus ~/.config/freefall/config.toml verwenden",
        }
    )
    ollama_models = discover_ollama_models(force=refresh_ollama)
    for m in ollama_models:
        if m["spec"] == base_provider:
            continue
        size_txt = f" · {m['size_gb']} GB" if m.get("size_gb") is not None else ""
        param_txt = f" ({m['params']})" if m.get("params") else ""
        vision_txt = "Vision" if m["vision"] else "nur Text"
        presets.append(
            {
                "spec": m["spec"],
                "effective_spec": m["spec"],
                "label": f"Lokal · {m['name']}{param_txt} · {vision_txt}{size_txt}",
                "kind": "ollama",
                "vision": bool(m["vision"]),
                "local": True,
                "ready": True,
                "coordinate_space": m["coordinate_space"],
                "note": "100 % offline auf diesem PC (Ollama)"
                if m["vision"]
                else "Warnung: Modell meldet keine Vision-Fähigkeit",
            }
        )
    return presets


def public_config(settings: Settings, *, refresh_ollama: bool = False) -> dict:
    """Konfigurationsuebersicht fuer die UI – ohne Secrets."""
    user_cfg = read_freefall_config()
    exe = settings.resolve_freefall_exe()
    base_provider = str(user_cfg.get("provider") or "(freefall default)")
    effective_provider = settings.provider_override or base_provider
    base_space = str(user_cfg.get("coordinate_space") or "pixels")
    effective_space = recommended_coordinate_space(effective_provider, base_space)
    base_decider = str(user_cfg.get("decider") or "local")
    effective_decider = "local" if settings.fast_decider else base_decider
    ollama_models = discover_ollama_models(force=refresh_ollama)
    return {
        "provider": base_provider,
        "provider_override": settings.provider_override,
        "effective_provider": effective_provider,
        "decider": effective_decider,
        "base_decider": base_decider,
        "coordinate_space": effective_space,
        "risk_timeout_s": user_cfg.get("risk_timeout_s"),
        "reasoning_effort": user_cfg.get("reasoning_effort") or "",
        "stt_language": user_cfg.get("stt_language") or "",
        "max_turns": settings.max_turns,
        "fast_decider": settings.fast_decider,
        "disable_thinking": settings.disable_thinking,
        "bypass_permissions": settings.bypass_permissions,
        "language": settings.language,
        "warm_worker": settings.warm_worker,
        "quick_bar_hotkey": settings.quick_bar_hotkey,
        "snip_hotkey": settings.snip_hotkey,
        "uia_enabled": settings.uia_enabled,
        "tts_enabled": settings.tts_enabled,
        "app_window": settings.app_window,
        "tray_enabled": settings.tray_enabled,
        "freefall_dir": str(settings.freefall_dir),
        "freefall_exe": str(exe),
        "freefall_exe_ok": exe.exists(),
        "user_config_path": str(USER_FREEFALL_CONFIG),
        "user_config_ok": USER_FREEFALL_CONFIG.exists(),
        "nim_key_ready": bool(env_value("OPENAI_COMPATIBLE_API_KEY")),
        "nim_base_url": env_value("FREEFALL_OPENAI_COMPATIBLE_BASE_URL") or "",
        "ollama_models": ollama_models,
        "provider_presets": available_provider_presets(settings, refresh_ollama=False),
    }
