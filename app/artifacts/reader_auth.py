"""Who is asking, on the artifacts host — spec §8.2–§8.3.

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
same handoff redirect as no cookie at all. ``tests/test_artifacts_handoff.
py::test_main_session_cookie_alone_never_authorises_reader`` is the guard.

Two credentials are accepted, in this precedence:

1. ``pub_session`` — the viewer cookie the handoff minted. Proves IDENTITY
   only; the caller's CURRENT level is re-derived from grants on every
   request, so a revoked grant takes effect on the next click rather than in
   12 hours.
2. ``Authorization: Bearer <PAT>`` — for the CLI and agents, resolved by the
   ordinary resolver. A PAT is explicit auth, so it wins nothing extra: the
   same level derivation applies. ONLY a ``typ="pat"`` token: a main-origin
   session JWT, a restricted principal's token, and above all this host's own
   ``artdata`` data token (which author JavaScript holds) are not reader
   identities here, just as none of this host's tokens is an identity on the
   main origin (``app.auth.pat_resolver.GENERAL_AUTH_TOKEN_TYPES``).

Both are re-checked against the account on every request: a deactivated
account, or one whose sessions were revoked after the cookie was minted
(``users.session_revoked_before`` — logout, password change, admin revoke),
attests nobody (:func:`live_session_user`).

There is no third, "guest" credential: external sharing is a ``public`` link
with an optional password, nothing else.

Two gates then run, in this order, because they answer different questions:

* **visibility** ("may anyone without an instance identity see this at all?")
  — an ``instance`` artifact with no actor is not refused, it
  is *redirected* into the handoff. A JSON/API caller gets ``401`` instead,
  since a redirect is not an answer a machine can act on.
* **password** ("does this browser know the secret?") — independent of the
  above and bypassed by manage-and-above (Editors). The unlock proof is the ``pub_unlock_<share_id>`` cookie or the
  ``X-Artifact-Password`` header; the cookie carries the
  ``password_epoch`` it was minted under, so a password change or a link
  rotation invalidates every cookie in the wild without revoking anything.

``need="meta"`` skips the password gate only: ``/meta`` and ``/live`` are
metadata about a locked document (its title, its version count), which the
spec makes readable while locked so a reader can tell WHY they are stuck.
The visibility gate still applies — metadata about an instance-only
artifact is still instance-only.
"""

from __future__ import annotations

import base64
import binascii
import re
import secrets as _secrets
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote, unquote

from fastapi import Request

from app.instance_config import get_instance_brand_short
from src.artifacts.errors import NotFound
from src.artifacts.secrets import (
    DATA_TOKEN_TYPE,
    nonce_hash,
    password_active,
    read_data_token,
    read_unlock_cookie,
    read_viewer_claims,
)

#: The viewer cookie the handoff mints. Host-only (no ``Domain=``), so it
#: cannot travel to the main origin even if the two share a parent domain.
#: This and the other cookie constants below are BASE names: over HTTPS they
#: travel as ``__Host-<base>`` (see :func:`cookie_name`).
VIEWER_COOKIE = "pub_session"

#: The one-time handoff nonce, set by the reader host before the redirect and
#: consumed by ``/_handoff``. Ties the redemption to the browser that started
#: the flow: a code intercepted in a log or a Referer is useless without it.
HANDOFF_NONCE_COOKIE = "pub_hs"

#: Where the reader was going when the handoff started (path + query on this
#: host), set next to :data:`HANDOFF_NONCE_COOKIE` and spent with it. Host-only
#: like every reader-host cookie. It is not trusted: author content on this
#: host can write it, so ``/_handoff`` re-validates it with
#: :func:`safe_return_path` against the share id the redeemed code names, and
#: falls back to the document itself.
HANDOFF_RETURN_COOKIE = "pub_hs_next"

RETURN_PATH_MAX_LENGTH = 8192
RETURN_COOKIE_MAX_LENGTH = 3500

#: One path segment below ``/p/<share>``: unreserved characters only, so no
#: percent-encoding (``%2e%2e``), backslash, ``:``, ``@`` or whitespace.
_RETURN_SEGMENT_RE = re.compile(r"[A-Za-z0-9._~-]+")
#: The query: plain ``key=value`` pairs. No ``/`` or ``:``, so a value never
#: looks like a URL to anything that reads it later.
_RETURN_QUERY_RE = re.compile(r"[A-Za-z0-9._~%+,=&-]*")


def safe_return_path(value: str | None, share_id: str) -> str | None:
    """``value`` if it is a path + query inside artifact ``share_id`` on this
    host, else ``None``.

    Strict on purpose — the result goes into a ``Location`` header: it must
    be ``/p/<share_id>`` exactly or followed by ``/`` or ``?``; every path
    segment is unreserved characters and never ``.`` / ``..``; no fragment,
    no empty segment (``//``), and at most :data:`RETURN_PATH_MAX_LENGTH`.
    """
    if not value or not share_id or len(value) > RETURN_PATH_MAX_LENGTH:
        return None
    if len(value.partition("?")[0]) > 512:
        return None
    base = f"/p/{share_id}"
    if not value.startswith(base):
        return None
    path, sep, query = value[len(base) :].partition("?")
    if sep and not _RETURN_QUERY_RE.fullmatch(query):
        return None
    if path:
        if not path.startswith("/"):
            return None
        segments = path[1:].split("/")
        if path == "/":
            segments = []
        for segment in segments:
            if segment in (".", "..") or not _RETURN_SEGMENT_RE.fullmatch(segment):
                return None
    return value


def encode_return_cookie(value: str, share_id: str) -> str | None:
    if safe_return_path(value, share_id) is None:
        return None
    if len(value) <= 512:
        return quote(value, safe="")
    try:
        compressed = zlib.compress(value.encode("ascii"), level=9)
    except UnicodeError:
        return None
    encoded = "z." + base64.urlsafe_b64encode(compressed).decode("ascii").rstrip("=")
    return encoded if len(encoded) <= RETURN_COOKIE_MAX_LENGTH else None


def decode_return_cookie(value: str, share_id: str) -> str | None:
    if len(value) > RETURN_COOKIE_MAX_LENGTH:
        return None
    if not value.startswith("z."):
        return safe_return_path(unquote(value), share_id)
    try:
        payload = value[2:]
        compressed = base64.b64decode(payload + "=" * (-len(payload) % 4), altchars=b"-_", validate=True)
        inflater = zlib.decompressobj()
        decoded = inflater.decompress(compressed, RETURN_PATH_MAX_LENGTH + 1)
        if (
            len(decoded) > RETURN_PATH_MAX_LENGTH
            or not inflater.eof
            or inflater.unconsumed_tail
            or inflater.unused_data
        ):
            return None
        return safe_return_path(decoded.decode("ascii"), share_id)
    except (binascii.Error, ValueError, UnicodeError, zlib.error):
        return None


PASSAGE_RETURN_COOKIE = "pub_hs_passage"
PASSAGE_COOKIE_MAX_LENGTH = 3900
PASSAGE_FRAGMENT_MAX_LENGTH = 4200
_PASSAGE_FRAGMENT_RE = re.compile(
    r"(?:[A-Za-z0-9!$&'()*+,\-./:;=?@_~%]{0,512}&)?agnes-passage=[A-Za-z0-9!'()*\-._~%]{1,4100}"
)


def passage_fragment(value: str | None, share_id: str) -> str | None:
    if not value or not share_id or len(value) > PASSAGE_COOKIE_MAX_LENGTH:
        return None
    try:
        decoded = unquote(value, errors="strict")
    except UnicodeError:
        return None
    share, sep, fragment = decoded.partition("|")
    if not sep or share != share_id or len(fragment) > PASSAGE_FRAGMENT_MAX_LENGTH:
        return None
    return fragment if _PASSAGE_FRAGMENT_RE.fullmatch(fragment) else None


#: Unlock-proof cookie prefix; the share id is part of the NAME so several
#: unlocked artifacts coexist in one browser, and part of the signed
#: payload so the name is routing rather than authorization.
UNLOCK_COOKIE_PREFIX = "pub_unlock_"

#: Double-submit CSRF token for the host's own form POSTs (the unlock form).
CSRF_COOKIE = "pub_csrf"
CSRF_FIELD = "csrf_token"

#: Machine equivalent of the password gate.
PASSWORD_HEADER = "x-artifact-password"

