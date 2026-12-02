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

from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services.connection_popularity import InstancePopularity

_CATALOG_ICON_DIR = Path(__file__).resolve().parents[1] / "web" / "static" / "icons" / "mcp"


def _caller_access(user: dict[str, Any]) -> dict[str, dict[str, Any]]:
    from app.api.mcp_passthrough import visible_passthrough_sources
    from src.mcp_catalog import readable_source_name
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    enabled: dict[str, dict[str, str]] = {}
    for tool in tool_registry_repo().list_by_mode(PASSTHROUGH, enabled_only=True):
        enabled.setdefault(tool["source_id"], {})[tool["exposed_name"]] = tool["original_name"]
    access: dict[str, dict[str, Any]] = {}
    for source in visible_passthrough_sources(user):
        callable_tools = [tool for tool in source["tools"] if tool["allowed"]]
        if not callable_tools:
            continue
        names = enabled.get(source["id"], {})
        callable_names = {tool["name"] for tool in callable_tools}
        access[source["id"]] = {
            "level": "change" if any(tool["mutating"] for tool in callable_tools) else "view",
            "full": callable_names >= set(names),
            "tools": [readable_source_name(names.get(tool["name"], tool["name"])) for tool in callable_tools],
        }
    return access


def _offered_source_ids() -> set[str]:
    from app.resource_types import ResourceType
    from app.services.mcp_member_access import sources_with_member_access
    from src.repositories import resource_grants_repo, tool_registry_repo, user_groups_repo

    group_ids = [group["id"] for group in user_groups_repo().list_all()]
    offered = {tool["source_id"] for tool in tool_registry_repo().list_passthrough_for_groups(group_ids)}
    member_access = sources_with_member_access()
    if member_access:
        granted = {
            row["resource_id"] for row in resource_grants_repo().list_all(resource_type=ResourceType.MCP_SOURCE.value)
        }
        offered |= member_access & granted
    return offered


def _attention(*, stored: bool, has_secret: bool, can_act: bool, access_level: str | None) -> str | None:
    if stored and not can_act:
        return "no_longer_available"
    if stored and not has_secret:
        return "sign_in_again"
    if has_secret and access_level is None:
        return "setup_incomplete"
    return None


def _catalog_fields(
    src: dict[str, Any],
    status: dict[str, Any],
    *,
    access: dict[str, Any] | None,
    popularity: InstancePopularity,
    offered: bool,
) -> dict[str, Any]:
    from app.services.connection_popularity import source_catalog_entry, source_key
    from src.mcp_catalog import catalog_family, family_member_label, source_display_name

    entry = source_catalog_entry(src)
    slug = entry["slug"] if entry else None
    family = catalog_family(entry)
    can_do: list[str] = []
    cannot_do = ""
    example_question = ""
    access_level = access["level"] if access else None
    if access and entry and access["full"]:
        can_do = list(entry.get("can_do_read") or [])
        if access_level == "change":
            can_do += list(entry.get("can_do_write") or [])
        else:
            cannot_do = entry.get("cannot_do_read") or ""
        example_question = entry.get("example_question") or ""
    elif access:
        can_do = list(access["tools"])
    key = source_key(src)
    return {
        "display_name": source_display_name(src, entry),
        "summary": (entry.get("summary") or entry["description"]) if entry else "",
        "category": entry["category"] if entry else "Other",
        "catalog_slug": slug,
        "has_icon": bool(slug) and (_CATALOG_ICON_DIR / f"{slug}.svg").is_file(),
        "can_do": can_do,
        "cannot_do": cannot_do,
        "example_question": example_question,
        "access_level": access_level,
        "attention": _attention(
            stored=status["stored"],
            has_secret=status["has_secret"],
            can_act=status["can_act"],
            access_level=access_level,
        ),
        "family": family,
        "family_label": family_member_label(entry) if entry and family else None,
        "user_count": popularity.user_count(key),
        "popular": popularity.is_popular(key),
        "offered": offered,
    }


def connection_statuses(
    user: dict[str, Any],
    *,
    is_admin: bool = False,
    popularity: InstancePopularity | None = None,
    only: str | None = None,
) -> list[dict[str, Any]]:
    """The caller's per-user MCP sources with their connection state.

    Each entry: ``id``, ``name``, ``transport``, ``hint_html``, ``auth_kind``
    (``oauth`` | ``secret``), ``has_secret`` (usable right now), ``stored``
    (a credential exists), ``has_tools``, ``source_has_tools``, ``can_act``,
    ``updated_at``, ``expires_at``.
    """
    from app.api.mcp_passthrough import _visible_passthrough_tools
    from app.documentation import render_curated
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
    caller_access = _caller_access(user) if popularity is not None else {}
    offered_ids = _offered_source_ids() if popularity is not None and caller_is_admin else None
    sources: list[dict] = []
    from src.wallet.access_classify import without_purchased

    for src in without_purchased(mcp_sources_repo().list_all(enabled_only=True)):
        if (src.get("scope") or "shared").lower() != "per_user":
            continue
        if only is not None and src["id"] != only:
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
                "transport": src.get("transport"),
                "hint_html": render_curated(src.get("connect_hint")),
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
        if popularity is not None:
            sources[-1].update(
                _catalog_fields(
                    src,
                    sources[-1],
                    access=caller_access.get(src["id"]),
                    popularity=popularity,
                    offered=offered_ids is None or src["id"] in offered_ids,
                )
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
    from app.api.mcp_policy import reconnect_href

    return reconnect_href(source_id)


def library_connection_href(source_id: str) -> str:
    from urllib.parse import quote

    from app.instance_config import get_plugins_destination_enabled

    selected = quote(f"mcp_source:{source_id}", safe="")
    if get_plugins_destination_enabled():
        return f"/plugins?sel={selected}"
    return f"/library?view=connections&sel={selected}"
