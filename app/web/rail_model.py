from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from app.instance_config import (
    get_artifacts_apps_merged_enabled,
    get_connect_page_enabled,
    get_home_dashboard_enabled,
    get_instance_copyright,
    get_instance_logo_mark_svg,
    get_instance_logo_svg,
    get_instance_name,
    get_plugins_destination_enabled,
    get_privacy_policy_url,
    logo_markup_element,
)
from app.library_page import data_apps_nav_enabled
from app.web.admin_nav import ADMIN_NAV_DOCS, ADMIN_NAV_HOME, ADMIN_NAV_SECTIONS
from app.web.chrome_state import (
    admin_nav_attention,
    admin_nav_attention_hints,
    admin_nav_holder_entries,
    admin_nav_visible_sections,
    admin_setup_rail,
    journey_rail,
    with_waiting_decisions,
)
from app.web.look import look_next
from app.web.nav_availability import onboarding_enabled
from app.web.static_assets import static_url

CAPABILITIES: tuple[str, ...] = (
    "can_chat",
    "can_notifications",
    "can_agent_profiles",
    "can_people",
    "can_computers",
    "can_artifacts",
    "can_company_decisions",
    "can_wallet",
    "can_review_memory",
    "can_report_issue",
    "can_agnes_features",
    "can_news",
    "named_browse_destinations",
    "rail_library_bands",
    "knowledge_enabled",
    "brain_pages",
    "brain_autopilot",
    "can_workflows",
    "can_agent_conversations",
    "can_agent_topics",
    "can_chat_channels",
)


_IMG_SOURCE = re.compile(r"""\bsrc\s*=\s*["'](data:image/[^"']*)["']""", re.IGNORECASE)


def _logo_image_uri(markup: str | None) -> str | None:
    text = (markup or "").lstrip("\ufeff").strip()
    if not text:
        return None
    if text.lower().startswith("data:image/"):
        return text
    element = logo_markup_element(text)
    if element == "img":
        found = _IMG_SOURCE.search(text)
        return found.group(1) if found else None
    return "data:image/svg+xml;charset=utf-8," + quote(text) if element == "svg" else None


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
    waiting = with_waiting_decisions(ctx) if attention else ctx
    return {
        "home": {"label": ADMIN_NAV_HOME["label"], "href": ADMIN_NAV_HOME["href"]},
        "sections": [_section(s) for s in admin_nav_visible_sections(ctx)],
        "docs": [{"label": d["label"], "href": d["href"]} for d in ADMIN_NAV_DOCS],
        "attention": admin_nav_attention(waiting) if attention else {},
        "hints": admin_nav_attention_hints(waiting) if attention else {},
        "attention_pending": not attention,
    }


def _entry_matches(href: str) -> list[str]:
    for section in ADMIN_NAV_SECTIONS:
        for entry in section.get("tabs") or section.get("items") or []:
            if entry["href"] == href:
                return list(entry.get("match") or [])
    return [href]


def _holders(ctx: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "label": entry["label"],
            "href": entry["href"],
            "icon": entry["icon"],
            "match": _entry_matches(entry["href"]),
        }
        for entry in admin_nav_holder_entries(ctx)
    ]


def _memory_review(ctx: Mapping[str, Any]) -> dict[str, int] | None:
    review = ctx.get("memory_review_nav")
    return {"ready": int(review.get("ready") or 0)} if review else None


def _setup(admin: bool) -> dict[str, Any] | None:
    chain = admin_setup_rail() if admin else None
    if not isinstance(chain, Mapping) or not chain.get("remaining"):
        return None
    return {
        "done": int(chain.get("done") or 0),
        "remaining": int(chain["remaining"]),
        "steps": [
            {
                "label": str(step.get("label") or ""),
                "href": str(step.get("href") or "/admin"),
                "done": bool(step.get("done")),
                "failed": bool(step.get("failed")),
            }
            for step in chain.get("steps") or []
        ],
    }


def _journey(ctx: Mapping[str, Any], user: Mapping[str, Any]) -> dict[str, Any] | None:
    if not ctx.get("can_chat") or not onboarding_enabled():
        return None
    from app.services.journey import JOURNEY_STEP_KEYS

    journey = journey_rail(user.get("id"))
    done = int(journey["done"]) if isinstance(journey, Mapping) else None
    return {"steps": list(JOURNEY_STEP_KEYS), "done": done}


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
            "logo": _logo_image_uri(logo),
            "logo_mark": _logo_image_uri(get_instance_logo_mark_svg()) if logo else None,
            "orb": static_url("img/agnes-orb.webp"),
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
            "data_apps": data_apps_nav_enabled(),
            "onboarding": onboarding_enabled(),
            "connect_page": get_connect_page_enabled(),
            "home_dashboard": get_home_dashboard_enabled(ctx.get("request")),
            "plugins_destination": bool(get_plugins_destination_enabled()),
            "apps_in_artifacts": bool(get_artifacts_apps_merged_enabled()),
            "look_next": look_next(ctx.get("request")),
        },
        "memory_review": _memory_review(ctx),
        "holders": _holders(ctx),
        "footer": {
            "copyright": get_instance_copyright() or None,
            "privacy_url": get_privacy_policy_url() or None,
        },
        "bell": {
            "needs_you": int(bell.get("needs_you") or 0),
            "needs_you_new": bool(bell.get("needs_you_new")),
            "updates_unread": bool(bell.get("updates_unread")),
            "label": bell.get("label") or "Inbox",
        },
        "agent_attention": int(ctx.get("agent_attention_count") or 0),
        "setup": _setup(admin),
        "journey": _journey(ctx, user),
        "logout": "/auth/logout",
        "admin": _admin_model(ctx, attention=admin_attention) if admin else None,
    }
