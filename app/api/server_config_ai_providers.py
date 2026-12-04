from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from pydantic import BaseModel

from app.api.server_config_layout import FIELDS
from app.instance_config import get_instance_brand_short

ProviderRole = Literal["main", "named", "chat"]
KeyState = Literal["stored", "missing", "not_needed", "unknown"]
UseKind = Literal["own_calls", "tier", "route", "cascade", "fallback", "chat", "chat_model", "search"]
ChatEngine = Literal["claude-code", "copilot"]
ModelBlock = Literal["providers_off", "runtime_off", "listed_twice", "provider_kind", "chat_no_claude_provider"]
ChatMainBlock = Literal[
    "chat_main_provider_not_claude",
    "chat_main_provider_workload_identity",
    "chat_main_provider_dispatcher",
    "chat_main_provider_no_key",
    "chat_main_provider_no_project",
]

KIND_LABELS: dict[str, str] = {
    **{kind: labels[0] for kind, labels in FIELDS["ai.provider"].get("option_labels", {}).items()},
    "gateway": "Your LLM gateway",
}

_KEYLESS_KINDS = frozenset({"vertex"})
_ROUTING_LABEL = FIELDS["features.llm_model_routing_enabled"]["label"]
_RUNTIME_LABEL = FIELDS["features.inprocess_llm_runtime_enabled"]["label"]
_CHAT_MODEL_SETTINGS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("conversation",), "Model for chat"),
    (("work",), "Model for agent runs"),
    (("routing", "light"), "Automatic: simple messages"),
    (("routing", "standard"), "Automatic: harder work"),
    (("routing", "heavy"), "Automatic: hardest work"),
)

CHAT_MODEL_LABELS: dict[str, str] = {
    "chat.copilot." + ".".join(path) + ".model": label for path, label in _CHAT_MODEL_SETTINGS
}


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
    formats: list[Literal["openai", "anthropic"]] = []


class ChatModelOption(BaseModel):
    id: str
    claude: bool
    provider: str
    provider_label: str
    blocked: ModelBlock | None = None
    unavailable: str | None = None
    choice_available: bool = False


class ChatModels(BaseModel):
    engine: ChatEngine
    sets_models: bool
    options: list[ChatModelOption]
    automatic_unavailable: str | None = None


class ChatMain(BaseModel):
    following: bool
    main_label: str
    own_key_stored: bool = False
    blocked: ChatMainBlock | None = None
    reason: str | None = None


@dataclass(frozen=True)
class ChatTarget:
    provider_label: str | None
    model: str | None
    runnable: bool


@dataclass(frozen=True)
class ProviderSignals:
    routing: bool
    chat_on: bool
    main_key: bool
    chat_key: bool
    chat_keyless: bool
    engine: ChatEngine = "claude-code"
    runtime: bool = False
    named_keys: Mapping[str, bool | None] = field(default_factory=dict)
    chat_follows_main: bool = False
    claude: bool = True
    claude_needed: bool = True
    chat_gateway_provider: str = ""
    search_providers: Mapping[str, list[str]] = field(default_factory=dict)

    def lists(self, name: str) -> bool:
        return self.routing or name == self.chat_gateway_provider or name in self.search_providers

    @property
    def copilot_models(self) -> bool:
        return self.routing

    @property
    def chat_copilot(self) -> bool:
        return self.engine == "copilot"


def _section(config: Mapping[str, Any], name: str) -> dict[str, Any]:
    value = config.get(name)
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _kind_label(kind: str) -> str:
    return KIND_LABELS.get(kind, kind or "Unknown")


def _main_kind(config: Mapping[str, Any]) -> str:
    return _text(_section(config, "ai").get("provider")).lower() or "anthropic"


def _follows_main(config: Mapping[str, Any]) -> bool:
    from app.chat.llm_main import PROVIDER

    return _text(_section(_section(config, "chat"), "llm").get("provider")).lower() == PROVIDER


def _chat_kind(config: Mapping[str, Any]) -> str:
    if _follows_main(config):
        return _main_kind(config)
    return _text(_section(_section(config, "chat"), "llm").get("provider")).lower() or "anthropic"


