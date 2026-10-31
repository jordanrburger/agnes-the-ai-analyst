from __future__ import annotations

import json
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_put

agent_access_app = typer.Typer(
    help="Control an agent's content editing access as the artifact owner.", no_args_is_help=True
)


def _resolve(ctx: typer.Context, value: str) -> str:
    from cli.commands.artifact import _resolve_ref

    return _resolve_ref(ctx, value)


_ARTIFACT = typer.Argument(..., callback=_resolve, help="Artifact id, share id, or reader link.")


def _path(artifact_id: str, agent_id: str | None = None) -> str:
    path = f"/api/artifacts/{quote(artifact_id, safe='')}/agent-content-grants"
    return path if agent_id is None else f"{path}/{quote(agent_id, safe='')}"


def _check(response, artifact_id: str) -> None:
    if response.status_code >= 400:
        from cli.commands.artifact import _fail

        _fail(response, ref=artifact_id)


@agent_access_app.command("list")
def list_grants(artifact_id: str = _ARTIFACT, as_json: bool = typer.Option(False, "--json")):
    """List agent content editing grants; human artifact owner only.

    Server-only: editing grants are app-state and are never pulled locally.
    Each agent still needs ordinary read access to the artifact.
    """
    response = api_get(_path(artifact_id))
    _check(response, artifact_id)
    body = response.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    typer.echo("[scope] server", err=True)
    for row in body["data"]:
        typer.echo(f"{row['agent_id']}  {row['created_at']}")
    if not body["data"]:
        typer.echo("No agent content editing grants.")


@agent_access_app.command("grant")
def grant(artifact_id: str = _ARTIFACT, agent_id: str = typer.Argument(..., help="Agent id.")):
    """Allow an agent to edit content; human artifact owner only.

    Ordinary read access is still required. This grants no sharing or settings authority.
    """
    response = api_put(_path(artifact_id, agent_id))
    _check(response, artifact_id)
    typer.echo("Agent content editing granted. Independent read access is still required.")


@agent_access_app.command("revoke")
def revoke(artifact_id: str = _ARTIFACT, agent_id: str = typer.Argument(..., help="Agent id.")):
    """Revoke an agent's content editing grant; human artifact owner only."""
    response = api_delete(_path(artifact_id, agent_id))
    _check(response, artifact_id)
    typer.echo("Agent content editing revoked.")
