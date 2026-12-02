"""agnes — CLI tool for the Agnes AI harness.

Primary interface for AI agents. Install: uv tool install agnes-the-ai-analyst
"""

import json
import sys
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from typing import NoReturn

from cli.profile import InvalidProfileName, set_explicit_profile, strip_profile_argv

try:
    sys.argv, _explicit_profile = strip_profile_argv(sys.argv)
except InvalidProfileName as _invalid:
    sys.stderr.write(f"error: {_invalid.user_message}\n")
    sys.exit(2)
set_explicit_profile(_explicit_profile)


def _prefer_http_proxy_over_unusable_socks() -> None:
    import importlib.util
    import os

    if importlib.util.find_spec("socksio") is not None:
        return
    http_proxy_set = any(os.environ.get(name) for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"))
    if not http_proxy_set:
        return
    for name in ("ALL_PROXY", "all_proxy"):
        if os.environ.get(name, "").lower().startswith("socks"):
            del os.environ[name]


def _fast_path_allowed() -> bool:
    if sys.platform != "win32":
        return True
    try:
        from cli.lib.server_features import MCP_FAST_START_WINDOWS, cached_server_features

        return MCP_FAST_START_WINDOWS in cached_server_features()
    except Exception:  # noqa: BLE001
        return False


def _profile_ready() -> bool:
    from cli.profile import WorkspaceProfileMismatch, active_profile, profile_exists

    try:
        return profile_exists(active_profile())
    except (ValueError, OSError, WorkspaceProfileMismatch):
        return False


def _stdio_server_fast_path() -> bool:
    if sys.argv[1:] not in (["mcp"], ["mcp", "serve"]):
        return False
    import os

    if os.path.isfile(os.path.join(sys.prefix, "agnes-app-bundle.json")):
        return False
    if not _profile_ready():
        return False
    if os.path.basename(sys.argv[0]) not in ("agnes", "agnes.exe", "main.py", "__main__.py"):
        return False
    if not _fast_path_allowed():
        return False
    try:
        from cli.mcp.server import run
    except ImportError:
        return False
    _prefer_http_proxy_over_unusable_socks()
    run()
    return True


if _stdio_server_fast_path():
    sys.exit(0)

if sys.argv[1:] == ["hook", "open-items"]:
    from cli.lib.open_items import run_stop_hook

    run_stop_hook()
    sys.exit(0)

_prefer_http_proxy_over_unusable_socks()

import typer


def _force_utf8_stdio() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    try:
        sys.stdin.reconfigure(encoding="utf-8-sig")
    except (AttributeError, OSError):
        pass


if sys.platform == "win32":
    _force_utf8_stdio()

from cli.commands.admin import admin_app
from cli.commands.agent import agent_app
from cli.commands.agent import ask as ask_command
from cli.commands.artifact import artifact_app
from cli.commands.render import render_command
from cli.commands.workflow import workflow_app
from cli.commands import workflow_runs as _workflow_runs  # noqa: F401
from cli.commands import workflow_authority as _workflow_authority  # noqa: F401
from cli.commands.attachment import attachment_app
from cli.commands.auth import auth_app
from cli.commands.brain_score import brain_score_app
from cli.commands.catalog import catalog_app
from cli.commands.certification_request import certification_request_app
from cli.commands.report import report_app
from cli.commands.certified_query import certified_query_app
from cli.commands.changelog import changelog_app
from cli.commands.version import version_app
from cli.commands.chat import chat_app
from cli.commands.channel import channel_app
from cli.commands.collab import collab_app
from cli.commands.collections import collections_app
from cli.commands.computer import computer_app
from cli.commands.config import config_app
from cli.commands.connectors import connectors_app
from cli.commands.data_apps import data_apps_app
from cli.commands.decision import decision_app
from cli.commands.decision_request import decision_request_app
from cli.commands.metrics import metrics_app
from cli.commands.monitoring import monitoring_app
from cli.commands.describe import describe
from cli.commands.content_system import content_system_app
from cli.commands.design_system import design_system_app
from cli.commands.diagnose import diagnose_app
from cli.commands.disk_info import disk_info_app
from cli.commands.desktop import desktop_app
from cli.commands.capabilities import capabilities_app
from cli.commands.directory import directory_app
from cli.commands.docs import docs_app
from cli.commands.groups import groups_app
from cli.commands.help_records import help_records_app
from cli.commands.knowledge_repo import knowledge_repo_app
from cli.commands.memory_user import memory_app
from cli.commands.doctor import doctor_app
from cli.commands.explore import explore
from cli.commands.graph import graph_app
from cli.commands.hook import hook_app
from cli.commands.global_scope import global_app
from cli.commands.telemetry import telemetry_app
from cli.commands.glossary import glossary_app
from cli.commands.init import init_app
from cli.commands.issue import issue_app
from cli.commands.library import library_app
from cli.commands.restrict_session import restrict_session_app
from cli.commands.session_ratings import sessions_app
from cli.commands.mark_private import mark_private_app
from cli.commands.marketplace import marketplace_app
from cli.commands.mcp import mcp_app
from cli.commands.my_agent import my_agent_app
from cli.commands.my_stack import my_stack_app
from cli.commands.onboard import onboard_app
from cli.commands.open_items import open_items_app
from cli.commands.onboarded import onboarded_app
from cli.commands.personal_agent import personal_agent_app
from cli.commands.profile import profile_app
from cli.commands.pull import pull_app
from cli.commands.push import push_app
from cli.commands.push_devices import push_devices_app
from cli.commands.query import query_command
from cli.commands.refresh_marketplace import refresh_marketplace_app
from cli.commands.sample import sample
from cli.commands.schema import schema
from cli.commands.search import search
from cli.commands.self_upgrade import self_upgrade_app
from cli.commands.semantic_model import semantic_model_app
from cli.commands.setup import setup_app
from cli.commands.skills import skills_app
from cli.commands.snapshot import snapshot_app
from cli.commands.sources import sources_app
from cli.commands.stack import stack_app
from cli.commands.status import status_app
from cli.commands.statusline import statusline_app
from cli.commands.store import store_app
from cli.commands.update import update_app
from cli.commands.update_workspace import update_workspace_app
from cli.commands.notifications import notifications_app
from cli.commands.wallet import wallet_app
from cli.commands.watch import watch_command
from cli.edition import (
    HELP_NOTICE,
    is_app_edition,
    is_supported_in_app,
    refuse_in_app,
    render_missing_module,
    resolve_invocation,
    wants_json,
)


def _cli_version() -> str:
    """Return the installed CLI version from package metadata.

    Falls back to `"unknown"` when the package is not installed (e.g. running
    from a source checkout without `uv pip install -e .`). Deliberately does
    not read pyproject.toml at runtime — that file is not shipped with the
    wheel and the metadata lookup is the canonical source.
    """
    try:
        return _pkg_version("agnes-the-ai-analyst")
    except PackageNotFoundError:
        return "unknown"


def _profile_option_callback(value: str | None) -> str | None:
    if value is not None:
        try:
            set_explicit_profile(value)
        except InvalidProfileName as exc:
            typer.echo(f"error: {exc.user_message}", err=True)
            raise typer.Exit(2) from exc
    return value


_PROFILE_CREATING_COMMANDS = frozenset({"init", "onboard", "config", "setup"})
_PROFILE_CREATING_AUTH_COMMANDS = frozenset({"login", "import-token"})


def _creates_profile() -> bool:
    words = [arg for arg in _argv_without_profile() if not arg.startswith("-")]
    if not words:
        return False
    if words[0] == "auth":
        return len(words) > 1 and words[1] in _PROFILE_CREATING_AUTH_COMMANDS
    return words[0] in _PROFILE_CREATING_COMMANDS


def _require_profile_exists() -> None:
    from cli.profile import ProfileNotFound, WorkspaceProfileMismatch, active_profile, list_profiles, profile_exists

    try:
        name = active_profile()
        if profile_exists(name) or _creates_profile():
            return
        raise ProfileNotFound(name, list_profiles())
    except (InvalidProfileName, ProfileNotFound, WorkspaceProfileMismatch) as exc:
        typer.echo(f"error: {exc.user_message}", err=True)
        if exc.hint:
            typer.echo(exc.hint, err=True)
        raise typer.Exit(2) from exc


_PROFILE_PINNING_COMMANDS = frozenset({"init", "onboard"})


def _root_pins_profile():
    from cli.profile import active_profile, explicit_profile

    if explicit_profile() is not None or _first_command() not in _PROFILE_PINNING_COMMANDS:
        return lambda: None
    set_explicit_profile(active_profile())
    return lambda: set_explicit_profile(None)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"agnes {_cli_version()}")
        raise typer.Exit()


