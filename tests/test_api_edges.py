"""Edge tests for the API: the last-line checks, projection at a lowered ceiling, raw requests."""
import contextlib
import hashlib
import io
import socket
import unittest
from unittest import mock

try:
    from . import helpers_api as A
except ImportError:
    import helpers_api as A

from ckapp import auth, contract, problems, walls

PATHS = ("/meta", "/home", "/needs-owner")


class ProjectRowTests(unittest.TestCase):
    def test_titles_drops_url_and_open_keeps_it(self):
        row = A.make_item("ob:x-1", "ev", url="https://example.invalid/x")
        self.assertIsNone(walls.project_row(row, "titles")["url"])
        self.assertEqual(walls.project_row(row, "open"), row)
        self.assertEqual(row["url"], "https://example.invalid/x")

    def test_unattributed_loses_its_text(self):
        row = A.make_item("ob:x-1", "unattributed", url="https://example.invalid/x")
        out = walls.project_row(row, "open")
        self.assertEqual((out["title"], out["url"], out["project"]), (None, None, None))
        self.assertEqual(row["title"], "title ob:x-1")

    def test_counts_level_has_no_row(self):
        with self.assertRaises(walls.WallBreach):
            walls.project_row(A.make_item("ob:x-1", "ev"), "counts")


class LoweredCeilingTests(A.ApiCase):
    def test_titles_ceiling_drops_the_url_at_the_api(self):
        spec = dict(actor_kind="owner", read=["ev"], ingest=[], fleet=False,
                    max_containment={"ev": "titles"}, expires_at=None)
        path = self.root / "titles-tokens.json"
        tok = A.write_tokens(path, {"titles": spec})
        server = A.Server(self.config, self.store, auth.load_tokens(str(path)), A.clock)
        self.addCleanup(server.stop)
        resp = server.request("GET", A.API + "/needs-owner", token=tok["titles"])
        self.assertEqual(resp.status, 200)
        rows = resp.json()["items"]
        self.assertEqual([r["id"] for r in rows], A.NEEDS_ORDER)
        self.assertTrue(all(r["url"] is None for r in rows))
        self.assertTrue(all(r["title"] is not None for r in rows))


class LastLineTests(A.ApiCase):
    def test_wall_breach_becomes_the_constant_500(self):
        with mock.patch.object(walls, "assert_scoped", side_effect=walls.WallBreach("x")):
            for path in PATHS:
                resp = self.get(path)
                self.assertEqual((resp.status, resp.body), (500, problems.INTERNAL), path)

    def test_invalid_body_never_leaves(self):
        with mock.patch.object(contract, "validate", side_effect=ValueError("x")):
            for path in PATHS:
                resp = self.get(path)
                self.assertEqual((resp.status, resp.body), (500, problems.INTERNAL), path)

    def test_unexpected_error_becomes_the_constant_500(self):
        with mock.patch.object(self.store, "sources", side_effect=RuntimeError("CANARY")):
            resp = self.get("/meta")
        self.assertEqual((resp.status, resp.body), (500, problems.INTERNAL))
        self.assertNotIn(b"CANARY", resp.raw)

    def test_assert_scoped_runs_on_every_200(self):
        with mock.patch.object(walls, "assert_scoped", wraps=walls.assert_scoped) as spy:
            for path in PATHS:
                self.assertEqual(self.get(path).status, 200)
        self.assertEqual(spy.call_count, len(PATHS))


class SchemeAndTagTests(A.ApiCase):
    def test_lowercase_bearer_scheme_authenticates(self):
        for scheme in ("bearer", "BEARER"):
            resp = self.server.request("GET", A.API + "/home",
                                       headers={"Authorization": scheme + " " + self.tok["owner"]})
            self.assertEqual(resp.status, 200, scheme)

    def test_if_none_match_star_and_weak_tags_give_304(self):
        resp = self.get("/home")
        etag = resp.headers["etag"]
        self.assertEqual(etag, '"' + hashlib.sha256(resp.body).hexdigest() + '"')
        for value in ("*", "W/" + etag, '"other", W/' + etag, "W/" + etag + ', "other"'):
            again = self.get("/home", headers={"If-None-Match": value})
            self.assertEqual((again.status, again.body), (304, b""), value)
        other = self.get("/home", headers={"If-None-Match": 'W/"' + "0" * 64 + '"'})
        self.assertEqual(other.status, 200)


