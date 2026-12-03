import copy
import hmac
import json
import secrets
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

try:
    from . import helpers_api as A
except ImportError:
    import helpers_api as A

from ckapp import auth


class AuthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "tokens.json"
        self.tok = A.write_tokens(self.path)
        self.entries = json.loads(self.path.read_text(encoding="utf-8"))

    def table(self):
        return auth.load_tokens(str(self.path))

    def rewrite(self, entries):
        self.path.write_text(json.dumps(entries), encoding="utf-8")

    def test_hash_token_known_vector(self):
        self.assertEqual(
            auth.hash_token("abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")

    def test_file_stores_hashes_only(self):
        text = self.path.read_text(encoding="utf-8")
        for tok in self.tok.values():
            self.assertNotIn(tok, text)
        for entry in self.entries:
            self.assertEqual(entry["sha256"], auth.hash_token(self.tok[entry["principal"][2:]]))

    def test_load_builds_grants(self):
        table = self.table()
        self.assertEqual(len(table), len(A.PERSONAS))
        grants = {g.principal: g for _, g in table}
        typed = grants["p-typed"]
        self.assertEqual(typed.read, frozenset({"ev", "client-a"}))
        self.assertEqual(typed.max_containment, {"ev": "open", "client-a": "typed"})
        self.assertFalse(typed.fleet)
        self.assertEqual(typed.actor_kind, "owner")
        self.assertIsNone(typed.expires_at)
        ing = grants["p-ingest_only"]
        self.assertEqual(ing.ingest, frozenset({("ev", "outbox"), ("client-a", "outbox")}))
        self.assertEqual(ing.actor_kind, "collector")
        self.assertTrue(grants["p-owner"].fleet)
        self.assertEqual(grants["p-expired"].expires_at, "2026-12-01T00:00:00Z")

    def test_plaintext_looking_keys_refuse_whole_file(self):
        for key in ("token", "secret", "value"):
            entries = copy.deepcopy(self.entries)
            entries[-1][key] = secrets.token_urlsafe(16)
            self.rewrite(entries)
            with self.assertRaises(ValueError, msg=key):
                self.table()

    def test_bad_sha_refuses_whole_file(self):
        good = self.entries[0]["sha256"]
        for bad in (good.upper(), good[:63], good + "0", "z" * 64, "", None, 5):
            entries = copy.deepcopy(self.entries)
            entries[-1]["sha256"] = bad
            self.rewrite(entries)
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.table()
        entries = copy.deepcopy(self.entries)
        del entries[-1]["sha256"]
        self.rewrite(entries)
        with self.assertRaises(ValueError):
            self.table()

    def test_not_a_list_or_not_json_refused(self):
        self.path.write_text(json.dumps({"entries": []}), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.table()
        self.path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.table()

    def test_bearer_parse_and_grant(self):
        table = self.table()
        grant = auth.authenticate("Bearer " + self.tok["ev_reader"], table, A.NOW_DT)
        self.assertEqual(grant.principal, "p-ev_reader")
        self.assertEqual(grant.read, frozenset({"ev"}))
        other = auth.authenticate("Bearer " + self.tok["owner"], table, A.NOW_DT)
        self.assertEqual(other.principal, "p-owner")

    def test_scheme_is_case_insensitive(self):
        table = self.table()
        for scheme in ("bearer", "BEARER", "bEaReR"):
            grant = auth.authenticate(scheme + " " + self.tok["ev_reader"], table, A.NOW_DT)
            self.assertIsNotNone(grant, scheme)
            self.assertEqual(grant.principal, "p-ev_reader")
        self.assertIsNone(auth.authenticate("Basic " + self.tok["ev_reader"], table, A.NOW_DT))

    def test_ceilings_are_read_only(self):
        for _, grant in self.table():
            ceilings = grant.max_containment
            with self.assertRaises(TypeError):
                ceilings["ev"] = "open"
            with self.assertRaises(TypeError):
                ceilings["client-b"] = "titles"
            with self.assertRaises(TypeError):
                del ceilings["ev"]

    def test_missing_malformed_or_wrong_token_is_none(self):
        table = self.table()
        tok = self.tok["owner"]
        cases = [None, "", "Bearer", "Bearer ", "Basic " + tok, tok,
                 "Bearer " + secrets.token_urlsafe(32), "Bearer " + tok[:-1] + ("A" if tok[-1] != "A" else "B")]
        for header in cases:
            self.assertIsNone(auth.authenticate(header, table, A.NOW_DT), repr(header))

    def test_token_length_and_charset_rules(self):
        short = secrets.token_hex(4)
        long = secrets.token_urlsafe(300)
        ctl = secrets.token_urlsafe(20) + "\x7f"
        wide = secrets.token_urlsafe(20) + "é"
        personas = {"p": A.PERSONAS["owner"]}
        table = []
        for token in (short, long, ctl, wide):
            entry = A.token_entry(token, "p-x", personas["p"])
            self.rewrite([entry])
            table = auth.load_tokens(str(self.path))
            self.assertIsNone(auth.authenticate("Bearer " + token, table, A.NOW_DT), repr(len(token)))
        ok = secrets.token_urlsafe(12)  # 16 characters
        self.assertEqual(len(ok), 16)
        self.rewrite([A.token_entry(ok, "p-x", personas["p"])])
        table = auth.load_tokens(str(self.path))
        self.assertIsNotNone(auth.authenticate("Bearer " + ok, table, A.NOW_DT))

    def test_expired_is_none_and_unexpired_passes(self):
        table = self.table()
        header = "Bearer " + self.tok["expired"]
        self.assertIsNone(auth.authenticate(header, table, A.NOW_DT))
        early = A.NOW_DT - timedelta(days=30)
        self.assertEqual(auth.authenticate(header, table, early).principal, "p-expired")

    def test_every_entry_compared_no_early_exit(self):
        table = self.table()
        calls = []
        real = hmac.compare_digest

        def counting(a, b):
            calls.append(1)
            return real(a, b)

        with mock.patch.object(hmac, "compare_digest", counting):
            first = auth.authenticate("Bearer " + self.tok["owner"], table, A.NOW_DT)
        self.assertEqual(first.principal, "p-owner")
        self.assertGreaterEqual(len(calls), len(table))

    def test_token_never_in_repr(self):
        table = self.table()
        tok = self.tok["typed"]
        grant = auth.authenticate("Bearer " + tok, table, A.NOW_DT)
        self.assertNotIn(tok, repr(grant))
        self.assertNotIn(tok, str(grant))
        self.assertNotIn(tok, repr(table))
        self.assertFalse(any(tok in str(v) for v in vars(grant).values()))


if __name__ == "__main__":
    unittest.main()
