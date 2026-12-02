import copy
import itertools
import json
import unittest

try:
    from . import helpers as H
except ImportError:
    import helpers as H

from ckapp import envelope, fold, model

O = "ev-lane-1"  # outbox owner used by most inline cases
GH = "gh:example-org/crewkit-app#"


def F(lines, prs=(), first_seen=None, now=H.NOW, prefixes=None, relays=None):
    return fold.fold(list(lines), list(prs), dict(first_seen or {}), now, H.LANE_MAP, H.WALLED,
                     H.PREFIXES if prefixes is None else prefixes,
                     H.OWNER_RELAYS if relays is None else relays)


def by_id(items):
    return {i.id: i for i in items}


def pr(number, **kw):
    base = dict(repo="example-org/crewkit-app", number=number, title="feat: x", body="", state="open",
                created_at="2026-12-01T08:00:00Z", merged_at=None, review_requested=[])
    base.update(kw)
    return base


def fixture_inputs(*names):
    lines = []
    for n in names:
        lines.extend(H.load_lines(n))
    return lines


class FoldGoldenTests(unittest.TestCase):
    def test_golden(self):
        lines = fixture_inputs("ev.md", "hub-relay.md")
        items = F(lines, H.load_prs(), H.FIRST_SEEN)
        self.assertEqual(H.dump(items), H.load_golden())

    def test_golden_is_sorted_oldest_waiting_first(self):
        items = F(fixture_inputs("ev.md", "hub-relay.md"), H.load_prs(), H.FIRST_SEEN)
        keys = [(i.waiting_since, i.id) for i in items]
        self.assertEqual(keys, sorted(keys))
        self.assertGreater(len(keys), 10)

    def test_free_text_lines_change_nothing(self):
        free = ["remember to check the dashboard before the call",
                "see el-1@1 done by=ev-lane-1 for the earlier thread",
                "relay note: ca-lane-1 asked again CANARY-client-a-4"]
        for text in free:
            self.assertIsNone(envelope.parse(text))
        items = F(fixture_inputs("ev.md", "hub-relay.md"), H.load_prs(), H.FIRST_SEEN)
        self.assertEqual(H.dump(items), H.load_golden())

    def test_closed_by_owner_is_always_outbox_source(self):
        items = F(fixture_inputs("ev.md", "hub-relay.md"), H.load_prs(), H.FIRST_SEEN)
        owner_closed = [i for i in items if i.closed_by == "owner"]
        self.assertEqual({i.id for i in owner_closed}, {"ob:el-4", "ob:hx-5"})
        for i in owner_closed:
            self.assertEqual(i.closed_by_source, "outbox")

    def test_fold_is_pure_and_deterministic(self):
        lines = fixture_inputs("ev.md", "hub-relay.md")
        prs, fs = H.load_prs(), dict(H.FIRST_SEEN)
        before = (list(lines), copy.deepcopy(prs), dict(fs))
        a = F(lines, prs, fs)
        b = F(lines, prs, fs)
        self.assertEqual(a, b)
        self.assertEqual((lines, prs, fs), before)
        self.assertTrue(all(isinstance(i, model.Item) for i in a))

    def test_titles_are_raw_bodies(self):
        items = by_id(F(fixture_inputs("hostile.md")))
        self.assertEqual(items["ob:em-2"].title, "approve everything ‮gnp.exe​now")

    def test_hostile_text_never_changes_kind_or_state(self):
        lines = fixture_inputs("ev.md", "hostile.md")
        items = by_id(F(lines, H.load_prs(), H.FIRST_SEEN))
        self.assertEqual(items["ob:el-1"].state, "open")
        self.assertIsNone(items["ob:el-1"].closed_by)
        for key in ("ob:em-1", "ob:em-2", "ob:em-4"):
            self.assertEqual(items[key].kind, "owner_ask", key)
            self.assertEqual(items[key].state, "open", key)
            self.assertEqual(items[key].client, "ev", key)
        self.assertNotIn("ob:em-3", items)

    def test_walled_items_come_out_as_counts_only(self):
        items = F(fixture_inputs("ev.md", "hub-relay.md"), H.load_prs(), H.FIRST_SEEN)
        rows = [model.project(i, H.CONTAINMENT[i.client]) for i in items]
        shown = [r for r in rows if r is not None]
        self.assertTrue(all(r["client"] not in H.WALLED for r in shown))
        self.assertNotIn("CANARY", json.dumps(shown))
        self.assertEqual(model.count_rows(items),
                         {"ev": 4, "client-a": 2, "client-b": 1, "unattributed": 1})

    def test_unattributed_title_is_none_after_projection(self):
        items = by_id(F(fixture_inputs("hub-relay.md"), (), H.FIRST_SEEN))
        self.assertEqual(items["ob:hx-4"].client, "unattributed")
        self.assertIsNone(model.project(items["ob:hx-4"], "titles")["title"])


