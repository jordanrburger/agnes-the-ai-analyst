from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from src.llm_vertex_labels import (
    FIXED_LABELS,
    GCP_PROJECT_ID_LABEL,
    GCP_PROJECT_NUMBER_LABEL,
    HOSTNAME_LABEL,
    INSTANCE_LABEL,
    MAX_LABELS,
    RESERVED_LABELS,
    WORKLOAD_LABEL,
    build_labels,
    sanitize_label_key,
    sanitize_label_value,
)

_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_LABEL_KEY = re.compile(r"[a-z][a-z0-9_-]{0,62}")
_LABEL_VALUE = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")
_MAX_EXTRA_LABELS = MAX_LABELS - len(FIXED_LABELS)
LABELS_SWITCH_KEY = "vertex_request_labels"
_OVERLAY_ONLY_SECTIONS = frozenset({"chat"})
_MODEL_ID = re.compile(r"claude-[a-z0-9]+(?:-[a-z0-9]+)*(?:@[a-z0-9]+)?")
_MAX_MODEL_ID_CHARS = 100
_FILL_IF_UNSET = ("model", "background_model")


class LlmProvisionVertex(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    region: str

    @field_validator("project_id")
    @classmethod
    def _project_id(cls, value: str) -> str:
        if not _PROJECT_ID.fullmatch(value):
            raise ValueError("a Google Cloud project id: 6-30 lowercase letters, digits and hyphens")
        return value

    @field_validator("region")
    @classmethod
    def _region(cls, value: str) -> str:
        from connectors.llm.vertex_provider import is_valid_vertex_region

        if value != value.strip().lower() or not is_valid_vertex_region(value):
            raise ValueError("a Vertex region such as eu, us, global or europe-west1")
        return value


class LlmProvisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["vertex"]
    vertex: LlmProvisionVertex
    request_labels: dict[str, str] | None = Field(default=None, max_length=_MAX_EXTRA_LABELS)
    instance_slug: str | SkipJsonSchema[None] = Field(default=None, max_length=63)
    chat_enabled: Literal[True] | SkipJsonSchema[None] = None
    model: str | SkipJsonSchema[None] = Field(default=None, max_length=_MAX_MODEL_ID_CHARS)
    background_model: str | SkipJsonSchema[None] = Field(default=None, max_length=_MAX_MODEL_ID_CHARS)

    @model_validator(mode="before")
    @classmethod
    def _no_explicit_nulls(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        if "chat_enabled" in data and data["chat_enabled"] is not True:
            raise ValueError("chat_enabled accepts only true; turning chat off is an admin action")
        if "instance_slug" in data and not isinstance(data["instance_slug"], str):
            raise ValueError("instance_slug must be a string; leave it out to keep the current slug")
        for key in _FILL_IF_UNSET:
            if key in data and not isinstance(data[key], str):
                raise ValueError(f"{key} must be a Claude model id; leave it out to keep the current model")
        return data

    @field_validator("model", "background_model")
    @classmethod
    def _model_id(cls, value: str | None) -> str | None:
        if value is not None and not _MODEL_ID.fullmatch(value):
            raise ValueError("a Claude model id such as claude-opus-5-5, optionally with @<version>")
        return value

    @field_validator("instance_slug")
    @classmethod
    def _instance_slug(cls, value: str | None) -> str | None:
        from app.instance_config import is_valid_instance_slug

        if value is not None and not is_valid_instance_slug(value):
            raise ValueError(
                "instance_slug must be 1-63 lower-case letters, digits and hyphens, starting with a letter "
                "and not ending with a hyphen"
            )
        return value

    @field_validator("request_labels")
    @classmethod
    def _labels(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is None:
            return None
        for key, label in value.items():
            if not _LABEL_KEY.fullmatch(key) or key in RESERVED_LABELS:
                raise ValueError(
                    f"label key {key!r} must match [a-z][a-z0-9_-]{{0,62}} and not be one of "
                    f"{', '.join(sorted(RESERVED_LABELS))}"
                )
            if not _LABEL_VALUE.fullmatch(label):
                raise ValueError(
                    f"label {key!r} must have a value of 1-63 lowercase letters, digits, _ or -, not starting or ending with -"
                )
        return value


class LabelsRefused(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class LlmProvisionResult(BaseModel):
    changed: bool
    restart_required: bool


def sections_for(body: LlmProvisionBody) -> dict[str, dict[str, Any]]:
    vertex = {"project_id": body.vertex.project_id, "region": body.vertex.region}
    ai_vertex: dict[str, Any] = dict(vertex)
    sections: dict[str, dict[str, Any]] = {
        "chat": {"llm": {"provider": body.provider, "vertex": dict(vertex)}},
        "ai": {"provider": body.provider, "vertex": ai_vertex},
    }
    if body.chat_enabled:
        sections["chat"]["enabled"] = True
    if body.instance_slug is not None:
        sections["instance"] = {"slug": body.instance_slug}
    if body.request_labels is not None:
        ai_vertex["request_labels"] = dict(body.request_labels)
    if body.request_labels is not None or body.instance_slug is not None:
        sections["features"] = {LABELS_SWITCH_KEY: True}
    return sections


def _pending(patch: dict[str, Any], current: Any) -> dict[str, Any]:
    current = current if isinstance(current, dict) else {}
    out: dict[str, Any] = {}
    for key, value in patch.items():
        if isinstance(value, dict):
            nested = _pending(value, current.get(key))
            if nested:
                out[key] = nested
        elif value != current.get(key):
            out[key] = value
    return out


def _admin_turned_chat_off(overlay: dict[str, Any]) -> bool:
    from app.instance_config import coerce_flag_value

    chat = overlay.get("chat")
    if not isinstance(chat, dict) or chat.get("enabled") is None:
        return False
    return coerce_flag_value(chat["enabled"], default=False) is False


def _unset(config: dict[str, Any], *path: str) -> bool:
    node: Any = config
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return not (isinstance(node, str) and node.strip())


def _fill_if_unset(
    sections: dict[str, dict[str, Any]], body: LlmProvisionBody, snapshot: dict[str, Any]
) -> dict[str, str]:
    outcomes = {key: "not_requested" for key in _FILL_IF_UNSET}
    if body.model is not None:
        filled = False
        if _unset(snapshot, "chat", "llm", "model"):
            sections["chat"]["llm"]["model"] = body.model
            filled = True
        if _unset(snapshot, "ai", "model"):
            sections["ai"]["model"] = body.model
            filled = True
        outcomes["model"] = "applied" if filled else "kept_existing"
    if body.background_model is not None:
        if _unset(snapshot, "chat", "vertex_background_model"):
            sections["chat"]["vertex_background_model"] = body.background_model
            outcomes["background_model"] = "applied"
        else:
            outcomes["background_model"] = "kept_existing"
    return outcomes


def _check_labels(body: LlmProvisionBody, snapshot: dict[str, Any]) -> None:
    if body.request_labels is None:
        return
    node: Any = snapshot
    for key in ("ai", "vertex", "request_labels"):
        node = node.get(key) if isinstance(node, dict) else None
    merged = {**(node if isinstance(node, dict) else {}), **body.request_labels}
    kept = {sanitize_label_key(key) for key, value in merged.items() if sanitize_label_value(value) is not None}
    extras = kept - {None, *FIXED_LABELS}
    if len(extras) > _MAX_EXTRA_LABELS:
        raise LabelsRefused(
            "too_many_labels",
            f"at most {_MAX_EXTRA_LABELS} request labels besides agnes_instance, merged with those already set",
        )
    sent = build_labels(
        INSTANCE_LABEL,
        WORKLOAD_LABEL,
        merged,
        hostname=HOSTNAME_LABEL,
        gcp_project_id=GCP_PROJECT_ID_LABEL,
        gcp_project_number=GCP_PROJECT_NUMBER_LABEL,
    )
    conflicts = sorted(key for key, value in body.request_labels.items() if sent.get(key) != value)
    if conflicts:
        raise LabelsRefused(
            "label_conflict",
            f"labels already set would override {', '.join(conflicts)}; change them in the server config",
        )


def plan(body: LlmProvisionBody) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    from app.instance_config import load_instance_config, reset_cache
    from app.instance_overlay import load_raw_overlay

    reset_cache()
    snapshot = load_instance_config()
    overlay = load_raw_overlay()
    _check_labels(body, snapshot)
    sections = sections_for(body)
    outcomes = _fill_if_unset(sections, body, snapshot)
    outcomes["chat_enabled"] = "not_requested"
    if body.chat_enabled and _admin_turned_chat_off(overlay):
        del sections["chat"]["enabled"]
        outcomes["chat_enabled"] = "skipped_admin_off"
    pending = {
        section: _pending(patch, (overlay if section in _OVERLAY_ONLY_SECTIONS else snapshot).get(section))
        for section, patch in sections.items()
    }
    if body.chat_enabled and outcomes["chat_enabled"] == "not_requested":
        outcomes["chat_enabled"] = "applied" if "enabled" in pending.get("chat", {}) else "already_on"
    return {section: patch for section, patch in pending.items() if patch}, outcomes
