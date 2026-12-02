"""`agnes onboard` — one deterministic command that installs an analyst workspace.

The install prompt used to be a 400–550 line English "program" executed by a
non-deterministic interpreter (the setup agent): it skipped steps, mis-triaged
errors, and every fix meant editing prose. This command is that program, moved
into code. The prompt shrinks to "install the CLI, run `agnes onboard`, follow
its output".

Steps, in order:

  0. dir check    — refuse home/system dirs, proceed silently in a prepared
                    folder, ask for `--accept-dir` when the folder holds
                    unrelated content. Never `mkdir`/`cd` on the user's behalf.
  1. init         — `agnes init --token-file ~/.agnes/token` on a fresh
                    workspace; the `agnes update` convergence on an already
                    initialized one. THE ONLY FATAL STEP — nothing after it
                    can work without a credential and a workspace.
  2. catalog      — smoke-test the data surface. An empty list is a healthy
                    outcome (no grants yet), not an error.
  3. preflight    — `git` + `claude` on PATH, with per-OS install hints.
  4. marketplace  — `agnes refresh-marketplace --bootstrap`.
  5. diagnose     — overall health.
  6. summary      — a recap of every step, the connectors this instance
                    offers, and a `NEXT:` block.

Contracts worth stating because they are load-bearing:

* **Idempotent.** Safe to re-run at any point; "already configured" is a
  success, not a no-op to apologize for.
* **No secrets anywhere.** The bootstrap token is referenced by PATH only
  (`agnes init --token-file`), never read into argv, stdout, or the report —
  argv is world-readable in the process table and shell history.
* **One failure never eats the rest.** Every step but `init` is wrapped; a
  failed step is reported and the run continues to the summary, which is the
  actual product. A degraded run still exits 0 — the `NEXT:` instruction
  (restart Claude Code) stays valid, and the machine-readable channel for
  "something is off" is the report's ``overall`` field, not the exit code.
  The exit code is reserved for the two decisions a caller must act on: a
  refused directory and a failed init.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import platform
import socket
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import typer

from cli.config import get_token, resolve_server_url
from cli.lib.client_launch import resolve_client
from cli.lib.loopback import DEFAULT_LOGIN_TIMEOUT, MAX_LOGIN_TIMEOUT, MIN_LOGIN_TIMEOUT
from cli.lib.windows_install import install_problem
from cli.v2_client import V2ClientError, api_get_json

onboard_app = typer.Typer(
    name="onboard",
    help="Install and verify this analyst workspace end to end (idempotent).",
    invoke_without_command=True,
)

SCHEMA_VERSION = 1

# Values reported in the run report's ``auth`` field / the text summary's
# ``Auth`` line — how the credential feeding `agnes init` was actually
# obtained. See `_resolve_onboard_credential`.
AUTH_SETUP_CODE = "setup_code"
AUTH_TOKEN_FILE = "token_file"
AUTH_SAVED = "saved"
AUTH_BROWSER_LOGIN = "browser_login"
AUTH_RELOGIN = "relogin"

# Exit codes. 0/1 keep their usual meaning; the directory verdicts get their
# own codes so a caller (a human, or a Claude Code agent relaying the output)
# can branch without parsing prose. Chosen above Click's reserved 2 and next
# to `refresh-marketplace`'s 20 so the CLI's special codes stay in one band.
EXIT_INIT_FAILED = 1
EXIT_CONFIG = 1
EXIT_UNSAFE_DIR = 21
EXIT_UNRELATED_DIR = 22
EXIT_MISSING_DIR = 23

# Directory verdicts.
DIR_UNSAFE = "unsafe"
DIR_PREPARED = "prepared"
DIR_UNRELATED = "unrelated"
DIR_MISSING = "missing"

# Artifacts a *prepared* workspace folder may already hold. Anything else is
# unrelated content and needs an explicit `--accept-dir`. `bash.exe.stackdump`
# is Git-Bash-on-Windows litter that lands in a freshly created folder through
# no fault of the user; `.gitignore` alone only ever discriminates an empty
# scaffold repo (any real checkout trips the gate on other entries), so
# refusing over it is pure false-positive surface.
#
# A *completed* workspace is covered by the sentinel short-circuit in
# `classify_workspace_dir` — the admin-authored workspace template can ship
# anything, so no allowlist could enumerate it. The *interrupted* case
# (killed before the sentinel, `agnes init` step 9) is covered by
# `_AGNES_INTERRUPTED_ARTEFACTS` below, gated on a real Agnes marker.
PREPARED_ALLOWLIST = frozenset(
    {
        ".git",
        ".gitignore",
        ".claude",
        ".agnes",
        "AGNES_WORKSPACE.md",
        "README.md",
        "bash.exe.stackdump",
    }
)

# Additionally allowlisted ONLY when the directory carries a real Agnes
# marker (`_has_agnes_marker`). An interrupted init leaves `CLAUDE.md`
# (step 4), `server/` + `user/` (the first pull) behind — but the names are
# generic enough that a random project checkout may hold all of them, so
# without the marker they must still read as unrelated content, or the gate
# silently adopts a stranger's repo.
_AGNES_INTERRUPTED_ARTEFACTS = frozenset(
    {
        "CLAUDE.md",
        "server",
        "user",
    }
)


def _has_agnes_marker(workspace: Path) -> bool:
    """True when the directory shows evidence Agnes itself set it up.

    A bare `.claude/` directory is NOT a marker — that is Claude Code's own
    per-project dir and exists in essentially every repo the user has opened
    in Claude Code, which is exactly where the install prompt gets pasted.
    What is distinctive: a workspace-local `.agnes/`, or a
    `.claude/settings.json` carrying the agnes hooks `agnes init` installs
    (step 5 of the init flow — before the first pull writes `server/` and
    `user/`, so an interrupted run that left those behind left this too).
    """
    try:
        if (workspace / ".agnes").exists():
            return True
        settings = workspace / ".claude" / "settings.json"
        # Bytes, not text: a settings file with invalid UTF-8 must classify
        # the folder, not crash the gate (UnicodeDecodeError is a ValueError,
        # which the OSError guard would miss).
        return settings.is_file() and b"agnes" in settings.read_bytes()
    except OSError:
        return False


# Written by `agnes init` as its very last step; its presence means this
# directory is an Agnes workspace we created ourselves.
INIT_SENTINEL = Path(".claude") / "init-complete"


def is_initialized_workspace(workspace: Path) -> bool:
    """True when ``workspace`` already holds a completed `agnes init`."""
    try:
        return (workspace / INIT_SENTINEL).exists()
    except OSError:
        return False


# How many unrelated entries to name before summarizing the rest.
_MAX_LISTED_ENTRIES = 8


# --------------------------------------------------------------------------- #
# Step 0 — workspace directory classification
# --------------------------------------------------------------------------- #
def classify_workspace_dir(workspace: Path) -> tuple[str, str]:
    """Classify ``workspace`` as unsafe / prepared / unrelated.

    Returns ``(verdict, detail)`` where ``detail`` is a short reason for
    ``unsafe`` and a comma-separated sample of the offending entries for
    ``unrelated`` (empty for ``prepared``).

    The unsafe list is shared with `agnes init` rather than re-declared here —
    one refusal policy, one place to change it.
    """
    from cli.commands.init import _unsafe_workspace_reason

    resolved = workspace.resolve()
    # Checked first on purpose: a stray sentinel must never buy an install
    # into $HOME or a system directory.
    unsafe = _unsafe_workspace_reason(resolved)
    if unsafe is not None:
        return DIR_UNSAFE, unsafe

    # Already an Agnes workspace → prepared, whatever else it holds. `agnes
    # onboard` advertises itself as safe to re-run, and a finished run leaves
    # files no allowlist can enumerate (CLAUDE.md, server/, user/, plus the
    # admin-authored workspace template's own content). Without this the
    # repair path would refuse every real workspace with `--accept-dir`.
    if is_initialized_workspace(resolved):
        return DIR_PREPARED, ""

    if not resolved.is_dir():
        # The command never creates a directory — a target that does not
        # exist must be refused here, NOT deferred: `agnes init` would create
        # it and succeed while later steps resolved their own directories
        # against a cwd this gate never classified.
        return DIR_MISSING, "does not exist"

    try:
        entries = sorted(p.name for p in resolved.iterdir())
    except OSError:
        # Exists but unreadable: not our call to make here. Treat as prepared
        # and let `agnes init` produce the real filesystem error.
        return DIR_PREPARED, ""

    allowlist = PREPARED_ALLOWLIST
    if _has_agnes_marker(resolved):
        allowlist = allowlist | _AGNES_INTERRUPTED_ARTEFACTS
    unrelated = [name for name in entries if name not in allowlist]
    if not unrelated:
        return DIR_PREPARED, ""

    shown = ", ".join(unrelated[:_MAX_LISTED_ENTRIES])
    if len(unrelated) > _MAX_LISTED_ENTRIES:
        shown += f", … (+{len(unrelated) - _MAX_LISTED_ENTRIES} more)"
    return DIR_UNRELATED, shown


# --------------------------------------------------------------------------- #
# Shared helpers
# --------------------------------------------------------------------------- #
def _bootstrap_token_path() -> Path:
    """Where the web install guide writes the login token."""
    from cli.profile import bootstrap_token_path

    return bootstrap_token_path()


def _resolve_server_url(explicit: str | None) -> str | None:
    """Explicit flag → ``AGNES_SERVER`` → saved config. ``None`` when unknown.

    Deliberately does NOT reuse `cli.config.get_server_url`, which falls back
    to ``http://localhost:8000``: onboarding against an invented default would
    fail deep inside `agnes init` with a connection error instead of here with
    "pass --server-url". `agnes auth login` needs the same answer, so the logic
    now lives in `cli.config.resolve_server_url` and this stays as the local
    name onboarding's callers already use.
    """
    return resolve_server_url(explicit)


def _quiet_stdout(quiet: bool):
    """Swallow a reused command's chatter when the caller wants one JSON object."""
    return contextlib.redirect_stdout(io.StringIO()) if quiet else contextlib.nullcontext()


