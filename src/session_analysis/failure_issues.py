from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

TRACKED_FAILURE_TYPES: tuple[str, ...] = ("tool_error", "capability_gap")
SYSTEM_REPORTER_ID = "system:session-analysis"
SOURCE_SURFACE = "session_analysis"
UNATTRIBUTED_TOOL = "unknown"
_MAX_DETAILS = 5
_MAX_DETAIL_CHARS = 300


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
    if row.get("failure_type") == "capability_gap":
        return [str(row.get("task_category") or "other")]
    by_name = row.get("tool_error_count_by_name") or {}
    named = sorted(name for name, count in by_name.items() if count and name != UNATTRIBUTED_TOOL)
    if named:
        return named
    tools = row.get("tools_used") or []
    if not by_name and (row.get("tool_error_count") or 0) > 0 and len(tools) == 1:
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


def issue_title(cluster: FailureCluster) -> str:
    if cluster.failure_type == "capability_gap":
        return f"Recurring capability gap in {cluster.subject} conversations"[:200]
    return f"Recurring tool failure: {cluster.subject}"[:200]


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _what(cluster: FailureCluster) -> str:
    if cluster.failure_type == "capability_gap":
        return f"the assistant could not do what was asked (capability gap) in `{cluster.subject}` conversations"
    return f"the tool `{cluster.subject}` failed"


def _details(conversations: Sequence[dict[str, Any]]) -> list[str]:
    seen: list[str] = []
    for row in reversed(conversations):
        detail = " ".join(str(row.get("failure_detail") or "").split())[:_MAX_DETAIL_CHARS]
        if detail and detail not in seen:
            seen.append(detail)
        if len(seen) >= _MAX_DETAILS:
            break
    return seen


def _links(conversations: Sequence[dict[str, Any]], base_url: str, limit: int) -> list[str]:
    newest = sorted(conversations, key=lambda row: row["ended_at"], reverse=True)
    lines = []
    for row in newest[:limit]:
        ended = row.get("ended_at")
        when = f" ({ended:%Y-%m-%d})" if isinstance(ended, datetime) else ""
        lines.append(f"- {conversation_link(base_url, row)}{when}")
    if len(newest) > limit:
        lines.append(f"- and {len(newest) - limit} more")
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
    details = _details(conversations)
    if details:
        lines += ["", "What the conversations report:"] + [f"- {detail}" for detail in details]
    lines += ["", "Conversations (open as an administrator of this instance):"]
    lines += _links(conversations, base_url, link_limit)
    lines += [
        "",
        "Filed automatically by session analysis. Later failing conversations are added here as comments.",
    ]
    return "\n".join(lines)[:8000]


def evidence_comment(
    cluster: FailureCluster, conversations: Sequence[dict[str, Any]], *, base_url: str, link_limit: int
) -> str:
    lines = [f"{_count(len(conversations), 'more conversation')} where {_what(cluster)}."]
    details = _details(conversations)
    if details:
        lines += ["", "What they report:"] + [f"- {detail}" for detail in details]
    lines += ["", "Conversations:"] + _links(conversations, base_url, link_limit)
    return "\n".join(lines)[:8000]


def issue_closed_at(issue: dict[str, Any]) -> datetime | None:
    if issue.get("status") == "resolved":
        return issue.get("resolved_at") or issue.get("updated_at")
    if issue.get("external_replies_closed"):
        return issue.get("external_updated_at") or issue.get("updated_at")
    return None
