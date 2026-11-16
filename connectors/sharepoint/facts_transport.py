from __future__ import annotations

DEFAULT_TRANSPORT = "sync"


def default_transport() -> str:
    from app.switches import switch_value

    return "batch" if switch_value("extraction_facts_batch_default") else DEFAULT_TRANSPORT


def pass_resolves_to_batch(connection_id: str) -> bool:
    from connectors.sharepoint.facts_extraction import resolve_effective_provider, resolve_transport
    from src.repositories import source_connections_repo

    connection = source_connections_repo().get(connection_id)
    return resolve_transport(connection)[0] == "batch" and resolve_effective_provider(connection)[0] != "vertex"
