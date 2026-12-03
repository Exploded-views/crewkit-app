"""P1.5 section E: the server stays within 40 MB of resident memory after 1000 mixed requests.

Starts python3 -m ckapp on 127.0.0.1, sends the requests, reads RSS with ps. Skips only when ps
is absent. Loopback only.
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from . import helpers_api as A
    from . import helpers_proc as P
except ImportError:
    import helpers_api as A
    import helpers_proc as P

REQUESTS = 1000
RSS_LIMIT_KIB = 40 * 1024
MIX = ("/api/v1/health", "/api/v1/home", "/", "/app.js")


def rss_kib(pid: int) -> int:
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True,
                         timeout=10, check=True).stdout
    return int(out.strip())


@unittest.skipUnless(shutil.which("ps"), "ps is not available")
class RssGateTests(unittest.TestCase):
    def test_rss_is_at_most_40_mb_after_1000_mixed_requests(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        tok = A.write_tokens(root / "tokens.json")
        port = P.free_port()
        config = P.write_config(root, port)
        proc = P.start(config, root, root / "server.log")
        self.addCleanup(P.stop, proc)
        P.wait_ready(port, proc)
        statuses = set()
        for n in range(REQUESTS):
            path = MIX[n % len(MIX)]
            token = tok["owner"] if path == "/api/v1/home" else None
            statuses.add((path, P.get(port, path, token=token)[0]))
        self.assertEqual(statuses, {(path, 200) for path in MIX})
        self.assertIsNone(proc.poll(), "the server died under load")
        used = rss_kib(proc.pid)
        self.assertLessEqual(used, RSS_LIMIT_KIB, f"RSS {used} KiB over {RSS_LIMIT_KIB} KiB")


if __name__ == "__main__":
    unittest.main()
