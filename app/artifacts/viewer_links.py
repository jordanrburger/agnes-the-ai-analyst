from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import quote, urlencode

from starlette.requests import Request

STAY = "reader"
ANCHOR_COOKIE = "pub_anchor"
MEMBER_COOKIE = "pub_member"
MEMBER_COOKIE_MAX_AGE = 180 * 24 * 3600
STAY_COOKIE_PREFIX = "pub_stay_"

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_ANCHOR_RE = re.compile(r"^(?:rv-thread-[A-Za-z0-9_-]{1,128}|present(?:=1)?)$")
_TAG_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content")


@dataclass(frozen=True)
class Place:
    page_id: str | None = None
    page_version: int | None = None
    version: int | None = None
    comments: bool = False
    tags: tuple[tuple[str, str], ...] = field(default=())
    section: str | None = None

    def query(self) -> dict[str, str]:
        out: dict[str, str] = {}
        if self.page_id:
            out["page"] = self.page_id
            if self.page_version:
                out["page_version"] = str(self.page_version)
        elif self.version:
            out["version"] = str(self.version)
        if self.comments:
            out["comments"] = "1"
        out.update(self.tags)
        return out


def tags_from(params: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    return tuple((key, str(params[key])[:200]) for key in _TAG_KEYS if params.get(key))


def place_from(
    page: str = "",
    page_version: str = "",
    version: str = "",
    comments: str = "",
    tags: tuple[tuple[str, str], ...] = (),
) -> Place:
    def number(value: str) -> int | None:
        return int(value) if value.isdigit() and 0 < int(value) < 1_000_000 else None

    page_id = page if _ID_RE.match(page or "") else None
    return Place(
        page_id=page_id,
        page_version=number(page_version) if page_id else None,
        version=None if page_id else number(version),
        comments=comments == "1",
        tags=tags,
    )


def valid_id(value: str) -> bool:
    return bool(_ID_RE.match(value or ""))


def anchor_for(cookie: str, share_id: str) -> str | None:
    share, _, anchor = (cookie or "").partition(":")
    return anchor if share == share_id and _ANCHOR_RE.match(anchor) else None


def stay_cookie(share_id: str) -> str:
    return STAY_COOKIE_PREFIX + share_id


def moving_inside_reader(request: Request) -> bool:
    return (request.headers.get("sec-fetch-site") or "").lower() == "same-origin"


def without_stay(request: Request) -> str:
    query = [(k, v) for k, v in request.query_params.multi_items() if k != STAY]
    path = request.scope.get("agnes_artifacts_original_path") or request.url.path
    return path + (f"?{urlencode(query)}" if query else "")


def opened_in_tab(request: Request, *, strict: bool = False) -> bool:
    if request.method != "GET":
        return False
    if "text/html" not in (request.headers.get("accept") or "").lower():
        return False
    dest = (request.headers.get("sec-fetch-dest") or "").lower()
    if dest:
        return dest == "document"
    return not strict


def viewer_url(main_origin: str, artifact_id: str, place: Place) -> str:
    query = {k: v for k, v in place.query().items() if not k.startswith("utm_")}
    url = f"{main_origin}/artifacts/{quote(artifact_id, safe='')}" + (f"?{urlencode(query)}" if query else "")
    return url + (f"#{place.section}" if place.section else "")


def probe_url(main_origin: str, share_id: str, place: Place) -> str:
    return f"{main_origin}/artifacts/open?{urlencode({'share': share_id, **place.query()})}"


def reader_url(reader_origin: str, share_id: str, place: Place) -> str:
    base = f"{reader_origin}/p/{quote(share_id, safe='')}"
    query: dict[str, str] = {STAY: "1"}
    if place.page_id:
        base += f"/pages/{quote(place.page_id, safe='')}"
        if place.page_version:
            base += f"/v/{place.page_version}"
    elif place.comments:
        base += "/review"
        if place.version:
            query["v"] = str(place.version)
    elif place.version:
        base += f"/v/{place.version}"
    return f"{base}?{urlencode({**query, **dict(place.tags)})}"
