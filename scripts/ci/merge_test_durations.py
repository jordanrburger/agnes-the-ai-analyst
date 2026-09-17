#!/usr/bin/env python3
"""Fold a measurement run's timings into the committed ``.test_durations``.

Why this is not just ``--store-durations`` writing the file directly
-------------------------------------------------------------------
``update-test-durations.yml`` runs the suite with ``|| true`` on purpose: a
flaky test on ``main`` should not block the weekly refresh. But pytest-split
stores ``setup + call + teardown`` for **every** test it saw, including the
ones that blew up — and a test that hits ``pytest.ini``'s ``--timeout=60``
records ~65 s, not the ~1 s it costs when it works.

That is not hypothetical. The 2026-09-13 regeneration hit a SIGABRT in the
SharePoint conversion child (fixed since, in #2598). Seven
``tests/test_sharepoint_crawler.py`` tests timed out and were written down at
65-83 s each — the seven largest entries in the whole 36 000-entry file, ~490 s
of weight for work that really costs ~8 s. pytest-split's default
``duration_based_chunks`` hands a *contiguous* slice of the suite to each
shard, so all 490 s landed in one shard, which then finished 7 minutes early
while the other seven absorbed the difference.

So: a test that did not PASS keeps whatever it was last measured at honestly,
and a broken run can no longer poison the balancer.

The same pass prunes. ``--store-durations`` merges into whatever is already on
disk and never removes anything, so entries for deleted and renamed tests
accumulate forever (25 705 -> 36 896 in three refreshes, 0 removed, 3.1 MB).
Rebuilding from the measured set drops them.

``--min-measured`` is the seatbelt: if the run died early, we merge without
pruning rather than committing a file that has forgotten most of the suite.

``--measured``/``--cache-dir`` repeat because the regeneration mirrors
``ci.yml``: one pass for ``tests/ connectors/`` without ``tests/db_pg``, one
for ``tests/db_pg`` alone, exactly as the ``test-shard`` and ``test-pg``
matrices run them. Measuring them in a single session would leave a pgserver
competing for the runner's two vCPUs during ~35% of the non-db_pg tests, whose
shards never see one — noise that pytest-split's contiguous chunks concentrate
rather than average out. The union of the passes is the collected suite, so
pruning is computed across both.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return default


def failed_nodeids(cache_dir: Path) -> set[str]:
    """Exact nodeids of this run's non-passing tests, from pytest's own cache.

    ``.pytest_cache/v/cache/lastfailed`` is written by the cacheprovider plugin
    (on by default) and keyed by nodeid, so no name reconstruction is needed —
    unlike junit XML, whose dotted ``classname`` does not map back cleanly to a
    parametrized nodeid.
    """
    raw = load_json(cache_dir / "v" / "cache" / "lastfailed", {})
    return set(raw) if isinstance(raw, dict) else set()


def merge(
    existing: dict[str, float],
    measured: dict[str, float],
    failed: set[str],
    *,
    prune: bool,
) -> dict[str, float]:
    merged = {k: v for k, v in measured.items() if k not in failed}
    for nodeid in failed:
        # Keep the last honest measurement rather than this run's failure cost.
        if nodeid in existing:
            merged[nodeid] = existing[nodeid]
    if not prune:
        for nodeid, value in existing.items():
            merged.setdefault(nodeid, value)
        return merged

    # A module that failed to IMPORT contributes no nodeids at all, so pruning
    # would silently forget every timing in it. pytest records a collection
    # error under the bare file path, which is the signal that the file's
    # absence from `measured` means "did not run", not "no longer exists".
    unimported = {f for f in failed if "::" not in f}
    for nodeid, value in existing.items():
        if nodeid.split("::")[0] in unimported:
            merged.setdefault(nodeid, value)
    return merged


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--measured",
        type=Path,
        action="append",
        required=True,
        help="durations written by a measurement pass (repeatable)",
    )
    parser.add_argument("--into", type=Path, required=True, help="the committed .test_durations")
    parser.add_argument(
        "--cache-dir", type=Path, action="append", default=None, help="pytest cache dir of a pass (repeatable)"
    )
    parser.add_argument(
        "--min-measured",
        type=int,
        default=0,
        help="below this many measured tests the run is treated as truncated: merge, do not prune",
    )
    args = parser.parse_args(argv)

    measured: dict[str, float] = {}
    for path in args.measured:
        one = load_json(path, None)
        if not isinstance(one, dict) or not one:
            print(f"::error::no usable durations at {path} — refusing to rewrite {args.into}")
            return 1
        measured.update(one)

    existing = load_json(args.into, {})
    if not isinstance(existing, dict):
        existing = {}
    failed: set[str] = set()
    for cache_dir in args.cache_dir or [Path(".pytest_cache")]:
        failed |= failed_nodeids(cache_dir)

    prune = len(measured) >= args.min_measured
    merged = merge(existing, measured, failed, prune=prune)

    args.into.write_text(json.dumps(merged, sort_keys=True, indent=4) + "\n")

    dropped = len(existing) - len(set(existing) & set(merged))
    print(
        f"measured {len(measured)} tests, held back {len(failed & set(measured))} that did not pass, "
        f"{'pruned' if prune else 'kept'} {dropped} stale entr{'y' if dropped == 1 else 'ies'} "
        f"-> {len(merged)} total"
    )
    if not prune:
        print(f"::warning::only {len(measured)} tests measured (< {args.min_measured}) — merged without pruning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
