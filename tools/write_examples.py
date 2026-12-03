"""Regenerate schemas/v1/examples/{meta,home,needs}.json from the real server.

Usage: python3 tools/write_examples.py [--check]

Builds the fixture store and fixed clock that tests/test_client_examples.py uses, with the persona
(READER) and the route table (ROUTES) defined once, in tests/helpers_api.py. Starts the real server
on 127.0.0.1, fetches the three read routes and writes each body as sorted-key, 2-space-indented
JSON with a trailing newline. --check writes nothing and returns 1 when any file differs.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests import helpers_api as A  # noqa: E402
from tests.helpers_api import READER, ROUTES  # noqa: E402

from ckapp import auth, store as store_mod  # noqa: E402

EXAMPLES = ROOT / "schemas" / "v1" / "examples"


def render(bodies) -> dict:
    """{file name: text} for {file name: parsed body}: sorted keys, 2-space indent, trailing newline."""
    return {name: json.dumps(body, sort_keys=True, indent=2) + "\n" for name, body in bodies.items()}


def fetch_bodies() -> dict:
    """{file name: parsed body}, fetched from a real loopback server over the seeded store."""
    with tempfile.TemporaryDirectory() as tmp:
        config = A.make_config(tmp)
        plain = A.write_tokens(config.tokens_path, {"reader": READER})
        table = auth.load_tokens(config.tokens_path)
        store = store_mod.Store.open(config.db_path)
        try:
            A.seed_store(store)
            server = A.Server(config, store, table, A.clock)
            try:
                out = {}
                for route, (name, _schema) in ROUTES.items():
                    resp = server.request("GET", A.API + route, token=plain["reader"])
                    if resp.status != 200:
                        raise RuntimeError("write_examples: " + route + " answered " + str(resp.status))
                    out[name] = resp.json()
                return out
            finally:
                server.stop()
        finally:
            store.close()


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(arg != "--check" for arg in args):
        print("usage: python3 tools/write_examples.py [--check]")
        return 2
    check = "--check" in args
    wanted = render(fetch_bodies())
    drift = []
    for name, text in sorted(wanted.items()):
        path = EXAMPLES / name
        if not path.is_file() or path.read_bytes() != text.encode("utf-8"):
            drift.append(name)
            if not check:
                EXAMPLES.mkdir(parents=True, exist_ok=True)
                path.write_bytes(text.encode("utf-8"))
    if check and drift:
        print("drift: " + ", ".join(drift) + "; regenerate with: python3 tools/write_examples.py")
        return 1
    print(("checked " if check else "wrote ") + ", ".join(sorted(wanted)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
