from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

from app.api.server_config_layout import FIELDS

ProviderRole = Literal["main", "named", "chat"]
KeyState = Literal["stored", "missing", "not_needed", "unknown"]
UseKind = Literal["own_calls", "tier", "route", "cascade", "fallback", "chat", "chat_model"]

KIND_LABELS: dict[str, str] = {
    **{kind: labels[0] for kind, labels in FIELDS["ai.provider"].get("option_labels", {}).items()},
    "gateway": "Your LLM gateway",
}

_KEYLESS_KINDS = frozenset({"vertex"})
_CHAT_MODEL_SETTINGS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("conversation",), "Chat conversations"),
    (("work",), "Chat background work"),
    (("routing", "light"), "Chat light tier"),
    (("routing", "standard"), "Chat standard tier"),
    (("routing", "heavy"), "Chat heavy tier"),
)


class AiProviderUse(BaseModel):
    kind: UseKind
    label: str
    setting: str | None = None


class AiProviderRow(BaseModel):
    id: str
    role: ProviderRole
    name: str | None = None
    kind: str
    kind_label: str
    models: list[str]
    key: KeyState
    uses: list[AiProviderUse]


@dataclass(frozen=True)
class ProviderSignals:
    routing: bool
    copilot_models: bool
    chat_on: bool
    chat_copilot: bool
    main_key: bool
    chat_key: bool
    chat_keyless: bool
    named_keys: Mapping[str, bool | None] = field(default_factory=dict)


def _section(config: Mapping[str, Any], name: str) -> dict[str, Any]:
    value = config.get(name)
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _kind_label(kind: str) -> str:
    return KIND_LABELS.get(kind, kind or "Unknown")


def read_signals(config: Mapping[str, Any], *, main_key: bool, chat_key: bool, chat_on: bool) -> ProviderSignals:
    from app.chat import copilot_providers
    from app.chat.config import _resolve_chat_provider
    from connectors.llm.providers import named_providers, provider_status
    from connectors.llm.routing import routing_enabled

    routing = routing_enabled()
    chat = _section(config, "chat")
    llm = _section(chat, "llm")
    chat_kind = _text(llm.get("provider")).lower() or "anthropic"
    chat_auth = _text(llm.get("auth")).lower() or "api_key"
    named_keys: dict[str, bool | None] = {}
    if routing:
        for name, provider in named_providers(_section(config, "ai")).items():
            named_keys[name] = provider_status(provider)["key_set"]
    return ProviderSignals(
        routing=routing,
        copilot_models=copilot_providers.enabled(),
        chat_on=chat_on,
        chat_copilot=_resolve_chat_provider(chat) == "docker" and _text(chat.get("harness")) == "copilot",
        main_key=main_key,
        chat_key=chat_key,
        chat_keyless=chat_kind == "vertex" or (chat_kind != "gateway" and chat_auth == "workload_identity"),
        named_keys=named_keys,
    )


def ai_provider_rows(config: Mapping[str, Any], signals: ProviderSignals) -> list[AiProviderRow]:
    from app.chat.copilot_providers import provider_models
    from connectors.llm.providers import named_providers
    from connectors.llm.routing import TIERS, fallback_targets, resolve_target

    ai = _section(config, "ai")
    main_kind = _text(ai.get("provider")).lower() or "anthropic"
    main_model = _text(ai.get("model"))
    named = sorted(named_providers(ai).values(), key=lambda p: p.name) if signals.routing else []
    owner = {model: provider.name for provider in named for model in provider.models}

    main = AiProviderRow(
        id="main",
        role="main",
        kind=main_kind,
        kind_label=_kind_label(main_kind),
        models=[main_model] if main_model else [],
        key="not_needed" if main_kind in _KEYLESS_KINDS else ("stored" if signals.main_key else "missing"),
        uses=[AiProviderUse(kind="own_calls", label="Agnes's own AI calls")],
    )
    rows: dict[str, AiProviderRow] = {"main": main}
    for provider in named:
        known = signals.named_keys.get(provider.name)
        rows[f"named:{provider.name}"] = AiProviderRow(
            id=f"named:{provider.name}",
            role="named",
            name=provider.name,
            kind=provider.kind,
            kind_label=_kind_label(provider.kind),
            models=list(provider.models),
            key="not_needed"
            if provider.kind in _KEYLESS_KINDS
            else ("unknown" if known is None else ("stored" if known else "missing")),
            uses=[],
        )

    def row_for(model: str) -> AiProviderRow:
        name = owner.get(model)
        return rows[f"named:{name}"] if name else main

    def add_use(row: AiProviderRow, use: AiProviderUse) -> None:
        if not any(u.kind == use.kind and u.label == use.label for u in row.uses):
            row.uses.append(use)

    if signals.routing:
        tiers = _section(ai, "tiers")
        for tier in TIERS:
            model = _text(tiers.get(tier))
            if model:
                add_use(row_for(model), AiProviderUse(kind="tier", label=f"Model tier: {tier}", setting="ai.tiers"))
        for key, target in sorted(_section(ai, "routes").items(), key=lambda item: str(item[0])):
            text = _text(target)
            if not text:
                continue
            add_use(
                row_for(resolve_target(text, ai)),
                AiProviderUse(kind="route", label=f"Model route: {key}", setting="ai.routes"),
            )
        for key, target in sorted(_section(ai, "cascades").items(), key=lambda item: str(item[0])):
            text = _text(target)
            if text:
                add_use(
                    row_for(resolve_target(text, ai)),
                    AiProviderUse(kind="cascade", label=f"Model cascade: {key}", setting="ai.cascades"),
                )
        for key, target in sorted(_section(ai, "fallbacks").items(), key=lambda item: str(item[0])):
            for text in fallback_targets(target):
                add_use(
                    row_for(resolve_target(text, ai)),
                    AiProviderUse(kind="fallback", label=f"Model fallback: {key}", setting="ai.fallbacks"),
                )

    if signals.chat_on:
        chat_kind = _text((_section(_section(config, "chat"), "llm")).get("provider")).lower() or "anthropic"
        chat_row = AiProviderRow(
            id="chat",
            role="chat",
            kind=chat_kind,
            kind_label=_kind_label(chat_kind),
            models=[],
            key="not_needed" if signals.chat_keyless else ("stored" if signals.chat_key else "missing"),
            uses=[AiProviderUse(kind="chat", label="Chat's Claude calls")],
        )
        if signals.chat_copilot:
            served = provider_models(dict(ai)) if signals.routing else {}
            copilot = _section(_section(config, "chat"), "copilot")
            for path, label in _CHAT_MODEL_SETTINGS:
                node: Any = copilot
                for part in path:
                    node = node.get(part) if isinstance(node, dict) else None
                model = _text(node.get("model")) if isinstance(node, dict) else ""
                if not model:
                    continue
                setting = "chat.copilot." + ".".join(path) + ".model"
                use = AiProviderUse(kind="chat_model", label=label, setting=setting)
                if model in served:
                    add_use(rows[f"named:{served[model].provider}"], use)
                else:
                    if model not in chat_row.models:
                        chat_row.models.append(model)
                    add_use(chat_row, use)
        rows["chat"] = chat_row
    return list(rows.values())