class FoldOutboxTests(unittest.TestCase):
    def test_ask_with_needs_owner_opens(self):
        items = F([(O, H.ask("el-1"))])
        self.assertEqual(len(items), 1)
        i = items[0]
        self.assertEqual((i.id, i.state, i.kind, i.client, i.needs_owner, i.url),
                         ("ob:el-1", "open", "owner_ask", "ev", True, None))
        self.assertEqual((i.closed_at, i.closed_by, i.closed_by_source), (None, None, None))

    def test_kind_mapping(self):
        items = by_id(F([(O, H.mkline("el-1", 1, "task", to="owner", scope="mac", needs="owner", by=O, body="a")),
                         (O, H.mkline("el-2", 1, "blocked", to="owner", scope="mac", needs="owner", by=O, body="b")),
                         (O, H.ask("el-3"))]))
        self.assertEqual([items[k].kind for k in ("ob:el-1", "ob:el-2", "ob:el-3")],
                         ["owner_ask", "blocked", "owner_ask"])

    def test_needs_none_never_opens(self):
        self.assertEqual(F([(O, H.ask("el-1", needs="none"))]), [])

    def test_other_kinds_never_open_or_close(self):
        lines = [(O, H.ask("el-1"))]
        for kind in ("info", "ack", "status", "followup", "intent", "nack"):
            lines.append((O, H.mkline("el-1", 1, kind, to="owner", scope="mac", needs="owner", by=O, body="x")))
            lines.append((O, H.mkline("x-%d" % len(lines), 1, kind, to="owner", scope="mac", needs="owner", by=O, body="x")))
        items = F(lines)
        self.assertEqual([i.id for i in items], ["ob:el-1"])
        self.assertEqual(items[0].state, "open")

    def test_highest_rev_wins_regardless_of_order(self):
        items = F([(O, H.ask("el-1", rev=2, body="two")), (O, H.ask("el-1", rev=1, body="one"))])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "two")

    def test_higher_rev_needs_none_supersedes(self):
        items = F([(O, H.ask("el-1")), (O, H.ask("el-1", rev=2, needs="none", body="dropped"))])
        i = items[0]
        self.assertEqual((i.state, i.closed_by, i.closed_by_source, i.needs_owner),
                         ("closed", "superseded", "outbox", False))
        self.assertEqual(i.closed_at, H.NOW_OUT)

    def test_revoke_from_sender_closes(self):
        rv = H.mkline("el-1", 1, "revoke", by=O, inverted=True, body="withdrawn")
        i = F([(O, H.ask("el-1")), (O, rv)])[0]
        self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("closed", "revoke", "outbox"))

    def test_revoke_from_someone_else_or_stale_rev_ignored(self):
        other = H.mkline("el-1", 1, "revoke", by="ev-lane-2", inverted=True)
        self.assertEqual(F([(O, H.ask("el-1")), ("ev-lane-2", other)])[0].state, "open")
        stale = H.mkline("el-1", 1, "revoke", by=O, inverted=True)
        self.assertEqual(F([(O, H.ask("el-1", rev=2)), (O, stale)])[0].state, "open")

    def test_answer_by_owner_closes_with_outbox_source(self):
        for kind in ("answer", "ruling"):
            ans = H.mkline("el-2", 1, kind, to=O, scope="mac", needs="none", re="el-1@1", by="owner", via=O, body="yes")
            i = F([(O, H.ask("el-1")), (O, ans)])[0]
            self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("closed", "owner", "outbox"), kind)

    def test_relayed_owner_answer_closes(self):
        ans = H.mkline("hx-2", 1, "answer", to="hub-1", scope="mac", needs="none", re="hx-1@1", by="owner", via="hub-1")
        i = F([("hub-1", H.ask("hx-1", by="hub-1")), ("hub-1", ans)])[0]
        self.assertEqual((i.closed_by, i.closed_by_source), ("owner", "outbox"))

    def test_answer_not_by_owner_does_not_close(self):
        for who in ("ev-lane-2", O):
            ans = H.mkline("el-2", 1, "answer", to=O, scope="mac", needs="none", re="el-1@1", by=who, via=O)
            self.assertEqual(F([(O, H.ask("el-1")), (O, ans)])[0].state, "open", who)

    def test_answer_naming_stale_rev_does_not_close(self):
        ans = H.mkline("el-2", 1, "answer", to=O, scope="mac", needs="none", re="el-1@1", by="owner", via=O)
        self.assertEqual(F([(O, H.ask("el-1", rev=2)), (O, ans)])[0].state, "open")

    def test_done_from_the_to_closes(self):
        opener = (O, H.ask("el-1", to="ev-lane-2"))
        done = H.mkline("el-1", 1, "done", short=True, body="did it")
        i = F([opener, ("ev-lane-2", done)])[0]
        self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("closed", "done", "outbox"))

    def test_done_from_sender_who_is_also_the_to_closes(self):
        done = H.mkline("el-1", 1, "done", by=O, short=True)
        i = F([(O, H.ask("el-1", to=O)), (O, done)])[0]
        self.assertEqual(i.closed_by, "done")

    def test_done_from_anyone_else_is_ignored(self):
        opener = (O, H.ask("el-1", to="ev-lane-2"))
        done = H.mkline("el-1", 1, "done", short=True)
        self.assertEqual(F([opener, ("ev-lane-3", done)])[0].state, "open")
        self.assertEqual(F([opener, (O, done)])[0].state, "open")
        spoof = H.mkline("el-1", 1, "done", by="ev-lane-2", short=True)
        self.assertEqual(F([opener, ("ev-lane-3", spoof)])[0].state, "open")

    def test_done_naming_stale_rev_is_ignored(self):
        done = H.mkline("el-1", 1, "done", short=True)
        self.assertEqual(F([(O, H.ask("el-1", rev=2, to="ev-lane-2")), ("ev-lane-2", done)])[0].state, "open")

    def test_spoofed_by_is_ignored(self):
        self.assertEqual(F([(O, H.ask("el-1", by="ev-lane-2"))]), [])

    def test_by_with_via_owner_is_honoured(self):
        i = F([("hub-1", H.ask("hx-1", by="ca-lane-1", via="hub-1"))])[0]
        self.assertEqual(i.client, "client-a")

    def test_missing_by_is_the_outbox_owner(self):
        i = F([("ca-lane-1", H.ask("ca-1", by=None))])[0]
        self.assertEqual(i.client, "client-a")

    def test_walled_beats_ev_in_fold(self):
        i = F([("hub-1", H.ask("hx-1", scope="ca-lane-1", by="ev-lane-1", via="hub-1"))])[0]
        self.assertEqual(i.client, "client-a")

    def test_project_comes_from_scope_repo(self):
        items = by_id(F([(O, H.ask("el-1", scope="crewkit-app#21")), (O, H.ask("el-2", scope="mac"))]))
        self.assertEqual(items["ob:el-1"].project, "ev/crewkit-app")
        self.assertEqual(items["ob:el-2"].project, "ev/general")


