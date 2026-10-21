"""`agnes push` — scan the workspace's Claude Code session folder and upload
new/grown transcripts (+ CLAUDE.local.md) to the server.

Mechanism (replaces the former stdin-capture + queue, which was unreliable on
macOS where Claude Code delivers empty hook stdin): the workspace root is read
from the Agnes config (``workspace_root``, written by ``agnes init`` and
back-filled by ``agnes self-upgrade``). push encodes it to Claude Code's
projects-dir folder name (``cli/lib/session_paths.py``) and lists the
``*.jsonl`` transcripts there, and in the folders of the workspace repository's
git worktrees. Each file's stem is its ``session_id``.

Dedup is by ``session_id`` + byte size against the upload ledger
(``cli/lib/upload_log.py``): unseen -> upload; same size -> skip; larger size
(the transcript grew) -> re-upload. The server overwrites by filename, so a
re-upload is idempotent. The ledger row is appended immediately after each
success, so an interrupted push never re-uploads a completed file next run.

No ``workspace_root`` in config -> nothing to find: push exits 0 without
uploading anything (sessions OR CLAUDE.local.md — both are anchored to the
same root, so without it neither can be located). Works identically on
Windows and macOS, with no dependency on hook stdin.

Concurrency: a single-instance lock (``cli/lib/push_lock.py``) means only one
push runs when several SessionEnd hooks fire at once; the rest exit silently.

Private filter: a session whose id is on the ``/agnes-private`` list
(``cli/lib/private_list.py``) is never uploaded; the skip is audit-logged to
``agnes-sessions-private-skipped.txt``.

Token redaction (#753): before either a session transcript or
CLAUDE.local.md leaves the client, JWT-shaped substrings (the Agnes PAT
format) are stripped via ``cli.lib.transcript_redact`` — this is the second
line of defense against the bootstrap heredoc pasting the raw PAT into the
setup session's transcript. The upload ledger still records the on-disk
file size (not the redacted upload size) so size-based dedup/grow detection
is unaffected.

A transcript whose redacted bytes exceed the server's per-session cap is
uploaded as a compacted copy (``cli/lib/transcript_compact.py``): long string
values are cut, everything else stays. The local file is never changed, and the
ledger still records its on-disk size, so an unchanged session is not re-sent.

Client-reported audit events (F3 — audit-full-coverage plan, Task 9): after
sessions and CLAUDE.local.md, push also drains ``cli.lib.audit_spool`` (up
to 500 events accumulated by offline ``agnes query``/``agnes explore`` local
runs) and uploads them in one batch to ``POST /api/upload/audit-events``.
Best-effort like everything else here — a failed upload leaves the spool
intact for the next push to retry, never fails the command.
"""

from __future__ import annotations

import gzip
import itertools
import json
import os
import re
from dataclasses import asdict
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import httpx
import typer

from cli.client import api_get, api_post
from cli.config import get_server_url, get_token, get_workspace_root
from cli.error_render import render_error
from cli.lib.audit_spool import commit_drain, drain_spool
from cli.lib.content_export import describe as describe_policy
from cli.lib.content_export import read_policy
from cli.lib.memory_manifest import manifest_for_session
from cli.lib.private_list import read_all_private
from cli.lib.push_lock import acquire_or_skip
from cli.lib.removal_outcome import FAILED, NOT_SUPPORTED, TIMEOUT, UNSUPPORTED, Outcome
from cli.lib.session_paths import has_conversation, list_session_files
from cli.lib.session_retract import (
    RETRACTED,
    pending_keys_for,
    retract_uploaded,
    server_supports_retract,
)
from cli.lib.transcript_compact import compactions
from cli.lib.transcript_redact import redact_bytes, redact_text
from cli.lib.upload_log import (
    mark_failed_permanent,
    mark_private_skipped,
    mark_session_skipped,
    mark_uploaded,
    read_failed_sessions,
    read_private_skipped_sessions,
    read_uploaded,
    session_skip_logged,
    uploaded_log_path,
)

_CLAUDE = "claude-code"
_SERVER_SESSION_MAX_BYTES = 50 * 1024 * 1024
_SAFE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,150}$")


push_app = typer.Typer(help="Upload sessions and CLAUDE.local.md to the server")


