from __future__ import annotations


def set_bigquery_connection_mode(mode: str, *, connection_id: str = "bq-mode", default: bool = True) -> None:
    from src.repositories import source_connections_repo

    repo = source_connections_repo()
    row = repo.get(connection_id)
    if row is None:
        repo.create(
            id=connection_id,
            name=connection_id,
            source_type="bigquery",
            config={"enforcement_mode": mode},
            is_default=default,
        )
        return
    repo.update(connection_id, config={**(row.get("config") or {}), "enforcement_mode": mode})


def register_bigquery_table(table_id, *, name, bucket="fin", source_table=None, query_mode="remote") -> None:
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    try:
        TableRegistryRepository(conn).register(
            id=table_id,
            name=name,
            source_type="bigquery",
            bucket=bucket,
            source_table=source_table or name,
            query_mode=query_mode,
        )
    finally:
        conn.close()
