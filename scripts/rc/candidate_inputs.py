#!/usr/bin/env python3

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence

EXIT_OK = 0
EXIT_INVALID = 1

RELEASE_BUILD_TAG_RE = re.compile(
    r"(?:[a-z]+-\d{4}\.\d{2}\.\d+|v[1-9][0-9]{3}\.(?:[1-9]|[1-4][0-9]|5[0-3])\.(?:0|[1-9][0-9]*))"
)
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")


def problems(*, candidate_tag: str, candidate_digest: str, candidate_commit: str) -> list[str]:
    found = []
    if not RELEASE_BUILD_TAG_RE.fullmatch(candidate_tag):
        found.append(f"candidate_tag {candidate_tag!r} must be a build tag such as v2026.42.0 or stable-2026.10.3")
    if not DIGEST_RE.fullmatch(candidate_digest):
        found.append("candidate_digest must be sha256: followed by 64 lowercase hex characters")
    if not COMMIT_RE.fullmatch(candidate_commit):
        found.append("candidate_commit must be a full 40-character commit SHA")
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Exit 1 with one ::error:: line per malformed release regression input."
    )
    parser.add_argument("--candidate-tag", required=True)
    parser.add_argument("--candidate-digest", required=True)
    parser.add_argument("--candidate-commit", required=True)
    args = parser.parse_args(argv)
    found = problems(
        candidate_tag=args.candidate_tag,
        candidate_digest=args.candidate_digest,
        candidate_commit=args.candidate_commit,
    )
    for problem in found:
        print(f"::error::{problem}")
    return EXIT_INVALID if found else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
