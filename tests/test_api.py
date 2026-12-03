import base64
import contextlib
import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

try:
    from . import helpers_api as A
except ImportError:
    import helpers_api as A

import ckapp
from ckapp import api, contract, problems
from ckapp import config as cfgmod
from ckapp import store as store_mod

SCHEMAS = {"/meta": "meta", "/home": "home", "/needs-owner": "needs"}


def ids(rows):
    return [row["id"] for row in rows]


class HealthTests(A.ApiCase):
    def test_health_needs_no_auth_and_has_no_client_names(self):
        resp = self.get("/health", who=None)
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.json(), {"ok": True, "collected_at": A.ago(60)})
        for word in (b"client-a", b"client-b", b"ev", b"unattributed"):
            self.assertNotIn(word, resp.body)

    def test_health_collected_at_null_on_empty_store(self):
        empty = store_mod.Store.open(str(self.root / "empty.sqlite"))
        self.addCleanup(empty.close)
        server = A.Server(self.config, empty, self.table, A.clock)
        self.addCleanup(server.stop)
        resp = server.request("GET", A.API + "/health")
        self.assertEqual(resp.json(), {"ok": True, "collected_at": None})


class MetaTests(A.ApiCase):
    def test_meta_shape_owner(self):
        resp = self.get("/meta")
        self.assertEqual(resp.status, 200)
        doc = resp.json()
        contract.validate(doc, "meta")
        self.assertEqual(doc["version"], ckapp.__version__)
        self.assertEqual(doc["generated_at"], A.NOW_S)
        self.assertEqual(doc["accepted_majors"], ["v1"])
        self.assertEqual(doc["clients"], ["client-a", "client-b", "ev", "unattributed"])
        self.assertEqual(doc["sources"], [
            {"source": "client-a/outbox", "collected_at": A.ago(3600), "stale": True},
            {"source": "client-b/outbox", "collected_at": A.ago(1800), "stale": False},
            {"source": "ev/outbox", "collected_at": A.ago(60), "stale": False},
        ])

    def test_stale_is_strictly_more_than_twice_interval(self):
        self.store.replace_feed("client-b", "outbox", A.make_feed(
            "client-b", seq=2, counts=[{"client": "client-b", "open": 1}],
            collected_at=A.ago(1801)), A.NOW_S)
        sources = {s["source"]: s["stale"] for s in self.get("/meta").json()["sources"]}
        self.assertTrue(sources["client-b/outbox"])
        self.assertFalse(sources["ev/outbox"])

    def test_meta_scoped_to_visible_clients(self):
        doc = self.get("/meta", who="ev_reader").json()
        self.assertEqual(doc["clients"], ["ev"])
        self.assertEqual([s["source"] for s in doc["sources"]], ["ev/outbox"])


class HomeTests(A.ApiCase):
    def test_home_owner(self):
        resp = self.get("/home")
        self.assertEqual(resp.status, 200)
        doc = resp.json()
        contract.validate(doc, "home")
        self.assertEqual(doc["generated_at"], A.NOW_S)
        self.assertEqual(ids(doc["needs"]), A.NEEDS_ORDER)
        by_id = {i["id"]: i for i in A.EV_ITEMS}
        self.assertEqual(doc["needs"], [by_id[i] for i in A.NEEDS_ORDER])
        counts = {c["client"]: c["open"] for c in doc["counts"]}
        self.assertEqual({k: counts[k] for k in ("client-a", "client-b", "ev")},
                         {"client-a": 2, "client-b": 1, "ev": 3})
        self.assertEqual(doc["blocked"], [{"client": "ev", "items": 1}])
        self.assertEqual(doc["landed_today"], [])

    def test_home_needs_capped_at_50_oldest_first(self):
        items = [A.make_item(f"ob:el-{n:03d}", "ev",
                             waiting_since=f"2026-12-01T{n // 60:02d}:{n % 60:02d}:00Z")
                 for n in range(60)]
        self.store.replace_feed("ev", "outbox", A.make_feed(
            "ev", seq=2, items=items, counts=[{"client": "ev", "open": 60}],
            collected_at=A.ago(60)), A.NOW_S)
        needs = self.get("/home").json()["needs"]
        self.assertEqual(ids(needs), [f"ob:el-{n:03d}" for n in range(50)])

    def test_home_reader_is_scoped(self):
        doc = self.get("/home", who="ev_reader").json()
        self.assertEqual(ids(doc["needs"]), A.NEEDS_ORDER)
        self.assertEqual([c["client"] for c in doc["counts"]], ["ev"])
        self.assertEqual(doc["blocked"], [{"client": "ev", "items": 1}])