app = typer.Typer(
    name="agnes",
    help="Agnes — AI Harness CLI" + (f"\n\n{HELP_NOTICE}" if is_app_edition() else ""),
    no_args_is_help=True,
)


def _enforce_app_edition(ctx: typer.Context) -> None:
    if not is_app_edition():
        return
    argv = _argv_without_profile()
    if "--help" in argv:
        return
    path, command, rest = resolve_invocation(ctx.command, argv)
    if not is_supported_in_app(path):
        refuse_in_app(path, as_json=wants_json(command, rest))


@app.callback()
def _root(
    ctx: typer.Context,
    version: bool = typer.Option(
        None,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="Show the CLI version and exit.",
    ),
    profile: str | None = typer.Option(
        None,
        "--profile",
        help=(
            "CLI profile to run against (default: the workspace's; outside a workspace "
            "$AGNES_PROFILE, else 'default'). Accepted before or after the command."
        ),
        callback=_profile_option_callback,
        is_eager=True,
    ),
) -> None:
    """Root callback — carries the --version option and fires the auto-update check.

    Update check runs before subcommand dispatch but after the --version flag
    (which exits early). It's best-effort: any failure is swallowed so a bad
    network never blocks a working `agnes` command. Disable with
    `AGNES_NO_UPDATE_CHECK=1`.
    """
    _enforce_app_edition(ctx)
    _require_profile_exists()
    ctx.call_on_close(_root_pins_profile())
    _maybe_warn_outdated()
    _maybe_warn_token_expiry()


