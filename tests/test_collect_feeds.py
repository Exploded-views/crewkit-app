import copy
import dataclasses
import json
import unittest
from datetime import timedelta
from unittest import mock

try:
    from . import helpers as H
    from . import helpers_collect as C
except ImportError:
    import helpers as H
    import helpers_collect as C

from ckapp import contract, model, stamps
from ckapp.collect import feeds, portfolio

EV_IDS = ["ob:el-101", "ob:el-102", "gh:example-org/crewkit-app#17", "gh:example-org/crewkit-app#12",
          "gh:example-org/crewkit-app#16", "ob:em-101", "gh:example-org/crewkit-app#14"]
LEVELS = {"ev": "open", "client-a": "counts", "client-b": "counts", "unattributed": "open"}


class FeedsCase(C.CollectCase):
    def setUp(self):
        super().setUp()
        self.root = self.crew()
        doc = C.portfolio_doc(self.root, self.tmp / "state", self.tmp / "gh-token", self.tmp / "ingest-token")
        self.port = portfolio.load(C.write_portfolio(self.tmp / "portfolio.toml", doc))
        self.items = C.fold_tree(self.root, self.port)
        self.built = feeds.build(self.items, self.port, C.NOW_DT)

    def with_containment(self, client, level):
        changed = dataclasses.replace(self.port.clients[client], containment=level)
        return dataclasses.replace(self.port, clients={**self.port.clients, client: changed})


class GoldenTests(FeedsCase):
    def test_fixture_tree_and_recorded_gh_give_the_golden_feeds(self):
        golden = json.loads(C.GOLDEN_FEEDS.read_text(encoding="utf-8"))
        self.assertEqual(set(self.built), {"ev", "client-a", "client-b", "unattributed"})
        self.assertEqual(self.built, golden)

    def test_structure_independent_of_the_golden_file(self):
        self.assertEqual([i["id"] for i in self.built["ev"]["items"]], EV_IDS)
        for client, (n_items, n_open) in C.SHAPE.items():
            feed = self.built[client]
            self.assertEqual(len(feed["items"]), n_items, client)
            self.assertEqual(feed["counts"], [{"client": client, "open": n_open}], client)
            self.assertTrue(all(i["client"] == client for i in feed["items"]), client)
        waiting = [(i["waiting_since"], i["id"]) for i in self.built["ev"]["items"]]
        self.assertEqual(waiting, sorted(waiting))

    def test_feed_envelope_fields(self):
        seq = int(C.NOW_DT.timestamp())
        self.assertEqual(seq, 1796212800)
        for client, feed in self.built.items():
            self.assertEqual(feed["schema"], "crewkit.owner.feed/v1", client)
            self.assertEqual(feed["source"], "hub", client)
            self.assertEqual(feed["seq"], seq, client)
            self.assertEqual(feed["generated_at"], C.NOW_S, client)
            self.assertEqual(feed["collected_at"], C.NOW_S, client)
            stamps.parse_utc(feed["generated_at"])
            self.assertEqual(set(feed), {"schema", "generated_at", "source", "seq", "collected_at",
                                         "items", "counts"}, client)

    def test_every_feed_validates_and_passes_the_local_check(self):
        for client, feed in self.built.items():
            contract.validate(feed, "feed")
            self.assertIsNone(feeds.check(feed, client, LEVELS[client]), client)

    def test_walled_feeds_are_counts_only(self):
        self.assertEqual(self.built["client-a"]["items"], [])
        self.assertEqual(self.built["client-b"]["items"], [])
        self.assertEqual(self.built["client-a"]["counts"], [{"client": "client-a", "open": 2}])
        self.assertEqual(self.built["client-b"]["counts"], [{"client": "client-b", "open": 1}])

    def test_no_canary_or_skipped_text_in_any_feed(self):
        text = json.dumps(self.built, sort_keys=True)
        self.assertNotIn("CANARY", text)
        self.assertNotIn("SKIPPED-owner-file", text)
        self.assertNotIn("client-a/", json.dumps(self.built["ev"]))
        for key in ("client-a", "client-b", "unattributed"):
            self.assertNotIn("CANARY", json.dumps(self.built[key]), key)

    def test_unattributed_items_carry_no_text(self):
        (row,) = self.built["unattributed"]["items"]
        self.assertEqual(row["id"], "ob:hx-103")
        self.assertEqual((row["title"], row["url"], row["project"]), (None, None, None))
        self.assertNotIn("unrelated hub question", json.dumps(self.built))

    def test_build_is_deterministic(self):
        self.assertEqual(feeds.build(self.items, self.port, C.NOW_DT), self.built)

    def test_a_later_now_gives_a_higher_seq_and_new_stamps(self):
        later = feeds.build(self.items, self.port, C.NOW_DT + timedelta(seconds=90))
        for client in self.built:
            self.assertEqual(later[client]["seq"], self.built[client]["seq"] + 90)
            self.assertEqual(later[client]["generated_at"], "2026-12-02T12:01:30Z")
            self.assertEqual(later[client]["collected_at"], "2026-12-02T12:01:30Z")


