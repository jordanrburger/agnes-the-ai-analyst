from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any, Literal, cast

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, Field

from app.api.server_config_layout import AREAS, CARDS, FIELDS, card_shown, only_when
from app.instance_config import with_brand, with_brand_deep
from src.artifacts import search_preset

logger = logging.getLogger(__name__)

SettingKind = Literal["text", "integer", "number", "toggle", "select", "list", "map", "json", "secret", "readonly"]
SettingSource = Literal["default", "changed", "config_file", "env"]
Effect = Literal["live", "restart", "deploy"]

_MISSING = object()

_REGISTRY_KINDS: dict[str, SettingKind] = {
    "string": "text",
    "int": "integer",
    "float": "number",
    "bool": "toggle",
    "select": "select",
    "array": "list",
    "map": "map",
    "secret": "secret",
    "object": "json",
}

_SWITCH_KINDS: dict[str, SettingKind] = {"bool": "toggle", "int": "integer", "select": "select"}

_UNREGISTERED_KINDS: dict[str, tuple[SettingKind, list[str] | None]] = {
    "ai.provider": ("select", ["anthropic", "openai_compat", "vertex"]),
    "ai.api_key": ("secret", None),
    "auth.providers": ("list", None),
    "instance.overview": ("text", None),
}

_SUMMARY_LIMIT = 120


class SettingsArea(BaseModel):
    id: str
    name: str
    about: str
    operator: bool


class SettingsCard(BaseModel):
    card_id: str
    title: str
    area: str
    group: str
    items: list[str]
    href: str


class OnlyWhen(BaseModel):
    key: str
    values: list[str | bool]


class SettingEntry(BaseModel):
    key: str
    section: str
    path: list[str]
    label: str
    help: str | None = None
    area: str
    group: str
    essential: int | None = None
    control: str | None = None
    option_labels: dict[str, list[str]] | None = None
    unavailable_options: dict[str, str] | None = None
    tier: Literal["basic", "advanced"]
    kind: SettingKind
    options: list[str] | None = None
    unit: str | None = None
    display_scale: int | None = None
    value: Any = None
    default: Any = None
    source: SettingSource
    env_var: str | None = None
    locked: bool = False
    lock_reason: str | None = None
    effect: Effect
    needs_confirmation: bool = False
    secret_set: bool | None = None
    only_when: OnlyWhen | None = None
    overridden: bool = False
    reset_value: Any = None
    reset_source: Literal["default", "config_file"] = "default"


class StoredConfigIssue(BaseModel):
    path: list[str]
    problem: Literal["unknown", "invalid"]


class ServerConfigSettingsResponse(BaseModel):
    areas: list[SettingsArea]
    settings: list[SettingEntry]
    cards: list[SettingsCard]
    stored_issues: list[StoredConfigIssue] = Field(default_factory=list)


class ServerConfigUpdateResponse(BaseModel):
    status: Literal["ok"]
    restart_required: bool
    sections_effect: dict[str, Effect]
    restart_targets: list[str]
    sections_updated: list[str]
    diff_count: int
    danger_fields: list[str]
    warnings: list[str] = []


def _dig(tree: Any, path: list[str]) -> Any:
    node = tree
    for part in path:
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


def _nested(path: list[str], value: Any) -> dict[str, Any]:
    out: Any = value
    for part in reversed(path):
        out = {part: out}
    return out


def _walk_registry(known: dict[str, Any]) -> dict[str, dict[str, Any]]:
    leaves: dict[str, dict[str, Any]] = {}

    def walk(prefix: list[str], fields: dict[str, Any]) -> None:
        for name, spec in fields.items():
            here = [*prefix, name]
            if spec.get("kind") == "object" and isinstance(spec.get("fields"), dict):
                walk(here, spec["fields"])
            else:
                leaves[".".join(here)] = spec

    for section, fields in known.items():
        walk([section], fields)
    return leaves


def _ai_provider_options(options: list[str]) -> list[str]:
    from connectors.llm.runtime import RUNTIME_ONLY_PROVIDERS, runtime_enabled

    if not runtime_enabled():
        return options
    return [*options, *sorted(RUNTIME_ONLY_PROVIDERS - set(options))]


_GROUP_LIST_SETTINGS = frozenset(
    {
        "session_telemetry.required_for_groups",
        "corporate_memory_v2.knowledge_groups",
        "people.hidden_groups",
        "people.unlisted_groups",
    }
)