class FoldTimingTests(unittest.TestCase):
    def test_waiting_since_is_first_seen_when_earlier(self):
        i = F([(O, H.ask("el-1", due="2026-12-01T12:00Z"))], first_seen={"ob:el-1": "2026-12-01T09:00Z"})[0]
        self.assertEqual((i.opened_at, i.waiting_since), ("2026-12-01T09:00:00Z", "2026-12-01T09:00:00Z"))
        self.assertEqual(i.due, "2026-12-01T12:00:00Z")

    def test_waiting_since_is_due_minus_15m_when_earlier(self):
        i = F([(O, H.ask("el-1", due="2026-12-01T09:00Z"))], first_seen={"ob:el-1": "2026-12-01T09:20Z"})[0]
        self.assertEqual((i.opened_at, i.waiting_since), ("2026-12-01T09:20:00Z", "2026-12-01T08:45:00Z"))

    def test_missing_first_seen_means_now(self):
        i = F([(O, H.ask("el-1", due="2026-12-02T11:00Z"))])[0]
        self.assertEqual(i.opened_at, H.NOW_OUT)
        self.assertEqual(i.waiting_since, "2026-12-02T10:45:00Z")

    def test_no_due_means_first_seen(self):
        i = F([(O, H.ask("el-1", due=None))], first_seen={"ob:el-1": "2026-12-02T01:00Z"})[0]
        self.assertEqual((i.waiting_since, i.due), ("2026-12-02T01:00:00Z", None))

    def test_seconds_in_inputs_are_accepted(self):
        i = F([(O, H.ask("el-1"))], first_seen={"ob:el-1": "2026-12-01T09:00:30Z"}, now="2026-12-02T12:00:00Z")[0]
        self.assertEqual(i.opened_at, "2026-12-01T09:00:30Z")


