from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.backlog import lint_issue
from scripts.backlog.lint_issue import (
    Allowlist,
    Feature,
    Issue,
    LintConfigError,
    derive_kind,
    find_section,
    lint,
    load_features,
    load_labels,
    load_rules,
    main,
)

FIXTURES = Path(__file__).parent / "backlog" / "fixtures"
RULES_PATH = FIXTURES / "rules.yml"
LABELS_PATH = FIXTURES / "labels.yml"
RULES = load_rules(RULES_PATH)
ALLOWLIST = load_labels(LABELS_PATH)
CHANGED_FILES = ("scripts/backlog/lint_issue.py", "tests/test_backlog_lint.py")

FOOTER = "---\nFiled via agnes-backlog for @jhvlk-keb · Pattern: `backlog-foundation`"
HEADER = "**Where:** `scripts/backlog/`  **In short:** Lint issues against the rules."
RELATED = '## Related\n- None found; searched "issue lint".'

FEATURE_BODY = f"""{HEADER}

## Why
Every consumer re-implements the rules.

## Acceptance criteria
- AC-1: WHEN given an issue THE SYSTEM SHALL report one result per rule.
- AC-2: IF the rules file is missing THEN THE SYSTEM SHALL fail.

## Feature switch
New rollout switch: `backlog_lint`

## Out of scope
- Writing to GitHub.

## Open questions
- [ ] None.

## Code pointers
- `scripts/backlog/lint_issue.py:10`

{RELATED}

{FOOTER}
"""

BUG_BODY = f"""{HEADER}

## Problem
1. Open the page.

## Cause
`src/db.py:42` drops the value.

## Acceptance criteria
- A regression test covers it.

## Out of scope
- Other pages.

## Code pointers
- `src/db.py:42`

{RELATED}
"""

TASK_BODY = f"""{HEADER}

## Goal
Add the lint.

## Done when
- [ ] The lint runs in CI.

{RELATED}
"""

PATTERN_BODY = f"""{HEADER}

## Pattern
Unbounded regex over user input.

## Reported at
#3036

## Sweep result
Swept main @ 0c31248ae4.

| Site | Verdict | Sub-issue |
|------|---------|-----------|
| `src/a.py:1` | Confirmed | #101 |
| `src/b.py:2` | Likely | covered by #102 |
| `src/c.py:3` | Not affected | bounded input |

## Fix strategy
Use a linear-time matcher.

## Acceptance criteria
- A guard test fails on a new unbounded regex.

{RELATED}
"""

INITIATIVE_BODY = f"""{HEADER}

## Goal
Rebuild memory.

## Success metric
Recall above 0.9.

## Scope
Extraction and retrieval.

## Out of scope
- UI.

{RELATED}
"""

BODIES = {
    "feature": FEATURE_BODY,
    "bug": BUG_BODY,
    "task": TASK_BODY,
    "pattern-parent": PATTERN_BODY,
    "sub-issue": FEATURE_BODY,
    "initiative": INITIATIVE_BODY,
}
TYPES = {"pattern-parent": "Bug", "sub-issue": "Feature", "initiative": "Feature"}

PREFIX_FREE_ALLOWLIST = Allowlist(ALLOWLIST.labels, ())
FEATURES = (
    Feature("memory-rebuild", "active", 3258),
    Feature("old-thing", "done", 1000),
)


def _issue(kind: str, **overrides: Any) -> Issue:
    base = Issue(
        title="Backlog: lint checks issue bodies",
        body=BODIES[kind],
        issue_type=TYPES.get(kind, kind.capitalize()),
        labels=("area:infra", "ready:r1"),
        fields={"Priority": "High", "Effort": "Medium"},
        parent=4145 if kind == "sub-issue" else None,
        sub_issue_count=2 if kind in ("pattern-parent", "initiative") else 0,
        assignees=("owner-login",) if kind == "initiative" else (),
        number=3258 if kind == "initiative" else None,
    )
    if kind == "initiative":
        base = replace(base, labels=("area:infra", "ready:r1", "feature:memory-rebuild"))
    return replace(base, **overrides)


def _verdict(rule_id: str, kind: str, allowlist: Any = None, features: Any = None, **overrides: Any) -> str:
    report = lint(_issue(kind, **overrides), kind, RULES, allowlist, features)
    by_id = {result["id"]: result for result in report["results"]}
    return by_id[rule_id]["verdict"]


