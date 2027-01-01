/* web/js/live.js: real aircraft from public ADS-B feeds (SRS section 6).
 *
 * No drawing and no page code. In three parts:
 *   parseAdsbLol(), parseOpenSky()  one parser per provider (A-01): each turns
 *       its feed's JSON into the same plain reports, in ft, kt and ft/min.
 *   SOURCES                         how to ask each provider for an area.
 *   createFeed()                    polls one source, keeps the aircraft table
 *                                   and moves aircraft between polls. While no
 *                                   source answers it shows the recorded sample
 *                                   of replay.js instead (FR-LIV-12).
 *
 * Live aircraft have no clearances (tHdg, tAlt and tGs stay null) and this file
 * has no way to set any: real traffic is never instructed (C-05, FR-LIV-09).
 */
"use strict";
(function () {
  const C = ATC.config;
  const L = C.LIVE;
  const geo = ATC.geo;

  // ---- Parsers (FR-LIV-04) -----------------------------------------------
  // A report is {id, cs, lat, lon, alt, gs, hdg, vs, ground, type, squawk, age},
  // where age is how many seconds old the position is. Records without an
  // address, position or altitude cannot be placed on the radar and are left out.

  const FT_PER_M = 1 / 0.3048;
  const KT_PER_MS = 3600 / 1852;
  const FPM_PER_MS = 60 * FT_PER_M;

  const isNumber = Number.isFinite; // false for null, undefined and text
  const firstNumber = (...values) => values.find(isNumber);
  const text = (value) => (typeof value === "string" ? value.trim() : "");

  /** adsb.lol API v2 and adsb.fi API v3: {ac: [{hex, flight, lat, lon, alt_baro, ...}]}, already in ft and kt. */
  function parseAdsbLol(json) {
    if (!Array.isArray(json?.ac)) throw new TypeError("no aircraft list");
    const reports = [];
    for (const r of json.ac) {
      const id = text(r?.hex).toLowerCase();
      const ground = r?.alt_baro === "ground";
      const alt = ground ? 0 : firstNumber(r?.alt_baro, r?.alt_geom);
      if (!id || !isNumber(r.lat) || !isNumber(r.lon) || !isNumber(alt)) continue;
      reports.push({
        id,
        cs: text(r.flight) || text(r.r) || id.toUpperCase(),
        lat: r.lat,
        lon: r.lon,
        alt,
        gs: firstNumber(r.gs, 0),
        hdg: geo.norm360(firstNumber(r.track, r.true_heading, 0)),
        vs: ground ? 0 : firstNumber(r.baro_rate, r.geom_rate, 0),
        ground,
        type: text(r.t),
        squawk: text(r.squawk),
        age: Math.max(0, firstNumber(r.seen_pos, 0)),
      });
    }
    return reports;
  }

  /** OpenSky: {time, states: [[icao24, callsign, ...]]} in metres and m/s. states is null when empty. */
  function parseOpenSky(json) {
    if (!isNumber(json?.time) || !(json.states === null || Array.isArray(json.states))) throw new TypeError("no state list");
    const reports = [];
    for (const s of json.states || []) {
      if (!Array.isArray(s)) continue;
      const [icao24, callsign, , timePosition, , lon, lat, baroAltitude, onGround, velocity, track, verticalRate, , geoAltitude, squawk] = s;
      const id = text(icao24).toLowerCase();
      const ground = onGround === true;
      const metres = ground ? 0 : firstNumber(baroAltitude, geoAltitude);
      if (!id || !isNumber(lat) || !isNumber(lon) || !isNumber(timePosition) || !isNumber(metres)) continue;
      reports.push({
        id,
        cs: text(callsign) || id.toUpperCase(),
        lat,
        lon,
        alt: metres * FT_PER_M,
        gs: firstNumber(velocity, 0) * KT_PER_MS,
        hdg: geo.norm360(firstNumber(track, 0)),
        vs: ground ? 0 : firstNumber(verticalRate, 0) * FPM_PER_MS,
        ground,
        type: "", // not in this feed
        squawk: text(squawk),
        age: Math.max(0, json.time - timePosition),
      });
    }
    return reports;
  }

  // ---- Sources (FR-LIV-01, FR-LIV-02) ------------------------------------
  // query() gives the parameters of our proxy; direct() the provider's own URL.

  const SOURCES = {
    adsblol: {
      parse: parseAdsbLol,
      query: ({ lat, lon }, nm) => ({ lat, lon, dist: Math.ceil(nm) }),
      direct: ({ lat, lon, dist }) => `${L.SOURCES.adsblol.url}/lat/${lat}/lon/${lon}/dist/${dist}`,
    },
    opensky: {
      parse: parseOpenSky,
      query({ lat, lon }, nm) {
        const dLat = nm / 60;
        const dLon = dLat / Math.cos(lat * geo.RAD);
        return { lamin: lat - dLat, lomin: lon - dLon, lamax: lat + dLat, lomax: lon + dLon };
      },
      direct: (query) => `${L.SOURCES.opensky.url}?${new URLSearchParams(query)}`,
    },
  };

  // ---- Feed --------------------------------------------------------------

  const RUN_SERVER = "feed unreachable: run python server.py and open http://localhost:8000";
  const RATE_LIMITED = "rate limit reached, wait a minute or switch source"; // FR-LIV-08

  /** A problem whose message is shown in the status line. */
  class FeedProblem extends Error {}

  /**
   * Create a feed. onSwitch(isRecorded) is called when it changes by itself between
   * live and recorded traffic. Tests replace `now` (ms) and `load`.
   */
  function createFeed({ now = Date.now, onSwitch = () => {}, load = ATC.replay.load } = {}) {
    const table = new Map(); // ICAO address -> {ac, seen}; seen = time of its last position
    let movedAt = 0; // the time every position in the table is for
    let setup = null; // {source, airport, rangeNm}; null while stopped
    let controller = null; // cancels the current request
    let timer = 0;
    let firstTimer = 0; // ends the wait for the first answer
    let askedNm = 0; // radius of the latest request
    let nextAt = null; // null while a request is running
    let updatedAt = null;
    let problem = "";
    let used = null; // who sent the latest data, a key of L.CREDITS
    let replay = null; // the recorded sample, once it has been needed
    let replayFrom = null; // when its playback started
    let showsReplay = false;

    // -- Aircraft table --

    /** FR-LIV-06: drop aircraft not seen for 60 s and dead-reckon the rest. */
    function moveTo(time) {
      const seconds = (time - movedAt) / 1000;
      movedAt = time;
      for (const [id, { ac, seen }] of table) {
        if (time - seen > L.DROP_S * 1000) table.delete(id);
        else glide(ac, seconds);
      }
    }

    /** Hold track, speed and vertical rate; a descent stops at 0 ft. */
    function glide(ac, seconds) {
      const p = geo.project(ac.x, ac.y, ac.hdg, (ac.gs * seconds) / 3600);
      ac.x = p.x;
      ac.y = p.y;
      const alt = ac.alt + (ac.vs * seconds) / 60;
      ac.alt = ac.vs < 0 ? Math.max(Math.min(0, ac.alt), alt) : alt;
    }

    /** FR-LIV-05, FR-LIV-06: merge reports by ICAO address, each moved on by its age. */
    function merge(reports) {
      const time = now();
      moveTo(time);
      for (const { lat, lon, age, ...facts } of reports) {
        if (age > L.DROP_S) continue;
        const at = geo.fromLatLon(setup.airport, lat, lon);
        const ac = table.get(facts.id)?.ac || { tHdg: null, tAlt: null, tGs: null, turnDir: null, src: "live", trail: [] };
        Object.assign(ac, facts, at); // the same object, so a selection or conflict keeps it
        const last = ac.trail.at(-1);
        if (!last || last.x !== at.x || last.y !== at.y) ac.trail.push(at);
        if (ac.trail.length > L.TRAIL_POINTS) ac.trail.shift();
        glide(ac, age);
        table.set(ac.id, { ac, seen: time - age * 1000 });
      }
    }

    /** Aircraft as they are now, within 105% of the range (FR-LIV-07). */
    function aircraft() {
      moveTo(now());
      const limit = setup ? setup.rangeNm * L.SHOW_FRAC : 0;
      const all = showsReplay ? replay.aircraft(playedSeconds()) : [...table.values()].map((e) => e.ac);
      return all.filter((ac) => Math.hypot(ac.x, ac.y) <= limit);
    }

    // -- Recorded sample (FR-LIV-12) --

    const playedSeconds = () => (now() - replayFrom) / 1000;
    const isChosen = () => setup?.source === "recorded";

    /** Returns true if the recorded sample is now shown. */
    async function startReplay() {
      const mine = setup;
      try {
        replay ??= ATC.replay.createReplay(await load());
      } catch {
        if (isChosen() && setup === mine) problem = "the recording could not be loaded";
        return false;
      }
      if (setup !== mine || !isBlank()) return false; // while it loaded: stopped, changed, already shown, or live again
      replayFrom ??= now(); // a second failure goes on where the first one stopped
      return (showsReplay = true);
    }

    /** After a failed poll: has there been no live data for so long that the radar is empty? */
    const isBlank = () => !showsReplay && (updatedAt === null || now() - updatedAt >= L.DROP_S * 1000);

    async function replayIfBlank() {
      if (isBlank() && (await startReplay())) onSwitch(true);
    }

    // -- Polling --

    /** FR-LIV-02: is our own server there to pass requests on? */
    async function hasProxy() {
      try {
        const response = await fetch("/api/health", { signal: AbortSignal.timeout(L.HEALTH_TIMEOUT_MS) });
        return response.ok && (await response.json()).ok === true;
      } catch {
        return false;
      }
    }

    /** One request. Returns {reports, used}, or throws FeedProblem with a message to show. */
    async function request({ source, airport }, signal) {
      if (ATC.site?.isPublic) return requestPublic(source, airport, signal);
      const { query, direct } = SOURCES[source];
      const wanted = query(airport, askedNm);
      const proxied = await hasProxy();
      const url = proxied ? `/api/${source}?${new URLSearchParams(wanted)}` : direct(wanted);
      let response;
      try {
        response = await fetch(url, { signal: AbortSignal.any([signal, AbortSignal.timeout(L.TIMEOUT_MS)]) });
      } catch {
        throw new FeedProblem(RUN_SERVER); // no network, blocked by CORS, or our server stopped
      }
      if (response.status === 429) throw new FeedProblem(RATE_LIMITED);
      // Our server is running, so starting it is not the cure for these two.
      if (proxied && response.status === 504) throw new FeedProblem("no answer, check the internet connection");
      if (!response.ok) throw new FeedProblem(`feed not working (HTTP ${response.status})`);
      return read(source, response);
    }

    /** FR-LIV-11: the proxy names the source that answered. */
    async function read(source, response) {
      const sender = response.headers.get("X-Feed-Source");
      try {
        return { reports: SOURCES[source].parse(await response.json()), used: Object.hasOwn(L.CREDITS, sender) ? sender : source };
      } catch {
        throw new FeedProblem("unexpected reply");
      }
    }

    /** FR-PUB-08: the public server takes an airport code and has one reply for everybody. */
    async function requestPublic(source, airport, signal) {
      const code = Object.keys(C.AIRPORTS).find((key) => C.AIRPORTS[key] === airport);
      let response;
      try {
        const wait = AbortSignal.timeout(ATC.site.timeout(L.TIMEOUT_MS));
        response = await ATC.site.request(`/api/${source}?${new URLSearchParams({ airport: code })}`, { signal: AbortSignal.any([signal, wait]) });
      } catch {
        throw new FeedProblem("the server did not answer");
      }
      if (response.status === 429) {
        const words = await ATC.site.refusal(response); // ours names the limit; otherwise it is the feed's
        throw new FeedProblem(words.startsWith("Too many requests") ? words : RATE_LIMITED);
      }
      if (!response.ok) throw new FeedProblem(`feed not working (HTTP ${response.status})`);
      return read(source, response);
    }

    /** FR-LIV-03: ask now, then again one interval after this request started. */
    async function poll() {
      cancel();
      const mine = (controller = new AbortController());
      const started = now();
      askedNm = Math.min(setup.rangeNm * L.SHOW_FRAC, L.MAX_RADIUS_NM);
      nextAt = null;
      try {
        const answer = await request(setup, mine.signal);
        if (mine.signal.aborted) return; // replaced by a newer request
        merge(answer.reports);
        used = answer.used;
        updatedAt = now();
        problem = "";
        if (showsReplay) {
          showsReplay = false; // live traffic is back
          onSwitch(false);
        }
      } catch (err) {
        if (mine.signal.aborted) return;
        if (!(err instanceof FeedProblem)) throw err; // a bug, not a feed failure
        problem = err.message; // aircraft already shown fade out after 60 s
        await replayIfBlank();
        if (mine.signal.aborted) return;
      }
      nextAt = Math.max(now(), started + L.SOURCES[setup.source].pollMs);
      timer = setTimeout(poll, nextAt - now());
    }

    function cancel() {
      controller?.abort();
      clearTimeout(timer);
    }

    /** Start with an empty table, for a new airport or source too. */
    function start({ source, airport, rangeNm }) {
      stop();
      setup = { source, airport, rangeNm };
      if (!isChosen()) {
        firstTimer = setTimeout(replayIfBlank, L.FIRST_ANSWER_MS);
        return poll();
      }
      replayFrom = null; // from the beginning
      startReplay();
    }

    function stop() {
      cancel();
      clearTimeout(firstTimer);
      table.clear();
      setup = null;
      updatedAt = null;
      nextAt = null;
      problem = "";
      used = null;
      showsReplay = false;
    }

    /** Ask again at once only if the last request did not reach far enough. */
    function setRange(rangeNm) {
      if (!setup) return;
      setup.rangeNm = rangeNm;
      if (isChosen()) return; // the file has every range
      if (rangeNm * L.SHOW_FRAC > askedNm) poll();
    }

    /** FR-LIV-08: source, problem if any, aircraft count, last update, next poll. */
    function status() {
      if (!setup) return "";
      const parts = [showsReplay || isChosen() ? "RECORDED" : "LIVE"];
      if (showsReplay) parts.push(`${aircraft().length} aircraft`, `${replay.moment(playedSeconds()).toISOString().slice(11, 19)} UTC`);
      if (isChosen()) return [...parts, ...(problem ? [problem] : showsReplay ? [] : ["loading"])].join(" · ");
      parts.push(used ? L.CREDITS[used][0][0] : L.SOURCES[setup.source].label);
      if (problem) parts.push(problem);
      if (updatedAt !== null && !showsReplay) {
        const count = aircraft().length;
        parts.push(`${count} aircraft`, `updated ${geo.formatClock(new Date(updatedAt))}`);
      }
      if (nextAt !== null) parts.push(`next ${showsReplay ? "live try" : "poll"} in ${Math.max(0, Math.ceil((nextAt - now()) / 1000))} s`);
      else parts.push(updatedAt === null && !problem ? "connecting" : "polling");
      return parts.join(" · ");
    }

    return {
      start,
      stop,
      setRange,
      aircraft,
      status,
      hasProblem: () => problem !== "",
      /** Is the radar for the recording's airport, not the chosen one? */
      isRecorded: () => showsReplay || isChosen(),
      /** FR-LIV-12: the text of the banner, "" while live traffic is shown. */
      banner: () => (showsReplay ? replay.banner : ""),
      /** FR-LIV-11: [name, address] of everyone to credit for what is shown. */
      credits: () => L.CREDITS[showsReplay ? "adsblol" : used] || [],
    };
  }

  ATC.live = { parseAdsbLol, parseOpenSky, createFeed };
})();
