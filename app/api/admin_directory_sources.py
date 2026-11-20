from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, StringConstraints

from app.auth.access import require_admin
from app.auth.directory_sync import source_admin
from app.auth.super_admin import guard_unit_group_members
from src.audit_helpers import log_safe
from src.directory.main_source import MainSourceError
from src.directory.sources.hr import SCIM_KIND
from src.repositories import directory_hr_repo, directory_repo

router = APIRouter(
    prefix="/api/admin/directory",
    tags=["admin-directory"],
    dependencies=[Depends(require_admin), Depends(guard_unit_group_members)],
)

RESOURCE = "directory"
SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


def main_source_http(exc: MainSourceError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code, "message": exc.message})


def _gate() -> None:
    from app.api.directory import require_directory
    from app.api.people_gate import require_people

    require_people()
    require_directory()


class DirectorySourceCreate(BaseModel):
    """A new SCIM source. `name` is the source's name in the source order (lowercase letters, digits and hyphens)."""

    name: SourceName
    kind: Literal["scim"] = "scim"
    rank: int | None = Field(default=None, ge=1)


class DirectorySourceConfig(BaseModel):
    name: str
    kind: str
    rank: int | None = None
    main: bool = Field(default=False, description="Whether this is the main source.")
    held_empty: list[str] = Field(
        default_factory=list, description="Fields this source holds even when it sends them empty."
    )
    row_count: int = 0
    unmatched: int = 0
    last_event_at: datetime | None = Field(
        default=None, description="When the identity provider last pushed a change to this source."
    )
    scim_users: int = Field(default=0, description="How many users the identity provider pushed.")
    scim_endpoint: str = Field(default="", description="The base URL to give the identity provider.")


class ScimTokenIn(BaseModel):
    expires_in_days: int = Field(default=365, ge=1, le=730)


class ScimTokenOut(BaseModel):
    source: str
    token: str = Field(description="The bearer token; shown once and never retrievable again.")
    token_id: str
    scope: str
    expires_at: datetime
    scim_endpoint: str = Field(description="Base URL to give the identity provider as the SCIM connector URL.")
    note: str


def _scim_source_or_404(name: str) -> dict[str, Any]:
    header = directory_hr_repo().header(name)
    if header is None or header["kind"] != SCIM_KIND:
        raise source_admin.invalid("directory_source_not_found", f"No SCIM source named {name!r}.", status=404)
    return header


def config_out(name: str) -> DirectorySourceConfig:
    from src.repositories import directory_scim_repo

    repo = directory_hr_repo()
    header = repo.header(name) or {}
    return DirectorySourceConfig(
        name=name,
        kind=header.get("kind", SCIM_KIND),
        rank=header.get("rank"),
        main=bool(header.get("main")),
        held_empty=list(header.get("held_empty") or []),
        row_count=header.get("row_count") or 0,
        unmatched=repo.unmatched_count(name),
        last_event_at=header.get("last_event_at"),
        scim_users=directory_scim_repo().count(name),
        scim_endpoint=source_admin.scim_endpoint(),
    )


@router.post("/sources", response_model=DirectorySourceConfig, status_code=201)
def add_directory_source(
    body: DirectorySourceCreate, user: dict = Depends(require_admin), _g: None = Depends(_gate)
) -> DirectorySourceConfig:
    """Add a SCIM endpoint (`scim`) as a directory source: an identity provider or an HR system's service pushes people to it over SCIM 2.0. The settings are written to `directory.sources.<name>` in the instance configuration, read on every call. A SCIM source goes last in the source order; reorder with `PATCH /sources/{source}`. Issue its bearer token with `POST /sources/{source}/scim-token`. `422 directory_source_invalid` names the field to fix; `409 directory_source_exists` for a name that is taken. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    values = body.model_dump(exclude={"name", "rank"}, exclude_none=True)
    source_admin.create_source(body.name, values)
    if body.rank is not None:
        source_admin.update_source(body.name, body.rank)
    log_safe(
        user_id=user.get("id"),
        action="directory.source_add",
        resource=RESOURCE,
        params={"source": body.name, "kind": body.kind, "fields": sorted(values)},
    )
    return config_out(body.name)


@router.get("/sources/{source}", response_model=DirectorySourceConfig)
def get_directory_source(
    source: SourceName = Path(description="Name of the SCIM source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(_gate),
) -> DirectorySourceConfig:
    """One SCIM source: its place in the source order, the endpoint to give the identity provider, how many users were pushed, when the last push came and how many records wait under Review > Unmatched. `404 directory_source_not_found` for any other source. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _scim_source_or_404(source)
    return config_out(source)


