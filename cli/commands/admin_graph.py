"""`agnes admin graph stats rebuild` — fact-graph collection-stats summary
maintenance (TCRD-296 synthesis E.21).

Talks to the live server through `POST /api/admin/graph/stats/rebuild`.
Deliberately not MCP-exposed: an unscoped call recomputes every collection
in the graph, an operator decision no analyst query needs — see
`docs/api-reference.md` -> "Collection-stats summary rebuild".
"""

from __future__ import annotations

import json as json_lib
from typing import List

import typer

from cli.client import api_post
from cli.error_render import render_error

admin_graph_app = typer.Typer(help="Node-graph maintenance (TCRD-296 synthesis E.21)")
stats_app = typer.Typer(help="Maintain the collection-stats summary of the Knowledge Graph.")
admin_graph_app.add_typer(stats_app, name="stats")


@stats_app.command("rebuild")
def stats_rebuild(
    corpus_id: List[str] = typer.Option(
        [],
        "--corpus-id",
        help="Scope the rebuild to this collection (repeatable). Omit to rebuild every "
        "collection that currently carries a claim.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Recompute the Knowledge Graph collection-stats summary from claims.

    The summary (`graph_collection_stats` / `node_collection_membership` /
    `edge_collection_membership`) is what `agnes graph search`/`type-map`,
    the Library index, and the admin graph-counts card read instead of
    scanning every claim per request — kept current automatically by
    ingest. Run this once after upgrading to a version carrying this
    feature (the migration that creates the tables does not backfill
    them), or any time the numbers look stale for a specific collection.
    Also recomputes the per-SharePoint-ACL-set membership that SharePoint
    document mode reads for Library facets.
    """
    body: dict = {}
    if corpus_id:
        body["corpus_ids"] = list(corpus_id)
    resp = api_post("/api/admin/graph/stats/rebuild", json=body or None)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)

    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    typer.echo(f"Rebuilt collection-stats summary for {data.get('collections_rebuilt', 0)} collection(s).")
    acl_rebuilt = data.get("acl_membership_collections_rebuilt")
    if acl_rebuilt is not None:
        typer.echo(f"Rebuilt SharePoint ACL-set membership for {acl_rebuilt} collection(s).")


records_app = typer.Typer(help="Fill the Knowledge Graph from Source Records.")
admin_graph_app.add_typer(records_app, name="records")


@records_app.command("reconcile")
def records_reconcile(
    kind: str = typer.Option("", "--kind", help="Only this source kind: table, metric, artifact, skill or memory."),
    allow_large_delete: bool = typer.Option(
        False,
        "--allow-large-delete",
        help="Let a sweep delete more than its usual share of one kind's records. Needs --kind.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Run the record route's sweep now, and report what it did per source kind.

    The sweep also runs hourly. It compares each Source Record, such as a table, a
    metric or an artifact, with what the graph holds, writes what changed and removes what is gone. It stops
    a kind rather than delete more than a set share of it.
    """
    body: dict = {}
    if kind:
        body["kind"] = kind
    if allow_large_delete:
        body["allow_large_delete"] = True
    resp = api_post("/api/admin/graph/records/reconcile", json=body or None, timeout=600.0)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    for row in data.get("kinds", []):
        typer.echo(
            f"{row['kind']}: {row['status']} — {row['created']} created, {row['updated']} updated, "
            f"{row['unchanged']} unchanged, {row['deleted']} deleted, {row['errors']} errors, "
            f"{row['below_floor']} names too short to quote"
        )
        if row["status"] == "stopped_large_delete":
            typer.echo(
                f"  Stopped: it would delete {row['would_delete']} of {row['anchors']}. Check the source, then rerun "
                f"with --kind {row['kind']} --allow-large-delete if the removal is real."
            )


@records_app.command("remove")
def records_remove(
    kind: str = typer.Option(..., "--kind", help="The source kind to remove: skill or memory."),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Remove every Source Record of one kind, after its switch is turned off.

    While skill or memory records exist, an admin's graph reads stay on the slow path, even with
    graph.record_skills_memory off. Run this for both kinds to bring the fast path back. It refuses while
    that switch is on, and running it again changes nothing. The next sweep after the switch goes back on
    writes the records again, with no LLM call.
    """
    resp = api_post("/api/admin/graph/records/remove", json={"kind": kind}, timeout=600.0)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    typer.echo(
        f"{data['kind']}: {data['anchors_removed']} records removed, "
        f"collection {'removed' if data['collection_removed'] else 'already gone'}, "
        f"{data['orphans_deleted']} empty graph entries cleared"
    )


alias_provenance_app = typer.Typer(help="Record which document each Knowledge Graph alias came from.")
admin_graph_app.add_typer(alias_provenance_app, name="alias-provenance")


@alias_provenance_app.command("rebuild")
def alias_provenance_rebuild(
    corpus_id: List[str] = typer.Option(
        [],
        "--corpus-id",
        help="Scope the rebuild to this collection (repeatable). Omit to rebuild every collection.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Count what would be written, write nothing"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Record which document each existing fact-graph alias came from.

    Aliases written before this version carry only their collection. Under the
    Document model of SharePoint access, such an alias in a collection with
    SharePoint documents stays hidden until its document is known. Run this once
    after upgrading, before switching `sharepoint.read_model` to `document`.
    Aliases it cannot attribute are reported as unresolved.
    """
    body: dict = {"dry_run": dry_run}
    if corpus_id:
        body["corpus_ids"] = list(corpus_id)
    resp = api_post("/api/admin/graph/alias-provenance/rebuild", json=body)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)

    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    verb = "Would write" if data.get("dry_run") else "Wrote"
    typer.echo(
        f"{verb} {data.get('rows_written', 0)} alias provenance row(s) across "
        f"{data.get('collections', 0)} collection(s); {data.get('unresolved', 0)} unresolved."
    )
