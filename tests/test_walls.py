import unittest

try:
    from . import helpers_api as A
except ImportError:
    import helpers_api as A

from ckapp import walls

EXPECTED = {
    ("open", "open"): "open", ("open", "titles"): "titles",
    ("open", "counts"): "counts", ("open", "typed"): "counts",
    ("titles", "open"): "titles", ("titles", "titles"): "titles",
    ("titles", "counts"): "counts", ("titles", "typed"): "counts",
    ("counts", "open"): "counts", ("counts", "titles"): "counts",
    ("counts", "counts"): "counts", ("counts", "typed"): "counts",
}
ALL = A.ALL_CLIENTS
OWNER = dict(A.LEVELS)


def owner(**kw):
    return A.make_grant(fleet=True, ceilings=kw.get("ceilings", OWNER), principal="p-owner")


def reader(read=("ev",), ceilings=None):
    return A.make_grant(read=read, ceilings=ceilings or {"ev": "open"}, principal="p-reader")


def home(**kw):
    body = {"schema": "crewkit.owner.home/v1", "generated_at": A.NOW_S, "needs": [],
            "counts": [], "blocked": [], "landed_today": []}
    body.update(kw)
    return body


def needs(items):
    return {"schema": "crewkit.owner.needs/v1", "generated_at": A.NOW_S, "items": items,
            "next_cursor": None}


def meta(clients=(), sources=()):
    return {"schema": "crewkit.owner.meta/v1", "generated_at": A.NOW_S, "version": "0.1.0",
            "accepted_majors": ["v1"], "clients": list(clients),
            "sources": [{"source": s, "collected_at": None, "stale": True} for s in sources]}


class EffectiveTests(unittest.TestCase):
    def test_full_table(self):
        self.assertEqual(len(EXPECTED), 12)
        for (level, ceiling), want in EXPECTED.items():
            self.assertEqual(walls.effective(level, ceiling), want, (level, ceiling))

    def test_missing_ceiling_fails_closed(self):
        for level in ("open", "titles", "counts"):
            self.assertEqual(walls.effective(level, None), "counts")

    def test_level_for_uses_config_and_grant(self):
        cfg = A.make_config(levels={**OWNER, "client-b": "titles"})
        grant = A.make_grant(fleet=True, ceilings={"ev": "titles", "client-b": "open", "client-a": "open"})
        self.assertEqual(walls.level_for(grant, cfg, "ev"), "titles")
        self.assertEqual(walls.level_for(grant, cfg, "client-b"), "titles")
        self.assertEqual(walls.level_for(grant, cfg, "client-a"), "counts")
        self.assertEqual(walls.level_for(grant, cfg, "unattributed"), "counts")  # no ceiling given

    def test_visible_clients(self):
        cfg = A.make_config()
        self.assertEqual(walls.visible_clients(owner(), cfg), frozenset(ALL))
        self.assertEqual(walls.visible_clients(reader(), cfg), frozenset({"ev"}))
        wide = A.make_grant(read=("ev", "not-configured"), ceilings={"ev": "open"})
        self.assertEqual(walls.visible_clients(wide, cfg), frozenset({"ev"}))
        self.assertEqual(walls.visible_clients(A.make_grant(), cfg), frozenset())