def _body(kind: str, old: str, new: str) -> str:
    assert old in BODIES[kind]
    return BODIES[kind].replace(old, new)


CASES: list[tuple[str, str, dict[str, Any], str]] = [
    ("C1-title-format", "feature", {}, "pass"),
    ("C1-title-format", "feature", {"title": "lint is broken"}, "fail"),
    ("C1-title-format", "feature", {"title": "Backlog: " + "x" * 70}, "fail"),
    ("C1-title-format", "feature", {"title": "Backlog: linter"}, "fail"),
    ("C1-title-format", "feature", {"title": "Backlog: one two three four five six seven eight"}, "fail"),
    ("C1-title-format", "feature", {"title": "Backlog: one two three four five six seven"}, "pass"),
    ("C1-title-format", "feature", {"title": "Backlog: lint issues"}, "pass"),
    ("C3-type", "feature", {}, "pass"),
    ("C3-type", "feature", {"issue_type": None}, "fail"),
    ("C3-type", "feature", {"issue_type": "Epic"}, "fail"),
    ("C4-area", "feature", {"allowlist": ALLOWLIST}, "pass"),
    ("C4-area", "feature", {"labels": ("area:infra", "area:data")}, "fail"),
    ("C4-area", "feature", {"allowlist": ALLOWLIST, "labels": ("area:nowhere",)}, "fail"),
    ("C4-area", "feature", {}, "n/a"),
    ("C5-priority", "feature", {}, "pass"),
    ("C5-priority", "feature", {"fields": {"Effort": "Low"}}, "fail"),
    ("C6-effort", "feature", {}, "pass"),
    ("C6-effort", "feature", {"fields": {"Priority": "High"}}, "fail"),
    ("C7-readiness", "feature", {}, "pass"),
    ("C7-readiness", "feature", {"labels": ("area:infra",)}, "fail"),
    ("C7-readiness", "feature", {"labels": ("area:infra", "ready:r1", "ready:r2")}, "fail"),
    ("C7-readiness", "feature", {"title": "broken"}, "fail"),
    (
        "C7-readiness",
        "feature",
        {"labels": ("area:infra", "ready:r2"), "body": _body("feature", "- [ ] None.", "- [ ] JSON or YAML?")},
        "fail",
    ),
    ("C7-readiness", "feature", {"labels": ("area:infra", "ready:r3"), "fields": {"Priority": "High"}}, "fail"),
    ("C8-header-line", "feature", {}, "pass"),
    ("C8-header-line", "feature", {"body": _body("feature", HEADER, "Lint issues.")}, "fail"),
    ("C8-header-line", "feature", {"body": "Some intro.\n\n" + FEATURE_BODY}, "fail"),
    ("C8-header-line", "feature", {"body": "\n" + FEATURE_BODY}, "fail"),
    ("C9-related", "feature", {}, "pass"),
    ("C9-related", "feature", {"body": _body("feature", RELATED, "")}, "fail"),
    ("C12-labels-allowlist", "feature", {"allowlist": ALLOWLIST}, "pass"),
    ("C12-labels-allowlist", "feature", {"allowlist": ALLOWLIST, "labels": ("area:infra", "wontfix")}, "fail"),
    ("C12-labels-allowlist", "feature", {}, "n/a"),
    ("C13-agent-footer", "feature", {}, "pass"),
    ("C13-agent-footer", "feature", {"body": FEATURE_BODY + "\nThanks!\n"}, "fail"),
    ("C13-agent-footer", "task", {}, "n/a"),
    ("C14-ui-acceptance", "feature", {}, "n/a"),
    ("C14-ui-acceptance", "task", {"body": TASK_BODY.replace("`scripts/backlog/`", "`web/src/pages/users.tsx`")}, "pass"),
    (
        "C14-ui-acceptance",
        "task",
        {"body": TASK_BODY.replace("`scripts/backlog/`", "`web/src/pages/users.tsx`").replace("- [ ] The lint runs in CI.", "")},
        "fail",
    ),
    (
        "C14-ui-acceptance",
        "bug",
        {"body": BUG_BODY.replace("`scripts/backlog/`", "`app/web/templates/index.html`").replace("- A regression test covers it.", "")},
        "fail",
    ),
    (
        "C14-ui-acceptance",
        "bug",
        {"body": BUG_BODY.replace("`scripts/backlog/`", "`./web/a.tsx`").replace("- A regression test covers it.", "```\n- x\n```")},
        "fail",
    ),
    (
        "C14-ui-acceptance",
        "bug",
        {"body": BUG_BODY.replace("**In short:** Lint", "**In short:** Fix `web/a.tsx`").replace("- A regression test covers it.", "")},
        "n/a",
    ),
    ("required-sections", "feature", {}, "pass"),
    ("required-sections", "feature", {"body": _body("feature", "## Out of scope", "## Not doing")}, "fail"),
    ("B2-cause", "bug", {}, "pass"),
    ("B2-cause", "bug", {"body": _body("bug", "`src/db.py:42` drops", "Something drops")}, "fail"),
    ("B2-cause", "bug", {"body": _body("bug", "## Cause", "## Mechanism")}, "fail"),
    ("F2-ears", "feature", {}, "pass"),
    ("F2-ears", "feature", {"body": _body("feature", "IF the rules file", "The rules file")}, "fail"),
    ("F5-feature-switch", "feature", {}, "pass"),
    *[
        (
            "F5-feature-switch",
            "feature",
            {"body": _body("feature", "New rollout switch: `backlog_lint`", line)},
            verdict,
        )
        for line, verdict in (
            ("Existing switch: agent_topics", "pass"),
            ("New kill switch: agent_topics", "pass"),
            ("Not needed: refactor", "pass"),
            ("It is gated by some switch", "fail"),
            ("New rollout switch: `backlog_lint`\nExisting switch: agent_topics", "fail"),
        )
    ],
    (
        "F5-feature-switch",
        "feature",
        {"body": _body("feature", "## Feature switch\nNew rollout switch: `backlog_lint`\n\n", "")},
        "n/a",
    ),
    ("F4-feature-label", "feature", {"features": FEATURES, "labels": ("feature:memory-rebuild",)}, "pass"),
    ("F4-feature-label", "feature", {"features": FEATURES, "labels": ("feature:unknown",)}, "fail"),
    ("F4-feature-label", "feature", {"features": FEATURES, "labels": ("feature:old-thing",)}, "fail"),
    ("F4-feature-label", "feature", {"features": FEATURES}, "n/a"),
    ("T1-done-when", "task", {}, "pass"),
    ("T1-done-when", "task", {"body": _body("task", "- [ ] The lint runs in CI.", "The lint runs.")}, "fail"),
    ("P1-sweep-table", "pattern-parent", {}, "pass"),
    ("P1-sweep-table", "pattern-parent", {"body": _body("pattern-parent", "| Verdict |", "| Status |")}, "fail"),
    ("P1-sweep-table", "pattern-parent", {"body": _body("pattern-parent", "Swept main @ 0c31248ae4.", "")}, "fail"),
    ("P2-children", "pattern-parent", {}, "pass"),
    ("P2-children", "pattern-parent", {"body": _body("pattern-parent", "covered by #102", "todo")}, "fail"),
    *[
        (rule_id, "pattern-parent", {"body": _body("pattern-parent", old, new)}, "fail")
        for rule_id in ("P1-sweep-table", "P2-children")
        for old, new in (
            ("|------|---------|-----------|", "|---|"),
            ("| Site | Verdict | Sub-issue |", "| Site | Verdict | Verdict |"),
            ("| Site | Verdict | Sub-issue |", "| Site | | Sub-issue |"),
        )
    ],
    *[
        (
            "T1-done-when",
            "task",
            {"body": _body("task", "- [ ] The lint runs in CI.", f"{marker} [ ] The lint runs.")},
            "pass",
        )
        for marker in ("*", "+", "1.")
    ],
    ("T1-done-when", "task", {"body": _body("task", "- [ ] The lint runs in CI.", "1. The lint runs.")}, "fail"),
    *[
        (
            "C7-readiness",
            "feature",
            {
                "labels": ("area:infra", "ready:r2"),
                "body": _body("feature", "- [ ] None.", f"{marker} [ ] Decide owner"),
            },
            "fail",
        )
        for marker in ("-", "*", "+", "1.")
    ],
    (
        "C7-readiness",
        "feature",
        {"labels": ("area:infra", "ready:r2"), "body": _body("feature", "- [ ] None.", "1. [ ] None.")},
        "pass",
    ),
    ("S1-parent", "sub-issue", {}, "pass"),
    ("S1-parent", "sub-issue", {"parent": None}, "fail"),
    ("S3-area-consistent", "sub-issue", {"allowlist": ALLOWLIST, "changed_files": CHANGED_FILES}, "pass"),
    (
        "S3-area-consistent",
        "sub-issue",
        {"allowlist": ALLOWLIST, "changed_files": ("connectors/keboola/client.py", "src/sync_state.py")},
        "fail",
    ),
    ("S3-area-consistent", "sub-issue", {"allowlist": ALLOWLIST}, "n/a"),
    (
        "S3-area-consistent",
        "sub-issue",
        {"allowlist": ALLOWLIST, "changed_files": ("vendor-notes/unknown.txt",)},
        "n/a",
    ),
    ("S3-area-consistent", "sub-issue", {"changed_files": CHANGED_FILES}, "n/a"),
    ("C1-title-format", "feature", {"title": "[hackathon retro] Backlog: lint checks bodies"}, "pass"),
    ("C1-title-format", "feature", {"title": "[retro] Backlog: one two three four five six seven eight"}, "fail"),
    ("C1-title-format", "feature", {"title": "[retro]Backlog: lint checks bodies"}, "fail"),
    ("C12-labels-allowlist", "feature", {"allowlist": ALLOWLIST, "labels": ("area:infra", "feedback-oct26")}, "pass"),
    (
        "C12-labels-allowlist",
        "feature",
        {"allowlist": ALLOWLIST, "labels": ("area:infra", "feature:agnes-backlog")},
        "pass",
    ),
    (
        "C12-labels-allowlist",
        "feature",
        {"allowlist": PREFIX_FREE_ALLOWLIST, "labels": ("area:infra", "feedback-oct26")},
        "fail",
    ),
    ("B2-cause", "bug", {"body": _body("bug", "## Cause", "##  root CAUSE ")}, "pass"),
    ("T1-done-when", "task", {"body": _body("task", "## Done when", "## Definition of done")}, "pass"),
    ("required-sections", "task", {"body": _body("task", "## Done when", "## Acceptance criteria")}, "pass"),
    ("required-sections", "task", {"body": _body("task", "## Done when", "## Exit criteria")}, "fail"),
    ("C9-related", "feature", {"body": _body("feature", "## Related", "## Related issues")}, "pass"),
    ("I1-registry", "initiative", {"features": FEATURES}, "pass"),
    ("I1-registry", "initiative", {"features": FEATURES, "labels": ("area:infra",)}, "fail"),
    ("I1-registry", "initiative", {}, "n/a"),
    ("I2-assignee", "initiative", {"features": FEATURES}, "pass"),
    ("I2-assignee", "initiative", {"features": FEATURES, "assignees": ()}, "fail"),
    ("I3-children", "initiative", {"features": FEATURES}, "pass"),
    ("I3-children", "initiative", {"features": FEATURES, "sub_issue_count": 0}, "fail"),
]


