"""`agnes admin sharepoint` — admin/ops triggers and status for SharePoint
connector maintenance, plus the split-a-large-site management pair below.

Thirteen surfaces:

  - ``extract`` — the manual crawl trigger with its per-run options
    (``--concurrency``, ``--timeout-s``, ``--resync``, ``--replan``,
    ``--force-reprocess``, ``--retry-failed``); CLI counterpart to
    ``POST /api/admin/sharepoint/connections/{connection_id}/extract`` —
    the same job the source card's "Run extraction now" button enqueues.
  - ``retry-empty`` — re-queues the connection's ``convert_empty`` backlog
    (documents that converted fine but carried no text — a scan, most
    commonly) for another pass, the targeted follow-up to turning
    ``extraction.scan_ocr.enabled`` on. CLI counterpart to
    ``POST /api/admin/sharepoint/connections/{connection_id}/extraction/
    retry-empty``.
  - ``facts-extract`` — the standalone fact-graph trigger.
  - ``facts reset --no-claims`` — the TCRD-296 gap #62 recovery surface: a
    facts-ledger entry a PRE-fix pass wrote as ``done`` despite carrying no
    claims in the fact graph is reset so the next pass re-extracts it. CLI
    counterpart to ``POST /api/admin/sharepoint/connections/{connection_id}
    /facts/reset-no-claims``.
  - ``scope bulk-add`` / ``scope list`` / ``connection clone`` — the CLI
    counterparts to
    ``POST /api/admin/sharepoint/connections/{connection_id}/scopes/bulk``,
    ``GET /api/admin/sharepoint/connections/{connection_id}/scopes``, and
    ``POST /api/admin/sharepoint/connections/{connection_id}/clone`` —
    the fast path for splitting one large SharePoint site across several
    connections, each with its own crawl and facts jobs, so they run in
    parallel: clone the source connection (same credential material, zero
    scopes), then bulk-add the split's folder paths onto each clone.
    ``scope bulk-add`` also takes ``--collection-id``/``--collection-name``
    to route every path it confirms to ONE shared collection instead of
    minting one per path, and ``--min-modified`` (TCRD-296 gap #80) to give
    every scope it creates its OWN "modified since" crawl filter. ``scope
    list`` shows each confirmed scope's effective filter — its own override,
    or the connection default it inherits.
  - ``collections consolidate`` — the after-the-fact fix when a site
    ALREADY ended up split across many per-scope collections: fold them
    into one target (dry-run preview by default, ``--execute`` for the
    real merge). ``--site`` widens the fold to every OTHER connection from
    the SAME site split in one call, refusing (``409
    sibling_crawl_running``) if any of them currently has a crawl in
    flight. CLI counterpart to ``POST /api/admin/sharepoint/
    connections/{connection_id}/collections/consolidate``.
  - ``shard-plan`` (2026-09-03 auto-parallel-crawl design §4.7) —
    read-only preview of the AUTOMATIC parallel crawl ``extract`` runs on
    its own for a large site: no ``--n`` to choose, no connections
    created. CLI counterpart to ``GET …/shard-plan``.
  - ``split-plan`` / ``split`` — **deprecated**, superseded by the
    automatic behaviour above; kept as the migration-window escape hatch.
    The MANUAL, admin-chosen-``--n`` version of the clone-then-bulk-add
    recipe right above: greedy-packs the site's top-level folders into
    ``--n`` groups of roughly equal document count (a live Graph Search
    count per folder, never a delta walk) and, on ``split``, creates all
    ``--n`` clones with their scopes in one call. Every part's scopes
    route to ONE shared collection by default
    (``--collection-id``/``--collection-name`` for an explicit target,
    ``--per-folder-collections`` to restore the old one-per-folder
    behaviour). CLI counterparts to ``GET …/split-plan`` (preview,
    read-only) and ``POST …/splits`` (apply, answers with a
    ``Deprecation: true`` response header).
  - ``runs`` — the extraction fleet dashboard (2026-09-02), from the
    terminal: is it on pace, is anything stuck, what is it costing, across
    every SharePoint connection at once. CLI counterpart to
    ``GET /api/admin/sharepoint/extraction/runs`` — the same endpoint
    ``/admin/extraction`` polls.
  - ``facts-config`` — a per-connection retry-policy/transport/provider
    override (cost-levers task, lever A): one high-value connection keeps
    the corrective retry ON while a long-tail connection runs with it OFF,
    or a connection is pinned to a specific LLM provider (e.g. off a
    workspace that hit its usage cap), set without an instance.yaml edit.
    CLI counterpart to
    ``PATCH /api/admin/sharepoint/connections/{connection_id}/extraction/
    facts-config``.
  - ``crawl-config`` — a per-connection age filter (a backfill run can crawl
    only what changed on/after a cutoff date instead of re-walking a whole
    multi-year corpus) AND, since D.16, this connection's own scheduled-
    sweep cadence (``off``/``instance``/a cadence string — see
    ``docs/sharepoint-extraction.md`` → *Keeping a site current*). CLI
    counterpart to
    ``PATCH /api/admin/sharepoint/connections/{connection_id}/extraction/
    crawl-config``.
  - ``completeness`` — "did we really get everything?" (TCRD-296 B.9):
    Graph Search's own document count per scope (and, for a single
    whole-drive scope, per top-level folder) against what actually landed
    in the corpus, with the crawl's own failed/empty/skipped/oversize
    reasons applied before calling a gap unexplained. CLI counterpart to
    ``GET /api/admin/sharepoint/connections/{connection_id}/extraction/
    completeness``.
  - ``acl map-site-group`` — map (or ``--unmap``) ONE SharePoint site group
    (Owners/Members/Visitors, or custom — not enumerable through the
    app-only Graph surface this connector uses) to one or more Agnes
    groups, read-modify-write against the connection's current map so a
    second mapping never clobbers the first. CLI counterpart to
    ``PATCH /api/admin/sharepoint/connections/{connection_id}/
    acl-site-group-map``.
  - ``acl-snapshot`` (TCRD-296 gap #79) — who SharePoint itself says can see
    each of this connection's scopes, captured periodically for EVERY scope
    regardless of ``access_mode`` — informational metadata, never Agnes
    access itself. CLI counterpart to
    ``GET /api/admin/sharepoint/connections/{connection_id}/acl-snapshot``.

The ACL-sync / subtree-sweep TRIGGERS stay admin-web-UI-only, an
established precedent (see CONTRIBUTING.md's "admin/scheduler maintenance
op" exemption class, `tests/test_documentation_api_triple_surface.py`) —
``extract``, ``retry-empty``, ``facts-extract`` and ``facts reset
--no-claims`` earn a CLI counterpart because an operator asking "how do we
re-read everything in this scope?", "how do we pick up what scan OCR can now
read?", "how do we get the fact graph populated with what we already have?"
or "how do we clear the no-claims backlog without opening the admin UI?"
needs an answer that does not require opening a browser (a support runbook,
a script run against a remote instance); all four are deliberately NOT
MCP-exposed — an agent-invokable tool that can kick off a full re-crawl, a
targeted re-conversion pass, an LLM pass over an entire corpus, or a mutation
that triggers a re-extraction spend on the next pass is a cost surface no
analyst query needs.
``runs`` earns one for the same reason a monitor does: an operator watching
a ~20-hour extraction over SSH has no browser open at all.
"""

from __future__ import annotations

import json
import re
import shlex
import time
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text

from cli.client import api_delete, api_get, api_patch, api_post, api_put
from cli.commands.admin_sharepoint_access import access_app, webhook_secret_app
from cli.commands.admin_sharepoint_labels import labels_app
from cli.lib.terminal_text import terminal_plain, terminal_row, terminal_text
from cli.lib.user_input import decode_user_text
from cli.query_hints import sharepoint_connection_not_found_hint

admin_sharepoint_app = typer.Typer(help="Maintain SharePoint connections: crawls, facts, splits and permissions.")
_SECTION_CRAWLS = "Crawls & facts"
_SECTION_REPORTS = "Extraction reports"
_SECTION_SPLITS = "Splitting large sites"
_SECTION_SETTINGS = "Connections & settings"
_SECTION_PERMISSIONS = "Document permissions"
scope_app = typer.Typer(help="Manage the scopes a SharePoint connection crawls.")
connection_app = typer.Typer(help="Manage SharePoint connections.")
collections_app = typer.Typer(help="Manage a connection's per-scope collections.")
acl_app = typer.Typer(help="Configure ACL mirroring for SharePoint connections.")
graph_app = typer.Typer(help="Maintain the Claim Extraction ledger.")
admin_sharepoint_app.add_typer(scope_app, name="scope", rich_help_panel=_SECTION_SETTINGS)
admin_sharepoint_app.add_typer(connection_app, name="connection", rich_help_panel=_SECTION_SETTINGS)
certificate_app = typer.Typer(help="Generate a SharePoint connection's certificate on the server.")
admin_sharepoint_app.add_typer(certificate_app, name="certificate", rich_help_panel=_SECTION_SETTINGS)
admin_sharepoint_app.add_typer(collections_app, name="collections", rich_help_panel=_SECTION_SETTINGS)
admin_sharepoint_app.add_typer(acl_app, name="acl", rich_help_panel=_SECTION_PERMISSIONS)
admin_sharepoint_app.add_typer(graph_app, name="facts", rich_help_panel=_SECTION_CRAWLS)
admin_sharepoint_app.add_typer(access_app, name="access", rich_help_panel=_SECTION_PERMISSIONS)
admin_sharepoint_app.add_typer(labels_app, name="labels", rich_help_panel=_SECTION_PERMISSIONS)
admin_sharepoint_app.add_typer(webhook_secret_app, name="webhook-secret", rich_help_panel=_SECTION_SETTINGS)
site_app = typer.Typer(help="Register, remove and list a connection's SharePoint sites by URL.")
admin_sharepoint_app.add_typer(site_app, name="site", rich_help_panel=_SECTION_SETTINGS)

# `runs` renders a nine-column table (connection through error). A default,
# terminal-detected width truncates every cell to a few characters when
# stdout isn't a real tty (piped output, the test runner) — a fixed, wide
# console keeps the fleet table readable regardless of where it's printed.
_console = Console(width=200)

_RETRY_MODES = ("off", "on_gate_fail", "always")
_PROVIDERS = ("inherit", "anthropic", "vertex")


def _fail(resp, hint: str | None = None) -> None:
    try:
        body = resp.json()
    except Exception:
        body = {}
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, str):
        msg = detail
    elif isinstance(detail, dict):
        # A structured detail carries the human line in `message` — dumping
        # the whole object would bury it in escaped JSON, the one thing
        # this branch exists to avoid. Same reader as `admin_digest.py`'s
        # own `_fail`.
        msg = detail.get("message") or detail.get("error") or json.dumps(detail)
    elif detail is not None:
        msg = json.dumps(detail)
    else:
        msg = resp.text or f"HTTP {resp.status_code}"
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    server_hint = detail.get("hint") if isinstance(detail, dict) else None
    for line in (hint, server_hint):
        if isinstance(line, str) and line:
            typer.echo(line, err=True)
    raise typer.Exit(1)


def _invalid_group_ids_hint(resp, mapping: dict[str, list[str]], edited: str | None, connection_id: str) -> str | None:
    """What to do about a ``400 invalid_group_id`` from the site-group-map
    PATCH.

    That endpoint re-validates the WHOLE map, so an entry mapped to an Agnes
    group that has since been deleted fails every later call, and the bare
    error code never says which entry. ``mapping`` is what this call sent, so
    it can name the site group holding each unknown id. ``edited`` is the site
    group this call just wrote (``None`` for ``--unmap``): its ids came from
    ``--group``, not from the stored map.

    One stale entry is dropped with ``--unmap``. Several cannot be: a call
    changes one site group and the server validates the whole map, so each
    call is rejected for the others. The admin page's "Map site groups…"
    form sends the whole map in one request and drops groups that no longer
    exist, so that is what several stale entries are pointed at. ``None``
    for any other error, and for a server that does not list the ids.
    """
    try:
        body = resp.json()
    except ValueError:
        return None
    detail = body.get("detail") if isinstance(body, dict) else None
    if resp.status_code != 400 or not isinstance(detail, dict):
        return None
    if detail.get("error") != "invalid_group_id":
        return None
    ids = detail.get("group_ids")
    unknown = [gid for gid in ids if isinstance(gid, str)] if isinstance(ids, list) else []
    lines: list[str] = []
    typed = [gid for gid in mapping.get(edited, []) if gid in unknown] if edited else []
    if typed:
        lines.append(
            f"  --group names Agnes group(s) that do not exist: {', '.join(typed)} "
            "(ids: `agnes admin group list --json`)"
        )
    stale = {
        site_group: [gid for gid in group_ids if gid in unknown]
        for site_group, group_ids in mapping.items()
        if site_group != edited and any(gid in unknown for gid in group_ids)
    }
    for site_group, gone in stale.items():
        name = shlex.quote(site_group)
        lines.append(f"  Site group {name} maps Agnes group(s) that no longer exist: {', '.join(gone)}")
    if len(stale) == 1:
        name = shlex.quote(next(iter(stale)))
        lines.append(
            f"  Drop it: agnes admin sharepoint acl map-site-group {connection_id} --site-group {name} --unmap"
        )
    if stale:
        together = (
            'clear them together with "Map site groups…" on this connection in Admin > Data sources '
            "(/admin/data-sources), then Save"
        )
        if len(stale) > 1:
            lines.append(
                "  A call changes one site group and the server validates the whole map, "
                f"so these cannot be dropped one at a time: {together}."
            )
        else:
            lines.append(f"  If that fails again for another site group, several are stale: {together}.")
    held = {gid for group_ids in mapping.values() for gid in group_ids}
    elsewhere = [gid for gid in unknown if gid not in held]
    if elsewhere:
        lines.append(f"  The server also reports unknown group id(s): {', '.join(elsewhere)}")
    return "\n".join(lines) or None


