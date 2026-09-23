"""Who is asking, on the publications host — spec §8.2–§8.3.

This module is the whole authorization surface of the reader host, and its
most important property is a **negative** one:

    ``resolve_reader_context`` never reads the ``access_token`` cookie.

The main origin's session cookie may well be present on this host — when
data-apps are hosted on sibling sub-domains Agnes widens the session cookie to
the shared parent domain (``app.instance_config.session_cookie_domain``), and
``hub.<base>`` is such a sibling. Accepting it here would mean author-supplied
HTML runs on a host that holds a live main-origin credential, which is exactly
the arrangement the one-time handoff exists to avoid. So the reader host has
its own cookie, minted only by ``/_handoff``, with its own ``typ`` claim
(``src/artifacts/secrets.py``), and a valid ``access_token`` alone gets the
same handoff redirect as no cookie at all. ``tests/test_publications_handoff.
py::test_main_session_cookie_alone_never_authorises_reader`` is the guard.

Three credentials are accepted, in this precedence:

1. ``pub_session`` — the viewer cookie the handoff minted. Proves IDENTITY
   only; the caller's CURRENT level is re-derived from grants on every
   request, so a revoked grant takes effect on the next click rather than in
   12 hours.
2. ``Authorization: Bearer <PAT>`` — for the CLI and agents, resolved by the
   ordinary resolver. A PAT is explicit auth, so it wins nothing extra: the
   same level derivation applies.
3. ``X-Publication-Guest: <invitation_id>.<secret>`` — an invited guest, who
   may read this one publication and write/resolve/delete their OWN threads.
   Only consulted when there is no signed-in actor, because a signed-in
   identity is strictly more informative than an invitation.

Two gates then run, in this order, because they answer different questions:

* **visibility** ("may anyone without an instance identity see this at all?")
  — an ``instance`` publication with no actor and no guest is not refused, it
  is *redirected* into the handoff. A JSON/API caller gets ``401`` instead,
  since a redirect is not an answer a machine can act on.
* **password** ("does this browser know the secret?") — independent of the
  above and bypassed by manage-and-above and by guests (the invitation is the
  grant). The unlock proof is the ``pub_unlock_<share_id>`` cookie or the
  ``X-Publication-Password`` header; the cookie carries the
  ``password_epoch`` it was minted under, so a password change or a link
  rotation invalidates every cookie in the wild without revoking anything.

``need="meta"`` skips the password gate only: ``/meta`` and ``/live`` are
metadata about a locked document (its title, its version count), which the
spec makes readable while locked so a reader can tell WHY they are stuck.
The visibility gate still applies — metadata about an instance-only
publication is still instance-only.
"""

from __future__ import annotations

import secrets as _secrets
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import quote

from fastapi import Request

from src.artifacts.errors import NotFound
from src.artifacts.secrets import (
    DATA_TOKEN_TYPE,
    nonce_hash,
    password_active,
    read_data_token,
    read_guest_cookie,
    read_unlock_cookie,
    read_viewer_session,
)

#: The viewer cookie the handoff mints. Host-only (no ``Domain=``), so it
#: cannot travel to the main origin even if the two share a parent domain.
VIEWER_COOKIE = "pub_session"

#: The one-time handoff nonce, set by the reader host before the redirect and
#: consumed by ``/_handoff``. Ties the redemption to the browser that started
#: the flow: a code intercepted in a log or a Referer is useless without it.
HANDOFF_NONCE_COOKIE = "pub_hs"

#: Unlock-proof cookie prefix; the share id is part of the NAME so several
#: unlocked publications coexist in one browser, and part of the signed
#: payload so the name is routing rather than authorization.
UNLOCK_COOKIE_PREFIX = "pub_unlock_"

#: A browser's guest session on one artifact (``pub_guest_<share_id>``),
#: minted by ``POST /p/{share_id}/guest/session`` in exchange for the
#: invitation the link's fragment carries. Path-scoped to ``/p/<share_id>``.
GUEST_COOKIE_PREFIX = "pub_guest_"

#: Double-submit CSRF token for the host's own form POSTs (the unlock form).
CSRF_COOKIE = "pub_csrf"
CSRF_FIELD = "csrf_token"

#: Machine equivalents of the two browser gates.
GUEST_HEADER = "x-publication-guest"
PASSWORD_HEADER = "x-publication-password"

#: The nonce cookie's life: long enough to sign in on the main origin, short
#: enough that an abandoned flow does not leave a usable handle around.
HANDOFF_NONCE_TTL_SECONDS = 5 * 60

