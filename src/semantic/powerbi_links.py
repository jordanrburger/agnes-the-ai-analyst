from __future__ import annotations

from typing import Any

from src.semantic.powerbi_context import powerbi_payload
from src.semantic.powerbi_sources import recover_sources, source_table_names

RESOLVED = "resolved"
CONNECTOR_WITHOUT_TABLE = "connector_without_table"
NO_CONNECTOR = "no_connector"
NO_EXPRESSION = "no_expression"
SCHEMA_AND_TABLE = "schema_and_table"
TABLE_NAME = "table_name"


def _shared_expressions(document: dict[str, Any]) -> dict[str, str]:
    shared: dict[str, str] = {}
    for item in powerbi_payload(document).get("expressions") or []:
        if isinstance(item, dict) and item.get("name") and isinstance(item.get("expression"), str):
            shared[str(item["name"])] = item["expression"]
    return shared


def _candidates_of_partition(partition: dict[str, Any], shared: dict[str, str]) -> tuple[list[dict[str, Any]], bool]:
    raw = partition.get("source")
    source: dict[str, Any] = raw if isinstance(raw, dict) else {}
    kind = source.get("type")
    if kind == "entity" and source.get("entityName"):
        name = str(source["entityName"])
        schema = source.get("schemaName")
        table = f"{schema}.{name}" if schema else name
        return [{"table": table, "connector": "entity", "server": None, "database": None}], True
    if kind == "m" and isinstance(source.get("expression"), str):
        found = recover_sources(source["expression"], shared)
        candidates = [
            {
                "table": table,
                "connector": item.get("connector"),
                "server": item.get("server"),
                "database": item.get("database") or item.get("warehouse"),
            }
            for item in found
            for table in source_table_names(item)
        ]
        return candidates, bool(found)
    return [], False


def _unique(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    unique: list[dict[str, Any]] = []
    for candidate in candidates:
        key = (candidate["table"].casefold(), candidate.get("connector"), candidate.get("database"))
        if key not in seen:
            seen.add(key)
            unique.append(candidate)
    return unique


def _status(partitions: list[Any], candidates: list[dict[str, Any]], connector_seen: bool) -> str:
    if not partitions:
        return NO_EXPRESSION
    if candidates:
        return RESOLVED
    return CONNECTOR_WITHOUT_TABLE if connector_seen else NO_CONNECTOR


def _parts(name: str) -> list[str]:
    cleaned = name.replace('"', "").replace("`", "").replace("[", "").replace("]", "")
    return [part.strip().casefold() for part in cleaned.split(".") if part.strip()]


def _match(candidate: dict[str, Any], row: dict[str, Any]) -> str | None:
    parts = _parts(candidate["table"])
    if not parts:
        return None
    table = _parts(str(row.get("source_table") or ""))
    bucket = _parts(str(row.get("bucket") or ""))
    name = _parts(str(row.get("name") or ""))
    if table and bucket and len(parts) >= 2 and parts[-2:] == [bucket[-1], table[-1]]:
        return SCHEMA_AND_TABLE
    if len(parts) == 1 and ((table and parts == table[-1:]) or (name and parts == name[-1:])):
        return TABLE_NAME
    return None


def matches_for(candidates: list[dict[str, Any]], registry: list[dict[str, Any]]) -> list[dict[str, str]]:
    found: dict[str, str] = {}
    for candidate in candidates:
        for row in registry:
            how = _match(candidate, row)
            if how and (row["id"] not in found or how == SCHEMA_AND_TABLE):
                found[str(row["id"])] = how
    return [{"table_id": table_id, "matched_by": how} for table_id, how in sorted(found.items())]


def propose_links(document: dict[str, Any], registry: list[dict[str, Any]]) -> list[dict[str, Any]]:
    shared = _shared_expressions(document)
    proposals: list[dict[str, Any]] = []
    for dataset in document.get("datasets") or []:
        if not isinstance(dataset, dict) or not dataset.get("name"):
            continue
        partitions = powerbi_payload(dataset).get("partitions") or []
        candidates: list[dict[str, Any]] = []
        connector_seen = False
        for partition in partitions:
            if isinstance(partition, dict):
                found, seen = _candidates_of_partition(partition, shared)
                candidates.extend(found)
                connector_seen = connector_seen or seen
        candidates = _unique(candidates)
        proposals.append(
            {
                "dataset": str(dataset["name"]),
                "status": _status(partitions, candidates, connector_seen),
                "candidates": candidates,
                "matches": matches_for(candidates, registry),
            }
        )
    return proposals
