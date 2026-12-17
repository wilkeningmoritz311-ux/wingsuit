# Configuration Reference — Wingsuit (`freefall-desktop`)

Wingsuit reads settings at startup from [`config.toml`](../config.toml) (and updates the file atomically whenever toggles change in the Web UI or tray menu).

## `config.toml` Keys

### `[app]` Section

| Key | Type | Default | Range / Values | Description |
| --- | --- | --- | --- | --- |
| `host` | `str` | `"127.0.0.1"` | Loopback IP/host | HTTP cockpit bind address. Keep on `127.0.0.1`. |
| `port` | `int` | `8770` | `1..65535` | HTTP cockpit & SSE port. |
| `max_turns` | `int` | `30` | `1..60` | Maximum vision-planner turns per task (`max_seconds` scales automatically with `max(cfg.max_seconds, max_turns * 12)`). |
| `auto_open_browser` | `bool` | `true` | `true \| false` | Opens the Web UI automatically on startup. |
| `overlay_enabled` | `bool` | `true` | `true \| false` | Enables the transparent agent cursor, HUD & popups. |
| `provider_override` | `str` | `"openai-compatible:qwen/qwen4-35b-a3b"` | Model spec or `""` | Overrides `~/.config/freefall/config.toml` for this cockpit. Supports any `openai-compatible:<model>`, `ollama:<model>`, or upstream provider spec (`""` inherits upstream default). |
| `fast_decider` | `bool` | `true` | `true \| false` | Uses the `< 1 ms` local safety heuristic instead of calling a remote VLM decider on every step. |
| `disable_thinking` | `bool` | `false` | `true \| false` | `false` (**Thinking ON**) gives highest accuracy (`18/20` strict / `20/20` goal); `true` (**Turbo**) skips reasoning tokens (~`5–6 s` faster median latency). |
| `bypass_permissions` | `bool` | `true` | `true \| false` | `true` = **Fully Auto** (no confirmation popups; `Esc×2` remains active). Set `false` (or enable **Permission-Abfrage (Opt-in)** in Web UI/Tray) to confirm mutating/high-risk actions manually. |
| `language` | `str` | `"en"` | `"en" \| "de" \| ""` | Language hint for planner prompts and Web UI (`""` = auto/English UI). |
| `warm_worker` | `bool` | `true` | `true \| false` | Keeps persistent background worker active for `0 ms` startup (`false` falls back to `freefall_boot.py`). |
| `quick_bar_hotkey` | `str` | `"ctrl+alt+k"` | Hotkey or `""` | Global Windows hotkey to toggle the floating Quick-Bar. |
| `snip_hotkey` | `str` | `"ctrl+alt+s"` | Hotkey or `""` | Global Windows hotkey to trigger Snip & Guide region capture. |
| `uia_enabled` | `bool` | `true` | `true \| false` | Enables `#N` Windows UI Automation tables and focus reporting. |
| `tts_enabled` | `bool` | `false` | `true \| false` | Speaks `say` / `answer` outputs via Windows OneCore TTS (`Microsoft Katja`). |
| `app_window` | `bool` | `true` | `true \| false` | Launches Web UI in a slim Edge/Chrome `--app=` window instead of a full browser tab. |
| `tray_enabled` | `bool` | `true` | `true \| false` | Shows system tray status badge + context menu near the Windows clock. |

### `[freefall]` Section

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `dir` | `str` | `"../freefall"` | Path to upstream `freefall` directory. Relative paths are resolved relative to `config.toml`'s parent directory. |
| `exe` | `str` *(optional)* | *commented* | Custom path to `freefall.exe` (defaults to `<dir>/.venv/Scripts/freefall.exe`). |

---

## Coordinate Space Auto-Selection

`recommended_coordinate_space()` selects grid scaling automatically when switching models in the UI:
- **`norm1000` (0–1000 grid)**: `nemotron`, `qwen3-vl`, `qwen4` / `qwen`, `gemini`, `openai-compatible` defaults
- **`pixels`**: `lfm`, `qwen2.5-vl`, `llava`, `minicpm`, `moondream`, `pixtral`, generic `ollama:*` models

---

## Environment Variables

| Variable | Where Stored | Purpose |
| --- | --- | --- |
| `OPENAI_COMPATIBLE_API_KEY` | Windows User Env (`HKCU\Environment`) | API key for any configured `openai-compatible:` endpoint (loaded for child worker only; never logged or sent to Web UI). |
| `FREEFALL_OPENAI_COMPATIBLE_BASE_URL` | User Env | Base URL for any OpenAI-compatible API endpoint (e.g. OpenRouter, vLLM, LM Studio, self-hosted gateway, or NVIDIA NIM `https://integrate.api.nvidia.com/v1`). |
| `FREEFALL_OLLAMA_BASE_URL` | Optional User Env | Custom Ollama server URL (default: `http://127.0.0.1:11434`). |
| `FREEFALL_OVERLAY_CAPTURE_VISIBLE` | Optional (`"1"`) | Disables `WDA_EXCLUDEFROMCAPTURE` for overlay screenshot testing only. |
