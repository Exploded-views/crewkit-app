"""HTTP API under /api/v1 (stdlib http.server).

Routes: GET /health (no auth), GET /meta, GET /home, GET /needs-owner?client=&kind=&limit=&cursor=,
POST /ingest?client=. Any other path or method is the constant 404 body. A missing or bad
token on an auth route is the constant 401 body. JSON responses carry Cache-Control no-store
and an ETag (quoted sha256 of the body); a matching If-None-Match (a tag, a W/ tag, a list or *)
gives an empty 304. A 200 body over 64 KiB is the constant 500 body, with no ETag. A POST
with Content-Length over 256 KiB gets 413 before the body is read; none gets 411. Every 200
body passes contract.validate and walls.assert_scoped before it is written (a WallBreach
becomes the constant 500 body). log_message logs method, path without query, and status only.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import socket
import sys
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from . import __version__, auth, contract, ingest, problems, stamps, walls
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
}
_ROUTE_PATHS = frozenset(path for _, path in ROUTES)
METHODS = ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", "TRACE", "CONNECT")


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
    """Routing and body building. respond returns (status, content type, body) or raises."""

    def __init__(self, config: Config, store: Store, tokens: list, clock):
        self.config = config
        self.store = store
        self.tokens = tokens
        self.clock = clock

    def respond(self, method: str, target: str, headers, rfile) -> tuple:
        path, _, query = target.partition("?")
        name = ROUTES.get((method, path))
        if name is None:
            raise _Problem(404, problems.NOT_FOUND)
        if name == "health":
            return self._json(self._health(), None, None)
        grant = self._grant(headers)
        if name == "ingest":
            return self._ingest(grant, query, headers, rfile)
        if name == "meta":
            return self._json(self._meta(grant), "meta", grant)
        if name == "home":
            return self._json(self._home(grant), "home", grant)
        return self._json(self._needs(grant, query), "needs", grant)

    def _grant(self, headers) -> auth.Grant:
        grant = auth.authenticate(headers.get("Authorization"), self.tokens, self.clock())
        if grant is None:
            raise _Problem(401, problems.UNAUTHORIZED)
        return grant

    def _json(self, doc: dict, schema: str | None, grant) -> tuple:
        """A 200 body. With a schema, the doc is validated and wall-checked before it is built."""
        if schema is not None:
            contract.validate(doc, schema)
            walls.assert_scoped(doc, grant, self.config)
        body = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_RESPONSE:
            raise _Problem(500, problems.INTERNAL)
        return 200, JSON_TYPE, body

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

    def _ingest(self, grant, query: str, headers, rfile) -> tuple:
        params = _params(query, frozenset({"client"}))
        if "client" not in params:
            _reject()
        body = _read_body(headers, rfile)
        status, payload = ingest.ingest(self.store, grant, params["client"], body, self.config,
                                        self.clock())
        return status, (problems.CONTENT_TYPE if payload else None), payload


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

        def _handle(self) -> None:
            try:
                status, ctype, body = app.respond(self.command, self.path, self.headers, self.rfile)
            except _Problem as stop:
                status, ctype, body = stop.status, problems.CONTENT_TYPE, stop.body
            except Exception:
                status, ctype, body = 500, problems.CONTENT_TYPE, problems.INTERNAL
            self._send(status, ctype, body)

        def _send(self, status: int, ctype: str | None, body: bytes) -> None:
            etag = _etag(body) if status == 200 else None
            if etag is not None and _matches(etag, self.headers.get("If-None-Match", "")):
                status, ctype, body = 304, None, b""
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            if etag is not None:
                self.send_header("ETag", etag)
            if ctype is not None:
                self.send_header("Content-Type", ctype)
            if status == 401:
                self.send_header("WWW-Authenticate", "Bearer")
            if status != 304:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body and getattr(self, "command", None) != "HEAD":
                self.wfile.write(body)

        def send_error(self, code, message=None, explain=None) -> None:
            """Replace the stdlib error page, which can quote the request, with a constant body.

            An unsupported method (501) is the constant 404; any other parse error is the constant 400.
            """
            if code == 501:
                self._send(404, problems.CONTENT_TYPE, problems.NOT_FOUND)
            else:
                self._send(400, problems.CONTENT_TYPE, problems.BAD_REQUEST)

        def log_request(self, code="-", size="-") -> None:
            """Log only names from the route table; anything else the client sent becomes "-"."""
            method = getattr(self, "command", None)
            path = (getattr(self, "path", None) or "").partition("?")[0]
            self.log_message("%s %s %s", method if method in METHODS else "-",
                             path if path in _ROUTE_PATHS else "-", code)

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
