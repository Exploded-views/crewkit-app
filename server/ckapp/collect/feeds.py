"""Build the per-client feeds and refuse to return any that would cross a wall.

One feed per configured client plus "unattributed" (level UNATTRIBUTED_LEVEL), source SOURCE.
Rows come from model.project (called through the module) and model.count_rows semantics:
open and titles clients get their projected items; a counts client gets items [] . Every feed
carries exactly one counts row {client, open: n}, n being zero when nothing is open.
seq is int(now epoch seconds); generated_at and collected_at are now as strict UTC text.
"""
from __future__ import annotations

from datetime import datetime

from .. import contract, ingest, model, stamps
from ..attribution import UNATTRIBUTED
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
    try:
        contract.validate(feed, "feed")
    except ValueError:
        raise FeedError("the feed does not match the contract") from None
    _check_stamps(feed)
    _check_rows(feed, client)
    _check_level(feed, client, level)


def _check_stamps(feed: dict) -> None:
    texts = [feed["generated_at"], feed["collected_at"]]
    texts += [item[key] for item in feed["items"] for key in ingest.ITEM_STAMPS if item[key] is not None]
    try:
        for text in texts:
            stamps.parse_utc(text)
    except ValueError:
        raise FeedError("a timestamp is not strict UTC text") from None


def _check_rows(feed: dict, client: str) -> None:
    items, counts = feed["items"], feed["counts"]
    ids = [item["id"] for item in items]
    if any(row["client"] != client for row in (*items, *counts)):
        raise FeedError("a row names another client")
    if len(counts) > 1 or any(row["open"] < 0 for row in counts):
        raise FeedError("the counts rows are not valid")
    if len(set(ids)) != len(ids):
        raise FeedError("duplicate item ids")


def _check_level(feed: dict, client: str, level: str) -> None:
    items = feed["items"]
    if level == "counts" and items:
        raise FeedError("item rows at counts level")
    if level == "titles" and any(item["url"] is not None for item in items):
        raise FeedError("a url at titles level")
    if client == UNATTRIBUTED and any(item[key] is not None for item in items for key in ingest.REFUSED_TEXT):
        raise FeedError("text on an unattributed item")


def build(items: list[model.Item], portfolio: Portfolio, now: datetime) -> dict[str, dict]:
    """{client: feed} for every configured client and "unattributed".

    now is an aware UTC datetime. Item order within a feed is the input order. An item whose
    client is not configured (and not unattributed) raises FeedError. Each feed is passed
    through check() before it is returned; any failure raises and nothing is returned.
    """
    levels = {**portfolio.containment, UNATTRIBUTED: UNATTRIBUTED_LEVEL}
    if {item.client for item in items} - set(levels):
        raise FeedError("an item names a client that is not configured")
    counts = model.count_rows(items)
    stamp = stamps.format_utc(now)
    built = {}
    for client in sorted(levels):
        rows = (model.project(item, levels[client]) for item in items if item.client == client)
        built[client] = {
            "schema": SCHEMA,
            "generated_at": stamp,
            "source": SOURCE,
            "seq": int(now.timestamp()),
            "collected_at": stamp,
            "items": [row for row in rows if row is not None],
            "counts": [{"client": client, "open": counts.get(client, 0)}],
        }
        check(built[client], client, levels[client])
    return built
