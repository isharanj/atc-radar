"""pipeline/config.py: fixed settings for the server and the data pipeline.

Holds the airports, separation minima, cleaning limits and server address, so
no other Python module repeats these numbers (NFR-MNT-02). Values come from SRS
Appendices A and B. Browser constants live in web/js/config.js and Gemini
settings in ai/config.py.

Units are in the names: nm, ft, kt, s (seconds), deg.
"""

import os
from pathlib import Path

# --- Server -----------------------------------------------------------------
ROOT_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT_DIR / "web"
ENV_FILE = ROOT_DIR / ".env"
HOST = "127.0.0.1"  # NFR-SEC-04: reachable from this machine only
PORT = 8000
CONNECTION_QUEUE = 128  # Python's 5 is fewer than a browser opens for one page, so files could go missing


def env(name):
    """One setting from the environment or .env (Appendix D); "" when unset.

    Real environment variables win. Only the value asked for is returned, so
    other secrets in .env are never kept in memory or logged (NFR-SEC-01).
    """
    if os.environ.get(name):
        return os.environ[name]
    try:
        lines = ENV_FILE.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return ""
    for line in lines:
        key, equals, value = line.partition("=")
        if equals and key.strip() == name:
            return value.strip().strip("\"'")
    return ""


# --- Public mode (SRS 10.4). None of this is used without PUBLIC=1. ----------


def public():
    """Is this the public website? Off unless the environment says so."""
    return env("PUBLIC").lower() in ("1", "true", "yes", "on")


PUBLIC_HOST = "0.0.0.0"  # FR-PUB-01
PUBLIC_PORT = 10_000  # if PORT is not set; Render's own default
# FR-PUB-02. Set by Render's edge. Not X-Forwarded-For: Render is reported to keep what the
# client wrote there, so its first entry can be forged (SRS 12.2).
CLIENT_IP_HEADER = "CF-Connecting-IP"
COMMAND_LIMITS = ((10, 60), (100, 86_400))  # FR-PUB-05: (requests, seconds) per client
FEED_LIMITS = ((20, 60),)
CLIENTS_MAX = 10_000  # chosen: addresses remembered, so that forged ones cannot fill the memory
PUBLIC_AIRPORT = "VIDP"  # FR-PUB-03
PUBLIC_DAYS = 7
PUBLIC_REPORT_DAYS = (0, 1, 7)  # the choices on the dashboard
PUBLIC_FEED_NM = 158  # FR-PUB-08: 105% of the largest radar range
SOCKET_TIMEOUT_S = 15  # FR-PUB-09
CONNECTIONS_MAX = 64
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; connect-src 'self'; img-src 'self' data:; "
        "style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


# --- Database (SRS 11.2, FR-PIP-10) ------------------------------------------
DB_TIMEOUT_S = 10  # how long a write waits for another process's write


def db_path():
    """ATC_DB, or data/atc.db (Appendix D). Relative paths start at the project root."""
    return ROOT_DIR / (env("ATC_DB") or "data/atc.db")


# --- Live feed proxy (SRS 6, 10.2 and 10.3) ---------------------------------
ADSBLOL_URL = "https://api.adsb.lol/v2"
ADSBLOL_RADIUS_NM = (1, 250)  # FR-LIV-01
ADSBLOL_CACHE_S = 4
ADSBFI_URL = "https://opendata.adsb.fi/api/v3"  # FR-LIV-11: asked when adsb.lol fails
ADSBFI_SPACING_S = 1.1  # its terms allow one request per second; the rest is margin for the network
ADSB_TIMEOUT_S = 10  # shorter than FEED_TIMEOUT_S, because there are two sources to wait for
ADSB_REST_S = (60, 900)  # a source that failed is left alone this long; the longest Retry-After obeyed
ADSBFI_BUSY_REST_S = 7  # after a 429 of adsb.fi, whose limit is per second; just under the 8 s between polls
OPENSKY_URL = "https://opensky-network.org/api/states/all"
OPENSKY_CACHE_S = 8
OPENSKY_TOKEN_URL = "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"
TOKEN_TIMEOUT_S = 8
TOKEN_SPARE_S = 60  # FR-LIV-10: renew a token this long before it expires
TOKEN_RETRY_S = 300  # after a failed login, stay anonymous this long
FEED_TIMEOUT_S = 20
USER_AGENT = "ATC-Radar-Simulator/1.0"

# --- Recorded sample (FR-LIV-12) ---------------------------------------------
SAMPLE = {"airport": "EGLL", "minutes": 30, "interval_s": 8, "radius_nm": 158}  # 105% of the largest radar range
SAMPLE_GAP_S = 60  # older positions are left out, as in live mode (FR-LIV-06)
SAMPLE_DIR = ROOT_DIR / "data" / "recording"  # the replies it is made from
SAMPLE_FILE = WEB_DIR / "data" / "recorded-egll.json.gz"

# --- Airports (Appendix A) --------------------------------------------------
# runway_hdg_deg is the main runway, approximate.
# utc_offset_s ignores daylight saving.
_IST_S = 19_800  # India, +5:30

