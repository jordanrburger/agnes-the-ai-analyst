from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.auth.read_scope import require_collection_read
from src.chat_channels.guard_rail_gate import gate_data_tool
from src.ingest.exhaustive import MAX_COLLECTIONS, ExhaustiveQuery, ExhaustiveResult
from src.ingest.exhaustive_snapshot import run_exhaustive_for_collections
from src.sharepoint_access import turn_marks

router = APIRouter(prefix="/api/collections", tags=["collections"])


class DocumentQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: ExhaustiveQuery
    additional_collection_ids: list[str] = Field(default_factory=list, max_length=MAX_COLLECTIONS - 1)


def _claim_private_web_chat(request: Request, user: dict, chat_id: str) -> None:
    from app.auth.dependencies import require_session_token
    from app.auth.session_binding import request_chat_session_id
    from app.chat.types import Surface
    from src.repositories import chat_session_repo
    from src.source_access.principal import PassthroughHuman, is_view_as
    from src.source_access.refusals import SourceAccessRefusal
    from src.source_access.session_audience import claim_private

    require_session_token(request, user)
    if request_chat_session_id(request, user) or is_view_as(user):
        raise HTTPException(status_code=403, detail="interactive_session_required")
    session = chat_session_repo().get_session(chat_id)
    if (
        not session
        or session.surface != Surface.WEB
        or session.user_email.casefold() != str(user.get("email") or "").casefold()
        or session.channel_thread_id
        or session.delegated_from
        or session.delegation_depth
    ):
        raise HTTPException(status_code=404, detail="private_conversation_unavailable")
    try:
        claim_private(chat_id, PassthroughHuman(user["id"], user["email"]))
    except SourceAccessRefusal:
        raise HTTPException(status_code=404, detail="private_conversation_unavailable") from None


@router.post("/{collection_id}/exhaustive-query", response_model=ExhaustiveResult)
def exhaustive_query(
    collection_id: str,
    body: DocumentQueryRequest,
    request: Request,
    response: Response,
    private_chat_id: str | None = Header(None, alias="X-Agnes-Private-Chat", min_length=1, max_length=255),
    user=Depends(require_collection_read("{collection_id}")),
):
    response.headers["Cache-Control"] = "private, no-store"
    if private_chat_id is not None:
        _claim_private_web_chat(request, user, private_chat_id)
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
