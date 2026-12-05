from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

WIRE_VERSION = 1
MARKER = "mirrored_from"
LEDGER = "facets-store"

USER = "user"
EMAIL = "email"
GROUP = "group"
AGENT = "agent"
DOMAIN = "domain"
DOMAIN_LIST = "domain_list"
SCOPE = "scope"
IDENTITY = "identity"
PROPOSAL_PAYLOAD = "proposal_payload"
LEDGER_HASH = "ledger_hash"
REF_KINDS = frozenset({USER, EMAIL, GROUP, AGENT, DOMAIN, DOMAIN_LIST, SCOPE, IDENTITY, PROPOSAL_PAYLOAD, LEDGER_HASH})


@dataclass(frozen=True)
class Child:
    name: str
    table: str
    key: tuple[str, ...]
    columns: tuple[str, ...]
    join: str
    refs: Mapping[str, str] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    marked: bool = False
    tagged: bool = False
    generated_key: bool = False
    where: str = ""


@dataclass(frozen=True)
class Root:
    name: str
    table: str
    key: str
    columns: tuple[str, ...]
    source: str
    keep: str
    cursor: str
    settled: str = ""
    window: str = ""
    refs: Mapping[str, str] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    children: tuple[Child, ...] = ()
    page_size: int = 200
    part: int = 1


def _held(source: str, thread: str) -> str:
    decided = "coalesce(sc.override_decision, sc.decision)"
    return (
        "not exists (select 1 from session_classification sc "
        f"where sc.source = '{source}' and sc.thread_id = {thread} and (sc.purged_at is not null or "
        f"(case when sc.owner_restricted and {decided} = 'normal' then 'restrict' else {decided} end) <> 'normal'))"
    )


def _telemetry_keep(t: str) -> str:
    return (
        f"{t}.{MARKER} is null and {t}.has_telemetry and {t}.owner_user_id is not null "
        f"and {t}.legacy_key is not null and coalesce({t}.owner_source, '') <> 'client' "
        f"and not exists (select 1 from private_client_sessions pc where pc.client_session_id = {t}.client_session_id) "
        f"and {_held('analyst', f'{t}.client_session_id')} "
        "and (not cast(:mirror_strict as boolean) or exists (select 1 from session_classification rated "
        f"where rated.source = 'analyst' and rated.thread_id = {t}.client_session_id))"
    )


def _telemetry_settled(t: str, p: str) -> str:
    return f"substring({p}.file_hash from '^v[0-9]+:([^#]*)') = ('r' || {t}.revision || ':' || {t}.owner_user_id)"


def _chat_keep(t: str) -> str:
    return (
        f"{t}.{MARKER} is null and {t}.test_run_id is null and {t}.brain_score_run_id is null "
        f"and {t}.private_since is null and not coalesce({t}.memory_off, false) "
        f"and {_held('chat', f'{t}.id')}"
    )


def _chat_settled(t: str, f: str) -> str:
    return f"{f}.test_run_id is null and {f}.extracted_at >= coalesce({t}.last_message_at, {t}.started_at)"


SINCE = "cast(:mirror_since as timestamptz)"


def _telemetry_active(t: str) -> str:
    return f"coalesce({t}.last_event_at, {t}.last_received_at) >= {SINCE}"


def _chat_active(t: str) -> str:
    return f"coalesce({t}.last_message_at, {t}.started_at) >= {SINCE}"


def _thread_in_window(source: str, thread: str) -> str:
    return (
        f"({source} not in ('chat', 'analyst') "
        f"or ({source} = 'chat' and exists (select 1 from chat_sessions ws where ws.id = {thread} and {_chat_active('ws')})) "
        f"or ({source} = 'analyst' and exists (select 1 from client_sessions ws "
        f"where ws.client_session_id = {thread} and {_telemetry_active('ws')})))"
    )


def thread_eligible(source: str, thread: str) -> str:
    return (
        f"(({source} = 'chat' and exists (select 1 from chat_sessions mt where mt.id = {thread} and {_chat_keep('mt')})) "
        f"or ({source} = 'analyst' and exists (select 1 from client_sessions ms "
        f"where ms.client_session_id = {thread} and {_telemetry_keep('ms')})) "
        f"or {source} not in ('chat', 'analyst'))"
    )


def _asked_by_eligible_signal(key: str) -> str:
    folded = "lower(regexp_replace(btrim(qs.subject), '\\s+', ' ', 'g'))"
    return (
        f"exists (select 1 from memory_signals qs where {folded} = {key} and qs.{MARKER} is null "
        f"and qs.test_run_id is null and qs.withdrawn_at is null and {thread_eligible('qs.source', 'qs.thread_id')})"
    )


