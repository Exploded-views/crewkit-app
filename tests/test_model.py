import dataclasses
import json
import unittest

try:
    from . import helpers as H
except ImportError:
    import helpers as H

from ckapp import contract, model
from ckapp.model import count_rows, project

WIRE_KEYS = {
    "id", "client", "project", "kind", "class", "title", "url", "sources", "needs_owner",
    "opened_at", "waiting_since", "due", "state", "closed_at", "closed_by", "closed_by_source",
}


class ModelTests(unittest.TestCase):
    def test_item_fields_are_pinned_and_projection_matches_them(self):
        names = [f.name for f in dataclasses.fields(model.Item)]
        self.assertEqual(len(names), 16)
        row = project(H.sample_item(), "open")
        self.assertEqual(set(row), WIRE_KEYS)
        self.assertEqual({n.rstrip("_") for n in names}, set(row))

    def test_project_open_keeps_fields(self):
        item = H.sample_item(class_="G", sources=("gh:o/r#1", "ob:el-1"))
        row = project(item, "open")
        self.assertIsInstance(row, dict)
        self.assertEqual(row["title"], "a title")
        self.assertEqual(row["url"], "https://example.invalid/x")
        self.assertEqual(row["class"], "G")
        self.assertEqual(row["sources"], ["gh:o/r#1", "ob:el-1"])
        self.assertTrue(row["needs_owner"])

    def test_project_titles_drops_url_keeps_title(self):
        row = project(H.sample_item(), "titles")
        self.assertEqual(row["title"], "a title")
        self.assertIsNone(row["url"])

    def test_project_counts_gives_no_row(self):
        self.assertIsNone(project(H.sample_item(), "counts"))
        walled = H.sample_item(client="client-a", title="CANARY-client-a-1 x", url="https://example.invalid/c")
        self.assertIsNone(project(walled, "counts"))

    def test_unattributed_title_is_none_at_every_containment(self):
        item = H.sample_item(client="unattributed", title="CANARY-client-a-7 leak", url="https://example.invalid/u")
        for containment in ("open", "titles"):
            row = project(item, containment)
            self.assertIsNone(row["title"], containment)
            self.assertIsNone(row["url"], containment)
            self.assertNotIn("CANARY", json.dumps(row))

    def test_unknown_containment_refused(self):
        for bad in ("typed", "", "OPEN", None):
            with self.assertRaises(ValueError):
                project(H.sample_item(), bad)

    def test_project_does_not_modify_item(self):
        item = H.sample_item()
        before = dataclasses.asdict(item)
        project(item, "titles")
        self.assertEqual(dataclasses.asdict(item), before)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            item.title = "changed"

    def test_projection_validates_against_item_schema(self):
        for containment in ("open", "titles"):
            contract.validate(project(H.sample_item(class_="D"), containment), "item")
        contract.validate(project(H.sample_item(client="unattributed"), "open"), "item")

    def test_count_rows_counts_open_needing_owner(self):
        items = [
            H.sample_item(id="ob:a-1", client="ev"),
            H.sample_item(id="ob:a-2", client="ev"),
            H.sample_item(id="ob:a-3", client="ev", state="closed", needs_owner=False),
            H.sample_item(id="ob:a-4", client="client-a"),
            H.sample_item(id="ob:a-5", client="client-b", needs_owner=False),
            H.sample_item(id="ob:a-6", client="unattributed"),
        ]
        self.assertEqual(count_rows(items), {"ev": 2, "client-a": 1, "unattributed": 1})

    def test_count_rows_empty_and_plain_ints(self):
        self.assertEqual(count_rows([]), {})
        rows = count_rows([H.sample_item(client="client-a", title="CANARY-client-a-1")])
        self.assertEqual(rows, {"client-a": 1})
        self.assertNotIn("CANARY", json.dumps(rows))
        self.assertIs(type(rows["client-a"]), int)

    def test_count_rows_does_not_modify_input(self):
        items = [H.sample_item()]
        copy = list(items)
        count_rows(items)
        self.assertEqual(items, copy)


if __name__ == "__main__":
    unittest.main()


class UnattributedProjectTests(unittest.TestCase):
    def test_unattributed_projection_has_no_repo_name(self):
        item = H.sample_item(client="unattributed", project="unattributed/example-secret-repo",
                             title="CANARY-client-a-7 leak", url="https://github.com/o/example-secret-repo/pull/5",
                             sources=("ob:hx-1",))
        for containment in ("open", "titles"):
            row = project(item, containment)
            self.assertIsNone(row["title"], containment)
            self.assertIsNone(row["url"], containment)
            self.assertIn(row["project"], (None, "unattributed"), containment)
            self.assertNotIn("example-secret-repo", repr(row), containment)
            contract.validate(row, "item")