def _group_option_labels() -> dict[str, list[str]]:
    from app.auth.group_sources import group_labels
    from app.auth.super_admin import is_super_admin_group
    from src.repositories import user_groups_repo

    rows = sorted(
        (g for g in user_groups_repo().list_all() or [] if not is_super_admin_group(g)),
        key=lambda g: group_labels.group_label(g).casefold(),
    )
    return {str(g["name"]): [group_labels.group_label(g), group_labels.directory_name(g) or ""] for g in rows}


_PEOPLE_GROUP_SETTINGS = frozenset({"people.hidden_groups", "people.unlisted_groups"})


def _with_stored_group_ids(labels: dict[str, list[str]], stored: object) -> dict[str, list[str]]:
    from app.auth.group_sources import group_labels
    from app.auth.super_admin import is_super_admin_group
    from src.repositories import user_groups_repo

    if not isinstance(stored, list):
        return labels
    out = dict(labels)
    repo = user_groups_repo()
    for entry in stored:
        if not isinstance(entry, str) or entry in out:
            continue
        group = repo.get(entry)
        if group and not is_super_admin_group(group):
            out[entry] = [group_labels.group_label(group), group_labels.directory_name(group) or ""]
    return out


_TOOL_LIST_SETTINGS = frozenset({"mcp_edge_identity.tool_allowlist"})
TOOL_GROUP_ADMIN = "Admin tools"
TOOL_CHANGES_MARK = "Can change data"
_TOOL_SUMMARY_MAX = 160


def _tool_summary(text: object, changes: bool = False) -> str:
    lines = str(text or "").split(" Full contract:", 1)[0].strip().splitlines()
    sentence = re.split(r"(?<=[.!?])\s", lines[0].strip(), maxsplit=1)[0] if lines else ""
    if len(sentence) > _TOOL_SUMMARY_MAX:
        sentence = sentence[: _TOOL_SUMMARY_MAX - 1].rstrip() + "…"
    if not changes:
        return sentence
    return f"{TOOL_CHANGES_MARK} · {sentence}" if sentence else TOOL_CHANGES_MARK


def _tool_option_labels() -> dict[str, list[str]]:
    from app.api import mcp_http
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES, feature_hidden_tool_names
    from app.api.mcp.tools_generator import passthrough_catalog
    from src.mcp_catalog import own_display_name

    try:
        hidden = feature_hidden_tool_names()
        labels: dict[str, list[str]] = {}
        for tool in sorted(mcp_http.mcp._tool_manager.list_tools(), key=lambda t: t.name):
            if tool.name in hidden:
                continue
            changes = not (tool.annotations and tool.annotations.read_only_hint)
            admin = tool.name in ADMIN_TOOL_NAMES
            labels[tool.name] = [
                tool.name,
                _tool_summary(with_brand(tool.description or ""), changes),
                TOOL_GROUP_ADMIN if admin else "",
                "admin" if admin else "agnes",
            ]
        catalog = passthrough_catalog(lambda name: name in labels)
        for name, row in sorted(catalog.serveable.items()):
            source_id = str(row.get("source_id") or "")
            source = catalog.sources.get(source_id) or {}
            source_name = own_display_name(source) or str(source.get("name") or source_id)
            labels[name] = [
                name,
                _tool_summary(row.get("description"), bool(row.get("mutating"))),
                source_name,
                "connection",
            ]
        return labels
    except Exception:
        logger.warning("server config: could not list the MCP tools for the tool picker", exc_info=True)
        return {}


def _option_values(options: Any) -> list[str] | None:
    if not options:
        return None
    return [str(o["value"]) if isinstance(o, dict) and "value" in o else str(o) for o in options]


def _kind_from_value(value: Any) -> SettingKind:
    if isinstance(value, bool):
        return "toggle"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "json"
    return "text"


def _safe_value(kind: SettingKind, value: Any, leaf: str) -> Any:
    from app.api.admin import _redact

    if kind == "secret" or value is _MISSING:
        return None
    return _redact(value, leaf)


def _env_name(leaf: str, unresolved: Any) -> str | None:
    from app.api import admin

    if not admin._is_env_name_key(leaf):
        return None
    if admin._is_valid_env_name_value(unresolved) or admin._looks_like_env_ref(unresolved):
        return str(unresolved)
    return None


def _summary(tree: Any, path: list[str]) -> str:
    node = _dig(tree, path)
    if not isinstance(node, dict) or not node:
        return "Not set"
    text = "Keys set: " + ", ".join(sorted(str(k) for k in node))
    return text if len(text) <= _SUMMARY_LIMIT else text[: _SUMMARY_LIMIT - 1] + "…"


def _env_reason(env_var: str) -> str:
    return f"Set by the {env_var} environment variable"


