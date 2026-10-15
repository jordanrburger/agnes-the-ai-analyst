from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import yaml

from scripts.backlog.sync_labels import load_label_specs

BACKLOG = Path(__file__).resolve().parent.parent / ".github" / "backlog"

SEVERITIES = {"error", "warning"}
CHECKS = {"lint", "review"}
COLOR = re.compile(r"[0-9a-fA-F]{6}")
LABELS_PREDATING_PATTERNS = {"feedback-jun26", "feedback-jul24", "feedback-sep26"}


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

    kinds = rules["kinds"]
    sections = {s.casefold() for kind in kinds.values() for s in kind.get("required_sections", [])}
    for canonical, aliases in rules["definitions"]["section_aliases"].items():
        if canonical.casefold() not in sections:
            problems.append(f"section alias target {canonical!r} is no kind's required section")
        if not aliases or not all(isinstance(a, str) and a.strip() for a in aliases):
            problems.append(f"section {canonical!r}: aliases must be a non-empty list of names")

    resolution = rules["definitions"].get("kind_resolution") or []
    if not resolution:
        problems.append("definitions.kind_resolution is missing or empty")
    for step in resolution:
        if step.get("kind") not in {*kinds, "from-issue-type"} or not step.get("when"):
            problems.append(f"kind_resolution step {step!r} needs a known kind and a 'when'")

    for kind_name, kind in kinds.items():
        unknown = [k for k in kind.get("inherits", []) if k not in kinds]
        if unknown:
            problems.append(f"{kind_name}: inherits unknown kinds {unknown}")

    assert not problems, "rules.yml:\n" + "\n".join(problems)


def test_labels_are_well_formed() -> None:
    data = _load("labels.yml")
    labels = data["labels"]
    problems: list[str] = []

    prefixes = [p.get("prefix") for p in data.get("prefixes", [])]
    for entry in data.get("prefixes", []):
        if not entry.get("prefix") or not entry.get("description"):
            problems.append(f"prefix {entry!r} needs a prefix and a description")
    duplicate_prefixes = [p for p, c in Counter(prefixes).items() if c > 1]
    if duplicate_prefixes:
        problems.append(f"duplicate prefixes: {duplicate_prefixes}")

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
        paths = label.get("paths")
        if name.startswith("area:") and not (paths and all(isinstance(p, str) and p for p in paths)):
            problems.append(f"{name}: an area label needs a non-empty list of paths")

    assert not problems, "labels.yml:\n" + "\n".join(problems)


def test_every_label_family_the_rules_require_is_allowed() -> None:
    labels = _load("labels.yml")
    listed = {label["name"] for label in labels["labels"]}
    prefixes = [entry["prefix"] for entry in labels.get("prefixes", [])]
    closed = [entry["family"] for entry in labels.get("closed_families", [])]
    rules_text = (BACKLOG / "rules.yml").read_text(encoding="utf-8")
    families = sorted(set(re.findall(r"\b([a-z]+:)\*(?!\*)", rules_text)))
    assert families, "rules.yml names no label families like feature:*"
    empty_closed = [family for family in closed if not any(name.startswith(family) for name in listed)]
    assert not empty_closed, f"closed families with no listed label: {empty_closed}"
    blocked = [
        family
        for family in families
        if family not in closed and not any(family.startswith(prefix) for prefix in prefixes)
    ]
    assert not blocked, (
        f"rules require these open label families but no prefix covers them: {blocked}; "
        "add a prefix, or list the family under closed_families if every member is listed"
    )


def test_listed_labels_pass_the_prefix_patterns_and_exemptions_only_shrink() -> None:
    load_label_specs(BACKLOG / "labels.yml")
    exempt = {name for entry in _load("labels.yml")["prefixes"] for name in entry.get("predates_pattern", [])}
    assert exempt <= LABELS_PREDATING_PATTERNS, (
        f"new exemptions from a prefix pattern: {sorted(exempt - LABELS_PREDATING_PATTERNS)}"
    )
