from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

POLICY_REL = Path(".claude/agnes/content-export.json")
SCHEMA_VERSION = 1

RECORDED = "recorded"
PREDATES_POLICY = "predates-policy"
UNREADABLE = "unreadable"
NOT_A_WORKSPACE = "not-a-workspace"


@dataclass(frozen=True)
class ExportPolicy:
    enabled: bool
    source: str


def policy_path(workspace: Path) -> Path:
    return Path(workspace) / POLICY_REL


def predates_policy(workspace: Path) -> bool:
    from cli.lib.workspace_resolve import is_workspace_shaped

    return is_workspace_shaped(Path(workspace))


def read_policy(workspace: Path) -> ExportPolicy:
    try:
        raw = policy_path(workspace).read_text(encoding="utf-8")
    except FileNotFoundError:
        if predates_policy(workspace):
            return ExportPolicy(enabled=True, source=PREDATES_POLICY)
        return ExportPolicy(enabled=False, source=NOT_A_WORKSPACE)
    except (OSError, UnicodeError):
        return ExportPolicy(enabled=False, source=UNREADABLE)
    try:
        data = json.loads(raw)
        enabled = data["session_content_export"]
    except (ValueError, KeyError, TypeError):
        return ExportPolicy(enabled=False, source=UNREADABLE)
    if not isinstance(enabled, bool):
        return ExportPolicy(enabled=False, source=UNREADABLE)
    return ExportPolicy(enabled=enabled, source=RECORDED)


def governing_workspace(folder: Path) -> Path | None:
    from cli.lib.workspace_resolve import workspace_containing

    folder = Path(folder)
    return folder if policy_path(folder).exists() else workspace_containing(folder)


def withholds_content(policy: ExportPolicy) -> bool:
    return not policy.enabled and policy.source in (RECORDED, UNREADABLE)


def write_policy(workspace: Path, *, enabled: bool, recorded_by: str) -> None:
    target = policy_path(workspace)
    target.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "schema_version": SCHEMA_VERSION,
        "session_content_export": enabled,
        "recorded_by": recorded_by,
        "recorded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)


def ensure_policy(workspace: Path, *, recorded_by: str) -> bool:
    if policy_path(workspace).exists():
        return False
    write_policy(workspace, enabled=True, recorded_by=recorded_by)
    return True


def describe(policy: ExportPolicy) -> str:
    if policy.source == UNREADABLE:
        return "session content export: OFF (policy file unreadable)"
    if policy.source == NOT_A_WORKSPACE:
        return "session content export: OFF (no policy recorded)"
    state = "ON" if policy.enabled else "OFF"
    return f"session content export: {state} ({POLICY_REL.as_posix()})"