#: How long a redeemable handoff code lives in the coordination backend.
HANDOFF_CODE_TTL_SECONDS = 60

#: How long a one-time embed code (compare modal, side by side) lives. Long
#: enough for the modal to set both frame ``src`` attributes after the POST
#: that minted them; a frame that has not loaded by then asks again.
EMBED_CODE_TTL_SECONDS = 120


def unlock_cookie_name(share_id: str) -> str:
    return f"{UNLOCK_COOKIE_PREFIX}{share_id}"


def guest_cookie_name(share_id: str) -> str:
    return f"{GUEST_COOKIE_PREFIX}{share_id}"


# ---------------------------------------------------------------------------
# the resolved context
# ---------------------------------------------------------------------------


@dataclass
class ReaderContext:
    """Everything a reader route needs to know about its caller.

    ``actor`` is the service's actor dict — ``{"id", "level"}`` — rather than
    a raw user row, because the service takes a pre-computed ``level`` and
    re-deriving it per call would mean a second round of group/grant lookups
    on a route that already did them.
    """

    publication: dict
    actor: dict | None = None
    level: str | None = None
    guest: dict | None = None
    unlocked: bool = True
    #: The viewer session was minted during admin view-as: reads work as
    #: the viewed-as person, every write is refused (``view_as_read_only``).
    read_only: bool = False

    @property
    def share_id(self) -> str:
        return str(self.publication["share_id"])

    @property
    def publication_id(self) -> str:
        return str(self.publication["id"])

    @property
    def service_actor(self) -> dict:
        """The actor to hand the service: the signed-in user, or the guest.

        Exactly one of the two, never both — a guest who also has a viewer
        session IS that user, and the service's per-row "your own thread"
        rules must attribute the write to the stronger identity.
        """
        if self.actor is not None:
            return self.actor
        if self.guest is not None:
            return {"guest_id": str(self.guest["id"])}
        return {}

    @property
    def is_guest(self) -> bool:
        return self.actor is None and self.guest is not None


# ---------------------------------------------------------------------------
# challenges the router turns into responses
# ---------------------------------------------------------------------------


class ReaderChallenge(Exception):
    """Base: the caller is not refused outright, they are being asked for
    something. The router decides whether the ask is HTML or JSON."""


@dataclass
class HandoffRequired(ReaderChallenge):
    """An ``instance`` publication and no instance identity (spec §8.2).

    Carries the nonce it minted, because the redirect response has to set the
    cookie and the URL has to carry that nonce's hash — the two halves must
    come from one act, not from two functions that each generate randomness.
    """

    share_id: str
    nonce: str
    location: str
    detail: str = "sign in on the main origin to read this publication"


@dataclass
class PasswordChallenge(ReaderChallenge):
    """A password-locked publication and no unlock proof (spec §8.3)."""

    share_id: str
    error: str | None = None
    detail: str = "password_required"


@dataclass
class OriginRefused(ReaderChallenge):
    """A mutation whose ``Origin`` is ``null`` (spec §8.1, §21.7).

    ``Origin: null`` is what a sandboxed iframe, a ``data:`` document and a
    cross-origin redirect chain all send. None of those is a reader acting
    deliberately on their own publication, and every one of them is reachable
    from author-controlled content on this very host — so a write is never
    authorised under it, regardless of what credential came along.
    """

    detail: str = "origin_not_allowed"


@dataclass
class HandoffUnavailable(ReaderChallenge):
    """``instance`` visibility, but ``server.public_url`` is unset.

    Fail loud rather than invent a main-origin URL: a guessed host would
    either 404 or, worse, send a reader's session to somewhere it does not
    belong.
    """

    detail: str = "publications_handoff_unconfigured"
    hint: str = "set server.public_url (or PUBLIC_URL) so the reader host can redirect to the main origin"


# ---------------------------------------------------------------------------
# resolution
# ---------------------------------------------------------------------------

_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass
class _Credentials:
    actor: dict | None = None
    guest: dict | None = None
    level: str | None = None
    user: Any = field(default=None, repr=False)
    read_only: bool = False


def view_as_read_only_error() -> Exception:
    """The one refusal for a write from a view-as reader session."""
    from src.artifacts.errors import PublicationError

    return PublicationError(
        "view_as_read_only",
        403,
        "this reader session was opened while viewing Agnes as another user, and is read-only",
        hint="exit view-as and open the link as yourself to make changes",
    )


