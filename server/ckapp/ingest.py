"""POST /ingest logic: validate and store one feed, or refuse with a constant body."""
from __future__ import annotations

from datetime import datetime

from .auth import Grant
from .config import Config
from .store import Store


def ingest(store: Store, grant: Grant, client: str, body: bytes, config: Config,
           now: datetime) -> tuple[int, bytes]:
    """Return (status, body_bytes). Order of checks:

    len(body) > 256 KiB -> 413; JSON parse failure -> 400; client not configured or
    (client, doc source) not in grant.ingest -> 404 problems.NOT_FOUND; contract.validate
    "feed" failure or unknown major -> 422; wall checks -> 422 (every item client and every
    counts row client equals client; counts level needs items []; titles level needs every
    url None; unattributed needs title, url and project None); seq <= last_seq -> 409; else
    store.replace_feed -> (204, b""). Error bodies are the constants in problems and never
    echo input.
    """
    raise NotImplementedError
