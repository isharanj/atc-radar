"""ai/config.py: fixed settings for the command parser (NFR-MNT-02).

Limits come from SRS Appendix B and airline names from Appendix C. The browser's
copy of the limits is in web/js/config.js. Phase 7 adds the Gemini settings.
"""

# --- Guardrail limits (Appendix B, used by FR-AI-09). Pairs are (lowest, highest). ---
ALTITUDE_FT = (1_000, 45_000)
ALTITUDE_ROUND_FT = 100
HEADING_DEG = (1, 360)  # 0 is accepted as 360
TURN_DEG = (5, 180)
SPEED_KT = (160, 520)

# --- Levels -------------------------------------------------------------------
BARE_FLIGHT_LEVEL = (10, 450)  # an altitude in this range without a unit is a flight level
FL_WORDING_FT = 10_000  # said as a flight level from here up, in feet below (FR-AI-11)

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
