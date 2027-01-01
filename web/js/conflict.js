/* web/js/conflict.js: predicts conflicts between aircraft and suggests fixes.
 *
 * No drawing and no page code: it takes aircraft objects (SRS 11.1) and the
 * separation settings {h: NM, v: ft, look: seconds} and returns plain data.
 *
 * WHAT COUNTS AS A CONFLICT
 *   Two aircraft are separated if they are far enough apart sideways OR
 *   vertically. Separation is lost only when BOTH minima are broken at the same
 *   moment: horizontal distance < h AND vertical distance < v.
 *
 * 1. PREDICTION (predict, FR-CON-01)
 *   Each aircraft's position and altitude are worked out every 5 s up to the
 *   look-ahead. While it is turning or changing speed, the simulator's own
 *   flight model is used (sim.advance), so the prediction and the simulation
 *   cannot disagree: a forced turn direction (turnDir, FR-AI-13) takes the long
 *   way round in both. Once it is steady, it moves in a straight line, which
 *   needs no small steps and is much faster. Climbs and descents are linear,
 *   so they are exact either way. An aircraft with no clearance (live traffic)
 *   keeps its track, speed and vertical rate.
 *
 * 2. DETECTION IN TWO STAGES (detect, FR-CON-03 and FR-CON-04)
 *   With n aircraft there are n(n-1)/2 pairs: 11,175 for 150 aircraft. Most are
 *   nowhere near each other, so a cheap test removes them first.
 *
 *   Stage A, cheap filter. Skip the pair when
 *     - it is too far apart to meet in time: distance > (gsA + gsB) x T + h,
 *       using the larger of each aircraft's current and cleared speed; or
 *     - both fly straight at constant speed and their closest point of approach
 *       is at least h. With relative position d and relative velocity v:
 *           t_CPA = clamp( -(d . v) / |v|^2, 0, T )
 *           d_CPA = | d + v t_CPA |
 *       The dot product says how fast they are closing. Dividing by |v|^2 gives
 *       the time at which the distance stops shrinking. If |v| is 0 the
 *       distance never changes, so t_CPA is 0.
 *   Stage A never removes a real conflict: both tests are lower limits on how
 *   close the pair can get. The tests check this against all pairs.
 *
 *   Stage B, full check. Walk both predicted paths together, one 5 s step at a
 *   time, and test both minima at each step. This handles turns, climbs and
 *   speed changes, which the CPA formula cannot. It reports the first step that
 *   breaks separation, and the closest step among those that do.
 *
 * 3. RESOLUTION SEARCH (resolve, FR-CON-07 to FR-CON-09)
 *   List simple manoeuvres for both aircraft: climb or descend 1,000 or
 *   2,000 ft, turn 20, 30, 45 or 60 degrees left or right. Sort them by cost
 *   (SRS 5.4): level changes are cheapest because they are quick and need
 *   little airspace. For each one, predict the aircraft's new path and compare
 *   it with EVERY other aircraft, not just its partner, so a fix never creates
 *   a new conflict. Keep the first two that pass: the best and an alternative.
 *   If none passes, try manoeuvres where both aircraft move.
 *
 *   A suggestion is checked more strictly than detection. Between two steps the
 *   pair's relative motion is a straight line, so the exact time spans when
 *   each minimum is broken can be solved and compared (staysApart). Otherwise a
 *   fast pair could slip inside the minima between two 5 s samples.
 *
 *   When separation is already lost, no manoeuvre can undo that, so a fix is
 *   accepted if the pair is apart again within 60 s and stays apart.
 */
