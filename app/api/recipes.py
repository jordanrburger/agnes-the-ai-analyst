"""Recipes — admin-curated, multi-table query templates (v53).

Sibling concept to Data Packages on /catalog (separate "Recipes" tab).
Recipes aren't stack-subscribable; analysts use a recipe, they don't
opt in. Admin POST/PUT/DELETE; any authenticated user can GET.

  - ``GET    /api/recipes``                — list (any user; filtered
                                              by status='prod' for non-
                                              admin — drafts hidden)
  - ``GET    /api/recipes/{slug}``         — read by slug (drilldown)
  - ``POST   /api/admin/recipes``          — create
  - ``PUT    /api/admin/recipes/{id}``     — update
  - ``DELETE /api/admin/recipes/{id}``     — delete

Audit actions: ``recipe.create / update / delete``.
"""

from __future__ import annotations

import logging
import re
from datetime import timezone
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import exc as sa_exc

from app.api.data_packages import _validate_color, _validate_status
from app.auth.access import _allowed_ids_for_user, can_access, is_user_admin, require_admin
from app.auth.dependencies import _get_db, get_current_user
from app.auth.elevation import elevation_paused
from app.resource_types import ResourceType
from src.rbac import get_accessible_ids
from src.repositories import audit_repo, recipes_repo, table_registry_repo, users_repo

logger = logging.getLogger(__name__)

# Two routers — public (any auth user) at /api/recipes, admin-only at
# /api/admin/recipes. Mirrors the data_packages split.
public_router = APIRouter(prefix="/api/recipes", tags=["recipes"])
admin_router = APIRouter(prefix="/api/admin/recipes", tags=["recipes-admin"])


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def _validate_slug(slug: str) -> str:
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("slug must be lowercase alphanumeric + dashes, 1-63 chars")
    return slug


class CreateRecipeRequest(BaseModel):
    slug: str
    title: str
    description: str | None = None
    icon: str | None = None
    color: str | None = None
    sql_template: str | None = None
    related_table_ids: list[str] | None = None
    status: str | None = None

    @field_validator("slug")
    @classmethod
    def _check_slug(cls, v: str) -> str:
        return _validate_slug(v.strip())

    @field_validator("color")
    @classmethod
    def _check_color(cls, v: str | None) -> str | None:
        return _validate_color(v)

    @field_validator("status")
    @classmethod
    def _check_status(cls, v: str | None) -> str | None:
        return _validate_status(v)


class UpdateRecipeRequest(BaseModel):
    title: str | None = None
    description: str | None = None
    icon: str | None = None
    color: str | None = None
    sql_template: str | None = None
    related_table_ids: list[str] | None = None
    status: str | None = None

    @field_validator("color")
    @classmethod
    def _check_color(cls, v: str | None) -> str | None:
        return _validate_color(v)

    @field_validator("status")
    @classmethod
    def _check_status(cls, v: str | None) -> str | None:
        return _validate_status(v)


class RecipeOut(BaseModel):
    id: str
    slug: str
    title: str
    description: str | None = None
    icon: str | None = None
    color: str | None = None
    sql_template: str | None = None
    related_table_ids: list[str] = []
    status: str = "prod"
    created_by: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


def _audit(conn, actor_id, action, resource, params=None, before=None):
    try:
        audit_repo().log(
            user_id=actor_id,
            action=action,
            resource=resource,
            params=params,
            params_before=before,
        )
    except Exception:
        logger.warning("audit log failed for %s/%s", action, resource)


def _serialize(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": r["id"],
        "slug": r["slug"],
        "title": r["title"],
        "description": r.get("description"),
        "icon": r.get("icon"),
        "color": r.get("color"),
        "sql_template": r.get("sql_template"),
        "related_table_ids": r.get("related_table_ids") or [],
        "status": r.get("status") or "prod",
        "created_by": r.get("created_by"),
        "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
        "updated_at": r["updated_at"].isoformat() if r.get("updated_at") else None,
    }


# ---------------------------------------------------------------------------
# Public endpoints (any authenticated user)
# ---------------------------------------------------------------------------


def _recipe_scope(user, conn: duckdb.DuckDBPyConnection | None) -> frozenset[str] | None:
    allowed = get_accessible_ids(user, ResourceType.RECIPE.value, conn)
    if allowed is None and elevation_paused(user.get("id")):
        return _allowed_ids_for_user(user["id"], ResourceType.RECIPE.value, conn)
    return allowed


