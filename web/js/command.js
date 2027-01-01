/* web/js/command.js: typed and spoken commands for simulated aircraft (SRS 9.1).
 *
 * One command goes through these steps:
 *   submit()      refuse in live mode, or send the text and the traffic to the server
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

  // FR-AI-07: why the rules answered instead of Gemini (fallback_reason, SRS 11.2).
  const FALLBACK = {
    no_key: "Gemini not configured",
    rate_limited: "Gemini rate-limited",
    timeout: "Gemini timed out",
    error: "Gemini error",
  };

  function sourceLabel({ source, fallback_reason: reason, model }) {
    if (source === "gemini") return `Gemini (${model})`;
    return reason ? `rules (${FALLBACK[reason] || reason})` : "rules";
  }

  // ---- Answers to a question (FR-AI-16) -------------------------------------
  //
  // The server asks in fixed words (ai/schema.py). The answer is put where it is
  // missing in the normalised text, and the whole instruction is sent again, so a
  // completed command passes the same guardrails as any other.

  const VERB = /\b(?:climb|descend|maintain|turn|fly|heading|left|right|reduce|increase|speed)\b/;
  const LEVEL_VERB = /\b(?:climb|descend|maintain)\b(?: (?:to|at)\b)?(?! (?:to |at )?(?:fl )?\d)/;
  const YES = /^(?:yes|yeah|ok|okay|confirm|confirmed|affirm|affirmative)$/;
  const NO = /^(?:no|negative|cancel|disregard|never mind)$/;

  /** Put `value` after the first match of `place`, or at the end. */
  const insert = (text, place, value) => (place.test(text) ? text.replace(place, (m) => `${m} ${value}`) : `${text} ${value}`);

  /** Remove a callsign from the start or the end. Null if it is not clear where it is. */
  function dropCallsign(text) {
    const verb = text.search(VERB);
    if (verb > 0 && /\d\w*,? *$/.test(text.slice(0, verb))) return text.slice(verb);
    const comma = text.lastIndexOf(",");
    return comma > 0 && !VERB.test(text.slice(comma)) ? text.slice(0, comma) : null;
  }

  /** [question, function (pending text, answer) -> full text, or null if it is not an answer] */
  const QUESTIONS = [
    [/is not on the radar\. Which aircraft\?$/, (text, a) => {
      const rest = VERB.test(a) ? null : dropCallsign(text);
      return rest && `${a}, ${rest}`;
    }],
    [/^Which aircraft\?$/, (text, a) => (VERB.test(a) ? null : `${a}, ${text}`)],
    [/^Which level\?$/, (text, a) => (VERB.test(a) ? null : insert(text, LEVEL_VERB, a))],
    [/^Which heading\?$/, (text, a) => {
      const value = a.replace(/^(?:fly )?heading /, "");
      if (VERB.test(value)) return null;
      const words = /degrees?$/.test(value) ? value : `heading ${value}`;
      const turn = /\bturn (left|right)\b(?: heading\b(?! \d)| \d+\b)?(?! heading)/;
      if (turn.test(text)) return text.replace(turn, (_, side) => `turn ${side} ${words}`);
      const fly = /\b(?:fly )?heading\b(?! \d)/;
      return fly.test(text) ? text.replace(fly, `fly ${words}`) : `${text}, fly ${words}`;
    }],
    [/^What speed\?$/, (text, a) => {
      const value = a.replace(/^speed /, "");
      return VERB.test(value) ? null : insert(text, /\b(?:speed|(?:reduce|increase)(?! speed))\b(?: (?:to|at)\b)?(?! (?:to |at )?\d)/, value);
    }],
    [/^Turn left or right\?$/, (text, a) => {
      const side = a.match(/^(?:turn )?(?:to the )?(left|right)$/);
      return side && text.replace(/\bturn\b/, `turn ${side[1]}`);
    }],
    [/^What is the instruction\?$/, (text, a) => (VERB.test(a) && a.search(VERB) === 0 ? `${text}, ${a}` : null)],
    // "FL240 would be a descent, not a climb. Confirm?": yes means the other verb (FR-AI-10).
    [/Confirm\?$/, (text, a) => {
      const swapped = text.replace(/\b(climb|descend)\b/, (verb) => (verb === "climb" ? "descend" : "climb"));
      return YES.test(a) && swapped !== text ? swapped : null;
    }],
  ];

  /** The pending instruction completed with an answer, or null if the text is a new command. */
  function complete(pending, answer) {
    const words = answer.toLowerCase().replace(/[.,!?]+$/, "").trim();
    const question = QUESTIONS.find(([pattern]) => pattern.test(pending.question));
    return (question && question[1](pending.text, words)) || null;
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
    let pending = null; // {question, text}: an instruction waiting for an answer
    let warned = null; // {id, answer, aircraftId}: waiting for Execute anyway or Cancel

    const hint = (text) => ($("command-hint").textContent = text);
    const logLine = (text) => app.logEvent("instruction", text);

    // ---- Server ----

    async function request(path, body) {
      const options = body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
      const response = await fetch(path, { ...options, signal: AbortSignal.timeout(C.TIMEOUT_MS) });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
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
        .then(() => request("/api/command/outcome", { id, executed, safety_warning: safetyWarning }))
        .catch(() => console.warn("command outcome not saved"));
    }

    async function showAiStatus() {
      let text;
      try {
        const s = await request("/api/ai/status");
        text = s.key_set ? `Gemini key set · ${s.model}` : `No Gemini key, using rules · ${s.model} not in use`;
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
      pending = null;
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

      if (pending && NO.test(typed.toLowerCase().replace(/[.!]$/, ""))) {
        pending = null;
        return hint("Instruction dropped.");
      }
      const completed = pending && complete(pending, typed);
      const text = completed && completed.length <= C.TEXT_MAX ? completed : typed;
      pending = null;

      const sentTraffic = traffic;
      const ids = new Map(app.aircraft().map((a) => [a.cs, a.id]));
      busy = true;
      $("command-send").disabled = true;
      hint("Working…");
      let answer;
      try {
        answer = await request("/api/command", { text, context: context() });
      } catch {
        show({ status: "error", main: NO_SERVER, text: typed });
        logLine("Command failed: no answer from the server");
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
      if (answer.status !== "clarify" || !QUESTIONS.some(([pattern]) => pattern.test(answer.clarification))) return;
      // Name the selected aircraft, so that selecting another one does not redirect the instruction.
      const text = answer.assumed_selected ? `${answer.callsign}, ${answer.normalized}` : answer.normalized;
      pending = { question: answer.clarification, text };
      hint("Answer the question, or give a new command. “Cancel” drops it.");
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
    showAiStatus();

    return {
      /** The traffic was replaced or its mode changed: nothing said before may run now. */
      reset() {
        traffic++;
        pending = null;
        stopListening();
        settleWarning(false);
      },
    };
  }

  ATC.command = { createCommandBar, complete, spokenForm, sourceLabel, toInstruction, stillFits };
})();