class NeedsOwnerTests(A.ApiCase):
    def test_all_visible(self):
        resp = self.get("/needs-owner")
        self.assertEqual(resp.status, 200)
        doc = resp.json()
        contract.validate(doc, "needs")
        self.assertEqual(doc["schema"], "crewkit.owner.needs/v1")
        self.assertEqual(doc["generated_at"], A.NOW_S)
        self.assertEqual(ids(doc["items"]), A.NEEDS_ORDER)
        self.assertIsNone(doc["next_cursor"])

    def test_kind_and_client_filters(self):
        self.assertEqual(ids(self.get("/needs-owner?kind=gate").json()["items"]), ["ob:el-2"])
        self.assertEqual(ids(self.get("/needs-owner?client=ev").json()["items"]), A.NEEDS_ORDER)
        self.assertEqual(self.get("/needs-owner?client=ev&kind=review").json()["items"][0]["id"],
                         "ob:el-3")

    def test_paging(self):
        stamps = ["05", "01", "04", "02", "03"]
        items = [A.make_item(f"ob:el-1{n}", "ev", waiting_since=f"2026-12-01T{s}:00:00Z")
                 for n, s in enumerate(stamps)]
        self.store.replace_feed("ev", "outbox", A.make_feed(
            "ev", seq=2, items=items, counts=[{"client": "ev", "open": 5}]), A.NOW_S)
        order = [f"ob:el-1{n}" for n in (1, 3, 4, 2, 0)]
        seen, cursor, pages = [], None, 0
        while True:
            path = "/needs-owner?limit=2" + (f"&cursor={cursor}" if cursor else "")
            doc = self.get(path).json()
            contract.validate(doc, "needs")
            seen += ids(doc["items"])
            pages += 1
            cursor = doc["next_cursor"]
            if cursor is None:
                break
            self.assertIsInstance(cursor, str)
            self.assertEqual(len(doc["items"]), 2)
        self.assertEqual(seen, order)
        self.assertEqual(pages, 3)

    def test_limit_bounds(self):
        self.assertEqual(self.get("/needs-owner?limit=200").status, 200)
        self.assertEqual(self.get("/needs-owner?limit=1").status, 200)
        for query in ("limit=0", "limit=201", "limit=-1", "limit=abc", "limit=", "bogus=1",
                      "cursor=!!!notbase64", "limit=2&limit=3x"):
            resp = self.get("/needs-owner?" + query)
            self.assertEqual((resp.status, resp.body), (400, problems.BAD_REQUEST), query)

    def test_walled_client_visible_but_no_rows(self):
        resp = self.get("/needs-owner?client=client-a")
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.json()["items"], [])

    def test_cursor_is_opaque_base64(self):
        doc = self.get("/needs-owner?limit=1").json()
        self.assertIsNotNone(doc["next_cursor"])
        base64.urlsafe_b64decode(doc["next_cursor"] + "=" * (-len(doc["next_cursor"]) % 4))


