from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from yaml import YAMLError

ANTHROPIC_WIRE = "anthropic"
OPENAI_COMPLETIONS_WIRE = "openai_completions"
OPENAI_RESPONSES_WIRE = "openai_responses"


@dataclass(frozen=True)
class CopilotModelPolicy:
    model: str
    reasoning_effort: str | None
    wire: str = ANTHROPIC_WIRE

    def as_dict(self) -> dict[str, str | None]:
        policy: dict[str, str | None] = {"model": self.model, "reasoning_effort": self.reasoning_effort}
        if self.wire != ANTHROPIC_WIRE:
            policy["copilot_wire"] = self.wire
        return policy


DEFAULT_POLICIES = {
    "conversation": CopilotModelPolicy("claude-sonnet-5-5", "low"),
    "work": CopilotModelPolicy("claude-opus-5-5", "high"),
}
SUPPORTED_MODELS = frozenset({"claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"})
SUPPORTED_EFFORTS = frozenset({"low", "medium", "high", "max"})
FAST_CONVERSATION_PROTOCOL_VERSION = 4
FAST_CONVERSATION_SCOPE = "copilot_fast_model"
FAST_CONVERSATION_MODEL_POLICY = CopilotModelPolicy("claude-haiku-5-5", "low")


def purpose_for(surface: Any) -> str:
    return "work" if getattr(surface, "value", surface) == "api" else "conversation"


def selected_copilot(config: Any = None) -> bool:
    if config is None:
        from app.chat.manager import get_current_chat_manager

        manager = get_current_chat_manager()
        if manager is not None:
            config = getattr(manager, "config", None)
        else:
            from app.chat.config import load_chat_config
            from app.secrets import _state_dir

            try:
                config = load_chat_config(_state_dir() / "instance.yaml")
            except (OSError, ValueError, TypeError, AttributeError, YAMLError):
                return False
    return getattr(config, "provider", None) == "docker" and getattr(config, "harness", None) == "copilot"


def copilot_enabled(config: Any = None) -> bool:
    from app.switches import switch_value
    from src.repositories import use_pg

    return bool(
        selected_copilot(config)
        and use_pg()
        and switch_value("copilot_conversations")
        and switch_value("chat_durable_turns")
        and switch_value("agent_job_durable_runs")
        and switch_value("agent_run_cancel")
    )


def fast_conversation_allowed(
    session: Any, agent: dict | None = None, caller_user_id: str | None = None, *, config: Any = None
) -> bool:
    return _private_conversation(session, agent, caller_user_id, config=config, fast=True)


def background_parent_allowed(
    session: Any, agent: dict | None = None, caller_user_id: str | None = None, *, config: Any = None
) -> bool:
    return _private_conversation(session, agent, caller_user_id, config=config, fast=False)


def _private_conversation(
    session: Any, agent: dict | None, caller_user_id: str | None, *, config: Any, fast: bool
) -> bool:
    from app.auth.access import has_resource_access
    from app.auth.run_identity import agent_run_block
    from app.chat.copilot_choice import chosen_model
    from app.chat.copilot_providers import default_model
    from app.resource_types import ResourceType
    from src.repositories import agents_repo, use_pg, users_repo
    from src.source_access.session_audience import may_read_repository

    if (
        session is None
        or not use_pg()
        or not copilot_enabled(config)
        or getattr(session.surface, "value", session.surface) != "web"
        or session.archived
        or session.is_co_session
        or getattr(session, "agent_thread", None) not in (None, "main", "topic")
        or getattr(session, "thread_closed_at", None) is not None
        or getattr(session, "profile", None) is not None
        or getattr(session, "profile_context", None) is not None
        or getattr(session, "channel_thread_id", None) is not None
        or getattr(session, "delegated_from", None) is not None
        or getattr(session, "delegation_depth", None) not in (0, None)
        or getattr(session, "origin", None) not in (None, "session")
        or not session.agent_id
        or (fast and chosen_model(session, config) is not None)
    ):
        return False
    agent = agent if agent is not None else agents_repo().get_by_id(session.agent_id, include_managed=True)
    user = users_repo().get_by_email_ci(session.user_email)
    pinned = agent.get("model") if agent else None
    return bool(
        user
        and user.get("active")
        and agent
        and agent.get("id") == session.agent_id
        and (
            pinned in SUPPORTED_MODELS
            if pinned and not fast
            else not pinned and default_model(session.surface) is None and claude_tiers(config)
        )
        and agent.get("deleted_at") is None
        and agent.get("owner_user_id") == user["id"]
        and (caller_user_id is None or caller_user_id == user["id"])
        and agent_run_block(agent, user["id"]) is None
        and has_resource_access(user, ResourceType.CHAT, "chat")
        and may_read_repository(session.id, user["id"])
    )


def fast_conversation_fresh(session: Any, repo: Any) -> bool:
    from src.repositories import chat_turns_repo

    if session.sandbox_id is not None or session.runner_pid is not None or session.message_count > 1:
        return False
    messages = repo.list_messages(session.id, limit=2)
    if not messages:
        return True
    if len(messages) != 1 or messages[0].role != "user" or not messages[0].turn_id:
        return False
    turn = chat_turns_repo().get_turn(session.id, messages[0].turn_id)
    return bool(
        turn
        and turn.get("seq") == 1
        and turn.get("exec_state") in {"pending", "reserved"}
        and turn.get("admission_payload") is not None
        and turn.get("outcome") is None
        and turn.get("stop_requested_at") is None
        and turn.get("assistant_message_id") is None
    )


