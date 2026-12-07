from __future__ import annotations

TAGGED_TABLES: tuple[str, ...] = (
    "brain_test_held",
    "chat_card_facts",
    "decision_offers",
    "decision_request_votes",
    "decision_requests",
    "memory_question_asks",
    "memory_open_questions",
    "memory_open_question_groups",
    "company_decision_usage",
    "company_decisions",
    "memory_item_usage",
    "memory_item_dismissals",
    "memory_item_links",
    "memory_item_domains",
    "memory_item_revisions",
    "memory_items",
    "improvement_proposal_evidence",
    "improvement_proposals",
    "memory_signal_placements",
    "memory_signal_captures",
    "memory_signals",
    "fast_path_decisions",
    "session_facet_embeddings",
    "session_facets",
    "chat_messages",
    "chat_sessions",
)

OWNER_SCOPED_TABLES: frozenset[str] = frozenset({"chat_sessions", "chat_messages"})

GATED_TABLES: tuple[str, ...] = tuple(table for table in TAGGED_TABLES if table not in OWNER_SCOPED_TABLES)

SHADOWED_TABLES: frozenset[str] = frozenset({"memory_items"})
