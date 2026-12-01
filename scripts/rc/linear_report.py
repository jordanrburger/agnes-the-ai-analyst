#!/usr/bin/env python3

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

EXIT_OK = 0
EXIT_LINEAR = 1
EXIT_USAGE = 2

LINEAR_URL = "https://api.linear.app/graphql"
FINGERPRINT_LENGTH = 12
FINGERPRINT_PREFIX = "rc-fingerprint: "
RUN_MARKER_PREFIX = "rc-run: "
RUN_TITLE = {"release": "Release regression", "daily": "Daily regression"}
TITLE_LIMIT = 200
CLOSED_STATE_TYPES = ("completed", "canceled")
MODES = ("dry-run", "on")
PAGE_SIZE = 50
COMMENT_PAGE_SIZE = 100
LABEL_PAGE_SIZE = 250

CLASS_LABEL = {
    "upgrade": "Upgrade",
    "regression": "Regression",
    "pre_existing": "Pre-existing",
    "new_coverage": "New coverage",
    "known_now_passing": "Known issue now passing",
    "flaky": "Flaky",
}

COMMENT = "comment"
CREATE = "create"
CREATE_OVER_CAP = "create_over_cap"
ALREADY_REPORTED = "already_reported"
SKIPPED_CLASS = "skipped_class"
UPGRADE_KEY = "upgrade"
SEVERITY = ("upgrade", "regression", "pre_existing", "new_coverage", "known_now_passing", "flaky")
LINEAR_ISSUE_URL_RE = re.compile(r"(https://linear\.app/[A-Za-z0-9_-]+/issue/)([A-Z][A-Z0-9]*-[0-9]+)(?:/[^?#]*)?")
UPGRADE_KEY_PREFIX = "upgrade:"


class LinearError(Exception):
    pass


class UsageError(Exception):
    pass


@dataclass(frozen=True)
class Run:
    date: str
    url: str
    candidate_tag: str
    classes: tuple[str, ...]
    child_labels: tuple[str, ...]
    max_new: int
    kind: str
    repo_url: str = ""


@dataclass(frozen=True)
class Issue:
    id: str
    identifier: str
    url: str
    created_at: str = ""
    closed: bool = False
    description: str = ""
    comments: tuple[str, ...] = ()


@dataclass
class Action:
    kind: str
    cls: str
    keys: list[str]
    fingerprints: list[str]
    title: str = ""
    body: str = ""
    labels: list[str] = field(default_factory=list)
    target: Issue | None = None
    related_to: Issue | None = None
    unmapped: list[str] = field(default_factory=list)


DomainFor = Callable[[str], tuple[str, bool]]


def issue_url(url: str, identifier: str) -> str:
    match = LINEAR_ISSUE_URL_RE.fullmatch(url)
    return f"{match.group(1)}{identifier}" if match and match.group(2) == identifier else identifier


def _issue(node: Mapping[str, Any]) -> Issue:
    return Issue(id=node["id"], identifier=node["identifier"], url=issue_url(node["url"], node["identifier"]))


def _most_severe(classes: Sequence[str]) -> str:
    return min(classes, key=lambda cls: SEVERITY.index(cls) if cls in SEVERITY else len(SEVERITY))


def fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:FINGERPRINT_LENGTH]


def parent_title(run_date: str) -> str:
    return f"Regression tests findings {run_date}"


def _fence(text: str) -> str:
    return "```\n" + text.replace("```", "'''") + "\n```"


def _finding_lines(finding: Mapping[str, Any], run: Run) -> list[str]:
    lines = [f"- Class: {CLASS_LABEL.get(finding['class'], finding['class'])}", f"- Test: `{finding['key']}`"]
    if finding.get("node_ids"):
        lines.append("- Node ids: " + ", ".join(f"`{node}`" for node in finding["node_ids"]))
    if finding.get("variants"):
        lines.append("- Variants: " + ", ".join(finding["variants"]))
    culprit = finding.get("culprit") or {}
    url = str(culprit.get("url") or "")
    pr = str(culprit.get("pr") or "")
    if run.repo_url and pr.isdigit() and url == f"{run.repo_url}/pull/{pr}":
        lines.append(f"- Culprit: [#{pr}]({url})")
    if finding.get("message"):
        lines += ["- Message:", "", _fence(finding["message"])]
    return lines