#: Per-client-IP ceiling on password guesses, shared by EVERY path that
#: verifies an artifact password — the unlock form and the
#: :data:`PASSWORD_HEADER` alike (:func:`charge_password_attempt`). Read at
#: call time, so a test can shrink it.
PASSWORD_GUESS_LIMIT = "30/hour"

#: Per-artifact hourly ceiling (spec §8.3). The IP limit is per source
#: address; this one bounds a distributed attempt on ONE artifact, which
#: rotating source addresses would otherwise walk straight past.
UNLOCK_PER_ARTIFACT_PER_HOUR = 500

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
    """The BASE name of a share's unlock cookie; wrap it in :func:`cookie_name`."""
    return f"{UNLOCK_COOKIE_PREFIX}{share_id}"


def is_https(request: Request) -> bool:
    return request.url.scheme == "https"


def cookie_name(request: Request, base: str) -> str:
    """The name a reader-host cookie travels under on this request.

    Over HTTPS every reader-host cookie is ``__Host-`` prefixed: the browser then
    refuses it unless it is ``Secure``, ``Path=/`` and has no ``Domain``, so a
    sibling subdomain (a hosted data app) sharing the parent domain cannot plant
    ``pub_hs`` / ``pub_session`` here (session fixation) with a ``Domain=`` cookie.
    The prefix is only possible over HTTPS (browsers reject it on plain http), so
    local dev and tests keep the bare name. The bare name is deliberately NOT
    read on HTTPS: honouring it would keep the planting hole open.
    """
    return f"__Host-{base}" if is_https(request) else base


def set_reader_cookie(response, request: Request, base: str, value: str, **kwargs) -> None:
    """``set_cookie`` under :func:`cookie_name`, always ``Secure`` on HTTPS, ``Path=/``, host-only."""
    response.set_cookie(cookie_name(request, base), value, secure=is_https(request), path="/", **kwargs)


def delete_reader_cookie(response, request: Request, base: str) -> None:
    """Expire a reader-host cookie; a ``__Host-`` one is ignored unless the delete is Secure + ``Path=/``."""
    response.delete_cookie(cookie_name(request, base), path="/", secure=is_https(request), httponly=True)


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

    artifact: dict
    actor: dict | None = None
    level: str | None = None
    unlocked: bool = True
    #: The viewer session was minted during admin view-as: reads work as
    #: the viewed-as person, every write is refused (``view_as_read_only``).
    read_only: bool = False
    #: What a data token minted for this context is bound to — the reader
    #: session (or PAT) that authenticated the request. See
    #: :func:`mint_data_token`.
    binding: dict | None = None
    #: The signed-in user row behind ``actor`` (``None`` for an anonymous
    #: reader) — for the few decisions that need the full row, e.g. the
    #: reader menu's "Discuss in Agnes" link (``agent_read_level``).
    user: Any = field(default=None, repr=False)
    asset_binding: dict | None = None
    opened_at: datetime | None = None
    speculative: bool = False
    current_version: int | None = None
    guest: Any = field(default=None, repr=False)

    @property
    def share_id(self) -> str:
        return str(self.artifact["share_id"])

    @property
    def artifact_id(self) -> str:
        return str(self.artifact["id"])

    @property
    def service_actor(self) -> dict:
        """The actor to hand the service: the signed-in user, or ``{}`` for
        an anonymous public-link reader."""
        if self.actor is not None:
            return self.actor
        if self.guest is not None:
            from src.artifacts.guests import guest_actor

            return guest_actor(self.guest)
        return {}


# ---------------------------------------------------------------------------
# challenges the router turns into responses
# ---------------------------------------------------------------------------


class ReaderChallenge(Exception):
    """Base: the caller is not refused outright, they are being asked for
    something. The router decides whether the ask is HTML or JSON."""


@dataclass
class HandoffRequired(ReaderChallenge):
    """An ``instance`` artifact and no instance identity (spec §8.2).

    Carries the nonce it minted, because the redirect response has to set the
    cookie and the URL has to carry that nonce's hash — the two halves must
    come from one act, not from two functions that each generate randomness.
    """

    share_id: str
    nonce: str
    location: str
    detail: str = "sign in on the main origin to read this artifact"


@dataclass
class AccessRequestable(ReaderChallenge):
    """Signed in on a browser session, no access, and allowed to ask for it."""

    share_id: str
    detail: str = "no such artifact"


@dataclass
class PasswordChallenge(ReaderChallenge):
    """A password-locked artifact and no unlock proof (spec §8.3)."""

    share_id: str
    error: str | None = None
    detail: str = "password_required"


@dataclass
class OriginRefused(ReaderChallenge):
    """A mutation from anywhere but this host's own pages (spec §8.1, §21.7).

    ``Origin: null`` is what a sandboxed iframe, a ``data:`` document and a
    cross-origin redirect chain all send. None of those is a reader acting
    deliberately on their own artifact, and every one of them is reachable
    from author-controlled content on this very host — so a write is never
    authorised under it, regardless of what credential came along.

    Any OTHER origin is refused too (:func:`origin_allowed`): the reader
    cookie is ``SameSite=Lax``, and "same site" includes every sibling
    sub-domain of the parent domain — a data app, another tenant's page — so
    SameSite alone does not keep a credentialed cross-origin POST out. And a
    cookie-authenticated write with NO ``Origin`` at all is refused, because
    every browser sends one on a non-GET request; only a cookie-less caller
    (a PAT from the CLI) legitimately omits it.
    """

    detail: str = "origin_not_allowed"


@dataclass
class HandoffUnavailable(ReaderChallenge):
    """``instance`` visibility, but ``server.public_url`` is unset.

    Fail loud rather than invent a main-origin URL: a guessed host would
    either 404 or, worse, send a reader's session to somewhere it does not
    belong.
    """

    detail: str = "artifacts_handoff_unconfigured"
    hint: str = "set server.public_url (or PUBLIC_URL) so the reader host can redirect to the main origin"


# ---------------------------------------------------------------------------
# resolution
# ---------------------------------------------------------------------------

_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass
class _Credentials:
    actor: dict | None = None
    level: str | None = None
    user: Any = field(default=None, repr=False)
    read_only: bool = False
    #: The browser holds a reader session that a view-as change made stale.
    stale: bool = False
    binding: dict | None = None
    guest: Any = field(default=None, repr=False)


def view_as_read_only_error() -> Exception:
    """The one refusal for a write from a view-as reader session."""
    from src.artifacts.errors import ArtifactError

    return ArtifactError(
        "view_as_read_only",
        403,
        f"this reader session was opened while viewing {get_instance_brand_short()} as another user, and is read-only",
        hint="exit view-as and open the link as yourself to make changes",
    )


def view_as_refresh_refused(artifact: dict, claims: dict) -> bool:
    """Whether a view-as data token (claim ``vas``) is refused a refresh.

    ``shared`` mode: yes — a refresh rewrites the one snapshot every reader
    sees and is recorded under the viewed-as person. ``viewer`` mode: no —
    that "refresh" is how a viewer-mode READ is produced (the helper follows
    a ``409 refresh_required`` with it); it computes only the viewed-as
    person's own rows, which is exactly what view-as exists to show.
    """
    return bool(claims.get("vas")) and (artifact.get("data_mode") or "none") != "viewer"


def reader_level(user: Any, artifact: dict) -> str | None:
    """The caller's level ON THE READER HOST.

    :func:`app.artifacts.access.effective_level`, plus: a ``public`` link is
    readable by everyone, a signed-in reader without a grant included —
    otherwise signing in would make a link an anonymous visitor can read
    answer "no such artifact". ``external_access: deny`` collapses
    ``public`` down to ``instance``, so it opens nothing there.
    """
    from app.artifacts.access import effective_level, public_link_active
    from app.instance_config import artifacts_config

    level = effective_level(_without_admin(user), artifact)
    if level is not None:
        return level
    if public_link_active(artifact) and artifacts_config().get("external_access") != "deny":
        return "read"
    return None


def _without_admin(user: Any) -> Any:
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict) or not user.get("is_admin"):
        return user
    return {**user, "is_admin": False}


def _artifacts_host() -> str:
    from app.instance_config import artifacts_config

    return (artifacts_config().get("host") or "").strip().lower().rstrip(".")


#: Coordination key prefix for "when did this admin last start or end a
#: view-as" (milliseconds). See :func:`note_view_as_change`.
_VIEW_AS_EPOCH_PREFIX = "artifacts:view-as-epoch:"


