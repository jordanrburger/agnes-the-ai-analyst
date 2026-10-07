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

    running = os.environ.get("AGNES_VERSION", "dev")
    return WhatsNewResponse(
        running_version=whats_new.base_version(running),
        versions=[_serialize_version(v) for v in versions],
    )
