#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

PACKAGE = "playwright"
VERSION = re.compile(r"\d+\.\d+\.\d+")


def locked_version(lock: Path, package: str = PACKAGE) -> str:
    data = tomllib.loads(lock.read_text())
    versions = {entry["version"] for entry in data.get("package", []) if entry.get("name") == package}
    if len(versions) != 1:
        raise SystemExit(f"{lock}: expected one locked {package} version, found {sorted(versions) or 'none'}")
    version = versions.pop()
    if not VERSION.fullmatch(version):
        raise SystemExit(f"{lock}: the locked {package} version {version!r} is not a release version")
    return version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Name the browser image the UI shard of the RC regression runs in."
    )
    parser.add_argument("--repository", required=True)
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args(argv)
    version = locked_version(args.lock)
    image = f"{args.repository}:{PACKAGE}-{version}"
    print(image)
    if args.github_output:
        with args.github_output.open("a") as output:
            output.write(f"image={image}\nversion={version}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