def _saved_credential_email_for(server_url: str) -> str | None:
    """Email of the stored credential when it is usable for *server_url*, else None.

    Two conditions, both required (GPT-6-Astra review, 2026-09-03: "validated
    against the exact server"): a token is present (`get_token()`), and the
    saved config's ``server`` — when one is recorded — matches the server the
    person is onboarding against. A token saved for another instance is not a
    credential for this one. Falls back to ``"you"`` when the token exists but
    the file carries no email (env-provided tokens).

    The saved-server check applies ONLY to a token read from `token.json` —
    `config.yaml`'s `server:` key describes THAT file's provenance, not an
    `AGNES_TOKEN` override. An operator who sets `AGNES_SERVER`+`AGNES_TOKEN`
    together for one run (unattended onboarding against a freshly chosen
    deployment) is explicitly naming both, and comparing that token against a
    stale saved server from a previous, unrelated sign-in would reject a
    perfectly valid override and fall through to a browser login that has no
    business happening in that context.
    """
    from cli.config import _read_token_file, _same_server, _token_server, saved_tokens

    token = get_token()
    if not token:
        return None
    saved = _read_token_file()
    if saved is None or token not in saved_tokens(saved):
        # get_token() answered from AGNES_TOKEN (or an override), not the
        # file — the operator supplied it for this explicit server_url.
        return "you"
    token_server = _token_server(saved)
    if token_server and not _same_server(token_server, server_url):
        return None
    email = saved.get("email")
    return str(email) if email else "you"


class CredentialRejected(Exception):
    pass


def _discard_rejected_token() -> bool:
    from cli.config import _config_dir, _read_token_file, saved_tokens

    saved = _read_token_file()
    if saved is None or get_token() not in saved_tokens(saved):
        return False
    path = _config_dir() / "token.json"
    path.unlink(missing_ok=True)
    return True


def _discard_rejected_token_or_fail(server_url: str, no_browser: bool) -> None:
    discarded = _discard_rejected_token()
    if no_browser or not discarded:
        raise CredentialRejected(
            f"{server_url} rejected the saved token (401). Run `agnes auth login --server {server_url}` "
            "to sign in again, then re-run `agnes onboard`."
        )


def _saved_credential_verdict(server_url: str) -> bool | None:
    from cli.commands.doctor import probe_auth

    previous = os.environ.get("AGNES_SERVER")
    os.environ["AGNES_SERVER"] = server_url.rstrip("/")
    try:
        return probe_auth().get("verified")
    finally:
        if previous is None:
            os.environ.pop("AGNES_SERVER", None)
        else:
            os.environ["AGNES_SERVER"] = previous


