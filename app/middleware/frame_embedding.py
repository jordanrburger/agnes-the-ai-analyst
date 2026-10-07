from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

EMBED_PARAM = "embedded"
EMBED_VALUE = "1"


@dataclass(frozen=True)
class EmbeddablePage:
    route: str
    section: str
    review: str

    @property
    def pattern(self) -> re.Pattern[str]:
        parts = re.split(r"\{[^}]+\}", self.route)
        return re.compile("^" + "[^/]+".join(re.escape(p) for p in parts) + "$")


EMBEDDABLE_PAGES: tuple[EmbeddablePage, ...] = (
    EmbeddablePage("/artifacts/{artifact_id}", section="artifact", review="artifact-page"),
    EmbeddablePage("/admin/store/submissions", section="store-submissions", review="store-submissions"),
    EmbeddablePage(
        "/admin/store/submissions/{submission_id}", section="store-submissions", review="store-submission-detail"
    ),
    EmbeddablePage("/admin/corporate-memory", section="corporate-memory", review="corporate-memory"),
    EmbeddablePage("/marketplace/flea/{entity_id}", section="store-entry", review="store-entry"),
)

_BY_ROUTE = {page.route: page for page in EMBEDDABLE_PAGES}


def embed_requested(query_string: str | bytes) -> bool:
    if isinstance(query_string, bytes):
        query_string = query_string.decode("latin-1")
    return (EMBED_PARAM, EMBED_VALUE) in parse_qsl(query_string, keep_blank_values=True)


def page_for_scope(scope: Any) -> EmbeddablePage | None:
    if scope.get("method") not in ("GET", "HEAD"):
        return None
    route = scope.get("route")
    page = _BY_ROUTE.get(getattr(route, "path", None) or "")
    if page is None or not page.pattern.match(scope.get("path", "")):
        return None
    return page


def embedded_page(scope: Any) -> EmbeddablePage | None:
    if not embed_requested(scope.get("query_string", b"")):
        return None
    return page_for_scope(scope)


def page_for_path(path: str) -> EmbeddablePage | None:
    for page in EMBEDDABLE_PAGES:
        if page.pattern.match(path):
            return page
    return None


def frame_url_for(url: str | None) -> str | None:
    if not url or not url.startswith("/") or url.startswith("//") or "\\" in url:
        return None
    parts = urlsplit(url)
    if page_for_path(parts.path) is None:
        return None
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != EMBED_PARAM]
    query.append((EMBED_PARAM, EMBED_VALUE))
    return urlunsplit(("", "", parts.path, urlencode(query), parts.fragment))


def pane_patterns(page: EmbeddablePage) -> list[str]:
    return [p.pattern.pattern for p in EMBEDDABLE_PAGES if p.section == page.section]
