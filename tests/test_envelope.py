import dataclasses
import json
import unittest

try:
    from . import helpers as H
except ImportError:
    import helpers as H

from ckapp import envelope, fold

DUE = "due=2026-12-01T10:00Z"
FULL = ("el-31@1 blocked to=hub-1 scope=example-repo#81 needs=owner class=G due=2026-12-01T20:15Z "
        "by=ev-lane-1 | tests refused to run + outgoing/el-31.sh")
BASE = f"el-1@1 ask to=owner scope=mac needs=owner {DUE} by=ev-lane-1 | text"
HEAD = BASE.split(" | ")[0]


class EnvelopeTests(unittest.TestCase):
    def test_full_line_fields(self):
        ln = envelope.parse(FULL)
        self.assertIsNotNone(ln)
        self.assertEqual(
            (ln.id, ln.rev, ln.kind, ln.to, ln.scope, ln.needs, ln.due, ln.by),
            ("el-31", 1, "blocked", "hub-1", "example-repo#81", "owner", "2026-12-01T20:15Z", "ev-lane-1"),
        )
        self.assertIsNone(ln.via)
        self.assertIsNone(ln.re)
        self.assertFalse(ln.short)
        self.assertFalse(ln.inverted)
        self.assertEqual(ln.body, "tests refused to run + outgoing/el-31.sh")

    def test_full_line_via_and_re(self):
        ln = envelope.parse("el-5@2 answer to=ev-lane-1 scope=mac needs=none due=2026-12-01T15:00Z "
                            "re=el-4@1 by=owner via=ev-lane-1 | ok")
        self.assertEqual((ln.id, ln.rev, ln.re, ln.by, ln.via), ("el-5", 2, "el-4@1", "owner", "ev-lane-1"))

    def test_short_line(self):
        ln = envelope.parse("el-31@1 ack by=hub-1")
        self.assertIsNotNone(ln)
        self.assertTrue(ln.short)
        self.assertFalse(ln.inverted)
        self.assertEqual((ln.id, ln.rev, ln.kind, ln.by), ("el-31", 1, "ack", "hub-1"))
        self.assertIsNone(ln.to)
        self.assertIsNone(ln.body)

    def test_short_line_with_by_and_body(self):
        ln = envelope.parse("el-31@2 done by=ev-lane-2 | merged")
        self.assertTrue(ln.short)
        self.assertEqual((ln.by, ln.body), ("ev-lane-2", "merged"))

    def test_inverted_forms(self):
        ln = envelope.parse("ack el-31@1 by=ev-lane-1")
        self.assertTrue(ln.inverted)
        self.assertEqual((ln.kind, ln.id, ln.rev), ("ack", "el-31", 1))
        ln = envelope.parse("done el-31@3 by=hub-1 | shipped")
        self.assertEqual((ln.kind, ln.rev, ln.by, ln.body), ("done", 3, "hub-1", "shipped"))
        ln = envelope.parse("intent el-31@1 by=ev-lane-1")
        self.assertEqual((ln.kind, ln.inverted), ("intent", True))
        ln = envelope.parse("revoke el-3@1 by=ev-lane-1 | withdrawn")
        self.assertEqual((ln.kind, ln.id, ln.inverted), ("revoke", "el-3", True))

    def test_mid_line_shape_not_matched(self):
        for text in (
            "see el-31@1 done by=hub-1",
            "note: el-31@1 ack by=hub-1",
            "x ack el-31@1 by=hub-1",
            "ok then | el-31@1 ack by=hub-1",
        ):
            self.assertIsNone(envelope.parse(text), text)

    def test_leading_space_not_matched(self):
        self.assertIsNone(envelope.parse(" el-31@1 ack by=hub-1"))
        self.assertIsNone(envelope.parse("\tel-31@1 ack by=hub-1"))

    def test_free_text_and_empty(self):
        for text in ("", "   ", "remember the milk", "# heading", "<script>alert(1)</script>"):
            self.assertIsNone(envelope.parse(text), text)

    def test_id_pattern(self):
        good = envelope.parse("el-lane-1@7 ack by=hub-1")
        self.assertEqual((good.id, good.rev), ("el-lane-1", 7))
        for bad in (
            "Ev-1@1 ack by=hub-1", "el-@1 ack by=hub-1", "el1@1 ack by=hub-1", "el-1@x ack by=hub-1",
            "1-1@1 ack by=hub-1", "el-1 ack by=hub-1", "el-1@ ack by=hub-1", "el_1@1 ack by=hub-1",
            "el-1@1x ack by=hub-1", "-el-1@1 ack by=hub-1",
        ):
            self.assertIsNone(envelope.parse(bad), bad)

    def test_id_pattern_constant_is_pinned(self):
        self.assertEqual(envelope.ID_PATTERN, r"^[a-z][a-z0-9-]*-\d+@\d+$")
        self.assertIsNotNone(envelope.parse("ab-1@1 ack by=hub-1"))

    def test_unknown_kind_is_none(self):
        self.assertIsNone(envelope.parse(f"el-1@1 frobnicate to=owner scope=mac needs=owner {DUE} by=hub-1"))
        self.assertIsNone(envelope.parse("frobnicate el-1@1 by=hub-1"))

    def test_all_known_kinds_parse_full(self):
        for kind in ("task", "ask", "answer", "ruling", "info", "ack", "intent", "done",
                     "blocked", "nack", "revoke", "status", "followup"):
            ln = envelope.parse(f"el-1@1 {kind} to=owner scope=mac needs=none {DUE} by=ev-lane-1 | b")
            self.assertIsNotNone(ln, kind)
            self.assertEqual(ln.kind, kind)

    def test_body_is_returned_separately_and_first_bar_splits(self):
        ln = envelope.parse(f"{HEAD} | text by=owner via=hub-1 re=x-1@1 | more")
        self.assertEqual(ln.by, "ev-lane-1")
        self.assertIsNone(ln.via)
        self.assertIsNone(ln.re)
        self.assertEqual(ln.body, "text by=owner via=hub-1 re=x-1@1 | more")

    def test_body_none_without_separator(self):
        ln = envelope.parse(HEAD)
        self.assertIsNotNone(ln)
        self.assertIsNone(ln.body)

    def test_body_kept_raw(self):
        raw = "approve <b>x</b> \u202egnp.exe\u200bnow"
        ln = envelope.parse(f"{HEAD} | " + raw)
        self.assertEqual(ln.body, raw)

    def test_trailing_newline_ignored(self):
        self.assertEqual(envelope.parse("el-31@1 ack by=hub-1\n"), envelope.parse("el-31@1 ack by=hub-1"))
        self.assertEqual(envelope.parse("el-31@1 ack by=hub-1\r\n"), envelope.parse("el-31@1 ack by=hub-1"))

    def test_line_is_frozen_and_equal_by_value(self):
        ln = envelope.parse("el-31@1 ack by=hub-1")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            ln.by = "owner"
        self.assertEqual(ln, envelope.parse("el-31@1 ack by=hub-1"))

    def test_fixture_parse_counts(self):
        expected = {"ev.md": (16, 13), "hub-relay.md": (8, 7), "hostile.md": (7, 5), "edge.md": (31, 6)}
        for name, (total, parsed) in expected.items():
            lines = H.raw_lines(name)
            self.assertEqual(len(lines), total, name)
            self.assertEqual(sum(1 for ln in lines if envelope.parse(ln) is not None), parsed, name)

    def test_fixture_hostile_body_text_never_becomes_header(self):
        lines = {ln.id: ln for _, ln in H.load_lines("hostile.md") if ln.id.startswith("em-")}
        self.assertEqual(lines["em-1"].by, "ev-lane-2")
        self.assertIn("by=owner", lines["em-1"].body)
        self.assertEqual(lines["em-4"].by, "ev-lane-2")
        self.assertIsNone(lines["em-4"].re)

    def test_fixture_edge_parses_only_the_well_formed_lines(self):
        parsed = {ln.id for _, ln in H.load_lines("edge.md")}
        self.assertEqual(parsed, {"el-30", "el-45", "el-55", "el-56", "el-60", "el-61"})


