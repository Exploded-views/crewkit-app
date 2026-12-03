"""Regenerate schemas/v1/examples/{meta,home,needs}.json from the real server.

Usage: python3 tools/write_examples.py [--check]

Builds the fixture store, persona and fixed clock that tests/test_client_examples.py uses (one
definition, in tests/helpers_api.py), starts the real server on 127.0.0.1, fetches the three
read routes and writes each body as sorted-key, 2-space-indented JSON with a trailing newline.
--check writes nothing and exits 1 when any file differs from what the server produces.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests import helpers_api as A  # noqa: E402

from ckapp import auth, store as store_mod  # noqa: E402

EXAMPLES = ROOT / "schemas" / "v1" / "examples"
# route -> example file (same table as the drift test)
ROUTES = {
    "/meta": "meta.json",
    "/home": "home.json",
    "/needs-owner?limit=200": "needs.json",
}
# A read token for every client at the open ceiling (walls still cap client-a and client-b), no ingest.
READER = dict(actor_kind="owner", read=[], ingest=[], fleet=True,
              max_containment={c: "open" for c in A.ALL_CLIENTS}, expires_at=None)


def render(doc) -> str:
    return json.dumps(doc, sort_keys=True, indent=2) + "\n"


def generate() -> dict:
    """{file name: rendered text}, fetched from a real server over a seeded store."""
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
                for route, name in ROUTES.items():
                    resp = server.request("GET", A.API + route, token=plain["reader"])
                    if resp.status != 200:
                        raise SystemExit("write_examples: " + route + " answered " + str(resp.status))
                    out[name] = render(resp.json())
                return out
            finally:
                server.stop()
        finally:
            store.close()


def main() -> None:
    check = "--check" in sys.argv[1:]
    if any(arg != "--check" for arg in sys.argv[1:]):
        raise SystemExit("usage: python3 tools/write_examples.py [--check]")
    wanted = generate()
    drift = []
    for name, text in sorted(wanted.items()):
        path = EXAMPLES / name
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            drift.append(name)
            if not check:
                EXAMPLES.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
    if check and drift:
        print("drift: " + ", ".join(drift) + "; regenerate with: python3 tools/write_examples.py")
        sys.exit(1)
    print(("checked " if check else "wrote ") + ", ".join(sorted(wanted)))


if __name__ == "__main__":
    main()
