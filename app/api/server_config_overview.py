from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.api.server_config_ai_providers import (
    KIND_LABELS,
    AiProviderRow,
    ChatMain,
    ChatModels,
    ProviderSignals,
    ai_provider_rows,
    chat_main,
    chat_models,
    chat_target,
    read_signals,
)
from app.api.server_config_layout import AREAS, FIELDS, card_shown
from app.switches import switch_value
from src.audit_helpers import classify_result
from src.sharepoint_access import read_model
from src.source_anchors import DOCUMENT_MODE_REFUSAL

Severity = Literal["bad", "warn"]
AreaState = Literal["ok", "warn", "bad", "off"]

logger = logging.getLogger(__name__)

_CONFIG_UPDATE = "instance_config.update"
_CHAT_SECRETS_UPDATE = "chat.secrets.update"
_CHAT_KEY_ITEM = "card:chat-section"
_PENDING_SCAN_LIMIT = 500
_HISTORY_WINDOW_DAYS = 365
_HISTORY_SCAN_CAP = 1000

_CARD_ACTIONS: dict[str, tuple[str, str]] = {
    "chat.secrets.update": ("chat", "Chat key: updated"),
    "ai.key.update": ("ai", "AI key: updated"),
    "slack.secret.set": ("integrations", "Slack secret: updated"),
    "slack.secret.clear": ("integrations", "Slack secret: removed"),
    "jira.secret.set": ("integrations", "Jira secret: updated"),
    "jira.secret.clear": ("integrations", "Jira secret: removed"),
    "support.secret.set": ("integrations", "Support mirror secret: updated"),
    "support.secret.clear": ("integrations", "Support mirror secret: removed"),
    "sso.config.set": ("access", "External SSO: settings updated"),
    "sso.config.enable": ("access", "External SSO: turned on"),
    "sso.config.disable": ("access", "External SSO: turned off"),
    "sso.config.delete": ("access", "External SSO: removed"),
    "sso.secret.set": ("access", "External SSO secret: updated"),
    "sso.secret.delete": ("access", "External SSO secret: removed"),
    "group_source.config_update": ("access", "Group sync: settings updated"),
    "group_source.key_rotate": ("access", "Group sync: signing key replaced"),
    "group_source.enable": ("access", "Group sync: turned on"),
    "group_source.disable": ("access", "Group sync: turned off"),
    "group_source.state_change": ("access", "Group sync: state changed"),
    "group_source.secret_set": ("access", "Group sync: client secret updated"),
    "group_source.secret_clear": ("access", "Group sync: client secret removed"),
    "artifact.store_credentials.set": ("server", "Object store credentials: updated"),
    "artifact.store_credentials.clear": ("server", "Object store credentials: removed"),
    "observability.otlp_headers.set": ("server", "Trace export headers: updated"),
    "observability.otlp_headers.clear": ("server", "Trace export headers: removed"),
    "artifact.usage_telemetry.headers.set": ("integrations", "Usage telemetry headers: updated"),
    "artifact.usage_telemetry.headers.clear": ("integrations", "Usage telemetry headers: removed"),
    "datasource.secret.set": ("data", "Data source key: updated"),
    "datasource.secret.clear": ("data", "Data source key: removed"),
    "process.restart.request": ("server", "Restart requested"),
}

_RESOURCE_CARD_ACTIONS: dict[tuple[str, str], tuple[str, str]] = {
    ("ai.key.update", "chat.llm.gateway"): ("chat", "LLM gateway key: updated"),
}
HISTORY_ACTIONS: list[str] = [_CONFIG_UPDATE, *_CARD_ACTIONS]


class AttentionItem(BaseModel):
    id: str
    severity: Severity
    text: str
    action: str
    area: str
    target: str


class AreaStatus(BaseModel):
    status: AreaState
    summary: str


class SetupStep(BaseModel):
    id: str
    label: str
    done: bool
    area: str
    target: str


class PendingRestart(BaseModel):
    key: str
    label: str
    targets: list[str] = []
    area: str
    saved_at: str
    saved_by: str


class RestartState(BaseModel):
    can_restart: bool
    reason: str | None = None
    last_started_at: str
    pending: list[PendingRestart]


class ChatModel(BaseModel):
    model: str
    name: str
    current: bool
    seen_at: str


class ServerConfigOverviewResponse(BaseModel):
    attention: list[AttentionItem]
    signin_methods: list[str] = []
    areas: dict[str, AreaStatus]
    setup: list[SetupStep]
    restart: RestartState
    chat_model: ChatModel | None = None
    ai_providers: list[AiProviderRow] | None = None
    ai_chat: ChatModels | None = None
    ai_chat_main: ChatMain | None = None


class HistoryChange(BaseModel):
    """One line of an entry: the sentence, its area, and the setting it changed (to link to)."""

    text: str
    area: str | None = None
    key: str | None = None


class HistoryEntry(BaseModel):
    id: str
    at: str
    who: str
    area: str | None = None
    items: list[str]
    changes: list[HistoryChange] = []


class ServerConfigHistoryResponse(BaseModel):
    entries: list[HistoryEntry]


