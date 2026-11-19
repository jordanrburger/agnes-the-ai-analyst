"""The effective authorization context every derived page model takes as input.

Spec: docs/superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md §2.3.
One classifier, so the web page, the REST endpoint and the CLI all describe the
same caller the same way — and so a weaker credential produces a documented
subset rather than a guess.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

#: Credential kinds, spelled exactly as they appear on the wire
#: (`generated_for.credential` in GET /api/library, `credential` in GET /api/me).
CREDENTIAL_SESSION = "session"
CREDENTIAL_USER_PAT = "user_pat"
CREDENTIAL_STACK_PAT = "stack_pat"
CREDENTIAL_AGENT_PAT = "agent_pat"

#: The rail's own feature gates (app/web/router.py's chrome context), named once
#: so `/api/me` and the desktop read the same keys the templates branch on.
FEATURE_KEYS = ("can_chat", "can_agent_profiles", "can_news", "can_agnes_features", "password_auth", "data_apps")

#: `get_current_user`'s resolved principal is a plain dict for every ordinary
#: session/PAT caller, or one of the restricted dataclasses from
#: `app.auth.session_principal` for a co-session, an agent-scoped run, or a
#: hosted data app's viewer identity (`PRINCIPAL_TYPES`). `AuthContext` takes
#: either — Task 2's `GET /api/library` and `agnes library` can be called
#: from inside an agent turn (`@delegate`), which resolves to an
#: `AgentPrincipal`, never a dict.
Principal = Any  # dict, or one of app.auth.session_principal's PRINCIPAL_TYPES


@dataclass(frozen=True)
class AuthContext:
    user: Principal
    account_id: str
    email: str
    credential: str
    is_admin: bool = False
    admin_elevated: bool = False
    features: dict[str, bool] = field(default_factory=dict)
    person_is_admin: bool = False


def _is_agent_principal(user: Principal) -> bool:
    from app.auth.session_principal import AgentPrincipal

    return isinstance(user, AgentPrincipal)


def classify_credential(user: Principal) -> str:
    """Credential kind from the resolved principal.

    An `AgentPrincipal` (`app.auth.session_principal`) is always
    `agent_pat` — it is the restricted subject of a live agent-scoped run
    (`docs/superpowers/specs/2026-07-21-agent-profiles-and-agent-api-design.md`
    C2.2), never a dict, and never carries the Admin god-mode short-circuit.

    For a plain dict, `token_type` is stamped by
    `app.auth.pat_resolver.resolve_token_to_user`, and `credential_surface`
    by the SAME resolver — not only for a genuine PAT (from the PAT row's
    `surface` column), but also for the MCP-OAuth transport and the Keboola
    `X-StorageApi-Token` header path, both of which stamp
    `credential_surface="stack"` on an otherwise session-shaped dict
    (`app/auth/pat_resolver.py`, `app/auth/keboola_header.py`). Reading
    `src.rbac._credential_surface` — the ONE place that decides 'all' vs
    'stack' for every RBAC consumer — is what keeps those two credentials
    from being reported as interactive sessions merely because they lack a
    literal `token_type == "pat"`. A bare dict with neither key (a browser
    session JWT, or an internal caller that builds a user dict by hand) has
    nothing to narrow it, and reads as `session` — the widest authority any
    of them holds, matching `_credential_surface`'s own fail-open-to-'all'
    default for that same shape.
    """
    if _is_agent_principal(user):
        return CREDENTIAL_AGENT_PAT
    if not isinstance(user, dict):
        # A future PRINCIPAL_TYPES member this classifier doesn't know about
        # yet — never guess it into `session`'s full authority.
        return CREDENTIAL_AGENT_PAT
    token_type = (user.get("token_type") or "").strip()
    if token_type == "agent_pat":
        return CREDENTIAL_AGENT_PAT
    if token_type != "pat" and "credential_surface" not in user:
        return CREDENTIAL_SESSION
    from src.rbac import _credential_surface

    if _credential_surface(user) == "stack":
        return CREDENTIAL_STACK_PAT
    return CREDENTIAL_USER_PAT if token_type == "pat" else CREDENTIAL_SESSION


def _can_chat(request: Any, user: Principal, account_id: str) -> bool:
    """The rail's OWN chat gate, not a second opinion about it.

    `app.web.router._compute_can_chat` is the one predicate the web chrome
    uses — chat enabled on this instance AND an explicit `chat` grant for
    the caller (deliberately `has_explicit_grant`, so the flag tracks
    rollout rather than admin god-mode). `/api/me` hard-coded `True`, so a
    desktop or CLI client lit up a Chat surface that the web hides and the
    route refuses (Devin Review on #2529, round 10).

    A RESTRICTED principal has no dict to hand that function; it is given
    the identity actually driving the turn (`account_id`), which is the
    same human the rail would answer for. No request (an internal caller
    that builds a context without one) means no `app.state.chat_config` to
    read, and this fails closed rather than claiming a surface it cannot
    verify.
    """
    if request is None:
        return False
    from app.web.chrome_state import compute_can_chat

    viewer = user if isinstance(user, dict) else ({"id": account_id} if account_id else None)
    return bool(compute_can_chat(request, viewer))


def _features(conn: Any, *, request: Any = None, user: Principal = None, account_id: str = "") -> dict[str, bool]:
    from app.auth.provider_registry import provider_allowed
    from app.instance_config import get_agent_profiles_enabled, get_agnes_features_enabled, get_news_enabled
    from app.library_page import data_apps_nav_enabled

    return {
        "can_chat": _can_chat(request, user, account_id),
        "can_agent_profiles": bool(get_agent_profiles_enabled()),
        "can_news": bool(get_news_enabled()),
        "can_agnes_features": bool(get_agnes_features_enabled()),
        # `get_password_auth_enabled` does not exist under that name in
        # app/instance_config.py — the real gate is the provider registry
        # (see app/web/router.py's own `provider_allowed("password")` calls).
        # The key on the wire stays `password_auth` regardless of accessor.
        "password_auth": bool(provider_allowed("password")),
        "data_apps": bool(data_apps_nav_enabled()),
    }


def _principal_id_email(user: Principal) -> tuple[str, str]:
    """The caller's own id/email, however the principal spells them.

    A plain dict (session/PAT) carries `id`/`email` directly. An
    `AgentPrincipal` carries no such fields at all — `caller_user_id`/
    `caller_email` name whoever is actually driving THIS turn (the agent's
    owner, unless the agent was shared to someone else — C2.3), falling
    back to `owner_*` for the older construction sites that predate that
    distinction (`AgentPrincipal`'s own docstring). Row-level access still
    derives from `intersection`, never from this pair — it exists only so
    `AuthContext.account_id`/`.email` name a real person for logging/audit.
    """
    if isinstance(user, dict):
        return str(user.get("id") or ""), str(user.get("email") or "")
    uid = getattr(user, "caller_user_id", None) or getattr(user, "owner_user_id", None) or ""
    email = getattr(user, "caller_email", None) or getattr(user, "owner_email", None) or ""
    return str(uid), str(email)


def build_auth_context(user: Principal, *, request: Any = None, conn: Any = None) -> AuthContext:
    """Classify one caller. Never raises: a feature-flag read that fails
    degrades that flag to False rather than taking a page down."""
    uid, email = _principal_id_email(user)
    credential = classify_credential(user)
    # An agent-scoped run is a RESTRICTION of its owner's authority, never an
    # elevation (C2.2) — it must never inherit the Admin god-mode
    # short-circuit, so this skips the `is_user_admin` lookup entirely rather
    # than trusting a group membership resolved for the wrong identity
    # question (`is_user_admin` answers "is UID an admin", not "does this
    # RESTRICTED principal hold admin authority", which for an agent is
    # always no by construction).
    if credential == CREDENTIAL_AGENT_PAT:
        is_admin = False
        admin_elevated = False
    else:
        from app.auth.access import is_user_admin

        try:
            is_admin = bool(is_user_admin(uid, conn)) if uid else False
        except Exception:
            # Silently downgrading a resolution FAILURE to "not admin" is
            # indistinguishable from a genuine non-admin caller without this
            # line (task-13 brief parked item, Task 1 Minor 13) — an admin
            # who mysteriously loses elevated UI/API access should show up
            # here rather than only in a support ticket.
            logger.warning("is_user_admin(%s) failed; treating as non-admin", uid, exc_info=True)
            is_admin = False
        try:
            from app.auth.elevation import elevation_paused

            admin_elevated = is_admin and not elevation_paused(uid)
        except Exception:  # noqa: BLE001
            admin_elevated = False
    try:
        features = _features(conn, request=request, user=user, account_id=uid)
    except Exception:  # noqa: BLE001
        features = dict.fromkeys(FEATURE_KEYS, False)
    try:
        from app.auth.admin_gate import person_is_admin

        person_admin = is_admin or person_is_admin(uid)
    except Exception:  # noqa: BLE001
        logger.warning("person_is_admin(%s) failed; reporting the person as non-admin", uid, exc_info=True)
        person_admin = is_admin
    return AuthContext(
        user=user,
        account_id=uid,
        email=email,
        credential=credential,
        is_admin=is_admin,
        admin_elevated=admin_elevated,
        features=features,
        person_is_admin=person_admin,
    )