def view_as_refresh_refused(publication: dict, claims: dict) -> bool:
    """Whether a view-as data token (claim ``vas``) is refused a refresh.

    ``shared`` mode: yes — a refresh rewrites the one snapshot every reader
    sees and is recorded under the viewed-as person. ``viewer`` mode: no —
    that "refresh" is how a viewer-mode READ is produced (the helper follows
    a ``409 refresh_required`` with it); it computes only the viewed-as
    person's own rows, which is exactly what view-as exists to show.
    """
    return bool(claims.get("vas")) and (publication.get("data_mode") or "none") != "viewer"


def reader_level(user: Any, publication: dict) -> str | None:
    """The caller's level ON THE READER HOST.

    :func:`app.artifacts.access.effective_level`, plus: a ``public`` link is
    readable by everyone, a signed-in reader without a grant included —
    otherwise signing in would make a link an anonymous visitor can read
    answer "no such publication". ``external_access: deny`` collapses
    ``public`` down to ``instance``, so it opens nothing there.
    """
    from app.artifacts.access import effective_level
    from app.instance_config import publications_config

    level = effective_level(user, publication)
    if level is not None:
        return level
    if publication.get("visibility") == "public" and publications_config().get("external_access") != "deny":
        return "read"
    return None


def _publications_host() -> str:
    from app.instance_config import publications_config

    return (publications_config().get("host") or "").strip().lower().rstrip(".")


def _viewer_user(request: Request, host: str) -> Any:
    """The user the ``pub_session`` cookie attests, or ``None``.

    Note what is NOT consulted: ``request.cookies["access_token"]``. See the
    module docstring — this is the single most important line in the file.
    """
    token = request.cookies.get(VIEWER_COOKIE)
    if not token:
        return None
    session = read_viewer_session(token, host)
    if not session:
        return None
    from src.repositories import users_repo

    return users_repo().get_by_id(session[0])


def _viewer_is_view_as(request: Request, host: str) -> bool:
    """Whether the ``pub_session`` cookie was minted during admin view-as."""
    session = read_viewer_session(request.cookies.get(VIEWER_COOKIE) or "", host)
    return bool(session and session[1])


def _pat_user(request: Request) -> Any:
    """The user an ``Authorization: Bearer`` PAT resolves to, or ``None``."""
    header = request.headers.get("authorization") or ""
    if not header.lower().startswith("bearer "):
        return None
    token = header.split(" ", 1)[1].strip()
    if not token:
        return None
    from app.auth.pat_resolver import resolve_token_to_user

    user, _reason = resolve_token_to_user(None, token, request)
    return user


def _guest_credential(request: Request) -> tuple[str, str] | None:
    """``(invitation_id, secret)`` from the guest header, or ``None``.

    Header only. The review page reads it out of the URL *fragment*, which the
    browser never sends to a server, and puts it in this header — so the
    secret stays out of access logs, ``Referer`` and the routing layer. A
    ``?guest=`` query parameter is deliberately NOT accepted for that reason.
    """
    raw = (request.headers.get(GUEST_HEADER) or "").strip()
    if not raw or "." not in raw:
        return None
    invitation_id, _, secret = raw.partition(".")
    if not invitation_id or not secret:
        return None
    return invitation_id, secret


def _credentials(request: Request, publication: dict, *, allow_guest: bool) -> _Credentials:
    host = _publications_host()
    user = _viewer_user(request, host)
    read_only = user is not None and _viewer_is_view_as(request, host)
    if user is None:
        user = _pat_user(request)
    if user is not None:
        level = reader_level(user, publication)
        if level is None:
            # Signed in and still no access: the handoff cannot help, and
            # saying "exists but not for you" leaks the link's validity.
            raise NotFound("no such publication")
        from app.artifacts.access import human_id

        return _Credentials(actor={"id": human_id(user), "level": level}, level=level, user=user, read_only=read_only)

    if allow_guest:
        from src.artifacts.service import service

        credential = _guest_credential(request)
        if credential is not None:
            guest = service().resolve_guest(publication["id"], credential[0], credential[1])
            if guest is not None:
                return _Credentials(guest=guest)
        # A browser's guest session: the invitation it exchanged once, re-checked
        # for being still open on every request (revocation is immediate).
        invitation_id = read_guest_cookie(
            request.cookies.get(guest_cookie_name(publication["share_id"])) or "",
            str(publication["share_id"]),
            host,
        )
        if invitation_id:
            guest = service().resolve_guest_session(publication["id"], invitation_id)
            if guest is not None:
                return _Credentials(guest=guest)
    return _Credentials()


