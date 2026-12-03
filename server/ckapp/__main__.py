"""Entrypoint: python3 -m ckapp --config PATH.

Loads the config and serves until stopped. A bad config, a wildcard or name bind, or a file or
socket that cannot be used exits with status 2 and one line on stderr; no config value is echoed
and there is no traceback.
"""
from __future__ import annotations

import signal
import sqlite3
import sys

from . import api, config

USAGE = "usage: python3 -m ckapp --config PATH"


def _fail(message: str) -> int:
    print("ckapp: " + message, file=sys.stderr)
    return 2


def _stop(signum, frame) -> None:
    """SIGTERM stops the server the way an interrupt does, so the store is closed."""
    raise KeyboardInterrupt


def _message(err: ValueError) -> str:
    """The config messages name a key, never a value; any other ValueError is not echoed."""
    text = str(err)
    if text.startswith(("config: ", "bind host ")):
        return text
    return "the config file is not valid"


def main(argv: list[str] | None = None) -> int:
    """Load the config and serve; exit 2 with a one-line error on a bad config or wildcard bind."""
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) != 2 or args[0] != "--config":
        return _fail(USAGE)
    try:
        cfg = config.load(args[1])
        config.check_bind(cfg.bind_host)
    except ValueError as err:
        return _fail(_message(err))
    except OSError:
        return _fail("cannot read the config file")
    signal.signal(signal.SIGTERM, _stop)
    try:
        api.serve(cfg)
    except ValueError as err:
        return _fail(_message(err))
    except (OSError, sqlite3.Error):
        return _fail("cannot start: a file, the database or the address is not usable")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
