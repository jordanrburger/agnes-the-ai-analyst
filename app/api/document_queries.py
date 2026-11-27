from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field

from app.auth.read_scope import require_collection_read
from src.chat_channels.guard_rail_gate import gate_data_tool
from src.ingest.document_calculations import ApprovedCalculationSelection
from src.ingest.document_counts import DocumentCountsQuery, DocumentCountsResult, run_document_counts
from src.ingest.exhaustive import MAX_COLLECTIONS, EvidenceDocument, ExhaustiveQuery, ExhaustiveResult
from src.ingest.exhaustive_snapshot import run_exhaustive_for_collections
from src.ingest.reviewed_text_evidence import (
    ReviewedTextEvidence,
    ReviewManifest,
    resolve_reviewed_calculation,
    reviewed_calculation_evidence_matches,
)
from src.sharepoint_access import turn_marks

router = APIRouter(prefix="/api/collections", tags=["collections"])


class DocumentQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: ExhaustiveQuery
    additional_collection_ids: list[str] = Field(default_factory=list, max_length=MAX_COLLECTIONS - 1)


def current_review_manifest(collection_id: str) -> ReviewManifest | None:
    from src.db import _get_data_dir
    from src.ingest.document_source_access import reserved_connection_id
    from src.ingest.document_source_config import reviewed_manifest_digest
    from src.ingest.reviewed_text_evidence import InvalidReviewedEvidence, load_review_manifest

    connection_id = reserved_connection_id(collection_id)
    if connection_id is None:
        return None
    digest = reviewed_manifest_digest(connection_id)
    if digest is None:
        return None
    try:
        manifest = load_review_manifest(_get_data_dir(), digest, connection_id, collection_id)
    except InvalidReviewedEvidence:
        return None
    if reviewed_manifest_digest(connection_id) != digest or reserved_connection_id(collection_id) != connection_id:
        return None
    return manifest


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


@router.post("/{collection_id}/document-counts", response_model=DocumentCountsResult)
def document_counts(
    collection_id: str,
    body: DocumentCountsQuery,
    response: Response,
    user=Depends(require_collection_read("{collection_id}")),
):
    response.headers["Cache-Control"] = "private, no-store"
    gate_data_tool(
        user,
        "collections_document_counts",
        {"collection_id": collection_id, **jsonable_encoder(body)},
        description="Count files and whole-word occurrences in the visible Collection inventory.",
    )
    try:
        return run_document_counts(
            user,
            collection_id,
            body,
            note_file_revisions=turn_marks.note_file_revisions,
            note_managed_file_revisions=turn_marks.note_managed_file_revisions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{collection_id}/exhaustive-query", response_model=ExhaustiveResult)
def exhaustive_query(
    collection_id: str,
    body: DocumentQueryRequest | ApprovedCalculationSelection,
    request: Request,
    response: Response,
    private_chat_id: str | None = Header(None, alias="X-Agnes-Private-Chat", min_length=1, max_length=255),
    user=Depends(require_collection_read("{collection_id}")),
):
    response.headers["Cache-Control"] = "private, no-store"
    selection = body if isinstance(body, ApprovedCalculationSelection) else None
    if selection is not None and private_chat_id is None:
        raise HTTPException(status_code=403, detail="private_conversation_required")
    if private_chat_id is not None:
        _claim_private_web_chat(request, user, private_chat_id)
    manifest = None
    calculation = None
    if isinstance(body, ApprovedCalculationSelection):
        manifest = current_review_manifest(collection_id)
        calculation = resolve_reviewed_calculation(manifest, body) if manifest is not None else None
        if calculation is None:
            return ExhaustiveResult("incomplete", "scope_unavailable")
        additional_ids, query, total_unit = calculation
    else:
        additional_ids, query = tuple(body.additional_collection_ids), body.query
        total_unit = None
    ids = [collection_id, *additional_ids]
    for selected in dict.fromkeys(ids):
        gate_data_tool(
            user,
            "collections_search",
            {"collection_id": selected},
            description=f"Read every eligible document to compute a cited {query.operation} across the selected Collections.",
        )

    def verify_evidence(doc: EvidenceDocument) -> bool:
        evidence = doc.table_evidence
        return (
            manifest is None
            or not isinstance(evidence, ReviewedTextEvidence)
            or reviewed_calculation_evidence_matches(manifest, query, evidence)
        )

    try:
        result = run_exhaustive_for_collections(
            user,
            ids,
            query,
            managed_only=True,
            verify_evidence=verify_evidence if manifest is not None else None,
            note_file_revisions=turn_marks.note_managed_file_revisions,
        )
    except ValueError as exc:
        if selection is not None:
            return ExhaustiveResult("incomplete", "scope_unavailable")
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if selection is not None and manifest is not None:
        current = current_review_manifest(collection_id)
        if (
            current is None
            or current.manifest_sha256 != manifest.manifest_sha256
            or resolve_reviewed_calculation(current, selection) != calculation
        ):
            return ExhaustiveResult("incomplete", "scope_unavailable")
    if result.status == "complete" and total_unit is not None:
        return replace(result, unit=total_unit)
    return result