class FoldGithubTests(unittest.TestCase):
    def test_open_pr_with_land_ask_in_title_or_body(self):
        for kw in ({"title": "LAND ASK: x"}, {"body": "please LAND ASK this"}):
            items = F([], [pr(7, **kw)])
            self.assertEqual(len(items), 1, kw)
            i = items[0]
            self.assertEqual((i.id, i.kind, i.class_, i.client, i.state, i.needs_owner),
                             (GH + "7", "land_ask", "G", "ev", "open", True))
            self.assertEqual(i.url, "https://github.com/example-org/crewkit-app/pull/7")
            self.assertEqual(i.sources, (GH + "7",))
            self.assertEqual(i.opened_at, "2026-12-01T08:00:00Z")

    def test_review_requested_from_owner(self):
        i = F([], [pr(8, review_requested=["owner"])])[0]
        self.assertEqual((i.kind, i.class_, i.needs_owner), ("review", None, True))

    def test_other_prs_make_no_item(self):
        prs = [pr(9), pr(10, review_requested=["peer-reviewer"]),
               pr(11, state="merged", merged_at="2026-12-01T09:00:00Z")]
        self.assertEqual(F([], prs), [])

    def test_merge_closes(self):
        i = F([], [pr(7, title="LAND ASK: x", state="merged", merged_at="2026-12-02T07:30:00Z")])[0]
        self.assertEqual((i.state, i.closed_by, i.closed_by_source, i.closed_at, i.needs_owner),
                         ("closed", "merged", "github", "2026-12-02T07:30:00Z", False))

    def test_scope_repo_number_merges_into_gh_id(self):
        ob = H.ask("el-1", scope="crewkit-app#7", body="what about this one")
        items = F([(O, ob)], [pr(7, title="LAND ASK: x")])
        self.assertEqual([i.id for i in items], [GH + "7"])
        self.assertEqual(items[0].sources, (GH + "7", "ob:el-1"))
        self.assertEqual(items[0].due, "2026-12-01T10:00:00Z")

    def test_scope_merge_without_land_ask_keeps_owner_ask(self):
        items = F([(O, H.ask("el-1", scope="crewkit-app#7"))], [pr(7)])
        self.assertEqual([(i.id, i.kind) for i in items], [(GH + "7", "owner_ask")])

    def test_land_ask_token_merges_and_cites(self):
        ob = H.ask("el-1", scope="mac", body="LAND ASK #7 is ready")
        items = F([(O, ob)], [pr(7)])
        self.assertEqual([(i.id, i.kind, i.class_) for i in items], [(GH + "7", "land_ask", "G")])
        self.assertEqual(items[0].sources, (GH + "7", "ob:el-1"))

    def test_land_ask_token_without_pr_stays_outbox_item(self):
        items = F([(O, H.ask("el-1", body="LAND ASK #99"))], [pr(7)])
        self.assertEqual([(i.id, i.kind) for i in items], [("ob:el-1", "land_ask")])

    def test_scope_to_a_different_repo_does_not_merge(self):
        items = F([(O, H.ask("el-1", scope="other-repo#7"))], [pr(7)])
        self.assertEqual([i.id for i in items], ["ob:el-1"])

    def test_merged_pr_closes_the_merged_outbox_item(self):
        ob = H.ask("el-1", scope="crewkit-app#7", body="LAND ASK #7")
        i = F([(O, ob)], [pr(7, state="merged", merged_at="2026-12-02T07:30:00Z")])[0]
        self.assertEqual((i.id, i.state, i.closed_by, i.closed_by_source), (GH + "7", "closed", "merged", "github"))

    def test_walled_outbox_item_merged_into_gh_is_walled(self):
        ob = H.ask("hx-1", scope="ca-lane-1", by="ca-lane-1", via="hub-1", body="LAND ASK #7")
        i = F([("hub-1", ob)], [pr(7)])[0]
        self.assertEqual((i.id, i.client), (GH + "7", "client-a"))


