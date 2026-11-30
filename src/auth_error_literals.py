"""The 401 ``detail`` vocabulary shared by the server and the CLI.

Two things live here, both to prevent the same class of drift (task-9
review I-2 / re-review New-2): a server-side literal getting reworded on
one side while the other side still string-matches the old prose.

``MISSING_AUTH_HEADER_DETAIL`` — "no credential arrived at all". Raised by
every server 401 site that means this (``app/auth/dependencies.py``,
``app/api/initial_workspace.py``, ``app/api/data_apps.py``,
``app/api/data_apps_proxy.py``) and string-matched by ``cli/auth_errors.py``
to classify ``not_signed_in``.

``AUTH_DETAIL_BY_REASON`` — the FULL map from a ``pat_resolver.
ResolutionReason`` to its 401 ``detail`` string. This is the SAME dict
``app/auth/dependencies.py`` uses to build that response (imported from here,
not redefined there) and that ``cli/auth_errors.py`` derives
``REAUTH_FIXES_IT_DETAILS`` from — so a value change on the server side
(a reworded "Token expired", say) propagates to the CLI's classification
automatically, and a new reason added to the map is classified the moment
someone also adds it to ``REAUTH_FIXES_IT_REASONS`` below (or, if they
don't, safely defaults to the more conservative ``credential_rejected``
bucket rather than silently inheriting a stale re-auth classification).
"""

from __future__ import annotations

MISSING_AUTH_HEADER_DETAIL = "Missing or invalid Authorization header"

#: Map ``pat_resolver.ResolutionReason`` → HTTP 401 ``detail`` string.
#: Preserves the specific user-facing messages that existed before the
#: pat_resolver refactor (Account deactivated, Token revoked, ...) so tests
#: and admin UX that grep for these phrases keep working. The canonical
#: definition — ``app/auth/dependencies.py`` imports this same object rather
#: than defining its own copy.
AUTH_DETAIL_BY_REASON: dict[str, str] = {
    "deactivated": "Account deactivated",
    "user_not_found": "User not found",
    "pat_unknown": "Token unknown",
    "pat_revoked": "Token revoked",
    "pat_expired": "Token expired",
    "pat_mismatch": "Token mismatch",
    "pat_scope_forbidden": "Token scope does not allow this request",
    "invalid_token": "Invalid or expired token",
    "no_token": "Invalid or expired token",
    "agent_pat_wrong_surface": "Agent token not valid on this surface",
    "agent_pat_agent_deleted": "Agent deleted",
    "agent_owner_deactivated": "Agent owner deactivated",
    "data_app_owner_deactivated": "The app's owner is deactivated; an admin can hand the app to a new owner",
    "agent_paused": "Agent paused",
    "task_yielded": "This run has finished its task",
    "pat_parent_revoked": "Token revoked",
    "pat_parent_expired": "Token expired",
    "session_revoked": "Session revoked — please sign in again",
    "channel_capability_not_allowed": "channel_capability_not_allowed",
    "channel_turn_not_running": "channel_turn_not_running",
    "channel_scope_not_shared": "channel_scope_not_shared",
    "channel_sealed": "channel_sealed",
    "chat_channels_disabled": "chat_channels_disabled",
}

#: Reasons (keys of ``AUTH_DETAIL_BY_REASON``) where re-running
#: `agnes auth login` — getting a fresh credential for the SAME account —
#: actually fixes the problem: the token itself is gone/stale, not the
#: account or its authority. Every OTHER reason in ``AUTH_DETAIL_BY_REASON``
#: is structural (a deactivated account, a wrong-surface agent PAT, a scope
#: restriction, ...) and re-signing in as the same credential would fail
#: again identically — ``cli.auth_errors.classify_401`` routes those into
#: `credential_rejected` with the server's own text instead of the
#: `credential_expired` "run agnes auth login" line.
REAUTH_FIXES_IT_REASONS: frozenset[str] = frozenset(
    {
        "pat_unknown",
        "pat_revoked",
        "pat_expired",
        "pat_mismatch",
        "invalid_token",
        "no_token",
        "pat_parent_revoked",
        "pat_parent_expired",
        "session_revoked",
    }
)

#: The `detail` STRINGS (not reasons) that mean "re-auth fixes it" — derived
#: from ``AUTH_DETAIL_BY_REASON`` + ``REAUTH_FIXES_IT_REASONS`` rather than
#: typed out a second time, so a server-side reword of any of those reasons'
#: `detail` text changes this set automatically instead of silently
#: diverging from it (task-9 re-review New-2).
REAUTH_FIXES_IT_DETAILS: frozenset[str] = frozenset(AUTH_DETAIL_BY_REASON[reason] for reason in REAUTH_FIXES_IT_REASONS)
