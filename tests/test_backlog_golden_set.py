"""Structural guard for the backlog golden set in tests/backlog/golden/.

The golden set is hand-graded data that the issue lint and the checker are
evaluated against, so a malformed case would silently skew both. This checks
the shape only; it does not read rules.yml and does not judge the grades.
Copied issue bodies must not carry contact data or capability links; such
text is replaced with [redacted] when a case is added.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

GOLDEN_DIR = Path(__file__).resolve().parent / "backlog" / "golden"
REQUIRED_KEYS = {
    "issue": int,
    "rules_version": str,
    "title": str,
    "body": str,
    "kind": (str, type(None)),
    "issue_type": (str, type(None)),
    "labels": list,
    "has_parent": bool,
    "sub_issue_count": int,
    "expected": dict,
    "reasons": dict,
}
VERDICTS = {"pass", "fail", "n/a"}
RULE_ID = re.compile(r"^[A-Z]\d+-[a-z0-9-]+$")
SENSITIVE = {
    "email address": re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", re.I),
    "artifact share link": re.compile(r"https?://artifacts\.[\w.-]+/p/[\w-]+"),
}


def _cases() -> list[Path]:
    files = sorted(GOLDEN_DIR.glob("*.json"))
    assert files, f"no golden cases in {GOLDEN_DIR}"
    return files


def test_every_golden_case_is_well_formed() -> None:
    problems: list[str] = []
    for path in _cases():
        try:
            case = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            problems.append(f"{path.name}: not valid JSON ({exc})")
            continue
        missing = [key for key in REQUIRED_KEYS if key not in case]
        if missing:
            problems.append(f"{path.name}: missing keys {missing}")
            continue
        for key, kind in REQUIRED_KEYS.items():
            if not isinstance(case[key], kind):
                problems.append(f"{path.name}: {key} has type {type(case[key]).__name__}")
        if path.stem != str(case["issue"]):
            problems.append(f"{path.name}: file name does not match issue {case['issue']}")
        if not case["title"].strip() or not case["expected"]:
            problems.append(f"{path.name}: empty title or no expected verdicts")
        for rule, verdict in case["expected"].items():
            if not RULE_ID.match(rule):
                problems.append(f"{path.name}: {rule!r} is not a rule id like 'C1-title-format'")
            if verdict not in VERDICTS:
                problems.append(f"{path.name}: {rule} has verdict {verdict!r}, expected one of {sorted(VERDICTS)}")
            reason = case["reasons"].get(rule)
            if verdict == "fail" and not (isinstance(reason, str) and reason.strip()):
                problems.append(f"{path.name}: {rule} fails without a reason")
        stray = sorted(set(case["reasons"]) - set(case["expected"]))
        if stray:
            problems.append(f"{path.name}: reasons for ungraded rules {stray}")
    assert not problems, "golden set problems:\n" + "\n".join(problems)


def test_golden_cases_carry_no_contact_data_or_share_links() -> None:
    leaks = [
        f"{path.name}: {label}"
        for path in _cases()
        for label, pattern in SENSITIVE.items()
        if pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert not leaks, "redact these with [redacted]:\n" + "\n".join(leaks)
