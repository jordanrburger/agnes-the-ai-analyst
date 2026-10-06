from __future__ import annotations

import importlib
import json
from pathlib import Path

from src.clients import CLIENTS, ClientDef, client, client_ids

from .base import Client, Installed

DEFAULT_CLIENTS = ["claude-code"]

_ADAPTERS: dict[str, tuple[str, str]] = {
    "claude-code": ("claude_code", "ClaudeCode"),
    "codex": ("codex", "Codex"),
}


class _Placeholder:
    def __init__(self, definition: ClientDef) -> None:
        self.definition = definition

    def detect(self) -> Installed | None:
        return None

    def _pending(self, *_args, **_kwargs):
        raise NotImplementedError("moved in Task 3")

    converge_global = remove_global = status_global = _pending
    converge_workspace = remove_workspace = status_workspace = _pending
    session_files = launch_argv = _pending


_instances: dict[str, Client] = {}


def get(client_id: str) -> Client:
    definition = client(client_id)
    if client_id not in _instances:
        module_name, class_name = _ADAPTERS[client_id]
        try:
            module = importlib.import_module(f"{__name__}.{module_name}")
        except ModuleNotFoundError as exc:
            if exc.name != f"{__name__}.{module_name}":
                raise
            return _Placeholder(definition)  # type: ignore[return-value]
        _instances[client_id] = getattr(module, class_name)()
    return _instances[client_id]


def all_clients() -> list[Client]:
    return [get(c.id) for c in CLIENTS]


def detect_all() -> list[str]:
    return [c.definition.id for c in all_clients() if c.detect() is not None]


def enabled_clients() -> list[str]:
    from cli.config import load_config

    value = load_config().get("clients")
    if isinstance(value, list):
        ids = [v for v in value if isinstance(v, str) and v in client_ids()]
        if ids:
            return ids
    return list(DEFAULT_CLIENTS)


def set_enabled_clients(ids: list[str]) -> None:
    if not ids:
        raise ValueError("at least one client must stay enabled")
    unknown = [i for i in ids if i not in client_ids()]
    if unknown:
        raise ValueError(f"unknown client id(s): {', '.join(unknown)}")
    from cli.config import save_config

    save_config({"clients": list(ids)})


def reset_enabled_clients() -> None:
    from cli.config import save_config

    save_config({"clients": None})


def workspace_clients(workspace: Path) -> list[str]:
    manifest = Path(workspace) / ".agnes" / "workspace.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict) and isinstance(data.get("clients"), list):
        return [c for c in data["clients"] if isinstance(c, str) and c in client_ids()]
    if (Path(workspace) / ".claude" / "init-complete").exists():
        return ["claude-code"]
    return []
