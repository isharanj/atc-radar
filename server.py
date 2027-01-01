"""server.py: the local web server for the ATC radar.

Serves the files in web/ and the JSON API on http://127.0.0.1:8000.
Run it from any folder with: python server.py

Phase 0 provides static files and GET /api/health. Later phases add the live
data proxy, analytics API, command API and collector thread (SRS 10.2).

Uses only the Python standard library (C-02).
"""

import json
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from pipeline import config  # NFR-MNT-02: address and paths come from config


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
        if urlsplit(self.path).path == "/api/health":
            self.send_json({"ok": True})  # SRS 10.2; live.js relies on it (FR-LIV-02)
        else:
            super().do_GET()  # SRS 10.2: unknown routes fall through to static files

    def send_json(self, payload, status=200):
        """Send payload as JSON that is never cached (SRS section 10)."""
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def list_directory(self, path):
        """Return 404 instead of listing a folder's contents."""
        self.send_error(404, "File not found")
        return None


class RadarServer(ThreadingHTTPServer):
    # On Windows, address reuse lets a second server silently share the port.
    allow_reuse_address = os.name != "nt"


def main():
    try:
        server = RadarServer((config.HOST, config.PORT), RadarHandler)
    except OSError as err:
        sys.exit(f"Cannot listen on {config.HOST}:{config.PORT}: {err}")
    with server:
        print(f"ATC radar running at http://{config.HOST}:{config.PORT} (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("Stopped.")


if __name__ == "__main__":
    main()
