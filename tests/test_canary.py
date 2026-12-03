import json
import sqlite3
import unittest

try:
    from . import helpers_api as A
except ImportError:
    import helpers_api as A

from ckapp import problems

CANARY = "CANARY-client-a-1"
STAMP = "zz" + CANARY  # a free-text timestamp a walled client might try to smuggle out
WALLED_NAMES = (b"client-a", b"client-b")


def canary_feed(client="client-a", seq=9):
    item = A.make_item("ob:ca-9", "client-a", title="CANARY-client-a-2",
                       url="https://example.invalid/CANARY-client-a-3")
    return A.body_of(A.make_feed(client, "outbox", seq, items=[item],
                                 counts=[{"client": "client-a", "open": 1}]))


def canary_stamp_feed(field="collected_at"):
    doc = A.make_feed("client-a", "outbox", 9, counts=[{"client": "client-a", "open": 1}])
    doc[field] = STAMP
    return A.body_of(doc)


def urls_in(doc):
    """Every value stored under a "url" key anywhere in a parsed body."""
    found = []
    if isinstance(doc, dict):
        for key, value in doc.items():
            if key == "url":
                found.append(value)
            found.extend(urls_in(value))
    elif isinstance(doc, list):
        for value in doc:
            found.extend(urls_in(value))
    return found


ROUTES = [
    ("GET", "/api/v1/health", None),
    ("GET", "/api/v1/meta", None),
    ("GET", "/api/v1/home", None),
    ("GET", "/api/v1/needs-owner", None),
    ("GET", "/api/v1/needs-owner?client=client-a", None),
    ("GET", "/api/v1/needs-owner?client=client-b&limit=5", None),
    ("GET", "/api/v1/needs-owner?client=ev", None),
    ("GET", "/api/v1/nope", None),
    ("DELETE", "/api/v1/home", None),
    ("POST", "/api/v1/ingest?client=client-a", canary_feed("client-a")),
    ("POST", "/api/v1/ingest?client=ev", canary_feed("ev")),
    ("POST", "/api/v1/ingest?client=client-a", canary_stamp_feed()),
]
TOKENS = ("owner", "ev_reader", "typed", "ingest_only", "expired", "titles", "nociel", None)
COOKIES = ("cookie", "cookie_ev")  # sessions from enrolment: a fleet owner grant, and an ev-only grant


