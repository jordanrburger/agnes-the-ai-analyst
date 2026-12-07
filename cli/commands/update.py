"""`agnes update` — one idempotent, best-effort convergence of the workspace + CLI.

A single command that brings a workspace (and the CLI itself) to the instance's
correct, current, healthy state — and the recommended way to repair a broken
install or pick up a new release. Runs the same whether triggered automatically
(SessionStart hook, detached) or manually (`agnes update` typed in a terminal).

Steps, in order, each wrapped so one failure never aborts the rest:

  1. CLI binary self-upgrade — the ONLY step with a rollback: a direct uv/pip
     reinstall guarded by a smoke test, with best-effort rollback to the prior
     wheel where one is available (in `cli/commands/self_upgrade.py`; a fully
     staged swap is a separate, not-yet-implemented hardening). A
     freshly-installed binary becomes active on the NEXT `agnes` invocation:
     the running interpreter can't replace itself, and `os.execv` is unreliable
     on Windows, so there is deliberately NO re-exec. Steps 2-6 run on the
     current binary.
  2. Workspace template — OVERRIDE: safe 3-way merge (backs up analyst edits to
     `.bak`, retaining only the most recent few) only when the server template
     SHA moved; DEFAULT: refresh the server-rendered CLAUDE.md, backing it up
     (with the same retention) before overwrite — unless the only difference
     from the on-disk copy is a date-rollover stamp (#1476).
  3. Agnes-owned settings — hooks / statusLine / managed slash-commands. Agnes
     owns these in BOTH modes and (re)asserts them authoritatively; foreign
     hook entries and a user statusLine are preserved.
  3b. Launcher shortcut — migrate a legacy rc-function launcher to the
     ~/.local/bin script; skipped when no prior install evidence exists (so
     the `agnes init --no-shortcut` opt-out survives updates).
  4. Marketplace plugins — bootstrap when the clone is missing, else cheap
     `--check` and a full reconcile on drift.
  4b. Session export policy — records the explicit content-export policy for a
     workspace that predates it, and removes server copies of sessions since
     marked private. Never uploads session content or CLAUDE.local.md.
  5. Data — `agnes pull` (MD5-skip, atomic sidecar swap; already idempotent).
  6. Report — append a JSON line recording the run outcome to the (rotated)
     `<workspace>/.claude/agnes/update.log`. Template/init sentinels are NOT
     touched here; they are managed by the workspace/init helpers (Step 2).

Only ONE update runs at a time: the command holds
`~/.config/agnes/update.lock` (cross-platform `filelock`); a second invocation
from any source exits 0 immediately. The OS releases the lock on process exit
(including crash), so the next run always proceeds. The command sets
`AGNES_NO_UPDATE_CHECK=1` for itself and its children so its own internal
`agnes` sub-invocations don't re-trigger the background auto-update.

Steps other than the CLI swap have no rollback and need none — they are
idempotent / safe to re-run, so a partial or failed run converges on the next
run.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO, cast

import typer

from cli.config import _config_dir, base_token, get_server_url, get_token, get_workspace_root, load_config

update_app = typer.Typer(
    name="update",
    help="Converge this workspace + the agnes CLI to the instance's current healthy state.",
    invoke_without_command=True,
)

# Keep the report from growing unbounded across hundreds of SessionStart runs.
_REPORT_MAX_BYTES = 256 * 1024
_CAUSE_MAX_CHARS = 300


class _StderrTail:
    def __init__(self, stream: TextIO) -> None:
        self._stream = stream
        self._last = ""
        self.encoding = stream.encoding
        self.errors = stream.errors

    def write(self, text: str) -> int:
        if text and not text.isspace():
            self._last = text
        return self._stream.write(text)

    def writelines(self, lines: Iterable[str]) -> None:
        for line in lines:
            self.write(line)

    def flush(self) -> None:
        self._stream.flush()

    def isatty(self) -> bool:
        return self._stream.isatty()

    def fileno(self) -> int:
        return self._stream.fileno()

    def cause(self) -> str:
        text = " ".join(self._last.split())
        return text if len(text) <= _CAUSE_MAX_CHARS else "..." + text[-(_CAUSE_MAX_CHARS - 3) :]


@contextlib.contextmanager
def _stderr_tail() -> Iterator[_StderrTail]:
    tail = _StderrTail(sys.stderr)
    with contextlib.redirect_stderr(cast(TextIO, tail)):
        yield tail


def _with_cause(detail: str, cause: str) -> str:
    return f"{detail}: {cause}" if cause else detail


def _agnes_version() -> str:
    try:
        import importlib.metadata as _md

        return _md.version("agnes-the-ai-analyst")
    except Exception:
        return "unknown"


def _utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _mask_volatile_dates(text: str) -> str:
    """Replace ISO ``YYYY-MM-DD`` date substrings with a fixed placeholder.

    ``GET /api/welcome`` re-renders the workspace-prompt template on every
    call. The shipped default template (and any admin-authored override) can
    end with a "generated {{ today }}" stamp, so an otherwise-unchanged
    instance still renders different bytes at every UTC date rollover
    (#1476). Masking date-shaped substrings before the content-equality
    check in :func:`_refresh_default_claude_md` keeps a pure date rollover
    from counting as a real change; a genuine content change still differs
    after masking and still triggers the normal backup-then-overwrite.
    """
    return _ISO_DATE_RE.sub("<date>", text)


def _resolve_workspace() -> Path | None:
    """Locate the analyst workspace, so `agnes update` works from any cwd.

    Order: ``AGNES_LOCAL_DIR`` (an explicit operator/CI override — nothing in
    this tree sets it, see the audit in ``cli/lib/workspace_resolve.py``; an
    earlier version of this docstring claimed Claude Code's hook did, which was
    never true) → ``get_workspace_root()`` (the config anchor written by
    ``agnes init``) → the current dir IF it looks initialised. Returns ``None``
    when no initialised workspace can be found — the CLI step still runs (it is
    workspace-independent); the workspace steps are skipped with a note.

    Consequence worth stating, because the user-level SessionStart hook makes
    it reachable from anywhere: with the global layer enabled, opening an
    unrelated repository resolves the ANCHOR and runs the workspace chain
    against it, ``_step_pull`` included. That is the documented "keeps data
    fresh from any repo" behaviour rather than an accident, and its cost is
    bounded — ``agnes pull`` downloads only parquets whose MD5 changed, and
    the single-instance lock means a burst of session starts does not multiply
    it — but the FIRST run after enabling can be a large download triggered
    from a repository that has nothing to do with the data.
    """
    workspace = _resolve_workspace_unchecked()
    if workspace is not None:
        from cli.profile import check_workspace_binding

        check_workspace_binding(workspace)
    return workspace


def _resolve_workspace_unchecked() -> Path | None:
    env_dir = os.environ.get("AGNES_LOCAL_DIR")
    if env_dir:
        return Path(env_dir).resolve()
    root = get_workspace_root()
    if root:
        return Path(root).resolve()
    cwd = Path.cwd()
    if (cwd / ".claude" / "init-complete").exists():
        return cwd
    return None


def _step_bootstrap_token_cleanup(report: list[dict]) -> None:
    """Remove a leftover ``~/.agnes/token`` once the saved credential is proven.

    Step 4 of the web install guide writes the bootstrap token file; only
    ``agnes init`` consumes and deletes it. On the reconcile path (this
    command) the file used to survive indefinitely — a plaintext 90-day
    credential on disk guarded only by umask/NTFS ACLs. Once this run has
    completed an authenticated server round-trip (a workspace/pull step
    that neither errored nor was skipped), the saved credential in
    ``~/.config/agnes/token.json`` is proven to work and the bootstrap file
    is redundant — remove it. When NO step proved the credential (auth
    failure, offline run), the file is kept on purpose: it is exactly the
    input the expired-credential recovery (``agnes init --force
    --token-file``) needs.
    """
    from cli.profile import bootstrap_token_path

    bootstrap = bootstrap_token_path()
    try:
        exists = bootstrap.is_file()
    except OSError:
        exists = False
    if not exists:
        return  # nothing to clean; no report noise
    proven = any(
        step.get("stage") in ("workspace", "pull") and step.get("status") not in ("error", "skipped") for step in report
    )
    if not proven:
        report.append(
            {
                "stage": "bootstrap-token",
                "status": "skipped",
                "detail": "leftover ~/.agnes/token kept — no authenticated step succeeded this run",
            }
        )
        return
    try:
        bootstrap.unlink()
        report.append(
            {
                "stage": "bootstrap-token",
                "status": "ok",
                "detail": "removed leftover ~/.agnes/token (saved credential verified this run)",
            }
        )
    except OSError as exc:
        report.append(
            {
                "stage": "bootstrap-token",
                "status": "error",
                "detail": f"could not remove leftover ~/.agnes/token: {exc}",
            }
        )


def _run_step(name: str, fn: Callable[[], None], report: list[dict]) -> None:
    """Run one convergence step, swallowing any failure into the report.

    Best-effort contract: a single broken step (corrupt file, network blip,
    programming error) must never abort the remaining steps or flip the exit
    code. ``typer.Exit`` raised by reused command internals is treated as a
    recorded outcome, not a fatal error.
    """
    from cli.client import RedirectHardStop

    try:
        with _stderr_tail() as tail:
            fn()
    except typer.Exit as exc:  # reused internals signal via exit codes
        code = getattr(exc, "exit_code", 0)
        if code not in (0, None):
            report.append({"stage": name, "status": "error", "detail": _with_cause(f"exit_code={code}", tail.cause())})
    except RedirectHardStop as exc:
        # Opting in by name: this does not derive from `Exception`, so the
        # clause below never sees it. Before, it was a `sys.exit(2)` that
        # walked through every handler here and ended the run mid-way —
        # taking the report with it, since that is written after the last
        # step. The step isolation this function exists for now covers it.
        #
        # The version floor next door is deliberately NOT opted into: a
        # server that refuses this CLI version must stop the run, not become
        # one row while the remaining steps keep talking to it.
        report.append({"stage": name, "status": "error", "detail": exc.user_message})
    except Exception as exc:  # noqa: BLE001 — best-effort by design
        report.append({"stage": name, "status": "error", "detail": f"{type(exc).__name__}: {exc}"})


def _step_open_items() -> None:
    from cli.commands.open_items import refresh_cache

    try:
        refresh_cache()
    except Exception:  # noqa: BLE001
        return


def _step_server_features() -> None:
    from cli.lib.server_features import refresh_server_features

    refresh_server_features()


# --------------------------------------------------------------------------- #
# Step 1 — CLI binary (only step with a rollback)
# --------------------------------------------------------------------------- #
def _step_cli(*, quiet: bool, report: list[dict]) -> None:
    from cli.commands import self_upgrade as su
    from cli.update_check import UpdateInfo
    from cli.upgrade_status import record_outcome

    if su.is_app_bundle_install():
        report.append(
            {
                "stage": "cli",
                "status": "skipped",
                "reason": su.APP_BUNDLE_SKIP_REASON,
                "detail": su.APP_BUNDLE_MESSAGE,
            }
        )
        return

    relocation = su.relocate_out_of_package(quiet=quiet)
    if relocation is not None:
        status = relocation["status"] if relocation["status"] in ("staged", "deferred") else "error"
        report.append({"stage": "cli", "status": status, "detail": relocation["detail"]})
        return

    info = su._resolve_info(force=False)
    if isinstance(info, su._Redirected):
        # THIS is the unattended path: `agnes init` installs one detached
        # `agnes update --quiet` as the SessionStart hook, not
        # `agnes self-upgrade`. Folding a redirect into "already current /
        # offline" below would keep the falsely reassuring no-op alive on the
        # only path that runs by itself — and skip `record_outcome`, so the
        # #478 counter (the sole channel a silent path has) would never move.
        # (Devin Review on #1275.)
        record_outcome(success=False, reason=info.reason)
        report.append(
            {
                "stage": "cli",
                "status": "error",
                "detail": f"{info.reason}; run `agnes self-upgrade` for the remedy",
            }
        )
        return
    if info is None:
        # Genuinely current — a probe that completed and concluded "nothing to
        # do" is a healthy pipeline, so reset the #478 counter the same way
        # the interactive command does. Without this, a redirect counted here
        # while the CLI happened to be current kept warning "server moved"
        # after the server was fixed. (Devin Review on #1275.)
        record_outcome(success=True)
        report.append({"stage": "cli", "status": "ok", "detail": "already current"})
        return
    if not isinstance(info, UpdateInfo):
        # Offline / unreachable — a transient blip must neither count as a
        # failure nor clear an accumulated one; the counter stays untouched.
        report.append({"stage": "cli", "status": "ok", "detail": "offline"})
        return
    from cli.profile import is_default

    if not is_default():
        report.append(
            {
                "stage": "cli",
                "status": "skipped",
                "detail": f"{info.installed} -> {info.latest} available; the CLI upgrades automatically only from "
                "the default profile — run agnes self-upgrade to upgrade now",
            }
        )
        return
    # `_do_install_with_smoke_and_rollback` records the upgrade outcome itself
    # (with a reason) — we only translate the return code into a report line.
    rc = su._do_install_with_smoke_and_rollback(info, quiet=quiet)
    if rc == su._INSTALL_APP_BUNDLE:
        report.append(
            {
                "stage": "cli",
                "status": "skipped",
                "reason": su.APP_BUNDLE_SKIP_REASON,
                "detail": su.APP_BUNDLE_MESSAGE,
            }
        )
        return
    if rc == su._INSTALL_DEFERRED:
        # Unattended run with no safe rollback artifact — intentionally NOT
        # attempted. Not a failure: the counter is untouched.
        report.append(
            {
                "stage": "cli",
                "status": "deferred",
                "detail": f"{info.installed} -> {info.latest} "
                "(deferred: no safe rollback artifact; will retry next session)",
            }
        )
        return
    if rc == su._INSTALL_STAGED:
        # Windows: the swap was handed to a detached helper that completes after
        # this process exits. Not a failure; the helper records the real outcome.
        # Name the target version so the log says WHAT is being installed.
        report.append(
            {
                "stage": "cli",
                "status": "staged",
                "detail": f"{info.installed} -> {info.latest} "
                "(windows deferred install; completes after this process exits)",
            }
        )
        return
    if rc == su._INSTALL_OK:
        report.append(
            {
                "stage": "cli",
                "status": "updated",
                "detail": f"{info.installed} -> {info.latest} (active next run)",
            }
        )
    else:
        from cli.upgrade_status import read_status

        reason = read_status().get("last_failure_reason") or "install failed"
        report.append({"stage": "cli", "status": "error", "detail": reason})


# --------------------------------------------------------------------------- #
# Step 1b — token expiry (#477; workspace-independent, report-only — never
# interactive, mirrors the CLI step's placement).
# --------------------------------------------------------------------------- #
def _step_token(token: str | None, report: list[dict]) -> None:
    """Surface the stored PAT's expiry as a convergence report line.

    Proactive re-mint (issue #477, Option 3): no refresh-token grant, no PAT
    TTL change. `agnes update` runs unattended via the SessionStart hook, so
    this step is report-only — never a prompt, never a browser launch. The
    interactive stderr nudge (same underlying data) lives in
    `cli/token_status.py::maybe_print_nudge`, wired into the root callback,
    and is separately skipped under `--quiet` so it doesn't fire twice for
    the same hook invocation.
    """
    if not token:
        report.append({"stage": "token", "status": "skipped", "detail": "no token configured"})
        return
    from cli.token_status import days_remaining, format_status_line, get_renew_days

    line = format_status_line(token)
    left = days_remaining(token)
    renew_days = get_renew_days()
    if left is not None and left <= 0:
        # Already dead: every authenticated step after this one will 401.
        # Its own status (not "renew-soon") so readers such as the statusline
        # can tell "renew this week" from "nothing is syncing any more" —
        # and regardless of the nudge window, which only governs the warning.
        report.append({"stage": "token", "status": "expired", "detail": line})
    elif left is not None and renew_days > 0 and left <= renew_days:
        report.append({"stage": "token", "status": "renew-soon", "detail": line})
    else:
        report.append({"stage": "token", "status": "ok", "detail": line})


# --------------------------------------------------------------------------- #
# Step 2 — workspace template (OVERRIDE merge / DEFAULT CLAUDE.md)
# --------------------------------------------------------------------------- #
def _running_cli_version() -> str:
    try:
        import importlib.metadata as _md

        return _md.version("agnes-the-ai-analyst")
    except Exception:  # noqa: BLE001
        return "unknown"


def _has_codex(workspace: Path) -> bool:
    from cli import clients as client_registry

    return "codex" in client_registry.workspace_clients(workspace)


def _step_codex_workspace(workspace: Path, *, report: list[dict]) -> None:
    from cli.clients import _codex_workspace
    from cli.clients.codex import _config_path

    try:
        linked = _codex_workspace.link_skills(workspace)
        regenerated = _codex_workspace.regenerate_agents_md(workspace)
        budget = _codex_workspace.converge_instruction_limit(workspace, user_config=_config_path())
        _codex_workspace.ensure_root_marker(_config_path())
    except (OSError, _codex_workspace._toml.TomlEditError) as exc:
        report.append({"stage": "codex", "status": "error", "detail": f"{type(exc).__name__}: {exc}"})
        return
    detail = f"{len(linked)} skills linked" + ("; instructions regenerated" if regenerated else "")
    detail += f"; {budget.detail}"
    report.append({"stage": "codex", "status": "error" if budget.state == "unknown" else "ok", "detail": detail})


def _step_workspace(workspace: Path, *, server_url: str, token: str, report: list[dict]) -> None:
    _step_workspace_template(workspace, server_url=server_url, token=token, report=report)
    if _has_codex(workspace):
        _step_codex_workspace(workspace, report=report)


def _step_workspace_template(workspace: Path, *, server_url: str, token: str, report: list[dict]) -> None:
    from cli.lib.initial_workspace import (
        apply_update,
        download_zip,
        probe_status,
        write_agnes_env,
    )
    from cli.lib.override import read_override_metadata
    from src.initial_workspace import is_override_workspace

    status = probe_status(server_url, token)
    if status is not None and status.configured:
        # OVERRIDE mode (Initial Workspace Template configured).
        if not status.synced:
            report.append(
                {
                    "stage": "workspace",
                    "status": "skipped",
                    "detail": "template configured but not synced (ask admin to Sync now)",
                }
            )
            return
        sentinel = read_override_metadata(workspace) or {}
        if not is_override_workspace(workspace):
            report.append(
                {
                    "stage": "workspace",
                    "status": "skipped",
                    "detail": "no override sentinel; run `agnes update-workspace` once interactively",
                }
            )
        elif sentinel.get("template_sha") == status.template_sha:
            report.append({"stage": "workspace", "status": "ok", "detail": "template already current"})
        else:
            # A missing stored baseline (pre-baseline install, or a workspace
            # that was moved — the baseline is keyed by absolute path) is safe:
            # the 3-way engine backs up every file that differs from the new
            # template before overwriting, and apply_update() then establishes
            # the baseline so the next run is a precise merge.
            new_zip = download_zip(server_url, token)
            result = apply_update(workspace, new_zip, status, server_url, token, agnes_version=_agnes_version())
            report.append(
                {
                    "stage": "workspace",
                    "status": "merged",
                    "detail": {
                        "created": len(result.created),
                        "updated": len(result.updated),
                        "backed_up": [b for _, b in result.backed_up],
                        "template_sha": (status.template_sha or "")[:10],
                    },
                }
            )
        # Refresh per-tenant operator params regardless of the merge decision.
        # A raised exception is a real failure (surface it in the report); a
        # None return is a soft signal (older server / empty overlay), not an
        # error — reported as skipped so a genuine write failure stands out.
        try:
            env_path = write_agnes_env(workspace, server_url, token)
        except Exception as exc:  # noqa: BLE001 — best-effort env refresh
            report.append({"stage": "env", "status": "error", "detail": f"{type(exc).__name__}: {exc}"})
        else:
            if env_path is not None:
                report.append({"stage": "env", "status": "ok", "detail": f"{env_path.name} matches the server"})
            else:
                report.append(
                    {
                        "stage": "env",
                        "status": "skipped",
                        "detail": "no connector params (older server / empty overlay)",
                    }
                )
    else:
        # DEFAULT mode — no template; CLAUDE.md is server-rendered.
        _refresh_default_claude_md(workspace, server_url=server_url, token=token, report=report)


def _refresh_default_claude_md(workspace: Path, *, server_url: str, token: str, report: list[dict]) -> None:
    from cli.client import api_get
    from cli.lib.pull import _override_server_env
    from src.initial_workspace import _prune_backups, _unique_bak_path

    with _override_server_env(server_url, token):
        resp = api_get("/api/welcome", params={"server_url": server_url})
    resp.raise_for_status()
    content = resp.json().get("content", "")
    if not content:
        report.append({"stage": "workspace", "status": "skipped", "detail": "empty /api/welcome content"})
        return
    if _has_codex(workspace):
        from cli.clients import _codex_workspace

        outcome, backup = _codex_workspace.refresh_default_split(workspace, content)
        if outcome != "unowned":
            detail = "codex instructions already current" if outcome == "ok" else "codex instructions updated"
            if backup:
                detail += f" (backup {backup})"
            report.append({"stage": "workspace", "status": outcome, "detail": detail})
            return
    from cli.profile import active_profile, strip_workspace_claude_md_block, sync_workspace_claude_md_block

    claude_md = workspace / "CLAUDE.md"
    if claude_md.exists():
        on_disk = strip_workspace_claude_md_block(claude_md.read_text(encoding="utf-8")).rstrip("\n")
        content_cmp = content.rstrip("\n")
        # #1476: a pure date rollover (the shipped template's "generated
        # {{ today }}" stamp, or a date in an admin override) must not by
        # itself count as a change — mask date-shaped substrings before
        # comparing. A genuine content change still differs after masking.
        if on_disk == content_cmp or _mask_volatile_dates(on_disk) == _mask_volatile_dates(content_cmp):
            report.append({"stage": "workspace", "status": "ok", "detail": "CLAUDE.md already current"})
            return
    backup_name = ""
    if claude_md.exists():
        bak = _unique_bak_path(claude_md.with_name(f"CLAUDE.md.bak.{_utc_stamp()}"))
        bak.write_bytes(claude_md.read_bytes())
        backup_name = bak.name
        _prune_backups(claude_md)
    claude_md.write_text(content, encoding="utf-8")
    sync_workspace_claude_md_block(workspace, active_profile(), server_url)
    report.append(
        {
            "stage": "workspace",
            "status": "refreshed",
            "detail": f"CLAUDE.md updated{f' (backup {backup_name})' if backup_name else ''}",
        }
    )


# --------------------------------------------------------------------------- #
# Step 3 — Agnes-owned settings (hooks / statusline / commands), both modes
# --------------------------------------------------------------------------- #
def _step_agnes_owned(workspace: Path, *, report: list[dict]) -> None:
    from cli.config import resolve_server_url
    from cli.lib.commands import install_claude_commands
    from cli.lib.hooks import install_claude_hooks
    from cli.profile import active_profile, sync_workspace_claude_md_block

    install_claude_hooks(workspace)
    install_claude_commands(workspace)
    sync_workspace_claude_md_block(workspace, active_profile(), resolve_server_url())
    report.append({"stage": "agnes-owned", "status": "ok", "detail": "hooks / statusline / commands reasserted"})


# --------------------------------------------------------------------------- #
# Step 4 — marketplace plugins (bootstrap if missing; full reconcile on drift)
# --------------------------------------------------------------------------- #
def _reassert_enabled_plugins() -> dict[str, list[str]]:
    """Ensure the workspace `settings.json` enables every plugin in the LOCAL
    marketplace manifest; return `{"enabled": [...], "settings_pruned": [...]}`
    — the names newly flipped on and the stale entries dropped.

    Runs on the no-drift path: the marketplace content is current, but step 2's
    template merge (or a manual edit) may have reset `settings.json` and dropped
    the stack's `enabledPlugins` — leaving plugins installed but DISABLED in the
    workspace. Reasserting from the on-disk manifest is cheap (no fetch) and
    idempotent (`_enable_plugins_in_workspace_settings` writes only on change),
    and mirrors how step 3 reasserts hooks/statusline unconditionally. cwd is the
    workspace here (the update callback chdir'd into it), which is where
    `_enable_plugins_in_workspace_settings` writes."""
    from cli.commands.refresh_marketplace import (
        _enable_plugins_in_workspace_settings,
        _read_marketplace_plugin_versions,
        profile_marketplace_ready,
    )

    manifest = _read_marketplace_plugin_versions()
    if not manifest or not profile_marketplace_ready():
        return {"enabled": [], "settings_pruned": []}
    ev: dict[str, list[str]] = {"installed": [], "updated": [], "enabled": []}
    _enable_plugins_in_workspace_settings(manifest, events=ev)
    return {"enabled": ev["enabled"], "settings_pruned": ev.get("settings_pruned", [])}


def _stack_plugins_out_of_sync() -> list[str]:
    from cli.commands.refresh_marketplace import _list_installed_agnes_plugins, _read_marketplace_plugin_versions

    manifest = _read_marketplace_plugin_versions()
    if not manifest:
        return []
    installed = _list_installed_agnes_plugins("project")
    if installed is None:
        return []
    missing = sorted(name for name in manifest if name not in installed)
    outdated = sorted(name for name in manifest if name in installed and installed[name] != manifest[name])
    extra = sorted(set(installed) - set(manifest))
    parts = []
    if missing:
        parts.append("not installed: " + ", ".join(missing))
    if outdated:
        parts.append("outdated: " + ", ".join(outdated))
    if extra:
        parts.append("no longer in the stack: " + ", ".join(extra))
    return parts


# --------------------------------------------------------------------------- #
# Step 3b — launcher shortcut (migrates a legacy rc-function launcher to the
# ~/.local/bin script; no-op when the user never had a shortcut, preserving
# the `agnes init --no-shortcut` opt-out).
# --------------------------------------------------------------------------- #
def _step_launcher(workspace: Path, *, report: list[dict]) -> None:
    from cli.lib.shortcut import migrate_launcher_shortcut

    status = migrate_launcher_shortcut(workspace, quiet=True)
    report.append({"stage": "launcher", "status": "ok", "detail": status})


def _step_marketplace(*, report: list[dict], quiet: bool = False) -> None:
    import contextlib
    import io

    from cli.commands.refresh_marketplace import _EXIT_MARKETPLACE_DRIFT, refresh_marketplace
    from cli.lib.marketplace import clone_dir

    def _invoke(*, check: bool, bootstrap: bool) -> tuple[int, str]:
        # refresh_marketplace echoes progress to stdout; under --json/--quiet
        # that corrupts the single-JSON contract (and the quiet-hook promise),
        # so capture and discard its stdout. Its git subprocesses use
        # capture_output=True, so nothing leaks past this at the fd level.
        sink = contextlib.redirect_stdout(io.StringIO()) if quiet else contextlib.nullcontext()
        with _stderr_tail() as tail:
            try:
                with sink:
                    refresh_marketplace(check=check, bootstrap=bootstrap)
                return 0, ""
            except typer.Exit as exc:
                return int(getattr(exc, "exit_code", 0) or 0), tail.cause()

    from cli.commands.refresh_marketplace import _verify_profile_marketplace

    if not (clone_dir() / ".git").is_dir():
        rc, cause = _invoke(check=False, bootstrap=True)
        unverified = _verify_profile_marketplace() if rc == 0 else None
        if unverified is not None:
            report.append(
                {
                    "stage": "marketplace",
                    "status": "skipped",
                    "detail": f"clone bootstrapped; plugin sync skipped: Claude Code did not register this profile's "
                    f"marketplace ({unverified})",
                }
            )
            return
        report.append(
            {
                "stage": "marketplace",
                "status": "bootstrapped" if rc == 0 else "error",
                "detail": _with_cause(f"clone missing; bootstrap exit={rc}", cause),
            }
        )
        return

    unverified = _verify_profile_marketplace()
    if unverified is not None:
        report.append(
            {
                "stage": "marketplace",
                "status": "skipped",
                "detail": f"plugin sync skipped: Claude Code did not register this profile's marketplace ({unverified})",
            }
        )
        return
    rc, cause = _invoke(check=True, bootstrap=False)
    if rc == _EXIT_MARKETPLACE_DRIFT:
        full, full_cause = _invoke(check=False, bootstrap=True)
        report.append(
            {
                "stage": "marketplace",
                "status": "reconciled" if full == 0 else "error",
                "detail": _with_cause(f"drift detected; reconcile exit={full}", full_cause),
            }
        )
    elif rc == 0 and (out_of_sync := _stack_plugins_out_of_sync()):
        full, full_cause = _invoke(check=False, bootstrap=True)
        report.append(
            {
                "stage": "marketplace",
                "status": "reconciled" if full == 0 else "error",
                "detail": _with_cause(f"stack plugins {'; '.join(out_of_sync)}; reconcile exit={full}", full_cause),
            }
        )
    elif rc == 0:
        # No marketplace drift — but the workspace settings.json may have been
        # reset since the last reconcile (step 2's template merge drops the
        # stack's enabledPlugins). Reassert them from the local manifest so
        # installed stack plugins stay ENABLED; cheap (no fetch) and idempotent.
        # Same sink as _invoke: _enable_plugins_in_workspace_settings echoes
        # its enable/drop notices, and this call sits OUTSIDE the wrapped
        # refresh_marketplace invocation, so under --json/--quiet the lines
        # would leak to raw stdout and break the single-JSON / silent-hook
        # contract (Devin Review on #1105). The outcome reaches the caller
        # via the run report below instead.
        sink = contextlib.redirect_stdout(io.StringIO()) if quiet else contextlib.nullcontext()
        with sink:
            reassert = _reassert_enabled_plugins()
        enabled = reassert["enabled"]
        pruned = reassert["settings_pruned"]
        if enabled or pruned:
            parts = []
            if enabled:
                parts.append(f"re-enabled {len(enabled)} stack plugin(s) in settings.json: " + ", ".join(enabled))
            if pruned:
                parts.append(
                    f"dropped {len(pruned)} stale settings entr{'y' if len(pruned) == 1 else 'ies'}: "
                    + ", ".join(pruned)
                )
            report.append(
                {
                    "stage": "marketplace",
                    "status": "enabled" if enabled else "pruned",
                    "detail": "; ".join(parts),
                }
            )
        else:
            report.append({"stage": "marketplace", "status": "ok", "detail": "plugins already current"})
    else:
        report.append({"stage": "marketplace", "status": "error", "detail": _with_cause(f"check exit={rc}", cause)})


def _step_grok_bot_skills(*, report: list[dict]) -> None:
    from cli.lib import grok_bot_skills
    from cli.lib.marketplace import clone_dir
    from cli.lib.server_features import GROK_BOT_SKILLS, cached_server_features
    from cli.profile import DEFAULT_PROFILE, active_profile

    library = grok_bot_skills.library_dir()
    if library is None or not grok_bot_skills.opted_in() or GROK_BOT_SKILLS not in cached_server_features():
        return
    profile = active_profile()
    if profile != DEFAULT_PROFILE:
        detail = f"profile {profile} is not the default profile"
        report.append({"stage": "grok-bot-skills", "status": "skipped", "detail": detail})
        return
    market = clone_dir()
    marketplace_failed = any(row["stage"] == "marketplace" and row["status"] == "error" for row in report)
    if marketplace_failed or not (market / ".git").is_dir():
        return
    result = grok_bot_skills.sync_skills(market, library)
    detail = f"{len(result.written)} written, {len(result.removed)} removed in {library}"
    if result.skipped:
        detail += f"; {len(result.skipped)} kept because the name is taken by another skill"
    if result.failed:
        detail += f"; could not remove {', '.join(result.failed)}"
    status = "error" if result.failed else "updated" if result.written or result.removed else "ok"
    if status == "ok" and not any(market.glob(grok_bot_skills.SKILL_GLOB)):
        detail = "no skills: turn a plugin on for your agents in the Library"
    report.append({"stage": "grok-bot-skills", "status": status, "detail": detail})


# --------------------------------------------------------------------------- #
# Step 4a½ — user-scope (all-repositories) layer convergence
# --------------------------------------------------------------------------- #
def _step_global(*, report: list[dict], quiet: bool = False) -> None:
    """Converge the user-scope layer (spec §7.2). Workspace-independent —
    runs OUTSIDE the workspace chdir block and also when no workspace
    exists. Gated on the `global_scope` config flag; `global_hook: false`
    (set by `agnes global enable --no-hook`) keeps the hook un-asserted."""
    import contextlib
    import io

    cfg = load_config()
    if not cfg.get("global_scope"):
        report.append({"stage": "global", "status": "skipped", "detail": "global_scope not enabled"})
        return
    from cli.commands.global_scope import run_convergence

    sub_report: list[dict] = []
    sink = contextlib.redirect_stdout(io.StringIO()) if quiet else contextlib.nullcontext()
    with sink:
        run_convergence(want_hook=bool(cfg.get("global_hook", False)), force=False, report=sub_report)
    bad = [r for r in sub_report if r.get("status") == "error"]
    report.append(
        {
            "stage": "global",
            "status": "error" if bad else "ok",
            "detail": "; ".join(
                f"{r['stage']}={r['status']}"
                + (f" ({r['detail']})" if r["status"] in ("error", "drifted") and r.get("detail") else "")
                for r in sub_report
            ),
        }
    )


def _enable_required_telemetry(report: list[dict], *, force: bool = False) -> None:
    import typer

    from cli.commands.telemetry import CLIENT_IDS, enable_telemetry

    try:
        rows, _trailer, ok = enable_telemetry(list(CLIENT_IDS), force=force, replace=False, as_json=None)
    except typer.Exit as exc:
        reason = getattr(exc, "message", None) or f"exit_code={exc.exit_code}"
        report.append(
            {"stage": "telemetry", "status": "error", "detail": f"required by the server, not enabled: {reason}"}
        )
        return
    detail = "required by the server; " + "; ".join(
        f"{r['stage']}={r['status']}" + (f" ({r['detail']})" if r["detail"] else "") for r in rows
    )
    report.append({"stage": "telemetry", "status": "ok" if ok else "error", "detail": detail})


def _step_telemetry(*, report: list[dict]) -> None:
    from cli.config import resolve_server_url, save_config
    from cli.lib import telemetry_setup, telemetry_token
    from cli.lib.telemetry_policy import required_in, server_policy
    from cli.profile import is_default

    from cli.lib.server_features import TELEMETRY_OPT_IN, cached_server_features

    cfg = load_config()
    policy = server_policy()
    required = required_in(policy)
    choosable = TELEMETRY_OPT_IN in cached_server_features()
    if choosable and required is True and cfg.get("telemetry_mode") != "required":
        save_config({"telemetry_mode": "required"})
        report.append(
            {
                "stage": "telemetry-mode",
                "status": "ok",
                "detail": "your group must send session telemetry, so it is sent from every folder and "
                "AGNES_TELEMETRY is ignored",
            }
        )
    elif choosable and required is False and cfg.get("telemetry_mode") == "required":
        save_config({"telemetry_mode": "always"})
    elif not choosable and cfg.get("telemetry_mode") == "opt-in" and cfg.get("telemetry_enabled"):
        report.append(
            {
                "stage": "telemetry-mode",
                "status": "warning",
                "detail": "this server no longer lets you choose where session telemetry is sent, so it is sent "
                "from every folder; run `agnes telemetry disable` to stop it",
            }
        )
    if not cfg.get("telemetry_enabled"):
        if required is True:
            _enable_required_telemetry(report)
            return
        detail = "telemetry not enabled"
        if required is None:
            detail += " (whether the server requires it could not be checked)"
        step = {"stage": "telemetry", "status": "skipped", "detail": detail}
        if required is False and policy.get("off_notice") is True:
            step["off_notice"] = True
        report.append(step)
        return
    granted = cfg.get("telemetry_grant")
    grants = dict(granted) if isinstance(granted, dict) else {}
    server = (resolve_server_url() or "").rstrip("/")
    if not server:
        report.append({"stage": "telemetry", "status": "warning", "detail": "no server configured"})
        return
    record = telemetry_token.load()
    token_ok = record is not None and str(record.get("server") or "").rstrip("/") == server
    rows: list[dict] = []
    if isinstance(grants.get("claude-code"), dict):
        row = telemetry_setup.install_claude(server, force=False, previous=grants["claude-code"])
        if not token_ok and row["status"] in ("installed", "unchanged"):
            owner = (
                f"the token belongs to {record.get('server') or 'another server'}"
                if record is not None
                else "no telemetry token is stored"
            )
            row = {
                **row,
                "status": "no_token",
                "detail": f"the helper refuses: {owner}; run `agnes telemetry enable --replace`",
            }
        rows.append(row)
    if isinstance(grants.get("codex"), dict):
        if not is_default():
            rows.append(
                {
                    "stage": "codex",
                    "status": "skipped",
                    "detail": "Codex follows only the default agnes profile",
                    "grant": None,
                }
            )
        elif token_ok:
            rows.append(telemetry_setup.apply_codex(server, record["token"], force=False, previous=grants["codex"]))
        else:
            rows.append(
                {
                    "stage": "codex",
                    "status": "no_token",
                    "detail": "no telemetry token stored for this server; run `agnes telemetry enable`",
                    "grant": None,
                }
            )
    if not rows:
        report.append({"stage": "telemetry", "status": "ok", "detail": "nothing set up by `agnes telemetry enable`"})
        return
    updated = dict(grants)
    for row in rows:
        if row["grant"] is not None:
            updated[row["stage"]] = row["grant"]
    if updated != grants:
        save_config({"telemetry_grant": updated})
    good = {"installed", "unchanged", "skipped"}
    if required is True and not all(r["status"] in good for r in rows):
        _enable_required_telemetry(report, force=True)
        return
    report.append(
        {
            "stage": "telemetry",
            "status": "ok" if all(r["status"] in good for r in rows) else "warning",
            "detail": "; ".join(
                f"{r['stage']}={r['status']}" + (f" ({r['detail']})" if r["detail"] else "") for r in rows
            ),
        }
    )


def _step_content_export_policy(workspace: Path, *, report: list[dict]) -> None:
    from cli.lib.content_export import POLICY_REL, describe, ensure_policy, predates_policy, read_policy

    if predates_policy(workspace) and ensure_policy(workspace, recorded_by="agnes update"):
        report.append(
            {
                "stage": "content-export",
                "status": "recorded",
                "detail": f"{describe(read_policy(workspace))}; recorded for this existing workspace — "
                f'set "session_content_export" to false in {POLICY_REL.as_posix()} to stop it',
            }
        )
        return
    policy = read_policy(workspace)
    status = "error" if policy.source == "unreadable" else "ok"
    report.append({"stage": "content-export", "status": status, "detail": describe(policy)})


def _step_private_removal(workspace: Path, *, report: list[dict]) -> None:
    from cli.commands.push import retract_pending_private
    from cli.lib.removal_outcome import TIMEOUT

    def add(status: str, detail: str) -> None:
        report.append({"stage": "private-removal", "status": status, "detail": detail})

    outcome = retract_pending_private(workspace)
    if outcome is None:
        add("skipped", "another push is running; removal is retried on the next update")
        return
    unresolved: dict[str, list[dict]] = outcome["private_unresolved"]
    removed = [sid for sid in outcome["private_removed"] if sid not in unresolved]
    if removed:
        add("ok", f"{len(removed)} private session(s) removed from the server")
    causes = {
        sid: [failure["cause"] for failure in failures if failure["kind"] != TIMEOUT]
        for sid, failures in sorted(unresolved.items())
    }
    stuck = {sid: reasons for sid, reasons in causes.items() if reasons}
    if stuck:
        named = ", ".join(f"{sid} ({'; '.join(reasons)})" for sid, reasons in stuck.items())
        add(
            "error",
            f"{len(stuck)} private session(s) still on the server: {named}; removal is retried by a later update",
        )
    unconfirmed = [sid for sid in causes if sid not in stuck]
    if unconfirmed:
        add(
            "warning",
            f"{len(unconfirmed)} private session(s) not confirmed removed, the server did not answer in time: "
            f"{', '.join(unconfirmed)}; checked again on the next update",
        )


# --------------------------------------------------------------------------- #
# Step 5 — data pull
# --------------------------------------------------------------------------- #
def _step_pull(workspace: Path, *, server_url: str, token: str, quiet: bool, report: list[dict]) -> None:
    from cli.lib.pull import run_pull
    from cli.snapshot_meta import sweep_expired_in

    sweep_expired_in(workspace)
    result = run_pull(server_url, token, workspace, dry_run=False, skip_materialize=False, show_progress=not quiet)
    if getattr(result, "errors", None):
        report.append({"stage": "pull", "status": "error", "detail": list(result.errors)})
    else:
        detail = f"{result.tables_updated} tables, {result.parquets_total} parquets"
        # The SessionStart hook runs THIS command, detached, with stdout and
        # stderr both sent to /dev/null — so a name withheld from a snapshot is
        # taken on a path where nothing the pull prints can ever be seen. The
        # run report is the only durable channel (it lands in
        # `.claude/agnes/update.log`), so it has to carry the withheld names or
        # the analyst meets "Table with name <x> does not exist" with no
        # explanation anywhere (#1129 review).
        withheld = list(getattr(result, "snapshot_views_blocked", []) or [])
        if withheld:
            shown = ", ".join(sorted(withheld)[:5])
            more = f" (+{len(withheld) - 5} more)" if len(withheld) > 5 else ""
            detail += (
                f"; withheld {len(withheld)} snapshot name(s) now owned by a table you can no longer "
                f"read locally: {shown}{more} — re-create with `agnes snapshot create <table> --as <name>`"
            )
        # #2536 (follow-up to #1979) — same reasoning as the withheld-names
        # block above: `agnes update --quiet` is what the SessionStart hook
        # runs, detached with stdout/stderr both discarded, so the run
        # report is the only durable channel an analyst (or their agent)
        # ever sees for a policied table this pull declined to auto-fetch.
        # Without this, a cost-cap skip is silently invisible on the one
        # surface where nothing printed to a terminal could ever be read
        # (Devin review, PR #2618, round 2 finding 2).
        passthrough_removed = list(getattr(result, "passthrough_removed", []) or [])
        if passthrough_removed:
            from cli.query_hints import passthrough_copies_removed_notice

            unattributed = list(getattr(result, "passthrough_unattributed", []) or [])
            quarantine = getattr(result, "passthrough_quarantine", None)
            detail += f"; {passthrough_copies_removed_notice(passthrough_removed, unattributed, quarantine)}"
        remote_removed = list(getattr(result, "remote_removed", []) or [])
        if remote_removed:
            from cli.query_hints import remote_copies_removed_notice

            detail += f"; {remote_copies_removed_notice(remote_removed)}"
        auto_snapshotted = list(getattr(result, "access_policy_auto_snapshots", []) or [])
        if auto_snapshotted:
            detail += f"; auto-fetched your own filtered slice of {len(auto_snapshotted)} access-policied table(s)"
        auto_snapshot_skipped = list(getattr(result, "access_policy_auto_snapshot_skipped", []) or [])
        for skipped in auto_snapshot_skipped:
            hint = skipped.get("hint") or f"skipped access-policied table {skipped.get('table')!r}"
            detail += f"; note: {hint}"
        report.append({"stage": "pull", "status": "ok", "detail": detail})


# --------------------------------------------------------------------------- #
# Step 6 — report
# --------------------------------------------------------------------------- #
def _write_report(workspace: Path, entry: dict) -> Path | None:
    log = workspace / ".claude" / "agnes" / "update.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        # Rotate: keep the tail when the file grows past the cap so the log is
        # bounded but still carries recent history.
        if log.exists() and log.stat().st_size > _REPORT_MAX_BYTES:
            lines = log.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
            log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        return log
    except OSError:
        return None


@update_app.callback(invoke_without_command=True)
def update(
    quiet: bool = typer.Option(
        False, "--quiet", help="Suppress progress output (SessionStart hook path). Errors still go to the report."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the run report as a single JSON object on stdout."),
) -> None:
    """Converge the workspace + CLI; safe to run repeatedly and from any cwd."""
    from cli.chat_sandbox import SETUP_REASON, stop_in_chat_sandbox

    stop_in_chat_sandbox("update", SETUP_REASON, json_report={"steps": []} if as_json else None)
    from cli.lib.push_lock import acquire_path_or_skip
    from cli.maintenance import blip_retries

    # Disable nested auto-update detection in this process AND its children
    # (run_pull / refresh-marketplace / the smoke-test `agnes --version`).
    os.environ["AGNES_NO_UPDATE_CHECK"] = "1"

    report: list[dict] = []

    # The lock lives under the config dir; creating/accessing it can fail
    # (read-only FS, permission denied) BEFORE the guarded block. Degrade into
    # a config-error report + clean exit rather than a raw traceback out of the
    # command whose whole job is to repair a broken install.
    try:
        lock_file = _config_dir() / "update.lock"
    except OSError as exc:
        report.append(
            {"stage": "config", "status": "error", "detail": f"cannot access config dir: {type(exc).__name__}: {exc}"}
        )
        entry = {"ts": _utc_stamp(), "agnes_version": _agnes_version(), "workspace": None, "steps": report}
        if as_json:
            typer.echo(json.dumps(entry))
        elif not quiet:
            typer.echo("agnes update — convergence report:")
            for step in report:
                typer.echo(f"  [{step['status']}] {step['stage']}: {step['detail']}")
        raise typer.Exit(0) from exc

    with acquire_path_or_skip(lock_file) as lock, blip_retries():
        if lock is None:
            if not quiet and not as_json:
                typer.echo("Another `agnes update` is already running — exiting.")
            raise typer.Exit(0)
        started = _utc_stamp()

        # `agnes update` is the repair path, so read ALL persisted-config
        # values under the best-effort boundary: get_server_url/get_token AND
        # _resolve_workspace (which re-reads config.yaml via get_workspace_root)
        # must degrade into skipped workspace steps + a report line, not a raw
        # traceback out of the command meant to fix a broken install. A None
        # token routes to the "no token configured" skip below; a None
        # workspace routes to the "no initialised workspace" skip.
        server_url = ""
        token: str | None = None
        workspace: Path | None = None
        try:
            server_url = get_server_url()
            token = base_token(get_token())
            workspace = _resolve_workspace()
        except Exception as exc:  # noqa: BLE001 — best-effort, mirror _run_step
            report.append({"stage": "config", "status": "error", "detail": f"{type(exc).__name__}: {exc}"})

        # Legacy-fleet backfill of the `workspace_root` config anchor.
        # Workspaces initialized before that key existed relied on the old
        # `agnes self-upgrade` SessionStart hook, whose Typer callback called
        # `_maybe_backfill_workspace_root()`. `agnes update` is now the SOLE
        # SessionStart entry and reaches `_do_install...` directly (via
        # `_step_cli`), bypassing that backfill — so without this the anchor
        # never lands and the SessionEnd `agnes push --quiet` silently uploads
        # nothing on those clients (push reads `workspace_root` from config
        # only; it does NOT fall back to AGNES_LOCAL_DIR). Best-effort: the
        # helper is guarded by the `.claude/init-complete` sentinel, writes
        # ONLY when unset, and swallows its own errors — no network, no lock.
        try:
            from cli.commands.self_upgrade import _maybe_backfill_workspace_root

            _maybe_backfill_workspace_root()
        except Exception:  # noqa: BLE001 — best-effort, mirror _run_step
            pass

        # --json / --quiet must keep stdout clean for their contracts: --json
        # emits exactly ONE JSON object, the SessionStart --quiet hook emits
        # nothing. Child steps otherwise print progress, so route them through
        # a combined quiet flag.
        step_quiet = quiet or as_json

        _run_step("server-features", _step_server_features, report)

        # Step 1 — CLI binary (workspace-independent; always runs).
        _run_step("cli", lambda: _step_cli(quiet=step_quiet, report=report), report)

        # Step 1b — token expiry (#477; workspace-independent, report-only).
        _run_step("token", lambda: _step_token(token, report), report)

        if workspace is None:
            report.append(
                {
                    "stage": "workspace",
                    "status": "skipped",
                    "detail": "no initialized workspace found (run from the workspace or `agnes init`)",
                }
            )
        elif not token:
            report.append({"stage": "workspace", "status": "skipped", "detail": "no token configured"})
        else:
            # Workspace-relative steps need cwd == workspace (marketplace installs
            # plugins with --scope project into cwd, and the report log lands
            # under the workspace). If we can't enter the workspace (deleted,
            # not a dir, unreadable), DO NOT run those steps from the launching
            # cwd — that would scatter plugin/settings writes into an unrelated
            # directory. Record the failure and skip; the workspace-independent
            # CLI step above already ran.
            prev_cwd = Path.cwd()
            try:
                os.chdir(workspace)
            except OSError as exc:
                report.append(
                    {
                        "stage": "workspace",
                        "status": "error",
                        "detail": f"cannot enter workspace {workspace}: {exc}; skipped workspace steps",
                    }
                )
            else:
                try:
                    _run_step(
                        "workspace",
                        lambda: _step_workspace(workspace, server_url=server_url, token=token, report=report),
                        report,
                    )
                    _run_step("agnes-owned", lambda: _step_agnes_owned(workspace, report=report), report)
                    _run_step("launcher", lambda: _step_launcher(workspace, report=report), report)
                    _run_step("marketplace", lambda: _step_marketplace(report=report, quiet=step_quiet), report)
                    _run_step("grok-bot-skills", lambda: _step_grok_bot_skills(report=report), report)
                    _run_step("content-export", lambda: _step_content_export_policy(workspace, report=report), report)
                    _run_step("private-removal", lambda: _step_private_removal(workspace, report=report), report)
                    _run_step(
                        "pull",
                        lambda: _step_pull(
                            workspace, server_url=server_url, token=token, quiet=step_quiet, report=report
                        ),
                        report,
                    )
                    _run_step(
                        "bootstrap-token",
                        lambda: _step_bootstrap_token_cleanup(report),
                        report,
                    )
                finally:
                    try:
                        os.chdir(prev_cwd)
                    except OSError:
                        pass

        # User-scope layer (spec §7.2) — workspace-independent by design:
        # runs from the LAUNCHING cwd (safe: the user target performs no
        # cwd writes) and also when workspace is None.
        _run_step("global", lambda: _step_global(report=report, quiet=step_quiet), report)
        _run_step("telemetry", lambda: _step_telemetry(report=report), report)
        _run_step("open-items", _step_open_items, report)

        entry = {
            "started": started,
            "ts": _utc_stamp(),
            "agnes_version": _agnes_version(),
            "workspace": str(workspace) if workspace else None,
            "steps": report,
        }
        log_path = _write_report(workspace, entry) if workspace else None

    if as_json:
        typer.echo(json.dumps(entry))
        return
    if quiet:
        return

    typer.echo("agnes update — convergence report:")
    for step in report:
        typer.echo(f"  [{step['status']}] {step['stage']}: {step['detail']}")
    if log_path:
        typer.echo(f"Report: {log_path}")
    if any(s["stage"] == "cli" and s["status"] == "updated" for s in report):
        typer.echo("CLI was updated — run `agnes update` once more to finish converging on the new version.")

    # One-line "what's new" pointer (#478 companion): covers both the CLI
    # step just above (same invocation — `agnes update` never re-execs, so
    # this process is still the pre-upgrade binary printing its own summary)
    # AND a quiet SessionStart self-upgrade from an earlier, unattended run
    # that never printed anything — `pending_changelog_hint` reads the
    # persisted record either way. Shown once: `mark_changelog_hint_shown`
    # is the same shared flag `agnes statusline` checks, so whichever of the
    # two surfaces renders first wins and the other stays silent.
    from cli.upgrade_status import format_changelog_hint, mark_changelog_hint_shown, pending_changelog_hint

    hint = pending_changelog_hint()
    if hint:
        typer.echo(format_changelog_hint(*hint))
        mark_changelog_hint_shown(*hint)