def _is_permanent_failure(info: dict) -> bool:
    """True iff the server response is a deterministic failure retrying won't fix.

    4xx except 401 / 408 / 429: 403 (RBAC), 413 (too large), 400 (validation)
    all re-produce the same answer on re-upload, so we log them to the
    forensic failed-log instead of retrying forever. 401 is recoverable
    (PAT expired — re-auth makes the same upload succeed), and 408 / 429 are
    transient per HTTP spec; all three (plus 5xx and network errors) are left
    unrecorded so the next push retries.
    """
    status = info.get("status")
    if not isinstance(status, int):
        return False  # network error / exception — transient
    if status in (401, 408, 429):
        return False
    return 400 <= status < 500


_GZIP_CAPABILITY = "session-gzip"


def _server_accepts_gzip() -> bool:
    """One capability probe per push run: does the server accept gzip uploads?

    Fail-open to the legacy plain format — env kill-switch set, probe error,
    or an old server without the `X-Agnes-Accepts` header all mean "no".
    A new client must NEVER send `.gz` to an old server: it would store the
    compressed bytes verbatim and silently corrupt the session corpus.
    """
    if os.environ.get("AGNES_PUSH_NO_GZIP") == "1":
        return False
    try:
        resp = api_get("/api/health", timeout=10.0)
    except Exception:
        return False
    caps = resp.headers.get("X-Agnes-Accepts", "")
    return _GZIP_CAPABILITY in [t.strip() for t in caps.split(",")]


def _server_local_md_max_bytes() -> int:
    try:
        response = api_get("/api/health", timeout=10.0)
        response.raise_for_status()
        limit = int(response.json().get("upload_limits", {}).get("local_md_max_bytes", 1_048_576))
        return limit if limit > 0 else 1_048_576
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, OverflowError):
        return 1_048_576


def _local_md_limit_warning(limit: int) -> None:
    typer.echo(f"warn: CLAUDE.local.md skipped: exceeds the server limit of {limit} bytes", err=True)


def _post_session(payload: bytes, name: str, use_gzip: bool, data: dict | None):
    if use_gzip:
        payload = gzip.compress(payload)
        name = f"{name}.gz"
    return api_post("/api/upload/sessions", files={"file": (name, BytesIO(payload))}, data=data)


def _upload_one(
    transcript: Path, use_gzip: bool = False, name: str | None = None, memory_manifest: list[dict] | None = None
) -> tuple[bool, dict]:
    """Upload a single session jsonl. Returns (success, error_or_meta).

    The on-disk bytes are redacted (JWT-shaped tokens stripped, #753) into an
    in-memory buffer before upload — transcripts are bounded in size, so
    holding a redacted copy in memory is fine. With ``use_gzip`` the redacted
    buffer is additionally gzip-compressed and the part filename gains a
    ``.gz`` suffix (server capability ``session-gzip``); redaction ALWAYS
    happens first, on the raw bytes. The ledger records the on-disk size
    (see the caller), not this buffer's size.
    """
    if not transcript.exists():
        return False, {"file": transcript.name, "error": "file not found on disk"}
    try:
        payload = redact_bytes(transcript.read_bytes())
        name = name or transcript.name
        data = {"memory_manifest": json.dumps(memory_manifest)} if memory_manifest else None
        if len(payload) > _SERVER_SESSION_MAX_BYTES:
            candidates = compactions(payload, _SERVER_SESSION_MAX_BYTES)
        else:
            candidates = itertools.chain((payload,), compactions(payload, len(payload) - 1))
        resp = None
        compacted = False
        for body in candidates:
            compacted = body is not payload
            resp = _post_session(body, name, use_gzip, data)
            if resp.status_code != 413:
                break
        if resp is None:
            return False, {"file": transcript.name, "status": 413, "compacted": True}
    except Exception as exc:
        return False, {"file": transcript.name, "error": str(exc)}
    if resp.status_code == 200:
        return True, {"file": transcript.name, "compacted": compacted}
    return False, {"file": transcript.name, "status": resp.status_code, "compacted": compacted}


def _other_client_candidates(
    workspace: Path, clients: list[str], transcript: Path | None
) -> tuple[list[tuple[str, str, Path]], list[tuple[str, Path, str]]]:
    from cli.clients import _codex_sessions, get

    found: list[tuple[str, str, Path]] = []
    skips: list[tuple[str, Path, str]] = []
    for cid in clients:
        if cid == _CLAUDE:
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


