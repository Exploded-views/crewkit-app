"""Shared fixtures for the P1.2 server tests. Codenames only; loopback only; tokens generated."""
from __future__ import annotations

import hashlib
import http.client
import json
import secrets
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

try:
    from . import helpers as H  # noqa: F401  (sets up sys.path)
except ImportError:
    import helpers as H  # noqa: F401

from ckapp import api, auth
from ckapp import config as cfgmod
from ckapp import store as store_mod

NOW_DT = datetime(2026, 12, 2, 12, 0, 0, tzinfo=timezone.utc)
NOW_S = "2026-12-02T12:00:00Z"
API = "/api/v1"
ALL_CLIENTS = ("client-a", "client-b", "ev", "unattributed")
LEVELS = {"ev": "open", "client-a": "counts", "client-b": "counts", "unattributed": "open"}
# route -> (example file, schema name); the one definition, shared with tools/write_examples.py
ROUTES = {
    "/meta": ("meta.json", "meta"),
    "/home": ("home.json", "home"),
    "/needs-owner?limit=200": ("needs.json", "needs"),
}
# A read token for every client at the open ceiling (walls still cap client-a/client-b), no ingest.
READER = dict(actor_kind="owner", read=[], ingest=[], fleet=True,
              max_containment={c: "open" for c in ALL_CLIENTS}, expires_at=None)


def clock() -> datetime:
    return NOW_DT


