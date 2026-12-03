import contextlib
import email.message
import io
import json
import os
import re
import secrets
import subprocess
import sys
import unittest
import urllib.error
from datetime import timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

try:
    from . import helpers as H
    from . import helpers_api as A
    from . import helpers_collect as C
except ImportError:
    import helpers as H
    import helpers_api as A
    import helpers_collect as C

from ckapp import auth, fold, ingest
from ckapp import store as store_mod
from ckapp.collect import feeds, gh, outbox, run

SECRET_TEXT = ("CANARY", "SKIPPED-owner-file", "choose retry policy", "pick the release channel",
               "unrelated hub question", "LAND ASK", "rename the export flag")


class RunCase(C.CollectCase):
    def setUp(self):
        super().setUp()
        self.crew_root = self.crew()
        self.state_dir = self.tmp / "hub-state"
        self.gh_token = secrets.token_urlsafe(32)
        self.ingest_token = secrets.token_urlsafe(32)
        self.gh_token_path = self.tmp / "gh-token"
        self.ingest_token_path = self.tmp / "ingest-token"
        self.gh_token_path.write_text(self.gh_token + "\n", encoding="utf-8")
        self.ingest_token_path.write_text(self.ingest_token + "\n", encoding="utf-8")
        for path in (self.gh_token_path, self.ingest_token_path):
            os.chmod(path, 0o600)
        self.doc = C.portfolio_doc(self.crew_root, self.state_dir, self.gh_token_path,
                                   self.ingest_token_path)
        self.pf = C.write_portfolio(self.tmp / "portfolio.toml", self.doc)
        self.config = A.make_config(self.tmp)
        self.store = store_mod.Store.open(self.config.db_path)
        self.addCleanup(self.store.close)
        grant = A.make_grant(ingest=[(c, "hub") for c in A.ALL_CLIENTS], ceilings=dict(A.LEVELS),
                             actor_kind="collector")
        self.table = [(auth.hash_token(self.ingest_token), grant)]
        self.now = C.NOW_DT
        self.posts = []
        self.gh_calls = []
        self.logs = []
        self.out = io.StringIO()
        self.forced = {}

    # fakes

    def post(self, url, headers, body):
        client = parse_qs(urlsplit(url).query)["client"][0]
        if client in self.forced:
            status = self.forced[client]
        else:
            grant = auth.authenticate(headers.get("Authorization"), self.table, A.NOW_DT)
            if grant is None:
                status = 401
            else:
                status, _ = ingest.ingest(self.store, grant, client, body, self.config, A.NOW_DT)
        self.posts.append({"url": url, "client": client, "headers": dict(headers), "body": body,
                           "status": status})
        return status

    def gh_transport(self, url, headers, body):
        self.gh_calls.append((url, dict(headers), json.loads(body)))
        return C.GH_FIXTURE.read_bytes()

    def main(self, *extra, post=None, gh_transport=None):
        return run.main(["--portfolio", self.pf, *extra], clock=lambda: self.now,
                        gh_transport=gh_transport or self.gh_transport, post=post or self.post,
                        stdout=self.out, log=self.logs.append)

    # views

    def dump_store(self):
        every = list(A.ALL_CLIENTS)
        return json.dumps([self.store.items(every), self.store.counts(every),
                           self.store.sources(every), self.store.events(every)], sort_keys=True)

    def rows(self):
        out = []
        for row in self.store.items(list(A.ALL_CLIENTS)):
            row = dict(row)
            row.pop("closed_at")  # an outbox closure is stamped with the run time
            out.append(row)
        return out

    def statuses(self):
        return {p["client"]: p["status"] for p in self.posts}

    def log_text(self):
        return "\n".join(self.logs) + "\n" + self.out.getvalue()

    def assert_quiet(self):
        text = self.log_text()
        for secret in (self.gh_token, self.ingest_token, *SECRET_TEXT):
            self.assertNotIn(secret, text)

    def cache(self, crew, owner) -> Path:
        src = self.crew_root / crew / "outbox" / (owner + ".md")
        return self.state_file("lines", C.cache_name(src, self.crew_root))

    def state_file(self, *parts) -> Path:
        return self.state_dir.joinpath(*parts)


