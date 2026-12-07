from __future__ import annotations

import inspect

from src.corporate_memory.scope import MemoryReader
from src.repositories.improvement_proposals_pg import ImprovementProposalsPgRepository
from src.repositories.memory_checks_pg import MemoryChecksPgRepository
from src.repositories.memory_item_links_pg import MemoryItemLinksPgRepository
from src.repositories.memory_item_usage_pg import MemoryItemUsagePgRepository
from src.repositories.memory_items_pg import MemoryItemsPgRepository
from src.repositories.memory_notes_pg import MemoryNotesPgRepository
from src.repositories.memory_open_questions_pg import MemoryOpenQuestionsPgRepository
from src.repositories.memory_signals_pg import MemorySignalsPgRepository

REPOSITORIES = (
    MemoryItemsPgRepository,
    ImprovementProposalsPgRepository,
    MemorySignalsPgRepository,
    MemoryChecksPgRepository,
    MemoryItemUsagePgRepository,
    MemoryOpenQuestionsPgRepository,
    MemoryNotesPgRepository,
    MemoryItemLinksPgRepository,
)

WRITES = {
    "abandon_running_attempts",
    "add_attempt",
    "add_cosign",
    "add_evidence",
    "add_revision",
    "retarget",
    "shadows_for_run",
    "adopt_for_item",
    "agent_routing_lock",
    "approve",
    "archive",
    "claim_direct",
    "claim_for_evaluation",
    "close_evaluation",
    "close_run",
    "conversation_claim",
    "create",
    "create_check",
    "create_item",
    "decide",
    "defer",
    "delete",
    "delete_agent_signal_for_note",
    "delete_agent_signals_from_user",
    "delete_agent_signals_of_agent",
    "delete_evidence_for_threads",
    "delete_personal_for_note",
    "delete_personal_for_owner",
    "delete_stale_agent_signals",
    "delete_stale_personal_signals",
    "delete_threads",
    "dismiss",
    "ensure_run",
    "erase",
    "erase_many",
    "erase_agent",
    "erase_user",
    "exclusive",
    "finish_attempt",
    "finish_evaluation",
    "give_way_kept_evidence",
    "lease_evaluation",
    "lock",
    "lock_items",
    "mark_agent_routed",
    "mark_checked",
    "mark_consumed",
    "mark_decided",
    "mark_direct_consumed",
    "mark_materialised",
    "mark_personal_routed",
    "move_agent_notes_on",
    "move_to_memory",
    "open_evaluation",
    "open_recheck",
    "personal_routing_lock",
    "try_personal_routing_lock",
    "pin",
    "question_lock",
    "record",
    "record_agent_decline",
    "record_agent_signals",
    "record_direct",
    "record_direct_capped",
    "record_incomplete",
    "park_evaluation",
    "record_personal_decline",
    "record_personal_signals",
    "record_recheck",
    "record_reteaching",
    "release_direct",
    "release_evaluation",
    "replace_for_conversation",
    "mark_questions_checked",
    "mark_definitions_judged",
    "set_payload_value",
    "settle_costs_from_ledger",
    "repoint_decision",
    "request_recheck",
    "requeue_for_evaluation",
    "reopen_rejected",
    "requeue_with_payload",
    "rewrite_payload",
    "drop_payload_key",
    "pin_private",
    "move_evidence",
    "move_evidence_rows",
    "mark_merged",
    "move_authored_checks",
    "requeue_orphaned_evaluations",
    "rescope",
    "restamp_source",
    "restore",
    "restore_evidence",
    "restore_signal_evidence",
    "retire",
    "retire_checks",
    "revert",
    "set_regression_checks",
    "set_domain",
    "set_split",
    "set_verification",
    "suggest_note",
    "supersede_signal_evidence",
    "transaction",
    "undo",
    "update_content",
    "upsert_external",
    "withdraw_evidence_rows",
    "withdraw_external",
    "withdraw_signal",
    "record_promotion",
    "reconcile",
    "lock_submitted",
    "lock_submitted_for",
    "lock_holders",
    "hold_direct_cap",
    "lock_signal",
    "lock_live_evidence",
    "withdraw_unconsumed",
    "claim_note",
}

ERASURE = {"agent_notes_from_user", "agents_with_signals_from_user", "promotion_threads_of", "summary_for_user"}


def _public_methods(cls):
    return {
        name: member
        for name, member in inspect.getmembers(cls, predicate=inspect.isfunction)
        if not name.startswith("_") and member.__qualname__.split(".")[0] == cls.__name__
    }


def test_every_memory_read_takes_a_reader_and_every_method_is_classified():
    missing, unknown = [], []
    for cls in REPOSITORIES:
        for name, method in _public_methods(cls).items():
            if name in WRITES or name in ERASURE:
                continue
            parameter = inspect.signature(method).parameters.get("reader")
            if (
                parameter is None
                or parameter.kind is not inspect.Parameter.KEYWORD_ONLY
                or parameter.default is not inspect.Parameter.empty
            ):
                missing.append(f"{cls.__name__}.{name}")
            elif parameter.annotation not in (MemoryReader, "MemoryReader"):
                unknown.append(f"{cls.__name__}.{name}")
    assert not missing, (
        f"a memory read without a required keyword-only reader: {missing}; add one, or list a write in WRITES"
    )
    assert not unknown, f"reader is not annotated MemoryReader: {unknown}"
