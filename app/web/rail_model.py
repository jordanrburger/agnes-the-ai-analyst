from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from app.instance_config import get_instance_logo_mark_svg, get_instance_logo_svg, get_instance_name
from app.switches import switch_value
from app.web.admin_nav import ADMIN_NAV_DOCS, ADMIN_NAV_HOME, visible_sections
from app.web.router import (
    _admin_nav_attention,
    _admin_nav_attention_hints,
    _data_apps_nav_enabled,
    _onboarding_enabled,
    _static_url,
)

CAPABILITIES: tuple[str, ...] = (
    "can_chat",
    "can_notifications",
    "can_agent_profiles",
    "can_artifacts",
    "can_company_decisions",
    "can_wallet",
    "can_review_memory",
    "can_report_issue",
    "can_agnes_features",
    "can_news",
    "named_browse_destinations",
    "rail_library_bands",
)


def client_navigation_enabled() -> bool:
    return bool(switch_value("spa_client_navigation"))


def _svg_data_uri(svg: str | None) -> str | None:
    return "data:image/svg+xml;charset=utf-8," + quote(svg) if svg else None


def _entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "label": entry["label"],
        "href": entry["href"],
        "match": list(entry.get("match") or []),
        "gloss": entry.get("gloss"),
    }


def _section(section: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "key": section["key"],
        "label": section["label"],
        "icon": section.get("icon") or "",
        "href": section.get("href"),
        "divider_before": section.get("divider_before"),
        "match": list(section.get("match") or []),
        "tabs": [_entry(e) for e in section.get("tabs") or []],
        "items": [_entry(e) for e in section.get("items") or []],
    }


def _admin_model(ctx: Mapping[str, Any], *, attention: bool) -> dict[str, Any]:
    return {
        "home": {"label": ADMIN_NAV_HOME["label"], "href": ADMIN_NAV_HOME["href"]},
        "sections": [_section(s) for s in visible_sections(lambda flag: bool(ctx.get(flag)))],
        "docs": [{"label": d["label"], "href": d["href"]} for d in ADMIN_NAV_DOCS],
        "attention": _admin_nav_attention(ctx) if attention else {},
        "hints": _admin_nav_attention_hints(ctx) if attention else {},
    }


def rail_model(ctx: Mapping[str, Any], *, admin_attention: bool) -> dict[str, Any]:
    user = (ctx.get("session") or {}).get("user") or {}
    admin = bool(user.get("is_admin")) and "member" not in (ctx.get("dev_preview_on") or [])
    bell = ctx.get("notifications_bell") or {}
    instance = get_instance_name() or ""
    logo = get_instance_logo_svg()
    return {
        "home": ctx.get("home_route") or "/dashboard",
        "style": ctx.get("nav_style") or "rail",
        "brand": {
            "name": ctx.get("instance_brand") or instance or "Agnes",
            "short": ctx.get("instance_brand_short") or "Agnes",
            "instance": instance,
            "logo": _svg_data_uri(logo),
            "logo_mark": _svg_data_uri(get_instance_logo_mark_svg()) if logo else None,
            "orb": _static_url("img/agnes-orb.webp"),
        },
        "user": {
            "name": user.get("name") or "",
            "email": user.get("email") or "",
            "picture": user.get("picture") or None,
            "admin": admin,
            "admin_paused": not admin and bool(user.get("is_admin_paused")),
        },
        "can": {
            **{key: bool(ctx.get(key)) for key in CAPABILITIES},
            "data_apps": _data_apps_nav_enabled(),
            "onboarding": _onboarding_enabled(),
        },
        "bell": {
            "needs_you": int(bell.get("needs_you") or 0),
            "needs_you_new": bool(bell.get("needs_you_new")),
            "updates_unread": bool(bell.get("updates_unread")),
            "label": bell.get("label") or "Inbox",
        },
        "agent_attention": int(ctx.get("agent_attention_count") or 0),
        "logout": "/auth/logout",
        "admin": _admin_model(ctx, attention=admin_attention) if admin else None,
    }
