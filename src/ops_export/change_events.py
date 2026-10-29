from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import Any

WINDOW_DAYS = 90
RECENT_LIMIT = 500

CHANGE_KINDS: dict[str, str] = {
    "instance_config.update": "configuration",
    "instance.configure": "configuration",
    "agent.create": "agent",
    "agent.update": "agent",
    "agent.delete": "agent",
    "agent.duplicate": "agent",
    "agent.execution_profile.update": "agent",
    "agent.scope_update": "agent",
    "agent.tool_approvals.update": "agent",
    "agent.instructions.revise": "agent",
    "agent.instructions.restore": "agent",
    "agent.instructions.bind_artifact": "agent",
    "agent.instructions.unbind_artifact": "agent",
    "agent.share_added": "agent",
    "agent.share_removed": "agent",
    "agent_schedules.create": "agent",
    "agent_schedules.update": "agent",
    "agent_schedules.delete": "agent",
    "agent_prompt.bind": "prompt",
    "agent_prompt.unbind": "prompt",
    "prompt.update": "prompt",
    "prompt.delete": "prompt",
    "prompt.bind_git": "prompt",
    "prompt.source_set": "prompt",
    "collection.create": "documents",
    "collection.update": "documents",
    "collection.delete": "documents",
    "collection.file_add": "documents",
    "collection.file_delete": "documents",
    "collection.file_move": "documents",
    "collection.file_reingest": "documents",
    "collection.folder_reindex_requested": "documents",
    "knowledge_repository.created": "documents",
    "knowledge_repository.deleted": "documents",
    "knowledge_repository.pushed": "documents",
    "register_table": "data_sources",
    "table_registry.discover_and_register": "data_sources",
    "table_registry.docs_update": "data_sources",
    "data_package.add_table": "data_sources",
    "source_connection.create": "data_sources",
    "source_connection.update": "data_sources",
    "source_connection.delete": "data_sources",
    "semantic_model.create": "semantic",
    "semantic_model.update": "semantic",
    "semantic_model.delete": "semantic",
    "semantic_model.link_package": "semantic",
    "semantic_model.unlink_package": "semantic",
    "semantic_annotation.apply": "semantic",
    "semantic_annotation.retire": "semantic",
    "semantic_annotation.supersede": "semantic",
    "semantic_source.create": "semantic",
    "semantic_source.update": "semantic",
    "semantic_source.delete": "semantic",
    "metric_definition.upsert": "semantic",
    "metric_definition.import": "semantic",
    "metric_definition.delete": "semantic",
    "memory.proposal_decide": "memory_review",
    "memory.proposal_cosign": "memory_review",
    "memory.proposal_statement_edited": "memory_review",
    "memory.proposal_retargeted": "memory_review",
    "memory.proposals_merged": "memory_review",
    "memory.item_retire": "memory_review",
    "memory.item_restored": "memory_review",
    "memory.item_dismissed": "memory_review",
    "memory.open_question_answered": "memory_review",
    "memory.open_question_dismissed": "memory_review",
    "memory.source_gap_promoted": "memory_review",
    "memory_item.set_required": "memory_review",
    "memory_domain_suggestion.approve": "memory_review",
    "memory_domain_suggestion.reject": "memory_review",
    "corporate_memory.approve": "memory_review",
    "corporate_memory.reject": "memory_review",
    "corporate_memory.update_item": "memory_review",
    "marketplace.update": "skills",
    "marketplace.git_push": "skills",
}

DAILY_TABLE = "change_events_daily"
RECENT_TABLE = "change_events_recent"
TABLES = (DAILY_TABLE, RECENT_TABLE)


def _since() -> datetime:
    start = datetime.now(UTC).date() - timedelta(days=WINDOW_DAYS - 1)
    return datetime.combine(start, time.min, tzinfo=UTC)


def _own_domains() -> list[str]:
    from app.instance_config import get_allowed_domains

    return sorted({str(domain).strip().lower().lstrip("@") for domain in get_allowed_domains() if domain})


def read_rows(table: str) -> list[dict[str, Any]]:
    from src.repositories import ops_export_repo

    repo = ops_export_repo()
    since, domains = _since(), _own_domains()
    if table == DAILY_TABLE:
        return repo.change_events_daily(since=since, kinds=CHANGE_KINDS, own_domains=domains)
    if table == RECENT_TABLE:
        return repo.change_events_recent(since=since, kinds=CHANGE_KINDS, own_domains=domains, limit=RECENT_LIMIT)
    raise ValueError("not a change events table")