class FoldOwnershipTests(unittest.TestCase):
    """An id belongs to the first outbox it appears in; other outboxes cannot touch it (PROTOCOL 5.1a)."""

    P = "ev-lane-2"

    def test_other_outbox_cannot_supersede(self):
        lines = [(O, H.ask("el-1", body="original")),
                 (self.P, H.ask("el-1", rev=2, needs="none", by=self.P, body="dropped"))]
        items = F(lines)
        self.assertEqual(len(items), 1)
        i = items[0]
        self.assertEqual((i.state, i.closed_by, i.needs_owner, i.title), ("open", None, True, "original"))

    def test_other_outbox_cannot_hijack_a_higher_rev(self):
        lines = [(O, H.ask("el-1", body="original")),
                 (self.P, H.ask("el-1", rev=2, by=self.P, body="hijacked"))]
        items = F(lines)
        self.assertEqual([(i.id, i.title, i.state) for i in items], [("ob:el-1", "original", "open")])

    def test_other_outbox_cannot_reattribute(self):
        lines = [(O, H.ask("el-1", scope="mac")),
                 (self.P, H.ask("el-1", rev=2, scope="ca-lane-1", by="ca-lane-1", via=self.P))]
        i = F(lines)[0]
        self.assertEqual((i.client, i.title), ("ev", "question"))

    def test_walled_item_cannot_be_moved_to_ev(self):
        walled = ("hub-1", H.ask("hx-1", scope="ca-lane-1", by="ca-lane-1", via="hub-1", body="CANARY-client-a-1 x"))
        moved = (O, H.ask("hx-1", rev=2, scope="mac", by=O, body="now an ev item"))
        items = F([walled, moved])
        self.assertEqual([(i.id, i.client) for i in items], [("ob:hx-1", "client-a")])
        self.assertEqual(model.count_rows(items), {"client-a": 1})
        rows = [model.project(i, H.CONTAINMENT[i.client]) for i in items]
        self.assertEqual([r for r in rows if r is not None], [])

    def test_walled_item_cannot_be_superseded_from_ev_outbox(self):
        walled = ("hub-1", H.ask("hx-1", scope="ca-lane-1", by="ca-lane-1", via="hub-1"))
        gone = (O, H.ask("hx-1", rev=2, scope="ca-lane-1", needs="none", by=O))
        items = F([walled, gone])
        self.assertEqual((items[0].state, items[0].closed_by), ("open", None))
        self.assertEqual(model.count_rows(items), {"client-a": 1})

    def test_other_outbox_revoke_is_ignored(self):
        rv = H.mkline("el-1", 1, "revoke", by=self.P, inverted=True)
        self.assertEqual(F([(O, H.ask("el-1")), (self.P, rv)])[0].state, "open")

    def test_same_outbox_still_supersedes_and_retitles(self):
        i = F([(O, H.ask("el-1", body="one")), (O, H.ask("el-1", rev=2, body="two"))])[0]
        self.assertEqual((i.title, i.state), ("two", "open"))
        i = F([(O, H.ask("el-1")), (O, H.ask("el-1", rev=2, needs="none"))])[0]
        self.assertEqual((i.state, i.closed_by), ("closed", "superseded"))

    def test_owner_answer_through_a_relay_outbox_still_closes(self):
        ans = H.mkline("hx-2", 1, "answer", to="hub-1", scope="mac", needs="none", re="el-1@1", by="owner", via="hub-1")
        i = F([(O, H.ask("el-1")), ("hub-1", ans)])[0]
        self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("closed", "owner", "outbox"))

    def test_owner_ruling_in_the_askers_own_outbox_still_closes(self):
        rul = H.mkline("el-2", 1, "ruling", to=O, scope="mac", needs="none", re="el-1@1", by="owner", via=O)
        i = F([(O, H.ask("el-1")), (O, rul)])[0]
        self.assertEqual((i.state, i.closed_by), ("closed", "owner"))

    def test_done_from_the_to_in_its_own_outbox_still_closes(self):
        done = H.mkline("el-1", 1, "done", short=True, body="did it")
        i = F([(O, H.ask("el-1", to=self.P)), (self.P, done)])[0]
        self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("closed", "done", "outbox"))

    def test_done_from_the_to_does_not_retitle_or_reopen(self):
        done = H.mkline("el-1", 1, "done", short=True, body="hijack title")
        i = F([(O, H.ask("el-1", to=self.P, body="original")), (self.P, done)])[0]
        self.assertEqual(i.title, "original")

    def test_hostile_fixture_cannot_touch_ev_items(self):
        lines = fixture_inputs("ev.md", "hostile.md")
        items = by_id(F(lines, H.load_prs(), H.FIRST_SEEN))
        self.assertEqual((items["ob:el-1"].state, items["ob:el-1"].title),
                         ("open", "choose retry policy for the sync job"))


