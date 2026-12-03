"""HTTP API under /api/v1 (stdlib http.server).

Routes: GET /health (no auth), GET /meta, GET /home, GET /needs-owner?client=&kind=&limit=&cursor=,
POST /ingest?client=, POST /enrol (a code for a session cookie). Static files come from a fixed
allow-list (STATIC) in config.web_dir, without credentials. Any other path or method is the
constant 404 body. A missing or bad token on an auth route is the constant 401 body. The three
GET read routes also take a ck_session cookie, but only when no Authorization header is sent;
ingest never does. JSON responses carry Cache-Control no-store and an ETag (quoted sha256 of the
body), static ones no-cache and an ETag; a matching If-None-Match (a tag, a W/ tag, a list or *)
gives an empty 304. Every response carries the SECURITY_HEADERS. A 200 body over 64 KiB is the constant 500 body, with no ETag. A request line
with no version (HTTP/0.9) is the constant 400 with a status line and the same headers. A POST
with Content-Length over 256 KiB gets 413 before the body is read; none gets 411. Every 200
body passes contract.validate and walls.assert_scoped before it is written (a WallBreach
becomes the constant 500 body). log_message logs method, path without query, and status only.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import re
import socket
import sys
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qs

from . import __version__, auth, contract, enrol, ingest, problems, stamps, walls
from .config import Config, check_bind
from .store import Store

API_PREFIX = "/api/v1"
JSON_TYPE = "application/json"
HOME_NEEDS_MAX = 50
PAGE_DEFAULT = 50
PAGE_MAX = 200
MAX_RESPONSE = 64 * 1024
CURSOR_DIGITS = 9
NEEDS_KEYS = frozenset({"client", "kind", "limit", "cursor"})
KINDS = frozenset(contract.load_schema("item")["properties"]["kind"]["enum"])
ROUTES = {
    ("GET", API_PREFIX + "/health"): "health",
    ("GET", API_PREFIX + "/meta"): "meta",
    ("GET", API_PREFIX + "/home"): "home",
    ("GET", API_PREFIX + "/needs-owner"): "needs-owner",
    ("POST", API_PREFIX + "/ingest"): "ingest",
    ("POST", API_PREFIX + "/enrol"): "enrol",
}
HTML_TYPE = "text/html; charset=utf-8"
JS_TYPE = "text/javascript; charset=utf-8"
CSS_TYPE = "text/css; charset=utf-8"
STATIC = {
    "/": ("index.html", HTML_TYPE),
    "/enrol": ("index.html", HTML_TYPE),
    "/app.js": ("app.js", JS_TYPE),
    "/app.css": ("app.css", CSS_TYPE),
    "/view.mjs": ("view.mjs", JS_TYPE),
}
SECURITY_HEADERS = (
    ("Content-Security-Policy",
     "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Content-Type-Options", "nosniff"),
)
_JSON_TYPE = re.compile(r"application/json(?:\s*;\s*charset=utf-8)?", re.IGNORECASE)
_LOGGED_PATHS = frozenset(path for _, path in ROUTES) | frozenset(STATIC)
METHODS = ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", "TRACE", "CONNECT")


class _Reply(NamedTuple):
    """One finished response: status, content type (None for no body), body, Cache-Control and
    an optional Set-Cookie value."""

    status: int
    ctype: str | None
    body: bytes
    cache: str = "no-store"
    cookie: str | None = None


class _Problem(Exception):
    """A finished problem response: a status and one of the constant bodies in problems."""

    def __init__(self, status: int, body: bytes):
        super().__init__(status)
        self.status = status
        self.body = body


def _reject() -> None:
    raise _Problem(400, problems.BAD_REQUEST)


def _params(query: str, allowed: frozenset) -> dict:
    """Query parameters as {key: value}; a repeated or unknown key is a 400."""
    try:
        raw = parse_qs(query, keep_blank_values=True, max_num_fields=8)
    except ValueError:
        _reject()
    if set(raw) - allowed or any(len(values) != 1 for values in raw.values()):
        _reject()
    return {key: values[0] for key, values in raw.items()}


def _digits(text: str) -> bool:
    return text.isascii() and text.isdigit()


def _limit(text: str | None) -> int:
    if text is None:
        return PAGE_DEFAULT
    if not _digits(text) or not 1 <= int(text) <= PAGE_MAX:
        _reject()
    return int(text)


def _offset(cursor: str | None) -> int:
    """Decode an opaque cursor (urlsafe base64 of a decimal offset); anything else is a 400."""
    if cursor is None:
        return 0
    try:
        text = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_",
                                validate=True).decode("ascii")
    except ValueError:
        _reject()
    if not _digits(text) or len(text) > CURSOR_DIGITS:
        _reject()
    return int(text)


def _cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(str(offset).encode("ascii")).decode("ascii").rstrip("=")


def _kind(text: str | None) -> str | None:
    if text is not None and text not in KINDS:
        _reject()
    return text


def _needing(rows: list) -> list:
    """Open rows that need the owner, oldest waiting first."""
    waiting = [row for row in rows if row["state"] == "open" and row["needs_owner"]]
    return sorted(waiting, key=lambda row: (row["waiting_since"], row["id"]))


def _blocked(rows: list) -> list:
    tally = Counter(row["client"] for row in rows if row["state"] == "open" and row["kind"] == "blocked")
    return [{"client": client, "items": total} for client, total in sorted(tally.items())]


def _when(text: str) -> datetime | None:
    """A stored timestamp as a datetime, or None when it is not strict UTC text."""
    try:
        return stamps.parse_utc(text)
    except ValueError:
        return None


def _stale(when: datetime | None, interval: int | None, now: datetime) -> bool:
    """Stale when older than twice the source interval; an unknown interval or time is stale."""
    if interval is None or when is None:
        return True
    age = (now - when).total_seconds()
    return age > 2 * interval


def _source_entry(feed: dict, interval: int | None, now: datetime) -> dict:
    """A meta source entry; stored text is never echoed, only a re-rendered timestamp."""
    when = _when(feed["collected_at"])
    return {"source": f"{feed['client']}/{feed['source']}",
            "collected_at": None if when is None else stamps.format_utc(when),
            "stale": _stale(when, interval, now)}


def _read_body(headers, rfile) -> bytes:
    """Read the request body, refusing a missing length (411) or an oversize one (413) first."""
    length = headers.get("Content-Length")
    if length is None:
        raise _Problem(411, problems.LENGTH_REQUIRED)
    if not _digits(length):
        _reject()
    if int(length) > problems.MAX_BODY:
        raise _Problem(413, problems.TOO_LARGE)
    return rfile.read(int(length))


class _App:
    """Routing and body building. respond returns a _Reply or raises _Problem."""

    def __init__(self, config: Config, store: Store, tokens: list, clock):
        self.config = config
        self.store = store
        self.tokens = tokens
        self.clock = clock
        self.enrolment = enrol.Enrolment(config, store)

    def respond(self, method: str, target: str, headers, rfile) -> _Reply:
        path, _, query = target.partition("?")
        if method == "GET" and path in STATIC:
            return self._static(path)
        name = ROUTES.get((method, path))
        if name is None:
            raise _Problem(404, problems.NOT_FOUND)
        if name == "health":
            return self._json(self._health(), None, None)
        if name == "enrol":
            return self._enrol(headers, rfile)
        grant = self._grant(headers, cookie_ok=name != "ingest")
        if name == "ingest":
            return self._ingest(grant, query, headers, rfile)
        if name == "meta":
            return self._json(self._meta(grant), "meta", grant)
        if name == "home":
            return self._json(self._home(grant), "home", grant)
        return self._json(self._needs(grant, query), "needs", grant)

    def _grant(self, headers, cookie_ok: bool) -> auth.Grant:
        """The caller's grant: from the bearer token, or from the session cookie when cookie_ok
        and no Authorization header is present at all."""
        now = self.clock()
        bearer = headers.get("Authorization")
        if bearer is not None or not cookie_ok:
            grant = auth.authenticate(bearer, self.tokens, now)
        else:
            token = enrol.cookie_token(headers.get("Cookie"))
            grant = None if token is None else enrol.session_grant(self.store, token, now)
        if grant is None:
            raise _Problem(401, problems.UNAUTHORIZED)
        return grant

    def _static(self, path: str) -> _Reply:
        """A file from config.web_dir named by the allow-list, never by the request."""
        name, ctype = STATIC[path]
        try:
            body = (Path(self.config.web_dir) / name).read_bytes()
        except OSError:
            raise _Problem(404, problems.NOT_FOUND) from None
        return _Reply(200, ctype, body, cache="no-cache")

    def _enrol(self, headers, rfile) -> _Reply:
        """Trade a code for a session cookie; every refusal is the constant 404.

        The Content-Type must be application/json (optionally with charset=utf-8, which makes a
        cross-site browser post need a preflight) and Sec-Fetch-Site, when sent, must be
        same-origin. These and the length cap are checked before the body is read or the
        wrong-code counter or the file is touched.
        """
        if _JSON_TYPE.fullmatch(headers.get("Content-Type", "")) is None:
            raise _Problem(404, problems.NOT_FOUND)
        if headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
            raise _Problem(404, problems.NOT_FOUND)
        length = headers.get("Content-Length", "")
        if not _digits(length) or int(length) > enrol.MAX_BODY:
            raise _Problem(404, problems.NOT_FOUND)
        code = enrol.parse_body(rfile.read(int(length)))
        token = None if code is None else self.enrolment.redeem(code, self.clock())
        if token is None:
            raise _Problem(404, problems.NOT_FOUND)
        cookie = enrol.session_cookie(token, self.config.session_days, self.config.tls)
        return _Reply(204, None, b"", cookie=cookie)

    def _json(self, doc: dict, schema: str | None, grant) -> _Reply:
        """A 200 body. With a schema, the doc is validated and wall-checked before it is built."""
        if schema is not None:
            contract.validate(doc, schema)
            walls.assert_scoped(doc, grant, self.config)
        body = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_RESPONSE:
            raise _Problem(500, problems.INTERNAL)
        return _Reply(200, JSON_TYPE, body)

    def _rows(self, grant, clients: list) -> list:
        """Projected item rows for the clients whose effective level allows rows.

        A stored row whose client differs from its table key raises KeyError (a 500).
        """
        levels = {client: walls.level_for(grant, self.config, client) for client in clients}
        shown = [client for client in clients if levels[client] != "counts"]
        return [walls.project_row(row, levels[row["client"]]) for row in self.store.items(shown)]

    def _health(self) -> dict:
        feeds = self.store.sources(sorted(self.config.clients))
        seen = (_when(feed["collected_at"]) for feed in feeds)
        newest = max((when for when in seen if when is not None), default=None)
        return {"ok": True,
                "collected_at": None if newest is None else stamps.format_utc(newest)}

    def _meta(self, grant) -> dict:
        now = self.clock()
        visible = sorted(walls.visible_clients(grant, self.config))
        return {
            "schema": "crewkit.owner.meta/v1", "generated_at": stamps.format_utc(now),
            "version": __version__, "accepted_majors": ["v1"], "clients": visible,
            "sources": [
                _source_entry(feed, self.config.intervals.get(feed["source"]), now)
                for feed in self.store.sources(visible)],
        }

    def _home(self, grant) -> dict:
        visible = sorted(walls.visible_clients(grant, self.config))
        rows = self._rows(grant, visible)
        counts = self.store.counts(visible)
        return {
            "schema": "crewkit.owner.home/v1", "generated_at": stamps.format_utc(self.clock()),
            "needs": _needing(rows)[:HOME_NEEDS_MAX],
            "counts": [{"client": client, "open": total} for client, total in sorted(counts.items())],
            "blocked": _blocked(rows), "landed_today": [],
        }

    def _needs(self, grant, query: str) -> dict:
        params = _params(query, NEEDS_KEYS)
        limit = _limit(params.get("limit"))
        offset = _offset(params.get("cursor"))
        kind = _kind(params.get("kind"))
        clients = sorted(walls.visible_clients(grant, self.config))
        if "client" in params:
            if params["client"] not in clients:
                raise _Problem(404, problems.NOT_FOUND)
            clients = [params["client"]]
        rows = [row for row in _needing(self._rows(grant, clients)) if kind in (None, row["kind"])]
        end = offset + limit
        return {
            "schema": "crewkit.owner.needs/v1", "generated_at": stamps.format_utc(self.clock()),
            "items": rows[offset:end], "next_cursor": _cursor(end) if end < len(rows) else None,
        }

    def _ingest(self, grant, query: str, headers, rfile) -> _Reply:
        params = _params(query, frozenset({"client"}))
        if "client" not in params:
            _reject()
        body = _read_body(headers, rfile)
        status, payload = ingest.ingest(self.store, grant, params["client"], body, self.config,
                                        self.clock())
        return _Reply(status, problems.CONTENT_TYPE if payload else None, payload)


def _etag(body: bytes) -> str:
    return '"' + hashlib.sha256(body).hexdigest() + '"'


def _matches(etag: str, header: str) -> bool:
    """True when an If-None-Match value (tags, W/ tags, a comma list or *) matches etag."""
    tags = [tag.strip().removeprefix("W/") for tag in header.split(",")]
    return "*" in tags or etag in tags


def make_handler(config: Config, store, tokens: list, clock) -> type[BaseHTTPRequestHandler]:
    """Return a handler class bound to config, store, the token table and a clock.

    clock is a callable returning a timezone-aware UTC datetime.
    """
    app = _App(config, store, tokens, clock)

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def version_string(self) -> str:
            return "ckapp"

        def _target(self) -> str:
            """The request target as sent. The stdlib folds a leading "//" into "/", which would
            serve a path the client did not ask for."""
            words = getattr(self, "requestline", "").split()
            return words[1] if len(words) > 1 else ""

        def parse_request(self) -> bool:
            """Answer a versionless request line (HTTP/0.9) with the constant 400 at once, without
            waiting for headers a 0.9 client never sends."""
            words = self.raw_requestline.decode("iso-8859-1").split()
            if len(words) == 2:
                self.requestline = " ".join(words)
                self.command = words[0]
                self.request_version = "HTTP/0.9"
                self.close_connection = True
                self.send_error(400)
                return False
            return super().parse_request()

        def _handle(self) -> None:
            try:
                reply = app.respond(self.command, self._target(), self.headers, self.rfile)
            except _Problem as stop:
                reply = _Reply(stop.status, problems.CONTENT_TYPE, stop.body)
            except Exception:
                reply = _Reply(500, problems.CONTENT_TYPE, problems.INTERNAL)
            self._send(reply)

        def _send(self, reply: _Reply) -> None:
            if self.request_version == "HTTP/0.9":
                # The stdlib sends no status line or headers to an HTTP/0.9 client.
                self.request_version = "HTTP/1.0"
            etag = _etag(reply.body) if reply.status == 200 else None
            if etag is not None and _matches(etag, self.headers.get("If-None-Match", "")):
                reply = reply._replace(status=304, ctype=None, body=b"")
            self.send_response(reply.status)
            self.send_header("Cache-Control", reply.cache)
            for name, value in SECURITY_HEADERS:
                self.send_header(name, value)
            if etag is not None:
                self.send_header("ETag", etag)
            if reply.ctype is not None:
                self.send_header("Content-Type", reply.ctype)
            if reply.cookie is not None:
                self.send_header("Set-Cookie", reply.cookie)
            if reply.status == 401:
                self.send_header("WWW-Authenticate", "Bearer")
            if reply.status != 304:
                self.send_header("Content-Length", str(len(reply.body)))
            self.end_headers()
            if reply.body and getattr(self, "command", None) != "HEAD":
                self.wfile.write(reply.body)

        def send_error(self, code, message=None, explain=None) -> None:
            """Replace the stdlib error page, which can quote the request, with a constant body.

            An unsupported method (501) is the constant 404; any other parse error is the constant 400.
            """
            if code == 501:
                self._send(_Reply(404, problems.CONTENT_TYPE, problems.NOT_FOUND))
            else:
                self._send(_Reply(400, problems.CONTENT_TYPE, problems.BAD_REQUEST))

        def log_request(self, code="-", size="-") -> None:
            """Log only names from the route table; anything else the client sent becomes "-"."""
            method = getattr(self, "command", None)
            path = self._target().partition("?")[0]
            self.log_message("%s %s %s", method if method in METHODS else "-",
                             path if path in _LOGGED_PATHS else "-", code)

        def log_error(self, format, *args) -> None:
            """Silent: stdlib error messages can quote the request line."""

        def log_message(self, format, *args) -> None:
            """Write one line: method, path without query string, status."""
            sys.stderr.write(format % args + "\n")

    for method in METHODS:
        setattr(Handler, "do_" + method, Handler._handle)
    return Handler


class _Server6(ThreadingHTTPServer):
    address_family = socket.AF_INET6


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def serve(config: Config) -> None:
    """Call config.check_bind on config.bind_host (ValueError before any socket is opened),
    then load tokens, open the store and run a ThreadingHTTPServer until interrupted.
    """
    check_bind(config.bind_host)
    tokens = auth.load_tokens(config.tokens_path)
    store = Store.open(config.db_path)
    server_class = _Server6 if ipaddress.ip_address(config.bind_host).version == 6 else ThreadingHTTPServer
    try:
        with server_class((config.bind_host, config.bind_port),
                          make_handler(config, store, tokens, _utc_now)) as httpd:
            httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        store.close()
