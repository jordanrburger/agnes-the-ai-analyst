from __future__ import annotations

import typer

from cli.client import api_post, error_detail
from cli.lib.terminal_text import terminal_plain

admin_brain_artifacts_app = typer.Typer(
    help="Add the Final artifacts that were never decided to the Brain, in batches.", no_args_is_help=True
)


@admin_brain_artifacts_app.command("backfill")
def backfill(
    limit: int = typer.Option(20, "--limit", min=1, max=100, help="How many artifacts to add in this run"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be added without adding it"),
):
    """Add Final artifacts that have a summary to the Brain in batches.

    Adds up to --limit of them, oldest first, then says how many are left. Artifacts without a summary are listed as skipped; the summarize job can fill them before the next run. Admin only.
    """
    resp = api_post("/api/admin/brain-artifacts/backfill", json={"limit": limit, "dry_run": dry_run})
    if resp.status_code != 200:
        typer.echo(
            f"[err] brain-artifacts backfill: server returned {resp.status_code}: {error_detail(resp)}", err=True
        )
        raise typer.Exit(1)
    body = resp.json()
    verb = "Would add" if dry_run else "Added"
    for row in body["added"]:
        typer.echo(
            f"{verb} {terminal_plain(row['id'])}  {terminal_plain(row.get('title') or '')}  ·  {terminal_plain(row.get('domain_label')) or 'Company'}"
        )
    for row in body["skipped_no_description"]:
        typer.echo(f"Skipped {row['id']}  {terminal_plain(row.get('title') or '')}  (no summary yet)")
    shown = len(body["skipped_no_description"])
    total = body.get("skipped_no_description_total", shown)
    if total > shown:
        typer.echo(f"... and {total - shown} more without a summary")
    for row in body.get("skipped_decided", []):
        typer.echo(f"Skipped {row['id']}  {terminal_plain(row.get('title') or '')}  (decided since it was selected)")
    for row in body.get("failed", []):
        typer.echo(
            f"Failed {row['id']}  {terminal_plain(row.get('title') or '')}  "
            f"({terminal_plain(row.get('error'))}: {terminal_plain(row.get('message'))})"
        )
    typer.echo(f"{body['remaining']} left")
