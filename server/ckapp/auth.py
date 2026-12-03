"""Bearer-token authentication. Only sha256 hashes are stored; tokens are never logged."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Grant:
    """What one token may do. Holds no token material.

    principal, actor_kind, read (client codenames), ingest ((client, source) pairs), fleet
    (may read every configured client), max_containment ({client: open|titles|counts|typed}),
    expires_at (UTC string like 2026-12-02T12:00:00Z, or None).
    """

    principal: str
    actor_kind: str
    read: frozenset
    ingest: frozenset
    fleet: bool
    max_containment: dict
    expires_at: str | None


# A token table is a list of (sha256_hex, Grant) pairs.


def hash_token(token: str) -> str:
    """Return the lowercase sha256 hex digest of the token's UTF-8 bytes."""
    raise NotImplementedError


def load_tokens(path: str) -> list:
    """Read the tokens JSON file: a list of objects with keys sha256, principal, actor_kind,
    grants ({read, ingest, fleet, max_containment}) and expires_at.

    The whole file is refused with ValueError when it is not a JSON list, or any entry has a
    plaintext-looking key (token, secret, value), or a sha256 that is not 64 lowercase hex.
    Returns the table: a list of (sha256, Grant).
    """
    raise NotImplementedError


def authenticate(authorization_header: str | None, table: list, now: datetime) -> Grant | None:
    """Return the Grant for "Bearer <token>" or None.

    The token must be 16 to 256 printable ASCII characters. The digest is compared with
    hmac.compare_digest against every table entry, with no early exit. An entry whose
    expires_at is before now yields None. now is a timezone-aware UTC datetime.
    """
    raise NotImplementedError
