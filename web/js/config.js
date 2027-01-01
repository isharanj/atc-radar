/* web/js/config.js: every fixed value the browser code needs (NFR-MNT-02).
 *
 * Airports come from SRS Appendix A, flight and limit constants from Appendix B.
 * Server-side copies live in pipeline/config.py. Colours are in style.css.
 *
 * Scripts are plain <script> files that attach to one global, ATC, so they
 * need no build step (C-03) and can also be loaded by Node for tests.
 */
"use strict";
globalThis.ATC = globalThis.ATC || {};

ATC.config = {
  // Appendix A. rwy = main runway heading in degrees, approximate.
  AIRPORTS: {
    VIDP: { name: "Delhi", lat: 28.5665, lon: 77.1031, rwy: 100 },
    VABB: { name: "Mumbai", lat: 19.0887, lon: 72.8679, rwy: 270 },
    VOBL: { name: "Bengaluru", lat: 13.1986, lon: 77.7066, rwy: 90 },
    VOMM: { name: "Chennai", lat: 12.9941, lon: 80.1709, rwy: 70 },
    VOHS: { name: "Hyderabad", lat: 17.2403, lon: 78.4294, rwy: 90 },
    VECC: { name: "Kolkata", lat: 22.6547, lon: 88.4467, rwy: 10 },
    OMDB: { name: "Dubai", lat: 25.2532, lon: 55.3657, rwy: 120 },
    EGLL: { name: "London Heathrow", lat: 51.47, lon: -0.4543, rwy: 90 },
    KJFK: { name: "New York JFK", lat: 40.6413, lon: -73.7781, rwy: 40 },
  },

  // FR-RAD-02: selectable range -> ring spacing for FR-RAD-01, both in NM.
  RING_SPACING_NM: { 20: 5, 40: 10, 60: 10, 100: 20, 150: 25 },
  SPEEDS: [1, 2, 4, 8], // FR-RAD-10
  DEFAULTS: { airport: "VIDP", range: 60, speed: 1, traffic: 12, lowFilter: true, autoResolve: false, hotspots: false, source: "adsblol", voiceLang: "en-IN", speak: true },
  STORAGE_KEY: "atc-radar-settings", // FR-RAD-13

  // FR-RAD-09 flight model (Appendix B).
  FLIGHT: {
    TURN_DEG_S: 3,
    CLIMB_FPM: 2000,
    DESCENT_FPM: 1800,
    ACCEL_KT_S: 1,
    MAX_STEP_S: 0.5,
    MIN_ALT_FT: 0,
    MAX_ALT_FT: 45000,
  },

  // FR-RAD-08 traffic generator. Pairs are [lowest, highest].
  TRAFFIC: {
    MIN: 4,
    MAX: 30,
    ENTRY_FRAC: 0.95, // of range
    EXIT_FRAC: 1.08,
    AIM_FRAC: 0.45,
    OVERFLIGHT_SHARE: 0.7,
    OVERFLIGHT_KT: [420, 490],
    OVERFLIGHT_FT: [24000, 38000],
    ARRIVAL_KT: [300, 360],
    ARRIVAL_FT: [14000, 20000],
    ARRIVAL_CLEARED_FT: 4000,
    ARRIVAL_CLEARED_KT: 220,
    HOMING_NM: 25,
    LANDED_NM: 3,
    ENTRY_CLEAR_NM: 10, // new aircraft avoid entering closer than this to others
    ENTRY_TRIES: 20,
    SEED_MAX_FRAC: 0.8, // how far along its path seeded traffic may start
  },

  // FR-RAD-10 injected conflict.
  INJECT: { TRACK_GAP_DEG: [60, 175], MEET_S: [150, 210], MEET_FRAC: 0.1 },

  // FR-CON-06: separation settings. h in NM, v in ft, look in seconds (Appendix B).
  SEPARATION: {
    sim: { h: 5, v: 1000, look: 300 },
    live: { h: 3, v: 1000, look: 120 },
    OPTIONS: { h: [3, 5], v: [1000, 2000], look: [120, 180, 300] },
  },

  // Live feeds (SRS 6). Keys of SOURCES are also the proxy routes, /api/<key>.
  LIVE: {
    SOURCES: {
      adsblol: { label: "adsb.lol / adsb.fi", pollMs: 8000, url: "https://api.adsb.lol/v2" }, // FR-LIV-03
      opensky: { label: "OpenSky", pollMs: 15000, url: "https://opensky-network.org/api/states/all" },
      recorded: { label: "Recorded" }, // FR-LIV-12: asks no feed
    },
    RECORDING: { airport: "EGLL", url: "data/recorded-egll.json.gz" }, // made by pipeline/record_sample.py
    // FR-LIV-11: who is credited, by the source that really answered (X-Feed-Source).
    CREDITS: {
      adsblol: [["adsb.lol", "https://adsb.lol/"], ["ODbL 1.0", "https://opendatacommons.org/licenses/odbl/1-0/"]],
      adsbfi: [["adsb.fi", "https://adsb.fi/"]],
      opensky: [["OpenSky Network", "https://opensky-network.org/"]],
    },
    MAX_RADIUS_NM: 250, // FR-LIV-01
    SHOW_FRAC: 1.05, // of range, FR-LIV-07
    TRAIL_POINTS: 8, // FR-LIV-06
    DROP_S: 60,
    FIRST_ANSWER_MS: 8000, // FR-LIV-12: then the recording starts, while the request goes on
    HEALTH_TIMEOUT_MS: 3000,
    TIMEOUT_MS: 50000, // longer than the server's own login and feed timeouts together
  },

  // Public website only (SRS 10.4).
  SITE: {
    SESSION_KEY: "atc-radar-session", // FR-PUB-07
    WAKING_NOTE_MS: 2000, // FR-PUB-11
    SLEEPS_AFTER_MS: 14 * 60000, // the host stops the server after 15 minutes
    WAKING_TIMEOUT_MS: 90000,
    PREPARING_RETRY_MS: 5000, // while the demo data is being made
  },

  // Analytics dashboard and radar hotspots (SRS 8). Server-side copies in pipeline/config.py.
  ANALYTICS: {
    CELLS_NM: [2, 5, 10], // FR-ANA-04
    CELL_NM: 5,
    SYNTHETIC_LABEL: "synthetic demo data", // FR-ANA-08
    MAP_NM: 60, // the recorded area
    MAP_RING_NM: 10,
    MAP_MAX_PX: 640,
    CIRCLE_CELLS: 0.9, // radius of the biggest hotspot circle, in grid cells
    CIRCLE_MIN_PX: 3,
    HIT_PX: 12,
    TOP: 5, // hotspots listed beside the map
    NUMBERED: 3,
    COLLECTOR_EVERY_MS: 15000,
  },

  // Conflict engine (SRS 5.3, 5.4).
  CONFLICT: {
    STEP_S: 5, // FR-CON-01 prediction step
    LOW_TRAFFIC_FT: 2500, // FR-CON-02
    STEADY_EPS: 0.01, // degrees or kt: closer than this to the clearance is steady
    LEVEL_COSTS: [[1000, 1.0], [2000, 2.0]], // [ft, cost]
    TURN_COSTS: [[20, 1.7], [30, 2.1], [45, 2.7], [60, 3.3]], // [degrees, cost]
    COMBINED_COSTS: { SPLIT_1000: 3, BOTH_RIGHT_30: 4, SPLIT_2000: 5 },
    LEVEL_ROUND_FT: 1000,
    LEVEL_FT: [3000, 43000],
    RESOLVE_MARGIN_NM: 0.05,
    RESTORE_S: 60, // FR-CON-09
    AUTO_UNDER_S: 150, // FR-CON-12
    AUTO_REPEAT_S: 30,
    CLEARED_AFTER_MS: 3000, // log "cleared" only if a conflict stays away this long
  },

  // FR-RAD-07 manual instruction limits (Appendix B).
  COMMAND: {
    ALT_FT: [1000, 45000],
    ALT_ROUND_FT: 100,
    BARE_FL: [10, 450], // a number in this range is a flight level
    FL_WORDING_FT: 10000, // at or above this, altitudes are worded as FL
    HDG_DEG: [1, 360],
    SPEED_KT: [160, 520],
  },

  // Command bar (SRS 9.1). The server has its own copy of TEXT_MAX in ai/config.py.
  COMMAND_BAR: {
    TEXT_MAX: 300, // FR-AI-03
    HISTORY: 20, // FR-AI-01
    LANGUAGES: { "en-IN": "English (India)", "en-US": "English (US)" }, // FR-AI-02
    TIMEOUT_MS: 15000, // longer than the server's 8 s for Gemini
    PENDING_MS: 30000, // FR-AI-16: how long a question waits for its answer
  },

  // Radar drawing.
  RADAR: {
    SWEEP_S: 4, // FR-RAD-03
    LEADER_S: 60, // FR-RAD-04
    TRAIL_POINTS: 6,
    TRAIL_EVERY_S: 4,
    VS_ARROW_FPM: 300,
    CENTRELINE_NM: 12, // FR-RAD-01
    RUNWAY_NM: 2,
    PICK_PX: 16, // FR-RAD-06
    PATH_S: 300, // selected aircraft's predicted path: look-ahead and step
    PATH_STEP_S: 5,
    PULSE_S: 1, // FR-RAD-05
  },

  DETECT_EVERY_MS: 500, // how often app.js calls the conflict engine (FR-CON-05)
  PANEL_EVERY_MS: 250,
  MAX_FRAME_S: 0.5, // longest real time one frame may advance (hidden tabs)
  LOG_MAX: 60, // FR-RAD-11

  // Simulated callsigns use the airlines of Appendix C.
  AIRLINES: ["IGO", "AIC", "AXB", "AKJ", "SEJ", "UAE", "QTR", "ETD", "SIA", "BAW", "DLH", "THY", "AFR"],
  TYPES: ["A20N", "A21N", "A320", "B738", "B38M", "A359", "B77W", "B789"],
};
