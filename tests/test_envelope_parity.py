"""Compare our header parsing with the canonical parser, in both directions.

Set CK_PARITY_ENVELOPE_DIR to the directory holding the canonical envelope module. Without it
the test is skipped (CI never has it).

Every non-blank line of every fixture outbox is parsed by both. A line one side reads and the
other rejects is a failure, unless it is listed in ALLOWED_DIFFS with a reason. Fields are
compared only where the canonical record carries them (it has no via field).
"""
import importlib
import os
import sys
import unittest

try:
    from . import helpers as H
except ImportError:
    import helpers as H

from ckapp import envelope as ours

FIELDS = ("id", "rev", "kind", "to", "scope", "needs", "due", "by", "via", "re")

# Lines on which the two parsers may disagree about accepting. Each entry maps the exact line to a
# comment saying why. Keep this empty: a difference is a bug in ours until the canonical parser changes.
ALLOWED_DIFFS: dict[str, str] = {}


def _load_canonical(path):
    sys.path.insert(0, path)
    try:
        for name in ("envelope", "crewpatterns", "stateline"):
            sys.modules.pop(name, None)
        return importlib.import_module("envelope")
    finally:
        sys.path.remove(path)


class EnvelopeParityTests(unittest.TestCase):
    def test_both_parsers_agree_on_every_fixture_line(self):
        path = os.environ.get("CK_PARITY_ENVELOPE_DIR")
        if not path:
            self.skipTest("CK_PARITY_ENVELOPE_DIR unset")
        canonical = _load_canonical(path)
        compared = 0
        for name in sorted(H.OWNERS):
            for text in H.raw_lines(name):
                want = canonical.parse(text)
                got = ours.parse(text)
                compared += 1
                if text in ALLOWED_DIFFS:
                    continue
                self.assertEqual(got is None, want is None, f"{name}: accept/reject differs: {text}")
                if want is None:
                    continue
                for field in FIELDS:
                    if field not in want._fields:
                        continue
                    self.assertEqual(getattr(got, field), getattr(want, field), f"{field}: {text}")
        self.assertGreaterEqual(compared, 25)

    def test_allowed_diffs_each_carry_a_reason(self):
        for text, reason in ALLOWED_DIFFS.items():
            self.assertTrue(reason.strip(), text)


if __name__ == "__main__":
    unittest.main()
