from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

GOLDEN_DIR = Path(__file__).resolve().parent / "backlog" / "golden"
KINDS = {"bug", "feature", "task", "pattern-parent", "sub-issue", "initiative"}
STATES = {"open", "closed"}
PRIORITIES = {"Urgent", "High", "Medium", "Low"}
EFFORTS = {"High", "Medium", "Low"}


def _is_int(value: object, minimum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_text_list(value: object) -> bool:
    return isinstance(value, list) and all(_is_text(item) for item in value)


def _optional(check: Callable[[object], bool]) -> Callable[[object], bool]:
    return lambda value: value is None or check(value)


def _one_of(allowed: set[str]) -> Callable[[object], bool]:
    return lambda value: value in allowed


SCHEMA: dict[str, tuple[Callable[[object], bool], str]] = {
    "issue": (lambda v: _is_int(v, 1), "a positive issue number"),
    "rules_version": (_is_text, "non-empty text"),
    "title": (_is_text, "non-empty text"),
    "body": (lambda v: isinstance(v, str), "text"),
    "kind": (_optional(_one_of(KINDS)), f"null or one of {sorted(KINDS)}"),
    "issue_type": (_optional(_is_text), "null or text"),
    "inherits": (_optional(_one_of(KINDS)), f"null or one of {sorted(KINDS)}"),
    "state": (_one_of(STATES), f"one of {sorted(STATES)}"),
    "labels": (_is_text_list, "a list of label names"),
    "assignees": (_is_text_list, "a list of logins"),
    "has_parent": (lambda v: isinstance(v, bool), "true or false"),
    "parent": (_optional(lambda v: _is_int(v, 1)), "null or a positive issue number"),
    "sub_issue_count": (lambda v: _is_int(v, 0), "a count of zero or more"),
    "priority": (_optional(_one_of(PRIORITIES)), f"null or one of {sorted(PRIORITIES)}"),
    "effort": (_optional(_one_of(EFFORTS)), f"null or one of {sorted(EFFORTS)}"),
    "missing_sections": (_is_text_list, "a list of section names"),
    "expected": (lambda v: isinstance(v, dict) and bool(v), "a non-empty map of rule id to verdict"),
    "reasons": (lambda v: isinstance(v, dict), "a map of rule id to reason"),
}
VERDICTS = {"pass", "fail", "n/a"}
RULE_ID = re.compile(r"^[A-Z]\d+-[a-z0-9-]+$")
SENSITIVE = {
    "email address": re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", re.IGNORECASE),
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
        missing = [key for key in SCHEMA if key not in case]
        unknown = sorted(set(case) - set(SCHEMA))
        if missing or unknown:
            problems.append(f"{path.name}: missing keys {missing}, unknown keys {unknown}")
            continue
        for key, (is_valid, expected) in SCHEMA.items():
            if not is_valid(case[key]):
                problems.append(f"{path.name}: {key} must be {expected}, got {case[key]!r}")
        if case["has_parent"] != (case["parent"] is not None):
            problems.append(f"{path.name}: has_parent and parent disagree")
        if path.stem != str(case["issue"]):
            problems.append(f"{path.name}: file name does not match issue {case['issue']}")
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


def test_every_golden_case_is_graded_against_the_same_rules_version() -> None:
    versions = {json.loads(path.read_text(encoding="utf-8"))["rules_version"] for path in _cases()}
    assert len(versions) == 1, f"cases are graded against different rules versions: {sorted(versions)}"


def test_golden_cases_carry_no_contact_data_or_share_links() -> None:
    leaks = [
        f"{path.name}: {label}"
        for path in _cases()
        for label, pattern in SENSITIVE.items()
        if pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert not leaks, "redact these with [redacted]:\n" + "\n".join(leaks)
