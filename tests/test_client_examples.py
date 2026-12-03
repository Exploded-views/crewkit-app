"""Golden example bodies for read clients (design items 32 and 34, PR A). Codenames only.

Time seam: the real server takes a clock callable (api.make_handler(config, store, tokens, clk), via
helpers_api.Server(..., clk)); these tests pass helpers_api.clock, which is fixed at NOW_DT. So
generated_at and every freshness stamp are deterministic and no normalisation is needed: each
example file is byte-equal to what tools/write_examples.py renders from the live body.
"""
import importlib.util
import json
import re
import sqlite3
import unittest
from pathlib import Path

try:
    from . import helpers_api as A
except ImportError:
    import helpers_api as A

from ckapp import auth, contract

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "schemas" / "v1" / "examples"
CLIENTS_MD = ROOT / "docs" / "clients.md"
ROUTES = A.ROUTES
READER = A.READER
TOOL = ROOT / "tools" / "write_examples.py"
REGEN = "regenerate the examples with: python3 tools/write_examples.py"
WALLED = ("client-a", "client-b")
SENTINEL = "CANARY-client-a-1"
HOME_PATH = re.compile(r"/(Users|home)/")


def load_tool():
    spec = importlib.util.spec_from_file_location("write_examples_under_test", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def example(name):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def strings_in(doc):
    if isinstance(doc, dict):
        for key, value in doc.items():
            yield key
            yield from strings_in(value)
    elif isinstance(doc, list):
        for value in doc:
            yield from strings_in(value)
    elif isinstance(doc, str):
        yield doc


class ExampleFileTests(unittest.TestCase):
    def test_examples_exist_parse_and_validate(self):
        for _route, (name, schema) in ROUTES.items():
            path = EXAMPLES / name
            self.assertTrue(path.is_file(), name)
            doc = json.loads(path.read_text(encoding="utf-8"))
            contract.validate(doc, schema)

    def test_examples_hold_nothing_from_a_walled_client_or_a_home_path(self):
        for _route, (name, _schema) in ROUTES.items():
            text = (EXAMPLES / name).read_text(encoding="utf-8")
            doc = json.loads(text)
            self.assertNotIn(SENTINEL, text, name)
            self.assertNotIn("CANARY", text, name)
            self.assertNotIn("ob:ca-", text, name)
            self.assertIsNone(HOME_PATH.search(text), name)
            for key in ("needs", "items"):
                for row in doc.get(key, []):
                    self.assertNotIn(row["client"], WALLED, name)
                    self.assertNotIn(row["project"] or "", [w + "/general" for w in WALLED], name)
            for row in doc.get("needs", []) + doc.get("items", []):
                self.assertTrue(all(w not in str(row.get("title")) + str(row.get("url")) + row["id"]
                                    for w in WALLED), name)


class ExampleDriftTests(A.ApiCase):
    def setUp(self):
        super().setUp()
        # a walled client with a title, a url and an id sitting in the table (simulated breach)
        row = A.make_item("ob:ca-1", "client-a", title=SENTINEL, url="https://example.invalid/" + SENTINEL)
        conn = sqlite3.connect(self.config.db_path)
        try:
            conn.execute("INSERT INTO items (client, source, id, row_json) VALUES (?, ?, ?, ?)",
                         ("client-a", "outbox", "ob:ca-1", json.dumps(row)))
            conn.commit()
        finally:
            conn.close()
        plain = A.write_tokens(self.config.tokens_path, {"reader": READER})
        self.reader = plain["reader"]
        table = auth.load_tokens(self.config.tokens_path)
        self.live = A.Server(self.config, self.store, table, A.clock)
        self.addCleanup(self.live.stop)

    def fetch(self, route):
        resp = self.live.request("GET", A.API + route, token=self.reader)
        self.assertEqual(resp.status, 200, route)
        return resp

    def test_server_output_equals_each_example_exactly(self):
        for route, (name, schema) in ROUTES.items():
            body = self.fetch(route).json()
            contract.validate(body, schema)
            self.assertEqual(body, example(name), name + " drifted from the server; " + REGEN)

    def test_live_bodies_carry_no_walled_title_url_or_id(self):
        for route in ROUTES:
            raw = self.fetch(route).body
            self.assertNotIn(b"CANARY", raw, route)
            self.assertNotIn(b"ob:ca-", raw, route)

    def test_example_files_are_byte_equal_to_the_rendered_bodies(self):
        tool = load_tool()
        bodies = {name: self.fetch(route).json() for route, (name, _s) in ROUTES.items()}
        rendered = tool.render(bodies)
        self.assertEqual(sorted(rendered), sorted(bodies))
        for name, text in rendered.items():
            self.assertEqual((EXAMPLES / name).read_bytes(), text.encode("utf-8"),
                             name + " differs byte-wise; " + REGEN)

    def test_the_tool_check_mode_exits_zero_on_the_committed_examples(self):
        self.assertEqual(load_tool().main(["--check"]), 0)

    def test_the_tool_imports_READER_and_ROUTES_from_helpers_api_and_defines_neither(self):
        text = TOOL.read_text(encoding="utf-8")
        match = re.search(r"(?m)^from tests\.helpers_api import ([^\n]+)$", text)
        self.assertIsNotNone(match, "import READER and ROUTES from tests.helpers_api")
        self.assertEqual({n.strip() for n in match.group(1).split("#")[0].split(",")},
                         {"READER", "ROUTES"})
        self.assertIsNone(re.search(r"(?m)^(READER|ROUTES)\s*(:[^=\n]*)?=", text))


class ClientDocTests(unittest.TestCase):
    def doc(self):
        self.assertTrue(CLIENTS_MD.is_file(), "docs/clients.md is missing")
        return CLIENTS_MD.read_text(encoding="utf-8")

    def test_the_rules_are_stated(self):
        text = self.doc().lower()
        needles = (
            "v1 only", "refuse", "major",
            "closed field set", "unknown field",
            "5 s timeout", "64 kib",
            "strict utc",
            "read-only token", "no ingest grant",
            "etag", "if-none-match",
            "unreachable", "no body text",
            "no cache",
        )
        for needle in needles:
            self.assertIn(needle, text, needle)

    def test_the_mapping_table_is_there(self):
        text = self.doc()
        for needle in ("| item | project | status | ask | how |",
                       "| project | status | now |",
                       '"needs you"', "unattributed", "untitled",
                       "<open> open, <blocked> blocked"):
            self.assertIn(needle, text, needle)

    def test_counts_only_rule_for_the_owner_section(self):
        self.assertIn("counts only", self.doc().lower())

    def test_the_doc_names_the_examples_and_the_tool(self):
        text = self.doc()
        for needle in ("schemas/v1/examples", "tools/write_examples.py", "sha256"):
            self.assertIn(needle, text, needle)

    def lower(self):
        return " ".join(self.doc().lower().split())

    def check(self, needles):
        text = self.lower()
        for needle in needles:
            self.assertIn(needle.lower(), text, needle)

    def test_the_page_size_is_50_and_never_200(self):
        text = self.doc()
        self.assertIn("limit=50", text)
        self.assertNotIn("limit=200", text)
        self.assertNotIn("limit=200", " ".join(A.ROUTES))

    def test_the_home_cap_and_paging_rules(self):
        self.check((
            "capped at 50", "exactly 50 rows",
            "rows come from the needs-owner pages", "dedupe by `id`",
            "more not shown", "page bound",
            "over-cap page is the 500 failure state",
        ))

    def test_the_projects_row_rules(self):
        self.check((
            "status is `counts.open` > 0", "blocked comes from `blocked[]`",
            "absent from `blocked[]` means 0 blocked rows reported", "`walled` list in the consumer's config",
            'walled client shows blocked as "unknown", never 0', "missing from `counts` get no row",
            "oldest covers only clients with rows", "walled clients add to the total only",
        ))

    def test_every_non_null_timestamp_is_strict_utc(self):
        self.check(("every non-null timestamp", "null is allowed exactly where the schema allows it"))

    def test_the_consumer_token_entry(self):
        self.check((
            "`ingest: []`", "authorization: bearer", "no cookie",
            "the consumer's token file", "the server's token table",
        ))

    def test_every_refusal_is_one_status_unavailable_state_with_exit_69(self):
        self.check((
            "wrong major", "unknown field", "over the size cap", "bad timestamp",
            "unrequested 304", "non-json body", "401", "404", "500",
            "one \"status unavailable\" state", "exits 69", "ex_unavailable",
        ))

    def test_the_owner_section_figure_sources_and_json_object(self):
        self.check((
            "needs total is the sum of `counts.open`",
            "oldest is the min `waiting_since` over `/home.needs`",
            "`reachable`", "`needs`", "`oldest_waiting_since`",
            "`clients`", "`codename`", "`open`", "`blocked`", "`stale_sources`",
        ))

    def test_schema_and_closed_field_rules_are_exact(self):
        self.check((
            "compare the whole `schema` string", "expected for that route",
            "every object at every depth",
        ))

    def test_if_none_match_is_not_sent_and_an_unasked_304_fails(self):
        self.check((
            "consumers do not send `if-none-match`",
            "a 304 without it is a failure", "only 200 answers carry an etag",
        ))

    def test_the_vendoring_manifest_format(self):
        self.check((
            "manifest", "crewkit-app commit sha", "next to each sha256 digest",
            "one copy per consumer repo",
        ))

    def test_the_doc_holds_no_home_path(self):
        self.assertIsNone(HOME_PATH.search(self.doc()))


if __name__ == "__main__":
    unittest.main()
