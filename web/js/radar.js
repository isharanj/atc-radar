/* web/js/radar.js: draws the radar scope on a canvas and finds clicked aircraft.
 *
 * It only reads the view it is given and never changes an aircraft.
 * Colours come from the CSS variables in style.css.
 */
"use strict";
(function () {
  const C = ATC.config;
  const R = C.RADAR;
  const geo = ATC.geo;

  const MARGIN_PX = 40; // room for compass labels and aircraft just out of range
  const FONT_PX = 13;
  const LINE_PX = 16;
  const SYMBOL_PX = 8;
  const LABEL_GAP_PX = 12;
  // Data block positions to try, in order: [right of symbol?, px down from it].
  const SLOTS = [[true, -12], [true, 12], [false, -12], [false, 12], [true, -36], [true, 36], [false, -36], [false, 36]];

  /** FR-RAD-04 line 2: level, arrow, cleared level if different, ground speed. */
  function levelLine(ac) {
    const arrow = ac.vs > R.VS_ARROW_FPM ? "↑" : ac.vs < -R.VS_ARROW_FPM ? "↓" : "";
    const level = geo.hundreds(ac.alt);
    const cleared = ac.tAlt === null ? level : geo.hundreds(ac.tAlt);
    const target = cleared === level ? "" : (arrow ? "" : " ") + cleared;
    return `${level}${arrow}${target} ${Math.round(ac.gs)}`;
  }

  function overlaps(a, b) {
    return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
  }

  function createRadar(canvas) {
    const ctx = canvas.getContext("2d");
    const css = getComputedStyle(document.documentElement);
    const colour = (name) => css.getPropertyValue("--" + name).trim();
    const COL = {};
    for (const n of ["bg", "text", "dim", "grid", "green", "amber", "red", "cyan", "encounter"]) COL[n] = colour(n);
    const FONT = `${FONT_PX}px ${colour("mono")}`;
    const calm = matchMedia("(prefers-reduced-motion: reduce)");

    let width = 0;
    let height = 0;
    let targets = []; // what was drawn last frame, for pick()
    const slotOf = new Map(); // aircraft id -> data block slot, so blocks stay put

    /** Match the canvas to its displayed size and the screen's pixel density. */
    function resize() {
      const dpr = devicePixelRatio || 1;
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function line(a, b) {
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();
    }

    function draw(view) {
      const cx = width / 2;
      const cy = height / 2;
      const radius = Math.max(10, Math.min(cx, cy) - MARGIN_PX);
      const scale = radius / view.rangeNm;
      const toPx = (p) => ({ x: cx + p.x * scale, y: cy - p.y * scale });

      ctx.fillStyle = COL.bg;
      ctx.fillRect(0, 0, width, height);
      ctx.font = FONT;
      ctx.lineWidth = 1;
      // FR-RAD-03: no sweep while paused or when reduced motion is requested.
      if (!view.paused && !calm.matches) drawSweep(cx, cy, radius, view.now);
      drawScope(view, cx, cy, radius, scale);
      drawRunway(view, toPx);
      drawHotspots(view.hotspots, toPx, scale);
      for (const c of view.conflicts) drawConflict(c, view, toPx, scale);
      drawAircraft(view, toPx);
    }

    function drawSweep(cx, cy, radius, now) {
      const angle = ((now / 1000 / R.SWEEP_S) % 1) * 2 * Math.PI - Math.PI / 2;
      const fade = ctx.createConicGradient(angle, cx, cy);
      fade.addColorStop(0, "transparent");
      fade.addColorStop(0.85, "transparent");
      fade.addColorStop(1, COL.green);
      ctx.globalAlpha = 0.18;
      ctx.fillStyle = fade;
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, 2 * Math.PI);
      ctx.fill();
      ctx.globalAlpha = 1;
    }

    /** FR-RAD-01: range rings with labels, compass ticks and labels. */
    function drawScope(view, cx, cy, radius, scale) {
      ctx.strokeStyle = COL.grid;
      ctx.fillStyle = COL.dim;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      const spacing = C.RING_SPACING_NM[view.rangeNm];
      for (let nm = spacing; nm < view.rangeNm; nm += spacing) {
        ctx.beginPath();
        ctx.arc(cx, cy, nm * scale, 0, 2 * Math.PI);
        ctx.stroke();
        ctx.fillText(nm, cx, cy - nm * scale - 9);
      }
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, 2 * Math.PI);
      ctx.stroke();
      ctx.fillText(view.rangeNm + " NM", cx, cy - radius + 18);

      for (let deg = 0; deg < 360; deg += 10) {
        const major = deg % 30 === 0;
        const sin = Math.sin(deg * geo.RAD);
        const cos = -Math.cos(deg * geo.RAD);
        const at = (r) => ({ x: cx + sin * r, y: cy + cos * r });
        ctx.strokeStyle = major ? COL.dim : COL.grid;
        line(at(radius), at(radius + (major ? 10 : 6)));
        if (major) {
          const p = at(radius + 24);
          ctx.fillText(String(deg).padStart(3, "0"), p.x, p.y);
        }
      }
    }

    /** FR-RAD-01: runway, dashed extended centrelines and the ICAO code. */
    function drawRunway(view, toPx) {
      const hdg = view.airport.rwy;
      const along = (nm) => toPx(geo.project(0, 0, hdg, nm));
      const half = R.RUNWAY_NM / 2;
      ctx.strokeStyle = COL.dim;
      ctx.setLineDash([6, 6]);
      line(along(half), along(half + R.CENTRELINE_NM));
      line(along(-half), along(-half - R.CENTRELINE_NM));
      ctx.setLineDash([]);
      ctx.strokeStyle = COL.text;
      ctx.lineWidth = 4;
      line(along(-half), along(half));
      ctx.lineWidth = 1;
      // Put the code beside the runway, not on it.
      const side = geo.project(0, 0, hdg + 90, 1);
      const c = toPx({ x: 0, y: 0 });
      ctx.fillStyle = COL.text;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(view.code, c.x + side.x * 26, c.y - side.y * 18);
    }

    /** FR-ANA-10: recorded hotspot cells, as translucent circles under the traffic. */
    function drawHotspots({ cells, cellNm }, toPx, scale) {
      ctx.fillStyle = COL.encounter;
      ctx.globalAlpha = 0.35;
      for (const cell of cells) {
        const p = toPx({ x: cell.x_nm, y: cell.y_nm });
        const r = geo.hotspotRadius(cell.encounters, cells[0].encounters, cellNm) * scale;
        ctx.beginPath();
        ctx.arc(p.x, p.y, Math.max(C.ANALYTICS.CIRCLE_MIN_PX, r), 0, 2 * Math.PI);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
    }

    /** FR-CON-13: protected zones, joining line, closest-point marks, countdown. */
    function drawConflict(c, view, toPx, scale) {
      const ends = [c.a, c.b].map((id) => view.aircraft.find((ac) => ac.id === id));
      if (ends.includes(undefined)) return; // one landed or left since the last check
      const [a, b] = ends.map(toPx);
      ctx.strokeStyle = ctx.fillStyle = c.lost ? COL.red : COL.amber;
      ctx.setLineDash([4, 4]);
      for (const p of [a, b]) {
        ctx.beginPath();
        ctx.arc(p.x, p.y, (view.sepH / 2) * scale, 0, 2 * Math.PI);
        ctx.stroke();
      }
      line(a, b);
      ctx.setLineDash([]);
      for (const p of [toPx(c.posA), toPx(c.posB)]) {
        line({ x: p.x - 5, y: p.y - 5 }, { x: p.x + 5, y: p.y + 5 });
        line({ x: p.x - 5, y: p.y + 5 }, { x: p.x + 5, y: p.y - 5 });
      }
      const label = c.lost ? "LOSS" : geo.formatTime(c.tLoss);
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      const w = ctx.measureText(label).width + 6;
      ctx.fillStyle = COL.bg;
      ctx.fillRect(mid.x - w / 2, mid.y - LINE_PX / 2, w, LINE_PX);
      ctx.fillStyle = ctx.strokeStyle;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(label, mid.x, mid.y);
    }

    /** FR-RAD-05 colour. view.status maps id -> "predicted" | "lost". */
    function colourOf(ac, view) {
      if (ac.id === view.selectedId) return COL.cyan;
      const status = view.status.get(ac.id);
      return status === "lost" ? COL.red : status === "predicted" ? COL.amber : COL.green;
    }

    function drawAircraft(view, toPx) {
      const pulse = calm.matches ? 1 : 0.65 + 0.35 * Math.cos((view.now / 1000 / R.PULSE_S) * 2 * Math.PI);
      targets = view.aircraft.map((ac) => ({ ac, ...toPx(ac), box: null }));

      for (const t of targets) {
        const { ac } = t;
        if (ac.ground) {
          ctx.fillStyle = COL.dim;
          ctx.beginPath();
          ctx.arc(t.x, t.y, 2, 0, 2 * Math.PI);
          ctx.fill();
          continue;
        }
        const status = view.status.get(ac.id);
        const col = colourOf(ac, view);
        ctx.fillStyle = ctx.strokeStyle = col;
        if (ac.id === view.selectedId) drawPath(ac, toPx);

        // FR-RAD-04: trail (older points fainter), leader line, square symbol.
        ac.trail.forEach((point, i) => {
          const q = toPx(point);
          ctx.globalAlpha = 0.15 + (0.45 * (i + 1)) / ac.trail.length;
          ctx.fillRect(q.x - 1.5, q.y - 1.5, 3, 3);
        });
        ctx.globalAlpha = status === "lost" ? pulse : 1;
        line(t, toPx(geo.project(ac.x, ac.y, ac.hdg, (ac.gs * R.LEADER_S) / 3600)));
        ctx.fillRect(t.x - SYMBOL_PX / 2, t.y - SYMBOL_PX / 2, SYMBOL_PX, SYMBOL_PX);

        // A selected aircraft is cyan, so show its conflict state as a frame.
        if (status && ac.id === view.selectedId) {
          ctx.strokeStyle = status === "lost" ? COL.red : COL.amber;
          ctx.lineWidth = 2;
          ctx.strokeRect(t.x - SYMBOL_PX, t.y - SYMBOL_PX, SYMBOL_PX * 2, SYMBOL_PX * 2);
          ctx.lineWidth = 1;
        }
        ctx.globalAlpha = 1;
      }
      drawLabels(view);
    }

    /** FR-RAD-06: dotted predicted trajectory of the selected aircraft. */
    function drawPath(ac, toPx) {
      ctx.setLineDash([2, 5]);
      ctx.beginPath();
      for (const p of ATC.sim.predictPath(ac, R.PATH_S, R.PATH_STEP_S)) {
        const q = toPx(p);
        ctx.lineTo(q.x, q.y);
      }
      ctx.stroke();
      ctx.setLineDash([]);
    }

    /** Draw data blocks at full brightness, moving one only if it would overlap. */
    function drawLabels(view) {
      const placed = [];
      const half = SYMBOL_PX / 2;
      const symbols = targets.map((t) => ({ ac: t.ac, area: { x: t.x - half, y: t.y - half, w: SYMBOL_PX, h: SYMBOL_PX } }));
      const present = new Set();
      ctx.textAlign = "left";
      ctx.textBaseline = "top";
      for (const t of targets) {
        if (t.ac.ground) continue;
        present.add(t.ac.id);
        const lines = [t.ac.cs, levelLine(t.ac)];
        const w = Math.max(...lines.map((s) => ctx.measureText(s).width));
        const h = LINE_PX * 2;
        const boxFor = ([right, down]) => ({
          x: right ? t.x + LABEL_GAP_PX : t.x - LABEL_GAP_PX - w,
          y: t.y + down - h / 2,
          w,
          h,
        });
        const last = slotOf.get(t.ac.id) || 0;
        const order = [last, ...SLOTS.keys()];
        const free = order.find((i) => {
          const box = boxFor(SLOTS[i]);
          return !symbols.some((s) => s.ac !== t.ac && overlaps(box, s.area)) && !placed.some((other) => overlaps(box, other));
        });
        const slot = free === undefined ? last : free;
        slotOf.set(t.ac.id, slot);
        t.box = boxFor(SLOTS[slot]);
        placed.push(t.box);

        ctx.fillStyle = colourOf(t.ac, view);
        ctx.fillText(lines[0], t.box.x, t.box.y);
        ctx.fillText(lines[1], t.box.x, t.box.y + LINE_PX);
      }
      for (const id of slotOf.keys()) if (!present.has(id)) slotOf.delete(id);
    }

    /** FR-RAD-06: the aircraft at a canvas point, or null. Symbols beat blocks. */
    function pick(x, y) {
      let best = null;
      let bestPx = R.PICK_PX;
      for (const t of targets) {
        const d = Math.hypot(t.x - x, t.y - y);
        if (d <= bestPx) {
          best = t;
          bestPx = d;
        }
      }
      if (!best) {
        best = targets.find((t) => t.box && x >= t.box.x && x <= t.box.x + t.box.w && y >= t.box.y && y <= t.box.y + t.box.h);
      }
      return best ? best.ac : null;
    }

    return { resize, draw, pick };
  }

  ATC.radar = { createRadar, levelLine };
})();
