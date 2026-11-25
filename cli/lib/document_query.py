from __future__ import annotations

_PRIVATE_RESULT_HINT = (
    "Ask the reader to open the private result. Agnes shows it if access and completeness checks pass. "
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


def private_document_query_card(collection_id: str, payload: dict) -> dict:
    from src.ingest.exhaustive import ExhaustiveQuery, validate_exhaustive_collections, validate_exhaustive_query

    validate_exhaustive_collections([collection_id, *payload["additional_collection_ids"]])
    validate_exhaustive_query(ExhaustiveQuery(**payload["query"]))
    return {
        "render": "private_document_query",
        "status": "awaiting_reader",
        "hint": _PRIVATE_RESULT_HINT,
    }


def private_approved_calculation_card(
    collection_id: str, calculation_id: str, calculation_revision: str, where_values: list[str] | None
) -> dict:
    from src.ingest.document_calculations import ApprovedCalculationSelection
    from src.ingest.exhaustive import validate_exhaustive_collections

    validate_exhaustive_collections([collection_id])
    ApprovedCalculationSelection.model_validate(
        {"calculation_id": calculation_id, "calculation_revision": calculation_revision, "where_values": where_values}
    )
    return {
        "render": "private_approved_document_calculation",
        "status": "awaiting_reader",
        "hint": _PRIVATE_RESULT_HINT,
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
        protected["document_calculations"] = {
            name: {
                **calculation,
                "title": fence_untrusted(calculation["title"]),
                "selection": fence_untrusted(calculation["selection"]) if calculation["selection"] else None,
            }
            for name, calculation in calculations.items()
        }
    return mark_knowledge_json(protected)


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