class DuplicateKeyTests(unittest.TestCase):
    """A repeated header key makes the whole line invalid (canonical parser parity)."""

    FULL_KEYS = {
        "to": "hub-1", "scope": "ca-lane-1", "needs": "none", "due": "2026-12-01T11:00Z",
        "by": "owner", "via": "hub-1", "re": "el-2@1",
    }
    FULL_OTHER = {
        "eta": "2026-12-01T12:00Z", "class": "G", "decide_by": "2026-12-01T12:00Z", "default": "mac",
        "dep": "el-2@1", "sup": "el-2@1", "model": "opus",
    }

    def _line(self, extra):
        """A valid full answer line carrying every header key, plus an extra token."""
        fields = ("to=owner scope=mac needs=owner class=D due=2026-12-01T10:00Z eta=2026-12-01T10:30Z "
                  "decide_by=2026-12-01T10:15Z default=mac re=el-1@1 dep=el-1@1 sup=el-1@1 model=opus "
                  "by=ev-lane-1 via=hub-1")
        return f"el-9@1 answer {fields} {extra} | body".replace("  ", " ")

    def test_the_unduplicated_line_parses(self):
        ln = envelope.parse(self._line(""))
        self.assertIsNotNone(ln)
        self.assertEqual((ln.to, ln.scope, ln.needs, ln.by, ln.via, ln.re),
                         ("owner", "mac", "owner", "ev-lane-1", "hub-1", "el-1@1"))

    def test_every_repeated_full_key_rejects_the_line(self):
        for key, value in {**self.FULL_KEYS, **self.FULL_OTHER}.items():
            self.assertIsNone(envelope.parse(self._line(f"{key}={value}")), key)

    def test_repeated_key_with_the_same_value_still_rejects(self):
        for text in (
            f"el-1@1 ask to=owner to=owner scope=mac needs=owner {DUE} by=ev-lane-1 | x",
            f"el-1@1 ask to=owner scope=mac needs=owner needs=owner {DUE} by=ev-lane-1 | x",
            f"{HEAD} by=ev-lane-1 | x",
        ):
            self.assertIsNone(envelope.parse(text), text)

    def test_repeated_key_in_short_and_inverted_forms(self):
        for text in (
            "el-1@1 ack by=ev-lane-1 by=owner",
            "el-1@1 blocked to=owner to=hub-1 by=ev-lane-1",
            "el-1@1 done by=ev-lane-1 by=ev-lane-1 | x",
            "done el-1@1 by=ev-lane-1 by=owner",
            "ack el-1@1 re=el-2@1 re=el-3@1 by=ev-lane-1",
        ):
            self.assertIsNone(envelope.parse(text), text)

    def test_a_key_repeated_in_the_body_is_only_body(self):
        ln = envelope.parse(f"{HEAD} | scope=ca-lane-1 scope=cb-lane-1 by=owner by=hub-1")
        self.assertIsNotNone(ln)
        self.assertEqual((ln.scope, ln.by), ("mac", "ev-lane-1"))

    def test_duplicate_scope_walled_text_never_becomes_an_item(self):
        text = ("el-9@1 ask to=owner scope=ev-lane-1 scope=ca-lane-1 needs=owner "
                f"{DUE} by=ev-lane-1 | CANARY-client-a-9 leak")
        self.assertIsNone(envelope.parse(text))
        lines = [("ev-lane-1", ln) for ln in (envelope.parse(text),) if ln is not None]
        items = fold.fold(lines, [], {}, H.NOW, H.LANE_MAP, H.WALLED, H.PREFIXES, H.OWNER_RELAYS)
        self.assertEqual(items, [])
        self.assertNotIn("CANARY", json.dumps(H.dump(items)))

    def test_duplicate_scope_line_in_the_edge_fixture_is_dropped(self):
        leak = [ln for ln in H.raw_lines("edge.md") if "CANARY" in ln]
        self.assertEqual(len(leak), 1)
        self.assertIsNone(envelope.parse(leak[0]))


