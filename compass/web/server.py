"""The HTTP side of the web app: static files from a fixed list, the JSON API, and
security headers on every response. Standard library only (ThreadingHTTPServer)."""
import json
import os
import sys
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import MAX_BODY

STATIC = Path(__file__).parent / "static"
FILES = {
    "/": ("index.html", "text/html; charset=utf-8", "no-cache"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8", "no-cache"),
    "/map.js": ("map.js", "text/javascript; charset=utf-8", "no-cache"),
    "/style.css": ("style.css", "text/css; charset=utf-8", "no-cache"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml", "public, max-age=604800"),
    "/streets.svg": ("streets.svg", "image/svg+xml", "public, max-age=604800"),
}
for _name in ("atkinson-hyperlegible-next-latin-400-normal.woff2",
              "atkinson-hyperlegible-next-latin-600-normal.woff2",
              "atkinson-hyperlegible-next-latin-700-normal.woff2",
              "atkinson-hyperlegible-mono-latin-400-normal.woff2",
              "atkinson-hyperlegible-mono-latin-600-normal.woff2"):
    FILES[f"/fonts/{_name}"] = (f"fonts/{_name}", "font/woff2", "public, max-age=604800")


def security_headers(frame_ancestors="'self'"):
    return {
        "Content-Security-Policy": (
            "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'self'; "
            f"object-src 'none'; frame-ancestors {frame_ancestors}"),
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "geolocation=(self), camera=(), microphone=(), payment=()",
        "Cross-Origin-Opener-Policy": "same-origin",
    }


def make_handler(app, trust_proxy=False, frame_ancestors="'self'", quiet=False):
    headers = security_headers(frame_ancestors)

    class Handler(BaseHTTPRequestHandler):
        def version_string(self):
            return "Compass"            # no Python or library versions to visitors

        def _send(self, status, body, content_type, cache="no-store"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, data):
            self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _visitor(self):
            # Render's proxy sets this header itself. X-Forwarded-For can start with
            # whatever the visitor sent, so it would let them dodge the limits.
            if trust_proxy and self.headers.get("CF-Connecting-IP", "").strip():
                return self.headers["CF-Connecting-IP"].strip()[:64]
            return self.client_address[0]

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/api/places":
                query = urllib.parse.parse_qs(self.path.partition("?")[2]).get("q", [""])[0]
                reply = app.places(self._visitor(), query)
                return self._json(reply.status, reply.body)
            if path == "/api/network":
                reply = app.network()
                return self._json(reply.status, reply.body)
            if path in ("/api/health", "/api/lines"):
                reply = app.health() if path == "/api/health" else app.lines()
                return self._json(reply.status, reply.body)
            entry = FILES.get(path)
            if entry is None:
                return self._json(404, {"error": "Not found."})
            name, content_type, cache = entry
            self._send(200, (STATIC / name).read_bytes(), content_type, cache)

        do_HEAD = do_GET

        def do_POST(self):
            route = self.path.split("?", 1)[0]
            if route not in ("/api/ask", "/api/explore", "/api/dayout"):
                return self._json(404, {"error": "Not found."})
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._json(415, {"error": "Send JSON."})
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self._json(411, {"error": "Missing length."})
            if length < 0 or length > MAX_BODY:
                return self._json(413, {"error": "That request is too big."})
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return self._json(400, {"error": "That isn't valid JSON."})
            try:
                handler = {"/api/ask": app.ask, "/api/explore": app.explore,
                           "/api/dayout": app.dayout}[route]
                reply = handler(self._visitor(), payload)
            except Exception:                         # never show internals to visitors
                traceback.print_exc(limit=5, file=sys.stderr)
                return self._json(500, {"error": "Something went wrong on our side. "
                                                 "Please try again."})
            self._json(reply.status, reply.body)

        def do_PUT(self):
            self._json(405, {"error": "Not allowed."})

        do_DELETE = do_PATCH = do_PUT

        def log_message(self, fmt, *args):
            # Method, path and status only: no visitor addresses, no questions. Render
            # checks /api/health every few seconds; those lines would bury everything else.
            if not quiet and args and isinstance(args[0], str) \
                    and " /api/health" not in args[0]:
                sys.stderr.write(f"{args[0].split(' HTTP')[0]} -> {args[1] if len(args) > 1 else ''}\n")

    return Handler


def serve(app, host="127.0.0.1", port=8000, trust_proxy=None, frame_ancestors=None,
          quiet=False):
    trust_proxy = (os.environ.get("COMPASS_TRUST_PROXY") == "1") if trust_proxy is None \
        else trust_proxy
    frame_ancestors = frame_ancestors or os.environ.get("COMPASS_FRAME_ANCESTORS", "'self'")
    httpd = ThreadingHTTPServer((host, port), make_handler(app, trust_proxy,
                                                                  frame_ancestors, quiet))
    httpd.daemon_threads = True
    return httpd