class BuildRuleTests(FeedsCase):
    def test_a_titles_client_gets_titles_without_urls(self):
        built = feeds.build(self.items, self.with_containment("ev", "titles"), C.NOW_DT)
        rows = built["ev"]["items"]
        self.assertEqual([r["id"] for r in rows], EV_IDS)
        self.assertTrue(all(r["url"] is None for r in rows))
        self.assertEqual([r["title"] for r in rows], [r["title"] for r in self.built["ev"]["items"]])
        self.assertEqual(built["ev"]["counts"], self.built["ev"]["counts"])
        self.assertIsNone(feeds.check(built["ev"], "ev", "titles"))

    def test_a_counts_client_that_is_not_walled_still_gets_counts_only(self):
        built = feeds.build(self.items, self.with_containment("ev", "counts"), C.NOW_DT)
        self.assertEqual(built["ev"]["items"], [])
        self.assertEqual(built["ev"]["counts"], [{"client": "ev", "open": 5}])

    def test_no_items_gives_zero_counts_for_every_feed(self):
        built = feeds.build([], self.port, C.NOW_DT)
        self.assertEqual(set(built), {"ev", "client-a", "client-b", "unattributed"})
        for client, feed in built.items():
            self.assertEqual(feed["items"], [], client)
            self.assertEqual(feed["counts"], [{"client": client, "open": 0}], client)

    def test_an_item_for_an_unconfigured_client_raises(self):
        stray = dataclasses.replace(self.items[0], client="client-z")
        with self.assertRaises(feeds.FeedError):
            feeds.build([*self.items, stray], self.port, C.NOW_DT)

    def test_build_raises_when_the_projection_leaks_a_url(self):
        real = model.project

        def leaky(item, level):
            row = real(item, "open")
            row["url"] = "https://example.invalid/leak"
            return row

        with mock.patch.object(model, "project", leaky):
            with self.assertRaises(feeds.FeedError):
                feeds.build(self.items, self.with_containment("ev", "titles"), C.NOW_DT)

    def test_build_raises_when_an_unattributed_row_keeps_its_text(self):
        real = model.project

        def leaky(item, level):
            row = real(item, level)
            if item.client == "unattributed":
                row["title"] = "unrelated hub question"
            return row

        with mock.patch.object(model, "project", leaky):
            with self.assertRaises(feeds.FeedError):
                feeds.build(self.items, self.port, C.NOW_DT)


class LocalWallCheckTests(FeedsCase):
    def feed(self, client):
        return copy.deepcopy(self.built[client])

    def bad(self, label, client, level, mutate):
        feed = self.feed(client)
        mutate(feed)
        with self.assertRaises(feeds.FeedError, msg=label) as ctx:
            feeds.check(feed, client, level)
        self.assertNotIn("CANARY", str(ctx.exception), label)

    def test_a_walled_counts_feed_with_an_item_row(self):
        def add_item(feed):
            row = copy.deepcopy(self.built["ev"]["items"][0])
            row["client"] = "client-a"
            row["title"] = "CANARY-client-a-9"
            feed["items"].append(row)

        self.bad("counts with item", "client-a", "counts", add_item)

    def test_an_open_feed_checked_at_titles_refuses_urls(self):
        self.bad("titles with url", "ev", "titles", lambda feed: None)

    def test_unattributed_rows_with_text(self):
        for field in ("title", "url", "project"):
            self.bad("unattributed " + field, "unattributed", "open",
                     lambda feed, field=field: feed["items"][0].update({field: "CANARY-client-a-8"}))

    def test_rows_for_another_client(self):
        self.bad("item client", "ev", "open", lambda f: f["items"][0].update(client="client-a"))
        self.bad("counts client", "ev", "open", lambda f: f.update(counts=[{"client": "client-a", "open": 1}]))

    def test_counts_rules(self):
        self.bad("two counts rows", "ev", "open",
                 lambda f: f["counts"].append({"client": "ev", "open": 1}))
        self.bad("negative open", "ev", "open", lambda f: f.update(counts=[{"client": "ev", "open": -1}]))

    def test_duplicate_item_ids(self):
        self.bad("duplicate ids", "ev", "open",
                 lambda f: f["items"].append(copy.deepcopy(f["items"][0])))

    def test_non_strict_stamps(self):
        for field in ("generated_at", "collected_at"):
            for value in ("2026-12-02T12:00Z", "zzCANARY-client-a-1", "2026-12-02 12:00:00Z", ""):
                self.bad(f"{field} {value!r}", "ev", "open", lambda f, field=field, value=value: f.update({field: value}))
        for field in ("opened_at", "waiting_since", "due", "closed_at"):
            self.bad("item " + field, "ev", "open",
                     lambda f, field=field: f["items"][1].update({field: "2026-12-02T12:00Z"}))

    def test_schema_violations(self):
        self.bad("extra key", "ev", "open", lambda f: f.update(extra=1))
        self.bad("missing seq", "ev", "open", lambda f: f.pop("seq"))
        self.bad("unknown major", "ev", "open", lambda f: f.update(schema="crewkit.owner.feed/v2"))
        self.bad("seq as text", "ev", "open", lambda f: f.update(seq="1"))
        self.bad("item key", "ev", "open", lambda f: f["items"][0].update(extra=1))

    def test_a_clean_feed_returns_none_at_each_allowed_level(self):
        ev = self.feed("ev")
        self.assertIsNone(feeds.check(ev, "ev", "open"))
        titled = feeds.build(self.items, self.with_containment("ev", "titles"), C.NOW_DT)["ev"]
        self.assertIsNone(feeds.check(titled, "ev", "titles"))
        self.assertIsNone(feeds.check(self.feed("client-b"), "client-b", "counts"))

    def test_feed_error_is_a_value_error(self):
        self.assertTrue(issubclass(feeds.FeedError, ValueError))


if __name__ == "__main__":
    unittest.main()
