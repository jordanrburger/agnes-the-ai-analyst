from __future__ import annotations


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


def private_document_query_card(*, where_field: str | None = None, where_values: list[str] | None = None) -> dict:
    from src.ingest.exhaustive import validate_evidence_filter

    validate_evidence_filter(where_field, where_values)
    return {
        "render": "private_document_query",
        "status": "awaiting_reader",
        "hint": "Open the private result in the web conversation. Only the reader can see its answer and citations.",
    }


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
