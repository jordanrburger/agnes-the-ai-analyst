"""User documentation API — the pages in ``app/user_docs/`` as data.

``GET /api/documentation`` lists (or, with ``q``, searches) the pages visible
on this instance; ``GET /api/documentation/{slug}`` returns one page as
Markdown with the instance's brand and URL substituted. Triple-surface with
``agnes docs list|show`` and the MCP tools ``documentation_search`` /
``documentation_get``, which is how the chat agent answers product questions
from the same text the ``/documentation`` web pages render. See
``app/documentation.py``.

Any authenticated user: the pages are the same shipped text on every
instance, and nothing in them depends on who asks.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app import documentation
from app.auth.dependencies import get_current_user
from app.instance_config import get_instance_brand_short

router = APIRouter(tags=["documentation"])


class DocumentationEntry(BaseModel):
    slug: str
    title: str
    summary: str
    section: str
    audience: str
    url: str
    #: Only on a search: how strongly the page matched, and the first line
    #: that did.
    score: int | None = None
    snippet: str | None = None


class DocumentationList(BaseModel):
    query: str | None
    pages: list[DocumentationEntry]
    count: int


class DocumentationPage(DocumentationEntry):
    markdown: str
    headings: list[str]


def _server_url(request: Request) -> str:
    """The browser-facing origin. Not ``request.base_url`` alone: the MCP
    tools reach this API by a self-call to an INTERNAL address (default
    ``http://localhost:8000``), and a page ``url`` built from that is a link
    the user cannot open. An operator-pinned origin wins, then
    ``server.public_url``; the request's own host is the last resort."""
    from app.auth.public_url import pinned_public_base_url
    from app.instance_config import absolute_http_origin, get_public_url

    return absolute_http_origin(pinned_public_base_url()) or get_public_url() or str(request.base_url).rstrip("/")


def _entry(page: documentation.DocPage, request: Request, **extra) -> dict:
    brand = get_instance_brand_short()
    server_url = _server_url(request)
    return {
        "slug": page.slug,
        "title": documentation.substitute(page.title, brand=brand, server_url=server_url),
        "summary": documentation.substitute(page.summary, brand=brand, server_url=server_url),
        "section": documentation.substitute(page.section, brand=brand, server_url=server_url),
        "audience": page.audience,
        "url": f"{server_url}/documentation/{page.slug}",
        **extra,
    }


MAX_LIST_LIMIT = 200


MAX_QUERY_LENGTH = 2000


@router.get("/api/documentation", response_model=DocumentationList)
def list_documentation(
    request: Request,
    q: str | None = Query(
        None,
        max_length=MAX_QUERY_LENGTH,
        description="Search terms, at most 2,000 characters; omit to list every page",
    ),
    limit: int = Query(50, ge=1, le=MAX_LIST_LIMIT),
    user: dict = Depends(get_current_user),
):
    """The documentation pages on this instance, in index order — or, with
    ``q``, ranked by how well they match."""
    if q and q.strip():
        pages = [
            _entry(
                page,
                request,
                score=score,
                snippet=snippet or None,
            )
            for page, score, snippet in documentation.search(q, brand=get_instance_brand_short(), limit=limit)
        ]
    else:
        pages = [_entry(page, request) for page in documentation.visible_pages()[:limit]]
    return {"query": q or None, "pages": pages, "count": len(pages)}


@router.get("/api/documentation/api-reference", response_model=DocumentationPage)
async def get_api_reference(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """The REST API reference (``docs/api-reference.md``) as Markdown. Unlisted:
    it is not one of the user-guide pages."""
    from pathlib import Path

    md_path = Path(__file__).resolve().parent.parent.parent / "docs" / "api-reference.md"
    try:
        markdown = md_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HTTPException(
            status_code=404,
            detail="The API reference is missing from this deployment.",
        ) from exc
    headings = [line[3:].strip() for line in markdown.splitlines() if line.startswith("## ")]
    return {
        "slug": "api-reference",
        "title": "API reference",
        "summary": "Every REST endpoint, grouped by area.",
        "section": "Reference",
        "audience": "developer",
        "url": f"{_server_url(request)}/documentation/api",
        "markdown": markdown,
        "headings": headings,
    }


@router.get("/api/documentation/{slug}", response_model=DocumentationPage)
async def get_documentation_page(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """One page as Markdown."""
    page = documentation.get_page(slug)
    if page is None:
        raise HTTPException(
            status_code=404,
            detail=f"No documentation page '{slug}' on this instance. List them with GET /api/documentation.",
        )
    brand = get_instance_brand_short()
    return {
        **_entry(page, request),
        "markdown": documentation.page_markdown(page, brand=brand, server_url=_server_url(request)),
        "headings": [documentation.substitute(h, brand=brand, server_url="") for h in page.headings()],
    }