@admin_sharepoint_app.command("extract", rich_help_panel=_SECTION_CRAWLS)
def extract(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    concurrency: Optional[int] = typer.Option(
        None,
        "--concurrency",
        min=1,
        max=16,
        help="Files of one delta page pipelined at once for this run (1 = sequential). "
        "Default: the configured extraction.crawler.concurrency.",
    ),
    timeout_s: Optional[int] = typer.Option(
        None,
        "--timeout-s",
        min=0,
        max=86400,
        help="Hard ceiling for this one run, seconds (0 = unbounded). Default: the configured extraction.timeout_s.",
    ),
    resync: bool = typer.Option(
        False,
        "--resync",
        help="Drop the persisted deltaLinks and item-failure queue first, so every drive "
        "re-enumerates from scratch. Already-ingested files are NOT re-downloaded (cTags "
        "are kept) — the recovery path for a connection whose change cursor ran past "
        "documents it never ingested.",
    ),
    force_reprocess: bool = typer.Option(
        False,
        "--force-reprocess",
        help="Re-read every file in scope, ignoring the change cursor AND the per-file cTags "
        "for this run only: every document is re-downloaded, re-converted and re-ingested "
        "(and re-extracted, when fact extraction is on). Costs a full crawl. Nothing is "
        "written to the crawl state up front, so an interrupted run resumes as before.",
    ),
    retry_failed: bool = typer.Option(
        False,
        "--retry-failed",
        help="Give every item this connection's own failure queue already knows about one "
        "more chance — including ones already given up on after repeated failures — "
        "without a full --resync. The targeted recovery for a handful of permanently-stuck "
        "documents (a conversion crash, a transient download error). This run's ordinary "
        "incremental delta walk still runs afterward, unaffected.",
    ),
    retry_empty: bool = typer.Option(
        False,
        "--retry-empty",
        help="Re-queue this connection's convert_empty backlog for conversion — the same "
        "replay `agnes admin sharepoint retry-empty` triggers, offered here so one command "
        "can combine it with the other options above. Useful right after turning scan OCR "
        "on: a file that converted fine but carried no text otherwise stays skipped forever, "
        "since Graph's delta feed never re-offers an unchanged item.",
    ),
    force_replan: bool = typer.Option(
        False,
        "--replan",
        help="On a site large enough to auto-shard, re-plan from scratch instead of reusing "
        "the connection's persisted shard plan — WITHOUT touching any cursor (unlike "
        "--resync, every drive still resumes incrementally). For re-balancing shards after "
        "the site's own shape changed enough that the old plan no longer fits well. A no-op "
        "on a connection too small to shard, or on a DuckDB-backed instance.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Run the built-in crawl for this connection now.

    Enqueues the ``corpus-extraction`` job — the same job the source card's
    "Run extraction now" button triggers — with the SAME per-run options
    that card offers. Every option is for this run only; nothing here
    changes a configured value.

    Refuses with a clear reason rather than a bare HTTP error: ``409
    extraction_disabled`` (``sharepoint.enabled`` is off), ``409
    extraction_dependencies_missing`` (the ``extraction`` extra is not
    installed), ``409 extraction_already_running`` (a run is already
    queued/running for this connection), ``404`` (unknown or non-SharePoint
    connection id).
    """
    payload: dict = {}
    if concurrency is not None:
        payload["concurrency"] = concurrency
    if timeout_s is not None:
        payload["timeout_s"] = timeout_s
    if resync:
        payload["resync"] = True
    if force_replan:
        payload["force_replan"] = True
    if force_reprocess:
        payload["force_reprocess"] = True
    if retry_failed:
        payload["retry_failed"] = True
    if retry_empty:
        payload["retry_empty"] = True

    resp = api_post(
        f"/api/admin/sharepoint/connections/{connection_id}/extract",
        json=payload or None,
    )
    if resp.status_code != 202:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    # `queued_count` only rides the response with `--retry-failed` and/or
    # `--retry-empty` — the combined size of the failure/empty backlogs this
    # run is about to replay, read from the persisted crawl state before the
    # job was enqueued. Absent for a plain trigger, `--resync`, or
    # `--force-reprocess`, same as the API.
    suffix = f", queued_count: {body['queued_count']}" if "queued_count" in body else ""
    typer.echo(f"Enqueued corpus-extraction job {body.get('job_id')} (status: {body.get('status')}{suffix})")


@admin_sharepoint_app.command("retry-empty", rich_help_panel=_SECTION_CRAWLS)
def retry_empty(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Re-queue documents that converted with no text for another pass.

    Re-queue this connection's ``convert_empty`` backlog — documents that
    converted fine but carried no text (a scan with no text layer, most
    commonly) — for another conversion pass.

    CLI counterpart to ``POST /api/admin/sharepoint/connections/
    {connection_id}/extraction/retry-empty``: enqueues the SAME
    ``corpus-extraction`` job ``extract`` does, with ``retry_empty: true``
    added, so the run replays exactly that backlog before its ordinary
    incremental delta walk. The targeted follow-up for "I just turned
    ``extraction.scan_ocr.enabled`` on, will it now read what used to come
    back blank?" — no full ``--resync`` needed.

    Prints ``queued_count`` — how many backlog items this run is about to
    replay, read from the connection's persisted crawl state before the job
    is enqueued. ``0`` is a normal, successful answer: the run still
    completes, it simply has nothing to replay.

    Refuses with a clear reason rather than a bare HTTP error: ``409
    extraction_disabled`` (``sharepoint.enabled`` is off), ``409
    extraction_dependencies_missing`` (the ``extraction`` extra is not
    installed), ``409 extraction_already_running`` (a run — an ordinary
    trigger or another retry-empty — is already queued/running for this
    connection), ``404`` (unknown or non-SharePoint connection id).
    """
    resp = api_post(f"/api/admin/sharepoint/connections/{connection_id}/extraction/retry-empty")
    if resp.status_code != 202:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(
        f"Enqueued corpus-extraction job {body.get('job_id')} (status: {body.get('status')}, "
        f"queued_count: {body.get('queued_count')})"
    )


def _reread_conflict_detail(resp: Any) -> Dict[str, Any]:
    try:
        body = resp.json()
    except ValueError:
        return {}
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail if isinstance(detail, dict) else {}


@admin_sharepoint_app.command("facts-extract", rich_help_panel=_SECTION_CRAWLS)
def facts_extract(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    doc_id: List[str] = typer.Option(
        [], "--doc-id", help="Narrow the pass to this document's source_doc_id (repeatable)"
    ),
    timeout_s: Optional[int] = typer.Option(
        None,
        "--timeout-s",
        help="Hard ceiling for this one run, seconds (0 = unbounded). Default: the configured "
        "extraction.facts.run_timeout_s.",
    ),
    reread: bool = typer.Option(
        False,
        "--reread",
        help="Read again every document extracted under an older model, prompt or ontology. Shows the document "
        "count and estimated cost, then asks before starting.",
    ),
    yes: bool = typer.Option(False, "--yes", help="With --reread: start without asking, after showing the count."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Build the Knowledge Graph over the already-indexed corpus, without a crawl.

    Build the fact graph over this connection's ALREADY-INDEXED corpus,
    without running a crawl first.

    Enqueues the ``sharepoint-facts-extraction`` job — the same job a "run
    facts extraction now" click on the admin source card triggers, and the
    ONLY way to (re)build the graph over documents already sitting in a
    collection: previously the sole trigger was chained onto a crawl's own
    tail, so populating the graph over an existing corpus meant re-running
    an entire crawl just to reach it.

    Refuses with a clear reason rather than a bare HTTP error: ``409
    facts_extraction_disabled`` (``extraction.facts.enabled`` or
    ``graph.enabled`` is off), ``409 facts_extraction_already_running`` (one
    is already queued/running for this connection), ``404`` (unknown or
    non-SharePoint connection id).

    With ``--doc-id`` it runs while ``extraction.facts.enabled`` is off, and
    reads only those documents. With ``--reread`` it needs the switch on.
    """
    payload: dict = {}
    if doc_id:
        payload["doc_ids"] = list(doc_id)
    if timeout_s is not None:
        payload["timeout_s"] = timeout_s

    if reread:
        payload["reread"] = True
    resp = api_post(f"/api/admin/sharepoint/connections/{connection_id}/facts-extract", json=payload or None)
    if reread and resp.status_code == 409:
        detail = _reread_conflict_detail(resp)
        if detail.get("error") == "facts_reread_confirmation_required":
            documents = int(detail.get("documents") or 0)
            typer.echo(detail.get("message"))
            if not documents:
                return
            cost = detail.get("estimated_cost_usd")
            typer.echo(f"Estimated cost: {'unknown, no cost history yet' if cost is None else f'${cost:.2f}'}")
            if not yes and not typer.confirm(f"Read {documents} documents?"):
                raise typer.Exit(1)
            resp = api_post(
                f"/api/admin/sharepoint/connections/{connection_id}/facts-extract",
                json={**payload, "confirm_documents": documents},
            )
    if resp.status_code != 202:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Enqueued sharepoint-facts-extraction job {body.get('job_id')} (status: {body.get('status')})")


@admin_sharepoint_app.command("facts-prune-excluded", rich_help_panel=_SECTION_CRAWLS)
def facts_prune_excluded(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Count the excluded files and their claims; write nothing."),
    batch: int = typer.Option(2000, "--batch", min=1, max=20000, help="Files whose claims one request deletes."),
    sweep_limit: int = typer.Option(
        20000, "--sweep-limit", min=1, max=200000, help="Orphaned edges and nodes one request removes."
    ),
    once: bool = typer.Option(False, "--once", help="Send one request instead of repeating until done."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Remove fact-graph evidence from documents the exclude paths keep out.

    Deletes the claims of every document matching the connection's
    ``exclude_paths`` (set with ``facts-config --exclude-path``), then removes
    the nodes and edges left with no evidence, in bounded requests until none
    are left; it can be stopped and run again. ``--dry-run`` only counts. In a
    collection other connections route into, only what all exclude goes. A file
    whose claims a kept identical copy relies on stays, as files_kept_for_copy.

    Needs the ``facts_exclude_paths`` switch (``404`` while it is off) and at
    least one exclude path (``409 facts_exclude_paths_empty``). Refuses while
    a facts-extraction pass runs or a submitted batch is still being
    collected for any connection feeding a pruned collection.
    """
    totals = {"files_pruned": 0, "claims_deleted": 0, "edges_swept": 0, "nodes_swept": 0}
    while True:
        resp = api_post(
            f"/api/admin/sharepoint/connections/{connection_id}/facts/prune-excluded",
            json={"dry_run": dry_run, "max_files": batch, "sweep_limit": sweep_limit},
            timeout=600.0,
        )
        if resp.status_code != 200:
            _fail(resp)
        body = resp.json()
        if dry_run:
            if as_json:
                typer.echo(json.dumps(body, indent=2))
                return
            skipped = body.get("shared_collections_skipped")
            why = " (another connection has no exclude paths, so nothing there can match)" if skipped else ""
            typer.echo(
                f"[dry run] patterns={body.get('patterns')} files_excluded={body.get('files_excluded')} "
                f"files_with_claims={body.get('files_with_claims')} claims={body.get('claims')} "
                f"files_kept_for_copy={body.get('files_kept_for_copy')} "
                f"claims_kept_for_copy={body.get('claims_kept_for_copy')} "
                f"shared_collections_skipped={skipped}{why}"
            )
            return
        for key in totals:
            totals[key] += int(body.get(key) or 0)
        if as_json:
            typer.echo(json.dumps(body))
        else:
            typer.echo(
                f"pruned_files={body.get('files_pruned')} claims_deleted={body.get('claims_deleted')} "
                f"more_files={body.get('more_files')} "
                f"edges_swept={body.get('edges_swept')} nodes_swept={body.get('nodes_swept')}"
            )
        if once or body.get("done"):
            break
        if body.get("sweep_skipped"):
            time.sleep(5)
    if not as_json:
        state = "done" if body.get("done") else "stopped after one request"
        kept = (
            f" files_kept_for_copy={body.get('files_kept_for_copy')} claims_kept_for_copy={body.get('claims_kept_for_copy')}"
            if body.get("done")
            else ""
        )
        typer.echo(
            f"{state}: files_pruned={totals['files_pruned']} claims_deleted={totals['claims_deleted']} "
            f"edges_swept={totals['edges_swept']} nodes_swept={totals['nodes_swept']}{kept}"
        )


@graph_app.command("reset")
def facts_reset(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    no_claims: bool = typer.Option(
        False,
        "--no-claims",
        help=(
            "Reset ledger entries marked done that carry no claims in the fact graph "
            "(TCRD-296 gap #62) — required today, the only reset mode this command supports."
        ),
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Compute and report without writing anything back."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Reset a facts-ledger entry wrongly marked done so it is extracted again.

    Recovery surface for a facts-ledger entry a PRE-fix pass wrote as
    ``done`` despite never landing a single claim in the fact graph — an
    ingest refusal, or a rejected/deferred citation, that happened AFTER the
    ledger's optimistic write. Left alone, the ledger's ``is_up_to_date``
    check treats ``done`` as current forever, so the next pass never
    revisits it.

    CLI counterpart to ``POST /api/admin/sharepoint/connections/
    {connection_id}/facts/reset-no-claims``. Every candidate — ``done``,
    facts extracted, no claim recorded yet — is checked against the REAL
    fact graph and sorted into three outcomes: already has a claim (left
    alone); a TCRD-241 duplicate copy whose SIBLING carries the claim
    (backfilled with a ``claims_on_file_id`` marker, never reset); or
    genuinely missing (the ledger entry is removed so the next pass
    re-derives and re-extracts it — cache-served, so this costs no
    additional model call once the original extraction already produced a
    usable reply).

    ``--no-claims`` names WHICH class of ledger corruption to reset —
    required (the only mode this command supports today), kept explicit so
    a future second mode never silently changes what a bare ``reset`` does.

    Refuses with a clear reason rather than a bare HTTP error: ``409
    facts_extraction_running`` (a facts-extraction pass currently holds this
    connection's facts-pass lock), ``404`` (unknown or non-SharePoint
    connection id).
    """
    if not no_claims:
        typer.echo("Specify what to reset: --no-claims", err=True)
        raise typer.Exit(code=1)

    resp = api_post(
        f"/api/admin/sharepoint/connections/{connection_id}/facts/reset-no-claims",
        json={"dry_run": dry_run},
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    prefix = "[dry run] " if body.get("dry_run") else ""
    typer.echo(
        f"{prefix}candidates={body.get('candidates', 0)} "
        f"reset={len(body.get('reset') or [])} "
        f"duplicates_recorded={len(body.get('duplicates_recorded') or {})} "
        f"already_had_claims={body.get('already_had_claims', 0)} "
        f"unmapped={len(body.get('unmapped') or [])}"
    )


@scope_app.command("bulk-add")
def scope_bulk_add(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    paths_file: Optional[Path] = typer.Option(
        None,
        "--paths-file",
        help='JSON file: a list of folder paths, or {"paths": [...]}. Combined with any --path.',
    ),
    path: List[str] = typer.Option(
        [],
        "--path",
        help="One folder path to add, admin-typed (e.g. 'Folder A/Sub'; '/' adds the whole library) — repeatable",
    ),
    drive_id: Optional[str] = typer.Option(
        None,
        "--drive-id",
        help="Graph drive id — required unless this connection already has a scope with one set",
    ),
    collection_id: Optional[str] = typer.Option(
        None,
        "--collection-id",
        help=(
            "Route every scope THIS call creates to an EXISTING, live collection instead of "
            "minting one per path — mutually exclusive with --collection-name."
        ),
    ),
    collection_name: Optional[str] = typer.Option(
        None,
        "--collection-name",
        help=(
            "Mint ONE new collection with this name and route every scope THIS call creates to "
            "it — mutually exclusive with --collection-id."
        ),
    ),
    min_modified: Optional[str] = typer.Option(
        None,
        "--min-modified",
        help=(
            "Only crawl documents modified on/after this date (YYYY-MM-DD), stored as every scope "
            "THIS call creates' OWN filter — a bulk default (TCRD-296 gap #80). Omit to have each "
            "new scope inherit the connection-wide `crawl-config` default."
        ),
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Confirm many folder paths as scopes in one call.

    Confirm many folder paths as scopes in one call — the fast path for
    splitting one large SharePoint site across several connections, each
    with its own crawl and facts jobs, so they run in parallel (pair with
    ``agnes admin sharepoint connection clone`` above).

    Never all-or-nothing: every path is resolved and reported independently
    — created, skipped (a path already present on this connection), or
    failed (Graph could not resolve it: not found / forbidden). Exits 0 as
    long as the call itself succeeded, even when some paths failed —
    inspect the per-path breakdown (``--json`` for the full detail) rather
    than the exit code.

    A split site otherwise forks across as many collections as there are
    confirmed scopes — one bulk-add call per connection, one collection per
    path. ``--collection-id``/``--collection-name`` route every scope THIS
    call creates to ONE shared collection instead; the SAME
    ``--collection-id`` across several bulk-add calls (one per connection
    in the split) grows one collection for the whole site.

    When three or more, and at least half, of one folder's subfolders are
    scopes after the call, a suggestion line names the parent folder: a
    scope on it also covers subfolders created later.
    """
    if collection_id and collection_name:
        typer.echo("Error: --collection-id and --collection-name are mutually exclusive", err=True)
        raise typer.Exit(1)

    if min_modified is not None:
        try:
            date.fromisoformat(min_modified)
        except ValueError:
            typer.echo(f"Error: --min-modified must be an ISO YYYY-MM-DD date, got {min_modified!r}", err=True)
            raise typer.Exit(1) from None

    paths: List[str] = list(path)
    if paths_file is not None:
        try:
            raw = json.loads(decode_user_text(paths_file))
        except (OSError, ValueError) as exc:
            typer.echo(f"Error: could not read {paths_file}: {exc}", err=True)
            raise typer.Exit(1) from exc
        if isinstance(raw, dict):
            raw = raw.get("paths")
        if not isinstance(raw, list):
            typer.echo(f'Error: {paths_file} must be a JSON list of paths, or {{"paths": [...]}}', err=True)
            raise typer.Exit(1)
        paths.extend(str(p) for p in raw)

    if not paths:
        typer.echo("Error: no paths given — pass --path (repeatable) and/or --paths-file", err=True)
        raise typer.Exit(1)

    body: dict = {"paths": paths}
    if drive_id:
        body["drive_id"] = drive_id
    if collection_id:
        body["collection_id"] = collection_id
    if collection_name:
        body["collection"] = {"name": collection_name}
    if min_modified:
        body["min_modified"] = min_modified

    resp = api_post(f"/api/admin/sharepoint/connections/{connection_id}/scopes/bulk", json=body)
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    typer.echo(f"Created {len(result['created'])}, skipped {len(result['skipped'])}, failed {len(result['failed'])}")
    for entry in result["failed"]:
        typer.echo(f"  failed: {entry['path']} ({entry['reason']})")
    for entry in result["skipped"]:
        typer.echo(f"  skipped: {entry['path']} (already present as {entry['source_scope_id']})")
    for proposal in result.get("parent_scope_proposals") or []:
        parent = proposal["parent_path"] or "the whole library"
        typer.echo(
            f"Suggestion: {proposal['scoped_folders']:,} of the {proposal['folders']:,} folders in {parent} are "
            "scopes. A scope on the parent folder covers all of them and folders created later; "
            f'add it with --path "{proposal["parent_path"] or "/"}" and remove the subfolder scopes, unless they need '
            "different groups."
        )


@scope_app.command("list")
def scope_list(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List this connection's confirmed scopes with their crawl filters.

    Every confirmed scope on this connection — path, collection, and its
    "modified since" crawl filter (TCRD-296 gap #80): the scope's OWN
    override when it has one, else the connection-wide default it inherits
    (``(default)``), else ``-`` for no filter at all. CLI counterpart to
    ``GET /api/admin/sharepoint/connections/{connection_id}/scopes``.
    """
    resp = api_get(f"/api/admin/sharepoint/connections/{connection_id}/scopes")
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return

    items = result.get("items") or []
    table = Table(title=f"SharePoint scopes ({len(items)})")
    table.add_column("source_scope_id")
    table.add_column("display_path")
    table.add_column("collection")
    table.add_column("min_modified")
    for item in items:
        mm = item.get("min_modified") or {}
        value = mm.get("value")
        source = mm.get("source")
        if not value:
            mm_cell = "-"
        elif source == "scope":
            mm_cell = f"since {value}"
        else:
            mm_cell = f"since {value} (default)"
        collection = item.get("collection") or {}
        table.add_row(
            *terminal_row(
                item.get("source_scope_id"),
                item.get("display_path"),
                collection.get("name") or "-",
                mm_cell,
            )
        )
    _console.print(table)


@connection_app.command("clone")
def connection_clone(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id to clone"),
    name: str = typer.Option(..., "--name", help="Name for the new sibling connection"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Create a sibling connection with the same credentials and no scopes.

    Create a sibling SharePoint connection wired to the SAME credential
    material as ``connection_id`` (tenant/client identity, and the
    certificate/client-secret — a vault-stored one is copied verbatim,
    never decrypted; an env-var-sourced one resolves on its own, nothing to
    copy), with zero scopes. Pair with ``agnes admin sharepoint scope
    bulk-add`` to populate the clone with its own slice of the split.

    ``409 connection_name_exists`` if ``--name`` is already taken; ``404``
    for an unknown or non-SharePoint connection id.
    """
    resp = api_post(f"/api/admin/sharepoint/connections/{connection_id}/clone", json={"name": name})
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Cloned {connection_id} -> {body.get('id')} ({body.get('name')})")
    if body.get("secret_copied"):
        typer.echo("Vault secret copied — the clone is ready to crawl.")
    else:
        typer.echo("No vault secret to copy (source resolves its certificate from an env var).")


_CER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.cer$")


def _cer_target(out: Optional[Path], suggested: Any, connection_id: str) -> Path:
    if out is not None:
        return out
    name = Path(str(suggested or "")).name
    if _CER_NAME.match(name):
        return Path(name)
    return Path(f"agnes-sharepoint-{re.sub(r'[^A-Za-z0-9_-]+', '-', connection_id)[:60]}.cer")


def _refuse_existing(target: Path) -> None:
    typer.echo(
        f"{terminal_plain(str(target))} already exists. Pass --force to overwrite it, or --out to pick another file.",
        err=True,
    )
    raise typer.Exit(1)


def _free_path(target: Path) -> Path:
    candidate = target
    number = 2
    while candidate.exists():
        candidate = target.with_name(f"{target.stem}-{number}{target.suffix}")
        number += 1
    return candidate


def _write_cer(target: Path, pem: str, force: bool) -> None:
    try:
        with target.open("w" if force else "x", encoding="utf-8") as handle:
            handle.write(pem)
    except FileExistsError:
        _refuse_existing(target)


def _echo_certificate(target: Path, thumbprint: Any, not_after: Any) -> None:
    typer.echo(f"Wrote the public certificate to {terminal_plain(str(target))}")
    typer.echo(f"Thumbprint: {terminal_plain(thumbprint)}  (expires {terminal_plain(not_after)})")


@certificate_app.command("generate")
def certificate_generate(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    out: Optional[Path] = typer.Option(None, "--out", help="Where to write the public certificate (.cer)"),
    replace: bool = typer.Option(False, "--replace", help="Replace the credential this connection already has"),
    yes: bool = typer.Option(False, "--yes", help="Replace without asking"),
    force: bool = typer.Option(False, "--force", help="Overwrite the local .cer file if it exists"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Generate the connection's certificate on the server; the key never leaves it.

    Writes only the public certificate (.cer) for the client's IT to upload to
    the Entra app registration. Works before the tenant and client IDs are
    known.
    """
    if out is not None and out.exists() and not force:
        _refuse_existing(out)
    if (
        replace
        and not yes
        and not typer.confirm(
            "Replace this connection's credential? It stops working until the client's IT uploads the new certificate.",
            default=False,
        )
    ):
        raise typer.Exit(1)
    resp = api_post(
        f"/api/admin/sharepoint/connections/{connection_id}/certificate",
        json={"replace": replace},
    )
    if resp.status_code != 201:
        _fail(resp, sharepoint_connection_not_found_hint(connection_id) if resp.status_code == 404 else None)
    body = resp.json()
    target = _cer_target(out, body.get("filename"), connection_id)
    if out is None and not force:
        target = _free_path(target)
    _write_cer(target, body["certificate_pem"], force)
    if as_json:
        typer.echo(json.dumps({**body, "written_to": str(target)}, indent=2))
        return
    _echo_certificate(target, body.get("thumbprint_sha1_hex"), body.get("not_after"))
    typer.echo("Send the .cer to the client's IT to upload under the app registration's Certificates & secrets.")
    if body.get("replaced"):
        typer.echo("The previous credential is gone: the connection works again once the new certificate is uploaded.")


@certificate_app.command("download")
def certificate_download(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    out: Optional[Path] = typer.Option(None, "--out", help="Where to write the public certificate (.cer)"),
    force: bool = typer.Option(False, "--force", help="Overwrite the local .cer file if it exists"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Write the connection's current public certificate (.cer) again.

    Only the public certificate; the private key never leaves the server.
    """
    resp = api_get(f"/api/admin/sharepoint/connections/{connection_id}/certificate")
    if resp.status_code != 200:
        _fail(resp, sharepoint_connection_not_found_hint(connection_id) if resp.status_code == 404 else None)
    body = resp.json()
    cert = body.get("certificate") or {}
    if not cert.get("certificate_pem"):
        typer.echo(f"No certificate to download: {terminal_plain(body.get('reason') or 'none stored')}.", err=True)
        raise typer.Exit(1)
    target = _cer_target(out, body.get("filename"), connection_id)
    _write_cer(target, cert["certificate_pem"], force)
    if as_json:
        typer.echo(json.dumps({**body, "written_to": str(target)}, indent=2))
        return
    _echo_certificate(target, cert.get("thumbprint_sha1_hex"), cert.get("not_after"))


@collections_app.command("consolidate")
def collections_consolidate(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    target_collection_id: Optional[str] = typer.Option(
        None,
        "--target-collection-id",
        help="Fold into this EXISTING, live collection — mutually exclusive with --target-name",
    ),
    target_name: Optional[str] = typer.Option(
        None,
        "--target-name",
        help="Mint ONE new collection with this name as the fold target — mutually exclusive "
        "with --target-collection-id",
    ),
    execute: bool = typer.Option(
        False,
        "--execute",
        help="Actually perform the merge. Without this flag the call is a dry-run preview only.",
    ),
    site: bool = typer.Option(
        False,
        "--site",
        help="Also fold every OTHER connection from the SAME site split (config.split lineage — "
        "see `agnes admin sharepoint split`) into this one target, in this one call, instead of "
        "repeating this command once per part with the same target.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Fold this connection's per-scope collections into one.

    Fold this connection's own per-scope collections into ONE target —
    the after-the-fact fix for a large site split across many bulk-added
    scopes that ended up one collection per scope (CLI counterpart to
    ``POST /api/admin/sharepoint/connections/{connection_id}/collections/
    consolidate``).

    Defaults to a DRY RUN: lists the collections that would be folded and
    their file counts, without touching anything. Pass ``--execute`` to
    perform the real merge (files/chunks/claims re-pointed, resource grants
    unioned, source collections soft-deleted).

    ``--site`` widens the fold from this ONE connection to its whole
    site-split family (every connection ``POST …/splits`` created together
    with it, plus the original connection it split FROM) — one call
    instead of N repeats with the same target. Refused with ``409
    sibling_crawl_running`` (nothing touched) if a connection in that
    family currently has a crawl queued or running.

    ``409`` if a source collection is still routed to by a DIFFERENT
    connection's own scope (outside this fold), or if the merge would
    collide on a duplicate file path / source-document id across the
    collections being folded.
    """
    if bool(target_collection_id) == bool(target_name):
        typer.echo("Error: pass exactly one of --target-collection-id or --target-name", err=True)
        raise typer.Exit(1)

    body: dict = {"dry_run": not execute}
    if site:
        body["include_split_siblings"] = True
    if target_collection_id:
        body["target_collection_id"] = target_collection_id
    else:
        body["target"] = {"name": target_name}

    resp = api_post(
        f"/api/admin/sharepoint/connections/{connection_id}/collections/consolidate",
        json=body,
    )
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return

    target = result["target"]
    sources = result["sources"]
    running = result.get("running") or []
    if running:
        typer.echo(
            f"[warning] {len(running)} connection(s) in this family have a crawl queued/running "
            f"({', '.join(running)}) — --execute would be refused with 409 sibling_crawl_running.",
            err=True,
        )
    if result["dry_run"]:
        typer.echo(f"[dry run] would fold {len(sources)} collection(s) into '{target['name']}' ({target['id']}):")
        for s in sources:
            typer.echo(f"  {s['name']} ({s['id']}) — {s['file_count']} file(s)")
        for b in result.get("blocking") or []:
            typer.echo(
                f"  BLOCKED: {b['collection_id']} is still referenced by connection {b['connection_id']} "
                "— consolidating would refuse with 409",
                err=True,
            )
    else:
        typer.echo(f"Folded {len(sources)} collection(s) into '{target['name']}' ({target['id']}):")
        typer.echo(
            f"  files={result['files_moved']} chunks={result['chunks_moved']} "
            f"sources={result['sources_moved']} events={result['events_moved']} "
            f"claims={result['claims_moved']} grants={result['grants_merged']} "
            f"scopes_repointed={result['scopes_repointed']}"
        )


# ---------------------------------------------------------------------------
# `shard-plan` — read-only preview of the AUTOMATIC parallel crawl
# (2026-09-03 auto-parallel-crawl design §4.7). CLI counterpart to
# `GET …/shard-plan`. Unlike `split-plan` below, there is no `--n` to
# choose and nothing is ever created: this previews what `agnes admin
# sharepoint extract` would plan on its own for a large site.
# ---------------------------------------------------------------------------


def _print_shard_plan(body: Dict[str, Any]) -> None:
    scope_errors = body.get("scope_errors") or []
    if scope_errors:
        _console.print(f"[red]{len(scope_errors)} scope(s) could not be planned and would be skipped by a crawl:[/red]")
        for entry in scope_errors:
            typer.echo(f"  {entry.get('scope')}: {entry.get('error')}")
    mode = body.get("mode")
    if mode == "inline":
        _console.print(
            "[green]This site would stay a single ordinary crawl[/green] — no sharding "
            f"(target_docs={body.get('target_docs')})."
        )
        return

    table = Table(
        title=terminal_text(f"Shard plan — {body.get('signal')} signal, target {body.get('target_docs')} docs/shard")
    )
    table.add_column("DRIVE", style="bold")
    table.add_column("#", justify="right")
    table.add_column("LABEL")
    table.add_column("EXPECTED", justify="right")
    table.add_column("UNITS", justify="right")
    for shard in body.get("shards") or []:
        table.add_row(
            *terminal_row(
                shard.get("drive_id"),
                shard.get("index"),
                shard.get("label"),
                shard.get("expected"),
                shard.get("targets_count"),
            )
        )
    _console.print(table)
    total_expected = sum(int(s.get("expected") or 0) for s in (body.get("shards") or []))
    _console.print(f"Total expected documents across shards (≈, never exact): {total_expected}")
    loose = body.get("loose_root_files") or []
    if loose:
        _console.print(
            f"[yellow]{len(loose)} file(s) sit directly at a drive root — covered by the "
            "remainder shard at crawl time, not previewed above:[/yellow]"
        )
        for name in loose[:20]:
            typer.echo(f"  {name}")
        if len(loose) > 20:
            typer.echo(f"  ... and {len(loose) - 20} more")


@admin_sharepoint_app.command("shard-plan", rich_help_panel=_SECTION_CRAWLS)
def shard_plan_cmd(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    min_modified: Optional[str] = typer.Option(
        None,
        "--min-modified",
        help="Only count documents modified on/after this date (YYYY-MM-DD), for this preview call only",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Preview the automatic parallel crawl plan without creating anything.

    Preview what ``agnes admin sharepoint extract`` would plan on its
    own for this connection's site — the AUTOMATIC parallel crawl, no
    ``--n`` to choose, nothing created. CLI counterpart to
    ``GET /api/admin/sharepoint/connections/{connection_id}/shard-plan``.

    ``mode: "inline"`` means the site would stay a single ordinary crawl
    (a DuckDB-backed instance, ``extraction.crawler.shard_target_docs`` at
    0, or a site whose total stays at or under the target) — nothing to
    preview beyond that. Otherwise prints one row per shard: its drive, a
    1-based index, its label, a live (``≈``, never exact) expected document
    count, and how many delta units it packs.
    """
    params: Dict[str, Any] = {}
    if min_modified:
        params["min_modified"] = min_modified

    resp = api_get(f"/api/admin/sharepoint/connections/{connection_id}/shard-plan", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print_shard_plan(body)


# ---------------------------------------------------------------------------
# `acl-snapshot` (TCRD-296 gap #79) — SharePoint permissions captured as
# METADATA, independent of `access_mode`. CLI counterpart to
# `GET …/acl-snapshot`.
# ---------------------------------------------------------------------------


@admin_sharepoint_app.command("acl-snapshot", rich_help_panel=_SECTION_PERMISSIONS)
def acl_snapshot_cmd(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    show_scopes: bool = typer.Option(False, "--scopes", help="Also print every captured scope's own principal list"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show who SharePoint says can see this connection's scopes.

    Who SharePoint itself says can see this connection's scopes —
    captured periodically by the ``sharepoint-acl-sync`` job for EVERY
    scope, regardless of ``access_mode``. Informational only: this never
    changes what Agnes grants — only a scope confirmed with ``access_mode
    =mirrored`` (``agnes admin sharepoint scope set-mode``) actually derives
    Agnes access from it. CLI counterpart to ``GET /api/admin/sharepoint/
    connections/{connection_id}/acl-snapshot``.

    Prints the connection-wide aggregate: distinct Entra groups, distinct
    SharePoint site groups, how many scopes carry an organization-wide
    sharing link, how many name an individual person directly, how many
    scopes have been captured at all, and the latest capture time.
    ``--scopes`` additionally prints one line per captured scope with its
    own principal list.

    ``501`` on a DuckDB-backed instance (this feature reads a Postgres-only
    table — see ``docs/sharepoint-extraction.md`` -> "SharePoint permissions
    as metadata vs. mirrored access"); ``404`` for an unknown or
    non-SharePoint connection id.
    """
    params: Dict[str, Any] = {}
    if show_scopes:
        params["scopes"] = "true"

    resp = api_get(f"/api/admin/sharepoint/connections/{connection_id}/acl-snapshot", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return

    agg = body.get("aggregate") or {}
    captured_note = f"captured {agg['captured_at']}" if agg.get("captured_at") else "nothing captured yet"
    typer.echo(
        f"{agg.get('entra_groups', 0)} Entra group(s) · {agg.get('site_groups', 0)} site group(s) · "
        f"{agg.get('folders_with_org_links', 0)} folder(s) with an organization-wide link · "
        f"{agg.get('folders_with_individual_users', 0)} folder(s) naming an individual person · "
        f"{agg.get('scopes_captured', 0)} scope(s) captured · {captured_note}"
    )
    if show_scopes:
        for scope in body.get("scopes") or []:
            principals = scope.get("principals") or []
            names = (
                ", ".join(f"{p.get('display_name')} ({p.get('principal_kind')})" for p in principals)
                if principals
                else "(no principals)"
            )
            typer.echo(f"  {scope.get('display_path') or scope.get('source_scope_id')}: {names}")


# ---------------------------------------------------------------------------
# `split-plan` / `split` — **deprecated** (superseded by `shard-plan`
# above), kept as the migration-window escape hatch: split one large site
# into N crawl connections in one shot, instead of `connection clone` +
# `scope bulk-add` run by hand N times. CLI counterparts to
# `GET …/split-plan` and `POST …/splits`.
# ---------------------------------------------------------------------------


def _split_plan_query(n: int, min_modified: Optional[str], drive_id: Optional[str]) -> Dict[str, Any]:
    params: Dict[str, Any] = {"n": n}
    if min_modified:
        params["min_modified"] = min_modified
    if drive_id:
        params["drive_id"] = drive_id
    return params


def _split_collection_flags_checked(
    collection_id: Optional[str], collection_name: Optional[str], per_folder_collections: bool
) -> None:
    """Shared usage-error checks for the collection-routing flags on both
    ``split-plan`` and ``split`` — same three flags, same conflicts, so a
    preview and the apply it previews are never validated differently."""
    if collection_id and collection_name:
        typer.echo("Error: --collection-id and --collection-name are mutually exclusive", err=True)
        raise typer.Exit(1)
    if per_folder_collections and (collection_id or collection_name):
        typer.echo(
            "Error: --per-folder-collections and --collection-id/--collection-name are mutually exclusive",
            err=True,
        )
        raise typer.Exit(1)


def _print_split_plan(body: Dict[str, Any]) -> None:
    table = Table(title=terminal_text(f"Split plan — drive {body.get('drive_id')}"))
    table.add_column("GROUP", style="bold")
    table.add_column("FOLDERS", justify="right")
    table.add_column("DOCUMENTS", justify="right")
    for group in body.get("groups") or []:
        table.add_row(*terminal_row(group["name"], len(group.get("folders") or []), group.get("documents", 0)))
    _console.print(table)
    _console.print(f"Total documents across all folders: {body.get('total_documents', 0)}")
    collection = body.get("collection")
    if collection is not None:
        label = collection["name"] if collection["id"] is None else f"{collection['name']} ({collection['id']})"
        minted_note = " — not yet created" if collection["id"] is None else ""
        _console.print(f"Every part's scopes will route to ONE shared collection: {label}{minted_note}")
    else:
        _console.print("Every folder will mint its OWN collection (--per-folder-collections).")
    loose = body.get("loose_root_files") or []
    if loose:
        _console.print(
            f"[yellow]{len(loose)} file(s) sit directly at the drive root — no folder scope will cover them:[/yellow]"
        )
        for name in loose[:20]:
            typer.echo(f"  {name}")
        if len(loose) > 20:
            typer.echo(f"  ... and {len(loose) - 20} more")


@admin_sharepoint_app.command("split-plan", rich_help_panel=_SECTION_SPLITS)
def split_plan_cmd(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    n: int = typer.Option(..., "--n", help="Number of sibling connections to divide the site's top-level folders into"),
    min_modified: Optional[str] = typer.Option(
        None, "--min-modified", help="Only count documents modified on/after this date (YYYY-MM-DD)"
    ),
    drive_id: Optional[str] = typer.Option(
        None,
        "--drive-id",
        help="Graph drive id — required unless this connection already has a scope with one set",
    ),
    collection_id: Optional[str] = typer.Option(
        None,
        "--collection-id",
        help="Preview routing every part's scopes to this EXISTING, live collection — mutually exclusive "
        "with --collection-name/--per-folder-collections",
    ),
    collection_name: Optional[str] = typer.Option(
        None,
        "--collection-name",
        help="Preview minting ONE new collection with this name for the whole split — mutually exclusive "
        "with --collection-id/--per-folder-collections",
    ),
    per_folder_collections: bool = typer.Option(
        False,
        "--per-folder-collections",
        help="Preview the OLD default instead: every folder mints its OWN collection",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Preview how split would divide this connection's site.

    Preview how ``agnes admin sharepoint split`` would divide this
    connection's site — greedy-packs the drive root's top-level folders into
    ``--n`` groups of roughly equal document count, WITHOUT creating
    anything. CLI counterpart to
    ``GET /api/admin/sharepoint/connections/{connection_id}/split-plan``.

    Files sitting directly at the drive root (not inside any folder) are
    reported separately — a folder-based split can never cover them. By
    default every part's scopes would route to ONE shared collection (this
    connection's own, when it has exactly one confirmed scope, otherwise a
    new one named after it) — shown as the "shared collection" line;
    ``--collection-id``/``--collection-name``/``--per-folder-collections``
    preview the same options ``split`` itself accepts, same validation.
    """
    _split_collection_flags_checked(collection_id, collection_name, per_folder_collections)
    params = _split_plan_query(n, min_modified, drive_id)
    if collection_id:
        params["target_collection_id"] = collection_id
    if collection_name:
        params["target_name"] = collection_name
    if per_folder_collections:
        params["per_folder_collections"] = True

    resp = api_get(
        f"/api/admin/sharepoint/connections/{connection_id}/split-plan",
        params=params,
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print_split_plan(body)


@admin_sharepoint_app.command("split", rich_help_panel=_SECTION_SPLITS)
def split_cmd(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id to split"),
    n: int = typer.Option(..., "--n", help="Number of sibling connections to create"),
    min_modified: Optional[str] = typer.Option(
        None,
        "--min-modified",
        help="Written onto each clone's config.extraction.crawl.min_modified (YYYY-MM-DD)",
    ),
    transport: Optional[str] = typer.Option(
        None, "--transport", help="Per-connection extraction.facts.transport override for every clone: sync or batch"
    ),
    retry_mode: Optional[str] = typer.Option(
        None,
        "--retry-mode",
        help=f"Per-connection extraction.facts.retry_mode override for every clone: one of {', '.join(_RETRY_MODES)}",
    ),
    collection_id: Optional[str] = typer.Option(
        None,
        "--collection-id",
        help="Route every part's scopes to this EXISTING, live collection — mutually exclusive with "
        "--collection-name/--per-folder-collections",
    ),
    collection_name: Optional[str] = typer.Option(
        None,
        "--collection-name",
        help="Mint ONE new collection with this name for the whole split — mutually exclusive with "
        "--collection-id/--per-folder-collections",
    ),
    per_folder_collections: bool = typer.Option(
        False,
        "--per-folder-collections",
        help="Restore the OLD default: every folder mints its OWN collection, forking the site across "
        "as many collections as there are folders",
    ),
    start: bool = typer.Option(
        False, "--start", help="Enqueue each clone's crawl (corpus-extraction) immediately after creating it"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Split a connection's site across several sibling connections.

    Create ``--n`` sibling SharePoint connections, each wired to the same
    credential material as ``connection_id`` and given its own slice of the
    site's top-level folders as confirmed scopes — the fast path this
    automates being ``agnes admin sharepoint connection clone`` +
    ``agnes admin sharepoint scope bulk-add`` run by hand ``n`` times. CLI
    counterpart to ``POST /api/admin/sharepoint/connections/{connection_id}/
    splits``.

    Every part's scopes route to ONE shared collection by DEFAULT — this
    connection's own (when it has exactly one confirmed scope), otherwise a
    new one named after it — the same "site of 400 folders becomes 400
    collections" fix ``scope bulk-add --collection-id``/``--collection-name``
    gives the manual clone+bulk-add recipe.
    ``--collection-id``/``--collection-name`` name an explicit shared
    target instead (mutually exclusive with each other and with
    ``--per-folder-collections``); ``--per-folder-collections`` restores
    the OLD default (every folder mints its own collection).

    ``409 split_exists`` if connections named like this split (``"<source
    name> — part i/n"``) already exist — inspect with
    ``agnes admin sharepoint split-plan`` first to see the exact names a
    split would use. ``404 collection_not_found`` for an unknown/
    soft-deleted ``--collection-id``.
    """
    if transport is not None and transport not in ("sync", "batch"):
        typer.echo("Error: --transport must be sync or batch", err=True)
        raise typer.Exit(1)
    if retry_mode is not None and retry_mode not in _RETRY_MODES:
        typer.echo(f"Error: --retry-mode must be one of {', '.join(_RETRY_MODES)}", err=True)
        raise typer.Exit(1)
    _split_collection_flags_checked(collection_id, collection_name, per_folder_collections)

    payload: Dict[str, Any] = {"n": n, "start": start}
    if min_modified:
        payload["min_modified"] = min_modified
    if transport:
        payload["transport"] = transport
    if retry_mode:
        payload["retry_mode"] = retry_mode
    if collection_id:
        payload["target_collection_id"] = collection_id
    if collection_name:
        payload["target"] = {"name": collection_name}
    if per_folder_collections:
        payload["per_folder_collections"] = True

    resp = api_post(f"/api/admin/sharepoint/connections/{connection_id}/splits", json=payload)
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    created = body.get("connections") or []
    typer.echo(f"Created {len(created)} connection(s):")
    for entry in created:
        typer.echo(
            f"  {entry['id']}  {entry['name']}  ({len(entry.get('folders') or [])} folders, {entry.get('documents', 0)} documents)"
        )
    collection = body.get("collection")
    if collection is not None:
        typer.echo(f"Shared collection: {collection['name']} ({collection['id']})")
    if start:
        typer.echo("Crawl enqueued for each connection (skipped silently if extraction is not currently usable).")


@admin_sharepoint_app.command("split-merge", rich_help_panel=_SECTION_SPLITS)
def split_merge_cmd(
    target_id: str = typer.Argument(..., help="SharePoint source_connections id to merge the siblings INTO"),
    sibling: List[str] = typer.Option(
        [],
        "--sibling",
        help="A sibling connection id to fold in — repeatable. Mutually exclusive with --all-siblings.",
    ),
    all_siblings: bool = typer.Option(
        False,
        "--all-siblings",
        help='Fold in every OTHER connection named like this one\'s own split family ("<base> — part i/n") '
        "— the naming convention `agnes admin sharepoint split` already uses. Mutually exclusive with "
        "--sibling.",
    ),
    target_collection_id: Optional[str] = typer.Option(
        None,
        "--target-collection-id",
        help="Fold every involved scope collection into this EXISTING, live collection — mutually "
        "exclusive with --target-name",
    ),
    target_name: Optional[str] = typer.Option(
        None,
        "--target-name",
        help="Mint ONE new collection with this name as the fold target — mutually exclusive with "
        "--target-collection-id",
    ),
    execute: bool = typer.Option(
        False,
        "--execute",
        help="Actually perform the merge. Without this flag the call is a dry-run preview only.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Merge the sibling connections of a split site back into one.

    Fold several sibling SharePoint connections — a large site manually
    split across them (``agnes admin sharepoint split``, or a hand-built
    ``connection clone`` + ``scope bulk-add`` split) — back into ONE,
    carrying over every sibling's crawl/facts progress so the merged
    connection resumes INCREMENTALLY instead of re-downloading the site.
    CLI counterpart to ``POST /api/admin/sharepoint/connections/
    {target_id}/splits/merge``.

    Defaults to a DRY RUN: reports the scopes/crawl-cursors/facts-docs each
    sibling would carry over, any key collisions and how they would
    resolve, and the collections that would fold — without touching
    anything. Pass ``--execute`` to perform the real merge.

    ``409`` if any involved connection has a running crawl/facts job, if a
    sibling carries ACL-mirroring permission zones or a different mirrored-
    scope audience mapping than the target, or if a scope collection being
    folded is still referenced by a connection OUTSIDE this merge group.
    """
    if bool(sibling) == bool(all_siblings):
        typer.echo("Error: pass exactly one of --sibling (repeatable) or --all-siblings", err=True)
        raise typer.Exit(1)
    if bool(target_collection_id) == bool(target_name):
        typer.echo("Error: pass exactly one of --target-collection-id or --target-name", err=True)
        raise typer.Exit(1)

    body: Dict[str, Any] = {"dry_run": not execute}
    if all_siblings:
        body["all_split_siblings"] = True
    else:
        body["sibling_ids"] = list(sibling)
    body["target"] = {"collection_id": target_collection_id} if target_collection_id else {"name": target_name}

    resp = api_post(f"/api/admin/sharepoint/connections/{target_id}/splits/merge", json=body)
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return

    target = result["target"]
    siblings = result["siblings"]
    verb = "would fold" if result["dry_run"] else "folded"
    prefix = "[dry run] " if result["dry_run"] else ""
    typer.echo(
        f"{prefix}{verb} {len(siblings)} sibling connection(s) into '{target.get('name')}' ({target.get('id')}):"
    )
    for s in siblings:
        state = s.get("state") or {}
        crawl = state.get("crawl") or {}
        facts = state.get("facts") or {}
        typer.echo(
            f"  {s['name']} ({s['connection_id']}) — scopes_moved={s['scopes_moved']} "
            f"delta_links={crawl.get('delta_links_carried', 0)} ctags={crawl.get('ctags_carried', 0)} "
            f"failed_items={crawl.get('failed_items_carried', 0)} empty_items={crawl.get('empty_items_carried', 0)} "
            f"facts_docs={facts.get('docs_carried', 0)}"
        )
        conflicts = (crawl.get("conflicts") or []) + (facts.get("conflicts") or [])
        for c in conflicts:
            typer.echo(f"    conflict: {c['kind']} {c['key']} -> {c['resolution']}")
        if s.get("scopes_deduped"):
            typer.echo(f"    duplicate scope(s) dropped (already on the target): {', '.join(s['scopes_deduped'])}")
    for b in result.get("blocking") or []:
        typer.echo(
            f"  BLOCKED: {b['collection_id']} is still referenced by connection {b['connection_id']} "
            "— merging would refuse with 409",
            err=True,
        )


# ---------------------------------------------------------------------------
# `completeness` — "did we really get everything?" (TCRD-296 B.9). CLI
# counterpart to `GET …/extraction/completeness`.
# ---------------------------------------------------------------------------


def _fmt_count(value: Optional[int]) -> str:
    return "—" if value is None else f"{value:,}"


_COMPLETENESS_STATUS_STYLE = {
    "complete": "green",
    "accounted": "yellow",
    "missing": "bold red",
    "unknown": "dim",
}


def _print_completeness_table(body: Dict[str, Any]) -> None:
    rows = sorted(body.get("rows") or [], key=lambda r: r.get("gap") if r.get("gap") is not None else -1, reverse=True)
    title = Text(terminal_plain(f"SharePoint completeness — connection {body.get('connection_id')}"))
    if body.get("provisional"):
        title.append(" (provisional — a crawl is running)", style="yellow")
    table = Table(title=title)
    table.add_column("SCOPE / FOLDER", style="bold")
    table.add_column("EXPECTED", justify="right")
    table.add_column("INDEXED", justify="right")
    table.add_column("REJECTED", justify="right")
    table.add_column("FAILED", justify="right")
    table.add_column("EMPTY", justify="right")
    table.add_column("SKIPPED", justify="right")
    table.add_column("OVERSIZE", justify="right")
    table.add_column("GAP", justify="right")
    table.add_column("STATUS")

    def _add(row: Dict[str, Any], *, indent: bool = False) -> None:
        style = _COMPLETENESS_STATUS_STYLE.get(row.get("status") or "", "")
        status = Text(terminal_plain(row.get("status")), style=style)
        label = f"  {row['label']}" if indent else row["label"]
        table.add_row(
            *terminal_row(
                label,
                _fmt_count(row.get("expected")),
                _fmt_count(row.get("indexed")),
                _fmt_count(row.get("rejected")),
                _fmt_count(row.get("failed")),
                _fmt_count(row.get("empty")),
                _fmt_count(row.get("skipped_unsupported")),
                _fmt_count(row.get("oversize")),
                _fmt_count(row.get("gap")),
                status,
            )
        )

    for row in rows:
        if row.get("kind") == "scope":
            _add(row)
    for row in rows:
        if row.get("kind") == "folder":
            _add(row, indent=True)
    _console.print(table)
    total = body.get("total") or {}
    _console.print(
        f"Total — expected: {_fmt_count(total.get('expected'))}, indexed: {_fmt_count(total.get('indexed'))}, "
        f"gap: {_fmt_count(total.get('gap'))}, status: {total.get('status')}"
    )
    uncovered = body.get("uncovered_folders") or []
    if uncovered:
        noun = "uncovered folder" if len(uncovered) == 1 else "uncovered folders"
        folders = Table(title=Text(f"{len(uncovered):,} {noun} — no scope covers them, so they are never crawled"))
        folders.add_column("FOLDER", style="bold yellow")
        folders.add_column("SCOPED SIBLINGS", justify="right")
        folders.add_column("SCOPES INSIDE", justify="right")
        folders.add_column("ITEM ID", style="dim")
        for folder in uncovered:
            folders.add_row(
                *terminal_row(
                    folder.get("path"),
                    _fmt_count(folder.get("scoped_siblings")),
                    _fmt_count(folder.get("nested_scopes")),
                    folder.get("item_id"),
                )
            )
        _console.print(folders)
    for caveat in body.get("caveats") or []:
        _console.print(f"[dim]note: {caveat}[/dim]")


@admin_sharepoint_app.command("completeness", rich_help_panel=_SECTION_REPORTS)
def completeness_cmd(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    min_modified: Optional[str] = typer.Option(
        None,
        "--min-modified",
        help="Only count documents modified on/after this date (YYYY-MM-DD); defaults to the connection's own crawl cutoff",
    ),
    refresh: bool = typer.Option(False, "--refresh", help="Bypass the 10-minute cache and recompute"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Compare SharePoint's document count per scope with what was indexed.

    "Did we really get everything?" — Graph Search's own document count
    per scope (and, for a single whole-drive scope, per top-level folder)
    against what actually landed in the corpus, with the crawl's own
    failed/empty/skipped/oversize reasons applied before calling a gap
    unexplained. CLI counterpart to ``GET /api/admin/sharepoint/
    connections/{connection_id}/extraction/completeness``.

    Rows are sorted by ``gap`` descending — the ones most worth a look come
    first. ``provisional`` in the title means a crawl is running right now;
    the numbers are still shown, just labeled as a snapshot mid-crawl.

    A second table lists uncovered folders: for a parent holding two or
    more folder scopes, each of its other child folders. They are never
    crawled.
    """
    params: Dict[str, Any] = {}
    if min_modified:
        params["min_modified"] = min_modified
    if refresh:
        params["refresh"] = "true"
    resp = api_get(f"/api/admin/sharepoint/connections/{connection_id}/extraction/completeness", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print_completeness_table(body)


# ---------------------------------------------------------------------------
# `breakdown` — "how many documents did we get, how many did we not, by file
# type and by reason" (2026-09-04). CLI counterpart to `GET …/extraction/
# breakdown`. Same operator-over-SSH reasoning as `completeness` above and
# `runs` below: the endpoint's own docstring says this answers what an
# operator finishing a large crawl could previously only get by hand-writing
# SQL against Postgres on the box.
# ---------------------------------------------------------------------------


def _fmt_bytes(n: Any) -> str:
    value = float(n or 0)
    if value <= 0:
        return "0 B"
    units = ("B", "KB", "MB", "GB", "TB")
    i = 0
    while value >= 1024 and i < len(units) - 1:
        value /= 1024
        i += 1
    return f"{value:.0f} {units[i]}" if i == 0 else f"{value:.1f} {units[i]}"


def _fmt_count_bytes(cell: Optional[Dict[str, Any]]) -> str:
    cell = cell or {}
    count = cell.get("count") or 0
    if not count:
        return "—"
    byte_count = cell.get("bytes") or 0
    return f"{count:,} ({_fmt_bytes(byte_count)})" if byte_count else f"{count:,}"


def _capped_by_reason(
    by_reason: List[Dict[str, Any]], *, limit: int
) -> "tuple[List[Dict[str, Any]], Optional[Dict[str, int]]]":
    """``by_reason`` sliced to ``limit`` rows (0 = no cap), plus a
    ``{limit, total}`` marker when the slice actually dropped rows — never
    silent (command-UX standard: a partial result must say so), and applied
    identically to the table AND ``--json`` output rather than only to what
    prints on screen."""
    total = len(by_reason)
    if limit and total > limit:
        return by_reason[:limit], {"limit": limit, "total": total}
    return by_reason, None


def _print_breakdown(
    body: Dict[str, Any], *, shown_reasons: List[Dict[str, Any]], cap: Optional[Dict[str, int]]
) -> None:
    runs = body.get("runs") or {}
    rec = body.get("reconciliation") or {}
    failures = body.get("failures") or {}

    _console.print(f"[bold]SharePoint extraction breakdown — connection {body.get('connection_id')}[/bold]")
    _console.print(
        f"{runs.get('considered', 0)} run(s) considered — {runs.get('with_report', 0)} finished with a full "
        f"report, {runs.get('progress_only', 0)} interrupted (progress-only; a few counters undercount for those)."
    )
    if runs.get("pruned"):
        _console.print(
            f"[yellow]Up to {runs['pruned']} older run(s) on the UTC days of this period were pruned "
            "(retention.extraction_runs_days); their failures and skips are not counted here.[/yellow]"
        )
    unexplained = rec.get("unexplained", 0)
    style = "bold red" if unexplained else "green"
    _console.print(
        f"Seen: {_fmt_count(rec.get('seen'))}  Indexed: {_fmt_count(rec.get('indexed'))}  "
        f"Accounted for: {_fmt_count(rec.get('accounted_for'))}  "
        f"Unexplained: [{style}]{_fmt_count(unexplained)}[/{style}]"
    )

    empty_text = failures.get("empty_text") or {}
    if empty_text.get("count"):
        _console.print(
            f"[yellow]{empty_text['count']} converted fine but produced no extractable text "
            "— usually needs OCR, not a broken pipeline.[/yellow]"
        )
    if failures.get("truncated"):
        _console.print(
            f"[yellow]Showing at least {failures.get('listed', 0)} failure(s) — a contributing run's own "
            "failure list hit its cap, so the true count is higher.[/yellow]"
        )

    ext_table = Table(title="By file extension")
    ext_table.add_column("EXTENSION", style="bold")
    ext_table.add_column("INDEXED", justify="right")
    ext_table.add_column("REJECTED", justify="right")
    ext_table.add_column("PROCESSING", justify="right")
    ext_table.add_column("PENDING", justify="right")
    ext_table.add_column("NEEDS REVIEW", justify="right")
    ext_table.add_column("FAILED", justify="right")
    ext_table.add_column("EMPTY TEXT", justify="right")
    for row in body.get("by_extension") or []:
        ext_table.add_row(
            *terminal_row(
                row.get("extension") or "(none)",
                _fmt_count_bytes(row.get("indexed")),
                _fmt_count_bytes(row.get("rejected")),
                _fmt_count_bytes(row.get("processing")),
                _fmt_count_bytes(row.get("pending")),
                _fmt_count_bytes(row.get("needs_review")),
                _fmt_count(row.get("failed")),
                _fmt_count(row.get("empty_text")),
            )
        )
    _console.print(ext_table)

    reason_title = "By failure reason"
    if cap:
        reason_title += f" (showing {cap['limit']} of {cap['total']} — raise --limit for more)"
    reason_table = Table(title=reason_title)
    reason_table.add_column("REASON", style="bold")
    reason_table.add_column("COUNT", justify="right")
    reason_table.add_column("BY EXTENSION")
    for row in shown_reasons:
        exts = ", ".join(
            f"{ext or '(none)'}: {n}"
            for ext, n in sorted((row.get("by_extension") or {}).items(), key=lambda kv: -kv[1])
        )
        reason_table.add_row(*terminal_row(row.get("reason") or "", _fmt_count(row.get("count")), exts))
    _console.print(reason_table)


@admin_sharepoint_app.command("breakdown", rich_help_panel=_SECTION_REPORTS)
def breakdown_cmd(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    since: Optional[str] = typer.Option(None, "--since", help="Only runs started on/after this ISO date/datetime"),
    until: Optional[str] = typer.Option(None, "--until", help="Only runs started before this ISO date/datetime"),
    limit: int = typer.Option(20, "--limit", min=0, help="Cap failure-reason rows shown (0 = no cap)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Count indexed and missing documents by file type and failure reason.

    "How many documents did we get, how many did we not, broken down by
    file type and by reason" — documents grouped by REAL file extension
    (parsed from ``corpus_files.path``, never ``filename``/``file_type``)
    against the crawl's own recorded failures (grouped by NORMALIZED reason,
    one row per underlying fault rather than one per file), reconciled into
    a ``seen``/``indexed``/``accounted_for``/``unexplained`` summary. CLI
    counterpart to ``GET /api/admin/sharepoint/connections/{connection_id}/
    extraction/breakdown`` — read entirely from persisted run/corpus data,
    no Graph calls, unlike ``completeness`` above.

    ``since``/``until`` scope which runs contribute (default: every run on
    record for this connection). ``--limit`` caps how many failure-reason
    rows print (0 = no cap) and applies to ``--json`` output the same way,
    disclosed via a ``by_reason_truncated`` marker rather than silently
    dropped — the ``by_extension`` table is never capped, since it is one
    row per distinct extension.
    """
    params: Dict[str, Any] = {}
    if since:
        params["since"] = since
    if until:
        params["until"] = until
    resp = api_get(f"/api/admin/sharepoint/connections/{connection_id}/extraction/breakdown", params=params)
    if resp.status_code == 404:
        typer.echo(sharepoint_connection_not_found_hint(connection_id), err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    shown_reasons, cap = _capped_by_reason((body.get("failures") or {}).get("by_reason") or [], limit=limit)
    if as_json:
        out = dict(body)
        failures_out = dict(out.get("failures") or {})
        failures_out["by_reason"] = shown_reasons
        if cap:
            failures_out["by_reason_truncated"] = cap
        out["failures"] = failures_out
        typer.echo(json.dumps(out, indent=2))
        return
    _print_breakdown(body, shown_reasons=shown_reasons, cap=cap)


# ---------------------------------------------------------------------------
# `runs` — the extraction fleet dashboard, from the terminal.
# ---------------------------------------------------------------------------


def _fmt_ago(seconds: Optional[float]) -> str:
    if seconds is None:
        return "—"
    seconds = float(seconds)
    if seconds < 60:
        return f"{seconds:.0f}s ago"
    if seconds < 3600:
        return f"{seconds / 60:.0f}m ago"
    return f"{seconds / 3600:.0f}h ago"


def _fmt_rate(rate: Optional[float]) -> str:
    return "—" if rate is None else f"{rate:.1f}"


def _fmt_cost(usd: Optional[float]) -> str:
    return "—" if not usd else f"${usd:.4f}"


def _fmt_tokens(usage: Dict[str, Any]) -> str:
    """Sums input/output tokens across every priced stage (`ner`/`ocr`/
    `facts`) — see the API's `_run_total_cost_usd` for why `usage` is keyed
    by stage and only populated once a run has finished."""
    in_tok = out_tok = 0
    seen = False
    for stage in (usage or {}).values():
        if not isinstance(stage, dict):
            continue
        if isinstance(stage.get("input_tokens"), (int, float)):
            in_tok += stage["input_tokens"]
            seen = True
        if isinstance(stage.get("output_tokens"), (int, float)):
            out_tok += stage["output_tokens"]
            seen = True
    return f"{in_tok:,} / {out_tok:,}" if seen else "—"


def _fmt_facts_backlog_suffix(facts: Dict[str, Any]) -> str:
    """ " · N backlog, continuing/not running" (TCRD-296 gap #61) — distinct
    from `_fmt_facts`'s own "(N pending)" text: that number is what's left
    of the CURRENT run's already-submitted batch, this one is the whole
    connection's outstanding backlog (`facts_pending_documents`), which
    can be nonzero even when no run is active at all — the "three
    connections sat idle for hours" case this column previously had no
    way to show. Empty when there is no backlog (`0`/`None`), matching
    `_fmt_facts`'s own "say nothing" convention for an empty case.

    A ``provider_limit`` condition (TCRD-296 synthesis F.25) wins over the
    ordinary continuing/not-running wording — same precedence the fleet
    web page's own facts line takes, so the terminal and the browser can
    never disagree about WHY nothing is chasing the backlog."""
    limit = facts.get("provider_limit")
    if limit:
        return f" · [bold yellow]paused: provider limit ({limit.get('provider')})[/bold yellow]"
    if facts.get("facts_waiting_for_ontology"):
        return " · [bold yellow]waiting for an ontology (build one at /admin/ontology)[/bold yellow]"
    n = facts.get("facts_pending_documents")
    if not n:
        return ""
    if facts.get("facts_stop"):
        return f" · [bold yellow]{n} left, limit reached[/bold yellow]"
    skipped = facts.get("facts_pass_skipped")
    if skipped:
        return f" · [bold yellow]{n} waiting, pass skipped during a {skipped.get('by')}[/bold yellow]"
    state = "continuing" if facts.get("facts_pass_running") else "not running"
    return f" · {n} backlog, {state}"


def _fmt_eta(seconds: Optional[float]) -> Optional[str]:
    """ "~Xm" / "~Xh Ym" (TCRD-296 gap #67) — the same rendering the fleet
    web page's ``fmtEta`` uses, so the terminal and the browser never
    disagree about a partitioned pass's ETA wording."""
    if seconds is None:
        return None
    seconds = float(seconds)
    if seconds < 60:
        return "<1m"
    hours, minutes = divmod(int(seconds // 60), 60)
    return f"~{hours}h {minutes}m" if hours else f"~{minutes}m"


def _fmt_facts_throughput_suffix(facts: Dict[str, Any]) -> str:
    """ " · 3/4 passes running, 1,400 docs/h, ETA ~40m" (TCRD-296 gap #67)
    — empty when the pass is not (or has never been) partitioned and there
    is no throughput signal yet, so a single-partition connection's line
    reads exactly as it did before this feature existed."""
    parts = []
    total = facts.get("facts_passes_total")
    if total is not None and total > 1:
        parts.append(f"{facts.get('facts_passes_running') or 0}/{total} passes running")
    docs_per_hour = facts.get("facts_docs_per_hour")
    if docs_per_hour is not None:
        parts.append(f"{docs_per_hour:,.1f} docs/h")
    eta = _fmt_eta(facts.get("facts_eta_seconds"))
    if eta is not None:
        parts.append(f"ETA {eta}")
    return f" · {', '.join(parts)}" if parts else ""


def _fmt_facts(facts: Optional[Dict[str, Any]]) -> str:
    if not facts:
        return "—"
    done = facts.get("docs_done")
    if facts.get("phase_active"):
        total = facts.get("docs_total")
        pending = max((total or 0) - (done or 0), 0) if total is not None and done is not None else "?"
        base = f"{done or 0} / {total if total is not None else '?'} ({pending} pending)"
    elif done is not None:
        base = f"{done} (0 pending)"
    else:
        base = "—"
    return base + _fmt_facts_backlog_suffix(facts) + _fmt_facts_throughput_suffix(facts)


def _fmt_phase(run: Optional[Dict[str, Any]]) -> str:
    if not run:
        return "idle"
    outcome = run.get("outcome") or "?"
    phase = run.get("phase") or "crawl"
    return f"{outcome}/{phase}"


def _fmt_error_cell(run: Optional[Dict[str, Any]]) -> str:
    """The fleet table's ERROR cell — a run-level error always wins (it is
    the more severe claim: the crawl itself broke), otherwise a scan-OCR
    pause reads as "OCR: paused — provider refused (<reason>)" off `run.
    scan_ocr.disabled_reason` (TCRD-296 gap #68) — scan OCR pausing itself
    is not a run error (the crawl keeps going, documents land in
    `convert_empty`), so it has no `run.error` of its own to show without
    this fallback."""
    if not run:
        return ""
    error = run.get("error") or ""
    if error:
        return error
    scan_ocr = run.get("scan_ocr") or {}
    disabled_reason = scan_ocr.get("disabled_reason")
    if disabled_reason == "daily_spend_cap":
        return "OCR: paused — daily spend cap reached, retry the empty documents after 00:00 UTC"
    if disabled_reason == "daily_spend_cap_unreadable":
        return "OCR: paused — daily spend cap cannot be checked"
    if disabled_reason:
        return f"OCR: paused — provider refused ({disabled_reason})"
    return ""


def _print_jobs_strip(jobs: Optional[Dict[str, Any]]) -> None:
    """The queued-vs-running lane-starvation line (TCRD-296 synthesis) — the
    terminal counterpart to `/admin/extraction`'s own strip, so lane
    starvation is visible without SQL or opening a browser. `jobs` is
    `{kind: {queued, running}}`; absent/empty prints nothing (an older
    server that has not shipped the field yet, or a genuinely empty fleet)."""
    if not jobs:
        return
    parts = []
    for kind, counts in jobs.items():
        counts = counts or {}
        queued = counts.get("queued", 0)
        running = counts.get("running", 0)
        flag = " [bold red]starved?[/bold red]" if queued > 0 and running == 0 else ""
        parts.append(f"{kind}: {queued} queued / {running} running{flag}")
    _console.print("Jobs — " + ", ".join(parts))


def _condition_label(condition: Dict[str, Any]) -> str:
    """ "Facts extraction paused" vs "OCR extraction paused" — the ONLY thing
    telling an OCR-authored `provider_limit` condition apart from a
    facts-authored one in that shared, kindless table is the ``ocr_``
    prefix scan OCR puts on its own ``reason``
    (`src.ingest.scan_ocr._mark_run_disabled`)."""
    reason = str(condition.get("reason") or "")
    return "OCR extraction paused" if reason.startswith("ocr_") else "Facts extraction paused"


def _print_provider_limit_conditions(conditions: Optional[List[Dict[str, Any]]]) -> None:
    """The fleet-level provider-refusal banner (TCRD-296 synthesis F.25,
    gap #68), from the terminal — one line per active condition. `conditions`
    is `[]`/absent on every instance before this shipped and forever on a
    DuckDB-backed one, so this prints nothing in the common case."""
    for condition in conditions or []:
        scope_bits = [b for b in (condition.get("model"), condition.get("region")) if b]
        scope = " " + " in ".join(scope_bits) if scope_bits else ""
        retry_after = condition.get("retry_after_s")
        retry_hint = f"retrying in {max(1, round(retry_after / 60))}m" if retry_after else "retrying automatically"
        _console.print(
            Text.assemble(
                (terminal_plain(f"{_condition_label(condition)}:"), "bold yellow"),
                terminal_plain(
                    f" {condition.get('provider')}{scope} — "
                    f"{condition.get('message') or condition.get('reason')}; {retry_hint}."
                ),
            )
        )


def _print_fleet_table(body: Dict[str, Any], *, show_all: bool) -> None:
    _print_provider_limit_conditions(body.get("conditions"))
    spend_cap = body.get("facts_spend_cap") or {}
    if spend_cap.get("status") not in (None, "off"):
        _console.print(terminal_text(spend_cap.get("message")))
    rows = body.get("connections") or []
    totals = body.get("totals") or {}
    scope = "all connections" if show_all else "active"
    table = Table(
        title=terminal_text(f"SharePoint extraction fleet ({len(rows)} {scope}, as of {body.get('as_of', '')})")
    )
    table.add_column("CONNECTION", style="bold")
    table.add_column("PHASE")
    table.add_column("FILES DONE/SEEN", justify="right")
    table.add_column("FILES/MIN", justify="right")
    table.add_column("FACTS DONE/PENDING")
    table.add_column("TOKENS IN/OUT", justify="right")
    table.add_column("EST. COST", justify="right")
    table.add_column("LAST CHECKPOINT")
    table.add_column("ERROR")

    for row in rows:
        run = row.get("run")
        files_done = run.get("files_done") if run else None
        files_seen = run.get("files_seen") if run else None
        files_cell = "—" if files_done is None else f"{files_done:,} / {files_seen:,}"
        phase_text = terminal_plain(_fmt_phase(run))
        phase = Text(f"{phase_text} STUCK?", style="bold red") if row.get("stuck") else Text(phase_text)
        error = _fmt_error_cell(run)
        table.add_row(
            *terminal_row(
                row.get("connection_name") or row.get("connection_id"),
                phase,
                files_cell,
                _fmt_rate(row.get("files_per_min")),
                _fmt_facts(row.get("facts")),
                _fmt_tokens((run or {}).get("usage") or {}),
                _fmt_cost(row.get("estimated_cost_usd")),
                _fmt_ago(row.get("checkpoint_age_s")),
                error[:60],
            )
        )
    _console.print(table)
    doomed = totals.get("skipped_doomed") or 0
    doomed_note = f", doomed skipped: {doomed:,}" if doomed else ""
    _console.print(
        f"Totals — connections: {totals.get('connections', 0)}, active: {totals.get('active', 0)}, "
        f"stuck: {totals.get('stuck', 0)}, files/min: {_fmt_rate(totals.get('files_per_min'))}, "
        f"facts done: {totals.get('facts_docs_done', 0):,}, est. cost: {_fmt_cost(totals.get('estimated_cost_usd'))}"
        f"{doomed_note}"
    )
    _print_jobs_strip(body.get("jobs"))


# `runs` is a Typer sub-app (not a flat command) so it can carry both the
# bare-invocation fleet dashboard (`agnes admin sharepoint runs`) AND a
# `cancel` subcommand (`agnes admin sharepoint runs cancel <run_id>`) —
# same shape as `activity_app` (`cli/commands/admin_activity.py`).
runs_app = typer.Typer(help="Show the extraction fleet dashboard and cancel runs.")
admin_sharepoint_app.add_typer(runs_app, name="runs", rich_help_panel=_SECTION_CRAWLS)


@runs_app.callback(invoke_without_command=True)
def runs(
    ctx: typer.Context,
    show_all: bool = typer.Option(
        False,
        "--all",
        help="Every SharePoint connection, running or not (default: only connections with a run active right now)",
    ),
    as_json: bool = typer.Option(False, "--json"),
    watch: bool = typer.Option(False, "--watch", help="Refresh every 10s until interrupted (Ctrl-C)"),
):
    """The extraction fleet dashboard, from the terminal: is it on pace, is
    anything stuck, what is it costing — one row per SharePoint connection.

    CLI counterpart to ``GET /api/admin/sharepoint/extraction/runs``, the
    same endpoint the ``/admin/extraction`` web dashboard polls. Default
    scope is connections with a run CURRENTLY active; ``--all`` broadens to
    every SharePoint connection, idle ones included. PG-only: on a
    DuckDB-backed instance this refuses with the typed
    ``501 requires_postgres_backend`` the API itself returns.
    """
    if ctx.invoked_subcommand is not None:
        # `agnes admin sharepoint runs cancel …` — the subcommand handles
        # itself; this callback's own body (the dashboard fetch/print) must
        # not also run.
        return

    def _fetch() -> Dict[str, Any]:
        qs = "?all=1" if show_all else "?active=1"
        resp = api_get(f"/api/admin/sharepoint/extraction/runs{qs}")
        if resp.status_code != 200:
            _fail(resp)
        return resp.json()

    if not watch:
        body = _fetch()
        if as_json:
            typer.echo(json.dumps(body, indent=2))
        else:
            _print_fleet_table(body, show_all=show_all)
        return

    try:
        while True:
            body = _fetch()
            if as_json:
                typer.echo(json.dumps(body, indent=2))
            else:
                _console.clear()
                _print_fleet_table(body, show_all=show_all)
            time.sleep(10)
    except KeyboardInterrupt:
        raise typer.Exit(0) from None


@runs_app.command("cancel")
def runs_cancel(
    run_id: str = typer.Argument(..., help="The run id (see `agnes admin sharepoint runs --json`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Force-close a run that Stop cannot reach.

    Force-close a run Stop alone cannot reach — a crawl whose loop is
    genuinely stuck never observes the cooperative stop flag either (the
    2026-09-02 incident this command answers: an hour of `running` with no
    checkpoint, ended by hand via two SQL updates and a re-trigger).

    CLI counterpart to ``POST /api/admin/sharepoint/extraction/runs/
    {run_id}/cancel``. Sets the SAME cooperative stop flag ``crawl-config
    ... stop`` would (so a merely-slow run still exits cleanly on its own),
    then force-finalizes the owning job to ``failed`` and closes the run
    row ``interrupted`` immediately — never waiting on a handler thread
    that may never notice. ``404`` for an unknown run id; ``409`` if the
    run is not currently ``running`` (already finished, or already
    cancelled).
    """
    resp = api_post(f"/api/admin/sharepoint/extraction/runs/{run_id}/cancel")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
    else:
        typer.echo(
            f"Cancelled run {run_id} (connection {body.get('connection_id') or 'unknown'}) — outcome: {body.get('outcome')}"
        )


@admin_sharepoint_app.command("facts-config", rich_help_panel=_SECTION_SETTINGS)
def facts_config(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    retry_mode: Optional[str] = typer.Option(
        None,
        "--retry-mode",
        help=f"Per-connection override for the corrective-retry policy: one of {', '.join(_RETRY_MODES)}. "
        "off = never retry a failing quote (cheapest, lowest recall); on_gate_fail = retry only when the "
        "verbatim gate still rejects part of the output (the instance default); always = retry even a "
        "document the deterministic repair already fixed, for maximum recall at maximum cost.",
    ),
    clear: bool = typer.Option(
        False, "--clear", help="Remove the override — this connection falls back to the instance-level default."
    ),
    transport: Optional[str] = typer.Option(
        None,
        "--transport",
        help="Per-connection override for which API carries the extraction calls: sync (immediate, bound by the "
        "account's per-minute token limit) or batch (Anthropic Batches API: no per-minute ceiling, half the price, "
        "hours of latency). Left untouched when not given.",
    ),
    clear_transport: bool = typer.Option(
        False, "--clear-transport", help="Remove the transport override — falls back to extraction.facts.transport."
    ),
    provider: Optional[str] = typer.Option(
        None,
        "--provider",
        help=f"Per-connection override for which LLM provider carries this stage's calls: one of "
        f"{', '.join(_PROVIDERS)}. inherit (the instance default) follows this instance's ai.provider; "
        "anthropic/vertex pin this stage regardless of it. The Anthropic Batches API has no Vertex "
        "equivalent — a connection resolved to vertex always runs the sync transport. Left untouched "
        "when not given.",
    ),
    clear_provider: bool = typer.Option(
        False, "--clear-provider", help="Remove the provider override — falls back to extraction.facts.provider."
    ),
    vertex_region: Optional[str] = typer.Option(
        None,
        "--vertex-region",
        help="Per-connection override for WHICH Vertex AI region a provider=vertex pass's client talks to, on "
        "top of this instance's own ai.vertex.region. Google enforces Claude-on-Vertex quotas per region, so "
        "pinning different connections to different regions raises the account's effective throughput. "
        "Lowercase letters, digits and dash ('global' allowed). Only meaningful when the resolved provider "
        "is vertex. Left untouched when not given.",
    ),
    clear_vertex_region: bool = typer.Option(
        False,
        "--clear-vertex-region",
        help="Remove the vertex_region override — falls back to extraction.facts.vertex_region, then this "
        "instance's ai.vertex.region.",
    ),
    cache_user_turn: Optional[bool] = typer.Option(
        None,
        "--cache-user-turn/--no-cache-user-turn",
        help="Per-connection override for the user-turn prompt-cache breakpoint: bill the corrective retry's "
        "re-send of the document as a cache read (0.1x) instead of fresh input (1.0x). The 1.25x cache WRITE "
        "is paid on EVERY document and the read only on a RETRIED one, so this pays exactly when THIS "
        "connection's retry rate clears 27.8% — read facts_retries / docs_extracted off its own run report "
        "rather than turning it on by default. Forced off under retry_mode 'off'.",
    ),
    clear_cache_user_turn: bool = typer.Option(
        False,
        "--clear-cache-user-turn",
        help="Remove the cache_user_turn override — falls back to extraction.facts.cache_user_turn.",
    ),
    exclude_path: List[str] = typer.Option(
        [],
        "--exclude-path",
        help="A glob, matched case-insensitively against each document's whole stored path ('*' is any "
        "run of characters, '/' included; '?' is one character), whose documents never reach fact "
        "extraction — e.g. '*/data room/*'. Repeatable; the "
        "given list REPLACES the stored one. Needs the facts_exclude_paths switch. Left untouched when not "
        "given.",
    ),
    clear_exclude_paths: bool = typer.Option(
        False, "--clear-exclude-paths", help="Remove every exclude path — all documents are extracted again."
    ),
    extract_since: Optional[str] = typer.Option(
        None,
        "--extract-since",
        help="A date (YYYY-MM-DD): fact extraction reads only documents last changed in SharePoint on or "
        "after it, so older documents are neither read nor counted as pending. Needs the "
        "facts_extract_since switch. Left untouched when not given.",
    ),
    clear_extract_since: bool = typer.Option(
        False,
        "--clear-extract-since",
        help="Remove the start date — documents changed before it become pending again.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Set or clear this connection's Claim Extraction settings.

    Set (or clear) this connection's own ``extraction.facts.retry_mode``,
    ``extraction.facts.transport``, ``extraction.facts.provider``,
    ``extraction.facts.vertex_region`` and/or
    ``extraction.facts.cache_user_turn``, overriding the instance-level
    defaults (cost-levers task, lever A) — a curated, high-stakes connection
    can keep the corrective retry ON and run sync (a dropped quote there is
    a lost citation, and its facts should land in minutes) while a
    long-tail connection runs with retries OFF on the Batches API, without
    an instance.yaml edit that would flip every connection at once.
    ``--provider`` is the same lever for the incident this knob exists to
    fix: a connection whose Anthropic key has hit its workspace usage cap
    can be pinned to ``vertex`` without waiting for the instance-wide
    ``ai.provider`` to change. ``--vertex-region`` is a further lever on
    top of that: Vertex enforces its Claude quotas PER REGION, so spreading
    several connections' passes across regions multiplies the account's
    effective throughput at the same per-call price.

    ``--retry-mode`` / ``--clear`` are mutually exclusive and one is
    required unless ``--transport`` / ``--clear-transport`` / ``--provider``
    / ``--clear-provider`` / ``--vertex-region`` / ``--clear-vertex-region``
    is given. Prints the RESOLVED values and where they came from
    (``connection`` or ``instance``) — the same shape the admin config
    drawer would show.
    """
    if clear and retry_mode is not None:
        typer.echo("Error: pass either --retry-mode or --clear, not both", err=True)
        raise typer.Exit(1)
    if clear_transport and transport is not None:
        typer.echo("Error: pass either --transport or --clear-transport, not both", err=True)
        raise typer.Exit(1)
    if clear_provider and provider is not None:
        typer.echo("Error: pass either --provider or --clear-provider, not both", err=True)
        raise typer.Exit(1)
    if clear_vertex_region and vertex_region is not None:
        typer.echo("Error: pass either --vertex-region or --clear-vertex-region, not both", err=True)
        raise typer.Exit(1)
    if clear_cache_user_turn and cache_user_turn is not None:
        typer.echo(
            "Error: pass either --cache-user-turn/--no-cache-user-turn or --clear-cache-user-turn, not both",
            err=True,
        )
        raise typer.Exit(1)
    touching_transport = clear_transport or transport is not None
    touching_provider = clear_provider or provider is not None
    touching_vertex_region = clear_vertex_region or vertex_region is not None
    touching_cache_user_turn = clear_cache_user_turn or cache_user_turn is not None
    if clear_exclude_paths and exclude_path:
        typer.echo("Error: pass either --exclude-path or --clear-exclude-paths, not both", err=True)
        raise typer.Exit(1)
    touching_exclude_paths = clear_exclude_paths or bool(exclude_path)
    if clear_extract_since and extract_since is not None:
        typer.echo("Error: pass either --extract-since or --clear-extract-since, not both", err=True)
        raise typer.Exit(1)
    touching_extract_since = clear_extract_since or extract_since is not None
    if (
        not clear
        and retry_mode is None
        and not touching_transport
        and not touching_provider
        and not touching_vertex_region
        and not touching_cache_user_turn
        and not touching_exclude_paths
        and not touching_extract_since
    ):
        typer.echo(
            "Error: one of --retry-mode or --clear is required "
            "(or --transport / --clear-transport / --provider / --clear-provider / "
            "--vertex-region / --clear-vertex-region / --cache-user-turn / "
            "--clear-cache-user-turn / --exclude-path / --clear-exclude-paths / "
            "--extract-since / --clear-extract-since)",
            err=True,
        )
        raise typer.Exit(1)
    if retry_mode is not None and retry_mode not in _RETRY_MODES:
        typer.echo(f"Error: --retry-mode must be one of {', '.join(_RETRY_MODES)}", err=True)
        raise typer.Exit(1)
    if transport is not None and transport not in ("sync", "batch"):
        typer.echo("Error: --transport must be sync or batch", err=True)
        raise typer.Exit(1)
    if provider is not None and provider not in _PROVIDERS:
        typer.echo(f"Error: --provider must be one of {', '.join(_PROVIDERS)}", err=True)
        raise typer.Exit(1)
    if vertex_region is not None and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", vertex_region.strip().lower()):
        typer.echo("Error: --vertex-region must be lowercase letters, digits and dash ('global' allowed)", err=True)
        raise typer.Exit(1)

    # The retry policy keeps its original contract (omitted == cleared), so a
    # transport/provider/vertex-region-only call re-sends the connection's
    # current retry override rather than wiping it.
    payload: dict = {"retry_mode": retry_mode}
    if (
        not clear
        and retry_mode is None
        and (
            touching_transport
            or touching_provider
            or touching_vertex_region
            or touching_cache_user_turn
            or touching_exclude_paths
            or touching_extract_since
        )
    ):
        current = api_get(f"/api/admin/source-connections/{connection_id}")
        if current.status_code != 200:
            # Same hard stop `crawl-config`'s own pre-read takes, and for
            # the same reason: `retry_mode` keeps the "omitted == cleared"
            # contract, so shrugging off a failed GET and sending the PATCH
            # with a null would wipe a retry override this call never meant
            # to touch.
            _fail(current)
        facts_now = (((current.json().get("config") or {}).get("extraction") or {}).get("facts")) or {}
        payload["retry_mode"] = facts_now.get("retry_mode")
    if touching_transport:
        payload["transport"] = None if clear_transport else transport
    if touching_provider:
        payload["provider"] = None if clear_provider else provider
    if touching_vertex_region:
        payload["vertex_region"] = None if clear_vertex_region else vertex_region
    if touching_cache_user_turn:
        payload["cache_user_turn"] = None if clear_cache_user_turn else cache_user_turn
    if touching_exclude_paths:
        payload["exclude_paths"] = None if clear_exclude_paths else list(exclude_path)
    if touching_extract_since:
        payload["extract_since"] = None if clear_extract_since else extract_since

    resp = api_patch(
        f"/api/admin/sharepoint/connections/{connection_id}/extraction/facts-config",
        json=payload,
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    resolved = body.get("retry_mode") or {}
    typer.echo(f"retry_mode: {resolved.get('value')} (source: {resolved.get('source')})")
    resolved_t = body.get("transport") or {}
    if resolved_t:
        typer.echo(f"transport: {resolved_t.get('value')} (source: {resolved_t.get('source')})")
    resolved_p = body.get("provider") or {}
    if resolved_p:
        typer.echo(
            f"provider: {resolved_p.get('value')} (source: {resolved_p.get('source')}) "
            f"— effective: {resolved_p.get('effective')}"
        )
    resolved_vr = body.get("vertex_region") or {}
    if resolved_vr:
        typer.echo(f"vertex_region: {resolved_vr.get('value')} (source: {resolved_vr.get('source')})")
    resolved_cut = body.get("cache_user_turn") or {}
    if resolved_cut:
        typer.echo(f"cache_user_turn: {resolved_cut.get('value')} (source: {resolved_cut.get('source')})")
    if "exclude_paths" in body:
        patterns = body.get("exclude_paths") or []
        typer.echo(f"exclude_paths: {', '.join(patterns) if patterns else '(none)'}")
    if "extract_since" in body:
        typer.echo(f"extract_since: {body.get('extract_since') or '(none)'}")


@admin_sharepoint_app.command("crawl-config", rich_help_panel=_SECTION_SETTINGS)
def crawl_config(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    min_modified: Optional[str] = typer.Option(
        None,
        "--min-modified",
        help="The connection-wide DEFAULT: crawl only files modified on/after this UTC date "
        "(YYYY-MM-DD) — applies to every scope that does not set its OWN filter via "
        "`agnes admin sharepoint scope bulk-add --min-modified` (TCRD-296 gap #80). Items modified "
        "before it are skipped and counted; an item with no modified timestamp is always kept.",
    ),
    clear: bool = typer.Option(False, "--clear", help="Remove the override — the connection crawls unfiltered."),
    schedule: Optional[str] = typer.Option(
        None,
        "--schedule",
        help="This connection's own crawl cadence (D.16): 'off' (never picked up by the scheduled sweep, "
        "regardless of the instance-wide cadence), 'instance' (follow extraction.schedule — the default), "
        "or a cadence string in the SAME grammar extraction.schedule itself uses ('every 15m'/'every 6h', "
        "'daily 03:00', 'daily 07:00,13:00', 'cron 0 3 * * *'). Requires the instance-wide sweep to be "
        "configured at all (docs/sharepoint-extraction.md) — this only narrows WHEN a running sweep picks "
        "this connection, it does not turn the sweep on by itself.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Set or clear this connection's crawl age filter and schedule.

    Set (or clear) this connection's own ``extraction.crawl.min_modified``
    age filter — the DEFAULT for any scope that does not set its own
    (TCRD-296 gap #80; see ``agnes admin sharepoint scope list``) — and/or
    its own ``extraction.crawl.schedule`` cadence (D.16).

    Exactly one of ``--min-modified`` / ``--clear`` is required UNLESS
    ``--schedule`` is given on its own. ``--schedule`` keeps its OWN value
    untouched when omitted (this call then only reports its currently
    resolved value); passing it on a call that also sets/clears
    ``min_modified`` sets both in the SAME request. Prints the RESOLVED
    values and where they came from (``connection``/``none`` for
    ``min_modified``; ``connection``/``default`` for ``schedule``) — the
    same shape the admin config drawer would show.
    """
    if clear and min_modified is not None:
        typer.echo("Error: pass either --min-modified or --clear, not both", err=True)
        raise typer.Exit(1)
    if not clear and min_modified is None and schedule is None:
        typer.echo("Error: pass at least one of --min-modified, --clear, or --schedule", err=True)
        raise typer.Exit(1)
    if min_modified is not None:
        try:
            date.fromisoformat(min_modified)
        except ValueError:
            typer.echo(f"Error: --min-modified must be an ISO YYYY-MM-DD date, got {min_modified!r}", err=True)
            raise typer.Exit(1) from None

    # `min_modified` keeps its ORIGINAL "omitted == cleared" contract on the
    # endpoint (same posture `facts_config`'s own `retry_mode` keeps
    # regardless of `transport`/`provider` — see that command's comment
    # above) — a `--schedule`-only call must re-send the connection's
    # CURRENT `min_modified` explicitly, or it would silently wipe it.
    touching_min_modified = clear or min_modified is not None
    payload: dict = {}
    if touching_min_modified:
        payload["min_modified"] = None if clear else min_modified
    elif schedule is not None:
        current = api_get(f"/api/admin/source-connections/{connection_id}")
        if current.status_code != 200:
            # A pre-read that fails is a hard stop, never a shrug: sending
            # the PATCH without `min_modified` would let that "omitted ==
            # cleared" contract wipe a filter this call never meant to touch.
            _fail(current)
        crawl_now = (((current.json().get("config") or {}).get("extraction") or {}).get("crawl")) or {}
        payload["min_modified"] = crawl_now.get("min_modified")
    if schedule is not None:
        payload["schedule"] = schedule

    resp = api_patch(
        f"/api/admin/sharepoint/connections/{connection_id}/extraction/crawl-config",
        json=payload,
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    resolved = body.get("min_modified") or {}
    typer.echo(f"min_modified: {resolved.get('value')} (source: {resolved.get('source')})")
    resolved_schedule = body.get("schedule") or {}
    if resolved_schedule:
        next_run = resolved_schedule.get("next_run_at")
        typer.echo(
            f"schedule: {resolved_schedule.get('value')} (source: {resolved_schedule.get('source')}) "
            f"— next run: {next_run or 'not scheduled'}"
        )


@scope_app.command("load")
def scope_load(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    scope_id: str = typer.Argument(..., help="source_scope_id of a folder or drive scope"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Load a scope on a never-walked library without crawling the connection.

    Starts a permission walk of the scope's drive alone. When it finishes, the content delta lists that drive
    once and ingests what the connection's scopes on it cover; other drives keep syncing meanwhile. Watch it with
    `agnes admin sharepoint access status` and `agnes admin sharepoint runs`. A drive that is already walked is
    reported and left alone. Needs document mode.
    """
    resp = api_post(f"/api/admin/sharepoint/connections/{connection_id}/scopes/load", json={"scope_id": scope_id})
    if resp.status_code not in (200, 202):
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body))
    elif body["status"] == "drive_already_managed":
        typer.echo(f"drive {body['drive_id']} is already walked; nothing started")
    else:
        typer.echo(f"drive {body['drive_id']}: job {body['job_id']}{' (already queued)' if body['deduped'] else ''}")


@scope_app.command("set-mode")
def scope_set_mode(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    scope: List[str] = typer.Option(
        [], "--scope", help="A source_scope_id to switch — repeatable. Mutually exclusive with --all."
    ),
    all_scopes: bool = typer.Option(
        False, "--all", help="Switch every scope on this connection — mutually exclusive with --scope."
    ),
    mode: str = typer.Option(
        ...,
        "--mode",
        help="manual, or mirrored for scopes that are already mirrored (mirrored mode is retired for new scopes)",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change the Read Model of many existing scopes in one call.

    Flip ``access_mode`` on many of this connection's EXISTING scopes in
    one call — the fast path for turning ACL mirroring off across a site
    split across hundreds of bulk-added scopes, without a per-scope
    ``POST …/scopes`` round trip. CLI counterpart to
    ``PATCH /api/admin/sharepoint/connections/{connection_id}/scopes/bulk``.

    Mirrored mode is retired: switching a scope to it removed the scope's
    documents. ``--mode mirrored`` is refused (``mirrored_mode_retired``)
    when any selected scope is not already mirrored; already mirrored scopes
    keep working and can be switched to ``manual``. SharePoint permissions
    will be enforced per document by the document access model instead.

    ``--mode manual`` is never all-or-nothing: every targeted scope is
    switched or reported failed independently (``--json`` for the full
    ``updated``/``failed`` breakdown).
    """
    if scope and all_scopes:
        typer.echo("Error: --scope and --all are mutually exclusive", err=True)
        raise typer.Exit(1)
    if not scope and not all_scopes:
        typer.echo("Error: pass --scope (repeatable) or --all", err=True)
        raise typer.Exit(1)
    if mode not in ("manual", "mirrored"):
        typer.echo("Error: --mode must be manual or mirrored", err=True)
        raise typer.Exit(1)

    body: dict = {"access_mode": mode}
    if all_scopes:
        body["all"] = True
    else:
        body["source_scope_ids"] = list(scope)

    resp = api_patch(f"/api/admin/sharepoint/connections/{connection_id}/scopes/bulk", json=body)
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    typer.echo(f"Updated {len(result['updated'])} scope(s) to {mode}, failed {len(result['failed'])}")
    for entry in result["failed"]:
        typer.echo(f"  failed: {entry['source_scope_id']} ({entry['reason']})")


@acl_app.command("map-site-group")
def acl_map_site_group(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    site_group: str = typer.Option(
        ..., "--site-group", help='Exact SharePoint site group displayName (e.g. "Members", "Owners")'
    ),
    group: List[str] = typer.Option(
        [], "--group", help="Agnes user_groups id to grant this site group's members — repeatable"
    ),
    unmap: bool = typer.Option(
        False, "--unmap", help="Remove this site group's mapping entirely — mutually exclusive with --group."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Map or unmap one SharePoint site group to Agnes groups.

    Map (or unmap) ONE SharePoint site group to one or more Agnes groups
    in this connection's ACL-mirroring site-group map.

    SharePoint site groups (Owners/Members/Visitors, or a custom one) are
    not enumerable through the app-only Graph surface the connector uses,
    so ACL mirroring cannot resolve them the way it resolves a direct user
    or an Entra security group — a scope granting one classifies
    ``unhonored: site_group`` and grants nobody until it is mapped here.

    The underlying API (``PATCH …/acl-site-group-map``) replaces the WHOLE
    map in one call; this command reads the connection's current map first
    and only changes the ONE ``--site-group`` entry, so mapping a second
    site group later never clobbers the first.

    A ``400 invalid_group_id`` is that same re-validation: an entry mapped
    earlier to an Agnes group that has since been deleted fails every later
    call. The error then names the site group holding it and the command
    that drops it; several stale entries cannot be dropped one call at a
    time, so it points at the admin page's "Map site groups…" form instead.
    """
    if group and unmap:
        typer.echo("Error: --group and --unmap are mutually exclusive", err=True)
        raise typer.Exit(1)
    if not group and not unmap:
        typer.echo("Error: pass --group (repeatable) or --unmap", err=True)
        raise typer.Exit(1)

    current = api_get(f"/api/admin/source-connections/{connection_id}")
    if current.status_code != 200:
        _fail(current)
    mapping = dict((current.json().get("config") or {}).get("acl_site_group_map") or {})
    if unmap:
        mapping.pop(site_group, None)
    else:
        mapping[site_group] = list(group)

    resp = api_patch(
        f"/api/admin/sharepoint/connections/{connection_id}/acl-site-group-map",
        json={"mapping": mapping},
    )
    if resp.status_code != 200:
        hint = _invalid_group_ids_hint(resp, mapping, None if unmap else site_group, connection_id)
        _fail(resp, hint)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    if unmap:
        typer.echo(f"Unmapped site group {site_group!r}.")
    else:
        typer.echo(f"Mapped site group {site_group!r} -> {', '.join(group)}")


@site_app.command("add")
def site_add(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    site_url: str = typer.Argument(..., help="The site's URL, e.g. https://contoso.sharepoint.com/sites/Project"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Register a site the app is granted; the next scheduled crawl picks it up.

    The site gets its own collection, granted to the groups set with
    ``agnes admin sharepoint site registration``. Registering a site that is
    already a scope changes nothing. A site SharePoint refuses answers
    ``409 site_not_granted``. CLI counterpart to
    ``POST /api/sharepoint/connections/{connection_id}/sites``.
    """
    resp = api_post(f"/api/sharepoint/connections/{connection_id}/sites", json={"site_url": site_url})
    if resp.status_code not in (200, 201):
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    verb = "Registered" if body.get("created") else "Already registered"
    name = terminal_plain(body.get("name") or body.get("site_id"))
    typer.echo(f"{verb}: {name} -> collection {body.get('collection_id')}")


@site_app.command("remove")
def site_remove(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    site_url: Optional[str] = typer.Option(None, "--url", help="The URL the site was registered with"),
    site_id: Optional[str] = typer.Option(None, "--site-id", help="The registered site's id (from `site list`)"),
    yes: bool = typer.Option(False, "--yes", help="Purge without asking"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Remove a registered site and purge it.

    Deletes the site's scope, its documents, their chunks, the facts
    extracted from them and its collection. This cannot be undone. CLI
    counterpart to ``DELETE /api/sharepoint/connections/{connection_id}/sites``.
    """
    if not site_url and not site_id:
        raise typer.BadParameter("Name the site with --url or --site-id.")
    if not yes and not typer.confirm(
        "Remove this site and permanently delete its documents and facts from Agnes?", default=False
    ):
        raise typer.Exit(1)
    params = {"site_id": site_id} if site_id else {"site_url": site_url}
    resp = api_delete(f"/api/sharepoint/connections/{connection_id}/sites", params=params, timeout=600.0)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Removed {body.get('site_id')}: {body.get('files_purged', 0)} document(s) purged.")


@site_app.command("list")
def site_list(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the sites registered on this connection by URL.

    CLI counterpart to ``GET /api/sharepoint/connections/{connection_id}/sites``.
    """
    resp = api_get(f"/api/sharepoint/connections/{connection_id}/sites")
    if resp.status_code != 200:
        _fail(resp)
    items = resp.json().get("items") or []
    if as_json:
        typer.echo(json.dumps(items, indent=2))
        return
    table = Table(title=f"Registered SharePoint sites ({len(items)})")
    table.add_column("site_id")
    table.add_column("name")
    table.add_column("url")
    table.add_column("collection")
    table.add_column("registered")
    for item in items:
        table.add_row(
            *terminal_row(
                item.get("site_id"),
                item.get("name"),
                item.get("site_url") or "-",
                item.get("collection_id") or "-",
                item.get("registered_at") or "-",
            )
        )
    _console.print(table)


@site_app.command("registration")
def site_registration_set(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    service_account: List[str] = typer.Option(
        [], "--service-account", help="Service account id that may register sites (repeatable)"
    ),
    group: List[str] = typer.Option([], "--group", help="Group id granted each new site's collection (repeatable)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Set who may register this connection's sites and which groups see them.

    Replaces both lists. The groups apply to sites registered from now on.
    CLI counterpart to
    ``PUT /api/admin/sharepoint/connections/{connection_id}/site-registration``.
    """
    resp = api_put(
        f"/api/admin/sharepoint/connections/{connection_id}/site-registration",
        json={"service_account_ids": service_account, "group_ids": group},
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Site registrars: {', '.join(body.get('service_account_ids') or []) or 'none'}")
    typer.echo(f"Groups granted each new site: {', '.join(body.get('group_ids') or []) or 'none'}")


@site_app.command("token")
def site_token(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    service_account: str = typer.Option(..., "--service-account", help="A service account named as a registrar"),
    expires_in_days: Optional[int] = typer.Option(None, "--expires-in-days", min=1, max=365),
    raw: bool = typer.Option(False, "--raw", help="Print only the raw token"),
):
    """Mint a token a site registrar uses to manage this connection's sites.

    The token can only add, remove and list this connection's sites. Minting
    it requires an interactive admin session: a PAT-authenticated admin gets a
    typed 403. CLI counterpart to
    ``POST /api/admin/sharepoint/connections/{connection_id}/site-registration/tokens``.
    """
    body: Dict[str, Any] = {"service_account_id": service_account}
    if expires_in_days is not None:
        body["expires_in_days"] = expires_in_days
    resp = api_post(f"/api/admin/sharepoint/connections/{connection_id}/site-registration/tokens", json=body)
    if resp.status_code != 201:
        _fail(resp)
    minted = resp.json()
    if raw:
        typer.echo(minted.get("token"))
        return
    typer.echo(f"Token {minted.get('prefix')}… expires {minted.get('expires_at') or 'never'}. Shown once:")
    typer.echo(minted.get("token"))
