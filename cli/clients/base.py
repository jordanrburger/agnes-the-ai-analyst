"""The client-adapter contract every converging command iterates.

One adapter per local coding client (see ``src.clients``). A command such as
``agnes update`` or ``agnes global enable`` loops over the enabled clients and
calls the same protocol methods, so a new client is one adapter and no command
grows a ``if client == ...`` branch.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from src.clients import ClientDef


@dataclass(frozen=True)
class Installed:
    """``detect()`` result: where the client lives on this machine."""

    binary: str
    version: str
    config_home: Path


@dataclass
class ArtifactState:
    """One status row."""

    client: str
    capability: str
    state: str
    detail: str = ""
    hint: str = ""


@dataclass
class Report:
    """What a converge step returns; appended to the caller's report list."""

    rows: list[ArtifactState] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class Client(Protocol):
    definition: ClientDef

    def detect(self) -> Installed | None: ...

    def converge_global(self, *, want_hook: bool, cli_access: bool, mcp_required: bool, force: bool) -> Report: ...

    def remove_global(self) -> Report: ...

    def status_global(self) -> list[ArtifactState]: ...

    def converge_workspace(self, workspace: Path, *, server_url: str) -> Report: ...

    def remove_workspace(self, workspace: Path) -> Report: ...

    def status_workspace(self, workspace: Path) -> list[ArtifactState]: ...

    def session_files(self, workspace: Path) -> list[Path]: ...

    def launch_argv(self, workspace: Path) -> list[str]: ...