def _partition(
    workspace: Path,
    clients: list[str] | None = None,
    transcript: Path | None = None,
    other: list[tuple[str, str, Path]] | None = None,
) -> tuple[list[tuple[str, Path, int]], list[tuple[str, Path]], int, int]:
    """Scan the workspace session folder and split transcripts into
    ``(to_upload, private_hits, skipped_unchanged, skipped_failed)``.

    - private (session_id on the private list) -> ``private_hits`` (skip + audit)
    - permanently failed (session_id in the failed-log) -> skipped, never
      retried — the scan-based equivalent of the old queue dropping a
      permanently-rejected entry; without this the same 4xx-rejected file would
      re-upload (and re-fail, and re-log) on every SessionEnd hook
    - already uploaded at the same byte size -> ``skipped_unchanged``
    """
    clients = clients or [_CLAUDE]
    candidates: list[tuple[str, str, Path]] = []
    if _CLAUDE in clients:
        if transcript is not None:
            known = {p.resolve() for p in list_session_files(workspace)}
            if transcript.resolve() in known:
                candidates.append((transcript.stem, transcript.stem, transcript))
        else:
            candidates.extend((p.stem, p.stem, p) for p in list_session_files(workspace))
    claude_paths = {p for _, _, p in candidates}
    if other is None:
        other, _skips = _other_client_candidates(workspace, clients, transcript)
    candidates.extend(other)
    uploaded = read_uploaded(workspace)
    private_ids = read_all_private(workspace)
    failed_ids = read_failed_sessions(workspace)

    to_upload: list[tuple[str, Path, int]] = []
    private_hits: list[tuple[str, Path]] = []
    skipped_unchanged = 0
    skipped_failed = 0
    for sid, private_id, p in candidates:
        if private_id and private_id in private_ids:
            private_hits.append((private_id, p))
            continue
        if sid and sid in failed_ids:
            skipped_failed += 1
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        prev = uploaded.get(sid)
        if prev is not None and (prev == size or (p in claude_paths and size < prev)):
            skipped_unchanged += 1
            continue
        if size == 0 or (p in claude_paths and not has_conversation(p)):
            continue
        to_upload.append((sid, p, size))
    return to_upload, private_hits, skipped_unchanged, skipped_failed


def _retract_private_hits(workspace: Path, results: dict) -> None:
    _retract_uploaded_private(workspace, results)
    _hide_private_telemetry(workspace, results)


def _private_results() -> dict:
    return {
        "retracted": 0,
        "retract_failed": 0,
        "retract_timed_out": 0,
        "retract_unsupported": 0,
        "private_removed": [],
        "private_unresolved": {},
    }


_UNRESOLVED_COUNTERS = {FAILED: "retract_failed", TIMEOUT: "retract_timed_out", UNSUPPORTED: "retract_unsupported"}


def _record_removal(results: dict, session_id: str, outcome: Outcome) -> None:
    from cli.lib.telemetry_private import REMOVED

    if outcome.kind in (RETRACTED, REMOVED):
        results["retracted"] += 1
        if session_id not in results["private_removed"]:
            results["private_removed"].append(session_id)
        return
    counter = _UNRESOLVED_COUNTERS.get(outcome.kind)
    if counter is None:
        return
    results[counter] += 1
    seen = results["private_unresolved"].setdefault(session_id, [])
    if asdict(outcome) not in seen:
        seen.append(asdict(outcome))


def _retract_uploaded_private(workspace: Path, results: dict) -> None:
    pending = [(sid, key) for sid in sorted(read_all_private(workspace)) for key in pending_keys_for(workspace, sid)]
    if not pending:
        return
    if not server_supports_retract():
        for sid, _key in pending:
            _record_removal(results, sid, Outcome(UNSUPPORTED, NOT_SUPPORTED))
        return
    for sid, key in pending:
        _record_removal(results, sid, retract_uploaded(workspace, key))


def _hide_private_telemetry(workspace: Path, results: dict) -> None:
    from cli.lib import telemetry_private

    pending = telemetry_private.pending_private(workspace)
    if not pending or not telemetry_private.server_supports_private():
        return
    for session_id in pending:
        outcome = telemetry_private.send_private(workspace, session_id)
        if outcome.kind != UNSUPPORTED:
            _record_removal(results, session_id, outcome)


def _private_removal_pending(workspace: Path) -> bool:
    from cli.lib.telemetry_private import pending_private

    return bool(pending_private(workspace)) or any(
        pending_keys_for(workspace, sid) for sid in read_all_private(workspace)
    )


def retract_pending_private(workspace: Path) -> dict | None:
    if not _private_removal_pending(workspace):
        return _private_results()
    with acquire_or_skip(workspace) as lock:
        if lock is None:
            return None
        results = _private_results()
        _retract_private_hits(workspace, results)
        return results