_MAINTENANCE_COMMANDS = frozenset(
    {
        "update",
        "self-upgrade",
        "self-update",
        "pull",
        "push",
        "refresh-marketplace",
        "init",
        # `agnes onboard` composes init / update / refresh-marketplace and
        # takes the same `update.lock`. Left off this list, an out-of-date CLI
        # would spawn the detached updater from `_root` first, that child would
        # take the lock, and onboard's own convergence step would silently
        # no-op on a held lock.
        "onboard",
        # `agnes global` converges the same artifacts `agnes update` does and
        # now holds the same `update.lock`. Left off this list, an out-of-date
        # CLI would spawn the detached updater from `_root` first, that child
        # would take the lock, and the command the user actually typed would
        # abort with "retry in a moment" — on the first run after a release,
        # every time (Devin on #1184).
        "global",
    }
)


_NO_PROBE_COMMANDS = frozenset({"statusline", "hook"})


def _argv_without_profile() -> list[str]:
    out: list[str] = []
    skip = False
    for arg in sys.argv[1:]:
        if skip:
            skip = False
            continue
        if arg == "--profile":
            skip = True
            continue
        if arg.startswith("--profile="):
            continue
        out.append(arg)
    return out


def _first_command() -> str | None:
    for arg in _argv_without_profile():
        if not arg.startswith("-"):
            return arg
    return None


def _is_maintenance_command() -> bool:
    """True if the current invocation IS an update-family command.

    The root callback fires BEFORE subcommand dispatch, so without this guard
    running `agnes update` (or the SessionStart hook that invokes it) would
    itself spawn ANOTHER `agnes update`. Inspect argv directly — parsing
    hasn't happened yet; the first non-flag token is the subcommand name."""
    first = _first_command()
    return first is not None and first in _MAINTENANCE_COMMANDS


def _spawn_background_update(latest: str) -> None:
    """Kick off a detached, non-interactive `agnes update --quiet` (no prompt).

    Fire-and-forget: the child holds `~/.config/agnes/update.lock` so
    concurrent spawns exit 0, and sets `AGNES_NO_UPDATE_CHECK=1` for itself
    and its children so nothing re-triggers detection. A per-version marker
    means we kick at most one update per distinct server version — the binary
    only becomes current next session, so `is_outdated()` stays true all
    session and, without this guard, every command would spawn. Cross-platform
    detach (POSIX `start_new_session`, Windows `DETACHED_PROCESS`). Best-effort;
    never raises."""
    import os
    import subprocess

    try:
        from cli.config import _config_dir

        marker = _config_dir() / "auto-update-attempt"
        try:
            if marker.exists() and marker.read_text(encoding="utf-8").strip() == latest:
                return  # already kicked an update for this version this cycle
        except OSError:
            pass

        env = {**os.environ, "AGNES_NO_UPDATE_CHECK": "1"}
        from cli.profile import active_profile

        argv = [sys.executable, "-m", "cli.main", "--profile", active_profile(), "update", "--quiet"]
        popen_kwargs: dict = dict(
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            close_fds=True,
        )
        if os.name == "nt":
            # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP — outlive the parent.
            popen_kwargs["creationflags"] = 0x00000008 | 0x00000200
        else:
            popen_kwargs["start_new_session"] = True
        subprocess.Popen(argv, **popen_kwargs)

        try:
            marker.write_text(latest, encoding="utf-8")
        except OSError:
            pass
    except Exception:
        pass  # best-effort: a spawn failure must never break the command


