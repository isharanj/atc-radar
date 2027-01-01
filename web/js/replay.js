/* web/js/replay.js: plays the recorded sample of live traffic (FR-LIV-12).
 *
 * load() fetches and unpacks the file (format in SRS 11.4), and createReplay() says
 * which aircraft there are at any second of it, between two reports too. live.js
 * decides when it is shown. No drawing and no page code.
 *
 * Recorded aircraft have no clearances and cannot be instructed (FR-LIV-09).
 */
"use strict";
(function () {
  const L = ATC.config.LIVE;
  const geo = ATC.geo;

  async function load() {
    const response = await fetch(L.RECORDING.url);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return unpack(await response.arrayBuffer());
  }

  /** JSON from a gzip file, or from one that the browser has already unpacked for a host's sake. */
  async function unpack(buffer) {
    const [a, b] = new Uint8Array(buffer, 0, 2);
    const body = new Response(buffer);
    if (a !== 0x1f || b !== 0x8b) return body.json();
    return new Response(body.body.pipeThrough(new DecompressionStream("gzip"))).json();
  }

  /** Undo the differences: [5, 1, 1] -> [5, 6, 7], each multiplied by scale. */
  function decode(list, scale = 1) {
    let sum = 0;
    return list.map((step) => (sum += step) * scale);
  }

  function readTrack(entry, airport) {
    const lat = decode(entry.lat, 1e-4);
    const lon = decode(entry.lon, 1e-4);
    const [alt, gs, hdg, vs, ground] = ["alt", "gs", "hdg", "vs", "ground"].map((key) => decode(entry[key]));
    const reports = decode(entry.t, 0.1).map((t, i) => ({
      t, ...geo.fromLatLon(airport, lat[i], lon[i]), alt: alt[i], gs: gs[i], hdg: hdg[i], vs: vs[i], ground: ground[i] === 1,
    }));
    const { id, cs, type } = entry;
    return { reports, at: 0, ac: { id, cs, type, squawk: "", tHdg: null, tAlt: null, tGs: null, turnDir: null, src: "recorded", trail: [] } };
  }

  /** The latest reports up to `last`, back to a gap or the longest trail (FR-LIV-06). */
  function trailOf(reports, last) {
    let first = last;
    while (first > 0 && last - first + 1 < L.TRAIL_POINTS && reports[first].t - reports[first - 1].t <= L.DROP_S) first--;
    return reports.slice(first, last + 1);
  }

  function createReplay(data) {
    const airport = ATC.config.AIRPORTS[data.airport];
    const duration = data.duration_s;
    const tracks = data.aircraft.map((entry) => readTrack(entry, airport));

    /** Seconds into the recording after playing for `seconds`. It starts again at the end. */
    const position = (seconds) => seconds % duration;

    /**
     * Put a track's aircraft where it was at time t. Returns null when it was out of
     * sight: before its first report, in a gap too long to bridge, or after its last.
     */
    function place(track, t) {
      const { reports, ac } = track;
      if (t < reports[0].t) return null;
      if (t < reports[track.at].t) track.at = 0; // the recording started again
      while (reports[track.at + 1]?.t <= t) track.at++;
      const a = reports[track.at];
      const b = reports[track.at + 1];
      const since = t - a.t;
      const { x, y, alt, gs, hdg, vs, ground } = a;
      if (b && b.t - a.t <= L.DROP_S) {
        const part = since / (b.t - a.t);
        const mix = (from, to) => from + (to - from) * part;
        Object.assign(ac, {
          x: mix(x, b.x), y: mix(y, b.y), alt: mix(alt, b.alt), gs: mix(gs, b.gs),
          hdg: geo.norm360(hdg + geo.angleDiff(hdg, b.hdg) * part), vs, ground,
        });
      } else if (!b && duration - a.t <= L.DROP_S) {
        // Still in sight when the recording stopped, so it flies on as in live mode.
        const p = geo.project(x, y, hdg, (gs * since) / 3600);
        Object.assign(ac, { x: p.x, y: p.y, alt: Math.max(Math.min(0, alt), alt + (vs * since) / 60), gs, hdg, vs, ground });
      } else {
        return null;
      }
      ac.trail = trailOf(reports, track.at);
      return ac;
    }

    return {
      /** All aircraft after playing for `seconds`. */
      aircraft(seconds) {
        const t = position(seconds);
        return tracks.map((track) => place(track, t)).filter(Boolean);
      },
      /** The moment that is being shown, as a Date. */
      moment: (seconds) => new Date((data.start + position(seconds)) * 1000),
      /** FR-LIV-12: the banner, e.g. "Recorded traffic, London Heathrow, 1 January 2027, 14:23 UTC". */
      banner: `Recorded traffic, ${airport.name}, ${formatStart(new Date(data.start * 1000))}`,
    };
  }

  function formatStart(date) {
    const day = date.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
    return `${day}, ${date.toISOString().slice(11, 16)} UTC`;
  }

  ATC.replay = { load, unpack, createReplay };
})();
