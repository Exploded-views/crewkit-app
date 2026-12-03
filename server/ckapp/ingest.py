"""POST /ingest logic: validate and store one feed, or refuse with a constant body."""
from __future__ import annotations

import json
from datetime import datetime

from . import contract, problems, stamps
from .auth import Grant
from .config import RESERVED_CLIENT, Config
from .store import StaleSeq, Store

REFUSED_TEXT = ("title", "url", "project")
ITEM_STAMPS = ("opened_at", "waiting_since", "due", "closed_at")


def _granted(grant: Grant, config: Config, client: str, doc) -> bool:
    """True when client is configured and the grant may ingest (client, doc source)."""
    source = doc.get("source") if isinstance(doc, dict) else None
    return client in config.clients and isinstance(source, str) and (client, source) in grant.ingest


def _breaches_wall(client: str, level: str, doc: dict) -> bool:
    """True when the feed carries a row for another client or more than its level allows."""
    items, counts = doc["items"], doc["counts"]
    if any(row["client"] != client for row in (*items, *counts)):
        return True
    if level == "counts" and items:
        return True
    if level == "titles" and any(row["url"] is not None for row in items):
        return True
    return client == RESERVED_CLIENT and any(
        row[field] is not None for row in items for field in REFUSED_TEXT)


def _stamps_ok(doc: dict) -> bool:
    """True when every feed and item timestamp is strict UTC text (null optionals pass)."""
    texts = [doc["generated_at"], doc["collected_at"]]
    texts += [item[key] for item in doc["items"] for key in ITEM_STAMPS if item[key] is not None]
    try:
        for text in texts:
            stamps.parse_utc(text)
    except ValueError:
        return False
    return True


def _malformed(doc: dict) -> bool:
    """True for duplicate item ids, more than one counts row, or a negative open count."""
    ids = [item["id"] for item in doc["items"]]
    counts = doc["counts"]
    return len(set(ids)) != len(ids) or len(counts) > 1 or any(row["open"] < 0 for row in counts)


def ingest(store: Store, grant: Grant, client: str, body: bytes, config: Config,
           now: datetime) -> tuple[int, bytes]:
    """Return (status, body_bytes). Order of checks:

    len(body) > 256 KiB -> 413; JSON parse failure -> 400; client not configured or
    (client, doc source) not in grant.ingest -> 404 problems.NOT_FOUND; contract.validate
    "feed" failure or unknown major -> 422; a timestamp that is not strict UTC text, a duplicate item
    id, more than one counts row or a negative open -> 422; wall checks -> 422 (every item client and every
    counts row client equals client; counts level needs items []; titles level needs every
    url None; unattributed needs title, url and project None); store.replace_feed raising StaleSeq
    (seq not greater than the stored one, checked inside its transaction) -> 409; else (204, b""). Error bodies are the constants in problems and never
    echo input.
    """
    if len(body) > problems.MAX_BODY:
        return 413, problems.TOO_LARGE
    try:
        doc = json.loads(body)
    except (ValueError, RecursionError):
        return 400, problems.BAD_REQUEST
    if not _granted(grant, config, client, doc):
        return 404, problems.NOT_FOUND
    try:
        contract.validate(doc, "feed")
    except ValueError:
        return 422, problems.UNPROCESSABLE
    if not _stamps_ok(doc) or _malformed(doc):
        return 422, problems.UNPROCESSABLE
    if _breaches_wall(client, config.clients[client], doc):
        return 422, problems.UNPROCESSABLE
    try:
        store.replace_feed(client, doc["source"], doc, stamps.format_utc(now))
    except StaleSeq:
        return 409, problems.CONFLICT
    return 204, b""
