"""One sqlite file (WAL) holding the latest feed per (client, source) and item events.

Tables: feeds(client, source, seq, generated_at, collected_at; PK client+source),
items(client, source, id, row_json; PK client+source+id), counts(client, source, open;
PK client+source), item_events(client, item_id, event open|close, at).
No SQL text in server/ may contain the forbidden database-join keyword (a test greps).
"""
from __future__ import annotations


class Store:
    @classmethod
    def open(cls, path: str) -> "Store":
        """The only constructor. Creates tables, enables WAL and foreign_keys."""
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def pragma(self, name: str):
        """Read one pragma value from the live connection (for example journal_mode)."""
        raise NotImplementedError

    def replace_feed(self, client: str, source: str, feed: dict, now: str) -> None:
        """In one BEGIN IMMEDIATE transaction: delete and insert items and counts for
        (client, source); upsert feeds (seq, generated_at, collected_at = feed["collected_at"]);
        append an open event (at=now) for each id newly open, and a close event for each id
        that went closed or vanished. Any exception rolls everything back.
        """
        raise NotImplementedError

    def last_seq(self, client: str, source: str) -> int | None:
        raise NotImplementedError

    def items(self, clients) -> list:
        """Wire-form item dicts (parsed row_json) for the named clients, ordered by id."""
        raise NotImplementedError

    def counts(self, clients) -> dict:
        """{client: total open} summed over sources, from the counts table."""
        raise NotImplementedError

    def sources(self, clients) -> list:
        """One dict per (client, source): client, source, seq, generated_at, collected_at."""
        raise NotImplementedError

    def events(self, clients) -> list:
        """Event dicts (client, item_id, event, at) in insertion order."""
        raise NotImplementedError