def _session_children(source: str, thread: str) -> tuple[Child, ...]:
    on = f"c.source = '{source}' and c.thread_id = {thread}"
    return (
        Child(
            name="session_facets",
            table="session_facets",
            key=("source", "thread_id"),
            columns=(
                "source",
                "thread_id",
                "conversation_start",
                "conversation_end",
                "extracted_at",
                "model",
                "prompt_version",
                "conversation_language",
                "contains_code",
                "tools_used",
                "tool_count_by_name",
                "tool_error_count",
                "last_message_role",
                "assistant_responded_after_last_tool",
                "final_assistant_message_complete",
                "is_very_short_conversation",
                "is_very_long_conversation",
                "abandonment_risk_score",
                "task_summary",
                "task_label",
                "task_category",
                "outcome_type",
                "improvement_suggestion",
                "conversation_completed",
                "user_acknowledgment",
                "follow_up_question",
                "task_completed",
                "estimated_satisfaction",
                "user_sentiment",
                "task_success_confidence",
                "explicit_feedback",
                "task_succeeded",
                "failure_type",
                "failure_detail",
                "failure_category",
                "is_technical_failure",
                "success_signal_source",
                "turn_count",
                "message_count",
                "tool_call_count",
                "total_tokens",
                "total_cost",
                "llm_failure_type",
                "llm_failure_detail",
                "feedback_seen_at",
                "knowledge_signals",
                "is_probe",
                "user_id",
                "agent_id",
                "tool_error_count_by_name",
                "correct_refusal",
                "failure_signatures",
                "reconcile_version",
                "agnes_release",
                "brain_definitions",
            ),
            join=on,
            refs={"user_id": USER, "agent_id": AGENT},
            marked=True,
            tagged=True,
        ),
        Child(
            name="session_classification",
            table="session_classification",
            key=("source", "thread_id"),
            columns=(
                "source",
                "thread_id",
                "user_id",
                "decision",
                "thresholds_version",
                "model",
                "conversation_end",
                "classified_at",
                "override_decision",
                "override_by",
                "override_at",
                "purged_at",
                "owner_restricted",
                "provider",
                "status",
                "attempts",
                "error",
                "error_mark",
                "categories",
                "extras",
                "versions",
                "checked",
                "checked_chars",
                "rated_at",
                "last_event_at",
                "erase_due_at",
                "content_seen_at",
                "attempted_at",
            ),
            join=on,
            refs={"user_id": USER, "override_by": USER},
        ),
        Child(
            name="session_classification_history",
            table="session_classification_history",
            key=("id",),
            columns=(
                "id",
                "source",
                "thread_id",
                "user_id",
                "rated_at",
                "provider",
                "status",
                "categories",
                "versions",
                "decision",
            ),
            join=on,
            refs={"user_id": USER},
            generated_key=True,
        ),
        Child(
            name="fast_path_decisions",
            table="fast_path_decisions",
            key=("source", "thread_id", "turn_index"),
            columns=(
                "source",
                "thread_id",
                "turn_index",
                "user_id",
                "decided_at",
                "score",
                "cutoff",
                "catch_target",
                "flagged",
                "skipped_reason",
                "head_version",
                "model",
                "language",
                "latency_ms",
                "analysed_at",
                "analysis_status",
                "fast_signals",
                "improved_at",
                "proposal_ids",
            ),
            join=on,
            refs={"user_id": USER},
            tagged=True,
        ),
        Child(
            name="session_facet_embeddings",
            table="session_facet_embeddings",
            key=("source", "thread_id", "embedding_model"),
            columns=(
                "source",
                "thread_id",
                "text_sha256",
                "embedding_version",
                "embedding",
                "embedded_at",
                "embedding_model",
            ),
            join=on,
            tagged=True,
        ),
        Child(
            name="memory_signal_captures",
            table="memory_signal_captures",
            key=("source", "thread_id", "prompt_version"),
            columns=(
                "source",
                "thread_id",
                "prompt_version",
                "conversation_end",
                "status",
                "attempts",
                "knowledge_signals",
                "updated_at",
                "consumed_end",
            ),
            join=on,
            tagged=True,
        ),
    )


