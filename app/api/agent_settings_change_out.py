from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class SettingChangeOut(BaseModel):
    field: str
    label: str
    before: Any = None
    after: Any = None
    added: list[str] | None = None
    removed: list[str] | None = None


class CurrentAgentSettingsOut(BaseModel):
    agent_id: str
    agent_name: str | None = None
    settings: dict[str, Any]
    choices: dict[str, Any]


class SecretCardOut(BaseModel):
    kind: str
    agent_id: str
    agent_slug: str
    agent_name: str | None = None
    ref: str
    label: str
    binding: str | None = None
    trigger_id: str | None = None
    stored: bool = False


class SecretCardResponse(BaseModel):
    secret_card: SecretCardOut


class RevealedItem(BaseModel):
    label: str
    url: str | None = None
    secret: str | None = None


class AgentSettingsChangeOut(BaseModel):
    id: str
    agent_id: str
    agent_name: str | None = None
    status: str
    origin: str
    critical: bool
    changes: list[SettingChangeOut]
    ignored: list[str] = []
    created_at: str
    expires_at: str | None = None
    decided_at: str | None = None
    confirm_in_chat: bool = True
    undoable: bool = True
    reason: str | None = None
    revealed: list[RevealedItem] = []


class AgentSettingsChangeListOut(BaseModel):
    data: list[AgentSettingsChangeOut]
    has_more: bool
    next_cursor: str | None = None
