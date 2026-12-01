from collections.abc import Collection

from app.resource_types import ResourceType
from src.repositories import corpus_files_repo, file_corpora_repo, resource_grants_repo
from src.sharepoint_access.scope import ReadScope
from src.source_anchors import is_anchor_collection


def standalone_file_grants(
    scope: ReadScope, collection_ids: Collection[str], *, corpus_id: str | None = None
) -> list[tuple[dict, dict]]:
    user = scope.principal
    if not isinstance(user, dict):
        return []
    grants = resource_grants_repo().list_resource_ids_for_user(user["id"], ResourceType.CORPUS_FILE.value)
    if not grants:
        return []
    full_access = set(collection_ids)
    candidates = {
        row["id"]: row
        for row in corpus_files_repo().get_many(list(grants)).values()
        if row["corpus_id"] not in full_access
        and (corpus_id is None or row["corpus_id"] == corpus_id)
        and not is_anchor_collection(row["corpus_id"])
    }
    readable = scope.sp_readable_file_ids(list(candidates))
    corpora = file_corpora_repo()
    parents = {cid: corpora.get(cid) for cid in {candidates[fid]["corpus_id"] for fid in readable}}
    files = []
    for file_id in sorted(readable):
        row = candidates[file_id]
        parent = parents[row["corpus_id"]]
        if parent:
            files.append((parent, row))
    return files
