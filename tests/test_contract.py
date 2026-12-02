import copy
import unittest

try:
    from . import helpers as H  # noqa: F401  (sets up sys.path)
except ImportError:
    import helpers as H  # noqa: F401

from ckapp import contract

ITEM_FIELDS = {
    "id", "client", "project", "kind", "class", "title", "url", "sources", "needs_owner",
    "opened_at", "waiting_since", "due", "state", "closed_at", "closed_by", "closed_by_source",
}
PINNED = {
    "item": ITEM_FIELDS,
    "home": {"schema", "generated_at", "needs", "counts", "blocked", "landed_today"},
    "meta": {"schema", "generated_at", "version", "accepted_majors", "clients", "sources"},
    "feed": {"schema", "generated_at", "source", "seq", "collected_at", "items", "counts"},
}

ITEM = {
    "id": "ob:el-1", "client": "ev", "project": "ev/general", "kind": "owner_ask", "class": None,
    "title": "a title", "url": None, "sources": ["ob:el-1"], "needs_owner": True,
    "opened_at": "2026-12-01T09:00:00Z", "waiting_since": "2026-12-01T09:00:00Z", "due": None,
    "state": "open", "closed_at": None, "closed_by": None, "closed_by_source": None,
}
VALID = {
    "item": ITEM,
    "home": {
        "schema": "crewkit.owner.home/v1", "generated_at": "2026-12-02T12:00:00Z",
        "needs": [ITEM], "counts": [{"client": "client-a", "open": 2}],
        "blocked": [{"client": "ev", "items": 1}],
        "landed_today": [{"id": "gh:example-org/crewkit-app#13", "title": None, "url": None,
                          "sha": "0000abc", "landed_at": "2026-12-02T07:30:00Z", "kind": "pr_merged"}],
    },
    "meta": {
        "schema": "crewkit.owner.meta/v1", "generated_at": "2026-12-02T12:00:00Z", "version": "1",
        "accepted_majors": ["v1"], "clients": ["ev"],
        "sources": [{"source": "outbox", "collected_at": None, "stale": True}],
    },
    "feed": {
        "schema": "crewkit.owner.feed/v1", "generated_at": "2026-12-02T12:00:00Z", "source": "outbox",
        "seq": 3, "collected_at": "2026-12-02T11:59:00Z", "items": [ITEM],
        "counts": [{"client": "client-a", "open": 2}],
    },
}


class ContractTests(unittest.TestCase):
    def test_property_sets_are_pinned(self):
        for name, fields in PINNED.items():
            schema = contract.load_schema(name)
            self.assertEqual(set(schema["properties"]), fields, name)
            self.assertEqual(set(schema["required"]), fields, name)
            self.assertIs(schema["additionalProperties"], False, name)
            self.assertEqual(schema["$id"], f"crewkit.owner.{name}/v1", name)
            self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema", name)

    def test_valid_documents_pass(self):
        for name, doc in VALID.items():
            self.assertIsNone(contract.validate(copy.deepcopy(doc), name), name)

    def test_extra_field_fails_at_top_level(self):
        for name, doc in VALID.items():
            bad = copy.deepcopy(doc)
            bad["extra"] = 1
            with self.assertRaises(ValueError, msg=name):
                contract.validate(bad, name)

    def test_extra_field_fails_in_nested_item(self):
        for name in ("home", "feed"):
            bad = copy.deepcopy(VALID[name])
            key = "needs" if name == "home" else "items"
            bad[key][0]["extra"] = "x"
            with self.assertRaises(ValueError, msg=name):
                contract.validate(bad, name)

    def test_missing_required_fails(self):
        for name, doc in VALID.items():
            for key in doc:
                bad = copy.deepcopy(doc)
                del bad[key]
                with self.assertRaises(ValueError, msg=f"{name}.{key}"):
                    contract.validate(bad, name)

    def test_wrong_types_fail(self):
        cases = [("item", "needs_owner", "yes"), ("item", "sources", "ob:el-1"),
                 ("item", "id", None), ("feed", "seq", "3"), ("feed", "seq", True),
                 ("meta", "version", 1)]
        for name, key, value in cases:
            bad = copy.deepcopy(VALID[name])
            bad[key] = value
            with self.assertRaises(ValueError, msg=f"{name}.{key}"):
                contract.validate(bad, name)

    def test_enums_enforced(self):
        for key, value in (("kind", "bogus"), ("state", "bogus"), ("class", "X"),
                           ("closed_by", "bogus"), ("closed_by_source", "bogus")):
            bad = copy.deepcopy(ITEM)
            bad[key] = value
            with self.assertRaises(ValueError, msg=key):
                contract.validate(bad, "item")

    def test_nullable_fields_accept_null_and_values(self):
        doc = copy.deepcopy(ITEM)
        doc.update({"project": None, "class": "G+", "title": "t", "url": "https://example.invalid/x",
                    "due": "2026-12-02T10:00:00Z", "closed_by": "owner", "closed_by_source": "outbox",
                    "closed_at": "2026-12-02T11:00:00Z", "state": "closed", "needs_owner": False})
        self.assertIsNone(contract.validate(doc, "item"))

    def test_unknown_major_refused(self):
        bad = copy.deepcopy(VALID["feed"])
        bad["schema"] = "crewkit.owner.feed/v2"
        with self.assertRaises(ValueError):
            contract.validate(bad, "feed")

    def test_check_major(self):
        self.assertIsNone(contract.check_major("crewkit.owner.feed/v1"))
        self.assertIsNone(contract.check_major("crewkit.owner.home/v1"))
        for bad in ("crewkit.owner.feed/v2", "crewkit.owner.feed/v10", "crewkit.owner.feed",
                    "other.owner.feed/v1", "crewkit.owner.Feed/v1", "crewkit.owner.feed/v1x",
                    "crewkit.owner./v1", "", " crewkit.owner.feed/v1"):
            with self.assertRaises(ValueError, msg=bad):
                contract.check_major(bad)

    def test_unknown_schema_name_refused(self):
        with self.assertRaises(ValueError):
            contract.validate({}, "nope")
        with self.assertRaises(ValueError):
            contract.load_schema("../item")

    def test_errors_never_echo_input(self):
        bad = copy.deepcopy(VALID["meta"])
        bad["CANARY-client-a-5"] = "CANARY-client-a-6"
        with self.assertRaises(ValueError) as ctx:
            contract.validate(bad, "meta")
        self.assertNotIn("CANARY", str(ctx.exception))
        bad = copy.deepcopy(ITEM)
        bad["kind"] = "CANARY-client-b-5"
        with self.assertRaises(ValueError) as ctx:
            contract.validate(bad, "item")
        self.assertNotIn("CANARY", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