def _recipe_visible(recipe: dict, allowed: frozenset[str] | None) -> bool:
    return allowed is None or ((recipe.get("status") or "prod") == "prod" and recipe["id"] in allowed)


@public_router.get("")
async def list_recipes(
    search: str | None = None,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """List recipes. Admin sees every row; non-admin sees only ``prod``
    rows the caller's groups have a ``resource_grants`` row for. Default
    visibility is *closed* — without a grant a recipe is hidden, matching
    the data-package behavior on /catalog Browse.

    Resolves the caller's accessible RECIPE id set once per request
    (``get_accessible_ids``) instead of a per-row ``can_access`` check —
    collapses an N+1 of resource_grants lookups into one."""
    rows = recipes_repo().list(search=search)
    allowed = _recipe_scope(user, conn)
    rows = [r for r in rows if _recipe_visible(r, allowed)]
    return {"items": [_serialize(r) for r in rows]}


def recipe_detail_payload(recipe_id: str, user: dict, conn: duckdb.DuckDBPyConnection) -> dict[str, Any] | None:
    """The recipe Library detail — same shape `GET /recipes/{slug}` returns,
    looked up by id (the Library's `granted_recipes` grant carries the
    recipe id, not its slug — see `app/services/library_grants.py`).
    Returns ``None`` for a missing/non-prod/ungranted recipe rather than
    raising, matching every other `_DETAIL_BUILDERS` entry.
    """
    r = recipes_repo().get(recipe_id)
    if not r:
        return None
    is_admin = is_user_admin(user["id"], conn)
    if not is_admin:
        if (r.get("status") or "prod") != "prod":
            return None
        if not can_access(user["id"], ResourceType.RECIPE.value, r["id"], conn):
            return None
    return _serialize(r)


@public_router.get("/{slug}")
async def get_recipe(
    slug: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    repo = recipes_repo()
    r = repo.get_by_slug(slug)
    if not r:
        raise HTTPException(status_code=404, detail="recipe_not_found")
    is_admin = is_user_admin(user["id"], conn)
    # Non-admins can't see drafts or recipes without a grant. 404 (not
    # 403) so unprivileged callers can't probe for the existence of a
    # recipe they aren't allowed to know about.
    if not is_admin:
        if (r.get("status") or "prod") != "prod":
            raise HTTPException(status_code=404, detail="recipe_not_found")
        if not can_access(user["id"], ResourceType.RECIPE.value, r["id"], conn):
            raise HTTPException(status_code=404, detail="recipe_not_found")
    return _serialize(r)


class RecipeRelatedTable(BaseModel):
    id: str
    name: str


class RecipeDetail(BaseModel):
    id: str
    slug: str
    title: str
    description: str | None = None
    icon: str | None = None
    color: str | None = None
    sql_template: str | None = None
    status: str = "prod"
    related_tables: list[RecipeRelatedTable] = []
    owner: str | None = None
    updated_at: str | None = None


def _owner_label(created_by: str | None) -> str | None:
    if not created_by:
        return None
    repo = users_repo()
    person = repo.get_by_id(created_by) or repo.get_by_email_ci(created_by)
    if person:
        return person.get("name") or person.get("email")
    return created_by if "@" in created_by else None


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if not hasattr(value, "isoformat"):
        return str(value)
    if getattr(value, "tzinfo", None) is None and hasattr(value, "replace"):
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def visible_recipe_by_slug(
    slug: str,
    user: dict[str, Any],
    conn: duckdb.DuckDBPyConnection | None = None,
) -> dict[str, Any] | None:
    recipe = recipes_repo().get_by_slug(slug)
    if not recipe or not _recipe_visible(recipe, _recipe_scope(user, conn)):
        return None
    return recipe


@public_router.get("/{slug}/detail", response_model=RecipeDetail)
def get_recipe_detail(
    slug: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Recipe detail for the /catalog/r/{slug} page — the recipe plus its related tables resolved to id and name."""
    r = visible_recipe_by_slug(slug, user, conn)
    if r is None:
        raise HTTPException(status_code=404, detail="recipe_not_found")
    table_repo = table_registry_repo()
    related_tables = []
    for tid in r.get("related_table_ids") or []:
        full = table_repo.get(tid)
        if full:
            related_tables.append({"id": full["id"], "name": full["name"]})
    return {
        "id": r["id"],
        "slug": r["slug"],
        "title": r["title"],
        "description": r.get("description"),
        "icon": r.get("icon"),
        "color": r.get("color"),
        "sql_template": r.get("sql_template"),
        "status": r.get("status") or "prod",
        "related_tables": related_tables,
        "owner": _owner_label(r.get("created_by")),
        "updated_at": _iso(r.get("updated_at") or r.get("created_at")),
    }


# ---------------------------------------------------------------------------
# Admin endpoints
# ---------------------------------------------------------------------------


@admin_router.post("", status_code=201)
async def create_recipe(
    payload: CreateRecipeRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    repo = recipes_repo()
    if not payload.title.strip():
        raise HTTPException(status_code=400, detail="title is required")
    try:
        recipe_id = repo.create(
            slug=payload.slug,
            title=payload.title.strip(),
            description=payload.description,
            icon=payload.icon,
            color=payload.color,
            sql_template=payload.sql_template,
            related_table_ids=payload.related_table_ids,
            status=payload.status or "prod",
            created_by=user.get("email") or user["id"],
        )
    except (duckdb.ConstraintException, sa_exc.IntegrityError) as exc:
        raise HTTPException(status_code=409, detail="slug_exists") from exc
    _audit(conn, user["id"], "recipe.create", f"recipe:{recipe_id}", {"slug": payload.slug, "title": payload.title})
    return {"id": recipe_id}


@admin_router.get("")
async def admin_list_recipes(
    search: str | None = None,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    rows = recipes_repo().list(search=search)
    return [_serialize(r) for r in rows]


@admin_router.get("/{recipe_id}", response_model=RecipeOut)
def admin_get_recipe(
    recipe_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    r = recipes_repo().get(recipe_id)
    if not r:
        raise HTTPException(status_code=404, detail="recipe_not_found")
    return _serialize(r)


@admin_router.put("/{recipe_id}", response_model=RecipeOut)
def update_recipe(
    recipe_id: str,
    payload: UpdateRecipeRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    repo = recipes_repo()
    existing = repo.get(recipe_id)
    if not existing:
        raise HTTPException(status_code=404, detail="recipe_not_found")
    title = payload.title.strip() if payload.title is not None else None
    if title == "":
        raise HTTPException(status_code=400, detail="title is required")
    clear_related = payload.related_table_ids == []
    repo.update(
        recipe_id,
        title=title,
        description=payload.description,
        icon=payload.icon,
        color=payload.color,
        sql_template=payload.sql_template,
        related_table_ids=(None if clear_related else payload.related_table_ids),
        clear_related_tables=clear_related,
        status=payload.status,
    )
    fresh = repo.get(recipe_id)
    _audit(
        conn,
        user["id"],
        "recipe.update",
        f"recipe:{recipe_id}",
        {"after": {k: fresh.get(k) for k in ("title", "status")}},
        before={k: existing.get(k) for k in ("title", "status")},
    )
    if not fresh:
        raise HTTPException(status_code=404, detail="recipe_not_found")
    return _serialize(fresh)


@admin_router.delete("/{recipe_id}", status_code=204)
async def delete_recipe(
    recipe_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """v54: soft delete (sets ``deleted_at``). Undo via POST /restore."""
    repo = recipes_repo()
    existing = repo.get(recipe_id)
    if not existing:
        raise HTTPException(status_code=404, detail="recipe_not_found")
    repo.delete(recipe_id)
    _audit(conn, user["id"], "recipe.delete", f"recipe:{recipe_id}", {"slug": existing.get("slug")})


@admin_router.post("/{recipe_id}/restore", status_code=200)
async def restore_recipe(
    recipe_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """v54 undo: reverse a soft delete. Idempotent."""
    repo = recipes_repo()
    existing = repo.get(recipe_id, include_deleted=True)
    if not existing:
        raise HTTPException(status_code=404, detail="recipe_not_found")
    repo.restore(recipe_id)
    _audit(conn, user["id"], "recipe.restore", f"recipe:{recipe_id}", {"slug": existing.get("slug")})
    return {"id": recipe_id, "restored": True}
