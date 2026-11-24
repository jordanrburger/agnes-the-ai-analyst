from __future__ import annotations

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel

from app.api.chat_citation import Citation, _blank, _browse_door, _facts, _provenance


def _served(model: type[BaseModel], returned: dict) -> dict:
    return model.model_validate(returned).model_dump(mode="json", exclude_unset=True)


def test_every_citation_kind_keeps_every_field_its_resolver_fills():
    metric = _blank("metric", "revenue/mrr") | {
        "title": "MRR",
        "subtitle": "revenue/mrr",
        "summary": "Monthly recurring revenue.",
        "facts": _facts(("Unit", "USD"), ("Tables", ["orders", "plans"])),
        "blocks": [{"label": "SQL", "code": "SELECT 1"}],
        "lists": [{"label": "Filters", "items": ["status = 'paid'"], "code": True}],
        "terms": [{"label": "orders", "kind": "table", "ref": "orders"}, {"label": "churn", "kind": None, "ref": None}],
        "href": "/catalog/metrics/revenue/mrr",
    }
    _provenance(metric, [{"slug": "finance", "title": "Finance", "href": "/semantic-layer/finance"}])
    missing = _browse_door(
        _blank("glossary", "ARR") | {"status": "missing", "detail": "Nothing by that name."}, "/x", "Browse"
    )
    ambiguous = _blank("document", "q3.pdf") | {
        "status": "ambiguous",
        "detail": "2 files match.",
        "candidates": [
            {"title": "q3.pdf", "path": "finance/q3.pdf", "collection": "Finance", "url": "/c/1/files/1"},
            {"title": "q3.pdf", "path": None, "collection": None, "url": "/c/2/files/2"},
        ],
    }
    document = _blank("document", "q3.pdf") | {
        "preview": {"collection_id": "c1", "file_id": "f1", "url": "/api/collections/c1/files/f1/preview"},
    }

    for returned in (metric, missing, ambiguous, document):
        assert _served(Citation, returned) == jsonable_encoder(returned)