def _password_satisfied(request: Request, publication: dict) -> bool:
    """Whether this request carries valid proof of the password."""
    from src.artifacts.secrets import verify_secret

    epoch = int(publication.get("password_epoch") or 0)
    cookie = request.cookies.get(unlock_cookie_name(publication["share_id"]))
    if cookie and read_unlock_cookie(cookie, publication["share_id"], epoch):
        return True
    supplied = request.headers.get(PASSWORD_HEADER) or ""
    return bool(supplied) and verify_secret(publication.get("password_hash") or "", supplied)


def _handoff_location(share_id: str, nonce: str) -> str:
    from app.instance_config import get_public_url

    base = get_public_url().rstrip("/")
    if not base:
        raise HandoffUnavailable()
    return f"{base}/artifacts/handoff?share={quote(share_id, safe='')}&n={nonce_hash(nonce)}"


def resolve_reader_context(request: Request, share_id: str, *, need: str = "read") -> ReaderContext:
    """The caller's standing on one publication, or a challenge/404.

    ``need="meta"`` waives the password gate (metadata is readable while
    locked); everything else is identical.
    """
    from app.artifacts.access import at_least
    from app.instance_config import publications_config
    from src.repositories import publications_repo

    if request.method in _MUTATING and (request.headers.get("origin") or "").strip().lower() == "null":
        raise OriginRefused()

    publication = publications_repo().get_by_share_id(share_id)
    if publication is None or publication.get("status") == "trashed":
        # Trashed reads as gone on the reader side: the link is what a reader
        # holds, and "in the bin" is the owner's business, not the link's.
        raise NotFound("no such publication")

    config = publications_config()
    external_denied = config.get("external_access") == "deny"
    credentials = _credentials(request, publication, allow_guest=not external_denied)
    if credentials.read_only and request.method in _MUTATING:
        raise view_as_read_only_error()

    # Visibility gate. `public` with external access allowed is the only case
    # an anonymous caller passes; `deny` collapses public down to instance,
    # which is the whole point of the switch.
    needs_identity = publication["visibility"] != "public" or external_denied
    if needs_identity and credentials.actor is None and credentials.guest is None:
        nonce = _secrets.token_urlsafe(32)
        raise HandoffRequired(
            share_id=str(publication["share_id"]),
            nonce=nonce,
            location=_handoff_location(str(publication["share_id"]), nonce),
        )

    # Password gate. Manager-and-above and guests bypass it (spec §8.3); a
    # guest's invitation is authority to comment, not a key, but the owner who
    # invited them is the one who decides whether to also pass the password on
    # — and the invitation flow has no place to type one.
    unlocked = True
    if password_active(publication) and need != "meta":
        if (
            at_least(credentials.level, "manage")
            or credentials.guest is not None
            or _password_satisfied(request, publication)
        ):
            unlocked = True
        else:
            raise PasswordChallenge(share_id=str(publication["share_id"]))

    return ReaderContext(
        publication=publication,
        actor=credentials.actor,
        level=credentials.level,
        guest=credentials.guest,
        unlocked=unlocked,
        read_only=credentials.read_only,
    )


# ---------------------------------------------------------------------------
# the data token (wave 2, spec §2.3)
# ---------------------------------------------------------------------------

#: A data token lives 15 minutes. It is minted per document RESPONSE, so a
#: reader who keeps a tab open re-loads (or the helper stops) rather than
#: holding a credential that outlives the decision that issued it.
DATA_TOKEN_TTL_SECONDS = 15 * 60


@dataclass
class DataContext:
    """A verified caller of the ``/data`` routes.

    ``user`` is the FULL user row, not an actor dict: ``viewer`` mode runs
    SQL as this person, and the access-policy layer binds ``$user_email`` /
    ``$user_groups`` from exactly this dict.
    """

    publication: dict
    #: ``None`` only for an anonymous reader of a published public snapshot
    #: (:func:`verify_data_token_or_public_snapshot`) -- read routes only.
    user: dict
    level: str
    claims: dict

    @property
    def publication_id(self) -> str:
        return str(self.publication["id"])

    @property
    def user_id(self) -> str:
        return str(self.user["id"])


