"""tests/test_pipeline.py: tests for the data pipeline (SRS 13.1, FR-PIP-01 to 10, FR-ANA-01 to 09).

Run with: python -m unittest tests.test_pipeline

Uses temporary databases and made-up feed replies, never the internet or
data/atc.db.
"""

import argparse
import contextlib
import csv
import gzip
import io
import json
import math
import random
import sqlite3
import tempfile
import threading
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from pipeline import analytics, collector, config, db, detect, feeds, record_sample, seed_demo

EGLL = config.AIRPORTS["EGLL"]
VIDP = config.AIRPORTS["VIDP"]
NO_DROPS = {"dropped_no_pos": 0, "dropped_stale": 0, "dropped_invalid": 0, "dropped_dup": 0, "dropped_range": 0}


def raw(icao24="abc123", x=0.0, y=0.0, **fields):
    """A good record at a grid position near EGLL, with changes."""
    lat, lon = feeds.to_latlon(EGLL, x, y)
    return {"icao24": icao24, "callsign": "TST1", "lat": lat, "lon": lon, "alt_ft": 30_000, "gs_kt": 360, "track": 90,
            "vs_fpm": 0, "on_ground": False, "type": "A320", "age_s": 0, **fields}


def rows_of(*records):
    return feeds.clean(list(records), EGLL)[0]


def conflicts_of(*records):
    return detect.find_conflicts(rows_of(*records), EGLL)


def adsb(icao24, x=0.0, y=0.0, **fields):
    """The same kind of aircraft as an adsb.lol item."""
    lat, lon = feeds.to_latlon(EGLL, x, y)
    return {"hex": icao24, "flight": "TST1  ", "lat": lat, "lon": lon, "alt_baro": 30_000, "gs": 360, "track": 90,
            "baro_rate": 0, "seen_pos": 0, "t": "A320", **fields}


class ParserTest(unittest.TestCase):
    """Unit conversion and damaged input in both parsers."""

    def test_adsblol_units_are_kept(self):
        item = adsb("4CA9C1", flight="RYR283T ", alt_baro=9000, gs=305.3, track=97, baro_rate=-192, seen_pos=0.5, lat=51.4, lon=-1.8)
        ts, records = feeds.parse_adsblol({"now": 1_798_790_299_000, "ac": [item]})
        self.assertEqual(ts, 1_798_790_299)
        self.assertEqual(records, [{
            "icao24": "4ca9c1", "callsign": "RYR283T", "lat": 51.4, "lon": -1.8, "alt_ft": 9000, "gs_kt": 305.3, "track": 97,
            "vs_fpm": -192, "on_ground": False, "type": "A320", "age_s": 0.5,
        }])

    def test_adsblol_ground_and_fallback_fields(self):
        ground = adsb("a", alt_baro="ground")
        geometric = adsb("b", alt_geom=5000, geom_rate=640)
        del geometric["alt_baro"], geometric["baro_rate"]
        _, (g, h) = feeds.parse_adsblol({"now": 1, "ac": [ground, geometric]})
        self.assertEqual((g["on_ground"], g["alt_ft"]), (True, 0))
        self.assertEqual((h["on_ground"], h["alt_ft"], h["vs_fpm"]), (False, 5000, 640))

    def test_opensky_units_are_converted(self):
        state = ["ABC123", "TST1  ", "UK", 990, 999, 1, 51, 1000, False, 100, 90, 5, None, 1, "7000", False, 0]
        ts, (r,) = feeds.parse_opensky({"time": 1000, "states": [state]})
        self.assertEqual((ts, r["icao24"], r["callsign"], r["lat"], r["lon"], r["age_s"]), (1000, "abc123", "TST1", 51, 1, 10))
        self.assertAlmostEqual(r["alt_ft"], 3280.84, 2)  # 1,000 m
        self.assertAlmostEqual(r["gs_kt"], 194.384, 3)  # 100 m/s
        self.assertAlmostEqual(r["vs_fpm"], 984.252, 3)  # 5 m/s

    def test_opensky_with_no_aircraft(self):
        self.assertEqual(feeds.parse_opensky({"time": 5, "states": None}), (5, []))

    def test_damaged_items_are_counted_not_fatal(self):  # NFR-REL-01
        junk = [None, 7, "x", {}, [], {"hex": 5, "lat": "51", "lon": True, "alt_baro": float("nan")}]
        for parse, payload in [(feeds.parse_adsblol, {"now": 1, "ac": junk}), (feeds.parse_opensky, {"time": 1, "states": junk})]:
            with self.subTest(parse.__name__):
                rows, drops = feeds.clean(parse(payload)[1], EGLL)
                self.assertEqual((rows, drops), ([], {**NO_DROPS, "dropped_no_pos": len(junk)}))

    def test_wrong_reply_is_an_error(self):
        for parse in (feeds.parse_adsblol, feeds.parse_opensky):
            for payload in (None, [], {}, {"now": 1}, {"ac": []}, {"time": 1}, {"states": []}, {"time": 1, "states": "x"}):
                with self.subTest(parse=parse.__name__, payload=payload), self.assertRaises(ValueError):
                    parse(payload)


