from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from src.session_analysis.deterministic import FAILURE_SIGNATURES, FILING_SIGNATURES

TRACKED_FAILURE_TYPES: tuple[str, ...] = ("tool_error",)
PLATFORM = "platform"
_KNOWN_CODES = frozenset(code for code, _files in FAILURE_SIGNATURES)
SYSTEM_REPORTER_ID = "system:session-analysis"
SOURCE_SURFACE = "session_analysis"
SIGNALS_SURFACE = "session_analysis_signals"
UNATTRIBUTED_TOOL = "unknown"
UNREGISTERED_TOOL = "unregistered_tool"
UNATTENDED_DENIED = "unattended_denied"
REFUSED_WRITE_CODES = frozenset({UNATTENDED_DENIED, "not_declared_read_only"})
_SAFE_SUBJECT = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z")


@dataclass
class FailureCluster:
    failure_type: str
    subject: str
    conversations: list[dict[str, Any]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return cluster_key(self.failure_type, self.subject)


def cluster_key(failure_type: str, subject: str) -> str:
    return f"{failure_type}:{subject}"


def evidence_key(row: dict[str, Any]) -> str:
    return f"{row['source']}:{row['thread_id']}"


def platform_code(row: dict[str, Any]) -> str | None:
    found = row.get("failure_signatures") or {}
    return next((code for code in FILING_SIGNATURES if code in found), None)


def cluster_subjects(row: dict[str, Any]) -> list[str]:
    return [subject for subject in _raw_subjects(row) if _SAFE_SUBJECT.match(subject)]


def _raw_subjects(row: dict[str, Any]) -> list[str]:
    by_name = row.get("tool_error_count_by_name")
    if by_name is not None:
        return sorted(name for name, count in by_name.items() if count and name != UNATTRIBUTED_TOOL)
    tools = row.get("tools_used") or []
    if (row.get("tool_error_count") or 0) > 0 and len(tools) == 1:
        return [str(tools[0])]
    return []


def _row_clusters(row: dict[str, Any]) -> list[tuple[str, str]]:
    code = platform_code(row)
    if code is not None:
        return [(PLATFORM, code)]
    if row.get("failure_type") in TRACKED_FAILURE_TYPES:
        return [(str(row["failure_type"]), subject) for subject in cluster_subjects(row)]
    return []


def filing_failure_types() -> tuple[str, ...]:
    return (PLATFORM, *TRACKED_FAILURE_TYPES)


def _priority(cluster: FailureCluster) -> tuple[int, str]:
    if cluster.failure_type == PLATFORM:
        return FILING_SIGNATURES.index(cluster.subject), cluster.subject
    return len(FILING_SIGNATURES), cluster.subject


def _named(name: str, known_tool: Callable[[str], bool]) -> str:
    return name if name == UNATTRIBUTED_TOOL or known_tool(name) else UNREGISTERED_TOOL


def with_known_tools(row: dict[str, Any], known_tool: Callable[[str], bool]) -> dict[str, Any]:
    by_name: Counter[str] | None = None
    if row.get("tool_error_count_by_name") is not None:
        by_name = Counter()
        for name, count in row["tool_error_count_by_name"].items():
            by_name[_named(name, known_tool)] += count
    signatures = {
        code: sorted({_named(name, known_tool) for name in tools})
        for code, tools in (row.get("failure_signatures") or {}).items()
    }
    return {
        **row,
        "tools_used": [_named(name, known_tool) for name in row.get("tools_used") or []],
        "tool_error_count_by_name": dict(by_name) if by_name is not None else None,
        "failure_signatures": signatures,
    }


def without_refused_writes(row: dict[str, Any], changes_state: Callable[[str], bool]) -> dict[str, Any]:
    signatures = row.get("failure_signatures") or {}
    refused = {tool for tool in signatures.get(UNATTENDED_DENIED, ()) if changes_state(tool)}
    if not refused:
        return row
    kept: dict[str, Any] = {}
    for code, tools in signatures.items():
        if code not in REFUSED_WRITE_CODES:
            kept[code] = tools
        elif remaining := [tool for tool in tools if tool not in refused]:
            kept[code] = remaining
    by_name = row.get("tool_error_count_by_name")
    if by_name is not None:
        by_name = {name: count - (name in refused) for name, count in by_name.items()}
        by_name = {name: count for name, count in by_name.items() if count > 0}
    return {**row, "failure_signatures": kept, "tool_error_count_by_name": by_name}


def group_failures(
    rows: Iterable[dict[str, Any]], known_tool: Callable[[str], bool], changes_state: Callable[[str], bool]
) -> dict[str, FailureCluster]:
    clusters: dict[str, FailureCluster] = {}
    for raw in rows:
        row = with_known_tools(without_refused_writes(raw, changes_state), known_tool)
        for failure_type, subject in _row_clusters(row):
            cluster = clusters.setdefault(
                cluster_key(failure_type, subject), FailureCluster(failure_type=failure_type, subject=subject)
            )
            cluster.conversations.append(row)
    return {cluster.key: cluster for cluster in sorted(clusters.values(), key=_priority)}


def distinct_users(conversations: Sequence[dict[str, Any]]) -> int:
    return len({row["user_id"] for row in conversations if row.get("user_id")})


def meets_threshold(conversations: Sequence[dict[str, Any]], *, min_conversations: int, min_users: int) -> bool:
    return len(conversations) >= min_conversations and distinct_users(conversations) >= min_users


def conversation_link(base_url: str, row: dict[str, Any]) -> str:
    query = urlencode({"thread": row["thread_id"], "source": row["source"]})
    return f"{base_url.rstrip('/')}/admin/session-analysis?{query}"


def issue_title(cluster: FailureCluster) -> str:
    if cluster.failure_type == PLATFORM:
        return f"Recurring platform failure: {cluster.subject}"
    return f"Recurring tool failure: {cluster.subject}"[:200]


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _what(cluster: FailureCluster) -> str:
    if cluster.failure_type == PLATFORM:
        return f"Agnes returned `{cluster.subject}`"
    return f"the tool `{cluster.subject}` failed"


def _tally(values: Iterable[str]) -> str:
    return ", ".join(f"{value} {n}" for value, n in sorted(Counter(values).items()))


def _signatures(row: dict[str, Any]) -> dict[str, list[str]]:
    return {code: tools for code, tools in (row.get("failure_signatures") or {}).items() if code in _KNOWN_CODES}


def cluster_tools(cluster: FailureCluster, conversations: Sequence[dict[str, Any]]) -> list[str]:
    if cluster.failure_type != PLATFORM:
        return [cluster.subject]
    names = {tool for row in conversations for tool in _signatures(row).get(cluster.subject, [])}
    return sorted(name for name in names if _SAFE_SUBJECT.match(name))


def other_codes(cluster: FailureCluster, conversations: Sequence[dict[str, Any]]) -> dict[str, int]:
    found = Counter(code for row in conversations for code in _signatures(row) if code != cluster.subject)
    return dict(sorted(found.items()))


def started_by(conversations: Sequence[dict[str, Any]]) -> dict[str, int]:
    return dict(sorted(Counter(str(row.get("started_by") or "person") for row in conversations).items()))


def runtimes(conversations: Sequence[dict[str, Any]]) -> dict[str, int]:
    return dict(sorted(Counter("routed" if row.get("routed") else "native" for row in conversations).items()))


def safe_build(build: str | None) -> str | None:
    return build if build and _SAFE_SUBJECT.match(build) else None


def _signal_lines(cluster: FailureCluster, conversations: Sequence[dict[str, Any]], build: str | None) -> list[str]:
    lines: list[str] = []
    tools = cluster_tools(cluster, conversations)
    if cluster.failure_type == PLATFORM and tools:
        lines.append("- Tools that returned it: " + ", ".join(f"`{tool}`" for tool in tools))
    others = other_codes(cluster, conversations)
    if others:
        lines.append("- Other codes in these conversations: " + ", ".join(f"`{c}` ({n})" for c, n in others.items()))
    lines.append(f"- Started by: {_tally(str(row.get('started_by') or 'person') for row in conversations)}")
    lines.append(f"- Runtime: {_tally('routed' if row.get('routed') else 'native' for row in conversations)}")
    if safe_build(build):
        lines.append(f"- Build: `{build}`")
    return lines


def issue_context(
    cluster: FailureCluster, conversations: Sequence[dict[str, Any]], build: str | None
) -> dict[str, Any]:
    return {
        "session_analysis_cluster": cluster.key,
        "failure_type": cluster.failure_type,
        "subject": cluster.subject,
        "conversations": len(conversations),
        "users": distinct_users(conversations),
        "tools": cluster_tools(cluster, conversations),
        "other_codes": other_codes(cluster, conversations),
        "started_by": started_by(conversations),
        "runtime": runtimes(conversations),
        "build": safe_build(build),
    }


def issue_body(
    cluster: FailureCluster,
    conversations: Sequence[dict[str, Any]],
    *,
    window_days: int,
    previous: dict[str, Any] | None = None,
    build: str | None = None,
) -> str:
    lines = [
        (
            f"Session analysis found {_count(len(conversations), 'conversation')} from "
            f"{_count(distinct_users(conversations), 'user')} in the last {window_days} days where {_what(cluster)}."
        ),
        "",
        *_signal_lines(cluster, conversations, build),
    ]
    if previous is not None:
        lines += ["", f"Issue #{previous['number']} covered this before and was closed; it has recurred since."]
    lines += [
        "",
        "The conversations are listed on this report's panel in Agnes, for people with Transcript access.",
        "Filed automatically by session analysis. Later failing conversations are added here as comments.",
    ]
    return "\n".join(lines)


def evidence_comment(
    cluster: FailureCluster, conversations: Sequence[dict[str, Any]], *, build: str | None = None
) -> str:
    lines = [f"{_count(len(conversations), 'more conversation')} where {_what(cluster)}.", ""]
    lines += _signal_lines(cluster, conversations, build)
    return "\n".join(lines)


def panel_conversations(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "source": row["source"],
            "thread_id": row["thread_id"],
            "ended_at": row["ended_at"].isoformat(),
            "href": conversation_link("", row),
        }
        for row in rows
    ]


def issue_closed_at(issue: dict[str, Any]) -> datetime | None:
    if issue.get("status") == "resolved":
        return issue.get("resolved_at") or issue.get("updated_at")
    if issue.get("external_replies_closed"):
        return issue.get("external_updated_at") or issue.get("updated_at")
    return None
