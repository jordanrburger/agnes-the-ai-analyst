from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from src.clients import ClientDef


@dataclass(frozen=True)
class Installed:
    binary: str
    version: str
    config_home: Path


@dataclass
class ArtifactState:
    client: str
    capability: str
    state: str
    detail: str = ""
    hint: str = ""


@dataclass
class Report:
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
