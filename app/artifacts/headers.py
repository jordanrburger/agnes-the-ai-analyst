"""Response headers for the artifacts host — spec §8.1, verbatim.

The artifacts host serves **author-controlled HTML** at a stable link. One
host, many authors, and nothing between them but this header set, so it is
written down once here and asserted over the whole reader router by
``tests/test_artifacts_headers.py`` rather than trusted to each handler.

Why each piece earns its place:

* ``sandbox`` **without** ``allow-same-origin`` is the load-bearing one: it
  gives every document an opaque origin, so artifact A's script cannot
  read B's DOM, cookies or storage even though A and B share a hostname and
  a cookie jar. Nothing else on this list would stop that.
* ``allow-popups-to-escape-sandbox``: a tab the document opens (a
  ``target="_blank"`` link, ``window.open``) is an ordinary tab, not a second
  sandbox. Without it the new tab inherited the opaque origin, so an Agnes
  page opened from an artifact could not call its own API, and a reader-host
  page refused to open at all (``Cross-Origin-Opener-Policy`` vs. a
  sandboxed opener). The document itself stays sandboxed. What the escape
  gives up is one layer of the 2026-09-24 CSRF audit — "not even a popup can
  submit a form" — so a page opened from an artifact is exactly as capable as
  a link the reader follows from an e-mail; ``CsrfOriginMiddleware`` is what
  refuses a cookie-borne state change from it, pinned for every mutating
  route by ``tests/test_artifacts_reader_host_cannot_csrf_main_origin.py``.
  It widens no data channel: the sandboxed document could already navigate
  a tab to a URL carrying data.
* ``connect-src`` is the reader host and nothing else: the document may ask
  its OWN host for its live data (wave 2, §2.3) and cannot reach any other
  origin with ``fetch``, ``XHR``, ``WebSocket`` or ``sendBeacon``. Without an
  asset origin to name it stays ``'none'`` — an unnamed host is not a
  channel worth opening.
* ``worker-src 'none'`` stops a service worker from installing itself as a
  persistent interceptor for the whole host — the one capability that would
  outlive the document that asked for it.
* ``script-src 'self' 'unsafe-inline'`` exists for the vendored visualization
  libraries under ``/_static/`` (see ``app/web/static/vendor/LICENSES.md``)
  and for the author's own inline scripts. Note what is NOT there: no
  ``https:``, so an artifact cannot pull a script off the network, and no
  ``'strict-dynamic'``.
* ``frame-ancestors 'none'`` everywhere except ``/review/frame``
  (:data:`FRAME_CSP`), the one document the same-host review page embeds,
  and ``/v/{n}/embed`` (:func:`embed_csp`), the one document the MAIN
  Agnes origin frames — the compare modal's read-only preview
  (``connect-src 'none'``) and the companion page's ask frame (the reading
  page's ``connect-src``, reader host only) — named exactly, never ``*``.
* ``X-Robots-Tag`` is on EVERY reader response, content or not: a share link
  is "anyone who has the link", which is not the same as "index me".

``Cache-Control: private, no-store`` rather than a revalidation policy: a
artifact's reader gate is re-evaluated per request (grants can be revoked,
a password epoch can move), and a shared cache holding one byte of a
password-locked document would outlive that decision.

The chrome half (:func:`apply_chrome_headers`) is the *inverse* posture — an
Agnes-owned page with the ordinary app security headers — because the review
page, the unlock form and the version picker hold the reader's identity and
must NOT be sandboxed into an opaque origin.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:  # pragma: no cover - typing only
    from starlette.responses import Response

#: The CSP of spec §8.1, for any response carrying author content.
CONTENT_CSP = (
    "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads; default-src 'none'; "
    "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src data: blob:; "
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

#: The agent-discovery relations, relative to the artifact so they resolve
#: on whichever host answered. Mirrored by :func:`app.artifacts.pages.
#: agent_head_links` in the document itself, because a text extractor keeps
#: body text and drops response headers.
DESCRIBED_BY_LINK = (
    '</context>; rel="describedby", </llms.txt>; rel="help", '
    '</skill>; rel="help"; title="Artifacts skill", </agent>; rel="help"; title="Artifacts subagent"'
)


#: The gate pages (sign-in, unlock, errors, guest sign-in): Agnes's own markup,
#: same-origin scripts and stylesheets (the app's look), inline styles, a
#: same-origin form and one same-origin ``fetch``. Nothing inline may run and
#: nothing external loads.
GATE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
    "connect-src 'self'; "
    "img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
)


GOOGLE_FRAME_SRC = "frame-src https://docs.google.com/spreadsheets/ https://docs.google.com/document/"


def _open_google_frames(policy: str) -> str:
    return policy.replace("frame-src 'none'", GOOGLE_FRAME_SRC)


def content_csp(
    asset_origin: str | None = None,
    *,
    frame: bool = False,
    assets: str | None = None,
    google_frames: bool = False,
) -> str:
    """The §8.1 policy, with the reader host named EXPLICITLY as a source.

    ``sandbox`` (without ``allow-same-origin``) gives the document an opaque
    origin. CSP's ``'self'`` keyword is specified as a match against the
    document's ORIGIN, and an engine that takes that literally matches
    nothing under this very policy, refusing the vendored libraries and
    the reader menu. A host source (``https://hub.example.com``) is matched
    against the request URL, which the sandbox does not touch — so the
    reader host is named explicitly and ``'self'`` stays only for engines
    that resolve it from the URL (Chromium does; verified headless).
    """
    base = FRAME_CSP if frame else CONTENT_CSP
    if google_frames:
        base = _open_google_frames(base)
    if not asset_origin:
        return base
    from app.switches import switch_value

    if assets and switch_value("artifact_knowledge_spaces"):
        base = base.replace("img-src data: blob:", f"img-src data: blob: {assets}").replace(
            "media-src data: blob:", f"media-src data: blob: {assets}"
        )
    connect = asset_origin
    if not frame and switch_value("artifact_live_cursors"):
        socket_origin = _socket_origin(asset_origin)
        if socket_origin:
            connect = f"{asset_origin} {socket_origin}"
    return (
        base.replace("script-src 'self' 'unsafe-inline'", f"script-src 'self' {asset_origin} 'unsafe-inline'")
        .replace("style-src 'self' 'unsafe-inline'", f"style-src 'self' {asset_origin} 'unsafe-inline'")
        # The `/data` routes the vendored helper calls live on this very
        # host; naming the origin (rather than `'self'`, inert under
        # `sandbox`) keeps every other destination unreachable.
        .replace("connect-src 'none'", f"connect-src {connect}")
        # The bundled design-system fonts (`/_static/fonts/*.woff2`) load
        # from this same host; `data:` stays for an author's own inlined
        # font.
        .replace("font-src data:", f"font-src data: {asset_origin}")
    )


def _socket_origin(asset_origin: str) -> str | None:
    scheme, sep, rest = asset_origin.partition("://")
    if not sep or not rest:
        return None
    if scheme == "https":
        return f"wss://{rest}"
    if scheme == "http":
        return f"ws://{rest}"
    return None


def asset_origin_for(request: object) -> str:
    """``scheme://host[:port]`` exactly as the reader's browser sees this
    request — the value :func:`content_csp` names as the asset source.
    Honours ``X-Forwarded-Proto`` (Caddy terminates TLS in front of the
    api role) and keeps the port the browser used (the local stack runs
    on ``hub.localhost:8010``)."""
    headers = request.headers  # type: ignore[attr-defined]
    scheme = (headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()  # type: ignore[attr-defined]
    host = (headers.get("host") or "").strip()
    return f"{scheme}://{host}"


def assets_source_for(request: object) -> str | None:
    share_id = getattr(request, "path_params", {}).get("share_id")
    if not share_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(share_id)):
        return None
    return f"{asset_origin_for(request)}/p/{share_id}/assets/"


def apply_content_headers(
    response: Response,
    *,
    frame: bool = False,
    asset_origin: str | None = None,
    assets: str | None = None,
    google_frames: bool = False,
) -> None:
    """Stamp the §8.1 set on a response that carries author content.

    ``frame=True`` selects :data:`FRAME_CSP` — only ``/review/frame`` may.
    ``asset_origin`` names the reader host as a script/style source (see
    :func:`content_csp` for why ``'self'`` alone is inert under ``sandbox``);
    it is also the one ``connect-src`` the document may reach.

    ``x-frame-options`` is set EXPLICITLY (rather than left to
    ``SecurityHeadersMiddleware``, which ``setdefault``s ``DENY`` on every
    response): the middleware's default would make the review frame
    un-embeddable in the review page and silently break the one route whose
    whole purpose is to be embedded. Setting it here on both branches keeps
    the two headers agreeing about the same decision.
    """
    h = response.headers
    h["content-security-policy"] = content_csp(asset_origin, frame=frame, assets=assets, google_frames=google_frames)
    h["x-frame-options"] = "SAMEORIGIN" if frame else "DENY"
    h["x-content-type-options"] = "nosniff"
    # No speculative DNS resolution of hosts named in author content: a
    # lookup carries data in the name even where no request ever follows.
    h["x-dns-prefetch-control"] = "off"
    h["referrer-policy"] = "no-referrer"
    h["cache-control"] = "private, no-store"
    h["cross-origin-opener-policy"] = "same-origin"
    h["permissions-policy"] = PERMISSIONS_POLICY
    h["x-robots-tag"] = ROBOTS
    h["link"] = DESCRIBED_BY_LINK


#: Private response header by which a route tells
#: :class:`app.middleware.security_headers.SecurityHeadersMiddleware` "my CSP
#: names an explicit ``frame-ancestors`` allowlist — do not default an
#: ``X-Frame-Options`` onto me". The middleware strips it before the response
#: leaves the process. ``X-Frame-Options`` cannot express "this one other
#: origin" (``ALLOW-FROM`` is dead in every engine), and leaving ``DENY`` next
#: to a CSP allowlist makes the response's two framing statements disagree.
FRAME_ALLOWLIST_SENTINEL = "x-agnes-frame-allowlist"

#: A browser origin: scheme, lower-case host (or bracketed IPv6), optional port.
_ORIGIN_RE = re.compile(r"^https?://(?:[a-z0-9.-]+|\[[0-9a-f:.]+\])(?::\d{1,5})?$")

_CONNECT_SRC_RE = re.compile(r"connect-src [^;]*")


def main_origin() -> str:
    """``scheme://host[:port]`` of the MAIN Agnes site, or ``""``.

    Derived from the same setting the sign-in handoff redirects to
    (:func:`app.instance_config.get_public_url`), reduced to an origin: path,
    query and credentials are dropped, and anything that is not a plain
    origin is refused rather than spliced into a CSP directive.
    """
    from app.instance_config import get_public_url

    raw = get_public_url()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not host:
        return ""
    if ":" in host:
        host = f"[{host}]"
    origin = f"{parts.scheme}://{host}" + (f":{port}" if port else "")
    return origin if _ORIGIN_RE.match(origin) else ""


def embed_csp(
    asset_origin: str | None,
    parent_origin: str,
    *,
    ask: bool = False,
    assets: str | None = None,
    google_frames: bool = False,
    presence: bool = False,
) -> str:
    """The content policy for ``/p/{share_id}/v/{n}/embed``.

    Identical to :func:`content_csp` — the sandbox without
    ``allow-same-origin`` stays the load-bearing clause — except:

    * ``frame-ancestors`` names exactly ``parent_origin`` (the main Agnes
      site, never ``*``, never the reader host itself), or ``'none'`` when
      the instance has no public URL to name;
    * ``connect-src 'none'`` for the plain embed: the compare modal's
      read-only preview carries no live-data token, so there is no channel
      worth opening. In ``ask`` mode — the companion page's frame, which
      carries the reading page's data token — ``connect-src`` stays the
      reader host's own origin, exactly as on ``/p/{share_id}``: the frame
      gets the rules of the reading page, nothing more.
    """
    policy = content_csp(asset_origin, assets=assets, google_frames=google_frames)
    connect = asset_origin if asset_origin and ask else "'none'"
    socket_origin = _socket_origin(asset_origin) if asset_origin and ask and presence else None
    if socket_origin:
        connect = f"{asset_origin} {socket_origin}"
    policy = _CONNECT_SRC_RE.sub(f"connect-src {connect}", policy)
    ancestors = parent_origin or "'none'"
    return policy.replace("frame-ancestors 'none'", f"frame-ancestors {ancestors}")


def embed_gate_csp(asset_origin: str, parent_origin: str) -> str:
    """The policy of the small "sign in on the reader host first" page an
    embed answers a signed-out caller with: :data:`GATE_CSP`'s shape (one
    same-host script, inline styles, nothing else), framable by the main
    origin so the parent can be told why the frame is empty."""
    ancestors = parent_origin or "'none'"
    script = f"'self' {asset_origin}" if asset_origin else "'self'"
    return (
        f"default-src 'none'; script-src {script}; style-src 'unsafe-inline'; img-src data:; "
        f"form-action 'none'; frame-ancestors {ancestors}; base-uri 'none'; object-src 'none'"
    )


def apply_embed_headers(response: Response, *, csp: str, parent_origin: str) -> None:
    """Stamp an embed response (the document or its gate page).

    With a parent origin to name, ``X-Frame-Options`` is left OFF and the
    middleware is told not to default one on (see
    :data:`FRAME_ALLOWLIST_SENTINEL`); without one, the response is as
    unframable as every other reader response.
    """
    h = response.headers
    h["content-security-policy"] = csp
    if parent_origin:
        h[FRAME_ALLOWLIST_SENTINEL] = "1"
        if "x-frame-options" in h:
            del h["x-frame-options"]
    else:
        h["x-frame-options"] = "DENY"
    h["x-content-type-options"] = "nosniff"
    h["referrer-policy"] = "no-referrer"
    h["cache-control"] = "private, no-store"
    h["permissions-policy"] = PERMISSIONS_POLICY
    h["x-robots-tag"] = ROBOTS


def player_csp(player_origins: tuple[str, ...], parent_origin: str) -> str:
    ancestors = f"'self' {parent_origin}" if parent_origin else "'self'"
    return (
        f"default-src 'none'; frame-src {' '.join(player_origins)}; style-src 'unsafe-inline'; img-src data:; "
        f"script-src 'none'; base-uri 'none'; form-action 'none'; object-src 'none'; frame-ancestors {ancestors}"
    )


def player_permissions_policy(player_origins: tuple[str, ...]) -> str:
    allowlist = " ".join(f'"{origin}"' for origin in player_origins)
    return PERMISSIONS_POLICY.replace(
        "fullscreen=(self)", f"fullscreen=(self {allowlist}), autoplay=(self {allowlist})"
    )


def apply_player_headers(response: Response, *, player_origins: tuple[str, ...], parent_origin: str) -> None:
    h = response.headers
    h["content-security-policy"] = player_csp(player_origins, parent_origin)
    h[FRAME_ALLOWLIST_SENTINEL] = "1"
    if "x-frame-options" in h:
        del h["x-frame-options"]
    h["x-content-type-options"] = "nosniff"
    h["referrer-policy"] = "strict-origin-when-cross-origin"
    h["cache-control"] = "private, no-store"
    h["cross-origin-opener-policy"] = "same-origin"
    h["permissions-policy"] = player_permissions_policy(player_origins)
    h["x-robots-tag"] = ROBOTS


ASSET_CSP = "sandbox; default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


def apply_asset_headers(response: Response) -> None:
    h = response.headers
    h["content-security-policy"] = ASSET_CSP
    h["x-frame-options"] = "DENY"
    h["x-content-type-options"] = "nosniff"
    h["referrer-policy"] = "no-referrer"
    h["cache-control"] = "private, no-store"
    h["cross-origin-opener-policy"] = "same-origin"
    h["permissions-policy"] = PERMISSIONS_POLICY
    h["x-robots-tag"] = ROBOTS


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
    """Caching for ``/_static/`` — the one reader-host asset class that is
    Agnes's own bytes and therefore safe (and worth) caching.

    ``public`` deliberately: these files hold no reader-specific anything, and
    a shared cache in front of the host should keep them.

    A day, not a year and not ``immutable``: the names are stable
    (``chart.umd.min.js`` is what artifacts and the skill reference), so a
    release that upgrades a vendored library changes the bytes behind the
    SAME URL. An immutable year would keep readers on the old library; a day
    bounds that.
    """
    h = response.headers
    h["cache-control"] = "public, max-age=86400"
    h["x-content-type-options"] = "nosniff"
    h["referrer-policy"] = "no-referrer"
    h["x-robots-tag"] = ROBOTS


__all__ = [
    "ASSET_CSP",
    "CONTENT_CSP",
    "DESCRIBED_BY_LINK",
    "FRAME_ALLOWLIST_SENTINEL",
    "FRAME_CSP",
    "GATE_CSP",
    "GOOGLE_FRAME_SRC",
    "PERMISSIONS_POLICY",
    "ROBOTS",
    "apply_asset_headers",
    "apply_chrome_headers",
    "apply_content_headers",
    "apply_embed_headers",
    "apply_player_headers",
    "apply_static_headers",
    "assets_source_for",
    "embed_csp",
    "embed_gate_csp",
    "main_origin",
    "player_csp",
    "player_permissions_policy",
]
