from __future__ import annotations

import json

import typer

from cli.client import api_delete, api_get, api_put

collection_app = typer.Typer(help="Organize independently shared artifacts around a homepage.", no_args_is_help=True)


def _resolve(ctx: typer.Context, value: str) -> str:
    from cli.commands.artifact import _resolve_ref

    return _resolve_ref(ctx, value)


_ARTIFACT = typer.Argument(..., callback=_resolve, help="Artifact id, share id, or reader link.")
_MEMBER = typer.Argument(..., callback=_resolve, help="Member artifact id, share id, or reader link.")


def _check(response, artifact_id: str) -> None:
    if response.status_code >= 400:
        from cli.commands.artifact import _fail

        _fail(response, ref=artifact_id)


@collection_app.command("enable")
def enable(artifact_id: str = _ARTIFACT):
    """Use this artifact as a collection homepage; source access stays independent."""
    response = api_put(f"/api/artifacts/{artifact_id}/collection", json={"enabled": True})
    _check(response, artifact_id)
    typer.echo("Artifact Collection enabled.")


@collection_app.command("disable")
def disable(artifact_id: str = _ARTIFACT):
    """Remove collection status from an empty collection; keep its homepage."""
    response = api_put(f"/api/artifacts/{artifact_id}/collection", json={"enabled": False})
    _check(response, artifact_id)
    typer.echo("Artifact Collection disabled.")


@collection_app.command("members")
def members(artifact_id: str = _ARTIFACT, as_json: bool = typer.Option(False, "--json")):
    """List collection members you can read.

    Server-only: collection membership is server app-state, never pulled locally."""
    _list(f"/api/artifacts/{artifact_id}/collection-members", artifact_id, as_json)


@collection_app.command("parents")
def parents(artifact_id: str = _ARTIFACT, as_json: bool = typer.Option(False, "--json")):
    """List readable Artifact Collections that include this artifact.

    Server-only: collection membership is server app-state, never pulled locally."""
    _list(f"/api/artifacts/{artifact_id}/collections", artifact_id, as_json)


def _list(path: str, artifact_id: str, as_json: bool) -> None:
    response = api_get(path)
    _check(response, artifact_id)
    body = response.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    typer.echo("[scope] server", err=True)
    for row in body["data"]:
        typer.echo(f"{row['id']}  {row['title']}")
    if body.get("partial"):
        typer.echo("Some connected artifacts are unavailable to you.")


@collection_app.command("add")
def add(
    artifact_id: str = _ARTIFACT,
    member_id: str = _MEMBER,
    position: int | None = typer.Option(None, min=0),
):
    """Add a readable artifact without changing its sharing."""
    response = api_put(f"/api/artifacts/{artifact_id}/collection-members/{member_id}", json={"position": position})
    _check(response, artifact_id)
    typer.echo("Artifact added to collection.")


@collection_app.command("remove")
def remove(artifact_id: str = _ARTIFACT, member_id: str = _MEMBER):
    """Remove membership; keep the artifact and its grants."""
    response = api_delete(f"/api/artifacts/{artifact_id}/collection-members/{member_id}")
    _check(response, artifact_id)
    typer.echo("Artifact removed from collection.")
