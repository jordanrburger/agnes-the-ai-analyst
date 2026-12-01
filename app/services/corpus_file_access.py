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
    parents: dict[str, dict | None] = {}
    files = []
    for row in corpus_files_repo().get_many(list(grants)).values():
        parent_id = row["corpus_id"]
        if parent_id in full_access or (corpus_id is not None and parent_id != corpus_id):
            continue
        if is_anchor_collection(parent_id):
            continue
        if parent_id not in parents:
            parents[parent_id] = file_corpora_repo().get(parent_id)
        parent = parents[parent_id]
        if parent and scope.sp_allows_file(row["id"]):
            files.append((parent, row))
    return files
