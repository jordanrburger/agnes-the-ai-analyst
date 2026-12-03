from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.ingest.document_calculations import ApprovedCalculationSelection

_PRIVATE_RESULT_HINT = (
    "Ask the reader to open the private result. It appears if access and completeness checks pass. "
    "The values and citations are private. Do not state or estimate them."
)


def document_query_payload(
    operation: str,
    table: str,
    key: str,
    field: str,
    unit: str | None,
    join_table: str | None,
    join_key: str | None,
    join_field: str | None,
    version_field: str | None,
    additional_collection_ids: list[str] | None,
    *,
    unit_field: str | None = None,
    where_field: str | None = None,
    where_values: list[str] | None = None,
) -> dict:
    query = {
        "operation": operation,
        "table": table,
        "key": key,
        "field": field,
        "unit": unit,
        "join_table": join_table,
        "join_key": join_key,
        "join_field": join_field,
        "version_field": version_field,
        "unit_field": unit_field,
        "where_field": where_field,
        "where_values": where_values,
    }
    return {
        "query": {k: v for k, v in query.items() if v is not None},
        "additional_collection_ids": additional_collection_ids or [],
    }


def document_counts_payload(
    name: str | None, match: str, date_from: str | None, date_to: str | None, word: str | None
) -> dict:
    return {"name": name, "match": match, "date_from": date_from, "date_to": date_to, "word": word}


def protect_document_counts(result: dict) -> dict:
    from src.artifacts.agent_access import fence_untrusted
    from src.mcp_tooling import mark_knowledge_json

    return mark_knowledge_json(
        {
            **result,
            "origin": "server",
            "files": [{**file, "filename": fence_untrusted(file["filename"])} for file in result["files"]],
        }
    )


def document_counts_for_tool(result: dict) -> dict:
    from src.mcp_tooling import MCPOutputTooLarge, compact_nested_lists, search_max_chars, wire_size

    payload = protect_document_counts(result)
    budget = search_max_chars()
    try:
        return compact_nested_lists(
            payload,
            "collections_document_counts",
            trim=("files",),
            budget=budget,
            next_step="Page collection_get for the omitted file links.",
        )
    except MCPOutputTooLarge:
        totals = {**payload, "files": [], "truncated": True}
        if wire_size(totals) <= budget:
            return totals
        raise MCPOutputTooLarge(
            f"Exact totals and month buckets exceed the {budget:,}-character tool output budget. "
            "Narrow the filename or date range."
        ) from None


def private_document_query_card(collection_id: str, payload: dict) -> dict:
    from src.ingest.exhaustive import ExhaustiveQuery, validate_exhaustive_collections, validate_exhaustive_query

    validate_exhaustive_collections([collection_id, *payload["additional_collection_ids"]])
    validate_exhaustive_query(ExhaustiveQuery(**payload["query"]))
    return {
        "render": "private_document_query",
        "status": "awaiting_reader",
        "hint": _PRIVATE_RESULT_HINT,
    }


def approved_calculation_selection(
    collection_id: str, calculation_id: str, calculation_revision: str, where_values: list[str] | None
) -> ApprovedCalculationSelection:
    from src.ingest.document_calculations import ApprovedCalculationSelection
    from src.ingest.exhaustive import validate_exhaustive_collections

    validate_exhaustive_collections([collection_id])
    return ApprovedCalculationSelection.model_validate(
        {"calculation_id": calculation_id, "calculation_revision": calculation_revision, "where_values": where_values}
    )


def private_approved_calculation_card(
    collection_id: str, selection: ApprovedCalculationSelection, detail: dict
) -> dict:
    approved = (detail.get("document_calculations") or {}).get(selection.calculation_id)
    if detail.get("id") != collection_id or not approved or approved.get("revision") != selection.calculation_revision:
        return {
            "status": "unavailable",
            "hint": (
                "Start collections_list again for the requested operation. "
                "Copy the Collection ID, calculation ID and revision from the same entry."
            ),
        }
    requires_names = approved.get("selection") is not None
    if requires_names != (selection.where_values is not None):
        return {
            "status": "unavailable",
            "hint": (
                "Provide the person's complete subject names in where_values."
                if requires_names
                else "Omit where_values for this approved calculation."
            ),
        }
    return {
        "render": "private_approved_document_calculation",
        "status": "awaiting_reader",
        "hint": _PRIVATE_RESULT_HINT,
    }


def _protect_calculations(calculations: dict) -> dict:
    from src.artifacts.agent_access import fence_untrusted

    return {
        name: {
            "calculation_id": name,
            **calculation,
            "title": fence_untrusted(calculation["title"]),
            "selection": fence_untrusted(calculation["selection"]) if calculation["selection"] else None,
        }
        for name, calculation in calculations.items()
    }


