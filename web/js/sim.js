/* web/js/sim.js: the simulated traffic world. It has no drawing or page code.
 *
 * Two parts:
 *   advance() / predictPath()  the flight model for one aircraft (FR-RAD-09)
 *   createWorld()              all aircraft: generator, arrivals, instructions
 *
 * Aircraft objects follow SRS 11.1 exactly. Facts only the simulator needs
 * (which aircraft are arrivals, vectored or injected) are kept in id sets here
 * instead of as extra fields.
 */
"use strict";
(function () {
  const C = ATC.config;
  const F = C.FLIGHT;
  const T = C.TRAFFIC;
  const geo = ATC.geo;
  const CENTRE = { x: 0, y: 0 };
  const ON_HEADING_DEG = 0.5; // closer than this, a forced turn direction is moot

  /** Move a value toward a target by at most `step`. */
  function approach(value, target, step) {
    return Math.abs(target - value) <= step ? target : value + Math.sign(target - value) * step;
  }

  // ---- Flight model (FR-RAD-09) ------------------------------------------

  function turn(ac, h) {
    if (ac.tHdg === null) return;
    const diff = geo.angleDiff(ac.hdg, ac.tHdg);
    let left = diff < 0;
    let remaining = Math.abs(diff);
    // An instructed direction wins over the shortest way round.
    if (ac.turnDir && remaining > ON_HEADING_DEG) {
      left = ac.turnDir === "left";
      remaining = geo.norm360(left ? ac.hdg - ac.tHdg : ac.tHdg - ac.hdg);
    }
    const step = F.TURN_DEG_S * h;
    if (remaining <= step) {
      ac.hdg = ac.tHdg;
      ac.turnDir = null;
    } else {
      ac.hdg = geo.norm360(ac.hdg + (left ? -step : step));
    }
  }

  /** Exact for any h, because climbs are linear: conflict.js uses 5 s steps. */
  function climb(ac, h) {
    if (ac.tAlt !== null) {
      const gap = ac.tAlt - ac.alt;
      const rate = gap > 0 ? F.CLIMB_FPM : F.DESCENT_FPM;
      ac.alt = approach(ac.alt, ac.tAlt, (rate * h) / 60);
      ac.vs = ac.alt === ac.tAlt ? 0 : Math.sign(gap) * rate;
    } else {
      ac.alt += (ac.vs * h) / 60; // nothing cleared: hold the vertical rate
    }
    ac.alt = Math.min(F.MAX_ALT_FT, Math.max(F.MIN_ALT_FT, ac.alt));
  }

  function flyStep(ac, h) {
    turn(ac, h);
    climb(ac, h);
    if (ac.tGs !== null) ac.gs = approach(ac.gs, ac.tGs, F.ACCEL_KT_S * h);
    const p = geo.project(ac.x, ac.y, ac.hdg, (ac.gs * h) / 3600);
    ac.x = p.x;
    ac.y = p.y;
  }

  /** Call fn(h) repeatedly until dt seconds are used, in steps of at most 0.5 s. */
  function inSteps(dt, fn) {
    const n = Math.ceil(dt / F.MAX_STEP_S - 1e-9);
    for (let i = 0; i < n; i++) fn(dt / n);
  }

  /** Fly one aircraft forward dt seconds, changing it in place. */
  function advance(ac, dt) {
    inSteps(dt, (h) => flyStep(ac, h));
  }

  /** Where an aircraft will be, every stepS seconds. The original is untouched. */
  function predictPath(ac, seconds, stepS) {
    const copy = { ...ac };
    const path = [{ x: copy.x, y: copy.y }];
    for (let t = stepS; t <= seconds; t += stepS) {
      advance(copy, stepS);
      path.push({ x: copy.x, y: copy.y });
    }
    return path;
  }

  // ---- World -------------------------------------------------------------

  /** Create a world. `rng` can be replaced by a seeded generator in tests. */
  function createWorld({ rangeNm, traffic, rng = Math.random }) {
    const world = { aircraft: [], time: 0, rangeNm, traffic };
    const arrivals = new Set();
    const vectored = new Set(); // arrivals given a heading stop homing
    const injected = new Set();
    let nextId = 1;
    let nextTrail = 0;

    const between = ([lo, hi]) => lo + rng() * (hi - lo);
    const pick = (list) => list[Math.floor(rng() * list.length)];
    const randomLevel = ([lo, hi]) => lo + 1000 * Math.floor(rng() * ((hi - lo) / 1000 + 1));

    function newCallsign() {
      let cs;
      do cs = pick(C.AIRLINES) + Math.floor(between([100, 10000]));
      while (world.aircraft.some((a) => a.cs === cs));
      return cs;
    }

    /** Build an aircraft in the SRS 11.1 model, already on its clearances. */
    function makeAircraft({ x, y, hdg, alt, gs, tAlt = alt, tGs = gs }) {
      return {
        id: "S" + nextId++, cs: newCallsign(), x, y, alt, gs, hdg, vs: 0,
        tHdg: hdg, tAlt, tGs, turnDir: null, ground: false, src: "sim",
        trail: [], type: pick(C.TYPES), squawk: "",
      };
    }

    /** An entry point on a random bearing, kept clear of other aircraft if possible. */
    function entryPoint() {
      let p;
      for (let i = 0; i < T.ENTRY_TRIES; i++) {
        p = geo.project(0, 0, rng() * 360, world.rangeNm * T.ENTRY_FRAC);
        if (world.aircraft.every((a) => geo.distance(a, p) >= T.ENTRY_CLEAR_NM)) break;
      }
      return p;
    }

    /** FR-RAD-08: add one overflight (70%) or arrival (30%) at the edge. */
    function spawn() {
      const p = entryPoint();
      let ac;
      if (rng() < T.OVERFLIGHT_SHARE) {
        const aim = geo.project(0, 0, rng() * 360, Math.sqrt(rng()) * T.AIM_FRAC * world.rangeNm);
        ac = makeAircraft({ ...p, hdg: geo.bearing(p, aim), alt: randomLevel(T.OVERFLIGHT_FT), gs: between(T.OVERFLIGHT_KT) });
      } else {
        ac = makeAircraft({
          ...p, hdg: geo.bearing(p, CENTRE), alt: randomLevel(T.ARRIVAL_FT), gs: between(T.ARRIVAL_KT),
          tAlt: T.ARRIVAL_CLEARED_FT, tGs: T.ARRIVAL_CLEARED_KT,
        });
        arrivals.add(ac.id);
      }
      world.aircraft.push(ac);
      return ac;
    }

    function forget(ac) {
      for (const set of [arrivals, vectored, injected]) set.delete(ac.id);
    }

    const hasLanded = (ac) => arrivals.has(ac.id) && geo.distance(ac, CENTRE) < T.LANDED_NM;
    const hasLeft = (ac) => geo.distance(ac, CENTRE) > world.rangeNm * T.EXIT_FRAC;

    /** One sub-step: arrivals inside 25 NM steer for the airport unless vectored. */
    function flyInWorld(ac, h) {
      if (arrivals.has(ac.id) && !vectored.has(ac.id) && geo.distance(ac, CENTRE) < T.HOMING_NM) {
        ac.tHdg = geo.bearing(ac, CENTRE);
      }
      flyStep(ac, h);
    }

    function addTrailPoint(ac) {
      ac.trail.push({ x: ac.x, y: ac.y });
      if (ac.trail.length > C.RADAR.TRAIL_POINTS) ac.trail.shift();
    }

    /** Remove surplus aircraft: outermost first, injected ones last, `keep` never. */
    function trim(keep) {
      const rank = (a) => (injected.has(a.id) ? 0 : world.rangeNm) + geo.distance(a, CENTRE);
      const order = world.aircraft.filter((a) => !keep.includes(a.id)).sort((a, b) => rank(b) - rank(a));
      const drop = new Set(order.slice(0, Math.max(0, world.aircraft.length - world.traffic)));
      drop.forEach(forget);
      world.aircraft = world.aircraft.filter((a) => !drop.has(a));
    }

    /** Replace all traffic: aircraft spread over the scope plus one conflict (FR-RAD-10). */
    world.seed = function () {
      world.aircraft = [];
      for (const set of [arrivals, vectored, injected]) set.clear();
      world.time = 0;
      nextTrail = 0;
      while (world.aircraft.length < world.traffic - 2) {
        const ac = spawn();
        // Fly it part of the way in, so it starts mid-path with a real trail.
        const pathNm = world.rangeNm * T.ENTRY_FRAC * (arrivals.has(ac.id) ? 1 : 2);
        const steps = (rng() * T.SEED_MAX_FRAC * pathNm * 3600) / ac.gs / C.RADAR.TRAIL_EVERY_S;
        for (let i = 0; i < steps; i++) {
          addTrailPoint(ac);
          inSteps(C.RADAR.TRAIL_EVERY_S, (h) => flyInWorld(ac, h));
        }
        if (hasLanded(ac) || hasLeft(ac)) {
          world.aircraft.pop();
          forget(ac);
        }
      }
      world.injectConflict();
    };

    /** FR-RAD-10: two aircraft at one level that meet near the centre. */
    world.injectConflict = function (keep = []) {
      const meetR = rng() * C.INJECT.MEET_FRAC * world.rangeNm;
      const meet = geo.project(0, 0, rng() * 360, meetR);
      const seconds = between(C.INJECT.MEET_S);
      // Slow them where needed so both start inside 95% of range.
      const maxKt = ((world.rangeNm * T.ENTRY_FRAC - meetR) * 3600) / seconds;
      const alt = randomLevel(T.OVERFLIGHT_FT);
      const hdgA = rng() * 360;
      const gap = between(C.INJECT.TRACK_GAP_DEG) * (rng() < 0.5 ? -1 : 1);
      const pair = [hdgA, geo.norm360(hdgA + gap)].map((hdg) => {
        const gs = Math.min(between(T.OVERFLIGHT_KT), maxKt);
        const start = geo.project(meet.x, meet.y, hdg + 180, (gs * seconds) / 3600);
        const ac = makeAircraft({ ...start, hdg, alt, gs });
        world.aircraft.push(ac);
        injected.add(ac.id);
        return ac;
      });
      trim([...keep, ...pair.map((a) => a.id)]); // the count stays at the slider value
      return pair;
    };

    world.setTraffic = function (n, keep = []) {
      world.traffic = n;
      trim(keep);
    };

    /** Advance the world. Returns the arrivals that landed during this step. */
    world.step = function (dt) {
      const landed = [];
      inSteps(dt, (h) => {
        if (world.time >= nextTrail) {
          world.aircraft.forEach(addTrailPoint);
          nextTrail += C.RADAR.TRAIL_EVERY_S;
        }
        for (const ac of world.aircraft) flyInWorld(ac, h);
        world.time += h;
        world.aircraft = world.aircraft.filter((ac) => {
          const down = hasLanded(ac);
          if (!down && !hasLeft(ac)) return true;
          if (down) landed.push(ac);
          forget(ac);
          return false;
        });
        while (world.aircraft.length < world.traffic) spawn();
      });
      return landed;
    };

    /**
     * Give a simulated aircraft new clearances (FR-RAD-07). Only the values
     * present in `cmd` change: {heading, turn: "left"|"right", altitude, speed}.
     */
    world.instruct = function (ac, cmd) {
      if (ac.src !== "sim") throw new Error("Only simulated aircraft can be instructed"); // C-05
      if (cmd.heading !== undefined) {
        ac.tHdg = geo.norm360(cmd.heading);
        ac.turnDir = cmd.turn || null;
        vectored.add(ac.id);
      }
      if (cmd.altitude !== undefined) ac.tAlt = cmd.altitude;
      if (cmd.speed !== undefined) ac.tGs = cmd.speed;
    };

    return world;
  }

  ATC.sim = { advance, climb, predictPath, createWorld };
})();
