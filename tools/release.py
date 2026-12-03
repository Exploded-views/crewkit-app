#!/usr/bin/env python3
"""Build the deterministic release tarball and SHA256SUMS.

  build(repo, out_dir, version) -> (tarball Path, sums Path)   ValueError on a bad version or an
                                                               unsafe file in the shipped tree
  main(argv) -> int     --version V --out DIR [--repo DIR]; 0 on success, 2 on a refusal

The tarball holds server/ckapp, web (not web/test), schemas, deploy, LICENSE and
status.example.toml: sorted names, mtime 0, uid and gid 0, empty user and group names, mode 0644
(0755 for directories and deploy/install.sh), regular files and directories only, and a gzip
header with no time and no file name. Only files that git tracks are shipped (git ls-files), so an
untracked or ignored file in the tree never reaches the tarball. The same tree gives the same bytes
on the same zlib and Python build: gzip output at compresslevel 9 can differ between zlib builds
(for example zlib-ng), so compare tarballs only when built with the same toolchain.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z][0-9A-Za-z.]*)?")
TREES = ("server/ckapp", "web", "schemas", "deploy")
FILES = ("LICENSE", "status.example.toml")
SKIP_DIRS = frozenset({"__pycache__"})
SKIP_PATHS = frozenset({"web/test"})
SKIP_SUFFIXES = (".pyc", ".pyo")
EXECUTABLE = frozenset({"deploy/install.sh"})


def _tracked(repo: Path) -> set:
    """The names git tracks in repo (git ls-files -z, no shell). ValueError when git cannot say."""
    try:
        res = subprocess.run(["git", "-C", str(repo), "ls-files", "-z"], capture_output=True, check=True,
                             timeout=60)
        return {name for name in res.stdout.decode("utf-8").split("\0") if name}
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise ValueError("release: cannot list the files git tracks") from None


def _shipped(name: str) -> bool:
    """True for a tracked name inside the allow-listed trees that is not skipped."""
    parts = name.split("/")
    if not any(name.startswith(tree + "/") for tree in TREES):
        return False
    if any(part in SKIP_DIRS for part in parts[:-1]) or name.endswith(SKIP_SUFFIXES):
        return False
    return not any(name == skip or name.startswith(skip + "/") for skip in SKIP_PATHS)


def _collect(repo: Path) -> dict:
    """{relative name: path} for every tracked file to ship; ValueError for an unsafe or missing one."""
    tracked = _tracked(repo)
    found: dict = {}
    for tree in TREES:
        if not (repo / tree).is_dir() or (repo / tree).is_symlink():
            raise ValueError("release: a shipped directory is missing")
    for name in sorted(tracked):
        if _shipped(name):
            found[name] = repo / name
    for name in FILES:
        if name not in tracked:
            raise ValueError("release: a shipped file is missing")
        found[name] = repo / name
    for name, path in found.items():
        if path.is_symlink():
            raise ValueError("release: a link in the shipped tree")
        if not path.is_file():
            raise ValueError("release: a shipped file is missing")
    return found


def _member(name: str, kind: bytes, mode: int, size: int = 0) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type, info.mode, info.size = kind, mode, size
    info.mtime = info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def _tar_bytes(files: dict) -> bytes:
    entries = {name: False for name in files}
    for name in files:
        parts = name.split("/")
        for count in range(1, len(parts)):
            entries["/".join(parts[:count])] = True
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for name in sorted(entries):
            if entries[name]:
                tar.addfile(_member(name, tarfile.DIRTYPE, 0o755))
                continue
            data = files[name].read_bytes()
            mode = 0o755 if name in EXECUTABLE else 0o644
            tar.addfile(_member(name, tarfile.REGTYPE, mode, len(data)), io.BytesIO(data))
    return raw.getvalue()


def build(repo, out_dir, version):
    """Write crewkit-app-<version>.tar.gz and SHA256SUMS into out_dir; return both paths."""
    if not isinstance(version, str) or len(version) > 64 or VERSION.fullmatch(version) is None:
        raise ValueError("release: the version must look like 1.2.3 or 1.2.3-rc1")
    files = _collect(Path(repo))
    packed = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=packed, compresslevel=9, mtime=0) as gz:
        gz.write(_tar_bytes(files))
    name = f"crewkit-app-{version}.tar.gz"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tarball, sums = out / name, out / "SHA256SUMS"
    tarball.write_bytes(packed.getvalue())
    sums.write_text(f"{hashlib.sha256(packed.getvalue()).hexdigest()}  {name}\n", encoding="utf-8")
    return tarball, sums


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    pairs = list(zip(args[::2], args[1::2]))
    if len(args) % 2 or any(flag not in ("--version", "--out", "--repo") for flag, _ in pairs) \
            or len({flag for flag, _ in pairs}) != len(pairs) or "--version" not in dict(pairs) \
            or "--out" not in dict(pairs):
        print("usage: release.py --version V --out DIR [--repo DIR]", file=sys.stderr)
        return 2
    opts = dict(pairs)
    repo = opts.get("--repo") or Path(__file__).resolve().parents[1]
    try:
        build(repo, opts["--out"], opts["--version"])
    except ValueError as err:
        print(str(err) if str(err).startswith("release: ") else "release: refused", file=sys.stderr)
        return 2
    except OSError:
        print("release: cannot read the tree or write the output", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
