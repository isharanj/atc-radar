"""ai/config.py: fixed settings for the command parser (NFR-MNT-02).

Limits come from SRS Appendix B and airline names from Appendix C. The browser's
copy of the limits is in web/js/config.js. The API key is read when it is needed,
so a key added to .env works without a restart. It is never stored here.
"""

import re
from pathlib import Path

from pipeline.config import ROOT_DIR, env, public

# --- Parser mode (FR-AI-07) ----------------------------------------------------------
# "gemini-first": Gemini reads every command; the rules answer if it cannot.
# "rules-first":  the rules answer if their outcome is ok; Gemini reads the rest.
PARSER_MODE = "rules-first"

# --- Gemini (FR-AI-05 to FR-AI-07, SRS 10.3, Appendix B) ---------------------------
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
TEMPERATURE = 0
BUDGET_S = 8  # for one command, including every retry
RETRY_DELAY_S = 1  # before the one retry after a 5xx
RATE_LIMIT_WAIT_S = 30  # chosen: after a 429 that gives no waiting time
RATE_LIMIT_WAIT_MAX_S = 3_600  # chosen
REPLY_MAX_BYTES = 200_000  # chosen: a parse is under 1 KB
DAILY_BUDGET = 400  # FR-PUB-06; Google's own free limit is 500
DAY_UTC_OFFSET_S = -8 * 3_600  # Google counts days in Pacific time; summer time is ignored


def api_key():
    return env("GEMINI_API_KEY")


def daily_budget():
    """FR-PUB-06: HTTP requests to Gemini per day, or None for no limit, as outside public mode."""
    if not public():
        return None
    if env("AI_ENABLED").lower() in ("0", "false", "no", "off"):
        return 0
    return max(0, int(env("GEMINI_DAILY_BUDGET") or DAILY_BUDGET))


def model():
    return env("GEMINI_MODEL") or DEFAULT_MODEL


# The system prompt. Its version is in its header line, so text and version change together.
PROMPT_FILE = Path(__file__).parent / "prompts" / "command_parser.md"
_HEADER, PROMPT = PROMPT_FILE.read_text(encoding="utf-8").split("\n", 1)
PROMPT_VERSION = re.search(r"version (\d+(?:\.\d+)*)", _HEADER)[1]

# --- Request limits (FR-AI-03, NFR-SEC-04) -------------------------------------------
TEXT_MAX_CHARS = 300
BODY_MAX_BYTES = 16 * 1024
BODY_DISCARD_BYTES = 1024 * 1024  # chosen: read and dropped, so that the browser sees the 400

# --- Guardrail limits (Appendix B, used by FR-AI-09). Pairs are (lowest, highest). ---
ALTITUDE_FT = (1_000, 45_000)
ALTITUDE_ROUND_FT = 100
HEADING_DEG = (1, 360)  # 0 is accepted as 360
AMBIGUOUS_MOVE_FT = 10_000  # above this, a level said without "to" or "by" is asked about
TURN_DEG = (5, 180)
SPEED_KT = (160, 520)

# --- Levels -------------------------------------------------------------------
BARE_FLIGHT_LEVEL = (10, 450)  # an altitude in this range without a unit is a flight level
FL_WORDING_FT = 10_000  # said as a flight level from here up, in feet below (FR-AI-11)

# --- Evaluation (SRS 13.2) -------------------------------------------------------------
EVAL_DIR = Path(__file__).parent / "evals"
EVAL_CASES = EVAL_DIR / "commands.jsonl"
EVAL_HOLDOUT = EVAL_DIR / "holdout.jsonl"
EVAL_REPORT = EVAL_DIR / "report.md"
EVAL_CACHE = ROOT_DIR / "data" / "eval_cache.json"  # data/ is git-ignored
EVAL_RESULTS = ROOT_DIR / "data" / "eval_results.json"
EVAL_SPACING_S = 4.5  # Appendix B
EVAL_ATTEMPTS = 5  # chosen: for one case, not counting 429 replies
EVAL_WAIT_MAX_S = 120  # chosen: a longer wait after a 429 means the daily limit, so the run stops
EVAL_FAILURES_SHOWN = 5

# --- Airline telephony (Appendix C) ---------------------------------------------
# ICAO code -> (official telephony, used in readbacks; other names also accepted).
TELEPHONY = {
    "IGO": ("IFLY", ("IndiGo", "6E")),
    "AIC": ("AIRINDIA", ("Air India",)),
    "AXB": ("EXPRESS INDIA", ("Air India Express",)),
    "AKJ": ("AKASA AIR", ("Akasa",)),
    "SEJ": ("SPICEJET", ("Spice Jet",)),
    "UAE": ("EMIRATES", ()),
    "QTR": ("QATARI", ("Qatar",)),
    "ETD": ("ETIHAD", ()),
    "SIA": ("SINGAPORE", ()),
    "BAW": ("SPEEDBIRD", ("British",)),
    "DLH": ("LUFTHANSA", ()),
    "THY": ("TURKISH", ()),
    "AFR": ("AIRFRANS", ("Air France",)),
}
