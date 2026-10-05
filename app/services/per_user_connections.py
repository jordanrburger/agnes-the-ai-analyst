"""Which per-user MCP connections a person has, and whether each still works.

ONE assembly for two readers. ``/me/connections`` renders it as the cards a
person connects, tests and removes their credentials on. ``/agents/schedules``
reads it to say, BEFORE a run, that a schedule is going to hit a source the
owner's sign-in to has lapsed — a scheduled run runs as its owner, and an
expired OAuth grant or a removed personal token is the one failure nobody was
present for. Built here rather than in either caller so the "Expired" pill on
one page and the "connection expired" warning on the other can never disagree
about the same token.

``has_secret`` is the fact both pages key on: the credential would pass
``enforce_per_user_credential`` right now (``oauth_connection_usable`` for an
OAuth source — present, and either unexpired or refreshable). ``stored`` says a
credential exists at all; ``stored and not has_secret`` is a connection that
USED to work, which is the case worth warning about unprompted.
"""

from __future__ import annotations

from typing import Any


def connection_statuses(user: dict[str, Any], *, is_admin: bool = False) -> list[dict[str, Any]]:
    """The caller's per-user MCP sources with their connection state.

    Each entry: ``id``, ``name``, ``transport``, ``hint_html``, ``auth_kind``
    (``oauth`` | ``secret``), ``has_secret`` (usable right now), ``stored``
    (a credential exists), ``has_tools``, ``source_has_tools``, ``can_act``,
    ``updated_at``, ``expires_at``. Sources the caller is neither granted nor
    holds a credential for are left out unless ``is_admin``.
    """
    from app.api.mcp_passthrough import _visible_passthrough_tools
    from app.markdown_render import render_safe
    from src.repositories import mcp_sources_repo, mcp_user_oauth_tokens_repo, per_user_secrets_repo

    granted_ids = {t["source_id"] for t in _visible_passthrough_tools(user)}
    # Caller-relative (`granted_ids`) and source-level (`sourced_ids`) are two
    # different questions, and the card needs both: "this source has no tools
    # yet" is a property of the source, while "no tools are granted to me" is a
    # property of the viewer. They coincide for an admin, which is how the
    # conflation survived — for a revoked non-admin, whose card this PR
    # deliberately keeps visible, it told them the source was unfinished rather
    # than that they had lost access (Devin Review on #1167).
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    sourced_ids = {t["source_id"] for t in tool_registry_repo().list_by_mode(PASSTHROUGH, enabled_only=True)}
    caller_is_admin = bool(is_admin)
    sources: list[dict] = []
    from src.wallet.access_classify import without_purchased

    for src in without_purchased(mcp_sources_repo().list_all(enabled_only=True)):
        if (src.get("scope") or "shared").lower() != "per_user":
            continue
        is_oauth = (src.get("auth_method") or "").lower() == "oauth"
        if is_oauth:
            from app.api.mcp_policy import oauth_connection_usable

            token_row = mcp_user_oauth_tokens_repo().get(src["id"], user["id"])
            # Same validity rule the server enforces at call time — a lapsed,
            # unrenewable token must show Connect, not a green Connected pill
            # (Devin Review on #1130).
            has_secret = oauth_connection_usable(src["id"], user["id"])
            # `stored` diverges from `has_secret` exactly for a lapsed,
            # unrenewable token: not usable, but the row still exists and the
            # user must be able to Disconnect it (Devin Review on #1130).
            stored = token_row is not None
            updated_at = token_row["updated_at"].isoformat() if token_row and token_row.get("updated_at") else None
            expires_at = token_row["expires_at"].isoformat() if token_row and token_row.get("expires_at") else None
        else:
            has_secret = per_user_secrets_repo().has(src["id"], user["id"])
            stored = has_secret
            updated_at = per_user_secrets_repo().get_updated_at(src["id"], user["id"])
            expires_at = None
        # Visibility: granted tools, OR the caller's own stored credential
        # (a connection you made must never be invisible — you need Test /
        # Disconnect), OR admin (the register → connect → introspect
        # bootstrap happens before any tools exist; hiding the source made
        # a fresh connect look like nothing happened — UX round on #1130).
        if src["id"] not in granted_ids and not stored and not caller_is_admin:
            continue
        sources.append(
            {
                "id": src["id"],
                "name": src["name"],
                "transport": src.get("transport"),
                "hint_html": render_safe(src.get("connect_hint")),
                "auth_kind": "oauth" if is_oauth else "secret",
                "has_secret": has_secret,
                "stored": stored,
                "has_tools": src["id"] in granted_ids,
                "source_has_tools": src["id"] in sourced_ids,
                # One definition for "this viewer has authority here", used by
                # every control whose endpoint calls `_require_source_grant`
                # unconditionally — Connect/Reconnect, Test, and the paste
                # field + Save. Deciding that per control is what let the same
                # dead-end bug be reported three separate times on this PR;
                # Disconnect/Remove stay outside it because their own-credential
                # carve-out means they work without a grant.
                "can_act": src["id"] in granted_ids or caller_is_admin,
                "updated_at": updated_at,
                "expires_at": expires_at,
            }
        )
    # Both banners render only fixed text: connect_error arrives as a short
    # code mapped through CONNECT_ERROR_MESSAGES (unknown → generic fallback),
    # and connected only renders when the caller really has a stored OAuth
    # connection for that id — a crafted link can never put its own words in
    # an Agnes banner. Checked against the token row, NOT this page's
    # tool-derived source list: a freshly registered source has no tools yet
    # and the admin's post-connect banner must still show (Devin Review on
    # #1130).
    return sources


def connection_state_by_source(user: Any) -> dict[str, str]:
    if not isinstance(user, dict):
        return {}
    states: dict[str, str] = {}
    for status in connection_statuses(user):
        if status["has_secret"]:
            states[status["id"]] = "connected"
        elif status["stored"]:
            states[status["id"]] = "expired"
        else:
            states[status["id"]] = "sign_in_needed"
    return states