@router.post("/sources/{source}/scim-token", response_model=ScimTokenOut, status_code=201)
def issue_scim_token(
    body: ScimTokenIn | None = None,
    source: SourceName = Path(description="Name of the SCIM source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(_gate),
) -> ScimTokenOut:
    """Issue the bearer token an identity provider uses at this SCIM source's endpoint (`scim_endpoint`, the SCIM connector URL). The token is shown once and cannot be read again; issuing a new one revokes the earlier one of this source. It belongs to a service account made for the source and works at `/scim/v2` only, for this source only. `expires_in_days` is 365 unless set (1 to 730). `404 directory_source_not_found` for a source that is not a SCIM source. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _scim_source_or_404(source)
    issued = source_admin.issue_scim_token(source, (body or ScimTokenIn()).expires_in_days)
    log_safe(
        user_id=user.get("id"),
        action="directory.scim_token_issue",
        resource=RESOURCE,
        params={"source": source, "token_id": issued["token_id"], "expires_at": issued["expires_at"].isoformat()},
    )
    return ScimTokenOut(
        source=source,
        token=issued["token"],
        token_id=issued["token_id"],
        scope=issued["scope"],
        expires_at=issued["expires_at"],
        scim_endpoint=source_admin.scim_endpoint(),
        note="Shown once. Give it to the identity provider as the secret token of the SCIM connector.",
    )


class MainSourceCandidate(BaseModel):
    source: str
    kind: str
    people: int = Field(description="How many people the source holds now.")


class MainSourceOut(BaseModel):
    source: str | None = Field(description="The main source, or `null` when the directory has none.")
    kind: Literal["import", "scim"] | None = None
    eligible: list[MainSourceCandidate] = Field(description="The sources that can be the main source.")


class MainSourcePreviewIn(BaseModel):
    source: str | None = Field(
        default=None, max_length=64, description="The source to preview as the main source; `null` previews none."
    )


class MainSourcePerson(BaseModel):
    person_id: str
    email: str
    name: str | None = None
    before: str | None = Field(default=None, description="The person's status before the change, for departures.")
    after: str | None = Field(default=None, description="The person's status after the change, for departures.")
    new_email: str | None = Field(default=None, description="The primary email the person gets, for renames.")


class MainSourceGroup(BaseModel):
    count: int
    sample: list[MainSourcePerson] = Field(description="The first people of the group by email, at most 20.")


class MainSourcePlanOut(BaseModel):
    source: str | None
    current: str | None
    plan_id: str = Field(description="Pass it to `PUT /main-source` to apply exactly this preview.")
    leaving: MainSourceGroup = Field(description="People only an identity provider lists, who leave the directory.")
    edited_leaving: MainSourceGroup = Field(
        description="The same, but with admin edits that stay on the person's record."
    )
    returning: MainSourceGroup = Field(description="People who join the directory again.")
    departures: MainSourceGroup = Field(description="People whose status changes between active and departed.")
    primary_emails: MainSourceGroup = Field(
        description="People whose primary email changes to the main source's: not on confirm, but the next time the main source sends them."
    )


class MainSourceSetIn(BaseModel):
    source: str | None = Field(default=None, max_length=64, description="The new main source; `null` drops it.")
    plan_id: str = Field(pattern="^[0-9a-f]{64}$", description="The `plan_id` of the preview being applied.")


class MainSourceSetOut(BaseModel):
    source: str | None
    previous: str | None
    leaving: int
    edited_leaving: int
    returning: int
    departures: int
    primary_emails: int


@router.get("/main-source", response_model=MainSourceOut)
def get_main_source(user: dict = Depends(require_admin), _g: None = Depends(_gate)) -> MainSourceOut:
    """The main source of the directory and the sources that can become it. The main source decides who is listed: a person it does not list leaves the directory unless an admin keeps them, and its primary email wins. Only an import, an API or job source, or a SCIM source can be the main source (`eligible`, with `people` held now). `source` is `null` while the directory has none, which is how it behaves before an admin chooses one. Change it with `POST /main-source/preview` and `PUT /main-source`. While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    repo = directory_repo()
    main = repo.main_source()
    eligible = [
        MainSourceCandidate(source=r["source"], kind=r["kind"], people=r.get("row_count") or 0)
        for r in repo.list_sources()
        if r["kind"] in ("import", "scim")
    ]
    log_safe(user_id=user.get("id"), action="directory.main_source_read", resource=RESOURCE)
    return MainSourceOut(
        source=main["source"] if main else None, kind=main["kind"] if main else None, eligible=eligible
    )


@router.post("/main-source/preview", response_model=MainSourcePlanOut)
def preview_main_source(
    body: MainSourcePreviewIn, user: dict = Depends(require_admin), _g: None = Depends(_gate)
) -> MainSourcePlanOut:
    """Show what making `source` the main source (`null`: no main source) would change, and write nothing: who leaves the directory (`leaving`, and `edited_leaving` for people with admin edits that stay), who joins it again (`returning`), who becomes departed or active (`departures`) and whose primary email changes the next time the main source sends them (`primary_emails`), each as a `count` and a `sample` of at most 20. `plan_id` identifies this exact preview; `PUT /main-source` applies it only while nothing changed. `404 directory_source_not_found`, `422 main_source_not_eligible` for a source that is not an import, API, job or SCIM source. While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    try:
        plan = directory_repo().main_source_plan(body.source)
    except MainSourceError as exc:
        raise main_source_http(exc) from exc
    log_safe(
        user_id=user.get("id"),
        action="directory.main_source_preview",
        resource=RESOURCE,
        params={"source": body.source},
    )
    return MainSourcePlanOut(**plan)


@router.put("/main-source", response_model=MainSourceSetOut)
def set_main_source(
    body: MainSourceSetIn, user: dict = Depends(require_admin), _g: None = Depends(_gate)
) -> MainSourceSetOut:
    """Make `source` the main source (`null`: drop it), applying the preview named by `plan_id`. The people the preview listed leave or return, statuses change, and the main source goes first in the source order. Primary emails do not change on confirm: each person in `primary_emails` gets the main source's address the next time the main source sends them (an import or a SCIM push), and the old address becomes an alias. `409 main_source_plan_stale` when the directory changed since the preview; preview again. `404 directory_source_not_found`, `422 main_source_not_eligible`. Answers the counts applied. This route is not offered over MCP: it changes who is in the directory, so the admin confirms it in Directory > Sources or with the CLI. With super admin mode on, a change that would add or remove members of a unit group holding rights only a super admin grants is refused unless a super admin makes it (`403 super_admin_required`). While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    try:
        done = directory_repo().set_main_source(body.source, plan_id=body.plan_id)
    except MainSourceError as exc:
        raise main_source_http(exc) from exc
    log_safe(
        user_id=user.get("id"),
        action="directory.main_source_set",
        resource=RESOURCE,
        params={
            "from": done["previous"],
            "to": done["source"],
            **{k: done[k] for k in ("leaving", "edited_leaving", "returning", "departures", "primary_emails")},
        },
    )
    return MainSourceSetOut(**done)