class CanaryTests(A.ApiCase):
    def setUp(self):
        super().setUp()
        # Simulated breach: a walled item row with a canary written straight into the table.
        row = A.make_item("ob:ca-1", "client-a", title=CANARY,
                          url="https://example.invalid/" + CANARY)
        conn = sqlite3.connect(self.config.db_path)
        try:
            conn.execute("INSERT INTO items (client, source, id, row_json) VALUES (?, ?, ?, ?)",
                         ("client-a", "outbox", "ob:ca-1", json.dumps(row)))
            # ... and a canary in the feed metadata of the same walled feed.
            conn.execute("UPDATE feeds SET collected_at = ?, generated_at = ? WHERE client = ?",
                         (STAMP, STAMP, "client-a"))
            conn.commit()
        finally:
            conn.close()
        self.cookies = {"cookie": self.enrol(grants=A.ENROL_OWNER), "cookie_ev": self.enrol(grants=A.ENROL_EV)}

    def hit(self, who, method, path, body):
        if who in COOKIES:
            return self.server.request(method, path, body=body,
                                       headers={"Cookie": "ck_session=" + self.cookies[who]})
        token = self.tok[who] if who is not None else None
        return self.server.request(method, path, token=token, body=body)

    def snapshot(self):
        every = list(A.ALL_CLIENTS)
        return json.dumps([self.store.items(every), self.store.counts(every),
                           self.store.sources(every), self.store.events(every)], sort_keys=True)

    def test_no_response_contains_a_canary(self):
        before = self.snapshot()
        for who in TOKENS + COOKIES:
            for method, path, body in ROUTES:
                resp = self.hit(who, method, path, body)
                self.assertNotIn(b"CANARY", resp.raw, (who, method, path))
        self.assertEqual(self.snapshot(), before)

    def test_ev_only_token_never_sees_walled_names(self):
        for who in ("ev_reader", "cookie_ev"):
            for method, path, body in ROUTES:
                resp = self.hit(who, method, path, body)
                for name in WALLED_NAMES:
                    self.assertNotIn(name, resp.raw, (who, method, path))
            for path in ("/api/v1/needs-owner?client=client-a", "/api/v1/needs-owner?client=client-b"):
                resp = self.hit(who, "GET", path, None)
                self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND), who)

    def test_unauthenticated_and_expired_get_only_the_constant_401(self):
        for who in (None, "expired"):
            for method, path, body in ROUTES:
                resp = self.hit(who, method, path, body)
                if path == "/api/v1/health" or "nope" in path or path == "/api/v1/home" and method == "DELETE":
                    continue
                self.assertEqual((resp.status, resp.body), (401, problems.UNAUTHORIZED),
                                 (who, method, path))

    def test_cookie_personas_get_exactly_what_the_same_grant_gets_by_bearer(self):
        for cookie, bearer in (("cookie", "owner"), ("cookie_ev", "ev_reader")):
            for method, path, body in ROUTES:
                if method != "GET":
                    continue
                by_cookie = self.hit(cookie, method, path, body)
                by_bearer = self.hit(bearer, method, path, body)
                self.assertEqual((by_cookie.status, by_cookie.body), (by_bearer.status, by_bearer.body),
                                 (cookie, path))

    def test_cookie_personas_never_ingest_and_the_store_is_unchanged(self):
        before = self.snapshot()
        for who in COOKIES:
            for method, path, body in ROUTES:
                if method != "POST":
                    continue
                resp = self.hit(who, method, path, body)
                self.assertEqual((resp.status, resp.body), (401, problems.UNAUTHORIZED), (who, path))
        self.assertEqual(self.snapshot(), before)

    def test_cookie_owner_sees_walled_clients_only_as_counts(self):
        home = self.hit("cookie", "GET", "/api/v1/home", None).json()
        self.assertEqual({c["client"]: c["open"] for c in home["counts"]}["client-a"], 2)
        listing = self.hit("cookie", "GET", "/api/v1/needs-owner?client=client-a", None)
        self.assertEqual(listing.json()["items"], [])
        self.assertNotIn(b"CANARY", listing.raw)

    def test_typed_ceiling_sees_walled_client_only_as_a_count(self):
        home = self.hit("typed", "GET", "/api/v1/home", None).json()
        self.assertEqual({c["client"]: c["open"] for c in home["counts"]}["client-a"], 2)
        self.assertTrue(all(r["client"] == "ev" for r in home["needs"]))
        listing = self.hit("typed", "GET", "/api/v1/needs-owner", None).json()
        self.assertTrue(all(r["client"] == "ev" for r in listing["items"]))
        walled = self.hit("typed", "GET", "/api/v1/needs-owner?client=client-a", None)
        self.assertEqual(walled.status, 200)
        self.assertEqual(walled.json()["items"], [])
        self.assertNotIn(b"client-b", self.hit("typed", "GET", "/api/v1/meta", None).raw)

    def test_owner_walled_count_comes_from_the_counts_table(self):
        home = self.hit("owner", "GET", "/api/v1/home", None).json()
        self.assertEqual({c["client"]: c["open"] for c in home["counts"]}["client-a"], 2)
        for body in (home, self.hit("owner", "GET", "/api/v1/needs-owner", None).json()):
            rows = body.get("needs", body.get("items"))
            self.assertFalse(any(r["client"] in ("client-a", "client-b") for r in rows))

    def test_ingest_of_walled_feeds_is_refused_and_store_unchanged(self):
        before = self.snapshot()
        for client in ("client-a", "ev"):
            resp = self.hit("ingest_only", "POST", f"/api/v1/ingest?client={client}",
                            canary_feed(client))
            self.assertEqual((resp.status, resp.body), (422, problems.UNPROCESSABLE), client)
        self.assertEqual(self.snapshot(), before)
        # a walled counts-only feed is fine and does not widen what is readable
        ok = A.body_of(A.make_feed("client-a", "outbox", 9,
                                   counts=[{"client": "client-a", "open": 5}]))
        resp = self.hit("ingest_only", "POST", "/api/v1/ingest?client=client-a", ok)
        self.assertEqual(resp.status, 204)
        self.assertNotIn(b"CANARY", self.hit("owner", "GET", "/api/v1/home", None).raw)

    def test_canary_in_feed_metadata_is_refused_at_ingest(self):
        before = self.snapshot()
        for field in ("collected_at", "generated_at"):
            resp = self.hit("ingest_only", "POST", "/api/v1/ingest?client=client-a",
                            canary_stamp_feed(field))
            self.assertEqual((resp.status, resp.body), (422, problems.UNPROCESSABLE), field)
        self.assertEqual(self.snapshot(), before)

    def test_health_never_echoes_stored_text(self):
        resp = self.hit(None, "GET", "/api/v1/health", None)
        self.assertEqual(resp.status, 200)
        self.assertNotIn(b"CANARY", resp.raw)
        # the unparseable stored value is ignored: the newest parseable one is shown
        self.assertEqual(resp.json()["collected_at"], A.ago(60))
        conn = sqlite3.connect(self.config.db_path)
        try:
            conn.execute("UPDATE feeds SET collected_at = ?", (STAMP,))
            conn.commit()
        finally:
            conn.close()
        resp = self.hit(None, "GET", "/api/v1/health", None)
        self.assertEqual(resp.status, 200)
        self.assertNotIn(b"CANARY", resp.raw)
        self.assertTrue(resp.json()["ok"])

    def test_meta_never_echoes_stored_text(self):
        for who in ("owner", "typed", "titles", "nociel"):
            resp = self.hit(who, "GET", "/api/v1/meta", None)
            self.assertEqual(resp.status, 200, who)
            self.assertNotIn(b"CANARY", resp.raw, who)
            for entry in resp.json()["sources"]:
                if entry["source"] == "client-a/outbox":
                    self.assertTrue(entry["stale"], who)

    def test_titles_persona_never_gets_a_url(self):
        paths = ("/api/v1/home", "/api/v1/needs-owner", "/api/v1/needs-owner?client=ev",
                 "/api/v1/needs-owner?client=ev&limit=200")
        for path in paths:
            resp = self.hit("titles", "GET", path, None)
            self.assertEqual(resp.status, 200, path)
            self.assertEqual([u for u in urls_in(resp.json()) if u is not None], [], path)
        rows = self.hit("titles", "GET", "/api/v1/needs-owner", None).json()["items"]
        self.assertEqual([r["id"] for r in rows], A.NEEDS_ORDER)
        self.assertTrue(all(r["title"] is not None for r in rows))

    def test_persona_without_a_ceiling_sees_every_client_only_as_counts(self):
        home = self.hit("nociel", "GET", "/api/v1/home", None)
        self.assertEqual(home.status, 200)
        body = home.json()
        self.assertEqual(body["needs"], [])
        self.assertEqual(body["blocked"], [])
        self.assertEqual({c["client"]: c["open"] for c in body["counts"]},
                         {"client-a": 2, "client-b": 1, "ev": 3})
        for path in ("/api/v1/needs-owner", "/api/v1/needs-owner?client=ev",
                     "/api/v1/needs-owner?client=client-a"):
            resp = self.hit("nociel", "GET", path, None)
            self.assertEqual(resp.status, 200, path)
            self.assertEqual(resp.json()["items"], [], path)
            self.assertNotIn(b"ob:el-", resp.raw, path)
        self.assertNotIn(b"ob:el-", home.raw)

    def test_ingest_only_token_reads_nothing_scoped_to_clients(self):
        resp = self.hit("ingest_only", "GET", "/api/v1/needs-owner?client=ev", None)
        self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND))
        for path in ("/api/v1/home", "/api/v1/needs-owner"):
            resp = self.hit("ingest_only", "GET", path, None)
            self.assertNotIn(b"ob:el-", resp.raw, path)


if __name__ == "__main__":
    unittest.main()