def note_view_as_change(viewer_user_id: str) -> None:
    """Record that ``viewer_user_id`` just started or ended an admin view-as.

    The reader host cannot see the main origin's cookies — that is the whole
    point of its separate session — so it cannot tell on its own that the
    browser holding a ``pub_session`` has since entered or left view-as. It
    used to keep answering as whoever the session named: an admin who had
    opened any artifact before viewing as Bob kept reading as themselves
    (Bob "saw" an artifact he has no access to), and a view-as session kept
    reading as the PREVIOUS person after switching. This timestamp, in the
    shared coordination backend both origins already use for the handoff,
    makes every reader session this admin holds — their own, or one minted
    under a view-as of theirs — older than the change, and an older session
    is sent through the handoff again, which answers for the CURRENT mode.

    Best effort: a coordination outage must not stop view-as itself. Kept
    for the longest a viewer session can live, after which no session that
    predates it can exist.
    """
    import time as _time

    try:
        from app.coordination.factory import coordination
        from src.artifacts.secrets import DEFAULT_COOKIE_TTL_SECONDS

        coordination().kv_set(
            _VIEW_AS_EPOCH_PREFIX + str(viewer_user_id),
            str(int(_time.time() * 1000)),
            ttl_s=DEFAULT_COOKIE_TTL_SECONDS,
        )
    except Exception:  # see the docstring: never break view-as
        import logging

        logging.getLogger(__name__).warning("could not record a view-as change for the reader host", exc_info=True)


def _view_as_epoch_ms(viewer_user_id: str) -> int:
    try:
        from app.coordination.factory import coordination

        raw = coordination().kv_get(_VIEW_AS_EPOCH_PREFIX + str(viewer_user_id))
        return int(raw) if raw else 0
    except Exception:  # noqa: BLE001 — unknown reads as "no change recorded"
        return 0


#: Coordination key prefix for "this reader session was signed out". See
#: :func:`end_reader_session`.
_READER_SESSION_END_PREFIX = "artifacts:reader-session-ended:"


def end_reader_session(reader_session_id: str, expires_s: int) -> bool:
    """Record that the reader session ``reader_session_id`` was signed out.

    ``/_signout`` used to delete the browser's cookie and nothing else: the
    same cookie replayed, and every data token a document held under it,
    kept reading until they expired. This record, in the coordination
    backend the handoff already depends on, is what the cookie check
    (:func:`_viewer_user`) and the data-token binding (:func:`_binding_holds`)
    consult. Only THIS reader session: the main-origin session and any other
    browser's reader session are untouched. Kept until the cookie itself
    would have expired, after which nothing that carries the id verifies.
    ``False`` when the record could not be written.
    """
    import time as _time

    from src.artifacts.secrets import DEFAULT_COOKIE_TTL_SECONDS

    if not reader_session_id:
        return False
    try:
        from app.coordination.factory import coordination

        remaining = int(expires_s or 0) - int(_time.time())
        ttl_s = max(1, remaining) if expires_s else DEFAULT_COOKIE_TTL_SECONDS
        coordination().kv_set(_READER_SESSION_END_PREFIX + reader_session_id, "1", ttl_s=ttl_s)
        return True
    except Exception:  # the caller still clears the cookie; logged below
        import logging

        logging.getLogger(__name__).warning("could not record a reader-host sign-out", exc_info=True)
        return False


def reader_session_ended(reader_session_id: str) -> bool:
    """Whether a reader session was signed out — or cannot be told apart
    from one that was.

    Fails CLOSED: a session with no id (minted before ids existed) and an
    unreadable coordination backend both read as ended. The browser is then
    sent through the handoff again, which needs that same backend, so an
    outage costs nothing a signed-in reader could otherwise have done.
    """
    if not reader_session_id:
        return True
    try:
        from app.coordination.factory import coordination

        return coordination().kv_get(_READER_SESSION_END_PREFIX + reader_session_id) is not None
    except Exception:  # noqa: BLE001 — unknown reads as ended, see above
        return True


_AGENT_DRIVEN_CREDENTIAL_KINDS = frozenset({"a chat-session credential", "an MCP connector token"})


def origin_credential(request: Request) -> dict | None:
    from app.auth.dependencies import is_local_dev_mode, non_interactive_credential_kind

    if is_local_dev_mode():
        return _dev_origin(request)
    if non_interactive_credential_kind(request) in _AGENT_DRIVEN_CREDENTIAL_KINDS:
        return None
    header = request.headers.get("authorization") or ""
    token = header.removeprefix("Bearer ").strip() if header.startswith("Bearer ") else ""
    if not token:
        token = request.cookies.get("access_token") or ""
    if not token:
        return None
    from app.auth.jwt import verify_token

    payload = verify_token(token) or {}
    typ = payload.get("typ")
    if typ == "pat" and payload.get("jti"):
        ancestry = _pat_ancestry_field(payload)
        if ancestry is None:
            return None
        return {"k": "pat", "jti": str(payload["jti"]), **ancestry}
    if typ in (None, "session") and payload.get("iat"):
        try:
            origin = {"k": "session", "iat": int(payload["iat"]), "exp": int(payload.get("exp") or 0)}
        except (TypeError, ValueError):
            return None
        return origin if _drives_a_chat(payload) else {**origin, "person": True}
    return None


def _dev_origin(request: Request) -> dict:
    from app.auth.dependencies import _request_credential, non_interactive_credential_kind

    _token, payload = _request_credential(request)
    supplied = non_interactive_credential_kind(request) is not None or _drives_a_chat(payload or {})
    return {"k": "dev"} if supplied else {"k": "dev", "person": True}


def _drives_a_chat(payload: dict) -> bool:
    from app.auth.session_binding import CARRIED_SESSION_CLAIM

    return bool(payload.get("chat_session_id") or payload.get(CARRIED_SESSION_CLAIM))


def person_origin(origin: Any) -> bool:
    return interactive_origin(origin) and origin.get("person") is True


def browser_reader(request: Request, user: Any) -> Any:
    from src.artifacts.audience import READER_SESSION_KEY, data_approvals_enabled
    from src.artifacts.session_readers import BrowserReader

    if request is None or not data_approvals_enabled():
        return user
    if interactive_self(request, user) is None or user.get(READER_SESSION_KEY) is not None:
        return user
    if getattr(request.state, "chat_session_id", None) or not person_origin(origin_credential(request)):
        return user
    return BrowserReader(user)


def bound_reader(user: Any, binding: Any, *, view_as: bool = False) -> Any:
    from src.artifacts.session_readers import BrowserReader

    if view_as or not isinstance(user, dict) or not isinstance(binding, dict):
        return user
    admin = {"cookie": "sadm", "code": "cadm"}.get(str(binding.get("sb")))
    if admin is None or not user.get("id") or str(binding.get(admin) or "") != str(user["id"]):
        return user
    return BrowserReader(user) if person_origin(binding.get("org")) else user


def interactive_origin(origin: Any) -> bool:
    from app.auth.dependencies import is_local_dev_mode

    if not isinstance(origin, dict):
        return False
    kind = origin.get("k")
    return kind == "session" or (kind == "dev" and is_local_dev_mode())


def interactive_self(request: Request, user: Any) -> str | None:
    from app.artifacts.access import real_person
    from app.auth.dependencies import non_interactive_credential_kind
    from src.source_access.principal import is_view_as

    person = real_person(user)
    if person is None or not isinstance(user, dict) or is_view_as(user):
        return None
    if non_interactive_credential_kind(request) is not None:
        return None
    return person if interactive_origin(origin_credential(request)) else None


def origin_binding(request: Request, user_id: str) -> dict | None:
    """What a handoff or embed code minted for ``user_id`` on the main origin
    is bound to: ``{"origin", "issued_ms", "admin"}``, or ``None`` when the
    request carries no credential a reader session may ride on.

    ``admin`` is whose view-as governs it — the viewer when this request is
    an admin's view-as of ``user_id``, else ``user_id`` — and ``issued_ms``
    is the moment of minting: both are what :func:`live_session_user`
    checks at redemption, so a revocation, a deactivation or a view-as change
    between minting and redeeming spends the code for nothing.
    """
    import time as _time

    origin = origin_credential(request)
    if origin is None:
        return None
    from app.auth import view_as as _view_as

    admin = str(user_id)
    ticket = _view_as.active_ticket()
    if ticket is not None and ticket.target_user_id == str(user_id):
        admin = str(ticket.viewer_user_id)
    return {"origin": origin, "issued_ms": int(_time.time() * 1000), "admin": admin}