def _run_line(run: Run) -> str:
    return f"{RUN_TITLE[run.kind]} run {run.url} (candidate `{run.candidate_tag}`, {run.date})."


def _run_marker(run: Run) -> str:
    return f"{RUN_MARKER_PREFIX}{run.url}"


def _finding_marker(run: Run, fp: str) -> str:
    return f"{_run_marker(run)} {fp}"


def _group_lines(group: Sequence[Mapping[str, Any]], run: Run) -> list[str]:
    lines: list[str] = []
    for finding in group:
        lines += [*([""] if lines else []), *_finding_lines(finding, run)]
    return lines


def _new_issue_body(group: Sequence[Mapping[str, Any]], fp: str, run: Run, regressed_from: Issue | None) -> str:
    lines: list[str] = []
    if regressed_from is not None:
        lines += [
            f"Previously reported in {_issue_text(regressed_from)}, now closed; the same test fails again.",
            "",
        ]
    lines += [_run_line(run), "", *_group_lines(group, run), "", f"{FINGERPRINT_PREFIX}{fp}", _finding_marker(run, fp)]
    return "\n".join(lines)


def _comment_body(findings: Sequence[Mapping[str, Any]], run: Run) -> str:
    lines = [f"Seen again: {_run_line(run)}"]
    for finding in findings:
        lines += ["", *_finding_lines(finding, run)]
    fps = dict.fromkeys(fingerprint(finding["key"]) for finding in findings)
    lines += ["", *(_finding_marker(run, fp) for fp in fps)]
    return "\n".join(lines)


def _title(cls: str, key: str) -> str:
    return f"{CLASS_LABEL.get(cls, cls)}: {key}"[:TITLE_LIMIT]


def _carries_marker(text: str, marker: str) -> bool:
    return any(line.rstrip("\r") == marker for line in text.splitlines())


def _reported_in_run(issue: Issue, run: Run, fp: str) -> bool:
    marker = _finding_marker(run, fp)
    return any(_carries_marker(text, marker) for text in (issue.description, *issue.comments))


def _newest(issues: Sequence[Issue]) -> Issue:
    return max(issues, key=lambda issue: issue.created_at)