@pytest.mark.parametrize(("rule_id", "kind", "overrides", "expected"), CASES)
def test_lint_rule_verdict(rule_id: str, kind: str, overrides: dict[str, Any], expected: str) -> None:
    assert _verdict(rule_id, kind, **overrides) == expected


def test_every_lint_rule_has_a_pass_and_a_fail_case() -> None:
    lint_ids = {rule.id for rule in RULES.common if rule.check == "lint"}
    lint_ids |= {rule.id for spec in RULES.kinds.values() for rule in spec.rules if rule.check == "lint"}
    lint_ids.add("required-sections")
    covered = {(rule_id, expected) for rule_id, _, _, expected in CASES}
    missing = sorted(
        f"{rule_id}:{verdict}"
        for rule_id in lint_ids
        for verdict in ("pass", "fail")
        if (rule_id, verdict) not in covered
    )
    assert missing == []


def test_review_rules_are_listed_not_checked() -> None:
    report = lint(_issue("bug"), "bug", RULES)
    review = [result for result in report["results"] if result["id"] in ("C2-title-outcome", "B1-repro")]
    assert [(result["verdict"], result["message"]) for result in review] == [("n/a", "review rule")] * 2


def test_sub_issue_inherits_the_rules_of_its_issue_type() -> None:
    report = lint(_issue("sub-issue", issue_type="Bug", body=BUG_BODY), "sub-issue", RULES)
    ids = [result["id"] for result in report["results"]]
    assert "B2-cause" in ids and "S1-parent" in ids and "F2-ears" not in ids