def ago(seconds: int) -> str:
    return (NOW_DT - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_config(root=None, levels=None, **extra) -> cfgmod.Config:
    """A Config under root; extra overrides any field (web_dir, enrol_path, tls, session_days)."""
    base = Path(root) if root is not None else Path(".")
    fields = dict(
        bind_host="127.0.0.1", bind_port=0, db_path=str(base / "status.sqlite"),
        tokens_path=str(base / "tokens.json"), clients=dict(levels or LEVELS),
        intervals={"outbox": 900, "gh": 900},
        web_dir=str(base / "web"), enrol_path=str(base / "enrol.json"),
    )
    fields.update(extra)
    return cfgmod.Config(**fields)


WEB_FILES = {
    "index.html": b"<!doctype html><main>INDEX-SENTINEL</main>\n",
    "app.js": b"export const sentinel = 'APPJS-SENTINEL';\n",
    "app.css": b"main { margin: 0; } /* APPCSS-SENTINEL */\n",
    "view.mjs": b"export const sentinel = 'VIEW-SENTINEL';\n",
}
ENROL_EV = {"read": ["ev"], "fleet": False, "max_containment": {"ev": "open"}}
ENROL_OWNER = {"read": [], "fleet": True, "max_containment": dict(LEVELS)}
ENROL_EXPIRES = "2027-01-01T00:00:00Z"
SESSION_30D_S = "2027-01-01T12:00:00Z"  # NOW_S plus 30 days


def write_web(path) -> Path:
    """A web dir of sentinel files (not the real web/), so tests know the exact bytes."""
    base = Path(path)
    base.mkdir(parents=True, exist_ok=True)
    for name, data in WEB_FILES.items():
        (base / name).write_bytes(data)
    return base


def new_code() -> str:
    return secrets.token_urlsafe(32)


def write_enrol(path, code, principal="p-web", grants=None, expires_at=ENROL_EXPIRES,
                mode=0o600, **extra) -> dict:
    """Write an enrolment file for code (only its sha256 is stored); return the document."""
    doc = {"code_sha256": hashlib.sha256(code.encode("utf-8")).hexdigest(),
           "principal": principal, "grants": dict(grants or ENROL_EV), "expires_at": expires_at}
    doc.update(extra)
    Path(path).write_text(json.dumps(doc), encoding="utf-8")
    Path(path).chmod(mode)
    return doc


def enrol_body(code) -> bytes:
    return json.dumps({"code": code}).encode("utf-8")


def token_in(resp) -> str:
    """The ck_session value in a Set-Cookie header."""
    first = resp.headers["set-cookie"].split(";")[0]
    name, _, value = first.partition("=")
    assert name == "ck_session", name
    return value


def make_item(id: str, client: str, **kw) -> dict:
    """An item in wire form (schemas/v1/item.json)."""
    row = {
        "id": id, "client": client, "project": f"{client}/general", "kind": "owner_ask",
        "class": None, "title": f"title {id}", "url": None, "sources": [id], "needs_owner": True,
        "opened_at": "2026-12-02T08:00:00Z", "waiting_since": "2026-12-02T08:00:00Z",
        "due": None, "state": "open", "closed_at": None, "closed_by": None,
        "closed_by_source": None,
    }
    row.update(kw)
    return row


def make_feed(client: str, source: str = "outbox", seq: int = 1, items=None, counts=None,
              collected_at: str | None = None) -> dict:
    return {
        "schema": "crewkit.owner.feed/v1", "generated_at": NOW_S, "source": source, "seq": seq,
        "collected_at": collected_at or NOW_S, "items": list(items or []),
        "counts": list(counts or []),
    }


def body_of(doc) -> bytes:
    return json.dumps(doc).encode("utf-8")


def make_grant(read=(), ingest=(), fleet=False, ceilings=None, principal="p-test",
               actor_kind="collector", expires_at=None) -> auth.Grant:
    return auth.Grant(
        principal=principal, actor_kind=actor_kind, read=frozenset(read),
        ingest=frozenset(ingest), fleet=fleet, max_containment=dict(ceilings or {}),
        expires_at=expires_at,
    )


PERSONAS = {
    "owner": dict(actor_kind="owner", read=[], ingest=[], fleet=True,
                  max_containment=dict(LEVELS), expires_at=None),
    "ev_reader": dict(actor_kind="owner", read=["ev"], ingest=[], fleet=False,
                      max_containment={"ev": "open"}, expires_at=None),
    "typed": dict(actor_kind="owner", read=["ev", "client-a"], ingest=[], fleet=False,
                  max_containment={"ev": "open", "client-a": "typed"}, expires_at=None),
    "ingest_only": dict(actor_kind="collector", read=[],
                        ingest=[["ev", "outbox"], ["client-a", "outbox"]], fleet=False,
                        max_containment={"ev": "open", "client-a": "counts"}, expires_at=None),
    "expired": dict(actor_kind="owner", read=[], ingest=[], fleet=True,
                    max_containment=dict(LEVELS), expires_at="2026-12-01T00:00:00Z"),
    "titles": dict(actor_kind="owner", read=["ev"], ingest=[], fleet=False,
                   max_containment={"ev": "titles"}, expires_at=None),
    "nociel": dict(actor_kind="owner", read=[], ingest=[], fleet=True,
                   max_containment={}, expires_at=None),
}


def token_entry(token: str, principal: str, spec: dict) -> dict:
    return {
        "sha256": hashlib.sha256(token.encode("utf-8")).hexdigest(), "principal": principal,
        "actor_kind": spec["actor_kind"],
        "grants": {"read": spec["read"], "ingest": spec["ingest"], "fleet": spec["fleet"],
                   "max_containment": spec["max_containment"]},
        "expires_at": spec["expires_at"],
    }


def write_tokens(path, personas=None) -> dict:
    """Write a tokens file for the personas; return {name: plaintext token} (generated here)."""
    personas = PERSONAS if personas is None else personas
    plain, entries = {}, []
    for name, spec in personas.items():
        plain[name] = secrets.token_urlsafe(32)
        entries.append(token_entry(plain[name], "p-" + name, spec))
    Path(path).write_text(json.dumps(entries), encoding="utf-8")
    return plain


EV_ITEMS = [
    make_item("ob:el-1", "ev", kind="owner_ask", waiting_since="2026-12-02T09:00:00Z",
              url="https://example.invalid/ev/1"),
    make_item("ob:el-2", "ev", kind="gate", waiting_since="2026-12-02T08:00:00Z",
              url="https://example.invalid/ev/2"),
    make_item("ob:el-3", "ev", kind="review", waiting_since="2026-12-02T10:00:00Z",
              url="https://example.invalid/ev/3"),
    make_item("ob:el-4", "ev", kind="blocked", needs_owner=False,
              waiting_since="2026-12-02T07:00:00Z"),
    make_item("ob:el-5", "ev", kind="decision", needs_owner=False, state="closed",
              closed_at="2026-12-02T11:00:00Z", closed_by="owner", closed_by_source="outbox"),
]
NEEDS_ORDER = ["ob:el-2", "ob:el-1", "ob:el-3"]


def seed_store(store) -> None:
    store.replace_feed("ev", "outbox", make_feed(
        "ev", items=EV_ITEMS, counts=[{"client": "ev", "open": 3}], collected_at=ago(60)), NOW_S)
    store.replace_feed("client-a", "outbox", make_feed(
        "client-a", counts=[{"client": "client-a", "open": 2}], collected_at=ago(3600)), NOW_S)
    store.replace_feed("client-b", "outbox", make_feed(
        "client-b", counts=[{"client": "client-b", "open": 1}], collected_at=ago(1800)), NOW_S)


class Resp(NamedTuple):
    status: int
    headers: dict
    body: bytes

    @property
    def raw(self) -> bytes:
        return (str(self.status) + json.dumps(self.headers, sort_keys=True)).encode() + self.body

    def json(self):
        return json.loads(self.body)


class Server:
    """A real ThreadingHTTPServer on 127.0.0.1 with an ephemeral port, in a daemon thread."""

    def __init__(self, config, store, tokens, clk=clock):
        handler = api.make_handler(config, store, tokens, clk)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, token=None, body=None, headers=None) -> Resp:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            hdrs = dict(headers or {})
            if token is not None:
                hdrs["Authorization"] = "Bearer " + token
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            return Resp(resp.status, {k.lower(): v for k, v in resp.getheaders()}, data)
        finally:
            conn.close()

    def post_headers_only(self, path, token=None, content_length=None, headers=None) -> Resp:
        """POST with explicit (or no) Content-Length and no body bytes sent."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("POST", path)
            if token is not None:
                conn.putheader("Authorization", "Bearer " + token)
            if content_length is not None:
                conn.putheader("Content-Length", str(content_length))
            for name, value in (headers or {}).items():
                conn.putheader(name, value)
            conn.endheaders()
            resp = conn.getresponse()
            data = resp.read()
            return Resp(resp.status, {k.lower(): v for k, v in resp.getheaders()}, data)
        finally:
            conn.close()


class ApiCase(unittest.TestCase):
    """Seeded store, token file, and a running server. Cleanups stop everything."""

    config_extra: dict = {}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.web = write_web(self.root / "web")
        self.config = make_config(self.root, **self.config_extra)
        self.tok = write_tokens(self.config.tokens_path)
        self.table = auth.load_tokens(self.config.tokens_path)
        self.store = store_mod.Store.open(self.config.db_path)
        self.addCleanup(self.store.close)
        seed_store(self.store)
        self.server = Server(self.config, self.store, self.table, clock)
        self.addCleanup(self.server.stop)

    def get(self, path, who="owner", **kw) -> Resp:
        token = self.tok[who] if who is not None else None
        return self.server.request("GET", API + path, token=token, **kw)

    def post_enrol(self, code, server=None, body=None) -> Resp:
        target = server or self.server
        return target.request("POST", API + "/enrol", body=enrol_body(code) if body is None else body,
                              headers={"Content-Type": "application/json"})

    def enrol(self, grants=None, code=None, server=None) -> str:
        """Place an enrolment file, redeem it over HTTP, return the session token."""
        code = code or new_code()
        write_enrol(self.config.enrol_path, code, grants=grants)
        resp = self.post_enrol(code, server=server)
        assert resp.status == 204, resp.status
        return token_in(resp)

    def get_with_cookie(self, path, token, server=None, headers=None) -> Resp:
        hdrs = {"Cookie": "ck_session=" + token}
        hdrs.update(headers or {})
        return (server or self.server).request("GET", API + path, headers=hdrs)
