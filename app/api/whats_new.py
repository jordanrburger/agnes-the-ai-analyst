"""``GET /api/whats-new`` — the product changelog of the running build, as JSON.

Same source as the ``/whats-new`` web page (`app.web.router.whats_new_page`):
`app.whats_new` parses the bundled ``CHANGELOG.md`` plus any pending
``changelog.d/`` fragments of exactly this build. This endpoint exists so a
non-browser caller — chiefly `agnes changelog` — can read the same content.
Any authenticated user; no admin gate, matching the web page.
"""

from __future__ import annotations

import os

from fastapi import APIRouter, Depends, Query
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel

from app import whats_new
from app.auth.dependencies import get_current_user

router = APIRouter(prefix="/api", tags=["whats-new"])

#: Sane default and upper bound for `limit` — this is a changelog, not a
#: paginated feed; nobody needs hundreds of versions in one response.
DEFAULT_LIMIT = 5
MAX_LIMIT = 20


class WhatsNewEntryModel(BaseModel):
    headline: str
    detail: str
    breaking: bool


class WhatsNewSectionModel(BaseModel):
    name: str
    entries: list[WhatsNewEntryModel]


class WhatsNewVersionModel(BaseModel):
    version: str
    date: str | None
    is_build: bool
    sections: list[WhatsNewSectionModel]


class WhatsNewResponse(BaseModel):
    running_version: str
    versions: list[WhatsNewVersionModel]


def _version_key(version: str) -> Version | None:
    """Parsed `packaging.version.Version`, or ``None`` when unparseable —
    an unparseable version never satisfies a `since` filter rather than
    raising out of the endpoint."""
    try:
        return Version(version)
    except InvalidVersion:
        return None


def _is_newer_than(version: whats_new.Version, since_base: str) -> bool:
    """True iff `version` is strictly newer than the released version
    `since_base`. The `__build__` pseudo-version (this build's still-pending
    changelog.d/ fragments) is always newer — it sits ahead of every
    released version by definition."""
    if version.is_build:
        return True
    since_key = _version_key(since_base)
    this_key = _version_key(version.version)
    if since_key is None or this_key is None:
        return version.version != since_base
    return this_key > since_key


def _serialize_entry(entry: whats_new.Entry) -> WhatsNewEntryModel:
    return WhatsNewEntryModel(headline=entry.headline_md, detail=entry.detail_md, breaking=entry.breaking)


def _serialize_version(version: whats_new.Version) -> WhatsNewVersionModel:
    return WhatsNewVersionModel(
        version=version.version,
        date=version.date,
        is_build=version.is_build,
        sections=[
            WhatsNewSectionModel(name=section.name, entries=[_serialize_entry(e) for e in section.entries])
            for section in version.sections
        ],
    )


@router.get("/whats-new", response_model=WhatsNewResponse)
async def api_whats_new(
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Number of versions to return."),
    since: str | None = Query(
        None, description="Only versions strictly newer than this one (e.g. the version you upgraded from)."
    ),
    user: dict = Depends(get_current_user),
) -> WhatsNewResponse:
    """The product changelog, parsed and returned as JSON.

    Reuses `app.whats_new`'s parse (never re-parses the changelog
    differently): `load_versions()` (released versions, newest first) with
    `load_build()`'s pending-fragment pseudo-version prepended when this
    build carries unreleased changes. `since` compares with
    `whats_new.base_version()` and proper (PEP 440) version ordering, and
    always keeps the `__build__` group when one exists — it is always newer
    than any released version.
    """
    versions = whats_new.load_versions()
    build = whats_new.load_build()
    if build is not None:
        versions = [build, *versions]

    if since:
        since_base = whats_new.base_version(since)
        versions = [v for v in versions if _is_newer_than(v, since_base)]

    versions = versions[:limit]

    running = os.environ.get("AGNES_VERSION", "dev")
    return WhatsNewResponse(
        running_version=whats_new.base_version(running),
        versions=[_serialize_version(v) for v in versions],
    )
