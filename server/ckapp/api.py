"""HTTP API under /api/v1 (stdlib http.server).

Routes: GET /health (no auth), GET /meta, GET /home, GET /needs-owner?client=&kind=&limit=&cursor=,
POST /ingest?client=. Any other path or method is the constant 404 body. A missing or bad
token on an auth route is the constant 401 body. JSON responses carry Cache-Control no-store
and an ETag (quoted sha256 of the body); a matching If-None-Match gives an empty 304. A POST
with Content-Length over 256 KiB gets 413 before the body is read; none gets 411. Every 200
body passes contract.validate and walls.assert_scoped before it is written (a WallBreach
becomes the constant 500 body). log_message logs method, path without query, and status only.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler

from .config import Config

API_PREFIX = "/api/v1"


def make_handler(config: Config, store, tokens: list, clock) -> type[BaseHTTPRequestHandler]:
    """Return a handler class bound to config, store, the token table and a clock.

    clock is a callable returning a timezone-aware UTC datetime.
    """
    raise NotImplementedError


def serve(config: Config) -> None:
    """Call config.check_bind on config.bind_host (ValueError before any socket is opened),
    then load tokens, open the store and run a ThreadingHTTPServer until interrupted.
    """
    raise NotImplementedError
