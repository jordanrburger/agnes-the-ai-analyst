"""`agnes global` — the user-scope (all-repositories) Agnes layer (spec §6).

`enable` idempotently converges five artifacts (user-scope stack plugins,
one user-scope stdio MCP entry, a marker-fenced rails block in the user's
CLAUDE.md, an optional user-level SessionStart hook, and the config flag);
`disable` reverts exactly what enable wrote; `status` reports each
artifact. The module is named `global_scope` because `global` is a Python
keyword; the command name is registered as `global` in cli/main.py.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath

import typer

from cli.client import api_get
from cli.config import get_token, load_config, save_config
from cli.error_render import render_error
from cli.lib.launcher_quote import quote_launcher, unquote_launcher
from cli.lib.user_scope import (
    global_context_hook_cmd,
    global_update_hook_cmd,
    install_user_session_hook,
    load_global_rails,
    rails_block_state,
    remove_rails_block,
    remove_user_session_hook,
    upsert_rails_block,
    user_claude_md_path,
    user_session_hook_state,
)
from cli.lib.workspace_resolve import is_workspace_shaped, workspace_anchor

global_app = typer.Typer(help="Manage the user-scope (all-repositories) Agnes layer")

MCP_HTTP_PATH = "/api/mcp/http"

_MCP_PROBE_TIMEOUT_S = 120.0
_MCP_CMD_TIMEOUT_S = 120
_MCP_TIMEOUT_RETURNCODE = 124


def _profile() -> str:
    from cli.profile import active_profile

    return active_profile()


def mcp_server_name() -> str:
    profile = _profile()
    return "agnes" if profile == "default" else f"agnes-{profile}"


def http_mcp_server_name() -> str:
    profile = _profile()
    return "agnes_server" if profile == "default" else f"agnes_server-{profile}"


def _profile_args() -> list[str]:
    profile = _profile()
    return [] if profile == "default" else ["--profile", profile]


def _mcp_add_argv(base: list[str], launcher: str) -> list[str]:
    return [*base, "mcp", "add", "--scope", "user", mcp_server_name(), "--", launcher, *_profile_args(), "mcp"]


def _verify_credentials() -> bool:
    """One cheap authenticated probe — same as `agnes init` step 2."""
    try:
        return api_get("/api/catalog/tables").status_code == 200
    except Exception:
        return False


def _claude_cmd() -> list[str] | None:
    from cli.commands.refresh_marketplace import _claude_base_cmd

    return _claude_base_cmd()


_LAUNCHER_NAMES = ("agnes", "agnes.exe", "agnes.cmd")

_NO_LAUNCHER = "no agnes launcher found for this install"


def _is_launcher(command: str) -> bool:
    return PureWindowsPath(command).name.lower() in _LAUNCHER_NAMES


def _is_cli_module_script(command: str) -> bool:
    parts = PureWindowsPath(command).parts[-3:]
    return [part.lower() for part in parts] == ["site-packages", "cli", "main.py"]


def is_agnes_mcp_command(command: str) -> bool:
    return _is_launcher(command) or _is_cli_module_script(command)


def stale_registration(command: str | None) -> str | None:
    if not command:
        return None
    if not _is_launcher(command):
        return "registered command is not the agnes launcher"
    if not Path(command).exists():
        return "registered binary was missing"
    return None


def _agnes_binary() -> str | None:
    """Absolute path of the agnes launcher (spec §6.1 step 3).

    Deliberately NOT `.resolve()`d. `shutil.which` already returns an absolute
    path, and resolving it additionally dereferences the symlink `uv tool
    install` / `pipx` put in `~/.local/bin` — registering the MCP entry against
    an executable inside the managed tool venv instead of the stable shim. That
    is precisely the path shape the dead-launcher repair branch below exists to
    clean up after: reinstalling or relocating the venv moves the target while
    the shim stays put, so recording the shim makes the entry survive on its
    own (Devin on #1184).
    """
    found = shutil.which("agnes")
    if found:
        return str(Path(found))
    argv0 = sys.argv[0] if sys.argv else ""
    if os.path.dirname(argv0) and _is_launcher(argv0) and os.path.isfile(argv0):
        return os.path.abspath(argv0)
    from cli.commands.self_upgrade import _in_user_site, _pip_bin_path, _uv_receipt

    _, receipt_bin = _uv_receipt()
    shim = os.path.join(receipt_bin, "agnes.exe" if sys.platform == "win32" else "agnes") if receipt_bin else None
    if shim and os.path.isfile(shim):
        return shim
    found_pip = _pip_bin_path(user=_in_user_site())
    return str(found_pip) if found_pip else None


def _redacted(text: str) -> str:
    from cli.commands.doctor import _scrub
    from cli.profile import WorkspaceProfileMismatch

    try:
        token = get_token() or ""
    except (OSError, ValueError, WorkspaceProfileMismatch):
        token = ""
    return _scrub(text, (token,))


def _claude_failure(result: subprocess.CompletedProcess) -> str:
    tail = _redacted(" ".join(((result.stderr or "").strip() or result.stdout or "").split())[-200:])
    if result.returncode in (_MCP_TIMEOUT_RETURNCODE, 127) and tail:
        return tail
    return f"exited {result.returncode}: {tail}" if tail else f"exited {result.returncode} with no output"


def _exception_detail(exc: Exception, context: str) -> str:
    from cli.client import _log_traceback

    _log_traceback(exc, context=context)
    return _redacted(" ".join(f"{type(exc).__name__}: {exc}".split())[:300])


def _mcp_get(name: str) -> tuple[str, dict[str, str], str]:
    base = _claude_cmd()
    if base is None:
        return "unknown", {}, "`claude` CLI not on PATH"
    result = _run_claude_mcp([*base, "mcp", "get", name], timeout=_MCP_PROBE_TIMEOUT_S, attempts=2)
    if result.returncode != 0:
        combined = f"{result.stdout or ''}\n{result.stderr or ''}"
        if f'No MCP server named "{name}"' in combined:
            return "absent", {}, ""
        return "unknown", {}, _claude_failure(result)
    fields: dict[str, str] = {}
    for line in (result.stdout or "").splitlines():
        key, sep, value = line.strip().partition(":")
        if sep and key and " " not in key:
            fields.setdefault(key, value.strip())
    return "found", fields, ""


def _mcp_entry_info() -> tuple[str, str | None, str]:
    """(`'ours' | 'foreign' | 'unclassified' | 'absent' | 'unknown'`, path).

    `claude mcp get agnes` prints "Scope: <scope>", "Command: <path>" and
    "Args: <args>".

    SCOPE FIRST. `mcp get` takes no scope flag — it resolves the name across
    every scope and answers with whichever it finds. This layer only ever
    writes user scope (`--scope user` / `-s user` below), so a hit at project
    or local scope is not our entry and must not be mistaken for one: an
    engineer with a per-project `agnes` entry in some repo's `.mcp.json`
    would otherwise make `enable` believe the all-repositories entry was
    already registered and skip creating it, leaving the global layer
    silently without its MCP server (Devin on #1184). Entries at different
    scopes coexist, so a non-user hit reads as "absent" here.

    Then ours == the command's basename is the agnes launcher AND the args
    are exactly the `mcp` subcommand. The output header always contains the
    literal "agnes" (it is the lookup name), so matching on the whole
    output would classify ANY same-named entry as ours — the basename
    check is the actual discriminator (review finding on the first cut).

    `'unknown'` means the probe itself did not answer — `claude` is missing,
    the call timed out, or it exited non-zero for a reason other than the
    entry not existing. That is NOT the same as `'absent'`, and conflating
    the two let `disable` report "no entry" for a registered entry it had
    failed to see, then write the off-flag and leave it running forever
    (Devin on #1184) — the exact hazard the flag-last ordering exists to
    prevent. `claude mcp get` distinguishes them itself: a genuinely missing
    server exits non-zero with `No MCP server named "<name>"`, so anything
    else non-zero is a failed probe rather than an answer. The plugin path
    already draws this line with `installed is None`; this is its sibling.
    """
    status, fields, failure = _mcp_get(mcp_server_name())
    if status != "found":
        return status, None, failure
    command = fields.get("Command") or None
    args = fields.get("Args")
    scope = fields.get("Scope")
    # `Scope: User config (available in all your projects)` — matched on the
    # leading words so the parenthetical gloss is free to change.
    #
    # A `claude` too old to print the line at all leaves `scope` None, and the
    # probe exited 0, so SOMETHING is registered under this name — we just
    # cannot say whose or at which scope. That is not `absent`: calling it
    # absent once made the caller remove and replace it, which is how a user's
    # own `agnes` entry could be destroyed without the `--force` that exists to
    # protect it. `unclassified` is handled like `foreign` — left alone unless
    # forced. A non-user scope IS classified (scopes coexist, so a project-level
    # entry is simply not the all-repositories one) and stays `absent`.
    if scope is None:
        return "unclassified", command, ""
    if not scope.lower().startswith("user config"):
        return "absent", None, ""
    is_ours = command is not None and is_agnes_mcp_command(command) and _args_are_mcp(args, _profile())
    return ("ours" if is_ours else "foreign"), command, ""


def _args_are_mcp(args: str | None, profile: str | None = None) -> bool:
    """Whether the rendered args are the `mcp` subcommand and nothing else.

    Tolerant of how they are printed, because the alternative fails in the
    worst direction. `mcp get` has no `--json`, so this is screen-scraping: if
    a future `claude` renders args as `["mcp"]`, quotes them, or folds them
    into `Command:` and drops the line, an exact `== "mcp"` test flips EVERY
    enrolled machine to `foreign` at once — convergence starts reporting
    `skipped … re-run with --force`, `status` reports `drifted`, and `disable`
    declines to remove the entry it created itself (Devin on #1184).

    Strictness lives in the binary check above, which is the real
    discriminator: an entry named `agnes` whose command IS the agnes launcher
    is ours whatever the args rendering. Absent args count — that is the
    fold-into-Command shape — but a second argument does not, so a genuinely
    different invocation still reads as foreign.
    """
    if args is None:
        return True
    tokens = [t.strip().strip("\"'") for t in args.strip().strip("[]").split(",")]
    tokens = [t for t in (tok for tok in tokens) if t]
    if len(tokens) == 1 and " " in tokens[0]:
        tokens = tokens[0].split()
    profile = _profile() if profile is None else profile
    if profile == "default":
        return tokens in ([], ["mcp"])
    return tokens in (["--profile", profile, "mcp"], [f"--profile={profile}", "mcp"])


def _mcp_entry_state() -> str:
    return _mcp_entry_info()[0]


def _http_mcp_url() -> str | None:
    from cli.config import resolve_server_url

    origin = resolve_server_url()
    return f"{origin}{MCP_HTTP_PATH}" if origin else None


def _http_mcp_payload(url: str, launcher: str) -> str:
    helper = " ".join([quote_launcher(launcher), *_profile_args(), "mcp", "headers"])
    return json.dumps({"type": "http", "url": url, "headersHelper": helper})


def _http_mcp_info() -> tuple[str, str | None, str]:
    status, fields, failure = _mcp_get(http_mcp_server_name())
    if status != "found":
        return status, None, failure
    url = fields.get("URL") or None
    scope = fields.get("Scope")
    if scope is None:
        return "unclassified", url, ""
    if not scope.lower().startswith("user config"):
        return "absent", None, ""
    return ("ours" if _recorded_http_mcp_is_ours() else "foreign"), url, ""


def _run_claude_mcp(
    argv: list[str], *, timeout: float = _MCP_CMD_TIMEOUT_S, attempts: int = 1
) -> subprocess.CompletedProcess:
    for _ in range(attempts):
        try:
            return subprocess.run(
                argv,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            continue
        except OSError as exc:
            return subprocess.CompletedProcess(args=argv, returncode=127, stdout="", stderr=str(exc))
    return subprocess.CompletedProcess(
        args=argv,
        returncode=_MCP_TIMEOUT_RETURNCODE,
        stdout="",
        stderr=f"`claude mcp {argv[argv.index('mcp') + 1]}` timed out after {timeout:g}s"
        + (f" ({attempts} attempts)" if attempts > 1 else ""),
    )


def _http_mcp_run(base: list[str], *args: str) -> subprocess.CompletedProcess:
    return _run_claude_mcp([*base, "mcp", *args])


def _recorded_http_helper() -> str | None:
    try:
        from cli.lib.session_paths import claude_json_path

        data = json.loads(claude_json_path().read_text(encoding="utf-8"))
        helper = data["mcpServers"][http_mcp_server_name()]["headersHelper"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return helper if isinstance(helper, str) else None


def _recorded_http_launcher() -> str | None:
    helper = _recorded_http_helper()
    suffix = " ".join(["", *_profile_args(), "mcp", "headers"])
    if helper is None or not helper.endswith(suffix):
        return None
    launcher = helper.removesuffix(suffix)
    if _profile() == "default" and "--profile" in launcher:
        return None
    return unquote_launcher(launcher)


def _recorded_http_mcp_is_ours() -> bool:
    return _recorded_http_launcher() is not None


def _converge_http_mcp_disabled(report: list[dict]) -> None:
    base = _claude_cmd()
    if base is not None and _recorded_http_mcp_is_ours():
        rm = _http_mcp_run(base, "remove", http_mcp_server_name(), "-s", "user")
        if rm.returncode != 0:
            report.append({"stage": "mcp_server", "status": "error", "detail": f"remove {_claude_failure(rm)}"})
            return
    report.append(
        {"stage": "mcp_server", "status": "disabled", "detail": "features.claude_http_mcp is off on this instance"}
    )


def _converge_http_mcp(*, force: bool, report: list[dict]) -> None:
    from cli.lib.server_features import CLAUDE_HTTP_MCP, cached_server_features

    if CLAUDE_HTTP_MCP not in cached_server_features():
        _converge_http_mcp_disabled(report)
        return
    url = _http_mcp_url()
    if url is None:
        report.append(
            {"stage": "mcp_server", "status": "missing", "detail": "no Agnes server configured; run `agnes auth login`"}
        )
        return
    state, current, failure = _http_mcp_info()
    if state == "ours" and current == url and not stale_registration(_recorded_http_launcher()):
        report.append({"stage": "mcp_server", "status": "ok", "detail": "user-scope http entry present"})
        return
    if state in ("foreign", "unclassified") and not force:
        report.append(
            {
                "stage": "mcp_server",
                "status": "skipped",
                "detail": f"an MCP server named '{http_mcp_server_name()}' exists and is not ours; re-run with --force to replace",
            }
        )
        return
    if state == "unknown" and not force:
        report.append(
            {
                "stage": "mcp_server",
                "status": "error",
                "detail": f"`claude mcp get {http_mcp_server_name()}` failed ({failure}); entry left untouched",
            }
        )
        return
    base = _claude_cmd()
    if base is None:
        report.append({"stage": "mcp_server", "status": "error", "detail": "`claude` CLI not on PATH"})
        return
    launcher = _agnes_binary()
    if launcher is None:
        report.append({"stage": "mcp_server", "status": "error", "detail": _NO_LAUNCHER})
        return
    if state != "absent":
        removed = _http_mcp_run(base, "remove", http_mcp_server_name(), "-s", "user")
        if removed.returncode != 0:
            report.append(
                {
                    "stage": "mcp_server",
                    "status": "error",
                    "detail": f"remove {_claude_failure(removed)}",
                }
            )
            return
    result = _http_mcp_run(
        base, "add-json", "--scope", "user", http_mcp_server_name(), _http_mcp_payload(url, launcher)
    )
    report.append(
        {
            "stage": "mcp_server",
            "status": ("added" if state == "absent" else "updated") if result.returncode == 0 else "error",
            "detail": (result.stderr or result.stdout or "").strip()[:200] or "registered",
        }
    )


def _remove_http_mcp(report: list[dict], left_behind: list[str]) -> None:
    state, _url, failure = _http_mcp_info()
    base = _claude_cmd()
    if state == "ours" and base:
        rm = _http_mcp_run(base, "remove", http_mcp_server_name(), "-s", "user")
        if rm.returncode != 0:
            left_behind.append("mcp_server: entry could not be removed")
        report.append(
            {
                "stage": "mcp_server",
                "status": "removed" if rm.returncode == 0 else "error",
                "detail": "user-scope entry removed" if rm.returncode == 0 else f"remove {_claude_failure(rm)}",
            }
        )
    elif state == "foreign":
        report.append(
            {
                "stage": "mcp_server",
                "status": "skipped",
                "detail": f"entry named '{http_mcp_server_name()}' is not ours — left in place",
            }
        )
    elif state == "absent":
        report.append({"stage": "mcp_server", "status": "ok", "detail": "no entry"})
    else:
        left_behind.append("mcp_server: entry state could not be determined")
        report.append(
            {
                "stage": "mcp_server",
                "status": "unknown",
                "detail": f"`claude mcp get {http_mcp_server_name()}` gave no usable answer"
                + (f" ({failure})" if failure else "")
                + "; nothing removed",
            }
        )


def _status_http_mcp() -> dict:
    from cli.lib.server_features import CLAUDE_HTTP_MCP, cached_server_features

    if CLAUDE_HTTP_MCP not in cached_server_features():
        return {
            "artifact": "mcp_server",
            "state": "disabled",
            "detail": "features.claude_http_mcp is off on this instance",
        }
    url = _http_mcp_url()
    if url is None:
        return {
            "artifact": "mcp_server",
            "state": "missing",
            "detail": "no Agnes server configured; run `agnes auth login`",
        }
    state, current, failure = _http_mcp_info()
    if state == "ours":
        verdict = "ok" if current == url and not stale_registration(_recorded_http_launcher()) else "drifted"
    else:
        verdict = {"foreign": "drifted", "unclassified": "drifted", "absent": "missing"}.get(state, "unknown")
    return {
        "artifact": "mcp_server",
        "state": verdict,
        "detail": f"`claude mcp get {http_mcp_server_name()}` -> {state}" + (f" ({failure})" if failure else ""),
    }


@contextmanager
def _convergence_lock_or_exit(*, as_json: bool):
    """Hold the SAME lock `agnes update` holds, for the duration of a manual
    `enable` / `disable`.

    Both commands and `agnes update`'s `global` step reach `run_convergence`,
    which git-fetches the shared `~/.agnes/marketplace` clone and rewrites
    `~/.claude/settings.json` and `~/.claude/CLAUDE.md`. Once the user-level
    hook is installed, a detached `agnes update` fires from EVERY repository
    the user opens, so racing a hand-typed `agnes global enable` is ordinary
    rather than theoretical. The atomic renames rule out torn files; they do
    not rule out last-writer-wins dropping the other side's hook entry, or a
    `git reset --hard` interleaving with a plugin reconcile (Devin on #1184).

    `agnes update` treats "someone else holds it" as skip-quietly, which is
    right for a background convergence. Here it is not: the user typed the
    command and a silent no-op would look like it worked. So this refuses,
    says why, and leaves retrying to them.

    `_step_global` already holds this lock when it calls `run_convergence`,
    which is why the lock lives in the COMMANDS rather than in the shared
    engine — putting it there would have the update path skip its own step.
    """
    from cli.config import _config_dir
    from cli.lib.push_lock import acquire_path_or_skip

    with acquire_path_or_skip(_config_dir() / "update.lock") as lock:
        if lock is None:
            msg = "another `agnes update` or `agnes global` run holds the convergence lock — retry in a moment."
            if as_json:
                typer.echo(json.dumps({"report": [{"stage": "lock", "status": "busy", "detail": msg}]}))
            else:
                typer.echo(f"error: {msg}", err=True)
            raise typer.Exit(1)
        yield


#: How long a marketplace clone counts as freshly fetched. Long enough that a
#: burst of session starts does not fetch repeatedly, short enough that a stack
#: change an admin made this morning reaches the user today.
_CLONE_FRESH_SECONDS = 6 * 3600

#: Marker file whose mtime records the last remote drift-check. Lives inside
#: `.git/` so it travels with the clone and is removed with it.
_FRESHNESS_MARKER = "agnes-last-check"


def _clone_is_stale(clone_dir: Path) -> bool:
    """True when nothing has fetched this clone recently.

    Replaces a `workspace_root`-is-unset gate, which asked the wrong question.
    That gate assumed anyone WITH an anchored workspace has their clone kept
    current by the workspace marketplace step — but an engineer who anchored a
    workspace once and then works all day in other repositories, the exact
    persona this layer exists for, never runs that step. Their user-scope
    stack silently froze at whatever the clone last held (Devin on #1184).

    Freshness is the question actually being asked, and it self-balances
    across personas: `_step_marketplace` runs BEFORE the global step in
    `agnes update`, so a workspace user reaches here with a just-fetched clone
    and skips, while a global-only user reaches here with a stale one and
    refreshes. Neither fetches twice.

    Freshness is tracked with a marker this function owns, NOT with
    `FETCH_HEAD`. Git writes `FETCH_HEAD` only on an actual `git fetch`, and
    the drift-check path uses `git ls-remote`, which writes nothing — so on a
    clone that is simply up to date the mtime never moves, the clone counts as
    stale forever, and the "at most once every six hours" contract degrades
    into a remote probe on every single convergence, i.e. on every session
    start in every repository (Devin on #1184). The marker records that the
    remote was *checked*, which is the question being asked; whether the check
    found anything is beside the point.

    A clone with no marker yet — including every clone that predates this —
    falls back to `FETCH_HEAD`/`HEAD` so an existing install does not take one
    extra probe on upgrade. Nothing readable at all means stale, and the
    refresh decides.
    """
    marker = clone_dir / ".git" / _FRESHNESS_MARKER
    for path in (marker, clone_dir / ".git" / "FETCH_HEAD", clone_dir / ".git" / "HEAD"):
        try:
            age = time.time() - path.stat().st_mtime
        except OSError:
            continue
        return age > _CLONE_FRESH_SECONDS
    return True


def _mark_clone_checked(clone_dir: Path) -> None:
    """Record that the remote was just checked. Best-effort by design — a
    clone we cannot write to is not a reason to fail convergence, it just
    means the next run checks again."""
    try:
        (clone_dir / ".git" / _FRESHNESS_MARKER).touch()
    except OSError:
        pass


def run_convergence(
    *,
    want_hook: bool,
    force: bool,
    report: list[dict],
    clients: list[str] | None = None,
    cli_access: bool | None = None,
    mcp_required: bool | None = None,
) -> None:
    """Shared engine for `enable` and `agnes update`'s `global` step.

    Loops the enabled clients (`cli.clients.enabled_clients()` unless `clients`
    is given) and appends one report row per artifact. Claude Code's rows keep
    their historical `stage` names; any other client's rows are prefixed
    `"<client>/<artifact>"`. Every step is check-then-act; failures are
    recorded, never raised.
    """
    from cli import clients as client_registry

    cfg = load_config()
    if cli_access is None:
        cli_access = bool(cfg.get("codex_cli_access", False))
    if mcp_required is None:
        mcp_required = bool(cfg.get("codex_mcp_required", False))
    targets = list(clients) if clients is not None else client_registry.enabled_clients()
    targets.sort(key=lambda cid: cid != "claude-code")
    if targets and "claude-code" not in targets:
        _converge_shared_clone(report)
    for cid in targets:
        if cid == "claude-code":
            _converge_claude_code(want_hook=want_hook, force=force, report=report)
            continue
        if _profile() != "default":
            report.append(
                {
                    "stage": f"{cid}/global",
                    "status": "skipped",
                    "detail": f"the {cid} global layer is shared by all profiles and follows only the default profile",
                }
            )
            continue
        try:
            rep = client_registry.get(cid).converge_global(
                want_hook=want_hook, cli_access=cli_access, mcp_required=mcp_required, force=force
            )
        except Exception as exc:  # noqa: BLE001 — convergence must not abort
            report.append(
                {
                    "stage": f"{cid}/adapter",
                    "status": "error",
                    "detail": _exception_detail(exc, f"{cid} global convergence"),
                }
            )
            continue
        report.extend(_row_to_dict(cid, r) for r in rep.rows)


def _converge_shared_clone(report: list[dict]) -> None:
    from cli.commands.refresh_marketplace import clone_dir, ensure_clone

    missing = not (clone_dir() / ".git").is_dir()
    if not missing and not _clone_is_stale(clone_dir()):
        return
    try:
        error = ensure_clone()
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    if error:
        report.append({"stage": "marketplace", "status": "error", "detail": error})
        return
    _mark_clone_checked(clone_dir())
    report.append(
        {"stage": "marketplace", "status": "bootstrapped" if missing else "refreshed", "detail": str(clone_dir())}
    )


def _row_to_dict(client_id: str, row) -> dict:
    from cli.clients.claude_code import LEGACY_STAGE

    if client_id == "claude-code":
        stage = LEGACY_STAGE.get(row.capability, row.capability)
    else:
        stage = f"{client_id}/{row.capability}"
    return {"stage": stage, "status": row.state, "detail": row.detail}


def _user_scope_plugin_owner() -> str | None:
    from cli.commands.refresh_marketplace import _CLAUDE_PLUGIN_LIST_TIMEOUT_S
    from cli.profile import PROFILE_NAME_RE

    base = _claude_cmd()
    if base is None:
        return None
    try:
        result = subprocess.run(
            [*base, "plugin", "list", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=_CLAUDE_PLUGIN_LIST_TIMEOUT_S,
        )
        payload = json.loads(result.stdout or "") if result.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if not isinstance(payload, list):
        return None
    owners: list[str] = []
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        scope = entry.get("scope")
        if scope is not None and scope != "user":
            continue
        if scope is None and entry.get("projectPath") not in (None, ""):
            continue
        marketplace = str(entry.get("id", "")).rpartition("@")[2]
        if marketplace == "agnes":
            owners.append("default")
        elif marketplace.startswith("agnes-") and PROFILE_NAME_RE.fullmatch(marketplace[len("agnes-") :]):
            owners.append(marketplace[len("agnes-") :])
    active = _profile()
    foreign = [o for o in owners if o != active]
    if foreign:
        return foreign[0]
    return active if owners else None


def _enabled_global_profiles(*, include: str | None = None, exclude: str | None = None) -> list[str]:
    from cli.profile import list_profiles, profile_config

    enabled = [p for p in list_profiles() if p != exclude and profile_config(p).get("global_scope")]
    if include is not None and include != exclude and include not in enabled:
        enabled.append(include)
    return sorted(enabled, key=lambda p: (p != "default", p))


def rails_content(*, include: str | None = None, exclude: str | None = None) -> str:
    from urllib.parse import urlsplit

    from cli.profile import profile_server

    base = load_global_rails()
    enabled = _enabled_global_profiles(include=include, exclude=exclude)
    if not any(p != "default" for p in enabled):
        return base
    rows = []
    for name in enabled:
        host = urlsplit(profile_server(name) or "").netloc or "-"
        if name == "default":
            rows.append(f"| default | {host} | `agnes` | `agnes …` |")
        else:
            rows.append(f"| {name} | {host} | `agnes-{name}` | `agnes --profile {name} …` |")
    return (
        base.rstrip("\n")
        + "\n\n## Instances on this machine\n"
        + "| profile | host | MCP server | CLI |\n|---|---|---|---|\n"
        + "\n".join(rows)
        + "\nInside a workspace bound to a profile, a plain `agnes` CLI command and the `agnes` MCP server reach "
        + "that workspace's instance; the hosted `agnes_server` MCP server always reaches the default profile's "
        + "instance. Say which instance an answer came from; the `[scope]` line names the profile.\n"
    )


_user_plugins_lock_state = threading.local()


@contextmanager
def user_plugins_lock():
    from cli.lib.push_lock import acquire_path_or_skip
    from cli.profile import install_state_dir

    depth = getattr(_user_plugins_lock_state, "depth", 0)
    if depth:
        _user_plugins_lock_state.depth = depth + 1
        try:
            yield True
        finally:
            _user_plugins_lock_state.depth = depth
        return
    with acquire_path_or_skip(install_state_dir() / "global-plugins.lock") as lock:
        if lock is None:
            yield False
            return
        _user_plugins_lock_state.depth = 1
        try:
            yield True
        finally:
            _user_plugins_lock_state.depth = 0


def _converge_plugins_stage(report: list[dict]) -> None:
    with user_plugins_lock() as held:
        if not held:
            report.append(
                {
                    "stage": "plugins",
                    "status": "skipped",
                    "detail": "another profile is converging user-scope plugins; the next run picks this up",
                }
            )
            return
        owner = _user_scope_plugin_owner()
        if owner is not None and owner != _profile():
            report.append(
                {
                    "stage": "plugins",
                    "status": "skipped",
                    "detail": f"user-scope plugins already come from profile '{owner}' — only one profile can own "
                    f"them; agnes --profile {owner} global disable first",
                }
            )
            return
        _converge_user_plugins(report)


def _converge_user_plugins(report: list[dict]) -> None:
    from cli.commands.refresh_marketplace import (
        _EXIT_MARKETPLACE_DRIFT,
        _register_clone_with_claude,
        _registered_marketplaces,
        _verify_profile_marketplace,
        clone_dir,
        marketplace_name,
        refresh_marketplace,
        run_user_scope_reconcile,
    )

    # 1 — marketplace clone + plugins (user scope; no cwd writes, spec §7.1)
    if not (clone_dir() / ".git").is_dir():
        # Spec §6.1 step 1: reuse the existing bootstrap path (clone +
        # `claude plugin marketplace add` + first reconcile), then fall
        # through — the reconcile below is an idempotent no-op after it.
        try:
            refresh_marketplace(check=False, bootstrap=True, target="user")
            report.append({"stage": "marketplace", "status": "bootstrapped", "detail": str(clone_dir())})
        except typer.Exit as exc:
            report.append(
                {
                    "stage": "marketplace",
                    "status": "error",
                    "detail": f"bootstrap exit={getattr(exc, 'exit_code', 1)}",
                }
            )
    elif _clone_is_stale(clone_dir()):
        # The workspace marketplace step is the only other place that fetches
        # the clone, so when it has not run recently, stack changes stay
        # frozen at whatever the clone last held. Do the cheap drift-check +
        # refresh here.
        try:
            refresh_marketplace(check=True, bootstrap=False, target="user")
        except typer.Exit as exc:
            if int(getattr(exc, "exit_code", 0) or 0) == _EXIT_MARKETPLACE_DRIFT:
                try:
                    refresh_marketplace(check=False, bootstrap=False, target="user")
                except typer.Exit:
                    pass
        # Stamped whether or not the check found drift — "checked recently" is
        # the thing the interval is about. Stamped even when the follow-up
        # refresh failed, deliberately: the remote probe happened, and
        # retrying it every 30 seconds would not make the failure any less
        # permanent.
        _mark_clone_checked(clone_dir())

    if (
        (clone_dir() / ".git").is_dir()
        and (registered := _registered_marketplaces()) is not None
        and marketplace_name() not in registered
    ):
        ok = _register_clone_with_claude(clone_dir())
        report.append(
            {
                "stage": "marketplace",
                "status": "registered" if ok else "error",
                "detail": f"Claude Code had no marketplace '{marketplace_name()}'; "
                + (f"registered {clone_dir()}" if ok else f"`claude plugin marketplace add {clone_dir()}` failed"),
            }
        )

    if not (clone_dir() / ".git").is_dir():
        report.append({"stage": "plugins", "status": "skipped", "detail": f"no marketplace clone at {clone_dir()}"})
    elif (unverified := _verify_profile_marketplace()) is not None:
        report.append(
            {
                "stage": "plugins",
                "status": "skipped",
                "detail": f"Claude Code did not register this profile's marketplace ({unverified})",
            }
        )
    else:
        try:
            events = run_user_scope_reconcile(quiet=True)
            failed = events.pop("failed", [])
            changed = sum(len(v) for v in events.values())
            if failed:
                report.append(
                    {
                        "stage": "plugins",
                        "status": "error",
                        "detail": "; ".join(failed)
                        + (f"; done: {json.dumps({k: v for k, v in events.items() if v})}" if changed else ""),
                    }
                )
            else:
                report.append(
                    {
                        "stage": "plugins",
                        "status": "reconciled" if changed else "ok",
                        "detail": json.dumps({k: v for k, v in events.items() if v})
                        if changed
                        else "user-scope plugins current",
                    }
                )
        except Exception as exc:  # noqa: BLE001 — convergence must not abort
            report.append(
                {"stage": "plugins", "status": "error", "detail": _exception_detail(exc, "global plugins convergence")}
            )


def _converge_claude_code(*, want_hook: bool, force: bool, report: list[dict]) -> None:
    _converge_plugins_stage(report)

    # 2 — MCP entry (via the claude CLI only — spec §6.4)
    state, registered_cmd, failure = _mcp_entry_info()
    stale = stale_registration(registered_cmd) if state == "ours" else None
    if state == "ours" and not stale:
        report.append({"stage": "mcp", "status": "ok", "detail": "user-scope stdio entry present"})
    elif state in ("foreign", "unclassified") and not force:
        report.append(
            {
                "stage": "mcp",
                "status": "skipped",
                "detail": (
                    f"an MCP server named '{mcp_server_name()}' exists and is not ours; re-run with --force to replace"
                    if state == "foreign"
                    else (
                        f"an MCP server named '{mcp_server_name()}' is registered but this `claude` does not "
                        "report its scope, so ownership cannot be established; re-run with --force to replace"
                    )
                ),
            }
        )
    elif state == "unknown" and not force:
        # The probe did not answer. Replacing an entry we cannot see is how
        # someone else's `agnes` server disappears without the `--force` that
        # is supposed to gate exactly that — and because `mcp get` connects to
        # the server rather than only reading config, a registered-but-
        # unstartable entry produces this reliably, on every session start in
        # every repository. Report and move on; convergence is idempotent, so
        # the next run with a working probe does the right thing.
        #
        # `and not force` matters: an unstartable entry produces `unknown`
        # DETERMINISTICALLY, since `mcp get` connects to the server. Without
        # it, `--force` — the one documented escape hatch — could not repair
        # the single case an operator most needs it for, leaving `claude mcp
        # remove` by hand as the only route out.
        report.append(
            {
                "stage": "mcp",
                "status": "error" if _claude_cmd() is not None else "unknown",
                "detail": f"`claude mcp get {mcp_server_name()}` failed ({failure}); entry left untouched",
            }
        )
    else:
        base = _claude_cmd()
        if base is None:
            report.append({"stage": "mcp", "status": "error", "detail": "`claude` CLI not on PATH"})
        elif (launcher := _agnes_binary()) is None:
            detail = f"{stale} ({registered_cmd}); {_NO_LAUNCHER}, left untouched" if stale else _NO_LAUNCHER
            report.append({"stage": "mcp", "status": "error", "detail": detail})
        else:
            _run_claude_mcp([*base, "mcp", "remove", mcp_server_name(), "-s", "user"])
            result = _run_claude_mcp(_mcp_add_argv(base, launcher))
            ok = result.returncode == 0
            if stale:
                status = "repaired" if ok else "error"
                detail = f"{stale} ({registered_cmd}); " + (
                    "re-added" if ok else f"re-add failed ({_claude_failure(result)})"
                )
            else:
                status = "added" if ok else "error"
                detail = (result.stderr or result.stdout or "").strip()[:200] or "registered"
            report.append({"stage": "mcp", "status": status, "detail": detail})

    _converge_http_mcp(force=force, report=report)

    # 3 — rails block
    outcome = upsert_rails_block(user_claude_md_path(), rails_content(include=_profile()))
    report.append({"stage": "rails", "status": outcome, "detail": str(user_claude_md_path())})

    # 4 — user-level SessionStart hook (default ON, spec §13.2)
    if want_hook:
        report.append(
            {
                "stage": "hook",
                "status": install_user_session_hook(_profile()),
                "detail": "SessionStart -> detached `agnes update --quiet` + update-problem context",
            }
        )
    else:
        # CONVERGE, don't merely abstain. Treating `--no-hook` as "do not
        # install" left a hook a previous `enable` had installed firing in
        # every repository, while the config said `global_hook: false` and
        # `status` reported it `ok` — the flag, the report and reality all
        # disagreeing, with `agnes global disable` (which tears down the whole
        # layer) as the only way out (Devin on #1184).
        outcome = remove_user_session_hook(_profile())
        report.append(
            {
                "stage": "hook",
                "status": "removed" if outcome == "removed" else "skipped",
                "detail": "--no-hook / global_hook=false"
                + ("; removed the previously installed hook" if outcome == "removed" else ""),
            }
        )


def _validated_clients(values: list[str] | None) -> list[str]:
    from src.clients import client_ids

    given = list(dict.fromkeys(values or []))
    unknown = [v for v in given if v not in client_ids()]
    if unknown:
        typer.echo(f"error: unknown client(s): {', '.join(unknown)} (known: {', '.join(client_ids())})", err=True)
        raise typer.Exit(2)
    return given


def _print_report(report: list[dict], *, as_json: bool, trailer: str | None = None) -> None:
    if as_json:
        typer.echo(json.dumps({"report": report}))
        return
    for row in report:
        typer.echo(f"  {row['stage']:<12} {row['status']:<14} {row['detail']}")
    if trailer:
        typer.echo(trailer)


def _reanchor_command() -> str:
    from cli.config import resolve_server_url
    from cli.profile import profile_server

    prefix = "agnes" if _profile() == "default" else f"agnes --profile {_profile()}"
    server = profile_server(_profile()) or resolve_server_url() or "<server>"
    return f"{prefix} init --force --server-url {server}"


def _workspace_anchor_state() -> tuple[str, Path | None]:
    anchor = workspace_anchor()
    if anchor is None:
        return "missing", None
    if not is_workspace_shaped(anchor):
        return "drifted", anchor
    return "ok", anchor


@global_app.command("enable")
def enable(
    client: list[str] | None = typer.Option(
        None, "--client", help="Also enable this client (repeatable); added to the enabled list."
    ),
    no_hook: bool = typer.Option(False, "--no-hook", help="Do not install the user-level SessionStart update hook."),
    force: bool = typer.Option(False, "--force", help="Replace a foreign MCP server entry named 'agnes'."),
    cli_access: bool | None = typer.Option(
        None,
        "--cli-access/--no-cli-access",
        help="Codex: let the agnes CLI reach the server from Codex's command sandbox (remembered).",
    ),
    mcp_required: bool | None = typer.Option(
        None,
        "--mcp-required/--no-mcp-required",
        help="Codex: mark the agnes MCP server required so a session fails when it cannot start (remembered).",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit a single JSON report."),
):
    """Enable Agnes in every repository: user-scope plugins, MCP entry,
    rails block, SessionStart hook, config flag. Idempotent."""
    from cli import clients as client_registry
    from cli.chat_sandbox import SETUP_REASON, stop_in_chat_sandbox

    stop_in_chat_sandbox("global enable", SETUP_REASON, json_report={"report": []} if as_json else None)

    added = _validated_clients(client)
    if _profile() != "default" and any(c != "claude-code" for c in added):
        typer.echo(
            f"error: the Codex global layer is shared by all profiles and follows only the default profile; "
            f"run it as agnes global enable --client codex (without --profile). Profile '{_profile()}' can enable "
            "the Claude Code global layer.",
            err=True,
        )
        raise typer.Exit(2)
    base = client_registry.enabled_clients()
    if added and "claude-code" not in added and not load_config().get("clients") and _claude_cmd() is None:
        base = []
    targets = list(dict.fromkeys([*base, *added]))
    if "claude-code" in targets and _claude_cmd() is None:
        typer.echo(
            "Error: `claude` CLI not found on PATH. Install Claude Code first, or pass `--client codex`.",
            err=True,
        )
        raise typer.Exit(1)
    if not get_token() or not _verify_credentials():
        typer.echo(
            render_error(
                401,
                {
                    "detail": {
                        "kind": "auth_failed",
                        "hint": "No working Agnes credentials. Run `agnes auth login` or `agnes init` first.",
                    }
                },
            ),
            err=True,
        )
        raise typer.Exit(1)

    anchor_state, anchor = _workspace_anchor_state()
    if anchor_state == "missing":
        typer.echo(
            "note: no anchored workspace yet — outside a workspace, local-data MCP tools find nothing until "
            "`agnes init` runs.",
            err=True,
        )
    elif anchor_state == "drifted":
        typer.echo(
            f"note: {anchor} is no longer an Agnes workspace (moved or deleted?) — outside a workspace, "
            f"local-data MCP tools find nothing until `{_reanchor_command()}` runs in the workspace's current "
            "folder.",
            err=True,
        )

    import contextlib
    import io

    options = {
        key: value
        for key, value in (("codex_cli_access", cli_access), ("codex_mcp_required", mcp_required))
        if value is not None
    }
    if options:
        save_config(options)

    report: list[dict] = []
    # --json emits exactly ONE JSON object on stdout, but the bootstrap
    # path inside run_convergence (git clone + first plugin installs)
    # echoes progress unsuppressed — sink stdout under --json, mirroring
    # `_step_global` (same bug class as the #1105 review incident).
    sink = contextlib.redirect_stdout(io.StringIO()) if as_json else contextlib.nullcontext()
    with _convergence_lock_or_exit(as_json=as_json), sink:
        from cli.lib.server_features import refresh_server_features

        refresh_server_features()
        run_convergence(want_hook=not no_hook, force=force, report=report, clients=targets)
    save_config({"global_scope": True, "global_hook": not no_hook})
    if added:
        client_registry.set_enabled_clients(targets)
    report.append({"stage": "flag", "status": "ok", "detail": "global_scope=true"})

    # `run_convergence` records failures rather than raising (its docstring is
    # explicit), so the per-stage `error` rows have to reach the exit code
    # here or a half-installed layer exits 0 under the line "Global layer
    # enabled" — and the engineer only finds out later, when the data tools
    # are not there (Devin on #1184).
    #
    # The FLAG is still written, unlike in `disable`. The two are not
    # symmetric: leaving the layer marked on is what keeps `agnes update`
    # converging it, so the pieces that failed get retried on their own. What
    # must not survive is the claim of success.
    failed = [r for r in report if r.get("status") == "error"]
    _print_report(
        report,
        as_json=as_json,
        trailer=(
            "Global layer enabled — restart Claude Code sessions to pick it up."
            if not failed
            else (
                "Global layer PARTIALLY enabled — "
                + ", ".join(f"{r['stage']} failed" for r in failed)
                + ". It stays enabled so `agnes update` keeps retrying; re-run "
                "`agnes global enable` once the cause is fixed."
            )
        ),
    )
    if anchor_state == "ok" and not as_json:
        typer.echo(
            f"Your workspace at {anchor} stays as it is. Other folders read its local data unless they are a "
            "workspace themselves, and only sessions run in it or in its git worktrees are uploaded. If you "
            f"move it, run `{_reanchor_command()}` in its new place."
        )
    if failed:
        raise typer.Exit(1)


def _remove_claude_code(report: list[dict]) -> list[str]:
    from cli.commands.refresh_marketplace import _list_installed_agnes_plugins, marketplace_name

    left_behind: list[str] = []
    base = _claude_cmd()
    installed = _list_installed_agnes_plugins("user") if base else None
    if installed:
        removed: list[str] = []
        failed: list[str] = []
        for name in sorted(installed):
            result = subprocess.run(
                [*base, "plugin", "uninstall", f"{name}@{marketplace_name()}", "--scope", "user"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            (removed if result.returncode == 0 else failed).append(name)
        if failed:
            left_behind.append(f"plugins: {', '.join(failed)}")
        report.append(
            {
                "stage": "plugins",
                "status": "error" if failed else "removed",
                "detail": (f"removed {', '.join(removed) or 'none'}; FAILED {', '.join(failed)}")
                if failed
                else (", ".join(removed) or "none"),
            }
        )
    elif installed is None:
        left_behind.append("plugins: could not be listed")
        report.append({"stage": "plugins", "status": "unknown", "detail": "`claude` CLI unavailable — nothing changed"})
    else:
        report.append({"stage": "plugins", "status": "ok", "detail": "no user-scope stack plugins installed"})

    state, _cmd, failure = _mcp_entry_info()
    if state == "ours" and base:
        rm = _run_claude_mcp([*base, "mcp", "remove", mcp_server_name(), "-s", "user"])
        if rm.returncode != 0:
            left_behind.append("mcp: entry could not be removed")
        report.append(
            {
                "stage": "mcp",
                "status": "removed" if rm.returncode == 0 else "error",
                "detail": "user-scope entry removed" if rm.returncode == 0 else f"remove {_claude_failure(rm)}",
            }
        )
    elif state == "ours" and not base:
        left_behind.append("mcp: `claude` CLI unavailable")
        report.append({"stage": "mcp", "status": "unknown", "detail": "`claude` CLI unavailable"})
    elif state == "foreign":
        report.append(
            {"stage": "mcp", "status": "skipped", "detail": "entry named 'agnes' is not ours — left in place"}
        )
    elif state == "unknown":
        left_behind.append("mcp: entry state could not be determined")
        report.append(
            {
                "stage": "mcp",
                "status": "unknown",
                "detail": f"`claude mcp get {mcp_server_name()}` failed ({failure}); nothing removed",
            }
        )
    elif state == "unclassified":
        left_behind.append("mcp: entry ownership could not be established")
        report.append(
            {
                "stage": "mcp",
                "status": "unknown",
                "detail": "`claude mcp get` did not report a scope — nothing removed",
            }
        )
    else:
        report.append({"stage": "mcp", "status": "ok", "detail": "no entry"})

    _remove_http_mcp(report, left_behind)

    if _enabled_global_profiles(exclude=_profile()):
        rails = upsert_rails_block(user_claude_md_path(), rails_content(exclude=_profile()))
    else:
        rails = remove_rails_block(user_claude_md_path())
    if rails == "skipped_malformed":
        left_behind.append("rails: block left in ~/.claude/CLAUDE.md")
    report.append({"stage": "rails", "status": rails, "detail": str(user_claude_md_path())})

    hook = remove_user_session_hook(_profile())
    if hook == "skipped_malformed":
        left_behind.append("hook: user-level SessionStart left in settings.json")
    report.append({"stage": "hook", "status": hook, "detail": "user-level SessionStart"})
    return left_behind


@global_app.command("disable")
def disable(
    client: list[str] | None = typer.Option(
        None, "--client", help="Only disable this client (repeatable); default: every enabled client."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit a single JSON report."),
):
    """Revert exactly what `enable` wrote. Marketplace registration and the
    clone stay (the workspace flow uses them too, spec §6.2)."""
    from cli import clients as client_registry

    report: list[dict] = []
    enabled = client_registry.enabled_clients()
    targets = _validated_clients(client) or enabled

    # Every artifact this layer installed keeps loading in EVERY repository
    # until it is actually removed, so the off flag may only be written once
    # the removals really happened. Anything left behind is recorded here and
    # keeps the layer marked enabled — see the flag decision at the end.
    left_behind: list[str] = []

    with _convergence_lock_or_exit(as_json=as_json):
        for cid in targets:
            if cid == "claude-code":
                left_behind.extend(_remove_claude_code(report))
                continue
            try:
                rep = client_registry.get(cid).remove_global()
            except Exception as exc:  # noqa: BLE001
                report.append(
                    {
                        "stage": f"{cid}/adapter",
                        "status": "error",
                        "detail": _exception_detail(exc, f"{cid} global removal"),
                    }
                )
                left_behind.append(f"{cid}: {exc}")
                continue
            report.extend(_row_to_dict(cid, r) for r in rep.rows)
            left_behind.extend(f"{cid}: {e}" for e in rep.errors)

        # The flag is the LAST thing written, and only when nothing was left
        # behind. Flipping it regardless was the real hazard: the skills and the
        # tool entry keep loading in every repository the user opens, while the
        # config says the layer is off — so `agnes update` stops converging it and
        # nothing is left that would ever clean them up. A partial disable is
        # therefore still "enabled": the layer stays managed, and re-running
        # `agnes global disable` finishes the job (Devin on #1184).
        if left_behind:
            report.append(
                {
                    "stage": "flag",
                    "status": "skipped",
                    "detail": ("left enabled — still installed: " + "; ".join(left_behind) + ". Fix, then re-run."),
                }
            )
            _print_report(report, as_json=as_json)
            raise typer.Exit(1)

        remaining = [c for c in enabled if c not in targets]
        if remaining:
            client_registry.set_enabled_clients(remaining)
            report.append({"stage": "flag", "status": "ok", "detail": f"still enabled: {', '.join(remaining)}"})
        else:
            save_config({"global_scope": False, "global_hook": False})
            client_registry.reset_enabled_clients()
            report.append({"stage": "flag", "status": "ok", "detail": "global_scope=false"})
        _print_report(report, as_json=as_json)


def _status_claude_code(cfg: dict) -> list[dict]:
    from cli.commands.refresh_marketplace import (
        _list_installed_agnes_plugins,
        _read_marketplace_plugin_versions,
        clone_dir,
    )

    artifacts: list[dict] = []

    owner = _user_scope_plugin_owner()
    artifacts.append(
        {
            "artifact": "plugins-owner",
            "state": "ok",
            "detail": f"user-scope plugins come from profile '{owner}'" if owner else "no user-scope Agnes plugins",
        }
    )
    manifest = _read_marketplace_plugin_versions() if (clone_dir() / ".git").is_dir() else None
    installed = _list_installed_agnes_plugins("user") if _claude_cmd() else None
    if owner is not None and owner != _profile():
        artifacts.append(
            {"artifact": "plugins", "state": "disabled", "detail": f"user-scope plugins come from profile '{owner}'"}
        )
    elif manifest is None or installed is None:
        artifacts.append(
            {"artifact": "plugins", "state": "unknown", "detail": "marketplace clone or `claude` CLI unavailable"}
        )
    else:
        missing = sorted(set(manifest) - set(installed))
        drifted = sorted(n for n in manifest if n in installed and installed[n] != manifest[n])
        state = "ok" if not missing and not drifted else "drifted"
        artifacts.append(
            {
                "artifact": "plugins",
                "state": state,
                "detail": f"{len(installed)}/{len(manifest)} user-scope; missing: {missing or '—'}; stale: {drifted or '—'}",
            }
        )

    mcp_state, registered_cmd, failure = _mcp_entry_info()
    stale = stale_registration(registered_cmd) if mcp_state == "ours" else None
    if stale:
        # Spec §6.3: "present + binary path exists" — a dead launcher path
        # is drift, repaired by the next convergence run.
        artifacts.append({"artifact": "mcp", "state": "drifted", "detail": f"{stale}: {registered_cmd}"})
    else:
        artifacts.append(
            {
                "artifact": "mcp",
                # `unknown` is its own state, not folded into `missing`:
                # status reports what it observed, and "the probe did not
                # answer" is a different thing to tell an operator than "the
                # entry is not there". A `.get` rather than a subscript so a
                # future state cannot turn `agnes global status` into a
                # KeyError traceback.
                "state": {"ours": "ok", "foreign": "drifted", "unclassified": "drifted", "absent": "missing"}.get(
                    mcp_state, "unknown"
                ),
                "detail": f"`claude mcp get {mcp_server_name()}` -> {mcp_state}" + (f" ({failure})" if failure else ""),
            }
        )
    artifacts.append(_status_http_mcp())
    artifacts.append(
        {
            "artifact": "rails",
            "state": rails_block_state(user_claude_md_path(), rails_content()),
            "detail": str(user_claude_md_path()),
        }
    )
    for artifact, command, detail in (
        ("hook", global_update_hook_cmd(_profile()), "user-level SessionStart"),
        ("context", global_context_hook_cmd(_profile()), "user-level SessionStart update-problem context"),
    ):
        hook_state = user_session_hook_state(command, _profile())
        if not cfg.get("global_hook", False) and hook_state == "missing":
            hook_state = "disabled"
        artifacts.append({"artifact": artifact, "state": hook_state, "detail": detail})
    return artifacts


@global_app.command("status")
def status(
    client: list[str] | None = typer.Option(
        None, "--client", help="Only report this client (repeatable); default: every enabled client."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit a single JSON document."),
):
    """One row per artifact: ok | missing | drifted | … with the repair hint
    (`agnes global enable` re-runs convergence)."""
    from cli import clients as client_registry

    cfg = load_config()
    artifacts: list[dict] = []
    for cid in _validated_clients(client) or client_registry.enabled_clients():
        if cid == "claude-code":
            artifacts.extend(_status_claude_code(cfg))
            continue
        if _profile() != "default":
            artifacts.append(
                {
                    "artifact": f"{cid}/global",
                    "state": "disabled",
                    "detail": f"the {cid} global layer follows only the default profile",
                }
            )
            continue
        try:
            rows = client_registry.get(cid).status_global()
        except Exception as exc:  # noqa: BLE001
            artifacts.append({"artifact": f"{cid}/adapter", "state": "unknown", "detail": str(exc)})
            continue
        artifacts.extend(
            {"artifact": f"{cid}/{r.capability}", "state": r.state, "detail": r.detail or r.hint} for r in rows
        )
    anchor_state, anchor = _workspace_anchor_state()
    artifacts.append(
        {
            "artifact": "workspace",
            "state": anchor_state,
            "detail": {
                "ok": str(anchor),
                "missing": "no anchored workspace — run `agnes init` in your workspace folder",
                "drifted": f"{anchor} is no longer an Agnes workspace — run `{_reanchor_command()}` in its "
                "current folder",
            }[anchor_state],
        }
    )
    artifacts.append(
        {
            "artifact": "flag",
            "state": "ok" if cfg.get("global_scope") else "missing",
            "detail": f"global_scope={bool(cfg.get('global_scope'))}, global_hook={bool(cfg.get('global_hook'))}",
        }
    )

    if as_json:
        typer.echo(json.dumps({"artifacts": artifacts}))
    else:
        width = max(8, *(len(r["artifact"]) for r in artifacts))
        for row in artifacts:
            typer.echo(f"  {row['artifact']:<{width}} {row['state']:<10} {row['detail']}")
        if any(r["state"] not in ("ok", "disabled") for r in artifacts if r["artifact"] != "workspace"):
            typer.echo("Repair: agnes global enable")
