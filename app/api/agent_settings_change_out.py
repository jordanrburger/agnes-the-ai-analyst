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
