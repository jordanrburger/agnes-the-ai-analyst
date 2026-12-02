from __future__ import annotations

import dataclasses
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

logger = logging.getLogger(__name__)

PROVIDER = "main"
CHAT_PROVIDER_KEY = "chat.llm.provider"
SWITCH = "ai_settings_redesign"
CLAUDE_KINDS = ("anthropic", "vertex")

NOT_CLAUDE = "chat_main_provider_not_claude"
WORKLOAD_IDENTITY = "chat_main_provider_workload_identity"
DISPATCHER = "chat_main_provider_dispatcher"
NO_KEY = "chat_main_provider_no_key"
NO_PROJECT = "chat_main_provider_no_project"
SWITCH_OFF = "chat_main_provider_switch_off"
NO_CLAUDE = "chat_no_claude_provider"
NO_CLAUDE_FIX = (
    "Pick a model from a named provider, or give chat a Claude provider first: chat's own Anthropic key, "
    "or the main provider when it is Anthropic or Google Cloud (Vertex AI)."
)


@dataclass(frozen=True)
class ChatLlmRoute:
    provider: str
    follows_main: bool
    main_kind: str
    vertex_project_id: str
    vertex_region: str


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def main_kind(ai: Mapping[str, Any] | None) -> str:
    return _text(_mapping(ai).get("provider")).lower() or "anthropic"


def _main_vertex(ai: Mapping[str, Any]) -> tuple[str, str]:
    from connectors.llm.vertex_provider import resolve_vertex_settings

    block = _mapping(ai.get("vertex"))
    try:
        return resolve_vertex_settings(dict(block))
    except ValueError:
        return _text(block.get("project_id")), _text(block.get("region")).lower()


def chat_llm_route(llm: Mapping[str, Any] | None, ai: Mapping[str, Any] | None) -> ChatLlmRoute:
    llm = _mapping(llm)
    ai = _mapping(ai)
    provider = _text(llm.get("provider")).lower() or "anthropic"
    if provider != PROVIDER:
        vertex = _mapping(llm.get("vertex"))
        return ChatLlmRoute(
            provider=provider,
            follows_main=False,
            main_kind="",
            vertex_project_id=_text(vertex.get("project_id")),
            vertex_region=_text(vertex.get("region")).lower(),
        )
    kind = main_kind(ai)
    if kind == "vertex":
        project_id, region = _main_vertex(ai)
        return ChatLlmRoute("vertex", True, kind, project_id, region)
    return ChatLlmRoute("anthropic" if kind == "anthropic" else PROVIDER, True, kind, "", "")


def live_config(chat_config: Any) -> Any:
    if chat_config is None:
        return None
    from app.instance_config import get_value

    llm = _mapping(get_value("chat", "llm", default={}))
    route = chat_llm_route(llm, _mapping(get_value("ai", default={})))
    fields = {
        "llm_provider": route.provider,
        "llm_auth": _text(llm.get("auth")).lower() or "api_key",
        "follows_main": route.follows_main,
        "main_kind": route.main_kind,
        "vertex_project_id": route.vertex_project_id,
        "vertex_region": route.vertex_region,
    }
    if all(getattr(chat_config, name, None) == value for name, value in fields.items()):
        return chat_config
    if dataclasses.is_dataclass(chat_config) and not isinstance(chat_config, type):
        return dataclasses.replace(chat_config, **fields)
    return SimpleNamespace(**{**vars(chat_config), **fields})


def dispatcher_set() -> bool:
    return bool(os.environ.get("LLM_DISPATCHER_URL", "").strip())


def switch_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def refusal(kind: str, *, llm_auth: str, dispatcher: bool, switch: bool = True) -> str | None:
    if not switch:
        return SWITCH_OFF
    if kind not in CLAUDE_KINDS:
        return NOT_CLAUDE
    if (llm_auth or "api_key").strip().lower() == "workload_identity":
        return WORKLOAD_IDENTITY
    if dispatcher:
        return DISPATCHER
    return None