def test_sub_issue_of_a_type_outside_inherits_gets_no_inherited_rules() -> None:
    report = lint(_issue("sub-issue", issue_type=None, body=TASK_BODY), "sub-issue", RULES)
    ids = {result["id"] for result in report["results"]}
    assert "S1-parent" in ids and not ids & {"B2-cause", "F2-ears", "T1-done-when"}


def test_task_sub_issue_inherits_task_rules() -> None:
    report = lint(_issue("sub-issue", issue_type="Task", body=TASK_BODY), "sub-issue", RULES)
    by_id = {result["id"]: result["verdict"] for result in report["results"]}
    assert (by_id["T1-done-when"], by_id["required-sections"], by_id["S1-parent"]) == ("pass", "pass", "pass")


@pytest.mark.parametrize(
    ("own", "expected"), [(frozenset(), "the checklist"), (frozenset({"acceptance criteria"}), None)]
)
def test_own_required_section_wins_over_alias(own: frozenset[str], expected: str | None) -> None:
    sections = {"acceptance criteria": "the checklist"}
    assert find_section(sections, "Done when", RULES.section_aliases, own) == expected


@pytest.mark.parametrize(
    ("overrides", "features", "expected"),
    [
        ({}, None, "feature"),
        ({"issue_type": None}, None, None),
        ({"parent": 4145}, None, "sub-issue"),
        ({"sub_issue_count": 3, "body": PATTERN_BODY}, None, "pattern-parent"),
        ({"sub_issue_count": 3}, None, "initiative"),
        ({"sub_issue_count": 3, "parent": 4145}, None, "initiative"),
        ({"sub_issue_count": 3, "body": PATTERN_BODY, "parent": 4145}, None, "pattern-parent"),
        ({"number": 3258}, FEATURES, "initiative"),
        ({"number": 3258}, None, "feature"),
    ],
)
def test_derive_kind(overrides: dict[str, Any], features: Any, expected: str | None) -> None:
    assert derive_kind(_issue("feature", **overrides), RULES, features) == expected


