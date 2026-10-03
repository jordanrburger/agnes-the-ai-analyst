from __future__ import annotations

import json
from pathlib import Path

import typer

from cli.profile import (
    ProfileNotFound,
    active_profile,
    display,
    list_profiles,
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
