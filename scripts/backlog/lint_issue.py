from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

EXIT_OK = 0
EXIT_ERROR_RULE_FAILED = 1
EXIT_USAGE = 2

PASS = "pass"
FAIL = "fail"
NOT_APPLICABLE = "n/a"

SEVERITIES = ("error", "warning")
CHECKS = ("lint", "review")
KINDS = ("bug", "feature", "task", "pattern-parent", "sub-issue", "initiative")
TYPED_KINDS = ("bug", "feature", "task")
READINESS_LEVELS = ("r0", "r1", "r2", "r3")

AREA_PREFIX = "area:"
READY_PREFIX = "ready:"
FEATURE_PREFIX = "feature:"
ACTIVE_FEATURE_STATUS = "active"

REQUIRED_SECTIONS_ID = "required-sections"
RULE_SECTIONS = {
    "B2-cause": "Cause",
    "F2-ears": "Acceptance criteria",
    "F5-feature-switch": "Feature switch",
    "T1-done-when": "Done when",
    "P1-sweep-table": "Sweep result",
    "P2-children": "Sweep result",
}
PATTERN_SECTION = "Pattern"
FROM_ISSUE_TYPE = "from-issue-type"
RULE_FIELDS = {"C5-priority": "Priority", "C6-effort": "Effort"}
R0_RULE_IDS = ("C1-title-format", "C3-type", "C4-area", "C8-header-line")
EFFORT_RULE_ID = "C6-effort"
EFFORT_FIELD = "Effort"
R3_EFFORTS = ("Low", "Medium")
CAUSE_SECTION = "Cause"
OPEN_QUESTIONS_SECTION = "Open questions"
SWEEP_COLUMNS = ("Site", "Verdict", "Sub-issue")
SWEEP_CHILD_VERDICTS = re.compile(r"^(confirmed|likely)\b", re.IGNORECASE)

FOOTER_PATTERN = re.compile(r"^Filed via agnes-backlog for @[A-Za-z0-9][A-Za-z0-9-]* · Pattern: `[\w.-]+`$")
APPLIES_IF_PATTERN = re.compile(r"^body contains '(?P<text>.+)'$")
HEADING_PATTERN = re.compile(r"^##[ \t]+(?P<title>.+?)[ \t]*#*[ \t]*$")
FENCE_PREFIXES = ("```", "~~~")
CAUSE_UNKNOWN_PATTERN = re.compile(r"\bUnknown\b")
TASK_ITEM_MARKER = r"(?:[-*+]|\d+[.)])"
UNCHECKED_ITEM_PATTERN = re.compile(rf"^\s*{TASK_ITEM_MARKER} \[ \] (?P<text>.*)$")
TASK_ITEM_NORMALIZE_PATTERN = re.compile(rf"^(?P<indent>[ \t]*){TASK_ITEM_MARKER}(?= \[[ xX]\] )", re.MULTILINE)
UI_ACCEPTANCE_MESSAGE = (
    "web UI issue (Where line names a web/ or app/web/ path) has no acceptance criteria: "
    "add at least one list item under '## Acceptance criteria' (or '## Done when')"
)
HTML_COMMENT_PATTERN = re.compile(r"<!--.*?-->", re.DOTALL)
IN_SHORT_MARKER = "**In short:**"
NO_OPEN_QUESTION_TEXTS = ("none",)
ISSUE_REFERENCE_PATTERN = re.compile(r"#\d+")
COMMIT_PATTERN = re.compile(r"\b[0-9a-f]{7,40}\b")
TABLE_SEPARATOR_PATTERN = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
GLOB_TOKEN_PATTERN = re.compile(r"\*\*/|\*\*|\*")
REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
FIELD_ARG_PATTERN = re.compile(r"^(?P<name>[^=]+)=(?P<value>.+)$")