def test_kind_resolution_order_comes_from_the_rules_file(tmp_path: Path) -> None:
    data = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
    resolution = data["definitions"]["kind_resolution"]
    resolution.insert(0, resolution.pop(next(i for i, entry in enumerate(resolution) if entry["kind"] == "sub-issue")))
    reordered = load_rules(_write(tmp_path, "rules.yml", yaml.safe_dump(data)))
    issue = _issue("feature", parent=4145, sub_issue_count=3)
    assert (derive_kind(issue, RULES, None), derive_kind(issue, reordered, None)) == ("initiative", "sub-issue")


def test_features_file_format_of_the_registry(tmp_path: Path) -> None:
    features = load_features(
        _write(
            tmp_path,
            "features.yml",
            "features:\n  - slug: memory-rebuild\n    title: Rebuild memory\n    area: memory\n    epic: 3258\n"
            + "    status: active\n    goal: Memory items are delivered.\n"
            + "  - slug: x402\n    title: Wallet\n    area: agents\n    epic: null\n"
            + "    status: null\n    goal: A paid purchase works.\n",
        )
    )
    assert features == (Feature("memory-rebuild", "active", 3258), Feature("x402", None, None))
    assert _verdict("I1-registry", "initiative", features=features) == "pass"
    assert _verdict("I1-registry", "initiative", features=features, number=None, labels=("feature:x402",)) == "fail"


def test_unknown_kind_runs_common_rules_only() -> None:
    report = lint(_issue("feature", issue_type=None), None, RULES)
    by_id = {result["id"]: result for result in report["results"]}
    assert report["kind"] is None
    assert by_id["required-sections"]["verdict"] == "n/a"
    assert by_id["C3-type"]["verdict"] == "fail"
    assert not any(rule_id.startswith(("F", "B", "T", "P", "S", "I")) for rule_id in by_id)


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _file_args(
    tmp_path: Path, body: str, *extra: str, fields: tuple[str, ...] = ("Priority=High", "Effort=Medium")
) -> list[str]:
    return [
        "--rules",
        str(RULES_PATH),
        "--title",
        "Backlog: lint checks issue bodies",
        "--body-file",
        str(_write(tmp_path, "body.md", body)),
        "--kind",
        "feature",
        "--labels",
        "area:infra,ready:r1",
        *[arg for field in fields for arg in ("--field", field)],
        *extra,
    ]


