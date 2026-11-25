def reserved_connection_id(collection_id: str) -> str | None:
    from src.repositories import document_reader_access_repo, use_pg

    return document_reader_access_repo().reservation_for(collection_id) if use_pg() else None


def reserved_collection_ids() -> frozenset[str]:
    from src.repositories import document_reader_access_repo, use_pg

    return document_reader_access_repo().reserved_collection_ids() if use_pg() else frozenset()
