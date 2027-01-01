"""tests/test_api.py: tests for the HTTP API in server.py (SRS 13.1).

Run with: python -m unittest tests.test_api

Phase 3 covers /api/health and the live data proxy (SRS 10.2, FR-LIV-02,
FR-LIV-10); Phase 4 adds /api/collector (FR-PIP-08);
Phase 5 adds /api/analytics/* (FR-ANA-06, FR-ANA-07) on a temporary database. A fake feed server on this machine stands in for adsb.lol and
OpenSky, so nothing here uses the internet or their request limits.
"""

import contextlib
import io
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import parse_qs
from urllib.request import urlopen

import server
from pipeline import config, db, feeds
from pipeline.collector import Collector, record
from pipeline.detect import EncounterTracker

ADSBLOL = "/api/adsblol?lat=51.47&lon=-0.4543&dist=63"
OPENSKY = "/api/opensky?lamin=50.42&lomin=-2.14&lamax=52.52&lomax=1.23"
SECRET = "s3cret-value"


class FakeFeed(BaseHTTPRequestHandler):
    """Plays adsb.lol, OpenSky and the OpenSky login. Set up again for each test."""

    def do_GET(self):
        token = self.headers["Authorization"]
        self.server.requests.append((self.path, token, self.headers["User-Agent"]))
        refused = token is not None and self.server.refuse_tokens
        self.answer(401 if refused else self.server.status, self.server.body)

    def do_POST(self):
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        self.server.logins.append(form)
        token = {"access_token": f"token{len(self.server.logins)}", "expires_in": self.server.expires_in}
        self.answer(self.server.login_status, json.dumps(token).encode())

    def answer(self, status, body):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.feed = self.serve(ThreadingHTTPServer(("127.0.0.1", 0), FakeFeed))
        self.feed.requests, self.feed.logins = [], []
        self.feed.status = self.feed.login_status = 200
        self.feed.body = b'{"ac": []}'
        self.feed.refuse_tokens = False
        self.feed.expires_in = 1800
        base = f"http://127.0.0.1:{self.feed.server_port}"
        for name, url in {"ADSBLOL_URL": "/v2", "OPENSKY_URL": "/states", "OPENSKY_TOKEN_URL": "/token"}.items():
            self.patch(config, name, base + url)
        self.use_account("", "")  # never the developer's real one
        server._cache.clear()

        self.clock = 1000.0
        self.patch(server.time, "monotonic", lambda: self.clock)

        self.log = io.StringIO()
        redirect = contextlib.redirect_stderr(self.log)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.api = self.serve(server.RadarServer(("127.0.0.1", 0), server.RadarHandler))

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def serve(self, httpd):
        # Short poll_interval, so shutdown is quick.
        threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return httpd

    def use_account(self, client_id, secret):
        self.patch(server, "opensky_login", server.OpenSkyLogin(client_id, secret))

    def get(self, path):
        """Return (status, parsed JSON, headers)."""
        try:
            response = urlopen(f"http://127.0.0.1:{self.api.server_port}{path}", timeout=10)
        except HTTPError as err:
            response = err
        with response:
            return response.status, json.loads(response.read()), response.headers

    def tokens_sent(self):
        return [token for _, token, _ in self.feed.requests]

    # --- Routes and parameters (SRS 10.2) ---

    def test_health(self):
        status, body, headers = self.get("/api/health")
        self.assertEqual((status, body), (200, {"ok": True}))
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_adsblol_passes_the_feed_json_on(self):
        self.feed.body = b'{"ac": [{"hex": "4ca9c1"}]}'
        status, body, headers = self.get(ADSBLOL)
        self.assertEqual((status, body), (200, {"ac": [{"hex": "4ca9c1"}]}))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(self.feed.requests, [("/v2/lat/51.4700/lon/-0.4543/dist/63", None, config.USER_AGENT)])

    def test_opensky_passes_the_box_on(self):
        self.feed.body = b'{"time": 1, "states": null}'
        self.assertEqual(self.get(OPENSKY)[:2], (200, {"time": 1, "states": None}))
        self.assertEqual(self.feed.requests[0][0], "/states?lamin=50.4200&lomin=-2.1400&lamax=52.5200&lomax=1.2300")

    def test_bad_parameters_return_400(self):
        bad = [
            "/api/adsblol",
            "/api/adsblol?lat=51&lon=0",
            "/api/adsblol?lat=51&lon=0&dist=",
            "/api/adsblol?lat=51&lon=0&dist=0",
            "/api/adsblol?lat=51&lon=0&dist=251",
            "/api/adsblol?lat=91&lon=0&dist=60",
            "/api/adsblol?lat=51&lon=-181&dist=60",
            "/api/adsblol?lat=nan&lon=0&dist=60",
            "/api/adsblol?lat=51&lon=0&dist=60/../x",
            "/api/adsblol?lat=51&lat=52&lon=0&dist=60",
            "/api/opensky?lamin=50&lomin=0&lamax=52",
            "/api/opensky?lamin=52&lomin=0&lamax=50&lomax=1",
            "/api/opensky?lamin=50&lomin=1&lamax=52&lomax=1",
            "/api/opensky?lamin=x&lomin=0&lamax=52&lomax=1",
        ]
        for path in bad:
            with self.subTest(path):
                self.assertEqual(self.get(path)[:2], (400, {"error": "bad parameters"}))
        self.assertEqual(self.feed.requests, [])

    def test_answers_are_cached_for_the_time_in_the_srs(self):
        for path, seconds in [(ADSBLOL, 4), (OPENSKY, 8)]:
            with self.subTest(path):
                self.feed.requests.clear()
                self.get(path)
                self.clock += seconds - 0.1
                self.get(path)
                self.assertEqual(len(self.feed.requests), 1)
                self.clock += 0.2
                self.get(path)
                self.assertEqual(len(self.feed.requests), 2)

    def test_other_areas_are_not_served_from_the_cache(self):
        self.get(ADSBLOL)
        self.get(ADSBLOL.replace("63", "42"))
        self.assertEqual(len(self.feed.requests), 2)

    def test_collector_status(self):
        idle = {"running": False, "airports": [], "interval_s": 15, "cycles": 0, "errors": 0, "last": {}}
        self.assertEqual(self.get("/api/collector")[:2], (200, idle))
        self.patch(server, "collector", Collector(["EGLL", "OMDB"], interval_s=30))
        body = self.get("/api/collector")[1]
        self.assertEqual((body["airports"], body["interval_s"]), (["EGLL", "OMDB"], 30))

    # --- Analytics (FR-ANA-06, FR-ANA-07) ---

    def use_database(self):
        """An EGLL recording of one snapshot, in which two aircraft are too close."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = mock.patch.dict("os.environ", {"ATC_DB": folder.name + "/test.db"})
        patcher.start()
        self.addCleanup(patcher.stop)
        common = {"lat": 51.5, "lon": -0.4, "alt_ft": 9000, "gs_kt": 250, "track": 90, "vs_fpm": 0, "on_ground": False, "type": None, "age_s": 0}
        pair = [{"icao24": "a", "callsign": "BAW1", **common}, {"icao24": "b", "callsign": "=2+5", **common}]
        with contextlib.closing(db.connect()) as conn, conn:
            record(conn, EncounterTracker(), "EGLL", source="adsblol", ts=1_798_790_299, records=pair)

    def test_analytics_airports(self):
        self.use_database()
        airport = {"code": "EGLL", "name": "London Heathrow", "snapshots": 1, "first_ts": 1_798_790_299, "last_ts": 1_798_790_299, "synthetic": False}
        self.assertEqual(self.get("/api/analytics/airports")[:2], (200, [airport]))

    def test_analytics_report(self):
        self.use_database()
        status, body, headers = self.get("/api/analytics/report?airport=EGLL&days=7&cell=5")
        self.assertEqual((status, headers["Cache-Control"]), (200, "no-store"))
        self.assertEqual((body["airport"]["code"], body["cell_nm"], body["data_label"]), ("EGLL", 5, "recorded traffic"))
        self.assertEqual(body["tables"]["hotspots"][0]["encounters"], 1)
        self.assertEqual(self.get("/api/analytics/report?airport=OMDB&days=0&cell=2")[1]["data_label"], "no data")

    def test_analytics_export(self):
        self.use_database()
        url = f"http://127.0.0.1:{self.api.server_port}/api/analytics/export?airport=EGLL&days=7&cell=5&table=recent_encounters"
        with urlopen(url, timeout=10) as response:
            header, row = response.read().decode().splitlines()
            self.assertEqual(response.headers["Content-Type"], "text/csv; charset=utf-8")
            self.assertEqual(response.headers["Content-Disposition"], 'attachment; filename="EGLL-recent_encounters.csv"')
        self.assertTrue(header.startswith("first_ts,last_ts,cs1,cs2"))
        self.assertIn("BAW1,'=2+5,a,b,LOS", row)

    def test_analytics_bad_parameters(self):
        self.use_database()
        report = "/api/analytics/report?"
        export = "/api/analytics/export?airport=EGLL&days=7&cell=5"
        for path in [
            report, report + "airport=XXXX&days=7&cell=5", report + "airport=EGLL&days=-1&cell=5", report + "airport=EGLL&days=3651&cell=5",
            report + "airport=EGLL&days=1.5&cell=5", report + "airport=EGLL&days=7&cell=3", report + "airport=EGLL&days=7",
            report + "airport=EGLL&airport=OMDB&days=7&cell=5", export, export + "&table=airports", export + "&table=snapshots;--",
        ]:
            with self.subTest(path):
                self.assertEqual(self.get(path)[:2], (400, {"error": "bad parameters"}))

    # --- Feed failures (FR-LIV-08) ---

    def test_rate_limit_is_passed_on_and_not_cached(self):
        self.feed.status = 429
        for path in (ADSBLOL, OPENSKY):
            self.assertEqual(self.get(path)[0], 429)
        self.feed.status = 200
        self.assertEqual(self.get(ADSBLOL)[0], 200)

    def test_feed_error_returns_502(self):
        self.feed.status = 503
        self.assertEqual(self.get(ADSBLOL)[:2], (502, {"error": "feed returned HTTP 503"}))

    def test_reply_that_is_not_json_returns_502(self):
        self.feed.body = b"<html>Log in to the Wi-Fi</html>"
        self.assertEqual(self.get(ADSBLOL)[0], 502)

    def test_no_answer_returns_504(self):
        self.patch(config, "ADSBLOL_URL", "http://127.0.0.1:9/v2")  # nothing listens here
        self.assertEqual(self.get(ADSBLOL)[:2], (504, {"error": "feed did not answer"}))

    def test_slow_feed_returns_504(self):
        with mock.patch.object(feeds, "urlopen", side_effect=TimeoutError):
            self.assertEqual(self.get(ADSBLOL)[0], 504)

    # --- OpenSky account (FR-LIV-10) ---

    def test_no_account_means_no_login(self):
        self.get(OPENSKY)
        self.assertEqual((self.feed.logins, self.tokens_sent()), ([], [None]))

    def test_token_is_reused_until_it_nearly_expires(self):
        self.use_account("me", SECRET)
        self.get(OPENSKY)
        self.clock += 1800 - config.TOKEN_SPARE_S - config.OPENSKY_CACHE_S
        self.get(OPENSKY)
        self.clock += config.OPENSKY_CACHE_S
        self.get(OPENSKY)
        self.assertEqual(self.tokens_sent(), ["Bearer token1", "Bearer token1", "Bearer token2"])
        login = {"grant_type": ["client_credentials"], "client_id": ["me"], "client_secret": [SECRET]}
        self.assertEqual(self.feed.logins, [login, login])

    def test_failed_login_falls_back_to_anonymous(self):
        self.use_account("me", SECRET)
        self.feed.login_status = 401
        self.assertEqual(self.get(OPENSKY)[0], 200)
        self.clock += 10
        self.assertEqual(self.get(OPENSKY)[0], 200)
        self.assertEqual(self.tokens_sent(), [None, None])
        self.assertEqual(len(self.feed.logins), 1)  # not retried on every poll

    def test_refused_token_falls_back_to_anonymous(self):
        self.use_account("me", SECRET)
        self.feed.refuse_tokens = True
        self.assertEqual(self.get(OPENSKY)[0], 200)
        self.assertEqual(self.tokens_sent(), ["Bearer token1", None])

    def test_rate_limit_with_an_account_is_still_429(self):
        self.use_account("me", SECRET)
        self.feed.status = 429
        self.assertEqual(self.get(OPENSKY)[0], 429)
        self.assertEqual(self.tokens_sent(), ["Bearer token1"])

    def test_secrets_stay_out_of_logs_and_answers(self):  # NFR-SEC-01
        self.use_account("me", SECRET)
        answers = str(self.get(OPENSKY))
        self.clock += 1800
        self.feed.login_status = 401
        answers += str(self.get(OPENSKY))
        self.assertIn("anonymous", self.log.getvalue())
        for secret in (SECRET, "token1"):
            self.assertNotIn(secret, self.log.getvalue() + answers)


class EnvTest(unittest.TestCase):
    """config.env reads .env; real environment variables win (Appendix D)."""

    def test_env(self):
        file = mock.Mock()
        file.read_text.return_value = '# note\nOPENSKY_CLIENT_ID = "abc=1"\r\nEMPTY=\n'
        with mock.patch.object(config, "ENV_FILE", file), mock.patch.dict("os.environ", {"FROM_SHELL": "x"}, clear=True):
            self.assertEqual([config.env(n) for n in ("OPENSKY_CLIENT_ID", "EMPTY", "MISSING", "FROM_SHELL")], ["abc=1", "", "", "x"])
            file.read_text.side_effect = FileNotFoundError
            self.assertEqual(config.env("OPENSKY_CLIENT_ID"), "")


if __name__ == "__main__":
    unittest.main()
