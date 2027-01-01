/* tests/conflict.test.js: tests for web/js/conflict.js (SRS 13.1).
 *
 * Run with: node tests/conflict.test.js
 *
 * First some small cases with known answers, then 200 random scenarios: 12
 * background aircraft plus one injected pair. In every scenario the injected
 * conflict must be detected, and every suggested resolution must keep the pair
 * separated when flown forward 5 minutes by the simulator in 0.5 s steps.
 * Scenarios are seeded, so a failure can be repeated.
 */
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
for (const file of ["config", "geo", "sim", "conflict"]) require(path.join(__dirname, "..", "web", "js", file + ".js"));
const { config, geo, sim, conflict } = ATC;

const SEP = { ...config.SEPARATION.sim, lowFilter: true };
const SCENARIOS = 200;
const BACKGROUND = 12;
const FLY_S = 300;
const FLY_STEP_S = 0.5;

/** Small seeded random generator (mulberry32). */
function seededRandom(seed) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

let nextId = 1;
/** A steady aircraft at FL300, 480 kt, heading east, with overrides. */
function plane(fields) {
  const ac = { id: "T" + nextId, cs: "TST" + nextId++, x: 0, y: 0, alt: 30000, gs: 480, hdg: 90, vs: 0, tHdg: null, tAlt: null, tGs: null,
    turnDir: null, ground: false, src: "sim", trail: [], type: "", squawk: "", ...fields };
  ac.tHdg ??= ac.hdg;
  ac.tAlt ??= ac.alt;
  ac.tGs ??= ac.gs;
  return ac;
}
/** Two aircraft head-on, `nm` apart, closing at 960 kt. */
const headOn = (nm, a = {}, b = {}) => [plane({ x: -nm / 2, ...a }), plane({ x: nm / 2, hdg: 270, ...b })];

/** Fly copies of the aircraft; return the seconds at which any watched pair is unseparated. */
function breaches(aircraft, pairs, sep) {
  const now = new Map(aircraft.map((a) => [a.id, { ...a }]));
  const times = [];
  for (let t = FLY_STEP_S; t <= FLY_S; t += FLY_STEP_S) {
    for (const a of now.values()) sim.advance(a, FLY_STEP_S);
    for (const [p, q] of pairs) {
      const a = now.get(p);
      const b = now.get(q);
      if (geo.distance(a, b) < sep.h && Math.abs(a.alt - b.alt) < sep.v) times.push(t);
    }
  }
  return times;
}
const applied = (aircraft, resolution) =>
  aircraft.map((a) => {
    const step = resolution.steps.find((s) => s.id === a.id);
    return step ? conflict.withCommand(a, step.cmd) : a;
  });

