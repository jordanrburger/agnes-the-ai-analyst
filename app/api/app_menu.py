from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.api.nav_pins import _openable_row, _require_nav_pins
from app.auth.access import require_admin
from app.auth.dependencies import require_person_credential
from src.data_apps import views_service
from src.data_apps.views import ViewsError
from src.models.app_menu_sections import APP_MENU_LABEL_MAX, APP_MENU_MAX_ITEMS
from src.repositories import app_menu_sections_repo

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/app-menu",
    tags=["app-menu"],
    dependencies=[Depends(require_person_credential)],
)


class AppMenuItem(BaseModel):
    tab_id: str
    label: str
    path: str = Field(description="The page's path inside the app, as the app declares it.")
    href: str = Field(description="`/apps/view/<slug>?tab=<tab id>`.")
    aliases: list[str] = Field(
        default_factory=list,
        description="Other declared pages that open the same screen; visiting one marks this item.",
    )


class AppMenuSection(BaseModel):
    app_slug: str
    app_name: str
    label: str
    items: list[AppMenuItem]
    covers: list[str] = Field(
        default_factory=list,
        description="Other declared pages at the same path as an item, without its query.",
    )
    more: list[AppMenuItem] = Field(
        default_factory=list,
        description="The app's other declared pages, neither listed nor covered; used to mark one as current while it is open.",
    )


class AppMenuList(BaseModel):
    sections: list[AppMenuSection]


class AppMenuSectionSave(BaseModel):
    label: str = Field(min_length=1, max_length=APP_MENU_LABEL_MAX)
    tab_ids: list[str] = Field(min_length=1, max_length=APP_MENU_MAX_ITEMS)
    position: int = Field(default=0, ge=0, le=1000)


def _href(slug: str, tab_id: str) -> str:
    return f"/apps/view/{quote(slug, safe='')}?tab={quote(tab_id, safe='')}"


def _declared_tabs(row: dict[str, Any]) -> dict[str, tuple[str, str]]:
    try:
        declaration = views_service.load_declaration(row)
    except ViewsError:
        return {}
    except Exception:
        logger.exception("app menu: could not read the declared pages of %s", row.get("slug"))
        return {}
    return {tab.id: (tab.label, tab.path) for tab in declaration.tabs} if declaration else {}


def _pathname(path: str) -> str:
    return path.split("?", 1)[0].rstrip("/") or "/"


def _covered(items: list[AppMenuItem], tabs: dict[str, tuple[str, str]]) -> list[str]:
    listed = {item.tab_id for item in items}
    paths = {_pathname(item.path) for item in items}
    return [tab_id for tab_id, (_, path) in tabs.items() if tab_id not in listed and _pathname(path) in paths]


def _present(
    section: dict[str, Any], row: dict[str, Any], tabs: dict[str, tuple[str, str]]
) -> AppMenuSection:
    items = [
        AppMenuItem(
            tab_id=tab_id,
            label=tabs[tab_id][0],
            path=tabs[tab_id][1],
            href=_href(section["app_slug"], tab_id),
        )
        for tab_id in section["tab_ids"]
        if tab_id in tabs
    ]
    covers = _covered(items, tabs)
    for tab_id in covers:
        owner = next(item for item in items if _pathname(item.path) == _pathname(tabs[tab_id][1]))
        owner.aliases.append(tab_id)
    shown = {item.tab_id for item in items} | set(covers)
    more = [
        AppMenuItem(tab_id=tab_id, label=label, path=path, href=_href(section["app_slug"], tab_id))
        for tab_id, (label, path) in tabs.items()
        if tab_id not in shown
    ]
    return AppMenuSection(
        app_slug=section["app_slug"],
        app_name=row["name"],
        label=section["label"],
        items=items,
        covers=covers,
        more=more,
    )


@router.get("", response_model=AppMenuList, dependencies=[Depends(_require_nav_pins)])
def list_app_menu(user: dict = Depends(require_person_credential)) -> AppMenuList:
    visible: list[AppMenuSection] = []
    for section in app_menu_sections_repo().list_all():
        row = _openable_row(section["app_slug"], user["id"])
        if row is None:
            continue
        presented = _present(section, row, _declared_tabs(row))
        if presented.items:
            visible.append(presented)
    return AppMenuList(sections=visible)


@router.put(
    "/{slug}",
    response_model=AppMenuSection,
    dependencies=[Depends(require_admin), Depends(_require_nav_pins)],
)
def save_app_menu_section(
    slug: str, payload: AppMenuSectionSave, user: dict = Depends(require_admin)
) -> AppMenuSection:
    row = _openable_row(slug, user["id"])
    if row is None:
        raise HTTPException(status_code=404, detail="data_app_not_found")
    label = payload.label.strip()
    if not label:
        raise HTTPException(status_code=422, detail={"error": "label_required", "message": "Name the menu section."})
    tab_ids = list(dict.fromkeys(payload.tab_ids))
    tabs = _declared_tabs(row)
    unknown = [tab_id for tab_id in tab_ids if tab_id not in tabs]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail={"error": "tab_not_found", "message": "The app does not declare that page.", "tab_ids": unknown},
        )
    saved = app_menu_sections_repo().upsert(
        slug, label=label, tab_ids=tab_ids, position=payload.position, updated_by=user["id"]
    )
    return _present(saved, row, tabs)


@router.delete(
    "/{slug}", status_code=204, dependencies=[Depends(require_admin), Depends(_require_nav_pins)]
)
def delete_app_menu_section(slug: str, user: dict = Depends(require_admin)) -> Response:
    if not app_menu_sections_repo().delete(slug):
        raise HTTPException(status_code=404, detail="app_menu_section_not_found")
    return Response(status_code=204)
