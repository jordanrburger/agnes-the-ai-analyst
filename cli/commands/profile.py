from __future__ import annotations

import json
from pathlib import Path

import typer

from cli.profile import (
    ProfileNotFound,
    active_profile,
    display,
    list_profiles,
    profile_config,
    profile_config_dir,
    resolve,
    validate_name,
)

profile_app = typer.Typer(
    help="List, inspect and remove CLI profiles — one per Agnes instance on this machine.",
    no_args_is_help=True,
)

_REASONS = {
    "flag": "--profile",
    "workspace": "workspace marker",
    "workspace-unmarked": "unmarked workspace",
    "env": "AGNES_PROFILE",
    "default": "default",
    "sandbox": "sandbox",
}


def _read_yaml(path: Path) -> dict:
    import yaml

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _profile_row(name: str, active: str) -> dict:
    from cli.token_status import days_remaining

    directory = profile_config_dir(name)
    config = _read_yaml(directory / "config.yaml")
    token = _read_json(directory / "token.json")
    access = token.get("access_token")
    days = days_remaining(access) if isinstance(access, str) and access else None
    return {
        "name": name,
        "server": (str(config["server"]).rstrip("/") if config.get("server") else None),
        "email": token.get("email") or None,
        "signed_in": bool(access),
        "token_expires_in_days": None if days is None else round(days, 1),
        "workspace_root": config.get("workspace_root") or None,
        "active": name == active,
    }


def _token_cell(row: dict) -> str:
    if not row["signed_in"]:
        return "none"
    days = row["token_expires_in_days"]
    if days is None:
        return "valid"
    return "expired" if days <= 0 else f"{max(1, round(days))}d"


def _require_existing(name: str) -> str:
    validate_name(name)
    existing = list_profiles()
    if name not in existing:
        raise ProfileNotFound(name, existing)
    return name


@profile_app.command("list")
def list_command(
    as_json: bool = typer.Option(False, "--json", help="Emit JSON."),
) -> None:
    """List the CLI profiles on this machine; `*` marks the one this command runs as."""
    active = active_profile()
    rows = [_profile_row(name, active) for name in list_profiles()]
    if as_json:
        typer.echo(json.dumps({"active": active, "profiles": rows}, indent=2))
        return
    header = ("NAME", "SERVER", "EMAIL", "TOKEN", "WORKSPACE")
    table = [
        (
            ("* " if r["active"] else "  ") + r["name"],
            display(r["server"] or "-"),
            display(r["email"] or "-"),
            _token_cell(r),
            display(r["workspace_root"] or "-"),
        )
        for r in rows
    ]
    widths = [max(len(header[i]) + (2 if i == 0 else 0), *(len(row[i]) for row in table)) for i in range(4)]
    typer.echo(
        "  ".join([("  " + header[0]).ljust(widths[0]), *(header[i].ljust(widths[i]) for i in (1, 2, 3)), header[4]])
    )
    for row in table:
        typer.echo("  ".join([*(row[i].ljust(widths[i]) for i in range(4)), row[4]]))


@profile_app.command("show")
def show_command(
    as_json: bool = typer.Option(False, "--json", help="Emit JSON."),
) -> None:
    """Show which CLI profile this command runs as, and why."""
    from cli.config import load_config, resolve_server_url

    resolution = resolve()
    server = resolve_server_url()
    config_dir = profile_config_dir(resolution.name)
    workspace_root = load_config().get("workspace_root") if config_dir.is_dir() else None
    payload = {
        "profile": resolution.name,
        "reason": resolution.reason,
        "workspace": str(resolution.workspace) if resolution.workspace else None,
        "server": server,
        "config_dir": str(config_dir),
        "workspace_root": workspace_root or None,
    }
    if as_json:
        typer.echo(json.dumps(payload, indent=2))
        return
    chosen = _REASONS.get(resolution.reason, resolution.reason)
    if resolution.workspace is not None:
        chosen = f"{chosen} ({display(resolution.workspace)})"
    typer.echo(f"Profile:   {resolution.name}")
    typer.echo(f"Chosen by: {chosen}")
    typer.echo(f"Server:    {display(server or '-')}")
    typer.echo(f"Config:    {display(config_dir)}")
    typer.echo(f"Workspace: {display(workspace_root or '-')}")


def _deletable(directory: Path, root: Path) -> bool:
    if directory.is_symlink():
        return False
    try:
        resolved = directory.resolve()
        root_resolved = root.resolve()
    except OSError:
        return False
    return resolved != root_resolved and resolved.is_relative_to(root_resolved)