def test_cli_passing_issue_exits_zero_with_json_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(_file_args(tmp_path, FEATURE_BODY, "--allowed-labels", str(LABELS_PATH)))
    report = json.loads(capsys.readouterr().out)
    assert code == 0
    assert set(report) == {"kind", "results", "errors", "warnings"}
    assert report["kind"] == "feature" and report["errors"] == 0 and report["warnings"] == 0
    assert all(set(result) == {"id", "severity", "verdict", "message"} for result in report["results"])
    assert {result["verdict"] for result in report["results"]} <= {"pass", "fail", "n/a"}


def test_cli_failing_error_rule_exits_one(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(_file_args(tmp_path, FEATURE_BODY.replace(RELATED, "")))
    report = json.loads(capsys.readouterr().out)
    assert code == 1
    assert report["errors"] >= 1


def test_cli_failing_warning_only_exits_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(_file_args(tmp_path, FEATURE_BODY, fields=("Priority=High",)))
    report = json.loads(capsys.readouterr().out)
    assert (code, report["errors"], report["warnings"]) == (0, 0, 1)


def test_cli_title_file_drops_one_trailing_newline(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    title = "Backlog: issue linter verifies titles, descriptions, labels, readinesses"
    assert len(title) == 72
    title_file = _write(tmp_path, "title.txt", title + "\n")
    argv = _file_args(tmp_path, FEATURE_BODY)
    argv[argv.index("--title") : argv.index("--title") + 2] = ["--title-file", str(title_file)]
    code = main(argv)
    report = json.loads(capsys.readouterr().out)
    c1 = next(result for result in report["results"] if result["id"] == "C1-title-format")
    assert (code, c1["verdict"]) == (0, "pass")


def test_cli_unreadable_title_file_exits_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = _file_args(tmp_path, FEATURE_BODY)
    argv[argv.index("--title") : argv.index("--title") + 2] = ["--title-file", str(tmp_path / "absent.txt")]
    with pytest.raises(SystemExit) as excinfo:
        main(argv)
    assert excinfo.value.code == 2
    assert "--title-file cannot be read" in capsys.readouterr().err


RESOLUTION = "definitions: {kind_resolution: [{kind: from-issue-type}]}\n"
MINIMAL_TAIL = "kinds: {bug: {rules: []}}\nreadiness: {r0: a, r1: b, r2: c, r3: d}\n" + RESOLUTION


def test_load_rules_ignores_unknown_top_level_keys_and_accepts_single_inherits(tmp_path: Path) -> None:
    rules = _write(
        tmp_path,
        "rules.yml",
        "extra: {note: free text}\ncommon: []\nkinds:\n  bug: {rules: []}\n  sub-issue: {inherits: bug, rules: []}\n"
        + "readiness: {r0: a, r1: b, r2: c, r3: d}\n"
        + RESOLUTION,
    )
    assert load_rules(rules).kinds["sub-issue"].inherits == ("bug",)


@pytest.mark.parametrize(
    ("rules_text", "message"),
    [
        (None, "rules file not found"),
        ("common: [unclosed", "not valid YAML"),
        ("- just a list", "must be a mapping"),
        (
            "common:\n  - {id: X1-new, severity: error, check: lint, rule: r}\n" + MINIMAL_TAIL,
            "no check for that id",
        ),
        (
            "common:\n  - {id: C1-title-format, severity: error, check: lint, pattern: '(', rule: r}\n" + MINIMAL_TAIL,
            "invalid pattern",
        ),
        (
            "common:\n  - {id: C1-title-format, severity: error, check: lint, pattern: 3, rule: r}\n" + MINIMAL_TAIL,
            "pattern must be a string, got int",
        ),
        (
            "common:\n  - {id: C1-title-format, severity: error, check: lint, pattern: x, min_words: 0, rule: r}\n"
            + MINIMAL_TAIL,
            "min_words must be a positive integer",
        ),
        (
            "common:\n  - {id: C1-title-format, severity: error, check: lint, pattern: x, min_words: 5, max_words: 2,"
            + " rule: r}\n"
            + MINIMAL_TAIL,
            "min_words is larger than max_words",
        ),
        (
            "common:\n  - {id: C1-title-format, severity: error, check: lint, pattern: x, optional: maybe, rule: r}\n"
            + MINIMAL_TAIL,
            "optional must be true or false",
        ),
        (
            "common: []\nkinds: {sub-issue: {inherits: [bug], rules: []}}\nreadiness: {r0: a, r1: b, r2: c, r3: d}\n",
            "unknown kind",
        ),
        ("common: []\nkinds: {bug: {rules: []}}\nreadiness: {r0: a, r1: b, r2: c, r3: d}\n", "kind_resolution"),
        (
            "common: []\nkinds: {bug: {rules: []}}\nreadiness: {r0: a, r1: b, r2: c, r3: d}\n"
            + "definitions: {kind_resolution: [{kind: epic}]}\n",
            "no resolver for kind 'epic'",
        ),
        (
            "common: []\nkinds: {bug: {rules: []}}\nreadiness: {r0: a, r1: b, r2: c, r3: d}\n"
            + "definitions: {kind_resolution: [{kind: from-issue-type}], section_aliases: {Cause: Root cause}}\n",
            "section_aliases",
        ),
    ],
)
def test_cli_invalid_rules_file_exits_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], rules_text: str | None, message: str
) -> None:
    rules = tmp_path / "rules.yml"
    if rules_text is not None:
        rules.write_text(rules_text, encoding="utf-8")
    args = _file_args(tmp_path, FEATURE_BODY)
    args[args.index("--rules") + 1] = str(rules)
    assert main(args) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and message in captured.err