def chat_engine(chat: Mapping[str, Any]) -> ChatEngine:
    from app.chat.config import _resolve_chat_harness

    return "copilot" if _resolve_chat_harness(chat) == "copilot" else "claude-code"


def read_signals(
    config: Mapping[str, Any],
    *,
    main_key: bool,
    chat_key: bool,
    chat_on: bool,
    claude: bool = True,
    claude_needed: bool = True,
) -> ProviderSignals:
    from connectors.llm.providers import named_providers, provider_status
    from connectors.llm.routing import routing_enabled
    from connectors.llm.runtime import runtime_enabled
    from src.artifacts.search_models import provider_parts

    routing = routing_enabled()
    chat = _section(config, "chat")
    llm = _section(chat, "llm")
    chat_kind = _text(llm.get("provider")).lower() or "anthropic"
    chat_auth = _text(llm.get("auth")).lower() or "api_key"
    named_keys: dict[str, bool | None] = {}
    gateway_provider = ""
    if chat_kind == "gateway":
        from app.chat.llm_gateway import configured_provider, named_gateway_url

        wanted = configured_provider(llm)
        if wanted and named_gateway_url(wanted, _section(config, "ai")):
            gateway_provider = wanted
    search = provider_parts(_section(config, "search"))
    for name, provider in named_providers(_section(config, "ai")).items():
        if routing or name == gateway_provider or name in search:
            named_keys[name] = provider_status(provider)["key_set"]
    return ProviderSignals(
        routing=routing,
        chat_on=chat_on,
        engine=chat_engine(chat),
        runtime=runtime_enabled(),
        main_key=main_key,
        chat_key=chat_key,
        chat_keyless=chat_kind == "vertex" or (chat_kind != "gateway" and chat_auth == "workload_identity"),
        named_keys=named_keys,
        chat_follows_main=_follows_main(config),
        claude=claude,
        claude_needed=claude_needed,
        chat_gateway_provider=gateway_provider,
        search_providers=search,
    )


def _formats(provider: Any) -> list[Literal["openai", "anthropic"]]:
    if provider.kind != "openai_compat":
        return []
    from app.chat.llm_gateway import ANTHROPIC_URL_KEY

    return ["openai", "anthropic"] if _text(provider.settings.get(ANTHROPIC_URL_KEY)) else ["openai"]