def _resolve_onboard_credential(
    *,
    setup_code: str | None,
    server_url: str,
    quiet: bool,
    no_browser: bool = False,
    login_timeout: int = DEFAULT_LOGIN_TIMEOUT,
) -> str:
    """Ensure a credential exists before `agnes init` runs; return its source.

    The "universal setup prompt" (a coding agent pastes a one-liner naming a
    ``--setup-code``) is one of four ways this workspace can end up with a
    credential, checked in this order:

    1. ``--setup-code`` / ``AGNES_SETUP_CODE`` — a single-use code minted by
       the web app, exchanged via the same ``POST /cli/auth/exchange`` +
       `save_token` as `agnes auth login`
       (`cli.commands.auth.exchange_cli_auth_code`). A rejection (expired,
       already used, never existed) is fatal UNLESS a saved credential
       exists — a re-run pasting the same consumed code then continues on
       the token the first exchange stored (safe retry). Connection
       failures stay fatal.
    2. The bootstrap token file `_bootstrap_token_path()` — the historical
       ``~/.agnes/token`` the web install guide writes and `_run_init`
       already points `agnes init --token-file` at. Nothing to do here;
       `agnes init` reads it directly.
    3. An already-saved credential (`cli.config.get_token()` — covers both
       ``~/.config/agnes/token.json`` and the ``AGNES_TOKEN`` env var).
    4. Nothing at all: fall back to the same interactive browser pairing
       `agnes auth login` uses (`cli.commands.auth.browser_login`) — the
       only path that opens a browser (or, with ``--no-browser``, prints a
       URL to open manually).

    Raises `typer.Exit(1)` on a rejected setup code or a failed browser
    pairing — both leave nothing for `agnes init` to authenticate with, so
    they are fatal exactly like an `init` step failure.
    """
    from cli.commands.auth import ExchangeCodeError, browser_login, exchange_cli_auth_code

    rejected = False
    if setup_code:
        token_name = f"onboard {socket.gethostname()}"[:80]
        try:
            with _quiet_stdout(quiet):
                exchange_cli_auth_code(setup_code, server_url=server_url, token_name=token_name)
            return AUTH_SETUP_CODE
        except ExchangeCodeError as exc:
            if exc.status_code is None:
                typer.echo(f"Could not reach {server_url}: {exc}", err=True)
                raise typer.Exit(1) from exc
            saved_email = _saved_credential_email_for(server_url)
            if saved_email is None:
                typer.echo(
                    f"Setup code rejected by {server_url}: {exc}\n"
                    f"Open {server_url}/home and copy a fresh setup prompt, then re-run "
                    "the command it gives you.",
                    err=True,
                )
                raise typer.Exit(1) from exc
            if _saved_credential_verdict(server_url) is not False:
                if not quiet:
                    typer.echo(
                        f"The setup code was not accepted. Continuing with your existing sign-in "
                        f"to {server_url} as {saved_email}.",
                        err=True,
                    )
                return AUTH_SAVED
            _discard_rejected_token_or_fail(server_url, no_browser)
            rejected = True
    elif _bootstrap_token_path().is_file():
        return AUTH_TOKEN_FILE
    elif _saved_credential_email_for(server_url) is not None:
        if _saved_credential_verdict(server_url) is not False:
            return AUTH_SAVED
        _discard_rejected_token_or_fail(server_url, no_browser)
        rejected = True

    if not quiet:
        typer.echo(
            "The saved token was rejected by the server and removed — signing in again."
            if rejected
            else "No credential found (no --setup-code, no bootstrap token, no saved token) "
            "— falling back to browser sign-in."
        )
    with contextlib.redirect_stdout(sys.stderr) if quiet else contextlib.nullcontext():
        browser_login(server_url, no_browser=no_browser, login_timeout=login_timeout)
    return AUTH_RELOGIN if rejected else AUTH_BROWSER_LOGIN