ISSUE_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      number
      title
      body
      issueType { name }
      parent { number }
      subIssuesSummary { total }
      assignees(first: 50) { nodes { login } }
      labels(first: 100) { nodes { name } }
      closedByPullRequestsReferences(first: 20) { nodes { number files(first: 100) { nodes { path } } } }
      issueFieldValues(first: 50) {
        nodes {
          __typename
          ... on IssueFieldSingleSelectValue { name field { ...FieldName } }
          ... on IssueFieldTextValue { value field { ...FieldName } }
          ... on IssueFieldNumberValue { value field { ...FieldName } }
          ... on IssueFieldDateValue { value field { ...FieldName } }
          ... on IssueFieldMultiSelectValue { value field { ...FieldName } }
        }
      }
    }
  }
}
fragment FieldName on IssueFields {
  ... on IssueFieldSingleSelect { name }
  ... on IssueFieldText { name }
  ... on IssueFieldNumber { name }
  ... on IssueFieldDate { name }
  ... on IssueFieldMultiSelect { name }
}
"""


class LintConfigError(Exception):
    pass


class GhError(Exception):
    pass


@dataclass(frozen=True)
class Rule:
    id: str
    severity: str
    check: str
    text: str
    params: Mapping[str, Any]


@dataclass(frozen=True)
class KindSpec:
    name: str
    required_sections: tuple[str, ...]
    rules: tuple[Rule, ...]
    inherits: tuple[str, ...]


@dataclass(frozen=True)
class RuleSet:
    common: tuple[Rule, ...]
    kinds: Mapping[str, KindSpec]
    readiness: tuple[str, ...]
    kind_resolution: tuple[str, ...]
    section_aliases: Mapping[str, tuple[str, ...]]


@dataclass(frozen=True)
class LabelEntry:
    name: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class Allowlist:
    labels: Mapping[str, LabelEntry]
    prefixes: tuple[str, ...]

    def allows(self, label: str) -> bool:
        return label in self.labels or label.startswith(self.prefixes)


@dataclass(frozen=True)
class Feature:
    slug: str
    status: str | None
    epic: int | None


@dataclass(frozen=True)
class Issue:
    title: str
    body: str
    issue_type: str | None
    labels: tuple[str, ...]
    fields: Mapping[str, str]
    parent: int | None
    sub_issue_count: int
    assignees: tuple[str, ...]
    number: int | None = None
    changed_files: tuple[str, ...] = ()


@dataclass(frozen=True)
class Context:
    issue: Issue
    kind: str | None
    sections: Mapping[str, str]
    own_sections: frozenset[str]
    allowlist: Allowlist | None
    features: tuple[Feature, ...] | None
    rules: RuleSet


@dataclass(frozen=True)
class Result:
    id: str
    severity: str
    verdict: str
    message: str


Verdict = tuple[str, str]
Checker = Callable[[Rule, Context], Verdict]
PostChecker = Callable[[Rule, Context, Mapping[str, Result]], Verdict]


def parse_sections(body: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    in_fence = False

    def flush() -> None:
        if current is not None and current not in sections:
            sections[current] = "\n".join(lines).strip()

    for line in body.splitlines():
        if line.lstrip().startswith(FENCE_PREFIXES):
            in_fence = not in_fence
        heading = None if in_fence else HEADING_PATTERN.match(line)
        if heading:
            flush()
            current = heading.group("title").strip().casefold()
            lines = []
        elif current is not None:
            lines.append(line)
    flush()
    return sections


def parse_table(content: str) -> tuple[list[str], list[dict[str, str]]] | None:
    lines = content.splitlines()
    for index in range(len(lines) - 1):
        header_line = lines[index].strip()
        if not header_line.startswith("|") or not TABLE_SEPARATOR_PATTERN.match(lines[index + 1].strip()):
            continue
        header = _split_row(header_line)
        if not _valid_table_header(header, _split_row(lines[index + 1].strip())):
            continue
        rows: list[dict[str, str]] = []
        for row_line in lines[index + 2 :]:
            stripped = row_line.strip()
            if not stripped.startswith("|"):
                break
            cells = _split_row(stripped)
            rows.append({column.casefold(): cells[i] if i < len(cells) else "" for i, column in enumerate(header)})
        return header, rows
    return None


def _valid_table_header(header: list[str], delimiter: list[str]) -> bool:
    names = [column.casefold() for column in header]
    return len(delimiter) == len(header) and all(names) and len(set(names)) == len(names)


def _split_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def find_section(
    sections: Mapping[str, str],
    name: str,
    aliases: Mapping[str, tuple[str, ...]],
    own_sections: frozenset[str] = frozenset(),
) -> str | None:
    key = name.strip().casefold()
    if key in sections:
        return sections[key]
    for alias in aliases.get(key, ()):
        alias_key = alias.strip().casefold()
        if alias_key not in own_sections and alias_key in sections:
            return sections[alias_key]
    return None


def _section(ctx: Context, name: str) -> str | None:
    return find_section(ctx.sections, name, ctx.rules.section_aliases, ctx.own_sections)


def _section_name(rule: Rule) -> str:
    return str(rule.params.get("section") or RULE_SECTIONS[rule.id])


def _labels_with_prefix(issue: Issue, prefix: str) -> list[str]:
    return [label for label in issue.labels if label.startswith(prefix)]


def _search(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.MULTILINE) is not None


def _count_matches(pattern: str, text: str) -> int:
    return sum(1 for _ in re.finditer(pattern, text, re.MULTILINE))


def check_title_format(rule: Rule, ctx: Context) -> Verdict:
    title = ctx.issue.title
    problems = []
    max_length = rule.params.get("max_length")
    if max_length is not None and len(title) > max_length:
        problems.append(f"title is {len(title)} characters, the limit is {max_length}")
    pattern = rule.params["pattern"]
    if not _search(pattern, title):
        problems.append(f"title does not match {pattern!r}")
    outcome_words = len(title.partition(": ")[2].split())
    min_words = rule.params.get("min_words")
    max_words = rule.params.get("max_words")
    if min_words is not None and outcome_words < min_words or max_words is not None and outcome_words > max_words:
        problems.append(f"{outcome_words} word(s) after the colon, needs {min_words or 0}-{max_words or 'any'}")
    if problems:
        return FAIL, "; ".join(problems)
    return PASS, "title has the '<Area>: <outcome>' form and fits the length and word limits"


def check_type(rule: Rule, ctx: Context) -> Verdict:
    issue_type = ctx.issue.issue_type
    if not issue_type:
        return FAIL, "issue type is not set"
    if issue_type.casefold() not in TYPED_KINDS:
        allowed = ", ".join(kind.capitalize() for kind in TYPED_KINDS)
        return FAIL, f"issue type {issue_type!r} is not one of {allowed}"
    return PASS, f"issue type is {issue_type}"


def check_area(rule: Rule, ctx: Context) -> Verdict:
    areas = _labels_with_prefix(ctx.issue, AREA_PREFIX)
    if len(areas) != 1:
        found = ", ".join(areas) or "none"
        return FAIL, f"expected exactly one {AREA_PREFIX}* label, found {len(areas)}: {found}"
    if ctx.allowlist is None:
        return NOT_APPLICABLE, f"one area label ({areas[0]}), but no labels.yml was given (--allowed-labels)"
    if areas[0] not in ctx.allowlist.labels:
        return FAIL, f"{areas[0]} is not in labels.yml"
    return PASS, f"area label is {areas[0]}"


def check_field(rule: Rule, ctx: Context) -> Verdict:
    name = str(rule.params.get("field") or RULE_FIELDS[rule.id])
    value = ctx.issue.fields.get(name)
    if not value:
        return FAIL, f"{name} field is not set"
    return PASS, f"{name} is {value}"


def check_header_line(rule: Rule, ctx: Context) -> Verdict:
    if not ctx.issue.body.strip():
        return FAIL, "body is empty"
    if _search(rule.params["pattern"], ctx.issue.body):
        return PASS, "body starts with the Where / In short line"
    return FAIL, "first line of the body is not '**Where:** ...  **In short:** ...'"


def check_section_present(rule: Rule, ctx: Context) -> Verdict:
    name = _section_name(rule)
    content = _section(ctx, name)
    if content is None:
        return FAIL, f"no '## {name}' section"
    if not content:
        return FAIL, f"'## {name}' section is empty"
    return PASS, f"'## {name}' section is present"


def check_labels_allowlist(rule: Rule, ctx: Context) -> Verdict:
    if ctx.allowlist is None:
        return NOT_APPLICABLE, "no labels.yml was given (--allowed-labels)"
    unknown = [label for label in ctx.issue.labels if not ctx.allowlist.allows(label)]
    if unknown:
        return FAIL, "labels neither listed in labels.yml nor under one of its prefixes: " + ", ".join(unknown)
    return PASS, "every label is allowed by labels.yml"


def check_agent_footer(rule: Rule, ctx: Context) -> Verdict:
    marker = _applies_if_text(rule)
    if marker not in ctx.issue.body:
        return NOT_APPLICABLE, f"does not apply: body does not contain {marker!r}"
    last_line = next((line.strip() for line in reversed(ctx.issue.body.splitlines()) if line.strip()), "")
    if FOOTER_PATTERN.match(last_line):
        return PASS, "body ends with the agent footer"
    return FAIL, "last line is not 'Filed via agnes-backlog for @<person> · Pattern: `<slug>`'"


def check_section_pattern(rule: Rule, ctx: Context) -> Verdict:
    name = _section_name(rule)
    content = _section(ctx, name)
    if content is None:
        if rule.params.get("optional"):
            return NOT_APPLICABLE, f"optional '## {name}' section omitted"
        return FAIL, f"no '## {name}' section"
    if _search(rule.params["pattern"], content):
        return PASS, f"'## {name}' matches {rule.params['pattern']!r}"
    return FAIL, f"'## {name}' does not match {rule.params['pattern']!r}"


def check_task_items(rule: Rule, ctx: Context) -> Verdict:
    return check_section_min_matches(rule, ctx, normalize_task_items)


def normalize_task_items(content: str) -> str:
    return TASK_ITEM_NORMALIZE_PATTERN.sub(r"\g<indent>-", content)


def check_section_min_matches(rule: Rule, ctx: Context, normalize: Callable[[str], str] | None = None) -> Verdict:
    name = _section_name(rule)
    content = _section(ctx, name)
    if content is None:
        return FAIL, f"no '## {name}' section"
    if normalize is not None:
        content = normalize(content)
    wanted = int(rule.params["min_matches"])
    found = _count_matches(rule.params["pattern"], content)
    if found < wanted:
        return FAIL, f"'## {name}' has {found} match(es) of {rule.params['pattern']!r}, needs {wanted}"
    return PASS, f"'## {name}' has {found} match(es)"


def _visible_markdown(content: str) -> str:
    content = HTML_COMMENT_PATTERN.sub("", content)
    kept: list[str] = []
    fenced = False
    for line in content.splitlines():
        if line.lstrip().startswith(FENCE_PREFIXES):
            fenced = not fenced
            continue
        if not fenced:
            kept.append(line)
    return "\n".join(kept)


def check_ui_acceptance(rule: Rule, ctx: Context) -> Verdict:
    where = next((line for line in ctx.issue.body.splitlines() if line.strip()), "")
    if not _search(rule.params["ui_pattern"], where.partition(IN_SHORT_MARKER)[0]):
        return NOT_APPLICABLE, "does not apply: the Where line names no web UI path"
    names = [str(name) for name in rule.params["sections"]]
    candidates = [name for name in names if name.casefold() in ctx.own_sections] or names[:1]
    for name in candidates:
        content = _section(ctx, name)
        if content is not None and _count_matches(rule.params["pattern"], _visible_markdown(content)) >= 1:
            return PASS, f"web UI issue with at least one criterion in '## {name}'"
    return FAIL, UI_ACCEPTANCE_MESSAGE


def check_feature_label(rule: Rule, ctx: Context) -> Verdict:
    labels = _labels_with_prefix(ctx.issue, FEATURE_PREFIX)
    if not labels:
        return (
            NOT_APPLICABLE,
            f"no {FEATURE_PREFIX}* label; whether the work belongs to a feature is a review judgement",
        )
    if ctx.features is None:
        return NOT_APPLICABLE, "no features.yml was given (--features)"
    by_label = {FEATURE_PREFIX + feature.slug: feature for feature in ctx.features}
    unknown = [label for label in labels if label not in by_label]
    if unknown:
        return FAIL, "not in features.yml: " + ", ".join(unknown)
    inactive = [label for label in labels if by_label[label].status != ACTIVE_FEATURE_STATUS]
    if inactive:
        return FAIL, "feature is not active in features.yml: " + ", ".join(inactive)
    return PASS, "feature label names an active feature"


def _initiative_feature(ctx: Context) -> Feature | None:
    features = ctx.features or ()
    number = ctx.issue.number
    if number is not None:
        for feature in features:
            if feature.epic == number:
                return feature
    labels = set(_labels_with_prefix(ctx.issue, FEATURE_PREFIX))
    for feature in features:
        if FEATURE_PREFIX + feature.slug in labels:
            return feature
    return None


def check_registry(rule: Rule, ctx: Context) -> Verdict:
    if ctx.features is None:
        return NOT_APPLICABLE, "no features.yml was given (--features)"
    feature = _initiative_feature(ctx)
    if feature is None:
        return FAIL, "not listed in features.yml (no entry with this epic or a matching feature:* label)"
    if not feature.status:
        return FAIL, f"features.yml entry {feature.slug} has no status"
    if FEATURE_PREFIX + feature.slug not in ctx.issue.labels:
        return FAIL, f"missing label {FEATURE_PREFIX}{feature.slug}"
    return PASS, f"listed in features.yml as {feature.slug}"


def check_assignee(rule: Rule, ctx: Context) -> Verdict:
    if not ctx.issue.assignees:
        return FAIL, "no assignee: whoever is assigned owns the feature"
    return PASS, "assigned to " + ", ".join(f"@{login}" for login in ctx.issue.assignees)


def check_initiative_children(rule: Rule, ctx: Context) -> Verdict:
    if ctx.features is None:
        return NOT_APPLICABLE, "no features.yml was given (--features)"
    feature = _initiative_feature(ctx)
    if feature is None:
        return FAIL, "not listed in features.yml, status unknown"
    if feature.status != ACTIVE_FEATURE_STATUS:
        return NOT_APPLICABLE, f"feature status is {feature.status!r}, not {ACTIVE_FEATURE_STATUS!r}"
    if ctx.issue.sub_issue_count < 1:
        return FAIL, "active initiative has no sub-issues"
    return PASS, f"{ctx.issue.sub_issue_count} sub-issue(s)"


def check_sweep_table(rule: Rule, ctx: Context) -> Verdict:
    name = _section_name(rule)
    content = _section(ctx, name)
    if content is None:
        return FAIL, f"no '## {name}' section"
    table = parse_table(content)
    if table is None:
        return FAIL, f"'## {name}' has no table"
    header = {column.casefold() for column in table[0]}
    missing = [column for column in SWEEP_COLUMNS if column.casefold() not in header]
    if missing:
        return FAIL, "sweep table lacks column(s): " + ", ".join(missing)
    if not COMMIT_PATTERN.search(content):
        return FAIL, f"'## {name}' does not name the commit swept"
    return PASS, "sweep table has Site, Verdict and Sub-issue columns and names the commit"


def check_sweep_children(rule: Rule, ctx: Context) -> Verdict:
    name = _section_name(rule)
    table = parse_table(_section(ctx, name) or "")
    site, verdict, child = (column.casefold() for column in SWEEP_COLUMNS)
    if table is None:
        return FAIL, f"no sweep table in '## {name}'"
    header = {column.casefold() for column in table[0]}
    if verdict not in header or child not in header:
        return FAIL, "sweep table lacks the Verdict or Sub-issue column"
    uncovered = [
        row.get(site) or "(unnamed site)"
        for row in table[1]
        if SWEEP_CHILD_VERDICTS.match(row[verdict].strip("*_ ")) and not ISSUE_REFERENCE_PATTERN.search(row[child])
    ]
    if uncovered:
        return FAIL, "Confirmed or Likely site(s) without a sub-issue: " + ", ".join(uncovered)
    return PASS, "every Confirmed or Likely site has a sub-issue"


def check_parent(rule: Rule, ctx: Context) -> Verdict:
    if ctx.issue.parent is None:
        return FAIL, "no parent issue"
    return PASS, f"parent is #{ctx.issue.parent}"


def glob_to_regex(glob: str) -> re.Pattern[str]:
    replacements = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}
    parts: list[str] = []
    position = 0
    for token in GLOB_TOKEN_PATTERN.finditer(glob):
        parts.append(re.escape(glob[position : token.start()]))
        parts.append(replacements[token.group()])
        position = token.end()
    parts.append(re.escape(glob[position:]))
    return re.compile("".join(parts) + r"\Z")


def _literal_characters(glob: str) -> int:
    return len(GLOB_TOKEN_PATTERN.sub("", glob))


def areas_of_file(path: str, labels: Mapping[str, LabelEntry]) -> set[str]:
    best = -1
    areas: set[str] = set()
    for entry in labels.values():
        for glob in entry.paths:
            if not glob_to_regex(glob).match(path):
                continue
            score = _literal_characters(glob)
            if score > best:
                best, areas = score, {entry.name}
            elif score == best:
                areas.add(entry.name)
    return areas


def check_area_consistent(rule: Rule, ctx: Context) -> Verdict:
    if ctx.allowlist is None:
        return NOT_APPLICABLE, "no labels.yml was given (--allowed-labels)"
    areas = _labels_with_prefix(ctx.issue, AREA_PREFIX)
    if len(areas) != 1 or areas[0] not in ctx.allowlist.labels:
        return NOT_APPLICABLE, "needs exactly one known area label (see C4-area)"
    if not ctx.issue.changed_files:
        return NOT_APPLICABLE, "no changed files known (no linked pull request, or none given with --changed-files)"
    code_areas: set[str] = set()
    for path in ctx.issue.changed_files:
        code_areas |= areas_of_file(path, ctx.allowlist.labels)
    if not code_areas:
        return NOT_APPLICABLE, "no changed file falls under an area path in labels.yml"
    if areas[0] in code_areas:
        return PASS, f"changed files fall under {areas[0]}"
    return FAIL, f"changed files fall under {', '.join(sorted(code_areas))}, not {areas[0]}"


def check_readiness(rule: Rule, ctx: Context, results: Mapping[str, Result]) -> Verdict:
    levels = {READY_PREFIX + level: index for index, level in enumerate(ctx.rules.readiness)}
    ready = _labels_with_prefix(ctx.issue, READY_PREFIX)
    if len(ready) != 1 or ready[0] not in levels:
        found = ", ".join(ready) or "none"
        return FAIL, f"expected exactly one of {', '.join(levels)}, found: {found}"
    gaps = readiness_gaps(levels[ready[0]], rule, ctx, results)
    if gaps:
        return FAIL, f"{ready[0]} is not met: " + "; ".join(gaps)
    message = f"{ready[0]} is met by every lint-checkable requirement"
    if levels[ready[0]] >= READINESS_LEVELS.index("r3"):
        message += " (hidden acceptance scenarios and a person's approval are checked in review)"
    return PASS, message


def readiness_gaps(level: int, rule: Rule, ctx: Context, results: Mapping[str, Result]) -> list[str]:
    def failed(ids: Sequence[str]) -> list[str]:
        return [rule_id for rule_id in ids if rule_id in results and results[rule_id].verdict == FAIL]

    gaps: list[str] = []
    reported: set[str] = set()

    def report(prefix: str, ids: Sequence[str]) -> None:
        fresh = [rule_id for rule_id in failed(ids) if rule_id not in reported]
        if fresh:
            reported.update(fresh)
            gaps.append(prefix + ", ".join(fresh))

    report("r0 needs ", R0_RULE_IDS)
    if level >= READINESS_LEVELS.index("r1"):
        common_errors = [
            r.id for r in ctx.rules.common if r.check == "lint" and r.severity == "error" and r.id != rule.id
        ]
        report("r1 needs ", [*common_errors, REQUIRED_SECTIONS_ID])
    if level >= READINESS_LEVELS.index("r2"):
        report("r2 needs no failing error rule: ", [r.id for r in results.values() if r.severity == "error"])
        if EFFORT_RULE_ID in results and results[EFFORT_RULE_ID].verdict == FAIL:
            gaps.append(f"r2 needs {EFFORT_FIELD} set")
        cause = _section(ctx, CAUSE_SECTION)
        if cause is not None and CAUSE_UNKNOWN_PATTERN.search(cause):
            gaps.append("r2 needs a known Cause")
        if _unchecked_open_questions(ctx):
            gaps.append("r2 needs no unchecked Open questions")
    if level >= READINESS_LEVELS.index("r3"):
        effort = ctx.issue.fields.get(EFFORT_FIELD)
        if effort not in R3_EFFORTS:
            gaps.append(f"r3 needs {EFFORT_FIELD} {' or '.join(R3_EFFORTS)}, found {effort or 'none'}")
    return gaps


def _unchecked_open_questions(ctx: Context) -> list[str]:
    content = _section(ctx, OPEN_QUESTIONS_SECTION) or ""
    items = [match.group("text").strip() for match in map(UNCHECKED_ITEM_PATTERN.match, content.splitlines()) if match]
    return [item for item in items if item.rstrip(".").strip().casefold() not in NO_OPEN_QUESTION_TEXTS]


CHECKERS: dict[str, Checker] = {
    "C1-title-format": check_title_format,
    "C3-type": check_type,
    "C4-area": check_area,
    "C5-priority": check_field,
    "C6-effort": check_field,
    "C8-header-line": check_header_line,
    "C9-related": check_section_present,
    "C12-labels-allowlist": check_labels_allowlist,
    "C13-agent-footer": check_agent_footer,
    "C14-ui-acceptance": check_ui_acceptance,
    "B2-cause": check_section_pattern,
    "F2-ears": check_section_min_matches,
    "F4-feature-label": check_feature_label,
    "F5-feature-switch": check_section_pattern,
    "T1-done-when": check_task_items,
    "P1-sweep-table": check_sweep_table,
    "P2-children": check_sweep_children,
    "S1-parent": check_parent,
    "S3-area-consistent": check_area_consistent,
    "I1-registry": check_registry,
    "I2-assignee": check_assignee,
    "I3-children": check_initiative_children,
}
POST_CHECKERS: dict[str, PostChecker] = {"C7-readiness": check_readiness}
REQUIRED_PARAMS: dict[str, tuple[str, ...]] = {
    "C1-title-format": ("pattern",),
    "C8-header-line": ("pattern",),
    "C9-related": ("section",),
    "C13-agent-footer": ("applies_if",),
    "C14-ui-acceptance": ("ui_pattern", "pattern", "sections"),
    "B2-cause": ("pattern",),
    "F2-ears": ("pattern", "min_matches"),
    "F5-feature-switch": ("pattern",),
    "T1-done-when": ("pattern", "min_matches"),
}


def _applies_if_text(rule: Rule) -> str:
    match = APPLIES_IF_PATTERN.match(str(rule.params["applies_if"]))
    if match is None:
        raise LintConfigError(f"rule {rule.id}: unsupported applies_if {rule.params['applies_if']!r}")
    return match.group("text")


def _parse_rule(raw: Any, where: str) -> Rule:
    if not isinstance(raw, dict):
        raise LintConfigError(f"{where}: each rule must be a mapping")
    rule_id = raw.get("id")
    if not isinstance(rule_id, str) or not rule_id:
        raise LintConfigError(f"{where}: a rule has no id")
    severity = raw.get("severity")
    if severity not in SEVERITIES:
        raise LintConfigError(f"rule {rule_id}: severity must be one of {', '.join(SEVERITIES)}")
    check = raw.get("check")
    if check not in CHECKS:
        raise LintConfigError(f"rule {rule_id}: check must be one of {', '.join(CHECKS)}")
    params = {key: value for key, value in raw.items() if key not in ("id", "severity", "check", "rule")}
    rule = Rule(rule_id, severity, check, str(raw.get("rule", "")), params)
    if check == "lint":
        _validate_lint_rule(rule)
    return rule


def _validate_lint_rule(rule: Rule) -> None:
    if rule.id not in CHECKERS and rule.id not in POST_CHECKERS:
        raise LintConfigError(f"rule {rule.id}: check is 'lint' but this linter has no check for that id")
    missing = [param for param in REQUIRED_PARAMS.get(rule.id, ()) if param not in rule.params]
    if missing:
        raise LintConfigError(f"rule {rule.id}: missing {', '.join(missing)}")
    pattern = rule.params.get("pattern")
    if pattern is not None:
        if not isinstance(pattern, str):
            raise LintConfigError(f"rule {rule.id}: pattern must be a string, got {type(pattern).__name__}")
        try:
            re.compile(str(pattern), re.MULTILINE)
        except re.error as exc:
            raise LintConfigError(f"rule {rule.id}: invalid pattern {pattern!r}: {exc}") from exc
    for name in ("max_length", "min_matches", "min_words", "max_words"):
        value = rule.params.get(name)
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 1):
            raise LintConfigError(f"rule {rule.id}: {name} must be a positive integer")
    optional = rule.params.get("optional")
    if optional is not None and not isinstance(optional, bool):
        raise LintConfigError(f"rule {rule.id}: optional must be true or false")
    min_words, max_words = rule.params.get("min_words"), rule.params.get("max_words")
    if min_words is not None and max_words is not None and min_words > max_words:
        raise LintConfigError(f"rule {rule.id}: min_words is larger than max_words")
    if "applies_if" in rule.params:
        _applies_if_text(rule)


def _parse_inherits(raw: Any, kind: str, kinds: Mapping[str, Any]) -> tuple[str, ...]:
    if raw is None:
        return ()
    names = [raw] if isinstance(raw, str) else raw
    if not isinstance(names, list) or not all(isinstance(item, str) for item in names):
        raise LintConfigError(f"kinds.{kind}.inherits must be a kind name or a list of kind names")
    unknown = [item for item in names if item not in kinds]
    if unknown:
        raise LintConfigError(f"kinds.{kind}.inherits names unknown kind(s): {', '.join(unknown)}")
    return tuple(names)


def _parse_rule_list(raw: Any, where: str) -> tuple[Rule, ...]:
    if not isinstance(raw, list):
        raise LintConfigError(f"{where}: rules must be a list")
    return tuple(_parse_rule(item, where) for item in raw)


def load_rules(path: Path) -> RuleSet:
    if not path.is_file():
        raise LintConfigError(f"rules file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise LintConfigError(f"rules file {path} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise LintConfigError(f"rules file {path} must be a mapping with common, kinds and readiness")
    common = _parse_rule_list(data.get("common"), "common")
    raw_kinds = data.get("kinds")
    if not isinstance(raw_kinds, dict) or not raw_kinds:
        raise LintConfigError("kinds must be a non-empty mapping")
    kinds: dict[str, KindSpec] = {}
    for name, spec in raw_kinds.items():
        if not isinstance(spec, dict):
            raise LintConfigError(f"kinds.{name} must be a mapping")
        sections = spec.get("required_sections", [])
        if not isinstance(sections, list) or not all(isinstance(section, str) for section in sections):
            raise LintConfigError(f"kinds.{name}.required_sections must be a list of section names")
        inherits = _parse_inherits(spec.get("inherits"), str(name), raw_kinds)
        kinds[str(name)] = KindSpec(
            str(name), tuple(sections), _parse_rule_list(spec.get("rules"), f"kinds.{name}"), inherits
        )
    readiness = data.get("readiness")
    if not isinstance(readiness, dict) or tuple(readiness) != READINESS_LEVELS:
        raise LintConfigError(f"readiness must define exactly {', '.join(READINESS_LEVELS)} in that order")
    definitions = data.get("definitions") or {}
    if not isinstance(definitions, dict):
        raise LintConfigError("definitions must be a mapping")
    kind_resolution = _parse_kind_resolution(definitions.get("kind_resolution"), kinds)
    section_aliases = _parse_section_aliases(definitions.get("section_aliases"))
    ids = [rule.id for rule in common] + [rule.id for spec in kinds.values() for rule in spec.rules]
    duplicates = sorted({rule_id for rule_id in ids if ids.count(rule_id) > 1})
    if duplicates:
        raise LintConfigError("duplicate rule ids: " + ", ".join(duplicates))
    return RuleSet(common, kinds, READINESS_LEVELS, kind_resolution, section_aliases)


def _parse_kind_resolution(raw: Any, kinds: Mapping[str, KindSpec]) -> tuple[str, ...]:
    if not isinstance(raw, list) or not raw:
        raise LintConfigError("definitions.kind_resolution must be a non-empty list of {kind, when} entries")
    order: list[str] = []
    for entry in raw:
        kind = entry.get("kind") if isinstance(entry, dict) else None
        if kind not in KIND_PREDICATES:
            raise LintConfigError(f"definitions.kind_resolution: no resolver for kind {kind!r}")
        if kind != FROM_ISSUE_TYPE and kind not in kinds:
            raise LintConfigError(f"definitions.kind_resolution names kind {kind!r}, which kinds does not define")
        order.append(kind)
    return tuple(order)


def _parse_section_aliases(raw: Any) -> dict[str, tuple[str, ...]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise LintConfigError("definitions.section_aliases must map a section name to a list of aliases")
    aliases: dict[str, tuple[str, ...]] = {}
    for name, values in raw.items():
        if not isinstance(name, str) or not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise LintConfigError(f"definitions.section_aliases.{name} must be a list of heading names")
        aliases[name.strip().casefold()] = tuple(values)
    return aliases


def _load_yaml_entries(path: Path, key: str) -> list[Any]:
    if not path.is_file():
        raise LintConfigError(f"file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise LintConfigError(f"{path} is not valid YAML: {exc}") from exc
    entries = data.get(key) if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise LintConfigError(f"{path} must be a list of entries or a mapping with a '{key}' list")
    return entries


def load_labels(path: Path) -> Allowlist:
    labels: dict[str, LabelEntry] = {}
    for entry in _load_yaml_entries(path, "labels"):
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise LintConfigError(f"{path}: every label entry needs a name")
        paths = entry.get("paths", [])
        if not isinstance(paths, list) or not all(isinstance(item, str) for item in paths):
            raise LintConfigError(f"{path}: paths of {entry['name']} must be a list of strings")
        labels[entry["name"]] = LabelEntry(entry["name"], tuple(paths))
    return Allowlist(labels, _load_prefixes(path))


def _load_prefixes(path: Path) -> tuple[str, ...]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw = data.get("prefixes", []) if isinstance(data, dict) else []
    if not isinstance(raw, list):
        raise LintConfigError(f"{path}: prefixes must be a list")
    prefixes = []
    for entry in raw:
        prefix = entry.get("prefix") if isinstance(entry, dict) else None
        if not isinstance(prefix, str) or not prefix:
            raise LintConfigError(f"{path}: every prefixes entry needs a non-empty prefix")
        prefixes.append(prefix)
    return tuple(prefixes)


def _parse_epic(value: Any, path: Path, slug: str) -> int | None:
    if value is None or isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and re.fullmatch(r"#?\d+", value.strip()):
        return int(value.strip().lstrip("#"))
    raise LintConfigError(f"{path}: epic of {slug} must be an issue number")


def load_features(path: Path) -> tuple[Feature, ...]:
    features = []
    for entry in _load_yaml_entries(path, "features"):
        if not isinstance(entry, dict) or not isinstance(entry.get("slug"), str):
            raise LintConfigError(f"{path}: every feature entry needs a slug")
        slug = entry["slug"]
        status = entry.get("status")
        features.append(
            Feature(
                slug,
                str(status) if status else None,
                _parse_epic(entry.get("epic"), path, slug),
            )
        )
    return tuple(features)


def _has_pattern_section(issue: Issue, rules: RuleSet) -> bool:
    return find_section(parse_sections(issue.body), PATTERN_SECTION, rules.section_aliases) is not None


def _resolve_initiative(issue: Issue, rules: RuleSet, features: tuple[Feature, ...] | None) -> str | None:
    is_epic = features is not None and issue.number is not None and any(f.epic == issue.number for f in features)
    umbrella = issue.sub_issue_count > 0 and not _has_pattern_section(issue, rules)
    return "initiative" if is_epic or umbrella else None


def _resolve_pattern_parent(issue: Issue, rules: RuleSet, features: tuple[Feature, ...] | None) -> str | None:
    return "pattern-parent" if issue.sub_issue_count > 0 and _has_pattern_section(issue, rules) else None


def _resolve_sub_issue(issue: Issue, rules: RuleSet, features: tuple[Feature, ...] | None) -> str | None:
    return "sub-issue" if issue.parent is not None else None


def _resolve_issue_type(issue: Issue, rules: RuleSet, features: tuple[Feature, ...] | None) -> str | None:
    issue_type = (issue.issue_type or "").casefold()
    return issue_type if issue_type in TYPED_KINDS and issue_type in rules.kinds else None


KIND_PREDICATES: dict[str, Callable[[Issue, RuleSet, tuple[Feature, ...] | None], str | None]] = {
    "initiative": _resolve_initiative,
    "pattern-parent": _resolve_pattern_parent,
    "sub-issue": _resolve_sub_issue,
    FROM_ISSUE_TYPE: _resolve_issue_type,
}


def derive_kind(issue: Issue, rules: RuleSet, features: tuple[Feature, ...] | None) -> str | None:
    for entry in rules.kind_resolution:
        kind = KIND_PREDICATES[entry](issue, rules, features)
        if kind is not None:
            return kind
    return None


def _base_kind(spec: KindSpec, issue: Issue, rules: RuleSet) -> str | None:
    issue_type = (issue.issue_type or "").casefold()
    return issue_type if issue_type in spec.inherits and issue_type in rules.kinds else None


def _unique(items: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


def lint(
    issue: Issue,
    kind: str | None,
    rules: RuleSet,
    allowlist: Allowlist | None = None,
    features: tuple[Feature, ...] | None = None,
) -> dict[str, Any]:
    if kind is not None and kind not in rules.kinds:
        raise LintConfigError(f"kind {kind!r} is not defined in the rules file")
    kind_rules: list[Rule] = []
    section_names: list[str] = []
    if kind is not None:
        spec = rules.kinds[kind]
        base = _base_kind(spec, issue, rules)
        if base is not None:
            kind_rules.extend(rules.kinds[base].rules)
            section_names.extend(rules.kinds[base].required_sections)
        kind_rules.extend(spec.rules)
        section_names.extend(spec.required_sections)
    own_sections = frozenset(name.strip().casefold() for name in section_names)
    ctx = Context(issue, kind, parse_sections(issue.body), own_sections, allowlist, features, rules)

    results: dict[str, Result] = {}
    deferred: list[Rule] = []
    for rule in rules.common:
        _apply(rule, ctx, results, deferred)
    results[REQUIRED_SECTIONS_ID] = _required_sections_result(ctx, _unique(section_names))
    for rule in kind_rules:
        _apply(rule, ctx, results, deferred)
    for rule in deferred:
        verdict, message = POST_CHECKERS[rule.id](rule, ctx, results)
        results[rule.id] = Result(rule.id, rule.severity, verdict, message)

    ordered = [results[rule.id] for rule in rules.common]
    ordered.append(results[REQUIRED_SECTIONS_ID])
    ordered.extend(results[rule.id] for rule in kind_rules)
    return {
        "kind": kind,
        "results": [asdict(result) for result in ordered],
        "errors": sum(1 for r in ordered if r.verdict == FAIL and r.severity == "error"),
        "warnings": sum(1 for r in ordered if r.verdict == FAIL and r.severity == "warning"),
    }


def _apply(rule: Rule, ctx: Context, results: dict[str, Result], deferred: list[Rule]) -> None:
    if rule.check == "review":
        results[rule.id] = Result(rule.id, rule.severity, NOT_APPLICABLE, "review rule")
    elif rule.id in POST_CHECKERS:
        deferred.append(rule)
    else:
        verdict, message = CHECKERS[rule.id](rule, ctx)
        results[rule.id] = Result(rule.id, rule.severity, verdict, message)


def _required_sections_result(ctx: Context, names: tuple[str, ...]) -> Result:
    if ctx.kind is None:
        return Result(
            REQUIRED_SECTIONS_ID,
            "error",
            NOT_APPLICABLE,
            "kind could not be derived (no Bug/Feature/Task type, parent or sub-issues); kind rules were not run",
        )
    missing = [name for name in names if _section(ctx, name) is None]
    if missing:
        return Result(REQUIRED_SECTIONS_ID, "error", FAIL, f"{ctx.kind} is missing: " + ", ".join(missing))
    return Result(REQUIRED_SECTIONS_ID, "error", PASS, f"every {ctx.kind} section is present")


def run_gh(args: Sequence[str]) -> str:
    try:
        completed = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise GhError("gh CLI not found on PATH") from exc
    if completed.returncode != 0:
        raise GhError(f"gh {args[0]} failed: {completed.stderr.strip()}")
    return completed.stdout


def current_repo() -> str:
    return run_gh(["repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"]).strip()


def fetch_issue(repo: str, number: int) -> Issue:
    owner, name = repo.split("/", 1)
    raw = run_gh(
        [
            "api",
            "graphql",
            "-f",
            f"query={ISSUE_QUERY}",
            "-f",
            f"owner={owner}",
            "-f",
            f"name={name}",
            "-F",
            f"number={number}",
        ]
    )
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GhError(f"gh api graphql returned invalid JSON: {exc}") from exc
    if payload.get("errors"):
        raise GhError("GraphQL errors: " + "; ".join(str(error.get("message")) for error in payload["errors"]))
    node = ((payload.get("data") or {}).get("repository") or {}).get("issue")
    if node is None:
        raise GhError(f"issue #{number} not found in {repo}")
    return issue_from_graphql(node)


def issue_from_graphql(node: Mapping[str, Any]) -> Issue:
    fields: dict[str, str] = {}
    for value in (node.get("issueFieldValues") or {}).get("nodes") or []:
        field_name = (value.get("field") or {}).get("name")
        field_value = (
            value.get("name") if value.get("__typename") == "IssueFieldSingleSelectValue" else value.get("value")
        )
        if field_name and field_value is not None:
            fields[field_name] = str(field_value)
    return Issue(
        title=node.get("title") or "",
        body=(node.get("body") or "").replace("\r\n", "\n"),
        issue_type=(node.get("issueType") or {}).get("name"),
        labels=tuple(label["name"] for label in (node.get("labels") or {}).get("nodes") or []),
        fields=fields,
        parent=(node.get("parent") or {}).get("number"),
        sub_issue_count=int((node.get("subIssuesSummary") or {}).get("total") or 0),
        assignees=tuple(user["login"] for user in (node.get("assignees") or {}).get("nodes") or []),
        number=node.get("number"),
        changed_files=_linked_pull_request_files(node),
    )


def _linked_pull_request_files(node: Mapping[str, Any]) -> tuple[str, ...]:
    paths: list[str] = []
    for pull_request in (node.get("closedByPullRequestsReferences") or {}).get("nodes") or []:
        paths.extend(item["path"] for item in (pull_request.get("files") or {}).get("nodes") or [])
    return _unique(paths)


def _split_list(value: str | None) -> tuple[str, ...]:
    return tuple(item.strip() for item in (value or "").split(",") if item.strip())


def _parse_fields(parser: argparse.ArgumentParser, values: Sequence[str]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for value in values:
        match = FIELD_ARG_PATTERN.match(value)
        if match is None:
            parser.error(f"--field expects NAME=VALUE, got {value!r}")
        fields[match.group("name").strip()] = match.group("value").strip()
    return fields


def _read_title_file(parser: argparse.ArgumentParser, value: str) -> str:
    path = Path(value)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        parser.error(f"--title-file cannot be read: {path} ({exc.__class__.__name__})")
    return text.removesuffix("\n")


def issue_from_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> Issue:
    body_path = Path(args.body_file)
    if not body_path.is_file():
        parser.error(f"--body-file not found: {body_path}")
    title = args.title if args.title is not None else _read_title_file(parser, args.title_file)
    issue_type = args.type or (args.kind.capitalize() if args.kind in TYPED_KINDS else None)
    return Issue(
        title=title,
        body=body_path.read_text(encoding="utf-8"),
        issue_type=issue_type,
        labels=_split_list(args.labels),
        fields=_parse_fields(parser, args.field),
        parent=args.parent,
        sub_issue_count=args.sub_issues,
        assignees=tuple(login.lstrip("@") for login in _split_list(args.assignees)),
        changed_files=_split_list(args.changed_files),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lint_issue.py",
        description="Lint a GitHub issue against the `check: lint` rules of a backlog rules.yml.",
    )
    parser.add_argument("--rules", required=True, type=Path, help="Path to the rules.yml contract.")
    parser.add_argument("--allowed-labels", type=Path, help="labels.yml allowlist; without it C4/C12/S3 report n/a.")
    parser.add_argument(
        "--features",
        type=Path,
        help="features.yml registry; without it F4, I1 and I3 report n/a (I2-assignee needs only the issue).",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--issue", type=int, help="Issue number to fetch with gh (read-only).")
    source.add_argument("--title", help="Issue title (file input).")
    source.add_argument("--title-file", help="File holding the issue title, one trailing newline dropped (file input).")
    parser.add_argument("--repo", help="owner/name for --issue; defaults to the repository gh resolves here.")
    parser.add_argument("--body-file", help="File holding the issue body (file input).")
    parser.add_argument("--kind", choices=KINDS, help="Kind of the issue (file input).")
    parser.add_argument("--type", help="Issue type (file input); defaults to the kind for bug, feature and task.")
    parser.add_argument("--labels", help="Comma-separated labels (file input).")
    parser.add_argument(
        "--field", action="append", default=[], metavar="NAME=VALUE", help="Issue field, e.g. Priority=High."
    )
    parser.add_argument("--parent", type=int, help="Parent issue number (file input).")
    parser.add_argument("--sub-issues", type=int, default=0, help="Number of sub-issues (file input).")
    parser.add_argument("--assignees", help="Comma-separated assignee logins (file input).")
    parser.add_argument(
        "--changed-files", help="Comma-separated repository paths the work changes, for S3 (file input)."
    )
    return parser


FILE_ONLY_OPTIONS = ("body_file", "kind", "type", "labels", "parent", "assignees", "changed_files")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.issue is not None:
        used = [name for name in FILE_ONLY_OPTIONS if getattr(args, name) is not None]
        if used or args.field or args.sub_issues:
            parser.error("--issue reads everything from GitHub; drop the file-input options")
        if args.repo is not None and not REPO_PATTERN.match(args.repo):
            parser.error("--repo must be owner/name")
    else:
        if args.repo is not None:
            parser.error("--repo applies only to --issue")
        if args.body_file is None or args.kind is None:
            parser.error("file input needs --title or --title-file, --body-file and --kind")
        if args.sub_issues < 0:
            parser.error("--sub-issues must not be negative")

    try:
        rules = load_rules(args.rules)
        allowlist = load_labels(args.allowed_labels) if args.allowed_labels else None
        features = load_features(args.features) if args.features else None
        if args.issue is not None:
            issue = fetch_issue(args.repo or current_repo(), args.issue)
            kind = derive_kind(issue, rules, features)
        else:
            issue = issue_from_args(parser, args)
            kind = args.kind
        report = lint(issue, kind, rules, allowlist, features)
    except (LintConfigError, GhError) as exc:
        print(f"lint_issue: {exc}", file=sys.stderr)
        return EXIT_USAGE
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return EXIT_ERROR_RULE_FAILED if report["errors"] else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
