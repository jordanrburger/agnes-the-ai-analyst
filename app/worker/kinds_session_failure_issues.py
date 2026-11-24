from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import absolute_http_origin, get_public_url, get_session_analysis_failure_issues_config
from app.version import APP_VERSION
from src.audit_helpers import log_safe
from src.repositories import (
    RequiresPostgresBackend,
    issue_reports_repo,
    session_facets_repo,
    session_failure_issues_repo,
)
from src.session_analysis.deterministic import FILING_SIGNATURES
from src.session_analysis.failure_issues import (
    SIGNALS_SURFACE,
    SYSTEM_REPORTER_ID,
    TRACKED_FAILURE_TYPES,
    FailureCluster,
    evidence_comment,
    evidence_key,
    filing_failure_types,
    group_failures,
    issue_body,
    issue_closed_at,
    issue_context,
    issue_title,
    meets_threshold,
)

logger = logging.getLogger(__name__)


def run(*, now: datetime | None = None) -> dict[str, Any]:
    cfg = get_session_analysis_failure_issues_config()
    if cfg is None:
        return {"status": "skipped", "reason": "disabled"}
    try:
        facets = session_facets_repo()
        links = session_failure_issues_repo()
        issues = issue_reports_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires_postgres_backend"}

    with links.exclusive_run() as acquired:
        if not acquired:
            return {"status": "skipped", "reason": "already_running"}
        now = now or datetime.now(UTC)
        since = now - timedelta(days=cfg["window_days"])
        clusters = group_failures(
            facets.failing_conversations(TRACKED_FAILURE_TYPES, since, FILING_SIGNATURES),
            known_tool_names(),
            state_changing_tools(),
        )
        base_url = absolute_http_origin(get_public_url())
        taken = links.attached_to_open_issues(SYSTEM_REPORTER_ID, SIGNALS_SURFACE, filing_failure_types(), since)
        filed = appended = 0
        for cluster in clusters.values():
            cluster.conversations = [
                row for row in cluster.conversations if taken.get(evidence_key(row), cluster.key) == cluster.key
            ]
            outcome = _process(cluster, cfg=cfg, since=since, now=now, base_url=base_url, links=links, issues=issues)
            for key, owner in _claimed(cluster, since=since, links=links, issues=issues).items():
                taken.setdefault(key, owner)
            filed += outcome == "filed"
            appended += outcome == "appended"
    return {"status": "ok", "clusters": len(clusters), "filed": filed, "appended": appended}


_MCP_SERVERS = ("agnes", "agnes-foundation", "host")


def _registry_tool_names(*, mutating_only: bool = False) -> set[str]:
    from src.repositories import mcp_sources_repo, tool_registry_repo

    try:
        sources = {str(row["id"]): str(row["name"]) for row in mcp_sources_repo().list_all() if row.get("name")}
        rows = tool_registry_repo().list_all()
    except RequiresPostgresBackend:
        return set()
    names: set[str] = set()
    for row in rows:
        if mutating_only and not row.get("mutating"):
            continue
        exposed = str(row.get("exposed_name") or "")
        if not exposed:
            continue
        names.add(exposed)
        source = sources.get(str(row.get("source_id") or ""))
        if source:
            names.update({f"{source}.{exposed}", f"{source}_{exposed}"})
    return names


def known_tool_names() -> Callable[[str], bool]:
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
    from app.chat.copilot_runtime import _NATIVE_TOOLS
    from app.chat.runner import _BUILTIN_GATES

    native = {*_BUILTIN_GATES, *_NATIVE_TOOLS.values(), "unauthorized_tool"}
    mcp_tools = {*FOUNDATION_TOOL_NAMES, *_registry_tool_names()}

    def known(name: str) -> bool:
        if name in native:
            return True
        if not name.startswith("mcp__"):
            return False
        server, _, tool = name.removeprefix("mcp__").partition("__")
        return server in _MCP_SERVERS and tool in mcp_tools

    return known


def _declared_writes(server: Any) -> set[str]:
    return {
        tool.name
        for tool in server._tool_manager.list_tools()
        if tool.annotations is not None and tool.annotations.read_only_hint is False
    }


def _served_passthrough_writes(server: Any) -> set[str]:
    from app.api.mcp.tools_generator import passthrough_catalog

    try:
        catalog = passthrough_catalog(lambda name: server._tool_manager.get_tool(name) is not None)
    except RequiresPostgresBackend:
        return set()
    return {name for name, row in catalog.serveable.items() if row.get("mutating")}


def state_changing_tools() -> Callable[[str], bool]:
    from app.api import mcp_http
    from cli.mcp import server as stdio

    writes = {
        "agnes": _declared_writes(stdio.mcp) | _registry_tool_names(mutating_only=True),
        "agnes-foundation": _declared_writes(mcp_http.mcp) | _served_passthrough_writes(mcp_http.mcp),
    }

    def changes_state(name: str) -> bool:
        if not name.startswith("mcp__"):
            return False
        server, _, tool = name.removeprefix("mcp__").partition("__")
        return tool in writes.get(server, set())

    return changes_state


def _claimed(cluster: FailureCluster, *, since: datetime, links: Any, issues: Any) -> dict[str, str]:
    link = links.get(cluster.key)
    issue = issues.get(link["issue_id"]) if link else None
    if issue is None or issue.get("source_surface") != SIGNALS_SURFACE or issue_closed_at(issue) is not None:
        return {}
    attached = link.get("attached") or {}
    return {key: cluster.key for key, seen in attached.items() if datetime.fromisoformat(seen) >= since}


