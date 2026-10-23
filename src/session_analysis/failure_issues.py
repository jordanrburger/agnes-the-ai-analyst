from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

TRACKED_FAILURE_TYPES: tuple[str, ...] = ("tool_error", "capability_gap")
SYSTEM_REPORTER_ID = "system:session-analysis"
SOURCE_SURFACE = "session_analysis"
UNATTRIBUTED_TOOL = "unknown"
UNPLACED_SUBJECT = "unplaced"
_LINK_BUDGET = 6000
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


def cluster_subjects(row: dict[str, Any]) -> list[str]:
    return [subject for subject in _raw_subjects(row) if _SAFE_SUBJECT.match(subject)]


def _raw_subjects(row: dict[str, Any]) -> list[str]:
    if row.get("failure_type") == "capability_gap":
        return [str(row.get("topic_id") or UNPLACED_SUBJECT)]
    by_name = row.get("tool_error_count_by_name")
    if by_name is not None:
        return sorted(name for name, count in by_name.items() if count and name != UNATTRIBUTED_TOOL)
    tools = row.get("tools_used") or []
    if (row.get("tool_error_count") or 0) > 0 and len(tools) == 1:
        return [str(tools[0])]
    return []


def group_failures(rows: Iterable[dict[str, Any]]) -> dict[str, FailureCluster]:
    clusters: dict[str, FailureCluster] = {}
    for row in rows:
        failure_type = row.get("failure_type")
        if failure_type not in TRACKED_FAILURE_TYPES:
            continue
        for subject in cluster_subjects(row):
            cluster = clusters.setdefault(
                cluster_key(failure_type, subject), FailureCluster(failure_type=failure_type, subject=subject)
            )
            cluster.conversations.append(row)
    return clusters


def distinct_users(conversations: Sequence[dict[str, Any]]) -> int:
    return len({row["user_id"] for row in conversations if row.get("user_id")})


def meets_threshold(conversations: Sequence[dict[str, Any]], *, min_conversations: int, min_users: int) -> bool:
    return len(conversations) >= min_conversations and distinct_users(conversations) >= min_users


def conversation_link(base_url: str, row: dict[str, Any]) -> str:
    query = urlencode({"thread": row["thread_id"], "source": row["source"]})
    return f"{base_url.rstrip('/')}/admin/session-analysis?{query}"


def issue_kind(failure_type: str) -> str:
    return "request" if failure_type == "capability_gap" else "bug"


def _capability_scope(subject: str) -> str:
    return "unplaced conversations" if subject == UNPLACED_SUBJECT else f"Conversation Topic {subject}"


def issue_title(cluster: FailureCluster) -> str:
    if cluster.failure_type == "capability_gap":
        return f"Recurring capability gap in {_capability_scope(cluster.subject)}"[:200]
    return f"Recurring tool failure: {cluster.subject}"[:200]


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _what(cluster: FailureCluster) -> str:
    if cluster.failure_type == "capability_gap":
        return f"the assistant could not do what was asked (capability gap) in {_capability_scope(cluster.subject)}"
    return f"the tool `{cluster.subject}` failed"


def _links(conversations: Sequence[dict[str, Any]], base_url: str, limit: int) -> list[str]:
    newest = sorted(conversations, key=lambda row: row["ended_at"], reverse=True)
    lines: list[str] = []
    used = 0
    for row in newest[:limit]:
        ended = row.get("ended_at")
        when = f" ({ended:%Y-%m-%d})" if isinstance(ended, datetime) else ""
        line = f"- {conversation_link(base_url, row)}{when}"
        if used + len(line) + 1 > _LINK_BUDGET:
            break
        lines.append(line)
        used += len(line) + 1
    if len(newest) > len(lines):
        lines.append(f"- and {len(newest) - len(lines)} more")
    return lines


def issue_body(
    cluster: FailureCluster,
    conversations: Sequence[dict[str, Any]],
    *,
    window_days: int,
    base_url: str,
    link_limit: int,
    previous: dict[str, Any] | None = None,
) -> str:
    lines = [
        (
            f"Session analysis found {_count(len(conversations), 'conversation')} from "
            f"{_count(distinct_users(conversations), 'user')} in the last {window_days} days where {_what(cluster)}."
        ),
    ]
    if previous is not None:
        lines += ["", f"Issue #{previous['number']} covered this before and was closed; it has recurred since."]
    lines += ["", "Conversations (open as an administrator of this instance):"]
    lines += _links(conversations, base_url, link_limit)
    lines += [
        "",
        "Filed automatically by session analysis. Later failing conversations are added here as comments.",
    ]
    return "\n".join(lines)


def evidence_comment(
    cluster: FailureCluster, conversations: Sequence[dict[str, Any]], *, base_url: str, link_limit: int
) -> str:
    lines = [f"{_count(len(conversations), 'more conversation')} where {_what(cluster)}."]
    lines += ["", "Conversations:"] + _links(conversations, base_url, link_limit)
    return "\n".join(lines)


def issue_closed_at(issue: dict[str, Any]) -> datetime | None:
    if issue.get("status") == "resolved":
        return issue.get("resolved_at") or issue.get("updated_at")
    if issue.get("external_replies_closed"):
        return issue.get("external_updated_at") or issue.get("updated_at")
    return None
