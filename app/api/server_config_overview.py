"""Read models behind the redesigned Server config page: the overview (what needs
attention, a one-line status per area, setup progress, pending restarts) and the
change history. Everything is computed from real checks and the audit log; nothing
is sampled or invented. Presentation (labels, areas) comes from
``app.api.server_config_layout``.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.api.server_config_layout import AREAS, FIELDS

Severity = Literal["bad", "warn"]
AreaState = Literal["ok", "warn", "bad", "off"]

logger = logging.getLogger(__name__)

_CONFIG_UPDATE = "instance_config.update"
_CHAT_SECRETS_UPDATE = "chat.secrets.update"
_CHAT_KEY_ITEM = "card:chat-section"
_PENDING_SCAN_LIMIT = 500
_HISTORY_WINDOW_DAYS = 365
_HISTORY_SCAN_CAP = 1000

# Card actions that change something, with the sentence the history shows. Reads and
# tests are not changes and stay out of the history.
_CARD_ACTIONS: dict[str, tuple[str, str]] = {
    "chat.secrets.update": ("chat", "Chat key: updated"),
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


class ServerConfigOverviewResponse(BaseModel):
    attention: list[AttentionItem]
    signin_methods: list[str] = []
    areas: dict[str, AreaStatus]
    setup: list[SetupStep]
    restart: RestartState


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


# --------------------------------------------------------------------------
# shared helpers
# --------------------------------------------------------------------------


def _aware(value: Any) -> datetime | None:
    """A row timestamp as an aware UTC datetime (DuckDB hands back naive UTC)."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _params(row: dict[str, Any]) -> dict[str, Any]:
    """Audit ``params`` as a dict: DuckDB returns a JSON string, Postgres a dict."""
    raw = row.get("params")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _diff_items(row: dict[str, Any]) -> list[dict[str, Any]]:
    diff = _params(row).get("diff")
    return [d for d in diff if isinstance(d, dict) and isinstance(d.get("path"), str)] if isinstance(diff, list) else []


def _field_for_path(path: str) -> tuple[str, dict[str, Any] | None]:
    """The layout key and entry a diff path belongs to. A deeper path (a leaf under a
    wildcard entry such as ``auth.google.*``) resolves to the closest entry above it."""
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


# --------------------------------------------------------------------------
# pending restart
# --------------------------------------------------------------------------


def _nested(path: list[str]) -> dict[str, Any]:
    out: Any = True
    for part in reversed(path):
        out = {part: out}
    return out


def _acked_restart(section: str, saved_at: datetime) -> bool:
    """Best effort, Postgres only: every process the section needs was asked to restart
    after the save and answered that it is restarting. DuckDB has no such table."""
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
    for req in requests:
        requested_at = _aware(req.get("requested_at"))
        if requested_at is None or requested_at <= saved_at:
            continue
        if any(isinstance(a, dict) and a.get("outcome") == "restarting" for a in req.get("acks") or []):
            covered.add(str(req.get("target")))
    return all(t in covered for t in targets)


def _same(a: Any, b: Any) -> bool:
    empty: tuple[Any, ...] = (None, "", [], {})
    return (a in empty and b in empty) or a == b


def compute_pending_restart(
    rows: list[dict[str, Any]], started_at: datetime, acks: bool = False
) -> list[PendingRestart]:
    """Settings saved since this process started whose save needs a restart to apply.

    Known limits: a change that was later reverted still shows until the restart;
    saves made before this API process started are assumed applied; other processes
    (scheduler, worker) may have started later than the API, which is only visible
    through the Postgres restart acknowledgements.
    """
    from app.api import admin

    def applied_by_start(at: datetime, section: str) -> bool:
        # This API process started after the save. That proves the change is live only for
        # sections that need nothing but the API restarted, or (without restart acks to
        # tell otherwise) on an all-in-one server where everything restarts together.
        targets = set(admin._SECTION_RESTART_TARGETS.get(section, ("api",)))
        return at <= started_at and (not acks or targets <= {"api"})

    found: dict[str, tuple[datetime, Any, str]] = {}  # key -> (saved_at, user_id, section)
    latest: dict[str, Any] = {}  # key -> value after the newest save
    live: dict[str, Any] = {}  # key -> value before the oldest save, i.e. what is running
    for row in rows:  # newest first, so the first sighting of a key is the latest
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
                # A map leaf ("x.headers.foo") belongs to its setting ("x.headers").
                resolved = _field_for_path(path)[0]
                key = resolved if resolved and not resolved.endswith(".*") else path
                if admin._effect_for_section(section, _nested(rest) if rest else {}) == "restart":
                    found.setdefault(key, (at, row.get("user_id"), section))
                    if key == path:  # whole values only; map leaves can't be compared this way
                        latest.setdefault(key, item.get("after"))
                        live[key] = item.get("before")

    names = _who({str(uid) for _, uid, _ in found.values() if uid})
    pending: list[PendingRestart] = []
    for key, (at, uid, section) in found.items():
        # Changed and changed back since the start: what runs already matches what's saved.
        if key in live and _same(live[key], latest.get(key)):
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
    # With restart acks (Postgres) look back further: a scheduler or worker change made
    # before this API process started is still pending until those processes restart.
    since = started_at - timedelta(days=7) if use_pg() else started_at
    try:
        rows, _ = audit_repo().query(
            action_in=[_CONFIG_UPDATE, _CHAT_SECRETS_UPDATE], since=since, limit=_PENDING_SCAN_LIMIT
        )
    except Exception:  # noqa: BLE001 - a broken audit read must not hide the rest of the overview
        rows = []
    return RestartState(
        can_restart=can_restart,
        reason=None if can_restart else "This server can't restart itself. Ask whoever runs it to restart Agnes.",
        last_started_at=started_at.isoformat(),
        pending=compute_pending_restart(rows, started_at, acks=use_pg()),
    )