def ai_provider_rows(config: Mapping[str, Any], signals: ProviderSignals) -> list[AiProviderRow]:
    from app.chat.copilot_providers import provider_models
    from connectors.llm.providers import named_providers
    from connectors.llm.routing import TIERS, fallback_targets, resolve_target

    ai = _section(config, "ai")
    main_kind = _text(ai.get("provider")).lower() or "anthropic"
    main_model = _text(ai.get("model"))
    named = sorted(
        (provider for provider in named_providers(ai).values() if signals.lists(provider.name)),
        key=lambda p: p.name,
    )
    owner = {model: provider.name for provider in named for model in provider.models}

    main = AiProviderRow(
        id="main",
        role="main",
        kind=main_kind,
        kind_label=_kind_label(main_kind),
        models=[main_model] if main_model else [],
        key="not_needed" if main_kind in _KEYLESS_KINDS else ("stored" if signals.main_key else "missing"),
        uses=[AiProviderUse(kind="own_calls", label=f"{get_instance_brand_short()}'s own AI calls")],
    )
    rows: dict[str, AiProviderRow] = {"main": main}
    for provider in named:
        known = signals.named_keys.get(provider.name)
        formats = _formats(provider)
        optional = not provider.models and "anthropic" not in formats
        keyless = provider.kind in _KEYLESS_KINDS or (optional and known is False)
        rows[f"named:{provider.name}"] = AiProviderRow(
            id=f"named:{provider.name}",
            role="named",
            name=provider.name,
            kind=provider.kind,
            kind_label=_kind_label(provider.kind),
            models=list(provider.models),
            key="not_needed" if keyless else ("unknown" if known is None else ("stored" if known else "missing")),
            uses=[],
            formats=formats,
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

    for name, parts in sorted(signals.search_providers.items()):
        row = rows.get(f"named:{name}")
        for part in parts if row else ():
            setting = f"search.{part}.provider"
            add_use(row, AiProviderUse(kind="search", label=FIELDS[setting]["label"], setting=setting))

    if signals.chat_on:
        chat_kind = _chat_kind(config)
        chat_use = AiProviderUse(kind="chat", label="Chat's Claude calls")
        claude_free = not signals.claude and not signals.claude_needed
        if signals.chat_follows_main:
            chat_row = main
            if not claude_free:
                add_use(main, chat_use)
        elif f"named:{signals.chat_gateway_provider}" in rows:
            chat_row = rows[f"named:{signals.chat_gateway_provider}"]
            add_use(chat_row, chat_use)
        else:
            chat_row = AiProviderRow(
                id="chat",
                role="chat",
                kind=chat_kind,
                kind_label=_kind_label(chat_kind),
                models=[],
                key="not_needed"
                if signals.chat_keyless or not (signals.chat_key or signals.claude_needed)
                else ("stored" if signals.chat_key else "missing"),
                uses=[] if claude_free else [chat_use],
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
                elif not claude_free:
                    if model not in chat_row.models:
                        chat_row.models.append(model)
                    add_use(chat_row, use)
        if chat_row.role == "chat" and not claude_free:
            rows["chat"] = chat_row
    return list(rows.values())


def chat_main(config: Mapping[str, Any], signals: ProviderSignals) -> ChatMain:
    from app.chat.llm_main import NO_KEY, NO_PROJECT, dispatcher_set, refusal, refusal_message

    kind = _main_kind(config)
    llm = _section(_section(config, "chat"), "llm")
    code = refusal(kind, llm_auth=_text(llm.get("auth")).lower() or "api_key", dispatcher=dispatcher_set())
    if code is None and kind == "anthropic" and not signals.main_key:
        code = NO_KEY
    if code is None and kind == "vertex" and not _main_project(config):
        code = NO_PROJECT
    return ChatMain(
        following=signals.chat_follows_main,
        main_label=_kind_label(kind),
        own_key_stored=signals.chat_key,
        blocked=cast(ChatMainBlock | None, code),
        reason=refusal_message(code, kind) if code else None,
    )


def _main_project(config: Mapping[str, Any]) -> str:
    from app.chat.llm_main import chat_llm_route

    return chat_llm_route({"provider": "main"}, _section(config, "ai")).vertex_project_id


def _quoted(labels: list[str]) -> str:
    quoted = [f"\u201c{label}\u201d" for label in labels]
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " and " + quoted[-1]


def _block_reason(block: str | None, signals: ProviderSignals) -> str | None:
    if block == "providers_off":
        return f"Turn on {_quoted([_ROUTING_LABEL])} under Advanced settings first."
    if block == "runtime_off":
        return f"Turn on {_quoted([_RUNTIME_LABEL])} under Advanced settings first."
    return None


def _no_claude() -> tuple[ModelBlock, str]:
    from app.chat.llm_main import NO_CLAUDE, refusal_message

    return cast(ModelBlock, NO_CLAUDE), refusal_message(NO_CLAUDE, "")


def claude_model_refusal(model: str | None) -> str | None:
    from app.chat.copilot_policy import SUPPORTED_MODELS
    from app.chat.llm_main import switch_on
    from app.instance_config import load_instance_config

    pinned = (model or "").strip()
    if not pinned or pinned not in SUPPORTED_MODELS or not switch_on():
        return None
    from app.api.server_config_overview import _chat_enabled, _claude_credential

    merged = load_instance_config()
    enabled, cfg = _chat_enabled(merged)
    if not enabled or chat_engine(_section(merged, "chat")) != "copilot" or _claude_credential(cfg):
        return None
    return _no_claude()[1]


def chat_models(config: Mapping[str, Any], signals: ProviderSignals) -> ChatModels:
    from app.chat.copilot_policy import CLAUDE_MODELS
    from app.chat.copilot_providers import WIRE_BY_KIND, chat_model_block, provider_choices, provider_models
    from connectors.llm.providers import named_providers

    if not signals.chat_copilot:
        return ChatModels(engine=signals.engine, sets_models=False, options=[])
    chat_label = _kind_label(_chat_kind(config))
    claude = list(CLAUDE_MODELS)
    no_claude = None if signals.claude else _no_claude()
    options = [
        ChatModelOption(
            id=model,
            claude=True,
            provider="chat",
            provider_label=chat_label,
            blocked=no_claude[0] if no_claude else None,
            unavailable=no_claude[1] if no_claude else None,
        )
        for model in claude
    ]
    ai = _section(config, "ai")
    providers = sorted(named_providers(dict(ai)).values(), key=lambda p: p.name)
    served = provider_models(dict(ai))
    listed = Counter(model for provider in providers for model in provider.models)
    multiple_choices: dict[str, list[str]] = {}
    for (model, name), option in provider_choices(dict(ai)).items():
        if (
            listed[model] > 1
            and chat_model_block(option.wire, providers_on=signals.copilot_models, runtime_on=signals.runtime) is None
        ):
            multiple_choices.setdefault(model, []).append(name)
    offered = set(claude)
    for provider in providers:
        for model in provider.models:
            if model in offered:
                continue
            block: ModelBlock | None
            if model in served:
                block = chat_model_block(
                    served[model].wire, providers_on=signals.copilot_models, runtime_on=signals.runtime
                )
                reason = _block_reason(block, signals)
            elif listed[model] > 1:
                block = "listed_twice"
                reason = "Multiple providers list this model. Choose a provider in chat, or use a unique model ID here."
            elif provider.kind not in WIRE_BY_KIND and provider.kind != "anthropic":
                block = "provider_kind"
                reason = (
                    f"Chat can't run models from a {_kind_label(provider.kind)} provider. "
                    f"List them under a {_kind_label('vertex')} provider instead."
                )
            else:
                continue
            offered.add(model)
            options.append(
                ChatModelOption(
                    id=model,
                    claude=False,
                    provider=f"named:{provider.name}",
                    provider_label=", ".join(multiple_choices.get(model, [provider.name])),
                    choice_available=model in multiple_choices,
                    blocked=block,
                    unavailable=reason,
                )
            )
    return ChatModels(
        engine=signals.engine,
        sets_models=True,
        options=options,
        automatic_unavailable=None if signals.claude else _automatic_block(config, options),
    )


def _automatic_block(config: Mapping[str, Any], options: list[ChatModelOption]) -> str | None:
    from app.chat.copilot_policy import ROUTING_DEFAULTS

    routing = _section(_section(_section(config, "chat"), "copilot"), "routing")
    runs = {option.id for option in options if not option.claude and option.blocked is None}
    tiers = [_text(_section(routing, tier).get("model")) or default.model for tier, default in ROUTING_DEFAULTS.items()]
    if all(model in runs for model in tiers):
        return None
    return (
        "Automatic can't be used while chat has no Claude provider, because it picks between Claude models. "
        "Pick a named provider's model here, or set the three Automatic models (simple messages, harder work, "
        "hardest work) under Chat models to named providers' models."
    )


def chat_target(config: Mapping[str, Any], chat: ChatModels) -> ChatTarget:
    from app.chat.copilot_policy import DEFAULT_POLICIES, ROUTING_DEFAULTS

    copilot = _section(_section(config, "chat"), "copilot")
    by_id = {option.id: option for option in chat.options}
    fixed = _text(_section(copilot, "conversation").get("model")) or DEFAULT_POLICIES["conversation"].model
    option = by_id.get(fixed)
    if option is None or not option.claude:
        return ChatTarget(
            provider_label=option.provider_label if option else None,
            model=fixed,
            runnable=option is not None and option.unavailable is None,
        )
    light = _text(_section(_section(copilot, "routing"), "light").get("model")) or ROUTING_DEFAULTS["light"].model
    tier = by_id.get(light)
    return ChatTarget(
        provider_label=tier.provider_label if tier else option.provider_label,
        model=None,
        runnable=tier is not None and tier.unavailable is None,
    )
