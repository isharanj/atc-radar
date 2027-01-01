/* web/js/app.js: connects the page controls, the traffic and the radar.
 *
 * Traffic is the simulated world (sim.js) or the live feed (live.js).
 * Flow: every animation frame advances the traffic, then draws it. Every 0.5 s,
 * and straight after any instruction, runConflictEngine() checks for conflicts
 * (conflict.js) and updates the cards and the log. Typed and spoken commands come
 * from command.js.
 *
 * All text reaches the page through textContent, never as HTML (NFR-SEC-05).
 */
"use strict";
(function () {
  const C = ATC.config;
  const geo = ATC.geo;
  const $ = (id) => document.getElementById(id);

  // ---- Settings (FR-RAD-13) ----------------------------------------------

  /** Read saved settings, ignoring anything missing or no longer valid. */
  function loadSettings() {
    const s = { ...C.DEFAULTS, sep: { ...C.SEPARATION.sim } };
    try {
      const saved = JSON.parse(localStorage.getItem(C.STORAGE_KEY)) || {};
      if (Object.hasOwn(C.AIRPORTS, saved.airport)) s.airport = saved.airport;
      if (Object.hasOwn(C.RING_SPACING_NM, saved.range)) s.range = Number(saved.range);
      if (Object.hasOwn(C.LIVE.SOURCES, saved.source)) s.source = saved.source;
      if (Object.hasOwn(C.COMMAND_BAR.LANGUAGES, saved.voiceLang)) s.voiceLang = saved.voiceLang;
      if (C.SPEEDS.includes(saved.speed)) s.speed = saved.speed;
      if (Number.isInteger(saved.traffic) && saved.traffic >= C.TRAFFIC.MIN && saved.traffic <= C.TRAFFIC.MAX) s.traffic = saved.traffic;
      for (const k of ["lowFilter", "autoResolve", "hotspots", "speak"]) if (typeof saved[k] === "boolean") s[k] = saved[k];
      for (const [k, allowed] of Object.entries(C.SEPARATION.OPTIONS)) if (allowed.includes(saved.sep?.[k])) s.sep[k] = saved.sep[k];
    } catch {
      // Storage unavailable or damaged: use the defaults.
    }
    return s;
  }

  function saveSettings() {
    try {
      localStorage.setItem(C.STORAGE_KEY, JSON.stringify(settings));
    } catch {
      // Private browsing and similar: settings simply are not kept.
    }
  }

  // ---- State -------------------------------------------------------------

  const settings = loadSettings();
  const world = ATC.sim.createWorld({ rangeNm: settings.range, traffic: settings.traffic });
  const feed = ATC.live.createFeed({ onSwitch: feedSwitched });
  const radar = ATC.radar.createRadar($("radar"));
  const state = {
    mode: "sim", // "sim" | "live"
    paused: false,
    selectedId: null,
    sep: settings.sep, // separation minima and look-ahead in use
    conflicts: [], // filled by runConflictEngine()
    log: [],
    hotspots: { cells: [], cellNm: C.ANALYTICS.CELL_NM }, // FR-ANA-10
  };

  /** Aircraft on the scope: simulated, or real ones moved on to this moment. */
  const aircraft = () => (state.mode === "sim" ? world.aircraft : feed.aircraft());
  /** The airport in the middle of the scope. Recorded traffic has its own (FR-LIV-12). */
  const shownAirport = () => (state.mode === "live" && feed.isRecorded() ? C.LIVE.RECORDING.airport : settings.airport);
  const selected = () => aircraft().find((a) => a.id === state.selectedId) || null;

  // ---- Conflict engine (FR-CON-05, FR-CON-12) ----------------------------

  const keyOf = (c) => `${c.a}/${c.b}`;
  const known = new Map(); // pair key -> {c, seen}: conflicts already in the log
  const autoTime = new Map(); // pair key -> sim time of its last automatic fix

  const analyse = () => ATC.conflict.analyse(aircraft(), { ...state.sep, lowFilter: settings.lowFilter });

  /**
   * Find conflicts, fix them if asked to, then update the log and the cards.
   * Called every 0.5 s and, with instructed = true, after every instruction.
   */
  function runConflictEngine(instructed = false) {
    state.conflicts = analyse();
    if (settings.autoResolve && state.mode === "sim" && !state.paused) instructed = autoResolve() || instructed;
    logConflictChanges(instructed);
    renderConflicts();
  }

  /** FR-CON-12: fix urgent conflicts, each pair at most once per 30 sim-seconds. */
  function autoResolve() {
    const isDue = (c) =>
      (c.lost || c.tLoss < C.CONFLICT.AUTO_UNDER_S) &&
      c.resolutions.length > 0 &&
      world.time - (autoTime.get(keyOf(c)) ?? -Infinity) >= C.CONFLICT.AUTO_REPEAT_S;
    let acted = false;
    let due;
    while ((due = state.conflicts.find(isDue))) {
      logNewConflict(due); // so the log shows the cause before the instruction
      autoTime.set(keyOf(due), world.time);
      applyResolution(due.resolutions[0], "Auto: ");
      state.conflicts = analyse(); // one fix can settle or change the others
      acted = true;
    }
    return acted;
  }

  function applyResolution(resolution, prefix = "") {
    for (const step of resolution.steps) {
      const ac = aircraft().find((a) => a.id === step.id);
      if (!ac) continue; // landed or left a moment ago
      world.instruct(ac, step.cmd);
      logEvent("instruction", prefix + step.text);
    }
  }

  function logNewConflict(c) {
    const before = known.get(keyOf(c));
    if (!before || before.c.lost !== c.lost) {
      const text = c.lost ? "separation lost" : `conflict in ${geo.formatTime(c.tLoss)}`;
      logEvent(c.lost ? "lost" : "predicted", `${c.csA} / ${c.csB} ${text}`);
    }
    known.set(keyOf(c), { c, seen: performance.now() });
  }

  /**
   * FR-RAD-11: log conflicts that appeared, got worse or ended. A borderline
   * pair can drop out for a moment, so an end is logged after a short wait, or
   * at once when an instruction caused it.
   */
  function logConflictChanges(instructed) {
    const now = performance.now();
    state.conflicts.forEach(logNewConflict);
    for (const [key, { c, seen }] of known) {
      const gone = !state.conflicts.some((x) => keyOf(x) === key);
      if (gone && (instructed || now - seen >= C.CONFLICT.CLEARED_AFTER_MS)) {
        known.delete(key);
        logEvent("cleared", `${c.csA} / ${c.csB} conflict cleared`);
      }
    }
  }

  /** Forget everything about conflicts when the traffic is replaced. */
  function resetConflicts() {
    state.conflicts = [];
    known.clear();
    autoTime.clear();
    commandBar.reset();
  }

  // ---- Conflict cards (FR-CON-11) ----------------------------------------

  const cards = new Map(); // pair key -> its card, kept so keyboard focus survives

  function element(tag, className, text = "") {
    const el = document.createElement(tag);
    el.className = className;
    el.textContent = text;
    return el;
  }

  /** One suggestion row. row.show(resolution) updates it in place. */
  function createFixRow(label) {
    const row = element("div", "fix");
    const text = element("span", "");
    const button = element("button", "", "Apply");
    const note = element("small", "", "advisory only");
    button.type = "button";
    row.append(text, button, note);
    let shown = null;
    const apply = () => {
      if (!shown || state.mode !== "sim") return; // C-05
      applyResolution(shown);
      runConflictEngine(true);
      updatePanel();
    };
    // Pointer-down, because the list updates every 0.5 s and a slow click could
    // land on a changed card. A click with detail 0 comes from the keyboard.
    button.addEventListener("pointerdown", (e) => e.button === 0 && apply());
    button.addEventListener("click", (e) => e.detail === 0 && apply());
    row.show = (resolution) => {
      shown = resolution;
      row.hidden = !resolution;
      if (!resolution) return;
      text.textContent = label + resolution.text;
      button.setAttribute("aria-label", "Apply: " + resolution.text);
      button.hidden = state.mode !== "sim";
      note.hidden = state.mode === "sim";
    };
    return row;
  }

  function createCard() {
    const card = element("li", "card");
    const top = element("div", "card-top");
    const pair = element("strong", "");
    const badge = element("span", "badge");
    const facts = element("p", "card-facts");
    const best = createFixRow("");
    const other = createFixRow("or ");
    const none = element("p", "hint", "No safe manoeuvre found.");
    top.append(pair, badge);
    card.append(top, facts, best, other, none);
    card.show = (c) => {
      card.classList.toggle("lost", c.lost);
      pair.textContent = `${c.csA} / ${c.csB}`;
      badge.textContent = c.lost ? "LOSS OF SEP" : `in ${geo.formatTime(c.tLoss)}`;
      const when = c.tMin === 0 ? "now" : `in ${geo.formatTime(c.tMin)}`;
      facts.textContent = `Min ${c.minDist.toFixed(1)} NM ${when}, vertical ${Math.round(c.vGap)} ft`;
      best.show(c.resolutions[0]);
      other.show(c.resolutions[1]);
      none.hidden = c.resolutions.length > 0;
    };
    return card;
  }

  function renderConflicts() {
    const list = $("conflicts");
    const wanted = state.conflicts.map((c) => {
      const key = keyOf(c);
      if (!cards.has(key)) cards.set(key, createCard());
      cards.get(key).show(c);
      return cards.get(key);
    });
    for (const [key, card] of cards) if (!wanted.includes(card)) cards.delete(key);
    // Touch the list only when cards come, go or change order.
    if (wanted.length !== list.children.length || wanted.some((card, i) => card !== list.children[i])) list.replaceChildren(...wanted);
    $("no-conflicts").hidden = wanted.length > 0;
  }

  // ---- Separation settings (FR-CON-06) -----------------------------------

  const sepText = ({ h, v, look }) => `Separation ${h} NM, ${v} ft, ${look / 60} min`;

  function showSeparation() {
    for (const k of ["h", "v", "look"]) $("sep-" + k).value = state.sep[k];
  }

  function changeSeparation(key, value) {
    state.sep = { ...state.sep, [key]: value };
    if (state.mode === "sim") settings.sep = state.sep; // live values are not remembered
    saveSettings();
    logEvent("mode", sepText(state.sep));
    runConflictEngine();
    updatePanel();
  }

  /** id -> "lost" | "predicted"; a loss outranks a prediction. */
  function conflictStatus() {
    const status = new Map();
    for (const c of state.conflicts) {
      for (const id of [c.a, c.b]) if (status.get(id) !== "lost") status.set(id, c.lost ? "lost" : "predicted");
    }
    return status;
  }

  // ---- Event log (FR-RAD-11) ---------------------------------------------

  function clock(seconds) {
    const s = Math.floor(seconds);
    return [s / 3600, (s / 60) % 60, s % 60].map((n) => String(Math.floor(n)).padStart(2, "0")).join(":");
  }

  /** Times are sim time, or the time of day in live mode. kind: predicted | lost | cleared | instruction | landed | mode */
  function logEvent(kind, text) {
    state.log.unshift({ kind, text, time: state.mode === "sim" ? clock(world.time) : geo.formatClock(new Date()) });
    state.log.length = Math.min(state.log.length, C.LOG_MAX);
    $("log").replaceChildren(
      ...state.log.map((e) => {
        const li = document.createElement("li");
        li.className = "log-" + e.kind;
        const time = document.createElement("time");
        time.textContent = e.time;
        li.append(time, " " + e.text);
        return li;
      })
    );
  }

  // ---- Instructions (FR-RAD-07) ------------------------------------------

  const within = (n, [lo, hi]) => n >= lo && n <= hi;
  const digits = (text) => (/^\d+$/.test(text) ? Number(text) : NaN);

  /** One entry per form: turns text into a command, or returns {error}. */
  const FORMS = {
    heading(text) {
      const n = digits(text) === 0 ? 360 : digits(text);
      if (!within(n, C.COMMAND.HDG_DEG)) return { error: "Heading must be 1 to 360." };
      return { cmd: { heading: n }, say: () => `fly heading ${geo.formatHeading(n)}` };
    },
    level(text) {
      // 360 means FL360; 8000 means 8,000 ft.
      let ft = digits(text.replace(/^fl\s*/i, "").replace(/,/g, ""));
      if (within(ft, C.COMMAND.BARE_FL)) ft *= 100;
      if (!within(ft, C.COMMAND.ALT_FT)) return { error: "Level must be FL010 to FL450, or 1000 to 45000 ft." };
      ft = Math.round(ft / C.COMMAND.ALT_ROUND_FT) * C.COMMAND.ALT_ROUND_FT;
      const verb = (ac) => (ft > ac.alt ? "climb" : ft < ac.alt ? "descend" : "maintain");
      return { cmd: { altitude: ft }, say: (ac) => `${verb(ac)} ${geo.formatLevel(ft)}` };
    },
    speed(text) {
      const n = digits(text);
      if (!within(n, C.COMMAND.SPEED_KT)) return { error: "Speed must be 160 to 520 kt." };
      return { cmd: { speed: n }, say: () => `speed ${n} knots` };
    },
  };

  function clearFormErrors() {
    $("form-error").textContent = "";
    for (const form of document.querySelectorAll("form[data-kind]")) form.elements.value.removeAttribute("aria-invalid");
  }

  function submitInstruction(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const input = form.elements.value;
    const ac = selected();
    if (!ac || ac.src !== "sim") return; // C-05
    const result = FORMS[form.dataset.kind](input.value.trim());
    clearFormErrors();
    if (result.error) {
      $("form-error").textContent = result.error;
      input.setAttribute("aria-invalid", "true");
      return;
    }
    logEvent("instruction", `${ac.cs}, ${result.say(ac)}`);
    world.instruct(ac, result.cmd);
    input.value = "";
    runConflictEngine(true);
    updatePanel();
  }

  /** What the command bar may see and do (command.js). */
  const commandBar = ATC.command.createCommandBar({
    settings,
    saveSettings,
    logEvent,
    isLive: () => state.mode !== "sim",
    airport: () => settings.airport,
    aircraft,
    selected,
    newConflicts: (id, cmd) => ATC.conflict.newConflicts(aircraft(), id, cmd, { ...state.sep, lowFilter: settings.lowFilter }),
    instruct(ac, cmd) {
      world.instruct(ac, cmd);
      runConflictEngine(true);
      updatePanel();
    },
  });

  // ---- Panel and status line ---------------------------------------------

  function select(ac) {
    if (!ac || ac.id !== state.selectedId) {
      for (const form of document.querySelectorAll("form[data-kind]")) form.reset();
      clearFormErrors();
    }
    state.selectedId = ac ? ac.id : null;
    updatePanel();
  }

  /** FR-RAD-06, NFR-USE-01: the next (+1) or previous (-1) aircraft in callsign order. */
  function selectNext(step) {
    const list = [...aircraft()].sort((a, b) => a.cs.localeCompare(b.cs) || String(a.id).localeCompare(String(b.id)));
    if (!list.length) return;
    const at = list.findIndex((a) => a.id === state.selectedId);
    const ac = list[at < 0 ? (step > 0 ? 0 : list.length - 1) : (at + step + list.length) % list.length];
    select(ac);
    $("radar-said").textContent = `${ac.cs} selected`; // for screen readers
  }

  /** "350 → 360" when a clearance differs from the current value. */
  function withTarget(now, target) {
    return target === null || target === now ? now : `${now} → ${target}`;
  }

  function updatePanel() {
    const ac = selected();
    if (!ac) state.selectedId = null; // it landed or left
    $("selected-none").hidden = Boolean(ac);
    $("selected").hidden = !ac;
    if (ac) {
      const level = (ft) => (ft === null ? null : geo.formatLevel(Math.round(ft / 100) * 100));
      $("sel-cs").textContent = ac.cs;
      $("sel-type").textContent = ac.type || "unknown";
      $("sel-alt").textContent = withTarget(level(ac.alt), level(ac.tAlt));
      $("sel-gs").textContent = withTarget(`${Math.round(ac.gs)}`, ac.tGs === null ? null : `${Math.round(ac.tGs)}`) + " kt";
      $("sel-hdg").textContent = withTarget(geo.formatHeading(ac.hdg), ac.tHdg === null ? null : geo.formatHeading(ac.tHdg)) + "°";
      $("sel-vs").textContent = `${ac.vs > 0 ? "+" : ""}${Math.round(ac.vs)} ft/min`;
      $("sel-src").textContent = { sim: "Simulation", live: "Live", recorded: "Recorded" }[ac.src];
      $("sel-forms").hidden = ac.src !== "sim";
    }

    $("stat-aircraft").textContent = aircraft().length;
    $("stat-predicted").textContent = state.conflicts.filter((c) => !c.lost).length;
    $("stat-lost").textContent = state.conflicts.filter((c) => c.lost).length;

    // FR-RAD-12, FR-LIV-08
    $("status").textContent =
      state.mode === "sim"
        ? `SIMULATION · ${settings.speed}× · ${clock(world.time)}${state.paused ? " · PAUSED" : ""}`
        : feed.status();
    $("status").classList.toggle("problem", state.mode === "live" && feed.hasProblem());
    const live = state.mode === "live";
    setText($("banner"), live ? feed.banner() : ""); // FR-LIV-12
    showCredits(live ? feed.credits() : []);
  }

  /** Change the text only if it is new, so that screen readers say the banner once. */
  function setText(el, text) {
    if (el.textContent !== text) el.textContent = text;
    el.hidden = !text;
  }

  /** FR-LIV-11: name and link the source of the traffic, as its terms ask. */
  function showCredits(credits) {
    const el = $("credits");
    const key = credits.map(([name]) => name).join();
    if (el.dataset.key === key) return; // a link being clicked or focused must stay
    el.dataset.key = key;
    el.hidden = !key;
    const links = credits.map(([name, address]) => Object.assign(element("a", "", name), { href: address, target: "_blank", rel: "noopener" }));
    el.replaceChildren("Data: ", ...links.flatMap((link, i) => (i ? [", ", link] : [link])));
  }

  // ---- Recorded hotspots (FR-ANA-10) -------------------------------------

  /** Load or clear the airport's recorded hotspots, as the setting says. */
  async function loadHotspots() {
    const code = settings.airport;
    const stillWanted = () => settings.hotspots && settings.airport === code;
    state.hotspots = { ...state.hotspots, cells: [] };
    $("hotspots-note").textContent = settings.hotspots ? "Loading…" : "";
    if (!settings.hotspots) return;
    let note;
    try {
      const response = await ATC.site.request("/api/analytics/report?" + new URLSearchParams({ airport: code, days: 0, cell: C.ANALYTICS.CELL_NM }));
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const report = await response.json();
      if (!stillWanted()) return;
      const cells = report.tables.hotspots;
      state.hotspots = { cells, cellNm: report.cell_nm };
      note = cells.length ? `${code}: ${report.tables.encounter_totals[0].encounters} encounters, ${report.data_label}` : `${code}: no conflicts recorded`;
    } catch {
      if (!stillWanted()) return;
      note = ATC.site.isPublic ? "Hotspots are not available yet. Try again in a minute." : "Hotspots need python server.py to be running.";
    }
    $("hotspots-note").textContent = note;
  }

  // ---- Controls (FR-RAD-02, FR-RAD-10) -----------------------------------

  /** Start the live feed afresh: on entering live mode or changing airport or source. */
  function startFeed() {
    feed.start({ source: settings.source, airport: C.AIRPORTS[settings.airport], rangeNm: settings.range });
  }

  /** FR-LIV-12: the feed changed by itself between live and recorded traffic. */
  function feedSwitched(isRecorded) {
    resetConflicts();
    select(null);
    logEvent("mode", isRecorded ? "No live source answers: showing recorded traffic" : "Live traffic is back");
    runConflictEngine();
    updatePanel();
  }

  /** The source "Recorded" has one airport. The chosen one comes back with the next source. */
  function showAirportField() {
    const fixed = state.mode === "live" && settings.source === "recorded";
    $("airport").value = fixed ? C.LIVE.RECORDING.airport : settings.airport;
    $("airport").disabled = fixed;
  }

  function setSource(source) {
    settings.source = source;
    saveSettings();
    showAirportField();
    if (state.mode !== "live") return;
    resetConflicts();
    select(null);
    startFeed();
    logEvent("mode", `Live mode source: ${C.LIVE.SOURCES[source].label}`);
    runConflictEngine();
    updatePanel();
  }

  function setMode(mode) {
    if (mode === state.mode) return;
    state.mode = mode;
    resetConflicts();
    select(null);
    for (const id of ["speed", "traffic", "pause", "inject", "auto-resolve"]) $(id).disabled = mode !== "sim";
    $("source-field").hidden = mode !== "live";
    showAirportField();
    if (mode === "live") startFeed();
    else feed.stop();
    logEvent("mode", mode === "sim" ? "Switched to simulation" : "Switched to live");
    state.sep = { ...C.SEPARATION[mode] }; // FR-CON-06
    if (mode === "sim") settings.sep = state.sep;
    saveSettings();
    showSeparation();
    logEvent("mode", sepText(state.sep));
    runConflictEngine();
    updatePanel();
  }

  function setAirport(code) {
    settings.airport = code;
    saveSettings();
    resetConflicts();
    select(null);
    world.seed();
    if (state.mode === "live") startFeed();
    $("analytics-link").href = "analytics.html?airport=" + code;
    loadHotspots();
    logEvent("mode", `Airport ${code}, ${C.AIRPORTS[code].name}`);
    runConflictEngine();
    updatePanel();
  }

  function setPaused(paused) {
    state.paused = paused;
    $("pause").textContent = paused ? "Resume" : "Pause";
    updatePanel();
  }

  function fillSelect(el, options, value) {
    el.replaceChildren(...options.map(([v, label]) => new Option(label, v)));
    el.value = value;
  }

  function setUpControls() {
    fillSelect($("airport"), Object.entries(C.AIRPORTS).map(([code, a]) => [code, `${code} ${a.name}`]), settings.airport);
    fillSelect($("range"), Object.keys(C.RING_SPACING_NM).map((r) => [r, r + " NM"]), settings.range);
    fillSelect($("speed"), C.SPEEDS.map((s) => [s, s + "×"]), settings.speed);
    fillSelect($("source"), Object.entries(C.LIVE.SOURCES).map(([key, s]) => [key, s.label]), settings.source);
    Object.assign($("traffic"), { min: C.TRAFFIC.MIN, max: C.TRAFFIC.MAX, value: settings.traffic });
    $("traffic-value").textContent = settings.traffic;

    $("airport").addEventListener("change", (e) => setAirport(e.target.value));
    $("range").addEventListener("change", (e) => {
      settings.range = world.rangeNm = Number(e.target.value);
      feed.setRange(settings.range);
      saveSettings();
    });
    $("source").addEventListener("change", (e) => setSource(e.target.value));
    $("speed").addEventListener("change", (e) => {
      settings.speed = Number(e.target.value);
      saveSettings();
      updatePanel();
    });
    $("traffic").addEventListener("input", (e) => {
      settings.traffic = Number(e.target.value);
      $("traffic-value").textContent = settings.traffic;
      world.setTraffic(settings.traffic, [state.selectedId]);
      saveSettings();
    });
    const sepLabels = { h: (n) => n + " NM", v: (n) => n + " ft", look: (n) => n / 60 + " min" };
    for (const [k, options] of Object.entries(C.SEPARATION.OPTIONS)) {
      fillSelect($("sep-" + k), options.map((n) => [n, sepLabels[k](n)]), state.sep[k]);
      $("sep-" + k).addEventListener("change", (e) => changeSeparation(k, Number(e.target.value)));
    }
    for (const [id, key, name] of [["low-filter", "lowFilter", "Low-traffic filter"], ["auto-resolve", "autoResolve", "Auto-resolve"]]) {
      $(id).checked = settings[key];
      $(id).addEventListener("change", (e) => {
        settings[key] = e.target.checked;
        saveSettings();
        logEvent("mode", `${name} ${e.target.checked ? "on" : "off"}`);
        runConflictEngine();
      });
    }
    $("hotspots").checked = settings.hotspots;
    $("hotspots").addEventListener("change", (e) => {
      settings.hotspots = e.target.checked;
      saveSettings();
      loadHotspots();
    });
    $("pause").addEventListener("click", () => setPaused(!state.paused));
    $("inject").addEventListener("click", () => {
      world.injectConflict([state.selectedId]);
      runConflictEngine();
      updatePanel();
    });
    for (const radio of document.querySelectorAll("input[name=mode]")) {
      radio.checked = radio.value === state.mode; // browsers may restore the old choice
      radio.addEventListener("change", () => setMode(radio.value));
    }
    for (const form of document.querySelectorAll("form[data-kind]")) form.addEventListener("submit", submitInstruction);

    // FR-RAD-06
    $("radar").addEventListener("pointerdown", (e) => {
      const ac = radar.pick(e.offsetX, e.offsetY);
      if (ac) select(ac);
    });
    const STEPS = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
    $("radar").addEventListener("keydown", (e) => {
      if (!STEPS[e.key] || e.ctrlKey || e.altKey || e.metaKey) return;
      e.preventDefault(); // no page scrolling
      selectNext(STEPS[e.key]);
    });
    addEventListener("keydown", (e) => {
      if (e.key === "Escape") select(null);
    });
    new ResizeObserver(radar.resize).observe($("radar"));
  }

  // ---- Main loop ---------------------------------------------------------

  let lastFrame = performance.now();
  let lastDetect = 0;
  let lastPanel = 0;

  function frame(now) {
    const dt = Math.min(Math.max(0, now - lastFrame) / 1000, C.MAX_FRAME_S);
    lastFrame = now;
    if (state.mode === "sim" && !state.paused) {
      for (const ac of world.step(dt * settings.speed)) logEvent("landed", `${ac.cs} landed`);
    }
    if (now - lastDetect >= C.DETECT_EVERY_MS) {
      lastDetect = now - (now % C.DETECT_EVERY_MS); // stay on the 0.5 s beat
      runConflictEngine();
    }
    if (now - lastPanel >= C.PANEL_EVERY_MS) {
      lastPanel = now;
      updatePanel();
    }
    radar.draw({
      aircraft: aircraft(),
      code: shownAirport(),
      airport: C.AIRPORTS[shownAirport()],
      rangeNm: settings.range,
      selectedId: state.selectedId,
      status: conflictStatus(),
      conflicts: state.conflicts,
      hotspots: shownAirport() === settings.airport ? state.hotspots : { ...state.hotspots, cells: [] },
      sepH: state.sep.h,
      paused: state.mode === "sim" && state.paused,
      now,
    });
    requestAnimationFrame(frame);
  }

  setUpControls();
  radar.resize();
  setAirport(settings.airport); // seeds traffic and one conflict (FR-RAD-10)
  requestAnimationFrame(frame);
})();