def _notice_outdated_once(info) -> None:
    if _command_is_quiet():
        return
    from cli.config import _config_dir
    from cli.update_check import format_outdated_notice

    marker = _config_dir() / "outdated-notice-shown"
    try:
        if marker.read_text(encoding="utf-8").strip() == info.latest:
            return
    except OSError:
        pass
    typer.echo(format_outdated_notice(info), err=True)
    try:
        marker.write_text(info.latest, encoding="utf-8")
    except OSError:
        pass


def _maybe_warn_outdated() -> None:
    """On CLI version drift, kick a detached background `agnes update` — no
    prompt, no blocking. Suppressed when `AGNES_NO_UPDATE_CHECK` is set (we're
    already inside an update tree) or when the current command is itself an
    update-family command (the root callback runs before dispatch). A single
    `update.lock` guarantees only one update actually runs. Never raises."""
    try:
        import os

        if (
            not os.environ.get("AGNES_NO_UPDATE_CHECK")
            and not _is_maintenance_command()
            and _first_command() not in _NO_PROBE_COMMANDS
        ):
            from cli.config import get_server_url
            from cli.update_check import check

            from cli.commands.self_upgrade import _is_editable_install
            from cli.profile import is_default

            info = check(get_server_url())
            if info and info.is_outdated() and info.latest and not _is_editable_install():
                if is_default():
                    _spawn_background_update(info.latest)
                else:
                    _notice_outdated_once(info)
    except Exception:
        pass  # best-effort: never fail a command on the probe
    _maybe_warn_upgrade_failures()


def _command_is_quiet() -> bool:
    """True if the current invocation passed --quiet (the SessionStart hook
    path). The root callback runs for every command, but the silent
    self-upgrade-failure warning must only surface on NON-quiet commands —
    so quiet hooks stay quiet. We inspect argv rather than the parsed
    options because the root callback fires before per-command parsing."""
    return "--quiet" in sys.argv[1:]


def _maybe_warn_upgrade_failures() -> None:
    """Surface repeated SILENT self-upgrade failures (#478).

    The SessionStart hook runs a detached `agnes update --quiet`, whose CLI
    step invokes the self-upgrade installer; its failures are invisible
    (fully detached, output suppressed). The installer records each outcome
    in `$AGNES_CONFIG_DIR/upgrade_status.json`; once N attempts in a row have
    failed, the NEXT non-quiet `agnes` command warns once.

    Skipped entirely:
    - under `--quiet` (keeps the SessionStart hook silent), and
    - while a self-upgrade subprocess is running (the recursion sentinel),
      so the smoke-test `agnes --version` never emits the warning.

    Best-effort: never raises."""
    try:
        import os

        if os.environ.get("AGNES_SELF_UPGRADE_IN_PROGRESS") == "1":
            return
        if _command_is_quiet():
            return
        from cli.upgrade_status import (
            format_failure_notice,
            mark_warned,
            should_warn,
        )

        if should_warn():
            typer.echo(format_failure_notice(), err=True)
            mark_warned()  # warn once per failure level — don't spam
    except Exception:
        pass  # best-effort: never fail a command on the status probe


def _maybe_warn_token_expiry() -> None:
    """Surface a proactive PAT-renewal nudge (#477).

    Reads the stored token's `exp` claim locally — no network call, no
    server round-trip — and prints a one-line stderr warning when it's
    inside the renewal window (`AGNES_TOKEN_RENEW_DAYS`, default 7 days;
    `0` disables). At most once per UTC calendar day via a marker file
    (see `cli/token_status.py`).

    Skipped under `--quiet` (the SessionStart `agnes update --quiet` hook
    path) — the same info is instead carried as a report line by
    `agnes update` itself (`cli/commands/update.py`'s "token" stage), so
    nothing is lost; it just never becomes an interactive stderr print
    inside a detached, output-suppressed hook.

    Best-effort: never raises."""
    try:
        if _command_is_quiet():
            return
        from cli.token_status import maybe_print_nudge

        maybe_print_nudge()
    except Exception:
        pass  # best-effort: never fail a command on the expiry probe


