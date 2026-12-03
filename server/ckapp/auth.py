"""Bearer-token authentication. Only sha256 hashes are stored; tokens are never logged."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType

from . import stamps

CONTAINMENTS = ("open", "titles", "counts", "typed")
ENTRY_KEYS = frozenset({"sha256", "principal", "actor_kind", "grants", "expires_at"})
GRANT_KEYS = frozenset({"read", "ingest", "fleet", "max_containment"})
DIGEST = re.compile(r"[0-9a-f]{64}")
TOKEN = re.compile(r"[\x21-\x7e]{16,256}")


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
    max_containment: Mapping
    expires_at: str | None


# A token table is a list of (sha256_hex, Grant) pairs.


def hash_token(token: str) -> str:
    """Return the lowercase sha256 hex digest of the token's UTF-8 bytes."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _require(ok: bool) -> None:
    if not ok:
        raise ValueError("tokens file: malformed entry")


def _strings(value) -> frozenset:
    _require(isinstance(value, list) and all(isinstance(v, str) for v in value))
    return frozenset(value)


def _pairs(value) -> frozenset:
    _require(isinstance(value, list))
    for pair in value:
        _require(isinstance(pair, list) and len(pair) == 2 and all(isinstance(p, str) for p in pair))
    return frozenset(tuple(pair) for pair in value)


def _ceilings(value) -> Mapping:
    _require(isinstance(value, dict))
    _require(all(isinstance(k, str) and v in CONTAINMENTS for k, v in value.items()))
    return MappingProxyType(dict(value))


def _expiry(value) -> str | None:
    if value is not None:
        _require(isinstance(value, str))
        stamps.parse_utc(value)
    return value


def _entry(entry) -> tuple:
    """Build one (sha256, Grant) pair; ValueError for any key, type or digest out of place."""
    _require(isinstance(entry, dict) and set(entry) == ENTRY_KEYS)
    digest = entry["sha256"]
    _require(isinstance(digest, str) and DIGEST.fullmatch(digest) is not None)
    _require(isinstance(entry["principal"], str) and isinstance(entry["actor_kind"], str))
    grants = entry["grants"]
    _require(isinstance(grants, dict) and set(grants) == GRANT_KEYS)
    _require(isinstance(grants["fleet"], bool))
    return digest, Grant(
        principal=entry["principal"], actor_kind=entry["actor_kind"],
        read=_strings(grants["read"]), ingest=_pairs(grants["ingest"]),
        fleet=grants["fleet"], max_containment=_ceilings(grants["max_containment"]),
        expires_at=_expiry(entry["expires_at"]),
    )


def load_tokens(path: str) -> list:
    """Read the tokens JSON file: a list of objects with keys sha256, principal, actor_kind,
    grants ({read, ingest, fleet, max_containment}) and expires_at.

    The whole file is refused with ValueError when it is not a JSON list, or any entry has a
    key outside that set (so a plaintext-looking token, secret or value key is refused), or a
    sha256 that is not 64 lowercase hex, or a digest listed twice.
    Returns the table: a list of (sha256, Grant).
    """
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    _require(isinstance(doc, list))
    table = [_entry(entry) for entry in doc]
    _require(len({digest for digest, _ in table}) == len(table))
    return table


def _bearer(header: str | None) -> str | None:
    """The token from "Bearer <token>" when it is 16 to 256 printable ASCII characters."""
    if not isinstance(header, str):
        return None
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or TOKEN.fullmatch(token) is None:
        return None
    return token


def authenticate(authorization_header: str | None, table: list, now: datetime) -> Grant | None:
    """Return the Grant for "Bearer <token>" or None.

    The token must be 16 to 256 printable ASCII characters. The digest is compared with
    hmac.compare_digest against every table entry, with no early exit. An entry whose
    expires_at is at or before now yields None. now is a timezone-aware UTC datetime.
    """
    token = _bearer(authorization_header)
    if token is None:
        return None
    digest = hash_token(token)
    found = None
    for stored, grant in table:
        if hmac.compare_digest(stored, digest):
            found = grant
    if found is None:
        return None
    if found.expires_at is not None and stamps.parse_utc(found.expires_at) <= now:
        return None
    return found