const tests = {
  "CPA formula: crossing, clamped to 0 and T, no relative motion"() {
    const crossing = conflict.cpa(10, 3, -0.1, 0, 300);
    assert.ok(Math.abs(crossing.t - 100) < 1e-9 && Math.abs(crossing.d - 3) < 1e-9);
    assert.equal(conflict.cpa(10, 0, 0.1, 0, 300).t, 0); // moving apart
    assert.equal(conflict.cpa(100, 0, -0.1, 0, 300).t, 300); // beyond look-ahead
    assert.deepEqual(conflict.cpa(3, 4, 0, 0, 300), { t: 0, d: 5 });
  },

  "FR-CON-01: prediction matches the simulator for turns, climbs and speed"() {
    for (const f of [{}, { tHdg: 200 }, { tHdg: 120, turnDir: "left" }, { tAlt: 36000 }, { tAlt: 24300 }, { tGs: 300 }, { tHdg: 10, tAlt: 20000, tGs: 250 }]) {
      const ac = plane(f);
      const before = structuredClone(ac);
      const p = conflict.predict(ac, 300);
      assert.deepEqual(ac, before, "prediction must not move the aircraft");
      assert.equal(p.x.length, 61);
      const flown = { ...ac };
      for (let k = 1; k <= 60; k++) {
        sim.advance(flown, 5);
        for (const key of ["x", "y", "alt"]) assert.ok(Math.abs(p[key][k] - flown[key]) < 1e-6, `${key} at step ${k} for ${JSON.stringify(f)}`);
      }
    }
  },

  "FR-CON-01: with no clearance, track and vertical rate are held and altitude is clamped"() {
    const live = { ...plane({ alt: 44000, vs: 1200 }), tHdg: null, tAlt: null, tGs: null };
    const p = conflict.predict(live, 300);
    assert.equal(p.alt[6], 44600);
    assert.equal(p.alt[60], 45000);
    assert.ok(Math.abs(p.x[60] - 40) < 1e-9 && Math.abs(p.y[60]) < 1e-9);
  },

  "FR-AI-13: a forced turn direction is flown the long way round, and predicted so"() {
    for (const [turn, sign] of [["left", -1], ["right", 1]]) {
      const world = sim.createWorld({ rangeNm: 60, traffic: 4 });
      const ac = plane({ tHdg: 90 });
      world.instruct(ac, { heading: 90 + sign * -30, turn }); // 30 degrees away, but the other way
      assert.equal(ac.turnDir, turn);
      const p = conflict.predict(ac, 300);
      const flown = { ...ac };
      let turned = 0;
      for (let k = 1; k <= 60; k++) {
        const before = flown.hdg;
        sim.advance(flown, 5);
        turned += geo.angleDiff(before, flown.hdg);
        assert.ok(Math.hypot(p.x[k] - flown.x, p.y[k] - flown.y) < 1e-6, `${turn}, step ${k}`);
      }
      assert.ok(Math.abs(turned - sign * 330) < 1e-6, `turned ${turned}`);
      assert.equal(flown.turnDir, null);
      assert.deepEqual(conflict.withCommand(plane({ id: ac.id, cs: ac.cs }), { heading: 90 + sign * -30, turn }), ac);
    }
  },

  "FR-AI-12: only conflicts that the instruction would add are reported, and nothing moves"() {
    const old = headOn(40, { y: 100 }, { y: 100 });
    const climber = plane({ alt: 28000, x: -20 });
    const other = plane({ x: 20, hdg: 270, alt: 31000 });
    const chaser = plane({ x: -8, y: -100 });
    const ahead = plane({ y: -100 });
    const all = [...old, climber, other, chaser, ahead];
    const before = structuredClone(all);
    const found = (ac, cmd) => conflict.newConflicts(all, ac.id, cmd, SEP).map((c) => [c.a, c.b]);
    assert.deepEqual(found(climber, { altitude: 31000 }), [[climber.id, other.id]]);
    assert.deepEqual(found(climber, { altitude: 29000 }), []);
    assert.deepEqual(found(chaser, { speed: 600 }), [[chaser.id, ahead.id]]); // speed counts too
    assert.deepEqual(found(old[0], { speed: 470 }), []); // predicted already
    assert.deepEqual(all, before);
  },

  "FR-CON-02: ground and low traffic are ignored; the low filter can be off"() {
    assert.equal(conflict.detect(headOn(20, { ground: true }), SEP).length, 0);
    const low = headOn(20, { alt: 2400 }, { alt: 2400 });
    assert.equal(conflict.detect(low, SEP).length, 0);
    assert.equal(conflict.detect(low, { ...SEP, lowFilter: false }).length, 1);
  },

  "FR-CON-04: head-on conflict is timed and measured"() {
    const [c] = conflict.detect(headOn(40, {}, { alt: 30600 }), SEP);
    assert.equal(c.lost, false);
    assert.equal(c.tLoss, 135); // 35 NM to close at 0.2667 NM/s is 131.25 s, next step 135
    assert.equal(c.tMin, 150);
    assert.ok(c.minDist < 1e-6);
    assert.equal(c.vGap, 600);
  },

  "FR-CON-04: vertical separation prevents a conflict, exactly at the minimum too"() {
    assert.equal(conflict.detect(headOn(40, {}, { alt: 31000 }), SEP).length, 0);
    assert.equal(conflict.detect(headOn(40, {}, { alt: 31000 }), { ...SEP, v: 2000 }).length, 1);
  },

  "FR-CON-03: a cleared speed increase or a turn into traffic is not filtered out"() {
    // Same track, 8 NM behind, same speed now but cleared to go 120 kt faster.
    assert.equal(conflict.detect([plane({ x: -8 }), plane({})], SEP).length, 0);
    assert.equal(conflict.detect([plane({ x: -8, tGs: 600 }), plane({})], SEP).length, 1);
    // Parallel tracks 10 NM apart; one turns across the other.
    assert.equal(conflict.detect([plane({}), plane({ y: 10 })], SEP).length, 0);
    assert.equal(conflict.detect([plane({}), plane({ y: 10, x: 6, tHdg: 200 })], SEP).length, 1);
  },

  "FR-CON-05: losses come first, then the earliest conflict"() {
    const far = headOn(50, { y: 100 }, { y: 100 });
    const near = headOn(30, { y: 200 }, { y: 200 });
    const lost = headOn(4);
    const list = conflict.detect([...far, ...near, ...lost], SEP);
    assert.deepEqual(list.map((c) => c.a), [lost[0].id, near[0].id, far[0].id]);
    assert.deepEqual(list.map((c) => c.lost), [true, false, false]);
  },

  "FR-CON-07, 10: cheapest first, two suggestions, ATC wording"() {
    const [c] = conflict.analyse(headOn(40, { cs: "IGO204" }, { cs: "AIC101" }), SEP);
    assert.deepEqual(c.resolutions.map((r) => r.text), ["IGO204, climb FL310", "IGO204, descend FL290"]);
    const [low] = conflict.analyse(headOn(40, { cs: "AIC101", alt: 9000 }, { alt: 9000 }), SEP);
    assert.equal(low.resolutions[1].text, "AIC101, descend 8000 ft");
  },

  "FR-CON-07: a fix that would hit other traffic is refused; turns come next"() {
    const pair = headOn(40, { cs: "SEJ143" });
    // Traffic above and below both aircraft blocks every level change.
    const blockers = [-1, 1].flatMap((side) => [29000, 31000, 28000, 32000].map((alt) => plane({ x: side * 20, alt, hdg: side < 0 ? 90 : 270 })));
    const list = conflict.analyse([...pair, ...blockers], SEP);
    const c = list.find((x) => x.a === pair[0].id && x.b === pair[1].id);
    for (const r of c.resolutions) assert.match(r.text, /turn (left|right) heading \d{3}$/);
    assert.ok(c.resolutions.length > 0);
  },

  "FR-CON-07: levels stay within 3,000 to 43,000 ft"() {
    for (const [alt, banned] of [[43000, /climb/], [3000, /descend/]]) {
      const [c] = conflict.analyse(headOn(40, { alt }, { alt }), SEP);
      assert.equal(c.resolutions.length, 2);
      for (const r of c.resolutions) assert.doesNotMatch(r.text, banned);
    }
  },

  "FR-CON-08: both aircraft move when one alone is not enough"() {
    // 2,000 ft needed, too close for one aircraft to manage it in time.
    const sep = { ...SEP, v: 2000 };
    const list = [];
    for (let nm = 10; nm <= 40; nm += 0.5) {
      const pair = headOn(nm);
      const [c] = conflict.analyse(pair, sep);
      for (const r of c.resolutions.filter((x) => x.steps.length === 2)) {
        list.push(r);
        assert.ok(r.cost >= 3 && r.cost <= 5);
        const late = breaches(applied(pair, r), [[c.a, c.b]], sep).filter((t) => !c.lost || t > 60);
        assert.deepEqual(late, []);
      }
    }
    assert.ok(list.length > 0, "no combined manoeuvre was ever suggested");
  },

  "FR-CON-09: after a loss, separation returns within 60 s and holds"() {
    let suggested = 0;
    for (let seed = 1; seed <= 50; seed++) {
      const rnd = seededRandom(seed);
      const pair = [plane({ hdg: rnd() * 360 }), plane({ x: rnd() * 3, y: rnd() * 3, hdg: rnd() * 360, alt: 30000 + Math.round(rnd() * 9) * 100 })];
      const [c] = conflict.analyse(pair, SEP);
      assert.equal(c.lost, true);
      for (const r of c.resolutions) {
        suggested++;
        assert.deepEqual(breaches(applied(pair, r), [[c.a, c.b]], SEP).filter((t) => t > 60), [], `seed ${seed}: ${r.text}`);
      }
    }
    assert.ok(suggested >= 50);
  },

  "FR-CON-03: stage A never hides a conflict that stage B would find"() {
    let compared = 0;
    for (let seed = 1; seed <= 60; seed++) {
      const rnd = seededRandom(1000 + seed);
      const world = sim.createWorld({ rangeNm: 60, traffic: 30, rng: rnd });
      world.seed();
      for (const ac of world.aircraft) {
        if (rnd() < 0.4) world.instruct(ac, { heading: rnd() * 360, turn: rnd() < 0.5 ? "left" : undefined });
        if (rnd() < 0.4) world.instruct(ac, { speed: 160 + rnd() * 360 });
        if (rnd() < 0.4) world.instruct(ac, { altitude: 24000 + Math.round(rnd() * 8) * 1000 });
      }
      const tracks = conflict.predictAll(world.aircraft, SEP);
      let all = 0;
      tracks.forEach((A, i) => tracks.slice(i + 1).forEach((B) => (all += conflict.checkPair(A, B, SEP) ? 1 : 0)));
      assert.equal(conflict.detect(world.aircraft, SEP).length, all, `seed ${seed}`);
      compared += all;
    }
    assert.ok(compared > 100);
  },
};