def _load_static_config() -> dict:
    from app.instance_config import normalize_renamed_feature_keys
    from config.loader import CONFIG_DIR

    for path in (CONFIG_DIR / "instance.yaml", Path("./config/instance.yaml")):
        if not path.exists():
            continue
        try:
            loaded = yaml.safe_load(path.read_text())
        except (OSError, yaml.YAMLError):
            return {}
        return normalize_renamed_feature_keys(loaded) if isinstance(loaded, dict) else {}
    return {}


def build_settings_response() -> ServerConfigSettingsResponse:
    from app.api import admin
    from app.switches import SWITCHES
    from src.overlay_merge import REVIEWED_MANIFESTS_PATH

    registry = _walk_registry(admin._known_fields_resolved())
    switches = {tuple(s.config_keys): s for s in SWITCHES if s.config_keys}
    inventory = {entry["name"]: entry for entry in admin._feature_flags_inventory()}
    merged = admin._load_current_instance_yaml()
    overlay = admin._load_raw_overlay()
    static = _load_static_config()
    stored_issues = admin._stored_config_issues(overlay)
    invalid_paths = {tuple(issue.path) for issue in stored_issues if issue.problem == "invalid"}
    editable = set(admin._EDITABLE_SECTIONS)

    settings: list[SettingEntry] = []
    group_option_labels: dict[str, list[str]] | None = None
    tool_option_labels: dict[str, list[str]] | None = None
    for key, meta in FIELDS.items():
        if meta.get("hidden"):
            continue
        parts = key.split(".")
        wildcard = parts[-1] == "*"
        path = parts[1:-1] if wildcard else parts[1:]
        section = parts[0]
        spec = registry.get(key)
        switch = None if wildcard else switches.get(tuple(parts))
        in_merged = _dig(merged, parts[:-1] if wildcard else parts)
        raw_value = in_merged
        if key == "corporate_memory_v2.auto_audience_hints" and tuple(parts) in invalid_paths:
            from app.instance_config import _memory_auto_audience_hints

            raw_value = list(_memory_auto_audience_hints())

        options: list[str] | None = None
        default: Any = None
        env_var: str | None = None
        locked = False
        lock_reason: str | None = None
        pinned = False
        secret_set: bool | None = None

        if wildcard:
            kind: SettingKind = "readonly"
        elif spec is not None:
            kind = _REGISTRY_KINDS.get(spec.get("kind", "string"), "text")
            options = _option_values(spec.get("options"))
            default = spec.get("default")
        elif switch is not None:
            kind = _SWITCH_KINDS.get(switch.kind, "text")
            options = list(switch.options) or None
        elif key in _UNREGISTERED_KINDS:
            kind, options = _UNREGISTERED_KINDS[key]
            if key == "ai.provider":
                options = _ai_provider_options(options or [])
        else:
            kind = _kind_from_value(raw_value) if raw_value is not _MISSING else "text"

        if switch is not None:
            options = options or (list(switch.options) or None)
            default = switch.default if default is None else default
            if switch.name == "scan_ocr":
                from src.ingest.scan_ocr import scan_ocr_default

                default = scan_ocr_default()
            entry = inventory.get(switch.name)
            if entry is not None:
                if "value_label" in entry:
                    label = entry["value_label"]
                    raw_value = int(label) if switch.kind == "int" and str(label).lstrip("-").isdigit() else label
                else:
                    raw_value = entry["effective"]
                source_hint = entry["source"]
                if source_hint == "env":
                    pinned = True
                    env_var = switch.env_var
                if not entry["editable"]:
                    locked = True
                    lock_reason = entry["lock_reason"] or "Not editable here"
        if spec is not None and spec.get("env_locked"):
            pinned = True
            env_var = spec.get("env_var")
            raw_value = spec.get("default")

        if wildcard and section == "auth" and path == ["google"] and os.environ.get("GOOGLE_CLIENT_ID"):
            pinned = True
            env_var = "GOOGLE_CLIENT_ID"

        if key == "email.from_address":
            sender_env = next((v for v in ("SMTP_FROM", "EMAIL_FROM_ADDRESS") if os.environ.get(v)), None)
            if sender_env:
                pinned = True
                env_var = sender_env
                raw_value = os.environ[sender_env]

        if pinned and env_var:
            locked = True
            lock_reason = _env_reason(env_var)

        if section not in editable and not locked:
            locked = True
            lock_reason = "Not editable from this page"

        if wildcard:
            value: Any = "Set by the server environment" if pinned else _summary(merged, parts[:-1])
            if not locked:
                locked = True
                lock_reason = "Not editable on this page"
        else:
            if raw_value is _MISSING:
                raw_value = default
            value = _safe_value(kind, raw_value, parts[-1])
            in_overlay = _dig(overlay, parts)
            in_file = _dig(static, parts)
            unresolved = (
                in_overlay
                if in_overlay is not _MISSING
                else in_file
                if in_file is not _MISSING
                else default
                if in_merged is _MISSING
                else _MISSING
            )
            if (name := _env_name(parts[-1], unresolved)) is not None:
                value = name

        if kind == "secret":
            secret_set = admin._is_meaningfully_set(None if in_merged is _MISSING else in_merged)
            default = None

        overridden = not wildcard and _dig(overlay, parts) is not _MISSING
        in_static = _MISSING if wildcard or tuple(parts) == REVIEWED_MANIFESTS_PATH else _dig(static, parts)
        reset_source: Literal["default", "config_file"] = "config_file" if in_static is not _MISSING else "default"
        reset_raw = in_static if in_static is not _MISSING else default

        if pinned:
            source: SettingSource = "env"
        elif _dig(overlay, parts[:-1] if wildcard else parts) is not _MISSING:
            source = "changed"
        elif in_merged is not _MISSING and in_merged not in (None, "", [], {}):
            source = "config_file"
        else:
            source = "default"

        patch = _nested(path, True) if path else {}
        effect = admin._effect_for_section(section, patch)
        danger_fields = admin._DANGER_FIELDS.get(section, ())
        needs_confirmation = section in admin._DANGER_SECTIONS or (bool(path) and path[0] in danger_fields)

        option_labels = meta.get("option_labels")
        if key in _GROUP_LIST_SETTINGS:
            group_option_labels = group_option_labels or _group_option_labels()
            option_labels = group_option_labels
            if key in _PEOPLE_GROUP_SETTINGS:
                option_labels = _with_stored_group_ids(option_labels, value)
        if key in _TOOL_LIST_SETTINGS:
            tool_option_labels = tool_option_labels if tool_option_labels is not None else _tool_option_labels()
            option_labels = tool_option_labels or None
        unavailable_options: dict[str, str] | None = None
        if key == "search.embeddings.builtin_model":
            search = merged.get("search")
            if search_preset.in_use(search):
                value = search_preset.CHOICE
                set_here = _dig(overlay, ["search", "embeddings", "url"]) is not _MISSING
                source = "changed" if set_here else "config_file"
            if reason := search_preset.unavailable_reason(search):
                if search_preset.still_applied(search):
                    reason = search_preset.STILL_IN_USE
                unavailable_options = {search_preset.CHOICE: reason}
        settings.append(
            SettingEntry(
                key=key,
                section=section,
                path=path,
                label=with_brand(meta["label"]),
                help=with_brand(help_text) if (help_text := meta.get("help")) else help_text,
                area=meta["area"],
                group=meta["group"],
                essential=meta.get("essential"),
                control=meta.get("control"),
                option_labels=option_labels,
                unavailable_options=unavailable_options,
                tier=cast(Literal["basic", "advanced"], meta["tier"]),
                kind=kind,
                options=options,
                unit=meta.get("unit"),
                display_scale=meta.get("display_scale"),
                value=value,
                default=_safe_value(kind, default, parts[-1]) if default is not None else None,
                source=source,
                env_var=env_var,
                locked=locked,
                lock_reason=lock_reason,
                effect=cast(Effect, effect),
                needs_confirmation=needs_confirmation,
                secret_set=secret_set,
                only_when=OnlyWhen(**rule) if (rule := only_when(key)) else None,
                overridden=overridden,
                reset_value=None
                if kind == "secret" or reset_raw is None
                else _env_name(parts[-1], reset_raw) or _safe_value(kind, reset_raw, parts[-1]),
                reset_source=reset_source,
            )
        )

    cards = [
        SettingsCard(
            **with_brand_deep(card),
            href="/admin/initial-workspace"
            if card["card_id"] == "iw-section"
            else f"/admin/server-config/{card['area']}#card-{card['card_id']}",
        )
        for card in CARDS
        if card_shown(card["card_id"])
    ]
    areas = [SettingsArea(**with_brand_deep(area)) for area in AREAS]
    return ServerConfigSettingsResponse(
        areas=areas, settings=_operator_groups_last(settings), cards=cards, stored_issues=stored_issues
    )


def _operator_groups_last(settings: list[SettingEntry]) -> list[SettingEntry]:
    area_names = [area["name"] for area in AREAS]
    operator_areas = {area["id"] for area in AREAS if area["operator"]}

    def rank(entry: SettingEntry) -> int:
        if entry.area not in operator_areas or entry.group not in area_names:
            return 0
        return 1 + area_names.index(entry.group)

    return sorted(settings, key=rank)
