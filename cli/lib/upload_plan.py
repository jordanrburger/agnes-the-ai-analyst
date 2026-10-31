from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from cli.lib.content_export import read_policy
from cli.lib.private_list import read_all_private, read_workspace_private
from cli.lib.session_paths import has_conversation, list_session_files
from cli.lib.upload_log import read_failed_sessions, read_uploaded
from src.clients import CLAUDE_CODE

CLAUDE = CLAUDE_CODE.id
_SAFE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,150}$")


@dataclass
class SessionPlan:
    to_upload: list[tuple[str, Path, int]] = field(default_factory=list)
    private_hits: list[tuple[str, Path]] = field(default_factory=list)
    skipped_unchanged: int = 0
    skipped_failed: int = 0
    skipped_empty: int = 0
    client_skips: list[tuple[str, Path, str]] = field(default_factory=list)
    private_ids: dict[str, str] = field(default_factory=dict)

    def skipped(self) -> dict[str, int]:
        return {
            "unchanged": self.skipped_unchanged,
            "empty": self.skipped_empty,
            "private": len(self.private_hits),
            "failed": self.skipped_failed,
        }


def default_clients(workspace: Path) -> list[str]:
    from cli.clients import DEFAULT_CLIENTS, workspace_clients

    return workspace_clients(workspace) or list(DEFAULT_CLIENTS)


def other_client_candidates(
    workspace: Path, clients: list[str], transcript: Path | None
) -> tuple[list[tuple[str, str, Path]], list[tuple[str, Path, str]]]:
    from cli.clients import _codex_sessions, get

    found: list[tuple[str, str, Path]] = []
    skips: list[tuple[str, Path, str]] = []
    for cid in clients:
        if cid == CLAUDE:
            continue
        if cid != "codex":
            paths = [] if transcript else get(cid).session_files(workspace)
            found.extend((f"{cid}-{p.stem}", p.stem, p) for p in paths)
            continue
        from cli.clients.codex import CODEX_HOME

        if transcript is None:
            mine, elsewhere = _codex_sessions.scan(workspace, CODEX_HOME())
            found.extend((f"codex-{r.session_id}", r.session_id, r.path) for r in mine if _SAFE_ID.match(r.session_id))
            skips.extend((r.session_id, r.path, reason) for r, reason in elsewhere if _SAFE_ID.match(r.session_id))
            continue
        if not _codex_sessions.is_session_path(transcript, CODEX_HOME()):
            continue
        r = _codex_sessions.read_rollout_meta(transcript)
        if r is None or not _SAFE_ID.match(r.session_id):
            continue
        ok, reason = _codex_sessions.belongs_to(r, workspace)
        if ok:
            found.append((f"codex-{r.session_id}", r.session_id, transcript))
        elif reason != "other_cwd":
            skips.append((r.session_id, transcript, reason))
    return found, skips


def private_session_ids(workspace: Path) -> set[str]:
    from cli.config import get_workspace_root

    root = get_workspace_root()
    return read_all_private(workspace) | (read_workspace_private(Path(root)) if root else set())


def plan_sessions(workspace: Path, clients: list[str], transcript: Path | None = None) -> SessionPlan:
    candidates: list[tuple[str, str, Path]] = []
    if CLAUDE in clients:
        if transcript is not None:
            known = {p.resolve() for p in list_session_files(workspace)}
            if transcript.resolve() in known:
                candidates.append((transcript.stem, transcript.stem, transcript))
        else:
            candidates.extend((p.stem, p.stem, p) for p in list_session_files(workspace))
    claude_paths = {p for _, _, p in candidates}
    other, client_skips = other_client_candidates(workspace, clients, transcript)
    candidates.extend(other)
    uploaded = read_uploaded(workspace)
    private_ids = private_session_ids(workspace)
    failed_ids = read_failed_sessions(workspace)

    plan = SessionPlan(client_skips=client_skips)
    for sid, private_id, p in candidates:
        if private_id and private_id in private_ids:
            plan.private_hits.append((private_id, p))
            continue
        if sid and sid in failed_ids:
            plan.skipped_failed += 1
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        prev = uploaded.get(sid)
        if prev is not None and (prev == size or (p in claude_paths and size < prev)):
            plan.skipped_unchanged += 1
            continue
        if size == 0 or (p in claude_paths and not has_conversation(p)):
            plan.skipped_empty += 1
            continue
        plan.to_upload.append((sid, p, size))
        plan.private_ids[sid] = private_id
    return plan


def pending_sessions(workspace: Path) -> SessionPlan:
    if not read_policy(workspace).enabled:
        return SessionPlan()
    return plan_sessions(workspace, default_clients(workspace))


def describe_skipped(skipped: dict[str, int]) -> str:
    reasons = ", ".join(f"{count} {reason}" for reason, count in skipped.items() if count)
    return f" (skipped: {reasons})" if reasons else ""
