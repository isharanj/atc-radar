/* tests/live.test.js: tests for live traffic and its recorded fallback, web/js/live.js and
 * web/js/replay.js (FR-LIV-03, 06, 08, 09, 11, 12; SRS 13.1).
 *
 * Run with: node tests/live.test.js
 *
 * The clock, the timers and fetch are played by this file, so nothing uses the internet.
 * The last tests read the real recording in web/data/.
 */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const zlib = require("node:zlib");
const WEB = path.join(__dirname, "..", "web");
for (const file of ["config", "geo", "replay", "live"]) require(path.join(WEB, "js", file + ".js"));
const { config, geo, live, replay } = ATC;
const L = config.LIVE;
const { VIDP, EGLL } = config.AIRPORTS;

// ---- A clock that the tests move by hand ----

let now = 0;
let timers = [];
globalThis.setTimeout = (run, ms) => {
  timers.push({ run, at: now + ms });
  return timers.at(-1);
};
globalThis.clearTimeout = (timer) => (timers = timers.filter((t) => t !== timer));
const settle = () => new Promise((done) => setImmediate(() => setImmediate(() => setImmediate(done))));
/** Let time pass, one second at a time, with everything that falls due in it. */
async function wait(seconds) {
  for (let i = 0; i < seconds; i++) {
    now += 1000;
    const due = timers.filter((t) => t.at <= now);
    timers = timers.filter((t) => t.at > now);
    for (const t of due) t.run();
    await settle();
  }
}

// ---- A server that the tests control ----

let server; // {status, source, ac}: what /api/adsblol answers; null = nothing answers at all
let slowMs = 0; // how long the feed routes take
let asked; // addresses of the feed requests
globalThis.fetch = async (url) => {
  if (!server) throw new TypeError("no network");
  if (url === "/api/health") return Response.json({ ok: true });
  asked.push(url);
  if (slowMs) await new Promise((done) => setTimeout(done, slowMs));
  if (server.status !== 200) return Response.json({ error: "x" }, { status: server.status });
  return Response.json({ ac: server.ac }, { headers: { "X-Feed-Source": server.source } });
};
const up = (source) => ({ status: 200, source, ac: [{ hex: "abc123", flight: "AIC1", lat: VIDP.lat, lon: VIDP.lon + 0.2, alt_baro: 9000, gs: 300, track: 90, baro_rate: 0, seen_pos: 0 }] });
const down = (status) => ({ status });

// ---- A small recording: 100 s long, one aircraft for all of it and one that leaves ----

const difference = (list) => list.map((n, i) => n - (i ? list[i - 1] : 0));
const columns = (reports) => Object.fromEntries(["t", "lat", "lon", "alt", "gs", "hdg", "vs", "ground"].map((name, i) => [name, difference(reports.map((r) => r[i]))]));
const RECORDING = {
  airport: "EGLL", start: Date.UTC(2027, 0, 1, 14, 23, 20) / 1000, duration_s: 100,
  aircraft: [
    // t is in 0.1 s. Crosses north (350° to 10°) in the first ten seconds.
    { id: "aaa111", cs: "BAW1", type: "A320", ...columns([[0, 514700, -4543, 10000, 300, 350, 600, 0], [100, 514800, -4543, 10100, 320, 10, 600, 0], [500, 515300, -4543, 10500, 320, 10, 0, 0], [950, 515900, -4543, 10500, 360, 0, 0, 0]]) },
    // Out of sight from 20 s to 90 s, a gap too long to bridge.
    { id: "bbb222", cs: "EZY2", type: "A319", ...columns([[100, 514700, 0, 0, 10, 90, 0, 1], [200, 514700, 10, 0, 10, 90, 0, 1], [900, 514700, 30, 0, 10, 90, 0, 1]]) },
  ],
};

function setUp(load = async () => RECORDING) {
  now = Date.UTC(2027, 0, 2, 9, 0, 0);
  timers = [];
  slowMs = 0;
  asked = [];
  const switches = [];
  return { switches, feed: live.createFeed({ now: () => now, onSwitch: (isRecorded) => switches.push(isRecorded), load }) };
}
const start = async (feed, source = "adsblol") => {
  feed.start({ source, airport: VIDP, rangeNm: 60 });
  await settle();
};
const BANNER = "Recorded traffic, London Heathrow, 1 January 2027, 14:23 UTC";
const ids = (feed) => feed.aircraft().map((ac) => ac.id).sort();
const near = (a, b, tolerance = 1e-6) => assert.ok(Math.abs(a - b) <= tolerance, `${a} is not ${b}`);