# --------------------------------------------------------------------------
# checks
# --------------------------------------------------------------------------


def _chat_enabled(merged: dict[str, Any]) -> tuple[bool, SimpleNamespace]:
    from app.chat.config import _resolve_chat_enabled

    section = merged.get("chat")
    raw: dict[str, Any] = section if isinstance(section, dict) else {}
    enabled = _resolve_chat_enabled(raw)
    cfg = SimpleNamespace(
        enabled=enabled,
        provider=raw.get("provider") or "kai-agent",
        llm_auth=str((raw.get("llm") or {}).get("auth") or "api_key").lower(),
        llm_provider=str((raw.get("llm") or {}).get("provider") or "anthropic").lower(),
    )
    return enabled, cfg


def _slack_connected() -> bool:
    try:
        from services.slack_bot.secrets import SLACK_SECRET_NAMES
        from src.repositories import system_secrets_repo

        repo = system_secrets_repo()
        return any(os.environ.get(n) or repo.has(n) for n in SLACK_SECRET_NAMES)
    except Exception:  # noqa: BLE001 - presence probe
        return False


def _data_sources() -> list[str]:
    from app.web.router import _bigquery_credentialed, _keboola_credentialed

    out: list[str] = []
    for name, probe in (("Keboola", _keboola_credentialed), ("BigQuery", _bigquery_credentialed)):
        try:
            connected = bool(probe())
        except Exception:  # noqa: BLE001 - presence probe
            connected = False
        if connected:
            out.append(name)
    return out


def _ai_key_saved() -> bool:
    """A key saved for the AI features in the instance config (``ai.api_key``, or the legacy
    ``ai.anthropic_api_key``), already resolved from any ``${ENV}`` reference."""
    from app.instance_config import get_value

    for leaf in ("api_key", "anthropic_api_key"):
        value = get_value("ai", leaf, default="")
        if isinstance(value, str) and value.strip() and not value.strip().startswith("${"):
            return True
    return False


def _model_name(model_id: str) -> str:
    """ "claude-haiku-4-5-20251001" -> "Claude Haiku 4.5", the way the AI page names it."""
    m = re.match(r"^claude-([a-z]+)-(\d+)(?:-(\d+))?(?:-\d{8})?$", model_id, re.IGNORECASE)
    if not m:
        return model_id
    return f"Claude {m.group(1).capitalize()} {m.group(2)}{'.' + m.group(3) if m.group(3) else ''}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _money(value: Any) -> str:
    try:
        return f"${float(value):g}"
    except (TypeError, ValueError):
        return "No limit set"