class EndToEndTests(RunCase):
    def test_first_run_posts_every_feed_and_all_are_accepted(self):
        before = C.tree_state(self.crew_root)
        self.assertEqual(self.main(), 0)
        self.assertEqual(sorted(p["client"] for p in self.posts), sorted(A.ALL_CLIENTS))
        for p in self.posts:
            self.assertEqual(p["status"], 204, p["client"])
            self.assertEqual(p["url"], f"{C.INGEST_URL}?client={p['client']}")
            self.assertEqual(p["headers"]["Authorization"], "Bearer " + self.ingest_token)
            self.assertEqual(p["headers"]["Content-Type"], "application/json")
            self.assertNotIn(b"CANARY", p["body"])
        self.assertEqual(C.tree_state(self.crew_root), before)

    def test_the_store_holds_the_expected_rows_and_counts(self):
        self.main()
        self.assertEqual(self.store.counts(list(A.ALL_CLIENTS)),
                         {"ev": 5, "client-a": 2, "client-b": 1, "unattributed": 1})
        ev_ids = {i["id"] for i in self.store.items(["ev"])}
        self.assertEqual(ev_ids, {"ob:el-101", "ob:el-102", "ob:em-101", "gh:example-org/crewkit-app#12",
                                  "gh:example-org/crewkit-app#14", "gh:example-org/crewkit-app#16",
                                  "gh:example-org/crewkit-app#17"})
        self.assertEqual(self.store.items(["client-a", "client-b"]), [])
        (row,) = self.store.items(["unattributed"])
        self.assertEqual((row["title"], row["url"], row["project"]), (None, None, None))
        seq = int(self.now.timestamp())
        sources = self.store.sources(list(A.ALL_CLIENTS))
        self.assertEqual([(s["client"], s["source"], s["seq"]) for s in sources],
                         [(c, "hub", seq) for c in sorted(A.ALL_CLIENTS)])
        dumped = self.dump_store()
        self.assertNotIn("CANARY", dumped)
        self.assertNotIn("SKIPPED-owner-file", dumped)

    def test_only_the_open_orgs_are_queried_with_the_gh_token(self):
        self.main()
        (call,) = self.gh_calls
        url, headers, body = call
        self.assertEqual(url, gh.URL)
        self.assertEqual(headers["Authorization"], "Bearer " + self.gh_token)
        self.assertIn("org:example-org", body["variables"]["openQuery"])
        self.assertIn("org:example-org", body["variables"]["mergedQuery"])
        self.assertNotIn(self.ingest_token, json.dumps(call))

    def test_log_lines_carry_codenames_statuses_and_counts_only(self):
        self.main()
        for client, (n_items, n_open) in C.SHAPE.items():
            hits = [ln for ln in self.logs
                    if re.search(rf"\bclient={client} status=204 items={n_items} open={n_open}$", ln)]
            self.assertEqual(len(hits), 1, (client, self.logs))
        self.assert_quiet()

    def test_state_files_are_private_and_hold_only_valid_lines(self):
        self.main()
        self.assertEqual(os.stat(self.state_dir).st_mode & 0o777, 0o700)
        for name in ("cursors.json", "first_seen.json"):
            self.assertEqual(os.stat(self.state_file(name)).st_mode & 0o777, 0o600, name)
        # F2: the cache is keyed by the outbox path (sha256 of it relative to the root), not the owner
        found = outbox.discover(str(self.crew_root))
        self.assertEqual(sorted(p.name for p in self.state_file("lines").iterdir()),
                         sorted(C.cache_name(src, self.crew_root) for _, src in found))
        for owner, src in found:
            path = self.state_file("lines", C.cache_name(src, self.crew_root))
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600, owner)
            self.assertEqual(path.read_text(encoding="utf-8").count("\n"), C.VALID_TOTALS[owner], owner)
        self.assertNotIn("SKIPPED-owner-file", "".join(
            p.read_text(encoding="utf-8") for p in self.state_dir.rglob("*") if p.is_file()))
        cursors = json.loads(self.state_file("cursors.json").read_text())
        found = outbox.discover(str(self.crew_root))
        self.assertEqual(sorted(cursors), sorted(path for _, path in found))
        for _, path in found:
            st = os.stat(path)
            self.assertEqual(cursors[path], {"inode": st.st_ino, "offset": st.st_size})
        first = json.loads(self.state_file("first_seen.json").read_text())
        for ident in C.OB_IDS:
            self.assertEqual(first[ident], C.NOW_S, ident)

    def test_second_run_without_new_lines_is_accepted_with_a_higher_seq(self):
        self.assertEqual(self.main(), 0)
        rows = self.rows()
        files = {p: p.read_bytes() for p in self.state_dir.rglob("*") if p.is_file()}
        self.posts.clear()
        self.now += timedelta(seconds=60)
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.statuses(), {c: 204 for c in A.ALL_CLIENTS})
        self.assertEqual(self.rows(), rows)
        self.assertEqual(self.store.counts(list(A.ALL_CLIENTS)),
                         {"ev": 5, "client-a": 2, "client-b": 1, "unattributed": 1})
        seq = int(self.now.timestamp())
        self.assertEqual({s["seq"] for s in self.store.sources(list(A.ALL_CLIENTS))}, {seq})
        for path, data in files.items():
            self.assertEqual(path.read_bytes(), data, path.name)  # no new lines, nothing rewritten
        for ident in C.OB_IDS:
            first = json.loads(self.state_file("first_seen.json").read_text())
            self.assertEqual(first[ident], C.NOW_S, ident)

    def test_new_lines_are_picked_up_from_the_cursor(self):
        self.main()
        ev = self.crew_root / "ev" / "outbox" / "ev-lane-1.md"
        ca = self.crew_root / "ca" / "outbox" / "ca-lane-1.md"
        with open(ev, "ab") as handle:
            handle.write(b"el-105@1 ask to=owner scope=mac needs=owner due=2026-12-02T13:00Z "
                         b"by=ev-lane-1 | add the missing changelog entry\n")
        with open(ca, "ab") as handle:
            handle.write(b"ca-103@1 ask to=owner scope=mac needs=owner due=2026-12-02T13:00Z "
                         b"by=ca-lane-1 | CANARY-client-a-5 renew the certificate\n")
        self.posts.clear()
        self.now += timedelta(seconds=60)
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.statuses(), {c: 204 for c in A.ALL_CLIENTS})
        self.assertEqual(self.store.counts(list(A.ALL_CLIENTS))["ev"], 6)
        self.assertEqual(self.store.counts(list(A.ALL_CLIENTS))["client-a"], 3)
        self.assertIn("ob:el-105", {i["id"] for i in self.store.items(["ev"])})
        self.assertEqual(self.cache("ev", "ev-lane-1").read_text().count("\n"),
                         C.VALID_TOTALS["ev-lane-1"] + 1)
        first = json.loads(self.state_file("first_seen.json").read_text())
        self.assertEqual(first["ob:el-105"], "2026-12-02T12:01:00Z")
        self.assertEqual(first["ob:el-101"], C.NOW_S)
        self.assertNotIn("CANARY", self.dump_store())

    def test_a_reset_outbox_is_reread_from_the_start(self):
        self.main()
        src = self.crew_root / "ev" / "outbox" / "ev-lane-2.md"
        src.write_text("em-101@1 ask to=owner scope=mac needs=owner due=2026-12-02T10:00Z "
                       "by=ev-lane-2 | pick channel\n", encoding="utf-8")
        self.posts.clear()
        self.now += timedelta(seconds=60)
        self.assertEqual(self.main(), 0)
        titles = {i["id"]: i["title"] for i in self.store.items(["ev"])}
        self.assertEqual(titles["ob:em-101"], "pick channel")
        cache = self.cache("ev", "ev-lane-2").read_text(encoding="utf-8")
        self.assertEqual(cache.count("\n"), 1)
        self.assertIn("pick channel", cache)
        self.assertNotIn("release channel", cache)


