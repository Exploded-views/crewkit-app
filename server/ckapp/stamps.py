"""UTC timestamp text shared across the server, like 2026-12-02T12:00:00Z."""
from __future__ import annotations

import re
from datetime import datetime, timezone

FORMAT = "%Y-%m-%dT%H:%M:%SZ"
SHAPE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def format_utc(moment: datetime) -> str:
    """Render a timezone-aware datetime as UTC text with seconds."""
    return moment.astimezone(timezone.utc).strftime(FORMAT)


def parse_utc(text: str) -> datetime:
    """Parse strict UTC text (YYYY-MM-DDTHH:MM:SSZ) into an aware datetime; ValueError otherwise."""
    if SHAPE.fullmatch(text) is None:
        raise ValueError("not a UTC timestamp")
    return datetime.strptime(text, FORMAT).replace(tzinfo=timezone.utc)
