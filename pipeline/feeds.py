"""pipeline/feeds.py: fetches ADS-B feeds and turns them into clean rows.

Three steps, used by the collector, the synthetic generator and (the first one)
the live data proxy in server.py:

  request_json()   one HTTP request, with every failure reported as FeedError
  parse_*()        one parser per provider (A-01): JSON -> (time, records)
  clean()          the five data-quality rules (FR-PIP-02), then FR-PIP-03

A record is a dict in ft, kt, degrees and ft/min, where None means "not sent":
  icao24, callsign, lat, lon, alt_ft, gs_kt, track, vs_fpm, on_ground, type, age_s
A cleaned row is a record plus airline, x_nm and y_nm, without age_s. Its names
match the positions table (SRS 11.2).
"""

import json
import math
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from pipeline import config

FT_PER_M = 1 / 0.3048
KT_PER_MS = 3600 / 1852
FPM_PER_MS = 60 * FT_PER_M


# --- Fetching -----------------------------------------------------------------


class FeedError(Exception):
    """A feed request failed. `status` is the HTTP status the proxy answers with."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def request_json(url, *, timeout, data=None, token=None):
    """Fetch url and return its body after checking that it is JSON.

    Raises FeedError: 429 when rate limited, 504 when there is no answer, 502
    for any other bad answer.
    """
    request = Request(url, data=data, headers={"User-Agent": config.USER_AGENT})
    if token:
        # Unredirected: a redirect to another host must not receive the token.
        request.add_unredirected_header("Authorization", "Bearer " + token)
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read()
        json.loads(body)  # a Wi-Fi login page can answer 200 with HTML
    except HTTPError as err:
        err.close()
        raise FeedError(429 if err.code == 429 else 502, f"feed returned HTTP {err.code}") from err
    except (OSError, HTTPException) as err:  # OSError covers DNS, refusal and timeout
        raise FeedError(504, "feed did not answer") from err
    except ValueError as err:
        raise FeedError(502, "feed did not return JSON") from err
    return body


def adsblol_url(lat, lon, nm):
    return f"{config.ADSBLOL_URL}/lat/{lat:.4f}/lon/{lon:.4f}/dist/{math.ceil(nm)}"


def fetch_adsblol(airport):
    """FR-PIP-01: everything near an airport now, as (time, records, latency in ms)."""
    started = time.monotonic()
    url = adsblol_url(airport["lat"], airport["lon"], config.RECORD_RADIUS_NM)
    body = request_json(url, timeout=config.FEED_TIMEOUT_S)
    latency_ms = round((time.monotonic() - started) * 1000)
    try:
        ts, records = parse_adsblol(json.loads(body))
    except ValueError as err:
        raise FeedError(502, str(err)) from err
    return ts, records, latency_ms


# --- Parsers (same formats as web/js/live.js) -----------------------------------
# Each returns one record per item in the feed, however damaged, so the raw count
# is right and clean() decides what to drop (NFR-REL-01).


def first_number(*values):
    """The first value that is a finite number, else None."""
    for value in values:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            return value
    return None


def scaled(value, factor):
    value = first_number(value)
    return None if value is None else value * factor


def text(value):
    return value.strip() if isinstance(value, str) else ""


def parse_adsblol(payload):
    """adsb.lol API v2, already in ft, kt and ft/min. Returns (unix seconds, records)."""
    now_ms = first_number(payload.get("now")) if isinstance(payload, dict) else None
    if now_ms is None or not isinstance(payload.get("ac"), list):
        raise ValueError("unexpected reply from adsb.lol")
    records = []
    for item in payload["ac"]:
        r = item if isinstance(item, dict) else {}
        ground = r.get("alt_baro") == "ground"
        records.append({
            "icao24": text(r.get("hex")).lower(),
            "callsign": text(r.get("flight")),
            "lat": first_number(r.get("lat")),
            "lon": first_number(r.get("lon")),
            "alt_ft": 0 if ground else first_number(r.get("alt_baro"), r.get("alt_geom")),
            "gs_kt": first_number(r.get("gs")),
            "track": first_number(r.get("track"), r.get("true_heading")),
            "vs_fpm": 0 if ground else first_number(r.get("baro_rate"), r.get("geom_rate")),
            "on_ground": ground,
            "type": text(r.get("t")) or None,
            "age_s": first_number(r.get("seen_pos")),
        })
    return now_ms / 1000, records


OPENSKY_FIELDS = 17


def parse_opensky(payload):
    """OpenSky state vectors, in metres and m/s. Returns (unix seconds, records)."""
    ts = first_number(payload.get("time")) if isinstance(payload, dict) else None
    if ts is None or not isinstance(payload.get("states", ""), (list, type(None))):
        raise ValueError("unexpected reply from OpenSky")
    records = []
    for item in payload["states"] or []:  # null when empty
        s = item if isinstance(item, list) else []
        s = s + [None] * (OPENSKY_FIELDS - len(s))
        ground = s[8] is True
        position_ts = first_number(s[3])
        records.append({
            "icao24": text(s[0]).lower(),
            "callsign": text(s[1]),
            "lat": first_number(s[6]),
            "lon": first_number(s[5]),
            "alt_ft": 0 if ground else scaled(first_number(s[7], s[13]), FT_PER_M),
            "gs_kt": scaled(s[9], KT_PER_MS),
            "track": first_number(s[10]),
            "vs_fpm": 0 if ground else scaled(s[11], FPM_PER_MS),
            "on_ground": ground,
            "type": None,  # not in this feed
            "age_s": None if position_ts is None else ts - position_ts,
        })
    return ts, records


# --- Flat grid (SRS 5.1) ----------------------------------------------------------


def to_xy(airport, lat, lon):
    """Latitude and longitude as NM east and north of the airport."""
    return (lon - airport["lon"]) * 60 * math.cos(math.radians(airport["lat"])), (lat - airport["lat"]) * 60


def to_latlon(airport, x, y):
    return airport["lat"] + y / 60, airport["lon"] + x / (60 * math.cos(math.radians(airport["lat"])))


def project(x, y, track, nm):
    """The point `nm` away from (x, y) along a track in degrees."""
    angle = math.radians(track)
    return x + math.sin(angle) * nm, y + math.cos(angle) * nm


# --- Cleaning (FR-PIP-02, FR-PIP-03) ------------------------------------------------

AIRLINE = re.compile(r"([A-Z]{3})\d")


def is_valid(r):
    """Rule 3. A missing altitude, speed or track is allowed; an impossible one is not."""

    def within(value, low, high):
        return value is None or low <= value <= high

    return (
        bool(r["icao24"])
        and within(r["alt_ft"], config.ALT_MIN_FT, config.ALT_MAX_FT)
        and within(r["gs_kt"], config.SPEED_MIN_KT, config.SPEED_MAX_KT)
        and within(r["track"], config.TRACK_MIN_DEG, config.TRACK_MAX_DEG)
    )


def clean(records, airport):
    """Apply the five rules in order. Returns (rows, drops per rule).

    Every record is either a row or counted under the first rule it breaks, so
    len(records) == len(rows) + sum(drops.values()).
    """
    drops = dict.fromkeys(("dropped_no_pos", "dropped_stale", "dropped_invalid", "dropped_dup", "dropped_range"), 0)
    freshest = {}
    for r in records:
        if r["lat"] is None or r["lon"] is None:
            drops["dropped_no_pos"] += 1
        elif r["age_s"] is None or r["age_s"] > config.STALE_POSITION_S:  # unknown age: not known to be fresh
            drops["dropped_stale"] += 1
        elif not is_valid(r):
            drops["dropped_invalid"] += 1
        else:
            other = freshest.get(r["icao24"])
            if other:
                drops["dropped_dup"] += 1
            if not other or r["age_s"] < other["age_s"]:
                freshest[r["icao24"]] = r
    rows = []
    for r in freshest.values():
        x, y = to_xy(airport, r["lat"], r["lon"])
        if math.hypot(x, y) > config.RECORD_RADIUS_NM:
            drops["dropped_range"] += 1
        else:
            rows.append(normalise(r, x, y, airport))
    return rows, drops


def normalise(record, x, y, airport):
    """FR-PIP-03: callsign, airline, grid position, all moved on to the snapshot's time."""
    row = dict(record)
    age_s = max(0, row.pop("age_s"))
    callsign = row["callsign"].upper()
    airline = AIRLINE.match(callsign)
    row["callsign"] = callsign or None
    row["airline"] = airline[1] if airline else None
    if row["gs_kt"] is not None and row["track"] is not None:
        x, y = project(x, y, row["track"], row["gs_kt"] * age_s / 3600)
        row["lat"], row["lon"] = to_latlon(airport, x, y)
    row["x_nm"], row["y_nm"] = x, y
    if row["alt_ft"] is not None and row["vs_fpm"]:
        row["alt_ft"] += row["vs_fpm"] * age_s / 60
    return row