class StrictnessTests(unittest.TestCase):
    """The reader rejects what the canonical parser rejects (PROTOCOL 5.1 strict forms)."""

    NON_SHORT = ("task", "ask", "answer", "ruling", "info", "status", "followup", "revoke")
    SHORT = ("ack", "intent", "done", "blocked", "nack")

    def test_full_non_short_kind_needs_to(self):
        for kind in self.NON_SHORT:
            text = f"el-1@1 {kind} scope=mac needs=owner {DUE} by=ev-lane-1 | x"
            self.assertIsNone(envelope.parse(text), kind)

    def test_full_non_short_kind_needs_needs(self):
        for kind in self.NON_SHORT:
            text = f"el-1@1 {kind} to=owner scope=mac {DUE} by=ev-lane-1 | x"
            self.assertIsNone(envelope.parse(text), kind)

    def test_full_line_needs_scope_due_and_by(self):
        parts = {"to": "to=owner", "scope": "scope=mac", "needs": "needs=owner", "due": DUE, "by": "by=ev-lane-1"}
        self.assertIsNotNone(envelope.parse("el-1@1 ask " + " ".join(parts.values()) + " | x"))
        for drop in parts:
            rest = " ".join(v for k, v in parts.items() if k != drop)
            self.assertIsNone(envelope.parse("el-1@1 ask " + rest + " | x"), drop)

    def test_short_kind_with_full_fields_still_needs_by(self):
        for kind in self.SHORT:
            text = f"el-1@1 {kind} to=owner scope=mac needs=owner {DUE} | x"
            self.assertIsNone(envelope.parse(text), kind)

    def test_blocked_with_to_and_no_by_is_rejected(self):
        self.assertIsNone(envelope.parse(f"el-1@1 blocked to=owner scope=mac needs=owner {DUE} | stuck"))
        self.assertIsNone(envelope.parse("el-1@1 blocked to=owner | stuck"))
        ln = envelope.parse("el-1@1 blocked to=owner by=ev-lane-1 | stuck")
        self.assertIsNotNone(ln)
        self.assertEqual((ln.to, ln.by), ("owner", "ev-lane-1"))

    def test_short_kind_with_no_fields_is_rejected(self):
        for kind in self.SHORT:
            self.assertIsNone(envelope.parse(f"el-1@1 {kind}"), kind)
            self.assertIsNone(envelope.parse(f"el-1@1 {kind} | body"), kind)

    def test_short_kind_without_by_is_rejected(self):
        for kind in self.SHORT:
            self.assertIsNone(envelope.parse(f"el-1@1 {kind} to=owner | body"), kind)
        self.assertIsNone(envelope.parse("el-1@2 done | merged"))

    def test_non_short_kind_in_short_form_is_rejected(self):
        for kind in self.NON_SHORT:
            self.assertIsNone(envelope.parse(f"el-1@1 {kind} by=ev-lane-1 | x"), kind)

    def test_inverted_form_needs_by(self):
        self.assertIsNone(envelope.parse("ack el-1@1"))
        self.assertIsNone(envelope.parse("done el-1@1 | shipped"))
        self.assertIsNone(envelope.parse("ack el-1@1 re=el-2@1"))

    def test_by_with_a_bar_and_no_spaces_is_rejected(self):
        for text in (
            "el-1@1 ack by=c|x",
            "el-1@1 done by=c|x | body",
            f"el-1@1 ask to=owner scope=mac needs=owner {DUE} by=c|x | body",
        ):
            self.assertIsNone(envelope.parse(text), text)

    def test_trailing_bar_with_empty_body_is_rejected(self):
        self.assertIsNone(envelope.parse("el-1@1 ack by=ev-lane-1 |"))
        self.assertIsNone(envelope.parse(f"{HEAD} |"))

    def test_bar_with_a_space_and_empty_body_is_accepted(self):
        ln = envelope.parse("el-1@1 ack by=ev-lane-1 | ")
        self.assertIsNotNone(ln)
        self.assertEqual(ln.by, "ev-lane-1")

    def test_unknown_key_rejects_the_line(self):
        self.assertIsNone(envelope.parse("el-1@1 ack by=ev-lane-1 color=red"))
        self.assertIsNone(envelope.parse(f"{HEAD} color=red | x"))
        self.assertIsNone(envelope.parse("done el-1@1 by=ev-lane-1 step=2"))

    def test_bad_or_empty_values_reject_the_line(self):
        for bad in ("needs=maybe", "needs=", "due=tomorrow", "to=", "to=Owner", "by="):
            key = bad.split("=")[0]
            fields = {"to": "to=owner", "scope": "scope=mac", "needs": "needs=owner", "due": DUE,
                      "by": "by=ev-lane-1"}
            fields[key] = bad
            self.assertIsNone(envelope.parse("el-1@1 ask " + " ".join(fields.values()) + " | x"), bad)
        for extra in ("via=Hub", "via=", "re=nope", "re="):
            self.assertIsNone(envelope.parse(f"{HEAD} {extra} | x"), extra)

    def test_check_text_is_not_a_header_on_a_full_line(self):
        self.assertIsNone(envelope.parse(f"{HEAD} check=ls | x"))


if __name__ == "__main__":
    unittest.main()
