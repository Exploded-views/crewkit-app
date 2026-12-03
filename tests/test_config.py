import tempfile
import unittest
from pathlib import Path

try:
    from . import helpers as H
except ImportError:
    import helpers as H

from ckapp import config

TOML = """
bind_host = "127.0.0.1"
port = 9000
db_path = "data/status.sqlite"
tokens_path = "data/tokens.json"

[clients]
{clients}

[intervals]
outbox = 900
"""


class ConfigTests(unittest.TestCase):
    def write(self, clients: str) -> str:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "status.toml"
        path.write_text(TOML.format(clients=clients), encoding="utf-8")
        return str(path)

    def test_wide_and_empty_hosts_refused(self):
        for host in ("0.0.0.0", "::", "", "::ffff:0.0.0.0", "0:0:0:0:0:ffff:0:0"):
            with self.assertRaises(ValueError, msg=repr(host)):
                config.check_bind(host)

    def test_non_literal_hosts_refused(self):
        for host in ("localhost", "example.com", "status.example.invalid", "127.0.0.1.example"):
            with self.assertRaises(ValueError, msg=host):
                config.check_bind(host)

    def test_literal_ips_accepted(self):
        self.assertIsNone(config.check_bind("127.0.0.1"))
        self.assertIsNone(config.check_bind("::1"))

    def test_mapped_specific_address_accepted(self):
        self.assertIsNone(config.check_bind("::ffff:127.0.0.1"))

    def test_bad_client_codenames_refused(self):
        for key in ('"a/b"', '"A"', '""', '"-a"', '"a_b"', '"a.b"', '"a b"', '"client-A"'):
            path = self.write(f'ev = "open"\n{key} = "counts"')
            with self.assertRaises(ValueError, msg=key):
                config.load(path)

    def test_good_client_codenames_accepted(self):
        cfg = config.load(self.write('ev = "open"\n"0-a" = "counts"\n"client-b2" = "titles"'))
        self.assertEqual(set(cfg.clients), {"ev", "0-a", "client-b2", "unattributed"})

    def test_unknown_containment_refused(self):
        for level in ("typed", "secret", "OPEN", ""):
            path = self.write(f'ev = "open"\nclient-a = "{level}"')
            with self.assertRaises(ValueError, msg=level):
                config.load(path)

    def test_load_small_file(self):
        cfg = config.load(self.write('ev = "open"\nclient-a = "counts"\nclient-b = "titles"'))
        self.assertEqual(cfg.bind_host, "127.0.0.1")
        self.assertEqual(cfg.bind_port, 9000)
        self.assertEqual(cfg.clients, {"ev": "open", "client-a": "counts",
                                       "client-b": "titles", "unattributed": "open"})
        self.assertEqual(cfg.intervals, {"outbox": 900})

    def test_unattributed_always_present_and_open(self):
        cfg = config.load(self.write('ev = "open"'))
        self.assertEqual(cfg.clients["unattributed"], "open")

    def test_example_toml_loads(self):
        cfg = config.load(str(H.ROOT / "status.example.toml"))
        self.assertEqual(cfg.bind_host, "127.0.0.1")
        self.assertEqual(cfg.bind_port, 8787)
        self.assertEqual(cfg.clients, {"ev": "open", "client-a": "counts",
                                       "client-b": "counts", "unattributed": "open"})
        self.assertEqual(cfg.intervals, {"outbox": 900, "gh": 900})
        self.assertEqual(Path(cfg.db_path).name, "status.sqlite")
        self.assertEqual(Path(cfg.tokens_path).name, "tokens.json")
        self.assertIsNone(config.check_bind(cfg.bind_host))


if __name__ == "__main__":
    unittest.main()
