from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import yaml

BACKLOG = Path(__file__).resolve().parent.parent / ".github" / "backlog"

SEVERITIES = {"error", "warning"}
CHECKS = {"lint", "review"}
COLOR = re.compile(r"[0-9a-fA-F]{6}")


def _load(name: str) -> dict:
    data = yaml.safe_load((BACKLOG / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{name} must be a YAML mapping"
    return data


def _all_rules(rules: dict) -> list[dict]:
    collected = list(rules["common"])
    for kind in rules["kinds"].values():
        collected.extend(kind["rules"])
    return collected


def test_rules_are_well_formed() -> None:
    rules = _load("rules.yml")
    all_rules = _all_rules(rules)
    problems: list[str] = []

    duplicates = [i for i, n in Counter(r.get("id") for r in all_rules).items() if n > 1]
    if duplicates:
        problems.append(f"duplicate rule ids: {duplicates}")

    for rule in all_rules:
        rid = rule.get("id", "<missing id>")
        if not rule.get("rule"):
            problems.append(f"{rid}: no rule text")
        if rule.get("severity") not in SEVERITIES:
            problems.append(f"{rid}: severity {rule.get('severity')!r} not in {sorted(SEVERITIES)}")
        if rule.get("check") not in CHECKS:
            problems.append(f"{rid}: check {rule.get('check')!r} not in {sorted(CHECKS)}")
        if "pattern" in rule:
            try:
                re.compile(rule["pattern"], re.MULTILINE)
            except re.error as exc:
                problems.append(f"{rid}: pattern does not compile: {exc}")

    assert not problems, "rules.yml:\n" + "\n".join(problems)


def test_labels_are_well_formed() -> None:
    labels = _load("labels.yml")["labels"]
    problems: list[str] = []

    duplicates = [n for n, c in Counter(lb.get("name") for lb in labels).items() if c > 1]
    if duplicates:
        problems.append(f"duplicate label names: {duplicates}")

    for label in labels:
        name = label.get("name") or "<missing name>"
        if not label.get("name"):
            problems.append(f"{name}: no name")
        if not label.get("description"):
            problems.append(f"{name}: no description")
        if not COLOR.fullmatch(str(label.get("color", ""))):
            problems.append(f"{name}: color {label.get('color')!r} is not six hex digits without '#'")

    assert not problems, "labels.yml:\n" + "\n".join(problems)
