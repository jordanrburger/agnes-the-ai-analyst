from __future__ import annotations

import json as json_lib
from datetime import datetime

import typer

version_app = typer.Typer(name="version", invoke_without_command=True)


def _last_update() -> dict | None:
    from cli.upgrade_status import read_status

    status = read_status()
    try:
        attempted_at = datetime.fromtimestamp(status["last_attempt_ts"]).astimezone().isoformat(timespec="seconds")
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    return {
        "attempted_at": attempted_at,
        "outcome": status.get("last_outcome"),
        "consecutive_failures": status.get("consecutive_failures", 0),
        "failure_reason": status.get("last_failure_reason"),
        "deferred_reason": status.get("deferred_reason"),
        "upgraded_from": status.get("last_upgrade_from"),
        "upgraded_to": status.get("last_upgrade_to"),
    }


def _report() -> dict:
    from cli.commands.self_upgrade import _invalidate_update_cache, _is_editable_install
    from cli.config import resolve_server_url
    from cli.profile import active_profile, is_default
    from cli.update_check import _installed_version, check

    server_url = resolve_server_url()
    info = None
    if server_url:
        _invalidate_update_cache()
        info = check(server_url, bypass_disabled=True)
    editable = _is_editable_install()
    return {
        "installed": _installed_version(),
        "profile": active_profile(),
        "editable": editable,
        "auto_update": is_default() and not editable,
        "server_url": server_url or None,
        "server_reachable": info is not None,
        "latest": info.latest if info else None,
        "outdated": bool(info and info.is_outdated()),
        "last_update": _last_update(),
    }


def _server_line(report: dict) -> str:
    if not report["server_url"]:
        return "Server:      not configured (run `agnes auth login`)"
    if not report["server_reachable"]:
        return f"Server:      {report['server_url']} could not be reached"
    state = "update available" if report["outdated"] else "up to date"
    return f"Server:      {report['server_url']} offers {report['latest']} ({state})"


def _next_step(report: dict) -> str | None:
    if not report["outdated"]:
        return None
    if report["editable"]:
        return "This is an editable install from a source checkout; update it there."
    if report["auto_update"]:
        return "The update installs on its own in the background; run `agnes self-upgrade` to install it now."
    return "This profile does not update on its own; run `agnes self-upgrade` to install it."


def _update_line(last: dict | None) -> str:
    if last is None:
        return "Last update: none recorded"
    line = f"Last update: {last['attempted_at']}, {last['outcome']}"
    if last["outcome"] == "failure" and last["failure_reason"]:
        line += f" ({last['failure_reason']})"
    if last["outcome"] == "deferred" and last["deferred_reason"]:
        line += f" ({last['deferred_reason']})"
    if last["upgraded_from"] and last["upgraded_to"]:
        line += f"; last upgrade {last['upgraded_from']} -> {last['upgraded_to']}"
    return line


@version_app.callback(invoke_without_command=True)
def version(as_json: bool = typer.Option(False, "--json", help="Machine-readable output.")) -> None:
    """Show the installed CLI version and whether the server has a newer one.

    Asks the server for its latest CLI version right away, without the cached
    answer the automatic update check uses, and shows the outcome of the last
    automatic update. `agnes --version` prints only the installed version.
    """
    report = _report()
    if as_json:
        typer.echo(json_lib.dumps(report, indent=2))
        return
    typer.echo(f"agnes {report['installed']}")
    typer.echo(f"Profile:     {report['profile']}")
    typer.echo(_server_line(report))
    typer.echo(_update_line(report["last_update"]))
    step = _next_step(report)
    if step:
        typer.echo(step)
