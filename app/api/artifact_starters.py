from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.artifacts import _actor, _translate
from app.artifacts import access as pub_access
from app.auth.dependencies import get_current_user
from src.artifacts.errors import ArtifactError
from src.artifacts.report_starter import resolve_artifact_starter

router = APIRouter(
    prefix="/api/artifact-starters", tags=["artifacts"], dependencies=[Depends(pub_access.require_artifacts_enabled)]
)


class ArtifactStarter(BaseModel):
    kind: str
    design_system: str | None = None
    content_system: str | None = None
    notes: list[str]
    skeleton_html: str
    skeleton_markdown: str
    queries: list[dict]


@router.get("/{kind}", response_model=ArtifactStarter)
def get_artifact_starter(kind: str, user: Any = Depends(get_current_user)) -> dict:
    """The starting point for a new artifact of this kind: the design system and content system an instance recommends (only ones the caller can use), and a skeleton with no queries.

    Today the only kind is `report`. A starter fills `POST /api/artifacts` when `starter` is sent; whatever the caller sends explicitly wins.
    """
    from app.auth.session_principal import AgentPrincipal

    if not isinstance(user, AgentPrincipal):
        pub_access.require_person(user)
    try:
        return resolve_artifact_starter(kind, _actor(user))
    except ArtifactError as exc:
        raise _translate(exc) from exc