CLIENT_SESSIONS = Root(
    name="client_sessions",
    table="client_sessions",
    key="id",
    columns=(
        "id",
        "client",
        "client_session_id",
        "part",
        "owner_user_id",
        "owner_source",
        "identity_id",
        "legacy_key",
        "has_telemetry",
        "has_file",
        "first_event_at",
        "last_event_at",
        "first_received_at",
        "last_received_at",
        "revision",
        "events",
        "os_type",
        "last_telemetry_at",
        "folder",
        "projection_full",
        "organization_id",
    ),
    source="client_sessions t join session_processor_state p "
    f"on p.processor_name = '{LEDGER}' and p.session_file = t.legacy_key",
    keep=_telemetry_keep("t"),
    settled=_telemetry_settled("t", "p"),
    window=_telemetry_active("t"),
    cursor="greatest(t.last_received_at, p.processed_at)",
    refs={"owner_user_id": USER, "identity_id": IDENTITY},
    required=("owner_user_id",),
    page_size=25,
    children=(
        Child(
            name="client_session_events",
            table="client_session_events",
            key=("part", "session_id", "event_key"),
            columns=(
                "part",
                "session_id",
                "event_key",
                "occurred_at",
                "rank",
                "seq",
                "kind",
                "model",
                "input_tokens",
                "output_tokens",
                "cache_read_tokens",
                "cache_write_tokens",
                "agent",
                "tool_name",
                "ref",
                "is_error",
                "attrs",
                "content",
                "source",
                "received_at",
                "telemetry_row",
            ),
            join="c.part = t.part and c.session_id = t.id",
        ),
        Child(
            name="session_processor_state",
            table="session_processor_state",
            key=("processor_name", "session_file"),
            columns=("processor_name", "session_file", "username", "processed_at", "items_extracted", "file_hash"),
            join=f"c.processor_name = '{LEDGER}' and c.session_file = t.legacy_key",
            refs={"username": EMAIL, "file_hash": LEDGER_HASH},
        ),
        *_session_children("analyst", "t.client_session_id"),
    ),
)

CHAT_SESSIONS = Root(
    name="chat_sessions",
    table="chat_sessions",
    key="id",
    columns=(
        "id",
        "user_email",
        "surface",
        "title",
        "started_at",
        "last_message_at",
        "message_count",
        "archived",
        "ephemeral",
        "agent_id",
        "pinned_at",
        "delegation_depth",
        "origin",
        "memory_off",
        "private_since",
        "delegated_from",
        "model",
    ),
    source="chat_sessions t join session_facets f on f.source = 'chat' and f.thread_id = t.id and f.test_run_id is null",
    keep=_chat_keep("t"),
    settled=_chat_settled("t", "f"),
    window=_chat_active("t"),
    cursor="greatest(coalesce(t.last_message_at, t.started_at), f.extracted_at)",
    refs={"user_email": EMAIL, "agent_id": AGENT},
    required=("user_email",),
    page_size=50,
    children=(
        Child(
            name="chat_messages",
            table="chat_messages",
            key=("id",),
            columns=(
                "id",
                "session_id",
                "role",
                "content",
                "tool_calls",
                "tokens_in",
                "tokens_out",
                "model",
                "created_at",
                "sender_email",
                "parts",
                "cache_read_tokens",
                "cache_creation_tokens",
                "llm_calls",
                "llm_duration_ms",
                "llm_ttfb_ms",
                "turn_id",
                "client_msg_id",
                "spend_usd",
                "sender_agent_id",
                "sender_session_id",
                "copied_from_message_id",
            ),
            join="c.session_id = t.id",
            refs={"sender_agent_id": AGENT},
            tagged=True,
        ),
        *_session_children("chat", "t.id"),
    ),
)

MEMORY_SIGNALS = Root(
    name="memory_signals",
    table="memory_signals",
    key="id",
    columns=(
        "id",
        "source",
        "thread_id",
        "signal_ordinal",
        "prompt_version",
        "conversation_end",
        "user_id",
        "signal_kind",
        "subject",
        "statement",
        "evidence_quote",
        "evidence_turn_ids",
        "audience_hint",
        "entities",
        "pii_findings",
        "model",
        "created_at",
        "origin",
        "turn_id",
        "capture_id",
        "confirmed_by_user",
        "consumed_at",
        "consumed_by_proposal_id",
        "attempts",
        "source_ref",
        "external_id",
        "approved_upstream",
        "content_hash",
        "withdrawn_at",
        "owner_user_id",
        "agent_id",
        "author_user_id",
    ),
    source="memory_signals t",
    keep=f"t.{MARKER} is null and t.test_run_id is null and {thread_eligible('t.source', 't.thread_id')}",
    window=_thread_in_window("t.source", "t.thread_id"),
    cursor="greatest(t.created_at, coalesce(t.consumed_at, t.created_at), coalesce(t.withdrawn_at, t.created_at))",
    refs={"user_id": USER, "owner_user_id": USER, "author_user_id": USER, "agent_id": AGENT},
    part=2,
    children=(
        Child(
            name="memory_signal_placements",
            table="memory_signal_placements",
            key=("signal_id",),
            columns=(
                "signal_id",
                "place",
                "subject_kind",
                "subject",
                "scope",
                "states_rule",
                "reason",
                "proposal_id",
                "topic_id",
                "settled_at",
                "placed_at",
            ),
            join="c.signal_id = t.id",
            refs={"scope": SCOPE},
            tagged=True,
        ),
    ),
)

