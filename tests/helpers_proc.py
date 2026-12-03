"""Helpers for tests that run the real server as a subprocess (P1.5). Loopback only."""
import http.client
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"
CLIENTS = {"ev": "open", "client-a": "counts", "client-b": "counts", "unattributed": "open"}


def free_port() -> int:
    """A port that was free on 127.0.0.1 a moment ago."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def config_text(root, port, bind_host="127.0.0.1", **extra) -> str:
    """TOML text for a server config under root. extra overrides or adds top-level keys."""
    base = Path(root)
    top = {"bind_host": bind_host, "port": port, "db_path": str(base / "status.sqlite"),
           "tokens_path": str(base / "tokens.json"), "web_dir": str(ROOT / "web"),
           "enrol_path": str(base / "enrol.json")}
    top.update(extra)
    lines = [f"{key} = {json.dumps(value)}" for key, value in top.items()]
    lines += ["", "[clients]"] + [f"{name} = {json.dumps(level)}" for name, level in CLIENTS.items()]
    lines += ["", "[intervals]", "outbox = 900", "gh = 900", ""]
    return "\n".join(lines)


def write_config(root, port, **kw) -> Path:
    path = Path(root) / "status.toml"
    path.write_text(config_text(root, port, **kw), encoding="utf-8")
    return path


def env() -> dict:
    return {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(SERVER), "PYTHONDONTWRITEBYTECODE": "1"}


def command(config_path) -> list:
    return [sys.executable, "-m", "ckapp", "--config", str(config_path)]


def run_once(args, cwd, timeout=15) -> subprocess.CompletedProcess:
    """Run python3 -m ckapp with args (a list) to completion, capturing text output."""
    return subprocess.run([sys.executable, "-m", "ckapp", *args], cwd=cwd, env=env(), text=True,
                          capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)


def start(config_path, cwd, log_path) -> subprocess.Popen:
    """Start the server; its stderr goes to log_path so a full pipe can never stall it."""
    log = open(log_path, "wb")
    try:
        return subprocess.Popen(command(config_path), cwd=cwd, env=env(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=log)
    finally:
        log.close()


def get(port, path, token=None, timeout=5):
    """(status, body) of one GET on 127.0.0.1."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        headers = {"Authorization": "Bearer " + token} if token else {}
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def wait_ready(port, proc, timeout=15) -> None:
    """Return once /api/v1/health answers 200; raise AssertionError if the process exits first."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"server exited with {proc.returncode} before it was ready")
        try:
            if get(port, "/api/v1/health", timeout=1)[0] == 200:
                return
        except OSError:
            pass
        time.sleep(0.05)
    raise AssertionError("server not ready in time")


def stop(proc) -> None:
    """Stop by exact process: terminate, then kill if it does not go."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
