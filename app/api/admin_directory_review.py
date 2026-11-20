from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.api.directory import require_directory
from app.api.people_gate import require_people
from app.auth.access import require_admin
from app.cursor import decode_key_cursor, encode_key_cursor, raise_invalid_cursor
from src.audit_helpers import log_safe
from src.repositories import directory_repo

router = APIRouter(prefix="/api/admin/directory", tags=["admin-directory"])

RESOURCE = "directory"


class ProviderState(BaseModel):
    source: str
    account_status: Literal["active", "suspended", "disabled", "deleted"]
    departure: bool = Field(
        default=False,
        description="Whether this status counts as the person having left: `disabled` or `deleted`, and `suspended` for Google Workspace.",
    )


class OnlyInProviderPerson(BaseModel):
    person_id: str
    email: str
    name: str | None = None
    user_id: str | None = None
    title: str | None = None
    unit_path: list[str] | None = None
    providers: list[ProviderState] = Field(description="What each identity provider says about the person.")
    edited: bool = Field(description="Whether an admin edit of a value is stored for the person.")


class DirectoryOnlyInProvider(BaseModel):
    main_source: str | None = Field(description="The main source these people are missing from.")
    data: list[OnlyInProviderPerson]
    has_more: bool
    next_cursor: str | None = None


class ProviderNotice(BaseModel):
    person_id: str
    email: str
    name: str | None = None
    user_id: str | None = None
    held_by: str = Field(description="The source that keeps the person in the directory.")
    admin_held: bool = Field(description="Whether an admin keeps the person, so only an admin can mark them as left.")
    providers: list[ProviderState]


class DirectoryProviderNotices(BaseModel):
    data: list[ProviderNotice]
    has_more: bool
    next_cursor: str | None = None


def _cursor(cursor: str | None) -> tuple[str, str] | None:
    try:
        return decode_key_cursor(cursor, parts=2)
    except ValueError:
        raise_invalid_cursor()


@router.get("/only-in-provider", response_model=DirectoryOnlyInProvider)
def list_only_in_provider(
    limit: int = Query(default=100, ge=1, le=200),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    _people: None = Depends(require_people),
) -> DirectoryOnlyInProvider:
    """The people an identity provider lists who the main source does not, by email, a page of `limit` (at most 200) paged by `cursor` from `next_cursor`. Empty while the directory has no main source. Each item says what the providers report about the person (`providers`), whether an admin edit of a value is stored (`edited`) and the account (`user_id`). Decide with `PATCH /api/admin/directory/people/{person}`: `included: true` adds the person to the directory, `ignored: true` hides them until the provider says something different. A person a provider reports as ended is not listed; see `GET /provider-notices`. While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    after = _cursor(cursor)
    repo = directory_repo()
    items, has_more = repo.only_in_provider(limit, after)
    main = repo.main_source()
    log_safe(user_id=user.get("id"), action="directory.only_in_provider_read", resource=RESOURCE)
    return DirectoryOnlyInProvider(
        main_source=main["source"] if main else None,
        data=[OnlyInProviderPerson(**item) for item in items],
        has_more=has_more,
        next_cursor=encode_key_cursor([items[-1]["email"], items[-1]["person_id"]]) if has_more and items else None,
    )


@router.get("/provider-notices", response_model=DirectoryProviderNotices)
def list_provider_notices(
    limit: int = Query(default=100, ge=1, le=200),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    _people: None = Depends(require_people),
) -> DirectoryProviderNotices:
    """The people an identity provider reports as having left whom a source still keeps in the directory, by email, a page of `limit` (at most 200) paged by `cursor` from `next_cursor`. `held_by` names the source that keeps the person, `admin_held` is true when an admin does; only then can an admin mark the person as having left with `PATCH /api/admin/directory/people/{person}` and `left: true`. `providers` lists every provider's account status, and `departure` marks the ones that report the person as having left. The list is the same with or without a main source: without one, an import or SCIM source that still lists the person keeps them too. While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    after = _cursor(cursor)
    items, has_more = directory_repo().provider_notices(limit, after)
    log_safe(user_id=user.get("id"), action="directory.provider_notices_read", resource=RESOURCE)
    return DirectoryProviderNotices(
        data=[ProviderNotice(**item) for item in items],
        has_more=has_more,
        next_cursor=encode_key_cursor([items[-1]["email"], items[-1]["person_id"]]) if has_more and items else None,
    )