def code_binding_user(binding: Any, user_id: str) -> dict | None:
    """The user a handoff or embed code bound by :func:`origin_binding` may
    still be redeemed as, or ``None`` — :func:`live_session_user` against
    the binding's own issue time and originating credential."""
    if not isinstance(binding, dict) or not isinstance(binding.get("origin"), dict):
        return None
    try:
        issued_ms = int(binding.get("issued_ms") or 0)
    except (TypeError, ValueError):
        return None
    if not issued_ms or not user_id:
        return None
    admin = str(binding.get("admin") or "") or None
    return live_session_user(str(user_id), admin, issued_ms, origin=binding["origin"])


_PAT_ANCESTRY_KEY = "anc"


def _pat_ancestry_field(payload: dict) -> dict | None:
    from app.auth.pat_resolver import token_ancestry

    ancestry = token_ancestry(payload)
    if ancestry is None:
        return None
    return {_PAT_ANCESTRY_KEY: list(ancestry)} if ancestry else {}


def _pat_live(jti: str, subject: str, ancestry: Any = None) -> bool:
    from app.auth.pat_resolver import lineage_refusal, pat_is_expired
    from src.repositories import access_token_repo

    ancestry = [] if ancestry is None else ancestry
    if not isinstance(ancestry, list) or not all(isinstance(token_id, str) and token_id for token_id in ancestry):
        return False
    tokens = access_token_repo()
    record = tokens.get_by_id(jti) if jti else None
    return (
        record is not None
        and str(record.get("user_id") or "") == str(subject)
        and record.get("revoked_at") is None
        and not pat_is_expired(record)
        and lineage_refusal(tokens, ancestry) is None
    )


def _pat_surface(jti: str) -> str:
    from src.repositories import access_token_repo

    try:
        record = access_token_repo().get_by_id(jti) if jti else None
        if record is None:
            return "stack"
        return "all" if (record["surface"] or "all") == "all" else "stack"
    except Exception:  # noqa: BLE001
        return "stack"


def _narrowed_to_credential(user: dict, admin_id: str | None, origin: dict | None) -> dict:
    if admin_id and str(admin_id) != str(user.get("id") or ""):
        return {**user, "credential_surface": "stack"}
    if origin is None:
        return user
    kind = origin.get("k") if isinstance(origin, dict) else None
    if kind in ("session", "dev"):
        return user
    if kind == "pat":
        return {**user, "credential_surface": _pat_surface(str(origin.get("jti") or ""))}
    return {**user, "credential_surface": "stack"}


def _narrowed_to_binding(user: dict, binding: dict) -> dict:
    kind = binding.get("sb")
    if kind == "pat":
        return _narrowed_to_credential(user, None, {"k": "pat", "jti": binding.get("pjti")})
    if kind == "cookie":
        return _narrowed_to_credential(user, binding.get("sadm"), binding.get("org"))
    if kind == "code":
        return _narrowed_to_credential(user, binding.get("cadm"), binding.get("org"))
    return {**user, "credential_surface": "stack"}


def origin_credential_live(origin: dict, owner: Any) -> bool:
    """Whether the main-origin credential ``origin`` (:func:`origin_credential`)
    is still live for ``owner`` — the account it authenticated.

    A session JWT: not past its ``exp`` and not older than the owner's
    ``session_revoked_before`` floor, compared against the JWT's OWN issue
    time — a reader session minted from it inherits that age, it does not
    start a new one. A PAT: the row, exactly as for a PAT bearer. ``dev``:
    only while the stack is still in ``LOCAL_DEV_MODE``. Anything else fails
    closed.
    """
    import time as _time

    from app.auth.pat_resolver import session_revoked

    kind = origin.get("k") if isinstance(origin, dict) else None
    if kind == "session":
        try:
            iat = int(origin.get("iat") or 0)
            exp = int(origin.get("exp") or 0)
        except (TypeError, ValueError):
            return False
        if not iat or (exp and _time.time() >= exp):
            return False
        return not session_revoked(owner, iat)
    if kind == "pat":
        return _pat_live(str(origin.get("jti") or ""), str(owner.get("id") or ""), origin.get(_PAT_ANCESTRY_KEY))
    if kind == "dev":
        from app.auth.dependencies import is_local_dev_mode

        return is_local_dev_mode()
    return False


def session_is_stale(session: Any) -> bool:
    """Whether a view-as change happened after this viewer session was minted.

    The admin to ask about is the one behind the session: the viewer of a
    view-as session, or the subject of an ordinary one (only an admin can
    have a recorded change, so for everyone else this is one cache miss).
    """
    admin_id = session.viewer_user_id if session.view_as else session.user_id
    if not admin_id:
        return False
    return _view_as_epoch_ms(admin_id) >= int(session.issued_ms or 0)


def _current_session(request: Request, host: str) -> Any:
    """The valid ``pub_session`` claims, or ``None`` (no cookie, a bad one)."""
    token = request.cookies.get(cookie_name(request, VIEWER_COOKIE))
    return read_viewer_claims(token, host) if token else None


def account_usable(user: Any) -> bool:
    """An account that may still be anyone's identity: it exists, it is
    active, and it was not deactivated. The same rule the main origin's
    resolver applies (``app.auth.pat_resolver``), plus ``deactivated_at``,
    which the data-token path always checked."""
    return user is not None and bool(user.get("active", True)) and not user.get("deactivated_at")


def live_session_user(user_id: str, admin_id: str | None, issued_ms: int, *, origin: dict | None = None) -> dict | None:
    """The user a reader session issued at ``issued_ms`` still attests, or ``None``.

    One rule for every reader identity that rides on a session — the
    ``pub_session`` cookie itself and every data token minted under it:

    * the account it reads as must be usable (:func:`account_usable`);
    * ``admin_id`` — the admin whose view-as governs the session (the viewer
      behind a view-as session, or the subject of an ordinary one) — must not
      have started or ended a view-as since (:func:`note_view_as_change`);
    * the session's OWNER — the subject of an ordinary session, the admin
      behind a view-as one — must be usable and must not have had their
      sessions revoked after ``issued_ms`` (``session_revoked_before``, the
      floor logout / password change / admin revoke move on the main
      origin). A view-as session is the admin's session: it ends when the
      admin signs out or is deactivated, not when the viewed-as person does;
    * ``origin`` — the main-origin credential the session was handed off
      from (:func:`origin_credential`), when known — must still be live for
      that owner (:func:`origin_credential_live`).
    """
    from app.auth.pat_resolver import session_revoked
    from src.repositories import users_repo

    issued_s = int(issued_ms or 0) // 1000
    repo = users_repo()
    user = repo.get_by_id(user_id) if user_id else None
    if not account_usable(user):
        return None
    if admin_id and _view_as_epoch_ms(admin_id) >= int(issued_ms or 0):
        return None
    owner = user
    if admin_id and str(admin_id) != str(user_id):
        owner = repo.get_by_id(admin_id)
        if not account_usable(owner):
            return None
    if session_revoked(owner, issued_s):
        return None
    if origin is not None and not origin_credential_live(origin, owner):
        return None
    return _narrowed_to_credential(user, admin_id, origin)


def _session_admin(session: Any) -> str | None:
    return session.viewer_user_id if session.view_as else session.user_id


def _viewer_user(request: Request, host: str) -> Any:
    """The user the ``pub_session`` cookie attests, if it is still current.

    Note what is NOT consulted: ``request.cookies["access_token"]``. See the
    module docstring — this is the single most important line in the file.
    A session a view-as change made stale (:func:`session_is_stale`), or one
    whose account was deactivated or had its sessions revoked
    (:func:`live_session_user`), attests nobody.
    """
    session = _current_session(request, host)
    if session is None or reader_session_ended(session.reader_session_id):
        return None
    return live_session_user(session.user_id, _session_admin(session), session.issued_ms, origin=session.origin)


def _pat_user(request: Request) -> tuple[Any, dict | None]:
    header = request.headers.get("authorization") or ""
    if not header.lower().startswith("bearer "):
        return None, None
    token = header.split(" ", 1)[1].strip()
    if not token:
        return None, None
    from app.auth.jwt import verify_token
    from app.auth.pat_resolver import resolve_token_to_user

    payload = verify_token(token) or {}
    if payload.get("typ") != "pat" or not payload.get("jti"):
        return None, None
    user, _reason = resolve_token_to_user(None, token, request)
    if user is None or not isinstance(user, dict) or not account_usable(user):
        return None, None
    ancestry = _pat_ancestry_field(payload)
    if ancestry is None:
        return None, None
    return user, {"sb": "pat", "pjti": str(payload["jti"]), **ancestry}