class ScopeAndRoutingTests(A.ApiCase):
    def test_out_of_scope_client_is_the_same_404_as_unknown(self):
        hidden = self.get("/needs-owner?client=client-a", who="ev_reader")
        unknown = self.get("/needs-owner?client=nope", who="ev_reader")
        unknown_owner = self.get("/needs-owner?client=nope")
        route = self.get("/no-such-route", who="ev_reader")
        for resp in (hidden, unknown, unknown_owner, route):
            self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND))

    def test_unknown_routes_and_methods(self):
        for method, path in (("GET", "/api/v1/nope"), ("GET", "/"), ("GET", "/api/v2/home"),
                             ("DELETE", "/api/v1/home"), ("PUT", "/api/v1/meta"),
                             ("POST", "/api/v1/health"), ("POST", "/api/v1/home"),
                             ("GET", "/api/v1/ingest"), ("PATCH", "/api/v1/needs-owner")):
            resp = self.server.request(method, path, token=self.tok["owner"])
            self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND), (method, path))
            self.assertEqual(resp.headers["content-type"], problems.CONTENT_TYPE)
        bare = self.server.request("GET", "/api/v1/nope")
        self.assertEqual((bare.status, bare.body), (404, problems.NOT_FOUND))

    def test_401_constant_for_missing_bad_and_expired(self):
        routes = [("GET", "/api/v1/meta"), ("GET", "/api/v1/home"),
                  ("GET", "/api/v1/needs-owner"), ("POST", "/api/v1/ingest?client=ev")]
        for method, path in routes:
            variants = [
                self.server.request(method, path),
                self.server.request(method, path, token="not-a-token-" + "x" * 20),
                self.server.request(method, path, token=self.tok["expired"]),
                self.server.request(method, path, headers={"Authorization": "Basic abc"}),
                self.server.request(method, path, headers={"Authorization": "Bearer"}),
            ]
            for resp in variants:
                self.assertEqual((resp.status, resp.body), (401, problems.UNAUTHORIZED),
                                 (method, path))
                self.assertEqual(resp.headers["content-type"], problems.CONTENT_TYPE)

    def test_every_200_validates_and_declares_its_schema(self):
        for path, name in SCHEMAS.items():
            resp = self.get(path)
            self.assertEqual(resp.status, 200, path)
            self.assertEqual(resp.headers["content-type"].split(";")[0], "application/json")
            doc = resp.json()
            self.assertIsNone(contract.validate(doc, name), path)
            self.assertEqual(doc["schema"], f"crewkit.owner.{name}/v1")


class CachingTests(A.ApiCase):
    def test_etag_and_304(self):
        resp = self.get("/home")
        etag = '"' + hashlib.sha256(resp.body).hexdigest() + '"'
        self.assertEqual(resp.headers["etag"], etag)
        again = self.get("/home", headers={"If-None-Match": etag})
        self.assertEqual((again.status, again.body), (304, b""))
        other = self.get("/home", headers={"If-None-Match": '"' + "0" * 64 + '"'})
        self.assertEqual(other.status, 200)
        self.assertEqual(other.body, resp.body)

    def test_etag_changes_with_body(self):
        before = self.get("/needs-owner").headers["etag"]
        self.store.replace_feed("ev", "outbox", A.make_feed(
            "ev", seq=2, items=[A.make_item("ob:el-9", "ev")],
            counts=[{"client": "ev", "open": 1}], collected_at=A.ago(30)), A.NOW_S)
        after = self.get("/needs-owner")
        self.assertNotEqual(after.headers["etag"], before)
        stale = self.get("/needs-owner", headers={"If-None-Match": before})
        self.assertEqual(stale.status, 200)

    def test_no_store_on_every_json_response(self):
        responses = [self.get("/health", who=None), self.get("/meta"), self.get("/home"),
                     self.get("/needs-owner"), self.get("/home", who=None),
                     self.get("/nope"), self.get("/needs-owner?limit=0")]
        for resp in responses:
            self.assertEqual(resp.headers["cache-control"], "no-store", resp.status)