class AssertScopedTests(unittest.TestCase):
    def setUp(self):
        self.cfg = A.make_config()
        self.titles_cfg = A.make_config(levels={**OWNER, "client-b": "titles"})

    def breach(self, body, grant, cfg=None, label=""):
        with self.assertRaises(walls.WallBreach, msg=label) as ctx:
            walls.assert_scoped(body, grant, cfg or self.cfg)
        self.assertNotIn("CANARY", str(ctx.exception))

    def clean(self, body, grant, cfg=None, label=""):
        self.assertIsNone(walls.assert_scoped(body, grant, cfg or self.cfg), label)

    def row(self, client="ev", **kw):
        kw.setdefault("title", "CANARY-" + client + "-1")
        return A.make_item("ob:x-1", client, **kw)

    def test_row_for_client_not_visible(self):
        for body in (needs([self.row("client-a")]), home(needs=[self.row("client-a")])):
            self.breach(body, reader(), label="needs/items key")

    def test_row_for_counts_level_client(self):
        self.breach(needs([self.row("client-a")]), owner())
        self.breach(home(needs=[self.row("client-b")]), owner())

    def test_row_for_client_with_counts_ceiling(self):
        grant = A.make_grant(fleet=True, ceilings={**OWNER, "ev": "counts"})
        self.breach(needs([self.row("ev")]), grant)
        self.breach(needs([self.row("ev")]), A.make_grant(read=("ev",), ceilings={}))  # missing ceiling
        typed = A.make_grant(read=("ev", "client-a"), ceilings={"ev": "typed", "client-a": "typed"})
        self.breach(needs([self.row("ev")]), typed)

    def test_titles_row_with_url(self):
        grant = A.make_grant(fleet=True, ceilings={**OWNER, "client-b": "open"})
        self.breach(needs([self.row("client-b", url="https://example.invalid/b")]), grant,
                    self.titles_cfg)
        lowered = A.make_grant(fleet=True, ceilings={**OWNER, "ev": "titles"})
        self.breach(needs([self.row("ev", url="https://example.invalid/e")]), lowered)

    def test_unattributed_row_with_text(self):
        for field in ("title", "url", "project"):
            row = self.row("unattributed", title=None, url=None, project=None)
            row[field] = "CANARY-unattributed-1"
            self.breach(needs([row]), owner(), label=field)

    def test_landed_today_must_be_empty(self):
        # No scoped shape exists for landed entries yet, so any entry is a breach.
        entry = {"client": "ev", "title": "CANARY-ev-1"}
        for grant in (owner(), reader()):
            self.breach(home(landed_today=[entry]), grant, label="landed_today")
            self.breach(home(landed_today=[{"client": "client-a"}]), grant, label="walled")
        self.clean(home(landed_today=[]), owner(), label="empty landed_today")

    def test_key_outside_schema(self):
        extra = self.row("ev")
        extra["extra"] = "x"
        self.breach(needs([extra]), owner(), label="row")
        self.breach(home(counts=[{"client": "ev", "open": 1, "extra": 1}]), owner(), label="counts")
        self.breach(home(blocked=[{"client": "ev", "items": 1, "extra": 1}]), owner(), label="blocked")

    def test_entries_for_clients_not_visible(self):
        grant = reader()
        self.breach(home(counts=[{"client": "client-a", "open": 2}]), grant, label="counts")
        self.breach(home(blocked=[{"client": "client-a", "items": 1}]), grant, label="blocked")
        self.breach(meta(clients=["ev", "client-a"]), grant, label="clients")
        self.breach(meta(sources=["client-a/outbox"]), grant, label="sources")

    def test_clean_bodies_pass(self):
        ev_row = self.row("ev", url="https://example.invalid/e")
        self.clean(needs([ev_row]), owner(), label="open row")
        self.clean(home(needs=[ev_row], counts=[{"client": "client-a", "open": 2},
                                                {"client": "ev", "open": 1}],
                        blocked=[{"client": "ev", "items": 1}]), owner(), label="home")
        titled = self.row("client-b", url=None)
        grant = A.make_grant(fleet=True, ceilings={**OWNER, "client-b": "open"})
        self.clean(needs([titled]), grant, self.titles_cfg, "titles row without url")
        bare = self.row("unattributed", title=None, url=None, project=None)
        self.clean(needs([bare]), owner(), label="unattributed")
        typed = A.make_grant(read=("ev", "client-a"), ceilings={"ev": "open", "client-a": "typed"})
        self.clean(home(counts=[{"client": "client-a", "open": 2}]), typed, label="typed count")
        self.clean(meta(clients=["client-a", "ev"], sources=["ev/outbox", "client-a/outbox"]),
                   typed, label="meta")
        self.clean(needs([]), reader(), label="empty")


if __name__ == "__main__":
    unittest.main()
