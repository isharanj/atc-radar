"""server.py: the local web server for the ATC radar.

Serves the files in web/ and the JSON API on http://127.0.0.1:8000.
Run it from any folder with: python server.py [--collect EGLL,OMDB]

Routes so far (SRS 10.2): static files, GET /api/health, and the live data
proxy GET /api/adsblol and GET /api/opensky. The proxy exists because the feeds
do not let a browser page call them directly. --collect also records traffic in
a background thread, reported at GET /api/collector. GET /api/analytics/airports,
/report and /export serve the recorded history. POST /api/command parses a
controller instruction, POST /api/command/outcome records what became of it, and
GET /api/ai/status describes the parser.

Uses only the Python standard library (C-02).
"""

import argparse
import json
import os
import sqlite3
import sys
import threading
import time
from contextlib import closing
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit

from ai import config as ai_config
from ai import parser as ai_parser
from pipeline import analytics, config, db  # NFR-MNT-02: address and paths come from config
from pipeline.collector import Collector, airport_codes, interval_seconds
from pipeline.feeds import FeedError, adsblol_url, request_json


# --- Live data proxy (FR-LIV-02, SRS 10.2) -----------------------------------


class OpenSkyLogin:
    """FR-LIV-10: optional OAuth2 client-credentials login for OpenSky."""

    def __init__(self, client_id, client_secret):
        self._form = {"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret}
        self._enabled = bool(client_id and client_secret)
        self._lock = threading.Lock()
        self._token = None
        self._renew_at = 0.0  # also the earliest retry after a failed login

    def token(self):
        """A valid token, or None to use anonymous access."""
        if not self._enabled:
            return None
        with self._lock:
            if time.monotonic() >= self._renew_at:
                self._log_in()
            return self._token

    def _log_in(self):
        try:
            body = request_json(
                config.OPENSKY_TOKEN_URL, timeout=config.TOKEN_TIMEOUT_S, data=urlencode(self._form).encode("ascii")
            )
            reply = json.loads(body)
            self._token = reply["access_token"]
            self._renew_at = time.monotonic() + reply["expires_in"] - config.TOKEN_SPARE_S
        except (FeedError, KeyError, TypeError):
            self._give_up()

    def reject(self, token):
        """OpenSky refused this token: use anonymous access for a while."""
        with self._lock:
            if token == self._token:
                self._give_up()

    def _give_up(self):
        self._token = None
        self._renew_at = time.monotonic() + config.TOKEN_RETRY_S
        # Never print the reply or the credentials (NFR-SEC-01).
        print("OpenSky login failed; using anonymous access.", file=sys.stderr, flush=True)


opensky_login = OpenSkyLogin(config.env("OPENSKY_CLIENT_ID"), config.env("OPENSKY_CLIENT_SECRET"))

_cache = {}  # url -> (expiry on the monotonic clock, body)
_cache_lock = threading.Lock()


def cached(url, seconds, fetch):
    """The stored body for url while it is fresh, otherwise fetch(url). Errors are not stored."""
    with _cache_lock:
        expiry, body = _cache.get(url, (0, None))
    if time.monotonic() < expiry:
        return body
    body = fetch(url)
    now = time.monotonic()
    with _cache_lock:
        for old in [key for key, (expiry, _) in _cache.items() if expiry <= now]:
            del _cache[old]
        _cache[url] = (now + seconds, body)
    return body


def read_numbers(query, limits):
    """Read one number per name in limits, {name: (lowest, highest)} (NFR-SEC-04).

    Raises ValueError if any is missing, repeated, not a number or out of range.
    """
    given = parse_qs(query)
    numbers = []
    for name, (low, high) in limits.items():
        (text,) = given.get(name, ())
        number = float(text)
        if not low <= number <= high:  # also false for nan
            raise ValueError(name)
        numbers.append(number)
    return numbers


LAT = (-90, 90)
LON = (-180, 180)


def get_adsblol(query):
    """GET /api/adsblol (FR-LIV-01): aircraft within dist NM of a point."""
    lat, lon, dist = read_numbers(query, {"lat": LAT, "lon": LON, "dist": config.ADSBLOL_RADIUS_NM})
    url = adsblol_url(lat, lon, dist)
    return cached(url, config.ADSBLOL_CACHE_S, lambda u: request_json(u, timeout=config.FEED_TIMEOUT_S))


def get_opensky(query):
    """GET /api/opensky (FR-LIV-01): aircraft inside a latitude/longitude box."""
    box = {"lamin": LAT, "lomin": LON, "lamax": LAT, "lomax": LON}
    lamin, lomin, lamax, lomax = numbers = read_numbers(query, box)
    if lamin >= lamax or lomin >= lomax:
        raise ValueError("empty box")
    url = config.OPENSKY_URL + "?" + urlencode({name: f"{n:.4f}" for name, n in zip(box, numbers)})
    return cached(url, config.OPENSKY_CACHE_S, fetch_opensky)


def fetch_opensky(url):
    """Use the account if there is one, else anonymous access (FR-LIV-10)."""
    token = opensky_login.token()
    try:
        return request_json(url, timeout=config.FEED_TIMEOUT_S, token=token)
    except FeedError as err:
        refused = isinstance(err.__cause__, HTTPError) and err.__cause__.code in (401, 403)
        if not (token and refused):
            raise
    opensky_login.reject(token)
    return request_json(url, timeout=config.FEED_TIMEOUT_S)


FEED_ROUTES = {"/api/adsblol": get_adsblol, "/api/opensky": get_opensky}


# --- Analytics (FR-ANA-06, FR-ANA-07, SRS 10.2) ---------------------------------


def read_report(query):
    """The report for airport, days and cell. Raises ValueError if one is missing or wrong."""
    given = parse_qs(query)
    (code,), (days,), (cell,) = (given.get(name, ()) for name in ("airport", "days", "cell"))
    days, cell = int(days), int(cell)
    if code not in config.AIRPORTS or not 0 <= days <= config.REPORT_DAYS_MAX or cell not in config.REPORT_CELLS_NM:
        raise ValueError("report options")
    with closing(db.connect()) as conn:
        return analytics.build_report(conn, code, days, cell)


def get_airports(query):
    """GET /api/analytics/airports"""
    with closing(db.connect()) as conn:
        return {"body": json.dumps(analytics.airports_with_data(conn))}


def get_report(query):
    """GET /api/analytics/report"""
    return {"body": json.dumps(read_report(query))}


def get_export(query):
    """GET /api/analytics/export: one report table as a CSV download."""
    (table,) = parse_qs(query).get("table", ())
    if table not in analytics.REPORT_TABLES:
        raise ValueError("table")
    report = read_report(query)
    return {"body": analytics.to_csv(report["tables"][table]), "filename": analytics.csv_name(report, table)}


ANALYTICS_ROUTES = {
    "/api/analytics/airports": get_airports,
    "/api/analytics/report": get_report,
    "/api/analytics/export": get_export,
}

# --- Commands (FR-AI-03, FR-AI-17, SRS 10.2) --------------------------------------


def post_command(body):
    """POST /api/command"""
    return ai_parser.handle(*ai_parser.read_request(body))


def post_outcome(body):
    """POST /api/command/outcome"""
    ai_parser.record_outcome(body)
    return {"ok": True}


COMMAND_ROUTES = {"/api/command": post_command, "/api/command/outcome": post_outcome}

collector = Collector([])  # idle; main() replaces it when --collect is given (FR-PIP-08)


# --- HTTP server --------------------------------------------------------------


class RadarHandler(SimpleHTTPRequestHandler):
    """Answers API routes; everything else is a static file from web/."""

    # Set explicitly because Windows can map .js to text/plain in the registry,
    # and browsers then refuse to run module scripts.
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8",
        ".json": "application/json",
    }

    def __init__(self, *args, **kwargs):
        # C-04: only web/ is served, so .env, data/ and the source code are
        # never reachable from the browser.
        super().__init__(*args, directory=str(config.WEB_DIR), **kwargs)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/api/health":
            self.send_json({"ok": True})  # SRS 10.2; live.js relies on it (FR-LIV-02)
        elif url.path == "/api/collector":
            self.send_json(collector.status())  # FR-PIP-08
        elif url.path == "/api/ai/status":
            self.answer(ai_parser.status)  # FR-AI-17
        elif url.path in FEED_ROUTES:
            self.send_feed(FEED_ROUTES[url.path], url.query)
        elif url.path in ANALYTICS_ROUTES:
            self.send_analytics(ANALYTICS_ROUTES[url.path], url.query)
        else:
            super().do_GET()  # SRS 10.2: unknown routes fall through to static files

    def do_POST(self):
        route = COMMAND_ROUTES.get(urlsplit(self.path).path)
        if route:
            self.answer(lambda: route(self.read_json()))
        else:
            # Closing with the body unread makes Windows reset the connection, which can overtake the answer.
            length = self.headers.get("Content-Length", "")
            if length.isdecimal():
                self.rfile.read(min(int(length), ai_config.BODY_DISCARD_BYTES))
            self.send_json({"error": "not found"}, 404)

    def read_json(self):
        """The request body as JSON. Raises ValueError if it is too big or wrong (NFR-SEC-04)."""
        length = int(self.headers.get("Content-Length", ""))
        if not 0 <= length <= ai_config.BODY_MAX_BYTES:
            self.rfile.read(max(0, min(length, ai_config.BODY_DISCARD_BYTES)))
            raise ValueError("body size")
        body = self.rfile.read(length)
        # A page from another website cannot send this type without permission, which is never given.
        if self.headers.get_content_type() != "application/json":
            raise ValueError("content type")
        try:
            return json.loads(body)
        except RecursionError as err:
            raise ValueError("nested too deeply") from err

    def answer(self, route):
        """Send what route() returns as JSON, or an error."""
        try:
            payload = route()
        except ValueError:
            self.send_json({"error": "bad parameters"}, 400)  # SRS 10.2
        except sqlite3.Error as err:
            self.log_error("database error: %s", err)
            self.send_json({"error": "database error"}, 500)
        else:
            self.send_json(payload)

    def send_feed(self, route, query):
        """Answer with the feed's own JSON, or an error the browser can explain."""
        try:
            body = route(query)
        except ValueError:
            self.send_json({"error": "bad parameters"}, 400)  # SRS 10.2
        except FeedError as err:
            self.send_json({"error": str(err)}, err.status)
        else:
            self.send_body(body)

    def send_analytics(self, route, query):
        try:
            answer = route(query)
        except ValueError:
            self.send_json({"error": "bad parameters"}, 400)  # SRS 10.2
        except sqlite3.Error as err:
            self.log_error("database error: %s", err)
            self.send_json({"error": "database error"}, 500)
        else:
            self.send_body(answer["body"].encode("utf-8"), filename=answer.get("filename"))

    def send_json(self, payload, status=200):
        self.send_body(json.dumps(payload).encode("utf-8"), status)

    def send_body(self, body, status=200, filename=None):
        """Send JSON bytes, or a CSV download when filename is given. Never cached (SRS section 10)."""
        self.send_response(status)
        self.send_header("Content-Type", "text/csv; charset=utf-8" if filename else "application/json")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        try:
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:
            self.close_connection = True  # the browser stopped waiting, e.g. after a source change

    def list_directory(self, path):
        """Return 404 instead of listing a folder's contents."""
        self.send_error(404, "File not found")
        return None


class RadarServer(ThreadingHTTPServer):
    # On Windows, address reuse lets a second server silently share the port.
    allow_reuse_address = os.name != "nt"
    request_queue_size = config.CONNECTION_QUEUE


def main():
    global collector
    parser = argparse.ArgumentParser(description="ATC radar web server")
    parser.add_argument("--collect", type=airport_codes, metavar="CODES", help="record these airports, e.g. EGLL,OMDB")
    parser.add_argument("--interval", type=interval_seconds, default=config.COLLECT_INTERVAL_S, help="seconds between recordings")
    args = parser.parse_args()
    try:
        server = RadarServer((config.HOST, config.PORT), RadarHandler)
    except OSError as err:
        sys.exit(f"Cannot listen on {config.HOST}:{config.PORT}: {err}")
    with server:
        print(f"ATC radar running at http://{config.HOST}:{config.PORT} (Ctrl+C to stop)", flush=True)
        if args.collect:  # FR-PIP-01
            collector = Collector(args.collect, interval_s=args.interval)
            collector.start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("Stopped.")
        finally:
            collector.stop()


if __name__ == "__main__":
    main()
