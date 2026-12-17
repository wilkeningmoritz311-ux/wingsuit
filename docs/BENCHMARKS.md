# Benchmarks — Wingsuit (`freefall-desktop`)

All multi-step end-to-end benchmarks live in [`scripts/e2e_20_benchmark.py`](../scripts/e2e_20_benchmark.py) and run against the live running cockpit (`http://127.0.0.1:8770`).

## Methodology & Determinism

- **Isolated File Sandbox**: All file-creation and Notepad tasks write strictly into `%TEMP%\freefall_e2e_bench`, snapshotted/cleaned per run. Notepad `TabState` / `WindowState` artifacts created during the benchmark are automatically cleaned after each run so user tabs are untouched.
- **Deterministic Local HTTP Test Server**: Web tasks (`TC10`–`TC13`, `TC20`) run against an ephemeral loopback HTTP server serving clean German test pages (HTML form, searchable directory, long scrollable document, 3-step wizard) — eliminating third-party cookie banners, CAPTCHAs, or network flakiness.
- **Ground-Truth Verification**: Each case validates actual OS state after completion (e.g., Windows UIA calculator display value, UTF-8 file contents on disk, form POST payloads received by the test server, Explorer folder creation, PNG pixel variance in Paint, Win32 `GetWindowRect` snap bounds, non-mutation guarantee in Guide mode).

---

## Summary Results (20-Case Full Suite)

Evaluated with `scripts/e2e_20_benchmark.py --all` (reference runs recorded against `qwen/qwen4-35b-a3b` via an optional NVIDIA NIM OpenAI-compatible endpoint; the suite works with any configured vision endpoint or model):

| Reference Profile (`openai-compatible`) | Strict PASS (`done` + verified state) | Goal State Achieved on OS | Median Turn Duration | Notes |
| --- | --- | --- | --- | --- |
| **`qwen/qwen4-35b-a3b` · Thinking ON** *(Default)* | **18 / 20 (90%)** | **20 / 20 (100%)** | **20.7 s** | `TC07` & `TC08` reached the exact target file state on disk, hitting the timeout waiting for final `done` |
| **`qwen/qwen4-35b-a3b` · Thinking OFF** *(Turbo)* | **15 / 20 (75%)** | — | **14.6 s** | ~5–6 s faster median; occasional missed steps in multi-modal dialog transitions |

### Verified 4-Category Live Smoke Check (`--ids 1,4,10,19`)

Run post-profile-switch on Windows 11 with **Thinking ON**, `max_turns = 30`, `bypass_permissions = true`:

| Case | Mode | Result | Duration | Turns | Verified Output |
| --- | --- | --- | --- | --- | --- |
| `TC01` | Live | **PASS** | `11.6 s` | `3` | Calculator display verified via UIA: `12500 + 37500 = 50.000` |
| `TC04` | Live | **PASS** | `87.7 s` | `24` | Notepad opened, typed, Save-As file path written & confirmed: `Hallo Freefall Benchmark` |
| `TC10` | Live | **PASS** | `33.3 s` | `8` | Web form submitted via browser with `@` email & checkbox (`agree: True`) |
| `TC19` | Guide | **PASS** | `3.0 s` | `1` | 4 screen overlay drawings + 1 answer card; Calculator display unchanged (`0`) |

---

## All 20 Benchmark Cases

| Code | Category | Mode | Task Summary |
| --- | --- | --- | --- |
| `TC01` | Calculator (UWP) | Live | Large addition (`12500 + 37500 = 50000`) verified via UIA display text |
| `TC02` | Calculator (UWP) | Live | Multiplication with Shift operators (`84 * 15 = 1260`) |
| `TC03` | Calculator (UWP) | Live | Two-stage chained calculation (`144 / 12 - 5 = 7`) |
| `TC04` | Notepad / File I/O | Live | Open Notepad, type text, save via Save-As dialog to target path |
| `TC05` | Notepad / File I/O | Live | Multiline German umlauts & `ß` saved losslessly to UTF-8 file |
| `TC06` | Notepad / File I/O | Live | Open existing file, append new line at end, save with `Ctrl+S` |
| `TC07` | Notepad / Dialogs | Live | Search & Replace (`Ctrl+H` → Replace All) and save |
| `TC08` | Cross-App | Live | Compute `256 * 8` in Calculator (`2048`) and save result in Notepad |
| `TC09` | Cross-App | Live | Open file in Notepad, select all (`Ctrl+A`), copy to clipboard (`Ctrl+C`) |
| `TC10` | Browser / Web | Live | Fill form (`Name`, `E-Mail` with `@`, checkbox) and submit |
| `TC11` | Browser / Web | Live | Live-filter project list for `Helios`, open item, report code `HELIOS-9021` |
| `TC12` | Browser / Web | Live | Scroll long web page to bottom and click confirmation button |
| `TC13` | Browser / Web | Live | Complete 3-step HTML wizard (`Team Alpha`, `Turbo-Modus`, `Fertig`) |
| `TC14` | Windows System | Live | Open Windows Settings and search for display (`Anzeige`) |
| `TC15` | Windows System | Live | Open Explorer at sandbox folder and create a named subfolder |
| `TC16` | Windows System | Live | Open Paint and draw a visible stroke across the canvas |
| `TC17` | Window Management | Live | Snap Notepad left (`Win+Left`) and Calculator right (`Win+Right`) |
| `TC18` | Hotkeys & Undo | Live | Type wrong word, undo with `Ctrl+Z`, type correct word, save (`Ctrl+S`) |
| `TC19` | Guide Overlay | Guide | Highlight Calculator `+` button & display + explain without clicking |
| `TC20` | Guide Overlay | Guide | Annotate web form fields & submit button + guide user without submitting |

---

## Reproducing Benchmarks

```powershell
# Ensure tray app is running and status is idle/ready
.\.venv\Scripts\python.exe scripts\e2e_20_benchmark.py --list

# Fast 4-category smoke check
.\.venv\Scripts\python.exe scripts\e2e_20_benchmark.py --ids 1,4,10,19 --cooldown 5

# Full 20-case benchmark with JSON report (written under gitignored data/)
.\.venv\Scripts\python.exe scripts\e2e_20_benchmark.py --all --cooldown 10 --json-out data\e2e_20_report.json
```
