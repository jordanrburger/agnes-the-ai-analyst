from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_LABEL_KEY = re.compile(r"[a-z][a-z0-9_-]{0,62}")
_LABEL_VALUE = re.compile(r"[a-z0-9_-]{1,63}")
_RESERVED_LABEL_KEYS = frozenset({"agnes_workload"})
_MAX_LABELS = 32
LABELS_SWITCH_KEY = "vertex_request_labels"
_OVERLAY_ONLY_SECTIONS = frozenset({"chat"})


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
    request_labels: dict[str, str] | None = Field(default=None, max_length=_MAX_LABELS)
    chat_enabled: Literal[True] | SkipJsonSchema[None] = None

    @model_validator(mode="before")
    @classmethod
    def _chat_enabled_only_true(cls, data: Any) -> Any:
        if isinstance(data, dict) and "chat_enabled" in data and data["chat_enabled"] is not True:
            raise ValueError("chat_enabled accepts only true; turning chat off is an admin action")
        return data

    @field_validator("request_labels")
    @classmethod
    def _labels(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is None:
            return None
        for key, label in value.items():
            if not _LABEL_KEY.fullmatch(key) or key in _RESERVED_LABEL_KEYS:
                raise ValueError(f"label key {key!r} must match [a-z][a-z0-9_-]{{0,62}} and not be agnes_workload")
            if not _LABEL_VALUE.fullmatch(label):
                raise ValueError(f"label {key!r} must have a value matching [a-z0-9_-]{{1,63}}")
        return value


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
    if body.request_labels is not None:
        ai_vertex["request_labels"] = dict(body.request_labels)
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


def pending_sections(sections: dict[str, dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], str]:
    from app.instance_config import load_instance_config, reset_cache
    from app.instance_overlay import load_raw_overlay

    reset_cache()
    snapshot = load_instance_config()
    overlay = load_raw_overlay()
    chat_requested = sections.get("chat", {}).get("enabled") is True
    chat_outcome = "not_requested"
    if chat_requested and _admin_turned_chat_off(overlay):
        sections = {**sections, "chat": {k: v for k, v in sections["chat"].items() if k != "enabled"}}
        chat_outcome = "skipped_admin_off"
    pending = {
        section: _pending(patch, (overlay if section in _OVERLAY_ONLY_SECTIONS else snapshot).get(section))
        for section, patch in sections.items()
    }
    if chat_outcome == "not_requested" and chat_requested:
        chat_outcome = "applied" if "enabled" in pending.get("chat", {}) else "already_on"
    return {section: patch for section, patch in pending.items() if patch}, chat_outcome
