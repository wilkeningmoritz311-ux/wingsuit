# Wingsuit (`freefall-desktop`)

[![Windows 11](https://img.shields.io/badge/Windows-11-0078D4?logo=windows11&logoColor=white)](https://www.microsoft.com/windows)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![OpenAI-Compatible & Ollama](https://img.shields.io/badge/Providers-OpenAI--Compatible%20%7C%20Ollama-00B4AB)](#model--endpoint-setup)
[![Zero Extra Pip Deps](https://img.shields.io/badge/Dependencies-Python%20Stdlib%20Only-16a34a)](#requirements--installation)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**A fast Windows GUI agent runtime, transparent Aero-Glass HUD, and web cockpit built on top of [`walidboulanouar/freefall`](https://github.com/walidboulanouar/freefall) (Skydive-style desktop automation) — featuring a 0 ms warm worker, native Windows UI Automation (`#N` controls), reliable QWERTZ/AltGr VK typing, Snip & Guide (`Ctrl+Alt+S`), and `< 5 ms` local instant commands.**

> Standalone companion runtime built cleanly around upstream [`walidboulanouar/freefall`](https://github.com/walidboulanouar/freefall) (MIT) — **zero modifications to upstream Freefall required**.

<p align="center">
  <img src="docs/assets/wingsuit-cockpit.png" alt="Wingsuit Web Cockpit" width="960" />
</p>

---

## Documentation Index

| Document | Contents |
| --- | --- |
| [**docs/ARCHITECTURE.md**](docs/ARCHITECTURE.md) | System diagram, module breakdown, HTTP/SSE API, Worker NDJSON & Overlay UDP protocols |
| [**docs/CONFIGURATION.md**](docs/CONFIGURATION.md) | Full `config.toml` reference, OpenAI-compatible endpoints & Ollama switching, hotkeys & env vars |
| [**docs/BENCHMARKS.md**](docs/BENCHMARKS.md) | 20-case Windows E2E & Guide benchmark methodology, scores (`18/20` strict / `20/20` goal), latencies |
| [**docs/VOICE_INTEGRATION.md**](docs/VOICE_INTEGRATION.md) | Optional hands-free voice control via local Whisper / external STT (`POST /api/dictate`) |
| [**SECURITY.md**](SECURITY.md) | Localhost hardening (DNS-rebinding & CSRF guards), secret handling, permissions & kill-switch |
| [**CONTRIBUTING.md**](CONTRIBUTING.md) | Development workflow, design rules, unit tests, static checks & E2E verification |

---

## Why Wingsuit?

Upstream [`freefall`](https://github.com/walidboulanouar/freefall) is optimized for macOS (Quartz + macOS Accessibility). Running it stock on Windows introduces multi-second cold starts per task, missing `#N` Accessibility element tables, terminal confirmation deadlocks in headless launchers, UWP focus misses (Calculator / Notepad / Settings), and virtual-key / Save-As dialog quirks.

**Wingsuit** resolves every one of those bottlenecks using **only Python's standard library + `ctypes` Win32/COM**, while leaving the upstream `freefall` repository 100 % untouched:

- **Warm Persistent Worker (`freefall_worker.py`)** — Keeps the screen-capture ring (`FastMSSBackend` @ 1 fps idle / 6 fps active), pooled HTTP/TLS connections, and UI Automation scanner loaded in memory for **0 ms task startup**.
- **Windows UI Automation (`win_uia.py`)** — Builds live foreground `#N` element tables (`press #N`, `type #N "..."`) and reports focused control metadata via `ctypes` COM (`UIAutomationCore`), plus UWP `ApplicationFrameWindow` focus fallback.
- **Native Windows Keyboard & Clipboard Pipeline** — Virtual-key typing (`MapVirtualKeyW` / `VkKeyScanExW`) for AltGr, dead keys, and math symbols, automatic clipboard paste (`Ctrl+V`) for Unicode/multiline text, Windows path escaping, and `Ctrl+A` pre-selection in Save-As `Dateiname:` / `File name:` fields.
- **Hard Turn Barriers & Stream Sanitization** — Forces fresh frames and UIA snapshots right after `open "..."` or dialog shortcuts (`Ctrl+S`, `Ctrl+H`, `Ctrl+O`), fixes `norm1000` box bounds and unescaped quotes, and rewrites Start-Menu searches into direct `open "..."`.
- **Smoked Aero-Glass Overlay (`overlay.py`)** — Transparent, DPI-scaled (1080p–4K) animated agent cursor, compact bottom-right action-chain HUD, 20 s auto-despawning answer popups above the taskbar, and `WDA_EXCLUDEFROMCAPTURE` screenshot isolation.
- **Snip & Guide (`Ctrl+Alt+S`) & Quick-Bar (`Ctrl+Alt+K`)** — Drag any region on screen for a crisp 1:1 cropped Guide explanation with arrows/boxes drawn back onto screen coordinates — without sending any clicks.
- **`< 5 ms` Local Instant Commands (`instant_de.py`)** — Scroll, window snap (`Win+Left/Right/Up`), media controls, safe app/URL launch, quick web search, and 2-step `Open Notepad and type ...` bypass the VLM completely.
- **Fully Auto Mode + Opt-in Permissions & Kill-Switch** — Defaults to uninterrupted execution (`bypass_permissions = true`) with an instant **Opt-in Permission Prompt** toggle in the Web UI & System Tray, plus hardware **`Esc × 2`** (`KillSwitch`) aborting live tasks and releasing held modifiers immediately.
- **Pluggable Model & Endpoint Switcher** — Works with **any OpenAI-compatible vision API endpoint** (`FREEFALL_OPENAI_COMPATIBLE_BASE_URL` + `OPENAI_COMPATIBLE_API_KEY`, e.g. OpenRouter, vLLM, LM Studio, self-hosted gateways, or NVIDIA NIM), **local Ollama** models, or any provider configured in upstream `freefall` (OpenAI, Anthropic, Gemini, etc.) — paired with the `< 1 ms` local safety decider (`fast_decider = true`).
- **System Tray & OneCore TTS (`tray.py`, `win_tts.py`)** — Frameless Edge/Chrome `--app=` cockpit, tray status badge (`start_tray.vbs` without console window), and native **Microsoft Katja** speech output.

---

## Architecture Overview

```mermaid
flowchart LR
    UI["Web UI / --app Cockpit<br/>(HTML/CSS/JS + SSE)"] -->|HTTP + SSE 127.0.0.1:8770| SRV["AppServer<br/>Host & Origin Guard"]
    TRAY["Windows System Tray<br/>(Shell_NotifyIconW)"] --> RUN["FreefallRunner<br/>State & History"]
    VOICE["Local Whisper / STT (optional)<br/>Push-to-Talk"] -->|POST /api/dictate| SRV
    SRV --> RUN
    RUN -->|NDJSON stdin/stdout| WORK["WarmWorker<br/>(in freefall .venv)"]
    RUN -->|UDP localhost| OV["Aero-Glass Overlay<br/>Cursor, HUD, Snip, Quick-Bar"]
    WORK -->|Capture + Win32| MSS["FastMSS + UIA COM + VK Input"]
    WORK -->|Freefall Brain| UP["Upstream freefall (untouched)"]
    UP -->|Vision API / Local| LLM["Any OpenAI-Compatible API / Ollama"]
```

For API schemas, worker/overlay message formats, and fallback behavior, see [**docs/ARCHITECTURE.md**](docs/ARCHITECTURE.md).

---

## Benchmark Results (`scripts/e2e_20_benchmark.py`)

Tested against 20 deterministic multi-step Windows live & guide tasks (using `qwen/qwen4-35b-a3b` via an optional NVIDIA NIM OpenAI-compatible endpoint as the reference benchmark; any vision-capable endpoint or model can be used):

| Mode | Reference Model / Endpoint | Strict PASS | Target State Achieved | Median Latency | Trade-off |
| --- | --- | --- | --- | --- | --- |
| **Thinking ON (Default)** | `qwen/qwen4-35b-a3b` (`openai-compatible`) | **18 / 20 (90%)** | **20 / 20 (100%)** | **20.7 s** | Higher reasoning accuracy on nested Windows dialogs |
| **Thinking OFF (Turbo)** | `qwen/qwen4-35b-a3b` (`openai-compatible`) | **15 / 20 (75%)** | — | **14.6 s** | ~5–6 s faster median; toggleable live in Web UI |

Representative 4-category smoke check verified across Calculator (`11.6 s`, 3 turns), Notepad Save-As (`87.7 s`, 24 turns), HTML Web Form (`33.3 s`, 8 turns), and Guide Overlay (`3.0 s`, 1 turn): **4 / 4 PASS (100 %)**.

Full per-case table and reproduction instructions: [**docs/BENCHMARKS.md**](docs/BENCHMARKS.md).

---

## Requirements & Installation

- **OS:** Windows 10 / 11 (x64)
- **Python:** 3.11+ (with standard-library `tkinter`, `ctypes`, `tomllib`)
- **Upstream Engine:** [`walidboulanouar/freefall`](https://github.com/walidboulanouar/freefall) cloned next to `wingsuit`

### Step 1: Install Upstream `freefall`

```powershell
# Choose any parent workspace folder (example: C:\dev)
git clone https://github.com/walidboulanouar/freefall.git
cd freefall
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
cd ..
```

### Step 2: Clone & Set Up Wingsuit

```powershell
git clone https://github.com/wilkeningmoritz311-ux/wingsuit.git
cd wingsuit
python -m venv .venv
```

> Wingsuit requires **no extra `pip install`** inside its own `.venv` — it runs purely on the Python standard library and talks to `freefall`'s `.venv` automatically via `config.toml` (`dir = "../freefall"`).

---

## Model & Endpoint Setup

Wingsuit is backend-agnostic: plug in **any OpenAI-compatible vision API endpoint**, run models locally via **Ollama**, or inherit any native provider configured in upstream `freefall`.

### Option A: Any OpenAI-Compatible Endpoint (Default Example: NVIDIA NIM)

1. Point `freefall` to any OpenAI-compatible endpoint and key in your Windows User Environment (optional — our reference benchmarks used NVIDIA NIM as one example; OpenRouter, vLLM, LM Studio, or any custom proxy work identically):
   ```powershell
   [Environment]::SetEnvironmentVariable("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", "https://integrate.api.nvidia.com/v1", "User")
   [Environment]::SetEnvironmentVariable("OPENAI_COMPATIBLE_API_KEY", "<your-api-key>", "User")
   ```
2. Restart your terminal/app. Select or override the model string in `config.toml` or the Web UI dropdown (e.g. `openai-compatible:qwen/qwen4-35b-a3b` or any vision model ID supported by your endpoint).

### Option B: Local Models via Ollama

1. Install [Ollama](https://ollama.com/) and pull a vision-capable model, e.g.:
   ```powershell
   ollama pull qwen3-vl:8b
   ```
2. Open Wingsuit's Web UI and click **↻** next to **Modell-Auswahl** — local Ollama models are auto-discovered over loopback with matching coordinate-space selection (`norm1000` vs. `pixels`) and VRAM pre-warming.

### Option C: Any Upstream `freefall` Provider

Leave `provider_override = ""` (or pick **Config-Standard** in the Web UI) to use whatever provider (`openai:`, `anthropic:`, `gemini:`, etc.) is configured in `~/.config/freefall/config.toml`.

---

## Quick Start & Key Configuration

| Action | How |
| --- | --- |
| **Start cleanly in System Tray** *(recommended)* | Double-click **`start_tray.vbs`** |
| **Start with console logs** | Run **`start.bat`** or **`.\start.ps1`** |
| **Open Web Cockpit** | Automatic (`http://127.0.0.1:8770`, Edge/Chrome `--app=` window) |
| **Stop cleanly** | Right-click Tray icon → **Beenden**, run **`stop.bat`**, or **`Ctrl+C`** |

Key defaults in [`config.toml`](config.toml) (see [**docs/CONFIGURATION.md**](docs/CONFIGURATION.md) for all keys):

```toml
[app]
host = "127.0.0.1"
port = 8770
max_turns = 30                      # Range 1..60
provider_override = "openai-compatible:qwen/qwen4-35b-a3b"
fast_decider = true                 # <1 ms local safety heuristic
disable_thinking = false            # Thinking ON (best E2E accuracy); toggleable in UI
bypass_permissions = true           # Fully Auto by default; Opt-in Prompt toggle in UI/Tray

[freefall]
dir = "../freefall"                 # Resolved relative to config.toml
```

---

## Global Hotkeys

| Shortcut | Behavior |
| --- | --- |
| `Ctrl + Alt + K` | Toggle floating **Quick-Bar** anywhere (Live / Guide / Dry-Run) |
| `Ctrl + Alt + S` | **Snip & Guide** — draw a rectangle over any screen region for 1:1 visual answers & screen annotations |
| `Esc × 2` *(within 1 s)* | **Hardware Kill-Switch** — aborts active runs immediately and releases held keys |
| `Enter` / `Ctrl + Enter` *(in Web UI)* | Submit **Live** task / submit read-only **Guide** task |
| `Push-to-Talk` *(e.g. `Ctrl + Alt + Space`)* | Optional hands-free voice command via any local Whisper / STT client ([docs/VOICE_INTEGRATION.md](docs/VOICE_INTEGRATION.md); `"Stop"` / `"Stopp"` halts live runs) |

---

## Running Tests & Benchmarks

```powershell
# Unit & HTTP/SSE integration test suite (59 tests)
.\.venv\Scripts\python.exe -W default -m unittest discover -s tests -v

# Syntax & frontend checks
.\.venv\Scripts\python.exe -m compileall -q src app.py tests scripts
node --check src\freefall_desktop\static\app.js

# Deterministic Windows E2E benchmark suite (do not move mouse/keyboard while running)
.\.venv\Scripts\python.exe scripts\e2e_20_benchmark.py --list
.\.venv\Scripts\python.exe scripts\e2e_20_benchmark.py --ids 1,4,10,19 --cooldown 5
```

---

## Troubleshooting

- **`Worker startet …` stays yellow / `freefall.exe nicht gefunden`**: Verify `../freefall/.venv/Scripts/python.exe` exists or set `dir` / `exe` explicitly in `config.toml`.
- **`API-Key: fehlt` in Web UI**: Restart the app (`stop.bat` then `start_tray.vbs`) after setting `OPENAI_COMPATIBLE_API_KEY` (and optional `FREEFALL_OPENAI_COMPATIBLE_BASE_URL`) in `HKCU\Environment`, or switch to a local Ollama model in the dropdown.
- **Wrong keyboard symbols or dropped digits (`+`, `=`, `@`)**: Keep `uia_enabled = true`; verify Windows input language layout is loaded (Wingsuit handles German QWERTZ, AltGr, and dead keys automatically via `VkKeyScanExW`).
- **Stuck background worker or lingering overlay**: Run `stop.bat` (or `stop.ps1`), which cleanly stops the controller, releases child processes, and waits for overlay parent-PID exit.

---

## Build Notes & Models Used

In the spirit of transparency, Wingsuit was built with AI-assisted development and benchmarked across multiple vision models:

- **Development / Coding:** Initial baseline laid with **DeepSeek 4.1**; full Windows runtime build, warm worker, Win32 UIA & VK typing, Aero-Glass HUD, security hardening, and 20-case E2E benchmarking built with **Gemini 4 Neon**.
- **Runtime Vision Models Tested:** `qwen/qwen4-35b-a3b` (reference benchmark), `nvidia/nemotron-3.5-super-vl-120b-a12b`, and local Ollama vision models — any OpenAI-compatible vision endpoint or upstream `freefall` provider can be plugged in.

---

## Credits & License

- **Wingsuit runtime, Windows UIA, HUD, Web Cockpit & Benchmarks**: **MIT License** ([`LICENSE`](LICENSE)).
- **Core planning protocol & safety gate foundation**: [`walidboulanouar/freefall`](https://github.com/walidboulanouar/freefall) (MIT License).
