"""Secret handling for Artifacts: password hashes, reader cookies, handoff codes.

Everything in here exists because the artifacts host is a SECOND origin
that must not be handed the main origin's session cookie. So:

* **Passwords** are argon2id hashes (``argon2-cffi``), never
  reversible, and are compared with a constant-time verify.
* **Reader cookies** are short-lived, audience-bound HS256 JWTs minted through
  ``app/auth/jwt.py`` — the same signing key and the same verifier as every
  other Agnes token, with a distinct ``typ`` so a session cookie can never be
  replayed as a viewer cookie (or the reverse). ``read_*`` returns a negative
  answer for every failure mode (bad signature, expired, wrong ``typ``, wrong
  audience, stale epoch) rather than raising: a reader route's job is to fall
  back to the login/unlock flow, not to distinguish why.
* **Handoff codes** (spec §8.2) are one-time, high-entropy and stored only as
  a SHA-256-derived key, so the coordination backend never holds a usable
  code and neither do its logs or backups.

The epoch check is what makes password changes and link rotation effective
immediately: the unlock cookie carries the ``password_epoch`` it was minted
under, and ``artifacts.password_epoch`` moves on every set/clear/rotate,
so every cookie in the wild dies without anything having to be revoked.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets as _secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error

from app.auth.jwt import create_access_token, get_signing_secret, verify_token

#: Viewer/unlock cookie lifetime (spec §8.2/§8.3: 12 h ceiling). Access is
#: still re-checked against grants on every request, so the cookie proves
#: identity only — this is the ceiling, not the authorization.
DEFAULT_COOKIE_TTL_SECONDS = 12 * 60 * 60


_AUTHOR_KEY_DOMAIN = b"agnes-artifacts:comment-author:v1"
_AUTHOR_KEY_HEX_CHARS = 16


def comment_author_key(artifact_id: str, user_id: str | None) -> str | None:
    if not user_id:
        return None
    message = b"\x00".join([_AUTHOR_KEY_DOMAIN, str(artifact_id).encode(), str(user_id).encode()])
    digest = hmac.new(get_signing_secret().encode(), message, hashlib.sha256).hexdigest()
    return digest[:_AUTHOR_KEY_HEX_CHARS]


_PAGE_ID_DOMAIN = b"agnes-artifacts:reserved-page-id:v1"


def _page_id_mac(artifact_id: str, nonce: str) -> str:
    message = b"\x00".join([_PAGE_ID_DOMAIN, str(artifact_id).encode(), nonce.encode()])
    return hmac.new(get_signing_secret().encode(), message, hashlib.sha256).hexdigest()[:16]


def reserved_page_id(artifact_id: str) -> str:
    nonce = _secrets.token_hex(8)
    return f"ap_{nonce}{_page_id_mac(artifact_id, nonce)}"


def is_reserved_page_id(artifact_id: str, page_id: str) -> bool:
    if not isinstance(page_id, str) or len(page_id) != 35 or not page_id.startswith("ap_"):
        return False
    body = page_id[3:]
    if any(c not in "0123456789abcdef" for c in body):
        return False
    return hmac.compare_digest(body[16:], _page_id_mac(artifact_id, body[:16]))


def password_active(artifact: dict) -> bool:
    """Whether the artifact's stored password gates anything right now.

    A password protects a PUBLIC link only: on an ``instance`` artifact
    signed-in access is already decided by sharing, so a password stored
    while the link was public is kept but inert, and becomes active again
    the moment the link goes back to ``public``. Every gate (reader page,
    data token, unlock, ``protected`` metadata) asks this, never
    ``password_hash`` directly.
    """
    return bool(artifact.get("password_hash")) and artifact.get("visibility") == "public"


#: ``typ`` claims. Distinct values are the whole point: a main-origin session
#: token must not be usable on the reader host and vice versa.
VIEWER_TOKEN_TYPE = "pubview"
UNLOCK_TOKEN_TYPE = "pubunlock"
#: The document's live-data credential (wave 2 §2.3). Distinct again, so a
#: viewer cookie can never be replayed as a data token and vice versa.
DATA_TOKEN_TYPE = "artdata"

ASSET_TOKEN_TYPE = "artasset"

ENGAGEMENT_TOKEN_TYPE = "artengage"
ENGAGEMENT_TOKEN_TTL_SECONDS = 24 * 60 * 60
PRESENCE_TOKEN_TYPE = "artpresence"
PRESENCE_TOKEN_TTL_SECONDS = 15 * 60
PRESENCE_TICKET_TYPE = "artpresticket"
PRESENCE_TICKET_TTL_SECONDS = 30
FRAME_TICKET_TYPE = "artframe"
FRAME_TICKET_TTL_SECONDS = 12 * 60 * 60
WATCH_TOKEN_TYPE = "artwatch"
WATCH_TOKEN_TTL_SECONDS = 24 * 60 * 60
SIMILAR_TOKEN_TYPE = "artsimilar"
SIMILAR_TOKEN_TTL_SECONDS = 60 * 60

#: The host-binding claim. NOT the reserved ``aud``, deliberately: PyJWT
#: validates ``aud`` automatically and the shared ``verify_token`` decodes
#: without an ``audience=``, so any token carrying ``aud`` comes back as
#: simply invalid. A custom claim keeps the binding AND the one shared
#: verifier — the same choice ``app/auth/data_app_viewer.py`` makes for the
#: token it mints through ``create_access_token``.
HOST_CLAIM = "pub_host"

#: Bytes of entropy in a one-time handoff code.
_HANDOFF_CODE_BYTES = 32

#: Coordination-backend key prefix for a pending handoff code.
_HANDOFF_KEY_PREFIX = "artifacts:handoff:"

#: Coordination-backend key prefix for a pending one-time embed code (the
#: compare modal's side-by-side preview; ``POST /api/artifacts/{id}/embed-codes``).
_EMBED_KEY_PREFIX = "artifacts:embed:"
_PREVIEW_KEY_PREFIX = "artifacts:wc-preview:"

#: One hasher for the process. ``PasswordHasher`` holds only parameters and
#: is safe to share; constructing one per call would be pure overhead.
_hasher = PasswordHasher()


# ---------------------------------------------------------------------------
# password hashing
# ---------------------------------------------------------------------------


def hash_secret(value: str) -> str:
    """argon2id hash of an artifact password."""
    return _hasher.hash(value)


def verify_secret(hashed: str, value: str) -> bool:
    """Constant-time verify. ``False`` for a wrong OR malformed hash.

    A stored hash we cannot parse (hand-edited row, a format from a previous
    era) must read as "does not match" and not as a 500 — fail closed.
    """
    if not hashed or value is None:
        return False
    try:
        return bool(_hasher.verify(hashed, value))
    except (Argon2Error, ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# viewer cookie (an instance session, on the artifacts host)
# ---------------------------------------------------------------------------


#: Marks a viewer cookie minted while the main-origin session was in admin
#: view-as (``app/auth/view_as.py``): the reader host lets it READ as the
#: viewed-as person and refuses every write (``view_as_read_only``).
VIEW_AS_CLAIM = "view_as"


#: The admin whose view-as a :data:`VIEW_AS_CLAIM` session was minted under.
VIEW_AS_VIEWER_CLAIM = "view_as_viewer"

#: When the session was minted, in MILLISECONDS. ``iat`` has one-second
#: resolution, too coarse to order a session against a view-as change made
#: in the same second (``app.artifacts.reader_auth.session_is_stale``).
ISSUED_MS_CLAIM = "iat_ms"

#: This reader session's own server-side id. ``/_signout`` records it as
#: ended (``app.artifacts.reader_auth.end_reader_session``), which is what
#: makes a sign-out revoke the cookie — and every data token minted under
#: it — rather than only asking this browser to forget it.
READER_SESSION_CLAIM = "rsid"

#: The main-origin credential the handoff that minted this session was
#: issued under (``app.artifacts.reader_auth.origin_credential``): the
#: session JWT's ``iat``/``exp``, or the PAT's id. Re-checked on every
#: request, so revoking THAT credential ends the reader session too.
ORIGIN_CLAIM = "org"


@dataclass(frozen=True)
class ViewerSession:
    """What a valid viewer cookie attests."""

    user_id: str
    view_as: bool
    #: The admin who was viewing as ``user_id``; ``None`` on an ordinary
    #: session (and on a view-as cookie minted before the claim existed).
    viewer_user_id: str | None
    issued_ms: int
    #: The cookie's own ``exp`` (epoch seconds); ``0`` when absent. A data
    #: token minted under this session never outlives it.
    expires_s: int = 0
    #: :data:`READER_SESSION_CLAIM`; ``""`` on a cookie minted without one,
    #: which the reader host refuses.
    reader_session_id: str = ""
    #: :data:`ORIGIN_CLAIM`, or ``None``.
    origin: dict | None = None


def mint_viewer_cookie(
    user_id: str,
    host: str,
    ttl_s: int = DEFAULT_COOKIE_TTL_SECONDS,
    *,
    view_as: bool = False,
    viewer_user_id: str | None = None,
    issued_ms: int | None = None,
    origin: dict | None = None,
) -> str:
    """Prove "this browser is ``user_id``" to the reader host, for ``ttl_s``.

    Bound to ``host`` through :data:`HOST_CLAIM`: a cookie minted for one
    instance's artifacts host is not accepted by another's, even with a
    shared signing key. ``view_as`` makes it a read-only session (see
    :data:`VIEW_AS_CLAIM`); ``viewer_user_id`` names the admin behind it.

    ``issued_ms`` backdates :data:`ISSUED_MS_CLAIM` to when the handoff code
    was minted, so exchanging a code never makes a session look younger
    than the main-origin state it was checked against; ``origin`` is
    :data:`ORIGIN_CLAIM`. Every cookie gets a fresh
    :data:`READER_SESSION_CLAIM`.
    """
    claims: dict[str, Any] = {
        HOST_CLAIM: host,
        ISSUED_MS_CLAIM: int(issued_ms) if issued_ms else int(time.time() * 1000),
        READER_SESSION_CLAIM: _secrets.token_urlsafe(16),
    }
    if origin:
        claims[ORIGIN_CLAIM] = dict(origin)
    if view_as:
        claims[VIEW_AS_CLAIM] = True
        if viewer_user_id:
            claims[VIEW_AS_VIEWER_CLAIM] = str(viewer_user_id)
    return create_access_token(
        user_id,
        "",
        timedelta(seconds=ttl_s),
        typ=VIEWER_TOKEN_TYPE,
        extra_claims=claims,
    )


def read_viewer_claims(value: str, host: str) -> ViewerSession | None:
    """The full :class:`ViewerSession` of a valid viewer cookie, or ``None``."""
    payload = _payload(value, VIEWER_TOKEN_TYPE)
    if payload is None or payload.get(HOST_CLAIM) != host:
        return None
    subject = payload.get("sub")
    if not subject:
        return None
    try:
        issued_ms = int(payload.get(ISSUED_MS_CLAIM) or int(payload.get("iat") or 0) * 1000)
    except (TypeError, ValueError):
        issued_ms = 0
    viewer = payload.get(VIEW_AS_VIEWER_CLAIM)
    try:
        expires_s = int(payload.get("exp") or 0)
    except (TypeError, ValueError):
        expires_s = 0
    origin = payload.get(ORIGIN_CLAIM)
    return ViewerSession(
        user_id=str(subject),
        view_as=bool(payload.get(VIEW_AS_CLAIM)),
        viewer_user_id=str(viewer) if viewer else None,
        issued_ms=issued_ms,
        expires_s=expires_s,
        reader_session_id=str(payload.get(READER_SESSION_CLAIM) or ""),
        origin=dict(origin) if isinstance(origin, dict) else None,
    )


def read_viewer_session(value: str, host: str) -> tuple[str, bool] | None:
    """``(user_id, is_view_as)`` for a valid viewer cookie, or ``None``."""
    session = read_viewer_claims(value, host)
    return (session.user_id, session.view_as) if session else None


def read_viewer_cookie(value: str, host: str) -> str | None:
    """The ``user_id`` this viewer cookie attests, or ``None``.

    Identity only — the caller still re-checks the user's CURRENT access, so
    a revoked grant takes effect on the next request rather than in 12 h.
    """
    session = read_viewer_session(value, host)
    return session[0] if session else None


# ---------------------------------------------------------------------------
# unlock cookie (a password-locked artifact)
# ---------------------------------------------------------------------------


def mint_unlock_cookie(share_id: str, epoch: int, ttl_s: int = DEFAULT_COOKIE_TTL_SECONDS) -> str:
    """Record "this browser knew the password of ``share_id`` at ``epoch``".

    The epoch is the revocation handle: a password change or a link rotation
    bumps ``artifacts.password_epoch``, and every cookie minted under the
    old epoch stops verifying with no per-cookie bookkeeping.
    """
    return create_access_token(
        share_id,
        "",
        timedelta(seconds=ttl_s),
        typ=UNLOCK_TOKEN_TYPE,
        extra_claims={"share_id": share_id, "epoch": int(epoch)},
    )


def unlock_cookie_expires(value: str, share_id: str, epoch: int) -> int | None:
    if not read_unlock_cookie(value, share_id, epoch):
        return None
    exp = (_payload(value, UNLOCK_TOKEN_TYPE) or {}).get("exp")
    try:
        return int(exp) if exp else None
    except (TypeError, ValueError):
        return None


def read_unlock_cookie(value: str, share_id: str, epoch: int) -> bool:
    """Whether this cookie unlocks ``share_id`` at its CURRENT ``epoch``.

    The share id is checked here and not left to the cookie ``Path``: the
    path is routing, not authorization (spec §8.3).
    """
    payload = _payload(value, UNLOCK_TOKEN_TYPE)
    if payload is None:
        return False
    claimed_share = payload.get("share_id") or payload.get("sub")
    if str(claimed_share) != str(share_id):
        return False
    try:
        return int(payload.get("epoch", -1)) == int(epoch)
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# one-time handoff (main origin -> artifacts host, spec §8.2)
# ---------------------------------------------------------------------------


def new_handoff_code() -> str:
    """A single-use, URL-safe code for the session handoff redirect."""
    return _secrets.token_urlsafe(_HANDOFF_CODE_BYTES)


def handoff_key(code: str) -> str:
    """The coordination-backend key a handoff code is stored under.

    Derived, never the code itself: the backend (and anything that dumps it)
    then holds a value that cannot be replayed as a redemption.
    """
    return _HANDOFF_KEY_PREFIX + hashlib.sha256(code.encode("utf-8")).hexdigest()


def embed_code_key(code: str) -> str:
    """The coordination-backend key a one-time embed code is stored under.

    Same derivation as :func:`handoff_key` under its own prefix, so an embed
    code can never be redeemed as a handoff code or the other way round.
    """
    return _EMBED_KEY_PREFIX + hashlib.sha256(code.encode("utf-8")).hexdigest()


def preview_code_key(code: str) -> str:
    return _PREVIEW_KEY_PREFIX + hashlib.sha256(code.encode("utf-8")).hexdigest()


def nonce_hash(nonce: str) -> str:
    """SHA-256 of the host-only handoff nonce, as it travels in the URL.

    Same primitive as :func:`handoff_key` and kept beside it so the two ends
    of the handoff cannot pick different hashing conventions.
    """
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


def read_data_token(value: str) -> dict[str, Any] | None:
    """Verified claims of a live-data token, or ``None``.

    Identity and binding only: the caller (``app/artifacts/reader_auth.py``)
    re-resolves the artifact and the reader's current access from these
    claims rather than trusting them.
    """
    return _payload(value, DATA_TOKEN_TYPE)


def mint_engagement_token(
    artifact: dict,
    *,
    visit_id: str,
    version_number: int | None,
    page_id: str | None,
    utm: dict[str, str],
    named: bool = False,
) -> str:
    claims: dict[str, Any] = {
        "art": str(artifact["id"]),
        "shr": str(artifact["share_id"]),
        "gen": int(artifact.get("share_generation") or 0),
        "pep": int(artifact.get("password_epoch") or 0),
        "vis": visit_id,
        "pag": page_id,
        "ver": int(version_number) if version_number is not None else None,
        "utm": dict(utm),
    }
    if named:
        claims["nam"] = True
    return create_access_token(
        "", "", timedelta(seconds=ENGAGEMENT_TOKEN_TTL_SECONDS), typ=ENGAGEMENT_TOKEN_TYPE, extra_claims=claims
    )


def read_engagement_token(value: str) -> dict[str, Any] | None:
    return _payload(value, ENGAGEMENT_TOKEN_TYPE)


def mint_presence_token(
    artifact: dict,
    *,
    user_id: str,
    version_number: int,
    page_id: str | None,
    binding: dict[str, Any],
) -> str:
    claims: dict[str, Any] = {
        "art": str(artifact["id"]),
        "shr": str(artifact["share_id"]),
        "gen": int(artifact.get("share_generation") or 0),
        "pep": int(artifact.get("password_epoch") or 0),
        "usr": str(user_id),
        "ver": int(version_number),
        "pag": page_id or "",
        "bnd": dict(binding),
    }
    return create_access_token(
        "", "", timedelta(seconds=PRESENCE_TOKEN_TTL_SECONDS), typ=PRESENCE_TOKEN_TYPE, extra_claims=claims
    )


def read_presence_token(value: str) -> dict[str, Any] | None:
    return _payload(value, PRESENCE_TOKEN_TYPE)


def mint_similar_token(artifact: dict, *, user_id: str, binding: dict[str, Any], ttl_s: int) -> str:
    claims: dict[str, Any] = {
        "art": str(artifact["id"]),
        "shr": str(artifact["share_id"]),
        "gen": int(artifact.get("share_generation") or 0),
        "pep": int(artifact.get("password_epoch") or 0),
        "usr": str(user_id),
        "bnd": dict(binding),
    }
    return create_access_token("", "", timedelta(seconds=ttl_s), typ=SIMILAR_TOKEN_TYPE, extra_claims=claims)


def read_similar_token(value: str) -> dict[str, Any] | None:
    return _payload(value, SIMILAR_TOKEN_TYPE)


def mint_presence_ticket(claims: dict[str, Any]) -> str:
    return create_access_token(
        "",
        "",
        timedelta(seconds=PRESENCE_TICKET_TTL_SECONDS),
        token_id=_secrets.token_urlsafe(18),
        typ=PRESENCE_TICKET_TYPE,
        extra_claims=dict(claims),
    )


def read_presence_ticket(value: str) -> dict[str, Any] | None:
    return _payload(value, PRESENCE_TICKET_TYPE)


def mint_watch_token(
    artifact: dict, *, user_id: str | None, binding: dict[str, Any] | None, ttl_s: int = WATCH_TOKEN_TTL_SECONDS
) -> str:
    claims: dict[str, Any] = {
        "art": str(artifact["id"]),
        "shr": str(artifact["share_id"]),
        "gen": int(artifact.get("share_generation") or 0),
        "pep": int(artifact.get("password_epoch") or 0),
    }
    if binding:
        claims["bnd"] = dict(binding)
    return create_access_token(
        str(user_id or ""), "", timedelta(seconds=ttl_s), typ=WATCH_TOKEN_TYPE, extra_claims=claims
    )


GUEST_WATCH_KIND = "g"


def mint_guest_watch_token(artifact: dict, *, guest: dict[str, Any], ttl_s: int) -> str:
    claims: dict[str, Any] = {
        "art": str(artifact["id"]),
        "shr": str(artifact["share_id"]),
        "gen": int(artifact.get("share_generation") or 0),
        "pep": int(artifact.get("password_epoch") or 0),
        "knd": GUEST_WATCH_KIND,
        "gst": dict(guest),
    }
    return create_access_token("", "", timedelta(seconds=ttl_s), typ=WATCH_TOKEN_TYPE, extra_claims=claims)


def read_watch_token(value: str) -> dict[str, Any] | None:
    if not isinstance(value, str) or len(value) > 8192:
        return None
    return _payload(value, WATCH_TOKEN_TYPE)


def mint_frame_ticket(claims: dict[str, Any]) -> str:
    return create_access_token(
        "", "", timedelta(seconds=FRAME_TICKET_TTL_SECONDS), typ=FRAME_TICKET_TYPE, extra_claims=dict(claims)
    )


def read_frame_ticket(value: str) -> dict[str, Any] | None:
    if not isinstance(value, str) or len(value) > 4096:
        return None
    return _payload(value, FRAME_TICKET_TYPE)


GUEST_TOKEN_TYPE = "artguest"


@dataclass(frozen=True)
class GuestSession:
    guest_id: str
    artifact_id: str
    generation: int
    epoch: int
    session_id: str
    expires_s: int


def mint_guest_cookie(
    *, guest_id: str, artifact_id: str, generation: int, epoch: int, host: str, expires_at: datetime
) -> str:
    claims: dict[str, Any] = {
        HOST_CLAIM: host,
        "gid": str(guest_id),
        "art": str(artifact_id),
        "gen": int(generation),
        "gep": int(epoch),
        "gsid": _secrets.token_urlsafe(16),
        ISSUED_MS_CLAIM: int(time.time() * 1000),
    }
    return create_access_token("", "", typ=GUEST_TOKEN_TYPE, extra_claims=claims, expires_at=expires_at)


def read_guest_claims(value: str, host: str) -> GuestSession | None:
    payload = _payload(value, GUEST_TOKEN_TYPE)
    if payload is None or not host or payload.get(HOST_CLAIM) != host or payload.get("sub"):
        return None
    guest_id, artifact_id, session_id = payload.get("gid"), payload.get("art"), payload.get("gsid")
    if not (isinstance(guest_id, str) and guest_id and isinstance(artifact_id, str) and artifact_id):
        return None
    if not (isinstance(session_id, str) and session_id):
        return None
    try:
        generation, epoch, expires_s = int(payload["gen"]), int(payload["gep"]), int(payload.get("exp") or 0)
    except (KeyError, TypeError, ValueError):
        return None
    return GuestSession(guest_id, artifact_id, generation, epoch, session_id, expires_s)


def read_asset_token(value: str, host: str) -> dict[str, Any] | None:
    payload = _payload(value, ASSET_TOKEN_TYPE)
    if payload is None or payload.get(HOST_CLAIM) != host:
        return None
    return payload


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _payload(value: str, expected_typ: str) -> dict[str, Any] | None:
    """Verified claims of a reader token of ``expected_typ``, else ``None``."""
    if not value:
        return None
    payload = verify_token(value)
    if not payload or payload.get("typ") != expected_typ:
        return None
    return payload


def new_signing_key() -> str:
    """A fresh HMAC key for a webhook or watch channel — shown to its owner
    once and used as-is: ``HMAC-SHA256(key, raw body)``. The ``whsec_`` prefix
    only makes it recognisable in a secrets manager."""
    return "whsec_" + _secrets.token_urlsafe(32)