"use strict";
(function () {
  const C = ATC.config.CONFLICT;
  const geo = ATC.geo;
  const sim = ATC.sim;

  // ---- 1. Prediction -----------------------------------------------------

  const isTurning = (ac) => ac.tHdg !== null && Math.abs(geo.angleDiff(ac.hdg, ac.tHdg)) > C.STEADY_EPS;
  const isChangingSpeed = (ac) => ac.tGs !== null && Math.abs(ac.gs - ac.tGs) > C.STEADY_EPS;
  const isSteady = (ac) => !isTurning(ac) && !isChangingSpeed(ac);

  /** FR-CON-01: predicted path. Entry k of x, y and alt is the state after k steps. */
  function predict(ac, look) {
    const n = Math.round(look / C.STEP_S);
    const path = { x: new Float64Array(n + 1), y: new Float64Array(n + 1), alt: new Float64Array(n + 1) };
    const p = { ...ac }; // a copy: the real aircraft must not move
    let move = null; // NM per step, once steady
    for (let k = 0; ; k++) {
      path.x[k] = p.x;
      path.y[k] = p.y;
      path.alt[k] = p.alt;
      if (k === n) return path;
      if (!move && isSteady(p)) move = geo.project(0, 0, p.hdg, (p.gs * C.STEP_S) / 3600);
      if (move) {
        p.x += move.x;
        p.y += move.y;
        sim.climb(p, C.STEP_S);
      } else {
        sim.advance(p, C.STEP_S);
      }
    }
  }

  /** One aircraft with its path and the values stage A needs. */
  function makeTrack(ac, look) {
    const v = geo.project(0, 0, ac.hdg, ac.gs / 3600); // NM per second
    const path = predict(ac, look);
    const box = { x: span(path.x), y: span(path.y), alt: span(path.alt) };
    return { ac, path, box, vx: v.x, vy: v.y, steady: isSteady(ac), maxGs: Math.max(ac.gs, ac.tGs ?? 0) };
  }

  /** [lowest, highest] of a list of numbers. */
  function span(values) {
    let low = Infinity;
    let high = -Infinity;
    for (let i = 0; i < values.length; i++) {
      if (values[i] < low) low = values[i];
      if (values[i] > high) high = values[i];
    }
    return [low, high];
  }

  /** True when two spans are at least `gap` apart. */
  const clearBy = (p, q, gap) => p[0] - q[1] >= gap || q[0] - p[1] >= gap;

  /** FR-CON-02: tracks of the aircraft that take part in detection. */
  function predictAll(aircraft, sep) {
    return aircraft
      .filter((ac) => !ac.ground && !(sep.lowFilter && ac.alt < C.LOW_TRAFFIC_FT))
      .map((ac) => makeTrack(ac, sep.look));
  }

  // ---- 2. Detection ------------------------------------------------------

  /** SRS 5.2: time (s) and distance (NM) of closest approach on straight paths. */
  function cpa(dx, dy, vx, vy, T) {
    const v2 = vx * vx + vy * vy;
    const t = v2 === 0 ? 0 : Math.min(T, Math.max(0, -(dx * vx + dy * vy) / v2));
    return { t, d: Math.hypot(dx + vx * t, dy + vy * t) };
  }

  /**
   * FR-CON-03, stage A: true when the pair cannot come within h in time. The
   * boxes around the two paths skip pairs that are always apart in level or
   * position, which keeps a cycle fast with 150 aircraft (NFR-PER-02).
   */
  function cannotMeet(A, B, { h, v, look }) {
    if (clearBy(A.box.alt, B.box.alt, v) || clearBy(A.box.x, B.box.x, h) || clearBy(A.box.y, B.box.y, h)) return true;
    const dx = B.ac.x - A.ac.x;
    const dy = B.ac.y - A.ac.y;
    if (Math.hypot(dx, dy) > ((A.maxGs + B.maxGs) / 3600) * look + h) return true;
    return A.steady && B.steady && cpa(dx, dy, B.vx - A.vx, B.vy - A.vy, look).d >= h;
  }

  /** FR-CON-04, stage B: compare two paths step by step. Null if never in conflict. */
  function checkPair(A, B, sep) {
    const a = A.path;
    const b = B.path;
    let first = -1;
    let closest = -1;
    let minDist = Infinity;
    for (let k = 0; k < a.x.length; k++) {
      if (Math.abs(a.alt[k] - b.alt[k]) >= sep.v) continue;
      const d = Math.hypot(a.x[k] - b.x[k], a.y[k] - b.y[k]);
      if (d >= sep.h) continue;
      if (first < 0) first = k;
      if (d < minDist) {
        minDist = d;
        closest = k;
      }
    }
    if (first < 0) return null;
    return {
      a: A.ac.id,
      b: B.ac.id,
      csA: A.ac.cs,
      csB: B.ac.cs,
      lost: first === 0, // separation is already lost
      tLoss: first * C.STEP_S,
      // Closest point while both minima are broken, and the vertical gap there.
      minDist,
      tMin: closest * C.STEP_S,
      vGap: Math.abs(a.alt[closest] - b.alt[closest]),
      posA: { x: a.x[closest], y: a.y[closest] },
      posB: { x: b.x[closest], y: b.y[closest] },
    };
  }

  /** All conflicts, losses of separation first, then by time (FR-CON-05). */
  function detectTracks(tracks, sep) {
    const found = [];
    for (let i = 0; i < tracks.length; i++) {
      for (let j = i + 1; j < tracks.length; j++) {
        if (cannotMeet(tracks[i], tracks[j], sep)) continue;
        const c = checkPair(tracks[i], tracks[j], sep);
        if (c) found.push(c);
      }
    }
    return found.sort((p, q) => q.lost - p.lost || p.tLoss - q.tLoss || p.minDist - q.minDist);
  }

  // ---- 3. Resolution -----------------------------------------------------

  /**
   * True when two paths keep separation from `fromS` seconds on, also between
   * steps. Within one step, u runs from 0 to 1 and both the horizontal offset
   * and the altitude gap change linearly.
   */
  function staysApart(A, B, sep, fromS) {
    const h = sep.h + C.RESOLVE_MARGIN_NM; // covers the slight curve of a turn within a step
    if (fromS === 0 && cannotMeet(A, B, { ...sep, h })) return true;
    const a = A.path;
    const b = B.path;
    for (let k = Math.ceil(fromS / C.STEP_S); k < a.x.length - 1; k++) {
      // Horizontal: solve |d + m u| = h, a quadratic in u.
      const dx = b.x[k] - a.x[k];
      const dy = b.y[k] - a.y[k];
      const mx = b.x[k + 1] - a.x[k + 1] - dx;
      const my = b.y[k + 1] - a.y[k + 1] - dy;
      const m2 = mx * mx + my * my;
      const c = dx * dx + dy * dy - h * h;
      let from = 0;
      let to = 1;
      if (m2 < 1e-12) {
        if (c >= 0) continue; // constant distance, and far enough
      } else {
        const half = dx * mx + dy * my;
        const disc = half * half - m2 * c;
        if (disc <= 0) continue; // never closer than h
        from = Math.max(from, (-half - Math.sqrt(disc)) / m2);
        to = Math.min(to, (-half + Math.sqrt(disc)) / m2);
      }
      // Vertical: the span where -v < gap + change u < v.
      const gap = b.alt[k] - a.alt[k];
      const change = b.alt[k + 1] - a.alt[k + 1] - gap;
      if (Math.abs(change) < 1e-9) {
        if (Math.abs(gap) >= sep.v) continue;
      } else {
        const u1 = (-sep.v - gap) / change;
        const u2 = (sep.v - gap) / change;
        from = Math.max(from, Math.min(u1, u2));
        to = Math.min(to, Math.max(u1, u2));
      }
      if (to - from > 1e-9) return false; // both minima broken together
    }
    return true;
  }

  /** Climb (+) or descend (-) by `ft`, or null if outside the allowed levels. */
  function levelChange(ac, ft) {
    const altitude = Math.round(ac.alt / C.LEVEL_ROUND_FT) * C.LEVEL_ROUND_FT + ft;
    if (altitude < C.LEVEL_FT[0] || altitude > C.LEVEL_FT[1]) return null;
    // FR-CON-10 wording
    return { id: ac.id, cmd: { altitude }, text: `${ac.cs}, ${ft > 0 ? "climb" : "descend"} ${geo.formatLevel(altitude)}` };
  }

  function turnBy(ac, side, deg) {
    const heading = Math.round(geo.norm360(ac.hdg + (side === "right" ? deg : -deg)));
    return { id: ac.id, cmd: { heading, turn: side }, text: `${ac.cs}, turn ${side} heading ${geo.formatHeading(heading)}` };
  }

  /** FR-CON-07: every one-aircraft manoeuvre for both aircraft, cheapest first. */
  function singleOptions(acs) {
    const options = [];
    for (const ac of acs) {
      for (const [ft, cost] of C.LEVEL_COSTS) {
        for (const sign of [1, -1]) options.push({ cost, steps: [levelChange(ac, sign * ft)] });
      }
      for (const [deg, cost] of C.TURN_COSTS) {
        for (const side of ["left", "right"]) options.push({ cost, steps: [turnBy(ac, side, deg)] });
      }
    }
    return options.sort((p, q) => p.cost - q.cost);
  }

  /** FR-CON-08: manoeuvres that move both aircraft, in the order of the SRS. */
  function combinedOptions([a, b]) {
    const [high, low] = a.alt >= b.alt ? [a, b] : [b, a];
    const split = (ft) => [levelChange(high, ft), levelChange(low, -ft)];
    return [
      { cost: C.COMBINED_COSTS.SPLIT_1000, steps: split(1000) },
      { cost: C.COMBINED_COSTS.BOTH_RIGHT_30, steps: [turnBy(a, "right", 30), turnBy(b, "right", 30)] },
      { cost: C.COMBINED_COSTS.SPLIT_2000, steps: split(2000) },
    ];
  }

  /** The aircraft as it would be with the instruction applied (a copy). */
  function withCommand(ac, { altitude, heading, turn, speed }) {
    const copy = { ...ac };
    if (altitude !== undefined) copy.tAlt = altitude;
    if (heading !== undefined) Object.assign(copy, { tHdg: geo.norm360(heading), turnDir: turn || null }); // FR-AI-13
    if (speed !== undefined) copy.tGs = speed;
    return copy;
  }

  /** Up to two accepted resolutions for a conflict: [best, alternative]. */
  function resolve(conflict, tracks, sep) {
    const pair = [conflict.a, conflict.b].map((id) => tracks.find((t) => t.ac.id === id));
    const others = tracks.filter((t) => !pair.includes(t));
    const partnerFrom = conflict.lost ? C.RESTORE_S : 0; // FR-CON-09

    function works({ steps }) {
      if (steps.includes(null)) return false;
      const now = pair.map((t) => {
        const step = steps.find((s) => s.id === t.ac.id);
        return step ? makeTrack(withCommand(t.ac, step.cmd), sep.look) : t;
      });
      if (!staysApart(now[0], now[1], sep, partnerFrom)) return false;
      const moved = now.filter((t, i) => t !== pair[i]);
      return moved.every((t) => others.every((o) => staysApart(t, o, sep, 0)));
    }

    function firstTwo(options) {
      const good = [];
      for (const option of options) {
        if (good.length < 2 && works(option)) good.push({ ...option, text: option.steps.map((s) => s.text).join("; ") });
      }
      return good;
    }

    const acs = pair.map((t) => t.ac);
    const single = firstTwo(singleOptions(acs));
    return single.length ? single : firstTwo(combinedOptions(acs));
  }

  // ---- Entry points ------------------------------------------------------

  /** Conflicts only. Quick; used when no suggestions are needed. */
  function detect(aircraft, sep) {
    return detectTracks(predictAll(aircraft, sep), sep);
  }

  /**
   * FR-AI-12: conflicts that an instruction would add to those predicted already.
   * Nothing is changed: it works on a copy of the aircraft.
   */
  function newConflicts(aircraft, id, cmd, sep) {
    const key = (c) => `${c.a}/${c.b}`;
    const before = new Set(detect(aircraft, sep).map(key));
    const after = aircraft.map((ac) => (ac.id === id ? withCommand(ac, cmd) : ac));
    return detect(after, sep).filter((c) => !before.has(key(c)));
  }

  /** Conflicts, each with its `resolutions`: [best, alternative], maybe empty. */
  function analyse(aircraft, sep) {
    const tracks = predictAll(aircraft, sep);
    return detectTracks(tracks, sep).map((c) => ({ ...c, resolutions: resolve(c, tracks, sep) }));
  }

  ATC.conflict = { cpa, predict, predictAll, checkPair, detect, newConflicts, analyse, withCommand };
})();
