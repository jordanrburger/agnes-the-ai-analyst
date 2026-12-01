"""`agnes refresh-marketplace` — reconcile this workspace's plugins with
the user's current Agnes stack.

Three call paths share the same code:
  - `agnes refresh-marketplace --bootstrap` — first-time setup; clones the
    per-user marketplace bare repo, registers it with Claude Code, then
    falls through to fetch+reset+reconcile so plugins land installed.
  - `agnes refresh-marketplace` — manual re-sync after a known stack
    change. This is what the `/update-agnes-plugins` slash command runs
    inside Claude Code so the user sees install/update progress in the
    transcript.
  - `agnes refresh-marketplace --check` — drift detector used by
    `agnes update`. Lightweight: `git ls-remote origin HEAD` only (no
    fetch, no reset, no plugin install/update side effects), compares the
    remote HEAD SHA against the local `HEAD` SHA. On drift it emits a
    Claude Code hook JSON hint pointing at `/update-agnes-plugins` and
    exits `_EXIT_MARKETPLACE_DRIFT`. `agnes update` (the single SessionStart
    hook) calls this IN-PROCESS and maps that exit code to a full reconcile,
    so drift converges automatically; a manual `--check` just surfaces the
    hint and the non-zero exit. ls-remote is ~0.5-1 s vs ~8 s for fetch —
    matters because `agnes update` runs on every Claude Code session start.

Reconcile (default + --bootstrap paths) is version-aware (install
missing / update on version diff / skip on match). Server-side stack
composition lives in `src/marketplace_filter.py:resolve_user_marketplace`.
Plugin installs use `--scope project` so they land in the workspace the
caller invoked from.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import httpx
import typer

from cli.config import get_server_url, get_token
from cli.error_render import render_error
from cli.lib.client_launch import resolve_client
from cli.lib.marketplace import (
    clone_dir,
    configured_marketplace_host,
    configured_marketplace_origin,
    marketplace_name,
    undelivered_lines,
)
from cli.v2_client import V2ClientError, api_get_json

refresh_marketplace_app = typer.Typer(help="Reconcile the workspace plugins with the user's current Agnes stack.")


# Exit code emitted by `--check` when the remote marketplace has new content
# (drift) relative to the local clone. 0 = no drift / nothing to do, 1 = error.
# `agnes update` reads this to decide whether to run a full reconcile without
# re-implementing the ls-remote-vs-HEAD comparison. `agnes update` calls
# `--check` IN-PROCESS and maps this code to a reconcile — there is no longer a
# standalone SessionStart `--check` hook entry (the single SessionStart hook is
# `agnes update`). Nothing else depends on `--check` exiting 0 on drift.
_EXIT_MARKETPLACE_DRIFT = 20


# Per-invocation credential helper. `!<command>` runs the rest as a shell
# command. Reads the PAT from $AGNES_TOKEN — set in the subprocess env only,
# never on the command line — and emits the credential protocol's two
# key=value lines on stdout.
# Same username as the server-side twin. This copy only ever talks to Agnes's
# own marketplace endpoint, which ignores it, but keeping the two identical
# means neither can be "fixed" in isolation later (Devin Review on #1180).
_CREDENTIAL_HELPER = '!f() { printf "username=x-access-token\\npassword=%s\\n" "$AGNES_TOKEN"; }; f'


# `-c credential.helper=X` APPENDS to git's credential-helper chain — it
# does not replace helpers configured at system/global scope, and git
# consults the chain in config order (system -> global -> command line).
# On Windows the stock Git installer wires Git Credential Manager
# globally, so GCM ran FIRST — and when it has nothing stored for the
# marketplace host it pops an interactive GUI dialog instead of quietly
# yielding (GIT_TERMINAL_PROMPT=0 silences only git's own terminal
# prompt, not GCM's window). The leading EMPTY helper resets the chain,
# making the env-based helper above the only one consulted. Use these
# args on every network git call.
# Hang-guards for network git calls. Without GIT_TERMINAL_PROMPT=0, an auth
# failure (e.g. the clone's origin points at a previous instance whose host
# rejects this workspace's PAT) makes git fall back to an interactive
# credential prompt and wait forever — fatal inside SessionStart hooks and
# the agent-driven install flow, where no TTY ever answers. The timeouts
# bound network stalls (unreachable host, half-open connection) the prompt
# guard can't catch. The marketplace repo is a single small orphan commit,
# so these are generous.
_GIT_NETWORK_TIMEOUT_S = 120
_GIT_LS_REMOTE_TIMEOUT_S = 30
_CLAUDE_PLUGIN_LIST_TIMEOUT_S = 120


def _git_env(token: Optional[str] = None) -> dict[str, str]:
    """Environment for git subprocesses: never prompt, optional PAT."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if token is not None:
        env["AGNES_TOKEN"] = token
    return env


def _credential_args(origin: Optional[str] = None) -> list[str]:
    """``-c`` flags wiring the helper for the configured marketplace host only.

    An unscoped ``credential.helper`` hands the PAT to whatever host git ends up
    asking about — including a redirect target, since ``http.followRedirects``
    defaults on. Scoping keeps the workspace PAT from reaching a third party a
    misconfigured or hostile redirect points at.

    The scope comes from configuration (``configured_marketplace_origin``), not
    from the clone's actual ``origin``: a clone whose origin has drifted to a
    different host — the case ``_origin_host_mismatch`` warns about — must not
    receive this PAT. Reading config also keeps this off the subprocess path,
    which matters on the SessionStart hook.

    The generic empty reset comes FIRST: git APPENDS helpers, so without it an
    inherited system/global helper answers before ours.

    Falls back to the unscoped form when no origin is configured — losing auth
    entirely would break `agnes update` on the SessionStart path, which is worse
    than the exposure this narrows.

    Server-side twin: ``src.marketplace._credential_args``. Kept local rather
    than imported so this module stays free of an import-time dependency on the
    server package.
    """
    origin = origin or configured_marketplace_origin()
    if not origin:
        # The empty reset belongs here too — arguably most of all, since this
        # branch cannot scope the helper to a host. git APPENDS helpers, so
        # without the reset an inherited system/global helper (osxkeychain,
        # libsecret) answers first and its stale saved credential is what git
        # uses, instead of the workspace token (Devin Review on #1180).
        return ["-c", "credential.helper=", "-c", f"credential.helper={_CREDENTIAL_HELPER}"]
    return [
        "-c",
        "credential.helper=",
        "-c",
        f"credential.{origin}.helper={_CREDENTIAL_HELPER}",
    ]


