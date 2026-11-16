"""Score session-analysis facets against a labelled check set. Read-only.

The check set is the sessions a reviewer annotated with a set tag (default
``checkset:facets-v1``) and ``expect-*`` tags:

    expect-verdict:succeeded | failed | correct_refusal
    expect-failure:<failure type> | none
    expect-signal:<organisation signal kind> | none   (repeatable)
    expect-topic:<first 8 characters of a Topic id> | none

By default it scores the facets the instance has stored. With --run it scores a
JSON Lines file instead, one object per conversation with ``source``,
``thread_id``, ``task_succeeded``, ``failure_type``, ``signals`` (a list of
kinds) and optionally ``topic_id``, ``correct_refusal`` and ``cost_usd``.

    python3 scripts/dev/session_facets_checkset_score.py --profile internal
    python3 scripts/dev/session_facets_checkset_score.py --profile internal --run haiku.jsonl --json

The sessions listing looks back at most a year, so a labelled conversation is
found only while it arrived or started within the last year. A run line with no
verdict counts as a verdict disagreement.

Every request is an HTTP GET through the agnes CLI profile. The output holds
session ids and facet values only, never conversation text.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Iterable
from typing import Any

from src.session_analysis.signals import ORGANISATION_KINDS

DEFAULT_SET_TAG = "checkset:facets-v1"
LOOKBACK_MINUTES = 525600
PAGE = 200
FACETS = ("verdict", "correct_refusal", "failure_type", "signals_any", "signals_exact", "topic")


def parse_labels(tags: Iterable[str]) -> dict[str, Any]:
    labels: dict[str, Any] = {"signals": set()}
    for tag in tags:
        key, _, value = tag.partition(":")
        if key == "expect-verdict":
            labels["verdict"] = value
        elif key == "expect-failure":
            labels["failure_type"] = "" if value == "none" else value
        elif key == "expect-signal" and value != "none":
            labels["signals"].add(value)
        elif key == "expect-topic":
            labels["topic"] = None if value == "none" else value
    return labels


def facet_key(session: dict) -> tuple[str, str]:
    return ("chat" if session.get("source") == "chat" else "analyst", session["session_id"])


def labelled_sessions(get: Callable[..., dict], set_tag: str) -> list[dict]:
    rows: dict[str, dict] = {}
    for anchor in ("uploaded", "started"):
        cursor = None
        while True:
            params: dict[str, Any] = {
                "tag": set_tag,
                "since_minutes": LOOKBACK_MINUTES,
                "anchor": anchor,
                "limit": PAGE,
            }
            if cursor:
                params["cursor"] = cursor
            page = get("/api/admin/sessions/list", **params)
            for row in page.get("rows") or []:
                rows.setdefault(row["session_file"], row)
            cursor = page.get("next_cursor")
            if not cursor:
                break
    return list(rows.values())


def stored_facets(get: Callable[..., dict], keys: Iterable[tuple[str, str]]) -> dict[tuple[str, str], dict]:
    found: dict[tuple[str, str], dict] = {}
    for source, thread_id in keys:
        page = get("/api/admin/session-analysis/facets", source=source, thread_id=thread_id, limit=1)
        for row in page.get("rows") or []:
            found[(row["source"], row["thread_id"])] = {
                "task_succeeded": row.get("task_succeeded"),
                "failure_type": row.get("failure_type") or "",
                "signals": [signal.get("kind") for signal in row.get("knowledge_signals") or []],
                "topic_id": row.get("topic_id"),
                "has_topic": True,
                "correct_refusal": row.get("correct_refusal"),
            }
    return found


def run_facets(path: str) -> dict[tuple[str, str], dict]:
    found: dict[tuple[str, str], dict] = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            row = json.loads(line)
            row["failure_type"] = row.get("failure_type") or ""
            row["has_topic"] = "topic_id" in row
            found[(row["source"], row["thread_id"])] = row
    return found


def _tally(scores: dict[str, list[int]], facet: str, hit: bool) -> None:
    scores.setdefault(facet, [0, 0])
    scores[facet][0] += int(hit)
    scores[facet][1] += 1


def score(cases: list[tuple[str, dict, dict | None]]) -> dict[str, Any]:
    scores: dict[str, list[int]] = {}
    misses: dict[str, list[str]] = {facet: [] for facet in FACETS}
    missing: list[str] = []
    costs: list[float] = []
    for case_id, expected, got in cases:
        if got is None:
            missing.append(case_id)
            continue
        if isinstance(got.get("cost_usd"), int | float):
            costs.append(float(got["cost_usd"]))
        checks: dict[str, bool] = {}
        expected_success = expected.get("verdict") == "succeeded"
        if "verdict" in expected:
            checks["verdict"] = (
                got.get("task_succeeded") is not None and bool(got["task_succeeded"]) == expected_success
            )
        if "verdict" in expected and got.get("correct_refusal") is not None:
            checks["correct_refusal"] = bool(got["correct_refusal"]) == (expected["verdict"] == "correct_refusal")
        if not expected_success and "failure_type" in expected:
            checks["failure_type"] = (
                got.get("task_succeeded") is False and got.get("failure_type", "") == expected["failure_type"]
            )
        if got.get("signals") is not None:
            kinds = {kind for kind in got["signals"] if kind in ORGANISATION_KINDS}
            checks["signals_any"] = bool(kinds) == bool(expected["signals"])
            checks["signals_exact"] = kinds == expected["signals"]
        if got.get("has_topic") and "topic" in expected:
            topic_id = got.get("topic_id")
            checks["topic"] = (
                (topic_id or None) is None
                if expected["topic"] is None
                else (bool(topic_id) and str(topic_id).startswith(expected["topic"]))
            )
        for facet, hit in checks.items():
            _tally(scores, facet, hit)
            if not hit:
                misses[facet].append(case_id)
    return {
        "cases": len(cases),
        "scored": len(cases) - len(missing),
        "missing": missing,
        "agreement": {
            facet: {"agree": hit, "of": n, "rate": round(hit / n, 3) if n else None}
            for facet, (hit, n) in scores.items()
        },
        "disagreements": {facet: ids for facet, ids in misses.items() if ids},
        "cost_usd": {
            "total": round(sum(costs), 6),
            "per_conversation": round(sum(costs) / len(costs), 6),
        }
        if costs
        else None,
    }


def render(result: dict[str, Any], label: str) -> str:
    lines = [f"Check set score — {label}: {result['scored']} of {result['cases']} conversations scored"]
    for facet in FACETS:
        entry = result["agreement"].get(facet)
        if entry:
            lines.append(f"  {facet:<16} {entry['agree']:>3}/{entry['of']:<3} {entry['rate']:.0%}")
    if result["cost_usd"]:
        lines.append(f"  cost             ${result['cost_usd']['per_conversation']:.4f} per conversation")
    if result["missing"]:
        lines.append(f"  not in the run:  {', '.join(result['missing'])}")
    for facet, ids in result["disagreements"].items():
        lines.append(f"  {facet} disagrees: {', '.join(ids)}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", required=True, help="agnes CLI profile of the instance holding the check set.")
    parser.add_argument(
        "--set-tag", default=DEFAULT_SET_TAG, help=f"Tag naming the check set (default {DEFAULT_SET_TAG})."
    )
    parser.add_argument("--run", default=None, help="JSON Lines facet run to score instead of the stored facets.")
    parser.add_argument("--json", action="store_true", help="Print the result as JSON.")
    args = parser.parse_args()

    os.environ["AGNES_PROFILE"] = args.profile
    from cli.client import api_get

    def get(path: str, **params: Any) -> dict:
        response = api_get(path, params=params, timeout=120.0)
        response.raise_for_status()
        return response.json()

    sessions = labelled_sessions(get, args.set_tag)
    if not sessions:
        print(f"no sessions carry the tag {args.set_tag}", file=sys.stderr)
        return 1
    labelled = [(session, parse_labels((session.get("annotation") or {}).get("tags") or [])) for session in sessions]
    keys = [facet_key(session) for session, _ in labelled]
    facets = run_facets(args.run) if args.run else stored_facets(get, keys)
    cases = [
        (session["session_id"], labels, facets.get(key)) for (session, labels), key in zip(labelled, keys, strict=True)
    ]
    result = score(cases)
    result["source"] = args.run or "stored facets"
    print(json.dumps(result, indent=1) if args.json else render(result, result["source"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
