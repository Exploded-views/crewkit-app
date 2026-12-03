"""One sqlite file (WAL) holding the latest feed per (client, source) and item events.

Tables: feeds(client, source, seq, generated_at, collected_at; PK client+source),
items(client, source, id, row_json; PK client+source+id), counts(client, source, open;
PK client+source), item_events(client, item_id, event open|close, at), and
sessions(sha256, grant_json, expires_at; PK sha256): web sessions, by token hash only.
No SQL text in server/ may contain the forbidden database-join keyword (a test greps).
"""
from __future__ import annotations

import json
import sqlite3
import threading

PRAGMAS = frozenset({"journal_mode", "foreign_keys"})
SCHEMA = """
CREATE TABLE IF NOT EXISTS feeds (
    client TEXT NOT NULL, source TEXT NOT NULL, seq INTEGER NOT NULL,
    generated_at TEXT NOT NULL, collected_at TEXT NOT NULL,
    PRIMARY KEY (client, source));
CREATE TABLE IF NOT EXISTS items (
    client TEXT NOT NULL, source TEXT NOT NULL, id TEXT NOT NULL, row_json TEXT NOT NULL,
    PRIMARY KEY (client, source, id),
    FOREIGN KEY (client, source) REFERENCES feeds (client, source) DEFERRABLE INITIALLY DEFERRED);
CREATE TABLE IF NOT EXISTS counts (
    client TEXT NOT NULL, source TEXT NOT NULL, open INTEGER NOT NULL,
    PRIMARY KEY (client, source),
    FOREIGN KEY (client, source) REFERENCES feeds (client, source) DEFERRABLE INITIALLY DEFERRED);
CREATE TABLE IF NOT EXISTS item_events (
    client TEXT NOT NULL, item_id TEXT NOT NULL,
    event TEXT NOT NULL CHECK (event IN ('open', 'close')), at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    sha256 TEXT NOT NULL PRIMARY KEY, grant_json TEXT NOT NULL, expires_at TEXT NOT NULL);
"""
UPSERT_FEED = """
INSERT INTO feeds (client, source, seq, generated_at, collected_at) VALUES (?, ?, ?, ?, ?)
ON CONFLICT (client, source) DO UPDATE SET seq = excluded.seq,
    generated_at = excluded.generated_at, collected_at = excluded.collected_at
"""


def _marks(clients) -> tuple[str, list]:
    """Placeholders and parameters for an IN list; only question marks reach the SQL text."""
    names = sorted(set(clients))
    return ",".join("?" * len(names)), names


class StaleSeq(Exception):
    """A feed's seq is not greater than the stored seq for its (client, source)."""