const tests = {
  // ---- The source used (FR-LIV-08, FR-LIV-11) ----

  "the status line and the credit name the source that answered": async () => {
    const { feed } = setUp();
    server = up("adsbfi");
    await start(feed);
    assert.match(feed.status(), /^LIVE · adsb\.fi · 1 aircraft · updated /);
    assert.deepEqual(feed.credits(), [["adsb.fi", "https://adsb.fi/"]]);
    server = up("adsblol");
    await wait(8);
    assert.match(feed.status(), /^LIVE · adsb\.lol · /);
    assert.equal(feed.credits()[0][1], "https://adsb.lol/");
    assert.equal(feed.banner(), "");
  },

  "an unknown source name is not shown": async () => {
    const { feed } = setUp();
    server = up("<b>x");
    await start(feed);
    assert.match(feed.status(), /^LIVE · adsb\.lol · /);
  },

  // ---- The fallback (FR-LIV-12) ----

  "without any live answer the recording starts at once, with its banner": async () => {
    for (const problem of [down(429), down(502), down(504), null]) {
      const { feed, switches } = setUp();
      server = problem;
      await start(feed);
      assert.equal(feed.banner(), BANNER);
      assert.deepEqual([feed.isRecorded(), switches, ids(feed)], [true, [true], ["aaa111"]]);
      assert.match(feed.status(), /^RECORDED · 1 aircraft · 14:23:20 UTC · adsb\.lol \/ adsb\.fi · .+ · next live try in 8 s$/);
      assert.equal(feed.hasProblem(), true);
      assert.match(feed.credits()[0][0], /adsb\.lol/);
    }
  },

  "one failed poll does not replace live traffic; 60 s without data do": async () => {
    const { feed, switches } = setUp();
    server = up("adsblol");
    await start(feed);
    server = down(429);
    await wait(55);
    assert.deepEqual([feed.banner(), feed.isRecorded(), ids(feed)], ["", false, ["abc123"]]);
    assert.match(feed.status(), /^LIVE · .*rate limit reached, wait a minute or switch source/);
    await wait(15);
    assert.deepEqual([feed.banner(), switches], [BANNER, [true]]);
    assert.ok(!ids(feed).includes("abc123"));
  },

  "live polls go on behind the recording, and the first answer ends it": async () => {
    const { feed, switches } = setUp();
    server = down(429);
    await start(feed);
    await wait(40);
    assert.equal(asked.length, 6); // every 8 s
    assert.ok(asked.every((url) => url.startsWith(`/api/adsblol?lat=${VIDP.lat}`))); // for the chosen airport
    server = up("adsbfi");
    await wait(8);
    assert.deepEqual([feed.banner(), feed.isRecorded(), switches, ids(feed)], ["", false, [true, false], ["abc123"]]);
    assert.match(feed.status(), /^LIVE · adsb\.fi · 1 aircraft/);
    assert.equal(feed.hasProblem(), false);
  },

  "the recording starts while a slow first answer is awaited, which then ends it": async () => {
    const { feed, switches } = setUp();
    server = up("adsbfi");
    slowMs = 20000;
    await start(feed);
    await wait(7);
    assert.deepEqual([feed.banner(), feed.status()], ["", "LIVE · adsb.lol / adsb.fi · connecting"]);
    await wait(1);
    assert.deepEqual([feed.banner(), switches, asked.length], [BANNER, [true], 1]);
    await wait(12);
    assert.deepEqual([feed.banner(), switches, ids(feed)], ["", [true, false], ["abc123"]]);
  },

  "a live answer that comes while the recording loads wins": async () => {
    let finish;
    const { feed, switches } = setUp(() => new Promise((done) => (finish = done)));
    server = up("adsblol");
    slowMs = 10000;
    await start(feed);
    await wait(12);
    finish(RECORDING);
    await settle();
    assert.deepEqual([feed.banner(), switches, ids(feed)], ["", [], ["abc123"]]);
  },

  "live traffic can fail and come back more than once": async () => {
    const { feed, switches } = setUp();
    server = down(502);
    await start(feed);
    server = up("adsblol");
    await wait(8);
    server = null;
    await wait(80);
    assert.equal(feed.banner(), BANNER);
    server = up("adsblol");
    await wait(8);
    assert.deepEqual([feed.banner(), switches], ["", [true, false, true, false]]);
  },

  "if the recording cannot be loaded, the live problem is still shown": async () => {
    const { feed, switches } = setUp(async () => { throw new Error("404"); });
    server = down(429);
    await start(feed);
    assert.deepEqual([feed.banner(), feed.isRecorded(), switches, feed.aircraft()], ["", false, [], []]);
    assert.match(feed.status(), /rate limit reached/);
    server = up("adsblol");
    await wait(8);
    assert.deepEqual(ids(feed), ["abc123"]);
  },

  "leaving live mode while the recording loads shows nothing": async () => {
    let finish;
    const { feed, switches } = setUp(() => new Promise((done) => (finish = done)));
    server = down(429);
    await start(feed);
    feed.stop();
    finish(RECORDING);
    await settle();
    await wait(30);
    assert.deepEqual([feed.banner(), feed.isRecorded(), switches, asked.length], ["", false, [], 1]);
  },

  'the source "Recorded" asks no feed and works without a network': async () => {
    const { feed, switches } = setUp();
    server = null;
    await start(feed, "recorded");
    await wait(30);
    assert.deepEqual([feed.banner(), feed.isRecorded(), feed.hasProblem(), switches, asked], [BANNER, true, false, [], []]);
    assert.equal(feed.status(), "RECORDED · 1 aircraft · 14:23:50 UTC");
    feed.setRange(150);
    assert.deepEqual(asked, []);
    server = up("adsblol");
    await start(feed, "adsblol");
    assert.deepEqual([feed.banner(), ids(feed)], ["", ["abc123"]]);
  },

  'if "Recorded" cannot be loaded, the status line says so': async () => {
    const { feed } = setUp(async () => { throw new Error("404"); });
    await start(feed, "recorded");
    assert.equal(feed.status(), "RECORDED · the recording could not be loaded");
    assert.equal(feed.hasProblem(), true);
  },

  // ---- Playing it ----

  "positions between two reports are interpolated": () => {
    const [ac] = replay.createReplay(RECORDING).aircraft(5);
    near(ac.y, 0.3); // halfway along 0.01° of latitude
    near(ac.x, 0);
    near(ac.alt, 10050);
    near(ac.gs, 310);
    near(geo.angleDiff(0, ac.hdg), 0); // from 350 to 10 through north, not through south
  },

  "an aircraft moves without jumps, and no faster than it says": () => {
    const player = replay.createReplay(RECORDING);
    let last = player.aircraft(0)[0].y;
    for (let t = 0.1; t < 99.9; t += 0.1) {
      const { y } = player.aircraft(t).find((ac) => ac.id === "aaa111");
      assert.ok(y >= last && y - last < 0.02, `jump of ${y - last} NM at ${t} s`);
      last = y;
    }
  },

  "an aircraft is hidden before, after and in a long gap between its reports": () => {
    const player = replay.createReplay(RECORDING);
    const seen = (t) => player.aircraft(t).some((ac) => ac.id === "bbb222");
    assert.deepEqual([5, 15, 50, 91].map(seen), [false, true, false, true]);
  },

  "the recording starts again at its end": () => {
    const player = replay.createReplay(RECORDING);
    const before = structuredClone(player.aircraft(5));
    player.aircraft(99);
    assert.deepEqual(structuredClone(player.aircraft(105)), before);
    assert.equal(player.aircraft(100)[0].trail.length, 1); // no line from the end back to the start
    assert.equal(player.moment(105).toISOString(), "2027-01-01T14:23:25.000Z");
  },

  "recorded aircraft have no clearance and are not simulated ones (FR-LIV-09)": () => {
    for (const ac of replay.createReplay(RECORDING).aircraft(15)) {
      assert.deepEqual([ac.src, ac.tHdg, ac.tAlt, ac.tGs], ["recorded", null, null, null]);
    }
  },

  // ---- The real file (SRS 11.4) ----

  "the file is small, credited and 30 minutes long": async () => {
    const file = fs.readFileSync(path.join(WEB, L.RECORDING.url));
    assert.ok(file.length < 3e6, `${file.length} bytes`);
    const data = await replay.unpack(new Uint8Array(file).buffer);
    assert.deepEqual(data, await replay.unpack(new Uint8Array(zlib.gunzipSync(file)).buffer)); // a host may unpack it
    assert.equal(data.airport, L.RECORDING.airport);
    assert.ok(Math.abs(data.duration_s - 1792) < 20, `${data.duration_s} s`);
    assert.match(data.credit, /adsb\.lol.*Open Database License/);
  },

  "real aircraft fly smoothly through the whole file": async () => {
    const data = await replay.unpack(new Uint8Array(fs.readFileSync(path.join(WEB, L.RECORDING.url))).buffer);
    const player = replay.createReplay(data);
    const last = new Map();
    let jumps = 0;
    let steps = 0;
    for (let t = 0; t < data.duration_s; t++) {
      const all = player.aircraft(t);
      assert.ok(all.filter((ac) => geo.distance(ac, { x: 0, y: 0 }) <= 60).length > 20, `too few aircraft at ${t} s`);
      for (const ac of all) {
        assert.ok([ac.x, ac.y, ac.alt, ac.gs, ac.hdg, ac.vs].every(Number.isFinite), ac.id);
        const before = last.get(ac.id);
        if (before?.t === t - 1) {
          steps++;
          if (geo.distance(ac, before) > 0.3) jumps++; // 0.3 NM in a second is 1,080 kt
        }
        last.set(ac.id, { t, x: ac.x, y: ac.y });
      }
    }
    assert.ok(jumps / steps < 1e-4, `${jumps} jumps in ${steps} steps`);
  },
};

(async () => {
  let failed = 0;
  for (const [name, test] of Object.entries(tests)) {
    try {
      await test();
      console.log("ok   " + name);
    } catch (err) {
      failed++;
      console.log(`FAIL ${name}\n${err.stack}`);
    }
  }
  console.log(`${Object.keys(tests).length - failed} of ${Object.keys(tests).length} tests passed`);
  process.exitCode = failed ? 1 : 0;
})();