def _credentials(request: Request, artifact: dict) -> _Credentials:
    host = _artifacts_host()
    session = _current_session(request, host)
    user = _viewer_user(request, host)
    binding: dict | None = None
    read_only = False
    if user is not None:
        read_only = bool(session and session.view_as)
        if read_only:
            user = _marked_view_as(user)
        if session is not None:
            binding = {
                "sb": "cookie",
                "sms": int(session.issued_ms or 0),
                "sadm": _session_admin(session) or "",
                "sexp": int(session.expires_s or 0),
                "rsid": session.reader_session_id,
            }
            if session.origin is not None:
                binding["org"] = dict(session.origin)
    else:
        user, binding = _pat_user(request)
    if user is not None:
        level = reader_level(user, artifact)
        if level is None:
            # Signed in and still no access: the handoff cannot help, and
            # saying "exists but not for you" leaks the link's validity.
            if binding is not None and binding.get("sb") == "cookie" and not read_only:
                from src.artifacts import access_requests

                if access_requests.request_eligible(artifact, user):
                    raise AccessRequestable(share_id=str(artifact["share_id"]))
            raise NotFound("no such artifact")
        from app.artifacts.access import human_id

        return _Credentials(
            actor={"id": human_id(user), "level": level},
            level=level,
            user=user,
            read_only=read_only,
            binding=binding,
        )

    guest = _guest_credentials(request, artifact)
    if guest is not None:
        return guest
    return _Credentials(stale=session is not None and session_is_stale(session))


def _guest_credentials(request: Request, artifact: dict) -> _Credentials | None:
    from app.artifacts.guest_auth import GUEST_COOKIE, resolve_guest

    if not request.cookies.get(cookie_name(request, GUEST_COOKIE)):
        return None
    principal = resolve_guest(request, artifact)
    if principal is None:
        return None
    return _Credentials(level=principal.level, guest=principal)


def _guest_cookie_held(request: Request) -> bool:
    from app.artifacts.guest_auth import GUEST_COOKIE
    from src.artifacts.guests import guests_enabled

    return bool(request.cookies.get(cookie_name(request, GUEST_COOKIE))) and guests_enabled()


def origin_allowed(request: Request) -> bool:
    """Whether ``Origin`` is exactly this reader host's own origin.

    Parsed, not string-compared: the host must be ``artifacts.host`` and the
    whole ``host[:port]`` must equal the request's own ``Host`` (the
    middleware already matched that to ``artifacts.host``), the scheme https
    — or the request's own scheme, for a plain-http local stack.
    """
    from urllib.parse import urlsplit

    raw = (request.headers.get("origin") or "").strip().lower()
    if not raw or raw == "null":
        return False
    try:
        parts = urlsplit(raw)
        hostname = (parts.hostname or "").rstrip(".")
    except ValueError:
        return False
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        return False
    if parts.scheme not in {"https", request.url.scheme}:
        return False
    host = _artifacts_host()
    request_host = (request.headers.get("host") or "").strip().lower().rstrip(".")
    return bool(host) and hostname == host and parts.netloc.rstrip(".") == request_host


def require_own_origin(request: Request, *, cookie_authenticated: bool = True) -> None:
    """Refuse a write that did not come from this host's own pages.

    ``cookie_authenticated=False`` is the one relaxation: a caller carrying
    no reader cookie (a PAT from the CLI) cannot be the victim of a forged
    cross-site request, so an ABSENT ``Origin`` is accepted there — a present
    one must still be this host's.
    """
    if (request.headers.get("origin") or "").strip():
        if not origin_allowed(request):
            raise OriginRefused()
        return
    if cookie_authenticated:
        raise OriginRefused()


def charge_password_attempt(request: Request, artifact_id: str) -> None:
    """Charge ONE password verification to both attempt budgets.

    Every path that runs Argon2 against an artifact password goes through
    here BEFORE hashing — the unlock form and the :data:`PASSWORD_HEADER`
    on any read — so there is one budget per client IP
    (:data:`PASSWORD_GUESS_LIMIT`, on the shared slowapi storage, so it is
    per-instance under a Redis coordination backend) and one per artifact
    (:data:`UNLOCK_PER_ARTIFACT_PER_HOUR`, exact under concurrency in
    ``artifact_counters``). The header path used to skip both, which made it
    an unthrottled guessing and CPU-exhaustion endpoint.
    """
    from datetime import UTC, datetime

    from app.auth.rate_limit import _client_ip_key, limiter
    from src.artifacts.errors import QuotaExceeded
    from src.repositories import artifacts_repo

    if limiter.enabled:
        from limits import parse

        if not limiter.limiter.hit(parse(PASSWORD_GUESS_LIMIT), "artifact-password", _client_ip_key(request)):
            raise QuotaExceeded(
                "too many password attempts from this address",
                hint="wait for the hour to roll over",
            )

    repo = artifacts_repo()
    bucket = datetime.now(UTC).strftime("%Y-%m-%dT%H")
    with repo.engine.begin() as conn:
        used = repo.bump_counter(conn, "unlock", artifact_id, bucket)
    if used > UNLOCK_PER_ARTIFACT_PER_HOUR:
        raise QuotaExceeded(
            "too many unlock attempts on this artifact in the last hour",
            hint="wait for the hour to roll over",
        )


def _password_satisfied(request: Request, artifact: dict, *, allow_header: bool = True) -> bool:
    """Whether this request carries valid proof of the password."""
    from src.artifacts.secrets import verify_secret

    epoch = int(artifact.get("password_epoch") or 0)
    cookie = request.cookies.get(cookie_name(request, unlock_cookie_name(artifact["share_id"])))
    if cookie and read_unlock_cookie(cookie, artifact["share_id"], epoch):
        return True
    supplied = (request.headers.get(PASSWORD_HEADER) or "") if allow_header else ""
    if not supplied:
        return False
    charge_password_attempt(request, str(artifact["id"]))
    return verify_secret(artifact.get("password_hash") or "", supplied)


def _handoff_location(share_id: str, nonce: str) -> str:
    from app.instance_config import get_public_url

    base = get_public_url().rstrip("/")
    if not base:
        raise HandoffUnavailable()
    return f"{base}/artifacts/handoff?share={quote(share_id, safe='')}&n={nonce_hash(nonce)}"


def sign_in_challenge(share_id: str) -> HandoffRequired:
    nonce = _secrets.token_urlsafe(32)
    return HandoffRequired(share_id=share_id, nonce=nonce, location=_handoff_location(share_id, nonce))


def resolve_reader_context(
    request: Request,
    share_id: str,
    *,
    need: str = "read",
    allow_password_header: bool = True,
    prefetched_artifact: dict | None = None,
    prefetched_credentials: _Credentials | None = None,
) -> ReaderContext:
    """The caller's standing on one artifact, or a challenge/404.

    ``need="meta"`` waives the password gate (metadata is readable while
    locked); everything else is identical.
    """
    from app.artifacts.access import at_least, public_link_active
    from app.instance_config import artifacts_config
    from src.artifacts.recent_opens import speculative_request
    from src.audit_context import request_started_at
    from src.repositories import artifacts_repo

    opened_at = request_started_at()
    if request.method in _MUTATING:
        require_own_origin(
            request,
            cookie_authenticated=bool(request.cookies.get(cookie_name(request, VIEWER_COOKIE)))
            or _guest_cookie_held(request),
        )

    artifact = prefetched_artifact if prefetched_artifact is not None else artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed" or artifact.get("share_id") != share_id:
        # Trashed reads as gone on the reader side: the link is what a reader
        # holds, and "in the bin" is the owner's business, not the link's.
        raise NotFound("no such artifact")

    config = artifacts_config()
    external_denied = config.get("external_access") == "deny"
    credentials = prefetched_credentials if prefetched_credentials is not None else _credentials(request, artifact)
    if credentials.read_only and request.method in _MUTATING:
        raise view_as_read_only_error()

    # Visibility gate. `public` with external access allowed is the only case
    # an anonymous caller passes; `deny` collapses public down to instance,
    # which is the whole point of the switch.
    needs_identity = not public_link_active(artifact) or external_denied
    if needs_identity and credentials.actor is None and credentials.guest is None:
        nonce = _secrets.token_urlsafe(32)
        raise HandoffRequired(
            share_id=str(artifact["share_id"]),
            nonce=nonce,
            location=_handoff_location(str(artifact["share_id"]), nonce),
        )
    if credentials.stale and credentials.actor is None and credentials.guest is None:
        # A browser that WAS signed in here, under a view-as state that has
        # since changed, is signed in again rather than silently read as
        # anonymous: on a public link that would show the wrong person's
        # view as surely as the stale session would. Without a main-origin
        # URL there is nowhere to send it, and the public read stands.
        nonce = _secrets.token_urlsafe(32)
        try:
            location = _handoff_location(str(artifact["share_id"]), nonce)
        except HandoffUnavailable:
            location = ""
        if location:
            raise HandoffRequired(share_id=str(artifact["share_id"]), nonce=nonce, location=location)

    # Password gate. Editors (manage-and-above) bypass it (spec §8.3).
    unlocked = True
    if password_active(artifact) and need != "meta":
        if at_least(credentials.level, "manage") or _password_satisfied(
            request, artifact, allow_header=allow_password_header
        ):
            unlocked = True
        else:
            raise PasswordChallenge(share_id=str(artifact["share_id"]))

    from src.artifacts.code_review import as_seen_at

    return ReaderContext(
        artifact=as_seen_at(artifact, credentials.level),
        current_version=artifact.get("head_version"),
        actor=credentials.actor,
        level=credentials.level,
        unlocked=unlocked,
        read_only=credentials.read_only,
        binding=credentials.binding,
        user=credentials.user,
        opened_at=opened_at,
        speculative=speculative_request(request.headers),
        guest=credentials.guest,
    )


