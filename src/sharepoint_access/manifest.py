from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import sqlalchemy as sa

from src.sharepoint_access import dependencies
from src.sharepoint_access.dependencies import SubjectKind
from src.sharepoint_access.scope import ReadScope, read_scope_for_request, read_scope_for_user

RECORD_LEGACY = "legacy"
RECORD_NONE = "none"
RECORD_FILE = "file"
RECORD_UNKNOWN = "unknown"


def _readable_file_hashes(scope: ReadScope, file_ids: set[str]) -> dict[str, str]:
    if not file_ids:
        return {}
    source = scope.readable_files("rf")
    query = sa.text(f"SELECT rf.id, rf.sha256 FROM {source.text} WHERE rf.id = ANY(:mr_file_ids)")
    params = {**source.params, "mr_file_ids": sorted(file_ids)}
    if scope.conn is not None:
        rows = scope.conn.execute(query, params).all()
    else:
        from src.db_pg import get_engine

        with get_engine().connect() as conn:
            rows = conn.execute(query, params).all()
    return {row[0]: row[1] for row in rows}


def _states_readable(states: list[dict[str, Any]], hashes: dict[str, str]) -> bool:
    if not states:
        return False
    for state in states:
        kind = state["record_kind"]
        if kind == RECORD_UNKNOWN:
            return False
        if kind in (RECORD_LEGACY, RECORD_NONE):
            continue
        if hashes.get(state["corpus_file_id"]) != state["sha256"]:
            return False
    return True


def manifest_readable(scope: ReadScope, subject_kind: SubjectKind, ids: Iterable[str]) -> set[str]:
    wanted = list(dict.fromkeys(ids))
    if not scope.sp_active:
        return set(wanted)
    if not wanted:
        return set()
    states = dependencies.states_for(subject_kind, wanted)
    file_ids = {
        state["corpus_file_id"]
        for rows in states.values()
        for state in rows
        if state["record_kind"] == RECORD_FILE and state["corpus_file_id"]
    }
    hashes = _readable_file_hashes(scope, file_ids)
    return {subject_id for subject_id in wanted if _states_readable(states.get(subject_id, []), hashes)}


def digest_subject_id(digest: Mapping[str, Any]) -> str:
    return f"{digest['id']}@{digest.get('source_fingerprint') or ''}"


def memory_revision_subject_id(item: Mapping[str, Any]) -> str:
    return f"{item['id']}:{item['revision']}"


def readable_digests(principal: Any, digests: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    scope = read_scope_for_request(principal)
    if not scope.sp_active:
        return list(digests)
    readable = manifest_readable(scope, SubjectKind.DIGEST_VERSION, (digest_subject_id(d) for d in digests))
    return [d for d in digests if digest_subject_id(d) in readable]


def readable_memory_items(scope: ReadScope | None, items: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    if scope is None or not scope.sp_active:
        return list(items)

    def persisted(item: Mapping[str, Any]) -> bool:
        return item.get("revision") is not None

    readable = manifest_readable(
        scope, SubjectKind.MEMORY_REVISION, (memory_revision_subject_id(i) for i in items if persisted(i))
    )
    return [i for i in items if not persisted(i) or memory_revision_subject_id(i) in readable]


def readable_agent_memories(reader_ids: Sequence[str], memories: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    if not memories:
        return []
    allowed = {str(m["id"]) for m in memories}
    for reader_id in reader_ids:
        scope = read_scope_for_user({"id": reader_id})
        allowed &= manifest_readable(scope, SubjectKind.AGENT_MEMORY, sorted(allowed))
    return [m for m in memories if str(m["id"]) in allowed]
