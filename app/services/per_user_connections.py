"""Which per-user MCP connections a person has, and whether each still works.

ONE assembly for two readers. ``/settings/connections`` renders it as the cards a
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


def _catalog_slug(src: dict[str, Any]) -> str | None:
    from src import mcp_catalog

    entry = mcp_catalog.match_catalog_entry(src.get("url"))
    if entry is None:
        name = (src.get("name") or "").strip().lower()
        entry = next((e for e in mcp_catalog.load_catalog() if e["name"].lower() == name), None)
    return entry["slug"] if entry else None


def connection_statuses(user: dict[str, Any], *, is_admin: bool = False) -> list[dict[str, Any]]:
    """The caller's per-user MCP sources with their connection state.

    Each entry: ``id``, ``name``, ``transport``, ``hint_html``, ``auth_kind``
    (``oauth`` | ``secret``), ``has_secret`` (usable right now), ``stored``
    (a credential exists), ``has_tools``, ``source_has_tools``, ``can_act``,
    ``updated_at``, ``expires_at``, ``catalog_slug`` (the matching catalog
    entry, which names its logo; ``None`` for a source the catalog lacks).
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
    from app.services.mcp_member_access import member_access_source_ids_for

    enabled_for_caller = member_access_source_ids_for(user.get("id"))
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
        if src["id"] not in granted_ids and src["id"] not in enabled_for_caller and not stored and not caller_is_admin:
            continue
        sources.append(
            {
                "id": src["id"],
                "name": src["name"],
                "catalog_slug": _catalog_slug(src),
                "transport": src.get("transport"),
                "hint_html": render_safe(src.get("connect_hint")),
                "connect_hint": src.get("connect_hint") or "",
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
                "can_act": src["id"] in granted_ids or src["id"] in enabled_for_caller or caller_is_admin,
                "updated_at": updated_at,
                "expires_at": expires_at,
            }
        )
    return sources


def connect_banner(
    user: dict[str, Any],
    sources: list[dict[str, Any]],
    *,
    is_admin: bool,
    connected: str,
    connect_error: str,
    retry: str,
) -> dict[str, str]:
    from app.api.mcp_oauth_connect import CONNECT_ERROR_FALLBACK, CONNECT_ERROR_MESSAGES
    from src.repositories import mcp_sources_repo, mcp_user_oauth_tokens_repo

    connected_name = ""
    if connected:
        if mcp_user_oauth_tokens_repo().get(connected, user["id"]) is None:
            connected = ""
        else:
            connected_name = (mcp_sources_repo().get(connected) or {}).get("name") or connected
    if not connect_error or retry not in {s["id"] for s in sources if s["can_act"]}:
        retry = ""
    registration_missing = connect_error == "client_registration_missing"
    return {
        "connected_source": connected,
        "connected_name": connected_name,
        "connect_error": CONNECT_ERROR_MESSAGES.get(connect_error, CONNECT_ERROR_FALLBACK) if connect_error else "",
        "connect_error_admin_fix_source": retry if registration_missing and is_admin else "",
        "retry_source": "" if registration_missing else retry,
    }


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


def connection_fix_href(source_id: str) -> str:
    return library_connection_href(source_id)


def library_connection_href(source_id: str) -> str:
    from urllib.parse import quote

    return f"/library?view=connections&sel={quote(f'mcp_source:{source_id}', safe='')}"
