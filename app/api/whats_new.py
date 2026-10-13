"""``GET /api/whats-new`` — the product changelog of the running build, as JSON.

Same source as the ``/whats-new`` web page (`app.web.router.whats_new_page`):
`app.whats_new` parses the bundled ``CHANGELOG.md`` plus any pending
``changelog.d/`` fragments of exactly this build. This endpoint exists so a
non-browser caller — chiefly `agnes changelog` — can read the same content.
Any authenticated user; no admin gate, matching the web page.

Deliberately narrower than the web page: `whats_new_page` also pins the
admin-authored news item on top when that feature is enabled
(`get_news_enabled()`), so one "what's new" destination serves both. This
endpoint returns ONLY the product changelog — an agent or script reading it
is asking "what changed in the software", not "what has an admin announced" —
and makes no claim of parity with the page's rendered content.
"""

from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException, Query
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, Field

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
    headline_html: str = Field(description="`headline` rendered to HTML by the server's sanitizer.")
    detail_html: str = Field(
        description="`detail` rendered to HTML by the server's sanitizer; empty when there is none."
    )


class WhatsNewSectionModel(BaseModel):
    name: str
    is_removed: bool
    entries: list[WhatsNewEntryModel]


class WhatsNewVersionModel(BaseModel):
    version: str
    date: str | None
    is_build: bool
    sections: list[WhatsNewSectionModel]


class WhatsNewResponse(BaseModel):
    running_version: str
    running_build: str = Field(description="The build stamp of the running version, empty when it carries none.")
    page: int | None = Field(None, description="The page returned; set only when the request asks for a `page`.")
    total_pages: int | None = Field(
        None, description="How many pages the changelog has; set only when the request asks for a `page`."
    )
    versions: list[WhatsNewVersionModel]


def _version_key(version: str) -> Version | None:
    """Parsed `packaging.version.Version`, or ``None`` when unparseable."""
    try:
        return Version(version)
    except InvalidVersion:
        return None


def _parse_since(since: str) -> Version:
    """Strictly parse the caller-supplied `since` version.

    Validated up front, once, rather than folded into the per-version
    comparison: `since` is caller input, so an unparseable value is a
    client error (422) with a message naming what was wrong — never
    silently treated as "matches nothing" or "matches everything"."""
    base = whats_new.base_version(since)
    key = _version_key(base)
    if key is None:
        raise HTTPException(status_code=422, detail=f"'since' is not a valid version: {since!r}")
    return key


def _is_newer_than(version: whats_new.Version, since_key: Version) -> bool:
    """True iff `version` is strictly newer than `since_key`.

    The `__build__` pseudo-version (this build's still-pending
    changelog.d/ fragments) is always newer — it sits ahead of every
    released version by definition. A released version whose OWN version
    string fails to parse (a handful of very old, pre-semver changelog
    labels) is EXCLUDED from a `since`-filtered result entirely — documented
    policy, never a string-inequality fallback, which could put it on
    either side of the cut for the wrong reason."""
    if version.is_build:
        return True
    this_key = _version_key(version.version)
    if this_key is None:
        return False
    return this_key > since_key


def _serialize_entry(entry: whats_new.Entry) -> WhatsNewEntryModel:
    return WhatsNewEntryModel(
        headline=entry.headline_md,
        detail=entry.detail_md,
        breaking=entry.breaking,
        headline_html=entry.headline_html,
        detail_html=entry.detail_html,
    )


def _serialize_version(version: whats_new.Version) -> WhatsNewVersionModel:
    return WhatsNewVersionModel(
        version=version.version,
        date=version.date,
        is_build=version.is_build,
        sections=[
            WhatsNewSectionModel(
                name=section.name, is_removed=section.is_removed, entries=[_serialize_entry(e) for e in section.entries]
            )
            for section in version.sections
        ],
    )


@router.get("/whats-new", response_model=WhatsNewResponse)
def api_whats_new(
    limit: int | None = Query(
        None,
        ge=1,
        le=MAX_LIMIT,
        description=(
            "Number of versions to return. Omitted: every version newer than `since` when it is given "
            f"(so a long upgrade gap is never cut short), otherwise the {DEFAULT_LIMIT} newest."
        ),
    ),
    since: str | None = Query(
        None, description="Only versions strictly newer than this one (e.g. the version you upgraded from)."
    ),
    page: int | None = Query(
        None,
        ge=1,
        description=(
            "One page of the changelog, as the `/whats-new` page shows it. "
            "Cannot be combined with `limit` or `since`; past the last page, the last page is returned."
        ),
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
    than any released version. An unparseable `since` is a 422 client
    error; a released version whose own label doesn't parse (very old,
    pre-semver entries) is excluded from a `since`-filtered result rather
    than guessed at.

    This is the PRODUCT changelog only — unlike the `/whats-new` web page,
    which pins the admin-authored news item on top when that feature is on,
    this endpoint never mixes the two. There is no news-parity claim here.

    A plain ``def`` on purpose: a cache miss parses a multi-megabyte file,
    so FastAPI runs it in the threadpool instead of on the event loop.
    """
    running = os.environ.get("AGNES_VERSION", "dev")
    if page is not None:
        if limit is not None or since is not None:
            raise HTTPException(status_code=422, detail="'page' cannot be combined with 'limit' or 'since'")
        versions, total_pages = whats_new.page(page)
        return _response(running, versions, min(page, total_pages), total_pages)

    versions = whats_new.load_versions()
    build = whats_new.load_build()
    if build is not None:
        versions = [build, *versions]

    if since is not None:
        since_key = _parse_since(since)
        versions = [v for v in versions if _is_newer_than(v, since_key)]

    if limit is None and since is None:
        limit = DEFAULT_LIMIT
    if limit is not None:
        versions = versions[:limit]

    whats_new.render(versions)
    return _response(running, versions, None, None)


def _response(
    running: str, versions: list[whats_new.Version], page: int | None, total_pages: int | None
) -> WhatsNewResponse:
    return WhatsNewResponse(
        running_version=whats_new.base_version(running),
        running_build=running.partition("+")[2],
        page=page,
        total_pages=total_pages,
        versions=[_serialize_version(v) for v in versions],
    )
