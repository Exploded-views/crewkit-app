"""P1.4 enrolment and cookie sessions. Codes and tokens are generated; loopback only.

Red until ckapp.enrol, the store session methods, the config keys and the handler exist.
"""
import contextlib
import dataclasses
import hashlib
import hmac
import io
import json
import os
import re
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

try:
    from . import helpers_api as A
except ImportError:
    import helpers_api as A

from ckapp import auth, enrol, problems
from ckapp import config as cfgmod
from ckapp import store as store_mod

REPO = Path(__file__).resolve().parents[1]
TOKEN = r"[A-Za-z0-9_-]{43}"
COOKIE_30D = "HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class LoadEnrolFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "enrol.json"
        self.code = A.new_code()
        self.doc = A.write_enrol(self.path, self.code)

    def put(self, doc):
        self.path.write_text(json.dumps(doc), encoding="utf-8")

    def refused(self, doc, msg=""):
        self.put(doc)
        with self.assertRaises(ValueError, msg=msg):
            enrol.load_enrol_file(str(self.path))

    def test_a_good_file_loads_to_an_owner_grant_without_ingest(self):
        loaded = enrol.load_enrol_file(str(self.path))
        self.assertEqual(loaded.code_sha256, sha(self.code))
        self.assertEqual(loaded.expires_at, A.ENROL_EXPIRES)
        grant = loaded.grant
        self.assertEqual((grant.principal, grant.actor_kind), ("p-web", "owner"))
        self.assertEqual(grant.read, frozenset({"ev"}))
        self.assertEqual(grant.ingest, frozenset())
        self.assertIs(grant.fleet, False)
        self.assertEqual(dict(grant.max_containment), {"ev": "open"})

    def test_a_fleet_grant_with_ceilings_loads(self):
        A.write_enrol(self.path, self.code, grants=A.ENROL_OWNER)
        grant = enrol.load_enrol_file(str(self.path)).grant
        self.assertIs(grant.fleet, True)
        self.assertEqual(dict(grant.max_containment), A.LEVELS)

    def test_any_ingest_key_is_refused_even_when_empty(self):
        for ingest in ([], [["ev", "outbox"]], None, True):
            grants = dict(A.ENROL_EV, ingest=ingest)
            self.refused(dict(self.doc, grants=grants), repr(ingest))

    def test_a_missing_or_extra_key_is_refused(self):
        for key in ("code_sha256", "principal", "grants", "expires_at"):
            self.refused({k: v for k, v in self.doc.items() if k != key}, key)
        self.refused(dict(self.doc, token="x"), "extra top key")
        self.refused(dict(self.doc, actor_kind="collector"), "actor_kind")
        for key in ("read", "fleet", "max_containment"):
            self.refused(dict(self.doc, grants={k: v for k, v in A.ENROL_EV.items() if k != key}), key)
        self.refused(dict(self.doc, grants=dict(A.ENROL_EV, extra=1)), "extra grants key")

    def test_a_bad_digest_is_refused(self):
        for digest in ("", "ab" * 31, "AB" * 32, "g" * 64, sha(self.code) + "0", None, 5):
            self.refused(dict(self.doc, code_sha256=digest), repr(digest))

    def test_bad_types_are_refused(self):
        bad = [dict(self.doc, principal=5), dict(self.doc, expires_at=5), dict(self.doc, expires_at="soon"),
               dict(self.doc, expires_at=None),
               dict(self.doc, grants=dict(A.ENROL_EV, read="ev")),
               dict(self.doc, grants=dict(A.ENROL_EV, read=[1])),
               dict(self.doc, grants=dict(A.ENROL_EV, fleet=1)),
               dict(self.doc, grants=dict(A.ENROL_EV, fleet="yes")),
               dict(self.doc, grants=dict(A.ENROL_EV, max_containment={"ev": "all"})),
               dict(self.doc, grants=dict(A.ENROL_EV, max_containment=[])),
               dict(self.doc, grants=[]), [], "x", 5, None]
        for doc in bad:
            self.refused(doc, repr(doc))

    def test_malformed_json_is_refused_and_a_missing_file_is_an_oserror(self):
        self.path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            enrol.load_enrol_file(str(self.path))
        with self.assertRaises(OSError):
            enrol.load_enrol_file(str(self.path.parent / "absent.json"))