class Store:
    """A single shared connection guarded by a lock; one writer at a time."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        self._lock = threading.Lock()

    @classmethod
    def open(cls, path: str) -> "Store":
        """The only constructor. Creates tables, enables WAL and foreign_keys."""
        conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(SCHEMA)
        return cls(conn)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def pragma(self, name: str):
        """Read one pragma value from the live connection (for example journal_mode)."""
        if name not in PRAGMAS:
            raise ValueError("pragma not readable")
        with self._lock:
            return self._conn.execute(f"PRAGMA {name}").fetchone()[0]

    def _seq(self, client: str, source: str) -> int | None:
        row = self._conn.execute(
            "SELECT seq FROM feeds WHERE client = ? AND source = ?", (client, source)).fetchone()
        return None if row is None else row[0]

    def _open_ids(self, client: str, source: str) -> set:
        rows = self._conn.execute(
            "SELECT row_json FROM items WHERE client = ? AND source = ?", (client, source))
        return {doc["id"] for doc in map(json.loads, (r[0] for r in rows)) if doc["state"] == "open"}

    def _replace(self, client: str, source: str, feed: dict, now: str) -> None:
        conn = self._conn
        was_open = self._open_ids(client, source)
        conn.execute("DELETE FROM items WHERE client = ? AND source = ?", (client, source))
        conn.execute("DELETE FROM counts WHERE client = ? AND source = ?", (client, source))
        conn.executemany("INSERT INTO items (client, source, id, row_json) VALUES (?, ?, ?, ?)",
                         [(client, source, i["id"], json.dumps(i, sort_keys=True)) for i in feed["items"]])
        conn.executemany("INSERT INTO counts (client, source, open) VALUES (?, ?, ?)",
                         [(c["client"], source, c["open"]) for c in feed["counts"]])
        conn.execute(UPSERT_FEED, (client, source, feed["seq"], feed["generated_at"],
                                   feed["collected_at"]))
        now_open = {i["id"] for i in feed["items"] if i["state"] == "open"}
        events = [(client, item_id, "open", now) for item_id in sorted(now_open - was_open)]
        events += [(client, item_id, "close", now) for item_id in sorted(was_open - now_open)]
        conn.executemany("INSERT INTO item_events (client, item_id, event, at) VALUES (?, ?, ?, ?)",
                         events)

    def replace_feed(self, client: str, source: str, feed: dict, now: str) -> None:
        """In one BEGIN IMMEDIATE transaction: delete and insert items and counts for
        (client, source); upsert feeds (seq, generated_at, collected_at = feed["collected_at"]);
        append an open event (at=now) for each id newly open, and a close event for each id
        that went closed or vanished. A seq not greater than the stored one raises StaleSeq. Any
        exception rolls everything back. A counts row for
        another client breaks the foreign key at commit and rolls back too.
        """
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                last = self._seq(client, source)
                if last is not None and feed["seq"] <= last:
                    raise StaleSeq
                self._replace(client, source, feed, now)
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def last_seq(self, client: str, source: str) -> int | None:
        with self._lock:
            return self._seq(client, source)

    def _select(self, sql: str, clients) -> list:
        """Run sql (with one IN (%s) hole) for the named clients; no clients, no rows."""
        marks, names = _marks(clients)
        if not names:
            return []
        with self._lock:
            return self._conn.execute(sql % marks, names).fetchall()

    def items(self, clients) -> list:
        """Wire-form item dicts (parsed row_json) for the named clients, ordered by id."""
        rows = self._select(
            "SELECT row_json FROM items WHERE client IN (%s) ORDER BY id, client, source", clients)
        return [json.loads(r[0]) for r in rows]

    def counts(self, clients) -> dict:
        """{client: total open} summed over sources, from the counts table."""
        rows = self._select(
            "SELECT client, SUM(open) FROM counts WHERE client IN (%s) GROUP BY client", clients)
        return {client: total for client, total in rows}

    def sources(self, clients) -> list:
        """One dict per (client, source): client, source, seq, generated_at, collected_at."""
        rows = self._select(
            "SELECT client, source, seq, generated_at, collected_at FROM feeds "
            "WHERE client IN (%s) ORDER BY client, source", clients)
        keys = ("client", "source", "seq", "generated_at", "collected_at")
        return [dict(zip(keys, row)) for row in rows]

    def add_session(self, sha256: str, grant: dict, expires_at: str) -> None:
        """Store one web session: the sha256 hex of its token, its grant (a JSON-able dict) and expiry.

        The token itself is never stored.
        """
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions (sha256, grant_json, expires_at) VALUES (?, ?, ?)",
                (sha256, json.dumps(grant, sort_keys=True), expires_at))

    def sessions(self) -> list:
        """Every stored session as {"sha256", "grant", "expires_at"} dicts."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT sha256, grant_json, expires_at FROM sessions").fetchall()
        return [{"sha256": digest, "grant": json.loads(grant), "expires_at": expires}
                for digest, grant, expires in rows]

    def events(self, clients) -> list:
        """Event dicts (client, item_id, event, at) in insertion order."""
        rows = self._select(
            "SELECT client, item_id, event, at FROM item_events WHERE client IN (%s) ORDER BY rowid",
            clients)
        return [dict(zip(("client", "item_id", "event", "at"), row)) for row in rows]
