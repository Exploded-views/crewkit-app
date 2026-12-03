#!/usr/bin/env python3
"""Build the deterministic release tarball and SHA256SUMS.

  build(repo, out_dir, version) -> (tarball Path, sums Path)   ValueError on a bad version or an
                                                               unsafe file in the shipped tree
  main(argv) -> int     --version V --out DIR [--repo DIR]; 0 on success, 2 on a refusal

The tarball holds server/ckapp, web (not web/test), schemas, deploy, LICENSE and
status.example.toml: sorted names, mtime 0, uid and gid 0, empty user and group names, mode 0644
(0755 for directories and deploy/install.sh), regular files and directories only, and a gzip
header with no time and no file name. Names and bytes both come from the HEAD commit (git ls-tree, git show), so an
untracked, ignored or uncommitted-edit file in the working tree never reaches the tarball. The same tree gives the same bytes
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


def _git(repo: Path, *args: str) -> bytes:
    """Run git in repo (no shell) and return stdout. ValueError when git cannot answer."""
    try:
        res = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, check=True, timeout=60)
        return res.stdout
    except (OSError, subprocess.SubprocessError):
        raise ValueError("release: cannot read the committed tree") from None


def _tracked(repo: Path) -> dict:
    """{name: mode} for every file in the HEAD commit (git ls-tree -r -z --name-only is not used, so
    the mode is known and links can be refused). ValueError when git cannot say."""
    try:
        text = _git(repo, "ls-tree", "-r", "-z", "HEAD").decode("utf-8")
        found = {}
        for record in text.split("\0"):
            if record:
                meta, name = record.split("\t", 1)
                found[name] = meta.split(" ", 1)[0]
        return found
    except (UnicodeError, ValueError):
        raise ValueError("release: cannot list the files git tracks") from None


def _blob(repo: Path, name: str) -> bytes:
    """The bytes of name in the HEAD commit, never the working tree."""
    res = _git(repo, "show", f"HEAD:{name}")
    return res


def _shipped(name: str) -> bool:
    """True for a tracked name inside the allow-listed trees that is not skipped."""
    parts = name.split("/")
    if not any(name.startswith(tree + "/") for tree in TREES):
        return False
    if any(part in SKIP_DIRS for part in parts[:-1]) or name.endswith(SKIP_SUFFIXES):
        return False
    return not any(name == skip or name.startswith(skip + "/") for skip in SKIP_PATHS)


def _collect(repo: Path) -> dict:
    """{relative name: bytes} for every committed file to ship; ValueError for an unsafe or missing one."""
    tracked = _tracked(repo)
    names = [name for name in sorted(tracked) if _shipped(name)]
    for tree in TREES:
        if not any(name.startswith(tree + "/") for name in tracked):
            raise ValueError("release: a shipped directory is missing")
    for name in FILES:
        if name not in tracked:
            raise ValueError("release: a shipped file is missing")
        names.append(name)
    for name in names:
        if tracked[name] == "120000":
            raise ValueError("release: a link in the shipped tree")
        if tracked[name] not in ("100644", "100755"):
            raise ValueError("release: a shipped file is missing")
    return {name: _blob(repo, name) for name in names}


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
            data = files[name]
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