class RecordedSampleTest(unittest.TestCase):
    """FR-LIV-12, SRS 11.4. tests/live.test.js checks how the browser plays the file."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def build(self, *replies):
        """Build the sample from replies given as (seconds, aircraft)."""
        for i, (seconds, ac) in enumerate(replies):
            body = json.dumps({"now": (1_798_790_000 + seconds) * 1000, "ac": ac}).encode()
            (self.folder / f"{i:04}.json.gz").write_bytes(gzip.compress(body))
        target = self.folder / "sample.gz"
        sample = record_sample.build(self.folder, target)
        self.assertEqual(json.loads(gzip.decompress(target.read_bytes())), json.loads(json.dumps(sample)))
        return sample

    def test_reports_become_differences(self):
        first = {"hex": "ABC", "flight": "BAW1 ", "t": "A320", "lat": 51.5, "lon": -0.4, "alt_baro": 9000, "gs": 250.4, "track": 359.8, "baro_rate": 64, "seen_pos": 0.5}
        second = {**first, "lat": 51.51, "alt_baro": "ground", "gs": 20, "track": None, "seen_pos": 0}
        sample = self.build((0, [first]), (8, [second]))
        self.assertEqual((sample["start"], sample["duration_s"], sample["airport"], sample["licence"]), (1_798_790_000, 8, "EGLL", "ODbL-1.0"))
        self.assertEqual(sample["aircraft"], [{
            "id": "abc", "cs": "BAW1", "type": "A320", "t": [-5, 85], "lat": [515000, 100], "lon": [-4000, 0], "alt": [9000, -9000],
            "gs": [250, -230], "hdg": [0, 0], "vs": [64, -64], "ground": [0, 1],
        }])

    def test_old_repeated_and_damaged_reports_are_left_out(self):
        plane = {"hex": "abc", "r": "G-ABCD", "lat": 51.5, "lon": -0.4, "alt_baro": 9000, "seen_pos": 0}
        repeated = {**plane, "seen_pos": 8}  # the position of the first reply again
        once = {**plane, "hex": "def"}
        junk = [None, {"hex": "x"}, {**plane, "hex": "old", "seen_pos": 61}, {**plane, "hex": "low", "alt_baro": None}]
        sample = self.build((0, [plane, once, *junk]), (8, [repeated, *junk]), (16, [plane]))
        self.assertEqual([(a["id"], a["cs"], a["t"]) for a in sample["aircraft"]], [("abc", "G-ABCD", [0, 160])])


class CleaningTest(unittest.TestCase):
    """FR-PIP-02: each rule, its limits, and the order. FR-PIP-03: kept rows."""

    def check(self, drop, *records, kept=0):
        rows, drops = feeds.clean(list(records), EGLL)
        self.assertEqual(len(rows), kept)
        self.assertEqual(drops, {**NO_DROPS, **drop})
        return rows

    def test_good_record_is_kept(self):
        self.check({}, raw(), kept=1)

    def test_rule_1_no_position(self):
        self.check({"dropped_no_pos": 2}, raw(lat=None), raw(lon=None))

    def test_rule_2_stale(self):
        self.check({"dropped_stale": 2}, raw("a", age_s=30), raw("b", age_s=30.1), raw("c", age_s=None), kept=1)

    def test_rule_3_invalid(self):
        bad = [{"alt_ft": -1501}, {"alt_ft": 60_001}, {"gs_kt": 750.1}, {"gs_kt": -1}, {"track": -0.1}, {"track": 360.1}, {"icao24": ""}]
        for fields in bad:
            with self.subTest(fields):
                self.check({"dropped_invalid": 1}, raw(**fields))

    def test_rule_3_limits_and_missing_values_are_allowed(self):
        for fields in [{"alt_ft": -1500}, {"alt_ft": 60_000}, {"gs_kt": 750}, {"gs_kt": 0}, {"track": 0}, {"track": 360},
                       {"alt_ft": None}, {"gs_kt": None}, {"track": None}]:
            with self.subTest(fields):
                self.check({}, raw(**fields), kept=1)

    def test_rule_4_duplicate_keeps_the_freshest(self):
        for ages in [(5, 2, 9), (2, 5, 9), (9, 5, 2)]:
            with self.subTest(ages):
                (row,) = self.check({"dropped_dup": 2}, *(raw(callsign=f"AGE{a}", age_s=a) for a in ages), kept=1)
                self.assertEqual(row["callsign"], "AGE2")

    def test_rule_5_range(self):
        self.check({"dropped_range": 1}, raw("a", x=59.9), raw("b", x=60.1), kept=1)

    def test_a_record_counts_under_the_first_rule_it_breaks(self):
        everything = {"age_s": 99, "gs_kt": 900, "x": 200}
        self.check({"dropped_no_pos": 1}, raw(**{**everything, "lat": None}))
        self.check({"dropped_stale": 1}, raw(**everything))
        self.check({"dropped_invalid": 1}, raw(**{**everything, "age_s": 0}))
        # An invalid record must not displace a good one with the same address.
        self.check({"dropped_invalid": 1}, raw(age_s=9), raw(gs_kt=900), kept=1)

    def test_normalised_row(self):
        (row,) = rows_of(raw(callsign="baw12k", x=10, y=-5, age_s=10, vs_fpm=600))
        self.assertEqual((row["callsign"], row["airline"]), ("BAW12K", "BAW"))
        # 360 kt east for 10 s is 1 NM; 600 ft/min for 10 s is 100 ft.
        self.assertAlmostEqual(row["x_nm"], 11)
        self.assertAlmostEqual(row["y_nm"], -5)
        self.assertAlmostEqual(row["alt_ft"], 30_100)
        self.assertAlmostEqual(feeds.to_xy(EGLL, row["lat"], row["lon"])[0], 11)

    def test_airline_needs_three_letters_then_a_digit(self):
        for callsign, airline in [("IGO6516", "IGO"), ("GABCD", None), ("N123AB", None), ("BAWX1", None), ("", None)]:
            with self.subTest(callsign):
                self.assertEqual(rows_of(raw(callsign=callsign))[0]["airline"], airline)


class DetectTest(unittest.TestCase):
    """FR-PIP-05. Aircraft fly at 360 kt, 0.1 NM a second."""

    def test_head_on_is_predicted(self):
        (c,) = conflicts_of(raw("b", x=-10, callsign="LEFT1"), raw("a", x=10, track=270, callsign="RIGHT1"))
        self.assertEqual((c["kind"], c["ac1"], c["ac2"], c["cs1"], c["cs2"]), ("PREDICTED", "a", "b", "RIGHT1", "LEFT1"))
        for name, value in {"min_dist_nm": 0, "dalt_ft": 0, "alt_ft": 30_000, "x_nm": 0, "y_nm": 0, "lat": EGLL["lat"], "lon": EGLL["lon"]}.items():
            self.assertAlmostEqual(c[name], value, 6, name)

    def test_beyond_the_look_ahead_is_ignored(self):
        # Closing at 0.2 NM/s, they must cover all but 3 NM within 120 s: 27 NM.
        self.assertEqual(len(conflicts_of(raw("a", x=-13.4), raw("b", x=13.4, track=270))), 1)
        self.assertEqual(conflicts_of(raw("a", x=-13.6), raw("b", x=13.6, track=270)), [])

    def test_vertical_separation_is_respected(self):
        self.assertEqual(conflicts_of(raw("a", x=-10), raw("b", x=10, track=270, alt_ft=31_000)), [])
        self.assertEqual(conflicts_of(raw("a"), raw("b", x=1, alt_ft=31_000)), [])

    def test_climb_into_conflict_is_predicted(self):
        # They meet after 50 s, in which 2,400 ft/min gains 2,000 ft.
        (c,) = conflicts_of(raw("a", x=-5, alt_ft=28_000, vs_fpm=2_400), raw("b", x=5, track=270))
        self.assertEqual(c["kind"], "PREDICTED")
        self.assertAlmostEqual(c["dalt_ft"], 0, 6)
        self.assertAlmostEqual(c["alt_ft"], 30_000, 6)

    def test_loss_of_separation(self):
        (c,) = conflicts_of(raw("a"), raw("b", x=2, alt_ft=30_900))
        self.assertEqual((c["kind"], c["alt_ft"]), ("LOS", 30_450))
        self.assertAlmostEqual(c["min_dist_nm"], 2)
        self.assertAlmostEqual(c["dalt_ft"], 900)
        self.assertAlmostEqual(c["x_nm"], 1)
        self.assertEqual(conflicts_of(raw("a"), raw("b", x=3.01)), [])  # same speed: never closer

    def test_diverging_aircraft_are_ignored(self):
        self.assertEqual(conflicts_of(raw("a", x=-2, track=270), raw("b", x=2)), [])

    def test_low_ground_and_incomplete_traffic_is_ignored(self):
        self.assertEqual(len(conflicts_of(raw("a", alt_ft=2500), raw("b", alt_ft=2500))), 1)
        for fields in [{"alt_ft": 2499}, {"on_ground": True}, {"alt_ft": None}, {"gs_kt": None}, {"track": None}]:
            with self.subTest(fields):
                self.assertEqual(conflicts_of(raw("a", alt_ft=2500), raw("b", **{"alt_ft": 2500, **fields})), [])


class DatabaseTest(unittest.TestCase):
    """Base class: a temporary database."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "new" / "test.db"
        self.conn = self.connect()

    def connect(self):
        conn = db.connect(self.path)
        self.addCleanup(conn.close)
        return conn

    def all(self, sql, *values):
        return [dict(r) for r in self.conn.execute(sql, values)]

    def count(self, table):
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def snapshot(self, tracker, ts, *records, conn=None):
        conn = conn or self.conn
        with conn:
            return collector.record(conn, tracker, "EGLL", source="adsblol", ts=ts, records=list(records), latency_ms=12)