def _over_cap(creates: Sequence[Action], run: Run, groups: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[Action]:
    by_domain: dict[str, list[Action]] = {}
    for action in creates:
        by_domain.setdefault(action.labels[-1], []).append(action)
    capped = []
    for domain, group in by_domain.items():
        lines = [
            _run_line(run),
            "",
            f"{len(creates)} findings would each have opened an issue, over the cap of {run.max_new}; "
            f"these {len(group)} belong to {domain}. Triage them here and split out the ones worth their own issue.",
            "",
        ]
        for action in group:
            regressed = (
                f" (previously reported in {action.related_to.identifier}, now closed)" if action.related_to else ""
            )
            for fp in action.fingerprints:
                lines += [
                    f"### {CLASS_LABEL.get(action.cls, action.cls)}: `{action.keys[0]}`{regressed}",
                    "",
                    *_group_lines(groups[fp], run),
                    "",
                    f"{FINGERPRINT_PREFIX}{fp}",
                    _finding_marker(run, fp),
                    "",
                ]
        capped.append(
            Action(
                kind=CREATE_OVER_CAP,
                cls="",
                keys=[key for action in group for key in action.keys],
                fingerprints=[fp for action in group for fp in action.fingerprints],
                title=f"{len(group)} {domain} regression findings over the cap on {run.date}"[:TITLE_LIMIT],
                body="\n".join(lines),
                labels=[*run.child_labels, domain],
                unmapped=[key for action in group for key in action.unmapped],
            )
        )
    return capped


def with_upgrade_domain(test_domain_for: DomainFor, upgrade_domain: str) -> DomainFor:
    def domain_for(key: str) -> tuple[str, bool]:
        return (
            (upgrade_domain, True) if key == UPGRADE_KEY or key.startswith(UPGRADE_KEY_PREFIX) else test_domain_for(key)
        )

    return domain_for


def plan(
    findings: Sequence[Mapping[str, Any]],
    matches_by_fp: Mapping[str, Sequence[Issue]],
    run: Run,
    domain_for: DomainFor,
) -> list[Action]:
    actions: list[Action] = []
    creates: list[Action] = []
    comments: dict[str, tuple[list[Mapping[str, Any]], Action]] = {}
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for finding in findings:
        cls, key = finding["class"], finding["key"]
        if cls not in run.classes:
            actions.append(Action(kind=SKIPPED_CLASS, cls=cls, keys=[key], fingerprints=[fingerprint(key)]))
            continue
        groups.setdefault(fingerprint(key), []).append(finding)
    for fp, group in groups.items():
        key = group[0]["key"]
        cls = _most_severe([finding["class"] for finding in group])
        domain, mapped = domain_for(key)
        unmapped = [] if mapped else [key]
        matches = list(matches_by_fp.get(fp, ()))
        reported = [issue for issue in matches if _reported_in_run(issue, run, fp)]
        if reported:
            actions.append(
                Action(
                    kind=ALREADY_REPORTED,
                    cls=cls,
                    keys=[key],
                    fingerprints=[fp],
                    target=_newest(reported),
                    unmapped=unmapped,
                )
            )
            continue
        open_matches = [issue for issue in matches if not issue.closed]
        if open_matches:
            target = _newest(open_matches)
            if target.id in comments:
                grouped, action = comments[target.id]
                grouped.extend(group)
                action.keys.append(key)
                action.fingerprints.append(fp)
                action.unmapped += unmapped
                continue
            action = Action(kind=COMMENT, cls=cls, keys=[key], fingerprints=[fp], target=target, unmapped=unmapped)
            comments[target.id] = (list(group), action)
            actions.append(action)
            continue
        related_to = _newest(matches) if matches else None
        creates.append(
            Action(
                kind=CREATE,
                cls=cls,
                keys=[key],
                fingerprints=[fp],
                title=_title(cls, key),
                body=_new_issue_body(group, fp, run, related_to),
                labels=[*run.child_labels, domain],
                related_to=related_to,
                unmapped=unmapped,
            )
        )
    for grouped, action in comments.values():
        action.body = _comment_body(grouped, run)
    actions += _over_cap(creates, run, groups) if len(creates) > run.max_new else creates
    return actions


Opener = Callable[[urllib.request.Request, float], Any]


def _open(request: urllib.request.Request, timeout_s: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout_s)


def _error_code(errors: Any) -> str:
    first = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
    extensions = first.get("extensions")
    code = extensions.get("code") if isinstance(extensions, dict) else None
    return f" ({code})" if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", code) else ""


class Linear:
    def __init__(self, token: str, timeout_s: float, opener: Opener = _open) -> None:
        self._token = token
        self._timeout_s = timeout_s
        self._opener = opener

    def call(self, query: str, variables: Mapping[str, Any], operation: str) -> dict[str, Any]:
        request = urllib.request.Request(
            LINEAR_URL,
            data=json.dumps({"query": query, "variables": dict(variables)}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": self._token},
            method="POST",
        )
        try:
            with self._opener(request, self._timeout_s) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise LinearError(f"Linear answered {exc.code} to {operation}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LinearError(f"Linear could not be reached for {operation} ({type(exc).__name__})") from None
        except ValueError:
            raise LinearError(f"Linear answered {operation} with something that is not JSON") from None
        if payload.get("errors"):
            raise LinearError(f"Linear refused {operation}{_error_code(payload['errors'])}")
        return payload.get("data") or {}

    def mutate(self, query: str, variables: Mapping[str, Any], name: str) -> dict[str, Any]:
        result = self.call(query, variables, name).get(name) or {}
        if not result.get("success"):
            raise LinearError(f"Linear did not accept {name}")
        return result


TEAM_QUERY = """
query($key: String!) { teams(filter: {key: {eq: $key}}) { nodes { id } } }
"""

LABELS_QUERY = """
query($key: String!, $first: Int!, $after: String) {
  issueLabels(first: $first, after: $after, filter: {or: [{team: {key: {eq: $key}}}, {team: {null: true}}]}) {
    nodes { id name team { id } }
    pageInfo { hasNextPage endCursor }
  }
}
"""

PARENT_QUERY = """
query($key: String!, $project: ID!, $title: String!) {
  issues(
    first: 1
    filter: {team: {key: {eq: $key}}, project: {id: {eq: $project}}, title: {eq: $title}}
  ) { nodes { id identifier url } }
}
"""

MATCHES_QUERY = """
query($key: String!, $text: String!, $first: Int!, $comments: Int!) {
  issues(first: $first, includeArchived: true, filter: {team: {key: {eq: $key}}, description: {contains: $text}}) {
    nodes {
      id identifier url createdAt archivedAt description
      state { type }
      comments(first: $comments) { nodes { body } }
    }
  }
}
"""

ISSUE_CREATE = """
mutation($input: IssueCreateInput!) { issueCreate(input: $input) { success issue { id identifier url } } }
"""

COMMENT_CREATE = """
mutation($input: CommentCreateInput!) { commentCreate(input: $input) { success } }
"""

RELATION_CREATE = """
mutation($input: IssueRelationCreateInput!) { issueRelationCreate(input: $input) { success } }
"""


def team_id(client: Linear, team_key: str) -> str:
    nodes = client.call(TEAM_QUERY, {"key": team_key}, "teams").get("teams", {}).get("nodes", [])
    if not nodes:
        raise LinearError(f"the Linear team {team_key} does not exist or the key cannot see it")
    return str(nodes[0]["id"])


def label_ids(client: Linear, team_key: str, names: Sequence[str]) -> dict[str, str]:
    team_labels: dict[str, str] = {}
    workspace_labels: dict[str, str] = {}
    after: str | None = None
    while True:
        page = client.call(LABELS_QUERY, {"key": team_key, "first": LABEL_PAGE_SIZE, "after": after}, "issueLabels")[
            "issueLabels"
        ]
        for node in page["nodes"]:
            (team_labels if node.get("team") else workspace_labels)[node["name"]] = node["id"]
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    known = {**workspace_labels, **team_labels}
    missing = sorted(set(names) - set(known))
    if missing:
        raise LinearError(f"the team {team_key} has no label named {', '.join(missing)}")
    return {name: known[name] for name in names}


def find_parent(client: Linear, team_key: str, project_id: str, title: str) -> Issue | None:
    variables = {"key": team_key, "project": project_id, "title": title}
    nodes = client.call(PARENT_QUERY, variables, "parentLookup").get("issues", {}).get("nodes", [])
    if not nodes:
        return None
    return _issue(nodes[0])


def find_matches(client: Linear, team_key: str, fp: str) -> list[Issue]:
    variables = {"key": team_key, "text": FINGERPRINT_PREFIX + fp, "first": PAGE_SIZE, "comments": COMMENT_PAGE_SIZE}
    nodes = client.call(MATCHES_QUERY, variables, "fingerprintLookup").get("issues", {}).get("nodes", [])
    return issues_marked_with(nodes, fp)


def issues_marked_with(nodes: Sequence[Mapping[str, Any]], fp: str) -> list[Issue]:
    return [
        Issue(
            id=node["id"],
            identifier=node["identifier"],
            url=issue_url(node["url"], node["identifier"]),
            created_at=node.get("createdAt") or "",
            closed=bool(node.get("archivedAt")) or (node.get("state") or {}).get("type") in CLOSED_STATE_TYPES,
            description=node.get("description") or "",
            comments=tuple(comment.get("body") or "" for comment in node.get("comments", {}).get("nodes", [])),
        )
        for node in nodes
        if _carries_marker(node.get("description") or "", FINGERPRINT_PREFIX + fp)
    ]


@dataclass
class Target:
    team_key: str
    project_id: str
    parent_labels: tuple[str, ...]


@dataclass
class Outcome:
    parent: Issue | None = None
    parent_created: bool = False
    created: list[tuple[Action, Issue | None]] = field(default_factory=list)
    commented: list[Action] = field(default_factory=list)


def _create_issue(client: Linear, issue_input: dict[str, Any]) -> Issue:
    return _issue(client.mutate(ISSUE_CREATE, {"input": issue_input}, "issueCreate")["issue"])


def execute(
    client: Linear,
    actions: Sequence[Action],
    run: Run,
    target: Target,
    *,
    apply: bool,
) -> Outcome:
    outcome = Outcome()
    creating = [action for action in actions if action.kind in (CREATE, CREATE_OVER_CAP)]
    names = list(dict.fromkeys([*target.parent_labels, *(label for action in creating for label in action.labels)]))
    labels = label_ids(client, target.team_key, names)
    team = team_id(client, target.team_key)
    if creating:
        outcome.parent = find_parent(client, target.team_key, target.project_id, parent_title(run.date))
        if outcome.parent is None and apply:
            outcome.parent = _create_issue(
                client,
                {
                    "teamId": team,
                    "projectId": target.project_id,
                    "title": parent_title(run.date),
                    "description": f"Findings of the {_run_line(run)}\n\n{_run_marker(run)}",
                    "labelIds": [labels[name] for name in target.parent_labels],
                },
            )
            outcome.parent_created = True
        elif outcome.parent is None:
            outcome.parent_created = True
    for action in actions:
        if action.kind == COMMENT and action.target is not None:
            if apply:
                client.mutate(
                    COMMENT_CREATE, {"input": {"issueId": action.target.id, "body": action.body}}, "commentCreate"
                )
            outcome.commented.append(action)
        elif action.kind in (CREATE, CREATE_OVER_CAP):
            created: Issue | None = None
            if apply and outcome.parent is not None:
                created = _create_issue(
                    client,
                    {
                        "teamId": team,
                        "projectId": target.project_id,
                        "parentId": outcome.parent.id,
                        "title": action.title,
                        "description": action.body,
                        "labelIds": [labels[name] for name in dict.fromkeys(action.labels)],
                    },
                )
                if action.related_to is not None:
                    client.mutate(
                        RELATION_CREATE,
                        {"input": {"issueId": created.id, "relatedIssueId": action.related_to.id, "type": "related"}},
                        "issueRelationCreate",
                    )
            outcome.created.append((action, created))
    return outcome


def _md_link(issue: Issue | None, fallback: str) -> str:
    if issue is None:
        return fallback
    return _issue_text(issue)


def _issue_text(issue: Issue) -> str:
    return f"[{issue.identifier}]({issue.url})" if issue.url.startswith("https://") else issue.identifier


def render_summary(actions: Sequence[Action], outcome: Outcome, run: Run, mode: str) -> str:
    would = "" if mode == "on" else "would be "
    created_verb, commented_verb = ("created", "commented") if mode == "on" else ("would create", "would comment")
    lines = [f"## Linear report ({mode})", "", f"Run {run.url}, candidate `{run.candidate_tag}`, {run.date}.", ""]
    if outcome.parent is not None or outcome.parent_created:
        state = (
            "created"
            if outcome.parent_created and mode == "on"
            else ("would be created" if outcome.parent_created else "reused")
        )
        lines += [f"Daily parent `{parent_title(run.date)}`: {_md_link(outcome.parent, '')} {state}".rstrip(), ""]
    new = [(a, i) for a, i in outcome.created if a.related_to is None]
    reopened = [(a, i) for a, i in outcome.created if a.related_to is not None]
    already = [a for a in actions if a.kind == ALREADY_REPORTED]
    skipped = [a for a in actions if a.kind == SKIPPED_CLASS]
    unmapped = sorted({key for a in actions for key in a.unmapped})
    lines += [
        f"- Issues {would}created: {len(new)}",
        f"- Findings of closed issues {would}filed again: {len(reopened)}",
        f"- Open issues {would}commented: {len(outcome.commented)}",
        f"- Already reported in this run: {len(already)}",
        f"- Findings of classes not filed: {len(skipped)}",
        "",
    ]
    for action, issue in outcome.created:
        regressed = (
            f" (previously reported in {_md_link(action.related_to, '')}, now closed)" if action.related_to else ""
        )
        lines.append(f"- {created_verb} {_md_link(issue, action.title)}{regressed}")
    for action in outcome.commented:
        lines.append(
            f"- {commented_verb} {_md_link(action.target, '')}: " + ", ".join(f"`{key}`" for key in action.keys)
        )
    if skipped:
        counts: dict[str, int] = {}
        for action in skipped:
            counts[action.cls] = counts.get(action.cls, 0) + 1
        lines += ["", "Not filed: " + ", ".join(f"{cls} {n}" for cls, n in sorted(counts.items()))]
    if unmapped:
        lines += ["", "Unmapped domains:", *(f"- `{key}`" for key in unmapped)]
    return "\n".join(lines) + "\n"


def _issue_ref(issue: Issue | None) -> dict[str, str] | None:
    return None if issue is None else {"identifier": issue.identifier, "url": issue.url}


def _plan_json(actions: Sequence[Action]) -> str:
    entries = [
        {
            "kind": action.kind,
            "class": action.cls,
            "keys": action.keys,
            "fingerprints": action.fingerprints,
            "title": action.title,
            "labels": action.labels,
            "unmapped": action.unmapped,
            "target": _issue_ref(action.target),
            "related_to": _issue_ref(action.related_to),
        }
        for action in actions
    ]
    return json.dumps(entries, indent=2) + "\n"


def _load(name: str, filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    if spec is None or spec.loader is None:
        raise ImportError(f"{filename} not found next to linear_report.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _comma_list(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _date(value: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linear_report.py",
        description=(
            "File the findings of a release regression result.json in Linear: one daily parent issue, a child "
            "issue per new finding, a comment on an open issue with the same fingerprint, a new related issue "
            "when the earlier one was closed. dry-run reads Linear and writes nothing. Exit 1 on a Linear "
            "error, 2 on a usage error."
        ),
    )
    parser.add_argument("--result", required=True, type=Path)
    parser.add_argument("--run-date", required=True, type=_date, help="the Europe/Prague date of the run")
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--candidate-tag", required=True)
    parser.add_argument("--team-key", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--parent-labels", required=True, type=_comma_list)
    parser.add_argument("--child-labels", required=True, type=_comma_list)
    parser.add_argument("--classes", required=True, type=_comma_list, help="finding classes to file")
    parser.add_argument("--max-new", required=True, type=int)
    parser.add_argument("--upgrade-domain", required=True)
    parser.add_argument("--repo-url", required=True)
    parser.add_argument("--mode", required=True, choices=MODES)
    parser.add_argument("--token-env", required=True, help="the environment variable that holds the Linear key")
    parser.add_argument("--timeout-s", required=True, type=float)
    parser.add_argument("--summary-out", required=True, type=Path)
    parser.add_argument("--plan-out", required=True, type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        unknown = sorted(set(args.classes) - set(CLASS_LABEL))
        if unknown:
            raise UsageError(f"unknown finding class {', '.join(unknown)}")
        if args.max_new < 0:
            raise UsageError("--max-new must not be negative")
        token = os.environ.get(args.token_env, "").strip()
        if not token:
            raise UsageError(f"{args.token_env} is not set; the Linear report needs it")
        try:
            result = json.loads(args.result.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise UsageError(f"{args.result} is unreadable ({type(exc).__name__})") from None
        run_kind = result.get("run_kind") if isinstance(result, dict) else None
        if not isinstance(run_kind, str) or run_kind not in RUN_TITLE:
            raise UsageError(f"{args.result} has no run_kind of {' or '.join(sorted(RUN_TITLE))}")
    except UsageError as exc:
        print(f"::error::linear_report: {exc}")
        return EXIT_USAGE
    test_domain_for = _load("rc_linear_report_domains", "domains.py").domain_for
    domain_for = with_upgrade_domain(test_domain_for, args.upgrade_domain)
    run = Run(
        date=args.run_date,
        url=args.run_url,
        candidate_tag=args.candidate_tag,
        classes=args.classes,
        child_labels=args.child_labels,
        max_new=args.max_new,
        kind=run_kind,
        repo_url=args.repo_url.rstrip("/"),
    )
    findings = result.get("findings") or []
    client = Linear(token, args.timeout_s)
    try:
        filed = {fingerprint(f["key"]) for f in findings if f["class"] in run.classes}
        matches = {fp: find_matches(client, args.team_key, fp) for fp in sorted(filed)}
        actions = plan(findings, matches, run, domain_for)
        args.plan_out.write_text(_plan_json(actions), encoding="utf-8")
        outcome = execute(
            client,
            actions,
            run,
            Target(team_key=args.team_key, project_id=args.project_id, parent_labels=args.parent_labels),
            apply=args.mode == "on",
        )
        args.summary_out.write_text(render_summary(actions, outcome, run, args.mode), encoding="utf-8")
    except LinearError as exc:
        print(f"::error::linear_report: {exc}")
        return EXIT_LINEAR
    except OSError as exc:
        print(f"::error::linear_report: cannot write an output ({type(exc).__name__})")
        return EXIT_USAGE
    created, commented = len(outcome.created), len(outcome.commented)
    if args.mode == "on":
        print(f"linear_report: on, {created} created, {commented} commented")
    else:
        print(f"linear_report: {args.mode}, would create {created}, would comment {commented}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