def kind_label(kind: str) -> str:
    from app.api.server_config_layout import FIELDS

    labels = FIELDS["ai.provider"].get("option_labels", {})
    return labels.get(kind, [kind or "Unknown"])[0]


def refusal_message(code: str, kind: str) -> str:
    if code == NOT_CLAUDE:
        return (
            f"The main provider is {kind_label(kind)}, which serves no Claude models, and chat needs Claude. "
            "Chat can follow the main provider only when it is Anthropic or Google Cloud (Vertex AI)."
        )
    if code == WORKLOAD_IDENTITY:
        return (
            "Chat signs in to Anthropic with workload identity, so it can't use the main provider's key. "
            "Ask whoever runs the server to change that first (chat.llm.auth)."
        )
    if code == DISPATCHER:
        return (
            "The server sends chat through an LLM dispatcher, which can't be combined with the main provider. "
            "Ask whoever runs the server to remove it first (LLM_DISPATCHER_URL)."
        )
    if code == NO_KEY:
        return "The main provider has no key yet. Add its key first."
    if code == NO_PROJECT:
        return "The main provider has no Google Cloud project yet. Set it first."
    if code == NO_CLAUDE:
        return f"Chat has no Claude provider, so it can't run a Claude model. {NO_CLAUDE_FIX}"
    if code == SWITCH_OFF:
        return (
            "Chat can use the main provider only while “Show AI providers as one list” is on "
            f"(the {SWITCH} switch). Turn it on under Advanced settings in the AI area, or give chat its own "
            "provider."
        )
    return code


START_REFUSED = "chat.start.refused"
START_ALLOWED = "chat.start.allowed"


def record_claude_gate(*, refused: bool) -> None:
    if not switch_on():
        return
    from src.audit_helpers import log_safe

    log_safe(
        action=START_REFUSED if refused else START_ALLOWED,
        resource="chat",
        params={"reason": NO_CLAUDE} if refused else None,
        result="denied" if refused else "success",
    )


def start_refused_without_claude() -> bool:
    from src.repositories import audit_repo

    try:
        rows = audit_repo().query_actions([START_REFUSED, START_ALLOWED], limit=1)
    except Exception:
        logger.exception("reading chat's last start decision failed")
        return False
    return bool(rows) and rows[0].get("action") == START_REFUSED


FEDERATION_ENV = ("ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID", "ANTHROPIC_SERVICE_ACCOUNT_ID")
IDENTITY_TOKEN_ENV = ("ANTHROPIC_IDENTITY_TOKEN", "ANTHROPIC_IDENTITY_TOKEN_FILE")


def federation_env_missing() -> list[str]:
    missing = [var for var in FEDERATION_ENV if not os.environ.get(var, "").strip()]
    if not any(os.environ.get(var, "").strip() for var in IDENTITY_TOKEN_ENV):
        missing.append("|".join(IDENTITY_TOKEN_ENV))
    return missing


def claude_credential(chat_config: object) -> bool:
    provider = str(getattr(chat_config, "llm_provider", "") or "anthropic")
    if provider in ("vertex", "gateway"):
        return True
    if getattr(chat_config, "follows_main", False):
        return provider == "anthropic" and bool(main_anthropic_key())
    if str(getattr(chat_config, "llm_auth", "") or "api_key") == "workload_identity":
        return not federation_env_missing()
    return bool(os.environ.get("ANTHROPIC_API_KEY", ""))


def main_anthropic_key() -> str:
    from app.instance_config import get_value
    from connectors.llm.factory import page_ai_key

    saved = page_ai_key()
    if saved:
        return saved
    for leaf in ("api_key", "anthropic_api_key"):
        value = get_value("ai", leaf, default="")
        if isinstance(value, str) and value.strip() and not value.strip().startswith("${"):
            return value.strip()
    return ""