class CodeAndBodyTests(unittest.TestCase):
    def test_valid_code_is_43_to_128_url_safe_characters(self):
        self.assertTrue(enrol.valid_code("a" * 43))
        self.assertTrue(enrol.valid_code("A0_-" * 32))
        self.assertTrue(enrol.valid_code(A.new_code()))
        for bad in ("a" * 42, "a" * 129, "", "a" * 42 + "+", "a" * 42 + "/", "a" * 42 + "=",
                    "a" * 42 + " ", "a" * 42 + "\n", "a" * 42 + "é", ("a" * 43).encode(), None, 5, True):
            self.assertFalse(enrol.valid_code(bad), repr(bad))

    def test_parse_body_takes_one_object_with_one_valid_code(self):
        code = A.new_code()
        self.assertEqual(enrol.parse_body(json.dumps({"code": code}).encode()), code)
        self.assertEqual(enrol.parse_body(('{ "code" : "' + code + '" }').encode()), code)

    def test_parse_body_refuses_everything_else(self):
        code = A.new_code()
        bad = [b"", b"x", b"{}", b"[]", b"null", b'"' + code.encode() + b'"', b'{"code":null}',
               b'{"code":5}', b'{"code":"short"}', b'{"code":["' + code.encode() + b'"]}',
               json.dumps({"code": code, "x": 1}).encode(), json.dumps({"Code": code}).encode(),
               json.dumps({"code": code + "+"}).encode(), b"\xff\xfe",
               json.dumps({"code": code, "pad": "x" * enrol.MAX_BODY}).encode()]
        for raw in bad:
            self.assertIsNone(enrol.parse_body(raw), raw[:40])

    def test_parse_body_limit_is_1_kib(self):
        code = A.new_code()
        self.assertEqual(enrol.MAX_BODY, 1024)
        # an extra key is refused anyway, so the size gate is tested with whitespace padding
        exact = ('{"code":"' + code + '"}').ljust(1024).encode()
        self.assertEqual(len(exact), 1024)
        self.assertEqual(enrol.parse_body(exact), code)
        self.assertIsNone(enrol.parse_body(exact + b" "))


class CookieTextTests(unittest.TestCase):
    def test_session_cookie_exact_text(self):
        tok = A.new_code()
        self.assertEqual(enrol.session_cookie(tok, 30, False), "ck_session=" + tok + "; " + COOKIE_30D)
        self.assertEqual(enrol.session_cookie(tok, 30, True), "ck_session=" + tok + "; " + COOKIE_30D + "; Secure")
        self.assertEqual(enrol.session_cookie(tok, 7, False),
                         "ck_session=" + tok + "; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800")
        self.assertEqual(enrol.session_cookie(tok, 1, True),
                         "ck_session=" + tok + "; HttpOnly; SameSite=Strict; Path=/; Max-Age=86400; Secure")

    def test_cookie_token_reads_only_ck_session(self):
        tok = A.new_code()
        self.assertEqual(enrol.cookie_token("ck_session=" + tok), tok)
        self.assertEqual(enrol.cookie_token("a=b; ck_session=" + tok + "; c=d"), tok)
        self.assertEqual(enrol.cookie_token("a=b;ck_session=" + tok), tok)

    def test_cookie_token_is_none_for_absent_repeated_or_malformed(self):
        tok = A.new_code()
        for header in (None, "", "a=b", "ck_sessionx=" + tok, "xck_session=" + tok, "CK_SESSION=" + tok,
                       "ck_session=", "ck_session=short", "ck_session=" + tok + "+",
                       "ck_session=" + "a" * 129, 'ck_session="' + tok + '"',
                       "ck_session=" + tok + "; ck_session=" + tok,
                       "ck_session=" + tok + "; ck_session=" + A.new_code()):
            self.assertIsNone(enrol.cookie_token(header), repr(header))


class SessionStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = store_mod.Store.open(str(self.dir / "status.sqlite"))
        self.addCleanup(self.store.close)
        self.grant = auth.Grant(principal="p-web", actor_kind="owner", read=frozenset({"ev"}),
                                ingest=frozenset(), fleet=False, max_containment={"ev": "open"},
                                expires_at=None)

    def test_mint_stores_only_the_hash_grant_and_expiry(self):
        token = enrol.mint_session(self.store, self.grant, A.NOW_DT, 30)
        self.assertRegex(token, "^" + TOKEN + "$")
        rows = self.store.sessions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sha256"], sha(token))
        self.assertEqual(rows[0]["expires_at"], A.SESSION_30D_S)
        self.assertNotIn(token, json.dumps(rows))

    def test_each_mint_is_a_new_token_and_a_new_row(self):
        first = enrol.mint_session(self.store, self.grant, A.NOW_DT, 30)
        second = enrol.mint_session(self.store, self.grant, A.NOW_DT, 30)
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.store.sessions()), 2)

    def test_session_grant_returns_the_grant_with_the_session_expiry(self):
        token = enrol.mint_session(self.store, self.grant, A.NOW_DT, 30)
        got = enrol.session_grant(self.store, token, A.NOW_DT + timedelta(days=1))
        self.assertEqual((got.principal, got.actor_kind), ("p-web", "owner"))
        self.assertEqual(got.read, frozenset({"ev"}))
        self.assertEqual(got.ingest, frozenset())
        self.assertIs(got.fleet, False)
        self.assertEqual(dict(got.max_containment), {"ev": "open"})
        self.assertEqual(got.expires_at, A.SESSION_30D_S)

    def test_unknown_and_near_miss_tokens_are_none(self):
        token = enrol.mint_session(self.store, self.grant, A.NOW_DT, 30)
        for bad in (A.new_code(), token[:-1] + ("a" if token[-1] != "a" else "b"), token + "x", "", token.upper()):
            self.assertIsNone(enrol.session_grant(self.store, bad, A.NOW_DT), repr(bad))

    def test_a_session_ends_exactly_at_its_expiry(self):
        token = enrol.mint_session(self.store, self.grant, A.NOW_DT, 30)
        end = A.NOW_DT + timedelta(days=30)
        self.assertIsNotNone(enrol.session_grant(self.store, token, end - timedelta(seconds=1)))
        self.assertIsNone(enrol.session_grant(self.store, token, end))
        self.assertIsNone(enrol.session_grant(self.store, token, end + timedelta(seconds=1)))

    def test_session_days_sets_the_expiry(self):
        token = enrol.mint_session(self.store, self.grant, A.NOW_DT, 7)
        self.assertEqual(self.store.sessions()[0]["expires_at"], "2026-12-09T12:00:00Z")
        self.assertIsNone(enrol.session_grant(self.store, token, A.NOW_DT + timedelta(days=7)))

    def test_sessions_survive_a_reopen(self):
        token = enrol.mint_session(self.store, self.grant, A.NOW_DT, 30)
        again = store_mod.Store.open(str(self.dir / "status.sqlite"))
        self.addCleanup(again.close)
        self.assertIsNotNone(enrol.session_grant(again, token, A.NOW_DT))

    def test_the_comparison_is_constant_time_over_every_session(self):
        # the target is created first, so a loop that exits on a match stops after one compare
        token = enrol.mint_session(self.store, self.grant, A.NOW_DT, 30)
        for _ in range(3):
            enrol.mint_session(self.store, self.grant, A.NOW_DT, 30)
        self.assertEqual(len(self.store.sessions()), 4)
        with mock.patch("hmac.compare_digest", wraps=hmac.compare_digest) as cmp:
            self.assertIsNotNone(enrol.session_grant(self.store, token, A.NOW_DT))
        self.assertEqual(cmp.call_count, len(self.store.sessions()))