def _run_cli(args: list[str], *, timeout: int = 300, cwd: Path | None = None) -> tuple[int, str]:
    """Invoke this same CLI as a subprocess; return ``(exit_code, stdout)``.

    Used where a command is only cleanly reachable as a command (its callback
    takes a `typer.Context` it inspects). Mirrors the invocation form in
    `cli/main.py::_spawn_background_update`, including the recursion guard so
    the child never re-triggers the background auto-update.
    """
    from cli.profile import active_profile

    env = {**os.environ, "AGNES_NO_UPDATE_CHECK": "1"}
    proc = subprocess.run(
        [sys.executable, "-m", "cli.main", "--profile", active_profile(), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
        # The child must run IN the workspace, not in whatever directory the
        # operator happened to invoke `agnes onboard --workspace X` from: every
        # step this helper reaches (`diagnose`) reads workspace-relative state.
        cwd=str(cwd) if cwd is not None else None,
    )
    return proc.returncode, proc.stdout


def _row(step: str, status: str, detail: str) -> dict:
    return {"step": step, "status": status, "detail": detail}


def _guarded(step: str, fn: Callable[[], dict]) -> dict:
    """Run one non-fatal step; turn any failure into a reported row."""
    try:
        return fn()
    except typer.Exit as exc:
        code = int(getattr(exc, "exit_code", 0) or 0)
        if code == 0:
            return _row(step, "ok", "completed")
        return _row(step, "failed", f"exit_code={code}")
    except Exception as exc:  # noqa: BLE001 — reported, never fatal
        return _row(step, "failed", f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- #
# Step 1 — init / converge
# --------------------------------------------------------------------------- #
DEFAULT_CLIENT = "claude-code"

_CLIENT_BINARY = {"claude-code": "claude", "codex": "codex"}


def _client_command(name: str) -> str | None:
    if resolve_client(name):
        return name
    if name == "codex":
        import shlex

        from cli.clients import codex

        found = codex._codex_cmd()
        if found:
            return shlex.quote(found[0])
    return None


def _is_default_clients(clients: list[str]) -> bool:
    return list(clients) == [DEFAULT_CLIENT]


def _run_init(*, workspace: Path, server_url: str, clients: list[str] | None = None, yes: bool = False) -> None:
    """Call the `agnes init` callback directly with its FULL keyword set.

    Typer callbacks carry `OptionInfo` sentinels as defaults, so an omitted
    keyword would arrive as that sentinel rather than a value. Every parameter
    is therefore passed explicitly, and
    `tests/test_cli_onboard.py::test_run_init_passes_every_init_parameter`
    pins the set against the real signature so a new option can't drift in
    silently.
    """
    from cli.commands.init import init as init_cmd

    init_cmd(
        server_url=server_url,
        token=None,
        # Path only — the token never reaches argv or this process's memory.
        # Handed over only when the legacy bootstrap file is actually there:
        # after a setup-code or saved-credential sign-in it is not, and naming
        # a missing file made `init` print the old guide's "Get your token"
        # recovery advice into a flow that has no such step.
        token_file=(str(_bootstrap_token_path()) if _bootstrap_token_path().is_file() else None),
        bundle=None,
        # Always None here: `_resolve_onboard_credential` already exchanged
        # (and consumed — codes are single-use) any `--setup-code` before
        # `_step_init` ever calls this, saving the resulting PAT to
        # `~/.config/agnes/token.json`. `init_cmd`'s own token-resolution
        # chain falls through to that saved token, same as `--token-file`
        # pointing at a bootstrap file that doesn't exist.
        setup_code=None,
        force=False,
        as_admin=False,
        trust_marketplace_host=None,
        yes=yes,
        workspace_str=str(workspace),
        skip_materialize=True,
        no_shortcut=False,
        client=list(clients) if clients and not _is_default_clients(clients) else None,
        remove_client=None,
    )


def _run_update() -> dict:
    """Run the `agnes update` convergence and return its parsed run report.

    `agnes update` ends benign early-outs with ``typer.Exit(0)`` — the
    single-instance lock is held by the SessionStart background refresh, or
    the config dir is unreadable. ``typer.Exit`` subclasses ``Exception``,
    so letting it escape would reach our caller's catch-all and turn "nothing
    to do" into a fatal init failure. Those runs are reported as
    ``{"early_exit": True}``; a NON-zero exit is a real failure and is
    re-raised with a legible message (bare ``Exit: 3`` tells nobody anything).
    """
    from cli.commands.update import update as update_cmd

    buf = io.StringIO()
    early_exit = False
    try:
        with contextlib.redirect_stdout(buf):
            update_cmd(quiet=False, as_json=True)
    # Catch typer.Exit itself, NOT click.exceptions.Exit: newer typer vendors
    # click as `typer._click`, so the standalone click's Exit is a different
    # class there and the except arm would silently stop matching.
    except typer.Exit as exc:
        code = int(getattr(exc, "exit_code", 0) or 0)
        if code != 0:
            raise RuntimeError(
                f"`agnes update` exited {code} — run `agnes update` on its own to see the failing stage"
            ) from exc
        early_exit = True

    raw = buf.getvalue().strip()
    report: dict = {"steps": []}
    if raw:
        try:
            parsed = json.loads(raw.splitlines()[-1])
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            report = parsed
    # An early exit that still printed a report (the config-dir path) carries
    # its own error stages — those speak for themselves.
    if early_exit and not (report.get("steps") or []):
        report["early_exit"] = True
    return report


def _add_clients_to_workspace(workspace: Path, *, server_url: str, clients: list[str]) -> tuple[str | None, list[str]]:
    from cli import clients as client_registry
    from cli.commands.init import _finalize_clients
    from cli.commands.update import _running_cli_version

    have = client_registry.workspace_clients(workspace) or [DEFAULT_CLIENT]
    if all(c in have for c in clients):
        return None, []
    merged = list(dict.fromkeys([*have, *clients]))
    problems = _finalize_clients(workspace, server_url, merged, _running_cli_version())
    return "added " + ", ".join(c for c in clients if c not in have), problems


def _step_init(
    workspace: Path, *, server_url: str, quiet: bool, clients: list[str] | None = None, yes: bool = False
) -> list[dict]:
    """Bootstrap or converge the workspace. Returns one or two report rows.

    Raises on failure — this is the one step whose failure aborts the run.
    """
    if is_initialized_workspace(workspace):
        # Run the convergence IN the workspace — `agnes update` falls back to
        # the cwd when its config anchor is unset, same per-step rule as the
        # marketplace and diagnose steps.
        with _quiet_stdout(quiet), contextlib.chdir(workspace):
            report = _run_update()
        added, client_problems = None, []
        if clients and not _is_default_clients(clients):
            with _quiet_stdout(quiet):
                added, client_problems = _add_clients_to_workspace(workspace, server_url=server_url, clients=clients)
        suffix = f"; {added}" if added else ""
        recorded = next(
            (
                s
                for s in report.get("steps") or []
                if s.get("stage") == "content-export" and s.get("status") == "recorded"
            ),
            None,
        )
        if recorded:
            suffix += f"; {recorded['detail']}"
        if client_problems:
            return [
                _row(
                    "init",
                    "warning",
                    "workspace already initialized, but the selected client could not be set up: "
                    + "; ".join(client_problems),
                )
            ]
        if report.get("early_exit"):
            return [
                _row(
                    "init",
                    "already-configured",
                    "workspace already initialized; another `agnes update` is already running "
                    "(the background SessionStart refresh) and converges it" + suffix,
                )
            ]
        steps = report.get("steps") or []
        bad = [s for s in steps if s.get("status") == "error"]
        detail = "workspace already initialized; converged via `agnes update`" + suffix
        if bad:
            detail += f" ({len(bad)} convergence issue(s): " + ", ".join(str(s.get("stage")) for s in bad) + ")"
            # A convergence that failed stages is not "already configured".
            # Reporting it as such would let the run's only substantive step
            # fail while `overall` still says "ok" — and `overall` is the
            # machine-readable channel for "something is off" (see module
            # docstring), since the exit code stays 0 by design.
            return [_row("init", "warning", detail)]
        return [_row("init", "already-configured", detail)]

    from cli.commands.init import collect_trust_outcomes

    with _quiet_stdout(quiet), collect_trust_outcomes() as trust_outcomes:
        _run_init(workspace=workspace, server_url=server_url, clients=clients, yes=yes)

    from cli.lib.content_export import describe as describe_export_policy
    from cli.lib.content_export import read_policy

    rows = [
        _row("init", "ok", f"workspace initialized at {workspace}; {describe_export_policy(read_policy(workspace))}")
    ]
    rows.extend(trust_outcomes)

    # The bootstrap token is a plaintext, long-lived credential on disk;
    # `agnes init` deletes it once the credential is saved. If it survived,
    # say so loudly — by PATH, never by content.
    leftover = _bootstrap_token_path()
    try:
        still_there = leftover.is_file()
    except OSError:
        still_there = False
    if still_there:
        rows.append(
            _row(
                "bootstrap-token",
                "warning",
                f"{leftover} still exists after init — the saved credential should have replaced it. "
                "Delete that file once `agnes catalog` works; it is a plaintext token on disk.",
            )
        )
    return rows


# --------------------------------------------------------------------------- #
# Step 2 — catalog smoke
# --------------------------------------------------------------------------- #
def _telemetry_required(*, quiet: bool) -> bool:
    from cli.lib.telemetry_policy import required_by_server

    with _quiet_stdout(quiet):
        return required_by_server() is True


def _step_telemetry(*, quiet: bool, required: bool = False) -> list[dict]:
    from cli.commands.telemetry import CLIENT_IDS, OK_STATUSES, enable_telemetry

    lead = [_row("telemetry", "notice", "required by the server for your group")] if required else []
    try:
        with _quiet_stdout(quiet):
            report, _trailer, ok = enable_telemetry(list(CLIENT_IDS), force=False, replace=False, as_json=None)
    except typer.Exit as exc:
        return [*lead, _row("telemetry", "failed", getattr(exc, "message", None) or f"exit_code={exc.exit_code}")]
    except Exception as exc:  # noqa: BLE001
        return [*lead, _row("telemetry", "failed", f"{type(exc).__name__}: {exc}")]
    rows = [
        _row(
            "telemetry",
            row["status"] if row["status"] in OK_STATUSES else "failed",
            f"{row['stage']}: {row['detail']}" if row["detail"] else str(row["stage"]),
        )
        for row in report
        if row["stage"] != "cli-install"
    ]
    if not ok and not any(r["status"] == "failed" for r in rows):
        reasons = "; ".join(f"{r['detail'] or r['step']} ({r['status']})" for r in rows)
        return [*lead, _row("telemetry", "failed", f"no client was configured for session telemetry: {reasons}")]
    return [*lead, *rows]


def _step_catalog(*, quiet: bool) -> dict:
    try:
        with _quiet_stdout(quiet):
            data = api_get_json("/api/v2/catalog")
    except V2ClientError as exc:
        return _row("catalog", "failed", f"catalog fetch failed: {exc}")
    tables = data.get("tables") or []
    if not tables:
        return _row(
            "catalog",
            "ok",
            "0 tables visible — your admin hasn't granted you access yet. "
            "Ask them for a data-package grant, then re-run `agnes pull`.",
        )
    return _row("catalog", "ok", f"{len(tables)} table(s) visible — try `agnes catalog`")


# --------------------------------------------------------------------------- #
# Step 3 — preflight (git + claude on PATH)
# --------------------------------------------------------------------------- #
def _install_hint(binary: str) -> str:
    system = platform.system()
    if binary == "git":
        if system == "Darwin":
            return "git: brew install git"
        if system == "Windows":
            return "git: winget install --id Git.Git -e --source winget --silent"
        return "git: sudo apt-get install git   OR   sudo dnf install git"
    if binary == "codex":
        if system == "Darwin":
            return "codex: npm i -g @openai/codex   OR   brew install --cask codex   (see the Codex vendor docs)"
        return "codex: npm i -g @openai/codex   (see the Codex vendor docs)"
    if system == "Windows":
        return "claude: winget install --id Anthropic.ClaudeCode -e   (see https://docs.claude.com/claude-code)"
    if system == "Darwin":
        return "claude: see https://docs.claude.com/claude-code (native installer)"
    return "claude: npm i -g @anthropic-ai/claude-code   (see https://docs.claude.com/claude-code)"


def _step_relocate(server_url: str) -> list[dict]:
    from cli.commands.self_upgrade import relocate_out_of_package

    relocation = relocate_out_of_package(quiet=True)
    if relocation is not None and relocation["status"] == "staged":
        return [_row("install", "ok", relocation["detail"])]
    problem = install_problem(server_url)
    return [_row("install", "warning", problem)] if problem else []


def _step_preflight(clients: list[str] | None = None) -> dict:
    wanted = list(dict.fromkeys(["git", *(_CLIENT_BINARY[c] for c in (clients or [DEFAULT_CLIENT]))]))
    missing = [name for name in wanted if _client_command(name) is None]
    if not missing:
        return _row("preflight", "ok", " and ".join(wanted) + " are installed")
    hints = "; ".join(_install_hint(name) for name in missing)
    return _row(
        "preflight",
        "failed",
        f"not found on PATH: {', '.join(missing)} — install then re-run `agnes onboard`. {hints}",
    )


def _step_global(*, clients: list[str], workspace: Path) -> dict:
    if _is_default_clients(clients):
        return _row("global", "skipped", "Claude Code only — `agnes global enable` is opt-in")
    args = ["global", "enable"]
    for cid in clients:
        args += ["--client", cid]
    rc, out = _run_cli([*args, "--json"], cwd=workspace)
    cmd = "agnes " + " ".join(args)
    try:
        report = json.loads(out).get("report") or []
    except (ValueError, AttributeError):
        report = []
    broken = [r for r in report if r.get("stage") in ("mcp", "mcp_server") and r.get("status") == "error"]
    if broken:
        return _row(
            "global",
            "error",
            "; ".join(f"{r['stage']}: {r.get('detail') or 'could not be verified'}" for r in broken),
        )
    if rc == 0:
        return _row("global", "ok", f"`{cmd}` completed")
    return _row("global", "failed", f"`{cmd}` exited {rc} — run it on its own to see the error")


# --------------------------------------------------------------------------- #
# Step 4 — marketplace bootstrap
# --------------------------------------------------------------------------- #
def _step_marketplace(*, workspace: Path, quiet: bool, clients: list[str] | None = None) -> dict:
    from cli.commands.refresh_marketplace import ensure_clone, refresh_marketplace

    if clients and DEFAULT_CLIENT not in clients:
        with _quiet_stdout(quiet):
            error = ensure_clone()
        if error:
            return _row("marketplace", "failed", error)
        return _row("marketplace", "ok", "marketplace clone ready; Claude Code's plugin settings left untouched")

    try:
        with _quiet_stdout(quiet):
            # Every parameter passed explicitly: a Typer callback invoked as a
            # plain function receives `OptionInfo` sentinels for anything
            # omitted (`target` normalizes one defensively — don't rely on it).
            # `refresh_marketplace` has no workspace parameter and
            # `target="project"` means "the current directory", so without this
            # chdir `--workspace X` bootstrapped the marketplace into the
            # caller's cwd instead — silently, since the command reports success
            # either way.
            with contextlib.chdir(workspace):
                refresh_marketplace(check=False, bootstrap=True, target="project")
        return _row("marketplace", "ok", "plugins cloned / up to date")
    except typer.Exit as exc:
        code = int(getattr(exc, "exit_code", 0) or 0)
        if code == 0:
            return _row("marketplace", "ok", "plugins cloned / up to date")
        return _row(
            "marketplace",
            "failed",
            f"`agnes refresh-marketplace --bootstrap` exited {code} — re-run it on its own to see the error.",
        )


# --------------------------------------------------------------------------- #
# Step 5 — diagnose
# --------------------------------------------------------------------------- #
def _step_diagnose(*, workspace: Path, quiet: bool) -> dict:
    rc, out = _run_cli(["diagnose", "--json"], cwd=workspace)
    try:
        overall = json.loads(out).get("overall")
    except ValueError:
        return _row("diagnose", "failed", f"`agnes diagnose` exited {rc} with unparseable output")
    if overall == "healthy":
        return _row("diagnose", "ok", "Overall: healthy")
    if overall == "degraded":
        return _row("diagnose", "warning", "Overall: degraded — run `agnes diagnose` for the failing checks")
    return _row("diagnose", "failed", f"Overall: {overall} — run `agnes diagnose` for the failing checks")


# --------------------------------------------------------------------------- #
# Step 6 — connectors (informational; never fatal)
# --------------------------------------------------------------------------- #


def _mark_onboarded(*, quiet: bool) -> None:
    """Flip the caller's ``users.onboarded`` after a clean onboard.

    ``/home`` renders the install walkthrough until this flag is set and
    only then shows the post-install "Try it out" panel, so a successful
    ``agnes onboard`` closes that loop itself (audit source ``agnes_init``).
    Best-effort and never fatal: the workspace is already installed, and a
    user can still press "Mark me as onboarded" on /home by hand.
    """
    from cli.client import api_post

    try:
        resp = api_post("/api/me/onboarded", json={"source": "agnes_init", "onboarded": True})
    except Exception as exc:  # network / server down — the install itself succeeded
        if not quiet:
            typer.echo(f"note: could not mark you onboarded on the server ({exc})", err=True)
        return
    if resp.status_code != 200 and not quiet:
        typer.echo(f"note: server did not accept the onboarded flag (HTTP {resp.status_code})", err=True)


def _fetch_connectors() -> list[dict] | None:
    """This instance's connector manifest, or ``None`` when it can't be read.

    ``None`` (not ``[]``) means "don't render the section at all" — an older
    server or a transient failure should not print an empty list that reads
    like "this instance offers nothing".
    """
    try:
        body = api_get_json("/api/connectors/manifest")
    except Exception:  # noqa: BLE001 — informational section, never fatal
        return None
    connectors = body.get("connectors")
    return connectors if isinstance(connectors, list) else None


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
_NEXT_BLOCK = (
    "NEXT: restart Claude Code from this directory so every plugin, MCP server "
    "and SessionStart hook installed above actually loads — type `/exit` (or "
    "close the session), then run `claude` again from here."
)


_FIRST_QUESTION = (
    "What data can I access through Agnes? Give me a brief overview and suggest three useful questions you can answer."
)


_CLIENT_LABEL = {"claude-code": "Claude Code", "codex": "Codex"}


def _open_workspace_command(workspace: Path, client: str = DEFAULT_CLIENT) -> str:
    path = str(workspace.resolve())
    binary = _client_command(_CLIENT_BINARY[client]) or _CLIENT_BINARY[client]
    if sys.platform == "win32":
        return f'cd "{path}"; {binary}'
    return f'cd "{path}" && {binary}'


def _codex_handoff(workspace: Path) -> str:
    return (
        f"Your Agnes workspace is installed at {workspace.resolve()}.\n"
        "NEXT: open it in a fresh Codex session to activate the workspace configuration:\n"
        "  1. restart Codex (quit any running session)\n"
        f"  2. paste into your terminal:  {_open_workspace_command(workspace, 'codex')}\n"
        "  3. run `/hooks` once in Codex and trust the two Agnes hooks — Codex runs a hook\n"
        "     only after you have reviewed it; `agnes global status` shows `awaiting_review` until then\n"
        f'First question to try: "{_FIRST_QUESTION}"'
    )


def _handoff_text(workspace: Path, overall: str, rows: list[dict], clients: list[str] | None = None) -> str:
    """What the person should do next — the ONE thing onboard prints last.

    A clean run gets the success handoff (open the workspace in a fresh
    session, with the exact command and a first question). A run where a
    required step failed must NOT read as success: it names the failed
    steps and how to recover. Optional steps (catalog smoke, marketplace,
    diagnose) are reported in the table but do not flip the verdict here —
    `overall` already encodes that distinction.
    """
    chosen = clients or [DEFAULT_CLIENT]
    if overall == "ok" and chosen == ["codex"]:
        return _codex_handoff(workspace)
    if overall == "ok":
        text = (
            f"Your Agnes workspace is installed at {workspace.resolve()}.\n"
            "NEXT: open it in a fresh Claude Code session to activate the workspace configuration:\n"
            "  1. type /exit in this Claude Code session (or close it)\n"
            f"  2. paste into your terminal:  {_open_workspace_command(workspace)}\n"
            "Claude Code may ask you to trust the folder and approve its integrations.\n"
            f'First question to try: "{_FIRST_QUESTION}"'
        )
        if "codex" in chosen:
            text += (
                "\nFor Codex: restart it, open the workspace with "
                f"`{_open_workspace_command(workspace, 'codex')}`, then run `/hooks` once "
                "and trust the two Agnes hooks."
            )
        return text
    failed = [r["step"] for r in rows if r.get("status") in ("failed", "warning")]
    what = ", ".join(failed) if failed else "a required step"
    return (
        f"Setup is incomplete: {what} did not finish cleanly — see the detail line(s) above.\n"
        "NEXT: fix the error and re-run `agnes onboard` from this directory. It converges: parts that are "
        "already configured are skipped, and a stored credential is reused (no new setup code needed)."
    )


def _emit_refusal(*, as_json: bool, workspace: Path, verdict: str, detail: str, lines: list[str], code: int) -> None:
    """Print a directory refusal (prose on stderr, or one JSON object) and exit.

    ``lines`` is the human form; its ``NEXT:`` line doubles as the JSON
    report's ``next`` field so both surfaces carry the same instruction.
    """
    start = next((i for i, line in enumerate(lines) if line.startswith("NEXT:")), len(lines) - 1)
    example = []
    for line in lines[start + 1 :]:
        if not line.startswith("  "):
            break
        example.append(line.strip())
    next_hint = " ".join([lines[start], *example])
    if as_json:
        typer.echo(
            json.dumps(
                {
                    "schema_version": SCHEMA_VERSION,
                    "workspace": str(workspace),
                    "dir_status": verdict,
                    "dir_detail": detail,
                    "overall": "refused",
                    "steps": [],
                    "connectors": [],
                    "next": next_hint,
                },
                indent=2,
            )
        )
    else:
        for line in lines:
            typer.echo(line, err=True)
    raise typer.Exit(code)


def _emit_init_failure(*, as_json: bool, workspace: Path, verdict: str, rows: list[dict]) -> None:
    """Print the "init failed" report — shared by a `_step_init` exception
    and a `_resolve_onboard_credential` rejection, both fatal for the same
    reason: nothing after them can work without a credential."""
    if as_json:
        typer.echo(
            json.dumps(
                {
                    "schema_version": SCHEMA_VERSION,
                    "workspace": str(workspace),
                    "dir_status": verdict,
                    "overall": "failed",
                    "steps": rows,
                    "connectors": [],
                    "next": "Fix the error above and re-run `agnes onboard`.",
                },
                indent=2,
            )
        )
    else:
        typer.echo(
            "NEXT: nothing after init can work without a workspace and a credential. "
            "Fix the error above and re-run `agnes onboard`.",
            err=True,
        )


def _render_summary(
    *,
    workspace: Path,
    verdict: str,
    auth: str,
    rows: list[dict],
    connectors: list[dict] | None,
    overall: str = "ok",
    clients: list[str] | None = None,
) -> None:
    typer.echo("")
    typer.echo(f"agnes onboard — summary ({workspace}, {verdict})")
    typer.echo(f"  Auth     : {auth}")
    for row in rows:
        typer.echo(f"  [{row['status']:18s}] {row['step']:14s} {row['detail']}")

    if connectors:
        typer.echo("")
        typer.echo("Available connectors on this instance:")
        for c in connectors:
            summary = c.get("short_summary", "")
            typer.echo(f"  {c.get('slug', ''):24s} {c.get('display_name', ''):24s} {summary}")
        # Deliberately NOT advertising a slash command here: none of the
        # Agnes-managed commands (`cli/lib/commands.py`) is a connector
        # launcher, and a seed template may or may not ship one. Both hints
        # below exist on every install.
        typer.echo('  Set one up: ask in the next Claude Code session (e.g. "set up Jira"),')
        typer.echo("  or read the steps yourself with: agnes tools show <slug>")

    # The tip goes BEFORE the handoff: the handoff (fresh session, or how to
    # repair a degraded setup) must stay the last thing the user reads.
    typer.echo("")
    typer.echo("Tip: enable tab completion with `agnes --install-completion` (restart your shell afterwards).")
    typer.echo("")
    typer.echo(_handoff_text(workspace, overall, rows, clients))


# --------------------------------------------------------------------------- #
# Command
# --------------------------------------------------------------------------- #
@onboard_app.callback(invoke_without_command=True)
def onboard(
    workspace_str: str | None = typer.Option(
        None,
        "--workspace",
        help="Target workspace directory (default: the current directory).",
    ),
    server_url: str | None = typer.Option(
        None,
        "--server-url",
        help="Agnes server URL. Falls back to AGNES_SERVER, then the saved config.",
    ),
    accept_dir: bool = typer.Option(
        False,
        "--accept-dir",
        help=(
            "Install into the target directory even though it holds unrelated "
            "content. Never overrides the home/system-directory refusal."
        ),
    ),
    setup_code: str | None = typer.Option(
        None,
        "--setup-code",
        help=(
            "Single-use setup code from the web app's 'set up Agnes' prompt "
            "(also read from AGNES_SETUP_CODE). Exchanged for a personal access "
            "token via POST /cli/auth/exchange before anything else runs, then "
            "persisted exactly like `agnes auth login` — no pre-existing "
            "~/.agnes/token bootstrap file required."
        ),
    ),
    no_browser: bool = typer.Option(
        False,
        "--no-browser",
        help=(
            "When no credential is available at all (no --setup-code, no "
            "bootstrap token, no saved token), print the sign-in URL instead "
            "of auto-opening a browser (headless hosts). Ignored otherwise."
        ),
    ),
    login_timeout: int = typer.Option(
        DEFAULT_LOGIN_TIMEOUT,
        "--login-timeout",
        min=MIN_LOGIN_TIMEOUT,
        max=MAX_LOGIN_TIMEOUT,
        help="Seconds to wait for the browser sign-in to finish (30 to 3600).",
    ),
    yes: bool = typer.Option(
        False,
        "--yes",
        help="Never prompt: take the default answer to every question. Implied by --json or a non-terminal stdin.",
    ),
    telemetry: bool = typer.Option(
        False,
        "--telemetry",
        help="After sign-in, run `agnes telemetry enable` for Claude Code and Codex (per-person token).",
    ),
    client: list[str] | None = typer.Option(
        None,
        "--client",
        help=(
            "Local client(s) to set up (repeatable): `claude-code` (default) and/or "
            "`codex`. Each selected client must be installed: on PATH, or for Codex on macOS also the one inside the ChatGPT app."
        ),
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the whole run report as a single JSON object on stdout.",
    ),
) -> None:
    """Install and verify this analyst workspace end to end. Safe to re-run."""
    from cli.chat_sandbox import SETUP_REASON, stop_in_chat_sandbox

    stop_in_chat_sandbox(
        "onboard",
        SETUP_REASON,
        json_report={"schema_version": SCHEMA_VERSION, "overall": "skipped", "steps": [], "connectors": []}
        if as_json
        else None,
    )
    # This command runs `agnes init` / `agnes update` internally, and the
    # latter holds the single-instance update lock. Without the guard the root
    # callback could spawn a background `agnes update` that takes the lock
    # first and makes our own convergence step a silent no-op.
    os.environ["AGNES_NO_UPDATE_CHECK"] = "1"

    setup_code = setup_code or os.environ.get("AGNES_SETUP_CODE", "").strip() or None

    workspace = Path(workspace_str).resolve() if workspace_str else Path.cwd().resolve()

    from src.clients import client_ids

    clients = list(dict.fromkeys(client or [DEFAULT_CLIENT]))
    unknown = [c for c in clients if c not in client_ids()]
    if unknown:
        typer.echo(f"Unknown client: {', '.join(unknown)} (known: {', '.join(client_ids())})", err=True)
        raise typer.Exit(2)

    # --- Step 0: directory gate (no filesystem writes, ever) ---------------
    verdict, dir_detail = classify_workspace_dir(workspace)
    if verdict == DIR_UNSAFE:
        _emit_refusal(
            as_json=as_json,
            workspace=workspace,
            verdict=verdict,
            detail=dir_detail,
            code=EXIT_UNSAFE_DIR,
            lines=[
                f"Refusing to install into {workspace} — it is {dir_detail}.",
                "Installing here would scatter .claude/, .agnes/, AGNES_WORKSPACE.md and "
                "marketplace clones into a home or system directory.",
                "NEXT: create a dedicated workspace folder, cd into it, and re-run "
                "`agnes onboard` from there — for example:",
                "  mkdir -p ~/agnes-workspace && cd ~/agnes-workspace",
            ],
        )
    if verdict == DIR_MISSING:
        _emit_refusal(
            as_json=as_json,
            workspace=workspace,
            verdict=verdict,
            detail=dir_detail,
            code=EXIT_MISSING_DIR,
            lines=[
                f"{workspace} does not exist.",
                "`agnes onboard` never creates a directory on your behalf.",
                (
                    "NEXT: create the folder yourself, then run the same `agnes onboard` command again, "
                    "with the options it had — to create it:"
                ),
                f"  mkdir -p {workspace}",
                "Nothing was created or changed.",
            ],
        )
    if verdict == DIR_UNRELATED and not accept_dir:
        _emit_refusal(
            as_json=as_json,
            workspace=workspace,
            verdict=verdict,
            detail=dir_detail,
            code=EXIT_UNRELATED_DIR,
            lines=[
                f"{workspace} already holds unrelated content: {dir_detail}",
                "An analyst workspace writes .claude/, .agnes/, CLAUDE.md and AGNES_WORKSPACE.md here.",
                "NEXT: pick one —",
                f"  1) install here anyway:  agnes onboard --accept-dir --workspace {workspace}",
                "  2) use another folder:   cd <empty-or-prepared-folder> && agnes onboard",
                "Nothing was created or changed.",
            ],
        )

    # --- Config: fail fast rather than invent a server --------------------
    resolved_server = _resolve_server_url(server_url)
    if not resolved_server:
        message = (
            "No Agnes server URL configured. Pass --server-url https://<your-host>, "
            "set AGNES_SERVER, or run this from a workspace that has already been initialized."
        )
        if as_json:
            typer.echo(
                json.dumps(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "workspace": str(workspace),
                        "dir_status": verdict,
                        "overall": "refused",
                        "steps": [],
                        "connectors": [],
                        "next": message,
                    },
                    indent=2,
                )
            )
        else:
            typer.echo(message, err=True)
        raise typer.Exit(EXIT_CONFIG)

    quiet = as_json
    if not quiet:
        typer.echo(f"agnes onboard — using {workspace} ({verdict})")

    rows: list[dict] = []

    # --- Step 0.5: credential resolution (fatal — same reason as init) -----
    # Runs BEFORE `_step_init`: a rejected --setup-code or a failed browser
    # pairing leaves nothing for `agnes init` to authenticate with, so this
    # is reported through the exact same "init failed" shape a `_step_init`
    # exception produces below — one failure contract, two sources.
    try:
        auth_source = _resolve_onboard_credential(
            setup_code=setup_code,
            server_url=resolved_server,
            quiet=quiet,
            no_browser=no_browser,
            login_timeout=login_timeout,
        )
    except CredentialRejected as exc:
        rows.append(_row("auth", "failed", str(exc)))
        if not as_json:
            typer.echo(f"  [failed] auth: {exc}", err=True)
        _emit_init_failure(as_json=as_json, workspace=workspace, verdict=verdict, rows=rows)
        raise typer.Exit(EXIT_INIT_FAILED) from exc
    except typer.Exit as exc:
        rows.append(_row("init", "failed", "no usable credential — see the message above"))
        _emit_init_failure(as_json=as_json, workspace=workspace, verdict=verdict, rows=rows)
        raise typer.Exit(int(getattr(exc, "exit_code", 0) or 0) or EXIT_INIT_FAILED) from exc

    if auth_source == AUTH_RELOGIN:
        rows.append(_row("auth", "ok", "stored token rejected by the server, signed in again"))

    # --- Step 1: init (the only other fatal step) ---------------------------
    try:
        rows.extend(_step_init(workspace, server_url=resolved_server, quiet=quiet, clients=clients, yes=yes or as_json))
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        rows.append(_row("init", "failed", detail))
        if not as_json:
            typer.echo(f"  [failed] init: {detail}", err=True)
        _emit_init_failure(as_json=as_json, workspace=workspace, verdict=verdict, rows=rows)
        raise typer.Exit(EXIT_INIT_FAILED) from exc

    # --- Steps 2-5: reported, never fatal ---------------------------------
    rows.extend(_step_relocate(resolved_server))
    required = False if telemetry else _telemetry_required(quiet=quiet)
    if telemetry or required:
        rows.extend(_step_telemetry(quiet=quiet, required=required))
    rows.append(_guarded("catalog", lambda: _step_catalog(quiet=quiet)))
    rows.append(_guarded("preflight", lambda: _step_preflight(clients)))
    if not _is_default_clients(clients):
        rows.append(_guarded("global", lambda: _step_global(clients=clients, workspace=workspace)))
    rows.append(_guarded("marketplace", lambda: _step_marketplace(workspace=workspace, quiet=quiet, clients=clients)))
    rows.append(_guarded("diagnose", lambda: _step_diagnose(workspace=workspace, quiet=quiet)))

    connectors = _fetch_connectors()
    overall = "degraded" if any(r["status"] in ("failed", "warning") for r in rows) else "ok"
    fatal = any(r["status"] == "error" for r in rows)
    if fatal:
        overall = "failed"
    if overall == "ok":
        _mark_onboarded(quiet=quiet)

    if as_json:
        typer.echo(
            json.dumps(
                {
                    "schema_version": SCHEMA_VERSION,
                    "workspace": str(workspace),
                    "dir_status": verdict,
                    "overall": overall,
                    "auth": auth_source,
                    "steps": rows,
                    "connectors": connectors or [],
                    "next": _handoff_text(workspace, overall, rows, clients),
                },
                indent=2,
            )
        )
        if fatal:
            raise typer.Exit(EXIT_INIT_FAILED)
        return

    _render_summary(
        workspace=workspace,
        verdict=verdict,
        auth=auth_source,
        rows=rows,
        connectors=connectors,
        overall=overall,
        clients=clients,
    )
    if fatal:
        raise typer.Exit(EXIT_INIT_FAILED)
