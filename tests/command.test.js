/* tests/command.test.js: tests for the pending instruction of web/js/command.js
 * (FR-AI-16, SRS 13.1).
 *
 * Run with: node tests/command.test.js
 *
 * The clarifier is tested without a page or server: ask() gets a pending text and
 * the server's question, and receive() says what would be sent for the next input.
 */
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
for (const file of ["config", "geo", "command"]) require(path.join(__dirname, "..", "web", "js", file + ".js"));
const { config, command } = ATC;

// A clock that the tests move by hand.
let now = 0;
let timers = [];
globalThis.setTimeout = (run, ms) => {
  timers.push({ run, at: now + ms });
  return timers.at(-1);
};
globalThis.clearTimeout = (timer) => (timers = timers.filter((t) => t !== timer));
function wait(ms) {
  now += ms;
  const due = timers.filter((t) => t.at <= now);
  timers = timers.filter((t) => t.at > now);
  for (const t of due) t.run();
}

const WHO = "Which aircraft?";
const GONE = "IGO99 is not on the radar. Which aircraft?";
const LEVEL = "Which level?";
const HEADING = "Which heading?";
const SPEED = "What speed?";
const TO_BY = "To 2000 feet, or by 2000 feet?";

/** A clarifier with one open question, and the changes it reported. */
function asked(text, question) {
  const changes = [];
  const clarifier = command.createClarifier((pending, reason) => changes.push([pending && pending.question, reason]));
  assert.equal(clarifier.ask(text, question), true, question);
  return { ...clarifier, changes };
}