def build_overview_response() -> ServerConfigOverviewResponse:
    from app.api import admin
    from app.auth._common import smtp_configured
    from app.auth.provider_registry import probe_providers, provider_allowed
    from app.auth.providers import google
    from app.chat.readiness import secret_status
    from app.instance_config import get_allowed_domains, get_guardrails_llm_provider_ready, get_value

    # One failing probe must not take the whole overview down, and must not read as
    # "all good" either: it becomes a "couldn't check" item instead.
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
    # The AI features read the key saved on this page (ai.api_key) first and the server's
    # environment second, so either one counts as a key being there.
    ai_ready = bool(check("the AI key", lambda: _ai_key_saved() or get_guardrails_llm_provider_ready(), True))
    email_ready = bool(check("email", smtp_configured, True))
    chat_on, chat_cfg = _chat_enabled(merged)
    chat_key_set = bool(
        check("the chat key", lambda: secret_status(chat_cfg)["secrets"]["anthropic_api_key"]["set"], True)
    )
    chat_no_key = chat_on and chat_cfg.llm_provider != "vertex" and chat_cfg.llm_auth != "workload_identity"
    chat_no_key = chat_no_key and not chat_key_set
    sources = _data_sources()
    slack = _slack_connected()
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
    if not email_ready:
        attention.append(
            AttentionItem(
                id="email_relay",
                severity="warn",
                text="Agnes can't send email, so invitations and reminders won't arrive. "
                "The mail server is set up by whoever runs the server.",
                action="See what's needed",
                area="integrations",
                target="email.from_address",
            )
        )
    for connection, result in check("connection tests", lambda: build_connection_tests_response().results, {}).items():
        place = _CONNECTION_PLACES.get(connection)
        if result.ok or place is None:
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
    if chat_no_key:
        attention.append(
            AttentionItem(
                id="chat_no_key",
                severity="warn",
                text="Chat is on but has no AI key.",
                action="Add the chat key",
                area="chat",
                target=_CHAT_KEY_ITEM,
            )
        )

    # -- area summaries --------------------------------------------------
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
    if ai_ready:
        areas["ai"] = AreaStatus(
            status="ok", summary=f"{provider_name}, {_model_name(str(model))}" if model else provider_name
        )
    else:
        areas["ai"] = AreaStatus(status="bad", summary="AI key missing")

    if "chat.enabled" in pending_keys:
        areas["chat"] = AreaStatus(status="warn", summary="On after restart" if chat_on else "Off after restart")
    elif not chat_on:
        needs_key = chat_cfg.llm_provider != "vertex" and chat_cfg.llm_auth != "workload_identity"
        areas["chat"] = AreaStatus(
            status="off",
            summary="Off. Needs its own AI key before it can work" if needs_key and not chat_key_set else "Off",
        )
    elif chat_no_key:
        areas["chat"] = AreaStatus(status="warn", summary="On, but has no key")
    else:
        areas["chat"] = AreaStatus(status="ok", summary="On")

    spend = get_value("chat", "daily_anthropic_spend_usd", default=20.0)
    areas["costs"] = AreaStatus(status="ok", summary=f"{_money(spend)} per person a day")

    chosen = str(get_value("data_source", "type", default="local") or "local")
    chosen_name = {"keboola": "Keboola", "bigquery": "BigQuery"}.get(chosen)
    if sources:
        # Address and key are there; whether they work is only known from the card's test.
        areas["data"] = AreaStatus(status="ok", summary=" and ".join(sources) + " set up")
    elif chosen_name:
        # Picked as the main source, but its credentials aren't there yet.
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

    parts = (["Slack connected"] if slack else []) + ([] if email_ready else ["Email can't send"])
    if parts:
        areas["integrations"] = AreaStatus(status="ok" if slack and email_ready else "warn", summary=", ".join(parts))
    else:
        areas["integrations"] = AreaStatus(status="off", summary="Email works, nothing else connected")

    days = get_value("retention", "session_transcripts_days", default=0)
    try:
        days_n = int(days or 0)
    except (TypeError, ValueError):
        days_n = 0
    if days_n <= 0:
        areas["privacy"] = AreaStatus(status="off", summary="Conversations kept forever")
    else:
        areas["privacy"] = AreaStatus(status="ok", summary=f"Conversations kept {_plural(days_n, 'day')}")

    instance_name = str(get_value("instance", "name", default="") or "").strip()
    areas["look"] = AreaStatus(status="ok" if instance_name else "off", summary=instance_name or "No company name set")

    areas["server"] = (
        AreaStatus(status="warn", summary="Restart needed")
        if restart.pending
        else AreaStatus(status="ok", summary="Running")
    )
    for area in AREAS:  # every area is always present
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
            # Only a limit someone chose counts; the built-in default doesn't.
            done=(merged.get("chat") or {}).get("daily_anthropic_spend_usd") is not None,
            area="costs",
            target="chat.daily_anthropic_spend_usd",
        ),
        SetupStep(
            id="chat_on",
            label="Turn on chat",
            done=bool(chat_on and not chat_no_key),
            area="chat",
            # Without the chat key, turning chat on doesn't help; send people to the key first.
            target="chat.enabled" if chat_key_set else _CHAT_KEY_ITEM,
        ),
    ]

    return ServerConfigOverviewResponse(
        attention=attention, signin_methods=offered, areas=areas, setup=setup, restart=restart
    )


# --------------------------------------------------------------------------
# history
# --------------------------------------------------------------------------

_SECRET_MASKS = ("***", "<empty>")


