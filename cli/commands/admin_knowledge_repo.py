from __future__ import annotations

import json
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get
from cli.commands.admin_user_memory import _fail, admin_user_app

admin_knowledge_repo_app = typer.Typer(
    help="Counts and sizes of Personal Knowledge Repositories. Their content is never shown.", no_args_is_help=True
)
admin_user_knowledge_repo_app = typer.Typer(
    help="Erase one user's Personal Knowledge Repository.", no_args_is_help=True
)
admin_user_app.add_typer(admin_user_knowledge_repo_app, name="knowledge-repo")


@admin_knowledge_repo_app.command("list")
def list_repositories(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """List every Personal Knowledge Repository with its owner, size and last push."""
    resp = api_get("/api/admin/knowledge-repositories")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    typer.echo(f"{data['count']} repositories, {data['total_size_bytes'] / (1024 * 1024):.1f} MB in total")
    for row in data["repositories"]:
        typer.echo(
            f"  {row['user_id']}: {row['size_bytes'] / (1024 * 1024):.1f} MB, last push {row.get('last_push_at') or 'never'}"
        )


@admin_user_knowledge_repo_app.command("erase")
def erase(
    user_id: str = typer.Argument(..., help="User id"),
    yes: bool = typer.Option(False, "--yes", help="Confirm the erase; it cannot be undone"),
):
    """Erase one user's Personal Knowledge Repository for good, without reading it."""
    if not yes:
        typer.echo("Erasing a Personal Knowledge Repository cannot be undone; pass --yes to confirm.", err=True)
        raise typer.Exit(2)
    resp = api_delete(f"/api/admin/users/{quote(user_id, safe='')}/knowledge-repository")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Personal Knowledge Repository of {user_id} erased.")
