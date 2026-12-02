from __future__ import annotations

import json

import typer

from cli.client import api_delete, api_get, api_patch, api_post

follow_app = typer.Typer(
    help="Manage the artifacts you follow and your Artifact updates settings.", no_args_is_help=True
)

_ARTIFACT_HELP = "Artifact id, share id, or link (https://<reader host>/p/<share_id>)"


def _artifact_mod():
    from cli.commands import artifact

    return artifact


def _resolve(ctx: typer.Context, value: str) -> str:
    return _artifact_mod()._resolve_ref(ctx, value)


def _fail(resp, *, ref: str | None = None) -> None:
    _artifact_mod()._fail(resp, ref=ref)


_ARTIFACT = typer.Argument(..., metavar="ARTIFACT", callback=_resolve, help=_ARTIFACT_HELP)


def _follow_line(row: dict) -> str:
    expires = f", until {row['expires_at']}" if row.get("expires_at") else ""
    return (
        f"{row.get('title') or row.get('artifact_id')} [{row.get('source')}{expires}] {row.get('url') or ''}".rstrip()
    )


@follow_app.command("list")
def follow_list(as_json: bool = typer.Option(False, "--json")):
    """List the artifacts you follow.

    List the artifacts you follow and any that were skipped at the limit. Server-only: follows are per-user server app-state, never pulled locally, so there is no --scope.
    """
    resp = api_get("/api/me/artifact-follows")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("follows") or []
    if not rows:
        typer.echo("You follow nothing yet. Follow one: agnes artifact follow add <link>")
    for row in rows:
        typer.echo(_follow_line(row))
    typer.echo(f"{body.get('count', 0)} of {body.get('limit')} followed")
    for row in body.get("skipped") or []:
        typer.echo(f"not followed (limit reached): {_follow_line(row)}")
    typer.echo("source: server")


@follow_app.command("add")
def follow_add(artifact_id: str = _ARTIFACT, as_json: bool = typer.Option(False, "--json")):
    """Follow an artifact; also clears an earlier unfollow."""
    resp = api_post("/api/me/artifact-follows", json={"artifact": artifact_id})
    if resp.status_code != 201:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    typer.echo(json.dumps(row, indent=2, default=str) if as_json else f"following — {_follow_line(row)}")


@follow_app.command("remove")
def follow_remove(artifact_id: str = _ARTIFACT):
    """Unfollow an artifact; undelivered events for it are cancelled."""
    resp = api_delete(f"/api/me/artifact-follows/{artifact_id}")
    if resp.status_code != 204:
        _fail(resp, ref=artifact_id)
    typer.echo(f"unfollowed {artifact_id}")


def _setting_or_default(value: str) -> str | None:
    return None if value.strip().lower() == "default" else value


def _source_label(source: str | None) -> str:
    return "instance default" if source == "instance_default" else "yours"


@follow_app.command("settings")
def follow_settings(
    auto_follow: str | None = typer.Option(None, "--auto-follow", help="on | off"),
    digest_time: str | None = typer.Option(
        None, "--digest-time", help="Local time of the daily digest, HH:MM, or default for the instance default"
    ),
    timezone: str | None = typer.Option(
        None, "--timezone", help="IANA time zone, e.g. Europe/Prague, or default for the instance default"
    ),
    pause: bool = typer.Option(False, "--pause", help="Pause your agent's autonomous wakes"),
    resume: bool = typer.Option(False, "--resume", help="Resume your agent's autonomous wakes"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show or change your Artifact updates settings.

    Show your Artifact updates settings, or change them with the options. Server-only when reading: the settings are per-user server app-state, so there is no --scope.
    """
    changes: dict = {}
    if auto_follow is not None:
        if auto_follow not in ("on", "off"):
            typer.echo("Error: --auto-follow must be on or off", err=True)
            raise typer.Exit(2)
        changes["auto_follow"] = auto_follow == "on"
    if pause and resume:
        typer.echo("Error: use --pause or --resume, not both", err=True)
        raise typer.Exit(2)
    if pause or resume:
        changes["paused"] = pause
    if digest_time is not None:
        changes["digest_local_time"] = _setting_or_default(digest_time)
    if timezone is not None:
        changes["timezone"] = _setting_or_default(timezone)
    resp = (
        api_patch("/api/me/artifact-updates/settings", json=changes)
        if changes
        else api_get("/api/me/artifact-updates/settings")
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"auto-follow: {'on' if body.get('auto_follow') else 'off'}")
    typer.echo(f"digest time: {body.get('digest_local_time')} ({_source_label(body.get('digest_local_time_source'))})")
    typer.echo(f"time zone: {body.get('timezone')} ({_source_label(body.get('timezone_source'))})")
    if body.get("paused"):
        typer.echo(f"agent: paused ({body.get('pause_reason') or 'user'})")
    else:
        typer.echo("agent: waking on your events")
    typer.echo("source: server")


def events(
    after: int = typer.Option(0, "--after", help="Cursor: the next_after of the previous call"),
    limit: int = typer.Option(50, "--limit", help="1 to 200 events"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show events on artifacts you follow, and mentions and shares for you.

    Events on artifacts you follow, plus mentions and shares for you, after a cursor. Server-only: the event feed is server app-state that no local copy mirrors, so there is no --scope.
    """
    resp = api_get("/api/me/artifact-events", params={"after": after, "limit": limit})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    for event in body.get("events") or []:
        typer.echo(f"{event['position']} {event['kind']} on {event.get('artifact_title') or event['artifact_id']}")
    typer.echo(f"next_after: {body.get('next_after')}")
    typer.echo("source: server")


__all__ = ["events", "follow_app"]