class ReviewFindingTests(RunCase):
    def test_duplicate_owner_stems_are_skipped_at_every_path_and_counted_not_named(self):
        old = self.crew_root / "ev" / "outbox-old"
        old.mkdir()
        (old / "ev-lane-1.md").write_bytes((self.crew_root / "ev" / "outbox" / "ev-lane-1.md").read_bytes())
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.logs.count("skipped duplicate_owners=1"), 1, self.logs)
        self.assertNotIn("ev-lane-1", self.log_text())
        self.assertNotIn("ob:el-101", {i["id"] for i in self.store.items(["ev"])})
        stored = "".join(p.read_text(encoding="utf-8") for p in self.state_dir.rglob("*") if p.is_file())
        self.assertNotIn("choose retry policy", stored)
        self.assertNotIn("ev-lane-1", "".join(json.loads(self.state_file("cursors.json").read_text())))

    def test_a_skipped_duplicate_does_not_damage_or_double_the_cache(self):
        self.main()
        original = self.cache("ev", "ev-lane-1").read_bytes()
        old = self.crew_root / "ev" / "outbox-old"
        old.mkdir()
        copy = old / "ev-lane-1.md"
        copy.write_bytes((self.crew_root / "ev" / "outbox" / "ev-lane-1.md").read_bytes())
        self.now += timedelta(seconds=60)
        self.main()
        copy.unlink()
        old.rmdir()
        self.now += timedelta(seconds=60)
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.cache("ev", "ev-lane-1").read_bytes(), original)
        self.assertIn("ob:el-101", {i["id"] for i in self.store.items(["ev"])})

    def test_a_titles_client_with_orgs_is_refused_before_any_work(self):
        self.doc["clients"]["client-t"] = {"containment": "titles", "orgs": ["t-org"]}
        C.write_portfolio(self.pf, self.doc)
        self.assertEqual(self.main(), 1)
        self.assertEqual(self.posts, [])
        self.assertEqual(self.gh_calls, [])
        self.assertFalse(self.state_dir.exists())

    def test_an_ingest_redirect_is_not_followed_and_the_token_goes_to_one_host_only(self):
        def refused(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 302, "redirect refused",
                                         email.message.Message(), io.BytesIO(b""))

        with mock.patch.object(gh.OPENER, "open", side_effect=refused) as opened:
            code = run.main(["--portfolio", self.pf], clock=lambda: self.now,
                            gh_transport=self.gh_transport, stdout=self.out, log=self.logs.append)
        self.assertEqual(code, 1)
        self.assertTrue(opened.called)
        self.assertTrue(all(call.args[0].host.startswith("127.0.0.1") for call in opened.call_args_list))
        self.assert_quiet()
    def test_more_than_100_search_results_abort_before_any_post(self):
        def over(url, headers, body):
            response = C.gh_response()
            response["data"]["open"]["issueCount"] = 101
            return json.dumps(response).encode()

        self.assertEqual(self.main(gh_transport=over), 1)
        self.assertEqual(self.posts, [])
        self.assertEqual(self.logs, ["abort error=GhError"])

    def test_an_unexpected_exception_logs_only_its_type_name(self):
        for patched, error, name in ((fold, "fold", RuntimeError), (feeds, "build", KeyError)):
            self.logs.clear()
            stderr = io.StringIO()
            boom = name("TSECRET detail " + self.gh_token)
            with mock.patch.object(patched, error, side_effect=boom), contextlib.redirect_stderr(stderr):
                self.assertEqual(self.main(), 1, name)
            self.assertEqual(self.logs, [f"abort error={name.__name__}"])
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(self.posts, [])
            self.assert_quiet()

    def test_a_missing_ingest_token_aborts_as_a_tokenerror(self):
        self.ingest_token_path.unlink()
        self.assertEqual(self.main(), 1)
        self.assertEqual(self.logs, ["abort error=TokenError"])
        self.assertEqual(self.posts, [])

    def test_a_missing_gh_token_aborts_as_a_tokenerror(self):
        self.gh_token_path.unlink()
        self.assertEqual(self.main(), 1)
        self.assertEqual(self.logs, ["abort error=TokenError"])
        self.assertEqual(self.posts, [])


