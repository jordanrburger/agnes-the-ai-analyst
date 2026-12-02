from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

log = logging.getLogger(__name__)


class FeatureAvailability(StrEnum):
    ON = "on"
    OFF_ADMIN = "off_admin"
    OFF_OPERATOR = "off_operator"
    NOT_ON_THIS_INSTANCE = "not_on_this_instance"


@dataclass(frozen=True)
class CapabilityContext:
    request: Any
    user: dict | None


Resolver = Callable[[CapabilityContext], FeatureAvailability]


def _flag(on: bool, otherwise: FeatureAvailability) -> FeatureAvailability:
    return FeatureAvailability.ON if on else otherwise


def _postgres_active() -> bool:
    from src.repositories import use_pg

    return bool(use_pg())


def _switch(name: str) -> Resolver:
    def resolve(_ctx: CapabilityContext) -> FeatureAvailability:
        from app.switches import get_switch, switch_value

        otherwise = FeatureAvailability.OFF_ADMIN if get_switch(name).editable else FeatureAvailability.OFF_OPERATOR
        return _flag(bool(switch_value(name)), otherwise)

    return resolve


def _chat(ctx: CapabilityContext) -> FeatureAvailability:
    from app.web.chrome_state import compute_can_chat

    return _flag(bool(compute_can_chat(ctx.request, ctx.user)), FeatureAvailability.OFF_ADMIN)


def _chat_switch(name: str) -> Resolver:
    switch = _switch(name)

    def resolve(ctx: CapabilityContext) -> FeatureAvailability:
        if _chat(ctx) is not FeatureAvailability.ON:
            return FeatureAvailability.OFF_ADMIN
        return switch(ctx)

    return resolve


def _agent_profiles(_ctx: CapabilityContext) -> FeatureAvailability:
    from app.instance_config import get_agent_profiles_enabled

    return _flag(bool(get_agent_profiles_enabled()), FeatureAvailability.OFF_OPERATOR)


def _artifacts(_ctx: CapabilityContext) -> FeatureAvailability:
    from app.web.nav_availability import artifacts_enabled

    if not artifacts_enabled():
        return FeatureAvailability.OFF_OPERATOR
    return _flag(_postgres_active(), FeatureAvailability.NOT_ON_THIS_INSTANCE)


def _data_apps(_ctx: CapabilityContext) -> FeatureAvailability:
    from app.library_page import data_apps_nav_enabled

    return _flag(bool(data_apps_nav_enabled()), FeatureAvailability.OFF_OPERATOR)


def _chat_user_memory(_ctx: CapabilityContext) -> FeatureAvailability:
    from app.chat.user_memory import chat_user_memory_available

    if chat_user_memory_available():
        return FeatureAvailability.ON
    return FeatureAvailability.OFF_ADMIN if _postgres_active() else FeatureAvailability.NOT_ON_THIS_INSTANCE


def _postgres_switch(name: str) -> Resolver:
    switch = _switch(name)

    def resolve(ctx: CapabilityContext) -> FeatureAvailability:
        if not _postgres_active():
            return FeatureAvailability.NOT_ON_THIS_INSTANCE
        return switch(ctx)

    return resolve


def _voice_calls(ctx: CapabilityContext) -> FeatureAvailability:
    if not _postgres_active():
        return FeatureAvailability.NOT_ON_THIS_INSTANCE
    if _agent_profiles(ctx) is not FeatureAvailability.ON:
        return FeatureAvailability.OFF_OPERATOR
    return _switch("voice_calls")(ctx)


def _issue_reports(ctx: CapabilityContext) -> FeatureAvailability:
    if not _postgres_active():
        return FeatureAvailability.NOT_ON_THIS_INSTANCE
    return _switch("issue_reports")(ctx)


RESOLVERS: dict[str, Resolver] = {
    "chat": _chat,
    "chat_data_overview": _chat_switch("chat_data_overview"),
    "chat_user_memory": _chat_user_memory,
    "agent_profiles": _agent_profiles,
    "agent_inbound_triggers": _postgres_switch("agent_inbound_triggers"),
    "agent_run_cancel": _switch("agent_run_cancel"),
    "artifacts": _artifacts,
    "data_apps": _data_apps,
    "wallet": _postgres_switch("wallet"),
    "voice_calls": _voice_calls,
    "issue_reports": _issue_reports,
    "sharepoint": _switch("sharepoint"),
    "access_policies": _switch("access_policies"),
    "extraction_facts": _switch("extraction_facts"),
    "claude_http_mcp": _switch("claude_http_mcp"),
    "mcp_connector_ui": _switch("mcp_connector_ui"),
    "session_analysis": _switch("session_analysis"),
}
CAPABILITY_KEYS = frozenset(RESOLVERS)


def resolve_capability(key: str | None, ctx: CapabilityContext) -> FeatureAvailability | None:
    if key is None:
        return None
    resolver = RESOLVERS.get(key)
    if resolver is None:
        return None
    try:
        return resolver(ctx)
    except Exception:
        log.exception("agnes features: availability of %r could not be resolved", key)
        return None
