from __future__ import annotations


class CollectionReleased(RuntimeError):
    pass


def ensure_collection_accepts_writes(collection_id: str) -> None:
    from src.repositories import file_corpora_repo
    from src.sharepoint_access.connection_removal import collection_routed

    if file_corpora_repo().get(collection_id) is None or not collection_routed(collection_id):
        raise CollectionReleased(f"collection {collection_id} was released; the document was not written")
