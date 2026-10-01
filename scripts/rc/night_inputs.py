#!/usr/bin/env python3
"""Check the inputs fleet dispatches the night run with, before anything uses them.

Every input reaches a shell only through the environment, but a malformed one would still
check out the wrong commit or compare against the wrong build, so each is held to its format.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from datetime import date

EXIT_OK = 0
EXIT_INVALID = 1

NIGHT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# A release build's immutable tag: `<channel>-YYYY.MM.N`, as release.yml claims it.
TAG_RE = re.compile(r"^[a-z]+-\d{4}\.\d{2}\.\d+$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")


def night_problem(night: str) -> str | None:
    if not NIGHT_RE.match(night):
        return f"night {night!r} must be a YYYY-MM-DD date"
    try:
        date.fromisoformat(night)
    except ValueError:
        return f"night {night!r} is not a calendar date"
    return None


def problems(
    *, night: str, candidate_tag: str | None, candidate_digest: str | None, candidate_commit: str | None
) -> list[str]:
    found = [problem for problem in [night_problem(night)] if problem]
    if candidate_tag is not None and not TAG_RE.match(candidate_tag):
        found.append(f"candidate_tag {candidate_tag!r} must be a build tag such as stable-2026.10.3")
    if candidate_digest is not None and not DIGEST_RE.match(candidate_digest):
        found.append("candidate_digest must be sha256: followed by 64 lowercase hex characters")
    if candidate_commit is not None and not COMMIT_RE.match(candidate_commit):
        found.append("candidate_commit must be a full 40-character commit SHA")
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Exit 1 with one ::error:: line per malformed night-run input.")
    parser.add_argument("--night", required=True)
    parser.add_argument("--candidate-tag")
    parser.add_argument("--candidate-digest")
    parser.add_argument("--candidate-commit")
    args = parser.parse_args(argv)
    found = problems(
        night=args.night,
        candidate_tag=args.candidate_tag,
        candidate_digest=args.candidate_digest,
        candidate_commit=args.candidate_commit,
    )
    for problem in found:
        print(f"::error::{problem}")
    return EXIT_INVALID if found else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
