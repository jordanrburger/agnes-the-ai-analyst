from __future__ import annotations

import json

import typer

from cli.client import api_put
from cli.lib.terminal_text import terminal_plain

brain_app = typer.Typer(
    help="Add a Final artifact to the Brain as a Brain Artifact, or take it out.", no_args_is_help=True
)

_BASE = "/api/artifacts"


def _artifact_mod():
    from cli.commands import artifact

    return artifact


def _resolve(ctx: typer.Context, value: str | None) -> str | None:
    return _artifact_mod()._resolve_ref(ctx, value)


def _put(artifact_id: str, body: dict, as_json: bool) -> None:
    resp = api_put(f"{_BASE}/{artifact_id}/brain", json=body)
    if resp.status_code != 200:
        _artifact_mod()._fail(resp, ref=artifact_id)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2, default=str))
        return
    typer.echo(terminal_plain(result.get("message")))


@brain_app.command("add")
def brain_add(
    artifact_id: str = typer.Argument(
        ...,
        metavar="ARTIFACT",
        callback=_resolve,
        help="Artifact id, share id, or link (https://<reader host>/p/<share_id>)",
    ),
    description: str | None = typer.Option(
        None,
        "--description",
        help="What search shows about it (at most 2000 characters); replaces the current version's summary",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Add a Final artifact to the Brain (owner or admin).

    The Brain picks the Memory Domain. It is listed on that Brain's page and ranks first in artifact search.
    """
    body: dict = {"added": True}
    if description is not None:
        body["description"] = description
    _put(artifact_id, body, as_json)


@brain_app.command("remove")
def brain_remove(
    artifact_id: str = typer.Argument(
        ...,
        metavar="ARTIFACT",
        callback=_resolve,
        help="Artifact id, share id, or link (https://<reader host>/p/<share_id>)",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Take an artifact out of the Brain.

    The owner, an admin or a Domain Owner of its domain can.
    """
    _put(artifact_id, {"added": False}, as_json)
