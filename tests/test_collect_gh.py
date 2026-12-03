import copy
import email.message
import io
import json
import logging
import re
import traceback
import unittest
import urllib.error
import urllib.request
from datetime import timedelta
from unittest import mock

try:
    from . import helpers as H
    from . import helpers_collect as C
except ImportError:
    import helpers as H
    import helpers_collect as C

from ckapp.collect import gh, portfolio, tokens

REPO = "example-org/crewkit-app"
NODE_KEYS = {"repository", "number", "title", "body", "state", "createdAt", "mergedAt",
             "reviewRequests"}


def pr(number, title, body, state, created, merged=None, reviews=()):
    return {"repo": REPO, "number": number, "title": title, "body": body, "state": state,
            "created_at": created, "merged_at": merged, "review_requested": list(reviews)}


EXPECTED = [
    pr(12, "feat: sync retry policy", "Adds retry policy.", "open", "2026-12-01T20:00:00Z"),
    pr(13, "feat: export command", "", "merged", "2026-12-01T14:00:00Z", "2026-12-02T07:30:00Z"),
    pr(14, "refactor: split fold module", "", "open", "2026-12-02T10:00:00Z", None, ["owner"]),
    pr(15, "docs: tidy readme", "", "open", "2026-12-02T05:00:00Z"),
    pr(16, "LAND ASK: add status route", "Lands the status route.", "open", "2026-12-02T06:00:00Z"),
    pr(17, "LAND ASK: bump tooling", "", "merged", "2026-12-01T12:00:00Z", "2026-12-01T13:00:00Z"),
]


class Capture(logging.Handler):
    def __init__(self):
        super().__init__(level=0)
        self.text = []

    def emit(self, record):
        self.text.append(record.getMessage())


class QueryTests(C.CollectCase):
    def test_two_aliased_searches_with_first_100(self):
        self.assertTrue(gh.QUERY.lstrip().startswith("query"))
        self.assertEqual(gh.QUERY.count("search("), 2)
        self.assertRegex(gh.QUERY, r"\bopen:\s*search\(")
        self.assertRegex(gh.QUERY, r"\bmerged:\s*search\(")
        self.assertEqual(len(re.findall(r"search\([^)]*type:\s*ISSUE[^)]*first:\s*100\)", gh.QUERY)), 2)
        self.assertIn("$openQuery: String!", gh.QUERY)
        self.assertIn("$mergedQuery: String!", gh.QUERY)
        self.assertEqual(gh.QUERY.count("{"), gh.QUERY.count("}"))
        self.assertNotIn("mutation", gh.QUERY)

    def test_both_searches_ask_for_issuecount(self):
        self.assertEqual(gh.QUERY.count("issueCount"), 2)

    def test_query_asks_for_every_field_the_mapping_needs(self):
        for word in ("nameWithOwner", "number", "title", "body", "state", "createdAt", "mergedAt",
                     "reviewRequests", "requestedReviewer", "login", "PullRequest"):
            self.assertIn(word, gh.QUERY)

    def test_recorded_response_matches_the_query_shape(self):
        data = C.gh_response()["data"]
        self.assertEqual(set(data), {"open", "merged"})
        for alias in data.values():
            self.assertEqual(set(alias), {"issueCount", "nodes"})
            self.assertEqual(alias["issueCount"], len(alias["nodes"]))
            for node in alias["nodes"]:
                self.assertEqual(set(node), NODE_KEYS)
                for key in NODE_KEYS:
                    self.assertIn(key, gh.QUERY)

    def test_search_strings(self):
        self.assertEqual(gh.search_queries("example-org", C.NOW_DT), (
            "org:example-org is:pr is:open",
            "org:example-org is:pr is:merged merged:>=2026-11-24",
        ))
        later = C.NOW_DT + timedelta(days=30)
        self.assertEqual(gh.search_queries("example-org", later)[1],
                         "org:example-org is:pr is:merged merged:>=2026-12-24")
        self.assertEqual(gh.MERGED_DAYS, 8)