const tests = {
  "an answer fills the gap"() {
    for (const [text, question, said, sent] of [
      ["climb fl 360", WHO, "IndiGo 6516", "indigo 6516, climb fl 360"],
      ["climb fl 360", WHO, "Speed bird two two.", "speed bird two two, climb fl 360"],
      ["climb fl 360", WHO, "IGO6516", "igo6516, climb fl 360"],
      ["climb fl 360", WHO, "uh, Air India 101 please", "air india 101, climb fl 360"],
      ["all indigo climb fl 360", WHO, "IndiGo 6516", "indigo 6516, climb fl 360"],
      ["indigo 99 climb fl 360", GONE, "IndiGo 6516", "indigo 6516, climb fl 360"],
      ["climb fl 360, indigo 99", GONE, "IndiGo 6516", "indigo 6516, climb fl 360"],
      ["igo6516, climb fl", LEVEL, "three four zero", "igo6516, climb to fl three four zero"],
      ["igo6516, climb fl", LEVEL, "level three four zero", "igo6516, climb to fl three four zero"],
      ["igo6516, climb fl", LEVEL, "flight level 340", "igo6516, climb to fl 340"],
      ["igo6516, descend fl", LEVEL, "8,000", "igo6516, descend to 8,000 feet"],
      ["igo6516, descend", LEVEL, "eight thousand feet", "igo6516, descend to eight thousand feet"],
      ["igo6516, climb", LEVEL, "FL340", "igo6516, climb to fl 340"],
      ["igo6516, climb", LEVEL, "340", "igo6516, climb to 340"],
      ["igo6516, climb to and turn left heading 270", LEVEL, "360", "igo6516, climb to 360 and turn left heading 270"],
      ["igo6516, climb and maintain", LEVEL, "fl 360", "igo6516, climb and maintain to fl 360"],
      ["igo6516, maintain", LEVEL, "fl 360", "igo6516, maintain fl 360"],
      ["igo6516, descend by", LEVEL, "2000 feet", "igo6516, descend by 2000 feet"],
      ["igo6516, turn right", HEADING, "zero niner zero", "igo6516, turn right heading zero niner zero"],
      ["igo6516, turn right heading 09 or 0", HEADING, "heading 090", "igo6516, turn right heading 090"],
      ["igo6516, fly heading", HEADING, "fly heading 090", "igo6516, fly heading 090"],
      ["igo6516, turn left", HEADING, "20 degrees", "igo6516, turn left 20 degrees"],
      ["igo6516, turn left 240, climb fl 360", HEADING, "240", "igo6516, turn left heading 240, climb fl 360"],
      ["igo6516, reduce speed to", SPEED, "two five zero knots", "igo6516, reduce speed to two five zero knots"],
      ["igo6516, reduce", SPEED, "speed 250", "igo6516, reduce 250 knots"],
      ["igo6516, turn left", "Turn by how many degrees?", "twenty", "igo6516, turn left twenty degrees"],
      ["igo6516, turn 30 degrees", "Turn left or right?", "to the right", "igo6516, turn right 30 degrees"],
      ["igo6516", "What is the instruction?", "Climb FL360", "igo6516, climb fl360"],
      ["igo6516, climb fl 240", "IGO6516 is at FL300. FL240 would be a descent, not a climb. Confirm?", "Affirm", "igo6516, descend fl 240"],
    ]) {
      const clarifier = asked(text, question);
      assert.deepEqual(clarifier.receive(said), { send: sent, answered: true }, `${text} + ${said}`);
      assert.equal(clarifier.pending(), null, "answered once");
    }
  },

  "to or by"() {
    const text = "indigo 2000 descend 2000 feet"; // the flight number stays
    for (const [said, sent] of [["by", "by 2000"], ["bye", "by 2000"], ["To.", "to 2000"], ["two", "to 2000"], ["by 2,000 feet", "by 2,000"], ["to three thousand", "to three thousand"]]) {
      assert.equal(asked(text, TO_BY).receive(said).send, `indigo 2000 descend ${sent} feet`, said);
    }
  },

  "what is missing is known"() {
    for (const [question, missing] of [[WHO, "aircraft"], [GONE, "aircraft"], [LEVEL, "level"], [HEADING, "heading"], [SPEED, "speed"], [TO_BY, "to or by"]]) {
      assert.equal(asked("climb", question).pending().missing, missing);
    }
  },

  "a new command replaces the pending one"() {
    for (const [text, question, said] of [
      ["climb fl 360", WHO, "Emirates 511 descend flight level 300"],
      ["climb fl 360", WHO, "go six five one six up to 360"], // heard in the first real transcripts
      ["climb fl 360", WHO, "speed 250"],
      ["igo6516, climb fl", LEVEL, "IndiGo 6516 climb flight level 340"],
      ["igo6516, climb", LEVEL, "turn left heading 270"],
      ["igo6516, turn left", HEADING, "Emirates 511 turn left heading 270"],
      ["igo6516, reduce speed", SPEED, "climb 360"],
      ["igo6516, descend 2000 feet", TO_BY, "descend by 3000 feet"],
      ["igo6516", "What is the instruction?", "Emirates 511 climb FL360"],
    ]) {
      const clarifier = asked(text, question);
      assert.deepEqual(clarifier.receive(said), { send: said, answered: false }, said);
      assert.deepEqual(clarifier.changes.at(-1), [null, "replaced"]);
    }
  },

  "other words are not sent and the question stays"() {
    for (const [question, said] of [[WHO, "hello"], [WHO, "6516"], [LEVEL, "IndiGo 6516"], [LEVEL, "by"], [TO_BY, "yes"], [TO_BY, "340"]]) {
      const clarifier = asked("igo6516, climb", question);
      assert.deepEqual(clarifier.receive(said), { again: true }, said);
      assert.equal(clarifier.pending().question, question);
    }
  },

  "no and cancel drop it"() {
    for (const said of ["no", "Cancel.", "never mind"]) {
      const clarifier = asked("climb fl 360", WHO);
      assert.deepEqual(clarifier.receive(said), { drop: true });
      assert.equal(clarifier.pending(), null);
    }
    const clarifier = asked("climb fl 360", WHO); // Escape and the button
    clarifier.clear("cancelled");
    assert.deepEqual(clarifier.changes, [[WHO, "asked"], [null, "cancelled"]]);
  },

  "it expires"() {
    assert.equal(config.COMMAND_BAR.PENDING_MS, 30_000);
    const clarifier = asked("climb fl 360", WHO);
    wait(20_000);
    clarifier.receive("hello"); // does not buy more time
    wait(9_999);
    assert.equal(clarifier.pending().question, WHO);
    wait(1);
    assert.equal(clarifier.pending(), null);
    assert.deepEqual(clarifier.changes.at(-1), [null, "expired"]);
    assert.deepEqual(clarifier.receive("IndiGo 6516"), { send: "IndiGo 6516" }, "no longer an answer");
  },

  "a second question gets its own 30 s"() {
    const clarifier = asked("climb", WHO);
    wait(20_000);
    const { send } = clarifier.receive("IndiGo 6516");
    clarifier.ask(send, LEVEL);
    wait(20_000);
    assert.equal(clarifier.receive("360").send, "indigo 6516, climb to 360");
    wait(60_000);
    assert.equal(timers.length, 0);
  },

  "a question without a gap is not kept"() {
    const clarifier = command.createClarifier(() => {});
    assert.equal(clarifier.ask("blah", "I did not understand all of that. Please say it again."), false);
    assert.equal(clarifier.pending(), null);
  },

  "a completed text over the limit is not sent"() {
    const clarifier = asked(`climb ${"x".repeat(config.COMMAND_BAR.TEXT_MAX)}`, WHO);
    assert.equal(clarifier.receive("IndiGo 6516").send, "IndiGo 6516");
  },
};

let failed = 0;
for (const [name, test] of Object.entries(tests)) {
  timers = [];
  try {
    test();
    console.log(`ok    ${name}`);
  } catch (err) {
    failed++;
    console.log(`FAIL  ${name}\n${err.message}`);
  }
}
console.log(failed ? `${failed} of ${Object.keys(tests).length} failed` : `All ${Object.keys(tests).length} tests passed`);
process.exitCode = failed ? 1 : 0;
