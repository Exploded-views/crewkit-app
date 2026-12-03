"""Build the per-client feeds and refuse to return any that would cross a wall.

One feed per configured client plus "unattributed" (level UNATTRIBUTED_LEVEL), source SOURCE.
Rows come from model.project (called through the module) and model.count_rows semantics:
open and titles clients get their projected items; a counts client gets items [] . Every feed
carries exactly one counts row {client, open: n}, n being zero when nothing is open.
seq is int(now epoch seconds); generated_at and collected_at are now as strict UTC text.
"""
from __future__ import annotations

from datetime import datetime

from .. import model
from .portfolio import Portfolio

SCHEMA = "crewkit.owner.feed/v1"
SOURCE = "hub"
UNATTRIBUTED_LEVEL = "open"


class FeedError(ValueError):
    """A feed that must not be posted. The message never carries item text."""


def check(feed: dict, client: str, level: str) -> None:
    """Raise FeedError unless feed is safe for client at level (open, titles or counts).

    Checks: contract.validate(feed, "feed") (a ValueError becomes FeedError); generated_at,
    collected_at and every item stamp strict UTC (stamps.parse_utc); every item and counts row
    names client; at most one counts row and none negative; no duplicate item ids; level counts
    needs items []; level titles needs every url None; client "unattributed" needs title, url
    and project None on every item. Returns None for a clean feed.
    """
    raise NotImplementedError


def build(items: list[model.Item], portfolio: Portfolio, now: datetime) -> dict[str, dict]:
    """{client: feed} for every configured client and "unattributed".

    now is an aware UTC datetime. Item order within a feed is the input order. An item whose
    client is not configured (and not unattributed) raises FeedError. Each feed is passed
    through check() before it is returned; any failure raises and nothing is returned.
    """
    raise NotImplementedError
