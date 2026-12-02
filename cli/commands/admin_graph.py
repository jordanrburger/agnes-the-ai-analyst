"""`agnes admin graph stats rebuild` — fact-graph collection-stats summary
maintenance (TCRD-296 synthesis E.21).

Talks to the live server through `POST /api/admin/graph/stats/rebuild`.
Deliberately not MCP-exposed: an unscoped call recomputes every collection
in the graph, an operator decision no analyst query needs — see
`docs/api-reference.md` -> "Collection-stats summary rebuild".
"""

from __future__ import annotations

import json as json_lib
from pathlib import Path
from typing import List, Optional

import typer

from cli.client import api_get, api_post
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


collection_app = typer.Typer(help="Build the Knowledge Graph from a Collection's documents.")
admin_graph_app.add_typer(collection_app, name="collection")


@collection_app.command("extract")
def collection_extract(
    collection_id: str = typer.Argument(..., help="Collection id"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Extract facts from the documents of a Collection.

    For a Collection that no SharePoint connection feeds. Enqueues the same fact-extraction job a SharePoint connection uses, over
    the Collection's indexed documents: a document that is new or changed
    since its last extraction is read, the rest is skipped. Needs
    `extraction.facts.enabled` and `graph.enabled`, and stops at the daily
    spend cap. A Collection that a SharePoint connection feeds is refused:
    use `agnes admin sharepoint facts-extract` for it.

    The job runs in the extraction lane: it stays queued unless a worker
    serves that lane, either the `extraction-worker` service or a worker
    with `extraction` in `AGNES_WORKER_LANES`. A worker split from the app
    has more requirements: see the multi-process section of
    `docs/DEPLOYMENT.md`.

    Needs a full admin credential: the token a plain `agnes auth login` issues is
    narrowed and is refused. Use a full-surface personal access token, or run
    `agnes init --as-admin --server-url <url>` (add `--force` in a workspace
    that is already set up).
    """
    resp = api_post(f"/api/admin/graph/collections/{collection_id}/extract")
    if resp.status_code != 202:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    typer.echo(f"Enqueued fact extraction for {collection_id}: job {data.get('job_id')} ({data.get('status')}).")


records_app = typer.Typer(help="Fill the Knowledge Graph from Source Records.")
admin_graph_app.add_typer(records_app, name="records")


@records_app.command("reconcile")
def records_reconcile(
    kind: str = typer.Option(
        "", "--kind", help="Only this source kind: table, metric, artifact, organisation, skill or memory."
    ),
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
    kind: str = typer.Option(..., "--kind", help="The source kind to remove: skill, memory or organisation."),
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
    cleared = (
        "empty graph entries not cleared, because another sweep held the lock; a later sweep clears them"
        if data.get("orphan_sweep_skipped")
        else f"{data['orphans_deleted']} empty graph entries cleared"
    )
    typer.echo(
        f"{data['kind']}: {data['anchors_removed']} records removed, "
        f"collection {'removed' if data['collection_removed'] else 'already gone'}, {cleared}"
    )


organisations_app = typer.Typer(help="Review the Organisations the Entity List could not settle.")
admin_graph_app.add_typer(organisations_app, name="organisations")


@organisations_app.command("review")
def organisations_review(
    limit: int = typer.Option(200, "--limit", help="Show at most this many entries per list."),
    plan_out: Optional[Path] = typer.Option(
        None, "--plan-out", dir_okay=False, help="Write the proposed merges as a plan for `agnes admin graph merge`."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Show what the Entity List could not settle, and write nothing.

    A name that matches two or more rows links to neither: correct the rows, and the next sweep re-derives the
    links. An Organisation from other evidence whose name matches no row is a name seen but not on the list. One
    that matches exactly one row is proposed as a merge; `--plan-out` writes those as a plan to review and pass to
    `agnes admin graph merge --plan`.

    This reads the server only: the graph and its review are server app-state, never pulled locally. It answers for
    you, so it needs read access to the list table and shows only the names and sources you may read.
    """
    resp = api_get("/api/admin/graph/organisations/review", params={"limit": limit}, timeout=600.0)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)
    data = resp.json()
    if plan_out is not None:
        plan = {
            "merges": [
                {
                    "canonical_id": entry["canonical_id"],
                    "merged": [{"id": entry["merged_id"], "disjoint": True, "allow_disjoint": False}],
                }
                for entry in data["proposed_merges"]
            ]
        }
        plan_out.write_text(json_lib.dumps(plan, indent=2) + "\n", encoding="utf-8")
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    if data["refusal"]:
        typer.echo(f"Entity List: {data['table'] or 'none'} is refused ({data['refusal']}); nothing is linked.")
        typer.echo("source: server")
        return
    state = "on" if data["enabled"] else "off (graph.record_organisations)"
    typer.echo(f"Entity List {data['table']}: {data['rows']} rows, sweep {state}.")
    if data["names_too_short"]:
        typer.echo(f"  {data['names_too_short']} names are too short to match and are never linked.")
    typer.echo(f"Matching several rows ({len(data['ambiguous'])}):")
    for entry in data["ambiguous"]:
        where = ", ".join(entry["mentioned_by"]) or ", ".join(entry["names"])
        typer.echo(f"  {entry['name'] or entry['node_id']}: rows {', '.join(entry['row_ids'])} — {where}")
    typer.echo(f"Names seen but not on the list ({len(data['names_seen'])}):")
    for entry in data["names_seen"]:
        typer.echo(f"  {entry['node_id']}: {', '.join(entry['names'])}")
    typer.echo(f"Proposed merges ({len(data['proposed_merges'])}):")
    for entry in data["proposed_merges"]:
        typer.echo(f"  {entry['merged_id']} -> {entry['canonical_id']}")
    if data["truncated"]:
        typer.echo(f"Some lists are cut at {limit} entries; rerun with a larger --limit to see the rest.")
    typer.echo("source: server")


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


MERGE_BATCH_SIZE = 50


def _flatten_plan(plan: dict) -> List[dict]:
    return [
        {
            "canonical_id": entry["canonical_id"],
            "merged_id": merged["id"],
            "allow_disjoint": bool(merged.get("allow_disjoint")),
            "drop_internal_edges": bool(merged.get("drop_internal_edges")),
            "keep_canonical_attr_values": bool(merged.get("keep_canonical_attr_values")),
        }
        for entry in plan.get("merges", [])
        for merged in entry.get("merged", [])
    ]


@admin_graph_app.command("merge")
def graph_merge(
    plan: Path = typer.Option(..., "--plan", exists=True, dir_okay=False, help="A reviewed plan file"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report what each merge would do, write nothing"),
    batch_size: int = typer.Option(MERGE_BATCH_SIZE, "--batch-size", min=1, max=100, help="Merges per request"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Merge duplicate Knowledge Graph nodes from a reviewed plan.

    Build the plan with scripts/facts_merge_plan.py and review it first. Each
    merge runs on its own, so it is safe to stop and run again: merges already
    applied are skipped. It stops at the next merge if a facts-extraction pass
    starts. Stop extraction workers before a real run. Needs the
    graph_merge_tools switch on and a full-surface admin credential: run
    `agnes auth elevate` first.
    """
    try:
        entries = _flatten_plan(json_lib.loads(plan.read_text(encoding="utf-8")))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        typer.echo(f"Could not read the plan {plan}: {exc}", err=True)
        raise typer.Exit(1) from exc

    results: List[dict] = []
    totals = {"merged": 0, "skipped": 0, "refused": 0}
    stopped_by: Optional[dict] = None
    for start in range(0, len(entries), batch_size):
        resp = api_post(
            "/api/admin/graph/merges/apply",
            json={"merges": entries[start : start + batch_size], "dry_run": dry_run},
            timeout=600.0,
        )
        if resp.status_code == 409 and isinstance(resp.json().get("detail"), dict):
            stopped_by = resp.json()["detail"]
            break
        if resp.status_code != 200:
            typer.echo(render_error(resp.status_code, resp.json()), err=True)
            raise typer.Exit(1)
        data = resp.json()
        results.extend(data["results"])
        for key, value in data["totals"].items():
            totals[key] += value
        if data.get("extraction_in_flight") and start == 0:
            typer.echo(f"Note: {data['extraction_in_flight']['message']} A real run would stop here.", err=True)
        if data.get("stopped_by"):
            stopped_by = data["stopped_by"]
            break

    not_attempted = len(entries) - len(results)
    if as_json:
        typer.echo(
            json_lib.dumps(
                {
                    "dry_run": dry_run,
                    "results": results,
                    "totals": totals,
                    "stopped_by": stopped_by,
                    "not_attempted": not_attempted,
                },
                indent=2,
            )
        )
        if stopped_by:
            raise typer.Exit(1)
        return
    for row in results:
        label = f"{row['merged_id']} -> {row['canonical_id']}"
        if row["status"] == "merged":
            counts = row["counts"]
            typer.echo(
                f"{'would merge' if dry_run else 'merged'} {label}: {counts['claims_moved']} claim(s) moved, "
                f"{counts['edges_moved']} edge(s) moved, {counts['edges_collapsed']} edge(s) collapsed, "
                f"{counts['internal_edges_dropped']} edge(s) dropped"
            )
        elif row["status"] == "skipped":
            typer.echo(f"skipped {label}: already applied ({row.get('merge_id')})")
        else:
            typer.echo(f"refused {label}: {row['reason']}: {row.get('message', '')}")
    verb = "Would merge" if dry_run else "Merged"
    typer.echo(f"{verb} {totals['merged']}, skipped {totals['skipped']}, refused {totals['refused']}.")
    if stopped_by:
        typer.echo(
            f"Stopped: {stopped_by.get('message', stopped_by.get('reason'))} {not_attempted} merge(s) not attempted. "
            "Run the same plan again once extraction has finished.",
            err=True,
        )
        raise typer.Exit(1)


@admin_graph_app.command("merges")
def graph_merges(
    limit: int = typer.Option(50, "--limit", min=1, max=200, help="How many to show"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List past Knowledge Graph merges and separations.

    Merges live on the server and are never pulled locally, so there is
    nothing to scope. Text output ends with `source: server`. Needs a
    full-surface admin credential: run `agnes auth elevate` first.
    """
    resp = api_get("/api/admin/graph/merges", params={"limit": limit})
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    for row in data["data"]:
        state = f"undone by {row['undone_by']}" if row["undone_at"] else "applied"
        typer.echo(
            f"{row['id']}  {row['kind']:<8}  {row['merged_id']} -> {row['canonical_id']}  "
            f"{row['type']}  {row['applied_at']}  {state}"
        )
    typer.echo("source: server")


@admin_graph_app.command("undo")
def graph_undo(
    merge_id: str = typer.Argument(..., help="The id shown by `agnes admin graph merges`"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Undo one Knowledge Graph merge or separation.

    A merged node comes back under a new id. Undo the newest change to a node
    first. Evidence whose document has since gone is reported, not restored.
    Needs a full-surface admin credential: run `agnes auth elevate` first.
    """
    resp = api_post(f"/api/admin/graph/merges/{merge_id}/undo", timeout=300.0)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    typer.echo(
        f"Undid {merge_id}: {data['aliases_restored']} alias(es), {data['claims_restored']} claim(s) restored, "
        f"{data['claims_gone']} gone."
    )
    if data.get("restored_node_id"):
        typer.echo(
            f"Node is back as {data['restored_node_id']}: {data['edges_restored']} edge(s) restored, "
            f"{data['edges_gone']} gone."
        )


@admin_graph_app.command("separate")
def graph_separate(
    node_id: str = typer.Argument(..., help="The node to take evidence off"),
    alias: List[str] = typer.Option(..., "--alias", help="Alias to move to the new node (repeatable)"),
    claim_id: List[str] = typer.Option([], "--claim-id", help="Claim to move (repeatable)"),
    file_glob: Optional[str] = typer.Option(None, "--file-glob", help="Move claims from documents matching this glob"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report what would move, write nothing"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Move chosen claims and aliases off a node onto a new one.

    Choose claims with --claim-id or --file-glob. Claims on the node's edges
    cannot be divided automatically: they stay on the original and are reported.
    Needs a full-surface admin credential: run `agnes auth elevate` first.
    """
    body: dict = {"aliases": list(alias), "dry_run": dry_run}
    if claim_id:
        body["claim_ids"] = list(claim_id)
    if file_glob:
        body["file_glob"] = file_glob
    resp = api_post(f"/api/admin/graph/nodes/{node_id}/separate", json=body, timeout=300.0)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    verb = "Would move" if dry_run else "Moved"
    typer.echo(
        f"{verb} {data['claims_moved']} claim(s) and {data['aliases_moved']} alias(es); "
        f"{data['edge_claims_left']} claim(s) on edges left on the original."
    )
    if data.get("new_node_id"):
        typer.echo(f"New node {data['new_node_id']}, undo with {data['id']}.")