def _process(
    cluster: FailureCluster,
    *,
    cfg: dict[str, int],
    since: datetime,
    now: datetime,
    base_url: str,
    links: Any,
    issues: Any,
) -> str | None:
    link = links.get(cluster.key)
    issue = issues.get(link["issue_id"]) if link else None
    if issue is not None and issue.get("source_surface") != SIGNALS_SURFACE:
        issue = None
    if issue is None or issue_closed_at(issue) is not None:
        orphan = links.open_issue_for(cluster.key, SYSTEM_REPORTER_ID, SIGNALS_SURFACE)
        if orphan is not None:
            _adopt(cluster, orphan, now=now, links=links)
            link, issue = links.get(cluster.key), orphan
    if issue is not None and issue_closed_at(issue) is None:
        outcome = _append(
            cluster,
            link=link,
            issue=issue,
            since=since,
            now=now,
            links=links,
            issues=issues,
        )
        if outcome != "replies_closed":
            return outcome
        issue = issues.get(issue["id"]) or issue
    closed_at = issue_closed_at(issue) if issue is not None else None
    candidates = [row for row in cluster.conversations if closed_at is None or row["ended_at"] > closed_at]
    if not meets_threshold(candidates, min_conversations=cfg["min_conversations"], min_users=cfg["min_users"]):
        return None
    _file(cluster, candidates, previous=issue, cfg=cfg, now=now, base_url=base_url, links=links, issues=issues)
    return "filed"


def _append(
    cluster: FailureCluster,
    *,
    link: dict[str, Any],
    issue: dict[str, Any],
    since: datetime,
    now: datetime,
    links: Any,
    issues: Any,
) -> str | None:
    from src.repositories.issue_reports_pg import IssueRepliesClosed

    stored = link.get("attached") or {}
    attached = {key: seen for key, seen in stored.items() if datetime.fromisoformat(seen) >= since}
    new = [row for row in cluster.conversations if evidence_key(row) not in attached]
    if not new:
        if attached != stored:
            links.set_attached(cluster.key, attached, now=now)
        return None
    body = evidence_comment(cluster, new, build=APP_VERSION)
    attached.update({evidence_key(row): _stamp(row) for row in new})
    links.record_conversations(issue["id"], new, now=now)
    links.set_attached(cluster.key, attached, now=now)
    try:
        comment = issues.add_comment(
            issue["id"], author_id=SYSTEM_REPORTER_ID, author_email=None, author_kind="reporter", body=body
        )
    except IssueRepliesClosed:
        return "replies_closed"
    log_safe(
        user_id=SYSTEM_REPORTER_ID,
        action="session_analysis.failure_issue.evidence_appended",
        resource=issue["id"],
        params={"cluster": cluster.key, "conversations": len(new)},
        client_kind="system",
    )
    _mirror_comment(comment)
    return "appended"


def _file(
    cluster: FailureCluster,
    conversations: list[dict[str, Any]],
    *,
    previous: dict[str, Any] | None,
    cfg: dict[str, int],
    now: datetime,
    base_url: str,
    links: Any,
    issues: Any,
) -> None:
    row = issues.create(
        title=issue_title(cluster),
        body=issue_body(
            cluster,
            conversations,
            window_days=cfg["window_days"],
            previous=previous,
            build=APP_VERSION,
        ),
        kind="bug",
        created_by=SYSTEM_REPORTER_ID,
        created_by_email=None,
        source_surface=SIGNALS_SURFACE,
        page_url=None,
        context=issue_context(cluster, conversations, APP_VERSION),
    )
    links.record_conversations(row["id"], conversations, now=now)
    links.link(
        cluster_key=cluster.key,
        failure_type=cluster.failure_type,
        subject=cluster.subject,
        issue_id=row["id"],
        attached={evidence_key(r): _stamp(r) for r in conversations},
        now=now,
    )
    log_safe(
        user_id=SYSTEM_REPORTER_ID,
        action="session_analysis.failure_issue.filed",
        resource=row["id"],
        params={
            "cluster": cluster.key,
            "conversations": len(conversations),
            "previous_issue": previous["id"] if previous else None,
        },
        client_kind="system",
    )
    _mirror_report(row, base_url=base_url)


def _adopt(cluster: FailureCluster, issue: dict[str, Any], *, now: datetime, links: Any) -> None:
    earlier = [r for r in cluster.conversations if r["ended_at"] <= issue["created_at"]]
    links.record_conversations(issue["id"], earlier, now=now)
    links.link(
        cluster_key=cluster.key,
        failure_type=cluster.failure_type,
        subject=cluster.subject,
        issue_id=issue["id"],
        attached={evidence_key(r): _stamp(r) for r in earlier},
        now=now,
    )


def _stamp(row: dict[str, Any]) -> str:
    return row["ended_at"].isoformat()


def _mirror_report(row: dict[str, Any], *, base_url: str) -> None:
    from app.auth.super_admin import super_admin_mode
    from app.services.issue_notifier import notify_issue_filed
    from app.services.support_sender import deliver_report

    if super_admin_mode():
        return

    try:
        if notify_issue_filed(row, public_base_url=base_url):
            issue_reports_repo().mark_webhook_delivered(row["id"])
    except Exception:
        logger.exception("operator mirror failed for issue %s", row["id"])
    try:
        deliver_report(row["id"])
    except Exception:
        logger.exception("support mirror failed for issue %s; the retry worker will pick it up", row["id"])


def _mirror_comment(comment: dict[str, Any]) -> None:
    from app.services.support_sender import deliver_comment

    try:
        deliver_comment(comment)
    except Exception:
        logger.exception("support mirror failed for comment %s; the retry worker will pick it up", comment.get("id"))