def _resolve_clients(workspace: Path, clients: list[str] | None, transcript: Path | None) -> list[str]:
    from cli.clients import client_ids, workspace_clients

    if clients:
        unknown = [c for c in clients if c not in client_ids()]
        if unknown:
            typer.echo(f"Unknown client: {', '.join(unknown)} (known: {', '.join(client_ids())})", err=True)
            raise typer.Exit(2)
        return list(dict.fromkeys(clients))
    if transcript is not None:
        from cli.clients._codex_sessions import read_rollout_meta

        return ["codex"] if read_rollout_meta(transcript) is not None else [_CLAUDE]
    return workspace_clients(workspace) or [_CLAUDE]


def _log_resumed_skips(workspace: Path, skips: list[tuple[str, Path, str]], now: datetime) -> None:
    for sid, p, reason in skips:
        if not session_skip_logged(workspace, sid, reason):
            mark_session_skipped(workspace, sid, p, reason, now)


@push_app.callback(invoke_without_command=True)
def push(
    quiet: bool = typer.Option(
        False,
        "--quiet",
        help="Suppress success stdout (errors still surface on stderr).",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit a single JSON object summarizing the upload."),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="List what would be uploaded without sending anything.",
    ),
    client: list[str] = typer.Option(
        None,
        "--client",
        help="Client whose sessions to upload (repeatable). Default: the workspace's clients.",
    ),
    transcript: Path = typer.Option(
        None,
        "--transcript",
        help="Upload just this session file (used by the SessionEnd hook).",
    ),
    workspace_dir: Path = typer.Option(
        None,
        "--workspace",
        help="Upload for the workspace containing this folder (used by the SessionEnd hook). "
        "Default: the workspace `agnes init` set up last.",
    ),
):
    """Upload new/grown session jsonls + CLAUDE.local.md from this workspace."""
    if not isinstance(client, list):
        client = None
    if not isinstance(transcript, Path):
        transcript = None
    if not isinstance(workspace_dir, Path):
        workspace_dir = None
    server_url = get_server_url()
    if not server_url:
        typer.echo(
            render_error(
                0,
                {
                    "detail": {
                        "kind": "server_unreachable",
                        "hint": "No server configured. Run: agnes init --server-url <URL> --token <PAT>",
                    }
                },
            ),
            err=True,
        )
        raise typer.Exit(1)

    token = get_token()
    if not token:
        typer.echo(
            render_error(
                0,
                {
                    "detail": {
                        "kind": "auth_failed",
                        "hint": "No token. Run: agnes auth import-token --token <PAT>",
                    }
                },
            ),
            err=True,
        )
        raise typer.Exit(1)

    # The workspace root is the ONLY anchor. Without it we can't locate the
    # Claude Code session folder OR the workspace's CLAUDE.local.md, so push
    # is a clean no-op (exit 0). `agnes init` writes it; `agnes self-upgrade`
    # back-fills it on the next SessionStart for older clients.
    workspace_root = get_workspace_root()
    if workspace_dir is not None:
        from cli.lib.workspace_resolve import workspace_containing

        found = workspace_containing(workspace_dir)
        if found is not None:
            workspace_root = str(found)
    if not workspace_root:
        if as_json:
            typer.echo(
                json.dumps(
                    {
                        "sessions": 0,
                        "local_md": False,
                        "errors": [],
                        "private_skipped": 0,
                        **_private_results(),
                        "dropped_permanent": 0,
                        "skipped_unchanged": 0,
                        "skipped_failed": 0,
                        "compacted": 0,
                        "workspace_root": None,
                        "content_export": None,
                    }
                )
            )
        elif not quiet:
            typer.echo(
                "No workspace_root in config — nothing to upload. Run `agnes init` to set it.",
                err=True,
            )
        return

    workspace = Path(workspace_root)
    from cli.profile import check_workspace_binding

    check_workspace_binding(workspace)
    local_md = workspace / ".claude" / "CLAUDE.local.md"
    has_local_md = local_md.exists()
    clients = _resolve_clients(workspace, client, transcript)
    export_policy = read_policy(workspace)
    export_on = export_policy.enabled
    if not export_on:
        has_local_md = False

    # ---- DRY RUN ----------------------------------------------------------
    # Read-only planning; safe to compute outside the push lock.
    if dry_run:
        local_md_skip = None
        if has_local_md:
            local_md_limit = _server_local_md_max_bytes()
            try:
                if local_md.stat().st_size > local_md_limit:
                    local_md_skip = {"reason": "local_md_too_large", "max_bytes": local_md_limit}
            except OSError:
                local_md_skip = {"reason": "local_md_unreadable"}
        if export_on:
            to_upload, private_hits, skipped_unchanged, skipped_failed = _partition(workspace, clients, transcript)
        else:
            to_upload, private_hits, skipped_unchanged, skipped_failed = [], [], 0, 0
        plan = {
            "dry_run": True,
            "content_export": {"enabled": export_on, "source": export_policy.source},
            "would_upload": {
                "sessions": [str(p) for _sid, p, _sz in to_upload],
                "local_md": str(local_md) if has_local_md and local_md_skip is None else None,
            },
            "would_skip_private": [{"session_id": sid, "path": str(p)} for sid, p in private_hits],
            "would_skip_local_md": local_md_skip,
            "summary": {
                "sessions_count": len(to_upload),
                "private_skipped_count": len(private_hits),
                "skipped_unchanged": skipped_unchanged,
                "skipped_failed": skipped_failed,
                "local_md_present": has_local_md,
                "uploaded_log": str(uploaded_log_path(workspace)),
            },
        }
        if as_json:
            typer.echo(json.dumps(plan, indent=2))
            return
        if quiet:
            return
        typer.echo(f"Dry run - would upload {len(to_upload)} session file(s)")
        if not export_on:
            typer.echo(describe_policy(export_policy))
        for _sid, p, _sz in to_upload:
            typer.echo(f"  {p}")
        if private_hits:
            typer.echo(f"Would skip {len(private_hits)} private session(s):")
            for sid, p in private_hits:
                typer.echo(f"  [{sid}] {p}")
        if local_md_skip is not None:
            if local_md_skip["reason"] == "local_md_too_large":
                _local_md_limit_warning(local_md_limit)
            else:
                typer.echo("warn: CLAUDE.local.md skipped: file is unavailable", err=True)
        elif has_local_md:
            typer.echo(f"Would upload CLAUDE.local.md  ({local_md})")
        else:
            typer.echo("No CLAUDE.local.md to upload")
        return

    # ---- REAL RUN ---------------------------------------------------------
    # Acquire single-instance lock. Silent exit if another push already holds
    # it — typical when several SessionEnd hooks fire at once.
    with acquire_or_skip(workspace) as lock:
        if lock is None:
            return  # another push has the lock; this one no-ops

        # Recompute the scan/partition INSIDE the lock: a push that held the
        # lock while we waited may have uploaded transcripts and grown the
        # ledger (or consulted the private list), so reading before the lock
        # could re-upload an already-handled file or miss a fresh marker.
        if export_on:
            other, session_skips = _other_client_candidates(workspace, clients, transcript)
            to_upload, private_hits, skipped_unchanged, skipped_failed = _partition(
                workspace, clients, transcript, other=other
            )
        else:
            session_skips, to_upload, private_hits, skipped_unchanged, skipped_failed = [], [], [], 0, 0

        results: dict = {
            "sessions": 0,
            "local_md": False,
            "errors": [],
            "private_skipped": 0,
            **_private_results(),
            "dropped_permanent": 0,
            "compacted": 0,
            "skipped_unchanged": skipped_unchanged,
            "skipped_failed": skipped_failed,
            "workspace_root": str(workspace),
            "content_export": {"enabled": export_on, "source": export_policy.source},
        }
        now = datetime.now(timezone.utc)

        # Private sessions: never upload. Audit-log each only ONCE — the file
        # stays on disk across runs and the private list is persistent, so
        # re-logging every push would grow the audit trail unboundedly. The
        # per-run counter still reflects all private sessions skipped this run.
        already_skipped = read_private_skipped_sessions(workspace)
        for sid, p in private_hits:
            results["private_skipped"] += 1
            if sid not in already_skipped:
                mark_private_skipped(workspace, sid, p, now)
                already_skipped.add(sid)

        _retract_private_hits(workspace, results)

        # One capability probe per run, and only when there is work — a
        # no-change push (the common SessionEnd case) makes no extra request.
        _log_resumed_skips(workspace, session_skips, now)
        use_gzip = bool(to_upload) and _server_accepts_gzip()

        for sid, p, size in to_upload:
            manifest = manifest_for_session(workspace, p) if sid == p.stem else None
            ok, info = _upload_one(p, use_gzip=use_gzip, name=f"{sid}.jsonl", memory_manifest=manifest)
            if ok:
                results["sessions"] += 1
                if info.get("compacted"):
                    results["compacted"] += 1
                # Record immediately (crash-safe): the next push won't re-send.
                mark_uploaded(workspace, sid, size, now)
                continue
            results["errors"].append(info)
            if _is_permanent_failure(info):
                # 4xx (except 401 / 408 / 429): server will never accept it.
                mark_failed_permanent(workspace, sid, p, info["status"], now, after_compaction=info["status"] == 413)
                results["dropped_permanent"] += 1
            # Transient (401 / 408 / 429 / 5xx / network / file-not-found):
            # leave it OUT of the ledger so the next push retries.

        # Upload CLAUDE.local.md from the anchored workspace root. Redacted
        # (#753) for the same reason as sessions — analysts sometimes paste
        # tokens/credentials into it while documenting local setup.
        if has_local_md:
            try:
                limit = _server_local_md_max_bytes()
                with local_md.open("rb") as handle:
                    raw = handle.read(limit + 1)
                if len(raw) > limit:
                    _local_md_limit_warning(limit)
                else:
                    content = redact_text(raw.decode("utf-8"))
                    if len(content.encode("utf-8")) > limit:
                        _local_md_limit_warning(limit)
                    else:
                        resp = api_post("/api/upload/local-md", json={"content": content})
                        if resp.status_code == 200:
                            results["local_md"] = True
                        elif (
                            resp.status_code == 422
                            and isinstance(resp.json().get("detail"), dict)
                            and resp.json()["detail"].get("error") == "local_md_too_large"
                        ):
                            _local_md_limit_warning(resp.json()["detail"]["max_bytes"])
                        else:
                            results["errors"].append({"file": "CLAUDE.local.md", "status": resp.status_code})
            except Exception as exc:
                results["errors"].append({"file": "CLAUDE.local.md", "error": str(exc)})

        # Client-reported CLI audit events (F3 — audit-full-coverage plan,
        # Task 9). Best-effort, after sessions: drains up to 500 events
        # spooled by `agnes query`/`agnes explore` local runs and uploads
        # them in one batch. A server outage (or any other failure) must
        # NOT fail `agnes push` — `commit_drain()` only runs on a 200, so a
        # failed upload leaves the spool intact for the next push to retry.
        try:
            spooled_events = drain_spool(max_events=500)
            if spooled_events:
                resp = api_post("/api/upload/audit-events", json={"events": spooled_events})
                if resp.status_code == 200:
                    commit_drain()
        except Exception:
            pass

    # Render output.
    if as_json:
        typer.echo(json.dumps(results))
        return

    if quiet:
        if results["errors"]:
            for e in results["errors"]:
                typer.echo(f"warn: {e}", err=True)
        return

    if not export_on:
        typer.echo(f"{describe_policy(export_policy)}; no session content or CLAUDE.local.md was uploaded.")
    else:
        typer.echo(f"Uploaded {results['sessions']} sessions")
        if results["compacted"]:
            typer.echo(
                f"Shortened {results['compacted']} session(s) over the server size limit before upload; "
                f"your local transcripts are unchanged"
            )
    if results["private_skipped"]:
        typer.echo(
            f"Skipped {results['private_skipped']} private session(s) (see .claude/agnes-sessions-private-skipped.txt)"
        )
    if results["retracted"]:
        typer.echo(f"Removed {results['retracted']} copy(ies) of private session(s) already on the server")
    if results["retract_failed"]:
        typer.echo(
            f"Could not remove {results['retract_failed']} copy(ies) of private session(s) from the server; will retry"
        )
    if results["retract_timed_out"]:
        typer.echo(
            f"Removing {results['retract_timed_out']} copy(ies) of private session(s) timed out; "
            f"the server may have finished it, checked again on the next push"
        )
    if results["retract_unsupported"]:
        typer.echo(
            f"This server cannot remove {results['retract_unsupported']} already uploaded copy(ies) of private "
            f"session(s) yet; they are removed automatically once the server is updated",
            err=True,
        )
    if results["dropped_permanent"]:
        typer.echo(
            f"Dropped {results['dropped_permanent']} session(s) with permanent failure "
            f"(see .claude/agnes-sessions-failed.txt)"
        )
    if results["skipped_failed"]:
        typer.echo(
            f"Skipped {results['skipped_failed']} session(s) previously logged as "
            f"permanently failed (clear .claude/agnes-sessions-failed.txt to retry)"
        )
    if results["local_md"]:
        typer.echo("Uploaded CLAUDE.local.md")
    if results["errors"]:
        for e in results["errors"]:
            typer.echo(f"warn: {e}", err=True)
