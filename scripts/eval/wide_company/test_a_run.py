from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from scripts.eval.checks import CheckRefused
from scripts.eval.lock import load_lock, verify_lock
from scripts.eval.wide_company.layer import lock_cases
from scripts.eval.wide_company.scoring import NameIndex, row_key, score_agreement
from scripts.eval.wide_company.test_a import (
    CONTROL_ARM,
    Protocol,
    build_test_a_report,
    check_controls,
    control_answers,
    write_test_a,
)
from scripts.eval.wide_company.test_a_world import load_test_a
from scripts.eval.wide_company.world import load_truth


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _latest(path: Path) -> list[dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in _jsonl(path):
        latest[row_key(row)] = row
    return list(latest.values())


def _merged_agreement(parts: Sequence[dict[str, Any]]) -> dict[str, Any]:
    checked = sum(int(p["checked"]) for p in parts)
    agree = sum(int(p["agree"]) for p in parts)
    return {
        "checked": checked,
        "agree": agree,
        "share": round(agree / checked, 4) if checked else None,
        "repeatability_only": bool(parts) and all(p["repeatability_only"] for p in parts),
    }


def run_test_a_report(
    lock_paths: Sequence[Path],
    protocol_path: Path,
    graded: Sequence[Path],
    out: Path,
    build_usd: float | None,
    pilot: bool,
    controls_paths: Sequence[Path] = (),
    test_a_lock: Path | None = None,
) -> dict[str, Any]:
    if build_usd is None and not pilot:
        raise CheckRefused("give --build-usd, what Agnes's graph build cost; the cost reading includes it")
    if len(lock_paths) != len(graded):
        raise CheckRefused(f"give one --graded per --lock, in the same order; got {len(lock_paths)} and {len(graded)}")
    protocol = Protocol.load(protocol_path)
    chosen: set[str] | None = None
    if test_a_lock is not None:
        test_a, worlds = load_test_a(test_a_lock)
        pinned = {w.path for w in worlds}
        given = [p.resolve() for p in lock_paths]
        unpinned = [str(p) for p in given if p not in pinned]
        if unpinned:
            raise CheckRefused(f"{test_a_lock.name} doesn't pin {', '.join(unpinned)}")
        if len(set(given)) != len(given) or set(given) != pinned:
            raise CheckRefused(f"{test_a_lock.name} pins {len(pinned)} worlds; give each one --lock, once")
        chosen = set(test_a.raw["cases"]["headline"]) | set(test_a.raw["cases"]["guard"])
    cases: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    agreements = []
    for lock_path, graded_path in zip(lock_paths, graded, strict=True):
        lock = load_lock(lock_path)
        verify_lock(lock)
        own = lock_cases(lock)
        names = NameIndex.from_world(load_truth(lock.file("truth"), int(lock.raw["seed"])))
        own_rows = _latest(graded_path)
        if chosen is not None:
            own = [c for c in own if str(c["id"]) in chosen]
            own_rows = [r for r in own_rows if str(r["case_id"]) in chosen or r["arm"] == CONTROL_ARM]
        by_id = {str(c["id"]): c for c in own}
        agreements.append(score_agreement([r for r in own_rows if str(r["case_id"]) in by_id], by_id, names))
        cases += own
        rows += own_rows
    controls = None
    if controls_paths:
        controls = check_controls(rows, [c for path in controls_paths for c in _jsonl(path)])
    report = build_test_a_report(
        [r for r in rows if r["arm"] != CONTROL_ARM],
        cases,
        protocol,
        _merged_agreement(agreements),
        build_usd=build_usd or 0.0,
        pilot=pilot,
        controls=controls,
    )
    path = write_test_a(out, report)
    return {"report": str(path), "reading": report["reading"], "comparison": report["comparison"]}


def write_controls(lock_path: Path, out: Path) -> dict[str, Any]:
    lock = load_lock(lock_path)
    verify_lock(lock)
    rows = control_answers(lock_cases(lock))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    return {"controls": str(out), "planted": len(rows)}
