"""pipeline/collector.py: records live traffic (SRS section 7).

Every interval, for each airport: fetch -> clean -> store -> detect. It runs as a
thread of `server.py --collect EGLL,OMDB`, or on its own:

  python -m pipeline.collector --airports EGLL --minutes 60

Each airport costs one adsb.lol request per cycle, and adsb.lol limits requests
per day; --interval makes a recording last longer.
"""

import argparse
import sqlite3
import threading
import time
import traceback
from contextlib import closing

from pipeline import config, db, feeds
from pipeline.detect import EncounterTracker, find_conflicts


def record(conn, tracker, code, *, source, ts, records, latency_ms=None, synthetic=False):
    """Clean, store and detect one snapshot, inside the caller's transaction.

    The synthetic generator uses this too (FR-PIP-09). Returns the stored counts.
    """
    airport = config.AIRPORTS[code]
    rows, drops = feeds.clean(records, airport)
    db.save_snapshot(
        conn, airport=code, source=source, ts=ts, raw_count=len(records), rows=rows, drops=drops,
        latency_ms=latency_ms, synthetic=synthetic,
    )
    conflicts = find_conflicts(rows, airport)
    db.save_encounters(conn, code, tracker.update(ts, conflicts), synthetic)
    return {"raw": len(records), "kept": len(rows), "conflicts": len(conflicts)}


class Collector:
    """FR-PIP-01: records airports in turn until stopped."""

    def __init__(self, airports, interval_s=config.COLLECT_INTERVAL_S, db_path=None):
        self.airports = list(airports)
        self.interval_s = interval_s
        self._db_path = db_path
        self._stop = threading.Event()
        self._thread = None
        self._running = False
        self._cycles = 0
        self._errors = 0
        self._last = {}  # airport -> result of its latest cycle
        self._trackers = {}  # empty means a fresh start, see _cycle()

    def start(self):
        """Run in the background."""
        self._thread = threading.Thread(target=self.run, name="collector", daemon=True)
        self._thread.start()

    def stop(self):
        """End after the current airport. Waits briefly, as a request may be running."""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def status(self):
        """FR-PIP-08."""
        return {
            "running": self._running, "airports": self.airports, "interval_s": self.interval_s,
            "cycles": self._cycles, "errors": self._errors, "last": dict(self._last),
        }

    def run(self, seconds=None):
        """Record until stop(), or for a number of seconds."""
        started = time.monotonic()
        self._running = True
        try:
            with closing(db.connect(self._db_path)) as conn:
                print(f"Recording {', '.join(self.airports)} every {self.interval_s} s", flush=True)
                while not self._stop.is_set():
                    cycle_start = time.monotonic()
                    for code in self.airports:
                        if not self._stop.is_set():
                            self._cycle(conn, code)
                    self._cycles += 1
                    next_start = max(time.monotonic(), cycle_start + self.interval_s)
                    if seconds is not None and next_start >= started + seconds:
                        break
                    self._stop.wait(next_start - time.monotonic())
        finally:
            self._running = False

    def _cycle(self, conn, code):
        """Record one airport. FR-PIP-07: no failure ends the recording."""
        try:
            ts, records, latency_ms = feeds.fetch_adsblol(config.AIRPORTS[code])
            with conn:
                if not self._trackers:
                    db.close_open_encounters(conn)  # left by an earlier run (FR-PIP-06)
                tracker = self._trackers.setdefault(code, EncounterTracker())
                result = record(conn, tracker, code, source="adsblol", ts=ts, records=records, latency_ms=latency_ms)
        except Exception as err:  # noqa: BLE001 - one bad reply must not end a long recording
            self._errors += 1
            self._last[code] = {"ok": False, "ts": time.time(), "error": str(err)}
            print(f"{time.strftime('%H:%M:%S')} {code} failed: {err}", flush=True)
            if not isinstance(err, feeds.FeedError):
                # The transaction was undone, so the trackers no longer match the database.
                self._trackers.clear()
                if not isinstance(err, sqlite3.Error):
                    traceback.print_exc()
        else:
            self._last[code] = {"ok": True, "ts": ts, **result}
            counts = ", ".join(f"{name} {n}" for name, n in result.items())
            print(f"{time.strftime('%H:%M:%S')} {code} {counts}", flush=True)


# --- Command line ---------------------------------------------------------------


def airport_codes(text):
    """"egll, OMDB" -> ["EGLL", "OMDB"]. Also used by server.py."""
    codes = list(dict.fromkeys(code.strip().upper() for code in text.split(",")))
    for code in codes:
        if code not in config.AIRPORTS:
            raise argparse.ArgumentTypeError(f"unknown airport {code!r}; choose from {', '.join(config.AIRPORTS)}")
    return codes


def interval_seconds(text):
    seconds = int(text)
    if seconds < config.COLLECT_INTERVAL_MIN_S:
        raise argparse.ArgumentTypeError(f"must be at least {config.COLLECT_INTERVAL_MIN_S}")
    return seconds


def main():
    parser = argparse.ArgumentParser(description="Record live traffic into the database")
    parser.add_argument("--airports", type=airport_codes, required=True, help="e.g. EGLL,OMDB")
    parser.add_argument("--minutes", type=float, help="how long to record; default: until Ctrl+C")
    parser.add_argument("--interval", type=interval_seconds, default=config.COLLECT_INTERVAL_S, help="seconds between recordings")
    args = parser.parse_args()
    collector = Collector(args.airports, args.interval)
    try:
        collector.run(None if args.minutes is None else args.minutes * 60)
    except KeyboardInterrupt:
        pass
    status = collector.status()
    print(f"Stopped after {status['cycles']} cycles, {status['errors']} errors. Database: {config.db_path()}")


if __name__ == "__main__":
    main()