AIRPORTS = {
    "VIDP": {"name": "Delhi", "lat": 28.5665, "lon": 77.1031, "runway_hdg_deg": 100, "utc_offset_s": _IST_S},
    "VABB": {"name": "Mumbai", "lat": 19.0887, "lon": 72.8679, "runway_hdg_deg": 270, "utc_offset_s": _IST_S},
    "VOBL": {"name": "Bengaluru", "lat": 13.1986, "lon": 77.7066, "runway_hdg_deg": 90, "utc_offset_s": _IST_S},
    "VOMM": {"name": "Chennai", "lat": 12.9941, "lon": 80.1709, "runway_hdg_deg": 70, "utc_offset_s": _IST_S},
    "VOHS": {"name": "Hyderabad", "lat": 17.2403, "lon": 78.4294, "runway_hdg_deg": 90, "utc_offset_s": _IST_S},
    "VECC": {"name": "Kolkata", "lat": 22.6547, "lon": 88.4467, "runway_hdg_deg": 10, "utc_offset_s": _IST_S},
    "OMDB": {"name": "Dubai", "lat": 25.2532, "lon": 55.3657, "runway_hdg_deg": 120, "utc_offset_s": 14_400},
    "EGLL": {"name": "London Heathrow", "lat": 51.4700, "lon": -0.4543, "runway_hdg_deg": 90, "utc_offset_s": 0},
    "KJFK": {"name": "New York JFK", "lat": 40.6413, "lon": -73.7781, "runway_hdg_deg": 40, "utc_offset_s": -18_000},
}

# --- Separation minima for recorded traffic (Appendix B, used by FR-PIP-05) --
SEP_H_NM = 3.0
SEP_V_FT = 1_000
LOOKAHEAD_S = 120
LOW_TRAFFIC_FT = 2_500  # aircraft below this are ignored by detection

# --- Cleaning limits (Appendix B, used by FR-PIP-02) ------------------------
STALE_POSITION_S = 30
ALT_MIN_FT = -1_500
ALT_MAX_FT = 60_000
SPEED_MIN_KT = 0
SPEED_MAX_KT = 750
TRACK_MIN_DEG = 0
TRACK_MAX_DEG = 360
RECORD_RADIUS_NM = 60

# --- Collector timing (Appendix B, used by FR-PIP-01 and FR-PIP-06) ----------
COLLECT_INTERVAL_S = 15
COLLECT_INTERVAL_MIN_S = 5
ENCOUNTER_CLOSE_GAP_S = 60

# --- Analytics (SRS 8 and 10.2) -----------------------------------------------
QUERIES_FILE = ROOT_DIR / "analysis" / "queries.sql"
REPORT_CELLS_NM = (2, 5, 10)
REPORT_CELL_NM = 5
REPORT_DAYS = 7
REPORT_DAYS_MAX = 3_650
SYNTHETIC_LABEL = "synthetic demo data"  # FR-ANA-08

# --- Synthetic traffic (SRS 7.1, used by FR-PIP-09) ---------------------------
# Where SRS 7.1 gives no number, the value is a plausible one and says "chosen".
# Pairs are (lowest, highest) unless noted; bearings are degrees from the airport.
SYNTH = {
    "seed": 7,  # chosen
    "step_s": 30,
    "edge_nm": 62,  # where traffic enters and leaves
    "max_age_s": 5,  # chosen: age of a normal report
    "stale_share": 0.03,
    "stale_age_s": (31, 90),  # chosen
    "no_position_share": 0.003,  # chosen: "occasional"
    # Share of the peak rate for each local hour: lowest at 03, peaks at 07 and 18.
    "hour_share": (
        0.35, 0.25, 0.18, 0.12, 0.25, 0.55, 0.85, 1.00, 0.95, 0.85, 0.75, 0.70,
        0.68, 0.70, 0.74, 0.80, 0.88, 0.96, 1.00, 0.95, 0.85, 0.72, 0.60, 0.48,
    ),
    "weekday_share": (1.00, 0.95, 0.93, 0.98, 1.05, 0.97, 1.03),  # Monday first
    "peak_per_hour": {"arrival": 26, "departure": 26, "overflight": 14},
    "arrival": {
        "gap_s": (140, 35, 60),  # mean, standard deviation, least; at the merge point
        "bearings": (30, 120, 210, 300),
        "bearing_spread": 8,
        "entry_ft": (15_000, 20_000),  # chosen
        "merge_nm": 15,
        "merge_ft": 4_000,
        "slow_nm": 10,  # chosen: slows down this far before the merge point
        "speeds_kt": (290, 220),  # chosen: before and after slowing
        "final_kt": (150, 170),
    },
    "departure": {
        "gap_s": (105, 30, 45),
        "turn_nm": 10,
        "turn_ft": 6_000,
        "exits": (75, 165, 255, 345),  # chosen: between the arrival bearings
        "exit_ft": (25_000, 33_000),
        "speeds_kt": (200, 380),  # chosen: before and after the turn
    },
    "overflight": {
        "airways": ((45, 18), (120, -25), (285, 12), (350, -15)),  # chosen: (track, NM right of the airport)
        "level_ft": (30_000, 38_000),
        "speed_kt": (430, 490),  # chosen
    },
    "indian_airlines": {"IGO": 40, "AIC": 18, "AKJ": 8, "AXB": 6, "SEJ": 6},  # % of all flights
    "overflight_airlines": ("UAE", "QTR", "ETD", "SIA", "BAW", "DLH", "THY", "AFR"),
    "types": {"arrival": ("A20N", "A21N", "A320", "B738", "B38M"), "overflight": ("A359", "B77W", "B789", "A388")},
}
