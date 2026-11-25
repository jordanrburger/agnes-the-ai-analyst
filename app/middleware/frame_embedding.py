from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.observability.metrics import path_template_of

EMBED_PARAM = "embedded"
EMBED_VALUE = "1"


@dataclass(frozen=True)
class EmbeddablePage:
    route: str
    section: str
    review: str
    inbox: bool = True

    @property
    def pattern(self) -> re.Pattern[str]:
        pieces = re.split(r"(\{[^}]+\})", self.route)
        body = "".join(
            (".+" if piece.endswith(":path}") else "[^/]+") if piece.startswith("{") else re.escape(piece)
            for piece in pieces
        )
        return re.compile("^" + body + "$")


EMBEDDABLE_PAGES: tuple[EmbeddablePage, ...] = (
    EmbeddablePage("/artifacts/{artifact_id}", section="artifact", review="artifact-page"),
    EmbeddablePage("/marketplace/flea/{entity_id}", section="store", review="store-entry"),
    EmbeddablePage("/chat", section="agents", review="agent-conversation"),
    EmbeddablePage(
        "/computers/{computer_id}/view/{path:path}", section="computers", review="computer-screen", inbox=False
    ),
)

_BY_ROUTE = {page.route: page for page in EMBEDDABLE_PAGES}

QUIET_REQUESTS: tuple[str, ...] = (
    r"^/api/chat/sessions/[^/]+/(ticket|prepare)$",
    r"^/api/chat/status/ticket$",
    r"^/api/telemetry/",
)


def embed_requested(query_string: str | bytes) -> bool:
    if isinstance(query_string, bytes):
        query_string = query_string.decode("latin-1")
    return (EMBED_PARAM, EMBED_VALUE) in parse_qsl(query_string, keep_blank_values=True)


def page_for_scope(scope: Any) -> EmbeddablePage | None:
    if scope.get("method") not in ("GET", "HEAD"):
        return None
    page = _BY_ROUTE.get(path_template_of(scope))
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
    page = page_for_path(parts.path)
    if page is None or not page.inbox:
        return None
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != EMBED_PARAM]
    query.append((EMBED_PARAM, EMBED_VALUE))
    return urlunsplit(("", "", parts.path, urlencode(query), parts.fragment))


def pane_patterns(page: EmbeddablePage) -> list[str]:
    return [p.pattern.pattern for p in EMBEDDABLE_PAGES if p.section == page.section]