def select_model_policy(
    settings: Mapping[str, Any],
    *,
    purpose: str,
    pinned_model: str | None = None,
    provider_models: Mapping[str, Any] | None = None,
) -> CopilotModelPolicy:
    if purpose not in DEFAULT_POLICIES:
        raise ValueError("Unsupported Copilot model purpose")
    default = DEFAULT_POLICIES[purpose]
    configured = settings.get(purpose, {})
    if not isinstance(configured, Mapping):
        raise TypeError("Copilot model policy must be an object")
    model = configured.get("model", default.model)
    effort = configured.get("reasoning_effort", default.reasoning_effort)
    if pinned_model:
        model = pinned_model.strip()
        effort = "high" if model == "claude-opus-5-5" else "low"
    served = provider_models.get(model) if provider_models and isinstance(model, str) else None
    if served is not None:
        return CopilotModelPolicy(model, served.reasoning_effort, served.wire)
    if not isinstance(model, str) or model not in SUPPORTED_MODELS:
        raise ValueError(
            "Unsupported Copilot model; use an enabled Claude 5.5 model or a model a named provider serves to chat"
        )
    if not isinstance(effort, str) or effort not in SUPPORTED_EFFORTS:
        raise ValueError("Unsupported Copilot reasoning effort")
    return CopilotModelPolicy(model, effort)


def current_model_policy(
    *,
    purpose: str,
    pinned_model: str | None = None,
    config: Any = None,
    provider_models: Mapping[str, Any] | None = None,
) -> CopilotModelPolicy:
    from app.instance_config import get_value

    if not copilot_enabled(config):
        raise ValueError("Copilot chat engine requires its rollout and the Docker Copilot configuration")
    settings = get_value("chat", "copilot", default={})
    if not isinstance(settings, Mapping):
        raise TypeError("Copilot configuration must be an object")
    if provider_models is None:
        from app.chat.copilot_providers import current_models

        provider_models = current_models()
    return select_model_policy(settings, purpose=purpose, pinned_model=pinned_model, provider_models=provider_models)


@dataclass(frozen=True)
class CopilotRoutingPolicy:
    tiers: dict[str, CopilotModelPolicy]
    max_changes: int

    @property
    def wire(self) -> str:
        return self.tiers["light"].wire


ROUTING_REASONS = frozenset({"routine", "analysis", "reasoning", "verification", "recovery"})
ROUTING_DEFAULTS = {
    "light": CopilotModelPolicy("claude-haiku-5-5", "low"),
    "standard": CopilotModelPolicy("claude-sonnet-5-5", "medium"),
    "heavy": CopilotModelPolicy("claude-opus-5-5", "high"),
}


def select_routing_policy(
    settings: Mapping[str, Any], provider_models: Mapping[str, Any] | None = None
) -> CopilotRoutingPolicy:
    from app.chat.copilot_providers import PROVIDER_EFFORTS

    if not isinstance(settings, Mapping):
        raise TypeError("Copilot routing policy must be an object")
    maximum = settings.get("max_changes", 8)
    if isinstance(maximum, bool) or not isinstance(maximum, int) or not 1 <= maximum <= 32:
        raise ValueError("Copilot routing max_changes must be between 1 and 32")
    tiers = {}
    for tier, default in ROUTING_DEFAULTS.items():
        configured = settings.get(tier, {})
        if not isinstance(configured, Mapping):
            raise TypeError("Copilot routing tier must be an object")
        model = configured.get("model", default.model)
        served = provider_models.get(model) if provider_models and isinstance(model, str) else None
        if served is not None:
            effort = configured.get("reasoning_effort", served.reasoning_effort)
            if effort is not None and (not isinstance(effort, str) or effort not in PROVIDER_EFFORTS):
                raise ValueError("Unsupported Copilot routing effort for a named provider's model")
            tiers[tier] = CopilotModelPolicy(model, effort, served.wire)
            continue
        effort = configured.get("reasoning_effort", default.reasoning_effort)
        if not isinstance(model, str) or model not in SUPPORTED_MODELS:
            raise ValueError(
                "Unsupported Copilot routing model; use an enabled Claude 5.5 model or a model a named provider "
                "serves to chat"
            )
        if not isinstance(effort, str) or effort not in SUPPORTED_EFFORTS:
            raise ValueError("Unsupported Copilot routing effort")
        tiers[tier] = CopilotModelPolicy(model, effort)
    if len({policy.wire for policy in tiers.values()}) > 1:
        raise ValueError(
            "Copilot routing tiers must all be Claude models or all be named providers' models that speak one wire"
        )
    return CopilotRoutingPolicy(tiers, maximum)


def current_routing_policy(
    config: Any = None, provider_models: Mapping[str, Any] | None = None
) -> CopilotRoutingPolicy | None:
    from app.instance_config import get_value

    if not copilot_enabled(config):
        return None
    settings = get_value("chat", "copilot", default={})
    if not isinstance(settings, Mapping):
        raise TypeError("Copilot configuration must be an object")
    if provider_models is None:
        from app.chat.copilot_providers import current_models

        provider_models = current_models()
    return select_routing_policy(settings.get("routing", {}), provider_models)


def claude_tiers(config: Any = None) -> bool:
    try:
        policy = current_routing_policy(config)
    except (TypeError, ValueError):
        return False
    return policy is not None and policy.wire == ANTHROPIC_WIRE
