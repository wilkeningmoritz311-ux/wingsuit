# Security Policy & Architecture

## Trust Boundaries & Local Attack Surface

Wingsuit controls real Windows mouse/keyboard input in Live mode and exposes a local HTTP/SSE API (`127.0.0.1:8770`). The following controls are built in to isolate that privilege:

### 1. Loopback-Only Server + DNS-Rebinding & CSRF Guards (`server.py`)
- **Bind Address**: `AppServer` binds exclusively to `127.0.0.1` (default port `8770`, no wildcard `0.0.0.0`).
- **Host Header Validation**: Requests with a non-loopback `Host` header (`127.0.0.1`, `localhost`, `[::1]`) are rejected with **HTTP `403`**, blocking DNS-rebinding attacks from external websites.
- **Cross-Origin POST Protection**: `POST` requests with `Sec-Fetch-Site: cross-site` or a non-loopback `Origin` (including `Origin: null`) are rejected with **HTTP `403`**.
- **Strict Asset Routing & Security Headers**: Static serving uses an explicit 4-file allowlist (no directory traversal), enforces `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, and caps JSON bodies at `1 MB`.
- **Safe DOM Rendering**: The Web UI (`static/app.js`) constructs DOM nodes with `textContent` — zero `innerHTML`, `outerHTML`, or `eval()` sinks.

### 2. Command & Secret Handling
- **No Shell Injection**: Application launches (`instant_de.py`, `freefall_worker.py`) use explicit `subprocess.Popen(..., shell=False)` with an argument list or Windows `os.startfile`, and block direct shell binaries (`cmd`, `powershell`, `pwsh`, `regedit`, `mshta`, `rundll32`, `certutil`, `bitsadmin`, `wscript`, `cscript`) from `instant_de.py` shortcuts.
- **API Keys Stay Out of Repo & UI**: `OPENAI_COMPATIBLE_API_KEY` is read on demand from process env or Windows `HKCU\Environment` for child worker processes only. It is **never** written to `config.toml`, **never** logged, and **never** returned by `/api/state` (the UI only sees boolean `nim_key_ready`).
- **Overlay Screenshot Isolation**: Transparent HUD windows apply Win32 `SetWindowDisplayAffinity(..., WDA_EXCLUDEFROMCAPTURE)` so screen-capture frames remain free of cursor/popup self-feedback loops.
- **Untrusted Screen Content Filtering**: Password fields (`IsPassword`) are masked and omitted from Windows UIA tables; upstream prompt framing marks screen text as untrusted data.

### 3. Execution Controls & Kill-Switch
- **Fully Auto vs. Opt-in Confirmation Prompts**:
  - `bypass_permissions = true` (default) skips confirmation dialogs for unattended execution.
  - Enable **Permission-Abfrage (Opt-in)** in the Web UI, Tray Menu, or set `bypass_permissions = false` in `config.toml` to require manual UI/on-screen approval for risky actions (`confirm` verdicts).
- **Hardware Kill-Switch (`Esc × 2`)**: Pressing `Esc` twice within `1 s` triggers `KillSwitch` in `freefall_worker.py`, immediately aborting execution and calling `release_all()` in `finally` so no modifier key or mouse button remains stuck.
- **Windows UAC Boundary**: Windows User Account Control (UAC) secure-desktop prompts are blocked by Windows OS isolation and cannot be bypassed via simulated input.

---

## Reporting a Vulnerability

If you discover a security issue in Wingsuit (`freefall-desktop`):
1. **Do not** open a public GitHub issue with working exploit details or leaked credentials.
2. Report privately via GitHub Security Advisories (**Security → Report a vulnerability**) on the repository with reproduction steps and affected commit/file paths.
3. For vulnerabilities inside upstream `freefall` core, please also check [`walidboulanouar/freefall`](https://github.com/walidboulanouar/freefall/blob/main/SECURITY.md).