class ToPrsTests(C.CollectCase):
    def test_recorded_response_maps_to_the_expected_dicts(self):
        self.assertEqual(gh.to_prs(C.gh_response(), C.OWNER_LOGIN), EXPECTED)

    def test_only_the_owner_login_becomes_owner(self):
        got = {p["number"]: p["review_requested"] for p in gh.to_prs(C.gh_response(), "peer-reviewer")}
        self.assertEqual(got[14], [])
        self.assertEqual(got[15], ["owner"])
        none = gh.to_prs(C.gh_response(), "nobody-at-all")
        self.assertTrue(all(p["review_requested"] == [] for p in none))

    def test_closed_and_unknown_states_are_dropped(self):
        response = copy.deepcopy(C.gh_response())
        nodes = response["data"]["open"]["nodes"]
        for state in ("CLOSED", "DRAFT", ""):
            odd = copy.deepcopy(nodes[0])
            odd["number"] = 90 + len(state)
            odd["state"] = state
            nodes.append(odd)
        self.assertEqual(gh.to_prs(response, C.OWNER_LOGIN), EXPECTED)

    def test_a_pull_request_in_both_searches_appears_once(self):
        response = copy.deepcopy(C.gh_response())
        response["data"]["merged"]["nodes"].append(copy.deepcopy(response["data"]["open"]["nodes"][0]))
        self.assertEqual(gh.to_prs(response, C.OWNER_LOGIN), EXPECTED)

    def test_output_is_sorted_by_repo_then_number(self):
        response = copy.deepcopy(C.gh_response())
        other = copy.deepcopy(response["data"]["open"]["nodes"][0])
        other["repository"]["nameWithOwner"] = "example-org/another-repo"
        other["number"] = 3
        response["data"]["open"]["nodes"].insert(0, other)
        got = [(p["repo"], p["number"]) for p in gh.to_prs(response, C.OWNER_LOGIN)]
        self.assertEqual(got, sorted(got))
        self.assertEqual(got[0], ("example-org/another-repo", 3))

    def test_the_owner_login_match_is_case_insensitive(self):
        got = {p["number"]: p["review_requested"] for p in gh.to_prs(C.gh_response(), "Example-OWNER")}
        self.assertEqual(got[14], ["owner"])
        response = copy.deepcopy(C.gh_response())
        reviewer = response["data"]["open"]["nodes"][1]["reviewRequests"]["nodes"][0]["requestedReviewer"]
        reviewer["login"] = "EXAMPLE-Owner"
        got = {p["number"]: p["review_requested"] for p in gh.to_prs(response, C.OWNER_LOGIN)}
        self.assertEqual(got[14], ["owner"])

    def test_bad_responses_raise_gherror(self):
        good = C.gh_response()
        errors = copy.deepcopy(good)
        errors["errors"] = [{"message": "boom"}]
        no_alias = copy.deepcopy(good)
        del no_alias["data"]["merged"]
        for label, response in {"empty": {}, "null data": {"data": None}, "errors": errors,
                                "missing alias": no_alias}.items():
            with self.assertRaises(gh.GhError, msg=label):
                gh.to_prs(response, C.OWNER_LOGIN)


class OrgsTests(C.CollectCase):
    # F1: only the default client's orgs are ever queried (this test replaces the old one that
    # expected a titles client's org to be queried).
    def test_fixture_portfolio_queries_the_one_open_org(self):
        doc = C.portfolio_doc(self.tmp / "c", self.tmp / "s", self.tmp / "g", self.tmp / "i")
        p = portfolio.load(C.write_portfolio(self.tmp / "p.toml", doc))
        self.assertEqual(gh.orgs_to_query(p), ["example-org"])

    def test_only_the_default_clients_orgs_are_queried(self):
        clients = {
            "ev": portfolio.Client("ev", "open", False, ("org-b", "org-a")),
            "mid": portfolio.Client("mid", "titles", False, ("org-c", "org-a")),
            "low": portfolio.Client("low", "counts", False, ("org-counts",)),
            "client-a": portfolio.Client("client-a", "counts", True, ("org-walled",)),
            "client-x": portfolio.Client("client-x", "open", True, ("org-walled-open",)),
        }
        p = portfolio.Portfolio(clients=clients, lanes={}, outbox_root="/path/to/crew", prefixes={},
                                owner_relays=frozenset(), gh_owner_login="x", gh_token_path="/t",
                                ingest_url=C.INGEST_URL, ingest_token_path="/i", state_dir="/s")
        self.assertEqual(gh.orgs_to_query(p), ["org-a", "org-b"])

    def test_no_default_client_means_no_orgs_queried(self):
        clients = {"mid": portfolio.Client("mid", "open", False, ("org-c",))}
        p = portfolio.Portfolio(clients=clients, lanes={}, outbox_root="/path/to/crew", prefixes={},
                                owner_relays=frozenset(), gh_owner_login="x", gh_token_path="/t",
                                ingest_url=C.INGEST_URL, ingest_token_path="/i", state_dir="/s")
        self.assertEqual(gh.orgs_to_query(p), [])


