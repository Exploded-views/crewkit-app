"""Owner enrolment and web sessions (P1.4).

The owner places a one-time enrolment file (JSON, mode 0600):
{"code_sha256", "principal", "grants": {"read", "fleet", "max_containment"}, "expires_at"}.
POST /api/v1/enrol {"code": ...} trades the code for a session cookie. Only sha256 hashes are
stored; a code, token or cookie is never logged or echoed.
"""
from __future__ import annotations

import contextlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import stat
import threading
from dataclasses import dataclass
from datetime import timedelta
from types import MappingProxyType

from . import stamps
from .auth import DIGEST, Grant, _ceilings, _require, _strings, hash_token

COOKIE_NAME = "ck_session"
CODE = re.compile(r"[A-Za-z0-9_-]{43,128}")
COOKIE_VALUE = re.compile(r"[A-Za-z0-9_-]{32,128}")
MAX_BODY = 1024
MAX_FAILURES = 5
ENROL_KEYS = frozenset({"code_sha256", "principal", "grants", "expires_at"})
ENROL_GRANT_KEYS = frozenset({"read", "fleet", "max_containment"})


@dataclass(frozen=True)
class EnrolFile:
    """A loaded enrolment file: the code digest, the grant (actor_kind "owner", no ingest) and
    the code's expiry (UTC text)."""

    code_sha256: str
    grant: Grant
    expires_at: str


def load_enrol_file(path: str) -> EnrolFile:
    """Read and check an enrolment file; ValueError for anything out of place.

    Refused: not a JSON object, a key outside ENROL_KEYS or missing, a grants key outside
    ENROL_GRANT_KEYS (so any "ingest" key), code_sha256 not 64 lowercase hex, bad types, a
    containment outside auth.CONTAINMENTS, expires_at not strict UTC text. The file is opened with O_NOFOLLOW (a symlink is an OSError) and O_NONBLOCK (a FIFO
    never blocks the open; it is not a regular file, so ValueError); it must be a regular file with no
    group or world access (mode & 0o077 == 0), else ValueError. OSError is not caught.
    """
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding="utf-8") as handle:
        status = os.fstat(handle.fileno())
        if not stat.S_ISREG(status.st_mode) or status.st_mode & 0o077:
            raise ValueError("enrolment file must be a regular file with mode 0600")
        doc = json.load(handle)
    _require(isinstance(doc, dict) and set(doc) == ENROL_KEYS)
    digest, expires = doc["code_sha256"], doc["expires_at"]
    _require(isinstance(digest, str) and DIGEST.fullmatch(digest) is not None)
    _require(isinstance(doc["principal"], str) and isinstance(expires, str))
    stamps.parse_utc(expires)
    grants = doc["grants"]
    _require(isinstance(grants, dict) and set(grants) == ENROL_GRANT_KEYS)
    _require(isinstance(grants["fleet"], bool))
    grant = Grant(principal=doc["principal"], actor_kind="owner", read=_strings(grants["read"]),
                  ingest=frozenset(), fleet=grants["fleet"],
                  max_containment=_ceilings(grants["max_containment"]), expires_at=None)
    return EnrolFile(digest, grant, expires)


def valid_code(code) -> bool:
    """True for a str of 43 to 128 characters from [A-Za-z0-9_-] (a bool or bytes is never valid)."""
    return isinstance(code, str) and CODE.fullmatch(code) is not None


def parse_body(raw: bytes) -> str | None:
    """The code from a body that is exactly one JSON object {"code": <valid code>}, else None.

    More than MAX_BODY bytes, bad JSON, a non-object, an extra key or an invalid code is None.
    """
    if len(raw) > MAX_BODY:
        return None
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or set(doc) != {"code"} or not valid_code(doc["code"]):
        return None
    return doc["code"]


class Enrolment:
    """Redeems enrolment codes against config.enrol_path and mints sessions in store.

    Keeps the wrong-code count in memory and a lock so one code is redeemed at most once.
    """

    def __init__(self, config, store):
        self._path = config.enrol_path
        self._days = config.session_days
        self._store = store
        self._lock = threading.Lock()
        self._failures = 0

    def redeem(self, code: str, now) -> str | None:
        """The session token for a valid code, else None.

        A match burns the file (os.replace to <enrol_path>.used, then unlink) and then mints a
        session (mint_session); any error returns None (fail closed, no token). A missing,
        unloadable or expired file is None. After MAX_FAILURES wrong codes the file is unlinked.
        now is a timezone-aware UTC datetime.
        """
        if self._path is None:
            return None
        with self._lock:
            try:
                loaded = load_enrol_file(self._path)
            except FileNotFoundError:
                self._failures = 0
                return None
            except (OSError, ValueError):
                return None
            if stamps.parse_utc(loaded.expires_at) <= now:
                return None
            if not hmac.compare_digest(loaded.code_sha256, hash_token(code)):
                self._count_failure()
                return None
            try:
                os.replace(self._path, self._path + ".used")
                os.unlink(self._path + ".used")
                token = mint_session(self._store, loaded.grant, now, self._days)
            except (OSError, sqlite3.Error):
                return None
            self._failures = 0
            return token

    def _count_failure(self) -> None:
        self._failures += 1
        if self._failures >= MAX_FAILURES:
            with contextlib.suppress(OSError):
                os.unlink(self._path)
                self._failures = 0


def mint_session(store, grant: Grant, now, session_days: int) -> str:
    """Make a secrets.token_urlsafe(32) token; store only its sha256, the grant and the expiry
    (now + session_days days, strict UTC text). Returns the token."""
    token = secrets.token_urlsafe(32)
    doc = {"principal": grant.principal, "actor_kind": grant.actor_kind,
           "read": sorted(grant.read), "fleet": grant.fleet,
           "max_containment": dict(grant.max_containment)}
    store.add_session(hash_token(token), doc, stamps.format_utc(now + timedelta(days=session_days)))
    return token


def session_grant(store, token: str, now) -> Grant | None:
    """The Grant for a session token, else None.

    The digest is compared with hmac.compare_digest against every stored session, no early
    exit. A session whose expiry is at or before now is None. The Grant's expires_at is the
    session's expiry. A session never carries an ingest grant.
    """
    digest = hash_token(token)
    found = None
    for row in store.sessions():
        if hmac.compare_digest(row["sha256"], digest):
            found = row
    if found is None or stamps.parse_utc(found["expires_at"]) <= now:
        return None
    doc = found["grant"]
    return Grant(principal=doc["principal"], actor_kind=doc["actor_kind"],
                 read=frozenset(doc["read"]), ingest=frozenset(), fleet=doc["fleet"],
                 max_containment=MappingProxyType(doc["max_containment"]),
                 expires_at=found["expires_at"])


def cookie_token(header: str | None) -> str | None:
    """The ck_session value from a Cookie header, else None.

    Other cookies are ignored. No ck_session, more than one, or a value outside
    [A-Za-z0-9_-]{32,128} is None.
    """
    if not isinstance(header, str):
        return None
    values = []
    for pair in header.split(";"):
        name, _, value = pair.strip().partition("=")
        if name == COOKIE_NAME:
            values.append(value)
    if len(values) != 1 or COOKIE_VALUE.fullmatch(values[0]) is None:
        return None
    return values[0]


def session_cookie(token: str, session_days: int, tls: bool) -> str:
    """The Set-Cookie value: ck_session=<token>; HttpOnly; SameSite=Strict; Path=/;
    Max-Age=<session_days*86400>, plus "; Secure" at the end when tls."""
    cookie = f"{COOKIE_NAME}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={session_days * 86400}"
    return cookie + "; Secure" if tls else cookie
