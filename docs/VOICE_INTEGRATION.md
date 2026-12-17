# Voice & Local Whisper Integration (`POST /api/dictate`)

Wingsuit exposes a simple loopback HTTP dictation endpoint (`POST http://127.0.0.1:8770/api/dictate`) so any **local Whisper model**, push-to-talk hotkey daemon, or external speech-to-text (STT) client can dispatch live desktop tasks hands-free — without pasting transcripts into focused windows.

## How It Works

```text
Push-to-Talk Hotkey  ──►  Local Whisper / STT Transcription
                               │
                               ▼
                 POST http://127.0.0.1:8770/api/dictate
                 {"text": "<transcript>", "autostart": true}
                               ├─ Server running & idle     -> starts a Live run immediately
                               ├─ Server running & busy     -> queues transcript in pending_input
                               ├─ Voice stop phrase active  -> aborts active run immediately
                               └─ Server unreachable        -> optional client fallback (clipboard paste)
```

---

## Endpoint Contract

- **URL:** `POST http://127.0.0.1:8770/api/dictate` *(adjust port if `app.port` differs in `config.toml`)*
- **Request Body (JSON):**
  ```json
  {
    "text": "Open Calculator and compute 256 * 8",
    "autostart": true
  }
  ```
- **Response Body (JSON):**
  ```json
  {
    "ok": true,
    "started": true,
    "text": "Open Calculator and compute 256 * 8",
    "reason": ""
  }
  ```
  - When a task is already running and `autostart` is `true`, `started` returns `false` with `"reason": "busy"`, while saving `text` into `pending_input` in the Web UI.

### Voice Stop Phrases

If a task is currently `starting` or `running`, sending any standalone stop phrase (`"stop"`, `"stopp"`, `"halt"`, `"abbrechen"`, `"beenden"`, `"cancel"`, `"abort"`, with optional `"bitte"`/`"please"`/`"now"`/`"jetzt"`) immediately triggers `FreefallRunner.stop()` and returns:

```json
{
  "ok": true,
  "started": false,
  "stopped": true,
  "text": "Stopp",
  "reason": "stopped"
}
```

---

## Minimal Client Helper (Python Stdlib)

Any local Whisper script (`faster-whisper`, `whisper.cpp`, `openai-whisper`, etc.) can forward recognized push-to-talk transcripts in ~15 lines using only Python's standard library:

```python
import json
import urllib.request


def send_to_wingsuit(
    text: str,
    url: str = "http://127.0.0.1:8770/api/dictate",
    *,
    autostart: bool = True,
    timeout: float = 3.0,
) -> dict:
    payload = json.dumps({"text": text, "autostart": autostart}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))
```

*(Recommended: if `send_to_wingsuit(...)` raises an `OSError` / connection error because the cockpit isn't running, fall back in your Whisper script to pasting into the cursor position via clipboard.)*

---

## Testing Without Audio Input

```powershell
# Queue text in the Web UI input box without auto-starting a live run:
Invoke-RestMethod -Method Post -ContentType 'application/json' `
  -Uri http://127.0.0.1:8770/api/dictate `
  -Body '{"text":"Scroll down","autostart":false}'
```
