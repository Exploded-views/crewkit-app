#!/usr/bin/env python3
"""Build the deterministic release tarball and SHA256SUMS (P1.5 stub; not implemented).

API the tests expect:
  build(repo, out_dir, version) -> (tarball Path, sums Path)   ValueError on a bad version
  main(argv) -> int     --version V --out DIR [--repo DIR]; 0 on success, 2 on a refusal
"""
from __future__ import annotations


def build(repo, out_dir, version):
    raise NotImplementedError


def main(argv: list[str] | None = None) -> int:
    raise NotImplementedError


if __name__ == "__main__":
    raise SystemExit(main())