def resolve_space_members(
    request: Request,
    parent: ReaderContext,
    artifacts: dict[str, dict],
    *,
    repo: Any,
) -> dict[str, ReaderContext]:
    from app.artifacts.access import effective_levels, human_id, public_link_active
    from app.instance_config import artifacts_config
    from src.artifacts.errors import ArtifactError

    user = parent.user
    levels = effective_levels(_without_admin(user), artifacts, repo=repo) if user is not None else {}
    external_allowed = artifacts_config().get("external_access") != "deny"
    resolved = {}
    for key, artifact in artifacts.items():
        level = levels.get(key)
        if user is not None:
            if level is None and public_link_active(artifact) and external_allowed:
                level = "read"
            if level is None:
                continue
        credentials = _Credentials(
            actor={"id": human_id(user), "level": level} if user is not None else None,
            level=level,
            user=user,
            read_only=parent.read_only,
            binding=parent.binding,
        )
        try:
            resolved[key] = resolve_reader_context(
                request,
                str(artifact["share_id"]),
                allow_password_header=False,
                prefetched_artifact=artifact,
                prefetched_credentials=credentials,
            )
        except (ReaderChallenge, ArtifactError):
            continue
    return resolved


def space_reader_enabled() -> bool:
    from app.switches import switch_value

    try:
        return bool(switch_value("artifact_knowledge_spaces") and switch_value("artifact_space_reader"))
    except KeyError:
        return False