class StateConsistencyTests(RunCase):
    def valid_lines(self, crew, owner):
        src = self.crew_root / crew / "outbox" / (owner + ".md")
        return [t for t in src.read_text(encoding="utf-8").splitlines() if run.envelope.parse(t) is not None]

    def cached(self, crew, owner):
        return [json.loads(t) for t in self.cache(crew, owner).read_text(encoding="utf-8").splitlines()]

    def test_lost_cursors_never_duplicate_the_cache(self):
        self.assertEqual(self.main(), 0)
        before = self.cache("ev", "ev-lane-1").read_bytes()
        self.state_file("cursors.json").unlink()
        self.now += timedelta(minutes=15)
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.cache("ev", "ev-lane-1").read_bytes(), before)
        self.assertEqual(self.cached("ev", "ev-lane-1"), self.valid_lines("ev", "ev-lane-1"))

    def test_an_outbox_swapped_for_a_symlink_after_the_scan_aborts_before_any_write(self):
        target = self.crew_root / "ev" / "outbox" / "ev-lane-2.md"
        other = self.crew_root / "ca" / "outbox" / "ca-lane-1.md"
        real_scan = outbox.scan

        def swap(root):
            found = real_scan(root)
            target.unlink()
            os.symlink(other, target)
            return found

        with mock.patch.object(outbox, "scan", swap):
            self.assertEqual(self.main(), 1)
        self.assertEqual(self.posts, [])
        self.assertIn("abort error=UnsafeOutbox", self.logs)
        self.assertFalse(self.state_file("lines").exists() and any(self.state_file("lines").iterdir()))
        self.assert_quiet()