# Promoted to `cli.lib.marketplace.configured_marketplace_host` so `agnes init`
# can derive the same host without importing a private symbol. Kept as a
# module-level alias for existing callers (e.g. `_origin_host_mismatch`) and
# tests that reference the private name.
_configured_marketplace_host = configured_marketplace_host


def _origin_url() -> Optional[str]:
    """The clone's `origin` remote URL as STORED, or None when unreadable.

    `config --get`, not `remote get-url`: the latter expands
    `url.<base>.insteadOf` rewrite rules, so on a host with a corporate-mirror
    rule it reports the mirror while the clone was made against the original.
    The mismatch guard would then see a host change that never happened and
    re-clone on every run. Sibling of the same fix in `src/marketplace.py`
    (Devin Review on #1180).
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(clone_dir()), "config", "--get", "remote.origin.url"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _origin_host_mismatch() -> Optional[tuple[str, str]]:
    """Detect a clone whose origin tracks a different host than configured.

    Returns ``(origin_host, expected_host)`` on a confident mismatch, else
    None. The clone dir is per-machine (`~/.agnes/marketplace`), not
    per-instance — a machine re-inited against a new server keeps the old
    clone, and every fetch would go to the previous instance's (possibly
    dead or PAT-rejecting) host. Skips the check when either side can't be
    determined: no configured host, unreadable origin, or a filesystem-path
    origin (no scheme/host — local test setups).
    """
    # Compared on `scheme://host[:port]`, the SAME key git's credential config
    # is scoped by (`credential.https://host.helper`) and the same value
    # `_credential_args` uses. Host-only comparison let a scheme flip through:
    # an origin still on `http://host` passes the guard, while the helper is
    # registered for `https://host`, so git asks about a scope that has no
    # helper and — with GIT_TERMINAL_PROMPT=0 — fails to auth instead of using
    # the workspace PAT. Judging the guard and the helper by one notion is what
    # keeps them from drifting (Devin Review on #1180).
    expected = configured_marketplace_origin()
    if not expected:
        return None
    origin = _origin_url()
    if not origin:
        return None
    parsed = urlparse(origin)
    if not parsed.scheme or not parsed.hostname:
        return None
    origin_scoped = f"{parsed.scheme}://{parsed.netloc.split('@', 1)[-1]}"
    if origin_scoped.lower() == expected.lower():
        return None
    return origin_scoped, expected


def _claude_base_cmd() -> Optional[list[str]]:
    exe = resolve_client("claude")
    return [exe] if exe else None


@refresh_marketplace_app.callback(invoke_without_command=True)
def refresh_marketplace(
    check: bool = typer.Option(
        False,
        "--check",
        help=(
            "Detect-only mode used by `agnes update` to decide whether to "
            "reconcile. Runs `git ls-remote origin HEAD` and compares the "
            "returned SHA with local HEAD. When they differ, emits a Claude "
            "Code hook JSON hint at `/update-agnes-plugins` and exits with the "
            "drift code. No `git fetch`, no `git reset`, no plugin "
            "install/update side effects. On drift, `agnes update` reconciles "
            "automatically; a manual `--check` just emits the hint and a "
            "non-zero exit."
        ),
    ),
    bootstrap: bool = typer.Option(
        False,
        "--bootstrap",
        help=(
            "If no marketplace clone exists yet, clone it and register the "
            "local path with Claude Code. Used by the install flow as a "
            "one-liner replacement for an inline `git clone` + chmod + "
            "`claude plugin marketplace add` sequence. Marketplace URL "
            "defaults to {server_host}/marketplace.git/; override via the "
            "AGNES_MARKETPLACE_URL env var when the marketplace lives on "
            "a different host than the API."
        ),
    ),
    target: str = typer.Option(
        "project",
        "--target",
        help=(
            "Claude Code install target for stack plugins: 'project' (this "
            "workspace — the default, unchanged) or 'user' (all repositories; "
            "used by `agnes global`). Not to be confused with --scope on read "
            "commands, which selects data locality."
        ),
    ),
):
    """Sync the marketplace clone, re-register with Claude, install/update plugins."""
    from cli.chat_sandbox import PLUGINS_REASON, stop_in_chat_sandbox

    stop_in_chat_sandbox("refresh-marketplace", PLUGINS_REASON)
    if not isinstance(target, str):
        # Direct in-process invocation (`agnes update`'s `_invoke` calls this
        # function without `target`) receives the typer.OptionInfo sentinel,
        # not the CLI default — normalize to the historical project target.
        target = "project"
    if target not in ("project", "user"):
        typer.echo("error: --target must be 'project' or 'user'.", err=True)
        raise typer.Exit(2)
    if check and bootstrap:
        typer.echo(
            "error: --check and --bootstrap are mutually exclusive.",
            err=True,
        )
        raise typer.Exit(2)

    clone_exists = (clone_dir() / ".git").is_dir()

    # Hook contexts hit the no-clone path on every workspace that didn't
    # bootstrap; silent exit keeps logs clean. Don't read the token here —
    # workspaces with the hook installed but no agnes token configured
    # (fresh CI checkout, etc.) must silent-noop, not surface auth_failed.
    if not clone_exists and not bootstrap:
        if not check:
            typer.echo(
                f"No marketplace clone at {clone_dir()} — nothing to refresh. "
                "Re-run setup with `agnes refresh-marketplace --bootstrap` "
                "(or re-run setup from the dashboard) to clone it."
            )
        raise typer.Exit(0)

    token = get_token()
    if not token:
        typer.echo(
            render_error(
                0,
                {
                    "detail": {
                        "kind": "auth_failed",
                        "hint": "No token. Run: agnes auth import-token",
                    }
                },
            ),
            err=True,
        )
        raise typer.Exit(1)

    if not clone_exists:
        if not _bootstrap_clone(token):
            raise typer.Exit(1)
    else:
        mismatch = _origin_host_mismatch()
        if mismatch is not None:
            origin_host, expected_host = mismatch
            if bootstrap:
                # Install flow is authoritative about which server this
                # workspace belongs to — replace the stale clone outright.
                typer.echo(
                    f"Marketplace clone at {clone_dir()} tracks {origin_host}, "
                    f"but this workspace's server is {expected_host} — re-cloning."
                )
                if not _bootstrap_clone(token):
                    raise typer.Exit(1)
            else:
                # Refresh/check paths are not allowed to guess: fetching from
                # the stale host would at best sync the wrong marketplace and
                # at worst hang on a dead endpoint. Fail fast with the repair
                # command instead.
                typer.echo(
                    f"error: marketplace clone at {clone_dir()} tracks {origin_host}, "
                    f"but the configured server is {expected_host}. Run "
                    "`agnes refresh-marketplace --bootstrap` to re-clone from "
                    "the current server.",
                    err=True,
                )
                raise typer.Exit(1)
        elif bootstrap:
            # Clone survived but Claude Code's registry may not list `agnes`
            # — fresh Claude Code install on the same box, manual
            # `claude plugin marketplace remove`, or an earlier interrupted
            # bootstrap that warn-and-continued past the add step. The
            # `--bootstrap` contract is "after this returns, plugins work";
            # ensure the registration is current before we fall through to
            # `claude plugin marketplace update agnes`, which would otherwise
            # fail with "Marketplace 'agnes' not found".
            if not _ensure_marketplace_registered():
                raise typer.Exit(1)

    # --check: lightweight detector. Don't fetch+reset, don't reconcile
    # plugins — that's the slash command's job. Just check whether the
    # remote has new content and tell the user if so. `git ls-remote`
    # fetches one line of text (the remote HEAD ref) instead of all
    # git objects — ~0.5–1 s vs ~8 s for `git fetch`.
    if check:
        remote_sha = _remote_head_sha(token)
        if remote_sha is None:
            raise typer.Exit(1)
        local_sha = _local_head_sha()
        if local_sha is not None and local_sha != remote_sha:
            _emit_check_hook_message()
            # Signal drift to the in-process caller (`agnes update`) via a
            # dedicated exit code; it maps the code to a full reconcile. A
            # manual `agnes refresh-marketplace --check` just surfaces it as a
            # non-zero exit.
            raise typer.Exit(_EXIT_MARKETPLACE_DRIFT)
        raise typer.Exit(0)

    events: dict[str, list[str]] = {"installed": [], "updated": [], "enabled": [], "removed": []}

    plugin_lock = contextlib.ExitStack()
    if target == "user":
        from cli.commands.global_scope import _user_scope_plugin_owner, user_plugins_lock
        from cli.profile import active_profile

        if not plugin_lock.enter_context(user_plugins_lock()):
            plugin_lock.close()
            typer.echo("another profile is converging user-scope plugins; the next run picks this up")
            raise typer.Exit(0)
        owner = _user_scope_plugin_owner()
        if owner is not None and owner != active_profile():
            plugin_lock.close()
            typer.echo(
                f"warn: user-scope plugins already come from profile '{owner}' — only one profile can own them; "
                f"run agnes --profile {owner} global disable first.",
                err=True,
            )
            raise typer.Exit(0)

    with plugin_lock:
        if not _git_fetch_and_reset(token):
            raise typer.Exit(1)

        if not profile_marketplace_ready():
            raise typer.Exit(0)

        installed_pre = _list_installed_agnes_plugins(target)

        _claude_marketplace_update()

        undelivered = _undelivered_subscriptions()
        _reconcile_with_manifest(events=events, installed_pre=installed_pre, target=target, undelivered=undelivered)
        if undelivered is None:
            typer.echo("warn: could not check for subscribed plugins that are not delivered.", err=True)
        elif undelivered:
            typer.echo(f"{len(undelivered)} subscribed plugin(s) not delivered:")
            for line in undelivered_lines(undelivered):
                typer.echo(line)

        if events["installed"] or events["updated"] or events["enabled"] or events["removed"]:
            typer.echo(
                "\nRun `/reload-plugins` in Claude Code to load the "
                "new/updated plugins into the running session — no restart needed."
            )
        if events.get("failed"):
            typer.echo(
                f"error: {len(events['failed'])} plugin change(s) failed: " + "; ".join(events["failed"]),
                err=True,
            )
            raise typer.Exit(1)


def ensure_clone() -> str | None:
    token = get_token()
    if not token:
        return "no Agnes token; run `agnes auth login`"
    if not (clone_dir() / ".git").is_dir() or _origin_host_mismatch() is not None:
        return None if _bootstrap_clone(token) else f"could not clone the marketplace into {clone_dir()}"
    return None if _git_fetch_and_reset(token) else f"could not refresh the marketplace clone at {clone_dir()}"


def _bootstrap_clone(token: str) -> bool:
    """Initial clone of the per-user marketplace bare repo into ~/.agnes/marketplace.

    Wrapping the destructive prep in the agnes binary lets the CLI's
    permission grant cover the cleanup (Python `shutil.rmtree` doesn't
    pattern-match the `rm -rf` shell pattern Claude Code's onboarding flow
    denies). Strips the PAT from the cloned origin URL so it doesn't sit
    in plaintext at `.git/config` (refreshes use the credential helper).
    Returns False on any failure.
    """
    # Marketplace URL resolution (issue #345 A):
    # 1. `AGNES_MARKETPLACE_URL` env var — explicit override for deployments
    #    that serve the marketplace from a different host than the API
    #    (reverse-proxy split, CDN-fronted marketplace, etc.). Must be a
    #    full base URL including scheme, ending at the `/marketplace.git/`
    #    path or its equivalent on the operator's deployment.
    # 2. Fallback to ``{scheme}://{server_host}/marketplace.git/`` derived
    #    from the workspace's bootstrapped server URL.
    marketplace_base = os.environ.get("AGNES_MARKETPLACE_URL", "").strip()
    if marketplace_base:
        parsed = urlparse(marketplace_base)
        if not parsed.scheme or not parsed.hostname:
            typer.echo(
                f"error: AGNES_MARKETPLACE_URL={marketplace_base!r} is not a full URL "
                "(expected scheme://host[:port]/marketplace.git/).",
                err=True,
            )
            return False
        # Normalize: ensure trailing slash so urljoin-style consumers don't drop the path.
        # F7: the token is supplied via the credential helper at clone time, so we
        # keep only the credential-free URL here — no PAT is ever embedded.
        clean_url = marketplace_base if marketplace_base.endswith("/") else marketplace_base + "/"
        scheme = parsed.scheme
    else:
        server_url = get_server_url()
        if not server_url:
            typer.echo("error: no server URL configured; run `agnes init` first.", err=True)
            return False

        parsed = urlparse(server_url)
        if not parsed.hostname:
            typer.echo(f"error: server URL has no hostname: {server_url!r}", err=True)
            return False
        server_host = parsed.hostname
        if parsed.port:
            server_host = f"{server_host}:{parsed.port}"
        scheme = parsed.scheme or "https"
        clean_url = f"{scheme}://{server_host}/marketplace.git/"

    # Stale dir without a `.git/` subdir means an interrupted prior install;
    # remove it so the fresh clone has somewhere to land.
    if clone_dir().exists():
        try:
            shutil.rmtree(clone_dir(), ignore_errors=False)
        except OSError as exc:
            typer.echo(f"error: could not remove stale {clone_dir()}: {exc}", err=True)
            return False

    clone_dir().parent.mkdir(parents=True, exist_ok=True)

    typer.echo(f"Cloning marketplace from {clean_url} into {clone_dir()}...")

    try:
        # Security audit F7: never place the PAT in the clone URL — it would be
        # readable via `ps` / `/proc/<pid>/cmdline` for the clone's lifetime and
        # transiently written to `.git/config`. Clone the credential-free URL and
        # feed the token through the same env-based credential helper the
        # fetch/ls-remote paths use, so it never touches argv.
        result = subprocess.run(
            [
                "git",
                *_credential_args(),
                "clone",
                clean_url,
                str(clone_dir()),
            ],
            env=_git_env(token),
            timeout=_GIT_NETWORK_TIMEOUT_S,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        typer.echo("error: `git` not found in PATH; cannot clone marketplace.", err=True)
        return False
    except subprocess.TimeoutExpired:
        typer.echo(
            f"error: `git clone` timed out after {_GIT_NETWORK_TIMEOUT_S}s — is {clean_url} reachable?",
            err=True,
        )
        return False
    if result.returncode != 0:
        if result.stderr:
            typer.echo(result.stderr.rstrip(), err=True)
        return False

    # origin is already the credential-free clean_url (F7 — the token was fed via
    # the credential helper, never embedded in the URL), so no `remote set-url`
    # PAT-stripping step is needed.

    # Best-effort chmod — no-op on Windows NTFS via Git Bash, tightens 700/600
    # on POSIX so other users on the box can't read `.git/config`.
    for path, mode in (
        (clone_dir(), 0o700),
        (clone_dir() / ".git", 0o700),
        (clone_dir() / ".git" / "config", 0o600),
    ):
        try:
            path.chmod(mode)
        except OSError:
            pass

    _chmod_clone_sh_files()

    if not _rename_marketplace_manifest(clone_dir(), marketplace_name()):
        typer.echo(f"error: marketplace manifest missing or unreadable in {clone_dir()}", err=True)
        return False

    if not _register_clone_with_claude(clone_dir()):
        return False

    typer.echo(f"Marketplace bootstrapped at {clone_dir()}.")
    return True


def _rename_marketplace_manifest(clone: Path, name: str) -> bool:
    if name == "agnes":
        return True
    path = clone / ".claude-plugin" / "marketplace.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    if data.get("name") == name:
        return True
    data["name"] = name
    from cli.profile import atomic_write_text

    try:
        atomic_write_text(path, json.dumps(data, indent=2) + "\n")
    except OSError:
        return False
    return True


def _register_clone_with_claude(clone_dir: Path) -> bool:
    """Call `claude plugin marketplace add <clone_dir>` and treat failures as fatal.

    Soft-passes when `claude` is not on PATH so workspaces without Claude
    Code installed (CI, sandbox) still complete the clone step. When
    `claude` IS available, a non-zero exit from `add` is fatal: continuing
    silently is the bug captured in David's 2026-05-10 init report — the
    subsequent `claude plugin marketplace update agnes` (and every plugin
    install) blew up with "Marketplace 'agnes' not found" because the add
    step had silently warned-and-continued. Returning False here lets the
    caller exit non-zero with the actual `add` stderr, which is the signal
    the operator needs to fix their machine state.
    """
    if not _rename_marketplace_manifest(clone_dir, marketplace_name()):
        typer.echo(
            f"error: marketplace manifest missing or unreadable in {clone_dir}; not registering it with Claude Code.",
            err=True,
        )
        return False
    base = _claude_base_cmd()
    if base is None:
        return True
    add = subprocess.run(
        [*base, "plugin", "marketplace", "add", str(clone_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if add.returncode != 0:
        typer.echo(
            f"error: `claude plugin marketplace add {clone_dir}` exited {add.returncode}.",
            err=True,
        )
        if add.stderr:
            typer.echo(add.stderr.rstrip(), err=True)
        return False
    if add.stdout:
        typer.echo(add.stdout.rstrip())
    return True


def _run_marketplace_list(base: list[str], *extra: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            [*base, "plugin", "marketplace", "list", *extra],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return None


_LIST_HEADER_RE = re.compile(r"^\s*(?:[❯*\-]\s*)?(\S+)\s*$")
_LIST_LOCAL_PATH_RE = re.compile(r"^\s*Source:\s*(?:Local path|Folder) \((.*)\)\s*$")


def _parse_marketplace_list_text(text: str) -> dict[str, str | None]:
    entries: dict[str, str | None] = {}
    current: str | None = None
    for line in text.splitlines():
        if line.lstrip().startswith("Source:"):
            match = _LIST_LOCAL_PATH_RE.match(line)
            if current is not None and match:
                entries[current] = match.group(1)
            continue
        header = _LIST_HEADER_RE.match(line)
        if header and not line.rstrip().endswith(":"):
            current = header.group(1)
            entries.setdefault(current, None)
    return entries


def _registered_marketplaces() -> dict[str, str | None] | None:
    base = _claude_base_cmd()
    if base is None:
        return None
    result = _run_marketplace_list(base, "--json")
    if result is not None and result.returncode == 0:
        try:
            payload = json.loads(result.stdout or "")
        except ValueError:
            payload = None
        if isinstance(payload, list):
            entries: dict[str, str | None] = {}
            for entry in payload:
                if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                    path = entry.get("path") or entry.get("installLocation")
                    entries[entry["name"]] = path if isinstance(path, str) else None
            return entries
    result = _run_marketplace_list(base)
    if result is None or result.returncode != 0:
        return None
    return _parse_marketplace_list_text(result.stdout or "")


def _claude_marketplace_is_registered() -> bool:
    """Return True iff Claude Code's registry lists exactly `marketplace_name()`.

    Reads `claude plugin marketplace list --json`, falling back to the text
    listing on a `claude` without it. False when `claude` is missing or both
    forms fail — callers then run the add path.
    """
    return marketplace_name() in (_registered_marketplaces() or {})


def _default_marketplace_hijacked() -> str | None:
    from cli.profile import agnes_home

    registered = _registered_marketplaces() or {}
    path = registered.get(marketplace_name())
    if not path:
        return None
    try:
        resolved = Path(path).expanduser().resolve()
        profiles_root = (agnes_home() / "profiles").resolve()
    except OSError:
        return None
    if resolved.is_relative_to(profiles_root):
        return f"listed at {path}, another profile's clone"
    return None


def _verify_profile_marketplace() -> str | None:
    from cli.profile import is_default

    if _claude_base_cmd() is None:
        return None
    if is_default():
        return _default_marketplace_hijacked()
    registered = _registered_marketplaces()
    if registered is None:
        return "`claude plugin marketplace list` gave no usable answer"
    name = marketplace_name()
    if name not in registered:
        return "not listed"
    path = registered[name]
    if not path:
        return "listed without a local path"
    try:
        same = Path(path).expanduser().resolve() == clone_dir().resolve()
    except OSError:
        same = False
    return None if same else f"listed at {path}"


def profile_marketplace_ready() -> bool:
    from cli.profile import active_profile, display

    reason = _verify_profile_marketplace()
    if reason is None:
        return True
    typer.echo(
        f"warn: Claude Code did not register marketplace '{marketplace_name()}' for {display(clone_dir())} "
        f"({display(reason)}) — plugin sync skipped for profile '{active_profile()}'; data commands "
        "(pull, push, query, MCP) are unaffected",
        err=True,
    )
    return False


def _ensure_marketplace_registered() -> bool:
    """Make sure Claude Code has the cloned marketplace registered.

    Used by the `--bootstrap` recovery path when clone_dir() already exists
    but the Claude Code marketplace registry doesn't list `agnes` (fresh
    Claude Code install on the same machine, manual `claude plugin
    marketplace remove agnes`, or any other state where the clone survived
    but the registration didn't). Idempotent — re-registering an already-
    registered marketplace short-circuits in `_claude_marketplace_is_registered`.

    Returns False only when registration was needed and failed; True when
    registration was already in place OR `claude` is not on PATH (the
    latter matches `_register_clone_with_claude`'s soft-pass behavior).
    """
    if _claude_base_cmd() is None:
        return True
    if _claude_marketplace_is_registered() and _verify_profile_marketplace() is None:
        return True
    typer.echo(
        f"Claude Code does not have `{marketplace_name()}` registered for this clone; "
        f"running `claude plugin marketplace add {clone_dir()}`..."
    )
    return _register_clone_with_claude(clone_dir())


def _git_fetch_only(token: str) -> bool:
    """Fetch from origin without resetting the working tree.

    Used by `--check` to learn whether the remote has new content without
    actually applying it. The bare repo on the server rebuilds as a fresh
    orphan commit on every content change, so FETCH_HEAD is always the
    full new tree — comparing local HEAD to FETCH_HEAD is sufficient to
    detect remote-side changes.
    """
    env = _git_env(token)
    fetch_cmd = [
        "git",
        *_credential_args(),
        "-C",
        str(clone_dir()),
        "fetch",
        "origin",
    ]
    try:
        fetch = subprocess.run(
            fetch_cmd,
            env=env,
            timeout=_GIT_NETWORK_TIMEOUT_S,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        typer.echo("error: `git` not found in PATH; cannot check marketplace.", err=True)
        return False
    except subprocess.TimeoutExpired:
        typer.echo(
            f"error: `git fetch` timed out after {_GIT_NETWORK_TIMEOUT_S}s — marketplace host unreachable?",
            err=True,
        )
        return False
    if fetch.returncode != 0:
        if fetch.stdout:
            typer.echo(fetch.stdout, err=True)
        if fetch.stderr:
            typer.echo(fetch.stderr, err=True)
        return False
    return True


def _remote_head_sha(token: str) -> Optional[str]:
    """Return the remote `HEAD` SHA via `git ls-remote`, or None on failure.

    `ls-remote` returns one line of text per ref (`<sha>\\tHEAD`); no git
    objects are transferred — orders of magnitude cheaper than a full
    `git fetch` for the SessionStart-hook detector path. Same PAT wiring
    as `_git_fetch_only`: token in env, never on argv. Surfaces stderr
    on failure so auth/network errors aren't swallowed silently — the
    `--check` caller turns failure into exit 1.
    """
    env = _git_env(token)
    cmd = [
        "git",
        *_credential_args(),
        "-C",
        str(clone_dir()),
        "ls-remote",
        "origin",
        "HEAD",
    ]
    try:
        result = subprocess.run(
            cmd,
            env=env,
            timeout=_GIT_LS_REMOTE_TIMEOUT_S,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        typer.echo("error: `git` not found in PATH; cannot check marketplace.", err=True)
        return None
    except subprocess.TimeoutExpired:
        typer.echo(
            f"error: `git ls-remote` timed out after {_GIT_LS_REMOTE_TIMEOUT_S}s — marketplace host unreachable?",
            err=True,
        )
        return None
    if result.returncode != 0:
        if result.stdout:
            typer.echo(result.stdout, err=True)
        if result.stderr:
            typer.echo(result.stderr, err=True)
        return None
    first_line = result.stdout.strip().splitlines()[:1]
    if not first_line:
        return None
    sha = first_line[0].split()[0].strip()
    return sha or None


def _local_head_sha() -> Optional[str]:
    """Return the local `HEAD` SHA, or None on any rev-parse failure.

    None means "can't determine local state" — the `--check` caller
    treats that as "stay silent" rather than emitting a misleading
    updates-available hint built on a missing left-hand side.
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(clone_dir()), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        return None
    if result.returncode != 0:
        return None
    sha = result.stdout.strip()
    return sha or None


def _chmod_clone_sh_files() -> None:
    """Add execute bit to every `.sh` under clone_dir().

    Git's checkout doesn't always preserve the file-mode bit (filemode=false
    repos, archive extractions, FUSE/NFS mounts with filemode detection
    disabled), and Claude Code's later `plugin install` copies the files
    into the workspace `.claude/hooks/` AS-IS, so hooks that lost the +x
    bit here would fire with Permission denied. Fixing at the source
    (marketplace clone) means every downstream plugin install gets
    executable hooks for free.

    Called from both `_bootstrap_clone` (after the initial `git clone`)
    and `_git_fetch_and_reset` (after every `git reset --hard FETCH_HEAD`
    on subsequent refreshes) so a version bump that touches a `.sh`
    can't silently strip the bit. Best-effort: no-op on Windows NTFS,
    swallows per-file errors.
    """
    for sh in clone_dir().rglob("*.sh"):
        try:
            sh.chmod(sh.stat().st_mode | 0o111)
        except OSError:
            pass


def _git_fetch_and_reset(token: str) -> bool:
    """Fetch from origin then hard-reset to FETCH_HEAD.

    Not `pull --ff-only`: the marketplace bare repo on the server rebuilds
    as a fresh orphan commit on every content change, so two snapshots
    have unrelated histories and fast-forward is impossible.

    After a successful reset, re-applies the `.sh` execute bit across the
    clone — `git reset --hard` overwrites working-tree files according to
    the repo's `core.filemode` setting, and on systems where that is
    `false` the bit gets stripped silently.
    """
    if not _git_fetch_only(token):
        return False

    reset = subprocess.run(
        ["git", "-C", str(clone_dir()), "reset", "--hard", "FETCH_HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if reset.returncode != 0:
        if reset.stdout:
            typer.echo(reset.stdout, err=True)
        if reset.stderr:
            typer.echo(reset.stderr, err=True)
        return False

    _chmod_clone_sh_files()

    if not _rename_marketplace_manifest(clone_dir(), marketplace_name()):
        typer.echo(
            f"warn: marketplace manifest missing or unreadable in {clone_dir()}; could not name it "
            f"'{marketplace_name()}'.",
            err=True,
        )
        return False

    if reset.stdout:
        typer.echo(reset.stdout.rstrip())
    return True


def _claude_marketplace_update() -> None:
    """Tell Claude Code to re-read the marketplace clone. Soft-fail if `claude` is missing."""
    base = _claude_base_cmd()
    if base is None:
        typer.echo(
            "warn: `claude` not in PATH — git fetch succeeded, but Claude Code "
            "won't see the changes until the next session start.",
            err=True,
        )
        return
    result = subprocess.run(
        [*base, "plugin", "marketplace", "update", marketplace_name()],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        typer.echo(
            f"warn: `claude plugin marketplace update {marketplace_name()}` exited {result.returncode}.",
            err=True,
        )
        if result.stderr:
            typer.echo(result.stderr.rstrip(), err=True)
        return
    if result.stdout:
        typer.echo(result.stdout.rstrip())


def _undelivered_subscriptions() -> Optional[list[dict]]:
    try:
        return api_get_json("/api/my-stack", timeout=5).get("undelivered") or []
    except Exception:
        return None


def _reconcile_with_manifest(
    *,
    events: dict[str, list[str]],
    installed_pre: Optional[dict[str, str]] = None,
    target: str = "project",
    undelivered: Optional[list[dict]] = None,
) -> None:
    """Make installed plugins match the served manifest.

    Missing → `claude plugin install <name>@agnes --scope <target>`.
    Version differs → `claude plugin update <name>@agnes --scope <target>`.
    Installed but absent from the manifest → `claude plugin uninstall`.
    Match → skip.

    ``target`` selects the Claude Code install scope: ``"project"`` (the
    workspace flow, default — unchanged) or ``"user"`` (all repositories;
    used by `agnes global`). In ``user`` mode the cwd-based
    ``enabledPlugins`` writer is skipped entirely — `claude plugin install
    --scope user` records enablement itself (verified live, spec §7.1), and
    running from an arbitrary cwd must never write into that directory
    (spec §8 foreign-repo guard).

    `installed_pre` is the snapshot taken before `claude plugin marketplace
    update` ran; we diff against it (not a fresh read) so version bumps
    Claude silently auto-applied are still detected. Bootstrap path passes
    None and we read live — there's no pre-state to preserve.

    Uninstall guardrails: the prune only ever considers plugins installed
    FROM the Agnes marketplace in THIS workspace (`installed` is already
    `@agnes`-and-projectPath-filtered), and only runs when the manifest was
    read successfully AND is non-empty — a transient empty/unreadable
    manifest still cannot wipe the user's stack (both cases early-return
    above). Accepted limitation: a user who unsubscribes their LAST plugin
    ends with an empty manifest, which is indistinguishable from the
    transient failure, so that final plugin is not auto-pruned —
    `claude plugin uninstall` by hand covers it.
    """
    base = _claude_base_cmd()
    if base is None:
        return

    manifest = _read_marketplace_plugin_versions()
    if manifest is None:
        typer.echo("warn: could not read marketplace.json from the clone; skipping reconcile.", err=True)
        return
    if not manifest:
        return

    installed = installed_pre if installed_pre is not None else _list_installed_agnes_plugins(target)
    if installed is None:
        typer.echo("warn: could not enumerate installed plugins; skipping reconcile.", err=True)
        return

    to_install: list[str] = []
    to_update: list[str] = []
    for name, manifest_version in sorted(manifest.items()):
        installed_version = installed.get(name)
        if installed_version is None:
            to_install.append(name)
        elif installed_version != manifest_version:
            to_update.append(name)
    # Stack-as-source-of-truth prune: an @agnes plugin installed in this
    # workspace that the (successfully read, non-empty) manifest no longer
    # serves left the user's stack — unsubscribed, or its grant was revoked.
    # Without this it stays installed+enabled forever (the historical drift:
    # workspaces carrying plugins their server stack dropped months ago).
    to_remove = sorted(set(installed) - set(manifest))

    if to_install:
        typer.echo(f"Installing {len(to_install)} new plugin(s): " + ", ".join(to_install))
    if to_update:
        typer.echo(f"Updating {len(to_update)} plugin(s) to latest version: " + ", ".join(to_update))
    if to_remove:
        typer.echo(f"Removing {len(to_remove)} plugin(s) no longer in your stack: " + ", ".join(to_remove))

    drop_hints: dict[str, str] | None = None
    for name in to_install:
        plugin_ref = f"{name}@{marketplace_name()}"
        result = subprocess.run(
            [*base, "plugin", "install", plugin_ref, "--scope", target],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if result.returncode != 0:
            typer.echo(
                f"warn: `claude plugin install {plugin_ref} --scope {target}` exited {result.returncode}.",
                err=True,
            )
            if result.stderr:
                typer.echo(result.stderr.rstrip(), err=True)
            drop_hints = _echo_drop_hint(name, drop_hints)
            _record_plugin_failure(events, name, "install", result)
            continue
        events["installed"].append(name)
        if result.stdout:
            typer.echo(result.stdout.rstrip())

    for name in to_update:
        plugin_ref = f"{name}@{marketplace_name()}"
        result = subprocess.run(
            [*base, "plugin", "update", plugin_ref, "--scope", target],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if result.returncode != 0:
            typer.echo(
                f"warn: `claude plugin update {plugin_ref} --scope {target}` exited {result.returncode}.",
                err=True,
            )
            if result.stderr:
                typer.echo(result.stderr.rstrip(), err=True)
            drop_hints = _echo_drop_hint(name, drop_hints)
            _record_plugin_failure(events, name, "update", result)
            continue
        events["updated"].append(name)
        if result.stdout:
            typer.echo(result.stdout.rstrip())

    for name in to_remove:
        plugin_ref = f"{name}@{marketplace_name()}"
        result = subprocess.run(
            [*base, "plugin", "uninstall", plugin_ref, "--scope", target],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if result.returncode != 0:
            typer.echo(
                f"warn: `claude plugin uninstall {plugin_ref}` exited {result.returncode}.",
                err=True,
            )
            if result.stderr:
                typer.echo(result.stderr.rstrip(), err=True)
            _record_plugin_failure(events, name, "uninstall", result)
            continue
        events["removed"].append(name)
        if result.stdout:
            typer.echo(result.stdout.rstrip())

    # Whether anything was installed or updated above, the workspace
    # settings.json must end up with `enabledPlugins["<name>@agnes"]: true`
    # for every plugin in the stack — `claude plugin install` does not do
    # this on its own, and a fresh refresh on a workspace where the user
    # manually `claude plugin disable`-d a stack plugin must re-enable it.
    # Symmetrically, stale `@agnes` entries whose plugin left the manifest
    # are dropped so a pruned (or out-of-band-uninstalled) plugin doesn't
    # linger enabled in settings.json.
    # user-target: `claude plugin install --scope user` records enablement
    # itself (verified live, spec §7.1); the cwd-based writer MUST NOT run
    # here — §8 foreign-repo guard.
    if target == "project":
        _enable_plugins_in_workspace_settings(manifest, events=events)

    # `settings_pruned` counts too: an out-of-band uninstall leaves a stale
    # enabledPlugins key that the cleanup above just dropped — announcing
    # "up to date" right after "Dropped N stale entries" would misreport a
    # run that changed settings.json (Devin Review on #1105).
    if (
        not to_install
        and not to_update
        and not to_remove
        and not events["enabled"]
        and not events.get("settings_pruned")
    ):
        if undelivered:
            typer.echo(f"{len(manifest)} delivered Agnes-stack plugin(s) up to date.")
        else:
            typer.echo(f"All {len(manifest)} Agnes-stack plugin(s) up to date.")


_STORE_BUNDLE_NAME = "flea"


def _stack_drop_hints() -> dict[str, str]:
    try:
        body = api_get_json("/api/my-stack", timeout=5)
    except (V2ClientError, httpx.HTTPError, ValueError):
        return {}
    if not isinstance(body, dict):
        return {}
    hints: dict[str, str] = {}
    bundled: list[str] = []
    for source, name_field in (("curated", "manifest_name"), ("store", "invocation_name")):
        for item in body.get(source) or []:
            if not isinstance(item, dict) or not item.get(name_field):
                continue
            name = item[name_field]
            if item.get("is_required"):
                hints[name] = f"{name} is required for you, so only an admin can take it out of your stack."
                continue
            item_id = (
                f"{item.get('marketplace_id')}/{item.get('plugin_name')}"
                if source == "curated"
                else str(item.get("entity_id"))
            )
            hints[name] = f"To drop {name} from your stack: agnes marketplace remove {item_id}"
            if source == "store" and item.get("type") in ("skill", "agent"):
                bundled.append(f"{name}: agnes marketplace remove {item_id}")
    if bundled:
        hints[_STORE_BUNDLE_NAME] = (
            f"{_STORE_BUNDLE_NAME} combines your Store skills and agents. To drop one from your stack: "
            + "; ".join(bundled)
        )
    return hints


def _echo_drop_hint(name: str, hints: dict[str, str] | None) -> dict[str, str]:
    if hints is None:
        hints = _stack_drop_hints()
    fallback = (
        f"To drop {name} from your stack: find its id with `agnes marketplace search`, "
        "then run `agnes marketplace remove <id>`."
    )
    typer.echo(hints.get(name, fallback), err=True)
    return hints


def _record_plugin_failure(
    events: dict[str, list[str]], name: str, action: str, result: subprocess.CompletedProcess
) -> None:
    from cli.commands.global_scope import _claude_failure

    events.setdefault("failed", []).append(f"{name}: {action} {_claude_failure(result)}")


def _emit_check_hook_message() -> None:
    """Emit Claude Code hook JSON pointing the user at `/update-agnes-plugins`.

    `systemMessage` is a transient toast; `additionalContext` is wrapped in
    a system reminder Claude reads at session start, so the model can
    proactively mention the available update if the user's first ask is
    plugin-related. The hook itself does NOT install anything — running
    the slash command is the user's choice.
    """
    summary = "Agnes marketplace has updates available. Run /update-agnes-plugins to install them."
    payload = {
        "systemMessage": summary,
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": summary,
        },
    }
    typer.echo(json.dumps(payload))


def _read_marketplace_plugin_versions() -> Optional[dict[str, str]]:
    """Map `plugin name → version` from the local marketplace.json.

    None on missing/unreadable/malformed manifest. Empty dict means a
    valid manifest with no plugins (RBAC-empty, no /store installs).
    """
    manifest_path = clone_dir() / ".claude-plugin" / "marketplace.json"
    try:
        raw = manifest_path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    plugins = payload.get("plugins")
    if not isinstance(plugins, list):
        return None
    versions: dict[str, str] = {}
    for entry in plugins:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        version = entry.get("version")
        if isinstance(name, str) and name and isinstance(version, str) and version:
            versions[name] = version
    return versions


def _list_installed_agnes_plugins(target: str = "project") -> Optional[dict[str, str]]:
    """Map `plugin name → installed version` for agnes plugins in ``target``.

    ``project``: filters `claude plugin list --json` by `id` ending in
    `@agnes` AND `projectPath == cwd` so plugins from sibling workspaces
    don't get counted. ``user``: filters by the per-entry `scope` field
    (`"user"`); older `claude` CLIs emit no `scope` key, where user-scope
    rows are the ones with a null/absent `projectPath` (spec §7.1 defensive
    filter). None on any structured-answer failure.
    """
    base = _claude_base_cmd()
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
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, list):
        return None

    cwd = Path.cwd().resolve()
    suffix = f"@{marketplace_name()}"
    versions: dict[str, str] = {}
    for entry in payload:
        if not isinstance(entry, dict):
            return None
        plugin_id = entry.get("id", "")
        if not isinstance(plugin_id, str) or not plugin_id.endswith(suffix):
            continue
        if target == "user":
            scope = entry.get("scope")
            project_path = entry.get("projectPath")
            if scope is not None:
                if scope != "user":
                    continue
            elif project_path not in (None, ""):
                # Older CLIs: no `scope` field — user rows have null projectPath.
                continue
        else:
            project_path = entry.get("projectPath")
            if not isinstance(project_path, str):
                continue
            try:
                if Path(project_path).resolve() != cwd:
                    continue
            except OSError:
                continue
        version = entry.get("version")
        if not isinstance(version, str) or not version:
            continue
        name = plugin_id[: -len(suffix)]
        if name:
            versions[name] = version
    return versions


def run_user_scope_reconcile(*, quiet: bool = False) -> dict[str, list[str]]:
    """Reconcile the USER scope against the existing clone's manifest.

    No git fetch / marketplace update here — clone freshness rides the
    workspace marketplace step (`agnes update`) or `--bootstrap`. Safe to
    call from any cwd: the user target performs no cwd writes (spec §7.1).
    """
    import contextlib
    import io

    if not profile_marketplace_ready():
        return {}
    events: dict[str, list[str]] = {"installed": [], "updated": [], "enabled": [], "removed": []}
    sink = contextlib.redirect_stdout(io.StringIO()) if quiet else contextlib.nullcontext()
    with sink:
        _reconcile_with_manifest(events=events, target="user")
    return events


def _enable_plugins_in_workspace_settings(
    manifest: dict[str, str],
    *,
    events: dict[str, list[str]],
) -> None:
    """Ensure workspace `.claude/settings.json` has `enabledPlugins` entries
    for every plugin in the user's stack manifest.

    `claude plugin install --scope project` only writes the global plugin
    registry (`~/.claude/plugins/installed_plugins.json`); it does NOT add
    the plugin to the workspace `enabledPlugins` map, so Claude Code treats
    every stack plugin as disabled until something explicitly enables it.
    This helper closes that gap: after install/update, we write
    `"<name>@agnes": true` for each manifest entry directly into the
    workspace settings.

    Stack-as-source-of-truth: a locally `claude plugin disable`-d plugin
    that still appears in the user's stack gets re-enabled. To permanently
    exclude a plugin, remove it from the stack (`agnes marketplace remove`)
    rather than relying on local disable, which is ephemeral between
    refreshes.

    Runs unconditionally — `refresh-marketplace` is a runtime command, so
    the Initial Workspace Template sentinel (`override: true`) does not
    apply here. The sentinel governs init-time skip only; runtime CLI
    keeps workspaces in sync with the user's current stack regardless of
    how the workspace was originally seeded.

    Idempotent: writes only when at least one plugin actually changed
    state (missing/false → true). No write when everything is already
    enabled, so this is safe to call on every refresh without churning
    mtime or polluting git diffs in workspace repos.
    """
    workspace = Path.cwd()
    settings_path = workspace / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)

    if settings_path.exists():
        try:
            cfg = json.loads(settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            typer.echo(
                f"warn: {settings_path} is not valid JSON; skipping plugin enable.",
                err=True,
            )
            return
        if not isinstance(cfg, dict):
            typer.echo(
                f"warn: {settings_path} top-level is not an object; skipping plugin enable.",
                err=True,
            )
            return
    else:
        cfg = {}

    enabled = cfg.setdefault("enabledPlugins", {})
    if not isinstance(enabled, dict):
        typer.echo(
            f"warn: {settings_path} `enabledPlugins` is not an object; skipping plugin enable.",
            err=True,
        )
        return

    newly_enabled: list[str] = []
    for name in manifest:
        key = f"{name}@{marketplace_name()}"
        if enabled.get(key) is not True:
            enabled[key] = True
            newly_enabled.append(name)

    # Symmetric cleanup: drop `@agnes` entries whose plugin is no longer in
    # the manifest (pruned above, or uninstalled out-of-band) so settings
    # don't accumulate enabled-but-gone plugins. Entries from OTHER
    # marketplaces (e.g. `superpowers@claude-plugins-official`) are never
    # touched — only the Agnes marketplace suffix is ours to manage.
    suffix = f"@{marketplace_name()}"
    manifest_keys = {f"{name}{suffix}" for name in manifest}
    stale = sorted(k[: -len(suffix)] for k in list(enabled) if k.endswith(suffix) and k not in manifest_keys)
    for name in stale:
        del enabled[f"{name}{suffix}"]

    if not newly_enabled and not stale:
        return

    settings_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    if newly_enabled:
        events["enabled"].extend(sorted(newly_enabled))
        typer.echo(f"Enabled {len(newly_enabled)} plugin(s) in workspace settings: " + ", ".join(sorted(newly_enabled)))
    if stale:
        # setdefault: pre-existing callers build `events` without this key
        # (refresh_marketplace's own dict literal included) — don't KeyError
        # on them, but DO give machine-readable consumers (`agnes update`'s
        # run report) the pruned names instead of only a stdout line.
        events.setdefault("settings_pruned", []).extend(stale)
        typer.echo(
            f"Dropped {len(stale)} stale plugin entr{'y' if len(stale) == 1 else 'ies'} "
            "from workspace settings: " + ", ".join(stale)
        )
