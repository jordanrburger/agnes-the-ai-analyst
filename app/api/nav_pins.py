"""Pins on the left menu: an app, or one tab of an app, per person.

``GET    /api/nav-pins``       the caller's pins in order, with the app name, tab label and the in-Agnes link
``POST   /api/nav-pins``       pin an app or one of its declared tabs (the caller must be able to open the app)
``DELETE /api/nav-pins/{id}``  remove one of the caller's own pins

Behind the ``app_nav_pins`` switch, which also needs ``data_app_in_agnes_view``: a pin opens that view.
A signed-in person only, acting on their own pins. A pin whose app the person can no longer open is left
out of the list without naming the app; one whose app is deleted is removed on the next read.
"""

from __future__ import annotations

import logging
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.auth.data_app_viewer import can_view_data_app
from app.auth.dependencies import get_current_user, require_person_credential
from src.data_apps import views_service
from src.data_apps.views import ViewsError
from src.models.nav_pins import NAV_PIN_LIMIT
from src.repositories import data_apps_repo, nav_pins_repo
from src.repositories.nav_pins_pg import NavPinLimitReached

logger = logging.getLogger(__name__)

NavPinKind = Literal["app", "app_tab"]


def _require_nav_pins(user: Any = Depends(get_current_user)) -> None:
    from app.instance_config import get_app_nav_pins_enabled

    if not get_app_nav_pins_enabled():
        raise HTTPException(status_code=404, detail="app_nav_pins_disabled")


router = APIRouter(
    prefix="/api/nav-pins",
    tags=["nav-pins"],
    dependencies=[Depends(_require_nav_pins), Depends(require_person_credential)],
)


class NavPin(BaseModel):
    id: str
    kind: NavPinKind
    app_slug: str
    app_name: str
    tab_id: str | None = None
    tab_label: str | None = None
    href: str = Field(description="`/apps/view/<slug>`, with `?tab=<tab id>` for a tab pin.")


class NavPinList(BaseModel):
    pins: list[NavPin]
    limit: int = NAV_PIN_LIMIT


class NavPinCreate(BaseModel):
    kind: NavPinKind
    app_slug: str = Field(min_length=1, max_length=128)
    tab_id: str | None = Field(default=None, min_length=1, max_length=128)


def _href(slug: str, tab_id: str | None) -> str:
    base = f"/apps/view/{quote(slug, safe='')}"
    return base if tab_id is None else f"{base}?tab={quote(tab_id, safe='')}"


def _openable_row(slug: str, user_id: str) -> dict[str, Any] | None:
    row = data_apps_repo().get_by_slug(slug, include_trashed=True)
    if not row or row.get("trashed_at") is not None or row.get("state") == "linked_hidden":
        return None
    if row.get("is_draft") or row.get("repo_mode") in ("external", "linked"):
        return None
    if not can_view_data_app(user_id, row):
        return None
    return row


def _declared_tabs(row: dict[str, Any]) -> dict[str, str]:
    try:
        declaration = views_service.load_declaration(row)
    except ViewsError:
        return {}
    except Exception:
        logger.exception("nav pin: could not read the declared tabs of %s", row.get("slug"))
        return {}
    return {tab.id: tab.label for tab in declaration.tabs} if declaration else {}


def _present(pin: dict[str, Any], row: dict[str, Any], tabs: dict[str, str]) -> NavPin:
    tab_id = pin["tab_id"]
    return NavPin(
        id=pin["id"],
        kind=pin["kind"],
        app_slug=pin["app_slug"],
        app_name=row["name"],
        tab_id=tab_id,
        tab_label=(tabs.get(tab_id) or tab_id) if tab_id is not None else None,
        href=_href(pin["app_slug"], tab_id),
    )


@router.get("", response_model=NavPinList)
def list_nav_pins(user: dict = Depends(require_person_credential)) -> NavPinList:
    repo = nav_pins_repo()
    visible: list[NavPin] = []
    gone: list[str] = []
    rows: dict[str, dict[str, Any] | None] = {}
    tabs: dict[str, dict[str, str]] = {}
    for pin in repo.list_for_user(user["id"]):
        slug = pin["app_slug"]
        if slug not in rows:
            rows[slug] = _openable_row(slug, user["id"])
        row = rows[slug]
        if row is None:
            if data_apps_repo().get_by_slug(slug, include_trashed=True) is None:
                gone.append(pin["id"])
            continue
        if pin["kind"] == "app_tab" and slug not in tabs:
            tabs[slug] = _declared_tabs(row)
        visible.append(_present(pin, row, tabs.get(slug, {})))
    if gone:
        repo.delete_many(user["id"], gone)
    return NavPinList(pins=visible)


@router.post("", response_model=NavPin)
def create_nav_pin(payload: NavPinCreate, response: Response, user: dict = Depends(require_person_credential)):
    if (payload.kind == "app") != (payload.tab_id is None):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "tab_id_mismatch",
                "message": "A tab pin names its tab; an app pin does not.",
            },
        )
    row = _openable_row(payload.app_slug, user["id"])
    if row is None:
        raise HTTPException(status_code=404, detail="data_app_not_found")
    tabs: dict[str, str] = {}
    if payload.tab_id is not None:
        tabs = _declared_tabs(row)
        if payload.tab_id not in tabs:
            raise HTTPException(
                status_code=422,
                detail={"error": "tab_not_found", "message": "The app does not declare that tab."},
            )
    try:
        pin, created = nav_pins_repo().add(
            user["id"], payload.kind, payload.app_slug, payload.tab_id, limit=NAV_PIN_LIMIT
        )
    except NavPinLimitReached:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "nav_pin_limit_reached",
                "message": f"You can pin up to {NAV_PIN_LIMIT} items to the menu. Unpin one to add another.",
                "limit": NAV_PIN_LIMIT,
            },
        ) from None
    response.status_code = 201 if created else 200
    return _present(pin, row, tabs)


@router.delete("/{pin_id}", status_code=204)
def delete_nav_pin(pin_id: str, user: dict = Depends(require_person_credential)) -> Response:
    if nav_pins_repo().delete(user["id"], pin_id) is None:
        raise HTTPException(status_code=404, detail="nav_pin_not_found")
    return Response(status_code=204)
