"""P1.5 section A: python3 -m ckapp --config PATH. Loopback only; ports and tokens are generated.

Red until server/ckapp/__main__.py loads the config and calls api.serve, and exits 2 with a
one-line message on a bad config or a wildcard bind.
"""
import tempfile
import unittest
from pathlib import Path

try:
    from . import helpers_api as A
    from . import helpers_proc as P
except ImportError:
    import helpers_api as A
    import helpers_proc as P

SENTINEL = "SENTINEL-VALUE-7731"


class RunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tok = A.write_tokens(self.root / "tokens.json")

    def launch(self, **kw):
        port = P.free_port()
        config = P.write_config(self.root, port, **kw)
        proc = P.start(config, self.root, self.root / "server.log")
        self.addCleanup(P.stop, proc)
        P.wait_ready(port, proc)
        return port, proc

    def test_it_serves_the_api_and_the_web_view_on_the_configured_address(self):
        port, proc = self.launch()
        self.assertEqual(P.get(port, "/api/v1/health")[0], 200)
        self.assertEqual(P.get(port, "/api/v1/home")[0], 401)
        status, body = P.get(port, "/api/v1/home", token=self.tok["owner"])
        self.assertEqual(status, 200)
        self.assertIn(b"crewkit.owner.home", body)
        self.assertEqual(P.get(port, "/")[0], 200)
        self.assertIsNone(proc.poll())

    def test_it_logs_no_token_and_no_config_path_values_to_stderr(self):
        port, proc = self.launch()
        P.get(port, "/api/v1/home", token=self.tok["owner"])
        P.stop(proc)
        log = (self.root / "server.log").read_text(encoding="utf-8", errors="replace")
        for token in self.tok.values():
            self.assertNotIn(token, log)
        self.assertNotIn("Traceback", log)


class RefusalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def refused(self, args, label):
        res = P.run_once(args, cwd=self.root)
        self.assertEqual(res.returncode, 2, (label, res.stderr))
        self.assertEqual(res.stdout, "", label)
        self.assertNotIn("Traceback", res.stderr, label)
        return res

    def one_line(self, res, label):
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, (label, res.stderr))
        self.assertNotIn(SENTINEL, res.stderr + res.stdout, label)

    def config_refused(self, text, label):
        path = self.root / "bad.toml"
        path.write_text(text, encoding="utf-8")
        self.one_line(self.refused(["--config", str(path)], label), label)

    def test_a_missing_config_file_exits_2_with_one_line(self):
        res = self.refused(["--config", str(self.root / SENTINEL / "absent.toml")], "absent")
        self.one_line(res, "absent")

    def test_malformed_toml_and_missing_or_mistyped_keys_exit_2_with_one_line(self):
        good = P.config_text(self.root, P.free_port(), tokens_path=SENTINEL)
        self.assertIn('port = ', good)
        cases = {
            "not toml": "this is = = not toml " + SENTINEL,
            "empty": "",
            "no port": good.replace("port = ", "port_missing = ", 1),
            "port is text": good.replace("port = " + good.split("port = ")[1].split("\n")[0],
                                         'port = "' + SENTINEL + '"', 1),
            "no clients": good.split("[clients]")[0],
            "bad level": good.replace('"counts"', '"' + SENTINEL + '"', 1),
        }
        for label, text in cases.items():
            self.config_refused(text, label)

    def test_a_wildcard_or_name_bind_exits_2_before_serving(self):
        for host in ("0.0.0.0", "::", "", "::ffff:0.0.0.0", "localhost", "example.invalid"):
            text = P.config_text(self.root, P.free_port(), bind_host=host, tokens_path=SENTINEL)
            path = self.root / "wild.toml"
            path.write_text(text, encoding="utf-8")
            res = self.refused(["--config", str(path)], host)
            self.one_line(res, host)

    def test_no_config_flag_or_an_unknown_flag_exits_2(self):
        self.refused([], "no args")
        self.refused(["--bogus"], "bogus")
        self.refused(["--config"], "no value")


if __name__ == "__main__":
    unittest.main()
