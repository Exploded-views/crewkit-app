"""P1.4 static web: the allow-list, content types, headers on every response, and source rules.

Codenames only; loopback only. Red until the server serves web_dir.
"""
import contextlib
import dataclasses
import hashlib
import io
import re
import socket
import unittest
from pathlib import Path
from unittest import mock

try:
    from . import helpers_api as A
except ImportError:
    import helpers_api as A

from ckapp import problems, walls

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "web"
CSP = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
SECURITY = {"content-security-policy": CSP, "referrer-policy": "no-referrer",
            "x-content-type-options": "nosniff"}
HTML = "text/html; charset=utf-8"
JS = "text/javascript; charset=utf-8"
CSS = "text/css; charset=utf-8"
STATIC = {
    "/": ("index.html", HTML),
    "/enrol": ("index.html", HTML),
    "/app.js": ("app.js", JS),
    "/app.css": ("app.css", CSS),
    "/view.mjs": ("view.mjs", JS),
}
NOT_STATIC = (
    "/index.html", "/app.js/", "/app.js/../x", "/app.js/../tokens.json", "/../app.js", "/./app.js",
    "//app.js", "/App.js", "/APP.CSS", "/%61pp.js", "/app.js%00", "/app.js%2f..%2fx", "/view.mjs.map",
    "/secret.txt", "/web/app.js", "/enrol/", "/enrol/x", "/static/app.js", "/favicon.ico",
    "/.git/config", "/status.sqlite", "/enrol.json",
)
FORBIDDEN_JS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(",
                "new Function", "XMLHttpRequest", "sendBeacon")


def assert_security(test, resp, label):
    for name, value in SECURITY.items():
        test.assertEqual(resp.headers.get(name), value, (label, name))


class StaticRouteTests(A.ApiCase):
    def fetch(self, path, **kw):
        return self.server.request("GET", path, **kw)

    def test_each_allow_listed_path_serves_its_file_with_the_exact_content_type(self):
        for path, (name, ctype) in STATIC.items():
            resp = self.fetch(path)
            self.assertEqual(resp.status, 200, path)
            self.assertEqual(resp.headers["content-type"], ctype, path)
            self.assertEqual(resp.body, A.WEB_FILES[name], path)

    def test_static_needs_no_credentials_and_ignores_a_bad_token(self):
        self.assertEqual(self.fetch("/").status, 200)
        self.assertEqual(self.fetch("/app.js", headers={"Authorization": "Bearer junk"}).status, 200)

    def test_static_caching_is_no_cache_with_an_etag_of_the_body(self):
        for path, (name, _) in STATIC.items():
            resp = self.fetch(path)
            self.assertEqual(resp.headers["cache-control"], "no-cache", path)
            self.assertEqual(resp.headers["etag"],
                             '"' + hashlib.sha256(A.WEB_FILES[name]).hexdigest() + '"', path)

    def test_a_matching_if_none_match_gives_an_empty_304_with_the_security_headers(self):
        etag = self.fetch("/app.js").headers["etag"]
        for value in (etag, "W/" + etag, "*", '"other", ' + etag):
            resp = self.fetch("/app.js", headers={"If-None-Match": value})
            self.assertEqual((resp.status, resp.body), (304, b""), value)
            assert_security(self, resp, "304 " + value)
        stale = self.fetch("/app.js", headers={"If-None-Match": '"nope"'})
        self.assertEqual(stale.status, 200)

    def test_a_changed_file_gets_a_new_etag(self):
        before = self.fetch("/app.css").headers["etag"]
        (self.web / "app.css").write_bytes(b"main { margin: 1px; }\n")
        after = self.fetch("/app.css")
        self.assertNotEqual(after.headers["etag"], before)
        self.assertEqual(after.body, b"main { margin: 1px; }\n")

    def test_every_other_static_path_is_the_constant_404(self):
        (self.web / "secret.txt").write_bytes(b"SECRET-SENTINEL")
        (self.root / "tokens.json").write_bytes(b"[]")
        for path in NOT_STATIC:
            resp = self.fetch(path)
            self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND), path)
            self.assertEqual(resp.headers["content-type"], problems.CONTENT_TYPE, path)
            self.assertNotIn(b"SECRET-SENTINEL", resp.raw, path)

    def test_only_get_serves_static_other_methods_are_the_constant_404(self):
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            for path in ("/", "/enrol", "/app.js", "/app.css", "/view.mjs"):
                resp = self.server.request(method, path, body=b"" if method in ("POST", "PUT", "PATCH") else None)
                self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND), (method, path))

    def test_a_missing_web_file_is_the_constant_404(self):
        (self.web / "app.js").unlink()
        resp = self.fetch("/app.js")
        self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND))
        self.assertEqual(self.fetch("/app.css").status, 200)

    def test_a_missing_web_dir_serves_nothing(self):
        config = dataclasses.replace(self.config, web_dir=str(self.root / "no-such-dir"))
        server = A.Server(config, self.store, self.table, A.clock)
        self.addCleanup(server.stop)
        for path in STATIC:
            resp = server.request("GET", path)
            self.assertEqual((resp.status, resp.body), (404, problems.NOT_FOUND), path)

    def test_a_query_string_does_not_change_which_file_is_served(self):
        resp = self.fetch("/app.js?v=1")
        self.assertEqual((resp.status, resp.body), (200, A.WEB_FILES["app.js"]))

    def test_the_real_web_files_are_served_unchanged(self):
        config = dataclasses.replace(self.config, web_dir=str(WEB))
        server = A.Server(config, self.store, self.table, A.clock)
        self.addCleanup(server.stop)
        for path, (name, ctype) in STATIC.items():
            resp = server.request("GET", path)
            self.assertEqual(resp.status, 200, path)
            self.assertEqual(resp.headers["content-type"], ctype, path)
            self.assertEqual(resp.body, (WEB / name).read_bytes(), path)


