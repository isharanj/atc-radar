"""pipeline/detect.py: conflicts in one snapshot, and encounters across snapshots.

find_conflicts() checks every pair of aircraft in one snapshot (FR-PIP-05). It
uses the straight-line closest point of approach of SRS 5.2, because recorded
traffic has no clearances to predict from.

EncounterTracker joins a pair's conflicts from one snapshot to the next into a
single encounter (FR-PIP-06). It holds no database code; db.py stores what it
returns.
"""

import math
from itertools import combinations

from pipeline import config
from pipeline.feeds import to_latlon

LOS = "LOS"
PREDICTED = "PREDICTED"


# --- One snapshot (FR-PIP-05) ---------------------------------------------------


def find_conflicts(rows, airport):
    """Conflicts among cleaned rows, as dicts named like the encounters columns."""
    flying = [
        r for r in rows
        if not r["on_ground"] and None not in (r["alt_ft"], r["gs_kt"], r["track"]) and r["alt_ft"] >= config.LOW_TRAFFIC_FT
    ]
    movers = [(r, *velocity(r)) for r in flying]
    return [c for a, b in combinations(movers, 2) if (c := check_pair(a, b, airport))]


def velocity(r):
    """East and north speed in NM/s, and vertical speed in ft/s."""
    angle = math.radians(r["track"])
    nm_s = r["gs_kt"] / 3600
    return math.sin(angle) * nm_s, math.cos(angle) * nm_s, (r["vs_fpm"] or 0) / 60


def check_pair(first, second, airport):
    a, avx, avy, avz = first
    b, bvx, bvy, bvz = second
    dx, dy, dz = b["x_nm"] - a["x_nm"], b["y_nm"] - a["y_nm"], b["alt_ft"] - a["alt_ft"]
    vx, vy, vz = bvx - avx, bvy - avy, bvz - avz
    kind, t = LOS, 0.0
    if not breaks_minima(dx, dy, dz):
        v2 = vx * vx + vy * vy
        if v2 == 0:
            return None  # the distance never changes
        kind, t = PREDICTED, min(config.LOOKAHEAD_S, max(0.0, -(dx * vx + dy * vy) / v2))  # SRS 5.2
        dx, dy, dz = dx + vx * t, dy + vy * t, dz + vz * t
        if not breaks_minima(dx, dy, dz):
            return None
    # Where it happens: halfway between the two aircraft at that moment.
    x = a["x_nm"] + avx * t + dx / 2
    y = a["y_nm"] + avy * t + dy / 2
    lat, lon = to_latlon(airport, x, y)
    if a["icao24"] > b["icao24"]:
        a, b = b, a  # the same pair always has the same order
    return {
        "ac1": a["icao24"], "ac2": b["icao24"], "cs1": a["callsign"], "cs2": b["callsign"],
        "kind": kind, "min_dist_nm": math.hypot(dx, dy), "dalt_ft": abs(dz),
        "alt_ft": first[0]["alt_ft"] + avz * t + dz / 2, "x_nm": x, "y_nm": y, "lat": lat, "lon": lon,
    }


def breaks_minima(dx, dy, dz):
    return abs(dz) < config.SEP_V_FT and math.hypot(dx, dy) < config.SEP_H_NM


# --- Across snapshots (FR-PIP-06) -------------------------------------------------


def severity(conflict):
    """Sorts worst last: LOS above PREDICTED, then the closer one."""
    return conflict["kind"] == LOS, -conflict["min_dist_nm"]


class EncounterTracker:
    """Open encounters of one airport.

    An encounter is a conflict dict plus id (None until stored), first_ts,
    last_ts, snapshots and open. The conflict part describes its worst moment: a
    loss of separation replaces a prediction, so the closest distance of an LOS
    encounter is one that was measured, not one that was forecast.
    """

    def __init__(self):
        self._open = {}  # (ac1, ac2) -> encounter

    def update(self, ts, conflicts):
        """Take one snapshot's conflicts. Returns the encounters that changed."""
        changed = []
        for conflict in conflicts:
            pair = conflict["ac1"], conflict["ac2"]
            encounter = self._open.get(pair)
            if encounter and ts - encounter["last_ts"] > config.ENCOUNTER_CLOSE_GAP_S:
                changed.append(self._close(pair))
                encounter = None
            if not encounter:
                encounter = self._open[pair] = {**conflict, "id": None, "first_ts": ts, "snapshots": 0, "open": 1}
            elif severity(conflict) > severity(encounter):
                encounter.update(conflict)
            encounter["last_ts"] = ts
            encounter["snapshots"] += 1
            changed.append(encounter)
        quiet = [pair for pair, e in self._open.items() if e["last_ts"] < ts and ts - e["last_ts"] >= config.ENCOUNTER_CLOSE_GAP_S]
        return changed + [self._close(pair) for pair in quiet]

    def close_all(self):
        return [self._close(pair) for pair in list(self._open)]

    def _close(self, pair):
        encounter = self._open.pop(pair)
        encounter["open"] = 0
        return encounter
