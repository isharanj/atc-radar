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


# --- Live feed proxy (SRS 6, 10.2 and 10.3) ---------------------------------
ADSBLOL_URL = "https://api.adsb.lol/v2"
ADSBLOL_RADIUS_NM = (1, 250)  # FR-LIV-01
ADSBLOL_CACHE_S = 4
OPENSKY_URL = "https://opensky-network.org/api/states/all"
OPENSKY_CACHE_S = 8
OPENSKY_TOKEN_URL = "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"
TOKEN_TIMEOUT_S = 8
TOKEN_SPARE_S = 60  # FR-LIV-10: renew a token this long before it expires
TOKEN_RETRY_S = 300  # after a failed login, stay anonymous this long
FEED_TIMEOUT_S = 20
USER_AGENT = "ATC-Radar-Simulator/1.0"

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
