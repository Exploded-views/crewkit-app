import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from . import helpers_api as A
except ImportError:
    import helpers_api as A

from ckapp import ingest, problems
from ckapp import store as store_mod

CANARY = "CANARY-client-a-7"
BAD_STAMPS = ("zzCANARY-client-a-1", "", "2026-12-02T12:00:00+00:00", "2026-12-02 12:00:00Z",
              "2026-12-02T12:00:00.5Z", "2026-12-02T12:00:00z", "2026-12-02T12:00Z",
              "2026-12-2T1:00:00Z", " 2026-12-02T12:00:00Z", "2026-12-02T12:00:00Z ")
SOURCES = [("ev", "outbox"), ("client-a", "outbox"), ("client-b", "outbox"),
           ("unattributed", "outbox")]


class IngestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = A.make_config(tmp.name, levels={**A.LEVELS, "client-b": "titles"})
        self.store = store_mod.Store.open(str(Path(tmp.name) / "status.sqlite"))
        self.addCleanup(self.store.close)
        self.grant = A.make_grant(ingest=SOURCES, ceilings=dict(A.LEVELS))

    def post(self, client, doc, grant=None, raw=None):
        body = raw if raw is not None else A.body_of(doc)
        return ingest.ingest(self.store, grant or self.grant, client, body, self.config, A.NOW_DT)

    def assert_unchanged(self, client="ev"):
        self.assertIsNone(self.store.last_seq(client, "outbox"))
        self.assertEqual(self.store.items([client]), [])

    def ev_feed(self, seq=1, **kw):
        return A.make_feed("ev", "outbox", seq, items=[A.make_item("ob:el-1", "ev")],
                           counts=[{"client": "ev", "open": 1}], **kw)

    def test_valid_feed_is_stored(self):
        self.assertEqual(self.post("ev", self.ev_feed()), (204, b""))
        self.assertEqual(self.store.last_seq("ev", "outbox"), 1)
        self.assertEqual([i["id"] for i in self.store.items(["ev"])], ["ob:el-1"])
        self.assertEqual(self.store.counts(["ev"]), {"ev": 1})

    def test_valid_walled_titles_and_unattributed_feeds(self):
        counts_feed = A.make_feed("client-a", "outbox", 1, counts=[{"client": "client-a", "open": 3}])
        self.assertEqual(self.post("client-a", counts_feed), (204, b""))
        self.assertEqual(self.store.counts(["client-a"]), {"client-a": 3})
        titles = A.make_feed("client-b", "outbox", 1, items=[A.make_item("ob:cb-1", "client-b")])
        self.assertEqual(self.post("client-b", titles), (204, b""))
        bare = A.make_item("ob:hx-1", "unattributed", title=None, project=None, url=None)
        self.assertEqual(self.post("unattributed", A.make_feed("unattributed", "outbox", 1,
                                                               items=[bare])), (204, b""))

    def test_equal_and_lower_seq_conflict(self):
        self.assertEqual(self.post("ev", self.ev_feed(seq=5))[0], 204)
        for seq in (5, 4, 0):
            self.assertEqual(self.post("ev", self.ev_feed(seq=seq)), (409, problems.CONFLICT), seq)
        self.assertEqual(self.post("ev", self.ev_feed(seq=6)), (204, b""))
        self.assertEqual(self.store.last_seq("ev", "outbox"), 6)

    def test_422_cases_leave_store_unchanged(self):
        good = self.ev_feed()
        cases = {}
        major = copy.deepcopy(good)
        major["schema"] = "crewkit.owner.feed/v2"
        cases["unknown major"] = ("ev", major)
        extra = copy.deepcopy(good)
        extra["extra"] = 1
        cases["extra field"] = ("ev", extra)
        mismatch = copy.deepcopy(good)
        mismatch["items"][0]["client"] = "client-a"
        cases["item client mismatch"] = ("ev", mismatch)
        row = copy.deepcopy(good)
        row["counts"] = [{"client": "client-a", "open": 1}]
        cases["counts client mismatch"] = ("ev", row)
        walled = A.make_feed("client-a", "outbox", 1, items=[A.make_item("ob:ca-1", "client-a")])
        cases["counts client with items"] = ("client-a", walled)
        url = A.make_feed("client-b", "outbox", 1,
                          items=[A.make_item("ob:cb-1", "client-b", url="https://example.invalid/b")])
        cases["titles client with url"] = ("client-b", url)
        for field in ("title", "url", "project"):
            item = A.make_item("ob:hx-1", "unattributed", title=None, project=None, url=None)
            item[field] = "text"
            cases["unattributed " + field] = (
                "unattributed", A.make_feed("unattributed", "outbox", 1, items=[item]))
        for label, (client, doc) in cases.items():
            self.assertEqual(self.post(client, doc), (422, problems.UNPROCESSABLE), label)
            self.assertIsNone(self.store.last_seq(client, "outbox"), label)
            self.assertEqual(self.store.items([client]), [], label)

    def test_bad_feed_stamps_refused(self):
        for field in ("generated_at", "collected_at"):
            for bad in BAD_STAMPS:
                doc = self.ev_feed()
                doc[field] = bad
                self.assertEqual(self.post("ev", doc), (422, problems.UNPROCESSABLE), (field, bad))
                self.assert_unchanged("ev")
        walled = A.make_feed("client-a", "outbox", 1, counts=[{"client": "client-a", "open": 1}],
                             collected_at="zz" + CANARY)
        self.assertEqual(self.post("client-a", walled), (422, problems.UNPROCESSABLE))
        self.assert_unchanged("client-a")

    def test_bad_item_stamps_refused(self):
        for field in ("opened_at", "waiting_since", "due", "closed_at"):
            for bad in BAD_STAMPS:
                item = A.make_item("ob:el-1", "ev")
                item[field] = bad
                doc = A.make_feed("ev", "outbox", 1, items=[item],
                                  counts=[{"client": "ev", "open": 1}])
                self.assertEqual(self.post("ev", doc), (422, problems.UNPROCESSABLE), (field, bad))
                self.assert_unchanged("ev")

    def test_strict_stamps_and_null_optionals_accepted(self):
        item = A.make_item("ob:el-1", "ev", state="closed", needs_owner=False,
                           due="2026-12-03T00:00:00Z", closed_at="2026-12-02T11:00:00Z",
                           closed_by="owner", closed_by_source="outbox")
        doc = A.make_feed("ev", "outbox", 1, items=[item, A.make_item("ob:el-2", "ev")],
                          counts=[{"client": "ev", "open": 1}])
        self.assertEqual(self.post("ev", doc), (204, b""))

    def test_duplicate_ids_and_bad_counts_refused(self):
        twin = [A.make_item("ob:el-1", "ev"), A.make_item("ob:el-1", "ev", title="other")]
        cases = {
            "duplicate item ids": A.make_feed("ev", "outbox", 1, items=twin,
                                              counts=[{"client": "ev", "open": 1}]),
            "two counts rows": A.make_feed("ev", "outbox", 1, counts=[
                {"client": "ev", "open": 1}, {"client": "ev", "open": 2}]),
            "negative open": A.make_feed("ev", "outbox", 1, counts=[{"client": "ev", "open": -7}]),
        }
        for label, doc in cases.items():
            self.assertEqual(self.post("ev", doc), (422, problems.UNPROCESSABLE), label)
            self.assert_unchanged("ev")
        walled = A.make_feed("client-a", "outbox", 1, counts=[{"client": "client-a", "open": -1}])
        self.assertEqual(self.post("client-a", walled), (422, problems.UNPROCESSABLE))
        self.assert_unchanged("client-a")

    def test_stale_seq_found_inside_the_store_is_409(self):
        # Simulates the race: last_seq read an old value, then another ingest committed.
        self.assertEqual(self.post("ev", self.ev_feed(seq=5))[0], 204)
        with mock.patch.object(self.store, "last_seq", return_value=None):
            for seq in (5, 3):
                self.assertEqual(self.post("ev", self.ev_feed(seq=seq)),
                                 (409, problems.CONFLICT), seq)
        self.assertEqual(self.store.last_seq("ev", "outbox"), 5)

    def test_wall_checks_run_before_seq_check(self):
        self.assertEqual(self.post("ev", self.ev_feed(seq=5))[0], 204)
        bad = self.ev_feed(seq=2)
        bad["items"][0]["client"] = "client-a"
        self.assertEqual(self.post("ev", bad), (422, problems.UNPROCESSABLE))

    def test_unknown_ungranted_and_unconfigured_all_404_same_bytes(self):
        narrow = A.make_grant(ingest=[("ev", "outbox")], ceilings=dict(A.LEVELS))
        results = {
            "ungranted client": self.post("client-a", A.make_feed("client-a", "outbox", 1), narrow),
            "ungranted source": self.post("ev", A.make_feed("ev", "gh", 1), narrow),
            "unknown client": self.post("nope", A.make_feed("nope", "outbox", 1)),
            "marker client": self.post(CANARY, A.make_feed("ev", "outbox", 1)),
            "no grants": self.post("ev", self.ev_feed(), A.make_grant()),
        }
        for label, result in results.items():
            self.assertEqual(result, (404, problems.NOT_FOUND), label)

    def test_404_beats_422(self):
        narrow = A.make_grant(ingest=[("ev", "outbox")], ceilings=dict(A.LEVELS))
        bad = A.make_feed("client-b", "outbox", 1)
        bad["extra"] = 1
        self.assertEqual(self.post("client-b", bad, narrow), (404, problems.NOT_FOUND))

    def test_413_over_cap_and_boundary(self):
        cap = problems.MAX_BODY
        self.assertEqual(cap, 256 * 1024)
        self.assertEqual(self.post("ev", None, raw=b"x" * (cap + 1)), (413, problems.TOO_LARGE))
        self.assertEqual(self.post("ev", None, raw=b"x" * cap), (400, problems.BAD_REQUEST))

    def test_400_bad_json(self):
        for raw in (b"{not json " + CANARY.encode(), b"", b"\xff\xfe\x00", b'{"a": '):
            self.assertEqual(self.post("ev", None, raw=raw), (400, problems.BAD_REQUEST), raw)
            self.assertNotIn(CANARY.encode(), self.post("ev", None, raw=raw)[1])

    def test_error_bodies_never_echo_input(self):
        doc = self.ev_feed()
        doc[CANARY] = CANARY
        doc["items"][0]["title"] = CANARY
        results = [
            self.post("ev", doc),
            self.post(CANARY, doc),
            self.post("ev", None, raw=CANARY.encode()),
            self.post("ev", None, raw=CANARY.encode() * 100000),
        ]
        seq_doc = self.ev_feed()
        seq_doc["items"][0]["title"] = CANARY
        self.post("ev", seq_doc)
        results.append(self.post("ev", seq_doc))
        statuses = [r[0] for r in results]
        self.assertEqual(statuses, [422, 404, 400, 413, 409])
        for status, body in results:
            self.assertNotIn(CANARY.encode(), body)


if __name__ == "__main__":
    unittest.main()
