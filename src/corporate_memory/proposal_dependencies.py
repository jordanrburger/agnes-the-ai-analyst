from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from src.corporate_memory.usage import ANALYST_SOURCE
from src.repositories import improvement_proposals_repo, memory_items_repo
from src.repositories.improvement_proposals_pg import EVIDENCE_KIND_RECHECK, EVIDENCE_KIND_WITHDRAWAL
from src.repositories.memory_item_links_pg import PROMOTION_SOURCE
from src.repositories.memory_signals_pg import (
    ARTIFACT_COMMENT_SOURCE,
    ITEM_REPORT_SOURCE,
    KAI_MEMORY_SOURCE,
    NOTE_THREAD_PREFIX,
    ORIGIN_OPEN_QUESTION,
)
from src.sharepoint_access.dependencies import KNOWN_EMPTY, UNKNOWN, FileSet, SubjectKind, files_for, session_files
from src.sharepoint_access.manifest import memory_revision_subject_id, readable_file_sets
from src.sharepoint_access.scope import ReadScope, sp_enforced_now

LEGACY_ITEM_EVIDENCE = "legacy_item"
CHAT_SOURCE = "chat"
CONTENTLESS_EVIDENCE = frozenset({"reviewer", EVIDENCE_KIND_WITHDRAWAL, EVIDENCE_KIND_RECHECK})
NON_SHAREPOINT_SOURCES = frozenset({KAI_MEMORY_SOURCE, ORIGIN_OPEN_QUESTION, ARTIFACT_COMMENT_SOURCE})
LEGACY_DELIVERED_SOURCES = frozenset({ANALYST_SOURCE})
TARGET_ACTIONS = frozenset({"update", "resolve_conflict"})

Evidence = Mapping[str, Any]


def _thread(evidence: Evidence) -> str:
    return str(evidence.get("thread_id") or "")


def revision_files(item_ids: Iterable[str]) -> FileSet:
    items = memory_items_repo()
    subjects: list[str] = []
    for item_id in dict.fromkeys(item_ids):
        revisions = items.list_revisions(item_id, reader=MemoryReader.organisation())
        if not revisions:
            return UNKNOWN
        subjects += [memory_revision_subject_id({"id": item_id, "revision": r["revision"]}) for r in revisions]
    return files_for(SubjectKind.MEMORY_REVISION, subjects) if subjects else KNOWN_EMPTY


def _legacy_item_files(evidence: Evidence) -> FileSet:
    return revision_files([evidence["legacy_item_id"]]) if evidence.get("legacy_item_id") else UNKNOWN


def _reported_item_files(evidence: Evidence) -> FileSet:
    return revision_files([_thread(evidence)])


def _note_files(evidence: Evidence) -> FileSet:
    return files_for(SubjectKind.AGENT_MEMORY, [_thread(evidence)[len(NOTE_THREAD_PREFIX) :]])


def _promotion_files(evidence: Evidence) -> FileSet:
    return files_for(SubjectKind.AGENT_MEMORY, [_thread(evidence)])


def _chat_files(evidence: Evidence) -> FileSet:
    return session_files([_thread(evidence)])


def _no_files(_evidence: Evidence) -> FileSet:
    return KNOWN_EMPTY


_EVIDENCE_RULES: tuple[tuple[Callable[[Evidence], bool], Callable[[Evidence], FileSet]], ...] = (
    (lambda e: e.get("evidence_kind") in CONTENTLESS_EVIDENCE, _no_files),
    (lambda e: e.get("evidence_kind") == LEGACY_ITEM_EVIDENCE, _legacy_item_files),
    (lambda e: e.get("source") == ITEM_REPORT_SOURCE and bool(_thread(e)), _reported_item_files),
    (lambda e: e.get("source") in NON_SHAREPOINT_SOURCES, _no_files),
    (lambda e: e.get("source") in LEGACY_DELIVERED_SOURCES, _no_files),
    (lambda e: _thread(e).startswith(NOTE_THREAD_PREFIX), _note_files),
    (lambda e: e.get("source") == PROMOTION_SOURCE, _promotion_files),
    (lambda e: e.get("source") == CHAT_SOURCE and bool(_thread(e)), _chat_files),
)


def _evidence_files(evidence: Evidence) -> FileSet:
    for matches, resolve in _EVIDENCE_RULES:
        if matches(evidence):
            return resolve(evidence)
    return UNKNOWN


def _target_ids(proposal: Mapping[str, Any]) -> list[str]:
    if proposal.get("action") not in TARGET_ACTIONS or not proposal.get("target_id"):
        return []
    losers = (proposal.get("payload") or {}).get("conflict_item_ids") or []
    return list(dict.fromkeys([proposal["target_id"], *losers]))


def proposal_files(proposal: Mapping[str, Any]) -> FileSet:
    merged = revision_files(_target_ids(proposal))
    for evidence in proposal.get("evidence") or []:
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
        proposal = proposals.get(proposal_id, reader=MemoryReader.organisation())
        file_sets[proposal_id] = proposal_files(proposal) if proposal else UNKNOWN
    readable = readable_file_sets(scope, file_sets)
    return [row for row in rows if str(row["proposal_id"]) in readable]
