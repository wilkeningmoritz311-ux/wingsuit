/* Freefall Desktop – Skydive UI (SSE Echtzeit, 0-EUR Modell-Switcher, Guide-Modus) */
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
    if (s < 60) return s.toFixed(1).replace(".", ",") + " s";
    const m = Math.floor(s / 60);
    const rest = Math.floor(s % 60).toString().padStart(2, "0");
    return `${m}:${rest} min`;
  }

  function formatClock(epochSeconds) {
    try {
      return new Date(epochSeconds * 1000).toLocaleTimeString("de-DE", {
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
      const lang = (state && state.config && state.config.language) || "de";
      utt.lang = lang === "en" ? "en-US" : "de-DE";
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
      ready: ["Warm · Bereit", "ready"],
      starting: ["Worker wärmt vor …", "starting"],
      fallback: ["Fallback-Modus", "fallback"],
      offline: ["Worker offline", "offline"],
    };
    const [wLabel, wCls] = wMap[ws] || ["Worker unbekannt", "offline"];
    workerPill.className = "worker-pill " + wCls;
    workerText.textContent = wLabel;

    let label = "Bereit";
    let cls = "idle";
    if (st === "starting") { label = "Startet …"; cls = "starting"; }
    else if (st === "running" && needsConfirm) { label = "Bestätigung nötig"; cls = "running confirm"; }
    else if (st === "running") {
      if (mode === "dry-run") { label = "Läuft · Dry-Run"; cls = "running dry"; }
      else if (mode === "guide") { label = "Läuft · GUIDE"; cls = "running guide"; }
      else { label = "Läuft · LIVE"; cls = "running"; }
    } else if (st === "stopping") { label = "Stoppt …"; cls = "stopping"; }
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
      span.textContent = `Bereit · max. ${maxTurns} Turns · Enter = Live · Strg+Enter = Guide`;
      modeNote.appendChild(span);
    } else if (st === "starting") {
      modeNote.textContent = "Auftrag startet …";
    } else if (st === "stopping") {
      modeNote.textContent = "Stopp angefordert – warte auf Freigabe …";
    } else if (st === "running") {
      if (needsConfirm) {
        const strong = document.createElement("strong");
        strong.textContent = "Wartet auf deine Bestätigung";
        modeNote.appendChild(strong);
      } else {
        const strong = document.createElement("strong");
        strong.textContent = mode === "dry-run" ? "DRY-RUN" : mode === "guide" ? "GUIDE" : "LIVE";
        const span = document.createElement("span");
        span.className = "elapsed-live";
        span.textContent = formatElapsed(elapsedBaseMs);
        modeNote.append(strong, document.createTextNode(" läuft · "), span);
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
    const title = visible ? "⚠ Bestätigung nötig · Freefall Desktop" : "Freefall Desktop";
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
      showToast(res && res.sent ? (allow ? "Bestätigung erteilt." : "Abgelehnt.") : "Keine offene Bestätigung.", res && res.sent ? "ok" : "error");
      fetchStateOnce();
    } catch (err) {
      showToast(err.message || "Bestätigung fehlgeschlagen.", "error");
    } finally {
      confirmSending = false;
      btnConfirmAllow.disabled = false;
      btnConfirmDeny.disabled = false;
    }
  }

  // ---------- Events ----------
  const KIND_LABELS = {
    session: "Session",
    config: "Konfig",
    info: "Info",
    confirm: "Rückfrage",
    task: "Auftrag",
    instant: "Sofort ⚡",
    draw: "Zeichnung",
    answer: "Antwort",
    say: "Gesagt",
    turn: "Turn",
    action: "Aktion",
    gate: "Gate",
    result: "Ergebnis",
    warning: "Hinweis",
    error: "Fehler",
    log: "Log",
    finished: "Fertig",
  };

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
    if (ev.kind === "command") return "Befehl " + (ev.cid || "");
    if (ev.kind === "action") return ev.simulated ? "Vorschau" : "Aktion LIVE";
    if (ev.kind === "gate") return "Gate " + (ev.decision || "");
    if (ev.kind === "finished") return ev.ok ? "Fertig" : "Beendet";
    return KIND_LABELS[ev.kind] || ev.kind;
  }

  function renderEvent(ev) {
    const row = document.createElement("div");
    row.className = "event kind-" + ev.kind;
    row.dataset.kind = ev.kind;
    row.dataset.ok = ev.ok === false ? "0" : "1";
    row.hidden = !matchesFilter(ev);
    if (ev.kind === "action" && ev.simulated) row.classList.add("simulated");
    if (ev.kind === "gate") row.classList.add("gate-" + (ev.decision || "unknown"));
    if (ev.kind === "result" && !["done", "verified", "asked"].includes(ev.status)) row.classList.add("result-bad");
    if (ev.kind === "finished" && ev.ok === false) row.classList.add(ev.stopped ? "stopped" : "bad");

    const t = document.createElement("span");
    t.className = "ev-t";
    const secs = Number(ev.t || 0);
    t.textContent = (secs < 100 ? secs.toFixed(2) : secs.toFixed(0)) + "s";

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

    row.append(t, badge, body);
    return row;
  }

  function ensureEmptyState() {
    if (!eventList.querySelector(".empty") && emptyTemplate) {
      eventList.appendChild(emptyTemplate.cloneNode(true));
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
    const sig = JSON.stringify({ cfg, stats });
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
      opt.textContent = "Benutzerdefiniert · " + currentOverride;
      modelSelect.appendChild(opt);
    }
    modelSelect.value = currentOverride;
    const activePreset = presets.find((p) => p.spec === currentOverride);
    modelHint.textContent = activePreset ? activePreset.note : `Aktiv: ${cfg.effective_provider || cfg.provider}`;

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

    cfgBadge.textContent = cfg.freefall_exe_ok ? "bereit" : "Setup prüfen";
    configList.textContent = "";
    const ttftText = stats.last_ttft_ms != null ? `${stats.last_ttft_ms} ms` : "–";
    const totalText = stats.last_total_ms != null ? `${stats.last_total_ms} ms` : "–";
    const uiaText = !cfg.uia_enabled
      ? "aus"
      : cfg.uia_available === false
        ? "nicht verfügbar"
        : stats.last_elements_count != null
          ? `aktiv (${stats.last_elements_count} Elemente)`
          : cfg.uia_available
            ? "bereit ✓"
            : "wartet …";
    const ttsText = cfg.tts_voice ? cfg.tts_voice.replace("Microsoft ", "").replace(" - German (Germany)", " (OneCore)") : "Browser-TTS";
    const rows = [
      ["Planner", cfg.effective_provider || cfg.provider, true],
      ["Permissions", bypassActive ? "Fully Auto (Standard)" : "Opt-in Abfrage aktiv", false, bypassActive ? "ok" : "warn"],
      ["Decider", cfg.decider, true],
      ["Koordinaten", cfg.coordinate_space, true],
      ["Windows UIA", uiaText, false, cfg.uia_enabled && cfg.uia_available ? "ok" : ""],
      ["TTS-Stimme", ttsText, false],
      ["Letzte TTFT", `${ttftText} (Gesamt: ${totalText})`, true],
      ["Sofortbefehle", `${stats.instant_count || 0}× (<5 ms)`, false],
      ["NIM-Key", cfg.nim_key_ready ? "gesetzt ✓" : "fehlt", false, cfg.nim_key_ready ? "ok" : "bad"],
      ["freefall.exe", cfg.freefall_exe_ok ? "gefunden ✓" : "fehlt", false, cfg.freefall_exe_ok ? "ok" : "bad"],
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
    const sig = JSON.stringify(items);
    if (sig === lastHistorySig) return;
    lastHistorySig = sig;
    historyList.textContent = "";
    if (!items.length) {
      const div = document.createElement("div");
      div.className = "muted small";
      div.textContent = "Noch keine Läufe.";
      historyList.appendChild(div);
      return;
    }
    for (const item of items) {
      const row = document.createElement("div");
      row.className = "hist-item";
      row.title = "Klicken, um den Auftrag ins Eingabefeld zu übernehmen";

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
        code.textContent = item.stopped ? "Gestoppt" : "Exit " + item.exit_code;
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
        showToast("Auftrag ins Eingabefeld übernommen.");
      });
      historyList.appendChild(row);
    }
  }

  // ---------- State anwenden ----------
  function applyState(s) {
    state = s;
    failCount = 0;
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
    statusText.textContent = "Keine Verbindung";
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
      showToast("Bitte erst einen Auftrag eingeben oder diktieren.", "error");
      taskInput.focus();
      return;
    }
    if (state && state.status !== "idle") {
      showToast("Es läuft bereits ein Auftrag.", "error");
      return;
    }
    try {
      await postJSON("/api/task", { text, mode });
      const msg = mode === "live" ? "Live-Auftrag gestartet." : mode === "guide" ? "Guide gestartet." : "Dry-Run gestartet.";
      showToast(msg, "ok");
      fetchStateOnce();
    } catch (err) {
      showToast(err.message || "Start fehlgeschlagen.", "error");
    }
  }

  async function savePatch(patch, okMsg) {
    try {
      await postJSON("/api/settings", patch);
      if (okMsg) showToast(okMsg, "ok");
      fetchStateOnce();
    } catch (err) {
      showToast(err.message || "Einstellung fehlgeschlagen.", "error");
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
      showToast(res.stopping ? "Stopp angefordert." : "Kein laufender Auftrag.", "ok");
    } catch (err) {
      showToast(err.message || "Stopp fehlgeschlagen.", "error");
    }
  });

  if (btnSnip) {
    btnSnip.addEventListener("click", async () => {
      try {
        const res = await postJSON("/api/snip", {});
        showToast(res && res.started ? "Bereich mit der Maus aufziehen …" : "Overlay ist deaktiviert.", res && res.started ? "ok" : "error");
      } catch (err) {
        showToast(err.message || "Snip fehlgeschlagen.", "error");
      }
    });
  }

  btnClearDraw.addEventListener("click", async () => {
    await postJSON("/api/clear-drawings", {});
    showToast("Zeichnungen ausgeblendet.", "ok");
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
      showToast("Sprachausgabe gestoppt.", "ok");
    });
  }

  btnCopyAnswer.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(answerBody.textContent || "");
      showToast("Antwort kopiert.", "ok");
    } catch (_) {
      showToast("Kopieren nicht möglich.", "error");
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
        optIn
          ? "Permission-Abfrage (Opt-in) aktiviert."
          : "Fully Auto aktiv – keine Permission-Abfragen (Esc×2 stoppt)."
      );
    });
  }

  overlayToggle.addEventListener("change", async () => {
    const enabled = overlayToggle.checked;
    try {
      await postJSON("/api/overlay", { enabled });
      showToast(enabled ? "Agent-Cursor & HUD aktiv." : "Overlay ausgeblendet.", "ok");
    } catch (err) {
      overlayToggle.checked = !enabled;
      showToast(err.message || "Overlay konnte nicht umgeschaltet werden.", "error");
    }
  });

  modelSelect.addEventListener("change", () => {
    savePatch({ provider_override: modelSelect.value }, "Modell umgestellt.");
  });
  btnRefreshModels.addEventListener("click", async () => {
    try {
      await fetchJSON("/api/models");
      fetchStateOnce();
      showToast("Lokale Modelle aktualisiert.", "ok");
    } catch (err) {
      showToast(err.message || "Modelle konnten nicht geladen werden.", "error");
    }
  });

  fastDeciderToggle.addEventListener("change", () => {
    savePatch({ fast_decider: fastDeciderToggle.checked }, fastDeciderToggle.checked ? "Lokal-Decider (<1 ms) aktiv." : "Standard-Decider aktiv.");
  });
  disableThinkingToggle.addEventListener("change", () => {
    savePatch({ disable_thinking: disableThinkingToggle.checked }, disableThinkingToggle.checked ? "Thinking deaktiviert (Turbo)." : "Thinking aktiviert.");
  });
  if (uiaToggle) {
    uiaToggle.addEventListener("change", () => {
      savePatch({ uia_enabled: uiaToggle.checked }, uiaToggle.checked ? "Windows UIA aktiv." : "Windows UIA deaktiviert.");
    });
  }
  ttsToggle.addEventListener("change", () => {
    savePatch({ tts_enabled: ttsToggle.checked }, ttsToggle.checked ? "Sprachausgabe aktiviert." : "Sprachausgabe deaktiviert.");
  });
  langSelect.addEventListener("change", () => {
    savePatch({ language: langSelect.value }, "Sprache gespeichert.");
  });
  maxTurnsInput.addEventListener("change", () => {
    const val = Math.max(1, Math.min(60, Number(maxTurnsInput.value) || 30));
    maxTurnsInput.value = String(val);
    savePatch({ max_turns: val }, `Max. ${val} Turns gespeichert.`);
  });
  btnClearMemory.addEventListener("click", async () => {
    await postJSON("/api/clear-memory", {});
    showToast("Session-Speicher geleert.", "ok");
  });

  btnOpenRuns.addEventListener("click", async () => {
    try {
      await postJSON("/api/open-runs", {});
      showToast("Log-Ordner geöffnet.", "ok");
    } catch (err) {
      showToast(err.message || "Ordner konnte nicht geöffnet werden.", "error");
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

  connectSSE();
})();
