/* Wingsuit – Windows Cockpit (SSE Echtzeit, Pluggable-Model-Switcher, Guide-Modus) */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const taskInput = $("taskInput");
  const btnLive = $("btnLive");
  const btnGuide = $("btnGuide");
  const btnDry = $("btnDry");
  const btnStop = $("btnStop");
  const btnSnip = $("btnSnip");
  const btnClearDraw = $("btnClearDraw");
  const confirmPanel = $("confirmPanel");
  const confirmPrompt = $("confirmPrompt");
  const btnConfirmAllow = $("btnConfirmAllow");
  const btnConfirmDeny = $("btnConfirmDeny");
  const answerCard = $("answerCard");
  const answerBody = $("answerBody");
  const btnSpeakAnswer = $("btnSpeakAnswer");
  const btnMuteAnswer = $("btnMuteAnswer");
  const btnCopyAnswer = $("btnCopyAnswer");
  const btnCloseAnswer = $("btnCloseAnswer");
  const btnOpenRuns = $("btnOpenRuns");
  const btnRefreshModels = $("btnRefreshModels");
  const btnClearMemory = $("btnClearMemory");
  const modelSelect = $("modelSelect");
  const modelHint = $("modelHint");
  const confirmOptInToggle = $("confirmOptInToggle");
  const overlayToggle = $("overlayToggle");
  const fastDeciderToggle = $("fastDeciderToggle");
  const disableThinkingToggle = $("disableThinkingToggle");
  const uiaToggle = $("uiaToggle");
  const ttsToggle = $("ttsToggle");
  const langSelect = $("langSelect");
  const maxTurnsInput = $("maxTurnsInput");
  const statusPill = $("statusPill");
  const statusText = $("statusText");
  const workerPill = $("workerPill");
  const workerText = $("workerText");
  const modeNote = $("modeNote");
  const taskMeta = $("taskMeta");
  const eventList = $("eventList");
  const autoScroll = $("autoScroll");
  const configList = $("configList");
  const cfgBadge = $("cfgBadge");
  const historyList = $("historyList");
  const toast = $("toast");
  const emptyTemplate = $("emptyState") ? $("emptyState").cloneNode(true) : null;

  let activeLang = "en";
  let localeApplied = false;
  let state = null;
  let lastTaskId = null;
  let lastEventId = 0;
  let lastInputRev = null;
  let lastCfgSig = "";
  let lastHistorySig = "";
  let lastAnswerShown = "";
  let wasConfirmVisible = false;
  let activeFilter = "all";
  let pollBusy = false;
  let pollTimer = null;
  let sseSource = null;
  let failCount = 0;
  let elapsedBaseMs = 0;
  let elapsedStamp = 0;
  let toastTimer = null;
  let confirmSending = false;

  // ---------- i18n (EN / DE) ----------
  const I18N = {
    en: {
      "tagline": "Fast Windows agent · OpenAI-Compat & Ollama · Instant macros · Guide overlay",
      "worker.title": "Status of the warm background worker",
      "worker.starting": "Worker warming up …",
      "worker.ready": "Warm · Ready",
      "worker.fallback": "Fallback Mode",
      "worker.offline": "Worker offline",
      "worker.unknown": "Worker unknown",
      "status.connecting": "Connecting …",
      "status.idle": "Ready",
      "status.starting": "Starting …",
      "status.confirm": "Confirmation required",
      "status.dry": "Running · Dry-Run",
      "status.guide": "Running · GUIDE",
      "status.live": "Running · LIVE",
      "status.stopping": "Stopping …",
      "status.offline": "Disconnected",
      "key.ctrl": "Ctrl",
      "hk.quickbar": "Quick-Bar",
      "hk.snip": "Snip",
      "hk.voice": "Live Voice",
      "hk.dictate": "Dictation",
      "confirm.title": "Confirmation required",
      "confirm.desc": "Wingsuit is waiting for your approval (also confirmable directly on screen above the target). Automatically denied after 60 s without a response.",
      "confirm.deny": "Deny",
      "confirm.allow": "Allow",
      "answer.title": "Answer from Wingsuit",
      "answer.speak": "Speak",
      "answer.speakTitle": "Read answer aloud",
      "answer.mute": "Mute",
      "answer.muteTitle": "Stop speech output",
      "answer.copy": "Copy",
      "answer.closeLabel": "Close answer",
      "composer.title": "Task",
      "composer.guideHint": "Guide (Draw)",
      "composer.newline": "New line",
      "composer.label": "Task for Wingsuit",
      "composer.placeholder": 'What should Wingsuit do? e.g. "Open Downloads", "Scroll down", "Explain what is on my screen" — or use voice via /api/dictate.',
      "chip.downloads": "Open Downloads ⚡",
      "chip.scroll": "Scroll down ⚡",
      "chip.notepad": "Notepad Chain ⚡",
      "chip.explain": "Explain Screen (Guide)",
      "mode.ready": "Ready.",
      "mode.starting": "Starting task …",
      "mode.stopping": "Stop requested – waiting for worker …",
      "mode.confirm": "Waiting for your confirmation",
      "mode.runningSuffix": " running · ",
      "btn.snip": "Select Region",
      "btn.snipTitle": "Select a screen region and ask directly (Ctrl+Alt+S)",
      "btn.clearDraw": "Drawings ✕",
      "btn.clearDrawTitle": "Hide all Guide drawings on the desktop",
      "btn.dry": "Dry-Run",
      "btn.dryTitle": "Plan only, do not click or type",
      "btn.guide": "Guide",
      "btn.guideTitle": "Explain, point, and draw on screen only — never clicks (Ctrl+Enter)",
      "btn.live": "Run Live",
      "btn.liveTitle": "Send real mouse and keyboard input (Enter)",
      "btn.stop": "Stop",
      "btn.stopTitle": "Abort the running task",
      "activity.title": "Activity",
      "activity.filterLabel": "Filter events",
      "activity.autoscroll": "Auto-Scroll",
      "filter.all": "All",
      "filter.actions": "Actions",
      "filter.draw": "Drawings",
      "filter.errors": "Errors",
      "empty.title": "Ready in Turbo Mode",
      "empty.body1": "Press",
      "empty.body2": "anywhere for the floating Quick-Bar,",
      "empty.body3": 'for voice commands, or type here. Instant macros like "Scroll down" or "Open Downloads" run in < 5 ms without waiting for AI.',
      "side.ariaLabel": "Controls and History",
      "model.title": "Model Selection",
      "model.refreshTitle": "Refresh local Ollama models",
      "model.label": "Active Vision Planner (Endpoint / Ollama / Config):",
      "ctrl.title": "Skydive & Speed",
      "ctrl.permTitle": "Permission Prompt (Opt-in)",
      "ctrl.permSub": "Off = Fully Auto (Default) · Esc×2 stops immediately",
      "ctrl.overlayTitle": "Agent Cursor & HUD",
      "ctrl.overlaySub": "Overlay, drawings, confirm toast",
      "ctrl.deciderTitle": "Local Decider (<1 ms)",
      "ctrl.deciderSub": "Saves 5–20 s per action",
      "ctrl.thinkTitle": "Thinking Off (Turbo)",
      "ctrl.thinkSub": "Default: off (90–100% success) · on saves ~5–6 s median (~75%)",
      "ctrl.uiaTitle": "Windows UIA (#N Clicks)",
      "ctrl.uiaSub": "Precise UI elements & focus",
      "ctrl.ttsTitle": "Voice Output (Windows TTS)",
      "ctrl.ttsSub": "Natural neural voice + fallback",
      "ctrl.lang": "Language",
      "ctrl.maxTurns": "Max. Turns",
      "ctrl.clearMem": "Clear Session Memory",
      "sys.title": "System & Latencies",
      "sys.openLogs": "Open Log Folder",
      "hist.title": "Recent Tasks",
      "hist.empty": "No runs yet.",
      "hist.rowTitle": "Click to copy task into input box",
      "hist.stopped": "Stopped",
      "footer.local": "local on 127.0.0.1",
      "footer.esc": "×2 stops the agent · SSE live stream",
      "title.normal": "Wingsuit",
      "title.confirm": "⚠ Confirmation required · Wingsuit",
      "kind.session": "Session",
      "kind.config": "Config",
      "kind.info": "Info",
      "kind.confirm": "Confirm",
      "kind.task": "Task",
      "kind.instant": "Instant ⚡",
      "kind.draw": "Drawing",
      "kind.answer": "Answer",
      "kind.say": "Spoken",
      "kind.turn": "Turn",
      "kind.action": "Action",
      "kind.gate": "Gate",
      "kind.result": "Result",
      "kind.warning": "Notice",
      "kind.error": "Error",
      "kind.log": "Log",
      "kind.finished": "Done",
      "badge.command": "Command ",
      "badge.preview": "Preview",
      "badge.actionLive": "Action LIVE",
      "badge.gate": "Gate ",
      "badge.finished": "Done",
      "badge.ended": "Ended",
      "cfg.custom": "Custom · ",
      "cfg.ready": "ready",
      "cfg.checkSetup": "Check setup",
      "cfg.uiaOff": "off",
      "cfg.uiaUnavailable": "unavailable",
      "cfg.uiaReady": "ready ✓",
      "cfg.uiaWaiting": "waiting …",
      "cfg.browserTts": "Browser TTS",
      "cfg.permAuto": "Fully Auto (Default)",
      "cfg.permOptIn": "Opt-in prompt active",
      "cfg.set": "configured ✓",
      "cfg.missing": "missing",
      "cfg.found": "found ✓",
      "cfg.lblPlanner": "Planner",
      "cfg.lblPermissions": "Permissions",
      "cfg.lblDecider": "Decider",
      "cfg.lblCoords": "Coordinates",
      "cfg.lblUia": "Windows UIA",
      "cfg.lblTts": "TTS Voice",
      "cfg.lblTtft": "Last TTFT",
      "cfg.lblInstant": "Instant Macros",
      "cfg.lblApiKey": "API Key",
      "cfg.lblExe": "freefall.exe",
      "toast.confirmAllowed": "Permission granted.",
      "toast.confirmDenied": "Denied.",
      "toast.noConfirm": "No pending confirmation.",
      "toast.confirmFailed": "Confirmation failed.",
      "toast.loadedToInput": "Task copied to input box.",
      "toast.enterTask": "Please enter or dictate a task first.",
      "toast.alreadyRunning": "A task is already running.",
      "toast.startedLive": "Live task started.",
      "toast.startedGuide": "Guide started.",
      "toast.startedDry": "Dry-Run started.",
      "toast.startFailed": "Failed to start task.",
      "toast.settingFailed": "Failed to save setting.",
      "toast.stopRequested": "Stop requested.",
      "toast.noRunningTask": "No running task.",
      "toast.stopFailed": "Failed to stop task.",
      "toast.snipPrompt": "Drag to select a screen region …",
      "toast.overlayDisabled": "Overlay is disabled.",
      "toast.snipFailed": "Snip failed.",
      "toast.drawingsHidden": "Drawings hidden.",
      "toast.ttsStopped": "Speech output stopped.",
      "toast.copied": "Answer copied.",
      "toast.copyFailed": "Could not copy answer.",
      "toast.permOn": "Permission prompt (Opt-in) enabled.",
      "toast.permOff": "Fully Auto active – no permission prompts (Esc×2 stops).",
      "toast.overlayOn": "Agent Cursor & HUD enabled.",
      "toast.overlayOff": "Overlay hidden.",
      "toast.overlayFailed": "Could not toggle overlay.",
      "toast.modelChanged": "Model updated.",
      "toast.modelsRefreshed": "Local models refreshed.",
      "toast.modelsFailed": "Could not load models.",
      "toast.fastDeciderOn": "Local Decider (<1 ms) active.",
      "toast.fastDeciderOff": "Standard Decider active.",
      "toast.thinkingOff": "Thinking disabled (Turbo).",
      "toast.thinkingOn": "Thinking enabled.",
      "toast.uiaOn": "Windows UIA enabled.",
      "toast.uiaOff": "Windows UIA disabled.",
      "toast.ttsOn": "Voice output enabled.",
      "toast.ttsOff": "Voice output disabled.",
      "toast.langSaved": "Language saved.",
      "toast.memoryCleared": "Session memory cleared.",
      "toast.logsOpened": "Log folder opened.",
      "toast.logsFailed": "Could not open folder.",
    },
    de: {
      "tagline": "Schneller Windows-Agent · OpenAI-Compat & Ollama · Sofortbefehle · Guide-Overlay",
      "worker.title": "Status des warmen Hintergrund-Workers",
      "worker.starting": "Worker wärmt vor …",
      "worker.ready": "Warm · Bereit",
      "worker.fallback": "Fallback-Modus",
      "worker.offline": "Worker offline",
      "worker.unknown": "Worker unbekannt",
      "status.connecting": "Verbinde …",
      "status.idle": "Bereit",
      "status.starting": "Startet …",
      "status.confirm": "Bestätigung nötig",
      "status.dry": "Läuft · Dry-Run",
      "status.guide": "Läuft · GUIDE",
      "status.live": "Läuft · LIVE",
      "status.stopping": "Stoppt …",
      "status.offline": "Keine Verbindung",
      "key.ctrl": "Strg",
      "hk.quickbar": "Quick-Bar",
      "hk.snip": "Snip",
      "hk.voice": "Sprache live",
      "hk.dictate": "Diktat",
      "confirm.title": "Bestätigung nötig",
      "confirm.desc": "Wingsuit wartet auf deine Freigabe (auch direkt auf dem Bildschirm über dem Ziel bestätigbar). Ohne Antwort wird nach 60 s abgelehnt.",
      "confirm.deny": "Ablehnen",
      "confirm.allow": "Erlauben",
      "answer.title": "Antwort von Wingsuit",
      "answer.speak": "Vorlesen",
      "answer.speakTitle": "Antwort vorlesen",
      "answer.mute": "Stumm",
      "answer.muteTitle": "Sprachausgabe stoppen",
      "answer.copy": "Kopieren",
      "answer.closeLabel": "Antwort schließen",
      "composer.title": "Auftrag",
      "composer.guideHint": "Guide (Zeichnen)",
      "composer.newline": "Umbruch",
      "composer.label": "Auftrag für Wingsuit",
      "composer.placeholder": "Was soll Wingsuit tun? z. B. „Öffne Downloads“, „Scroll runter“, „Erkläre mir was ich auf dem Bildschirm sehe“ – oder per Stimme via /api/dictate.",
      "chip.downloads": "Öffne Downloads ⚡",
      "chip.scroll": "Scroll runter ⚡",
      "chip.notepad": "Notepad-Kette ⚡",
      "chip.explain": "Bildschirm erklären (Guide)",
      "mode.ready": "Bereit.",
      "mode.starting": "Auftrag startet …",
      "mode.stopping": "Stopp angefordert – warte auf Freigabe …",
      "mode.confirm": "Wartet auf deine Bestätigung",
      "mode.runningSuffix": " läuft · ",
      "btn.snip": "Bereich wählen",
      "btn.snipTitle": "Bildschirmbereich markieren und direkt fragen (Strg+Alt+S)",
      "btn.clearDraw": "Zeichnungen ✕",
      "btn.clearDrawTitle": "Alle Guide-Zeichnungen auf dem Desktop ausblenden",
      "btn.dry": "Dry-Run",
      "btn.dryTitle": "Nur planen, nichts anklicken oder tippen",
      "btn.guide": "Guide",
      "btn.guideTitle": "Nur erklären, zeigen und auf dem Bildschirm zeichnen – klickt nichts (Strg+Enter)",
      "btn.live": "Live starten",
      "btn.liveTitle": "Echte Maus- und Tastatureingaben senden (Enter)",
      "btn.stop": "Stopp",
      "btn.stopTitle": "Bricht den laufenden Auftrag ab",
      "activity.title": "Aktivität",
      "activity.filterLabel": "Ereignisse filtern",
      "activity.autoscroll": "Auto-Scroll",
      "filter.all": "Alle",
      "filter.actions": "Befehle",
      "filter.draw": "Zeichnungen",
      "filter.errors": "Fehler",
      "empty.title": "Bereit im Turbo-Modus",
      "empty.body1": "Drücke überall",
      "empty.body2": "für die schwebende Quick-Bar,",
      "empty.body3": "für Sprachbefehle, oder tippe hier. Sofortbefehle wie „Scroll runter“ oder „Öffne Downloads“ laufen in < 5 ms ohne KI-Wartezeit.",
      "side.ariaLabel": "Steuerung und Verlauf",
      "model.title": "Modell-Auswahl",
      "model.refreshTitle": "Lokale Ollama-Modelle neu einlesen",
      "model.label": "Aktiver Vision-Planner (Endpoint / Ollama / Config):",
      "ctrl.title": "Skydive & Tempo",
      "ctrl.permTitle": "Permission-Abfrage (Opt-in)",
      "ctrl.permSub": "Aus = Fully Auto (Standard) · Esc×2 stoppt sofort",
      "ctrl.overlayTitle": "Agent-Cursor & HUD",
      "ctrl.overlaySub": "Overlay, Zeichnungen, Confirm-Toast",
      "ctrl.deciderTitle": "Lokal-Decider (<1 ms)",
      "ctrl.deciderSub": "Spart 5–20 s pro Aktion",
      "ctrl.thinkTitle": "Thinking aus (Turbo)",
      "ctrl.thinkSub": "Standard: aus (90–100 % Erfolg) · an spart ~5–6 s Median (~75 %)",
      "ctrl.uiaTitle": "Windows UIA (#N-Klicks)",
      "ctrl.uiaSub": "Präzise Elemente & Fokus",
      "ctrl.ttsTitle": "Sprachausgabe (Windows TTS)",
      "ctrl.ttsSub": "Natürliche Stimme + Fallback",
      "ctrl.lang": "Sprache",
      "ctrl.maxTurns": "Max. Turns",
      "ctrl.clearMem": "Session-Speicher leeren",
      "sys.title": "System & Latenzen",
      "sys.openLogs": "Log-Ordner öffnen",
      "hist.title": "Letzte Aufträge",
      "hist.empty": "Noch keine Läufe.",
      "hist.rowTitle": "Klicken, um den Auftrag ins Eingabefeld zu übernehmen",
      "hist.stopped": "Gestoppt",
      "footer.local": "lokal auf 127.0.0.1",
      "footer.esc": "×2 stoppt den Agenten · SSE Echtzeit-Stream",
      "title.normal": "Wingsuit",
      "title.confirm": "⚠ Bestätigung nötig · Wingsuit",
      "kind.session": "Session",
      "kind.config": "Konfig",
      "kind.info": "Info",
      "kind.confirm": "Rückfrage",
      "kind.task": "Auftrag",
      "kind.instant": "Sofort ⚡",
      "kind.draw": "Zeichnung",
      "kind.answer": "Antwort",
      "kind.say": "Gesagt",
      "kind.turn": "Turn",
      "kind.action": "Aktion",
      "kind.gate": "Gate",
      "kind.result": "Ergebnis",
      "kind.warning": "Hinweis",
      "kind.error": "Fehler",
      "kind.log": "Log",
      "kind.finished": "Fertig",
      "badge.command": "Befehl ",
      "badge.preview": "Vorschau",
      "badge.actionLive": "Aktion LIVE",
      "badge.gate": "Gate ",
      "badge.finished": "Fertig",
      "badge.ended": "Beendet",
      "cfg.custom": "Benutzerdefiniert · ",
      "cfg.ready": "bereit",
      "cfg.checkSetup": "Setup prüfen",
      "cfg.uiaOff": "aus",
      "cfg.uiaUnavailable": "nicht verfügbar",
      "cfg.uiaReady": "bereit ✓",
      "cfg.uiaWaiting": "wartet …",
      "cfg.browserTts": "Browser-TTS",
      "cfg.permAuto": "Fully Auto (Standard)",
      "cfg.permOptIn": "Opt-in Abfrage aktiv",
      "cfg.set": "gesetzt ✓",
      "cfg.missing": "fehlt",
      "cfg.found": "gefunden ✓",
      "cfg.lblPlanner": "Planner",
      "cfg.lblPermissions": "Permissions",
      "cfg.lblDecider": "Decider",
      "cfg.lblCoords": "Koordinaten",
      "cfg.lblUia": "Windows UIA",
      "cfg.lblTts": "TTS-Stimme",
      "cfg.lblTtft": "Letzte TTFT",
      "cfg.lblInstant": "Sofortbefehle",
      "cfg.lblApiKey": "API-Key",
      "cfg.lblExe": "freefall.exe",
      "toast.confirmAllowed": "Bestätigung erteilt.",
      "toast.confirmDenied": "Abgelehnt.",
      "toast.noConfirm": "Keine offene Bestätigung.",
      "toast.confirmFailed": "Bestätigung fehlgeschlagen.",
      "toast.loadedToInput": "Auftrag ins Eingabefeld übernommen.",
      "toast.enterTask": "Bitte erst einen Auftrag eingeben oder diktieren.",
      "toast.alreadyRunning": "Es läuft bereits ein Auftrag.",
      "toast.startedLive": "Live-Auftrag gestartet.",
      "toast.startedGuide": "Guide gestartet.",
      "toast.startedDry": "Dry-Run gestartet.",
      "toast.startFailed": "Start fehlgeschlagen.",
      "toast.settingFailed": "Einstellung fehlgeschlagen.",
      "toast.stopRequested": "Stopp angefordert.",
      "toast.noRunningTask": "Kein laufender Auftrag.",
      "toast.stopFailed": "Stopp fehlgeschlagen.",
      "toast.snipPrompt": "Bereich mit der Maus aufziehen …",
      "toast.overlayDisabled": "Overlay ist deaktiviert.",
      "toast.snipFailed": "Snip fehlgeschlagen.",
      "toast.drawingsHidden": "Zeichnungen ausgeblendet.",
      "toast.ttsStopped": "Sprachausgabe gestoppt.",
      "toast.copied": "Antwort kopiert.",
      "toast.copyFailed": "Kopieren nicht möglich.",
      "toast.permOn": "Permission-Abfrage (Opt-in) aktiviert.",
      "toast.permOff": "Fully Auto aktiv – keine Permission-Abfragen (Esc×2 stoppt).",
      "toast.overlayOn": "Agent-Cursor & HUD aktiv.",
      "toast.overlayOff": "Overlay ausgeblendet.",
      "toast.overlayFailed": "Overlay konnte nicht umgeschaltet werden.",
      "toast.modelChanged": "Modell umgestellt.",
      "toast.modelsRefreshed": "Lokale Modelle aktualisiert.",
      "toast.modelsFailed": "Modelle konnten nicht geladen werden.",
      "toast.fastDeciderOn": "Lokal-Decider (<1 ms) aktiv.",
      "toast.fastDeciderOff": "Standard-Decider aktiv.",
      "toast.thinkingOff": "Thinking deaktiviert (Turbo).",
      "toast.thinkingOn": "Thinking aktiviert.",
      "toast.uiaOn": "Windows UIA aktiv.",
      "toast.uiaOff": "Windows UIA deaktiviert.",
      "toast.ttsOn": "Sprachausgabe aktiviert.",
      "toast.ttsOff": "Sprachausgabe deaktiviert.",
      "toast.langSaved": "Sprache gespeichert.",
      "toast.memoryCleared": "Session-Speicher geleert.",
      "toast.logsOpened": "Log-Ordner geöffnet.",
      "toast.logsFailed": "Ordner konnte nicht geöffnet werden.",
    },
  };

  const CHIP_TASKS = {
    en: {
      downloads: "Open Downloads",
      scroll: "Scroll down",
      notepad: "Open Notepad and write Hello World",
      explain: "Briefly explain what is open on my screen and point at it with arrows",
    },
    de: {
      downloads: "Öffne Downloads",
      scroll: "Scroll runter",
      notepad: "Öffne Notepad und schreibe Hallo Welt",
      explain: "Erkläre mir kurz, was auf meinem Bildschirm offen ist und zeige mit Pfeilen darauf",
    },
  };

  function resolveUiLang(cfgLang) {
    const raw = String(cfgLang ?? "").trim().toLowerCase();
    if (raw === "de" || raw === "en") return raw;
    const nav = String((navigator && (navigator.language || (navigator.languages && navigator.languages[0]))) || "").toLowerCase();
    return nav.startsWith("de") ? "de" : "en";
  }

  function t(key) {
    const dict = I18N[activeLang] || I18N.en;
    return Object.prototype.hasOwnProperty.call(dict, key) ? dict[key] : (I18N.en[key] || key);
  }

  function applyLocale(lang, root) {
    const resolved = lang === "de" ? "de" : "en";
    const scope = root || document;
    if (!root) {
      if (resolved === activeLang && localeApplied) return;
      activeLang = resolved;
      localeApplied = true;
      document.documentElement.lang = resolved;
      lastCfgSig = "";
      lastHistorySig = "";
    }
    const dict = I18N[resolved] || I18N.en;
    scope.querySelectorAll("[data-i18n]").forEach((el) => {
      const k = el.getAttribute("data-i18n");
      if (k && Object.prototype.hasOwnProperty.call(dict, k)) el.textContent = dict[k];
    });
    scope.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      const k = el.getAttribute("data-i18n-placeholder");
      if (k && Object.prototype.hasOwnProperty.call(dict, k)) el.setAttribute("placeholder", dict[k]);
    });
    scope.querySelectorAll("[data-i18n-title]").forEach((el) => {
      const k = el.getAttribute("data-i18n-title");
      if (k && Object.prototype.hasOwnProperty.call(dict, k)) el.setAttribute("title", dict[k]);
    });
    scope.querySelectorAll("[data-i18n-aria-label]").forEach((el) => {
      const k = el.getAttribute("data-i18n-aria-label");
      if (k && Object.prototype.hasOwnProperty.call(dict, k)) el.setAttribute("aria-label", dict[k]);
    });
    scope.querySelectorAll("#quickChips .chip[data-chip]").forEach((chip) => {
      const id = chip.getAttribute("data-chip");
      const texts = CHIP_TASKS[resolved] || CHIP_TASKS.en;
      if (id && texts[id]) chip.dataset.text = texts[id];
    });
    if (!root) {
      eventList.querySelectorAll(".event").forEach((row) => {
        const b = row.querySelector(".ev-badge");
        if (b) {
          b.textContent = badgeText({
            kind: row.dataset.kind || "",
            cid: row.dataset.cid || "",
            simulated: row.dataset.simulated === "1",
            decision: row.dataset.decision || "",
            ok: row.dataset.ok === "1",
          });
        }
      });
    }
  }

  // ---------- Helpers ----------
  async function fetchJSON(url, options) {
    const res = await fetch(url, options);
    let data = null;
    try { data = await res.json(); } catch (_) { /* leer */ }
    if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
    return data;
  }

  function postJSON(url, body) {
    return fetchJSON(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  }

  function showToast(message, kind) {
    toast.textContent = message;
    toast.className = "toast show" + (kind ? " " + kind : "");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast.className = "toast"; }, 3400);
  }

  function formatElapsed(ms) {
    const s = Math.max(0, ms) / 1000;
    if (s < 60) {
      const num = s.toFixed(1);
      return (activeLang === "de" ? num.replace(".", ",") : num) + " s";
    }
    const m = Math.floor(s / 60);
    const rest = Math.floor(s % 60).toString().padStart(2, "0");
    return `${m}:${rest} min`;
  }

  function formatClock(epochSeconds) {
    try {
      return new Date(epochSeconds * 1000).toLocaleTimeString(activeLang === "de" ? "de-DE" : "en-US", {
        hour: "2-digit", minute: "2-digit",
      });
    } catch (_) { return ""; }
  }

  function basename(path) {
    if (!path) return "";
    const parts = String(path).split(/[\\/]/);
    return parts[parts.length - 1];
  }

  function shortText(text, max) {
    const t = String(text || "");
    return t.length > max ? t.slice(0, max - 1) + "…" : t;
  }

  function playConfirmChime() {
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      const ctx = new Ctx();
      const now = ctx.currentTime;
      [587.33, 880].forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.value = freq;
        gain.gain.setValueAtTime(0.06, now + idx * 0.11);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.11 + 0.16);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + idx * 0.11);
        osc.stop(now + idx * 0.11 + 0.17);
      });
    } catch (_) { /* Audio blockiert */ }
  }

  function speakText(text) {
    try {
      if (!text || !("speechSynthesis" in window)) return;
      window.speechSynthesis.cancel();
      const utt = new SpeechSynthesisUtterance(text);
      const lang = resolveUiLang(state && state.config && state.config.language);
      utt.lang = lang === "de" ? "de-DE" : "en-US";
      window.speechSynthesis.speak(utt);
    } catch (_) { /* ignore */ }
  }

  // ---------- Status & Steuerung ----------
  function applyStatus(s) {
    const st = s.status;
    const ws = s.worker_status || "offline";
    const mode = s.task ? s.task.mode : "live";
    const needsConfirm = !!(st === "running" && s.confirm && s.confirm.prompt);

    const wMap = {
      ready: [t("worker.ready"), "ready"],
      starting: [t("worker.starting"), "starting"],
      fallback: [t("worker.fallback"), "fallback"],
      offline: [t("worker.offline"), "offline"],
    };
    const [wLabel, wCls] = wMap[ws] || [t("worker.unknown"), "offline"];
    workerPill.className = "worker-pill " + wCls;
    workerText.textContent = wLabel;

    let label = t("status.idle");
    let cls = "idle";
    if (st === "starting") { label = t("status.starting"); cls = "starting"; }
    else if (st === "running" && needsConfirm) { label = t("status.confirm"); cls = "running confirm"; }
    else if (st === "running") {
      if (mode === "dry-run") { label = t("status.dry"); cls = "running dry"; }
      else if (mode === "guide") { label = t("status.guide"); cls = "running guide"; }
      else { label = t("status.live"); cls = "running"; }
    } else if (st === "stopping") { label = t("status.stopping"); cls = "stopping"; }
    statusPill.className = "status-pill " + cls;
    statusText.textContent = label;

    const idle = st === "idle";
    btnLive.disabled = !idle;
    btnGuide.disabled = !idle;
    btnDry.disabled = !idle;
    btnStop.disabled = !(st === "running" || st === "starting");

    const maxTurns = (s.config && s.config.max_turns) || 30;
    modeNote.textContent = "";
    if (st === "idle") {
      const span = document.createElement("span");
      span.textContent = activeLang === "de"
        ? `Bereit · max. ${maxTurns} Turns · Enter = Live · Strg+Enter = Guide`
        : `Ready · max. ${maxTurns} turns · Enter = Live · Ctrl+Enter = Guide`;
      modeNote.appendChild(span);
    } else if (st === "starting") {
      modeNote.textContent = t("mode.starting");
    } else if (st === "stopping") {
      modeNote.textContent = t("mode.stopping");
    } else if (st === "running") {
      if (needsConfirm) {
        const strong = document.createElement("strong");
        strong.textContent = t("mode.confirm");
        modeNote.appendChild(strong);
      } else {
        const strong = document.createElement("strong");
        strong.textContent = mode === "dry-run" ? "DRY-RUN" : mode === "guide" ? "GUIDE" : "LIVE";
        const span = document.createElement("span");
        span.className = "elapsed-live";
        span.textContent = formatElapsed(elapsedBaseMs);
        modeNote.append(strong, document.createTextNode(t("mode.runningSuffix")), span);
      }
    }

    taskMeta.textContent = "";
    if (s.task) {
      const tag = document.createElement("span");
      tag.className = "mode-tag " + (s.task.mode === "live" ? "live" : s.task.mode === "guide" ? "guide" : "dry");
      tag.textContent = s.task.mode === "live" ? "LIVE" : s.task.mode === "guide" ? "GUIDE" : "DRY-RUN";
      const txt = document.createElement("span");
      txt.textContent = " " + shortText(s.task.text, 70) + " ";
      const tm = document.createElement("span");
      tm.className = "elapsed-live";
      tm.textContent = formatElapsed(elapsedBaseMs);
      taskMeta.append(tag, txt, tm);
    }
  }

  function applyConfirm(s) {
    const visible = !!(s && s.status === "running" && s.confirm && s.confirm.prompt);
    const prompt = visible ? String(s.confirm.prompt) : "";
    confirmPanel.hidden = !visible;
    if (visible) {
      if (confirmPrompt.textContent !== prompt) confirmPrompt.textContent = prompt;
      btnConfirmAllow.disabled = confirmSending;
      btnConfirmDeny.disabled = confirmSending;
      if (!wasConfirmVisible) playConfirmChime();
    }
    wasConfirmVisible = visible;
    const title = visible ? t("title.confirm") : t("title.normal");
    if (document.title !== title) document.title = title;
  }

  function applyAnswer(s) {
    const ans = String((s && s.last_answer) || "").trim();
    if (!ans) {
      answerCard.hidden = true;
      lastAnswerShown = "";
      return;
    }
    if (ans !== lastAnswerShown) {
      lastAnswerShown = ans;
      answerBody.textContent = ans;
      answerCard.hidden = false;
      if (s && s.config && s.config.tts_enabled && !s.config.native_tts) speakText(ans);
    }
  }

  async function answerConfirm(allow) {
    if (confirmSending) return;
    confirmSending = true;
    btnConfirmAllow.disabled = true;
    btnConfirmDeny.disabled = true;
    try {
      const res = await postJSON("/api/confirm", { allow: !!allow });
      showToast(res && res.sent ? (allow ? t("toast.confirmAllowed") : t("toast.confirmDenied")) : t("toast.noConfirm"), res && res.sent ? "ok" : "error");
      fetchStateOnce();
    } catch (err) {
      showToast(err.message || t("toast.confirmFailed"), "error");
    } finally {
      confirmSending = false;
      btnConfirmAllow.disabled = false;
      btnConfirmDeny.disabled = false;
    }
  }

  // ---------- Events ----------
  function matchesFilter(ev) {
    if (activeFilter === "all") return true;
    if (activeFilter === "actions") return ["instant", "command", "action", "result"].includes(ev.kind);
    if (activeFilter === "draw") return ["draw", "answer", "say"].includes(ev.kind);
    if (activeFilter === "errors") return ["error", "warning", "confirm"].includes(ev.kind) || (ev.kind === "finished" && !ev.ok);
    return true;
  }

  function applyFilterToList() {
    eventList.querySelectorAll(".event").forEach((row) => {
      const kind = row.dataset.kind || "";
      const ok = row.dataset.ok === "1";
      row.hidden = !matchesFilter({ kind, ok });
    });
  }

  function badgeText(ev) {
    if (ev.kind === "command") return t("badge.command") + (ev.cid || "");
    if (ev.kind === "action") return ev.simulated ? t("badge.preview") : t("badge.actionLive");
    if (ev.kind === "gate") return t("badge.gate") + (ev.decision || "");
    if (ev.kind === "finished") return ev.ok ? t("badge.finished") : t("badge.ended");
    const key = "kind." + ev.kind;
    const tr = t(key);
    return tr === key ? ev.kind : tr;
  }

  function renderEvent(ev) {
    const row = document.createElement("div");
    row.className = "event kind-" + ev.kind;
    row.dataset.kind = ev.kind;
    row.dataset.ok = ev.ok === false ? "0" : "1";
    if (ev.cid != null) row.dataset.cid = String(ev.cid);
    if (ev.simulated) row.dataset.simulated = "1";
    if (ev.decision) row.dataset.decision = String(ev.decision);
    row.hidden = !matchesFilter(ev);
    if (ev.kind === "action" && ev.simulated) row.classList.add("simulated");
    if (ev.kind === "gate") row.classList.add("gate-" + (ev.decision || "unknown"));
    if (ev.kind === "result" && !["done", "verified", "asked"].includes(ev.status)) row.classList.add("result-bad");
    if (ev.kind === "finished" && ev.ok === false) row.classList.add(ev.stopped ? "stopped" : "bad");

    const tEl = document.createElement("span");
    tEl.className = "ev-t";
    const secs = Number(ev.t || 0);
    tEl.textContent = (secs < 100 ? secs.toFixed(2) : secs.toFixed(0)) + "s";

    const badge = document.createElement("span");
    badge.className = "ev-badge";
    badge.textContent = badgeText(ev);

    const body = document.createElement("div");
    body.className = "ev-body";

    if (ev.kind === "command") {
      const code = document.createElement("span");
      code.className = "mono";
      code.textContent = ev.command || ev.text || "";
      body.appendChild(code);
    } else if (ev.kind === "action") {
      if (ev.label) {
        const chip = document.createElement("span");
        chip.className = "ev-label";
        chip.textContent = ev.label;
        body.appendChild(chip);
      }
      const raw = String(ev.raw || ev.text || "");
      const code = document.createElement("span");
      code.className = ev.label ? "raw" : "mono";
      code.textContent = ev.label ? shortText(raw, 320) : raw;
      if (ev.label) code.title = raw;
      body.appendChild(code);
    } else {
      body.textContent = ev.text || "";
    }

    row.append(tEl, badge, body);
    return row;
  }

  function ensureEmptyState() {
    if (!eventList.querySelector(".empty") && emptyTemplate) {
      const clone = emptyTemplate.cloneNode(true);
      applyLocale(activeLang, clone);
      eventList.appendChild(clone);
    }
  }

  function applyEvents(s) {
    const taskId = s.task ? s.task.id : null;
    if (taskId !== lastTaskId) {
      lastTaskId = taskId;
      lastEventId = 0;
      eventList.textContent = "";
      if (!taskId) ensureEmptyState();
    }
    const events = Array.isArray(s.events) ? s.events : [];
    if (!events.length) {
      if (!eventList.querySelector(".event")) ensureEmptyState();
      return;
    }
    const fresh = events.filter((ev) => Number(ev.id) > lastEventId);
    if (!fresh.length) return;
    const empty = eventList.querySelector(".empty");
    if (empty) empty.remove();
    for (const ev of fresh) {
      eventList.appendChild(renderEvent(ev));
      lastEventId = Math.max(lastEventId, Number(ev.id) || 0);
    }
    if (autoScroll.checked) eventList.scrollTop = eventList.scrollHeight;
  }

  // ---------- Konfiguration, Modelle & Verlauf ----------
  function applyConfig(s) {
    const cfg = s.config || {};
    const stats = s.stats || {};
    const sig = JSON.stringify({ cfg, stats, lang: activeLang });
    if (sig === lastCfgSig) return;
    lastCfgSig = sig;

    // Modell-Dropdown aktualisieren
    const presets = Array.isArray(cfg.provider_presets) ? cfg.provider_presets : [];
    const currentOverride = String(cfg.provider_override || "");
    modelSelect.textContent = "";
    let hasCurrent = false;
    for (const p of presets) {
      const opt = document.createElement("option");
      opt.value = p.spec;
      opt.textContent = p.label;
      if (p.spec === currentOverride) hasCurrent = true;
      modelSelect.appendChild(opt);
    }
    if (currentOverride && !hasCurrent) {
      const opt = document.createElement("option");
      opt.value = currentOverride;
      opt.textContent = t("cfg.custom") + currentOverride;
      modelSelect.appendChild(opt);
    }
    modelSelect.value = currentOverride;
    const activePreset = presets.find((p) => p.spec === currentOverride);
    const activeLabel = activeLang === "de" ? "Aktiv: " : "Active: ";
    modelHint.textContent = activePreset ? activePreset.note : `${activeLabel}${cfg.effective_provider || cfg.provider}`;

    // Controls synchronisieren
    const bypassActive = cfg.bypass_permissions !== false;
    if (confirmOptInToggle && confirmOptInToggle.checked !== !bypassActive) {
      confirmOptInToggle.checked = !bypassActive;
    }
    if (fastDeciderToggle.checked !== !!cfg.fast_decider) fastDeciderToggle.checked = !!cfg.fast_decider;
    if (disableThinkingToggle.checked !== !!cfg.disable_thinking) disableThinkingToggle.checked = !!cfg.disable_thinking;
    if (uiaToggle && uiaToggle.checked !== !!cfg.uia_enabled) uiaToggle.checked = !!cfg.uia_enabled;
    if (ttsToggle.checked !== !!cfg.tts_enabled) ttsToggle.checked = !!cfg.tts_enabled;
    if (langSelect.value !== String(cfg.language || "")) langSelect.value = String(cfg.language || "");
    if (document.activeElement !== maxTurnsInput && Number(maxTurnsInput.value) !== Number(cfg.max_turns || 30)) {
      maxTurnsInput.value = String(cfg.max_turns || 30);
    }

    cfgBadge.textContent = cfg.freefall_exe_ok ? t("cfg.ready") : t("cfg.checkSetup");
    configList.textContent = "";
    const ttftText = stats.last_ttft_ms != null ? `${stats.last_ttft_ms} ms` : "–";
    const totalText = stats.last_total_ms != null ? `${stats.last_total_ms} ms` : "–";
    const uiaText = !cfg.uia_enabled
      ? t("cfg.uiaOff")
      : cfg.uia_available === false
        ? t("cfg.uiaUnavailable")
        : stats.last_elements_count != null
          ? (activeLang === "de" ? `aktiv (${stats.last_elements_count} Elemente)` : `active (${stats.last_elements_count} elements)`)
          : cfg.uia_available
            ? t("cfg.uiaReady")
            : t("cfg.uiaWaiting");
    const ttsText = cfg.tts_voice ? cfg.tts_voice.replace("Microsoft ", "").replace(" - German (Germany)", " (OneCore)") : t("cfg.browserTts");
    const totalLabel = activeLang === "de" ? `Gesamt: ${totalText}` : `Total: ${totalText}`;
    const rows = [
      [t("cfg.lblPlanner"), cfg.effective_provider || cfg.provider, true],
      [t("cfg.lblPermissions"), bypassActive ? t("cfg.permAuto") : t("cfg.permOptIn"), false, bypassActive ? "ok" : "warn"],
      [t("cfg.lblDecider"), cfg.decider, true],
      [t("cfg.lblCoords"), cfg.coordinate_space, true],
      [t("cfg.lblUia"), uiaText, false, cfg.uia_enabled && cfg.uia_available ? "ok" : ""],
      [t("cfg.lblTts"), ttsText, false],
      [t("cfg.lblTtft"), `${ttftText} (${totalLabel})`, true],
      [t("cfg.lblInstant"), `${stats.instant_count || 0}× (<5 ms)`, false],
      [t("cfg.lblApiKey"), cfg.nim_key_ready ? t("cfg.set") : t("cfg.missing"), false, cfg.nim_key_ready ? "ok" : "bad"],
      [t("cfg.lblExe"), cfg.freefall_exe_ok ? t("cfg.found") : t("cfg.missing"), false, cfg.freefall_exe_ok ? "ok" : "bad"],
    ];
    for (const [label, value, mono, cls] of rows) {
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = String(value == null ? "" : value);
      if (mono) dd.style.fontFamily = "var(--mono)";
      if (cls) dd.className = cls;
      configList.append(dt, dd);
    }
  }

  function applyHistory(s) {
    const items = Array.isArray(s.history) ? s.history : [];
    const sig = JSON.stringify({ items, lang: activeLang });
    if (sig === lastHistorySig) return;
    lastHistorySig = sig;
    historyList.textContent = "";
    if (!items.length) {
      const div = document.createElement("div");
      div.className = "muted small";
      div.textContent = t("hist.empty");
      historyList.appendChild(div);
      return;
    }
    for (const item of items) {
      const row = document.createElement("div");
      row.className = "hist-item";
      row.title = t("hist.rowTitle");

      const top = document.createElement("div");
      top.className = "hist-top";
      const tag = document.createElement("span");
      tag.className = "mode-tag " + (item.mode === "live" ? "live" : item.mode === "guide" ? "guide" : "dry");
      tag.textContent = item.mode === "live" ? "Live" : item.mode === "guide" ? "Guide" : "Dry";
      const tm = document.createElement("span");
      tm.textContent = formatClock(item.started_at);
      const dot = document.createElement("span");
      dot.className = "hist-dot" + (item.ok ? "" : " bad");
      top.append(tag, tm, dot);

      const text = document.createElement("div");
      text.className = "hist-text";
      text.textContent = item.text || "";

      const meta = document.createElement("div");
      meta.className = "hist-meta";
      const dur = document.createElement("span");
      const secs = (Number(item.finished_at || 0) - Number(item.started_at || 0));
      dur.textContent = (item.instant ? "⚡ " : "") + formatElapsed(secs * 1000);
      meta.appendChild(dur);
      if (item.exit_code !== 0) {
        const code = document.createElement("span");
        code.textContent = item.stopped ? t("hist.stopped") : "Exit " + item.exit_code;
        meta.appendChild(code);
      }
      if (item.log_file) {
        const log = document.createElement("span");
        log.textContent = basename(item.log_file);
        log.title = item.log_file;
        meta.appendChild(log);
      }
      row.append(top, text, meta);
      row.addEventListener("click", () => {
        taskInput.value = item.text || "";
        taskInput.focus();
        showToast(t("toast.loadedToInput"));
      });
      historyList.appendChild(row);
    }
  }

  // ---------- State anwenden ----------
  function applyState(s) {
    state = s;
    failCount = 0;
    applyLocale(resolveUiLang(s && s.config && s.config.language));
    if (s.task) {
      elapsedBaseMs = Number(s.task.elapsed_ms) || 0;
      elapsedStamp = performance.now();
    } else {
      elapsedBaseMs = 0;
      elapsedStamp = performance.now();
    }
    applyStatus(s);
    applyEvents(s);
    applyConfig(s);
    applyHistory(s);
    applyConfirm(s);
    applyAnswer(s);

    if (s.input_rev !== lastInputRev) {
      const initialLoad = lastInputRev === null;
      lastInputRev = s.input_rev;
      if (!initialLoad && typeof s.pending_input === "string" && s.pending_input && document.activeElement !== taskInput) {
        taskInput.value = s.pending_input;
      }
    }
    if (overlayToggle.checked !== !!s.overlay_enabled) {
      overlayToggle.checked = !!s.overlay_enabled;
    }
  }

  function showOffline() {
    statusPill.className = "status-pill offline";
    statusText.textContent = t("status.offline");
    btnLive.disabled = true;
    btnGuide.disabled = true;
    btnDry.disabled = true;
    btnStop.disabled = true;
  }

  // ---------- SSE + Polling Fallback ----------
  async function fetchStateOnce() {
    if (pollBusy) return;
    pollBusy = true;
    try {
      const s = await fetchJSON("/api/state");
      applyState(s);
    } catch (_) {
      failCount += 1;
      if (failCount >= 3) showOffline();
    } finally {
      pollBusy = false;
    }
  }

  function startFallbackPolling() {
    if (pollTimer) return;
    pollTimer = setInterval(fetchStateOnce, 600);
  }

  function stopFallbackPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function connectSSE() {
    if (typeof EventSource === "undefined") {
      fetchStateOnce();
      startFallbackPolling();
      return;
    }
    try {
      sseSource = new EventSource("/api/events");
      sseSource.addEventListener("state", (ev) => {
        stopFallbackPolling();
        try {
          applyState(JSON.parse(ev.data));
        } catch (_) { /* ignore */ }
      });
      sseSource.addEventListener("error", () => {
        failCount += 1;
        if (failCount >= 3) showOffline();
        startFallbackPolling();
      });
    } catch (_) {
      fetchStateOnce();
      startFallbackPolling();
    }
  }

  // ---------- Aktionen ----------
  async function startTask(mode) {
    const text = taskInput.value.trim();
    if (!text) {
      showToast(t("toast.enterTask"), "error");
      taskInput.focus();
      return;
    }
    if (state && state.status !== "idle") {
      showToast(t("toast.alreadyRunning"), "error");
      return;
    }
    try {
      await postJSON("/api/task", { text, mode });
      const msg = mode === "live" ? t("toast.startedLive") : mode === "guide" ? t("toast.startedGuide") : t("toast.startedDry");
      showToast(msg, "ok");
      fetchStateOnce();
    } catch (err) {
      showToast(err.message || t("toast.startFailed"), "error");
    }
  }

  async function savePatch(patch, okMsg) {
    try {
      await postJSON("/api/settings", patch);
      if (okMsg) showToast(okMsg, "ok");
      fetchStateOnce();
    } catch (err) {
      showToast(err.message || t("toast.settingFailed"), "error");
    }
  }

  btnLive.addEventListener("click", () => startTask("live"));
  btnGuide.addEventListener("click", () => startTask("guide"));
  btnDry.addEventListener("click", () => startTask("dry-run"));
  btnConfirmAllow.addEventListener("click", () => answerConfirm(true));
  btnConfirmDeny.addEventListener("click", () => answerConfirm(false));

  btnStop.addEventListener("click", async () => {
    try {
      const res = await postJSON("/api/stop", {});
      showToast(res.stopping ? t("toast.stopRequested") : t("toast.noRunningTask"), "ok");
    } catch (err) {
      showToast(err.message || t("toast.stopFailed"), "error");
    }
  });

  if (btnSnip) {
    btnSnip.addEventListener("click", async () => {
      try {
        const res = await postJSON("/api/snip", {});
        showToast(res && res.started ? t("toast.snipPrompt") : t("toast.overlayDisabled"), res && res.started ? "ok" : "error");
      } catch (err) {
        showToast(err.message || t("toast.snipFailed"), "error");
      }
    });
  }

  btnClearDraw.addEventListener("click", async () => {
    await postJSON("/api/clear-drawings", {});
    showToast(t("toast.drawingsHidden"), "ok");
  });

  if (btnSpeakAnswer) {
    btnSpeakAnswer.addEventListener("click", async () => {
      const text = (answerBody.textContent || "").trim();
      if (!text) return;
      if (state && state.config && state.config.native_tts) {
        await postJSON("/api/tts-speak", { text });
      } else {
        speakText(text);
      }
    });
  }
  if (btnMuteAnswer) {
    btnMuteAnswer.addEventListener("click", async () => {
      try { if ("speechSynthesis" in window) window.speechSynthesis.cancel(); } catch (_) {}
      await postJSON("/api/tts-stop", {});
      showToast(t("toast.ttsStopped"), "ok");
    });
  }

  btnCopyAnswer.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(answerBody.textContent || "");
      showToast(t("toast.copied"), "ok");
    } catch (_) {
      showToast(t("toast.copyFailed"), "error");
    }
  });
  btnCloseAnswer.addEventListener("click", () => { answerCard.hidden = true; });

  taskInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      startTask(e.ctrlKey || e.metaKey ? "guide" : "live");
    }
  });

  document.querySelectorAll("#quickChips .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      taskInput.value = chip.dataset.text || "";
      taskInput.focus();
    });
  });

  document.querySelectorAll("#eventFilters .fpill").forEach((pill) => {
    pill.addEventListener("click", () => {
      activeFilter = pill.dataset.filter || "all";
      document.querySelectorAll("#eventFilters .fpill").forEach((p) => p.classList.toggle("active", p === pill));
      applyFilterToList();
    });
  });

  if (confirmOptInToggle) {
    confirmOptInToggle.addEventListener("change", () => {
      const optIn = confirmOptInToggle.checked;
      savePatch(
        { bypass_permissions: !optIn },
        optIn ? t("toast.permOn") : t("toast.permOff")
      );
    });
  }

  overlayToggle.addEventListener("change", async () => {
    const enabled = overlayToggle.checked;
    try {
      await postJSON("/api/overlay", { enabled });
      showToast(enabled ? t("toast.overlayOn") : t("toast.overlayOff"), "ok");
    } catch (err) {
      overlayToggle.checked = !enabled;
      showToast(err.message || t("toast.overlayFailed"), "error");
    }
  });

  modelSelect.addEventListener("change", () => {
    savePatch({ provider_override: modelSelect.value }, t("toast.modelChanged"));
  });
  btnRefreshModels.addEventListener("click", async () => {
    try {
      await fetchJSON("/api/models");
      fetchStateOnce();
      showToast(t("toast.modelsRefreshed"), "ok");
    } catch (err) {
      showToast(err.message || t("toast.modelsFailed"), "error");
    }
  });

  fastDeciderToggle.addEventListener("change", () => {
    savePatch({ fast_decider: fastDeciderToggle.checked }, fastDeciderToggle.checked ? t("toast.fastDeciderOn") : t("toast.fastDeciderOff"));
  });
  disableThinkingToggle.addEventListener("change", () => {
    savePatch({ disable_thinking: disableThinkingToggle.checked }, disableThinkingToggle.checked ? t("toast.thinkingOff") : t("toast.thinkingOn"));
  });
  if (uiaToggle) {
    uiaToggle.addEventListener("change", () => {
      savePatch({ uia_enabled: uiaToggle.checked }, uiaToggle.checked ? t("toast.uiaOn") : t("toast.uiaOff"));
    });
  }
  ttsToggle.addEventListener("change", () => {
    savePatch({ tts_enabled: ttsToggle.checked }, ttsToggle.checked ? t("toast.ttsOn") : t("toast.ttsOff"));
  });
  langSelect.addEventListener("change", () => {
    const chosen = langSelect.value;
    applyLocale(resolveUiLang(chosen));
    if (state) {
      applyStatus(state);
      applyConfig(state);
      applyHistory(state);
      applyConfirm(state);
    }
    savePatch({ language: chosen }, t("toast.langSaved"));
  });
  maxTurnsInput.addEventListener("change", () => {
    const val = Math.max(1, Math.min(60, Number(maxTurnsInput.value) || 30));
    maxTurnsInput.value = String(val);
    const msg = activeLang === "de" ? `Max. ${val} Turns gespeichert.` : `Max. ${val} turns saved.`;
    savePatch({ max_turns: val }, msg);
  });
  btnClearMemory.addEventListener("click", async () => {
    await postJSON("/api/clear-memory", {});
    showToast(t("toast.memoryCleared"), "ok");
  });

  btnOpenRuns.addEventListener("click", async () => {
    try {
      await postJSON("/api/open-runs", {});
      showToast(t("toast.logsOpened"), "ok");
    } catch (err) {
      showToast(err.message || t("toast.logsFailed"), "error");
    }
  });

  setInterval(() => {
    if (!state || !state.task) return;
    if (!["starting", "running", "stopping"].includes(state.status)) return;
    const ms = elapsedBaseMs + (performance.now() - elapsedStamp);
    document.querySelectorAll(".elapsed-live").forEach((el) => {
      el.textContent = formatElapsed(ms);
    });
  }, 100);

  applyLocale("en");
  connectSSE();
})();
