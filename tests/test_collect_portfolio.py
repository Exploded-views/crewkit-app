import copy
import re
import unittest

try:
    from . import helpers as H
    from . import helpers_collect as C
except ImportError:
    import helpers as H
    import helpers_collect as C

from ckapp.collect import portfolio


class PortfolioTests(C.CollectCase):
    def base(self) -> dict:
        return C.portfolio_doc(self.tmp / "crew", self.tmp / "state", self.tmp / "gh-token",
                               self.tmp / "ingest-token")

    def load(self, doc: dict):
        path = C.write_portfolio(self.tmp / "portfolio.toml", doc)
        return portfolio.load(path)

    def refused(self, label, mutate):
        doc = copy.deepcopy(self.base())
        mutate(doc)
        with self.assertRaises(ValueError, msg=label):
            self.load(doc)

    # the example file

    def test_example_loads_with_the_full_shape(self):
        p = portfolio.load(str(H.ROOT / "portfolio.example.toml"))
        self.assertEqual(set(p.clients), {"ev", "client-a", "client-b"})
        self.assertEqual(p.clients["ev"].containment, "open")
        self.assertEqual(p.clients["ev"].orgs, ("example-org",))
        self.assertFalse(p.clients["ev"].walled)
        self.assertEqual(p.walled, frozenset({"client-a", "client-b"}))
        self.assertEqual(p.containment, {"ev": "open", "client-a": "counts", "client-b": "counts"})
        self.assertEqual(p.lanes, H.LANE_MAP)
        self.assertEqual(p.prefixes, H.PREFIXES)
        self.assertEqual(p.owner_relays, frozenset({"hub-1"}))
        self.assertEqual(p.owners, {"ev-lane-1": "ev", "ev-lane-2": "ev", "hub-1": "hub",
                                    "ca-lane-1": "ca", "cb-lane-1": "cb"})
        self.assertTrue(p.gh_owner_login)
        self.assertEqual(p.ingest_url, C.INGEST_URL)
        for value in (p.outbox_root, p.gh_token_path, p.ingest_token_path, p.state_dir):
            self.assertTrue(value.startswith("/path/to/"), value)

    def test_example_holds_placeholders_only(self):
        text = (H.ROOT / "portfolio.example.toml").read_text(encoding="utf-8")
        hosts = re.findall(r"https?://([^/\s\"']+)", text)
        self.assertTrue(hosts)
        self.assertTrue(all(h.startswith("127.0.0.1:") for h in hosts), hosts)
        self.assertNotIn("@", text)
        self.assertNotRegex(text, r"/(Users|home)/")

    # a good file

    def test_fixture_portfolio_loads(self):
        p = self.load(self.base())
        self.assertEqual(p.outbox_root, str(self.tmp / "crew"))
        self.assertEqual(p.state_dir, str(self.tmp / "state"))
        self.assertEqual(p.gh_token_path, str(self.tmp / "gh-token"))
        self.assertEqual(p.ingest_token_path, str(self.tmp / "ingest-token"))
        self.assertEqual(p.gh_owner_login, C.OWNER_LOGIN)
        self.assertEqual(p.prefixes["ca-lane-1"], frozenset({"ca"}))
        self.assertEqual(p.owners, C.OWNERS)
        self.assertEqual(p.clients["client-a"].orgs, ())
        self.assertTrue(p.clients["client-a"].walled)

    def test_good_codenames_and_a_counts_client_that_is_not_walled(self):
        doc = self.base()
        doc["clients"]["0x-client"] = {"containment": "counts"}
        doc["clients"]["c1"] = {"containment": "titles"}  # no orgs: only "ev" may list orgs
        p = self.load(doc)
        self.assertFalse(p.clients["0x-client"].walled)
        self.assertEqual(p.clients["c1"].containment, "titles")

    # refusals

    def test_walled_client_must_be_counts(self):
        for level in ("open", "titles"):
            self.refused("walled " + level, lambda d, level=level:
                         d["clients"]["client-a"].update(containment=level))
        self.refused("walled without containment", lambda d: d["clients"]["client-a"].pop("containment"))

    def test_orgs_on_a_walled_client_refused(self):
        self.refused("orgs on walled", lambda d: d["clients"]["client-a"].update(orgs=["example-org"]))
        self.refused("orgs on the other walled client",
                     lambda d: d["clients"]["client-b"].update(orgs=["x-org"]))

    def test_orgs_on_any_client_but_the_default_client_refused(self):
        for level in ("open", "titles", "counts"):
            self.refused("orgs on " + level, lambda d, level=level:
                         d["clients"].update({"c1": {"containment": level, "orgs": ["example-org"]}}))

    def test_orgs_refused_when_there_is_no_ev_client(self):
        def mutate(doc):
            del doc["clients"]["ev"]
            doc["lanes"] = {k: v for k, v in doc["lanes"].items() if v != "ev"}
            doc["clients"]["c1"] = {"containment": "open", "orgs": ["example-org"]}

        self.refused("orgs without ev", mutate)

    def test_a_walled_default_client_may_not_list_orgs(self):
        self.refused("walled ev with orgs", lambda d: d["clients"]["ev"].update(
            {"walled": True, "containment": "counts", "orgs": ["example-org"]}))

    def test_the_default_client_may_list_orgs(self):
        self.assertEqual(self.load(self.base()).clients["ev"].orgs, ("example-org",))

    def test_ingest_url_must_be_https_unless_it_is_loopback(self):
        good = ("https://hub.example/api/v1/ingest", "http://127.0.0.1:8787/api/v1/ingest",
                "http://localhost:8787/api/v1/ingest", "http://[::1]:8787/api/v1/ingest")
        for url in good:
            doc = self.base()
            doc["ingest"]["url"] = url
            self.assertEqual(self.load(doc).ingest_url, url)
        for url in ("http://hub.example/api/v1/ingest", "ftp://hub.example/x", "hub.example/x",
                    "http://127.0.0.1.hub.example/x", "http://localhost@hub.example/x",
                    "http://hub.example/http://127.0.0.1/"):
            self.refused("ingest " + url, lambda d, url=url: d["ingest"].update(url=url))

    def test_bad_client_codenames_refused(self):
        for bad in ("Client-A", "client_a", "-lead", "a b", "a.b", ""):
            self.refused("codename " + repr(bad), lambda d, bad=bad:
                         d["clients"].update({bad: {"containment": "open"}}))

    def test_lane_naming_an_unknown_client_refused(self):
        self.refused("unknown client", lambda d: d["lanes"].update({"zz-lane-1": "client-z"}))

    def test_unknown_containment_refused(self):
        self.refused("containment everything", lambda d: d["clients"]["ev"].update(containment="everything"))

    def test_missing_sections_and_keys_refused(self):
        for section in ("clients", "lanes", "outboxes", "gh", "ingest", "state"):
            self.refused("no " + section, lambda d, section=section: d.pop(section))
        for section, key in (("outboxes", "root"), ("gh", "owner_login"), ("gh", "token_path"),
                             ("ingest", "url"), ("ingest", "token_path"), ("state", "dir")):
            self.refused(f"no {section}.{key}", lambda d, s=section, k=key: d[s].pop(k))

    def test_wrong_types_refused(self):
        self.refused("walled as text", lambda d: d["clients"]["client-a"].update(walled="yes"))
        self.refused("orgs as text", lambda d: d["clients"]["ev"].update(orgs="example-org"))
        self.refused("lane value as list", lambda d: d["lanes"].update({"ev-lane-1": ["ev"]}))
        self.refused("prefixes as text", lambda d: d["outboxes"]["prefixes"].update({"hub-1": "hx"}))
        self.refused("relays as text", lambda d: d["outboxes"].update(owner_relays="hub-1"))
        self.refused("state dir as number", lambda d: d["state"].update(dir=7))

    # owners: the crew dir each outbox owner is bound to

    def test_owners_are_required_and_must_be_a_table_of_text(self):
        self.refused("no owners", lambda d: d["outboxes"].pop("owners"))
        self.refused("owners as text", lambda d: d["outboxes"].update(owners="ev"))
        self.refused("owners as list", lambda d: d["outboxes"].update(owners=["ev-lane-1"]))
        self.refused("crew dir as list", lambda d: d["outboxes"]["owners"].update({"ev-lane-1": ["ev"]}))
        self.refused("crew dir as number", lambda d: d["outboxes"]["owners"].update({"ev-lane-1": 7}))

    def test_bad_owner_names_refused(self):
        for bad in ("Ev-Lane", "a/b", "../x", "", "-x", ".hidden", "a.b", "a_b", "a b", "x\x00y"):
            self.refused("owner " + repr(bad), lambda d, bad=bad:
                         d["outboxes"]["owners"].update({bad: "ev"}))

    def test_bad_crew_dir_names_refused(self):
        for bad in ("..", ".", "", "a/b", "../ev", "/ev", ".hidden", "Ev", "a.b", "a b", "ev\\x"):
            self.refused("crew dir " + repr(bad), lambda d, bad=bad:
                         d["outboxes"]["owners"].update({"ev-lane-1": bad}))

    def test_the_owner_key_is_refused(self):
        self.refused("owner key", lambda d: d["outboxes"]["owners"].update({"owner": "ev"}))

    def test_good_owner_names_load(self):
        doc = self.base()
        doc["outboxes"]["owners"].update({"0x-lane": "0-crew", "w-lane-1": "ev"})
        self.assertEqual(self.load(doc).owners["0x-lane"], "0-crew")

    def test_unparseable_file_refused(self):
        path = self.tmp / "bad.toml"
        path.write_text("[clients\nev = ", encoding="utf-8")
        with self.assertRaises(ValueError):
            portfolio.load(str(path))


if __name__ == "__main__":
    unittest.main()
