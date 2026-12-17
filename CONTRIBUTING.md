# Contributing to Wingsuit (`freefall-desktop`)

Thank you for helping improve **Wingsuit**!

## Core Design Principles

1. **Upstream stays clean**: Keep [`walidboulanouar/freefall`](https://github.com/walidboulanouar/freefall) unmodified. All Windows integration, UI, worker, UIA, typing, overlay, and turn-barrier improvements belong inside `src/freefall_desktop/`.
2. **Zero external pip dependencies**: Everything in `src/freefall_desktop/` uses the **Python standard library** (+ Win32/COM via `ctypes`). Only `freefall_worker.py` (which runs inside `freefall`'s own `.venv`) imports `freefall`, `mss`, or `PIL`.
3. **Privacy & zero hardcoded machine paths**: Never commit API keys, `.env` files, personal usernames, or `C:\Users\...` paths (`config.toml` uses relative `../freefall` paths; tests use `tempfile.TemporaryDirectory()`).

---

## Local Development Setup

```powershell
# Ensure both repos live side-by-side:
#   <workspace>/freefall   (upstream with .venv installed via `pip install -e .`)
#   <workspace>/wingsuit   (this repo)

Set-Location <workspace>\wingsuit
python -m venv .venv
```

---

## Verification Checklist Before Every PR / Commit

Run all checks cleanly from the repository root:

```powershell
# 1. All unit & HTTP/SSE API integration tests (0 warnings)
.\.venv\Scripts\python.exe -W default -m unittest discover -s tests -v

# 2. Python bytecode / syntax check
.\.venv\Scripts\python.exe -m compileall -q src app.py tests scripts

# 3. Frontend JavaScript syntax check (if Node.js is installed)
node --check src\freefall_desktop\static\app.js

# 4. Verify upstream freefall remains untouched
git -C ..\freefall diff --stat
```

For behavioral changes affecting UI interaction, focus, typing, overlay geometry, or model prompts, also run a relevant subset of the E2E benchmark:

```powershell
.\.venv\Scripts\python.exe scripts\e2e_20_benchmark.py --ids 1,4,10,19 --cooldown 5
```

---

## Pull Request Tips

- Add unit tests in `tests/` for new config flags, HTTP routes/validation, stream sanitizers, instant commands, or overlay geometry math.
- Keep commits focused and descriptive (`feat:`, `fix:`, `docs:`, `test:`).
- Confirm `git status` shows no `data/`, `.log`, `.bak`, or `.env` artifacts before pushing.
