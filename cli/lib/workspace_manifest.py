"""The workspace manifest, ``<workspace>/.agnes/workspace.json``.

Client-neutral record that a directory is an Agnes workspace and which local
clients it is set up for. ``.claude/init-complete`` remains Claude Code's own
sentinel; a workspace without a manifest is a Claude Code one. The manifest
exists only for a workspace set up for a client besides Claude Code.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

MANIFEST_REL = Path(".agnes/workspace.json")
SCHEMA_VERSION = 1


@dataclass
class Manifest:
    schema_version: int
    workspace_id: str
    server: str
    clients: list[str]
    created_by: str


def _path(workspace: Path) -> Path:
    return Path(workspace) / MANIFEST_REL


def read_manifest(workspace: Path) -> Manifest | None:
    """The manifest, ``None`` when absent, ``ValueError`` when unparsable."""
    try:
        raw = _path(workspace).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        data = json.loads(raw)
        return Manifest(
            schema_version=int(data["schema_version"]),
            workspace_id=str(data["workspace_id"]),
            server=str(data.get("server", "")),
            clients=[str(c) for c in data["clients"]],
            created_by=str(data.get("created_by", "")),
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"unreadable workspace manifest {_path(workspace)}: {exc}") from exc


def write_manifest(workspace: Path, m: Manifest) -> None:
    """Atomically write the manifest; never into the user's home directory."""
    workspace = Path(workspace)
    if workspace.resolve() == Path.home().resolve():
        raise ValueError("refusing to write a workspace manifest into the home directory")
    target = _path(workspace)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(asdict(m), indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)


def ensure_manifest(workspace: Path, *, server: str, clients: list[str], version: str) -> Manifest:
    """Create the manifest, or return the existing one unchanged."""
    existing = read_manifest(workspace)
    if existing is not None:
        return existing
    m = Manifest(
        schema_version=SCHEMA_VERSION,
        workspace_id=uuid.uuid4().hex,
        server=server,
        clients=list(dict.fromkeys(clients)),
        created_by=version,
    )
    write_manifest(workspace, m)
    return m


def delete_manifest(workspace: Path) -> None:
    """Remove the manifest, and ``.agnes/`` when nothing else is left in it."""
    target = _path(workspace)
    target.unlink(missing_ok=True)
    try:
        target.parent.rmdir()
    except OSError:
        pass


def add_client(workspace: Path, client_id: str) -> Manifest:
    m = read_manifest(workspace)
    if m is None:
        raise ValueError(f"no workspace manifest in {workspace}")
    if client_id not in m.clients:
        m.clients.append(client_id)
        write_manifest(workspace, m)
    return m


def remove_client(workspace: Path, client_id: str) -> Manifest:
    m = read_manifest(workspace)
    if m is None:
        raise ValueError(f"no workspace manifest in {workspace}")
    if client_id in m.clients:
        m.clients.remove(client_id)
        write_manifest(workspace, m)
    return m