class IngestRouteTests(A.ApiCase):
    def feed_body(self, seq=2, client="ev"):
        item = A.make_item("ob:el-9", client, waiting_since="2026-12-01T00:00:00Z",
                           url="https://example.invalid/ev/9")
        return A.body_of(A.make_feed(client, "outbox", seq, items=[item],
                                     counts=[{"client": client, "open": 1}],
                                     collected_at=A.ago(10)))

    def post(self, who="ingest_only", client="ev", body=None):
        return self.server.request("POST", f"{A.API}/ingest?client={client}",
                                   token=self.tok[who], body=body or self.feed_body())

    def test_ingest_204_then_visible(self):
        resp = self.post()
        self.assertEqual((resp.status, resp.body), (204, b""))
        doc = self.get("/needs-owner").json()
        self.assertEqual(ids(doc["items"]), ["ob:el-9"])
        self.assertEqual(self.store.last_seq("ev", "outbox"), 2)

    def test_replay_conflicts(self):
        self.assertEqual(self.post().status, 204)
        resp = self.post()
        self.assertEqual((resp.status, resp.body), (409, problems.CONFLICT))
        old = self.post(body=self.feed_body(seq=1))
        self.assertEqual(old.status, 409)

    def test_422_through_http(self):
        doc = json.loads(self.feed_body())
        doc["extra"] = 1
        resp = self.post(body=A.body_of(doc))
        self.assertEqual((resp.status, resp.body), (422, problems.UNPROCESSABLE))

    def test_400_through_http(self):
        resp = self.post(body=b"{nope")
        self.assertEqual((resp.status, resp.body), (400, problems.BAD_REQUEST))

    def test_ungranted_or_unknown_client_is_the_unknown_route_404(self):
        for who, client in (("ev_reader", "ev"), ("owner", "ev"), ("ingest_only", "client-b"),
                            ("ingest_only", "nope")):
            resp = self.post(who=who, client=client)
            self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND), (who, client))

    def test_413_before_body_is_read(self):
        resp = self.server.post_headers_only(
            A.API + "/ingest?client=ev", token=self.tok["ingest_only"],
            content_length=problems.MAX_BODY + 1)
        self.assertEqual((resp.status, resp.body), (413, problems.TOO_LARGE))

    def test_411_without_content_length(self):
        resp = self.server.post_headers_only(A.API + "/ingest?client=ev",
                                             token=self.tok["ingest_only"])
        self.assertEqual((resp.status, resp.body), (411, problems.LENGTH_REQUIRED))


class LoggingTests(A.ApiCase):
    def test_log_has_method_path_status_only(self):
        sink = io.StringIO()
        with contextlib.redirect_stderr(sink):
            resp = self.get("/needs-owner?client=ev&limit=2&kind=gate")
        self.assertEqual(resp.status, 200)
        text = sink.getvalue()
        self.assertIn("GET", text)
        self.assertIn("/api/v1/needs-owner", text)
        self.assertIn("200", text)
        for secret in ("client=ev", "limit", "kind", "?", self.tok["owner"], "Bearer"):
            self.assertNotIn(secret, text)


class ServeTests(unittest.TestCase):
    def test_serve_refuses_wide_bind_before_binding(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for host in ("0.0.0.0", "::", "", "localhost"):
            cfg = cfgmod.Config(
                bind_host=host, bind_port=0, db_path=str(Path(tmp.name) / "s.sqlite"),
                tokens_path=str(Path(tmp.name) / "tokens.json"), clients=dict(A.LEVELS),
                intervals={"outbox": 900})
            with self.assertRaises(ValueError, msg=repr(host)):
                api.serve(cfg)
        self.assertFalse((Path(tmp.name) / "s.sqlite").exists())


class NeedsSchemaTests(unittest.TestCase):
    BODY = {"schema": "crewkit.owner.needs/v1", "generated_at": A.NOW_S,
            "items": [A.make_item("ob:el-1", "ev")], "next_cursor": None}

    def test_schema_names_include_needs(self):
        self.assertIn("needs", contract.SCHEMA_NAMES)

    def test_schema_file_is_pinned(self):
        schema = contract.load_schema("needs")
        fields = {"schema", "generated_at", "items", "next_cursor"}
        self.assertEqual(set(schema["properties"]), fields)
        self.assertEqual(set(schema["required"]), fields)
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(schema["$id"], "crewkit.owner.needs/v1")
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")

    def test_valid_bodies_pass(self):
        self.assertIsNone(contract.validate(copy.deepcopy(self.BODY), "needs"))
        paged = copy.deepcopy(self.BODY)
        paged["next_cursor"] = "MQ"
        self.assertIsNone(contract.validate(paged, "needs"))

    def test_bad_bodies_fail(self):
        for mutate in (lambda d: d.update(extra=1), lambda d: d.pop("next_cursor"),
                       lambda d: d.update(next_cursor=3), lambda d: d.update(items="x"),
                       lambda d: d.update(schema="crewkit.owner.needs/v2"),
                       lambda d: d["items"][0].update(extra=1)):
            bad = copy.deepcopy(self.BODY)
            mutate(bad)
            with self.assertRaises(ValueError):
                contract.validate(bad, "needs")


if __name__ == "__main__":
    unittest.main()