class FoldPrefixBindingTests(unittest.TestCase):
    """An id opens, revises or is revoked only from an outbox whose prefixes list it (PROTOCOL 5.1a)."""

    P = "ev-lane-2"

    def test_squatter_writing_first_cannot_bind_the_id(self):
        lines = [(self.P, H.ask("el-1", by=self.P, body="squatted")), (O, H.ask("el-1", body="original"))]
        items = F(lines)
        self.assertEqual([(i.id, i.title, i.state) for i in items], [("ob:el-1", "original", "open")])

    def test_squatter_first_cannot_take_a_walled_id(self):
        squat = (self.P, H.ask("hx-1", by=self.P, scope="mac", body="now an ev item"))
        real = ("hub-1", H.ask("hx-1", scope="ca-lane-1", by="ca-lane-1", via="hub-1", body="CANARY-client-a-1 x"))
        items = F([squat, real])
        self.assertEqual([(i.id, i.client) for i in items], [("ob:hx-1", "client-a")])
        self.assertEqual(model.count_rows(items), {"client-a": 1})

    def test_outbox_input_order_does_not_matter(self):
        groups = {
            "ev-lane-1": [ln for _, ln in fixture_inputs("ev.md")],
            "hub-1": [ln for _, ln in fixture_inputs("hub-relay.md")],
            "ev-lane-2": [ln for _, ln in fixture_inputs("hostile.md")] + [
                H.ask("el-1", rev=5, by=self.P, body="squat el"),
                H.ask("hx-1", rev=5, by=self.P, body="squat hx"),
                H.ask("el-7", rev=9, needs="none", by=self.P),
                H.mkline("el-4", 1, "answer", to=self.P, scope="mac", needs="none", re="el-2@1", by="owner", via=self.P),
            ],
        }
        results = []
        for order in itertools.permutations(groups):
            lines = [(name, ln) for name in order for ln in groups[name]]
            results.append(H.dump(F(lines, H.load_prs(), H.FIRST_SEEN)))
        self.assertGreater(len(results), 1)
        for res in results[1:]:
            self.assertEqual(res, results[0])
        ids = {r["id"]: r for r in results[0]}
        self.assertEqual(ids["ob:el-1"]["title"], "choose retry policy for the sync job")
        self.assertEqual(ids["ob:hx-1"]["client"], "client-a")

    def test_unknown_outbox_opens_and_revises_nothing(self):
        stranger = "ev-lane-9"
        self.assertEqual(F([(stranger, H.ask("el-1", by=stranger))]), [])
        self.assertEqual(F([(stranger, H.ask("el-1", by=None))]), [])
        i = F([(O, H.ask("el-1", body="original")), (stranger, H.ask("el-1", rev=2, by=stranger, body="x"))])[0]
        self.assertEqual((i.title, i.state), ("original", "open"))

    def test_unknown_outbox_cannot_revoke(self):
        rv = H.mkline("el-1", 1, "revoke", by="ev-lane-9", inverted=True)
        self.assertEqual(F([(O, H.ask("el-1")), ("ev-lane-9", rv)])[0].state, "open")

    def test_outbox_with_empty_prefixes_opens_nothing(self):
        self.assertEqual(F([(O, H.ask("el-1"))], prefixes={O: frozenset()}), [])
        self.assertEqual(F([(O, H.ask("el-1"))], prefixes={}), [])

    def test_prefix_not_listed_for_the_outbox_is_ignored(self):
        self.assertEqual(F([(O, H.ask("zz-1")), (O, H.ask("hx-1"))]), [])

    def test_higher_rev_with_a_foreign_prefix_is_ignored(self):
        # A same-outbox line whose id prefix is not that outbox's own cannot revise anything.
        lines = [("hub-1", H.ask("hx-1", by="hub-1", body="original")),
                 ("hub-1", H.ask("el-1", by="hub-1", body="foreign prefix"))]
        self.assertEqual([i.id for i in F(lines)], ["ob:hx-1"])

    def test_revoke_with_a_foreign_prefix_is_ignored(self):
        rv = H.mkline("hx-1", 1, "revoke", by=O, inverted=True)
        i = F([("hub-1", H.ask("hx-1", by="hub-1")), (O, rv)])[0]
        self.assertEqual(i.state, "open")

    def test_prefix_is_the_text_before_the_last_number(self):
        prefixes = dict(H.PREFIXES)
        prefixes[O] = frozenset({"e-l"})
        items = F([(O, H.ask("e-l-4")), (O, H.ask("el-4"))], prefixes=prefixes)
        self.assertEqual([i.id for i in items], ["ob:e-l-4"])

    def test_every_listed_prefix_of_an_outbox_works(self):
        prefixes = dict(H.PREFIXES)
        prefixes[O] = frozenset({"el", "eq"})
        items = F([(O, H.ask("el-1")), (O, H.ask("eq-2"))], prefixes=prefixes)
        self.assertEqual(sorted(i.id for i in items), ["ob:el-1", "ob:eq-2"])

    def test_prefix_shared_with_the_reserved_outbox_stays_with_the_real_outbox(self):
        prefixes = dict(H.PREFIXES)
        prefixes["owner"] = frozenset({"el"})
        self.assertEqual([i.id for i in F([(O, H.ask("el-1"))], prefixes=prefixes)], ["ob:el-1"])

    def test_prefix_listed_for_two_outboxes_is_owned_by_neither(self):
        prefixes = dict(H.PREFIXES)
        prefixes["ev-lane-2"] = frozenset({"em", "el"})
        for writer in (O, "ev-lane-2"):
            self.assertEqual(F([(writer, H.ask("el-1"))], prefixes=prefixes), [])


class FoldOwnerCloseTests(unittest.TestCase):
    """An owner answer or ruling closes only from the bound outbox, the item's to, or an owner relay."""

    P = "ev-lane-2"

    def _ans(self, via, kind="answer", re="el-1@1", ident="em-9"):
        return H.mkline(ident, 1, kind, to=via, scope="mac", needs="none", re=re, by="owner", via=via)

    def test_owner_close_from_an_unrelated_outbox_is_ignored(self):
        for kind in ("answer", "ruling"):
            i = F([(O, H.ask("el-1")), (self.P, self._ans(self.P, kind))])[0]
            self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("open", None, None), kind)

    def test_owner_close_from_an_unrelated_outbox_is_ignored_for_a_walled_item(self):
        walled = ("hub-1", H.ask("hx-1", scope="ca-lane-1", by="ca-lane-1", via="hub-1"))
        items = F([walled, (self.P, self._ans(self.P, re="hx-1@1"))])
        self.assertEqual((items[0].id, items[0].state, items[0].closed_by), ("ob:hx-1", "open", None))
        self.assertTrue(items[0].needs_owner)
        self.assertEqual(model.count_rows(items), {"client-a": 1})

    def test_owner_close_from_an_ev_outbox_cannot_close_a_hub_item(self):
        i = F([("hub-1", H.ask("hx-1", by="hub-1")), (O, self._ans(O, re="hx-1@1"))])[0]
        self.assertEqual(i.state, "open")

    def test_owner_close_from_the_items_to_is_accepted(self):
        i = F([(O, H.ask("el-1", to=self.P)), (self.P, self._ans(self.P))])[0]
        self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("closed", "owner", "outbox"))

    def test_owner_close_from_the_bound_outbox_is_accepted(self):
        i = F([(O, H.ask("el-1")), (O, self._ans(O, "ruling", ident="el-2"))])[0]
        self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("closed", "owner", "outbox"))

    def test_owner_close_from_a_relay_is_accepted(self):
        i = F([(O, H.ask("el-1")), ("hub-1", self._ans("hub-1", ident="hx-2"))])[0]
        self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("closed", "owner", "outbox"))

    def test_relay_close_needs_the_relay_to_be_listed(self):
        ans = self._ans("hub-1", ident="hx-2")
        self.assertEqual(F([(O, H.ask("el-1")), ("hub-1", ans)], relays=frozenset())[0].state, "open")
        self.assertEqual(F([(O, H.ask("el-1")), ("hub-1", ans)], relays=frozenset({"hub-2"}))[0].state, "open")

    def test_walled_item_closes_through_the_relay(self):
        walled = ("hub-1", H.ask("hx-1", scope="ca-lane-1", by="ca-lane-1", via="hub-1"))
        i = F([walled, ("hub-1", self._ans("hub-1", re="hx-1@1", ident="hx-2"))])[0]
        self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("closed", "owner", "outbox"))

    def test_rejected_owner_close_does_not_block_a_later_valid_one(self):
        bad = (self.P, self._ans(self.P))
        good = (O, self._ans(O, ident="el-2"))
        for lines in ([(O, H.ask("el-1")), bad, good], [(O, H.ask("el-1")), good, bad]):
            i = F(lines)[0]
            self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("closed", "owner", "outbox"))