def test_load_rules_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(LintConfigError, match="not found"):
        load_rules(tmp_path / "absent.yml")


@pytest.mark.parametrize(
    "argv",
    [
        ["--title", "Backlog: x y", "--kind", "feature"],
        ["--issue", "1", "--kind", "bug"],
        ["--issue", "1", "--repo", "not-a-repo"],
        ["--title", "Backlog: x y", "--title-file", str(RULES_PATH), "--body-file", str(RULES_PATH), "--kind", "bug"],
        ["--issue", "1", "--title-file", str(RULES_PATH)],
    ],
)
def test_cli_usage_errors_exit_two(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--rules", str(RULES_PATH), *argv])
    assert excinfo.value.code == 2


def _graphql_node() -> dict[str, Any]:
    return {
        "number": 4149,
        "title": "Backlog: issue lint against rules.yml",
        "body": FEATURE_BODY,
        "issueType": {"name": "Feature"},
        "parent": {"number": 4145},
        "subIssuesSummary": {"total": 0},
        "assignees": {"nodes": []},
        "labels": {"nodes": [{"name": "area:infra"}, {"name": "ready:r1"}]},
        "closedByPullRequestsReferences": {
            "nodes": [{"number": 4157, "files": {"nodes": [{"path": path} for path in CHANGED_FILES]}}]
        },
        "issueFieldValues": {
            "nodes": [
                {"__typename": "IssueFieldSingleSelectValue", "name": "High", "field": {"name": "Priority"}},
                {"__typename": "IssueFieldSingleSelectValue", "name": "Medium", "field": {"name": "Effort"}},
            ]
        },
    }


def test_cli_issue_fetches_with_gh_and_derives_kind(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        payload = {"data": {"repository": {"issue": _graphql_node()}}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(lint_issue.subprocess, "run", fake_run)
    code = main(
        [
            "--rules",
            str(RULES_PATH),
            "--allowed-labels",
            str(LABELS_PATH),
            "--issue",
            "4149",
            "--repo",
            "keboola/agnes-the-ai-analyst",
        ]
    )
    report = json.loads(capsys.readouterr().out)
    by_id = {result["id"]: result["verdict"] for result in report["results"]}
    assert code == 0
    assert report["kind"] == "sub-issue"
    assert by_id["S3-area-consistent"] == "pass"
    assert calls[0][:3] == ["gh", "api", "graphql"]
    assert "owner=keboola" in calls[0] and "number=4149" in calls[0]


def test_cli_gh_failure_exits_two(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="HTTP 401: Bad credentials")

    monkeypatch.setattr(lint_issue.subprocess, "run", fake_run)
    assert main(["--rules", str(RULES_PATH), "--issue", "4149", "--repo", "keboola/agnes-the-ai-analyst"]) == 2
    assert "Bad credentials" in capsys.readouterr().err
