/* web/js/command.js: typed and spoken commands for simulated aircraft (SRS 9.1).
 *
 * One command goes through these steps:
 *   submit()      refuse in live mode, or send the text and the traffic to the server;
 *                 an answer to a question first completes the pending instruction
 *   show()        the result card: what was heard, understood and answered
 *   check()       would it create a new conflict? If so, ask first (FR-AI-12)
 *   execute()     give the clearances to the aircraft and speak the readback
 *   sendOutcome() tell the server's log what happened
 *
 * Only a command the server's guardrails marked "ok" can reach execute(). The server
 * may take seconds, so execute() looks at the aircraft again: it can have left, or
 * climbed past the level, in the meantime.
 *
 * Every value is put on the page with textContent, never as HTML (NFR-SEC-05).
 */
"use strict";
(function () {
  const C = ATC.config.COMMAND_BAR;
  const geo = ATC.geo;
  const $ = (id) => document.getElementById(id);

  const LIVE_REFUSAL = "Live aircraft can’t be instructed. Switch to Simulation."; // FR-AI-18
  const NO_SERVER = "Commands need the server: run python server.py and open http://localhost:8000.";
  const NO_ANSWER = "The server did not answer. It may still be waking up: try again in a minute."; // FR-PUB-11

  // FR-AI-07: why the rules answered instead of Gemini (fallback_reason, SRS 11.2).
  const FALLBACK = {
    no_key: "Gemini not configured",
    rate_limited: "Gemini rate-limited",
    timeout: "Gemini timed out",
    error: "Gemini error",
  };

  function sourceLabel({ source, fallback_reason: reason, model }) {
    if (source === "gemini") return `Gemini (${model})`;
    if (reason === "daily_limit") return "Gemini daily limit reached, using rules"; // FR-PUB-06
    return reason ? `rules (${FALLBACK[reason] || reason})` : "rules";
  }

  // ---- The pending instruction (FR-AI-16) -----------------------------------
  //
  // The server asks in fixed words (ai/schema.py). Each question leaves one gap, and the
  // next input counts as an answer only if it can fill that gap. The answer is then put
  // where it is missing in the normalised text, and the whole instruction is sent again,
  // so a completed command passes the same guardrails as any other.

  const VERB = /\b(?:climb|descend|maintain|turn|fly|heading|left|right|reduce|increase|speed)\b/;
  // With one of these an input is an instruction of its own, even in loose words or misheard.
  const INSTRUCTION = new RegExp(`${VERB.source}|\\b(?:up|down|get|bring|take|come|drop|lose|gain|slow|descent|flight level|fl ?\\d+|level|knots|degrees|feet)\\b`);
  const NUMBER_WORD =
    "(?:\\d[\\d,]*k?|zero|oh|o|one|two|three|tree|four|fower|five|fife|six|seven|eight|nine|niner|ten|eleven|twelve|" +
    "(?:thir|four|fif|six|seven|eigh|nine)teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty|hundred|thousand)";
  const NUMBER = `${NUMBER_WORD}(?: (?:and )?${NUMBER_WORD})*`;
  const whole = (pattern) => new RegExp(`^(?:${pattern})$`);
  const AIRLINE = `(?!(?:to|for|by|at|and|or|then|not|no|yes|correction|${NUMBER_WORD})\\b)[a-z]+`;
  const AIRCRAFT = whole(`(?:${AIRLINE} ){1,3}${NUMBER}[a-z]{0,2}|6e ?${NUMBER}|[a-z]+\\d+[a-z]*`);
  /** A callsign and nothing else: "speed 250" is not one, "speed bird 22" is. */
  const isAircraft = (words) => AIRCRAFT.test(words) && !INSTRUCTION.test(words.replace(/\bspeed bird\b/, "speedbird"));
  const LEVEL = whole(`(?:to |at )?(flight level |level |fl ?)?(${NUMBER})( feet| ft)?`);
  const HEADING = whole(`(?:fly )?(?:to )?(?:heading )?(?:to )?(${NUMBER})( degrees?|°)?`);
  const SPEED = whole(`(?:speed )?(?:to )?(${NUMBER})(?: knots?| kts?)?`);
  const DEGREES = whole(`(?:by )?(${NUMBER})(?: degrees?|°)?`);
  const TO_OR_BY = whole(`(?:(to|too|two)|(by|bye|buy))(?: (${NUMBER}))?(?: ?(?:feet|ft))?`); // speech may hear "two" or "buy"
  const SIDE = /^(?:turn )?(?:to the )?(left|right)$/;
  const YES = /^(?:yes|yeah|ok|okay|confirm|confirmed|affirm|affirmative)$/;
  const NO = /^(?:no|negative|cancel|disregard|never mind)$/;

  /** Lower case, without punctuation, hesitation and "please". The comma in 8,000 stays. */
  const plain = (said) =>
    said.toLowerCase().replace(/[.!?]+(?= |$)|,(?!\d)/g, " ").replace(/^ *(?:uh|um|er)\b|\bplease\b/g, " ").replace(/\s+/g, " ").trim();

  /** Put `value` after the first match of `place`, or at the end. */
  const insert = (text, place, value) => (place.test(text) ? text.replace(place, (m) => `${m} ${value}`) : `${text} ${value}`);

  /** Remove a callsign from the start or the end. Null if it is not clear where it is. */
  function dropCallsign(text) {
    const verb = text.search(VERB);
    if (verb > 0 && /\d\w*,? *$/.test(text.slice(0, verb))) return text.slice(verb);
    const comma = text.lastIndexOf(",");
    return comma > 0 && !VERB.test(text.slice(comma)) ? text.slice(0, comma) : null;
  }

  /** "indigo 6516" with "all indigo climb fl 360": the airline is not repeated. */
  function withAircraft(text, aircraft) {
    const airline = aircraft.match(/^(?:[a-z]+ )+(?=\d)/);
    const rest = text.replace(/^all /, "");
    return `${aircraft}, ${airline && rest.startsWith(airline[0]) ? rest.slice(airline[0].length) : text}`;
  }

  /** "climb" or "climb fl" with "three four zero". A level in thousands or with its unit is in feet, and is the level to fly to. */
  function withLevel(text, [, said, number, feet]) {
    const inFeet = !said && (feet || /thousand|k$|\d,?\d{3}/.test(number));
    const place = /\b(climb|descend|maintain)\b( and maintain)?( to| at| by)?( fl)?(?! (?:(?:to|at|by|fl|and maintain) )*\d)/;
    const gap = text.match(place);
    const value = inFeet ? `${number} feet` : `${said || gap?.[4] ? "fl " : ""}${number}`;
    if (!gap) return `${text} to ${value}`;
    const [, verb, maintain = "", word = verb === "maintain" ? "" : " to"] = gap;
    return text.replace(place, `${verb}${maintain}${word} ${value}`);
  }

  /** A heading that was heard badly ("heading 09 or 0") is replaced. */
  function withHeading(text, [, number, degrees]) {
    const value = degrees ? `${number} degrees` : `heading ${number}`;
    const heard = "(?: to)?(?: \\d+(?: or \\d+)*(?: degrees)?)?";
    const turn = new RegExp(`\\bturn (left|right)\\b(?:(?: to| onto)? heading\\b${heard}| \\d+\\b(?! degrees))?`);
    if (turn.test(text)) return text.replace(turn, (_, side) => `turn ${side} ${value}`);
    const fly = new RegExp(`\\b(?:fly )?heading\\b${heard}`);
    return fly.test(text) ? text.replace(fly, `fly ${value}`) : `${text}, fly ${value}`;
  }

  const SPEED_GAP = /\b(?:speed|(?:reduce|increase)(?! speed))\b(?: (?:to|at)\b)?(?! (?:to |at )?\d)/;

  /** What can be missing: the question, and the pending text filled with an answer, or null if it does not fit. */
  const GAPS = [
    { missing: "aircraft", question: /is not on the radar\. Which aircraft\?$/, fill: (text, a) => {
      const rest = isAircraft(a) && dropCallsign(text);
      return rest ? `${a}, ${rest}` : null;
    } },
    { missing: "aircraft", question: /^Which aircraft\?$/, fill: (text, a) => (isAircraft(a) ? withAircraft(text, a) : null) },
    // "To 2000 feet, or by 2000 feet?" (FR-AI-09): the missing word goes before the number.
    { missing: "to or by", question: /^To (\d+) feet, or by \1 feet\?$/, fill: (text, a, question) => {
      const feet = question.match(/\d+/)[0];
      const m = a.match(TO_OR_BY);
      const place = new RegExp(`\\b${feet}\\b(?: feet)?(?!.*\\b${feet}\\b)`); // the last one: a flight number may be the same
      return m && place.test(text) ? text.replace(place, `${m[1] ? "to" : "by"} ${m[3] || feet} feet`) : null;
    } },
    { missing: "level", question: /^Which level\?$/, fill: (text, a) => (LEVEL.test(a) ? withLevel(text, a.match(LEVEL)) : null) },
    { missing: "heading", question: /^Which heading\?$/, fill: (text, a) => (HEADING.test(a) ? withHeading(text, a.match(HEADING)) : null) },
    { missing: "speed", question: /^What speed\?$/, fill: (text, a) => (SPEED.test(a) ? insert(text, SPEED_GAP, `${a.match(SPEED)[1]} knots`) : null) },
    { missing: "degrees", question: /^Turn by how many degrees\?$/, fill: (text, a) =>
      (DEGREES.test(a) ? insert(text, /\bturn(?: (?:left|right))?\b(?: by)?/, `${a.match(DEGREES)[1]} degrees`) : null) },
    { missing: "side", question: /^Turn left or right\?$/, fill: (text, a) => (SIDE.test(a) ? text.replace(/\bturn\b/, `turn ${a.match(SIDE)[1]}`) : null) },
    { missing: "instruction", question: /^What is the instruction\?$/, fill: (text, a) => (a.search(VERB) === 0 ? `${text}, ${a}` : null) },
    // "FL240 would be a descent, not a climb. Confirm?": yes means the other verb (FR-AI-10).
    { missing: "confirmation", question: /Confirm\?$/, fill: (text, a) => {
      const swapped = text.replace(/\b(climb|descend)\b/, (verb) => (verb === "climb" ? "descend" : "climb"));
      return YES.test(a) && swapped !== text ? swapped : null;
    } },
  ];

  /**
   * Keeps one instruction while its question waits for an answer (FR-AI-16).
   * States: idle, or pending until it is answered, replaced, dropped or C.PENDING_MS old.
   * onChange(pending or null, reason) runs on every change.
   */
  function createClarifier(onChange) {
    let pending = null; // {text, question, missing, fill}
    let timer = null;

    function set(next, reason) {
      clearTimeout(timer);
      const changed = pending || next;
      pending = next;
      if (next) timer = setTimeout(() => set(null, "expired"), C.PENDING_MS);
      if (changed) onChange(pending, reason);
    }

    return {
      pending: () => pending,
      clear: (reason) => set(null, reason),

      /** Keep `text` until the question is answered. False if no single answer could complete it. */
      ask(text, question) {
        const gap = GAPS.find((g) => g.question.test(question));
        set(gap ? { text, question, missing: gap.missing, fill: gap.fill } : null, "asked");
        return Boolean(gap);
      },

      /**
       * What to do with an input: {send: text}, or {drop: true} for "no", or {again: true}
       * if it is neither an answer nor an instruction. Only then the question stays.
       */
      receive(said) {
        if (!pending) return { send: said };
        const words = plain(said);
        if (NO.test(words)) {
          set(null, "dropped");
          return { drop: true };
        }
        const filled = pending.fill(pending.text, words, pending.question);
        if (!filled && !INSTRUCTION.test(words)) return { again: true };
        set(null, filled ? "answered" : "replaced");
        return { send: filled && filled.length <= C.TEXT_MAX ? filled : said, answered: Boolean(filled) };
      },
    };
  }

  // ---- Spoken readback (FR-AI-15) ----------------------------------------------

  const DIGIT_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "niner"];
  const sayDigits = (text) => [...text].map((ch) => DIGIT_WORDS[ch] ?? ch).join(" ");

  /** The readback as a pilot says it: single digits, but levels in feet as thousands and hundreds. */
  function spokenForm(readback) {
    return readback
      .replace(/\b(\d+) feet/g, (_, n) => {
        const parts = [[Math.floor(n / 1000), "thousand"], [Math.floor((n % 1000) / 100), "hundred"]];
        return parts.filter(([count]) => count).map(([count, unit]) => `${sayDigits(String(count))} ${unit}`).join(" ") + " feet";
      })
      .replace(/\d\w*/g, sayDigits);
  }

  // ---- From checked commands to clearances (FR-AI-13) ------------------------------

  /** One instruction for world.instruct() from the commands of SRS 11.3. */
  function toInstruction(ac, commands) {
    const cmd = {};
    for (const c of commands) {
      if (c.type === "altitude") cmd.altitude = c.altitude_ft;
      if (c.type === "speed") cmd.speed = c.speed_kt;
      if (c.type === "heading") Object.assign(cmd, { heading: c.heading_deg, turn: c.turn });
      if (c.type === "turn_by") {
        Object.assign(cmd, { heading: Math.round(geo.norm360(ac.hdg + (c.turn === "left" ? -c.degrees : c.degrees))), turn: c.turn });
      }
    }
    return cmd;
  }

  /** FR-AI-10 once more: false if the aircraft has passed the level since the server checked it. */
  function stillFits(ac, commands) {
    const { verb, altitude_ft: level } = commands.find((c) => c.type === "altitude") || {};
    const now = Math.round(ac.alt / 100) * 100;
    return !(verb === "climb" && level < now) && !(verb === "descend" && level > now);
  }

  // ---- Command bar ----------------------------------------------------------------

  /**
   * app gives access to the page: settings, saveSettings(), logEvent(kind, text),
   * isLive(), airport(), aircraft(), selected(), newConflicts(id, cmd), instruct(ac, cmd).
   */
  function createCommandBar(app) {
    const input = $("command-text");
    const history = [];
    let historyAt = 0; // history.length while a new text is being typed
    let draft = "";
    let busy = false;
    let traffic = 0; // goes up when the traffic is replaced, so late answers are dropped
    let warned = null; // {id, answer, aircraftId}: waiting for Execute anyway or Cancel

    const hint = (text) => ($("command-hint").textContent = text);
    const clarifier = createClarifier((pending, reason) => {
      $("command-pending").hidden = !pending;
      $("pending-question").textContent = pending ? `Answering: ${pending.question}` : "";
      if (reason === "expired" && !busy) hint("The question was dropped: no answer came in time.");
    });
    const logLine = (text) => app.logEvent("instruction", text);

    // ---- Server ----

    async function request(path, body) {
      const options = body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
      const response = await ATC.site.request(path, { ...options, signal: AbortSignal.timeout(ATC.site.timeout(C.TIMEOUT_MS)) });
      if (!response.ok) throw Object.assign(new Error(`HTTP ${response.status}`), { refusal: await ATC.site.refusal(response) });
      return response.json();
    }

    /** FR-AI-03: the traffic as the server needs it. */
    function context() {
      const whole = (n) => (n === null ? null : Math.round(n));
      const ac = app.selected();
      return {
        mode: "sim",
        airport: app.airport(),
        selected: ac ? ac.cs : null,
        aircraft: app.aircraft().map((a) => ({
          cs: a.cs, alt: whole(a.alt), tAlt: whole(a.tAlt), hdg: whole(a.hdg), tHdg: whole(a.tHdg), gs: whole(a.gs), type: a.type,
        })),
      };
    }

    let outcomes = Promise.resolve(); // one after another, so that the last one counts
    function sendOutcome(id, executed, safetyWarning) {
      if (id === null) return; // not in the log
      outcomes = outcomes
        .then(() => request("/api/command/outcome", { id, executed, safety_warning: safetyWarning, session: ATC.site.sessionId() }))
        .catch(() => console.warn("command outcome not saved"));
    }

    async function showAiStatus() {
      let text;
      try {
        const s = await request("/api/ai/status");
        if (s.daily_limit_reached) text = "Gemini daily limit reached, using rules";
        else text = s.key_set ? `Gemini key set · ${s.model}` : `No Gemini key, using rules · ${s.model} not in use`;
      } catch {
        text = "Command server not reachable";
      }
      $("ai-status").textContent = text;
    }

    // ---- Result card (FR-AI-14) ----

    function show({ status, main, text, normalised = "", source = "", issues = [], parsed = null }) {
      $("result").hidden = false;
      $("result").dataset.status = status;
      $("result-status").textContent = status.toUpperCase();
      $("result-main").textContent = main;
      $("result-issues").replaceChildren(
        ...issues.map((issue) => {
          const li = document.createElement("li");
          li.textContent = issue;
          return li;
        })
      );
      $("result-text").textContent = text;
      $("result-normalised").textContent = normalised || "–";
      $("result-source").textContent = source || "–";
      $("result-json").textContent = parsed ? JSON.stringify(parsed, null, 2) : "";
      document.querySelector("#result details").hidden = !parsed;
    }

    function showAnswer(text, answer) {
      const { callsign, commands, assumed_selected } = answer;
      const main = answer.readback || answer.clarification || answer.issues[0];
      show({
        status: answer.status,
        main,
        text,
        normalised: answer.normalized,
        source: `${sourceLabel(answer)} · ${answer.latency_ms} ms`,
        issues: answer.issues.filter((issue) => issue !== main),
        parsed: { callsign, commands, assumed_selected },
      });
    }

    function refuse(text) {
      clarifier.clear("live");
      hint("");
      show({ status: "rejected", main: LIVE_REFUSAL, text });
      app.logEvent("mode", "Command refused: live aircraft");
    }

    // ---- Sending ----

    async function submit(said) {
      const typed = said.trim();
      if (!typed || busy) return;
      stopListening();
      if (app.isLive()) return refuse(typed); // FR-AI-18: nothing is sent
      if (typed.length > C.TEXT_MAX) return hint(`Too long: at most ${C.TEXT_MAX} characters.`);
      settleWarning(false); // a new command replaces an unanswered warning
      remember(typed);
      input.value = "";

      const { send: text, drop } = clarifier.receive(typed); // FR-AI-16
      if (drop) return hint("Instruction dropped.");
      if (!text) return hint("That does not answer the question. Answer it, give a new command, or press Cancel.");

      const sentTraffic = traffic;
      const ids = new Map(app.aircraft().map((a) => [a.cs, a.id]));
      busy = true;
      $("command-send").disabled = true;
      hint("Working…");
      let answer;
      try {
        answer = await request("/api/command", { text, context: context(), session: ATC.site.sessionId() });
      } catch (err) {
        show({ status: "error", main: err.refusal || (ATC.site.isPublic ? NO_ANSWER : NO_SERVER), text: typed });
        logLine(err.refusal ? "Command refused: limit reached" : "Command failed: no answer from the server");
      } finally {
        busy = false;
        $("command-send").disabled = false;
        hint("");
      }
      if (answer) {
        showAnswer(typed, answer);
        if (sentTraffic !== traffic) abandon(answer, "the traffic has changed");
        else if (answer.status === "ok") check(answer, ids.get(answer.callsign));
        else ask(answer);
      }
      showAiStatus();
    }

    /** Clarify or rejected: nothing runs. A question waits for its answer (FR-AI-16). */
    function ask(answer) {
      sendOutcome(answer.id, false, false);
      logLine(`Not run: ${answer.clarification || answer.issues[0]}`);
      if (answer.status !== "clarify") return;
      // Name the selected aircraft, so that selecting another one does not redirect the instruction.
      const text = answer.assumed_selected ? `${answer.callsign}, ${answer.normalized}` : answer.normalized;
      if (clarifier.ask(text, answer.clarification)) hint("Answer the question, or give a new command.");
    }

    // ---- Safety check and execution (FR-AI-12, FR-AI-13) ----

    function abandon(answer, reason, safetyWarning = false) {
      sendOutcome(answer.id, false, safetyWarning);
      hint(`Not run: ${reason}.`);
      logLine(`${answer.callsign || "Command"} not run: ${reason}`);
    }

    /** The aircraft, if the command can still run. Otherwise says why not. */
    function findTarget(answer, id, safetyWarning) {
      const ac = app.isLive() ? null : app.aircraft().find((a) => a.id === id && a.src === "sim");
      if (!ac) abandon(answer, "the aircraft is no longer on the radar", safetyWarning);
      else if (!stillFits(ac, answer.commands)) abandon(answer, "it has passed that level", safetyWarning);
      else return ac;
      return null;
    }

    function check(answer, id) {
      const ac = findTarget(answer, id, false);
      if (!ac) return;
      const found = app.newConflicts(id, toInstruction(ac, answer.commands));
      if (!found.length) return execute(answer, ac, false);
      const [c] = found; // the list starts with the most urgent
      const other = c.a === id ? c.csB : c.csA;
      const more = found.length > 1 ? `, and ${found.length - 1} more` : "";
      const warning = `Creates a conflict with ${other} in ${geo.formatTime(c.tLoss)} (min ${c.minDist.toFixed(1)} NM)${more}`;
      warned = { answer, id };
      sendOutcome(answer.id, false, true); // already true if the page is closed now
      $("warning-text").textContent = `${answer.callsign}: ${warning}`;
      $("command-warning").hidden = false;
      hint("Nothing has been sent to the aircraft yet.");
      logLine(`${answer.callsign} warning: ${warning}`);
    }

    /** End an open warning: run the command, or leave the aircraft as it is. */
    function settleWarning(run) {
      if (!warned) return;
      const { answer, id } = warned;
      warned = null;
      $("command-warning").hidden = true;
      if (!run) return abandon(answer, "cancelled", true);
      const ac = findTarget(answer, id, true);
      if (ac) execute(answer, ac, true);
    }

    function execute(answer, ac, safetyWarning) {
      logLine(answer.readback);
      app.instruct(ac, toInstruction(ac, answer.commands));
      sendOutcome(answer.id, true, safetyWarning);
      hint(`Executed by ${ac.cs}.`);
      speak(answer.readback);
    }

    // ---- Readback (FR-AI-15) ----

    const synth = window.speechSynthesis;

    function speak(readback) {
      if (!synth || !app.settings.speak) return;
      synth.cancel();
      const words = new SpeechSynthesisUtterance(spokenForm(readback));
      words.lang = app.settings.voiceLang;
      synth.speak(words);
    }

    // ---- Voice input (FR-AI-02) ----

    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    const VOICE_ERRORS = {
      "not-allowed": "The microphone is blocked. Allow it in the browser, or type.",
      "service-not-allowed": "The browser does not allow speech recognition here. Typing still works.",
      "audio-capture": "No microphone found. Typing still works.",
      "no-speech": "Nothing heard. Try again, or type.",
      network: "Speech recognition needs the internet. Typing still works.",
    };
    let recognition = null; // while listening

    function stopListening() {
      const r = recognition;
      recognition = null; // its later events are ignored
      $("command-mic").setAttribute("aria-pressed", "false");
      $("command-mic").textContent = "Speak";
      if (r) r.abort();
    }

    function startListening() {
      if (app.isLive()) return refuse("(voice)");
      if (busy) return;
      if (synth) synth.cancel(); // or the microphone hears the readback
      const r = new Recognition();
      r.lang = app.settings.voiceLang;
      r.interimResults = true;
      let words = "";
      r.onresult = (e) => {
        if (r !== recognition) return;
        const results = [...e.results];
        words = results.map((x) => x[0].transcript).join(" ").replace(/\s+/g, " ").trim();
        input.value = words;
        if (results.every((x) => x.isFinal)) submit(words);
      };
      r.onerror = (e) => {
        if (r !== recognition) return;
        stopListening();
        hint(VOICE_ERRORS[e.error] || "Speech recognition failed. Typing still works.");
      };
      r.onend = () => {
        if (r !== recognition) return;
        stopListening();
        hint(words ? "Check the words, then press Enter." : VOICE_ERRORS["no-speech"]);
      };
      recognition = r;
      $("command-mic").setAttribute("aria-pressed", "true");
      $("command-mic").textContent = "Stop";
      hint("Listening…");
      try {
        r.start();
      } catch {
        stopListening();
        hint("Speech recognition failed. Typing still works.");
      }
    }

    // ---- Keyboard and history (FR-AI-01) ----

    function remember(text) {
      if (history.at(-1) !== text) history.push(text);
      if (history.length > C.HISTORY) history.shift();
      historyAt = history.length;
      draft = "";
    }

    function recall(step) {
      const to = historyAt + step;
      if (to < 0 || to > history.length) return;
      if (historyAt === history.length) draft = input.value;
      historyAt = to;
      input.value = history[to] ?? draft;
      input.setSelectionRange(input.value.length, input.value.length);
    }

    input.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
      e.preventDefault();
      recall(e.key === "ArrowUp" ? -1 : 1);
    });
    addEventListener("keydown", (e) => {
      if (e.key !== "/" || e.ctrlKey || e.altKey || e.metaKey || e.target.closest?.("input:not([type=radio], [type=checkbox], [type=range]), select, textarea")) return;
      e.preventDefault();
      input.focus();
    });

    // ---- Set-up ----

    input.maxLength = C.TEXT_MAX;
    input.placeholder = "IndiGo 6516, climb flight level 360   ( / )";
    $("command-form").addEventListener("submit", (e) => {
      e.preventDefault();
      submit(input.value);
    });
    const dropPending = () => {
      clarifier.clear("cancelled");
      hint("Instruction dropped.");
    };
    $("pending-cancel").addEventListener("click", () => {
      dropPending();
      input.focus();
    });
    // While a question is open, Escape only drops it. The next one deselects the aircraft (app.js).
    addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || !clarifier.pending()) return;
      e.stopImmediatePropagation();
      dropPending();
    }, { capture: true });
    $("warning-execute").addEventListener("click", () => settleWarning(true));
    $("warning-cancel").addEventListener("click", () => settleWarning(false));

    $("voice-lang").replaceChildren(...Object.entries(C.LANGUAGES).map(([code, name]) => new Option(name, code)));
    $("voice-lang").value = app.settings.voiceLang;
    $("voice-lang").addEventListener("change", (e) => {
      app.settings.voiceLang = e.target.value;
      app.saveSettings();
    });
    $("speak").checked = app.settings.speak;
    $("speak").addEventListener("change", (e) => {
      app.settings.speak = e.target.checked;
      app.saveSettings();
      if (synth && !e.target.checked) synth.cancel();
    });
    $("speak-field").hidden = !synth;
    if (Recognition) {
      $("command-mic").addEventListener("click", () => (recognition ? stopListening() : startListening()));
    } else {
      $("command-mic").hidden = true;
      $("voice-field").hidden = !synth; // it also chooses the readback voice
      hint("This browser has no voice input. Typing still works.");
    }
    ATC.site.addPrivacyNotice(document.querySelector(".command-options")); // FR-PUB-10
    showAiStatus();

    return {
      /** The traffic was replaced or its mode changed: nothing said before may run now. */
      reset() {
        traffic++;
        clarifier.clear("reset");
        stopListening();
        settleWarning(false);
      },
    };
  }

  ATC.command = { createCommandBar, createClarifier, spokenForm, sourceLabel, toInstruction, stillFits };
})();