/** One random scenario. Throws on failure; returns the number of suggestions flown. */
function runScenario(seed) {
  const world = sim.createWorld({ rangeNm: 60, traffic: BACKGROUND + 2, rng: seededRandom(seed) });
  world.seed(); // 12 background aircraft, then the injected pair last
  const aircraft = world.aircraft;
  assert.equal(aircraft.length, BACKGROUND + 2);
  const [p, q] = aircraft.slice(-2).map((a) => a.id);
  const c = conflict.analyse(aircraft, SEP).find((x) => x.a === p && x.b === q);
  assert.ok(c, "injected conflict not detected");
  assert.ok(c.resolutions.length > 0, "no resolution suggested");
  for (const r of c.resolutions) {
    // The pair, plus every aircraft that moved against all the others.
    const movedIds = r.steps.map((s) => s.id);
    const pairs = [[p, q]];
    for (const m of movedIds) for (const a of aircraft) if (a.id !== p && a.id !== q) pairs.push([m, a.id]);
    // Background aircraft below the low-traffic filter are ignored by design.
    const watched = pairs.filter((ids) => ids.every((id) => aircraft.find((a) => a.id === id).alt >= config.CONFLICT.LOW_TRAFFIC_FT));
    assert.deepEqual(breaches(applied(aircraft, r), watched, SEP), [], `separation lost after "${r.text}"`);
  }
  return c.resolutions.length;
}

let failed = 0;
for (const [name, run] of Object.entries(tests)) {
  try {
    run();
    console.log("ok    " + name);
  } catch (err) {
    failed++;
    console.log(`FAIL  ${name}\n      ${err.message}`);
  }
}

let passed = 0;
let flown = 0;
for (let seed = 1; seed <= SCENARIOS; seed++) {
  try {
    flown += runScenario(seed);
    passed++;
  } catch (err) {
    console.log(`FAIL  scenario ${seed}: ${err.message}`);
  }
}
console.log(`\nScenarios: ${passed}/${SCENARIOS} passed, ${flown} resolutions flown for 5 minutes`);
console.log(`Other tests: ${Object.keys(tests).length - failed}/${Object.keys(tests).length} passed`);
process.exitCode = failed || passed < SCENARIOS ? 1 : 0;
