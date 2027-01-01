"""public.py: what server.py does differently as a public website (SRS 10.4).

server.py makes one PublicSite when PUBLIC=1. Without that, nothing here runs and the
server is the one for a single person on their own computer.

  Limiter       requests per client address, in memory (FR-PUB-05)
  PublicSite    demo data, shared feeds and reports, pages, connection slots
  client_key()  which client a request comes from (FR-PUB-02)
  read_session  the browser's random id for the command log (FR-PUB-07)

An address is only ever a key of a Limiter. It is not stored, logged or sent on.
"""

import gzip
import ipaddress
import math
import re
import sqlite3
import sys
import threading
import time
from collections import deque
from contextlib import closing

from ai import config as ai_config
from pipeline import analytics, config, db, seed_demo
from pipeline.feeds import FeedError


# --- Clients (FR-PUB-02, FR-PUB-05, FR-PUB-07) ---------------------------------------


def client_key(headers, peer):
    """The address a request counts for: the header's (first) entry, or else the connection's own."""
    first = (headers.get(config.CLIENT_IP_HEADER) or "").split(",")[0].strip()
    try:
        address = ipaddress.ip_address(first)
    except ValueError:
        return peer
    if address.version == 6:
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network((int(address), 64), strict=False))  # one visitor has a whole /64
    return str(address)


def read_session(body):
    """The session id in a request body. Raises ValueError unless it is a UUID, as crypto.randomUUID() makes."""
    session = body.get("session") if isinstance(body, dict) else None
    if not isinstance(session, str) or not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", session):
        raise ValueError("session")
    return session


class Limiter:
    """Allows each client a number of requests in any period of some length, for one or more lengths."""

    def __init__(self, what, limits):
        self.limits = limits  # ((requests, seconds), ...)
        self.rule = f"at most {' and '.join(f'{n} {what} per {self._period(s)}' for n, s in limits)}"
        self._times = {}  # client -> times of its accepted requests; the client seen longest ago is first
        self._lock = threading.Lock()

    @staticmethod
    def _period(seconds):
        return {60: "minute", 86_400: "day"}.get(seconds, f"{seconds} s")

    def wait_s(self, client):
        """0 if the client may go on, which counts as one request. Otherwise the seconds to wait."""
        now = time.monotonic()
        longest = max(seconds for _, seconds in self.limits)
        with self._lock:
            times = self._times.pop(client, None) or deque()
            self._times[client] = times  # now the last one
            while times and times[0] <= now - longest:
                times.popleft()
            # The request that must leave the period before the next one fits.
            waits = [times[-most] + seconds - now for most, seconds in self.limits if len(times) >= most]
            wait = max(waits, default=0)
            if wait > 0:
                return math.ceil(wait)
            times.append(now)
            while len(self._times) > config.CLIENTS_MAX:
                del self._times[next(iter(self._times))]
            return 0


# --- The site ---------------------------------------------------------------------------


def feed_query(source, code):
    """FR-PUB-08: the query of /api/adsblol or /api/opensky for a listed airport and the largest range."""
    airport, nm = config.AIRPORTS[code], config.PUBLIC_FEED_NM
    lat, lon = airport["lat"], airport["lon"]
    if source == "/api/adsblol":
        return f"lat={lat}&lon={lon}&dist={nm}"
    d_lat = nm / 60
    d_lon = d_lat / math.cos(math.radians(lat))
    return f"lamin={lat - d_lat}&lomin={lon - d_lon}&lamax={lat + d_lat}&lomax={lon + d_lon}"


