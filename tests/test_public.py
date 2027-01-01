"""tests/test_public.py: tests for the public website mode (SRS 10.4, FR-PUB-01 to 09).

Run with: python -m unittest tests.test_public

Each test starts the real server with a PublicSite on a free local port. The feeds and
Gemini are played by a local server, and every database is a temporary file. The pages
themselves (FR-PUB-10, FR-PUB-11) are checked in a browser.
"""

import contextlib
import gzip
import io
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import public
import server
from ai import config as ai_config
from ai import gemini, parser
from pipeline import config, db, feeds, seed_demo

ALICE = "11111111-2222-4333-8444-555555555555"
BOB = "99999999-2222-4333-8444-555555555555"
VISITOR = "203.0.113.7"
CLEAR = "IndiGo 6516 climb flight level 360"  # the rules read this
LOOSE = "could you get indigo 6516 up to three six zero please"  # Gemini is asked
ANSWER = {"callsign": "IGO6516", "commands": [{"type": "altitude", "verb": "climb", "altitude_ft": 36_000, "reference": "target"}], "clarification": None}


class FakeService(BaseHTTPRequestHandler):
    """Plays the feeds (GET) and Gemini (POST)."""

    def do_GET(self):
        self.server.feed_requests.append(self.path)
        time.sleep(self.server.feed_delay)
        self.answer(self.server.feed_status, b'{"ac": [], "time": 1, "states": null}')

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.server.gemini_requests += 1
        text = json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(ANSWER)}]}}]})
        self.answer(self.server.gemini_status, text.encode())

    def answer(self, status, body):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class PublicTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.database = Path(folder.name) / "public.db"
        self.set_env(PUBLIC="1", ATC_DB=str(self.database), GEMINI_API_KEY="fake-key", GEMINI_DAILY_BUDGET="", AI_ENABLED="1", RENDER_GIT_REPO_SLUG="someone/radar")
        self.fake = self.serve(ThreadingHTTPServer(("127.0.0.1", 0), FakeService))
        self.fake.feed_requests, self.fake.feed_status, self.fake.feed_delay = [], 200, 0
        self.fake.gemini_requests, self.fake.gemini_status = 0, 200
        base = f"http://127.0.0.1:{self.fake.server_port}"
        for target, name, value in [
            (config, "ADSBLOL_URL", base + "/v2"), (config, "ADSBFI_URL", base + "/v3"), (config, "OPENSKY_URL", base + "/states"), (ai_config, "GEMINI_URL", base + "/gemini"),
            (parser, "gemini", gemini.Gemini()), (server, "opensky_login", server.OpenSkyLogin("", "")),
            (server, "live_sources", feeds.LiveSources()),
        ]:
            self.patch(target, name, value)
        server._cache.clear()
        self.log = io.StringIO()
        redirect = contextlib.redirect_stderr(self.log)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.start_site()

    def set_env(self, **values):
        # A value of "" counts as not set, but would then be looked up in the developer's .env.
        self.patch(config, "ENV_FILE", Path("no such file"))
        patcher = mock.patch.dict(os.environ, values)
        patcher.start()
        self.addCleanup(patcher.stop)

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def serve(self, httpd):
        threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return httpd

    def start_site(self):
        self.site = public.PublicSite()
        self.site.reset_database()
        self.api = self.serve(server.RadarServer(("127.0.0.1", 0), server.RadarHandler, self.site))

    def set_clock(self):
        """A clock for the limits that moves only when a test says so."""
        self.clock = 1000.0
        self.patch(public.time, "monotonic", lambda: self.clock)

    def fetch(self, path, payload=None, client=VISITOR, **headers):
        """Return (status, body, headers)."""
        data = None if payload is None else json.dumps(payload).encode()
        if data:
            headers["Content-Type"] = "application/json"
        if client:
            headers["CF-Connecting-IP"] = client
        try:
            response = urlopen(Request(f"http://127.0.0.1:{self.api.server_port}{path}", data=data, headers=headers), timeout=20)
        except HTTPError as err:
            response = err
        with response:
            return response.status, response.read(), response.headers

    def json(self, *args, **options):
        status, body, _ = self.fetch(*args, **options)
        return status, json.loads(body)

    def command(self, text=CLEAR, session=ALICE, client=VISITOR):
        aircraft = [{"cs": "IGO6516", "alt": 24_000, "tAlt": 24_000, "hdg": 90, "tHdg": 90, "gs": 420, "type": "A20N"}]
        context = {"mode": "sim", "airport": "VIDP", "selected": None, "aircraft": aircraft}
        return self.json("/api/command", {"text": text, "context": context, "session": session}, client=client)

    def rows(self):
        with contextlib.closing(db.connect()) as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM command_log ORDER BY id")]

    # --- Rate limits (FR-PUB-02, FR-PUB-05) ---

    def test_ten_commands_per_minute(self):
        self.set_clock()
        for _ in range(10):
            self.assertEqual(self.command()[0], 200)
            self.clock += 1
        status, body = self.command()
        self.assertEqual((status, body), (429, {"error": "Too many requests: at most 10 commands per minute and 100 commands per day. Try again in 50 s."}))
        self.assertEqual(len(self.rows()), 10)  # a refused command is not parsed or logged
        self.assertEqual(self.command(client="203.0.113.8")[0], 200)  # others are not affected
        self.clock += 50
        self.assertEqual(self.command()[0], 200)
        self.assertEqual(self.command()[0], 429)  # only the first of the ten has left the minute

    def test_retry_after_header(self):
        self.set_clock()
        for _ in range(20):
            self.fetch("/api/adsblol?airport=EGLL")
        status, _, headers = self.fetch("/api/adsblol?airport=EGLL")
        self.assertEqual((status, headers["Retry-After"]), (429, "60"))

    def test_hundred_commands_per_day(self):
        self.set_clock()
        limiter = self.site.limiters["/api/command"]
        for _ in range(100):
            self.assertEqual(limiter.wait_s("a"), 0)
            self.clock += 10
        self.assertEqual(limiter.wait_s("a"), 86_400 - 1000)
        self.assertEqual(limiter.wait_s("b"), 0)
        self.clock += 86_400 - 1000
        self.assertEqual(limiter.wait_s("a"), 0)

    def test_twenty_live_requests_per_minute_for_both_feeds_together(self):
        self.set_clock()
        for i in range(20):
            self.assertEqual(self.fetch(f"/api/{('adsblol', 'opensky')[i % 2]}?airport=EGLL")[0], 200)
        status, body = self.json("/api/opensky?airport=EGLL")
        self.assertEqual((status, body["error"]), (429, "Too many requests: at most 20 live requests per minute. Try again in 60 s."))
        self.assertEqual(self.command()[0], 200)  # a separate limit

    def test_the_client_address(self):
        key = lambda value: public.client_key({} if value is None else {"CF-Connecting-IP": value}, "10.0.0.1")
        self.assertEqual(key("203.0.113.7"), "203.0.113.7")
        self.assertEqual(key(" 203.0.113.7 "), "203.0.113.7")
        self.assertEqual(key("::ffff:203.0.113.7"), "203.0.113.7")
        self.assertEqual(key("2001:db8:1:2:3::4"), key("2001:db8:1:2:ffff::1"))  # one /64, one visitor
        self.assertNotEqual(key("2001:db8:1:2::1"), key("2001:db8:1:3::1"))
        for wrong in (None, "", "unknown", "203.0.113.7:80", "<script>", "x" * 10_000):
            self.assertEqual(key(wrong), "10.0.0.1")

    def test_a_forged_forwarded_address_does_not_avoid_the_limit(self):
        self.set_clock()
        ask = lambda i: self.fetch("/api/adsblol?airport=EGLL", **{"X-Forwarded-For": f"198.51.100.{i}"})[0]
        self.assertEqual([ask(i) for i in range(21)], [200] * 20 + [429])

    def test_made_up_addresses_do_not_fill_the_memory(self):
        self.patch(config, "CLIENTS_MAX", 50)
        limiter = public.Limiter("requests", ((2, 60),))
        for i in range(500):
            limiter.wait_s(str(i))
        self.assertEqual(len(limiter._times), 50)

    # --- Gemini budget (FR-PUB-06) ---

    def test_budget_counts_requests_and_then_the_rules_answer(self):
        self.set_env(GEMINI_DAILY_BUDGET="2")
        for _ in range(2):
            self.assertEqual(self.command(LOOSE)[1]["source"], "gemini")
        self.assertIs(self.json("/api/ai/status")[1]["daily_limit_reached"], True)
        status, body = self.command(LOOSE)
        self.assertEqual((status, body["source"], body["fallback_reason"], body["model"]), (200, "rules", "daily_limit", None))
        self.assertEqual(self.fake.gemini_requests, 2)
        self.assertEqual(self.rows()[-1]["fallback_reason"], "daily_limit")
        self.assertEqual(self.command(CLEAR)[1]["status"], "ok")  # the rules still work

    def test_retries_count_too(self):
        self.set_env(GEMINI_DAILY_BUDGET="3")
        self.patch(ai_config, "RETRY_DELAY_S", 0)
        self.fake.gemini_status = 503
        self.assertEqual(self.command(LOOSE)[1]["fallback_reason"], "error")  # asked twice
        self.assertEqual(self.command(LOOSE)[1]["fallback_reason"], "daily_limit")  # its retry had no budget left
        self.assertEqual(self.fake.gemini_requests, 3)

    def test_budget_starts_again_each_day(self):
        self.set_env(GEMINI_DAILY_BUDGET="1")
        now = 1_800_000_000 // 86_400 * 86_400 + 7 * 3_600  # 07:00 UTC: one hour before the day changes
        with mock.patch.object(gemini.time, "time", lambda: now):
            client = gemini.Gemini()
            client._count_request()
            self.assertTrue(client.budget_used_up())
        with mock.patch.object(gemini.time, "time", lambda: now + 3_599):
            self.assertTrue(client.budget_used_up())
        with mock.patch.object(gemini.time, "time", lambda: now + 3_600):
            self.assertFalse(client.budget_used_up())

    def test_ai_can_be_switched_off(self):
        self.set_env(AI_ENABLED="0")
        self.assertEqual(self.command(LOOSE)[1]["fallback_reason"], "daily_limit")
        self.assertEqual(self.fake.gemini_requests, 0)

    def test_budget_setting(self):
        self.assertEqual(ai_config.daily_budget(), 400)
        self.set_env(GEMINI_DAILY_BUDGET="many")
        self.assertRaises(ValueError, public.PublicSite)  # the start fails, not the first command

    # --- Live proxy (FR-PUB-08) ---

    def test_only_listed_airports(self):
        bad = ["", "?airport=", "?airport=XXXX", "?airport=egll", "?airport=EGLL&airport=KJFK", "?airport=EGLL&lat=1", "?lat=51&lon=0&dist=60",
               "?lamin=50&lomin=-1&lamax=52&lomax=1", "?airport=EGLL/../x"]
        for i, query in enumerate(bad):
            for feed in ("adsblol", "opensky"):
                with self.subTest(feed + query):
                    self.assertEqual(self.json(f"/api/{feed}{query}", client=f"203.0.113.{i}"), (400, {"error": "bad parameters"}))
        self.assertEqual(self.fake.feed_requests, [])

    def test_every_airport_is_asked_for_the_largest_range(self):
        for code in config.AIRPORTS:
            self.assertEqual(self.fetch(f"/api/adsblol?airport={code}", client=None)[0], 200)
        self.assertEqual(self.fake.feed_requests[0], "/v2/lat/28.5665/lon/77.1031/dist/158")
        self.assertEqual(len(self.fake.feed_requests), len(config.AIRPORTS))
        self.assertEqual(self.fetch("/api/opensky?airport=EGLL")[0], 200)
        self.assertTrue(self.fake.feed_requests[-1].startswith("/states?lamin=48.8367&lomin=-4.68"))

    def test_visitors_share_one_request(self):
        self.fake.feed_delay = 0.3
        answers = []
        ask = lambda i: answers.append(self.fetch("/api/adsblol?airport=EGLL", client=f"203.0.113.{i}")[0])
        threads = [threading.Thread(target=ask, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((answers, len(self.fake.feed_requests)), ([200] * 12, 1))

    def test_a_failure_is_shared_for_a_moment(self):
        self.set_clock()
        self.fake.feed_status = 429
        for _ in range(3):
            self.assertEqual(self.fetch("/api/adsblol?airport=EGLL")[0], 429)
        self.assertEqual(len(self.fake.feed_requests), 2)  # adsb.lol, then adsb.fi (FR-LIV-11)
        self.clock += config.ADSB_REST_S[0]
        self.fake.feed_status = 200
        self.assertEqual(self.fetch("/api/adsblol?airport=EGLL")[0], 200)

    def test_live_replies_are_compressed_on_request(self):
        plain = self.fetch("/api/adsblol?airport=EGLL")[1]
        _, body, headers = self.fetch("/api/adsblol?airport=EGLL", **{"Accept-Encoding": "gzip, br"})
        self.assertEqual((headers["Content-Encoding"], gzip.decompress(body)), ("gzip", plain))
        self.assertEqual(headers["X-Feed-Source"], "adsblol")

    def test_the_recorded_sample_is_served(self):
        # FR-LIV-12: as a file, without Content-Encoding, because replay.js unpacks it itself.
        status, body, headers = self.fetch("/data/recorded-egll.json.gz")
        self.assertEqual((status, body[:2], headers["Content-Encoding"]), (200, b"\x1f\x8b", None))

    # --- Privacy (FR-PUB-07) ---

    def test_no_address_is_stored_or_logged(self):
        self.command()
        self.command("x", client="2001:db8::77")
        self.fetch("/api/adsblol?airport=EGLL")
        self.fetch("/nothing-here")
        self.assertEqual([r["session"] for r in self.rows()], [ALICE, ALICE])
        with contextlib.closing(sqlite3.connect(self.database)) as conn:
            content = "\n".join(conn.iterdump())
        for text in (content, self.log.getvalue()):
            for address in (VISITOR, "2001:db8", "127.0.0.1"):
                self.assertNotIn(address, text)
        self.assertIn("POST /api/command", self.log.getvalue())  # requests are logged, without the address

    def test_a_session_is_needed(self):
        for i, wrong in enumerate([None, "", 5, "me@example.com", ALICE + "\n", ALICE.upper() + "0", VISITOR]):
            with self.subTest(wrong):
                self.assertEqual(self.command(session=wrong, client=f"203.0.113.{i}"), (400, {"error": "bad parameters"}))
        self.assertEqual(self.rows(), [])

    def test_outcome_needs_the_same_session(self):
        command_id = self.command()[1]["id"]
        outcome = {"id": command_id, "executed": True, "safety_warning": False}
        self.assertEqual(self.json("/api/command/outcome", {**outcome, "session": BOB})[0], 400)
        self.assertEqual(self.json("/api/command/outcome", outcome)[0], 400)
        self.assertEqual(self.rows()[0]["executed"], 0)
        self.assertEqual(self.json("/api/command/outcome", {**outcome, "session": ALICE})[0], 200)
        self.assertEqual(self.rows()[0]["executed"], 1)

    # --- Headers and connections (FR-PUB-09) ---

    def test_security_headers_on_every_answer(self):
        for path in ("/", "/js/app.js", "/api/health", "/nothing-here", "/api/adsblol", "/api/analytics/airports"):
            with self.subTest(path):
                headers = self.fetch(path)[2]
                self.assertIn("script-src 'self';", headers["Content-Security-Policy"])
                self.assertEqual((headers["X-Content-Type-Options"], headers["Referrer-Policy"]), ("nosniff", "no-referrer"))

    def test_pages_fit_the_policy(self):
        for path in ("/", "/index.html", "/analytics.html"):
            page = self.fetch(path)[1].decode()
            self.assertIn('data-public="https://github.com/someone/radar#privacy"', page)
            self.assertNotRegex(page, r"\son\w+=|\sstyle=|<script>")
        self.set_env(RENDER_GIT_REPO_SLUG='x"><script>')
        self.assertIn(b'data-public=""', public.PublicSite().page("/"))

    def test_a_silent_connection_is_closed(self):
        self.patch(config, "SOCKET_TIMEOUT_S", 0.2)
        with socket.create_connection(self.api.server_address, timeout=5) as client:
            client.sendall(b"POST /api/command HTTP/1.0\r\nContent-Length: 100\r\nContent-Type: application/json\r\n\r\n{")
            self.assertEqual(client.recv(1000), b"")

    def test_connection_cap(self):
        self.patch(config, "CONNECTIONS_MAX", 3)
        self.start_site()
        silent = [socket.create_connection(self.api.server_address, timeout=5) for _ in range(3)]
        for client in silent:
            self.addCleanup(client.close)
        with socket.create_connection(self.api.server_address, timeout=5) as client:
            self.assertTrue(client.recv(1000).startswith(b"HTTP/1.0 503"))
        for client in silent:
            client.close()
        deadline = time.time() + 5
        while self.site.slots._value < 3 and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.json("/api/health"), (200, {"ok": True}))  # the slots are free again

    # --- Demo data and analytics (FR-PUB-03, FR-PUB-04) ---

    def test_analytics_wait_for_the_demo_data(self):
        status, body = self.json("/api/analytics/report?airport=VIDP&days=7&cell=5")
        self.assertEqual((status, body), (503, {"error": "The demo data is being prepared. Try again in a minute."}))
        self.assertEqual(self.json("/api/health")[0], 200)

        self.patch(config, "PUBLIC_DAYS", 2)
        self.command()
        with contextlib.redirect_stdout(io.StringIO()):
            self.site.make_demo_data()
        (airport,) = self.json("/api/analytics/airports")[1]
        self.assertEqual((airport["code"], airport["snapshots"], bool(airport["synthetic"])), ("VIDP", 2 * 2880, True))
        self.assertEqual(len(self.rows()), 1)  # the command given meanwhile is still there

        # The same as what the laptop's command writes.
        with contextlib.closing(db.connect(":memory:")) as conn, contextlib.closing(db.connect()) as site:
            seed_demo.seed(conn, "VIDP", 2, seed_demo.last_midnight(config.AIRPORTS["VIDP"], time.time()))
            for table in ("snapshots", "positions", "encounters"):
                count = f"SELECT COUNT(*), SUM(ts) FROM {table}" if table != "encounters" else "SELECT COUNT(*), SUM(first_ts) FROM encounters"
                self.assertEqual(tuple(site.execute(count).fetchone()), tuple(conn.execute(count).fetchone()))

        query = "/api/analytics/report?airport=VIDP&days={}&cell=5"
        with mock.patch.object(public.analytics, "build_report", wraps=public.analytics.build_report) as build:
            reports = [self.fetch(query.format(7))[:2] for _ in range(3)]
            self.assertEqual(self.fetch(query.format(7).replace("report", "export") + "&table=hotspots")[0], 200)
        self.assertEqual((reports[0][0], build.call_count), (200, 1))
        self.assertEqual(self.json(query.format(8))[0], 400)  # only the periods on the dashboard

    def test_analytics_cannot_write(self):
        with contextlib.closing(self.site.read_only()) as conn:
            self.assertRaises(sqlite3.OperationalError, conn.execute, "DELETE FROM command_log")

    def test_restart_clears_public_data_only(self):
        self.command()
        self.site.reset_database()
        self.assertEqual(self.rows(), [])
        with contextlib.closing(db.connect()) as conn, conn:
            conn.execute("INSERT INTO command_log (ts, text, source, status) VALUES (1, 'mine', 'rules', 'ok')")
        with self.assertRaises(SystemExit):
            self.site.reset_database()
        self.assertEqual(self.rows()[0]["text"], "mine")

    def test_recordings_are_never_deleted(self):
        with contextlib.closing(db.connect()) as conn, conn:
            conn.execute("INSERT INTO snapshots (airport, source, ts, raw_count, kept_count) VALUES ('EGLL', 'adsblol', 1, 1, 1)")
        self.assertRaises(SystemExit, self.site.reset_database)

    def test_database_from_before_the_session_column(self):
        self.database.unlink()
        old = re.sub(r",\n  session TEXT .*", "", db.SCHEMA)
        self.assertNotIn("session", old)
        with contextlib.closing(sqlite3.connect(self.database)) as conn, conn:
            conn.executescript(old)
            db.save_command(conn, dict.fromkeys((*db.COMMAND_COLUMNS, "session")) | {"ts": 1, "text": "mine", "source": "rules", "status": "ok"})
            self.assertTrue(db.save_outcome(conn, 1, True, False))  # laptop mode still works with it
        self.assertRaises(SystemExit, self.site.reset_database)

    # --- Starting (FR-PUB-01, FR-PUB-04) ---

    def run_server(self, *args, **env):
        command = [sys.executable, "-u", "server.py", *args]
        full = {**os.environ, "GEMINI_API_KEY": "", **env}
        return subprocess.Popen(command, cwd=config.ROOT_DIR, env=full, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def test_port_and_address_from_the_environment(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        process = self.run_server(PORT=str(port), ATC_DB=str(self.database.with_name("started.db")))
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        self.assertIn(f"http://0.0.0.0:{port} ", process.stdout.readline())
        with urlopen(f"http://127.0.0.1:{port}/api/health", timeout=10) as response:
            self.assertEqual(json.loads(response.read()), {"ok": True})

    def test_recording_is_refused(self):
        process = self.run_server("--collect", "EGLL")
        output = process.communicate(timeout=20)[0]
        self.assertEqual(process.returncode, 2)
        self.assertIn("--collect is not available", output)

    def test_laptop_mode_has_none_of_this(self):
        for value in ("", "0"):
            self.set_env(PUBLIC=value, GEMINI_DAILY_BUDGET="1", AI_ENABLED="0")
            self.assertFalse(config.public())
            self.assertIsNone(ai_config.daily_budget())
        self.api = self.serve(server.RadarServer(("127.0.0.1", 0), server.RadarHandler))
        status, page, headers = self.fetch("/")
        self.assertEqual(page, (config.WEB_DIR / "index.html").read_bytes())
        self.assertIsNone(headers["Content-Security-Policy"])
        self.assertEqual([self.command(LOOSE)[0] for _ in range(12)], [200] * 12)
        self.assertEqual({r["session"] for r in self.rows()}, {None})
        self.assertNotIn("daily_limit_reached", self.json("/api/ai/status")[1])
        self.assertEqual(self.json("/api/adsblol?airport=EGLL")[0], 400)
        self.assertEqual(self.json("/api/adsblol?lat=51&lon=0&dist=60")[0], 200)
        self.assertIn("127.0.0.1 - - [", self.log.getvalue())


if __name__ == "__main__":
    unittest.main()
