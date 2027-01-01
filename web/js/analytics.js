/* web/js/analytics.js: the analytics dashboard (FR-ANA-06, 08, 09).
 *
 * It asks the server for one report (pipeline/analytics.py) and draws all of it.
 * Nothing is calculated here beyond positions on the screen, so the page, the
 * command line and the CSV files always show the same numbers.
 *
 * Charts are SVG, drawn at the real width of their box so text keeps its size.
 * All text reaches the page through textContent, never as HTML (NFR-SEC-05).
 */
"use strict";
(function () {
  const C = ATC.config;
  const A = C.ANALYTICS;
  const geo = ATC.geo;
  const $ = (id) => document.getElementById(id);
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

  let report = null; // the report on screen
  let demo = false; // true when it is the bundled one (FR-ANA-09)
  let request = 0; // number of the latest request, so a slow older answer is ignored

  // ---- Small helpers -----------------------------------------------------

  function element(tag, text = "", className = "") {
    const el = document.createElement(tag);
    el.textContent = text;
    if (className) el.className = className;
    return el;
  }

  function svg(tag, attributes = {}, text) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attributes)) el.setAttribute(name, value);
    if (text !== undefined) el.textContent = text;
    return el;
  }

  const number = (n) => (n === null ? "–" : n.toLocaleString("en-GB"));
  const clock = (hour) => String(hour).padStart(2, "0") + ":00";
  const plural = (n, word) => `${number(n)} ${word}${n === 1 ? "" : "s"}`;
  /** Airport local time as text, e.g. 2027-01-01 08:12. */
  const localTime = (ts) => new Date((ts + report.airport.utc_offset_s) * 1000).toISOString().slice(0, 16).replace("T", " ");
  const where = (spot) => `${spot.distance_nm.toFixed(1)} NM, bearing ${geo.formatHeading(spot.bearing_deg)}°`;
  const levels = (spot) => `${geo.formatLevel(spot.min_alt_ft)} to ${geo.formatLevel(spot.max_alt_ft)}`;

  /**
   * Show a tooltip for a chart mark: a strong first line, then details. Only marks
   * with a tabindex listen for focus, because Chrome makes every SVG element that
   * does a Tab stop, and the tables hold the same data (NFR-USE-01).
   */
  function addTip(mark, title, details = "") {
    const tip = $("tip");
    const show = (x, y) => {
      tip.replaceChildren(element("strong", title), details);
      tip.hidden = false;
      tip.style.left = Math.max(4, Math.min(x + 14, innerWidth - tip.offsetWidth - 4)) + "px";
      tip.style.top = (y + 14 + tip.offsetHeight > innerHeight ? y - tip.offsetHeight - 10 : y + 14) + "px";
    };
    const hide = () => (tip.hidden = true);
    mark.classList.add("mark");
    mark.addEventListener("pointermove", (e) => show(e.clientX, e.clientY));
    mark.addEventListener("pointerleave", hide);
    if (!mark.hasAttribute("tabindex")) return;
    mark.addEventListener("focus", () => {
      const box = mark.getBoundingClientRect();
      show(box.right, box.top);
    });
    mark.addEventListener("blur", hide);
  }

  /** An empty SVG filling the box `id`, described for screen readers. */
  function canvas(id, height, label) {
    const width = Math.max(260, $(id).clientWidth);
    const root = svg("svg", { width, height, role: "img", "aria-label": label });
    $(id).replaceChildren(root);
    return { root, width };
  }

  // ---- Tables ------------------------------------------------------------

  /**
   * Put a table into the box `id`. columns: [heading, value(row), isText].
   * `name` is the report table behind it, offered as a CSV download (FR-ANA-07).
   */
  function table(id, name, rows, columns) {
    const head = element("tr");
    for (const [heading, , isText] of columns) {
      const th = element("th", heading, isText ? "text" : "");
      th.scope = "col";
      head.append(th);
    }
    const body = document.createElement("tbody");
    for (const row of rows) {
      const tr = element("tr");
      for (const [, value, isText] of columns) {
        const v = value(row);
        tr.append(element("td", typeof v === "number" || v === null ? number(v) : v, isText ? "text" : ""));
      }
      body.append(tr);
    }
    const el = document.createElement("table");
    el.append(document.createElement("thead"), body);
    el.tHead.append(head);
    $(id).tabIndex = 0; // wide tables scroll sideways, also by keyboard
    $(id).replaceChildren(rows.length ? el : element("p", "Nothing recorded in this period.", "hint"));
    if (rows.length && !demo) {
      const link = element("a", "Download CSV", "csv");
      link.href = "/api/analytics/export?" + new URLSearchParams({ ...options(), table: name });
      $(id).append(link);
    }
  }

  // ---- Headline and tiles ------------------------------------------------

  function renderLead() {
    const { findings, tables } = report;
    const [summary] = tables.summary;
    const [flights] = tables.flight_counts;
    const [totals] = tables.encounter_totals;
    const [peak] = tables.peak_moment;
    const span = summary.first_ts === null ? "" : `, ${localTime(summary.first_ts)} to ${localTime(summary.last_ts)} local time`;
    $("data-label").textContent = `${report.airport.code} ${report.airport.name}: ${report.data_label}${span}`;
    $("headline").textContent = findings.headline;
    $("sentences").replaceChildren(...findings.sentences.map((s) => element("li", s)));
    const tiles = [
      ["Flights", number(flights.flights), plural(flights.airlines, "airline")],
      ["Average airborne", summary.avg_aircraft === null ? "–" : summary.avg_aircraft.toFixed(1), `over ${plural(summary.snapshots, "snapshot")}`],
      ["Most at once", peak ? number(peak.aircraft) : "–", peak ? localTime(peak.ts) : ""],
      ["Encounters", number(totals.encounters), `${number(totals.predicted)} predicted only`],
      ["Losses of separation", number(totals.los), "under 3 NM and 1,000 ft"],
      ["Per 1,000 flights", findings.per_1000_flights === null ? "–" : findings.per_1000_flights.toFixed(1), "encounters"],
    ];
    $("kpis").replaceChildren(
      ...tiles.map(([label, value, note]) => {
        const tile = element("div");
        tile.append(element("dt", label), element("dd", value), element("dd", note, "note"));
        return tile;
      })
    );
  }

  // ---- Hotspot map -------------------------------------------------------

  function renderMap() {
    const { hotspots, density } = report.tables;
    const edge = A.MAP_NM;
    const box = $("map").clientWidth;
    const size = Math.min(Math.max(260, box), A.MAP_MAX_PX);
    const { root } = canvas("map", size, `Map of ${plural(hotspots.length, "hotspot cell")} within ${edge} NM. The table below has the same data.`);
    root.setAttribute("width", size);
    const centre = size / 2;
    const scale = (centre - 22) / edge; // pixels per NM; the margin holds N, E, S and W
    const x = (nm) => centre + nm * scale;
    const y = (nm) => centre - nm * scale;
    const cell = report.cell_nm * scale;

    // Traffic: one blue, more opaque where busier. The square root keeps quiet areas visible.
    const clip = svg("clipPath", { id: "scope" });
    clip.append(svg("circle", { cx: centre, cy: centre, r: edge * scale }));
    const cells = svg("g", { "clip-path": "url(#scope)" });
    const most = Math.max(1, ...density.map((d) => d.positions));
    for (const d of density) {
      const rect = svg("rect", { x: x(d.x_nm) - cell / 2, y: y(d.y_nm) - cell / 2, width: cell + 0.3, height: cell + 0.3, class: "traffic" });
      rect.setAttribute("fill-opacity", (0.06 + 0.64 * Math.sqrt(d.positions / most)).toFixed(3));
      addTip(rect, `${number(d.positions)} positions`, "Traffic in this cell");
      cells.append(rect);
    }
    root.append(clip, cells);

    for (let nm = A.MAP_RING_NM; nm <= edge; nm += A.MAP_RING_NM) {
      root.append(svg("circle", { cx: centre, cy: centre, r: nm * scale, class: "grid", "pointer-events": "none" }));
      if (nm < edge) root.append(svg("text", { x: centre + 4, y: y(nm) + 14, "pointer-events": "none" }, nm === A.MAP_RING_NM ? `${nm} NM` : nm));
    }
    for (const [name, deg] of [["N", 0], ["E", 90], ["S", 180], ["W", 270]]) {
      const p = geo.project(0, 0, deg, edge + 11 / scale);
      root.append(svg("text", { x: x(p.x), y: y(p.y) + 4, "text-anchor": "middle" }, name));
    }
    const ends = [0, 180].map((turn) => geo.project(0, 0, report.airport.runway_hdg_deg + turn, C.RADAR.RUNWAY_NM / 2));
    root.append(svg("line", { x1: x(ends[0].x), y1: y(ends[0].y), x2: x(ends[1].x), y2: y(ends[1].y), class: "runway", "pointer-events": "none" }));

    // Encounters, largest first so that small circles stay on top.
    const numbers = [];
    hotspots.forEach((h, i) => {
      const r = Math.max(A.CIRCLE_MIN_PX, geo.hotspotRadius(h.encounters, hotspots[0].encounters, report.cell_nm) * scale);
      const mark = svg("g", i < A.TOP ? { tabindex: 0, role: "img" } : {});
      const at = { cx: x(h.x_nm), cy: y(h.y_nm) };
      mark.append(svg("circle", { ...at, r: Math.max(r, A.HIT_PX), class: "hit" }), svg("circle", { ...at, r, class: "hotspot" }));
      const title = `${plural(h.encounters, "encounter")}, ${h.los} with separation lost`;
      const details = `${where(h)}\nAverage closest ${h.avg_min_dist_nm.toFixed(1)} NM\n${levels(h)}`;
      addTip(mark, title, details);
      if (i < A.TOP) mark.setAttribute("aria-label", `${title}. ${details}`);
      root.append(mark);
      if (i < A.NUMBERED) numbers.push(svg("text", { x: at.cx, y: at.cy + 5, "text-anchor": "middle", class: "number", "pointer-events": "none" }, i + 1));
    });
    root.append(...numbers);
  }

  function renderHotspots() {
    const { hotspots, encounter_totals: [{ encounters }] } = report.tables;
    $("top-hotspots").replaceChildren(
      ...hotspots.slice(0, A.TOP).map((h) => {
        const li = element("li");
        const share = Math.round((100 * h.encounters) / encounters);
        li.append(element("strong", where(h)));
        li.append(element("span", `${plural(h.encounters, "encounter")} (${share}% of all), ${h.los} with separation lost. Average closest ${h.avg_min_dist_nm.toFixed(1)} NM, ${levels(h)}.`));
        return li;
      })
    );
    if (!hotspots.length) $("top-hotspots").replaceChildren(element("li", "No encounters in this period."));
    table("hotspots-table", "hotspots", hotspots, [
      ["Distance (NM)", (h) => h.distance_nm],
      ["Bearing", (h) => geo.formatHeading(h.bearing_deg) + "°"],
      ["Encounters", (h) => h.encounters],
      ["Separation lost", (h) => h.los],
      ["Avg closest (NM)", (h) => h.avg_min_dist_nm],
      ["Altitudes", levels],
    ]);
  }

  // ---- Hourly charts: two charts, one axis each --------------------------

  /** A round step that gives at most about four gridlines. */
  function niceStep(max) {
    const power = 10 ** Math.floor(Math.log10(max / 4));
    return [1, 2, 5, 10].map((m) => m * power).find((step) => max / step <= 4.001);
  }

  /** 24 columns. value(h) may be null where nothing was recorded. */
  function columns(id, className, label, value, tip, wholeNumbers) {
    const { hourly } = report.tables;
    const height = 220;
    const { root, width } = canvas(id, height, label + " The table below has the same data.");
    const left = 34;
    const top = 20;
    const base = height - 24;
    const max = Math.max(...hourly.map((h) => value(h) ?? 0));
    const step = max ? Math.max(niceStep(max), wholeNumbers ? 1 : 0) : 1;
    const axisTop = Math.max(step, Math.ceil(max / step) * step);
    const y = (v) => base - (v / axisTop) * (base - top);
    for (let i = 0; i * step <= axisTop * 1.001; i++) {
      const v = Number((i * step).toPrecision(6));
      root.append(svg("line", { x1: left, x2: width, y1: y(v), y2: y(v), class: v ? "grid" : "axis" }));
      root.append(svg("text", { x: left - 7, y: y(v) + 4, "text-anchor": "end" }, v));
    }
    const slot = (width - left) / 24;
    const bar = Math.min(24, slot - 2);
    const peak = hourly.findIndex((h) => value(h) === max);
    hourly.forEach((h, i) => {
      const v = value(h);
      const x = left + i * slot;
      const mark = svg("g");
      mark.append(svg("rect", { x, y: top, width: slot, height: base - top, class: "hit" }));
      if (v) {
        const r = Math.min(4, bar / 2, base - y(v)); // rounded at the data end only
        const x0 = x + (slot - bar) / 2;
        mark.append(svg("path", { class: className, d: `M${x0} ${base}V${y(v) + r}q0 ${-r} ${r} ${-r}h${bar - 2 * r}q${r} 0 ${r} ${r}V${base}Z` }));
        if (i === peak) mark.append(svg("text", { x: x + slot / 2, y: y(v) - 5, "text-anchor": "middle", class: "strong" }, wholeNumbers ? v : v.toFixed(1)));
      }
      addTip(mark, ...tip(h));
      root.append(mark);
      if (i % 3 === 0) root.append(svg("text", { x: x + slot / 2, y: height - 6, "text-anchor": "middle" }, String(i).padStart(2, "0")));
    });
  }

  function renderHourly() {
    const from = (h) => `From ${clock(h.hour)} local time`;
    columns("hourly-traffic", "traffic", "Column chart of average airborne aircraft for each local hour.", (h) => h.avg_aircraft,
      (h) => [h.avg_aircraft === null ? "Not recorded" : `${h.avg_aircraft.toFixed(1)} aircraft`, from(h)], false);
    columns("hourly-encounters", "encounter", "Column chart of encounters for each local hour.", (h) => h.encounters,
      (h) => [plural(h.encounters, "encounter"), `${h.los} with separation lost\n${from(h)}`], true);
    table("hourly-table", "hourly", report.tables.hourly, [
      ["Hour", (h) => clock(h.hour), true],
      ["Average aircraft", (h) => h.avg_aircraft],
      ["Encounters", (h) => h.encounters],
      ["Separation lost", (h) => h.los],
      ["Snapshots", (h) => h.snapshots],
    ]);
  }

  // ---- Weekday and hour heatmap ------------------------------------------

  function renderHeatmap() {
    const rows = report.tables.weekday_hour;
    const at = new Map(rows.map((r) => [r.weekday * 24 + r.hour, r]));
    const rowHeight = 26;
    const top = 4;
    const bottom = top + 7 * rowHeight;
    const { root, width } = canvas("heatmap", bottom + 52, "Heatmap of average airborne aircraft by weekday and local hour. The table below has the same data.");
    const left = 38;
    const slot = (width - left) / 24;
    const most = Math.max(1, ...rows.map((r) => r.avg_aircraft));
    const opacity = (v) => (0.08 + 0.92 * (v / most)).toFixed(3);
    DAYS.forEach((day, d) => {
      const y = top + d * rowHeight;
      root.append(svg("text", { x: 0, y: y + 17 }, day));
      for (let hour = 0; hour < 24; hour++) {
        const r = at.get(d * 24 + hour);
        const rect = svg("rect", { x: left + hour * slot, y, width: slot - 2, height: rowHeight - 2, rx: 2, class: r ? "traffic" : "grid" });
        if (r) rect.setAttribute("fill-opacity", opacity(r.avg_aircraft));
        const mark = svg("g");
        mark.append(svg("rect", { x: left + hour * slot, y, width: slot, height: rowHeight, class: "hit" }), rect);
        addTip(mark, r ? `${r.avg_aircraft.toFixed(1)} aircraft` : "Not recorded", `${day} from ${clock(hour)}`);
        root.append(mark);
      }
    });
    for (let hour = 0; hour < 24; hour += 3) {
      root.append(svg("text", { x: left + (hour + 0.5) * slot - 1, y: bottom + 14, "text-anchor": "middle" }, String(hour).padStart(2, "0")));
    }
    // Colour scale
    const steps = 5;
    const y = bottom + 30;
    root.append(svg("text", { x: left, y: y + 12 }, "0"));
    for (let i = 0; i < steps; i++) {
      root.append(svg("rect", { x: left + 16 + i * 26, y, width: 24, height: 14, rx: 2, class: "traffic", "fill-opacity": opacity((most * i) / (steps - 1)) }));
    }
    root.append(svg("text", { x: left + 20 + steps * 26, y: y + 12 }, `${most.toFixed(0)} aircraft; outlined means not recorded`));

    table("heatmap-table", "weekday_hour", rows.length ? DAYS.map((day, d) => ({ day, d })) : [], [
      ["Day", (r) => r.day, true],
      ...Array.from({ length: 24 }, (_, hour) => [String(hour).padStart(2, "0"), ({ d }) => at.get(d * 24 + hour)?.avg_aircraft ?? null]),
    ]);
  }

  // ---- Altitude bands ----------------------------------------------------

  function renderBands() {
    const bands = [...report.tables.altitude_bands].reverse(); // highest at the top, as in the air
    const group = 52;
    const { root, width } = canvas("bands", bands.length * group, "Paired bars of traffic share and encounter share by altitude band. The table below has the same data.");
    const left = 92;
    const room = width - left - 48; // space for the label of a 100% bar
    bands.forEach((b, i) => {
      const y = i * group + 6;
      const mark = svg("g");
      mark.append(svg("rect", { x: 0, y, width, height: group - 6, class: "hit" }));
      mark.append(svg("text", { x: 0, y: y + 23, class: "strong" }, b.band));
      [["traffic", b.traffic_share], ["encounter", b.encounter_share]].forEach(([name, share], j) => {
        const w = ((share ?? 0) / 100) * room;
        const y0 = y + j * 18;
        const r = Math.min(4, w);
        if (w > 0) mark.append(svg("path", { class: name, d: `M${left} ${y0}h${w - r}q${r} 0 ${r} ${r}v${16 - 2 * r}q0 ${r} ${-r} ${r}h${r - w}Z` }));
        mark.append(svg("text", { x: left + w + 6, y: y0 + 13 }, share === null ? "–" : `${share.toFixed(share < 10 ? 1 : 0)}%`));
      });
      addTip(mark, b.band, `${number(b.positions)} positions, ${plural(b.encounters, "encounter")}` + (b.risk ? `\n${b.risk.toFixed(1)} times its share of traffic` : ""));
      root.append(mark);
    });
    root.append(svg("line", { x1: left, x2: left, y1: 0, y2: bands.length * group, class: "axis" }));
    table("bands-table", "altitude_bands", bands, [
      ["Band", (b) => b.band, true],
      ["Traffic (%)", (b) => b.traffic_share],
      ["Encounters (%)", (b) => b.encounter_share],
      ["Encounters", (b) => b.encounters],
      ["Encounter / traffic share", (b) => b.risk],
    ]);
  }

  // ---- Plain tables ------------------------------------------------------

  function renderTables() {
    const t = report.tables;
    table("airlines-table", "airlines", t.airlines, [
      ["Airline", (a) => a.airline, true],
      ["Flights", (a) => a.flights],
      ["Encounters", (a) => a.encounters],
      ["Per 1,000 flights", (a) => a.per_1000_flights],
    ]);
    table("recent-table", "recent_encounters", t.recent_encounters, [
      ["Local time", (e) => localTime(e.first_ts), true],
      ["Aircraft", (e) => `${e.cs1 || e.ac1} / ${e.cs2 || e.ac2}`, true],
      ["Kind", (e) => (e.kind === "LOS" ? "Separation lost" : "Predicted"), true],
      ["Closest (NM)", (e) => e.min_dist_nm],
      ["Vertical (ft)", (e) => e.dalt_ft],
      ["Level", (e) => geo.formatLevel(e.alt_ft)],
      ["Where", where, true],
    ]);
    table("busiest-table", "busiest_hours", t.busiest_hours, [
      ["Day", (h) => h.day, true],
      ["From", (h) => clock(h.hour), true],
      ["Average aircraft", (h) => h.avg_aircraft],
      ["Most at once", (h) => h.max_aircraft],
      ["Snapshots", (h) => h.snapshots],
    ]);
    table("quality-table", "data_quality", t.data_quality, [
      ["Day", (d) => d.day, true],
      ["Data", (d) => (d.synthetic ? A.SYNTHETIC_LABEL : "recorded"), true], // FR-ANA-08
      ["Snapshots", (d) => d.snapshots],
      ["Records", (d) => d.raw_count],
      ["Kept", (d) => d.kept_count],
      ["Kept (%)", (d) => d.kept_pct],
      ["No position", (d) => d.dropped_no_pos],
      ["Stale", (d) => d.dropped_stale],
      ["Invalid", (d) => d.dropped_invalid],
      ["Duplicate", (d) => d.dropped_dup],
      ["Out of range", (d) => d.dropped_range],
      ["Latency (ms)", (d) => d.avg_latency_ms],
    ]);
  }

  function renderCharts() {
    $("tip").hidden = true;
    renderMap();
    renderHourly();
    renderHeatmap();
    renderBands();
  }

  function render() {
    $("report").hidden = false; // before drawing: charts measure their boxes
    renderLead();
    renderHotspots();
    renderTables();
    renderCharts();
  }

  // ---- Loading -----------------------------------------------------------

  const options = () => ({ airport: $("airport").value, days: $("days").value, cell: $("cell").value });

  function notice(text) {
    $("notice").textContent = text;
    $("notice").hidden = !text;
  }

  async function getJson(url) {
    const response = await ATC.site.request(url);
    if (!response.ok) throw Object.assign(new Error(`HTTP ${response.status}`), { status: response.status });
    return response.json();
  }

  async function loadReport() {
    const mine = ++request;
    $("report").classList.add("loading"); // keep the old report in view, dimmed
    try {
      const answer = await getJson("/api/analytics/report?" + new URLSearchParams(options()));
      if (mine !== request) return;
      report = answer;
      notice("");
      render();
    } catch (err) {
      if (mine !== request) return;
      notice(`The report could not be loaded (${err.message}). ${ATC.site.isPublic ? "Try again in a minute." : "Check that python server.py is running."}`);
    }
    $("report").classList.remove("loading");
  }

  const airportOption = (code, name, synthetic) => new Option(`${code} ${name}${synthetic ? ` (${A.SYNTHETIC_LABEL})` : ""}`, code);

  /** FR-ANA-09: no server, so show the bundled report. Its airport, period and grid are fixed. */
  async function loadDemo() {
    demo = true;
    for (const id of ["airport", "days", "cell"]) $(id).disabled = true;
    $("collector").textContent = "Not available without the server.";
    try {
      report = await getJson("data/demo-report.json");
    } catch {
      notice("No server is running and the bundled demo report could not be read. Run python server.py, then open http://localhost:8000/analytics.html.");
      return;
    }
    $("airport").replaceChildren(airportOption(report.airport.code, report.airport.name, report.synthetic));
    $("days").value = report.period.days;
    $("cell").value = report.cell_nm;
    if (ATC.site.isPublic) notice(`The server did not answer, so this is a bundled report of ${A.SYNTHETIC_LABEL}. Reload the page to try again.`);
    else notice(`No server is running, so this is a bundled report of ${A.SYNTHETIC_LABEL}. Run python server.py to see your own recordings.`);
    render();
  }

  async function showCollector() {
    try {
      const c = await getJson("/api/collector");
      const last = Object.entries(c.last).map(([code, r]) => `${code} ${r.ok ? `${r.kept} aircraft at ${geo.formatClock(new Date(r.ts * 1000))}` : `failed: ${r.error}`}`);
      $("collector").textContent = c.running
        ? [`Recording ${c.airports.join(", ")} every ${c.interval_s} s`, plural(c.cycles, "cycle"), plural(c.errors, "error"), ...last].join(" · ")
        : "Not recording. Start it with python server.py --collect EGLL";
    } catch {
      $("collector").textContent = "The server is not answering.";
    }
  }

  async function start() {
    $("cell").replaceChildren(...A.CELLS_NM.map((n) => new Option(n + " NM", n)));
    $("cell").value = A.CELL_NM;
    let online = false;
    try {
      online = (await getJson("/api/health")).ok === true;
    } catch {
      // No server of ours: online stays false.
    }
    if (!online) return loadDemo();

    if (ATC.site.isPublic) {
      $("collector").textContent = "This public site does not record traffic."; // FR-PUB-04
    } else {
      showCollector();
      setInterval(showCollector, A.COLLECTOR_EVERY_MS);
    }
    return loadAirports();
  }

  async function loadAirports() {
    let airports;
    try {
      airports = await getJson("/api/analytics/airports");
    } catch (err) {
      if (ATC.site.isPublic && err.status === 503) { // FR-PUB-03
        setTimeout(loadAirports, C.SITE.PREPARING_RETRY_MS);
        return notice("The demo data is being prepared. This page will show it in a minute.");
      }
      return notice(`The list of airports could not be loaded (${err.message}).`);
    }
    if (!airports.length) {
      for (const id of ["airport", "days", "cell"]) $(id).disabled = true;
      return notice("Nothing is recorded yet. Record with python server.py --collect EGLL, or make demo history with python -m pipeline.seed_demo, then reload this page.");
    }
    $("airport").replaceChildren(...airports.map((a) => airportOption(a.code, a.name, a.synthetic)));
    // The radar page links here with its airport; otherwise open the one with most data.
    const asked = new URLSearchParams(location.search).get("airport");
    const fullest = airports.reduce((best, a) => (a.snapshots > best.snapshots ? a : best));
    $("airport").value = airports.some((a) => a.code === asked) ? asked : fullest.code;
    for (const id of ["airport", "days", "cell"]) $(id).addEventListener("change", loadReport);
    return loadReport();
  }

  // Redraw the charts when the window changes width.
  let drawnWidth = 0;
  new ResizeObserver(([{ contentRect }]) => {
    const width = Math.round(contentRect.width);
    if (!report || width === 0 || width === drawnWidth) return;
    drawnWidth = width;
    renderCharts();
  }).observe($("report"));

  start();
})();
