/* web/js/geo.js: flat-grid geometry and the text form of headings, levels and times.
 *
 * Positions are in NM from the airport, x east and y north (SRS 5.1). Headings
 * are degrees clockwise from north, so "sin" gives x and "cos" gives y.
 */
"use strict";
(function () {
  const C = ATC.config;
  const RAD = Math.PI / 180;

  /** Wrap any angle into 0 <= result < 360. */
  function norm360(deg) {
    return ((deg % 360) + 360) % 360;
  }

  /** Shortest turn from one heading to another: positive = right, -180..180. */
  function angleDiff(from, to) {
    return norm360(to - from + 180) - 180;
  }

  /** The point `nm` away from (x, y) along a heading. */
  function project(x, y, hdg, nm) {
    return { x: x + Math.sin(hdg * RAD) * nm, y: y + Math.cos(hdg * RAD) * nm };
  }

  /** SRS 5.1: latitude and longitude as NM east and north of the airport. */
  function fromLatLon(airport, lat, lon) {
    return { x: (lon - airport.lon) * 60 * Math.cos(airport.lat * RAD), y: (lat - airport.lat) * 60 };
  }

  /** Heading that leads from point a to point b. */
  function bearing(a, b) {
    return norm360(Math.atan2(b.x - a.x, b.y - a.y) / RAD);
  }

  function distance(a, b) {
    return Math.hypot(a.x - b.x, a.y - b.y);
  }

  /** Radius in NM of a hotspot circle whose area shows its share of the biggest count (FR-ANA-06, FR-ANA-10). */
  function hotspotRadius(count, biggest, cellNm) {
    return C.ANALYTICS.CIRCLE_CELLS * cellNm * Math.sqrt(count / biggest);
  }

  /** Heading as three digits; north is 360, as controllers say it. */
  function formatHeading(deg) {
    return String(Math.round(norm360(deg)) % 360 || 360).padStart(3, "0");
  }

  /** Altitude in hundreds of feet, three digits (36,000 -> "360"). */
  function hundreds(ft) {
    return String(Math.round(ft / 100)).padStart(3, "0");
  }

  /** ATC wording of an altitude: FL360 when high, 8000 ft when low. */
  function formatLevel(ft) {
    return ft >= C.COMMAND.FL_WORDING_FT ? "FL" + hundreds(ft) : Math.round(ft) + " ft";
  }

  /** Seconds as m:ss (125 -> "2:05"). */
  function formatTime(seconds) {
    const s = Math.round(seconds);
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }

  /** A Date as the local time of day, hh:mm:ss. */
  function formatClock(date) {
    return [date.getHours(), date.getMinutes(), date.getSeconds()].map((n) => String(n).padStart(2, "0")).join(":");
  }

  ATC.geo = {
    RAD, norm360, angleDiff, project, fromLatLon, bearing, distance, hotspotRadius,
    formatHeading, hundreds, formatLevel, formatTime, formatClock,
  };
})();