class FetchTests(C.CollectCase):
    def setUp(self):
        super().setUp()
        self.token = "tok-" + "x" * 40
        self.calls = []
        self.records = []
        handler = Capture()
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(0)
        self.addCleanup(root.setLevel, old_level)
        self.addCleanup(root.removeHandler, handler)
        self.records = handler.text

    def good(self, url, headers, body):
        self.calls.append((url, dict(headers), body))
        return C.GH_FIXTURE.read_bytes()

    def assert_no_token(self, err):
        text = "".join(traceback.format_exception(type(err), err, err.__traceback__))
        for shown in (str(err), repr(err), repr(err.args), text, "\n".join(self.records)):
            self.assertNotIn(self.token, shown)

    def test_request_shape_and_parsed_result(self):
        got = gh.fetch("example-org", self.token, self.good, C.NOW_DT)
        self.assertEqual(got, C.gh_response())
        (url, headers, body), = self.calls
        self.assertEqual(url, gh.URL)
        self.assertEqual(gh.URL, "https://api.github.com/graphql")
        self.assertEqual(headers["Authorization"], "Bearer " + self.token)
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertIn("User-Agent", headers)
        self.assertIsInstance(body, bytes)
        doc = json.loads(body)
        open_q, merged_q = gh.search_queries("example-org", C.NOW_DT)
        self.assertEqual(doc, {"query": gh.QUERY,
                               "variables": {"openQuery": open_q, "mergedQuery": merged_q}})
        self.assertNotIn(self.token.encode(), body)
        self.assertEqual(gh.to_prs(got, C.OWNER_LOGIN), EXPECTED)

    def test_a_transport_failure_is_a_gherror_without_the_token(self):
        def boom(url, headers, body):
            raise RuntimeError("failed with " + headers["Authorization"])

        with self.assertRaises(gh.GhError) as ctx:
            gh.fetch("example-org", self.token, boom, C.NOW_DT)
        self.assert_no_token(ctx.exception)

    def test_an_unparseable_response_is_a_gherror_without_the_token(self):
        def echo(url, headers, body):
            return b"not json " + self.token.encode()

        with self.assertRaises(gh.GhError) as ctx:
            gh.fetch("example-org", self.token, echo, C.NOW_DT)
        self.assert_no_token(ctx.exception)

    def test_an_errors_response_is_a_gherror_without_the_token(self):
        def refused(url, headers, body):
            return json.dumps({"errors": [{"message": "bad credentials " + self.token}]}).encode()

        with self.assertRaises(gh.GhError) as ctx:
            gh.fetch("example-org", self.token, refused, C.NOW_DT)
        self.assert_no_token(ctx.exception)

    def test_a_non_object_response_is_a_gherror(self):
        for raw in (b"[]", b"null", b"7", b""):
            with self.assertRaises(gh.GhError, msg=raw):
                gh.fetch("example-org", self.token, lambda u, h, b, raw=raw: raw, C.NOW_DT)

    def over(self, alias, count):
        response = C.gh_response()
        response["data"][alias]["issueCount"] = count
        return json.dumps(response).encode()

    def test_a_full_response_that_also_carries_errors_is_a_gherror(self):
        doc = C.gh_response()
        doc["errors"] = [{"message": "partial result"}]
        raw = json.dumps(doc).encode("utf-8")
        with self.assertRaises(gh.GhError):
            gh.fetch("example-org", self.token, lambda u, h, b: raw, C.NOW_DT)

    def test_a_missing_or_malformed_issue_count_is_a_gherror(self):
        for bad in (None, "7", True, 7.5):
            for alias in ("open", "merged"):
                doc = C.gh_response()
                if bad is None:
                    del doc["data"][alias]["issueCount"]
                else:
                    doc["data"][alias]["issueCount"] = bad
                raw = json.dumps(doc).encode("utf-8")
                with self.assertRaises(gh.GhError, msg=(alias, bad)):
                    gh.fetch("example-org", self.token, lambda u, h, b, raw=raw: raw, C.NOW_DT)

    def test_more_than_100_results_in_either_search_is_a_gherror(self):
        for alias in ("open", "merged"):
            raw = self.over(alias, 101)
            with self.assertRaises(gh.GhError, msg=alias) as ctx:
                gh.fetch("example-org", self.token, lambda u, h, b, raw=raw: raw, C.NOW_DT)
            self.assert_no_token(ctx.exception)
            self.assertNotIn("101", str(ctx.exception))

    def test_exactly_100_results_is_accepted(self):
        raw = self.over("open", 100)
        got = gh.fetch("example-org", self.token, lambda u, h, b: raw, C.NOW_DT)
        self.assertEqual(got["data"]["open"]["issueCount"], 100)

    def test_fetch_logs_nothing_with_the_token(self):
        gh.fetch("example-org", self.token, self.good, C.NOW_DT)
        self.assertNotIn(self.token, "\n".join(self.records))