def mint_data_token(
    publication: dict,
    *,
    user_id: str | None,
    version_number: int | None = None,
    queries_hash: str | None = None,
    ttl_s: int = DATA_TOKEN_TTL_SECONDS,
    read_only: bool = False,
) -> str:
    """The document's only credential (spec §2.3, §7).

    Carries four claims: the artifact (``art``), the version the page was
    rendered from (``ver``, informational only), the query manifest hash of
    the artifact's HEAD version (``qh`` — the data routes always serve the
    head's queries, whatever version the page shows) and the artifact's
    ``share_generation`` (``gen``). :func:`verify_data_token` enforces
    ``art``, ``gen`` and ``qh``: a rotated link, a changed sharing or data
    setting, or a new head query set therefore invalidates every token in
    the wild without revoking anything — the page reloads and gets a fresh
    one. Same epoch trick as the unlock cookie, one level up.

    ``sub`` is the reader, and it is what makes the token usable at all: a
    public or guest reader has no instance identity, their token carries
    none, and :func:`verify_data_token` refuses it.

    ``read_only`` (claim ``vas``) marks a token minted for a view-as reader
    session: it reads, and :func:`verify_data_token` refuses it a shared
    refresh (:func:`view_as_refresh_refused`).
    """
    from app.auth.jwt import create_access_token

    claims: dict[str, Any] = {
        "art": str(publication["id"]),
        "ver": int(version_number) if version_number is not None else None,
        "qh": str(queries_hash or ""),
        "gen": int(publication.get("share_generation") or 0),
    }
    if read_only:
        claims["vas"] = True
    return create_access_token(
        str(user_id or ""),
        "",
        timedelta(seconds=ttl_s),
        typ=DATA_TOKEN_TYPE,
        extra_claims=claims,
    )


def _head_queries_hash(publication: dict) -> str:
    """The head version's ``queries_hash``, ``""`` when there is none — the
    value :func:`mint_data_token` is given for ``qh``."""
    from src.repositories import publications_repo

    number = publication.get("head_version")
    if number is None:
        return ""
    version = publications_repo().get_version(str(publication["id"]), int(number))
    return str((version or {}).get("queries_hash") or "")


def verify_data_token(request: Request, share_id: str) -> DataContext:
    """Re-answer, from scratch, "may this token read this artifact's data?".

    Nothing is taken on the token's word except WHO is asking: the artifact
    is re-resolved, its status, share generation and head query set are
    compared, the caller's account must still exist and be active, their
    current level is re-derived, and the backing account's audience is
    re-checked (:func:`src.artifacts.audience.require_audience`). A trashed
    artifact, a rotated link, a revoked grant, a deactivated account or a
    new query set therefore cuts the data off on the next call rather than
    when the token expires.

    ``Origin: null`` is ACCEPTED here, unlike on the cookie-authenticated
    reader routes: every published document is sandboxed into an opaque
    origin, so ``null`` is what its own helper sends, and these routes read
    no cookie at all — the bearer data token is the whole authority, which
    a cross-site request cannot forge. The CORS half lives in
    :mod:`app.artifacts.data_cors`.
    """
    from app.artifacts.access import at_least
    from src.artifacts.errors import PublicationError
    from src.repositories import publications_repo, users_repo

    header = request.headers.get("authorization") or ""
    if not header.lower().startswith("bearer "):
        raise PublicationError(
            "sign_in_required",
            403,
            "live data is for signed-in readers",
            hint="open the artifact while signed in to this Agnes instance",
        )
    claims = read_data_token(header.split(" ", 1)[1].strip())
    if claims is None:
        raise PublicationError("invalid_data_token", 403, "this data token is not valid (or has expired)")

    publication = publications_repo().get_by_share_id(share_id)
    if publication is None or publication.get("status") == "trashed":
        raise NotFound("no such publication")
    if str(claims.get("art") or "") != str(publication["id"]):
        raise PublicationError("invalid_data_token", 403, "this data token is for another artifact")
    if int(claims.get("gen", -1)) != int(publication.get("share_generation") or 0):
        raise PublicationError(
            "invalid_data_token",
            403,
            "this data token predates a sharing change",
            hint="reload the document to get a fresh token",
        )

    if str(claims.get("qh") or "") != _head_queries_hash(publication):
        raise PublicationError(
            "invalid_data_token",
            403,
            "this data token predates a change to the artifact's queries",
            hint="reload the document to get a fresh token",
        )

    subject = str(claims.get("sub") or "")
    user = users_repo().get_by_id(subject) if subject else None
    if user is not None and (not bool(user.get("active", True)) or user.get("deactivated_at")):
        user = None  # a deactivated account reads exactly like no account
    if user is None:
        raise PublicationError(
            "sign_in_required",
            403,
            "live data is for signed-in readers",
            hint="open the artifact while signed in to this Agnes instance",
        )

    level = reader_level(user, publication)
    if not at_least(level, "read"):
        raise NotFound("no such publication")
    if request.method in _MUTATING and view_as_refresh_refused(publication, claims):
        raise view_as_read_only_error()

    from src.artifacts.audience import require_audience

    require_audience(publication, status_code=403)
    return DataContext(publication=publication, user=dict(user), level=str(level), claims=claims)


