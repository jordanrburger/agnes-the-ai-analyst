#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import subprocess
import sys

_VERSION_LINE = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)


class BumpError(Exception):
    pass


def _git(repo: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=False)


def version_at(repo: str, rev: str) -> str | None:
    shown = _git(repo, "show", f"{rev}:pyproject.toml")
    if shown.returncode != 0:
        return None
    match = _VERSION_LINE.search(shown.stdout)
    return match.group(1) if match else None


def pushed_commits(repo: str, before: str, head: str) -> list[str]:
    known_before = (
        before
        and not re.fullmatch(r"0+", before)
        and _git(repo, "cat-file", "-e", f"{before}^{{commit}}").returncode == 0
    )
    if not known_before:
        return [head]
    listed = _git(repo, "rev-list", "--first-parent", "--reverse", f"{before}..{head}")
    if listed.returncode != 0:
        raise BumpError(f"cannot list commits {before}..{head}: {listed.stderr.strip()}")
    return listed.stdout.split()


def version_bumps(repo: str, before: str, head: str) -> list[tuple[str, str]]:
    if version_at(repo, head) is None:
        raise BumpError(f"could not read version from pyproject.toml at {head}")
    bumps = []
    for commit in pushed_commits(repo, before, head):
        now = version_at(repo, commit)
        if now is not None and now != version_at(repo, f"{commit}^"):
            bumps.append((commit, now))
    return bumps


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", default="")
    parser.add_argument("--head", required=True)
    parser.add_argument("--repo", default=".")
    args = parser.parse_args(argv)
    try:
        bumps = version_bumps(args.repo, args.before, args.head)
    except BumpError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    if not bumps:
        print("version unchanged in this push; nothing to tag.", file=sys.stderr)
        print("run=false")
        return 0
    if len(bumps) > 1:
        listed = ", ".join(f"v{version} at {commit}" for commit, version in bumps)
        print(
            f"::error::this push moved the version more than once ({listed}); dispatch tag-release.yml for each",
            file=sys.stderr,
        )
        return 1
    commit, version = bumps[0]
    print(f"version moved to {version} at {commit}; tagging v{version}", file=sys.stderr)
    print("run=true")
    print(f"tag=v{version}")
    print(f"target={commit}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