# Rich-help panels for `agnes --help`: grouping ~50 flat top-level
# commands into named sections. Typer/Click renders panels in the order
# their first command is registered, so the registration order below
# follows this list — reordering a registration reorders its panel.
# `tests/test_cli_help_panels.py` pins the allowed set and requires every
# non-hidden top-level command/group to carry one.
_PANEL_GETTING_STARTED = "Getting Started"
_PANEL_DATA_QUERIES = "Data & Queries"
_PANEL_SEMANTICS_KNOWLEDGE = "Semantics & Knowledge"
_PANEL_AGENTS_TOOLS = "Agents & Tools"
_PANEL_LIBRARY_STACK = "Library & Stack"
_PANEL_PUBLISHING_APPS = "Publishing & Apps"
_PANEL_WORKSPACE_INTERNALS = "Workspace Internals"
_PANEL_SUPPORT = "Support"
_PANEL_ADMIN = "Admin"

# Register subcommands

# --- Getting Started ---
app.add_typer(onboard_app, name="onboard", rich_help_panel=_PANEL_GETTING_STARTED)
app.add_typer(init_app, name="init", rich_help_panel=_PANEL_GETTING_STARTED)
app.add_typer(auth_app, name="auth", rich_help_panel=_PANEL_GETTING_STARTED)
# `agnes whoami` is the SAME callback as `agnes auth whoami` — one
# implementation, two names, exactly like self-upgrade / self-update above
# (spec §5.5: the desktop's bootstrap identity read is top-level, not nested
# under `auth`).
from cli.commands.auth import super_admins as _super_admins
from cli.commands.auth import whoami as _whoami

app.command("whoami", rich_help_panel=_PANEL_GETTING_STARTED)(_whoami)
app.command("super-admins", rich_help_panel=_PANEL_GETTING_STARTED)(_super_admins)
app.add_typer(status_app, name="status", rich_help_panel=_PANEL_GETTING_STARTED)
app.add_typer(notifications_app, name="notifications", rich_help_panel=_PANEL_GETTING_STARTED)
app.add_typer(push_devices_app, name="push-devices", rich_help_panel=_PANEL_GETTING_STARTED)
app.add_typer(update_app, name="update", rich_help_panel=_PANEL_GETTING_STARTED)
app.add_typer(changelog_app, name="changelog", rich_help_panel=_PANEL_GETTING_STARTED)
app.add_typer(version_app, name="version", rich_help_panel=_PANEL_GETTING_STARTED)
app.add_typer(self_upgrade_app, name="self-upgrade", rich_help_panel=_PANEL_GETTING_STARTED)
app.add_typer(desktop_app, name="desktop", rich_help_panel=_PANEL_GETTING_STARTED)
# Hidden verb alias: `agnes self-update` resolves to the SAME callback as
# `agnes self-upgrade` (issue #617 asked for `self-update`; `self-upgrade`
# stays canonical and is what the out-of-date banner recommends). Both
# point at the one `self_upgrade_app` Typer, so they are byte-for-byte the
# same implementation — idempotent, no divergence.
app.add_typer(self_upgrade_app, name="self-update", hidden=True)
app.add_typer(config_app, name="config", rich_help_panel=_PANEL_GETTING_STARTED)
app.add_typer(profile_app, name="profile", rich_help_panel=_PANEL_GETTING_STARTED)
app.add_typer(setup_app, name="setup", rich_help_panel=_PANEL_GETTING_STARTED)