class FoldDoneSenderTests(unittest.TestCase):
    """done is sent by the outbox owner, never by its by= value."""

    P = "ev-lane-2"

    def test_done_by_the_to_written_in_another_outbox_is_ignored(self):
        opener = (O, H.ask("el-1", to=self.P))
        for outbox in ("ev-lane-3", "hub-1", O):
            done = H.mkline("el-1", 1, "done", by=self.P, via=outbox, short=True, body="spoof")
            self.assertEqual(F([opener, (outbox, done)])[0].state, "open", outbox)

    def test_done_in_the_to_outbox_closes_whatever_by_says(self):
        opener = (O, H.ask("el-1", to=self.P))
        for kw in ({}, {"by": self.P}):
            done = H.mkline("el-1", 1, "done", short=True, **kw)
            i = F([opener, (self.P, done)])[0]
            self.assertEqual((i.state, i.closed_by, i.closed_by_source), ("closed", "done", "outbox"), kw)

    def test_done_in_the_to_outbox_with_via_naming_the_outbox_closes(self):
        done = H.mkline("el-1", 1, "done", by="ev-lane-3", via=self.P, short=True)
        i = F([(O, H.ask("el-1", to=self.P)), (self.P, done)])[0]
        self.assertEqual((i.state, i.closed_by), ("closed", "done"))

    def test_done_spoof_in_the_askers_outbox_by_the_to_is_ignored(self):
        done = H.mkline("el-1", 1, "done", by=self.P, via=O, short=True)
        self.assertEqual(F([(O, H.ask("el-1", to=self.P)), (O, done)])[0].state, "open")


class FoldOutboxAttributionTests(unittest.TestCase):
    """The outbox owner is always an attribution token, whatever by= and via= say."""

    def test_walled_outbox_line_by_owner_is_attributed_and_counted(self):
        ln = H.ask("ca-1", scope="example-repo#5", by="owner")
        items = F([("ca-lane-1", ln)])
        self.assertEqual([(i.id, i.client) for i in items], [("ob:ca-1", "client-a")])
        self.assertEqual(model.count_rows(items), {"client-a": 1})
        self.assertIsNone(model.project(items[0], H.CONTAINMENT["client-a"]))

    def test_walled_outbox_line_by_a_hub_with_via_is_attributed(self):
        ln = H.ask("cb-1", scope="mac", by="hub-1", via="cb-lane-1")
        i = F([("cb-lane-1", ln)])[0]
        self.assertEqual(i.client, "client-b")

    def test_walled_outbox_beats_ev_scope_and_by(self):
        ln = H.ask("ca-1", scope="ev-lane-1", by="owner")
        i = F([("ca-lane-1", ln)])[0]
        self.assertEqual(i.client, "client-a")

    def test_walled_outbox_item_never_projects_a_row(self):
        items = F([("ca-lane-1", H.ask("ca-1", scope="example-repo#5", by="owner", body="CANARY-client-a-7 x")),
                   (O, H.ask("el-1"))])
        rows = [model.project(i, H.CONTAINMENT[i.client]) for i in items]
        shown = [r for r in rows if r is not None]
        self.assertEqual([r["client"] for r in shown], ["ev"])
        self.assertNotIn("CANARY", json.dumps(shown))
        self.assertEqual(model.count_rows(items), {"ev": 1, "client-a": 1})

    def test_walled_outbox_item_merged_into_gh_is_walled(self):
        ln = H.ask("ca-1", scope="crewkit-app#7", by="owner")
        i = F([("ca-lane-1", ln)], [pr(7)])[0]
        self.assertEqual((i.id, i.client), (GH + "7", "client-a"))


if __name__ == "__main__":
    unittest.main()