MEMORY_ITEMS = Root(
    name="memory_items",
    table="memory_items",
    key="id",
    columns=(
        "id",
        "status",
        "current_revision",
        "provenance",
        "verification",
        "legacy_required",
        "created_at",
        "updated_at",
        "retired_at",
        "recheck_requested_at",
        "last_checked_at",
        "scope_kind",
        "scope_group_id",
        "scope_user_id",
        "scope_agent_id",
        "replaces_item_id",
        "activated_at",
        "shared_at",
        "auto_applied_at",
        "retired_by",
        "retired_note",
        "retired_by_proposal_id",
        "source_kind",
        "source_ref",
    ),
    source="memory_items t",
    keep=f"t.{MARKER} is null and t.test_run_id is null and t.private_source_at is null",
    cursor="t.updated_at",
    refs={"scope_group_id": GROUP, "scope_user_id": USER, "scope_agent_id": AGENT, "retired_by": USER},
    required=("scope_group_id", "scope_user_id", "scope_agent_id"),
    part=2,
    children=(
        Child(
            name="memory_item_revisions",
            table="memory_item_revisions",
            key=("id",),
            columns=(
                "id",
                "item_id",
                "revision",
                "title",
                "statement",
                "entities",
                "scope",
                "domain_ids",
                "proposal_id",
                "created_by",
                "created_at",
                "origin",
                "reason",
                "source_session_id",
                "source_turn_id",
                "source_message_id",
                "captured_signal_id",
                "client",
                "client_session_id",
                "observed_at",
            ),
            join="c.item_id = t.id",
            refs={"scope": SCOPE, "domain_ids": DOMAIN_LIST, "created_by": USER},
            required=("scope",),
            tagged=True,
        ),
        Child(
            name="memory_item_domains",
            table="memory_item_domains",
            key=("item_id", "domain_id"),
            columns=("item_id", "domain_id", "added_at"),
            join="c.item_id = t.id",
            refs={"domain_id": DOMAIN},
            required=("domain_id",),
            tagged=True,
        ),
        Child(
            name="memory_item_links",
            table="memory_item_links",
            key=("id",),
            columns=(
                "id",
                "personal_item_id",
                "signal_id",
                "status",
                "target_kind",
                "target_action",
                "target_ref",
                "created_at",
                "decided_at",
            ),
            join="c.personal_item_id = t.id",
            tagged=True,
        ),
    ),
)

IMPROVEMENT_PROPOSALS = Root(
    name="improvement_proposals",
    table="improvement_proposals",
    key="id",
    columns=(
        "id",
        "target_kind",
        "action",
        "target_id",
        "status",
        "subject",
        "payload",
        "support_distinct_users",
        "directive_findings",
        "policy_decision",
        "decided_by",
        "decided_at",
        "decision_note",
        "created_by",
        "created_at",
        "updated_at",
    ),
    source="improvement_proposals t",
    keep=f"t.{MARKER} is null and t.test_run_id is null",
    cursor="t.updated_at",
    refs={"payload": PROPOSAL_PAYLOAD, "decided_by": USER, "created_by": USER},
    part=2,
    children=(
        Child(
            name="improvement_proposal_evidence",
            table="improvement_proposal_evidence",
            key=("id",),
            columns=(
                "id",
                "proposal_id",
                "evidence_kind",
                "evidence_key",
                "source",
                "thread_id",
                "user_id",
                "signal_kind",
                "statement",
                "evidence_quote",
                "conversation_end",
                "legacy_item_id",
                "created_at",
                "confirmed_by_user",
                "approved_upstream",
                "withdrawn_at",
                "agent_id",
                "kept_reason",
                "kept_subject",
            ),
            join="c.proposal_id = t.id",
            refs={"user_id": USER, "agent_id": AGENT},
            tagged=True,
            where=f"(c.source is null or {thread_eligible('c.source', 'c.thread_id')})",
        ),
    ),
)

