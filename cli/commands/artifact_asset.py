from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_put
from cli.commands.artifact_space import _ARTIFACT, _check

asset_app = typer.Typer(
    help="Store and manage images, video, audio and files of an artifact.",
    no_args_is_help=True,
)

_CHUNK = 1024 * 1024
_SHA256 = typer.Argument(..., help="The asset's SHA-256, as shown by `asset list`.")


def _chunks(path: Path) -> Iterator[bytes]:
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            yield chunk


def _show(row: dict) -> None:
    typer.echo(f"{row['sha256']}  {row['media_class']}  {row['media_type']}  {row['size']} bytes")
    typer.echo(f"marker: {row['marker']}")
    if row.get("filename"):
        typer.echo(f"filename: {row['filename']}")
    if row.get("references") is not None:
        typer.echo(f"used by {row['references']} revision(s)")
    if row.get("delete_after"):
        typer.echo(f"unused; deleted after {row['delete_after']}")


@asset_app.command("upload")
def upload(
    artifact_id: str = _ARTIFACT,
    path: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True, help="The file to store."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Store a file as an asset and print its marker.

    The file is streamed, never read into memory. The type comes from the file's bytes on the server, not from
    its name. Sending the same bytes again returns the existing asset.

    Server-only: assets are stored on the server, never pulled locally.
    """
    response = api_put(
        f"/api/artifacts/{artifact_id}/assets",
        content=_chunks(path),
        headers={
            "Content-Type": "application/octet-stream",
            "Content-Length": str(os.path.getsize(path)),
            "X-Filename": quote(path.name, safe=""),
        },
        timeout=900.0,
        on_client=lambda _client: None,
    )
    _check(response, artifact_id)
    body = response.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    _show(body)
    typer.echo("source: server")


@asset_app.command("list")
def list_assets(
    artifact_id: str = _ARTIFACT,
    after: str | None = typer.Option(None, help="Continue after this SHA-256 (next_after of the previous page)."),
    limit: int = typer.Option(100, min=1, max=500),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the artifact's stored assets and how much of its asset quota is used.

    Server-only: assets are stored on the server, never pulled locally.
    """
    params: dict = {"limit": limit}
    if after:
        params["after"] = after
    response = api_get(f"/api/artifacts/{artifact_id}/assets", params=params)
    _check(response, artifact_id)
    body = response.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    for row in body["data"]:
        typer.echo(f"{row['sha256']}  {row['media_class']}  {row['size']} bytes  {row.get('filename') or ''}")
    usage = body["usage"]
    typer.echo(f"{usage['count']}/{usage['max_count']} assets, {usage['bytes']}/{usage['max_bytes']} bytes")
    if body.get("next_after"):
        typer.echo(f"Continue with --after {body['next_after']}")
    typer.echo("source: server")


@asset_app.command("show")
def show(artifact_id: str = _ARTIFACT, sha256: str = _SHA256, as_json: bool = typer.Option(False, "--json")):
    """Show one stored asset.

    Server-only: assets are stored on the server, never pulled locally.
    """
    response = api_get(f"/api/artifacts/{artifact_id}/assets/{sha256}")
    _check(response, artifact_id)
    body = response.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    _show(body)
    typer.echo("source: server")


@asset_app.command("delete")
def delete(artifact_id: str = _ARTIFACT, sha256: str = _SHA256):
    """Mark an unused asset for deletion after the grace period.

    An asset a page still uses is refused. Repeating the command restarts the grace period.
    """
    response = api_delete(f"/api/artifacts/{artifact_id}/assets/{sha256}")
    _check(response, artifact_id)
    shown = api_get(f"/api/artifacts/{artifact_id}/assets/{sha256}")
    if shown.status_code == 200 and shown.json().get("delete_after"):
        typer.echo(f"Marked unused; deleted after {shown.json()['delete_after']}.")
    else:
        typer.echo("Marked unused.")
