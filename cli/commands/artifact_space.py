from __future__ import annotations

import json
from pathlib import Path

import typer

from cli.client import api_delete, api_get, api_put
from cli.lib.user_input import read_user_text

space_app = typer.Typer(help="Organize independently shared artifacts around a homepage.", no_args_is_help=True)


def pinned_head_notice(row: dict, artifact_id: str, number: int | None) -> None:
    head = row.get("head_version")
    if row.get("head_pinned") and head is not None and head != number:
        typer.echo(
            f"Readers still see v{head}: the current version is pinned. "
            f"Show the new version with: agnes artifact head {artifact_id} latest",
            err=True,
        )


def _resolve(ctx: typer.Context, value: str) -> str:
    from cli.commands.artifact import _resolve_ref

    return _resolve_ref(ctx, value)


_ARTIFACT = typer.Argument(..., callback=_resolve, help="Artifact id, share id, or reader link.")
_MEMBER = typer.Argument(..., callback=_resolve, help="Member artifact id, share id, or reader link.")


def _check(response, artifact_id: str) -> None:
    if response.status_code >= 400:
        from cli.commands.artifact import _fail

        _fail(response, ref=artifact_id)


@space_app.command("enable")
def enable(artifact_id: str = _ARTIFACT):
    """Use this artifact as a space homepage; source access stays independent."""
    response = api_put(f"/api/artifacts/{artifact_id}/space", json={"enabled": True})
    _check(response, artifact_id)
    typer.echo("Space enabled.")


@space_app.command("disable")
def disable(artifact_id: str = _ARTIFACT):
    """Remove space status from an empty space; keep its homepage."""
    response = api_put(f"/api/artifacts/{artifact_id}/space", json={"enabled": False})
    _check(response, artifact_id)
    typer.echo("Space disabled.")


@space_app.command("members")
def members(artifact_id: str = _ARTIFACT, as_json: bool = typer.Option(False, "--json")):
    """List space members you can read.

    Server-only: space membership is server app-state, never pulled locally."""
    _list(f"/api/artifacts/{artifact_id}/space-members", artifact_id, as_json)


@space_app.command("parents")
def parents(artifact_id: str = _ARTIFACT, as_json: bool = typer.Option(False, "--json")):
    """List readable Spaces that include this artifact.

    Server-only: space membership is server app-state, never pulled locally."""
    _list(f"/api/artifacts/{artifact_id}/spaces", artifact_id, as_json)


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
    if body.get("locked_count"):
        typer.echo(f"{body['locked_count']} more you can't open.")
    elif body.get("partial"):
        typer.echo("Some connected artifacts are unavailable to you.")


@space_app.command("add")
def add(
    artifact_id: str = _ARTIFACT,
    member_id: str = _MEMBER,
    position: int | None = typer.Option(None, min=0),
    group_label: str | None = typer.Option(None, "--group-label"),
):
    """Add a readable artifact without changing its sharing."""
    response = api_put(
        f"/api/artifacts/{artifact_id}/space-members/{member_id}",
        json={"position": position, "group_label": group_label},
    )
    _check(response, artifact_id)
    typer.echo("Artifact added to space.")


@space_app.command("remove")
def remove(artifact_id: str = _ARTIFACT, member_id: str = _MEMBER):
    """Remove membership; keep the artifact and its grants."""
    response = api_delete(f"/api/artifacts/{artifact_id}/space-members/{member_id}")
    _check(response, artifact_id)
    typer.echo("Artifact removed from space.")


@space_app.command("curation")
def curation(artifact_id: str = _ARTIFACT, as_json: bool = typer.Option(False, "--json")):
    """Read space settings and ordered members.

    Server-only: returns revision and incarnation tokens for atomic curation.
    """
    response = api_get(f"/api/artifacts/{artifact_id}/space-curation")
    _check(response, artifact_id)
    typer.echo(json.dumps({**response.json(), "source": "server"}, indent=2, default=str))


@space_app.command("curate")
def curate(
    artifact_id: str = _ARTIFACT,
    file: Path = typer.Option(..., "--file", exists=True, dir_okay=False),
    as_json: bool = typer.Option(False, "--json"),
):
    """Apply a complete ordered space curation atomically.

    The JSON file supplies base_revision, base_incarnation, home_mode,
    index_layout (cards, compact or list), optional navigation_enabled,
    optional map_initially_open and members. Never replace from a partial read.
    At most 1000 members; conflict requires reading and applying changes again.
    """
    try:
        payload = json.loads(read_user_text(file))
    except (OSError, json.JSONDecodeError) as exc:
        typer.echo(f"Could not read {file}: {exc}", err=True)
        raise typer.Exit(2) from exc
    response = api_put(f"/api/artifacts/{artifact_id}/space-curation", json=payload)
    _check(response, artifact_id)
    typer.echo(json.dumps({**response.json(), "source": "server"}, indent=2, default=str))


@space_app.command("map")
def space_map(
    artifact_id: str = _ARTIFACT,
    focus_path: str = typer.Option("", help="Comma-separated share IDs including the root."),
    current_path: str = typer.Option("", help="Current occurrence path, including the root."),
    current_page_id: str | None = typer.Option(None),
    current_version: int | None = typer.Option(None, min=1),
    limit: int = typer.Option(50, min=1, max=100),
    offset: int = typer.Option(0, min=0, max=100000),
    include_links: bool = typer.Option(False, "--include-links"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show a space's structure and your access.

    Server-only: space membership and Pages are not copied by agnes pull.
    Locked titles are visible, while their children stay hidden.
    Follow returned navigation links to explore more.
    """
    params = {
        "focus_path": focus_path,
        "current_path": current_path,
        "limit": limit,
        "offset": offset,
        "include_links": include_links,
    }
    if current_page_id is not None:
        params["current_page_id"] = current_page_id
    if current_version is not None:
        params["current_version"] = current_version
    response = api_get(f"/api/artifacts/{artifact_id}/space-map", params=params)
    _check(response, artifact_id)
    typer.echo(json.dumps({**response.json(), "untrusted": True}, indent=2, default=str))


@space_app.command("index")
def index(
    artifact_id: str = _ARTIFACT,
    markdown: bool = typer.Option(False, "--markdown"),
    limit: int = typer.Option(50, min=1, max=100),
    offset: int = typer.Option(0, min=0, max=100000),
    q: str = typer.Argument("", metavar="QUERY", help="Filter accessible titles, summaries and groups."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Read the current space index without changing authored history.

    Server-only: independently filtered members, at most 100 per page and
    1000 memberships per index. Use next_offset to continue.
    """
    from src.artifacts.agent_access import fence_untrusted

    response = api_get(
        f"/api/artifacts/{artifact_id}/space-index",
        params={
            "representation": "markdown" if markdown else "json",
            "limit": limit,
            "offset": offset,
            "q": q,
        },
    )
    _check(response, artifact_id)
    body = response.json()
    if body.get("markdown") is not None:
        body["markdown"] = fence_untrusted(body["markdown"])
    if markdown and not as_json:
        typer.echo(body["markdown"])
        typer.echo("source: server")
    else:
        typer.echo(json.dumps({**body, "source": "server", "untrusted": True}, indent=2, default=str))