def protect_document_query_metadata(detail: dict) -> dict:
    schema = detail.get("document_query_schema")
    calculations = detail.get("document_calculations")
    if not schema and not calculations:
        return detail

    from src.artifacts.agent_access import fence_untrusted
    from src.mcp_tooling import mark_knowledge_json

    protected = dict(detail)
    if schema:
        protected["document_query_schema"] = {
            name: {
                **table,
                "title": fence_untrusted(table["title"]),
                "columns": [
                    {**column, "description": fence_untrusted(column["description"])} for column in table["columns"]
                ],
            }
            for name, table in schema.items()
        }
    if calculations:
        protected["document_calculations"] = _protect_calculations(calculations)
    return mark_knowledge_json(protected)


_COLLECTION_LIST_NEXT_STEP = (
    "Every file of a mirror stays reachable: list a folder's files with "
    "`collection_get(collection_id=..., q=<folder name>)`, or search inside them with "
    "`collections_search(path_prefix=<folder>)`. A document outside any such folder is "
    "found by `collections_search` with no `path_prefix` and no `collection_id`."
)


def collection_listing_params(after: str | None, operation: str | None) -> dict[str, str]:
    if after is None:
        if operation is not None:
            raise ValueError("A null cursor ends discovery. Omit the cursor to begin a new search for this operation.")
        return {}
    if operation is not None:
        return {"document_calculations_after": after, "document_calculations_operation": operation}
    return {"document_calculations_after": after}


def _select_calculations(calculations: dict, operation: str | None) -> dict:
    if operation is None:
        return calculations
    return {name: entry for name, entry in calculations.items() if entry.get("operation") == operation}


def compact_collection_listing(result: dict, *, compact_base: bool = True, operation: str | None = None) -> dict:
    from src.mcp_tooling import (
        MCPOutputTooLarge,
        compact_nested_lists,
        mark_knowledge_json,
        search_max_chars,
        wire_size,
    )

    calculation_rows = [
        {**item, "document_calculations": _protect_calculations(calculations)}
        for item in result.get("items", [])
        if (calculations := _select_calculations(item.get("document_calculations") or {}, operation))
    ]
    if operation is not None:
        if "document_calculations_next_after" not in result:
            return {
                "items": [],
                "document_calculations_next_after": None,
                "status": "unavailable",
                "hint": "Approved calculation discovery is unavailable on this surface.",
            }
        result = {
            "items": [{key: item[key] for key in ("id", "name", "document_calculations")} for item in calculation_rows],
            "document_calculations_next_after": result["document_calculations_next_after"],
        }
    elif calculation_rows:
        by_id = {item["id"]: item for item in calculation_rows}
        result = {**result, "items": [by_id.get(item["id"], item) for item in result["items"]]}
    elif "document_calculations_next_after" in result and result["document_calculations_next_after"] is None:
        result = {key: value for key, value in result.items() if key != "document_calculations_next_after"}
    if calculation_rows:
        result = mark_knowledge_json(result)
    discovering = "document_calculations_next_after" in result
    if not discovering and not compact_base:
        return result
    budget = search_max_chars()
    try:
        compact = compact_nested_lists(
            result,
            "collections_list",
            walk=("items",),
            trim=("paths",),
            budget=budget,
            next_step=_COLLECTION_LIST_NEXT_STEP,
        )
    except MCPOutputTooLarge:
        if not discovering:
            raise
    else:
        if not discovering or budget <= 0 or wire_size(compact) <= budget:
            return compact
    page = {
        "items": [{key: item[key] for key in ("id", "name", "document_calculations")} for item in calculation_rows],
        "document_calculations_next_after": result["document_calculations_next_after"],
        "truncated": True,
        "truncated_note": (
            "Only this page of Approved Calculations fits. "
            "Call collections_list with document_calculations_after=null to list Collections without calculations."
        ),
    }
    if calculation_rows:
        page = mark_knowledge_json(page)
    if budget > 0 and wire_size(page) > budget:
        del page["truncated_note"]
        rows = page["items"]
        rows.sort(key=lambda item: item["id"])
        while wire_size(page) > budget:
            if len(rows) <= 1:
                raise MCPOutputTooLarge(
                    "This page of Approved Calculations exceeds the tool output budget. "
                    "Use collection_get to read calculations for one Collection."
                )
            rows.pop()
            page["document_calculations_next_after"] = rows[-1]["id"]
    return page


def protect_document_query_result(result: dict) -> dict:
    from src.artifacts.agent_access import fence_untrusted
    from src.mcp_tooling import mark_knowledge_json

    items = [
        {
            "values": [fence_untrusted(value) for value in item["values"]],
            "citations": [
                {
                    **citation,
                    "quote": fence_untrusted(citation["quote"]),
                    **({"filename": fence_untrusted(citation["filename"])} if citation.get("filename") else {}),
                    **({"sheet": fence_untrusted(citation["sheet"])} if citation.get("sheet") else {}),
                }
                for citation in item["citations"]
            ],
        }
        for item in result["items"]
    ]
    return mark_knowledge_json({**result, "items": items})
