from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import quote, unquote_plus, urlencode

from starlette.datastructures import QueryParams
from starlette.requests import Request

STAY = "reader"
ONCE = "once"
ANCHOR_COOKIE = "pub_anchor"
MEMBER_COOKIE = "pub_member"
MEMBER_COOKIE_MAX_AGE = 180 * 24 * 3600
STAY_COOKIE_PREFIX = "pub_stay_"
STAY_COOKIE_MAX_AGE = 30 * 60
UNLOCKED_COOKIE = "pub_unlocked"
UNLOCKED_COOKIE_MAX_AGE = 60

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_ANCHOR_RE = re.compile(
    r"^(?:rv-thread-[A-Za-z0-9_-]{1,128}|present(?:=[1-9][0-9]{0,4})?|[A-Za-z][A-Za-z0-9_-]{0,127})$"
)
_TAG_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content")
_SPACE_PATH_MAX = 8
_SPACE_NUMBERS = (("space_position", 0, 10_000_000), ("space_offset", 0, 100_000), ("space_limit", 1, 100))
_SPACE_QUERY_MAX = 200
_LANG_RE = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,3}")


@dataclass(frozen=True)
class Place:
    page_id: str | None = None
    page_version: int | None = None
    version: int | None = None
    comments: bool = False
    tags: tuple[tuple[str, str], ...] = field(default=())
    section: str | None = None
    space: tuple[tuple[str, str], ...] = field(default=())
    screen: bool = False
    lang: str | None = None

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
        out.update(self.space)
        if self.screen:
            out["refresh"] = "auto"
        if self.lang:
            out["lang"] = self.lang
        return out


def screen_from(params: Mapping[str, str]) -> bool:
    return params.get("refresh") == "auto"


def tags_from(params: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    return tuple((key, str(params[key])[:200]) for key in _TAG_KEYS if params.get(key))


def lang_from(params: QueryParams) -> str | None:
    values = params.getlist("lang")
    if len(values) == 1 and _LANG_RE.fullmatch(values[0]):
        return values[0]
    return None


def without_lang(target: str) -> str:
    path, sep, query = target.partition("?")
    if not sep:
        return target
    kept = [piece for piece in query.split("&") if piece and unquote_plus(piece.partition("=")[0]) != "lang"]
    return path + ("?" + "&".join(kept) if kept else "")


def with_lang(target: str, lang: str | None) -> str:
    if not lang:
        return target
    return target + ("&" if "?" in target else "?") + urlencode({"lang": lang})


def _only(params: QueryParams, key: str) -> str | None:
    values = params.getlist(key)
    return values[0] if len(values) == 1 else None


def space_from(params: QueryParams) -> tuple[tuple[str, str], ...]:
    space = _only(params, "space")
    if space is None or not _ID_RE.match(space):
        return ()
    out: list[tuple[str, str]] = [("space", space)]
    path = _only(params, "space_path")
    if path is not None:
        trail = path.split(",")
        if (
            len(trail) <= _SPACE_PATH_MAX
            and len(set(trail)) == len(trail)
            and trail[-1] == space
            and all(_ID_RE.match(item) for item in trail)
        ):
            out.append(("space_path", path))
    for key, low, high in _SPACE_NUMBERS:
        value = _only(params, key)
        if value is not None and value.isascii() and value.isdigit() and len(value) <= 8 and low <= int(value) <= high:
            out.append((key, str(int(value))))
    query = _only(params, "space_q")
    if query is not None and query and len(query) <= _SPACE_QUERY_MAX:
        out.append(("space_q", query))
    return tuple(out)


def place_from(
    page: str = "",
    page_version: str = "",
    version: str = "",
    comments: str = "",
    tags: tuple[tuple[str, str], ...] = (),
    space: tuple[tuple[str, str], ...] = (),
    screen: bool = False,
    lang: str | None = None,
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
        space=space,
        screen=screen,
        lang=lang,
    )


def valid_id(value: str) -> bool:
    return bool(_ID_RE.match(value or ""))


def anchor_for(cookie: str, share_id: str) -> str | None:
    share, _, anchor = (cookie or "").partition(":")
    return anchor if share == share_id and _ANCHOR_RE.match(anchor) else None


def stay_cookie(share_id: str) -> str:
    return STAY_COOKIE_PREFIX + share_id


def stay_mark(path: str) -> str:
    return hashlib.sha256(path.encode("utf-8")).hexdigest()[:24]


def reader_path(request: Request) -> str:
    return str(request.scope.get("agnes_artifacts_original_path") or request.url.path)


def same_site(reader_host: str, main_host: str) -> bool:
    reader = reader_host.lower().rstrip(".")
    main = main_host.lower().rstrip(".")
    if not reader or not main:
        return False
    if reader == main:
        return True
    for host, other in ((reader, main), (main, reader)):
        parent = host.partition(".")[2]
        if "." in parent and (other == parent or other.endswith("." + parent)):
            return True
    return False


def printing_once(request: Request) -> bool:
    return request.query_params.get(STAY) == ONCE


def moving_inside_reader(request: Request) -> bool:
    return (request.headers.get("sec-fetch-site") or "").lower() == "same-origin"


def without_stay(request: Request) -> str:
    query = [(k, v) for k, v in request.query_params.multi_items() if k != STAY]
    return reader_path(request) + (f"?{urlencode(query)}" if query else "")


def opened_in_tab(request: Request, *, strict: bool = False) -> bool:
    if request.method != "GET":
        return False
    if "text/html" not in (request.headers.get("accept") or "").lower():
        return False
    dest = (request.headers.get("sec-fetch-dest") or "").lower()
    if dest:
        return dest == "document"
    return not strict


def viewer_url(main_origin: str, artifact_id: str, place: Place, *, full_page: bool = False) -> str:
    query = place.query()
    if full_page:
        query["standalone"] = "1"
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
    if place.screen:
        query["refresh"] = "auto"
    if place.lang:
        query["lang"] = place.lang
    return f"{base}?{urlencode({**query, **dict(place.tags), **dict(place.space)})}"