class HeaderTests(A.ApiCase):
    def responses(self):
        etag = self.get("/home").headers["etag"]
        yield "health", self.get("/health", who=None)
        yield "home", self.get("/home")
        yield "meta", self.get("/meta")
        yield "needs", self.get("/needs-owner")
        yield "401", self.get("/home", who=None)
        yield "api 404", self.get("/nope")
        yield "400", self.get("/needs-owner?limit=0")
        yield "304", self.get("/home", headers={"If-None-Match": etag})
        yield "411", self.server.post_headers_only(A.API + "/ingest?client=ev", token=self.tok["ingest_only"])
        yield "413", self.server.post_headers_only(A.API + "/ingest?client=ev",
                                                   token=self.tok["ingest_only"], content_length=10 ** 9)
        yield "501 as 404", self.server.request("FOO", "/")
        yield "delete", self.server.request("DELETE", "/")
        yield "enrol 404", self.post_enrol(A.new_code())
        with mock.patch.object(walls, "assert_scoped", side_effect=walls.WallBreach("x")):
            yield "500", self.get("/home")
        for path in STATIC:
            yield "static " + path, self.server.request("GET", path)
        yield "static 304", self.server.request(
            "GET", "/app.js", headers={"If-None-Match": self.server.request("GET", "/app.js").headers["etag"]})
        yield "static 404", self.server.request("GET", "/nope.txt")

    def test_every_response_carries_the_three_security_headers_exactly(self):
        seen = 0
        for label, resp in self.responses():
            assert_security(self, resp, label)
            seen += 1
        self.assertGreaterEqual(seen, 20)

    def test_the_status_codes_in_the_sweep_are_the_ones_intended(self):
        got = {label: resp.status for label, resp in self.responses()}
        self.assertEqual({k: got[k] for k in ("health", "401", "api 404", "400", "304", "411", "413",
                                              "501 as 404", "enrol 404", "500", "static 304",
                                              "static 404")},
                         {"health": 200, "401": 401, "api 404": 404, "400": 400, "304": 304,
                          "411": 411, "413": 413, "501 as 404": 404, "enrol 404": 404, "500": 500,
                          "static 304": 304, "static 404": 404})

    def test_api_responses_keep_cache_control_no_store(self):
        for label, resp in self.responses():
            if label.startswith("static") and label != "static 404":
                continue
            if resp.status == 200 or label in ("401", "api 404", "400", "413", "411", "500"):
                self.assertEqual(resp.headers.get("cache-control"), "no-store", label)

    def test_the_csp_has_no_unsafe_inline_or_external_source(self):
        resp = self.get("/health", who=None)
        policy = resp.headers["content-security-policy"]
        self.assertEqual(policy, CSP)
        for word in ("unsafe", "http:", "https:", "data:", "*"):
            self.assertNotIn(word, policy)


