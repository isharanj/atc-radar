"""pipeline/seed_demo.py: writes synthetic traffic history (FR-PIP-09, SRS 7.1).

  python -m pipeline.seed_demo --airport VIDP --days 7

Free ADS-B coverage over India is sparse (A-02), so the demo dashboard needs
made-up history. Flights follow fixed routes at random times. Every 30 s of
simulated time their positions become raw records, which then go through the same
clean, store and detect steps as real ones.

History covers whole local days and ends at the latest local midnight. The same
seed on the same day gives the same data. Running it again replaces the airport's
synthetic history and never touches recorded traffic.
"""

import argparse
import math
import random
import time
from bisect import bisect_right
from contextlib import closing

from pipeline import config, db
from pipeline.collector import airport_codes, record
from pipeline.detect import EncounterTracker
from pipeline.feeds import project, to_latlon

S = config.SYNTH
DAY_S = 86_400
HOUR_S = 3_600
WARM_UP_S = HOUR_S  # traffic starts this early, so the first snapshot is not empty


class Flight:
    """One aircraft flying straight legs at constant speed and climb rate."""

    def __init__(self, start_ts, points, speeds, **identity):
        """points: [(x, y, alt_ft), ...]; speeds: one per leg, in kt."""
        self.identity = identity
        self.times = [start_ts]
        self.legs = []  # (x, y, alt_ft, track, gs_kt, vs_fpm) at the start of each leg
        for (x1, y1, alt1), (x2, y2, alt2), kt in zip(points, points[1:], speeds):
            seconds = math.hypot(x2 - x1, y2 - y1) / kt * HOUR_S
            track = math.degrees(math.atan2(x2 - x1, y2 - y1)) % 360
            self.legs.append((x1, y1, alt1, track, kt, (alt2 - alt1) / seconds * 60))
            self.times.append(self.times[-1] + seconds)

    @property
    def start(self):
        return self.times[0]

    @property
    def end(self):
        return self.times[-1]

    def shift(self, seconds):
        self.times = [t + seconds for t in self.times]

    def record(self, ts, age_s, airport):
        """A raw record, as a feed would report it: where it was age_s before ts."""
        seen = max(self.start, ts - age_s)
        i = min(bisect_right(self.times, seen), len(self.legs)) - 1
        x, y, alt, track, kt, fpm = self.legs[i]
        flown = seen - self.times[i]
        lat, lon = to_latlon(airport, *project(x, y, track, kt * flown / HOUR_S))
        return {
            **self.identity, "lat": lat, "lon": lon, "alt_ft": alt + fpm * flown / 60, "gs_kt": kt, "track": track,
            "vs_fpm": fpm, "on_ground": False, "age_s": age_s,
        }


