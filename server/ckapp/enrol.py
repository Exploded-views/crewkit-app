"""Owner enrolment and web sessions (P1.4). Stubs: every function raises NotImplementedError.

The owner places a one-time enrolment file (JSON, mode 0600):
{"code_sha256", "principal", "grants": {"read", "fleet", "max_containment"}, "expires_at"}.
POST /api/v1/enrol {"code": ...} trades the code for a session cookie. Only sha256 hashes are
stored; a code, token or cookie is never logged or echoed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .auth import Grant

COOKIE_NAME = "ck_session"
CODE = re.compile(r"[A-Za-z0-9_-]{43,128}")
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
    containment outside auth.CONTAINMENTS, expires_at not strict UTC text. OSError is not caught.
    """
    raise NotImplementedError


def valid_code(code) -> bool:
    """True for a str of 43 to 128 characters from [A-Za-z0-9_-] (a bool or bytes is never valid)."""
    raise NotImplementedError


def parse_body(raw: bytes) -> str | None:
    """The code from a body that is exactly one JSON object {"code": <valid code>}, else None.

    More than MAX_BODY bytes, bad JSON, a non-object, an extra key or an invalid code is None.
    """
    raise NotImplementedError


class Enrolment:
    """Redeems enrolment codes against config.enrol_path and mints sessions in store.

    Keeps the wrong-code count in memory and a lock so one code is redeemed at most once.
    """

    def __init__(self, config, store):
        raise NotImplementedError

    def redeem(self, code: str, now) -> str | None:
        """The session token for a valid code, else None.

        A match mints a session (mint_session), then burns the file (os.replace to
        <enrol_path>.used, then unlink); any error returns None (fail closed, no token).
        A missing, unloadable or expired file is None. After MAX_FAILURES wrong codes the file
        is unlinked. now is a timezone-aware UTC datetime.
        """
        raise NotImplementedError


def mint_session(store, grant: Grant, now, session_days: int) -> str:
    """Make a secrets.token_urlsafe(32) token; store only its sha256, the grant and the expiry
    (now + session_days days, strict UTC text). Returns the token."""
    raise NotImplementedError


def session_grant(store, token: str, now) -> Grant | None:
    """The Grant for a session token, else None.

    The digest is compared with hmac.compare_digest against every stored session, no early
    exit. A session whose expiry is at or before now is None. The Grant's expires_at is the
    session's expiry.
    """
    raise NotImplementedError


def cookie_token(header: str | None) -> str | None:
    """The ck_session value from a Cookie header, else None.

    Other cookies are ignored. No ck_session, more than one, or a value outside
    [A-Za-z0-9_-]{32,128} is None.
    """
    raise NotImplementedError


def session_cookie(token: str, session_days: int, tls: bool) -> str:
    """The Set-Cookie value: ck_session=<token>; HttpOnly; SameSite=Strict; Path=/;
    Max-Age=<session_days*86400>, plus "; Secure" at the end when tls."""
    raise NotImplementedError
