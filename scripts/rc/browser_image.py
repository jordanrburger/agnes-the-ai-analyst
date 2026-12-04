#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import sys
import tomllib
from pathlib import Path

PACKAGE = "playwright"
DIGEST_LENGTH = 12


def locked_version(lock: Path, package: str = PACKAGE) -> str:
    data = tomllib.loads(lock.read_text())
    versions = {entry["version"] for entry in data.get("package", []) if entry.get("name") == package}
    if len(versions) != 1:
        raise SystemExit(f"{lock}: expected one locked {package} version, found {sorted(versions) or 'none'}")
    return versions.pop()


def image_reference(repository: str, lock: Path, dockerfile: Path) -> str:
    version = locked_version(lock)
    recipe = hashlib.sha256(dockerfile.read_bytes()).hexdigest()[:DIGEST_LENGTH]
    return f"{repository}:{PACKAGE}-{version}-{recipe}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Name the browser image the UI shard of the RC regression runs in.")
    parser.add_argument("--repository", required=True)
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--dockerfile", type=Path, required=True)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args(argv)
    reference = image_reference(args.repository, args.lock, args.dockerfile)
    print(reference)
    if args.github_output:
        with args.github_output.open("a") as output:
            output.write(f"image={reference}\nversion={locked_version(args.lock)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