def _revoke_profile_token(name: str) -> bool:
    import os

    from cli.commands.auth import _revoke_server_token
    from cli.config import _same_server, _token_server

    data = _read_json(profile_config_dir(name) / "token.json")
    token = data.get("access_token")
    server = profile_config(name).get("server")
    token_server = _token_server(data)
    if not isinstance(token, str) or not token or not server:
        return False
    if token_server and not _same_server(str(token_server), str(server)):
        return False
    saved = {key: os.environ.pop(key) for key in ("AGNES_SERVER", "AGNES_TOKEN") if key in os.environ}
    try:
        return _revoke_server_token(token)
    finally:
        os.environ.update(saved)


def _user_scope_mcp_names() -> set[str]:
    try:
        from cli.lib.session_paths import claude_json_path

        data = json.loads(claude_json_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    return set(servers) if isinstance(servers, dict) else set()


def _remove_own_claude_entries(report: list[dict], name: str) -> list[str]:
    from cli.commands import global_scope as gs
    from cli.lib.user_scope import remove_user_session_hook

    left_behind: list[str] = []
    recorded = _user_scope_mcp_names()
    base = gs._claude_cmd()
    entries = (gs.mcp_server_name(), gs.http_mcp_server_name())
    if base is None:
        left_behind.extend(
            f"mcp: {entry} is registered but `claude` is not on PATH" for entry in entries if entry in recorded
        )
    else:
        for entry, state in zip(entries, (gs._mcp_entry_state(), gs._http_mcp_info()[0]), strict=True):
            if state in ("unknown", "unclassified") and entry in recorded:
                left_behind.append(f"mcp: {entry} is registered but its owner could not be verified")
                continue
            if state != "ours":
                continue
            result = gs._http_mcp_run(base, "remove", entry, "-s", "user")
            if result.returncode == 0:
                report.append({"stage": "mcp", "status": "removed", "detail": f"user-scope entry {entry}"})
            else:
                left_behind.append(f"mcp: {entry} could not be removed")
    hook = remove_user_session_hook(name)
    if hook == "removed":
        report.append({"stage": "hook", "status": "removed", "detail": "user-level SessionStart"})
    elif hook == "skipped_malformed":
        left_behind.append("hook: user settings.json is unreadable, so this profile's hooks could not be checked")
    return left_behind


def _reconverge_shared_client(client_id: str, survivor: str, report: list[dict]) -> list[str]:
    from cli import clients as client_registry
    from cli.commands.global_scope import _row_to_dict
    from cli.profile import activated

    config = profile_config(survivor)
    try:
        with activated(survivor):
            result = client_registry.get(client_id).converge_global(
                want_hook=bool(config.get("global_hook", True)),
                cli_access=bool(config.get("codex_cli_access", False)),
                mcp_required=bool(config.get("codex_mcp_required", False)),
                force=False,
            )
    except Exception as exc:  # noqa: BLE001
        report.append({"stage": f"{client_id}/global", "status": "error", "detail": str(exc)})
        return [f"{client_id}: could not re-point the shared entries at profile '{survivor}': {exc}"]
    report.append(
        {
            "stage": f"{client_id}/global",
            "status": "reconverged",
            "detail": f"shared entries now follow profile '{survivor}'",
        }
    )
    report.extend(_row_to_dict(client_id, row) for row in result.rows)
    failed = [f"{client_id}: {row.capability} {row.detail}" for row in result.rows if row.state == "error"]
    return [*failed, *(f"{client_id}: {error}" for error in result.errors)]


def _profiles_sharing(client_id: str, name: str) -> list[str]:
    from cli import clients as client_registry
    from cli.profile import activated

    sharing = []
    for other in list_profiles():
        if other == name or not profile_config(other).get("global_scope"):
            continue
        with activated(other):
            if client_id in client_registry.enabled_clients():
                sharing.append(other)
    return sharing


def _remove_global_layer(report: list[dict], name: str) -> list[str]:
    from cli import clients as client_registry
    from cli.commands.global_scope import _remove_claude_code, _row_to_dict

    left_behind: list[str] = []
    for client_id in client_registry.enabled_clients():
        if client_id == "claude-code":
            left_behind.extend(_remove_claude_code(report))
            continue
        sharing = _profiles_sharing(client_id, name)
        if sharing:
            report.append(
                {
                    "stage": f"{client_id}/global",
                    "status": "skipped",
                    "detail": f"shared with profile {', '.join(sharing)}; left in place",
                }
            )
            if "default" in sharing:
                left_behind.extend(_reconverge_shared_client(client_id, "default", report))
            continue
        try:
            result = client_registry.get(client_id).remove_global()
        except Exception as exc:  # noqa: BLE001
            report.append({"stage": f"{client_id}/adapter", "status": "error", "detail": str(exc)})
            left_behind.append(f"{client_id}: {exc}")
            continue
        report.extend(_row_to_dict(client_id, row) for row in result.rows)
        left_behind.extend(f"{client_id}: {error}" for error in result.errors)
    return left_behind


def _unregister_marketplace(name: str) -> bool:
    import subprocess

    from cli.commands.refresh_marketplace import _claude_base_cmd, _registered_marketplaces

    marketplace = f"agnes-{name}"
    base = _claude_base_cmd()
    if base is None or marketplace not in (_registered_marketplaces() or {}):
        return False
    try:
        result = subprocess.run(
            [*base, "plugin", "marketplace", "remove", marketplace],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


@profile_app.command("remove")
def remove_command(
    name: str = typer.Argument(..., help="Name of the CLI profile to remove."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask for confirmation."),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON."),
) -> None:
    """Remove a CLI profile: revoke its sign-in, take down its global entries, delete its CLI state.

    The workspace on disk is left alone; re-bind it with `agnes --profile <name> init`.
    """
    import os
    import shutil

    from cli.profile import activated, agnes_home, config_base, profile_agnes_dir

    if name == "default":
        typer.echo("error: 'default' cannot be removed — use agnes auth logout", err=True)
        raise typer.Exit(2)
    if os.environ.get("AGNES_SESSION_ID"):
        typer.echo("error: CLI profiles cannot be removed from inside a chat sandbox session", err=True)
        raise typer.Exit(2)
    _require_existing(name)
    config = profile_config(name)
    server = config.get("server") or "-"
    workspace_root = config.get("workspace_root") or None
    if not yes:
        typer.confirm(
            f"Remove profile '{name}' ({display(server)})? Its sign-in is revoked and its CLI state deleted; "
            f"the workspace at {display(workspace_root or '-')} stays on disk.",
            abort=True,
        )
    config_dir = profile_config_dir(name)
    agnes_dir = profile_agnes_dir(name)
    targets = [(config_dir, config_base() / "profiles"), (agnes_dir, agnes_home() / "profiles")]
    for directory, root in targets:
        if directory.exists() and not _deletable(directory, root):
            typer.echo(
                f"error: refusing to delete {display(directory)} — it is not a directory under {display(root)}",
                err=True,
            )
            raise typer.Exit(2)

    global_layer: list[dict] = []
    with activated(name):
        left_behind = _remove_global_layer(global_layer, name) if config.get("global_scope") else []
        left_behind.extend(_remove_own_claude_entries(global_layer, name))
        if left_behind:
            typer.echo(
                f"error: profile '{name}' kept — its global entries could not all be removed: "
                f"{display('; '.join(left_behind))}. Fix that, then re-run agnes profile remove {name}.",
                err=True,
            )
            raise typer.Exit(1)
        revoked = _revoke_profile_token(name)
        unregistered = _unregister_marketplace(name)

    for directory, _root in targets:
        if directory.exists():
            shutil.rmtree(directory)

    if as_json:
        typer.echo(
            json.dumps(
                {
                    "removed": name,
                    "server_token_revoked": revoked,
                    "global_layer": global_layer,
                    "marketplace_unregistered": unregistered,
                    "workspace_root": workspace_root,
                },
                indent=2,
            )
        )
        return
    typer.echo(f"Removed CLI profile '{name}'.")
    if revoked:
        typer.echo("Server-side token revoked.")
    else:
        typer.echo(
            "Server-side token not revoked (offline, or already gone). If it is still listed, revoke it at "
            f"{display(str(server).rstrip('/'))}/settings/api."
        )
    for row in global_layer:
        typer.echo(f"  {row['stage']:<12} {row['status']:<10} {display(row['detail'])}")
    if unregistered:
        typer.echo(f"Unregistered marketplace 'agnes-{name}' from Claude Code.")
    if workspace_root:
        typer.echo(
            f"Workspace {display(workspace_root)} is now bound to a removed profile — re-run "
            f"agnes --profile <x> init there to use it again."
        )