MEMORY_CHECKS = Root(
    name="memory_checks",
    table="memory_checks",
    key="id",
    columns=(
        "id",
        "kind",
        "title",
        "question",
        "agent_id",
        "expectations",
        "origin",
        "source_ref",
        "proposal_id",
        "item_id",
        "status",
        "runs_per_check",
        "created_by",
        "created_at",
        "updated_at",
    ),
    source="memory_checks t",
    keep=f"t.{MARKER} is null",
    cursor="t.updated_at",
    refs={"agent_id": AGENT, "created_by": USER},
    required=("agent_id",),
    part=2,
)

COMPANY_DECISIONS = Root(
    name="company_decisions",
    table="company_decisions",
    key="id",
    columns=(
        "id",
        "title",
        "statement",
        "rationale",
        "domain_id",
        "status",
        "decided_by_user_id",
        "decided_by_name",
        "decided_at",
        "recorded_by",
        "recorded_at",
        "confirmed_at",
        "rejected_at",
        "rejected_by",
        "reject_note",
        "supersedes_id",
        "superseded_at",
        "retired_at",
        "retired_by",
        "retire_reason",
        "review_by",
        "reaffirmed_at",
        "reaffirmed_by",
        "question_key",
        "source_refs",
        "created_at",
        "updated_at",
    ),
    source="company_decisions t",
    keep=f"t.{MARKER} is null and t.test_run_id is null",
    cursor="t.updated_at",
    refs={
        "domain_id": DOMAIN,
        "decided_by_user_id": USER,
        "recorded_by": USER,
        "rejected_by": USER,
        "retired_by": USER,
        "reaffirmed_by": USER,
    },
    required=("domain_id",),
    part=2,
)

MEMORY_OPEN_QUESTIONS = Root(
    name="memory_open_questions",
    table="memory_open_questions",
    key="question_key",
    columns=(
        "question_key",
        "question_id",
        "status",
        "decided_by",
        "decided_at",
        "answer_signal_id",
        "note",
        "considered_threads",
        "decision_id",
    ),
    source="memory_open_questions t",
    keep=f"t.{MARKER} is null and t.test_run_id is null and {_asked_by_eligible_signal('t.question_key')}",
    cursor="t.decided_at",
    refs={"decided_by": USER},
    part=2,
    children=(
        Child(
            name="memory_question_asks",
            table="memory_question_asks",
            key=("id",),
            columns=(
                "id",
                "question_id",
                "question_key",
                "subject",
                "user_id",
                "channel",
                "turn_id",
                "match",
                "routed_as",
                "asked_at",
                "outcome",
                "outcome_at",
                "answer_signal_id",
            ),
            join="c.question_key = t.question_key",
            refs={"user_id": USER},
            required=("user_id",),
            tagged=True,
        ),
    ),
)

MEMORY_OPEN_QUESTION_GROUPS = Root(
    name="memory_open_question_groups",
    table="memory_open_question_groups",
    key="question_key",
    columns=("question_key", "group_id", "split", "domain_id", "updated_by", "updated_at"),
    source="memory_open_question_groups t",
    keep=f"t.{MARKER} is null and t.test_run_id is null and {_asked_by_eligible_signal('t.question_key')}",
    cursor="t.updated_at",
    refs={"group_id": GROUP, "domain_id": DOMAIN, "updated_by": USER},
    part=2,
)

ROOTS: tuple[Root, ...] = (
    CLIENT_SESSIONS,
    CHAT_SESSIONS,
    MEMORY_SIGNALS,
    MEMORY_ITEMS,
    IMPROVEMENT_PROPOSALS,
    MEMORY_CHECKS,
    COMPANY_DECISIONS,
    MEMORY_OPEN_QUESTIONS,
    MEMORY_OPEN_QUESTION_GROUPS,
)
BY_NAME: dict[str, Root] = {root.name: root for root in ROOTS}
CHILDREN: dict[str, tuple[Root, Child]] = {
    child.name + ":" + root.name: (root, child) for root in ROOTS for child in root.children
}
MARKED_TABLES: tuple[str, ...] = (
    "client_sessions",
    "chat_sessions",
    "session_facets",
    "memory_signals",
    "memory_items",
    "improvement_proposals",
    "memory_open_questions",
    "company_decisions",
    "memory_checks",
    "memory_open_question_groups",
)


def root(name: str) -> Root:
    try:
        return BY_NAME[name]
    except KeyError:
        raise ValueError(f"unknown entity {name!r}") from None


def child(root_name: str, child_name: str) -> Child:
    found = CHILDREN.get(child_name + ":" + root_name)
    if found is None:
        raise ValueError(f"unknown child entity {child_name!r} of {root_name!r}")
    return found[1]
