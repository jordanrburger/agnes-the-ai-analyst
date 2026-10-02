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
    ws = str(workspace)
    if not _same(r.cwd, ws):
        return False, "other_cwd"
    if any(not _same(c, ws) for c in r.turn_cwds):
        return False, "resumed_elsewhere"
    return True, ""


SESSION_DIRS = ("sessions", "archived_sessions")


def is_session_path(path: Path, codex_home: Path) -> bool:
    try:
        resolved = Path(path).resolve()
    except OSError:
        return False
    for name in SESSION_DIRS:
        try:
            root = (codex_home / name).resolve()
        except OSError:
            continue
        if resolved.is_relative_to(root):
            return True
    return False


def _candidates(codex_home: Path) -> list[Path]:
    found: list[Path] = []
    sessions = codex_home / "sessions"
    if sessions.is_dir():
        found.extend(sessions.glob("**/rollout-*.jsonl"))
    archived = codex_home / "archived_sessions"
    if archived.is_dir():
        found.extend(archived.glob("*.jsonl"))
    return sorted(p for p in found if p.is_file() and is_session_path(p, codex_home))


def _classify(workspace: Path, codex_home: Path) -> list[tuple[Rollout, str]]:
    out: list[tuple[Rollout, str]] = []
    for p in _candidates(codex_home):
        r = read_rollout_meta(p)
        if r is None:
            continue
        ok, reason = belongs_to(r, workspace)
        out.append((r, "" if ok else reason))
    return out


def scan(workspace: Path, codex_home: Path) -> tuple[list[Rollout], list[tuple[Rollout, str]]]:
    classified = _classify(workspace, codex_home)
    return (
        [r for r, reason in classified if not reason],
        [(r, reason) for r, reason in classified if reason == "resumed_elsewhere"],
    )


def session_files(workspace: Path, codex_home: Path) -> list[Path]:
    return [r.path for r in scan(workspace, codex_home)[0]]


def skipped(workspace: Path, codex_home: Path) -> list[tuple[Path, str]]:
    return [(r.path, reason) for r, reason in scan(workspace, codex_home)[1]]
