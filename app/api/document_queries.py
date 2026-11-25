from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.auth.read_scope import require_collection_read
from src.chat_channels.guard_rail_gate import gate_data_tool
from src.ingest.exhaustive import ExhaustiveQuery, ExhaustiveResult
from src.ingest.exhaustive_snapshot import MAX_COLLECTIONS, run_exhaustive_for_collections
from src.sharepoint_access import turn_marks

router = APIRouter(prefix="/api/collections", tags=["collections"])


class DocumentQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: ExhaustiveQuery
    additional_collection_ids: list[str] = Field(default_factory=list, max_length=MAX_COLLECTIONS - 1)


@router.post("/{collection_id}/exhaustive-query", response_model=ExhaustiveResult)
def exhaustive_query(
    collection_id: str,
    body: DocumentQueryRequest,
    user=Depends(require_collection_read("{collection_id}")),
):
    ids = [collection_id, *body.additional_collection_ids]
    for selected in dict.fromkeys(ids):
        gate_data_tool(
            user,
            "collections_search",
            {"collection_id": selected},
            description=f"Read every eligible document to compute a cited {body.query.operation} across the selected Collections.",
        )
    try:
        return run_exhaustive_for_collections(
            user, ids, body.query, managed_only=True, note_file_revisions=turn_marks.note_managed_file_revisions
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