# --- Data & Queries ---
app.add_typer(catalog_app, name="catalog", rich_help_panel=_PANEL_DATA_QUERIES)
app.add_typer(certified_query_app, name="certified-query", rich_help_panel=_PANEL_DATA_QUERIES)
app.add_typer(certification_request_app, name="certification-request", rich_help_panel=_PANEL_DATA_QUERIES)
app.add_typer(report_app, name="report", rich_help_panel=_PANEL_DATA_QUERIES)
app.command("schema", help="Show column metadata for a table", rich_help_panel=_PANEL_DATA_QUERIES)(schema)
app.command("describe", rich_help_panel=_PANEL_DATA_QUERIES)(describe)
# `agnes sample <table>` — shorthand for `agnes describe <table> -n 5`.
# CLAUDE.md and the agent-rails protocol have referenced `sample` for a
# while; AI analysts following docs literally now Just Work. Issue #254.
app.command("sample", rich_help_panel=_PANEL_DATA_QUERIES)(sample)
app.command("explore", help="Explore data tables", rich_help_panel=_PANEL_DATA_QUERIES)(explore)
app.command("query", rich_help_panel=_PANEL_DATA_QUERIES)(query_command)
app.command(
    "search",
    help="Unified search across documents, knowledge, and the catalog.",
    rich_help_panel=_PANEL_DATA_QUERIES,
)(search)
app.add_typer(snapshot_app, name="snapshot", rich_help_panel=_PANEL_DATA_QUERIES)
app.add_typer(disk_info_app, name="disk-info", rich_help_panel=_PANEL_DATA_QUERIES)
# `agnes watch` — poll for sync completion (issue #2535, polling re-scope
# of #412). Bare top-level command, same shape as `query`/`describe`/`sample`.
app.command("watch", rich_help_panel=_PANEL_DATA_QUERIES)(watch_command)
app.add_typer(pull_app, name="pull", rich_help_panel=_PANEL_DATA_QUERIES)
app.add_typer(sources_app, name="sources", rich_help_panel=_PANEL_DATA_QUERIES)

