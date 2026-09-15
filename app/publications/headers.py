"""Response headers for the publications host — spec §8.1, verbatim.

The publications host serves **author-controlled HTML** at a stable link. One
host, many authors, and nothing between them but this header set, so it is
written down once here and asserted over the whole reader router by
``tests/test_publications_headers.py`` rather than trusted to each handler.

Why each piece earns its place:

* ``sandbox`` **without** ``allow-same-origin`` is the load-bearing one: it
  gives every document an opaque origin, so publication A's script cannot
  read B's DOM, cookies or storage even though A and B share a hostname and
  a cookie jar. Nothing else on this list would stop that.
* ``connect-src 'none'`` removes the exfiltration channel (``fetch``,
  ``XHR``, ``WebSocket``, ``sendBeacon``) a document would otherwise have to
  anything it can name.
* ``worker-src 'none'`` stops a service worker from installing itself as a
  persistent interceptor for the whole host — the one capability that would
  outlive the document that asked for it.
* ``script-src 'self' 'unsafe-inline'`` exists for the two vendored libraries
  under ``/_static/`` and for the author's own inline scripts. Note what is
  NOT there: no ``https:``, so a publication cannot pull a script off the
  network, and no ``'strict-dynamic'``.
* ``frame-ancestors 'none'`` everywhere except ``/review/frame``
  (:data:`FRAME_CSP`), the one document the same-host review page embeds.
* ``X-Robots-Tag`` is on EVERY reader response, content or not: a share link
  is "anyone who has the link", which is not the same as "index me".

``Cache-Control: private, no-store`` rather than a revalidation policy: a
publication's reader gate is re-evaluated per request (grants can be revoked,
a password epoch can move), and a shared cache holding one byte of a
password-locked document would outlive that decision.

The chrome half (:func:`apply_chrome_headers`) is the *inverse* posture — an
Agnes-owned page with the ordinary app security headers — because the review
page, the unlock form and the version picker hold the reader's identity and
must NOT be sandboxed into an opaque origin.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from starlette.responses import Response

#: The CSP of spec §8.1, for any response carrying author content.
CONTENT_CSP = (
    "sandbox allow-scripts allow-popups allow-downloads; default-src 'none'; "
    "script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
    "font-src data:; media-src data: blob:; connect-src 'none'; worker-src 'none'; frame-src 'none'; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

#: Same, for the one document the review page embeds. Derived by replacement
#: so the two strings cannot drift in any other clause.
FRAME_CSP = CONTENT_CSP.replace("frame-ancestors 'none'", "frame-ancestors 'self'")

#: Nothing a published document has any business asking a browser for.
#: ``fullscreen=(self)`` stays: a chart or a slide deck legitimately wants it,
#: and it grants no access to anything outside the document.
PERMISSIONS_POLICY = (
    "camera=(), microphone=(), geolocation=(), payment=(), usb=(), midi=(), display-capture=(), fullscreen=(self)"
)

#: Told to every reader response — a share link is not an invitation to index.
ROBOTS = "noindex, nofollow"

#: The agent-discovery relations, relative to the publication so they resolve
#: on whichever host answered. Mirrored by :func:`app.publications.pages.
#: agent_head_links` in the document itself, because a text extractor keeps
#: body text and drops response headers.
DESCRIBED_BY_LINK = '</context>; rel="describedby", </llms.txt>; rel="help"'


def apply_content_headers(response: Response, *, frame: bool = False) -> None:
    """Stamp the §8.1 set on a response that carries author content.

    ``frame=True`` selects :data:`FRAME_CSP` — only ``/review/frame`` may.

    ``x-frame-options`` is set EXPLICITLY (rather than left to
    ``SecurityHeadersMiddleware``, which ``setdefault``s ``DENY`` on every
    response): the middleware's default would make the review frame
    un-embeddable in the review page and silently break the one route whose
    whole purpose is to be embedded. Setting it here on both branches keeps
    the two headers agreeing about the same decision.
    """
    h = response.headers
    h["content-security-policy"] = FRAME_CSP if frame else CONTENT_CSP
    h["x-frame-options"] = "SAMEORIGIN" if frame else "DENY"
    h["x-content-type-options"] = "nosniff"
    h["referrer-policy"] = "no-referrer"
    h["cache-control"] = "private, no-store"
    h["cross-origin-opener-policy"] = "same-origin"
    h["permissions-policy"] = PERMISSIONS_POLICY
    h["x-robots-tag"] = ROBOTS
    h["link"] = DESCRIBED_BY_LINK


def apply_chrome_headers(response: Response) -> None:
    """Stamp the non-content set: Agnes's own pages and JSON on the host.

    These responses are Agnes-authored (the review page, the unlock form, the
    version picker, every JSON body), so they get the ordinary app posture —
    framing denied, no sandbox — plus the ``noindex`` every reader-host
    response carries. The baseline ``SecurityHeadersMiddleware`` would supply
    most of this by ``setdefault``; stating it here means a reader response's
    posture does not depend on middleware ordering.
    """
    h = response.headers
    h["content-security-policy"] = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
    h["x-frame-options"] = "DENY"
    h["x-content-type-options"] = "nosniff"
    h["referrer-policy"] = "no-referrer"
    h["cross-origin-opener-policy"] = "same-origin"
    h["permissions-policy"] = PERMISSIONS_POLICY
    h["x-robots-tag"] = ROBOTS


def apply_static_headers(response: Response) -> None:
    """Immutable caching for ``/_static/`` — the one reader-host asset class
    that is Agnes's own bytes and therefore safe (and worth) caching.

    ``public`` deliberately: these files hold no reader-specific anything, and
    a shared cache in front of the host should keep them.
    """
    h = response.headers
    h["cache-control"] = "public, max-age=31536000, immutable"
    h["x-content-type-options"] = "nosniff"
    h["referrer-policy"] = "no-referrer"
    h["x-robots-tag"] = ROBOTS


__all__ = [
    "CONTENT_CSP",
    "DESCRIBED_BY_LINK",
    "FRAME_CSP",
    "PERMISSIONS_POLICY",
    "ROBOTS",
    "apply_chrome_headers",
    "apply_content_headers",
    "apply_static_headers",
]