class HttpZeroNineTests(A.ApiCase):
    """A request line with no version (HTTP/0.9) gets the constant 400 with a real status line."""

    def raw(self, line: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=5) as conn:
            conn.sendall(line)
            chunks = []
            try:
                while True:
                    data = conn.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
            except socket.timeout:
                pass
        return b"".join(chunks)

    def test_a_versionless_request_line_gets_the_constant_400_with_headers(self):
        for target in ("/app.js", "/", "/enrol", "/api/v1/health", "/api/v1/home", "/nope"):
            data = self.raw(b"GET " + target.encode() + b"\r\n")
            self.assertTrue(data.startswith(b"HTTP/1."), (target, data[:40]))
            head, _, body = data.partition(b"\r\n\r\n")
            self.assertIn(b" 400 ", head.split(b"\r\n")[0], target)
            self.assertEqual(body, problems.BAD_REQUEST, target)
            lowered = head.lower()
            for name, value in SECURITY.items():
                self.assertIn(name.encode() + b": " + value.encode(), lowered, (target, name))
            self.assertNotIn(b"APPJS-SENTINEL", data, target)


class LogTests(A.ApiCase):
    def lines(self, calls):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            for call in calls:
                call()
        return err.getvalue().splitlines()

    def test_static_requests_log_method_known_path_and_status_only(self):
        secret = A.new_code()
        lines = self.lines([
            lambda: self.server.request("GET", "/"),
            lambda: self.server.request("GET", "/enrol?c=" + secret),
            lambda: self.server.request("GET", "/app.js"),
            lambda: self.server.request("GET", "/app.css"),
            lambda: self.server.request("GET", "/view.mjs"),
            lambda: self.server.request("GET", "/secret-" + secret + ".txt"),
            lambda: self.server.request("GET", "/enrol", headers={"Cookie": "ck_session=" + secret}),
        ])
        self.assertEqual(lines, ["GET / 200", "GET /enrol 200", "GET /app.js 200",
                                 "GET /app.css 200", "GET /view.mjs 200", "GET - 404",
                                 "GET /enrol 200"])


