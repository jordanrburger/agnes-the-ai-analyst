"""Secret handling for Publications: password hashes, reader cookies, handoff codes.

Everything in here exists because the publications host is a SECOND origin
that must not be handed the main origin's session cookie. So:

* **Passwords and guest secrets** are argon2id hashes (``argon2-cffi``), never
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
under, and ``publications.password_epoch`` moves on every set/clear/rotate,
so every cookie in the wild dies without anything having to be revoked.
"""

from __future__ import annotations

import hashlib
import secrets as _secrets
from datetime import timedelta
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error

from app.auth.jwt import create_access_token, verify_token

#: Viewer/unlock cookie lifetime (spec §8.2/§8.3: 12 h ceiling). Access is
#: still re-checked against grants on every request, so the cookie proves
#: identity only — this is the ceiling, not the authorization.
DEFAULT_COOKIE_TTL_SECONDS = 12 * 60 * 60


def password_active(publication: dict) -> bool:
    """Whether the artifact's stored password gates anything right now.

    A password protects a PUBLIC link only: on an ``instance`` artifact
    signed-in access is already decided by sharing, so a password stored
    while the link was public is kept but inert, and becomes active again
    the moment the link goes back to ``public``. Every gate (reader page,
    data token, unlock, ``protected`` metadata) asks this, never
    ``password_hash`` directly.
    """
    return bool(publication.get("password_hash")) and publication.get("visibility") == "public"

#: ``typ`` claims. Distinct values are the whole point: a main-origin session
#: token must not be usable on the reader host and vice versa.
VIEWER_TOKEN_TYPE = "pubview"
UNLOCK_TOKEN_TYPE = "pubunlock"
#: The document's live-data credential (wave 2 §2.3). Distinct again, so a
#: viewer cookie can never be replayed as a data token and vice versa.
DATA_TOKEN_TYPE = "artdata"
#: A browser's guest session on ONE artifact, exchanged for the invitation
#: secret from the link's fragment (a navigation cannot send the header).
GUEST_TOKEN_TYPE = "pubguest"

#: The host-binding claim. NOT the reserved ``aud``, deliberately: PyJWT
#: validates ``aud`` automatically and the shared ``verify_token`` decodes
#: without an ``audience=``, so any token carrying ``aud`` comes back as
#: simply invalid. A custom claim keeps the binding AND the one shared
#: verifier — the same choice ``app/auth/data_app_viewer.py`` makes for the
#: token it mints through ``create_access_token``.
HOST_CLAIM = "pub_host"

#: Bytes of entropy in a one-time handoff code and a guest invitation secret.
_HANDOFF_CODE_BYTES = 32
_GUEST_SECRET_BYTES = 24

#: Coordination-backend key prefix for a pending handoff code.
_HANDOFF_KEY_PREFIX = "publications:handoff:"

#: Coordination-backend key prefix for a pending one-time embed code (the
#: compare modal's side-by-side preview; ``POST /api/artifacts/{id}/embed-codes``).
_EMBED_KEY_PREFIX = "publications:embed:"

#: One hasher for the process. ``PasswordHasher`` holds only parameters and
#: is safe to share; constructing one per call would be pure overhead.
_hasher = PasswordHasher()


# ---------------------------------------------------------------------------
# password / guest-secret hashing
# ---------------------------------------------------------------------------


def hash_secret(value: str) -> str:
    """argon2id hash of a publication password or guest invitation secret."""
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
# viewer cookie (an instance session, on the publications host)
# ---------------------------------------------------------------------------


#: Marks a viewer cookie minted while the main-origin session was in admin
#: view-as (``app/auth/view_as.py``): the reader host lets it READ as the
#: viewed-as person and refuses every write (``view_as_read_only``).
VIEW_AS_CLAIM = "view_as"


def mint_viewer_cookie(
    user_id: str, host: str, ttl_s: int = DEFAULT_COOKIE_TTL_SECONDS, *, view_as: bool = False
) -> str:
    """Prove "this browser is ``user_id``" to the reader host, for ``ttl_s``.

    Bound to ``host`` through :data:`HOST_CLAIM`: a cookie minted for one
    instance's publications host is not accepted by another's, even with a
    shared signing key. ``view_as`` makes it a read-only session (see
    :data:`VIEW_AS_CLAIM`).
    """
    claims: dict[str, Any] = {HOST_CLAIM: host}
    if view_as:
        claims[VIEW_AS_CLAIM] = True
    return create_access_token(
        user_id,
        "",
        timedelta(seconds=ttl_s),
        typ=VIEWER_TOKEN_TYPE,
        extra_claims=claims,
    )


def read_viewer_session(value: str, host: str) -> tuple[str, bool] | None:
    """``(user_id, is_view_as)`` for a valid viewer cookie, or ``None``."""
    payload = _payload(value, VIEWER_TOKEN_TYPE)
    if payload is None or payload.get(HOST_CLAIM) != host:
        return None
    subject = payload.get("sub")
    if not subject:
        return None
    return str(subject), bool(payload.get(VIEW_AS_CLAIM))


def read_viewer_cookie(value: str, host: str) -> str | None:
    """The ``user_id`` this viewer cookie attests, or ``None``.

    Identity only — the caller still re-checks the user's CURRENT access, so
    a revoked grant takes effect on the next request rather than in 12 h.
    """
    session = read_viewer_session(value, host)
    return session[0] if session else None


# ---------------------------------------------------------------------------
# guest session cookie (an invitation, held by a browser)
# ---------------------------------------------------------------------------


def mint_guest_cookie(invitation_id: str, share_id: str, host: str, ttl_s: int = DEFAULT_COOKIE_TTL_SECONDS) -> str:
    """Record "this browser presented a valid invitation for ``share_id``".

    Carries the invitation ID, never its secret: the reader re-checks that
    the invitation is still open on every request, so revoking it (or
    letting it expire) ends the session on the next click, and rotating the
    share link ends it through the ``share_id`` claim.
    """
    return create_access_token(
        invitation_id,
        "",
        timedelta(seconds=ttl_s),
        typ=GUEST_TOKEN_TYPE,
        extra_claims={HOST_CLAIM: host, "share_id": share_id},
    )


def read_guest_cookie(value: str, share_id: str, host: str) -> str | None:
    """The invitation ID this guest cookie names for ``share_id``, or ``None``."""
    payload = _payload(value, GUEST_TOKEN_TYPE)
    if payload is None or payload.get(HOST_CLAIM) != host:
        return None
    if str(payload.get("share_id") or "") != str(share_id):
        return None
    subject = payload.get("sub")
    return str(subject) if subject else None


# ---------------------------------------------------------------------------
# unlock cookie (a password-locked publication)
# ---------------------------------------------------------------------------


def mint_unlock_cookie(share_id: str, epoch: int, ttl_s: int = DEFAULT_COOKIE_TTL_SECONDS) -> str:
    """Record "this browser knew the password of ``share_id`` at ``epoch``".

    The epoch is the revocation handle: a password change or a link rotation
    bumps ``publications.password_epoch``, and every cookie minted under the
    old epoch stops verifying with no per-cookie bookkeeping.
    """
    return create_access_token(
        share_id,
        "",
        timedelta(seconds=ttl_s),
        typ=UNLOCK_TOKEN_TYPE,
        extra_claims={"share_id": share_id, "epoch": int(epoch)},
    )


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
# one-time handoff (main origin -> publications host, spec §8.2)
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


def new_guest_secret() -> str:
    """The secret half of a guest invitation — shown once, stored hashed."""
    return _secrets.token_urlsafe(_GUEST_SECRET_BYTES)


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
