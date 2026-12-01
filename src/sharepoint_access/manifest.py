from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

import sqlalchemy as sa

from src.sharepoint_access import dependencies
from src.sharepoint_access.dependencies import FileSet, SubjectKind
from src.sharepoint_access.scope import ReadScope, read_scope_for_request, read_scope_for_user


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


def _readable(file_set: FileSet, hashes: Mapping[str, str]) -> bool:
    return not file_set.unknown and all(hashes.get(file_id) == sha256 for file_id, sha256 in file_set.files)


def readable_file_sets(scope: ReadScope, file_sets: Mapping[str, FileSet]) -> set[str]:
    if not scope.sp_active and not scope.managed_documents:
        return set(file_sets)
    file_ids = {file_id for file_set in file_sets.values() for file_id in file_set.file_ids}
    hashes = _readable_file_hashes(scope, file_ids)
    return {key for key, file_set in file_sets.items() if _readable(file_set, hashes)}


def manifest_readable(scope: ReadScope, subject_kind: SubjectKind, ids: Iterable[str]) -> set[str]:
    wanted = list(dict.fromkeys(ids))
    from src.ingest.document_source_access import reserved_collection_ids

    if not scope.sp_active and not (scope.managed_documents and reserved_collection_ids()):
        return set(wanted)
    return readable_file_sets(scope, dependencies.file_sets(subject_kind, wanted))


def filter_readable(
    scopes: Sequence[ReadScope],
    subject_kind: SubjectKind,
    rows: Sequence[dict[str, Any]],
    subject_id: Callable[[Mapping[str, Any]], str | None],
) -> list[dict[str, Any]]:
    active = [scope for scope in scopes if scope.sp_active or scope.managed_documents]
    if not active:
        return list(rows)
    ids = {key for key in (subject_id(row) for row in rows) if key is not None}
    for scope in active:
        ids &= manifest_readable(scope, subject_kind, sorted(ids))
    return [row for row in rows if (key := subject_id(row)) is None or key in ids]


def digest_subject_id(digest: Mapping[str, Any]) -> str:
    return f"{digest['id']}@{digest.get('source_fingerprint') or ''}"


def memory_revision_subject_id(item: Mapping[str, Any]) -> str:
    return f"{item['id']}:{item['revision']}"


def _persisted_revision(item: Mapping[str, Any]) -> str | None:
    return memory_revision_subject_id(item) if item.get("revision") is not None else None


def _agent_memory_id(memory: Mapping[str, Any]) -> str:
    return str(memory["id"])


def readable_digests(principal: Any, digests: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return filter_readable([read_scope_for_request(principal)], SubjectKind.DIGEST_VERSION, digests, digest_subject_id)


def readable_memory_items(scope: ReadScope | None, items: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    scopes = [] if scope is None else [scope]
    return filter_readable(scopes, SubjectKind.MEMORY_REVISION, items, _persisted_revision)


def reader_scopes(reader_ids: Sequence[str]) -> list[ReadScope]:
    return [read_scope_for_user({"id": reader_id}) for reader_id in reader_ids]


def readable_agent_memories(scopes: Sequence[ReadScope], memories: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    if not memories:
        return []
    return filter_readable(scopes, SubjectKind.AGENT_MEMORY, memories, _agent_memory_id)


def unreadable_managed_sessions(principal: Any, session_ids: Iterable[str]) -> set[str]:
    manifests = dependencies.managed_session_files(session_ids)
    if not manifests:
        return set()
    return set(manifests) - readable_file_sets(read_scope_for_request(principal), manifests)