def _fmt_value(value: Any, meta: dict[str, Any] | None) -> str:
    labels = (meta or {}).get("option_labels") or {}
    if isinstance(value, bool):
        return "on" if value else "off"
    if value in (None, "", [], {}):
        return "not set"
    if isinstance(value, list):
        if any(isinstance(v, dict | list) for v in value):
            return "changed"  # nested values can hold secrets; never print them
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
        text = f"{(value / scale) if scale else value:g}"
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
    """The layout key a diff path belongs to, when there is one setting to link to."""
    key, meta = _field_for_path(path)
    return key if meta is not None and not key.endswith(".*") else None


def _row_changes(row: dict[str, Any]) -> list[HistoryChange]:
    """Each line of one audit row, with its area and (for settings) the key to link to."""
    if row.get("action") == _CONFIG_UPDATE:
        return [
            HistoryChange(text=_diff_sentence(i), area=_area_for_path(i["path"]), key=_setting_key(i["path"]))
            for i in _diff_items(row)
        ]
    return [HistoryChange(text=sentence, area=area) for area, sentence in _row_items(row)]


def _row_items(row: dict[str, Any]) -> list[tuple[str, str]]:
    """``(area, sentence)`` pairs for one audit row."""
    action = row.get("action")
    if action == _CONFIG_UPDATE:
        return [(_area_for_path(i["path"]), _diff_sentence(i)) for i in _diff_items(row)]
    if action in _CARD_ACTIONS:
        area, sentence = _CARD_ACTIONS[str(action)]
        if action == "process.restart.request":
            target = _params(row).get("target")
            if target:
                sentence = f"Restart requested: {target}"
        return [(area, sentence)]
    return []


def build_history_response(area: str | None = None, limit: int = 50) -> ServerConfigHistoryResponse:
    from src.repositories import audit_repo

    since = datetime.now(UTC) - timedelta(days=_HISTORY_WINDOW_DAYS)
    # Empty and filtered-out rows are skipped, so read more than asked for.
    fetch = min(_HISTORY_SCAN_CAP, limit * 10 if area else limit * 3)
    rows, _ = audit_repo().query(action_in=HISTORY_ACTIONS, since=since, limit=fetch)

    built: list[tuple[dict[str, Any], datetime, list[tuple[str, str]]]] = []
    for row in rows:
        at = _aware(row.get("timestamp"))
        pairs = _row_items(row)
        if at is None or not pairs:
            continue
        if area and not any(a == area for a, _ in pairs):
            continue
        built.append((row, at, pairs))
        if len(built) >= limit:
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


# --------------------------------------------------------------------------
# connection test results
# --------------------------------------------------------------------------
#
# The page's connection cards test a connection (a key, an address) and the
# result is recorded as an audit row, so "Working, checked 2 days ago" survives
# a reload and is the same for every admin. No new table: the audit log is
# already on both backends and already the record of who did what.

_CONNECTION_TEST = "connection.test"

# Where each connection card lives and what it's called, for a failed test on the overview.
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
    "card-artifacts-store-credentials-section": ("server", "File storage"),
    "card-otlp-export-section": ("server", "Monitoring"),
}
_CONNECTION_TEST_WINDOW_DAYS = 365
_CONNECTION_TEST_SCAN = 2000
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


# Anything shaped like a key or token: long unbroken runs of letters, digits and -_./+=
# (e.g. "sk-ant-…", "xoxb-…", a pasted JWT). Plain sentences never have runs this long.
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-./+=]{23,}")


def _scrub(text: str) -> str:
    """Results are shown to every admin and kept in the audit log: no emails, nothing key-like."""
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
    """The latest recorded test per connection."""
    from src.repositories import audit_repo

    since = datetime.now(UTC) - timedelta(days=_CONNECTION_TEST_WINDOW_DAYS)
    rows, _ = audit_repo().query(action=_CONNECTION_TEST, since=since, limit=_CONNECTION_TEST_SCAN)
    latest: dict[str, tuple[dict[str, Any], datetime, Any]] = {}
    for row in rows:  # newest first, so the first sighting of a connection is its latest test
        params = _params(row)
        connection = params.get("connection")
        at = _aware(row.get("timestamp"))
        if isinstance(connection, str) and at is not None and connection not in latest:
            latest[connection] = (params, at, row.get("user_id"))
    names = _who({str(uid) for _, _, uid in latest.values() if uid})
    return ConnectionTestsResponse(
        results={
            connection: ConnectionTestResult(
                ok=bool(params.get("ok")),
                text=str(params.get("text") or ""),
                at=at.isoformat(),
                fingerprint=str(params.get("fingerprint") or ""),
                by=_name(names, uid),
            )
            for connection, (params, at, uid) in latest.items()
        }
    )
