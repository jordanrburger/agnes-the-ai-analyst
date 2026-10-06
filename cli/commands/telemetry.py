from __future__ import annotations

import json

import typer

telemetry_app = typer.Typer(help="Send your Claude Code and Codex sessions to this Agnes server.", no_args_is_help=True)


@telemetry_app.command("headers")
def headers() -> None:
    """Print the OTLP auth header as JSON (used by Claude Code's otelHeadersHelper)."""
    from cli.config import resolve_server_url
    from cli.lib import telemetry_token

    record = telemetry_token.load()
    if record is None:
        typer.echo("{}")
        typer.echo("No telemetry token stored. Run: agnes telemetry enable", err=True)
        raise typer.Exit(1)
    current = resolve_server_url()
    stored = str(record.get("server") or "").rstrip("/")
    if current is not None and stored != current.rstrip("/"):
        typer.echo("{}")
        typer.echo(
            f"The stored telemetry token belongs to {stored or 'another server'}, not {current}. "
            "Run: agnes telemetry enable",
            err=True,
        )
        raise typer.Exit(1)
    typer.echo(json.dumps({"Authorization": f"Bearer {record['token']}"}))