class WebSourceTests(unittest.TestCase):
    """Rules on the real files in web/. Pure text checks; nothing is run."""

    @classmethod
    def setUpClass(cls):
        cls.html = (WEB / "index.html").read_text(encoding="utf-8")
        cls.css = (WEB / "app.css").read_text(encoding="utf-8")
        cls.app = (WEB / "app.js").read_text(encoding="utf-8")
        cls.view = (WEB / "view.mjs").read_text(encoding="utf-8")

    def test_html_has_a_main_a_viewport_and_the_two_local_assets(self):
        self.assertRegex(self.html, r"(?i)<main\b")
        self.assertRegex(self.html, r'(?i)<meta[^>]+name="viewport"')
        self.assertRegex(self.html, r'(?i)<link[^>]+rel="stylesheet"[^>]+href="/app\.css"')

    def test_html_has_exactly_one_script_and_it_is_the_external_module(self):
        tags = re.findall(r"(?is)<script\b([^>]*)>(.*?)</script\b[^>]*>", self.html)
        self.assertEqual(len(tags), 1)
        attrs, body = tags[0]
        self.assertIn('type="module"', attrs)
        self.assertIn('src="/app.js"', attrs)
        self.assertEqual(body.strip(), "")
        self.assertEqual(len(re.findall(r"(?i)<script\b", self.html)), 1)

    def test_html_has_no_form_style_inline_handler_or_external_url(self):
        for pattern in (r"(?i)<form\b", r"(?i)<style\b", r"(?i)\sstyle\s*=", r"(?i)\son[a-z]+\s*=",
                        r"(?i)javascript:", r"(?i)https?://", r"(?i)(?:src|href|action)\s*=\s*[\"']//",
                        r"(?i)<iframe\b", r"(?i)<object\b", r"(?i)<embed\b"):
            self.assertIsNone(re.search(pattern, self.html), pattern)

    def test_js_never_builds_markup_or_runs_text_as_code(self):
        for name, text in (("app.js", self.app), ("view.mjs", self.view)):
            for word in FORBIDDEN_JS:
                self.assertNotIn(word, text, (name, word))
            self.assertIsNone(re.search(r"https?://", text), name)

    def test_view_is_pure_no_dom_and_no_network(self):
        for word in ("document", "fetch", "window", "localStorage", "XMLHttpRequest"):
            self.assertNotIn(word, self.view, word)

    def test_app_js_uses_the_dom_only_through_createelement_and_textcontent(self):
        self.assertIn("createElement", self.app)
        self.assertIn("textContent", self.app)
        self.assertRegex(self.app, r"""from\s+["'](?:\./|/)view\.mjs["']""")

    def test_app_js_talks_to_the_three_api_routes_with_cookies_and_etags(self):
        for needle in ("/api/v1/meta", "/api/v1/home", "/api/v1/enrol", "credentials", "same-origin",
                       "If-None-Match", "visibilitychange", "history.replaceState"):
            self.assertIn(needle, self.app, needle)

    def test_app_js_clears_the_hash_through_the_pure_should_clear_hash(self):
        self.assertRegex(self.view, r"export\s+function\s+shouldClearHash\s*\(")
        self.assertRegex(self.app, r"import\s*\{[^}]*\bshouldClearHash\b[^}]*\}\s*from\s+[\"'](?:\./|/)view\.mjs[\"']")
        self.assertRegex(self.app, r"shouldClearHash\s*\(\s*location\.hash\s*\)")
        self.assertIn("history.replaceState", self.app)

    def test_start_clears_the_hash_before_it_posts_the_enrol_code(self):
        """P1.5 nit F2: the code leaves the address bar before the enrol request is sent."""
        start = re.search(r"(?:async\s+)?function\s+start\s*\(", self.app)
        self.assertIsNotNone(start, "app.js has no start()")
        body = self.app[start.end():]
        clear = body.find("history.replaceState")
        post = re.search(r"\benrol\s*\(", body)
        self.assertGreaterEqual(clear, 0, "start() never calls history.replaceState")
        self.assertIsNotNone(post, "start() never calls enrol(...)")
        self.assertLess(clear, post.start())
        self.assertRegex(body[:clear], r"shouldClearHash\s*\(")

    def test_app_js_has_the_positive_empty_stale_and_refusal_text(self):
        self.assertIn("Nothing needs you", self.app)
        self.assertIn("cached, ", self.app)

    def test_the_only_fetch_that_is_not_a_get_is_the_post_to_enrol(self):
        calls = fetch_calls(self.app)
        self.assertTrue(calls, "app.js has no fetch call")
        posts = 0
        for first, text in calls:
            if re.search(r"""method\s*:\s*["'](?!GET["'])""", text, re.I):
                posts += 1
                self.assertRegex(text, r"""method\s*:\s*["']POST["']""")
                self.assertIn("/api/v1/enrol", resolve(first, self.app))
        self.assertEqual(posts, 1)
        for first, _ in calls:
            self.assertTrue(resolve(first, self.app).startswith("/api/v1/"), first)

    def test_css_has_no_fixed_width_over_320_px(self):
        for match in re.finditer(r"(?<![\w-])(?:min-)?width\s*:\s*([\d.]+)px", self.css):
            self.assertLessEqual(float(match.group(1)), 320, match.group(0))

    def test_css_layout_rules(self):
        self.assertIn("prefers-color-scheme: dark", self.css)
        self.assertIn("system-ui", self.css)
        self.assertIn("16px", self.css)
        self.assertIn("overflow-wrap: anywhere", self.css)
        heights = [float(h) for h in re.findall(r"min-height\s*:\s*([\d.]+)px", self.css)]
        self.assertTrue(heights and min(heights) >= 44, heights)
        self.assertIsNone(re.search(r"(?i)@import|url\(|https?://", self.css))


def fetch_calls(source: str) -> list:
    """(first argument text, whole call text) for every fetch( ... ) call, by paren matching."""
    found = []
    for start in (m.end() for m in re.finditer(r"\bfetch\(", source)):
        depth, i = 1, start
        while i < len(source) and depth:
            depth += {"(": 1, ")": -1}.get(source[i], 0)
            i += 1
        text = source[start:i - 1]
        found.append((re.split(r",", text, maxsplit=1)[0].strip(), text))
    return found


def resolve(first: str, source: str) -> str:
    """A fetch URL argument: its string literal, or the string a const/let/var of that name holds."""
    if first[:1] in "\"'":
        return first.strip("\"'")
    match = re.search(r"(?:const|let|var)\s+" + re.escape(first) + r"\s*=\s*[\"']([^\"']*)[\"']", source)
    return match.group(1) if match else first


if __name__ == "__main__":
    unittest.main()
