from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from src.repositories import improvement_proposals_repo, memory_items_repo
from src.repositories.memory_signals_pg import NOTE_THREAD_PREFIX
from src.sharepoint_access.dependencies import KNOWN_EMPTY, FileSet, SubjectKind, files_for, session_files
from src.sharepoint_access.manifest import memory_revision_subject_id, readable_file_sets
from src.sharepoint_access.scope import ReadScope, sp_enforced_now

LEGACY_ITEM_EVIDENCE = "legacy_item"
CHAT_SOURCE = "chat"
TARGET_ACTIONS = frozenset({"update", "resolve_conflict"})

Evidence = Mapping[str, Any]


def _thread(evidence: Evidence) -> str:
    return str(evidence.get("thread_id") or "")


def revision_files(item_ids: Iterable[str]) -> FileSet:
    items = memory_items_repo()
    subjects = [memory_revision_subject_id(item) for item in (items.get(item_id) for item_id in item_ids) if item]
    return files_for(SubjectKind.MEMORY_REVISION, subjects) if subjects else KNOWN_EMPTY


def _legacy_item_files(evidence: Evidence) -> FileSet:
    return revision_files([evidence["legacy_item_id"]]) if evidence.get("legacy_item_id") else KNOWN_EMPTY


def _note_files(evidence: Evidence) -> FileSet:
    return files_for(SubjectKind.AGENT_MEMORY, [_thread(evidence)[len(NOTE_THREAD_PREFIX) :]])


def _chat_files(evidence: Evidence) -> FileSet:
    return session_files([_thread(evidence)])


_EVIDENCE_RULES: tuple[tuple[Callable[[Evidence], bool], Callable[[Evidence], FileSet]], ...] = (
    (lambda e: e.get("evidence_kind") == LEGACY_ITEM_EVIDENCE, _legacy_item_files),
    (lambda e: _thread(e).startswith(NOTE_THREAD_PREFIX), _note_files),
    (lambda e: e.get("source") == CHAT_SOURCE and bool(_thread(e)), _chat_files),
)


def _evidence_files(evidence: Evidence) -> FileSet:
    for matches, resolve in _EVIDENCE_RULES:
        if matches(evidence):
            return resolve(evidence)
    return KNOWN_EMPTY


def _target_ids(proposal: Mapping[str, Any]) -> list[str]:
    if proposal.get("action") not in TARGET_ACTIONS or not proposal.get("target_id"):
        return []
    losers = (proposal.get("payload") or {}).get("conflict_item_ids") or []
    return list(dict.fromkeys([proposal["target_id"], *losers]))


def proposal_files(proposal: Mapping[str, Any]) -> FileSet:
    merged = revision_files(_target_ids(proposal))
    for evidence in proposal.get("evidence") or []:
        if evidence.get("withdrawn_at") is None:
            merged = merged.union(_evidence_files(evidence))
    return merged


def manifest_blocks_auto(proposal: Mapping[str, Any]) -> bool:
    return sp_enforced_now() and proposal_files(proposal).unknown


def readable_candidates(scope: ReadScope | None, rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    if scope is None or not scope.sp_active or not rows:
        return list(rows)
    proposals = improvement_proposals_repo()
    file_sets: dict[str, FileSet] = {}
    for proposal_id in {str(row["proposal_id"]) for row in rows}:
        proposal = proposals.get(proposal_id)
        file_sets[proposal_id] = proposal_files(proposal) if proposal else FileSet(unknown=True)
    readable = readable_file_sets(scope, file_sets)
    return [row for row in rows if str(row["proposal_id"]) in readable]