class FailurePathTests(RunCase):
    def test_a_stale_seq_is_logged_and_is_not_a_failure(self):
        self.assertEqual(self.main(), 0)
        before = self.dump_store()
        self.posts.clear()
        self.logs.clear()
        self.assertEqual(self.main(), 0)  # same clock, so the same seq
        self.assertEqual(self.statuses(), {c: 409 for c in A.ALL_CLIENTS})
        self.assertEqual(self.dump_store(), before)
        for client in A.ALL_CLIENTS:
            hits = [ln for ln in self.logs if re.search(rf"\bclient={client} status=409\b.*\bstale\b", ln)]
            self.assertEqual(len(hits), 1, client)
        self.assert_quiet()

    def test_any_other_status_is_exit_1_but_the_rest_are_still_posted(self):
        self.forced["client-b"] = 500
        self.assertEqual(self.main(), 1)
        self.assertEqual(self.statuses(), {"ev": 204, "client-a": 204, "client-b": 500,
                                           "unattributed": 204})
        self.assertTrue(any("client=client-b status=500" in ln for ln in self.logs))
        self.assertEqual(self.store.counts(["client-b"]), {})
        self.assert_quiet()

    def test_a_refused_token_is_exit_1_and_stores_nothing(self):
        self.ingest_token_path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
        self.assertEqual(self.main(), 1)
        self.assertEqual(self.statuses(), {c: 401 for c in A.ALL_CLIENTS})
        self.assertEqual(self.store.items(list(A.ALL_CLIENTS)), [])
        self.assertEqual(self.store.counts(list(A.ALL_CLIENTS)), {})
        self.assert_quiet()

    def test_a_post_that_raises_is_exit_1_without_the_token_in_the_logs(self):
        def boom(url, headers, body):
            raise OSError("connection failed for " + headers["Authorization"])

        self.assertEqual(self.main(post=boom), 1)
        self.assert_quiet()

    def test_a_github_failure_aborts_before_any_post(self):
        def boom(url, headers, body):
            raise RuntimeError("github said no to " + headers["Authorization"])

        self.assertEqual(self.main(gh_transport=boom), 1)
        self.assertEqual(self.posts, [])
        self.assertEqual(self.store.items(list(A.ALL_CLIENTS)), [])
        self.assert_quiet()

    def test_a_github_errors_response_aborts_before_any_post(self):
        def refused(url, headers, body):
            return json.dumps({"errors": [{"message": "bad credentials"}]}).encode()

        self.assertEqual(self.main(gh_transport=refused), 1)
        self.assertEqual(self.posts, [])

    def test_a_feed_that_fails_the_wall_check_is_never_posted(self):
        with mock.patch.object(feeds, "build", side_effect=feeds.FeedError("blocked")):
            self.assertEqual(self.main(), 1)
        self.assertEqual(self.posts, [])
        self.assert_quiet()

    def test_a_portfolio_that_is_refused_is_exit_1_with_no_network_calls(self):
        self.doc["clients"]["client-a"]["orgs"] = ["example-org"]
        C.write_portfolio(self.pf, self.doc)
        self.assertEqual(self.main(), 1)
        self.assertEqual(self.posts, [])
        self.assertEqual(self.gh_calls, [])
        self.assertFalse(self.state_dir.exists())

    def test_a_missing_portfolio_flag_is_a_usage_error(self):
        with self.assertRaises(SystemExit) as ctx:
            run.main([], stdout=self.out, log=self.logs.append)
        self.assertEqual(ctx.exception.code, 2)


class DryRunTests(RunCase):
    def test_dry_run_posts_nothing_writes_nothing_and_prints_counts_only(self):
        before = C.tree_state(self.crew_root)
        self.assertEqual(self.main("--dry-run"), 0)
        self.assertEqual(self.posts, [])
        self.assertEqual(len(self.gh_calls), 1)
        self.assertFalse(self.state_dir.exists())
        self.assertEqual(C.tree_state(self.crew_root), before)
        self.assertEqual(self.store.items(list(A.ALL_CLIENTS)), [])
        self.assertEqual(json.loads(self.out.getvalue()), {
            "ev": {"items": 7, "open": 5},
            "client-a": {"items": 0, "open": 2},
            "client-b": {"items": 0, "open": 1},
            "unattributed": {"items": 1, "open": 1},
        })
        self.assert_quiet()

    def test_dry_run_after_a_real_run_leaves_the_state_alone(self):
        self.main()
        files = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.state_dir.rglob("*") if p.is_file()}
        self.posts.clear()
        self.now += timedelta(seconds=60)
        self.assertEqual(self.main("--dry-run"), 0)
        self.assertEqual(self.posts, [])
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.state_dir.rglob("*")
                          if p.is_file()}, files)


class CommandLineTests(unittest.TestCase):
    def test_module_entry_point_needs_the_portfolio_flag(self):
        done = subprocess.run([sys.executable, "-m", "ckapp.collect.run"], cwd=H.ROOT / "server",
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 2)
        self.assertIn("--portfolio", done.stderr)


if __name__ == "__main__":
    unittest.main()