class PublicSite:
    PAGES = {"/": "index.html", "/index.html": "index.html", "/analytics.html": "analytics.html"}

    def __init__(self):
        ai_config.daily_budget()  # a wrong number stops the start, not the first command
        self.limiters = {
            "/api/command": Limiter("commands", config.COMMAND_LIMITS),
            "/api/adsblol": Limiter("live requests", config.FEED_LIMITS),
        }
        self.limiters["/api/opensky"] = self.limiters["/api/adsblol"]  # one limit for both feeds
        self.slots = threading.BoundedSemaphore(config.CONNECTIONS_MAX)  # FR-PUB-09
        self.ready = False  # becomes true when the demo data is complete
        self._feed_locks = {(s, code): threading.Lock() for s in ("/api/adsblol", "/api/opensky") for code in config.AIRPORTS}
        self._feed_replies = {}  # (route, airport) -> (source, body, the same body compressed)
        self._feed_failures = {}  # (route, airport) -> (until, status, message)
        self._reports = {}
        self._report_lock = threading.Lock()
        self._pages = {path: self._public_page(name) for path, name in self.PAGES.items()}

    # -- Pages --

    @staticmethod
    def _public_page(name):
        """A page marked as public for js/site.js, with the address of the privacy text (FR-PUB-10).

        The font link loses its inline script, which the Content-Security-Policy forbids.
        """
        slug = config.env("RENDER_GIT_REPO_SLUG")
        known = re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", slug)
        privacy = f"https://github.com/{slug}#privacy" if known else ""
        text = (config.WEB_DIR / name).read_text(encoding="utf-8")
        for old, new in (('<html lang="en">', f'<html lang="en" data-public="{privacy}">'), (' media="print" onload="this.media=\'all\'"', "")):
            if text.count(old) != 1:
                raise RuntimeError(f"{name} no longer contains {old}")
            text = text.replace(old, new)
        return text.encode("utf-8")

    def page(self, path):
        return self._pages.get(path)

    # -- Demo data (FR-PUB-03) --

    def reset_database(self):
        """Start with an empty database. Exits rather than delete anything that public mode did not write."""
        path = config.db_path()
        if path.exists() and holds_own_data(path):
            sys.exit(f"PUBLIC=1 would delete the recorded traffic or commands in {path}.\nSet ATC_DB to another file to try public mode here.")
        for suffix in ("", "-wal", "-shm"):
            path.with_name(path.name + suffix).unlink(missing_ok=True)
        with closing(db.connect()):
            pass

    def make_demo_data(self):
        """Write the synthetic week. Commands can be logged meanwhile, because each write is short."""
        started = time.monotonic()
        end = seed_demo.last_midnight(config.AIRPORTS[config.PUBLIC_AIRPORT], time.time())
        with closing(db.connect(":memory:")) as conn:
            seed_demo.seed(conn, config.PUBLIC_AIRPORT, config.PUBLIC_DAYS, end)
            conn.execute("ATTACH ? AS site", (str(config.db_path()),))
            for table in ("snapshots", "encounters"):
                with conn:
                    conn.execute(f"INSERT INTO site.{table} SELECT * FROM main.{table}")
            for day in range(config.PUBLIC_DAYS):
                first = end - (day + 1) * seed_demo.DAY_S
                with conn:
                    conn.execute("INSERT INTO site.positions SELECT * FROM main.positions WHERE ts >= ? AND ts < ?", (first, first + seed_demo.DAY_S))
        self.ready = True
        print(f"Demo data ready after {time.monotonic() - started:.0f} s", flush=True)

    # -- Shared answers --

    def report(self, code, days, cell):
        """FR-PUB-04: each report is built once, one at a time. The data does not change."""
        if days not in config.PUBLIC_REPORT_DAYS:
            raise ValueError("days")
        key = (code, days, cell)
        with self._report_lock:
            if key not in self._reports:
                with closing(self.read_only()) as conn:
                    self._reports[key] = analytics.build_report(conn, code, days, cell)
            return self._reports[key]

    @staticmethod
    def read_only():
        conn = db.connect()
        conn.execute("PRAGMA query_only = ON")
        return conn

    def feed(self, source, given, route):
        """FR-PUB-08: the reply for one airport as (source, body, compressed body), shared by all visitors.

        given is the parsed query of the request; route is the laptop's own function with its cache.
        """
        if list(given) != ["airport"] or len(given["airport"]) != 1 or given["airport"][0] not in config.AIRPORTS:
            raise ValueError("airport")
        code = given["airport"][0]
        key = (source, code)
        with self._feed_locks[key]:  # the others wait here, and then find the reply in the cache
            until, status, message = self._feed_failures.get(key, (0, 0, ""))
            if time.monotonic() < until:
                raise FeedError(status, message)
            try:
                name, body = route(feed_query(source, code))
            except FeedError as err:
                seconds = config.ADSBLOL_CACHE_S if source == "/api/adsblol" else config.OPENSKY_CACHE_S
                self._feed_failures[key] = (time.monotonic() + seconds, err.status, str(err))
                raise
            if self._feed_replies.get(key, (None, None))[1] is not body:
                self._feed_replies[key] = (name, body, gzip.compress(body, 5))  # the host's traffic is limited
            return self._feed_replies[key]


def holds_own_data(path):
    """Is there anything in the database that public mode did not write?"""
    with closing(sqlite3.connect(path, timeout=config.DB_TIMEOUT_S)) as conn:
        tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "snapshots" in tables and conn.execute("SELECT 1 FROM snapshots WHERE synthetic = 0 LIMIT 1").fetchone():
            return True
        if "command_log" not in tables:
            return False
        columns = {row[1] for row in conn.execute("PRAGMA table_info(command_log)")}
        own = "session IS NULL" if "session" in columns else "1"
        return conn.execute(f"SELECT 1 FROM command_log WHERE {own} LIMIT 1").fetchone() is not None