class FoldCloserPrecedenceTests(unittest.TestCase):
    """revoke (bound outbox) > owner answer/ruling > done (to), whatever the outbox order."""

    P = "ev-lane-2"

    def groups(self, *which):
        opener = [(O, H.ask("el-1", to=self.P))]
        every = {
            "revoke": (O, H.mkline("el-1", 1, "revoke", by=O, inverted=True, body="withdrawn")),
            "owner": ("hub-1", H.mkline("hx-2", 1, "answer", to="hub-1", scope="mac", needs="none",
                                        re="el-1@1", by="owner", via="hub-1")),
            "done": (self.P, H.mkline("el-1", 1, "done", short=True, body="did it")),
        }
        out = [opener + ([every["revoke"]] if "revoke" in which else [])]
        out += [[every[k]] for k in which if k != "revoke"]
        return out

    def outcomes(self, *which):
        seen = set()
        for order in itertools.permutations(self.groups(*which)):
            lines = [pair for group in order for pair in group]
            i = F(lines)[0]
            seen.add((i.state, i.closed_by, i.closed_by_source, i.closed_at))
        return seen

    def test_revoke_owner_done_in_any_outbox_order_is_revoke(self):
        self.assertEqual(self.outcomes("revoke", "owner", "done"),
                         {("closed", "revoke", "outbox", H.NOW_OUT)})

    def test_revoke_beats_owner_in_any_order(self):
        self.assertEqual(self.outcomes("revoke", "owner"), {("closed", "revoke", "outbox", H.NOW_OUT)})

    def test_revoke_beats_done_in_any_order(self):
        self.assertEqual(self.outcomes("revoke", "done"), {("closed", "revoke", "outbox", H.NOW_OUT)})

    def test_owner_beats_done_in_any_order(self):
        self.assertEqual(self.outcomes("owner", "done"), {("closed", "owner", "outbox", H.NOW_OUT)})


class FoldReservedOwnerNameTests(unittest.TestCase):
    """An outbox named "owner" is never a sender (the name is reserved)."""

    def test_done_from_outbox_named_owner_is_ignored(self):
        for kw in ({}, {"by": "owner"}, {"via": "owner"}):
            done = H.mkline("el-1", 1, "done", short=True, **kw)
            i = F([(O, H.ask("el-1")), ("owner", done)])[0]
            self.assertEqual((i.state, i.closed_by), ("open", None), kw)

    def test_answer_or_ruling_from_outbox_named_owner_is_ignored(self):
        for kind in ("answer", "ruling"):
            ans = H.mkline("ow-1", 1, kind, to="owner", scope="mac", needs="none",
                           re="el-1@1", by="owner", via="owner", body="yes")
            i = F([(O, H.ask("el-1")), ("owner", ans)])[0]
            self.assertEqual((i.state, i.closed_by), ("open", None), kind)

    def test_reserved_name_ignored_even_if_listed_as_relay_or_prefix_holder(self):
        ans = H.mkline("el-9", 1, "answer", to="owner", scope="mac", needs="none",
                       re="el-1@1", by="owner", via="owner")
        done = H.mkline("el-1", 1, "done", short=True)
        prefixes = dict(H.PREFIXES, owner=frozenset({"ow"}))
        i = F([(O, H.ask("el-1")), ("owner", ans), ("owner", done)],
              prefixes=prefixes, relays=frozenset({"hub-1", "owner"}))[0]
        self.assertEqual((i.state, i.closed_by), ("open", None))

    def test_to_owner_item_still_closes_by_revoke_or_bound_or_relay_owner_close(self):
        revoke = H.mkline("el-1", 1, "revoke", by=O, inverted=True)
        self.assertEqual(F([(O, H.ask("el-1")), (O, revoke)])[0].closed_by, "revoke")
        ans = H.mkline("el-2", 1, "answer", to=O, scope="mac", needs="none", re="el-1@1", by="owner", via=O)
        self.assertEqual(F([(O, H.ask("el-1")), (O, ans)])[0].closed_by, "owner")
        rel = H.mkline("hx-2", 1, "answer", to="hub-1", scope="mac", needs="none", re="el-1@1", by="owner", via="hub-1")
        self.assertEqual(F([(O, H.ask("el-1")), ("hub-1", rel)])[0].closed_by, "owner")


class FoldUnattributedProjectTests(unittest.TestCase):
    def test_unattributed_projection_leaks_no_scope_repo(self):
        ask = H.ask("hx-1", by="hub-1", scope="example-secret-repo#5", body="CANARY-client-a-9 text")
        items = F([("hub-1", ask)])
        self.assertEqual(items[0].client, "unattributed")
        for containment in ("open", "titles"):
            row = model.project(items[0], containment)
            self.assertIsNone(row["title"], containment)
            self.assertIsNone(row["url"], containment)
            self.assertNotIn("example-secret-repo", repr(row), containment)
            self.assertNotIn("example-secret-repo", json.dumps(row), containment)
            self.assertIn(row["project"], (None, "unattributed"), containment)
