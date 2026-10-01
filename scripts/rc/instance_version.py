#!/usr/bin/env python3
"""Record what an instance runs, from its public /api/version, and optionally require a build.

/api/version names the immutable build tag the instance runs (`build_tag`, e.g.
`stable-2026.10.3`) but no image digest: an image cannot carry its own digest. A stable tag is
immutable, so the night run checks that rc-qa's `build_tag` is the candidate tag fleet handed
over with the digest, and records the digest next to what the instance answered.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_MISMATCH = 1
EXIT_UNREACHABLE = 2
FIELDS = ("version", "channel", "image_tag", "delivery_channel", "build_tag", "deployed_at")

Fetch = Callable[[str, float], dict[str, Any]]


class VersionError(Exception):
    pass


def fetch_json(url: str, timeout_s: float) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise VersionError("/api/version did not answer a JSON object")
    return data


def read_version(
    base_url: str,
    *,
    attempts: int,
    delay_s: float,
    timeout_s: float,
    fetch: Fetch = fetch_json,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, str]:
    url = base_url.rstrip("/") + "/api/version"
    last = ""
    for attempt in range(1, attempts + 1):
        try:
            data = fetch(url, timeout_s)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, VersionError) as exc:
            last = type(exc).__name__ if not isinstance(exc, VersionError) else str(exc)
        else:
            return {field: str(data.get(field, "")) for field in FIELDS}
        if attempt < attempts:
            sleep(delay_s)
    raise VersionError(f"/api/version did not answer after {attempts} attempts ({last})")


def mismatch(answer: dict[str, str], expected_build_tag: str | None) -> str | None:
    if expected_build_tag is None:
        return None
    if answer.get("build_tag") != expected_build_tag:
        return (
            f"the instance runs build {answer.get('build_tag') or 'unknown'!r}, not the candidate "
            f"{expected_build_tag!r}: it has not been deployed yet, or another build replaced it"
        )
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Write the instance's /api/version answer (plus --digest when given) as JSON to --out. With "
            "--expect-build-tag, exit 1 when the instance runs another build. Exit 2 when it never answers."
        )
    )
    parser.add_argument("--url", required=True, help="the instance's https:// base URL")
    parser.add_argument("--out", required=True, type=Path, help="where to write the JSON record")
    parser.add_argument("--expect-build-tag", help="the build tag the instance must run")
    parser.add_argument("--digest", help="the image digest the build tag was handed over with, recorded as is")
    parser.add_argument("--attempts", required=True, type=int, help="how many times to ask")
    parser.add_argument("--delay-s", required=True, type=float, help="seconds between attempts")
    parser.add_argument("--timeout-s", required=True, type=float, help="seconds per request")
    args = parser.parse_args(argv)
    if not args.url.startswith("https://"):
        print("instance_version: --url must be an https:// URL", file=sys.stderr)
        return EXIT_UNREACHABLE
    try:
        answer = read_version(
            args.url, attempts=args.attempts, delay_s=args.delay_s, timeout_s=args.timeout_s, fetch=fetch_json
        )
    except VersionError as exc:
        print(f"::error::{exc}")
        return EXIT_UNREACHABLE
    record: dict[str, str] = dict(answer)
    if args.digest:
        record["digest"] = args.digest
    args.out.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"the instance runs {answer['build_tag'] or 'unknown'} (version {answer['version'] or 'unknown'})")
    problem = mismatch(answer, args.expect_build_tag)
    if problem:
        print(f"::error::{problem}")
        return EXIT_MISMATCH
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