def public_snapshot_allowed(publication: dict) -> bool:
    """Does this artifact publish its ``shared`` snapshot to anonymous readers?

    The author's explicit opt-in (``public_snapshot_allowed``, off by
    default; spec section 2.1), and only where an anonymous reader may see
    the document at all: a ``public`` link, external access allowed, no
    password (a data route has no way to know the reader typed it), not
    trashed, ``shared`` data -- never ``viewer`` mode, whose rows belong to
    one reader. The backing account's audience rule is checked by the
    caller, exactly as for a token.
    """
    from app.instance_config import publications_config

    return (
        bool(publication.get("public_snapshot_allowed"))
        and (publication.get("data_mode") or "none") == "shared"
        and publication.get("visibility") == "public"
        and publication.get("status") != "trashed"
        and not password_active(publication)
        and publications_config().get("external_access") != "deny"
    )


def verify_data_token_or_public_snapshot(request: Request, share_id: str) -> DataContext:
    """The READ-ONLY data routes' caller: a data token, or -- with NO
    ``Authorization`` header at all -- an anonymous reader of an artifact
    whose author published an audience-safe static snapshot
    (:func:`public_snapshot_allowed`). That reader gets ``user=None`` and
    ``level="public"``: the stored snapshot, never a refresh, never a query
    run under anyone. A header that is present but bad is still refused, so
    a stale token never silently degrades into the public path.
    """
    from src.artifacts.errors import PublicationError
    from src.repositories import publications_repo

    if (request.headers.get("authorization") or "").strip():
        return verify_data_token(request, share_id)
    publication = publications_repo().get_by_share_id(share_id)
    if publication is None or publication.get("status") == "trashed":
        raise NotFound("no such publication")
    if not public_snapshot_allowed(publication):
        raise PublicationError(
            "sign_in_required",
            403,
            "live data is for signed-in readers",
            hint="open the artifact while signed in to this Agnes instance",
        )
    from src.artifacts.audience import require_audience

    require_audience(publication, status_code=403)
    return DataContext(publication=publication, user=None, level="public", claims={})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# CSRF for the host's own forms
# ---------------------------------------------------------------------------


def mint_csrf(request: Request) -> str:
    """Reuse the caller's ``pub_csrf`` value or mint one, so several open
    tabs keep working (same shape as ``app/web/router.py``'s ``web_csrf``)."""
    return request.cookies.get(CSRF_COOKIE) or _secrets.token_urlsafe(32)


def set_csrf_cookie(response, request: Request, token: str) -> None:
    response.set_cookie(
        CSRF_COOKIE,
        token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path="/",
    )


def csrf_ok(request: Request, supplied: str) -> bool:
    """Timing-safe double-submit check. A cross-site page cannot read the
    ``SameSite=Strict`` cookie, so it cannot forge a matching field."""
    cookie = request.cookies.get(CSRF_COOKIE, "")
    return bool(supplied) and bool(cookie) and _secrets.compare_digest(supplied.encode(), cookie.encode())


__all__ = [
    "CSRF_COOKIE",
    "CSRF_FIELD",
    "DATA_TOKEN_TTL_SECONDS",
    "GUEST_HEADER",
    "HANDOFF_CODE_TTL_SECONDS",
    "HANDOFF_NONCE_COOKIE",
    "HANDOFF_NONCE_TTL_SECONDS",
    "PASSWORD_HEADER",
    "UNLOCK_COOKIE_PREFIX",
    "VIEWER_COOKIE",
    "DataContext",
    "HandoffRequired",
    "HandoffUnavailable",
    "OriginRefused",
    "PasswordChallenge",
    "ReaderChallenge",
    "ReaderContext",
    "csrf_ok",
    "mint_csrf",
    "mint_data_token",
    "reader_level",
    "resolve_reader_context",
    "set_csrf_cookie",
    "unlock_cookie_name",
    "verify_data_token",
    "view_as_read_only_error",
    "view_as_refresh_refused",
]
