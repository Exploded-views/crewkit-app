import plistlib
import re
import unittest

try:
    from . import helpers as H
except ImportError:
    import helpers as H

PATH = H.ROOT / "collectors" / "launchd" / "status-collect.plist.example"
PLACEHOLDERS = {"__PORTFOLIO__", "__PYTHON__", "__REPO__", "__STATE__"}
FIXED = {"example.crewkit.status-collect", "-m", "ckapp.collect.run",
         "--portfolio"}


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)


class PlistTests(unittest.TestCase):
    def setUp(self):
        with open(PATH, "rb") as handle:
            self.doc = plistlib.load(handle)

    def test_parses_with_the_expected_keys(self):
        self.assertEqual(set(self.doc), {"Label", "ProgramArguments", "StartInterval", "RunAtLoad",
                                         "WorkingDirectory", "StandardOutPath", "StandardErrorPath"})

    def test_runs_every_900_seconds_and_not_at_load(self):
        self.assertEqual(self.doc["StartInterval"], 900)
        self.assertIs(self.doc["RunAtLoad"], False)

    def test_program_arguments(self):
        self.assertEqual(self.doc["ProgramArguments"],
                         ["__PYTHON__", "-m", "ckapp.collect.run", "--portfolio", "__PORTFOLIO__"])
        self.assertNotIn("--dry-run", self.doc["ProgramArguments"])

    def test_the_interpreter_is_a_placeholder_not_the_system_python(self):
        self.assertEqual(self.doc["ProgramArguments"][0], "__PYTHON__")
        self.assertNotIn("/usr/bin/python3", PATH.read_text(encoding="utf-8"))

    def test_paths_are_placeholders(self):
        self.assertEqual(self.doc["WorkingDirectory"], "__REPO__/server")
        for key in ("StandardOutPath", "StandardErrorPath"):
            self.assertTrue(self.doc[key].startswith("__STATE__/"), key)

    def test_placeholders_only(self):
        found = set()
        for text in strings(self.doc):
            marks = set(re.findall(r"__[A-Z]+__", text))
            found |= marks
            if not marks:
                self.assertIn(text, FIXED)
            self.assertNotRegex(text, r"/(Users|home)/")
            self.assertNotIn("@", text)
        self.assertEqual(found, PLACEHOLDERS)

    def test_no_secrets_or_environment(self):
        raw = PATH.read_text(encoding="utf-8").lower()
        for word in ("token", "secret", "password", "environmentvariables"):
            self.assertNotIn(word, raw)


if __name__ == "__main__":
    unittest.main()