def resolve_space_context(request: Request, member: ReaderContext) -> dict | None:
    from src.artifacts.errors import ArtifactError
    from src.repositories import artifact_spaces_repo, artifacts_repo

    if not space_reader_enabled():
        return None
    values = request.query_params.getlist("space")
    if len(values) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", values[0]):
        return None
    current = str(member.artifact["share_id"])
    if values[0] == current:
        return None
    chain = [values[0]]
    paths = request.query_params.getlist("space_path")
    if len(paths) == 1 and len(paths[0]) <= 1031:
        supplied = paths[0].split(",")
        if (
            1 <= len(supplied) <= 8
            and len(set(supplied)) == len(supplied)
            and supplied[-1] == values[0]
            and current not in supplied
            and all(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", item) for item in supplied)
        ):
            chain = supplied
    repo = artifact_spaces_repo()
    child = member.artifact_id
    ancestors: list[dict[str, Any]] = []
    for share in reversed(chain):
        try:
            parent = resolve_reader_context(request, share, allow_password_header=False)
        except (ReaderChallenge, ArtifactError):
            break
        number = parent.artifact.get("head_version")
        if number is None:
            break
        version = artifacts_repo().get_version(parent.artifact_id, int(number))
        space = repo.get(parent.artifact_id)
        if (
            version is None
            or version.get("state") != "live"
            or space is None
            or not repo.has_member(parent.artifact_id, child)
        ):
            break
        ancestors.insert(
            0,
            {
                "share_id": str(parent.artifact["share_id"]),
                "title": str(parent.artifact.get("title") or "Space"),
                "navigation_enabled": bool(space.get("navigation_enabled", True)),
            },
        )
        child = parent.artifact_id
    if not ancestors:
        return None
    result: dict[str, Any] = {
        **ancestors[-1],
        "ancestors": ancestors,
        "path": ",".join(item["share_id"] for item in ancestors),
        "navigation_enabled": ancestors[0]["navigation_enabled"],
    }
    positions = request.query_params.getlist("space_position")
    if len(positions) == 1 and re.fullmatch(r"[0-9]{1,8}", positions[0]) and int(positions[0]) <= 10000000:
        result["position"] = str(int(positions[0]))
    for name, maximum in (("offset", 100000), ("limit", 100)):
        values = request.query_params.getlist("space_" + name)
        minimum = 1 if name == "limit" else 0
        if len(values) == 1 and re.fullmatch(r"[0-9]{1,6}", values[0]) and minimum <= int(values[0]) <= maximum:
            result[name] = str(int(values[0]))
    queries = request.query_params.getlist("space_q")
    if len(queries) == 1 and len(queries[0]) <= 200:
        result["q"] = queries[0]
    return result


# ---------------------------------------------------------------------------
# the data token (wave 2, spec §2.3)
# ---------------------------------------------------------------------------

#: A data token lives 15 minutes. It is minted per document RESPONSE; a page
#: left open keeps its data only by trading a still-valid token for a fresh
#: one (:func:`renew_data_token`), which re-takes the decision that issued it
#: rather than extending it.
DATA_TOKEN_TTL_SECONDS = 15 * 60


def data_token_ttl(binding: dict | None, ttl_s: int = DATA_TOKEN_TTL_SECONDS) -> int:
    """How long a data token minted now under ``binding`` lives, in seconds:
    ``ttl_s``, capped by the reader session's own expiry (``sexp``) so a
    cookie-bound token never outlives its cookie. Shared by
    :func:`mint_data_token` and the helper tag's ``data-token-ttl``."""
    import time as _time

    session_exp = int((binding or {}).get("sexp") or 0)
    if session_exp:
        return max(1, min(int(ttl_s), session_exp - int(_time.time())))
    return int(ttl_s)


@dataclass
class DataContext:
    """A verified caller of the ``/data`` routes.

    ``user`` is the FULL user row, not an actor dict: ``viewer`` mode runs
    SQL as this person, and the access-policy layer binds ``$user_email`` /
    ``$user_groups`` from exactly this dict.
    """

    artifact: dict
    #: ``None`` only for an anonymous reader of a published public snapshot
    #: (:func:`verify_data_token_or_public_snapshot`) -- read routes only.
    user: Any
    level: str
    claims: dict
    current_version: int | None = None

    @property
    def artifact_id(self) -> str:
        return str(self.artifact["id"])

    @property
    def user_id(self) -> str:
        from app.artifacts.access import human_id

        return human_id(self.user)

    @property
    def reader(self) -> Any:
        return bound_reader(self.user, self.claims.get("bnd"), view_as=bool(self.claims.get("vas")))


def mint_data_token(
    artifact: dict,
    *,
    user_id: str | None,
    version_number: int | None = None,
    queries_hash: str | None = None,
    ttl_s: int = DATA_TOKEN_TTL_SECONDS,
    read_only: bool = False,
    binding: dict | None = None,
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
    public-link reader has no instance identity, their token carries
    none, and :func:`verify_data_token` refuses it.

    ``read_only`` (claim ``vas``) marks a token minted for a view-as reader
    session: it reads, and :func:`verify_data_token` refuses it a shared
    refresh (:func:`view_as_refresh_refused`).

    ``binding`` (claim ``bnd``, :attr:`ReaderContext.binding`) ties the token
    to the credential that opened the page — the reader session (issued-at,
    the admin whose view-as governs it, its expiry) or the PAT (its id).
    :func:`verify_data_token` re-checks it on every call, so a view-as
    change, a logout, a deactivation or a revoked PAT ends the token with the
    session instead of 15 minutes later; and a cookie-bound token never
    outlives its cookie. A token without a binding is refused.

    ``pep`` is the artifact's password epoch at mint time. Setting a password
    moves the epoch but not ``share_generation``, so :func:`verify_data_token`
    compares it to tell "minted behind this lock" from "minted before it".
    """
    from app.auth.jwt import create_access_token

    claims: dict[str, Any] = {
        "art": str(artifact["id"]),
        "ver": int(version_number) if version_number is not None else None,
        "qh": str(queries_hash or ""),
        "gen": int(artifact.get("share_generation") or 0),
        "pep": int(artifact.get("password_epoch") or 0),
    }
    if read_only:
        claims["vas"] = True
    if binding:
        claims["bnd"] = dict(binding)
        ttl_s = data_token_ttl(binding, ttl_s)
    return create_access_token(
        str(user_id or ""),
        "",
        timedelta(seconds=ttl_s),
        typ=DATA_TOKEN_TYPE,
        extra_claims=claims,
    )


def _head_queries_hash(artifact: dict) -> str:
    """The head version's ``queries_hash``, ``""`` when there is none — the
    value :func:`mint_data_token` is given for ``qh``."""
    from src.repositories import artifacts_repo

    number = artifact.get("head_version")
    if number is None:
        return ""
    version = artifacts_repo().get_version(str(artifact["id"]), int(number))
    return str((version or {}).get("queries_hash") or "")


def _marked_view_as(user: dict) -> dict:
    from src.source_access.principal import with_read_actor

    return with_read_actor(user, actor_user_id=None, via="reader_host_view_as")


def _require_password_epoch(artifact: dict, level: str | None, claims: dict) -> None:
    from app.artifacts.access import at_least
    from src.artifacts.errors import ArtifactError

    if (
        password_active(artifact)
        and not at_least(level, "manage")
        and int(claims.get("pep", -1)) != int(artifact.get("password_epoch") or 0)
    ):
        raise ArtifactError(
            "password_required",
            403,
            "this artifact's link is now protected by a password",
            hint="reload the document and enter the password",
        )


def verify_data_token(request: Request, share_id: str, *, renewal: bool = False) -> DataContext:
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

    ``renewal`` is the token-renewal POST (:func:`renew_data_token`): it is
    not a refresh, so the view-as refresh refusal does not apply to it (the
    renewed token stays read-only and is refused a refresh as before).
    """
    from src.artifacts.errors import ArtifactError
    from src.repositories import artifacts_repo

    header = request.headers.get("authorization") or ""
    if not header.lower().startswith("bearer "):
        raise ArtifactError(
            "sign_in_required",
            403,
            "live data is for signed-in readers",
            hint=f"open the artifact while signed in to this {get_instance_brand_short()} instance",
        )
    claims = read_data_token(header.split(" ", 1)[1].strip())
    if claims is None:
        raise ArtifactError("invalid_data_token", 403, "this data token is not valid (or has expired)")

    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed":
        raise NotFound("no such artifact")
    ctx = _data_context(artifact, claims, request.method, renewal, path=request.url.path)
    _carry_render_conversation(request, ctx)
    return ctx


def _carry_render_conversation(request: Request, ctx: DataContext) -> None:
    from src.artifacts.audience import READER_SESSION_KEY

    if not render_bound(ctx.claims) or not isinstance(ctx.user, dict):
        return
    session_id = ctx.user.get(READER_SESSION_KEY)
    if session_id:
        request.state.chat_session_id = str(session_id)


def reverify_data_context(ctx: DataContext) -> DataContext:
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(ctx.artifact_id)
    if artifact is None or artifact.get("status") == "trashed":
        raise NotFound("no such artifact")
    return _data_context(artifact, ctx.claims, "POST", False)


_FILTERED_RUN_PATH = re.compile(r"(?:/_pub)?/p/[^/]+/data/[^/]+/runs")


def render_bound(claims: dict) -> bool:
    binding = claims.get("bnd")
    return isinstance(binding, dict) and binding.get("sb") == "render"


def _data_context(artifact: dict, claims: dict, method: str, renewal: bool, path: str = "") -> DataContext:
    from app.artifacts.access import at_least
    from src.artifacts.code_review import reader_view
    from src.artifacts.errors import ArtifactError
    from src.repositories import users_repo

    current_version = artifact.get("head_version")
    artifact = reader_view(artifact)
    if str(claims.get("art") or "") != str(artifact["id"]):
        raise ArtifactError("invalid_data_token", 403, "this data token is for another artifact")
    if int(claims.get("gen", -1)) != int(artifact.get("share_generation") or 0):
        raise ArtifactError(
            "invalid_data_token",
            403,
            "this data token predates a sharing change",
            hint="reload the document to get a fresh token",
        )

    if str(claims.get("qh") or "") != _head_queries_hash(artifact):
        raise ArtifactError(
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
        raise ArtifactError(
            "sign_in_required",
            403,
            "live data is for signed-in readers",
            hint=f"open the artifact while signed in to this {get_instance_brand_short()} instance",
        )
    if not _binding_holds(claims, subject):
        raise ArtifactError(
            "invalid_data_token",
            403,
            "the reader session this data token was issued under has ended",
            hint="reload the document to get a fresh token",
        )

    rendering = claims["bnd"].get("sb") == "render"
    level: str | None
    if rendering:
        user, level = _render_authority(artifact, claims["bnd"], subject)
    else:
        user = _narrowed_to_binding(user, claims["bnd"])
        level = reader_level(user, artifact)
    if not at_least(level, "read"):
        raise NotFound("no such artifact")
    _require_password_epoch(artifact, level, claims)
    filtered_run = rendering and bool(_FILTERED_RUN_PATH.fullmatch(path))
    if method in _MUTATING and not renewal and not filtered_run and view_as_refresh_refused(artifact, claims):
        raise view_as_read_only_error()

    from src.artifacts.audience import require_audience

    viewing_as = bool(claims.get("vas"))
    require_audience(artifact, reader=bound_reader(user, claims["bnd"], view_as=viewing_as), status_code=403)
    if rendering:
        return DataContext(
            artifact=artifact, user=user, level=str(level), claims=claims, current_version=current_version
        )
    reader = dict(user)
    if claims.get("vas"):
        reader = _marked_view_as(reader)
    return DataContext(artifact=artifact, user=reader, level=str(level), claims=claims, current_version=current_version)


def _render_authority(artifact: dict, binding: dict, subject: str) -> tuple[Any, str]:
    from app.render.grants import binding_authority
    from src.artifacts.errors import ArtifactError

    from src.repositories import artifacts_repo

    authority = binding_authority(str(binding.get("job") or ""), subject, artifact)
    if authority is None:
        raise NotFound("no such artifact")
    user, level, job = authority
    if not isinstance(user, dict) and (artifact.get("data_mode") or "none") == "viewer":
        raise ArtifactError(
            "principal_not_supported",
            403,
            "viewer-mode live data belongs to each signed-in person; an agent's render cannot read it",
        )
    shown = artifacts_repo().get_version(str(artifact["id"]), int(job.get("version_number") or 0)) or {}
    if str(shown.get("queries_hash") or "") != _head_queries_hash(artifact):
        raise ArtifactError(
            "version_not_current",
            409,
            "this render shows a version whose queries are not the ones its live data comes from",
            hint="render the version readers see",
        )
    return user, level


def renew_data_token(request: Request, share_id: str) -> tuple[str, int]:
    """Trade a STILL-VALID data token for a fresh one: ``(token, expires_in)``.

    Every check a data call makes runs first (:func:`verify_data_token`):
    signature and expiry -- an expired token is refused, never resurrected --
    artifact exists and is not trashed, same artifact, same share generation
    (a visibility, sharing or data-settings change moves it), same head query
    set, the reader's account still active, the credential the page was
    opened under still live (``bnd``), the reader's current level, the
    password gate (a password now active on the link must be one this token
    was minted behind, unless the reader manages the artifact), and the
    backing account's audience.

    The new token carries the SAME binding: subject, artifact, version
    (``ver``), query set, generation, view-as flag and session binding.

    No absolute cap is added here, deliberately: the chain is already bounded
    by the credential it is bound to. A cookie-bound token's lifetime is
    capped by the reader session's own expiry (:func:`data_token_ttl`), and a
    signed-out, revoked or view-as-changed session -- or a revoked PAT --
    fails ``bnd`` on the next renewal. A page kept open therefore keeps data
    exactly as long as its reader could reload it and get a token anyway.
    """
    from src.artifacts.errors import ArtifactError

    ctx = verify_data_token(request, share_id, renewal=True)
    artifact, claims = ctx.artifact, ctx.claims
    if (artifact.get("data_mode") or "none") == "none":
        raise ArtifactError("data_disabled", 409, "this artifact does not have live data")
    binding = claims.get("bnd") if isinstance(claims.get("bnd"), dict) else None
    ttl_s = data_token_ttl(binding)
    token = mint_data_token(
        artifact,
        user_id=ctx.user_id,
        version_number=claims.get("ver"),
        queries_hash=str(claims.get("qh") or ""),
        ttl_s=ttl_s,
        read_only=bool(claims.get("vas")),
        binding=binding,
    )
    return token, ttl_s


def binding_holds(binding: dict, subject: str) -> bool:
    return _binding_holds({"bnd": binding}, subject)


def _binding_holds(claims: dict, subject: str) -> bool:
    """Whether the credential a data token was minted under is still live.

    ``cookie``: the reader session's own rule (:func:`live_session_user`) —
    account usable, sessions not revoked since, no view-as change since, the
    originating main-origin credential still live — plus the session's
    expiry and its not having been signed out (:func:`reader_session_ended`). ``pat``: the PAT row still exists for this
    subject, unrevoked and unexpired. ``code``: an embed code minted for
    ``ask`` mode — exactly :func:`code_binding_user`'s rule on the claims
    copy (``cms`` the code's issue time, ``cadm`` whose view-as governs it,
    ``org`` the main-origin credential it was minted under), so the token
    dies with the same logout, deactivation or view-as change that would
    have refused the code itself. Anything else, including no binding at
    all, fails closed.
    """
    import time as _time

    binding = claims.get("bnd")
    if not isinstance(binding, dict):
        return False
    kind = binding.get("sb")
    if kind == "cookie":
        try:
            issued_ms = int(binding.get("sms") or 0)
            session_exp = int(binding.get("sexp") or 0)
        except (TypeError, ValueError):
            return False
        if not issued_ms or (session_exp and _time.time() >= session_exp):
            return False
        # Signed out of the reader host since: the token dies with the cookie.
        if reader_session_ended(str(binding.get("rsid") or "")):
            return False
        origin = binding.get("org")
        if origin is not None and not isinstance(origin, dict):
            return False
        admin = str(binding.get("sadm") or "") or None
        return live_session_user(subject, admin, issued_ms, origin=origin) is not None
    if kind == "pat":
        return _pat_live(str(binding.get("pjti") or ""), subject, binding.get(_PAT_ANCESTRY_KEY))
    if kind == "code":
        try:
            issued_ms = int(binding.get("cms") or 0)
        except (TypeError, ValueError):
            return False
        origin = binding.get("org")
        if not issued_ms or not isinstance(origin, dict):
            return False
        admin = str(binding.get("cadm") or "") or None
        return live_session_user(subject, admin, issued_ms, origin=origin) is not None
    if kind == "render":
        from app.render.grants import binding_holds

        return binding_holds(str(binding.get("job") or ""), subject)
    return False


def public_snapshot_allowed(artifact: dict) -> bool:
    """Does this artifact publish its ``shared`` snapshot to anonymous readers?

    The author's explicit opt-in (``public_snapshot_allowed``, off by
    default; spec section 2.1), and only where an anonymous reader may see
    the document at all: a ``public`` link, external access allowed, no
    password (a data route has no way to know the reader typed it), not
    trashed, ``shared`` data -- never ``viewer`` mode, whose rows belong to
    one reader. The backing account's audience rule is checked by the
    caller, exactly as for a token.
    """
    from app.artifacts.access import public_link_active
    from app.instance_config import artifacts_config

    return (
        bool(artifact.get("public_snapshot_allowed"))
        and (artifact.get("data_mode") or "none") == "shared"
        and public_link_active(artifact)
        and artifact.get("status") != "trashed"
        and not password_active(artifact)
        and artifacts_config().get("external_access") != "deny"
    )


def _preview_data_context(request: Request, share_id: str) -> DataContext | None:
    from app.render.grants import preview_binding_holds
    from src.artifacts.audience import ANYONE, require_audience
    from src.artifacts.errors import ArtifactError
    from src.repositories import artifacts_repo

    header = request.headers.get("authorization") or ""
    if not header.lower().startswith("bearer "):
        return None
    claims = read_data_token(header.split(" ", 1)[1].strip())
    binding = (claims or {}).get("bnd")
    if not isinstance(binding, dict) or binding.get("sb") != "preview":
        return None
    refused = ArtifactError("invalid_data_token", 403, "this data token is not valid (or has expired)")
    if str((claims or {}).get("sub") or ""):
        raise refused
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed":
        raise NotFound("no such artifact")
    if (
        (artifact.get("data_mode") or "none") != "shared"
        or str(claims.get("art") or "") != str(artifact["id"])
        or int(claims.get("gen", -1)) != int(artifact.get("share_generation") or 0)
        or str(claims.get("qh") or "") != _head_queries_hash(artifact)
        or not preview_binding_holds(binding, artifact)
    ):
        raise refused
    require_audience(artifact, reader=ANYONE, status_code=403)
    return DataContext(
        artifact=artifact,
        user=None,  # type: ignore[arg-type]
        level="public",
        claims=claims,
        current_version=artifact.get("head_version"),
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
    from src.artifacts.errors import ArtifactError
    from src.repositories import artifacts_repo

    if (request.headers.get("authorization") or "").strip():
        preview = _preview_data_context(request, share_id)
        return preview if preview is not None else verify_data_token(request, share_id)
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed":
        raise NotFound("no such artifact")
    if not public_snapshot_allowed(artifact):
        raise ArtifactError(
            "sign_in_required",
            403,
            "live data is for signed-in readers",
            hint=f"open the artifact while signed in to this {get_instance_brand_short()} instance",
        )
    from src.artifacts.audience import ANYONE, require_audience

    require_audience(artifact, reader=ANYONE, status_code=403)
    return DataContext(artifact=artifact, user=None, level="public", claims={})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# CSRF for the host's own forms
# ---------------------------------------------------------------------------


def mint_csrf(request: Request) -> str:
    """Reuse the caller's ``pub_csrf`` value or mint one, so several open
    tabs keep working (same shape as ``app/web/router.py``'s ``web_csrf``)."""
    return request.cookies.get(cookie_name(request, CSRF_COOKIE)) or _secrets.token_urlsafe(32)


def set_csrf_cookie(response, request: Request, token: str) -> None:
    set_reader_cookie(response, request, CSRF_COOKIE, token, httponly=True, samesite="strict")


def csrf_ok(request: Request, supplied: str) -> bool:
    """Timing-safe double-submit check. A cross-site page cannot read the
    ``SameSite=Strict`` cookie, so it cannot forge a matching field."""
    cookie = request.cookies.get(cookie_name(request, CSRF_COOKIE), "")
    return bool(supplied) and bool(cookie) and _secrets.compare_digest(supplied.encode(), cookie.encode())


__all__ = [
    "CSRF_COOKIE",
    "CSRF_FIELD",
    "DATA_TOKEN_TTL_SECONDS",
    "HANDOFF_CODE_TTL_SECONDS",
    "HANDOFF_NONCE_COOKIE",
    "HANDOFF_NONCE_TTL_SECONDS",
    "PASSWORD_GUESS_LIMIT",
    "PASSWORD_HEADER",
    "UNLOCK_COOKIE_PREFIX",
    "UNLOCK_PER_ARTIFACT_PER_HOUR",
    "VIEWER_COOKIE",
    "AccessRequestable",
    "sign_in_challenge",
    "DataContext",
    "HandoffRequired",
    "HandoffUnavailable",
    "OriginRefused",
    "PasswordChallenge",
    "ReaderChallenge",
    "ReaderContext",
    "account_usable",
    "binding_holds",
    "charge_password_attempt",
    "code_binding_user",
    "cookie_name",
    "csrf_ok",
    "data_token_ttl",
    "delete_reader_cookie",
    "end_reader_session",
    "is_https",
    "live_session_user",
    "mint_csrf",
    "mint_data_token",
    "note_view_as_change",
    "origin_allowed",
    "origin_binding",
    "reader_level",
    "reader_session_ended",
    "renew_data_token",
    "reverify_data_context",
    "require_own_origin",
    "resolve_reader_context",
    "session_is_stale",
    "set_csrf_cookie",
    "set_reader_cookie",
    "unlock_cookie_name",
    "verify_data_token",
    "view_as_read_only_error",
    "view_as_refresh_refused",
]
