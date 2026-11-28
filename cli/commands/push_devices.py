from __future__ import annotations

import json as json_lib

import typer

from cli.api_paths import encode_segment
from cli.client import api_delete, api_get, error_detail

push_devices_app = typer.Typer(help="The iPhones registered to receive your push notifications.", no_args_is_help=True)

_API = "/api/v1/me/push-devices"


def _fail(resp) -> None:
    if resp.status_code == 501:
        typer.echo("This server keeps no push devices (it needs the Postgres app-state backend).", err=True)
    else:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@push_devices_app.command("list")
def devices_list(json: bool = typer.Option(False, "--json", help="Emit raw JSON")) -> None:
    """List the iPhones registered to receive your push notifications. Server-only: never a device token."""
    resp = api_get(_API)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if json:
        typer.echo(json_lib.dumps({**data, "source": "server"}, indent=2, default=str))
        return
    devices = data.get("devices", [])
    if not devices:
        typer.echo("No iPhones are registered. Sign in on the Agnes iPhone app to register one.")
    for device in devices:
        typer.echo(
            f"{device['id']}  {device['environment']}  {device['topic']}  last seen {str(device['last_seen_at'])[:16]}"
            f"  {'only what needs you' if device.get('alert_level') == 'needs_you' else 'everything'}"
        )
    typer.echo("source: server")


@push_devices_app.command("remove")
def devices_remove(device_id: str = typer.Argument(..., help="The device id `agnes push-devices list` prints")) -> None:
    """Stop sending push notifications to one of your iPhones."""
    listed = api_get(_API)
    if listed.status_code != 200:
        _fail(listed)
    device = next((d for d in listed.json().get("devices", []) if d["id"] == device_id), None)
    if device is None:
        typer.echo("No such device. List yours with: agnes push-devices list", err=True)
        raise typer.Exit(1)
    resp = api_delete(
        f"{_API}/{encode_segment(device_id)}", params={"registration_generation": device["registration_generation"]}
    )
    if resp.status_code == 404:
        typer.echo("No such device. List yours with: agnes push-devices list", err=True)
        raise typer.Exit(1)
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"{device_id} removed.")
