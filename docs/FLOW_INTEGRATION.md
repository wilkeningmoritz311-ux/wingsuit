# flow-voice-Anbindung (Agent-Diktat)

Ziel: Mit `Strg+Alt+Space` diktiert der Nutzer einen Auftrag, der direkt als
Live-Auftrag bei Freefall Desktop landet – ohne Tippen und ohne, dass der Text
in ein fremdes Fenster eingefügt wird. `Win+Alt` bleibt unverändert das
normale Diktat mit Einfügen an der Cursorposition.

flow-voice liegt außerhalb dieses Repos unter `%USERPROFILE%\flow-voice`
(kein Git-Repo). Die Änderungen sind minimal und additiv.

## Geänderte / neue Dateien in `%USERPROFILE%\flow-voice`

| Datei | Änderung |
| --- | --- |
| `agent_bridge.py` *(neu)* | `send_to_agent(text, url, timeout=3.0)` – POSTet `{"text": text, "autostart": true}` als JSON an die Controller-URL und gibt die JSON-Antwort zurück |
| `config.py` | zwei neue Felder: `AGENT_HOTKEY_RAW` (Env `AGENT_HOTKEY`, Default `ctrl+alt+space`), `AGENT_URL` (Env `AGENT_URL`, Default `http://127.0.0.1:8770/api/dictate`) |
| `main.py` | Import `send_to_agent`; zweite Hotkey-Gruppe `agent_target_sets = parse_hotkey(cfg.AGENT_HOTKEY_RAW, "Agent -> Freefall")`; `recording_mode` (`"flow"`/`"agent"`); `start_recording(mode="flow")`; `is_agent_hotkey_pressed()`; Start/Stopp-Logik prüft den Hotkey passend zum Modus; nach dem Transkribieren bei `mode == "agent"`: `send_to_agent(...)` → Logzeilen `[agent] Freefall live gestartet.` / `[agent] An Freefall uebergeben (<reason>).`; bei Fehler `[agent] Freefall nicht erreichbar (<err>) - fuege stattdessen ein.` und Fallback `inject_text(...)` wie beim normalen Flow; neue Startmeldungen |
| `.env` | ergänzt um `AGENT_HOTKEY=ctrl+alt+space` und `AGENT_URL=http://127.0.0.1:8770/api/dictate` (byte-sicher angehängt, keine Secrets) |

## Verhalten

```text
Strg+Alt+Space halten ──► Aufnahme (Modus "agent")
        loslassen     ──► Whisper-Transkript
                          ├─ POST http://127.0.0.1:8770/api/dictate {"text":..., "autostart":true}
                          │     Controller läuft & ist idle  → startet Live-Run
                          │     Controller läuft & ist busy  → Text wird gemerkt (pending_input), nicht gestartet
                          └─ Controller nicht erreichbar     → Fallback: Text an Cursorposition einfügen (Clipboard)
```

- Hotkey-Kombinationen sind disjunkt (`win+alt` vs. `ctrl+alt+space`), die
  Moduswahl wird über `recording_mode` sauber getrennt.
- Die Antwort von `/api/dictate`: `{"ok": true, "started": bool, "text": ..., "reason": ...}`.
- Freefall Desktop muss dafür laufen (`start.bat`); flow-voice läuft unabhängig
  davon weiter.

## flow-voice starten / prüfen / stoppen

```powershell
# Start (versteckt, ungepuffertes Log mit -u)
$flow = "$env:USERPROFILE\flow-voice"
Start-Process -FilePath "$flow\.venv\Scripts\python.exe" `
  -ArgumentList '-u','main.py' -WorkingDirectory $flow -WindowStyle Hidden `
  -RedirectStandardOutput "$flow\flow.log" -RedirectStandardError "$flow\flow.err.log"

# Log prüfen – erwartete Zeilen:
#   [cfg] Agent-Hotkey: ctrl+alt+space | Ziel: http://127.0.0.1:8770/api/dictate
#   [hotkey] Flow: win + alt
#   [hotkey] Agent -> Freefall: ctrl + alt + space
#   [whisper] Bereit.
Get-Content "$flow\flow.log" -Encoding UTF8 -Tail 20

# Beenden: flow-kill.bat (bzw. beide main.py-Prozesse beenden)
& "$flow\flow-kill.bat"
```

Hinweis: Der venv-Launcher erzeugt zwei `python.exe`-Prozesse mit identischer
Kommandozeile (`...\.venv\Scripts\python.exe -u main.py`), das ist normal.

## Testen ohne Tastendruck

Simulierte Hotkey-Eingaben vermeiden (Whisper könnte Text halluzinieren →
echter Live-Run oder Einfügen in fremde Fenster).

```powershell
# 1) Controller-Endpunkt testen (startet standardmäßig keinen Run):
Invoke-RestMethod -Method Post -ContentType 'application/json' `
  -Uri http://127.0.0.1:8770/api/dictate `
  -Body '{"text":"test","autostart":false}'
# → ok=true, started=false (bzw. reason="busy"); pending_input/input_rev steigen in /api/state

# 2) Bridge gegen lokalen Testserver testen:
%USERPROFILE%\flow-voice\.venv\Scripts\python.exe -c "import os, sys; sys.path.insert(0, os.path.expandvars(r'%USERPROFILE%\flow-voice')); import agent_bridge; print(agent_bridge.send_to_agent('hallo', 'http://127.0.0.1:8770/api/dictate'))"

# 3) Echte Nutzung: Strg+Alt+Space halten, sprechen, loslassen.
#    Danach: flow.log zeigt "[agent] ..." und die Freefall-UI startet den Live-Run.
```

## Bekannte Grenzen

- Läuft Freefall Desktop nicht oder ist Port 8770 belegt/anders konfiguriert,
  greift der Fallback (Einfügen via Clipboard) – dann ggf. `AGENT_URL` in
  `%USERPROFILE%\flow-voice\.env` anpassen (z. B. anderer `app.port`).
- Ist bereits ein Auftrag aktiv, merkt sich der Controller das Diktat nur
  (`pending_input`), startet aber keinen zweiten Run.
- Änderungen an flow-voice sind nicht versioniert (kein Git-Repo); vor
  größeren Umbauten ggf. Backups der drei Dateien anlegen.
