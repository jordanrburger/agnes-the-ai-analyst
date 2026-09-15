"""The effective authorization context every derived page model takes as input.

Spec: docs/superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md §2.3.
One classifier, so the web page, the REST endpoint and the CLI all describe the
same caller the same way — and so a weaker credential produces a documented
subset rather than a guess.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Credential kinds, spelled exactly as they appear on the wire
#: (`generated_for.credential` in GET /api/library, `credential` in GET /api/me).
CREDENTIAL_SESSION = "session"
CREDENTIAL_USER_PAT = "user_pat"
CREDENTIAL_STACK_PAT = "stack_pat"
CREDENTIAL_AGENT_PAT = "agent_pat"

#: The rail's own feature gates (app/web/router.py's chrome context), named once
#: so `/api/me` and the desktop read the same keys the templates branch on.
FEATURE_KEYS = ("can_chat", "can_agent_profiles", "can_news", "password_auth", "data_apps")


@dataclass(frozen=True)
class AuthContext:
    user: dict[str, Any]
    account_id: str
    email: str
    credential: str
    is_admin: bool = False
    admin_elevated: bool = False
    features: dict[str, bool] = field(default_factory=dict)


def classify_credential(user: dict[str, Any]) -> str:
    """Credential kind from the resolved user dict.

    `token_type` is stamped by `app.auth.pat_resolver.resolve_token_to_user`;
    `credential_surface` by the same resolver from the PAT row's `surface`
    column (see `src/rbac.py::_credential_surface`). Anything without those
    keys is an interactive session — the same fail-open-to-session reading
    `_credential_surface` uses, and the widest authority any of them holds.
    """
    token_type = (user.get("token_type") or "").strip()
    if token_type == "agent_pat":
        return CREDENTIAL_AGENT_PAT
    if token_type == "pat":
        surface = (user.get("credential_surface") or "all").strip()
        return CREDENTIAL_USER_PAT if surface == "all" else CREDENTIAL_STACK_PAT
    return CREDENTIAL_SESSION


def _features(conn: Any) -> dict[str, bool]:
    from app.auth.provider_registry import provider_allowed
    from app.instance_config import get_agent_profiles_enabled, get_news_enabled
    from app.web.router import _data_apps_nav_enabled

    return {
        "can_chat": True,
        "can_agent_profiles": bool(get_agent_profiles_enabled()),
        "can_news": bool(get_news_enabled()),
        # `get_password_auth_enabled` does not exist under that name in
        # app/instance_config.py — the real gate is the provider registry
        # (see app/web/router.py's own `provider_allowed("password")` calls).
        # The key on the wire stays `password_auth` regardless of accessor.
        "password_auth": bool(provider_allowed("password")),
        "data_apps": bool(_data_apps_nav_enabled()),
    }


def build_auth_context(user: dict[str, Any], *, request: Any = None, conn: Any = None) -> AuthContext:
    """Classify one caller. Never raises: a feature-flag read that fails
    degrades that flag to False rather than taking a page down."""
    from app.auth.access import is_user_admin

    uid = str(user.get("id") or "")
    try:
        is_admin = bool(is_user_admin(uid, conn)) if uid else False
    except Exception:  # noqa: BLE001 - a flag must never 500 the caller's page
        is_admin = False
    try:
        from app.auth.elevation import elevation_paused

        admin_elevated = is_admin and not elevation_paused(uid)
    except Exception:  # noqa: BLE001
        admin_elevated = False
    try:
        features = _features(conn)
    except Exception:  # noqa: BLE001
        features = dict.fromkeys(FEATURE_KEYS, False)
    return AuthContext(
        user=user,
        account_id=uid,
        email=str(user.get("email") or ""),
        credential=classify_credential(user),
        is_admin=is_admin,
        admin_elevated=admin_elevated,
        features=features,
    )