class FakeSock:
    def __init__(self, raw):
        self.raw = raw

    def makefile(self, *args, **kwargs):
        return io.BytesIO(self.raw)


class RedirectTests(C.CollectCase):
    """A 30x answer goes through urllib's real error chain on gh.OPENER; nothing is re-opened."""

    def answer(self, status):
        request = urllib.request.Request("https://api.github.com/graphql", data=b"{}",
                                         headers={"Authorization": "Bearer tok"}, method="POST")
        headers = email.message.Message()
        headers["Location"] = "https://elsewhere.example/graphql"
        with mock.patch.object(gh.OPENER, "open") as reopen:
            with self.assertRaises(urllib.error.HTTPError) as caught:
                gh.OPENER.error("https", request, io.BytesIO(b""), status, "moved", headers)
        caught.exception.close()
        return reopen, caught.exception.code

    def test_no_redirect_is_followed(self):
        for status in (301, 302, 303, 307, 308):
            reopen, code = self.answer(status)
            self.assertFalse(reopen.called, status)
            self.assertEqual(code, status)

    def test_fetch_turns_a_refused_redirect_into_a_constant_gh_error(self):
        token = "tok-" + "y" * 40
        refused = urllib.error.HTTPError("https://api.github.com/graphql", 302, "redirect refused",
                                         email.message.Message(), io.BytesIO(b""))
        self.addCleanup(refused.close)
        with mock.patch.object(gh.OPENER, "open", side_effect=refused) as opened:
            with self.assertRaises(gh.GhError) as caught:
                gh.fetch("example-org", token, gh.default_transport, C.NOW_DT)
        self.assertNotIn(token, str(caught.exception))
        self.assertEqual([call.args[0].host for call in opened.call_args_list], ["api.github.com"])

class TokenTests(C.CollectCase):
    # F8: token reading moved to tokens.read_token, which raises TokenError (was gh.read_token and
    # GhError).
    def test_token_is_read_and_stripped(self):
        path = self.tmp / "t"
        path.write_text("  abc123\n", encoding="utf-8")
        self.assertEqual(tokens.read_token(str(path)), "abc123")

    def test_missing_or_empty_token_file_is_a_tokenerror_with_a_constant_message(self):
        messages = set()
        with self.assertRaises(tokens.TokenError) as ctx:
            tokens.read_token(str(self.tmp / "missing"))
        messages.add(str(ctx.exception))
        self.assertNotIn(str(self.tmp), str(ctx.exception))
        for body in ("", "  \n"):
            path = self.tmp / "empty"
            path.write_text(body, encoding="utf-8")
            with self.assertRaises(tokens.TokenError) as ctx:
                tokens.read_token(str(path))
            self.assertNotIn(str(self.tmp), str(ctx.exception))
        path = self.tmp / "binary"
        path.write_bytes(b"\xff\xfe\x00 secret")
        with self.assertRaises(tokens.TokenError) as ctx:
            tokens.read_token(str(path))
        self.assertNotIn("secret", str(ctx.exception))

    def test_tokenerror_is_not_a_gherror(self):
        self.assertFalse(issubclass(tokens.TokenError, gh.GhError))


if __name__ == "__main__":
    unittest.main()
