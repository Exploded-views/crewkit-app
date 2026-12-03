"""Golden example bodies for read clients (design items 32 and 34, PR A). Codenames only.

Time seam: the real server takes a clock callable (api.make_handler(config, store, tokens, clk), via
helpers_api.Server(..., clk)); these tests pass helpers_api.clock, which is fixed at NOW_DT. So
generated_at and every freshness stamp are deterministic and no normalisation is needed: each
example equals the live body byte for byte after JSON parsing.
"""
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
# route -> (example file, schema name)
ROUTES = {
    "/meta": ("meta.json", "meta"),
    "/home": ("home.json", "home"),
    "/needs-owner?limit=200": ("needs.json", "needs"),
}
REGEN = "regenerate the examples with: python3 tools/write_examples.py"
WALLED = ("client-a", "client-b")
SENTINEL = "CANARY-client-a-1"
HOME_PATH = re.compile(r"/(Users|home)/")
# A read token for every client at the open ceiling (walls still cap client-a/client-b), no ingest.
READER = dict(actor_kind="owner", read=[], ingest=[], fleet=True,
              max_containment={c: "open" for c in A.ALL_CLIENTS}, expires_at=None)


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

    def test_the_regeneration_tool_exists_and_is_a_stub_until_built(self):
        text = (ROOT / "tools" / "write_examples.py").read_text(encoding="utf-8")
        self.assertIn("def main", text)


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

    def test_the_doc_holds_no_home_path(self):
        self.assertIsNone(HOME_PATH.search(self.doc()))


if __name__ == "__main__":
    unittest.main()
