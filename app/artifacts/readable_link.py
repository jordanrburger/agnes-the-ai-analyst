"""The readable link ``https://<main host>/a/<link words>`` and its pages.

A signed-in caller is redirected exactly as ``/artifacts/open`` redirects
them: to the in-app viewer when they may read the artifact there, otherwise to
the reader link, where today's checks decide. An anonymous caller gets a small
page of link-preview tags that continues to the reader link; the tags name the
artifact only when an anonymous reader may open it, and are a generic card
otherwise. Unknown, retired and malformed words all get the same 404 page.
Every response is ``no-store`` and ``no-referrer`` with a strict CSP, and every
redirect target is built from configured origins only.
"""

from __future__ import annotations

import functools
import html
from typing import Any

from starlette.responses import HTMLResponse, RedirectResponse, Response

CARD_PATH = "/artifacts/link-card.png"

_CSP = (
    "default-src 'none'; img-src 'none'; style-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def _hardened(response: Response) -> Response:
    response.headers["cache-control"] = "no-store"
    response.headers["referrer-policy"] = "no-referrer"
    response.headers["content-security-policy"] = _CSP
    response.headers["x-robots-tag"] = "noindex"
    return response


def _document(title: str, head: str, body: str) -> str:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="referrer" content="no-referrer"><meta name="robots" content="noindex">'
        f"<title>{html.escape(title)}</title>\n{head}</head><body>{body}</body></html>"
    )


def not_found() -> Response:
    page = _document("This link does not exist", "", "<h1>This link does not exist</h1>")
    return _hardened(HTMLResponse(page, status_code=404))


def throttled() -> Response:
    from app.artifacts.link_throttle import RETRY_AFTER_S

    page = _document("Try again in a moment", "", "<h1>Try again in a moment</h1>")
    response = HTMLResponse(page, status_code=429, headers={"Retry-After": str(RETRY_AFTER_S)})
    return _hardened(response)


def redirect(target: str) -> Response:
    return _hardened(RedirectResponse(url=target, status_code=302))


def open_target(user: dict[str, Any] | None, artifact: dict[str, Any] | None, host: str, share: str, place: Any) -> str:
    """Where ``/artifacts/open`` and ``/a/`` send a caller: the in-app viewer
    for someone who may read the artifact there, the reader link otherwise."""
    from app.artifacts import viewer_links
    from app.artifacts.access import effective_level
    from app.instance_config import artifacts_origin, get_artifact_viewer_enabled

    if (
        user is not None
        and artifact is not None
        and artifact.get("status") != "trashed"
        and get_artifact_viewer_enabled()
        and effective_level(user, artifact) is not None
    ):
        return viewer_links.viewer_url("", str(artifact["id"]), place, full_page=artifact.get("open_as") == "full_page")
    return viewer_links.reader_url(artifacts_origin(host), share, place)


def _generic_tags(readable_url: str, origin: str) -> list[tuple[str, str]]:
    from app.instance_config import get_instance_name
    from src.artifacts import covers

    brand = get_instance_name() or "Agnes"
    image = f"{origin}{CARD_PATH}"
    return [
        ("og:title", f"{brand} · Artifact"),
        ("og:description", "Sign in to view"),
        ("og:url", readable_url),
        ("og:image", image),
        ("og:image:width", str(covers.COVER_WIDTH)),
        ("og:image:height", str(covers.COVER_HEIGHT)),
        ("og:image:type", "image/png"),
        ("og:type", "website"),
        ("og:site_name", brand),
        ("twitter:card", "summary_large_image"),
        ("twitter:image", image),
    ]


def preview_page(artifact: dict[str, Any], *, readable_url: str, origin: str, reader_target: str) -> Response:
    """The 200 page an anonymous caller (a person or a link-preview crawler) gets."""
    from app.api.artifacts_reader import meta_tags_html, preview_tags

    tags = preview_tags(artifact, og_url=readable_url)
    title = str(artifact.get("title") or "") if tags else ""
    if not tags:
        tags = _generic_tags(readable_url, origin)
        title = tags[0][1]
    target = html.escape(reader_target, quote=True)
    head = meta_tags_html(tags) + f'<meta http-equiv="refresh" content="0;url={target}">\n'
    body = f'<p><a href="{target}">Open the artifact</a></p>'
    return _hardened(HTMLResponse(_document(title or "Artifact", head, body)))


@functools.lru_cache(maxsize=4)
def _card_png(brand: str) -> bytes:
    from src.artifacts import covers

    return covers.render_card("Sign in to view", None, None, f"{brand} · Artifact")


def card_image() -> Response:
    from app.instance_config import get_instance_name

    response = Response(_card_png(get_instance_name() or "Agnes"), media_type="image/png")
    response.headers["cache-control"] = "public, max-age=86400"
    return response


__all__ = ["CARD_PATH", "card_image", "not_found", "open_target", "preview_page", "redirect", "throttled"]
