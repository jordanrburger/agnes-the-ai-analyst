from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.chat.relay import Relay


def foreground_tool_allowed(name: str) -> bool:
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    return bool(
        name in {"agnes_tools_search", "agnes_background_run", "agnes_background_update", "ask_user"}
        or (name.startswith("agnes-foundation-") and name.removeprefix("agnes-foundation-") in FOUNDATION_TOOL_NAMES)
    )


def workspace_policy_supported(workdir: Path) -> bool:
    bundled = Path(__file__).resolve().parents[1] / "initial_workspace_default"
    try:
        hook = workdir / ".claude" / "hooks" / "pre_tool_use.py"
        source = bundled / ".claude" / "hooks" / "pre_tool_use.py"
        if hook.stat().st_size > 1_000_000 or hook.read_bytes() != source.read_bytes():
            return False
        settings_path = workdir / ".claude" / "settings.json"
        if settings_path.stat().st_size > 100_000:
            return False
        settings = json.loads(settings_path.read_text())
        expected = json.loads((bundled / ".claude" / "settings.json").read_text())
        settings.pop("enabledPlugins", None)
        if settings != expected:
            return False
        if any(
            (workdir / relative).exists()
            for relative in (".mcp.json", ".claude/settings.local.json", ".copilot/mcp-config.json")
        ):
            return False
        return all(
            path.name == "pre_tool_use.py" or path.is_dir() for path in (workdir / ".claude" / "hooks").iterdir()
        )
    except (OSError, ValueError, TypeError, AttributeError):
        return False


class GatewayRelay(Relay):
    def __init__(self, server_url: str) -> None:
        super().__init__(server_url, trust_env=False)
        self.connections: set[asyncio.Task] = set()
        self.closed = False
        self.stopping = False
        self.turn_id: str | None = None

    def _ticket_for_path(self, path: str) -> str | None:
        prefix = "/" + path.lstrip("/").split("/", 1)[0]
        if prefix not in {"/anthropic", "/agnes-foundation", "/copilot-background"}:
            return None
        return self._model_ticket

    def _transparent_request(self, path: str, inbound_headers: dict[str, str] | None) -> tuple[str, dict[str, str]]:
        requested_turn = (inbound_headers or {}).get("x-agnes-gateway-turn")
        if not self.turn_id or requested_turn != self.turn_id:
            raise RuntimeError("The foreground request belongs to an inactive turn")
        url, headers = super()._transparent_request(path, inbound_headers)
        return url.replace("/api/broker/", "/api/broker/copilot-gateway/", 1), headers

    async def _handle_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self.stopping:
            return
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("The gateway relay has no owning task")
        self.connections.add(task)
        task.add_done_callback(self.connections.discard)
        await super()._handle_connection(reader, writer)

    async def stop(self) -> None:
        self.disarm()
        self.stopping = True
        server = self._server
        if server is not None:
            server.close()
        current = asyncio.current_task()
        active = [task for task in self.connections if task is not current]
        for task in active:
            task.cancel()
        if active:
            await asyncio.gather(*active, return_exceptions=True)
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        if server is not None:
            await server.wait_closed()
            self._server = None
        self.closed = not self.connections and self._server is None and self._client is None


@dataclass
class GatewayRuntimeServices:
    session_id: str
    emit: Callable[[dict], None]
    model_base_url: str
    environment: dict[str, str]
    execution_directory: Path
    restore_path: Path
    max_model_calls: int
    tool_timeout: float
    idle_seconds: float
    client_created: Callable[[Any], None]
    client_started: Callable[[Any], None]
    prepared: Callable[[str], None]
    http_client: Any
    callback_tasks: set[asyncio.Task]

    def track_current(self) -> None:
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("The foreground callback has no owning task")
        self.callback_tasks.add(task)
        task.add_done_callback(self.callback_tasks.discard)

    @property
    def provider(self) -> dict[str, str]:
        return {"type": "anthropic", "base_url": self.model_base_url, "api_key": "sk-dummy-broker"}

    @property
    def servers(self) -> dict:
        return {
            "agnes-foundation": {
                "type": "http",
                "url": self.model_base_url.removesuffix("/anthropic") + "/agnes-foundation",
            }
        }

    @staticmethod
    def tool_allowed(name: str) -> bool:
        return foreground_tool_allowed(name)
