from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field, StringConstraints

from app.auth.access import require_admin
from app.auth.directory_sync import source_admin
from src.audit_helpers import log_safe
from src.directory.sources.hr import SCIM_KIND
from src.repositories import directory_hr_repo

router = APIRouter(prefix="/api/admin/directory", tags=["admin-directory"])

RESOURCE = "directory"
SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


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
