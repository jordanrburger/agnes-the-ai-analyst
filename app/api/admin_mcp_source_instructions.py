from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.api.admin_mcp import MCPSourceInstructions, _mutable_source
from app.auth.access import require_admin
from src import mcp_source_instructions
from src.audit_helpers import log_safe
from src.repositories import mcp_source_instructions_repo, mcp_sources_repo

router = APIRouter(prefix="/api/admin", tags=["admin-mcp"])


class ApproveInstructionsRequest(BaseModel):
    received_sha: str = Field(min_length=64, max_length=64)


def _require_switch() -> None:
    if not mcp_source_instructions.enabled():
        raise HTTPException(status_code=404, detail="not_found")


def _existing_source(source_id: str) -> dict[str, Any]:
    src = mcp_sources_repo().get(source_id)
    if src is None:
        raise HTTPException(status_code=404, detail={"error": "mcp_source_not_found", "message": "Not found"})
    return src


@router.get("/mcp-sources/{source_id}/instructions", response_model=MCPSourceInstructions)
def get_mcp_source_instructions(source_id: str, user: dict = Depends(require_admin)):
    """The instructions this MCP Source's server sent when Agnes last connected, and the approved text the model
    receives. Nothing is delivered until an admin approves it; a change upstream is kept here and waits for a new
    approval while the approved text stays in use."""
    _require_switch()
    _existing_source(source_id)
    return mcp_source_instructions.view_of(mcp_source_instructions_repo().get(source_id))


@router.put(
    "/mcp-sources/{source_id}/instructions",
    response_model=MCPSourceInstructions,
    dependencies=[Depends(_mutable_source)],
)
def approve_mcp_source_instructions(
    source_id: str,
    payload: ApproveInstructionsRequest,
    user: dict = Depends(require_admin),
):
    """Approve the instructions this MCP Source sent, so the model receives them wherever the caller sees the
    source's tools. `received_sha` must name the text you reviewed; 409 when the source has sent different text
    since."""
    _require_switch()
    _existing_source(source_id)
    repo = mcp_source_instructions_repo()
    row = repo.get(source_id)
    if row is None or not row.get("received_text"):
        raise HTTPException(
            status_code=404,
            detail={"error": "instructions_not_received", "message": "This source has sent no instructions"},
        )
    if not repo.approve(source_id, payload.received_sha, user["id"], datetime.now(UTC)):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "instructions_changed",
                "message": "The source has sent different instructions since; review them again",
            },
        )
    log_safe(
        user_id=user["id"],
        action="mcp_source.instructions.approve",
        resource=f"mcp_source:{source_id}",
        params={"sha": payload.received_sha, "chars": len(row.get("received_text") or "")},
    )
    return mcp_source_instructions.view_of(repo.get(source_id))


@router.delete(
    "/mcp-sources/{source_id}/instructions",
    status_code=204,
    dependencies=[Depends(_mutable_source)],
)
def revoke_mcp_source_instructions(source_id: str, user: dict = Depends(require_admin)):
    """Stop delivering this MCP Source's instructions to the model. The received text stays on record."""
    _require_switch()
    _existing_source(source_id)
    repo = mcp_source_instructions_repo()
    revoked = repo.revoke(source_id)
    log_safe(
        user_id=user["id"],
        action="mcp_source.instructions.revoke",
        resource=f"mcp_source:{source_id}",
        params={"existed": revoked},
    )
    return Response(status_code=204)
