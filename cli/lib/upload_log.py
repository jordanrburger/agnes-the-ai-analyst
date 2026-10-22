"""Append-only logs for `agnes push`: the upload ledger + audit trails.

Extracted from the (removed) capture/queue module when `agnes push` moved to
scanning the workspace's Claude Code session folder directly. Three files,
all under ``<workspace>/.claude/``:

- ``agnes-sessions-uploaded.txt`` — the dedup ledger. One TSV row per
  successful upload: ``<session_id>\\t<size_bytes>\\t<iso_ts>``. push reads it
  back (:func:`read_uploaded`) and skips a session whose id is present with
  the same byte size; a larger size means the transcript grew, so push
  re-uploads it (the server overwrites by filename, so re-uploading is
  idempotent). The ISO timestamp is audit-only — `read_uploaded` ignores it.

- ``agnes-sessions-private-skipped.txt`` — audit trail of sessions skipped
  because their id is on the private list (``/agnes-private``).

- ``agnes-sessions-failed.txt`` — forensic trail of permanent (4xx) upload
  failures the server will never accept.

Backward compatibility: the previous push wrote uploaded rows as
``<iso_ts>\\t<path>`` (no size). :func:`read_uploaded` parses leniently — a
row whose second field isn't an integer is treated as "not uploaded", so the
matching session re-uploads once under the new ledger (idempotent) and a
fresh new-format row supersedes it. The parser never raises on old rows.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime, timezone
from pathlib import Path

_UPLOADED_FILENAME = "agnes-sessions-uploaded.txt"
_PRIVATE_SKIPPED_FILENAME = "agnes-sessions-private-skipped.txt"
_FAILED_FILENAME = "agnes-sessions-failed.txt"
_RETRACTED_FILENAME = "agnes-sessions-retracted.txt"
_PRIVATE_SENT_FILENAME = "agnes-sessions-private-sent.txt"
_PRIVATE_FAILED_FILENAME = "agnes-sessions-private-failed.txt"


def _claude_dir(workspace: Path) -> Path:
    """Return ``<workspace>/.claude``, creating it if missing.

    Callers pass the workspace root (which already has a ``.claude/``), so
    the mkdir is a no-op in practice; it stays for parity with the prior
    helper and so a first push on a freshly-anchored workspace still writes.
    """
    d = workspace / ".claude"
    d.mkdir(parents=True, exist_ok=True)
    return d


def uploaded_log_path(workspace: Path) -> Path:
    return _claude_dir(workspace) / _UPLOADED_FILENAME


def private_skipped_log_path(workspace: Path) -> Path:
    return _claude_dir(workspace) / _PRIVATE_SKIPPED_FILENAME


def failed_log_path(workspace: Path) -> Path:
    return _claude_dir(workspace) / _FAILED_FILENAME


def retracted_log_path(workspace: Path) -> Path:
    return _claude_dir(workspace) / _RETRACTED_FILENAME


def private_sent_log_path(workspace: Path) -> Path:
    return _claude_dir(workspace) / _PRIVATE_SENT_FILENAME


def private_failed_log_path(workspace: Path) -> Path:
    return _claude_dir(workspace) / _PRIVATE_FAILED_FILENAME


def _iso(when: datetime | None) -> str:
    return (when or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def mark_uploaded(
    workspace: Path,
    session_id: str,
    size: int,
    when: datetime | None = None,
) -> None:
    """Append ``<session_id>\\t<size>\\t<iso_ts>`` to the upload ledger."""
    line = f"{session_id}\t{int(size)}\t{_iso(when)}\n"
    with open(uploaded_log_path(workspace), "a", encoding="utf-8") as f:
        f.write(line)


def read_uploaded(workspace: Path) -> dict[str, int]:
    """Return ``{session_id: size_bytes}`` from the upload ledger.

    On duplicate session ids the LARGEST recorded size wins — a grown
    transcript that was re-uploaded supersedes its earlier shorter upload.
    Legacy ``<iso>\\t<path>`` rows (non-integer second field) and blank /
    malformed rows are skipped. Returns ``{}`` when the file is absent or
    unreadable.
    """
    path = uploaded_log_path(workspace)
    out: dict[str, int] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for raw in text.splitlines():
        parts = raw.split("\t")
        if len(parts) < 2:
            continue
        sid = parts[0].strip()
        if not sid:
            continue
        try:
            size = int(parts[1].strip())
        except ValueError:
            continue  # legacy <iso>\t<path> row, or garbage — skip
        prev = out.get(sid)
        if prev is None or size > prev:
            out[sid] = size
    return out


def read_private_skipped_sessions(workspace: Path) -> set[str]:
    """Return the set of session_ids already recorded in the private-skipped
    audit log.

    Lets push audit-log a private skip only ONCE per session instead of on
    every scan-based run (the session file stays on disk and the private list
    is persistent, so a naive re-log would grow the audit file by one row per
    push). Rows are ``<iso>\\t<session_id>\\t<path>``; the session_id is the
    second field. Missing file / malformed rows → not counted.
    """
    return _read_session_ids(private_skipped_log_path(workspace), index=1)


def read_failed_sessions(workspace: Path) -> set[str]:
    """Return the set of session_ids recorded as permanent upload failures.

    push uses this as durable skip state so a deterministically-rejected
    transcript (4xx other than 401/408/429) is NOT re-uploaded on every later
    scan — the scan-based equivalent of the old queue "drop permanently, never
    retry" contract. Keyed by session_id alone (not size): the permanent
    failure types — 413 too-large, 400 filename, 403 RBAC — all re-fail
    regardless of how the transcript grows, so a size-sensitive key would only
    waste bandwidth re-uploading a file the server will reject again. A ``413``
    row without the fifth ``after-compaction`` field predates compaction and is
    not counted. Recovery is clearing ``agnes-sessions-failed.txt`` (matching
    the old behaviour where a dropped entry was gone for good). Rows are
    ``<iso>\\t<session_id>\\t<status>\\t<path>``; the session_id is the second
    field. Missing file / malformed rows → not counted.
    """
    return _read_session_ids(failed_log_path(workspace), index=1, include=_is_current_failure)


def _is_current_failure(parts: list[str]) -> bool:
    is_legacy_too_large = len(parts) >= 3 and parts[2].strip() == "413" and len(parts) < 5
    return not is_legacy_too_large


def _read_session_ids(path: Path, index: int, include: Callable[[list[str]], bool] | None = None) -> set[str]:
    out: set[str] = set()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for raw in text.splitlines():
        parts = raw.split("\t")
        if len(parts) <= index:
            continue
        if include is not None and not include(parts):
            continue
        sid = parts[index].strip()
        if sid:
            out.add(sid)
    return out


def mark_private_skipped(
    workspace: Path,
    session_id: str,
    transcript_path: os.PathLike | str,
    when: datetime | None = None,
) -> None:
    """Append ``<iso_ts>\\t<session_id>\\t<path>`` to the private-skipped audit log."""
    line = f"{_iso(when)}\t{session_id}\t{transcript_path}\n"
    with open(private_skipped_log_path(workspace), "a", encoding="utf-8") as f:
        f.write(line)


def mark_session_skipped(
    workspace: Path,
    session_id: str,
    transcript_path: os.PathLike | str,
    reason: str,
    when: datetime | None = None,
) -> None:
    line = f"{_iso(when)}\t{session_id}\t{transcript_path}\treason={reason}\n"
    with open(private_skipped_log_path(workspace), "a", encoding="utf-8") as f:
        f.write(line)


def session_skip_logged(workspace: Path, session_id: str, reason: str) -> bool:
    try:
        text = private_skipped_log_path(workspace).read_text(encoding="utf-8")
    except OSError:
        return False
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 4 and parts[1] == session_id and parts[3] == f"reason={reason}":
            return True
    return False


def mark_failed_permanent(
    workspace: Path,
    session_id: str,
    transcript_path: os.PathLike | str,
    status_code: int | str,
    when: datetime | None = None,
    *,
    after_compaction: bool = False,
) -> None:
    """Append ``<iso_ts>\\t<session_id>\\t<status>\\t<path>`` to the failed audit log.

    Called when the server returns a 4xx other than 401 / 408 / 429 —
    deterministic failures retrying won't fix (403 RBAC, 413 too large, 400
    validation). The path is logged for a forensic trail rather than silently
    dropped; the session is simply not recorded as uploaded.
    """
    line = f"{_iso(when)}\t{session_id}\t{status_code}\t{transcript_path}"
    if after_compaction:
        line += "\tafter-compaction"
    line += "\n"
    with open(failed_log_path(workspace), "a", encoding="utf-8") as f:
        f.write(line)


def mark_retracted(workspace: Path, session_id: str, uploads_seen: int, when: datetime | None = None) -> None:
    line = f"{_iso(when)}\t{session_id}\t{int(uploads_seen)}\n"
    with open(retracted_log_path(workspace), "a", encoding="utf-8") as f:
        f.write(line)


def mark_private_sent(workspace: Path, session_id: str, when: datetime | None = None) -> None:
    with open(private_sent_log_path(workspace), "a", encoding="utf-8") as f:
        f.write(f"{_iso(when)}\t{session_id}\n")


def read_private_sent(workspace: Path) -> set[str]:
    return _read_session_ids(private_sent_log_path(workspace), index=1)


def mark_private_failed(workspace: Path, session_id: str, when: datetime | None = None) -> None:
    with open(private_failed_log_path(workspace), "a", encoding="utf-8") as f:
        f.write(f"{_iso(when)}\t{session_id}\n")


def read_private_failures(workspace: Path) -> dict[str, list[datetime]]:
    try:
        text = private_failed_log_path(workspace).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    failures: dict[str, list[datetime]] = {}
    for raw in text.splitlines():
        parts = raw.split("\t")
        if len(parts) < 2 or not parts[1].strip():
            continue
        try:
            when = datetime.fromisoformat(parts[0].strip())
        except ValueError:
            continue
        failures.setdefault(parts[1].strip(), []).append(when if when.tzinfo else when.replace(tzinfo=UTC))
    return failures


def read_retracted(workspace: Path) -> set[str]:
    return _read_session_ids(retracted_log_path(workspace), index=1)


def upload_counts(workspace: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    try:
        text = uploaded_log_path(workspace).read_text(encoding="utf-8")
    except OSError:
        return counts
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0] and parts[1].strip().isdigit():
            counts[parts[0]] = counts.get(parts[0], 0) + 1
    return counts


def retracted_upload_counts(workspace: Path) -> dict[str, int]:
    seen: dict[str, int] = {}
    try:
        text = retracted_log_path(workspace).read_text(encoding="utf-8")
    except OSError:
        return seen
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[1] and parts[2].strip().isdigit():
            seen[parts[1]] = max(seen.get(parts[1], 0), int(parts[2]))
    return seen