class BodyCapTests(A.ApiCase):
    CAP = 64 * 1024

    def fill(self, count, size):
        items = [A.make_item(f"ob:el-{n:03d}", "ev", title="t" * size,
                             waiting_since="2026-12-02T09:00:00Z") for n in range(count)]
        self.store.replace_feed("ev", "outbox", A.make_feed(
            "ev", seq=2, items=items, counts=[{"client": "ev", "open": count}],
            collected_at=A.ago(30)), A.NOW_S)

    def test_oversize_needs_page_is_the_constant_500(self):
        self.fill(200, 400)
        resp = self.get("/needs-owner?client=ev&limit=200")
        self.assertEqual((resp.status, resp.body), (500, problems.INTERNAL))
        self.assertNotIn("etag", resp.headers)

    def test_oversize_home_is_the_constant_500(self):
        self.fill(60, 2000)
        resp = self.get("/home")
        self.assertEqual((resp.status, resp.body), (500, problems.INTERNAL))

    def test_a_small_page_of_the_same_feed_still_works(self):
        self.fill(200, 400)
        resp = self.get("/needs-owner?client=ev&limit=20")
        self.assertEqual(resp.status, 200)
        self.assertLessEqual(len(resp.body), self.CAP)
        self.assertEqual(len(resp.json()["items"]), 20)


class RawRequestTests(A.ApiCase):
    def raw(self, data: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=5) as sock:
            sock.sendall(data)
            chunks = []
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
        return b"".join(chunks)

    def test_unsupported_method_gets_the_constant_404_and_no_log_echo(self):
        # Contract change (review finding 7): was the constant 400; the docs say 404.
        sink = io.StringIO()
        with contextlib.redirect_stderr(sink):
            data = self.raw(b"CANARYVERB /api/v1/home HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertTrue(data.startswith(b"HTTP/1.0 404"))
        self.assertTrue(data.endswith(problems.NOT_FOUND))
        self.assertNotIn(b"CANARY", data)
        self.assertNotIn("CANARY", sink.getvalue())

    @staticmethod
    def shape(data: bytes) -> tuple:
        """Status line, the stable headers and the body of a raw response."""
        head, _, body = data.partition(b"\r\n\r\n")
        lines = head.split(b"\r\n")
        keep = (b"content-type", b"content-length", b"cache-control", b"www-authenticate")
        return lines[0], sorted(l for l in lines[1:] if l.split(b":")[0].lower() in keep), body

    def test_unknown_method_is_byte_identical_to_unknown_route(self):
        want = self.shape(self.raw(b"GET /api/v1/nope HTTP/1.1\r\nHost: x\r\n\r\n"))
        self.assertEqual(want[0], b"HTTP/1.0 404 Not Found")
        for method in (b"FOO", b"PROPFIND", b"MKCOL", b"CANARYVERB"):
            for path in (b"/api/v1/home", b"/nope"):
                data = self.raw(method + b" " + path + b" HTTP/1.1\r\nHost: x\r\n\r\n")
                self.assertEqual(self.shape(data), want, (method, path))

    def test_unknown_path_is_not_logged(self):
        sink = io.StringIO()
        with contextlib.redirect_stderr(sink):
            data = self.raw(b"GET /api/v1/CANARY-path HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertTrue(data.endswith(problems.NOT_FOUND))
        self.assertNotIn("CANARY", sink.getvalue())
        self.assertIn("GET - 404", sink.getvalue())

    def test_head_gets_headers_only(self):
        data = self.raw(b"HEAD /api/v1/home HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertTrue(data.startswith(b"HTTP/1.0 404"))
        self.assertTrue(data.endswith(b"\r\n\r\n"))

    def test_401_names_the_scheme_only(self):
        resp = self.get("/home", who=None)
        self.assertEqual(resp.headers["www-authenticate"], "Bearer")


if __name__ == "__main__":
    unittest.main()
