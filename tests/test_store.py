import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

try:
    from . import helpers_api as A
except ImportError:
    import helpers_api as A

from ckapp import store as store_mod

T1 = "2026-12-02T12:00:00Z"
T2 = "2026-12-02T12:05:00Z"
T3 = "2026-12-02T12:10:00Z"
T4 = "2026-12-02T12:15:00Z"


def closed(id, client="ev", **kw):
    return A.make_item(id, client, state="closed", needs_owner=False, closed_at=T2,
                       closed_by="owner", closed_by_source="outbox", **kw)


class StoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "status.sqlite")
        self.store = store_mod.Store.open(self.path)
        self.addCleanup(self.store.close)

    def feed(self, items, seq=1, client="ev", source="outbox", counts=None, now=T1, **kw):
        doc = A.make_feed(client, source, seq, items=items,
                          counts=counts if counts is not None else [], **kw)
        self.store.replace_feed(client, source, doc, now)
        return doc

    def events(self, client="ev"):
        return [(e["item_id"], e["event"], e["at"]) for e in self.store.events([client])]

    def test_open_creates_tables(self):
        conn = sqlite3.connect(self.path)
        try:
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
        self.assertTrue({"feeds", "items", "counts", "item_events"} <= names)

    def test_wal_and_foreign_keys(self):
        conn = sqlite3.connect(self.path)
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
        finally:
            conn.close()
        self.assertEqual(str(self.store.pragma("journal_mode")).lower(), "wal")
        self.assertEqual(int(self.store.pragma("foreign_keys")), 1)

    def test_round_trip(self):
        items = [A.make_item("ob:el-2", "ev", url="https://example.invalid/2"),
                 A.make_item("ob:el-1", "ev")]
        self.feed(items, seq=7, counts=[{"client": "ev", "open": 2}], collected_at=T1)
        self.assertEqual(self.store.items(["ev"]), sorted(items, key=lambda i: i["id"]))
        self.assertEqual(self.store.counts(["ev"]), {"ev": 2})
        self.assertEqual(self.store.last_seq("ev", "outbox"), 7)
        self.assertEqual(self.store.sources(["ev"]), [{
            "client": "ev", "source": "outbox", "seq": 7, "generated_at": A.NOW_S,
            "collected_at": T1}])

    def test_last_seq_none_and_per_pair(self):
        self.assertIsNone(self.store.last_seq("ev", "outbox"))
        self.feed([], seq=3)
        self.feed([], seq=9, source="gh")
        self.assertEqual(self.store.last_seq("ev", "outbox"), 3)
        self.assertEqual(self.store.last_seq("ev", "gh"), 9)
        self.assertIsNone(self.store.last_seq("client-a", "outbox"))

    def snapshot(self):
        every = ["ev", "client-a"]
        return json.dumps([self.store.items(every), self.store.counts(every),
                           self.store.sources(every), self.store.events(every)], sort_keys=True)

    def test_replace_feed_refuses_a_stale_seq_and_changes_nothing(self):
        self.feed([A.make_item("ob:el-1", "ev")], seq=5, counts=[{"client": "ev", "open": 1}])
        before = self.snapshot()
        self.assertTrue(issubclass(store_mod.StaleSeq, Exception))
        for seq in (5, 4, 0):
            doc = A.make_feed("ev", "outbox", seq, items=[A.make_item("ob:el-9", "ev")],
                              counts=[{"client": "ev", "open": 9}])
            with self.assertRaises(store_mod.StaleSeq, msg=seq):
                self.store.replace_feed("ev", "outbox", doc, T2)
            self.assertEqual(self.snapshot(), before, seq)
        self.assertEqual(self.store.last_seq("ev", "outbox"), 5)
        # the store is still usable, and another pair keeps its own seq
        self.feed([], seq=1, source="gh")
        self.feed([A.make_item("ob:el-2", "ev")], seq=6, now=T3)
        self.assertEqual(self.store.last_seq("ev", "outbox"), 6)

    def test_reads_are_limited_to_named_clients(self):
        self.feed([A.make_item("ob:el-1", "ev")], counts=[{"client": "ev", "open": 1}])
        self.feed([], client="client-a", counts=[{"client": "client-a", "open": 4}])
        self.assertEqual(self.store.counts(["client-a"]), {"client-a": 4})
        self.assertEqual(self.store.counts(["ev", "client-a"]), {"ev": 1, "client-a": 4})
        self.assertEqual(self.store.items(["client-a"]), [])
        self.assertEqual(self.store.items([]), [])
        self.assertEqual(self.store.counts([]), {})
        self.assertEqual(self.store.sources([]), [])
        self.assertEqual([s["client"] for s in self.store.sources(["client-a"])], ["client-a"])

    def test_counts_sum_over_sources(self):
        self.feed([], counts=[{"client": "ev", "open": 2}])
        self.feed([], source="gh", counts=[{"client": "ev", "open": 3}])
        self.assertEqual(self.store.counts(["ev"]), {"ev": 5})

    def test_replace_drops_old_rows_and_keeps_other_pairs(self):
        self.feed([A.make_item("ob:el-1", "ev"), A.make_item("ob:el-2", "ev")], seq=1,
                  counts=[{"client": "ev", "open": 2}])
        self.feed([A.make_item("ob:el-9", "ev")], seq=1, source="gh")
        self.feed([A.make_item("ob:el-2", "ev")], seq=2, counts=[{"client": "ev", "open": 1}])
        ids = sorted(i["id"] for i in self.store.items(["ev"]))
        self.assertEqual(ids, ["ob:el-2", "ob:el-9"])
        self.assertEqual(self.store.counts(["ev"]), {"ev": 1})
        self.assertEqual(self.store.last_seq("ev", "outbox"), 2)
        self.assertEqual(self.store.last_seq("ev", "gh"), 1)

    def test_events_open_close_vanish(self):
        self.feed([A.make_item("ob:el-1", "ev"), A.make_item("ob:el-2", "ev"),
                   closed("ob:el-3")], seq=1, now=T1)
        self.assertEqual(sorted(self.events()),
                         [("ob:el-1", "open", T1), ("ob:el-2", "open", T1)])
        # el-1 stays open (no new event), el-2 goes closed, el-3 stays closed.
        self.feed([A.make_item("ob:el-1", "ev"), closed("ob:el-2"), closed("ob:el-3")],
                  seq=2, now=T2)
        self.assertEqual(self.events()[2:], [("ob:el-2", "close", T2)])
        # el-1 vanishes.
        self.feed([closed("ob:el-2")], seq=3, now=T3)
        self.assertEqual(self.events()[3:], [("ob:el-1", "close", T3)])
        # reopen after close.
        self.feed([A.make_item("ob:el-2", "ev")], seq=4, now=T4)
        self.assertEqual(self.events()[4:], [("ob:el-2", "open", T4)])
        self.assertEqual(len(self.events()), 5)

    def test_events_not_cross_pair_or_client(self):
        self.feed([A.make_item("ob:el-1", "ev")], seq=1, now=T1)
        self.feed([A.make_item("ob:ca-1", "client-a")], client="client-a", seq=1, now=T1)
        self.assertEqual(self.events("ev"), [("ob:el-1", "open", T1)])
        self.assertEqual(self.events("client-a"), [("ob:ca-1", "open", T1)])
        self.assertEqual(self.store.events(["ev", "client-a"]).__len__(), 2)

    def test_rollback_on_mid_transaction_failure(self):
        old = [A.make_item("ob:el-1", "ev"), A.make_item("ob:el-2", "ev")]
        self.feed(old, seq=1, counts=[{"client": "ev", "open": 2}], now=T1)
        before = (self.store.items(["ev"]), self.store.counts(["ev"]),
                  self.store.sources(["ev"]), self.store.events(["ev"]))
        bad = A.make_item("ob:el-8", "ev")
        bad["title"] = object()  # cannot be stored as JSON
        doc = A.make_feed("ev", "outbox", 2, items=[A.make_item("ob:el-7", "ev"), bad],
                          counts=[{"client": "ev", "open": 9}])
        with self.assertRaises(Exception):
            self.store.replace_feed("ev", "outbox", doc, T2)
        after = (self.store.items(["ev"]), self.store.counts(["ev"]),
                 self.store.sources(["ev"]), self.store.events(["ev"]))
        self.assertEqual(json.dumps(before, sort_keys=True), json.dumps(after, sort_keys=True))
        self.assertEqual(self.store.last_seq("ev", "outbox"), 1)

    def test_store_usable_after_failed_replace(self):
        bad = A.make_item("ob:el-8", "ev")
        bad["title"] = object()
        doc = A.make_feed("ev", "outbox", 1, items=[bad])
        with self.assertRaises(Exception):
            self.store.replace_feed("ev", "outbox", doc, T1)
        self.feed([A.make_item("ob:el-1", "ev")], seq=1)
        self.assertEqual(self.store.last_seq("ev", "outbox"), 1)

    def test_no_forbidden_sql_keyword_in_server_sources(self):
        hits = []
        for path in sorted((A.H.ROOT / "server").rglob("*.py")):
            if "attach" in path.read_text(encoding="utf-8").lower():
                hits.append(path.name)
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
