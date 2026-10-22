from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.artifacts.access import human_id
from app.auth.dependencies import get_current_user
from src.audit_helpers import log_safe
from src.models.home_layouts import HOME_LAYOUT_MAX_BYTES
from src.repositories import home_layouts_repo


def _require_home_dashboard() -> None:
    from app.instance_config import get_home_dashboard_enabled

    if not get_home_dashboard_enabled():
        raise HTTPException(status_code=404, detail={"error": "not_found"})


router = APIRouter(
    prefix="/api/me/home",
    tags=["me-home"],
    dependencies=[Depends(_require_home_dashboard)],
)


class HomeLayoutBody(BaseModel):
    layout: dict[str, Any] = Field(
        description=f"Opaque Home arrangement; a JSON object with an integer `version`, at most {HOME_LAYOUT_MAX_BYTES} bytes."
    )


class HomeLayoutOut(BaseModel):
    layout: dict[str, Any] | None = Field(
        default=None, description="The caller's saved arrangement, or null when none is saved (use the default)."
    )
    updated_at: datetime | None = None


def _validate(layout: dict[str, Any]) -> None:
    version = layout.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise HTTPException(status_code=422, detail={"error": "invalid_layout", "message": "`version` must be an int"})
    if len(json.dumps(layout).encode()) > HOME_LAYOUT_MAX_BYTES:
        raise HTTPException(status_code=413, detail={"error": "layout_too_large"})


@router.get("/layout", response_model=HomeLayoutOut)
def get_layout(user: Any = Depends(get_current_user)) -> HomeLayoutOut:
    row = home_layouts_repo().get(human_id(user))
    return HomeLayoutOut(**row) if row else HomeLayoutOut()


@router.put("/layout", response_model=HomeLayoutOut)
def put_layout(body: HomeLayoutBody, user: Any = Depends(get_current_user)) -> HomeLayoutOut:
    _validate(body.layout)
    uid = human_id(user)
    row = home_layouts_repo().put(uid, body.layout)
    log_safe(user_id=uid, action="home.layout.save", resource=f"user:{uid}", params={})
    return HomeLayoutOut(**row)


@router.delete("/layout", status_code=204)
def delete_layout(user: Any = Depends(get_current_user)) -> Response:
    uid = human_id(user)
    home_layouts_repo().delete(uid)
    log_safe(user_id=uid, action="home.layout.reset", resource=f"user:{uid}", params={})
    return Response(status_code=204)