# --- Semantics & Knowledge ---
app.add_typer(semantic_model_app, name="semantic-model", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(glossary_app, name="glossary", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(collections_app, name="collections", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(graph_app, name="graph", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
# Retired `agnes facts …` verb — one release of grace. `hidden=True` keeps it
# out of `--help` so nothing teaches it, while muscle memory and any script
# written against the old name keep working. Remove with the 0166 view drop.
app.add_typer(graph_app, name="facts", hidden=True)
app.add_typer(docs_app, name="docs", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(directory_app, name="directory", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(help_records_app, name="help-records", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(capabilities_app, name="capabilities", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(memory_app, name="memory", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(brain_score_app, name="brain-score", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(knowledge_repo_app, name="knowledge-repo", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(groups_app, name="groups", rich_help_panel=_PANEL_LIBRARY_STACK)
app.add_typer(decision_app, name="decision", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(decision_request_app, name="decision-request", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(open_items_app, name="open-items", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(metrics_app, name="metrics", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(attachment_app, name="attachment", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)
app.add_typer(skills_app, name="skills", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)

# --- Agents & Tools ---
app.command("ask", rich_help_panel=_PANEL_AGENTS_TOOLS)(ask_command)
app.add_typer(chat_app, name="chat", rich_help_panel=_PANEL_AGENTS_TOOLS)
app.add_typer(my_agent_app, name="my-agent", rich_help_panel=_PANEL_AGENTS_TOOLS)
app.add_typer(channel_app, name="channel", rich_help_panel=_PANEL_AGENTS_TOOLS)
app.add_typer(collab_app, name="collab", rich_help_panel=_PANEL_AGENTS_TOOLS)
app.add_typer(agent_app, name="agent", rich_help_panel=_PANEL_AGENTS_TOOLS)
app.add_typer(monitoring_app, name="monitoring", rich_help_panel=_PANEL_AGENTS_TOOLS)
app.add_typer(wallet_app, name="wallet", rich_help_panel=_PANEL_AGENTS_TOOLS)
app.add_typer(computer_app, name="computer", rich_help_panel=_PANEL_AGENTS_TOOLS)
# Visible: `connect` / `disconnect` / `my-secret` are supported user commands
# (docs/api-reference.md), and the server itself prints `agnes mcp my-secret
# set <source-id>` as the remedy for a missing credential — hiding the group
# would hide that remedy. What #1707 Block 6 retired is only the SERVER
# invocation: bare `agnes mcp` (and the hidden `agnes mcp serve`) starts the
# stdio MCP server, which is now INTERNAL — the hosted chat sandbox spawns it
# per session (app/chat/runner.py) and `agnes global enable` wires it into
# Claude Code's user scope. Both keep working; only the advertising stops.
app.add_typer(mcp_app, name="mcp", rich_help_panel=_PANEL_AGENTS_TOOLS)
app.add_typer(hook_app, name="hook", hidden=True)
# `tools`, not `connectors`: "Connector" = data source (Keboola/BigQuery/…)
# throughout the docs, while these are optional MCP *tools* (Asana,
# Atlassian, …), a different concept.
app.add_typer(connectors_app, name="tools", rich_help_panel=_PANEL_AGENTS_TOOLS)

# --- Library & Stack ---
app.add_typer(library_app, name="library", rich_help_panel=_PANEL_LIBRARY_STACK)
app.add_typer(stack_app, name="stack", rich_help_panel=_PANEL_LIBRARY_STACK)
app.add_typer(marketplace_app, name="marketplace", rich_help_panel=_PANEL_LIBRARY_STACK)
app.add_typer(my_stack_app, name="my-stack", rich_help_panel=_PANEL_LIBRARY_STACK)
app.add_typer(store_app, name="store", rich_help_panel=_PANEL_LIBRARY_STACK)
app.add_typer(refresh_marketplace_app, name="refresh-marketplace", rich_help_panel=_PANEL_LIBRARY_STACK)
app.add_typer(global_app, name="global", rich_help_panel=_PANEL_LIBRARY_STACK)
app.add_typer(telemetry_app, name="telemetry", rich_help_panel=_PANEL_LIBRARY_STACK)

# --- Publishing & Apps ---
app.add_typer(artifact_app, name="artifact", rich_help_panel=_PANEL_PUBLISHING_APPS)
app.command("render", rich_help_panel=_PANEL_PUBLISHING_APPS)(render_command)
app.add_typer(workflow_app, name="workflow", rich_help_panel=_PANEL_AGENTS_TOOLS)
app.add_typer(personal_agent_app, name="personal-agent", rich_help_panel=_PANEL_PUBLISHING_APPS)
app.add_typer(design_system_app, name="design-system", rich_help_panel=_PANEL_PUBLISHING_APPS)
app.add_typer(content_system_app, name="content-system", rich_help_panel=_PANEL_PUBLISHING_APPS)
app.add_typer(data_apps_app, name="app", rich_help_panel=_PANEL_PUBLISHING_APPS)

# --- Workspace Internals ---
app.add_typer(push_app, name="push", rich_help_panel=_PANEL_WORKSPACE_INTERNALS)
app.add_typer(update_workspace_app, name="update-workspace", rich_help_panel=_PANEL_WORKSPACE_INTERNALS)
app.add_typer(mark_private_app, name="mark-private", rich_help_panel=_PANEL_WORKSPACE_INTERNALS)
app.add_typer(restrict_session_app, name="restrict-session", rich_help_panel=_PANEL_WORKSPACE_INTERNALS)
app.add_typer(sessions_app, name="sessions", rich_help_panel=_PANEL_WORKSPACE_INTERNALS)
app.add_typer(statusline_app, name="statusline", rich_help_panel=_PANEL_WORKSPACE_INTERNALS)
app.add_typer(onboarded_app, name="onboarded", rich_help_panel=_PANEL_WORKSPACE_INTERNALS)

# --- Support ---
app.add_typer(diagnose_app, name="diagnose", rich_help_panel=_PANEL_SUPPORT)
app.add_typer(doctor_app, name="doctor", rich_help_panel=_PANEL_SUPPORT)
app.add_typer(issue_app, name="issue", rich_help_panel=_PANEL_SUPPORT)

# --- Admin ---
app.add_typer(admin_app, name="admin", rich_help_panel=_PANEL_ADMIN)


def _report_transport_error(error) -> NoReturn:
    if "--json" in sys.argv[1:]:
        payload = {"error": "transport_error", "message": error.user_message}
        if error.hint:
            payload["hint"] = error.hint
        typer.echo(json.dumps(payload, indent=2))
    else:
        typer.echo(f"Error: {error.user_message}", err=True)
        if error.hint:
            typer.echo(error.hint, err=True)
    sys.exit(error.exit_code)


def main() -> None:
    """Wrap ``app()`` so AgnesTransportError (and other typed CLI errors)
    surface as a one-line message + exit, never as a Python traceback. The
    full traceback is already logged to ``~/.config/agnes/last-error.log``
    by the api_* helpers — operators read it from there for support
    forwarding. Anything that escapes this wrapper IS a CLI bug worth
    fixing — log + print "internal error" so the analyst doesn't see a
    Pythonist's traceback either.

    Pavel's #185 Phase 3B: previously a `httpx.ReadTimeout` from an
    `agnes query --remote` against a slow BQ view dumped a 30-frame
    traceback to the analyst's terminal. Now: one clean line + a hint,
    return code 1.
    """
    import httpx

    from cli.auth_errors import AuthError, emit
    from cli.client import (
        AgnesTransportError,
        RedirectHardStop,
        _log_traceback,
        translate_unhandled_transport_error,
    )
    from cli.profile import ProfileNotFound, WorkspaceProfileMismatch

    try:
        app()
    except AuthError as exc:
        # A command that does not (yet) special-case `isinstance(exc,
        # AuthError)` — anything outside `agnes auth`/`library`/`chat` — still
        # gets the shared typed rendering here rather than falling through to
        # the generic "internal CLI error" net below (task-9 review C-1): the
        # same message/exit code `emit` gives every migrated command.
        #
        # `emit()` always ends in `raise typer.Exit(...)` — the SAME contract
        # every migrated command relies on Click's own standalone-mode
        # invocation to convert into a clean process exit. This wrapper does
        # NOT run under that machinery (it calls `app()` directly inside its
        # own `try`), so a `typer.Exit` raised from INSIDE this `except`
        # block is not caught by the `except typer.Exit: raise` clause below
        # (that clause guards the `app()` call, not this one) and would
        # otherwise propagate out of `main()` as an uncaught exception —
        # printing the typed message and then a traceback, exactly the
        # "Pythonist's traceback" this wrapper's whole docstring promises
        # never to show (task-9 re-review New-1). Catch it here and finish
        # the process the same way every sibling handler in this function
        # does: `sys.exit(...)`.
        #
        # `--json` context: this wrapper has none from Click (it intercepts
        # BEFORE any subcommand's own `as_json` option is parsed), so it
        # reads the raw argv the process was invoked with — every `--json`
        # flag in this codebase is a bare boolean switch (never `--json=x`),
        # so a plain membership check is exact, not a heuristic.
        as_json = "--json" in sys.argv[1:]
        try:
            emit(exc, as_json=as_json)
        except typer.Exit as exit_exc:
            sys.exit(exit_exc.exit_code)
    except RedirectHardStop as exc:
        # A redirect the CLI will not follow. It used to print here-and-now
        # from inside the response hook and call `sys.exit(2)`; rendering it
        # at the top level instead is what lets a command opt into handling
        # it (`agnes diagnose`, `agnes update`'s `_run_step`). Both halves of
        # the old output are reproduced exactly — the lowercase `error: `
        # prefix and the exit code — so a command that has NOT opted in
        # behaves identically to before, which is the claim this rests on.
        #
        # Deliberately NOT forwarded to telemetry. The old form raised
        # `SystemExit`, which this wrapper explicitly never reports, so
        # capturing here would quietly open a new telemetry stream as a
        # side effect of a structural fix. That is a separate decision.
        typer.echo(f"error: {exc.user_message}", err=True)
        if exc.hint:
            typer.echo(exc.hint, err=True)
        sys.exit(exc.exit_code)
    except AgnesTransportError as exc:
        _report_transport_error(exc)
    except httpx.TransportError as exc:
        _report_transport_error(translate_unhandled_transport_error(exc))
    except (WorkspaceProfileMismatch, ProfileNotFound, InvalidProfileName) as exc:
        typer.echo(f"error: {exc.user_message}", err=True)
        if exc.hint:
            typer.echo(exc.hint, err=True)
        sys.exit(2)
    except typer.Exit:
        raise
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception as exc:  # last-resort net — escaped exceptions are bugs
        if isinstance(exc, (UnicodeDecodeError, UnicodeEncodeError)):
            from cli.lib.user_input import bad_argument_byte, bad_byte

            byte = bad_byte(exc) if isinstance(exc, UnicodeDecodeError) else bad_argument_byte(exc)
            if byte is not None:
                log = _log_traceback(exc, context="text that is not UTF-8")
                hint = (
                    "if you passed a file or piped input, save it as UTF-8 and try again"
                    if isinstance(exc, UnicodeDecodeError)
                    else "provide the input as UTF-8 and try again"
                )
                typer.echo(f"Error: text that is not UTF-8 ({byte}); {hint}. Details logged to {log}.", err=True)
                sys.exit(1)
        if isinstance(exc, ModuleNotFoundError):
            from typer.main import get_command

            argv = _argv_without_profile()
            path, command, rest = resolve_invocation(get_command(app), argv)
            if render_missing_module(exc, path, as_json=wants_json(command, rest)):
                _log_traceback(exc, context="omitted module needed in the app edition")
                sys.exit(1)
        log = _log_traceback(exc, context="unhandled at CLI top-level")
        typer.echo(
            f"Error: internal CLI error ({type(exc).__name__}). Full traceback logged to {log}.",
            err=True,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