class StoreTest(DatabaseTest):
    """FR-PIP-04, FR-PIP-10 and the schema."""

    def test_schema_matches_the_srs(self):
        srs = (config.ROOT_DIR / "SRS.md").read_text(encoding="utf-8")
        wanted = sqlite3.connect(":memory:")
        self.addCleanup(wanted.close)
        wanted.executescript(srs[srs.index("CREATE TABLE snapshots"):].split("```")[0])
        for table in ("snapshots", "positions", "encounters", "command_log"):
            info = f"PRAGMA table_info({table})"
            self.assertEqual([tuple(r) for r in self.conn.execute(info)], wanted.execute(info).fetchall())
        indexes = "SELECT name, tbl_name FROM sqlite_master WHERE type = 'index' ORDER BY name"
        self.assertEqual([tuple(r) for r in self.conn.execute(indexes)], wanted.execute(indexes).fetchall())

    def test_snapshot_and_positions(self):
        counts = self.snapshot(
            detect.EncounterTracker(), 1000, raw("a", callsign="BAW1"), raw("b", x=20, on_ground=True, alt_ft=0), raw("b", age_s=9),
            raw("c", lat=None), raw("d", age_s=31), raw("e", gs_kt=999), raw("f", x=70),
        )
        self.assertEqual(counts, {"raw": 7, "kept": 2, "conflicts": 0})
        (snap,) = self.all("SELECT * FROM snapshots")
        self.assertEqual(snap, {
            "id": 1, "airport": "EGLL", "source": "adsblol", "ts": 1000, "raw_count": 7, "kept_count": 2, "ground_count": 1,
            **dict.fromkeys(NO_DROPS, 1), "latency_ms": 12, "synthetic": 0,
        })
        first, second = self.all("SELECT * FROM positions")
        self.assertEqual((first["snapshot_id"], first["ts"], first["airport"], first["icao24"], first["airline"]), (1, 1000, "EGLL", "a", "BAW"))
        self.assertEqual((second["icao24"], second["on_ground"]), ("b", 1))

    def test_a_failed_snapshot_stores_nothing(self):
        broken = raw("b", x=20, type=["not text"])
        with self.assertRaises(sqlite3.Error):
            self.snapshot(detect.EncounterTracker(), 1000, raw("a"), broken)
        self.assertEqual((self.count("snapshots"), self.count("positions")), (0, 0))

    def test_reading_while_writing(self):  # FR-PIP-10
        self.assertEqual(self.conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        writer = self.connect()
        with writer:
            collector.record(writer, detect.EncounterTracker(), "EGLL", source="adsblol", ts=1, records=[raw()])
            self.assertEqual(self.count("snapshots"), 0)  # no "database is locked"
        self.assertEqual(self.count("snapshots"), 1)


class EncounterTest(DatabaseTest):
    """FR-PIP-06."""

    def test_several_snapshots_make_one_encounter(self):
        tracker = detect.EncounterTracker()
        # Head-on, 0.2 NM/s: predicted at 20 and 17 NM, lost at 2 NM, then past each other.
        for ts, half in [(0, 10), (15, 8.5), (90, 1), (105, -0.5), (120, -5)]:
            if ts == 90:  # keep the gap between conflicts short, as a real recording does
                self.snapshot(tracker, 45, raw("a", x=-5.5), raw("b", x=5.5, track=270))
            self.snapshot(tracker, ts, raw("a", x=-half), raw("b", x=half, track=270))
        (e,) = self.all("SELECT * FROM encounters")
        self.assertEqual((e["kind"], e["first_ts"], e["last_ts"], e["snapshots"], e["open"]), ("LOS", 0, 105, 5, 1))
        self.assertAlmostEqual(e["min_dist_nm"], 1)  # the closest measured, not the 0 NM forecast
        self.snapshot(tracker, 164)
        self.assertEqual(self.all("SELECT open FROM encounters"), [{"open": 1}])
        self.snapshot(tracker, 165)  # 60 s without a conflict
        self.assertEqual(self.all("SELECT open, last_ts FROM encounters"), [{"open": 0, "last_ts": 105}])

    def test_prediction_never_replaces_a_loss(self):
        tracker = detect.EncounterTracker()
        self.snapshot(tracker, 0, raw("a"), raw("b", x=2))
        self.snapshot(tracker, 15, raw("a", x=-5), raw("b", x=5, track=270))
        (e,) = self.all("SELECT * FROM encounters")
        self.assertEqual((e["kind"], e["snapshots"]), ("LOS", 2))
        self.assertAlmostEqual(e["min_dist_nm"], 2)

    def test_short_gap_continues_and_long_gap_starts_again(self):
        for gap, expected in [(60, 1), (61, 2)]:
            with self.subTest(gap), self.conn:
                self.conn.execute("DELETE FROM encounters")
                tracker = detect.EncounterTracker()
                for ts in (0, gap):
                    collector.record(self.conn, tracker, "EGLL", source="adsblol", ts=ts, records=[raw("a"), raw("b", x=1)])
                self.assertEqual(self.count("encounters"), expected)
                self.assertEqual(len(self.all("SELECT id FROM encounters WHERE open = 1")), 1)

    def test_each_pair_has_its_own_encounter(self):
        self.snapshot(detect.EncounterTracker(), 0, raw("a"), raw("b", x=1), raw("c", x=2))
        pairs = self.all("SELECT ac1, ac2 FROM encounters ORDER BY ac1, ac2")
        self.assertEqual([tuple(p.values()) for p in pairs], [("a", "b"), ("a", "c"), ("b", "c")])


class CollectorTest(DatabaseTest):
    """FR-PIP-01, FR-PIP-06 (restart), FR-PIP-07, FR-PIP-08."""

    def setUp(self):
        super().setUp()
        self.replies = []  # one per request: a list of aircraft, or an error to raise
        self.urls = []
        self.now_s = 1000

        def request_json(url, **_):
            self.urls.append(url)
            reply = self.replies.pop(0)
            if not self.replies:
                self.collector._stop.set()  # end after the last planned reply
            if isinstance(reply, Exception):
                raise reply
            self.now_s += 15
            return json.dumps({"now": self.now_s * 1000, "ac": reply}).encode()

        for target, name, value in [(feeds, "request_json", request_json), (collector.traceback, "print_exc", lambda: None)]:
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_with(self, *replies, airports=("EGLL",)):
        self.replies = list(replies)
        self.collector = collector.Collector(airports, interval_s=0, db_path=self.path)
        self.output = io.StringIO()
        with contextlib.redirect_stdout(self.output):
            self.collector.run()
        return self.collector.status()

    def test_records_each_airport(self):
        status = self.run_with([adsb("a")], [], airports=["EGLL", "OMDB"])
        self.assertEqual(self.urls, [feeds.adsblol_url(a["lat"], a["lon"], 60) for a in (EGLL, config.AIRPORTS["OMDB"])])
        self.assertEqual([r["airport"] for r in self.all("SELECT airport FROM snapshots")], ["EGLL", "OMDB"])
        self.assertEqual((status["running"], status["airports"], status["cycles"], status["errors"]), (False, ["EGLL", "OMDB"], 1, 0))
        self.assertEqual(status["last"]["EGLL"], {"ok": True, "ts": 1015, "raw": 1, "kept": 1, "conflicts": 0})

    def test_keeps_running_through_errors(self):
        status = self.run_with(feeds.FeedError(504, "feed did not answer"), feeds.FeedError(429, "feed returned HTTP 429"), [adsb("a")])
        self.assertEqual((status["cycles"], status["errors"], self.count("snapshots")), (3, 2, 1))
        self.assertTrue(status["last"]["EGLL"]["ok"])
        self.assertIn("feed did not answer", self.output.getvalue())

    def test_error_is_in_the_status(self):
        last = self.run_with(feeds.FeedError(504, "feed did not answer"))["last"]["EGLL"]
        self.assertEqual((last["ok"], last["error"]), (False, "feed did not answer"))

    def test_database_error_does_not_lose_the_encounter(self):
        pair = [adsb("a"), adsb("b", x=1)]
        # Fails once, after the tracker has taken the snapshot; mock.DEFAULT then calls the real function.
        outcomes = [sqlite3.OperationalError("database is locked"), mock.DEFAULT]
        with mock.patch.object(db, "save_encounters", wraps=db.save_encounters, side_effect=outcomes):
            status = self.run_with(pair, pair)
        self.assertEqual((status["errors"], self.count("snapshots"), self.count("encounters")), (1, 1, 1))

    def test_restart_closes_open_encounters(self):
        self.run_with([adsb("a"), adsb("b", x=1)])
        self.assertEqual(self.all("SELECT open FROM encounters"), [{"open": 1}])
        self.run_with([])
        self.assertEqual(self.all("SELECT open FROM encounters"), [{"open": 0}])

    def test_background_thread_stops(self):
        started = threading.Event()
        runner = collector.Collector(["EGLL"], interval_s=60, db_path=self.path)
        with mock.patch.object(feeds, "fetch_adsblol", side_effect=lambda airport: started.set() or (1, [], 1)), \
                contextlib.redirect_stdout(io.StringIO()):
            runner.start()
            self.assertTrue(started.wait(5))
            self.assertTrue(runner.status()["running"])
            runner.stop()
        self.assertFalse(runner.status()["running"])

    def test_command_line_values(self):
        self.assertEqual(collector.airport_codes("egll, OMDB,EGLL"), ["EGLL", "OMDB"])
        self.assertEqual(collector.interval_seconds("5"), 5)
        for parse, text in [(collector.airport_codes, "XXXX"), (collector.airport_codes, ""), (collector.interval_seconds, "4")]:
            with self.subTest(text), self.assertRaises(argparse.ArgumentTypeError):
                parse(text)


class SyntheticTest(DatabaseTest):
    """FR-PIP-09 and SRS 7.1."""

    END = seed_demo.last_midnight(VIDP, 1_798_800_000)

    def seed(self, conn=None, **options):
        return seed_demo.seed(conn or self.conn, "VIDP", 1, self.END, **options)

    def flights(self):
        return seed_demo.Traffic(VIDP, random.Random(1)).flights(self.END - 7 * seed_demo.DAY_S, self.END)

    def test_everything_is_marked_synthetic(self):
        self.assertEqual(self.seed(), 2880)  # every 30 s for a day
        for table in ("snapshots", "encounters"):
            self.assertGreater(self.count(table), 0)
            self.assertEqual(self.all(f"SELECT DISTINCT synthetic FROM {table}"), [{"synthetic": 1}])
        self.assertEqual(self.all("SELECT id FROM encounters WHERE open = 1"), [])
        self.assertEqual(self.all("SELECT p.icao24 FROM positions p LEFT JOIN snapshots s ON s.id = p.snapshot_id WHERE s.id IS NULL"), [])

    def test_same_seed_gives_the_same_data_and_replaces_it(self):
        def dump():
            return [[tuple(r) for r in self.conn.execute(f"SELECT * FROM {t}")] for t in ("snapshots", "positions", "encounters")]

        self.snapshot(detect.EncounterTracker(), 5, raw())  # recorded traffic, at another airport
        with self.conn:
            self.conn.execute("UPDATE snapshots SET airport = 'VIDP'")  # and now at the same one
            self.conn.execute("UPDATE positions SET airport = 'VIDP'")
        self.seed()
        first = dump()
        self.seed()
        self.assertEqual(dump(), first)
        self.assertEqual(len(self.all("SELECT id FROM snapshots WHERE synthetic = 0")), 1)
        self.seed(rng_seed=99)
        self.assertNotEqual(dump(), first)

    def test_imitated_feed_losses(self):
        self.seed()
        (s,) = self.all("""SELECT SUM(raw_count) raw, SUM(kept_count) kept, SUM(dropped_no_pos) no_pos, SUM(dropped_stale) stale,
            SUM(dropped_range) out_of_area, SUM(dropped_invalid + dropped_dup) other FROM snapshots""")
        self.assertAlmostEqual(s["stale"] / s["raw"], 0.03, delta=0.005)
        self.assertGreater(s["no_pos"], 0)
        self.assertGreater(s["out_of_area"], 0)
        self.assertEqual(s["raw"], s["kept"] + s["no_pos"] + s["stale"] + s["out_of_area"] + s["other"])

    def test_routes(self):
        merge = feeds.project(0, 0, 280, 15)
        seen = {"arrival": 0, "departure": 0, "overflight": 0}
        for f in self.flights():
            points = [leg[:3] for leg in f.legs]
            if len(points) == 3:
                seen["arrival"] += 1
                self.assertAlmostEqual(math.hypot(*points[0][:2]), 62)
                self.assertAlmostEqual(math.dist(points[2][:2], merge), 0)
                self.assertEqual(points[2][2], 4000)
                self.assertTrue(150 <= f.legs[2][4] <= 170)
            elif len(points) == 2:
                seen["departure"] += 1
                self.assertAlmostEqual(math.hypot(*points[1][:2]), 10)
                self.assertEqual((points[0], points[1][2]), ((0, 0, 0), 6000))
                self.assertAlmostEqual(f.legs[0][3], 100)  # runway heading
                top_ft = points[1][2] + f.legs[1][5] * (f.times[2] - f.times[1]) / 60
                self.assertTrue(25_000 <= round(top_ft) <= 33_000)
            else:
                seen["overflight"] += 1
                self.assertTrue(30_000 <= points[0][2] <= 38_000)
        self.assertGreater(min(seen.values()), 500)

    def test_runway_spacing(self):
        flights = self.flights()
        merges = sorted(f.times[2] for f in flights if len(f.legs) == 3)
        takeoffs = sorted(f.start for f in flights if len(f.legs) == 2)
        for times, least in [(merges, 60), (takeoffs, 45)]:
            self.assertGreaterEqual(min(b - a for a, b in zip(times, times[1:])), least - 1e-3)

    def test_daily_curve(self):
        weeks = 20  # enough to average out chance
        per_hour = [0] * 24
        for t in seed_demo.Traffic(VIDP, random.Random(1)).demand(self.END - weeks * 7 * seed_demo.DAY_S, self.END, 26):
            per_hour[int((t + VIDP["utc_offset_s"]) % seed_demo.DAY_S // 3600)] += 1
        self.assertEqual(per_hour.index(min(per_hour)), 3)
        for peak in (7, 18):
            self.assertAlmostEqual(per_hour[peak] / (weeks * 7), 26, delta=1.5)

    def test_history_ends_at_local_midnight(self):
        self.assertEqual((self.END + VIDP["utc_offset_s"]) % seed_demo.DAY_S, 0)


class AnalyticsTest(unittest.TestCase):
    """FR-ANA-01 to 05: the tables agree with the database and with each other.

    The data is two synthetic days at Delhi plus awkward recorded traffic: aircraft
    on the ground, and encounters exactly on cell edges and at the airport.
    """

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.conn = db.connect(Path(folder.name) / "test.db")
        cls.addClassCleanup(cls.conn.close)
        end = seed_demo.last_midnight(VIDP, 1_798_800_000)
        seed_demo.seed(cls.conn, "VIDP", 2, end)
        tracker = detect.EncounterTracker()
        corners = [(0, 0), (-10, 0), (-10, -10), (10, 20), (-0.001, -0.001), (-5, 5)]
        with cls.conn:
            for n, (x, y) in enumerate(corners):
                pair = [cls.at(f"{n}{side}", x + dx, y) for side, dx in (("a", -0.5), ("b", 0.5))]
                parked = cls.at("parked", 1, 1, on_ground=True, alt_ft=0)
                collector.record(cls.conn, tracker, "VIDP", source="adsblol", ts=end + n * 30, records=[*pair, parked])
        cls.reports = {cell: analytics.build_report(cls.conn, "VIDP", 0, cell) for cell in config.REPORT_CELLS_NM}
        cls.report = cls.reports[5]
        cls.tables = cls.report["tables"]

    @staticmethod
    def at(icao24, x, y, **fields):
        lat, lon = feeds.to_latlon(VIDP, x, y)
        return raw(icao24, **{"callsign": "TST" + icao24[0], "lat": lat, "lon": lon, **fields})

    def one(self, sql):
        return self.conn.execute(sql).fetchone()[0]

    def total(self, table, column, tables=None):
        return sum(r[column] for r in (tables or self.tables)[table])

    # --- Every query ---

    def test_every_sql_query_runs(self):
        self.assertEqual(set(analytics.QUERIES), {
            "airports", "summary", "peak_moment", "flight_counts", "encounter_totals", "hourly", "busiest_hours", "weekday_hour",
            "hotspots", "density", "altitude_bands", "airlines", "recent_encounters", "data_quality",
        })  # the list in FR-ANA-02
        for name in analytics.QUERIES:
            with self.subTest(name):
                self.assertTrue(analytics.run_query(self.conn, name, airport="VIDP", since=0, offset=19_800, cell=5))

    def test_queries_run_without_data(self):
        report = analytics.build_report(self.conn, "KJFK")
        self.assertEqual((report["data_label"], report["synthetic"], len(report["tables"]["hourly"])), ("no data", False, 24))
        self.assertEqual(report["findings"]["headline"], "No traffic has been recorded for New York JFK yet.")
        self.assertEqual(report["findings"]["sentences"], [])

    # --- Totals agree ---

    def test_every_encounter_is_in_exactly_one_cell(self):
        stored = self.conn.execute("SELECT x_nm, y_nm, kind FROM encounters").fetchall()
        self.assertTrue(any(e["x_nm"] < 0 and e["y_nm"] < 0 for e in stored))
        for cell, report in self.reports.items():
            with self.subTest(cell=cell):
                expected, lost = Counter(), Counter()
                for e in stored:
                    centre = tuple((math.floor(e[axis] / cell) + 0.5) * cell for axis in ("x_nm", "y_nm"))
                    expected[centre] += 1
                    lost[centre] += e["kind"] == "LOS"
                found = {(h["x_nm"], h["y_nm"]): h for h in report["tables"]["hotspots"]}
                self.assertEqual({k: h["encounters"] for k, h in found.items()}, expected)
                self.assertEqual({k: h["los"] for k, h in found.items()}, dict(lost))

    def test_encounter_totals_agree_in_every_table(self):
        totals = self.tables["encounter_totals"][0]
        self.assertEqual(totals["encounters"], self.one("SELECT COUNT(*) FROM encounters"))
        self.assertEqual(totals["encounters"], totals["los"] + totals["predicted"])
        for table in ("hourly", "hotspots", "altitude_bands"):
            self.assertEqual(self.total(table, "encounters"), totals["encounters"], table)
        for table in ("hourly", "hotspots"):
            self.assertEqual(self.total(table, "los"), totals["los"], table)

    def test_traffic_totals_agree_in_every_table(self):
        airborne = self.one("SELECT COUNT(*) FROM positions WHERE on_ground = 0")
        self.assertEqual(self.tables["summary"][0]["airborne_positions"], airborne)
        self.assertEqual(self.tables["summary"][0]["positions"], airborne + 6)  # the parked aircraft
        self.assertEqual(self.total("altitude_bands", "positions"), airborne)
        for cell, report in self.reports.items():
            self.assertEqual(self.total("density", "positions", report["tables"]), airborne, cell)
        for table in ("hourly", "weekday_hour"):
            self.assertEqual(self.total(table, "snapshots"), self.tables["summary"][0]["snapshots"])
            weighted = sum(r["avg_aircraft"] * r["snapshots"] for r in self.tables[table])
            self.assertAlmostEqual(weighted / airborne, 1, 3, table)

    def test_shares_sum_to_100(self):
        for column in ("traffic_share", "encounter_share"):
            self.assertAlmostEqual(self.total("altitude_bands", column), 100, delta=0.03)

    def test_data_quality_accounts_for_every_record(self):
        for day in self.tables["data_quality"]:
            dropped = sum(value for name, value in day.items() if name.startswith("dropped_"))
            self.assertEqual(day["raw_count"], day["kept_count"] + dropped)
        self.assertEqual(self.total("data_quality", "kept_count"), self.tables["summary"][0]["positions"])

    def test_flights_and_airlines(self):
        rows = self.conn.execute("SELECT icao24, callsign, airline, ts FROM positions WHERE on_ground = 0")
        flights = {(r["icao24"], r["callsign"], int((r["ts"] + 19_800) // 86_400), r["airline"]) for r in rows}
        self.assertEqual(self.tables["flight_counts"][0]["flights"], len(flights))
        per_airline = Counter(f[3] for f in flights)
        involved = Counter()
        for cs1, cs2 in self.conn.execute("SELECT cs1, cs2 FROM encounters"):
            involved.update({cs1[:3], cs2[:3]})  # a set: one airline twice counts once
        self.assertEqual(len(self.tables["airlines"]), 10)
        for a in self.tables["airlines"]:
            self.assertEqual((a["flights"], a["encounters"]), (per_airline[a["airline"]], involved[a["airline"]]))
            self.assertAlmostEqual(a["per_1000_flights"], 1000 * a["encounters"] / a["flights"], 1)

    def test_peak_and_busiest_hours(self):
        peak = self.tables["peak_moment"][0]
        self.assertEqual(peak["aircraft"], self.one("SELECT MAX(kept_count - ground_count) FROM snapshots"))
        busiest = self.tables["busiest_hours"]
        self.assertEqual(len(busiest), 10)
        self.assertEqual([h["avg_aircraft"] for h in busiest], sorted((h["avg_aircraft"] for h in busiest), reverse=True))

    # --- Time (FR-ANA-03) ---

    def test_local_time(self):
        cases = [("VIDP", 1_798_763_400, "2027-01-01", 6, 4), ("KJFK", 1_798_763_400, "2026-12-31", 19, 3)]  # 1 Jan 2027, 00:30 UTC
        for code, ts, day, hour, weekday in cases:
            with self.subTest(code), contextlib.closing(sqlite3.connect(":memory:")) as conn:
                conn.row_factory = sqlite3.Row
                conn.executescript(db.SCHEMA)
                with conn:
                    collector.record(conn, detect.EncounterTracker(), code, source="adsblol", ts=ts, records=[])
                report = analytics.build_report(conn, code)
                self.assertIn(f"recorded only in the hour from {hour:02d}:00", report["findings"]["headline"])
                tables = report["tables"]
                self.assertEqual([h["hour"] for h in tables["hourly"] if h["snapshots"]], [hour])
                self.assertEqual((tables["weekday_hour"][0]["weekday"], tables["weekday_hour"][0]["hour"]), (weekday, hour))
                self.assertEqual((tables["busiest_hours"][0]["day"], tables["data_quality"][0]["day"]), (day, day))

    def test_period_counts_back_from_the_latest_data(self):
        last = self.one("SELECT MAX(ts) FROM snapshots")
        tables = analytics.build_report(self.conn, "VIDP", 1)["tables"]
        self.assertEqual(tables["summary"][0]["snapshots"], 2880)
        self.assertEqual(tables["summary"][0]["first_ts"], last - 86_400 + 30)
        recent = self.one(f"SELECT COUNT(*) FROM encounters WHERE first_ts > {last - 86_400}")
        for table in ("encounter_totals", "hourly", "hotspots", "altitude_bands"):
            self.assertEqual(self.total(table, "encounters", tables), recent, table)

    # --- Findings (FR-ANA-05) ---

    def test_findings_agree_with_tables(self):
        f, t = self.report["findings"], self.tables
        encounters = t["encounter_totals"][0]["encounters"]
        averages = {h["hour"]: h["avg_aircraft"] for h in t["hourly"]}
        self.assertEqual(averages[f["busiest_hour"]["hour"]], max(averages.values()))
        self.assertEqual(averages[f["quietest_hour"]["hour"]], min(averages.values()))
        self.assertEqual(f["conflict_peak_hour"]["encounters"], max(h["encounters"] for h in t["hourly"]))
        counts = sorted((h["encounters"] for h in t["hotspots"]), reverse=True)
        self.assertEqual(f["top_hotspot"]["encounters"], counts[0])
        self.assertAlmostEqual(f["top_hotspot"]["share_pct"], 100 * counts[0] / encounters, 1)
        self.assertAlmostEqual(f["top3_share_pct"], 100 * sum(counts[:3]) / encounters, 1)
        self.assertEqual(f["riskiest_band"]["risk"], max(b["risk"] for b in t["altitude_bands"]))
        for b in t["altitude_bands"]:
            self.assertAlmostEqual(b["risk"], b["encounter_share"] / b["traffic_share"], delta=0.01)
        self.assertAlmostEqual(f["per_1000_flights"], 1000 * encounters / t["flight_counts"][0]["flights"], 1)
        self.assertIn(f"{f['busiest_hour']['hour']:02d}:00", f["headline"])
        self.assertIn(f["top_hotspot"]["direction"], f["headline"])

    def test_distance_and_bearing(self):  # FR-ANA-04
        for x, y, distance, bearing, direction in [
            (0, 5, 5, 0, "north"), (3, 4, 5, 37, "north-east"), (5, 0, 5, 90, "east"), (0, -5, 5, 180, "south"),
            (-5, 0, 5, 270, "west"), (-0.01, 5, 5, 0, "north"), (-3, 5, 5.8, 329, "north-west"), (-1, 5, 5.1, 349, "north"),
        ]:
            with self.subTest(x=x, y=y):
                self.assertEqual(analytics.from_airport(x, y), {"distance_nm": distance, "bearing_deg": bearing})
                self.assertEqual(analytics.compass(bearing), direction)

    # --- Labels and export (FR-ANA-07 to 09) ---

    def test_synthetic_label(self):
        self.assertEqual(self.report["data_label"], "includes synthetic demo data")
        self.assertEqual(analytics.airports_with_data(self.conn)[0]["synthetic"], True)
        self.assertEqual(analytics.data_label({"snapshots": 5, "synthetic_snapshots": 5}), "synthetic demo data")
        self.assertEqual(analytics.data_label({"snapshots": 5, "synthetic_snapshots": 0}), "recorded traffic")
        self.assertIn("(includes synthetic demo data)", analytics.to_text(self.report))

    def test_csv(self):
        for name, rows in self.tables.items():
            with self.subTest(name):
                read = list(csv.DictReader(io.StringIO(analytics.to_csv(rows))))
                self.assertEqual(read, [{k: "" if v is None else str(v) for k, v in row.items()} for row in rows])
        self.assertEqual(analytics.to_csv([]), "")
        self.assertEqual(analytics.to_csv([{"cs1": "=1+1", "x": -5}]), "cs1,x\r\n'=1+1,-5\r\n")  # text, not a formula

    def test_command_line(self):
        out = self.conn.execute("PRAGMA database_list").fetchone()["file"]
        folder = Path(out).parent
        argv = ["analytics", "--airport", "vidp", "--days", "0", "--cell", "10", "--csv", str(folder / "csv"), "--json", str(folder / "r.json")]
        printed = io.StringIO()
        with mock.patch.dict("os.environ", {"ATC_DB": out}), mock.patch("sys.argv", argv), \
                contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
            analytics.main()
        self.assertIn(self.report["findings"]["headline"].split(";")[0], printed.getvalue())
        self.assertEqual(json.loads((folder / "r.json").read_text(encoding="utf-8")), self.reports[10])
        self.assertEqual(len(list((folder / "csv").glob("VIDP-*-synthetic-demo-data.csv"))), len(self.tables))

    def test_bundled_demo_report(self):
        demo = json.loads((config.WEB_DIR / "data" / "demo-report.json").read_text(encoding="utf-8"))
        self.assertEqual((demo["airport"]["code"], demo["data_label"], demo["period"]["days"]), ("VIDP", "synthetic demo data", 7))
        self.assertEqual(demo["tables"]["summary"][0]["snapshots"], 7 * 2880)
        self.assertEqual(demo.keys(), self.report.keys())
        for name, rows in self.tables.items():  # the columns the dashboard expects
            self.assertEqual(demo["tables"][name][0].keys(), rows[0].keys(), name)


if __name__ == "__main__":
    unittest.main()