class EnrolHttpTests(A.ApiCase):
    def assertNothing(self, resp, label=""):
        self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND), label)
        self.assertEqual(resp.headers["content-type"], problems.CONTENT_TYPE, label)
        self.assertNotIn("set-cookie", resp.headers, label)

    def place(self, **kw):
        code = A.new_code()
        A.write_enrol(self.config.enrol_path, code, **kw)
        return code

    def test_a_valid_code_gives_204_and_exactly_this_cookie(self):
        code = self.place()
        resp = self.post_enrol(code)
        self.assertEqual((resp.status, resp.body), (204, b""))
        token = A.token_in(resp)
        self.assertRegex(token, "^" + TOKEN + "$")
        self.assertEqual(resp.headers["set-cookie"], "ck_session=" + token + "; " + COOKIE_30D)
        self.assertNotIn("Secure", resp.headers["set-cookie"])

    def test_the_session_is_stored_as_a_hash_only(self):
        code = self.place()
        token = A.token_in(self.post_enrol(code))
        rows = self.store.sessions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sha256"], sha(token))
        self.assertEqual(rows[0]["expires_at"], A.SESSION_30D_S)
        blob = b""
        for suffix in ("", "-wal", "-shm"):
            path = Path(self.config.db_path + suffix)
            if path.exists():
                blob += path.read_bytes()
        self.assertIn(sha(token).encode(), blob)
        self.assertNotIn(token.encode(), blob)
        self.assertNotIn(code.encode(), blob)
        self.assertNotIn(token, json.dumps(rows))
        self.assertNotIn(code, json.dumps(rows))

    def test_the_enrol_file_is_burned_on_use(self):
        code = self.place()
        self.assertEqual(self.post_enrol(code).status, 204)
        self.assertFalse(Path(self.config.enrol_path).exists())
        self.assertFalse(Path(self.config.enrol_path + ".used").exists())

    def test_a_second_use_of_the_same_code_is_the_constant_404(self):
        code = self.place()
        self.assertEqual(self.post_enrol(code).status, 204)
        self.assertNothing(self.post_enrol(code), "second use")
        self.assertEqual(len(self.store.sessions()), 1)

    def test_a_wrong_code_is_the_constant_404_and_the_file_stays(self):
        code = self.place()
        self.assertNothing(self.post_enrol(A.new_code()), "wrong")
        self.assertTrue(Path(self.config.enrol_path).exists())
        self.assertEqual(self.post_enrol(code).status, 204)

    def test_a_near_miss_code_is_refused(self):
        code = self.place()
        near = code[:-1] + ("a" if code[-1] != "a" else "b")
        self.assertNothing(self.post_enrol(near), "near miss")
        self.assertNothing(self.post_enrol(code + "a"), "longer")

    def test_no_enrol_file_is_the_constant_404(self):
        self.assertFalse(Path(self.config.enrol_path).exists())
        self.assertNothing(self.post_enrol(A.new_code()), "no file")

    def test_an_unset_enrol_path_is_the_constant_404(self):
        config = dataclasses.replace(self.config, enrol_path=None)
        server = A.Server(config, self.store, self.table, A.clock)
        self.addCleanup(server.stop)
        self.assertNothing(self.post_enrol(A.new_code(), server=server), "no path")

    def test_an_unloadable_file_is_the_constant_404(self):
        code = A.new_code()
        for doc in (b"{not json", b"[]", b""):
            Path(self.config.enrol_path).write_bytes(doc)
            self.assertNothing(self.post_enrol(code), repr(doc))

    def test_a_file_with_an_ingest_grant_never_enrols(self):
        code = A.new_code()
        grants = dict(A.ENROL_EV, ingest=[["ev", "outbox"]])
        A.write_enrol(self.config.enrol_path, code, grants=grants)
        self.assertNothing(self.post_enrol(code), "ingest grant")
        self.assertEqual(self.store.sessions(), [])

    def test_an_expired_code_is_refused_at_or_after_expiry(self):
        for stamp in (A.NOW_S, "2026-12-02T11:59:59Z", "2020-01-01T00:00:00Z"):
            code = self.place(expires_at=stamp)
            self.assertNothing(self.post_enrol(code), stamp)
        code = self.place(expires_at="2026-12-02T12:00:01Z")
        self.assertEqual(self.post_enrol(code).status, 204)

    def test_bad_bodies_are_the_constant_404(self):
        code = self.place()
        long_code = code + "a" * 86
        bodies = [b"", b"not json", b"[]", b"{}", b'{"code":5}', b'{"code":null}',
                  json.dumps({"code": code[:42]}).encode(),
                  json.dumps({"code": long_code[:129]}).encode(), json.dumps({"code": code + "+"}).encode(),
                  json.dumps({"code": code, "extra": 1}).encode(), json.dumps(code).encode(),
                  json.dumps({"code": code, "pad": "x" * 1100}).encode()]
        for body in bodies:
            A.write_enrol(self.config.enrol_path, code)
            self.assertNothing(self.post_enrol(code, body=body), repr(body[:40]))

    def test_a_body_over_1_kib_is_refused_even_with_the_right_code(self):
        code = self.place()
        body = ('{"code":"' + code + '"}').ljust(1025).encode()
        self.assertNothing(self.post_enrol(code, body=body), "1025 bytes")

    def test_a_missing_content_length_is_the_constant_404_not_a_411(self):
        self.place()
        resp = self.server.post_headers_only(A.API + "/enrol")
        self.assertNothing(resp, "no length")

    def test_enrol_answers_only_to_post(self):
        self.place()
        for method in ("GET", "PUT", "DELETE", "PATCH"):
            resp = self.server.request(method, A.API + "/enrol")
            self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND), method)

    def test_five_wrong_codes_burn_the_file(self):
        code = self.place()
        for _ in range(5):
            self.assertNothing(self.post_enrol(A.new_code()), "wrong")
        self.assertFalse(Path(self.config.enrol_path).exists())
        self.assertNothing(self.post_enrol(code), "right code after the burn")
        self.assertEqual(self.store.sessions(), [])

    def test_four_wrong_codes_do_not_burn_it(self):
        code = self.place()
        for _ in range(4):
            self.assertNothing(self.post_enrol(A.new_code()), "wrong")
        self.assertTrue(Path(self.config.enrol_path).exists())
        self.assertEqual(self.post_enrol(code).status, 204)

    def test_a_failed_burn_fails_closed_with_no_cookie(self):
        code = self.place()
        with mock.patch("os.replace", side_effect=OSError("denied")):
            resp = self.post_enrol(code)
        self.assertNotIn("set-cookie", resp.headers)
        self.assertEqual(self.store.sessions(), [])
        self.assertIn((resp.status, resp.body), {(404, problems.NOT_FOUND), (500, problems.INTERNAL)})

    def test_a_failed_unlink_fails_closed_with_no_cookie(self):
        code = self.place()
        with mock.patch("os.unlink", side_effect=OSError("denied")):
            resp = self.post_enrol(code)
        self.assertNotIn("set-cookie", resp.headers)
        self.assertEqual(self.store.sessions(), [])
        self.assertIn((resp.status, resp.body), {(404, problems.NOT_FOUND), (500, problems.INTERNAL)})

    def enrol_with(self, code, headers):
        return self.server.request("POST", A.API + "/enrol", body=A.enrol_body(code), headers=headers)

    def assertUntouched(self, code_file_bytes):
        self.assertEqual(Path(self.config.enrol_path).read_bytes(), code_file_bytes)
        self.assertEqual(self.store.sessions(), [])

    def test_a_content_type_other_than_application_json_is_the_constant_404(self):
        code = self.place()
        before = Path(self.config.enrol_path).read_bytes()
        for ctype in (None, "", "text/plain", "text/plain;charset=UTF-8", "application/x-www-form-urlencoded",
                      "multipart/form-data; boundary=x", "text/json", "application/jsonx",
                      "application/json2", "application/problem+json", "application/json, text/plain",
                      "xapplication/json"):
            headers = {} if ctype is None else {"Content-Type": ctype}
            self.assertNothing(self.enrol_with(code, headers), repr(ctype))
            self.assertUntouched(before)

    def test_a_wrong_content_type_does_not_advance_the_wrong_code_counter(self):
        code = self.place()
        for _ in range(12):
            self.assertNothing(self.enrol_with(A.new_code(), {"Content-Type": "text/plain"}), "wrong code")
        self.assertTrue(Path(self.config.enrol_path).exists())
        self.assertEqual(self.post_enrol(code).status, 204)

    def test_application_json_with_a_charset_is_accepted(self):
        code = self.place()
        resp = self.enrol_with(code, {"Content-Type": "application/json; charset=utf-8"})
        self.assertEqual((resp.status, resp.body), (204, b""))
        self.assertRegex(A.token_in(resp), "^" + TOKEN + "$")

    def test_a_cross_site_fetch_metadata_header_is_the_constant_404(self):
        code = self.place()
        before = Path(self.config.enrol_path).read_bytes()
        for site in ("cross-site", "same-site", "none", "", "other"):
            headers = {"Content-Type": "application/json", "Sec-Fetch-Site": site}
            self.assertNothing(self.enrol_with(code, headers), repr(site))
            self.assertUntouched(before)

    def test_cross_site_requests_do_not_advance_the_wrong_code_counter(self):
        code = self.place()
        headers = {"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"}
        for _ in range(12):
            self.assertNothing(self.enrol_with(A.new_code(), headers), "wrong code")
        self.assertTrue(Path(self.config.enrol_path).exists())
        self.assertEqual(self.post_enrol(code).status, 204)

    def test_a_same_origin_or_absent_fetch_metadata_header_is_accepted(self):
        for site in ("same-origin", None):
            code = self.place()
            headers = {"Content-Type": "application/json"}
            if site is not None:
                headers["Sec-Fetch-Site"] = site
            resp = self.enrol_with(code, headers)
            self.assertEqual(resp.status, 204, repr(site))
            self.assertIn("set-cookie", resp.headers)

    def test_a_huge_declared_length_with_no_body_is_the_constant_404_at_once(self):
        self.place()
        began = time.monotonic()
        resp = self.server.post_headers_only(A.API + "/enrol", content_length=10 ** 9,
                                             headers={"Content-Type": "application/json"})
        self.assertLess(time.monotonic() - began, 2)
        self.assertNothing(resp, "huge length")
        self.assertTrue(Path(self.config.enrol_path).exists())
        self.assertEqual(self.store.sessions(), [])

    def test_redeem_compares_the_digest_with_hmac_compare_digest(self):
        self.place()
        with mock.patch("hmac.compare_digest", wraps=hmac.compare_digest) as cmp:
            self.assertNothing(self.post_enrol(A.new_code()), "wrong")
        self.assertGreaterEqual(cmp.call_count, 1)

    def test_an_enrol_file_that_is_a_symlink_never_enrols(self):
        code = A.new_code()
        real = self.root / "real-enrol.json"
        A.write_enrol(real, code)
        os.symlink(real, self.config.enrol_path)
        self.assertNothing(self.post_enrol(code), "symlink")
        self.assertEqual(self.store.sessions(), [])
        self.assertTrue(real.exists())

    def test_an_enrol_file_readable_by_group_or_world_never_enrols(self):
        for mode in (0o640, 0o604, 0o644, 0o660, 0o666):
            code = A.new_code()
            A.write_enrol(self.config.enrol_path, code, mode=mode)
            self.assertNothing(self.post_enrol(code), oct(mode))
            self.assertEqual(self.store.sessions(), [], oct(mode))

    def test_an_enrol_file_with_mode_0600_enrols(self):
        code = A.new_code()
        A.write_enrol(self.config.enrol_path, code, mode=0o600)
        self.assertEqual(self.post_enrol(code).status, 204)

    def test_one_code_redeemed_by_many_at_once_wins_once(self):
        code = self.place()
        results, gate = [], threading.Barrier(8)

        def go():
            gate.wait()
            results.append(self.post_enrol(code))

        threads = [threading.Thread(target=go) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(len(results), 8)
        self.assertEqual(sorted(r.status for r in results), [204] + [404] * 7)
        self.assertEqual(len(self.store.sessions()), 1)

    def test_codes_and_tokens_never_appear_in_logs_or_response_bodies(self):
        good, wrong, extra = A.new_code(), A.new_code(), A.new_code()
        seen, err = [], io.StringIO()
        A.write_enrol(self.config.enrol_path, good)
        with contextlib.redirect_stderr(err):
            seen.append(self.post_enrol(wrong))
            seen.append(self.post_enrol(wrong, body=b"junk " + wrong.encode()))
            win = self.post_enrol(good)
            token = A.token_in(win)
            seen.append(self.post_enrol(good))
            seen.append(self.server.request("GET", "/enrol?code=" + extra))
            seen.append(self.get_with_cookie("/home", token))
            seen.append(self.get_with_cookie("/meta", token))
            seen.append(self.get_with_cookie("/home", wrong))
            seen.append(self.server.request("GET", "/enrol", headers={"Cookie": "ck_session=" + token}))
        logs = err.getvalue()
        for secret in (good, wrong, extra, token):
            self.assertNotIn(secret, logs)
        self.assertNotIn("ck_session", logs)
        for resp in seen:
            for secret in (good, wrong, extra, token):
                self.assertNotIn(secret.encode(), resp.raw)
        self.assertNotIn(good.encode(), win.raw)
        self.assertNotIn(token.encode(), win.body)
        for line in logs.splitlines():
            self.assertRegex(line, r"^(GET|POST) (/|/enrol|/api/v1/enrol|/api/v1/home|/api/v1/meta|-) \d{3}$")
        self.assertIn("POST /api/v1/enrol 204", logs.splitlines())


class TlsEnrolTests(A.ApiCase):
    config_extra = {"tls": True, "session_days": 7}

    def test_tls_adds_secure_and_session_days_sets_max_age(self):
        code = A.new_code()
        A.write_enrol(self.config.enrol_path, code)
        resp = self.post_enrol(code)
        token = A.token_in(resp)
        self.assertEqual(resp.headers["set-cookie"],
                         "ck_session=" + token + "; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800; Secure")
        self.assertEqual(self.store.sessions()[0]["expires_at"], "2026-12-09T12:00:00Z")


class CookieAuthTests(A.ApiCase):
    def test_a_cookie_reads_the_three_get_routes_as_the_same_grant_would_by_bearer(self):
        token = self.enrol()
        for path in ("/meta", "/home", "/needs-owner", "/needs-owner?client=ev&limit=2",
                     "/needs-owner?kind=gate"):
            by_cookie = self.get_with_cookie(path, token)
            by_bearer = self.get(path, who="ev_reader")
            self.assertEqual(by_cookie.status, 200, path)
            self.assertEqual(by_cookie.body, by_bearer.body, path)
        home = self.get_with_cookie("/home", token).json()
        self.assertEqual([r["id"] for r in home["needs"]], A.NEEDS_ORDER)

    def test_the_cookie_grant_is_scoped_like_a_bearer_grant(self):
        token = self.enrol()
        walled = self.get_with_cookie("/needs-owner?client=client-a", token)
        self.assertEqual((walled.status, walled.body), (404, problems.NOT_FOUND))
        self.assertNotIn(b"client-a", self.get_with_cookie("/meta", token).raw)

    def test_a_fleet_cookie_sees_walled_clients_only_as_counts(self):
        token = self.enrol(grants=A.ENROL_OWNER)
        home = self.get_with_cookie("/home", token).json()
        self.assertEqual({c["client"]: c["open"] for c in home["counts"]}["client-a"], 2)
        self.assertFalse(any(r["client"] in ("client-a", "client-b") for r in home["needs"]))

    def test_two_sessions_both_work(self):
        first, second = self.enrol(), self.enrol(grants=A.ENROL_OWNER)
        self.assertNotEqual(first, second)
        self.assertEqual(self.get_with_cookie("/home", first).status, 200)
        self.assertEqual(self.get_with_cookie("/home", second).status, 200)

    def test_a_cookie_never_authorizes_ingest(self):
        token = self.enrol(grants=A.ENROL_OWNER)
        before = self.store.last_seq("ev", "outbox")
        feed = A.body_of(A.make_feed("ev", "outbox", 99, counts=[{"client": "ev", "open": 1}]))
        for client in ("ev", "client-a"):
            resp = self.server.request("POST", A.API + "/ingest?client=" + client, body=feed,
                                       headers={"Cookie": "ck_session=" + token})
            self.assertEqual((resp.status, resp.body), (401, problems.UNAUTHORIZED), client)
        self.assertEqual(self.store.last_seq("ev", "outbox"), before)

    def test_no_cookie_a_garbled_cookie_or_an_unknown_cookie_is_the_constant_401(self):
        token = self.enrol()
        for header in (None, "", "ck_session=", "ck_session=" + A.new_code(), "other=" + token,
                       "ck_session=" + token + "x", "ck_session=" + token[:-1],
                       "ck_session=" + token + "; ck_session=" + token):
            resp = self.server.request("GET", A.API + "/home", headers={} if header is None else {"Cookie": header})
            self.assertEqual((resp.status, resp.body), (401, problems.UNAUTHORIZED), repr(header))

    def test_a_bearer_token_in_the_cookie_slot_is_not_a_session(self):
        resp = self.get_with_cookie("/home", self.tok["owner"])
        self.assertEqual((resp.status, resp.body), (401, problems.UNAUTHORIZED))

    def test_an_authorization_header_means_the_cookie_is_ignored(self):
        token = self.enrol()
        for header in ("Bearer " + "x" * 20, "Bearer " + A.new_code(), "Basic abc", "junk"):
            resp = self.get_with_cookie("/home", token, headers={"Authorization": header})
            self.assertEqual((resp.status, resp.body), (401, problems.UNAUTHORIZED), header)
        both = self.get_with_cookie("/home", token, headers={"Authorization": "Bearer " + self.tok["owner"]})
        self.assertEqual(both.status, 200)
        self.assertEqual(both.body, self.get("/home").body)

    def test_cookie_and_bearer_are_both_still_fine_alone(self):
        self.assertEqual(self.get("/home").status, 200)
        self.assertEqual(self.get("/home", who=None).status, 401)

    def test_health_is_open_with_or_without_a_cookie(self):
        token = self.enrol()
        self.assertEqual(self.get_with_cookie("/health", token).status, 200)

    def test_a_session_expires_at_its_expiry_with_the_constant_401(self):
        now = [A.NOW_DT]
        server = A.Server(self.config, self.store, self.table, lambda: now[0])
        self.addCleanup(server.stop)
        token = self.enrol(server=server)
        end = A.NOW_DT + timedelta(days=30)
        now[0] = end - timedelta(seconds=1)
        self.assertEqual(self.get_with_cookie("/home", token, server=server).status, 200)
        for moment in (end, end + timedelta(seconds=1), end + timedelta(days=400)):
            now[0] = moment
            resp = self.get_with_cookie("/home", token, server=server)
            self.assertEqual((resp.status, resp.body), (401, problems.UNAUTHORIZED), str(moment))

    def test_sessions_survive_a_restart_of_the_store_and_server(self):
        token = self.enrol()
        again = store_mod.Store.open(self.config.db_path)
        self.addCleanup(again.close)
        server = A.Server(self.config, again, self.table, A.clock)
        self.addCleanup(server.stop)
        self.assertEqual(self.get_with_cookie("/home", token, server=server).status, 200)


class ConfigWebTests(unittest.TestCase):
    HEAD = 'bind_host = "127.0.0.1"\nport = 8787\ndb_path = "d.sqlite"\ntokens_path = "t.json"\n'
    TAIL = '\n[clients]\nev = "open"\n\n[intervals]\noutbox = 900\n'

    def load(self, extra=""):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "status.toml"
            path.write_text(self.HEAD + extra + self.TAIL, encoding="utf-8")
            return cfgmod.load(str(path))

    def test_defaults(self):
        cfg = self.load()
        self.assertEqual(cfg.web_dir, str(REPO / "web"))
        self.assertEqual(cfgmod.DEFAULT_WEB_DIR, str(REPO / "web"))
        self.assertIsNone(cfg.enrol_path)
        self.assertIs(cfg.tls, False)
        self.assertEqual(cfg.session_days, 30)

    def test_the_new_keys_are_read(self):
        cfg = self.load('web_dir = "site"\nenrol_path = "data/enrol.json"\ntls = true\nsession_days = 7\n')
        self.assertEqual((cfg.web_dir, cfg.enrol_path, cfg.tls, cfg.session_days),
                         ("site", "data/enrol.json", True, 7))

    def test_wrong_types_and_ranges_are_refused(self):
        for extra in ('tls = "yes"\n', "tls = 1\n", "session_days = 0\n", "session_days = -3\n",
                      'session_days = "7"\n', "session_days = true\n", "session_days = 1.5\n",
                      "web_dir = 5\n", "enrol_path = 5\n", "enrol_path = true\n"):
            with self.assertRaises(ValueError, msg=extra):
                self.load(extra)

    def test_session_days_outside_1_to_365_is_refused(self):
        for days in (0, -1, 366, 1000, 10000000, 10 ** 12):
            with self.assertRaises(ValueError, msg=str(days)):
                self.load("session_days = %d\n" % days)

    def test_session_days_1_and_365_are_accepted(self):
        for days in (1, 30, 365):
            self.assertEqual(self.load("session_days = %d\n" % days).session_days, days)

    def test_the_example_file_loads_with_the_placeholders(self):
        cfg = cfgmod.load(str(REPO / "status.example.toml"))
        self.assertEqual((cfg.web_dir, cfg.enrol_path, cfg.tls, cfg.session_days),
                         ("web", "data/enrol.json", False, 30))


class FifoEnrolFileTests(A.ApiCase):
    """P1.5 nit F1: a FIFO at the enrol path must not block the open, and so must not hold the lock."""

    def setUp(self):
        super().setUp()
        os.mkfifo(self.config.enrol_path, 0o600)
        self.addCleanup(self.release_reader)

    def release_reader(self):
        """Open the write end without blocking, so a reader stuck in open() can go on."""
        with contextlib.suppress(OSError):
            os.close(os.open(self.config.enrol_path, os.O_WRONLY | os.O_NONBLOCK))

    def test_load_enrol_file_returns_promptly_and_refuses_a_fifo(self):
        outcome = []

        def attempt():
            try:
                enrol.load_enrol_file(self.config.enrol_path)
                outcome.append("loaded")
            except (OSError, ValueError) as err:
                outcome.append(type(err).__name__)

        thread = threading.Thread(target=attempt, daemon=True)
        thread.start()
        thread.join(2)
        self.assertFalse(thread.is_alive(), "load_enrol_file blocked on a FIFO")
        self.assertEqual(len(outcome), 1)
        self.assertNotEqual(outcome[0], "loaded")

    def test_a_fifo_at_the_enrol_path_gives_the_constant_404_in_under_2_seconds(self):
        started = time.monotonic()
        resp = self.post_enrol(A.new_code())
        self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND))
        self.assertLess(time.monotonic() - started, 2)

    def test_the_lock_is_not_held_after_a_fifo(self):
        self.post_enrol(A.new_code())
        os.unlink(self.config.enrol_path)
        code = A.new_code()
        A.write_enrol(self.config.enrol_path, code)
        started = time.monotonic()
        resp = self.post_enrol(code)
        self.assertEqual(resp.status, 204)
        self.assertLess(time.monotonic() - started, 2)


if __name__ == "__main__":
    unittest.main()
