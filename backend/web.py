"""HTTP server: the single-page frontend from v1/frontend and the JSON API. Standard library only."""
from __future__ import annotations

import ipaddress
import json
import logging
import mimetypes
import os
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import api
import jobs
import store
from config import FRONTEND_DIR
from errors import ApiError

log = logging.getLogger("aligned")
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".txt": "text/plain; charset=utf-8",
                ".webmanifest": "application/manifest+json", ".json": "application/json", ".woff2": "font/woff2"}
BODY_LIMITS = {"/api/checks": 12 * 1024 * 1024, "/api/profiles": 12 * 1024 * 1024, "/api/job-text": 12 * 1024 * 1024}   # uploads arrive as base64
EDITS_LIMIT = 2 * 1024 * 1024   # a Dream CV and up to 12 saved versions
DEFAULT_LIMIT = 512 * 1024
NOT_FOUND = (b'<!doctype html><html lang="en"><meta charset="utf-8"><title>Not found</title>'
             b'<link rel="stylesheet" href="/css/app.css"><body class="plain"><main class="plain-box"><h1>Page not found</h1>'
             b'<p>This address does not exist.</p><p><a class="btn btn-primary" href="/">Go to Aligned</a></p></main></body></html>')


class Handler(BaseHTTPRequestHandler):
    server_version = "Aligned"
    sys_version = ""
    settings = None

    def log_message(self, fmt, *args):
        if self.path.startswith("/api/") and not self.path.startswith("/api/jobs/"):
            log.info("%s %s", self.command, fmt % args)

    # ---------------------------------------------------------------- helpers
    def _ip(self) -> str:
        peer = self.client_address[0]
        if self.settings.trust_proxy:
            try:
                ip_obj = ipaddress.ip_address(peer.split("%")[0])
                trusted_peer = ip_obj.is_loopback or ip_obj.is_private
            except ValueError:
                trusted_peer = False
            if trusted_peer:
                parts = [p.strip() for p in (self.headers.get("X-Forwarded-For") or "").split(",") if p.strip()]
                for fwd in reversed(parts):
                    if re.fullmatch(r"[0-9a-fA-F:.]{3,45}", fwd):
                        try:
                            if ipaddress.ip_address(fwd.split("%")[0]).is_global:
                                return fwd
                        except ValueError:
                            continue
                for fwd in reversed(parts):
                    if re.fullmatch(r"[0-9a-fA-F:.]{3,45}", fwd):
                        return fwd
        return peer

    def _secure(self) -> bool:
        return self.settings.trust_proxy and (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"

    def _headers(self, extra: dict, api: bool) -> None:
        self.send_header("Cache-Control", "no-store")   # pages and scripts too: an update always shows on the next load
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy", CSP)
        if self._secure():
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for k, v in extra.items():
            self.send_header(k, v)

    def _send(self, status: int, body, extra=None, api=True) -> None:
        extra = dict(extra or {})
        if isinstance(body, (dict, list)):
            raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            extra.setdefault("Content-Type", "application/json; charset=utf-8")
        else:
            raw = body
        try:
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self._headers(extra, api)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _drain(self, n: int) -> None:
        """Read (and drop) a body we refuse, so the browser gets our JSON error instead of a reset connection."""
        try:
            while n > 0:
                chunk = self.rfile.read(min(n, 65536))
                if not chunk:
                    break
                n -= len(chunk)
        except OSError:
            pass

    def _check_write(self, length: int) -> None:
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if length and ctype != "application/json":
            raise ApiError(415, "Invalid request.")
        if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site":
            raise ApiError(403, "Invalid request.")
        origin = (self.headers.get("Origin") or "").strip().rstrip("/").lower()
        if origin:
            host = (self.headers.get("Host") or "").strip().lower()
            same = urllib.parse.urlsplit(origin).netloc == host
            local = re.fullmatch(r"https?://(127\.0\.0\.1|localhost)(:\d+)?", origin) is not None
            if origin == "null" or not (same or local or origin in self.settings.allowed_origins):
                raise ApiError(403, "Invalid request.")

    def _api(self) -> None:
        url = urllib.parse.urlsplit(self.path)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        body = {}
        try:
            if length < 0:
                raise ApiError(400, "Invalid request.")
            if self.command in ("POST", "PUT", "DELETE"):
                limit = BODY_LIMITS.get(url.path) or (EDITS_LIMIT if url.path.endswith("/edits") else DEFAULT_LIMIT)
                if length > limit:
                    self._drain(length)
                    raise ApiError(413, "This upload is too large. Please use a file under 8 MB.")
                try:
                    self._check_write(length)
                except ApiError:
                    self._drain(length)
                    raise
                if length:
                    try:
                        body = json.loads(self.rfile.read(length).decode("utf-8"))
                    except (UnicodeDecodeError, ValueError):
                        raise ApiError(400, "Invalid request.")
                    if not isinstance(body, dict):
                        raise ApiError(400, "Invalid request.")
            req = api.Request(self.command, url.path, urllib.parse.parse_qs(url.query), self.headers, body, self._ip(), self._secure())
            status, out, headers = api.handle(req, self.settings)
            self._send(status, out, headers)
        except ApiError as e:
            self._send(e.status, {"ok": False, "error": e.message, "code": e.code})
        except Exception:  # noqa: BLE001
            log.exception("server error on %s %s", self.command, url.path)
            self._send(500, {"ok": False, "error": "Something went wrong on our side. Please try again."})

    def _static(self) -> None:
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        if path in ("", "/"):
            path = "/index.html"
        target = (FRONTEND_DIR / path.lstrip("/")).resolve()
        ok = str(target).startswith(str(FRONTEND_DIR.resolve()) + os.sep) and target.is_file() \
            and target.suffix.lower() in STATIC_TYPES and not any(part.startswith(".") for part in target.parts[-3:])
        if not ok:
            return self._send(404, NOT_FOUND, {"Content-Type": "text/html; charset=utf-8"}, api=False)
        self._send(200, target.read_bytes(), {"Content-Type": STATIC_TYPES[target.suffix.lower()]}, api=False)

    # ---------------------------------------------------------------- verbs
    def do_GET(self):
        (self._api if self.path.startswith("/api/") else self._static)()

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        if self.path.startswith("/api/"):
            return self._api()
        self._send(405, {"ok": False, "error": "Method not allowed."})

    do_PUT = do_POST
    do_DELETE = do_POST


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # the default (5) refuses connections on Windows when a page loads many modules at once
    allow_reuse_address = os.name != "nt"  # on Windows reuse lets two servers share a port silently


def make_server(settings) -> Server:
    store.init(settings.data_dir, turso_url=settings.turso_url, turso_token=settings.turso_token,
               tidb={"host": settings.tidb_host, "port": settings.tidb_port, "user": settings.tidb_user,
                     "password": settings.tidb_password, "database": settings.tidb_database, "ca": settings.tidb_ca})
    store.purge_expired()
    jobs.configure(settings.max_concurrent_checks)
    Handler.settings = settings
    mimetypes.add_type("text/javascript", ".js")
    return Server((settings.host, settings.port), Handler)


def serve(settings) -> None:
    try:
        httpd = make_server(settings)
    except OSError:
        log.error("Port %s is already in use. Stop the other server or start with another port: py backend/main.py 4201", settings.port)
        raise SystemExit(1)
    for w in settings.warnings:
        log.warning(w)
    log.info("Aligned v1 running at http://%s:%s  (AI: %s, model: %s)", settings.host, settings.port,
             "FAKE test answers" if settings.fake_ai else "ready" if settings.api_key else "NO KEY", settings.model)
    log.info("Database: %s  ·  reports kept %s days  ·  %s checks per user per day",
             store.db_label(), settings.retention_days, settings.checks_per_user_day or "unlimited")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log.info("Stopping…")
    finally:
        httpd.server_close()
