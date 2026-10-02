"""Locate the Codex rollouts that belong to an Agnes workspace.

Codex writes one rollout per session under ``$CODEX_HOME/sessions/YYYY/MM/DD/``
(moved to ``archived_sessions/`` when archived). Line one is a ``session_meta``
record carrying the session id and the directory it started in; every turn adds
a ``turn_context`` record with the directory it ran in. A session resumed from
another directory appends to the same file, so a rollout is uploaded only when
the start directory AND every turn directory are the workspace root: a partial
upload of a mixed file would leak another project's conversation. Parity with
the Claude Code locator: subfolders of the workspace do not count.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Rollout:
    path: Path
    session_id: str
    cwd: str
    turn_cwds: tuple[str, ...]


def read_rollout_meta(path: Path) -> Rollout | None:
    """Parse a rollout's identity; ``None`` when it is not a Codex rollout."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            first = f.readline()
            try:
                head = json.loads(first)
            except ValueError:
                return None
            if not isinstance(head, dict) or head.get("type") != "session_meta":
                return None
            payload = head.get("payload")
            if not isinstance(payload, dict):
                return None
            sid = payload.get("id")
            cwd = payload.get("cwd")
            if not isinstance(sid, str) or not sid or not isinstance(cwd, str):
                return None
            turn_cwds: list[str] = []
            for line in f:
                if "turn_context" not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and rec.get("type") == "turn_context":
                    p = rec.get("payload")
                    c = p.get("cwd") if isinstance(p, dict) else None
                    if isinstance(c, str):
                        turn_cwds.append(c)
    except OSError:
        return None
    return Rollout(Path(path), sid, cwd, tuple(turn_cwds))


def _same(a: str, b: str) -> bool:
    return bool(a) and os.path.realpath(a) == os.path.realpath(b)


def belongs_to(r: Rollout, workspace: Path) -> tuple[bool, str]:
    """``(True, "")`` or ``(False, reason)``; reason is ``other_cwd`` or ``resumed_elsewhere``."""
    ws = str(workspace)
    if not _same(r.cwd, ws):
        return False, "other_cwd"
    if any(not _same(c, ws) for c in r.turn_cwds):
        return False, "resumed_elsewhere"
    return True, ""


def _candidates(codex_home: Path) -> list[Path]:
    found: list[Path] = []
    sessions = codex_home / "sessions"
    if sessions.is_dir():
        found.extend(sessions.glob("**/rollout-*.jsonl"))
    archived = codex_home / "archived_sessions"
    if archived.is_dir():
        found.extend(archived.glob("*.jsonl"))
    return sorted(p for p in found if p.is_file())


def _classify(workspace: Path, codex_home: Path) -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    for p in _candidates(codex_home):
        r = read_rollout_meta(p)
        if r is None:
            continue
        ok, reason = belongs_to(r, workspace)
        out.append((p, "" if ok else reason))
    return out


def session_files(workspace: Path, codex_home: Path) -> list[Path]:
    return [p for p, reason in _classify(workspace, codex_home) if not reason]


def skipped(workspace: Path, codex_home: Path) -> list[tuple[Path, str]]:
    """Rollouts of this workspace that are NOT uploaded and worth an audit line."""
    return [(p, reason) for p, reason in _classify(workspace, codex_home) if reason == "resumed_elsewhere"]