def _aware(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _params(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("params")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _refused(row: dict[str, Any]) -> bool:
    status = _params(row).get("status")
    if isinstance(status, int) and not isinstance(status, bool) and status >= 400:
        return True
    return classify_result(row.get("result")) in ("denied", "error")


def _diff_items(row: dict[str, Any]) -> list[dict[str, Any]]:
    diff = _params(row).get("diff")
    return [d for d in diff if isinstance(d, dict) and isinstance(d.get("path"), str)] if isinstance(diff, list) else []


def _field_for_path(path: str) -> tuple[str, dict[str, Any] | None]:
    if path in FIELDS:
        return path, dict(FIELDS[path])
    parts = path.split(".")
    for end in range(len(parts) - 1, 0, -1):
        prefix = ".".join(parts[:end])
        for candidate in (f"{prefix}.*", prefix):
            if candidate in FIELDS:
                return candidate, dict(FIELDS[candidate])
    return path, None


def _humanize(path: str) -> str:
    return path.split(".")[-1].replace("_", " ").strip().capitalize() or path


def _area_for_path(path: str) -> str:
    _, meta = _field_for_path(path)
    return str(meta["area"]) if meta else "server"


def _label_for_path(path: str) -> str:
    _, meta = _field_for_path(path)
    return str(meta["label"]) if meta else _humanize(path)


def _who(user_ids: set[str]) -> dict[str, str]:
    if not user_ids:
        return {}
    from src.repositories import users_repo

    try:
        info = users_repo().get_info_by_ids(sorted(user_ids))
    except Exception:  # noqa: BLE001 - a name lookup must not break the page
        return {}
    return {uid: (row.get("name") or row.get("email") or "") for uid, row in info.items()}


def _name(names: dict[str, str], user_id: Any) -> str:
    return names.get(str(user_id), "") or "Unknown"


def _nested(path: list[str]) -> dict[str, Any]:
    out: Any = True
    for part in reversed(path):
        out = {part: out}
    return out


def _acked_restart(section: str, saved_at: datetime) -> bool:
    from app.api import admin
    from src.repositories import process_restart_requests_repo, use_pg

    targets = admin._SECTION_RESTART_TARGETS.get(section, ())
    if not use_pg() or not targets:
        return False
    try:
        requests = process_restart_requests_repo().list_recent(limit=50)
    except Exception:  # noqa: BLE001 - best effort
        return False
    covered: set[str] = set()
    app_busy = _app_restart_busy(requests)
    for req in requests:
        requested_at = _aware(req.get("requested_at"))
        if requested_at is None or requested_at <= saved_at or req.get("lane"):
            continue
        target = str(req.get("target"))
        if (target == "scheduler" or not app_busy) and _restart_settled(
            target, [a for a in req.get("acks") or [] if isinstance(a, dict)]
        ):
            covered.add(target)
    return all(t in covered for t in targets)


_ROLLING_QUIET = timedelta(seconds=60)


def _app_restart_busy(requests: list[dict[str, Any]]) -> bool:
    from src.process_restart import TARGET_SCHEDULER, TURN_TIMEOUT_SECONDS, turn_held_by_other

    now = datetime.now(UTC)
    for req in requests:
        if req.get("target") == TARGET_SCHEDULER:
            continue
        acks = [a for a in req.get("acks") or [] if isinstance(a, dict)]
        if turn_held_by_other(acks, "", now=now, timeout_s=TURN_TIMEOUT_SECONDS):
            return True
        if any((t := _aware(a.get("acknowledged_at"))) is not None and now - t < _ROLLING_QUIET for a in acks):
            return True
    return False


def _restart_settled(target: str, acks: list[dict[str, Any]]) -> bool:
    from src.process_restart import TARGET_SCHEDULER, TURN_TIMEOUT_SECONDS, turn_held_by_other

    if not any(a.get("outcome") == "restarting" for a in acks):
        return False
    if target == TARGET_SCHEDULER:
        return True
    now = datetime.now(UTC)
    if turn_held_by_other(acks, "", now=now, timeout_s=TURN_TIMEOUT_SECONDS):
        return False
    stamps = [t for t in (_aware(a.get("acknowledged_at")) for a in acks) if t is not None]
    return not stamps or now - max(stamps) >= _ROLLING_QUIET


def _same(a: Any, b: Any) -> bool:
    empty: tuple[Any, ...] = (None, "", [], {})
    return (a in empty and b in empty) or a == b


def compute_pending_restart(
    rows: list[dict[str, Any]], started_at: datetime, acks: bool = False
) -> list[PendingRestart]:
    from app.api import admin
    from app.startup_guards import is_multi_process

    def applied_by_start(at: datetime, section: str) -> bool:
        targets = set(admin._SECTION_RESTART_TARGETS.get(section, ("api",)))
        covered = targets <= {"api"} or (not is_multi_process() and targets <= {"api", "gateway", "worker"})
        return at <= started_at and (not acks or covered)

    found: dict[str, tuple[datetime, Any, str]] = {}
    latest: dict[str, Any] = {}
    live: dict[str, Any] = {}
    uncomparable: set[str] = set()
    for row in rows:
        at = _aware(row.get("timestamp"))
        if at is None:
            continue
        action = row.get("action")
        if action == _CHAT_SECRETS_UPDATE:
            if not applied_by_start(at, "chat"):
                found.setdefault(_CHAT_KEY_ITEM, (at, row.get("user_id"), "chat"))
        elif action == _CONFIG_UPDATE:
            for item in _diff_items(row):
                path = item["path"]
                section, *rest = path.split(".")
                if applied_by_start(at, section):
                    continue
                resolved = _field_for_path(path)[0]
                key = resolved if resolved and not resolved.endswith(".*") else path
                if admin._effect_for_section(section, _nested(rest) if rest else {}) == "restart":
                    found.setdefault(key, (at, row.get("user_id"), section))
                    masked = item.get("before") in _SECRET_MASKS or item.get("after") in _SECRET_MASKS
                    if masked or admin._is_secret_key(path.split(".")[-1]):
                        uncomparable.add(key)
                    elif key == path:
                        latest.setdefault(key, item.get("after"))
                        live[key] = item.get("before")

    names = _who({str(uid) for _, uid, _ in found.values() if uid})
    pending: list[PendingRestart] = []
    for key, (at, uid, section) in found.items():
        if key in live and key not in uncomparable and _same(live[key], latest.get(key)):
            continue
        if _acked_restart(section, at):
            continue
        pending.append(
            PendingRestart(
                key=key,
                label="Chat key" if key == _CHAT_KEY_ITEM else _label_for_path(key),
                targets=list(admin._SECTION_RESTART_TARGETS.get(section, ("api",))),
                area="chat" if key == _CHAT_KEY_ITEM else _area_for_path(key),
                saved_at=at.isoformat(),
                saved_by=_name(names, uid),
            )
        )
    pending.sort(key=lambda p: p.saved_at, reverse=True)
    return pending


def _restart_state() -> RestartState:
    from app.api.health import _DEPLOYED_AT
    from src.process_restart import supervisor_detected
    from src.repositories import audit_repo, use_pg

    started_at = _aware(_DEPLOYED_AT) or datetime.now(UTC)
    can_restart = bool(use_pg() and supervisor_detected())
    since = started_at - timedelta(days=7) if use_pg() else started_at
    try:
        rows, _ = audit_repo().query(
            action_in=[_CONFIG_UPDATE, _CHAT_SECRETS_UPDATE], since=since, limit=_PENDING_SCAN_LIMIT
        )
    except Exception:  # noqa: BLE001 - a broken audit read must not hide the rest of the overview
        rows = []
    rows = [row for row in rows if not _refused(row)]
    return RestartState(
        can_restart=can_restart,
        reason=None if can_restart else "This server can't restart itself. Ask whoever runs it to restart Agnes.",
        last_started_at=started_at.isoformat(),
        pending=compute_pending_restart(rows, started_at, acks=use_pg()),
    )


def _chat_enabled(merged: dict[str, Any]) -> tuple[bool, SimpleNamespace]:
    from app.chat.config import _raw_str, _resolve_chat_enabled, _resolve_chat_provider
    from app.chat.llm_main import chat_llm_route

    section = merged.get("chat")
    raw: dict[str, Any] = section if isinstance(section, dict) else {}
    enabled = _resolve_chat_enabled(raw)
    raw_llm = raw.get("llm")
    llm: dict[str, Any] = raw_llm if isinstance(raw_llm, dict) else {}
    route = chat_llm_route(llm, merged.get("ai"))
    cfg = SimpleNamespace(
        enabled=enabled,
        provider=_resolve_chat_provider(raw),
        harness=_raw_str(raw, "harness", "claude-code"),
        llm_auth=str(llm.get("auth") or "api_key").strip().lower(),
        llm_provider=route.provider,
        follows_main=route.follows_main,
        main_kind=route.main_kind,
        vertex_project_id=route.vertex_project_id,
        vertex_region=route.vertex_region,
    )
    return enabled, cfg


_GATEWAY_READINESS = ("chat_gateway_base_url", "chat_gateway_api_key")


def _chat_main_refusal(cfg: SimpleNamespace) -> str | None:
    from app.chat.llm_main import dispatcher_set, refusal, refusal_message, switch_on

    if not cfg.follows_main:
        return None
    code = refusal(cfg.main_kind, llm_auth=cfg.llm_auth, dispatcher=dispatcher_set(), switch=switch_on())
    return refusal_message(code, cfg.main_kind) if code else None


def _chat_needs_key(cfg: SimpleNamespace) -> bool:
    from app.chat.copilot_providers import chat_needs_claude

    if not chat_needs_claude(cfg):
        return False
    if cfg.follows_main:
        return cfg.llm_provider == "anthropic"
    if cfg.llm_provider == "gateway":
        return True
    return cfg.llm_provider != "vertex" and cfg.llm_auth != "workload_identity"


@dataclass(frozen=True)
class _ClaudeWayOut:
    text: str
    action: str
    area: str
    target: str


def _chat_claude_way_out(cfg: SimpleNamespace, chat: ChatModels | None) -> _ClaudeWayOut | None:
    from app.api.server_config_ai_providers import CHAT_MODEL_LABELS, _quoted
    from app.chat.copilot_providers import NEEDS_CLAUDE_SWITCH, live_claude_needs

    if (
        cfg.provider != "docker"
        or cfg.harness != "copilot"
        or cfg.follows_main
        or cfg.llm_provider in ("gateway", "vertex")
    ):
        return None
    needs = live_claude_needs(cfg)
    models = [need for need in needs if need.code != NEEDS_CLAUDE_SWITCH]
    switches = [need for need in needs if need.code == NEEDS_CLAUDE_SWITCH]
    fixes = []
    if models:
        purposes = [need for need in models if ".routing." not in need.field] or models
        labels = [CHAT_MODEL_LABELS.get(need.field, need.field) for need in purposes]
        fixes.append(f"pick a named provider's model for {_quoted(labels)}")
    if switches:
        fixes.append(f"turn on {_quoted([_label_for_path(need.field) for need in switches])}")
    if not fixes:
        return None
    text = f"Chat can't start: it has no Claude provider. Add the chat key, or {' and '.join(fixes)}."
    servable = chat is not None and any(not option.claude and option.blocked is None for option in chat.options)
    if servable and models:
        return _ClaudeWayOut(text, "Pick a chat model", "ai", models[0].field)
    return _ClaudeWayOut(text, "Add the chat key", "chat", _CHAT_KEY_ITEM)


def _chat_waits_for_restart(cfg: SimpleNamespace) -> bool:
    from app.chat.copilot_providers import chat_needs_claude
    from app.chat.llm_main import claude_credential, start_refused_without_claude

    return not claude_credential(cfg) and not chat_needs_claude(cfg) and start_refused_without_claude()


def _claude_credential(cfg: SimpleNamespace) -> bool:
    from app.chat.llm_main import claude_credential

    return claude_credential(cfg)


def _chat_key_set(cfg: SimpleNamespace) -> bool:
    from app.chat.readiness import secret_status

    if cfg.follows_main:
        from app.chat.llm_main import main_anthropic_key

        return cfg.llm_provider == "vertex" or (cfg.llm_provider == "anthropic" and bool(main_anthropic_key()))
    secrets = secret_status(cfg)["secrets"]
    if cfg.llm_provider == "gateway":
        return all(secrets[name]["set"] for name in _GATEWAY_READINESS)
    return bool(secrets["anthropic_api_key"]["set"])


def _chat_key_stored(cfg: SimpleNamespace) -> bool:
    from app.chat.readiness import secret_status

    secrets = secret_status(cfg)["secrets"]
    name = "chat_gateway_api_key" if cfg.llm_provider == "gateway" else "anthropic_api_key"
    return bool(secrets[name]["set"])


def _slack_connected() -> bool:
    try:
        from services.slack_bot.secrets import SLACK_SECRET_NAMES, slack_secret

        return any(slack_secret(n) for n in SLACK_SECRET_NAMES)
    except Exception:  # noqa: BLE001 - presence probe
        return False


def _data_sources() -> list[str]:
    from app.web.source_state import bigquery_credentialed, keboola_credentialed

    out: list[str] = []
    for name, source_type, probe in (
        ("Keboola", "keboola", keboola_credentialed),
        ("BigQuery", "bigquery", bigquery_credentialed),
    ):
        try:
            connected = _has_connection(source_type) or bool(probe())
        except Exception:  # noqa: BLE001 - presence probe
            connected = False
        if connected:
            out.append(name)
    return out


def _has_connection(source_type: str) -> bool:
    from app.api.admin_source_connections import _resolve_token
    from src.repositories import source_connections_repo

    for row in source_connections_repo().list(source_type=source_type):
        config = row.get("config") or {}
        if source_type == "bigquery" and str(config.get("project") or "").strip():
            return True
        has_address = bool(str(config.get("stack_url") or "").strip())
        if source_type == "keboola" and has_address and _resolve_token(row["id"], row):
            return True
    return False


_KEY_ONLY_PROVIDERS = frozenset({"openai_compat", "google", "openai"})


def _ai_ready() -> bool:
    from app.instance_config import get_guardrails_llm_provider_ready, get_value

    provider = str(get_value("ai", "provider", default="anthropic") or "anthropic")
    if provider in _KEY_ONLY_PROVIDERS:
        return _ai_key_saved()
    return _ai_key_saved() or get_guardrails_llm_provider_ready()


def _ai_key_saved() -> bool:
    from app.chat.llm_main import main_anthropic_key
    from app.instance_config import get_value
    from connectors.llm.factory import page_ai_key

    if str(get_value("ai", "provider", default="anthropic") or "anthropic") not in _KEY_ONLY_PROVIDERS:
        return bool(main_anthropic_key())
    if page_ai_key():
        return True
    value = get_value("ai", "api_key", default="")
    return isinstance(value, str) and bool(value.strip()) and not value.strip().startswith("${")


def _latest_chat_turn_model() -> dict[str, Any] | None:
    from src.repositories import RequiresPostgresBackend, llm_calls_repo

    try:
        repo = llm_calls_repo()
    except RequiresPostgresBackend:
        return None
    return repo.latest_turn_model(workload="chat", without_agent=True)


def _model_family(model_id: str) -> str:
    return re.sub(r"-\d{8}$", "", model_id)


def _is_current_model(model_id: str) -> bool:
    from connectors.llm.factory import CURRENT_CLAUDE_MODELS

    return _model_family(model_id) in {_model_family(m) for m in CURRENT_CLAUDE_MODELS}


def _chat_model() -> ChatModel | None:
    row = _latest_chat_turn_model()
    if not row:
        return None
    model = str(row.get("model") or "").strip()
    if not model:
        return None
    return ChatModel(
        model=model,
        name=_model_name(model),
        current=_is_current_model(model),
        seen_at=str(row.get("created_at") or ""),
    )


def _model_name(model_id: str) -> str:
    m = re.match(r"^claude-([a-z]+)-(\d+)(?:-(\d+))?(?:-\d{8})?$", model_id, re.IGNORECASE)
    if not m:
        return model_id
    return f"Claude {m.group(1).capitalize()} {m.group(2)}{'.' + m.group(3) if m.group(3) else ''}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


_SCALED_DISPLAY_STEP = Decimal("0.001")
_MAX_PLAIN_NUMBER_LENGTH = 60
_LONG_INTEGER_FORMAT = ".15g"


def _plain_number(value: int | float | Decimal) -> str:
    number = Decimal(str(value))
    text = format(number, "f")
    text = text.rstrip("0").rstrip(".") if "." in text else text
    if len(text) <= _MAX_PLAIN_NUMBER_LENGTH:
        return text
    return str(value) if isinstance(value, float) else format(number, _LONG_INTEGER_FORMAT)


def _scaled_number(value: int | float, scale: int | float) -> float | Decimal:
    try:
        scaled = Decimal(float(value) / scale)
    except OverflowError:
        return Decimal(value) / Decimal(scale)
    try:
        return float(scaled.quantize(_SCALED_DISPLAY_STEP, rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return float(scaled)


def _money(value: Any) -> str:
    try:
        number = value if isinstance(value, int | float) and not isinstance(value, bool) else float(value)
        return f"${_plain_number(number)}"
    except (TypeError, ValueError, OverflowError):
        return "No limit set"


def _provider_attention(merged: dict, *, listed: bool = False) -> list[AttentionItem]:
    from connectors.llm.providers import base_url_host, named_providers, provider_status
    from connectors.llm.routing import routing_enabled

    if not routing_enabled():
        return []
    ai = merged.get("ai") if isinstance(merged.get("ai"), dict) else {}
    items: list[AttentionItem] = []
    for name, provider in sorted(named_providers(ai).items()):
        status = provider_status(provider)
        if status["key_set"] is False:
            items.append(
                AttentionItem(
                    id=f"ai_provider_key_missing:{name}",
                    severity="bad",
                    text=f"Named provider {name} has no key, so calls routed to it fail. Set it on its card under "
                    f"{'AI providers' if listed else 'Connections'}, or with agnes admin ai-key set --provider {name}.",
                    action="Add its key",
                    area="ai",
                    target=f"card:ai-provider-{name}",
                )
            )
        if status["host_allowed"] is False:
            host = base_url_host(provider.settings.get("base_url")) or "its address"
            items.append(
                AttentionItem(
                    id=f"ai_provider_host_not_allowed:{name}",
                    severity="bad",
                    text=f"Named provider {name} points at {host}, which the server refuses, so calls routed to it "
                    "fail. Whoever runs the server adds the host to AGNES_LLM_BASE_URL_HOST_ALLOWLIST.",
                    action="Open the provider" if listed else "See named providers",
                    area="ai",
                    target=f"card:ai-provider-{name}" if listed else "ai.providers",
                )
            )
    return items


def _ai_summary(
    merged: dict, signals: ProviderSignals, chat: ChatModels, *, own_ready: bool, last_chat: ChatModel | None
) -> str:
    section = merged.get("ai")
    ai: dict[str, Any] = section if isinstance(section, dict) else {}
    kind = str(ai.get("provider") or "anthropic").strip().lower() or "anthropic"
    model = str(ai.get("model") or "").strip()
    provider = KIND_LABELS.get(kind, kind)
    if not own_ready:
        own = "Agnes's own work has no AI key"
    else:
        own = f"Agnes's own work runs on {provider}" + (f", {_model_name(model)}" if model else "")
    return f"{own}. {_chat_summary(merged, signals, chat, last_chat)}"


def _chat_summary(merged: dict, signals: ProviderSignals, chat: ChatModels, last_chat: ChatModel | None) -> str:
    if not signals.chat_on:
        return "Chat is off"
    kind = _effective_chat_kind(merged)
    provider = KIND_LABELS.get(kind, kind)
    main = "the main provider"

    def named(label: str | None) -> str:
        return main if signals.chat_follows_main and label in (None, provider) else (label or provider)

    if chat.engine == "kai-agent":
        if signals.chat_follows_main:
            if last_chat:
                return f"Chat runs on {main}, {last_chat.name}, set by whoever runs the server"
            return f"Chat runs on {main}, with its model set by whoever runs the server"
        if last_chat:
            return f"Chat runs on {last_chat.name}, set by whoever runs the server"
        return "Chat's model is set by whoever runs the server"
    if chat.engine == "claude-code":
        return f"Chat runs on {named(provider)} with Claude Code's default model"
    target = chat_target(merged, chat)
    if target.model is None and not target.runnable:
        return "Chat picks its model automatically, but its model for simple messages can't run now"
    if target.model is None:
        return f"Chat runs on {named(target.provider_label)} and picks its model automatically"
    if not target.runnable:
        return f"Chat is set to {target.model}, which can't run now"
    return f"Chat runs on {named(target.provider_label)}, {_model_name(target.model)}"


def _effective_chat_kind(merged: dict) -> str:
    from app.chat.llm_main import chat_llm_route

    section = merged.get("chat")
    chat: dict[str, Any] = section if isinstance(section, dict) else {}
    route = chat_llm_route(chat.get("llm"), merged.get("ai"))
    return route.main_kind if route.follows_main else route.provider


def build_overview_response() -> ServerConfigOverviewResponse:
    from app.api import admin
    from app.auth._common import smtp_configured
    from app.auth.provider_registry import probe_providers, provider_allowed
    from app.auth.providers import google
    from app.instance_config import get_allowed_domains, get_value

    unchecked: list[str] = []

    def check(what: str, probe: Any, fallback: Any) -> Any:
        try:
            return probe()
        except Exception:
            logger.warning("server config overview: %s check failed", what, exc_info=True)
            unchecked.append(what)
            return fallback

    merged = admin._load_current_instance_yaml()
    domains = check("sign-in domains", get_allowed_domains, [])
    signin_open = bool(
        check("Google sign-in", lambda: google.is_available() and provider_allowed("google"), False) and not domains
    )
    ai_ready = bool(check("the AI key", _ai_ready, True))
    email_ready = bool(check("email", smtp_configured, True))
    chat_on, chat_cfg = _chat_enabled(merged)
    chat_key_set = bool(check("the chat key", lambda: _chat_key_set(chat_cfg), True))
    chat_no_key = chat_on and _chat_needs_key(chat_cfg) and not chat_key_set
    sources = _data_sources()
    slack = _slack_connected()
    chat_model = check("the chat model", _chat_model, None) if chat_on and chat_cfg.provider == "kai-agent" else None
    restart = _restart_state()
    pending_keys = {p.key for p in restart.pending}

    attention: list[AttentionItem] = []
    if signin_open:
        attention.append(
            AttentionItem(
                id="signin_open",
                severity="bad",
                text="Anyone with a Google account can sign in.",
                action="Restrict to your domain",
                area="access",
                target="auth.allowed_domain",
            )
        )
    if (
        switch_value("graph_source_anchors")
        and read_model.current() == "document"
        and not switch_value("graph_source_anchors_document_mode")
    ):
        attention.append(
            AttentionItem(
                id="source_anchors_document_mode",
                severity="warn",
                text=DOCUMENT_MODE_REFUSAL,
                action="Review the setting",
                area="knowledge",
                target="graph.source_anchors",
            )
        )
    if not ai_ready:
        attention.append(
            AttentionItem(
                id="ai_key_missing",
                severity="bad",
                text="No AI key is set, so AI features won't work.",
                action="Add an AI key",
                area="ai",
                target="ai.api_key",
            )
        )
    redesign = bool(switch_value("ai_settings_redesign"))
    attention.extend(check("AI providers", lambda: _provider_attention(merged, listed=redesign), []))
    ai_providers = None
    ai_chat = None
    ai_chat_main = None
    signals = None
    if redesign:
        signals = check(
            "the AI provider settings",
            lambda: read_signals(
                merged,
                main_key=_ai_key_saved(),
                chat_key=_chat_key_stored(chat_cfg),
                chat_on=chat_on,
                claude=_claude_credential(chat_cfg),
                claude_needed=_chat_needs_key(chat_cfg),
            ),
            None,
        )
    if signals is not None:
        ai_providers = check("the list of AI providers", lambda: ai_provider_rows(merged, signals), None)
        ai_chat = check("the models chat can run", lambda: chat_models(merged, signals), None)
        ai_chat_main = check("whether chat can use the main provider", lambda: chat_main(merged, signals), None)

    if not email_ready:
        attention.append(
            AttentionItem(
                id="email_relay",
                severity="warn",
                text="Agnes can't send email, so invitations and reminders won't arrive. "
                "Whoever runs the server needs to set SMTP_HOST, plus SMTP_USER and SMTP_PASSWORD "
                "if the mail server asks for a login.",
                action="See what's needed",
                area="integrations",
                target="email.from_address",
            )
        )
    for connection, result in check("connection tests", lambda: build_connection_tests_response().results, {}).items():
        place = _CONNECTION_PLACES.get(connection)
        if result.ok or result.stale or place is None or not card_shown(connection.removeprefix("card-")):
            continue
        area, label = place
        attention.append(
            AttentionItem(
                id=f"test_failed:{connection}",
                severity="warn",
                text=f"{label}: the last test failed.",
                action="Check it",
                area=area,
                target="ai.api_key"
                if connection == "setting-ai-api-key"
                else f"card:{connection.removeprefix('card-')}",
            )
        )

    chosen_source = str(get_value("data_source", "type", default="local") or "local")
    chosen_label = {"keboola": "Keboola", "bigquery": "BigQuery"}.get(chosen_source)
    if chosen_label and chosen_label not in sources:
        attention.append(
            AttentionItem(
                id="data_not_connected",
                severity="warn",
                text=f"{chosen_label} is the main data source, but Agnes can't read it yet.",
                action=f"Connect {chosen_label}",
                area="data",
                target=f"card:source-{chosen_source}",
            )
        )
    main_refusal = _chat_main_refusal(chat_cfg) if chat_on else None
    if main_refusal:
        attention.append(
            AttentionItem(
                id="chat_main_refused",
                severity="bad",
                text=f"Chat is set to use the main provider, but it can't start. {main_refusal}",
                action="Open the main provider",
                area="ai",
                target="ai.api_key",
            )
        )
    claude_way = (
        check("what keeps chat from starting", lambda: _chat_claude_way_out(chat_cfg, ai_chat), None)
        if chat_no_key and redesign
        else None
    )
    restart_waits = bool(
        chat_on and check("whether chat waits for a restart", lambda: _chat_waits_for_restart(chat_cfg), False)
    )
    if chat_no_key and chat_cfg.follows_main:
        if ai_ready:
            attention.append(
                AttentionItem(
                    id="chat_no_key",
                    severity="warn",
                    text="Chat runs on the main provider, which has no key yet.",
                    action="Add the main AI key",
                    area="ai",
                    target="ai.api_key",
                )
            )
    elif claude_way:
        attention.append(
            AttentionItem(
                id="chat_no_key",
                severity="warn",
                text=claude_way.text,
                action=claude_way.action,
                area=claude_way.area,
                target=claude_way.target,
            )
        )
    elif chat_no_key:
        gateway = chat_cfg.llm_provider == "gateway"
        attention.append(
            AttentionItem(
                id="chat_no_key",
                severity="warn",
                text="Chat is set to use an LLM gateway that is not set up yet."
                if gateway
                else "Chat is on but has no AI key.",
                action="Finish the gateway setup" if gateway else "Add the chat key",
                area="chat",
                target=_CHAT_KEY_ITEM,
            )
        )
    if restart_waits:
        attention.append(
            AttentionItem(
                id="chat_start_restart",
                severity="warn",
                text="Chat can run without a Claude provider now, but it starts only when Agnes restarts.",
                action="Open the chat area",
                area="chat",
                target=_CHAT_KEY_ITEM,
            )
        )
    if chat_model and not chat_model.current:
        attention.append(
            AttentionItem(
                id="chat_model_outdated",
                severity="warn",
                text=f"The last chat turn ran on {chat_model.model}, which is not a current model. "
                "The chat engine uses the model its LLM_MODEL_NAME setting names; pin it where the engine is deployed.",
                action="Open the chat area",
                area="chat",
                target=_CHAT_KEY_ITEM,
            )
        )

    areas: dict[str, AreaStatus] = {}

    offered = [p["name"] for p in check("sign-in methods", probe_providers, []) if p["allowed"] and p["available"]]
    for what in unchecked:
        attention.append(
            AttentionItem(
                id=f"unchecked_{what.replace(' ', '_')}",
                severity="warn",
                text=f"Couldn't check {what}. The server log has the details.",
                action="Open the server area",
                area="server",
                target="server.public_url",
            )
        )
    names = {"google": "Google", "email": "Email link", "password": "Password", "keboola": "Keboola"}
    if signin_open:
        areas["access"] = AreaStatus(status="bad", summary="Open to any Google account")
    elif domains:
        areas["access"] = AreaStatus(status="ok", summary=f"{_plural(len(domains), 'domain')} allowed")
    elif offered:
        areas["access"] = AreaStatus(
            status="ok", summary="People sign in with " + " or ".join(names.get(n, n.capitalize()) for n in offered)
        )
    else:
        areas["access"] = AreaStatus(status="warn", summary="No sign-in method set up")

    provider = str(get_value("ai", "provider", default="anthropic") or "anthropic")
    model = get_value("ai", "model", default="")
    provider_name = {"anthropic": "Anthropic", "vertex": "Google Cloud (Vertex AI)"}.get(provider, "Custom service")
    if signals is not None and ai_chat is not None:
        areas["ai"] = AreaStatus(
            status="ok" if ai_ready else "bad",
            summary=_ai_summary(merged, signals, ai_chat, own_ready=ai_ready, last_chat=chat_model),
        )
    elif ai_ready:
        areas["ai"] = AreaStatus(
            status="ok", summary=f"{provider_name}, {_model_name(str(model))}" if model else provider_name
        )
    else:
        areas["ai"] = AreaStatus(status="bad", summary="AI key missing")

    if "chat.enabled" in pending_keys:
        areas["chat"] = AreaStatus(status="warn", summary="On after restart" if chat_on else "Off after restart")
    elif not chat_on:
        needs_key = _chat_needs_key(chat_cfg)
        if not (needs_key and not chat_key_set):
            off = "Off"
        elif chat_cfg.follows_main:
            off = "Off. The main provider needs a key before chat can work"
        else:
            off = "Off. Needs its own AI key before it can work"
        areas["chat"] = AreaStatus(status="off", summary=off)
    elif restart_waits:
        areas["chat"] = AreaStatus(status="warn", summary="On after restart")
    elif main_refusal:
        areas["chat"] = AreaStatus(status="bad", summary="On, but it can't use the main provider")
    elif chat_no_key:
        if chat_cfg.llm_provider == "gateway":
            missing = "On, but the LLM gateway is not set up"
        elif chat_cfg.follows_main:
            missing = "On, but the main provider has no key"
        elif claude_way:
            missing = "On, but can't start without a Claude provider"
        else:
            missing = "On, but has no key"
        areas["chat"] = AreaStatus(status="warn", summary=missing)
    elif chat_model and not chat_model.current:
        areas["chat"] = AreaStatus(status="warn", summary=f"On, last turn on {chat_model.name}, not a current model")
    elif chat_model:
        areas["chat"] = AreaStatus(status="ok", summary=f"On, {chat_model.name}")
    else:
        areas["chat"] = AreaStatus(status="ok", summary="On")

    spend = get_value("chat", "daily_anthropic_spend_usd", default=20.0)
    areas["costs"] = AreaStatus(status="ok", summary=f"{_money(spend)} per person a day")

    chosen = str(get_value("data_source", "type", default="local") or "local")
    chosen_name = {"keboola": "Keboola", "bigquery": "BigQuery"}.get(chosen)
    if sources:
        areas["data"] = AreaStatus(status="ok", summary=" and ".join(sources) + " set up")
    elif chosen_name:
        areas["data"] = AreaStatus(status="warn", summary=f"{chosen_name} chosen, but not connected yet")
    else:
        areas["data"] = AreaStatus(status="off", summary="No data source connected")

    analysis = get_value("session_analysis", "enabled", default=False)
    analysis_on = (
        analysis if isinstance(analysis, bool) else str(analysis).strip().lower() in ("1", "true", "yes", "on")
    )
    areas["knowledge"] = AreaStatus(
        status="ok" if analysis_on else "off",
        summary="Session analysis on" if analysis_on else "Session analysis off",
    )

    parts = (["Slack connected"] if slack else []) + (["Email relay set up"] if email_ready else ["Email can't send"])
    if slack or not email_ready:
        areas["integrations"] = AreaStatus(status="ok" if slack and email_ready else "warn", summary=", ".join(parts))
    else:
        areas["integrations"] = AreaStatus(status="off", summary="Email relay set up, nothing else connected")

    days = get_value("retention", "session_transcripts_days", default=0)
    try:
        days_n = int(days or 0)
    except (TypeError, ValueError):
        days_n = 0
    if days_n <= 0:
        areas["privacy"] = AreaStatus(status="off", summary="Session transcripts kept forever")
    else:
        areas["privacy"] = AreaStatus(status="ok", summary=f"Session transcripts kept {_plural(days_n, 'day')}")

    instance_name = str(get_value("instance", "name", default="") or "").strip()
    areas["look"] = AreaStatus(status="ok" if instance_name else "off", summary=instance_name or "No company name set")

    areas["computers"] = _computers_area(chat_cfg)

    areas["server"] = (
        AreaStatus(status="warn", summary="Restart needed")
        if restart.pending
        else AreaStatus(status="ok", summary="Running")
    )
    for area in AREAS:
        areas.setdefault(area["id"], AreaStatus(status="off", summary=""))

    setup = [
        SetupStep(id="branding", label="Company name", done=bool(instance_name), area="look", target="instance.name"),
        SetupStep(
            id="data_source",
            label="Connect a data source",
            done=bool(sources),
            area="data",
            target=f"card:source-{chosen_source}" if chosen_label else "card:cfg-s-data_source",
        ),
        SetupStep(
            id="signin_restricted",
            label="Restrict sign-in to your domain",
            done=bool(domains),
            area="access",
            target="auth.allowed_domain",
        ),
        SetupStep(id="ai_key", label="Add an AI key", done=ai_ready, area="ai", target="ai.api_key"),
        SetupStep(
            id="spend_limit",
            label="Set a spending limit",
            done=(merged.get("chat") or {}).get("daily_anthropic_spend_usd") is not None,
            area="costs",
            target="chat.daily_anthropic_spend_usd",
        ),
        SetupStep(
            id="chat_on",
            label="Turn on chat",
            done=bool(chat_on and not chat_no_key),
            area="chat",
            target="chat.enabled" if chat_key_set else _CHAT_KEY_ITEM,
        ),
    ]

    return ServerConfigOverviewResponse(
        attention=attention,
        signin_methods=offered,
        areas=areas,
        setup=setup,
        restart=restart,
        chat_model=chat_model,
        ai_providers=ai_providers,
        ai_chat=ai_chat,
        ai_chat_main=ai_chat_main,
    )


_SECRET_MASKS = ("***", "<empty>")


def _fmt_value(value: Any, meta: dict[str, Any] | None) -> str:
    labels = (meta or {}).get("option_labels") or {}
    if isinstance(value, bool):
        return "on" if value else "off"
    if value in (None, "", [], {}):
        return "not set"
    if isinstance(value, list):
        if any(isinstance(v, dict | list) for v in value):
            return "changed"
        text = ", ".join(str(labels.get(str(v), [str(v)])[0]) for v in value)
        return text if len(text) <= 80 else text[:79] + "…"
    if isinstance(value, dict):
        return "changed"
    text = str(value)
    if text in labels:
        return str(labels[text][0])
    scale = (meta or {}).get("display_scale")
    unit = (meta or {}).get("unit")
    if isinstance(value, int | float):
        text = _plain_number(_scaled_number(value, scale) if scale else value)
    else:
        text = text if len(text) <= 60 else text[:59] + "…"
    return f"{text} {unit}" if unit else text


def _diff_sentence(item: dict[str, Any]) -> str:
    from app.api import admin

    path = item["path"]
    _, meta = _field_for_path(path)
    label = _label_for_path(path)
    leaf = path.split(".")[-1]
    before, after = item.get("before"), item.get("after")
    secret = admin._is_secret_key(leaf) or after in _SECRET_MASKS or before in _SECRET_MASKS
    if secret:
        return f"{label}: removed" if after in (None, "", "<empty>") else f"{label}: updated"
    return f"{label}: {_fmt_value(before, meta)} → {_fmt_value(after, meta)}"


def _setting_key(path: str) -> str | None:
    key, meta = _field_for_path(path)
    return key if meta is not None and not meta.get("hidden") and not key.endswith(".*") else None


def _row_changes(row: dict[str, Any]) -> list[HistoryChange]:
    if row.get("action") == _CONFIG_UPDATE:
        return [
            HistoryChange(text=_diff_sentence(i), area=_area_for_path(i["path"]), key=_setting_key(i["path"]))
            for i in _diff_items(row)
        ]
    return [HistoryChange(text=sentence, area=area) for area, sentence in _row_items(row)]


def _row_items(row: dict[str, Any]) -> list[tuple[str, str]]:
    action = row.get("action")
    if action == _CONFIG_UPDATE:
        return [(_area_for_path(i["path"]), _diff_sentence(i)) for i in _diff_items(row)]
    on_resource = _RESOURCE_CARD_ACTIONS.get((str(action), str(row.get("resource") or "")))
    if on_resource:
        return [on_resource]
    if action in _CARD_ACTIONS:
        area, sentence = _CARD_ACTIONS[str(action)]
        if action == "process.restart.request":
            target = _params(row).get("target")
            if target:
                sentence = f"Restart requested: {target}"
        return [(area, sentence)]
    return []


def _changes_since(results: Iterable[ConnectionTestResult]) -> list[tuple[datetime, str]]:
    from src.repositories import audit_repo, source_connections_repo

    times = [at for r in results if (at := _aware(r.at)) is not None]
    if not times:
        return []
    rows, _ = audit_repo().query(
        action_in=[*HISTORY_ACTIONS, *_SOURCE_CONNECTION_ACTIONS], since=min(times), limit=_HISTORY_SCAN_CAP
    )
    source_types = {f"source_connection:{c['id']}": str(c.get("source_type")) for c in source_connections_repo().list()}
    changes: list[tuple[datetime, str]] = []
    for row in rows:
        at = _aware(row.get("timestamp"))
        if at is None or _refused(row):
            continue
        action = str(row.get("action"))
        resource = str(row.get("resource") or "")
        if action == _CONFIG_UPDATE:
            changes.extend((at, f"{_CONFIG_UPDATE}:{i['path']}") for i in _diff_items(row))
        elif action in _SOURCE_CONNECTION_ACTIONS:
            changes.append((at, f"{action}|{source_types.get(resource, '')}"))
        else:
            changes.append((at, f"{action}|{resource}"))
    return changes


def _changes_connection(connection: str, change: str) -> bool:
    actions, prefixes = _CONNECTION_CHANGED_BY.get(connection, ((), ()))
    path = change.removeprefix(f"{_CONFIG_UPDATE}:")
    if path != change:
        return any(path == p.rstrip(".") or path.startswith(p) for p in prefixes)
    return any(change == spec or change.startswith(f"{spec}|") for spec in actions)


def build_history_response(area: str | None = None, limit: int = 50) -> ServerConfigHistoryResponse:
    from src.repositories import audit_repo

    since = datetime.now(UTC) - timedelta(days=_HISTORY_WINDOW_DAYS)
    page = min(_HISTORY_SCAN_CAP, limit * 10 if area else limit * 3)

    built: list[tuple[dict[str, Any], datetime, list[tuple[str, str]]]] = []
    cursor = None
    scanned = 0
    while len(built) < limit and scanned < _HISTORY_SCAN_CAP:
        rows, cursor = audit_repo().query(
            action_in=HISTORY_ACTIONS, since=since, cursor=cursor, limit=min(page, _HISTORY_SCAN_CAP - scanned)
        )
        scanned += len(rows)
        for row in rows:
            at = _aware(row.get("timestamp"))
            pairs = [] if _refused(row) else _row_items(row)
            if at is None or not pairs:
                continue
            if area and not any(a == area for a, _ in pairs):
                continue
            built.append((row, at, pairs))
            if len(built) >= limit:
                break
        if cursor is None or not rows:
            break

    names = _who({str(r.get("user_id")) for r, _, _ in built if r.get("user_id")})
    entries = [
        HistoryEntry(
            id=str(row.get("id")),
            at=at.isoformat(),
            who=_name(names, row.get("user_id")),
            area=pairs[0][0] if len({a for a, _ in pairs}) == 1 else (area or None),
            items=[sentence for a, sentence in pairs if not area or a == area],
            changes=[c for c in _row_changes(row) if not area or c.area == area],
        )
        for row, at, pairs in built
    ]
    return ServerConfigHistoryResponse(entries=entries)


_CONNECTION_TEST = "connection.test"

_CONNECTION_PLACES: dict[str, tuple[str, str]] = {
    "setting-ai-api-key": ("ai", "AI key"),
    "card-chat-section": ("chat", "Chat key"),
    "card-source-keboola": ("data", "Keboola"),
    "card-source-bigquery": ("data", "BigQuery"),
    "card-slack-secrets-section": ("integrations", "Slack"),
    "card-jira-secrets-section": ("integrations", "Jira"),
    "card-support-secrets-section": ("integrations", "Support mirror"),
    "card-artifacts-usage-telemetry-section": ("integrations", "Usage reporting"),
    "card-cfg-s-artifacts": ("integrations", "Artifact security check"),
    "card-sso-section": ("access", "Company sign-on"),
    "card-group-sources-section": ("access", "Okta group sync"),
    "card-entra-group-source-section": ("access", "Entra group sync"),
    "card-google-group-source-section": ("access", "Google group sync"),
    "card-artifacts-store-credentials-section": ("server", "File storage"),
    "card-otlp-export-section": ("server", "Monitoring"),
}
_SOURCE_CONNECTION_ACTIONS = (
    "source_connection.create",
    "source_connection.update",
    "source_connection.delete",
    "source_connection.secret.set",
    "source_connection.secret.clear",
)
_CONNECTION_CHANGED_BY: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "setting-ai-api-key": (("ai.key.update|ai",), ("ai.",)),
    "card-chat-section": (
        ("chat.secrets.update", "ai.key.update|chat.llm.gateway"),
        ("chat.provider", "chat.llm."),
    ),
    "card-source-keboola": (
        (
            "datasource.secret.set|datasource_secret:KEBOOLA_STORAGE_TOKEN",
            "datasource.secret.clear|datasource_secret:KEBOOLA_STORAGE_TOKEN",
            *(f"{a}|keboola" for a in _SOURCE_CONNECTION_ACTIONS),
        ),
        ("data_source.keboola.",),
    ),
    "card-source-bigquery": (
        (
            "datasource.secret.set|datasource_secret:BIGQUERY_SERVICE_ACCOUNT_JSON",
            "datasource.secret.clear|datasource_secret:BIGQUERY_SERVICE_ACCOUNT_JSON",
            *(f"{a}|bigquery" for a in _SOURCE_CONNECTION_ACTIONS),
        ),
        ("data_source.bigquery.",),
    ),
    "card-slack-secrets-section": (("slack.secret.set", "slack.secret.clear"), ("slack.",)),
    "card-jira-secrets-section": (("jira.secret.set", "jira.secret.clear"), ("jira.",)),
    "card-support-secrets-section": (("support.secret.set", "support.secret.clear"), ("support.",)),
    "card-artifacts-usage-telemetry-section": (
        ("artifact.usage_telemetry.headers.set", "artifact.usage_telemetry.headers.clear"),
        ("artifacts.usage_telemetry.",),
    ),
    "card-cfg-s-artifacts": (("ai.key.update|ai",), ("artifacts.code_review.", "ai.")),
    "card-sso-section": (
        (
            "sso.config.set",
            "sso.config.enable",
            "sso.config.disable",
            "sso.config.delete",
            "sso.secret.set",
            "sso.secret.delete",
        ),
        (),
    ),
    "card-group-sources-section": (
        (
            "group_source.config_update|group_source:okta",
            "group_source.key_rotate|group_source:okta",
            "group_source.enable|group_source:okta",
            "group_source.disable|group_source:okta",
            "group_source.state_change|group_source:okta",
        ),
        ("group_sources.okta.",),
    ),
    "card-entra-group-source-section": (
        (
            "group_source.config_update|group_source:entra",
            "group_source.secret_set|group_source:entra",
            "group_source.secret_clear|group_source:entra",
            "group_source.enable|group_source:entra",
            "group_source.disable|group_source:entra",
            "group_source.state_change|group_source:entra",
        ),
        ("group_sources.entra.",),
    ),
    "card-google-group-source-section": (
        (
            "group_source.config_update|group_source:google",
            "group_source.secret_set|group_source:google",
            "group_source.secret_clear|group_source:google",
            "group_source.enable|group_source:google",
            "group_source.disable|group_source:google",
            "group_source.state_change|group_source:google",
        ),
        ("group_sources.google.",),
    ),
    "card-artifacts-store-credentials-section": (
        ("artifact.store_credentials.set", "artifact.store_credentials.clear"),
        ("artifacts.object_store.",),
    ),
    "card-otlp-export-section": (
        ("observability.otlp_headers.set", "observability.otlp_headers.clear"),
        ("observability.otlp.",),
    ),
}
_CONNECTION_TEST_WINDOW_DAYS = 365
_CONNECTION_TEST_SCAN = 2000
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-./+=]{23,}")


def _scrub(text: str) -> str:
    return _TOKEN.sub("[hidden]", _EMAIL.sub("[email]", text))


_CONNECTION_ID = r"^[a-z0-9][a-z0-9_.:-]{0,63}$"


class ConnectionTestRecord(BaseModel):
    """One test the page ran. Only known connection cards are accepted, so the log can't fill
    up with ids no page shows."""

    connection: str = Field(pattern=_CONNECTION_ID, description="The connection card's id, e.g. card-chat-section")
    ok: bool
    text: str = Field(default="", max_length=300, description="The plain result shown to the admin")

    @field_validator("connection")
    @classmethod
    def _known_connection(cls, value: str) -> str:
        if value not in _CONNECTION_PLACES:
            raise ValueError("not a connection card on the server config page")
        return value

    fingerprint: str = Field(
        default="",
        pattern=r"^[a-z0-9]{0,32}$",
        description="Short hash of the non-secret settings the test ran against; a later change makes the result stale",
    )


class ConnectionTestResult(BaseModel):
    ok: bool
    text: str
    at: str
    by: str
    fingerprint: str = ""
    stale: bool = Field(default=False, description="This connection's key or settings were saved after the test")


class ConnectionTestsResponse(BaseModel):
    results: dict[str, ConnectionTestResult]


def record_connection_test(record: ConnectionTestRecord, user: dict[str, Any]) -> ConnectionTestResult:
    from src.audit_helpers import log_safe

    at = datetime.now(UTC)
    log_safe(
        user_id=user.get("id"),
        action=_CONNECTION_TEST,
        resource=f"connection:{record.connection}",
        params={
            "connection": record.connection,
            "ok": record.ok,
            "text": _scrub(record.text),
            "fingerprint": record.fingerprint,
        },
        result="success" if record.ok else "failure",
    )
    return ConnectionTestResult(
        ok=record.ok,
        text=_scrub(record.text),
        at=at.isoformat(),
        fingerprint=record.fingerprint,
        by=str(user.get("name") or user.get("email") or "an admin"),
    )


def build_connection_tests_response() -> ConnectionTestsResponse:
    from src.repositories import audit_repo

    since = datetime.now(UTC) - timedelta(days=_CONNECTION_TEST_WINDOW_DAYS)
    rows, _ = audit_repo().query(action=_CONNECTION_TEST, since=since, limit=_CONNECTION_TEST_SCAN)
    latest: dict[str, tuple[dict[str, Any], datetime, Any]] = {}
    for row in rows:
        params = _params(row)
        connection = params.get("connection")
        at = _aware(row.get("timestamp"))
        if isinstance(connection, str) and at is not None and connection not in latest:
            latest[connection] = (params, at, row.get("user_id"))
    names = _who({str(uid) for _, _, uid in latest.values() if uid})
    results = {
        connection: ConnectionTestResult(
            ok=bool(params.get("ok")),
            text=str(params.get("text") or ""),
            at=at.isoformat(),
            fingerprint=str(params.get("fingerprint") or ""),
            by=_name(names, uid),
        )
        for connection, (params, at, uid) in latest.items()
    }
    changes = _changes_since(results.values())
    for connection, result in results.items():
        tested_at = latest[connection][1]
        result.stale = any(at > tested_at and _changes_connection(connection, change) for at, change in changes)
    return ConnectionTestsResponse(results=results)


def _computers_area(chat_cfg: Any) -> AreaStatus:
    if not switch_value("computers"):
        return AreaStatus(status="off", summary="Off")
    if str(getattr(chat_cfg, "provider", "") or "") != "docker":
        return AreaStatus(
            status="warn",
            summary="On, but conversations run in computers only when the chat engine is docker",
        )
    from src.computers.runner_client import runner_client
    from src.computers.service import image_published
    from src.repositories import computers_repo

    try:
        probe = runner_client().probe()
    except Exception:
        return AreaStatus(
            status="warn",
            summary="On. The server is still setting computers up; the first one takes about half an hour",
        )
    if not image_published(probe):
        return AreaStatus(
            status="warn",
            summary="On, but the host has no computer image for this version yet. A computer whose machine still "
            "exists starts as usual; one that needs a new machine (a new computer, a Reset, or one with no machine "
            "yet) cannot start until the host has built the image in the background "
            "(log: /var/log/agnes-computer-image.log)",
        )
    try:
        rows = computers_repo().list_all()
    except Exception:
        return AreaStatus(status="ok", summary="On, ready")
    running = sum(1 for row in rows if row.get("status") == "running")
    return AreaStatus(
        status="ok",
        summary=f"On, {_plural(len(rows), 'computer')}, {running} running" if rows else "On, ready",
    )