class Traffic:
    """Makes the flights for one airport and period."""

    def __init__(self, airport, rng):
        self.airport = airport
        self.rng = rng

    def flights(self, start, end):
        """Every flight in the air at some time between start and end, by start time."""
        found = []
        for kind, build in (("arrival", self.arrival), ("departure", self.departure), ("overflight", self.overflight)):
            slot = -math.inf
            for wanted in self.demand(start - WARM_UP_S, end, S["peak_per_hour"][kind]):
                if "gap_s" in S[kind]:
                    # One runway: wait for the previous aircraft, at the merge point or on the runway.
                    mean, deviation, least = S[kind]["gap_s"]
                    slot = max(wanted, slot + max(least, self.rng.gauss(mean, deviation)))
                else:
                    slot = wanted
                found.append(build(slot))
        return sorted((f for f in found if f.end >= start and f.start < end), key=lambda f: f.start)

    def demand(self, start, end, peak_per_hour):
        """Random times following the daily curve: thin out a steady stream at the top rate."""
        top = peak_per_hour * max(S["weekday_share"]) / HOUR_S
        t = start
        while (t := t + self.rng.expovariate(top)) < end:
            days, second = divmod(t + self.airport["utc_offset_s"], DAY_S)
            weekday = (int(days) + 3) % 7  # 1 Jan 1970 was a Thursday
            share = S["hour_share"][int(second // HOUR_S)] * S["weekday_share"][weekday]
            if self.rng.random() < share / max(S["weekday_share"]):
                yield t

    def identity(self, overflight):
        """Indian carriers land and take off; the foreign 22% of traffic flies over."""
        rng = self.rng
        if overflight:
            airline, types = rng.choice(S["overflight_airlines"]), S["types"]["overflight"]
        else:
            airline = rng.choices(*zip(*S["indian_airlines"].items()))[0]
            types = S["types"]["arrival"]
        return {
            "icao24": f"{rng.randrange(0x800000, 0x840000):06x}", "callsign": f"{airline}{rng.randint(100, 9999)}",
            "type": rng.choice(types),
        }

    def arrival(self, merge_ts):
        """Reaches the merge point, on final 15 NM out, at merge_ts."""
        rng, a = self.rng, S["arrival"]
        final = self.airport["runway_hdg_deg"] + 180
        merge = project(0, 0, final, a["merge_nm"])
        bearing = rng.choice(a["bearings"]) + rng.uniform(-a["bearing_spread"], a["bearing_spread"])
        entry = project(0, 0, bearing, S["edge_nm"])
        entry_ft = rng.uniform(*a["entry_ft"])
        share = 1 - a["slow_nm"] / math.dist(entry, merge)
        slow = [p + (q - p) * share for p, q in zip((*entry, entry_ft), (*merge, a["merge_ft"]))]
        points = [(*entry, entry_ft), slow, (*merge, a["merge_ft"]), (0, 0, 0)]
        flight = Flight(0, points, [*a["speeds_kt"], rng.uniform(*a["final_kt"])], **self.identity(False))
        flight.shift(merge_ts - flight.times[2])
        return flight

    def departure(self, takeoff_ts):
        rng, d = self.rng, S["departure"]
        turn = project(0, 0, self.airport["runway_hdg_deg"], d["turn_nm"])
        leave = project(0, 0, rng.choice(d["exits"]), S["edge_nm"])
        points = [(0, 0, 0), (*turn, d["turn_ft"]), (*leave, rng.uniform(*d["exit_ft"]))]
        return Flight(takeoff_ts, points, d["speeds_kt"], **self.identity(False))

    def overflight(self, entry_ts):
        rng, o = self.rng, S["overflight"]
        track, offset = rng.choice(o["airways"])
        middle = project(0, 0, track + 90, offset)
        half = math.sqrt(S["edge_nm"] ** 2 - offset**2)
        alt = rng.randrange(o["level_ft"][0], o["level_ft"][1] + 1, 1000)
        points = [(*project(*middle, track, nm), alt) for nm in (-half, half)]
        return Flight(entry_ts, points, [rng.uniform(*o["speed_kt"])], **self.identity(True))

    def report(self, flight, ts):
        """One record, sometimes spoiled the way real feeds spoil them."""
        rng = self.rng
        stale = rng.random() < S["stale_share"]
        r = flight.record(ts, rng.uniform(*S["stale_age_s"]) if stale else rng.uniform(0, S["max_age_s"]), self.airport)
        if rng.random() < S["no_position_share"]:
            r["lat"] = r["lon"] = None
        return r


def seed(conn, code, days, end, rng_seed=S["seed"]):
    """Replace an airport's synthetic history with `days` days before `end`. Returns snapshots written."""
    airport = config.AIRPORTS[code]
    traffic = Traffic(airport, random.Random(rng_seed))
    start = end - days * DAY_S
    waiting = traffic.flights(start, end)[::-1]  # next to start is last
    flying = []
    tracker = EncounterTracker()
    times = range(start, end, S["step_s"])
    with conn:  # all or nothing: a stopped run leaves the old history
        db.delete_synthetic(conn, code)
        for ts in times:
            while waiting and waiting[-1].start <= ts:
                flying.append(waiting.pop())
            flying = [f for f in flying if f.end > ts]
            record(conn, tracker, code, source="synthetic", ts=ts, records=[traffic.report(f, ts) for f in flying], synthetic=True)
        db.save_encounters(conn, code, tracker.close_all(), synthetic=True)
    return len(times)


def last_midnight(airport, now):
    """The latest local midnight, in UTC seconds."""
    offset = airport["utc_offset_s"]
    return int((now + offset) // DAY_S * DAY_S - offset)


def main():
    parser = argparse.ArgumentParser(description="Write synthetic traffic history")
    parser.add_argument("--airport", type=airport_codes, default=["VIDP"])
    parser.add_argument("--days", type=int, default=7, choices=range(1, 32), metavar="1-31")
    parser.add_argument("--seed", type=int, default=S["seed"])
    args = parser.parse_args()
    started = time.monotonic()
    with closing(db.connect()) as conn:
        for code in args.airport:
            count = seed(conn, code, args.days, last_midnight(config.AIRPORTS[code], time.time()), args.seed)
            print(f"{code}: {count} synthetic snapshots over {args.days} days")
    print(f"Done in {time.monotonic() - started:.1f} s. Database: {config.db_path()}")


if __name__ == "__main__":
    main()
