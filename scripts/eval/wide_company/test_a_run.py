from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from scripts.eval.checks import CheckRefused
from scripts.eval.lock import load_lock, verify_lock
from scripts.eval.wide_company.scoring import NameIndex, row_key, score_agreement
from scripts.eval.wide_company.test_a import (
    Protocol,
    build_test_a_report,
    check_controls,
    control_answers,
    write_test_a,
)
from scripts.eval.wide_company.world import load_truth


def run_test_a_report(
    lock_path: Path,
    protocol_path: Path,
    graded: Path,
    out: Path,
    build_usd: float | None,
    pilot: bool,
    controls_path: Path | None = None,
) -> dict[str, Any]:
    if build_usd is None and not pilot:
        raise CheckRefused("give --build-usd, what Agnes's graph build cost; the cost reading includes it")
    lock = load_lock(lock_path)
    verify_lock(lock)
    protocol = Protocol.load(protocol_path)
    cases = yaml.safe_load(lock.file("cases").read_text(encoding="utf-8"))
    by_id = {str(c["id"]): c for c in cases}
    names = NameIndex.from_world(load_truth(lock.file("truth"), int(lock.raw["seed"])))
    latest: dict[str, dict[str, Any]] = {}
    for line in graded.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            latest[row_key(row)] = row
    rows = list(latest.values())
    agreement = score_agreement(rows, by_id, names)
    controls = None
    if controls_path is not None:
        planted = [json.loads(line) for line in controls_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        controls = check_controls(rows, planted)
    report = build_test_a_report(
        [r for r in rows if r["arm"] != "J"],
        cases,
        protocol,
        agreement,
        build_usd=build_usd or 0.0,
        pilot=pilot,
        controls=controls,
    )
    path = write_test_a(out, report)
    return {"report": str(path), "reading": report["reading"], "comparison": report["comparison"]}


def write_controls(lock_path: Path, out: Path) -> dict[str, Any]:
    lock = load_lock(lock_path)
    verify_lock(lock)
    cases = yaml.safe_load(lock.file("cases").read_text(encoding="utf-8"))
    rows = control_answers(cases)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    return {"controls": str(out), "planted": len(rows)}
