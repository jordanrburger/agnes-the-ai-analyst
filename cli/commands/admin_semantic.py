"""`agnes admin semantic` — everything about the semantic layer that needs an
admin, in one group.

Block 6 of #1707. Three groups used to divide this surface by which endpoint
family they happened to call, not by anything a reader could predict:

  * ``agnes admin semantic-model``  — document CRUD
  * ``agnes admin semantic-source`` — where documents are synced from
  * ``agnes admin semantic-layer``  — the Keboola import-health report

All three read as "the semantic layer", so choosing between them was a memory
test. They are now one group, split by NOUN:

  * ``list`` / ``show`` / ``import`` / ``delete`` / ``detach`` / ``reattach`` /
    ``link-package`` / ``unlink-package``  — the documents
  * ``source add|list|update|preview|sync|rm`` — where documents come from
  * ``coverage`` / ``coverage tables`` / ``keboola-import`` / ``health`` /
    ``mute`` / ``mutes`` / ``unmute``       — is the layer any good

``keboola-import`` is the old ``admin semantic-layer coverage`` under an
honest name: it predicts what a *connected Keboola project's* semantic layer
would import, which is a different question from either coverage report here.

The non-admin half lives in :mod:`cli.commands.semantic_model` (``agnes
semantic-model``): search, show, export, validate, apply, context, schema,
validate-query, feedback. ``export`` and ``validate`` moved there on purpose —
reading a document you already have access to, and schema-checking a local
file with no server at all, are not admin operations.

The three old group spellings were hidden aliases for one release and are
gone; ``docs/semantic-layer.md`` keeps the old → new table.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import typer

from cli.client import api_delete, api_get, api_post, api_put, error_detail_object
from cli.lib.user_input import read_user_file
from cli.query_hints import volatile_count_lines
from src.semantic.adapters import adapter_names

admin_semantic_app = typer.Typer(help="Manage the semantic layer: documents, their sources and its health.")
_SECTION_MODELS = "Semantic models"
_SECTION_SOURCES = "Sources & imports"
_SECTION_HEALTH = "Health & checks"
_SECTION_REVIEW = "Feedback & review"
_SECTION_LINKS = "Dataset links"

# ---------------------------------------------------------------------------
# Endpoints, named once
# ---------------------------------------------------------------------------

_MODELS_PATH = "/api/admin/semantic-models"
_SOURCES_PATH = "/api/admin/semantic-sources"
_COVERAGE_PATH = "/api/admin/semantic-model/coverage"
_COVERAGE_TAGS_PATH = "/api/admin/semantic-model/coverage/tags"
_TABLE_COVERAGE_PATH = "/api/admin/semantic-coverage"
_DRAFTER_ACCESS_PATH = "/api/admin/semantic-coverage/drafter-access"
_KEBOOLA_IMPORT_PATH = "/api/admin/semantic-layer/coverage"
_HEALTH_PATH = "/api/admin/semantic-layer/health"
_MUTES_PATH = "/api/admin/semantic-layer/mutes"
_DATASET_LINKS_PATH = "/api/admin/semantic-dataset-links"

_COVERAGE_DOMAINS = ("semantic", "metrics", "glossary", "skill", "agent", "knowledge_base")
_COVERAGE_TAGGABLE = ("marketplace_plugin", "agent", "memory_domain")
_STATUS_GLYPHS = {"ok": "ok", "partial": "partial", "missing": "MISSING", "not_applicable": "n/a"}
_MUTE_SCOPE_FORMS = ("source:<source-id>", "domain:<domain>", "source:<source-id>:domain:<domain>")

# Keboola import skip reasons, in the wording an operator can act on.
_REASON_LABELS = {
    "missing_name": "no name upstream",
    "embedded_sql_comment": "SQL comment in the expression swallows the FROM clause",
    "foreign_alias_reference": "references another dataset via an alias (needs a relationship)",
    "ambiguous_relationship": "more than one relationship touches this dataset",
    "unsupported_relationship_type": "relationship type is not supported",
    "unverified_relationship_direction": "dataset sits on the unverified side of the relationship",
}


# ---------------------------------------------------------------------------
# Error rendering
# ---------------------------------------------------------------------------


def _fail(resp) -> None:
    try:
        body = resp.json()
    except Exception:
        body = {}
    detail = body.get("detail") if isinstance(body, dict) else None
    msg = (
        detail
        if isinstance(detail, str)
        else (json.dumps(detail) if detail is not None else (resp.text or f"HTTP {resp.status_code}"))
    )
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


def _detail(resp) -> dict:
    """The typed ``detail`` object, or ``{}`` — never an exception.

    A non-JSON error body (a proxy's HTML 502, say) must not turn a refusal
    into a traceback: the caller still needs to print SOMETHING actionable.
    """
    try:
        detail = resp.json().get("detail")
    except Exception:
        return {}
    return detail if isinstance(detail, dict) else {}


def _not_found(ref: str) -> None:
    typer.echo(f"Semantic model not found: {ref}", err=True)
    typer.echo("Try: agnes admin semantic list", err=True)
    raise typer.Exit(1)


def _source_not_found(source_id: str) -> None:
    typer.echo(f"Semantic source not found: {source_id}", err=True)
    typer.echo("Try: agnes admin semantic source list", err=True)
    raise typer.Exit(1)


def _fail_needs_postgres(resp, what: str) -> None:
    """Turn the PG-only 501 into the one sentence that names the fix.

    Coverage, health, mutes and the feedback queue live in Postgres-only
    tables (A3 PG-first ratchet). Printing the raw 501 body would leave the
    reader guessing that their request was malformed.
    """
    if resp.status_code != 501:
        return
    typer.echo(
        f"{what} needs the Postgres app-state backend — this instance still runs the frozen "
        "DuckDB backend. Migrate it (see docs/migrations.md) to use this command.",
        err=True,
    )
    raise typer.Exit(1)


# ---------------------------------------------------------------------------
# The documents — `agnes admin semantic list|show|import|delete|…`
# ---------------------------------------------------------------------------


@admin_semantic_app.command("list", rich_help_panel=_SECTION_MODELS)
def list_models(
    term: str | None = typer.Argument(None, help="Filter by substring in slug/name/description"),
    limit: int = typer.Option(50, "--limit", help="Max rows to show"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Every stored semantic model, at any status (admin only).

    Reads `GET /api/admin/semantic-models`, which is why it sees drafts and
    invalid documents. The non-admin listing is `agnes semantic-model search
    <term>`, which reads the public, resource-gated search endpoint and shows
    only what the caller may actually read.
    """
    resp = api_get(_MODELS_PATH)
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    if term:
        needle = term.lower()
        rows = [
            r
            for r in rows
            if needle in " ".join(filter(None, [r.get("slug"), r.get("name"), r.get("description")])).lower()
        ]
    total = len(rows)
    rows = rows[:limit]

    if as_json:
        typer.echo(json.dumps(rows, indent=2, default=str))
        return

    typer.echo(f"Semantic models: {len(rows)}")
    for r in rows:
        typer.echo(f"{r.get('id', ''):<28}  {r.get('slug', ''):<20}  {r.get('source', ''):<10}  {r.get('status', '')}")
    if total > len(rows):
        typer.echo(f"… {total - len(rows)} more — raise --limit or narrow with a search term")


@admin_semantic_app.command("show", rich_help_panel=_SECTION_MODELS)
def show_model(
    model_ref: str = typer.Argument(..., help="Model id or slug"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """One model's stored metadata, at any status (admin only).

    Not the document body — `agnes semantic-model export <slug>` is that.
    The non-admin counterpart is `agnes semantic-model show <slug>`, which
    resolves through the public search endpoint and therefore only sees
    models the caller may read.
    """
    resp = api_get(f"{_MODELS_PATH}/{model_ref}")
    if resp.status_code == 404:
        _not_found(model_ref)
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"ID:          {row.get('id')}")
    typer.echo(f"Slug:        {row.get('slug')}")
    typer.echo(f"Name:        {row.get('name')}")
    typer.echo(f"Source:      {row.get('source')} (source_ref={row.get('source_ref')})")
    typer.echo(f"Status:      {row.get('status')}")
    typer.echo(f"Spec version: {row.get('spec_version')}")
    if row.get("content_hash"):
        typer.echo(f"Content hash: {row.get('content_hash')}")


@admin_semantic_app.command("import", rich_help_panel=_SECTION_MODELS)
def import_model(
    path: str = typer.Argument(..., help="Path to a local semantic-model YAML document"),
    description: str | None = typer.Option(None, "--description", help="Optional description to store"),
):
    """Upload a local document, bypassing the moderation queue (admin only).

    Creates or replaces the hand-authored (`source='manual'`) model the
    document declares. The any-user write path is `agnes semantic-model
    apply`, which queues a non-admin's document for review instead.

    A document imported from a registered source (git/upload/connection) —
    see `agnes admin semantic source` — is owned by that source and cannot be
    edited here; only a manually-imported document stays editable through
    this API. Pre-check the file offline first: `agnes semantic-model
    validate <file>`.
    """
    p = Path(path)
    if not p.exists():
        typer.echo(f"Path not found: {path}", err=True)
        raise typer.Exit(1)
    text = read_user_file(p)
    payload = {"document": text}
    if description is not None:
        payload["description"] = description
    resp = api_post(_MODELS_PATH, json=payload)
    if resp.status_code == 422:
        body = error_detail_object(resp) or {}
        if isinstance(body, dict) and body.get("code") == "slug_reserved":
            typer.echo(f"Failed: {body.get('message')}", err=True)
            raise typer.Exit(1)
        errors = body.get("errors") if isinstance(body, dict) else None
        typer.echo("Document failed schema validation:", err=True)
        for e in errors or [body]:
            typer.echo(f"  {e}", err=True)
        typer.echo("  Check it offline first: agnes semantic-model validate <file>", err=True)
        raise typer.Exit(1)
    if resp.status_code not in (200, 201):
        _fail(resp)
    body = resp.json()
    typer.echo(f"Imported semantic model id={body.get('id')} slug={body.get('slug')}")
    notice = body.get("reread_notice") or {}
    if notice.get("message"):
        typer.echo(notice["message"])


@admin_semantic_app.command("delete", rich_help_panel=_SECTION_MODELS)
def delete_model(
    model_ref: str = typer.Argument(..., help="Model id or slug"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Remove one stored model and its flat projection (admin only).

    Deletes the document row AND prunes what it projected into
    `metric_definitions` / `glossary_terms` / `column_metadata`, so nothing is
    left pointing at a model that no longer exists. A source-owned model is
    refused (`409`) — a scheduled sync would simply recreate it; `detach` it
    first if the document is wrong at the source and you intend to own it
    here.
    """
    if not yes:
        if not typer.confirm(f"Delete {model_ref}? Its metrics/glossary/column projections go with it."):
            raise typer.Abort()
    resp = api_delete(f"{_MODELS_PATH}/{model_ref}")
    if resp.status_code == 404:
        _not_found(model_ref)
    if resp.status_code == 409:
        detail = _detail(resp)
        typer.echo(detail.get("message") or f"{model_ref} is owned by a semantic source.", err=True)
        if detail.get("source_removed"):
            typer.echo(f"  Detach it first, then delete it: agnes admin semantic detach {model_ref}", err=True)
        else:
            typer.echo(
                "  A sync would recreate it. Either delete it at the source, or "
                f"detach it first: agnes admin semantic detach {model_ref}",
                err=True,
            )
        raise typer.Exit(1)
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"Deleted {model_ref}")


@admin_semantic_app.command("detach", rich_help_panel=_SECTION_MODELS)
def detach_model(
    model_ref: str = typer.Argument(..., help="Model id or slug"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Stop sync from overwriting a source-owned model so it can be edited.

    Edit it afterwards through (`agnes admin semantic import`, `agnes semantic-model apply`, or
    the web UI). PG-only (A3 ratchet) — 501s naming the feature on a
    DuckDB-backed instance."""
    if not yes:
        if not typer.confirm(f"Detach {model_ref}? Sync will stop overwriting it until you re-attach."):
            raise typer.Abort()
    resp = api_post(f"{_MODELS_PATH}/{model_ref}/detach", json={"confirm_detach": True})
    if resp.status_code == 404:
        _not_found(model_ref)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Detached {model_ref}")


@admin_semantic_app.command("reattach", rich_help_panel=_SECTION_MODELS)
def reattach_model(
    model_ref: str = typer.Argument(..., help="Model id or slug"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Return a detached model to sync, discarding any local edits.

    Returns a detached model to the sync path — the next sync run
    rewrites its document from the source, discarding any local edit."""
    if not yes:
        resp = api_get(f"{_MODELS_PATH}/{model_ref}")
        row = resp.json() if resp.status_code == 200 else {}
        source_content_hash = row.get("source_content_hash")
        # NULL means no sync has run since detach yet — "unknown", not
        # "changed" (a bare `!=` would misreport that).
        changed = source_content_hash is not None and source_content_hash != row.get("detach_base_hash")
        warning = " The source has changed since you detached it." if changed else ""
        if not typer.confirm(f"Re-attach {model_ref}? Your local edits will be replaced at the next sync.{warning}"):
            raise typer.Abort()
    resp = api_post(f"{_MODELS_PATH}/{model_ref}/reattach", json={"confirm_reattach": True})
    if resp.status_code == 404:
        _not_found(model_ref)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Re-attached {model_ref}")


@admin_semantic_app.command("link-package", rich_help_panel=_SECTION_MODELS)
def link_package(
    slug: str = typer.Argument(..., help="Model slug"),
    package_id: str = typer.Argument(..., help="Data Package id"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Link a semantic model to a data package so its readers can see it.

    Link a semantic model to a Data Package, granting it that package's
    visibility for non-admin readers (search/export). Idempotent: linking an
    already-linked pair is a no-op."""
    resp = api_post(f"{_MODELS_PATH}/{slug}/packages", json={"package_id": package_id})
    if resp.status_code == 404:
        detail = (resp.json() or {}).get("detail")
        if detail == "data_package_not_found":
            typer.echo(f"Data package not found: {package_id}", err=True)
            raise typer.Exit(1)
        _not_found(slug)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(
        f"Linked '{slug}' to package '{package_id}'. Packages: {', '.join(body.get('package_ids', [])) or '(none)'}"
    )


@admin_semantic_app.command("unlink-package", rich_help_panel=_SECTION_MODELS)
def unlink_package(
    slug: str = typer.Argument(..., help="Model slug"),
    package_id: str = typer.Argument(..., help="Data Package id"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Unlink a semantic model from a data package.

    Unlink a semantic model from a Data Package. Idempotent: unlinking a
    pair that was never linked is a no-op."""
    resp = api_delete(f"{_MODELS_PATH}/{slug}/packages/{package_id}")
    if resp.status_code == 404:
        _not_found(slug)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(
        f"Unlinked '{slug}' from package '{package_id}'. Packages: {', '.join(body.get('package_ids', [])) or '(none)'}"
    )


# ---------------------------------------------------------------------------
# Where documents come from — `agnes admin semantic source …`
# ---------------------------------------------------------------------------

source_app = typer.Typer(help="Manage where semantic documents are synced from.")
admin_semantic_app.add_typer(source_app, name="source", rich_help_panel=_SECTION_SOURCES)


@source_app.command("add")
def add_source(
    kind: str = typer.Option(..., "--kind", help="git | upload | connection"),
    name: str = typer.Option(..., "--name", help="Display name"),
    adapter: str = typer.Option(
        "native",
        "--adapter",
        # Generated from the registry, never hand-listed: the literal this
        # replaced advertised a `databricks_semantic` that was never
        # registered, so anyone who followed `--help` got a 400.
        help=f"Adapter: {' | '.join(adapter_names())} (default: native)",
    ),
    repo_url: str | None = typer.Option(None, "--repo-url", help="git: repository URL"),
    ref: str | None = typer.Option(None, "--ref", help="git: branch/tag (default: repo default)"),
    glob: str | None = typer.Option(
        None,
        "--glob",
        help="git: glob for document files (default: **/*.yaml; **/model.bim for powerbi_tmsl, **/*.tmdl for powerbi_tmdl)",
    ),
    token_env: str | None = typer.Option(
        None,
        "--token-env",
        help="git: env var holding the clone token (advanced; `source set-secret` stores one in the vault)",
    ),
    file: str | None = typer.Option(None, "--file", help="upload: local document to read into config.documents"),
    directory: str | None = typer.Option(
        None,
        "--dir",
        help="upload (powerbi_tmdl): local Power BI project folder; every .tmdl file under it is read into config.files",
    ),
    disabled: bool = typer.Option(False, "--disabled", help="Create disabled (excluded from sync)"),
):
    """Register a source to sync semantic models from."""
    config: dict = {}
    if kind == "git":
        if not repo_url:
            typer.echo("--repo-url is required for --kind git", err=True)
            raise typer.Exit(2)
        config = {"repo_url": repo_url}
        if ref:
            config["ref"] = ref
        if glob:
            config["glob"] = glob
        if token_env:
            config["token_env"] = token_env
    elif kind == "upload":
        if not file and not directory:
            typer.echo("--file or --dir is required for --kind upload", err=True)
            raise typer.Exit(2)
        if directory:
            root = Path(directory)
            if not root.is_dir():
                typer.echo(f"Folder not found: {directory}", err=True)
                raise typer.Exit(1)
            files = {
                p.relative_to(root).as_posix(): read_user_file(p) for p in sorted(root.rglob("*.tmdl")) if p.is_file()
            }
            if not files:
                typer.echo(f"No .tmdl files under {directory}", err=True)
                raise typer.Exit(1)
            config = {"files": files}
        else:
            p = Path(file)
            if not p.exists():
                typer.echo(f"Path not found: {file}", err=True)
                raise typer.Exit(1)
            config = {"documents": [read_user_file(p)]}
    elif kind == "connection":
        config = {}
    else:
        typer.echo(f"Unknown --kind {kind!r} (expected git, upload or connection)", err=True)
        raise typer.Exit(2)

    resp = api_post(
        _SOURCES_PATH,
        json={"kind": kind, "name": name, "adapter": adapter, "config": config, "enabled": not disabled},
    )
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    typer.echo(f"Created semantic source id={body.get('id')} kind={kind}")


def _owned_models_cell(row: dict) -> str:
    """How many semantic models this source owns, for the table column.

    ``last_sync_status`` answers "did the fetch work", never "did it bring
    anything back" (#1707), so the count is what separates a healthy source
    from one silently scoped at an empty upstream. A server too old to send
    the field renders ``-`` rather than a confident ``0 models`` nobody
    claimed.
    """
    count = row.get("owned_model_count")
    if not isinstance(count, int):
        return "-"
    return f"{count} model" + ("" if count == 1 else "s")


def _scan_scope_cell(row: dict) -> str:
    """What the source's sync actually looked at, for the end of the row.

    The model count says whether anything came back; it cannot say whether
    the scan could see anything in the first place — a Snowflake source whose
    role holds no grant on an existing semantic view syncs `ok` and owns 0
    models, exactly like one pointed at an empty database (finding A17 on
    #1707). Naming the database/schema/role, project, catalog or repository
    is what makes that checkable. Absent (or a server too old to send it)
    prints nothing rather than an empty claim.
    """
    scope = row.get("scan_scope")
    if not isinstance(scope, str) or not scope:
        return ""
    return f"  scanned {scope}"


@source_app.command("list")
def list_sources(
    enabled_only: bool = typer.Option(False, "--enabled-only", help="Only show enabled sources"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """List registered semantic sources with their model counts.

    List registered semantic sources, each with the number of semantic
    models it owns and what it scans.

    "Synced ok" only means the fetch worked; a source scoped at an upstream
    with nothing in it stays green forever while importing nothing, and the
    model count is what tells the two apart (#1707). The scope goes one step
    further: a count of 0 still cannot separate "there is nothing upstream"
    from "the role/scope I connect with cannot see it", so the row also names
    the database/schema/role (or project, catalog, repository) that was
    scanned.
    """
    params = {"enabled_only": enabled_only} if enabled_only else None
    resp = api_get(_SOURCES_PATH, params=params)
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    if as_json:
        typer.echo(json.dumps(rows, indent=2, default=str))
        return
    typer.echo(f"Semantic sources: {len(rows)}")
    silently_empty = []
    for r in rows:
        state = "enabled" if r.get("enabled") else "disabled"
        last = r.get("last_sync_status") or "never synced"
        owned = _owned_models_cell(r)
        typer.echo(
            f"{r.get('id', ''):<16}  {r.get('kind', ''):<10}  {r.get('name', ''):<24}  "
            f"{state:<9}  {owned:<10}  {last}{_scan_scope_cell(r)}{'  token stored' if r.get('secret_stored') else ''}"
        )
        # A source that synced and imported nothing is the finding this
        # column exists for; one that has never run yet owning nothing is
        # simply not started, and flagging it would train the eye to skip
        # the warning.
        count = r.get("owned_model_count")
        if r.get("last_sync_status") == "ok" and isinstance(count, int) and count == 0:
            silently_empty.append(str(r.get("id") or ""))
    if silently_empty:
        typer.echo(
            f"\n{len(silently_empty)} source(s) synced but own no models: {', '.join(silently_empty)}\n"
            "  The fetch worked and brought nothing back — check the source's scope/config, "
            "then: agnes admin semantic source sync <id>"
        )


@source_app.command("sync")
def sync_source(
    source_id: str = typer.Argument(..., help="Semantic source id"),
):
    """Fetch and import one semantic source now.

    Fetch and import one source now. A failed fetch imports nothing and
    is recorded on the source, never mistaken for "upstream went empty"."""
    resp = api_post(f"{_SOURCES_PATH}/{source_id}/sync")
    if resp.status_code == 404:
        _source_not_found(source_id)
    if resp.status_code != 200:
        _fail(resp)
    report = resp.json()
    typer.echo(
        f"written {report.get('models_written', 0)}  "
        f"unchanged {report.get('models_unchanged', 0)}  "
        f"detached {report.get('models_detached', 0)}  "
        f"pruned {len(report.get('models_pruned') or [])}  "
        f"invalid {len(report.get('invalid') or [])}"
    )
    if report.get("models_detached"):
        typer.echo("detached models keep your version; the sync only notes whether the source changed.")
    if report.get("models_skipped"):
        typer.echo(f"left out by the source's model filter: {', '.join(report['models_skipped'])}")
    if report.get("prune_skipped"):
        typer.echo(f"nothing pruned: {report['prune_skipped']} Stored models were kept.")
    for bad in report.get("invalid") or []:
        errors = bad.get("errors") or []
        typer.echo(f"  skipped a document: {'; '.join(errors)}", err=True)


_OBJECT_KINDS = {
    "dataset": "datasets",
    "field": "fields",
    "metric": "metrics",
    "relationship": "relationships",
    "term": "glossary",
}


def _object_ref(raw: str) -> tuple[str, str, str]:
    model, sep, rest = raw.partition(":")
    kind, sep2, name = rest.partition(":")
    if not sep or not sep2 or not model or not name or kind not in _OBJECT_KINDS:
        typer.echo(
            f"Bad object {raw!r}: use MODEL:KIND:NAME, KIND one of {', '.join(_OBJECT_KINDS)} "
            "(a field is DATASET.FIELD)",
            err=True,
        )
        raise typer.Exit(2)
    return model, _OBJECT_KINDS[kind], name


def _get_source(source_id: str) -> dict:
    resp = api_get(f"{_SOURCES_PATH}/{source_id}")
    if resp.status_code == 404:
        _source_not_found(source_id)
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _object_settings(config: dict, exclude: list[str], restore: list[str]) -> dict:
    objects: dict = {
        m: {k: list(v) for k, v in kinds.items()} for m, kinds in (config.get("exclude_objects") or {}).items()
    }
    for raw in exclude:
        model, kind, name = _object_ref(raw)
        names = objects.setdefault(model, {}).setdefault(kind, [])
        if name not in names:
            names.append(name)
    for raw in restore:
        model, kind, name = _object_ref(raw)
        names = objects.get(model, {}).get(kind, [])
        if name in names:
            names.remove(name)
    return objects


@source_app.command("update")
def update_source(
    source_id: str = typer.Argument(..., help="Semantic source id"),
    name: str | None = typer.Option(None, "--name", help="New display name"),
    only: list[str] = typer.Option(
        [], "--only", help="Sync only this model (repeatable); models added upstream later are not synced"
    ),
    all_models: bool = typer.Option(
        False, "--all-models", help="Sync every upstream model again (clears --only and --exclude)"
    ),
    exclude: list[str] = typer.Option([], "--exclude", help="Stop syncing this model and remove it (repeatable)"),
    restore: list[str] = typer.Option([], "--restore", help="Sync this excluded model again (repeatable)"),
    exclude_object: list[str] = typer.Option(
        [],
        "--exclude-object",
        help="Leave out MODEL:KIND:NAME, KIND = dataset|field|metric|relationship|term (repeatable)",
    ),
    restore_object: list[str] = typer.Option([], "--restore-object", help="Bring back MODEL:KIND:NAME (repeatable)"),
    interval: int | None = typer.Option(
        None, "--interval", help="Hours between scheduled syncs: 1, 6, 12, 24 or 168; 0 = manual sync only"
    ),
    enable: bool | None = typer.Option(None, "--enable/--disable", help="Include in or exclude from sync"),
):
    """Change which models a source syncs, what it leaves out, and how often.

    Also renames, enables or disables it. A model or object a source leaves out is removed on the next sync and stays out.
    `agnes admin semantic source preview <id>` lists what the source sees upstream.
    """
    config = _get_source(source_id).get("config") or {}
    body: dict = {}
    if name is not None:
        body["name"] = name
    if enable is not None:
        body["enabled"] = enable
    if all_models:
        body["include_models"] = None
        body["exclude_models"] = []
    if only:
        body["include_models"] = list(only)
    if exclude or restore:
        current = set(body.get("exclude_models", config.get("exclude_models") or []))
        body["exclude_models"] = sorted((current | set(exclude)) - set(restore))
    if exclude_object or restore_object:
        body["exclude_objects"] = _object_settings(config, exclude_object, restore_object)
    if interval is not None:
        body["sync_interval_hours"] = interval
    if not body:
        typer.echo("Nothing to change. See --help.", err=True)
        raise typer.Exit(2)
    resp = api_put(f"{_SOURCES_PATH}/{source_id}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Updated {source_id}. The next sync applies it: agnes admin semantic source sync {source_id}")


def _object_line(label: str, names: list[str], excluded: set[str]) -> str:
    shown = [f"{n} (left out)" if n in excluded else n for n in names]
    return f"    {label}: {', '.join(shown) if shown else '-'}"


@source_app.command("preview")
def preview_source(
    source_id: str = typer.Argument(..., help="Semantic source id"),
    detail: bool = typer.Option(False, "--detail", help="List each model's datasets, fields, metrics and terms"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Show the models a source sees upstream and which of them it syncs.

    Nothing is imported. Server only: the server reads the source with its own
    stored settings and credentials, and nothing of it is pulled locally."""
    resp = api_post(f"{_SOURCES_PATH}/preview", json={"source_id": source_id})
    if resp.status_code == 404:
        _source_not_found(source_id)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "origin": "server"}, indent=2, default=str))
        return
    hours = body.get("sync_interval_hours")
    typer.echo(f"Sync: {'manual only' if hours == 0 else f'every {hours} h'}")
    if body.get("include_models") is not None:
        typer.echo("Only the selected models sync; models added upstream later do not.")
    models = body.get("models") or []
    typer.echo(f"Upstream models: {len(models)}")
    for model in models:
        mark = "sync" if model.get("selected") else "skip"
        removed = model.get("removed") or {}
        dropped = sum(len(v) for v in removed.values())
        extra = f"  ({dropped} object(s) left out)" if dropped and model.get("selected") else ""
        typer.echo(
            f"  [{mark}] {model.get('name')}  {len(model.get('datasets') or [])} datasets  "
            f"{len(model.get('metrics') or []) + sum(len(d.get('metrics') or []) for d in model.get('datasets') or [])} metrics{extra}"
        )
        if not detail:
            continue
        for dataset in model.get("datasets") or []:
            gone = set(removed.get("datasets") or [])
            fields_gone = {
                f.split(".", 1)[1] for f in removed.get("fields") or [] if f.startswith(f"{dataset['name']}.")
            }
            typer.echo(f"    dataset {dataset['name']}{' (left out)' if dataset['name'] in gone else ''}")
            typer.echo("  " + _object_line("fields", dataset.get("fields") or [], fields_gone))
        metrics = [m["name"] for m in model.get("metrics") or []]
        metrics += [m["name"] for d in model.get("datasets") or [] for m in d.get("metrics") or []]
        typer.echo(_object_line("metrics", metrics, set(removed.get("metrics") or [])))
        typer.echo(
            _object_line(
                "relationships",
                [r["name"] for r in model.get("relationships") or []],
                set(removed.get("relationships") or []),
            )
        )
        typer.echo(_object_line("terms", model.get("glossary") or [], set(removed.get("glossary") or [])))
    if body.get("unreadable_documents"):
        typer.echo(f"{body['unreadable_documents']} document(s) could not be read and are not listed.")
    typer.echo("source: server")


def _secret_refused(resp, source_id: str) -> None:
    if resp.status_code == 404:
        _source_not_found(source_id)
    if resp.status_code == 409 and _detail(resp).get("error") == "feature_disabled":
        typer.echo(
            "Storing a git token in the vault is switched off on this instance "
            "(features.semantic_source_vault_token_enabled).",
            err=True,
        )
        raise typer.Exit(1)
    _fail(resp)


@source_app.command("set-secret")
def set_source_secret(
    source_id: str = typer.Argument(..., help="Semantic source id of a git source"),
    token_stdin: bool = typer.Option(
        False, "--token-stdin", help="Read the token from stdin instead of a hidden prompt"
    ),
):
    """Store the git access token of a private-repository source in the vault.

    The token is read from stdin (`--token-stdin`) or a hidden prompt, never
    from the command line, and is not shown again. A sync then clones with it
    ahead of the source's `token_env`.
    """
    value = sys.stdin.read().strip() if token_stdin else typer.prompt("Git access token", hide_input=True).strip()
    if not value:
        typer.echo("No token given.", err=True)
        raise typer.Exit(2)
    resp = api_put(f"{_SOURCES_PATH}/{source_id}/secret", json={"value": value})
    if resp.status_code != 204:
        _secret_refused(resp, source_id)
    typer.echo(f"Stored the git token for semantic source {source_id}")


@source_app.command("clear-secret")
def clear_source_secret(
    source_id: str = typer.Argument(..., help="Semantic source id of a git source"),
):
    """Remove the stored git token of a semantic source.

    The clone then falls back to the source's token_env, or to no credential.
    """
    resp = api_delete(f"{_SOURCES_PATH}/{source_id}/secret")
    if resp.status_code != 204:
        _secret_refused(resp, source_id)
    typer.echo(f"Removed the git token for semantic source {source_id}")


@source_app.command("rm")
def remove_source(
    source_id: str = typer.Argument(..., help="Semantic source id from `agnes admin semantic source list`"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Unregister one semantic source (admin only).

    Removes the sync configuration, not the models it already imported: those
    rows stay, and `agnes admin semantic health` reports them as models whose
    source is gone. Delete them explicitly with `agnes admin semantic delete`
    if that is what you meant.
    """
    if not yes:
        if not typer.confirm(f"Remove semantic source {source_id}? Models it already imported are kept."):
            raise typer.Abort()
    resp = api_delete(f"{_SOURCES_PATH}/{source_id}")
    if resp.status_code == 404:
        _source_not_found(source_id)
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"Removed semantic source {source_id}")
    typer.echo("  Models it imported are still stored — see: agnes admin semantic health")


# ---------------------------------------------------------------------------
# Cross-domain coverage (F4.1) — `agnes admin semantic coverage …`
# ---------------------------------------------------------------------------

# No `help=` on purpose: Typer prefers it over the callback docstring, and the
# whole point of the two long docstrings below is that a reader can tell the
# three near-identical "coverage" reports apart from `--help` alone.
coverage_app = typer.Typer(invoke_without_command=True)
admin_semantic_app.add_typer(coverage_app, name="coverage", rich_help_panel=_SECTION_SOURCES)


def _print_coverage(*, source: str | None, as_json: bool) -> None:
    """Render `GET /api/admin/semantic-model/coverage` as a source × domain grid.

    Server-side computation, so there is no local/server scope to choose:
    the report is a fact about the SERVER's registry and connections, and a
    laptop has neither. (Command-UX standard: no new boolean scope flag —
    there is no second scope to name here.)
    """
    params = {"source": source} if source else None
    resp = api_get(_COVERAGE_PATH, params=params)
    _fail_needs_postgres(resp, "Coverage")
    if resp.status_code != 200:
        _fail(resp)

    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return

    sources = body.get("sources") or []
    if not sources:
        hint = f" for --source {source}" if source else ""
        typer.echo(f"No data sources to report on{hint}.")
        typer.echo("  Connect one at /admin/data-sources, or `agnes admin connection add`.")
        return

    widths = {d: max(len(d), 12) for d in _COVERAGE_DOMAINS}
    name_width = max(max(len(s.get("name") or s["source_id"]) for s in sources), 6)
    header = "SOURCE".ljust(name_width) + "  " + "  ".join(d.ljust(widths[d]) for d in _COVERAGE_DOMAINS)
    typer.echo(header)
    for entry in sources:
        domains = entry.get("domains") or {}
        cells = []
        for domain in _COVERAGE_DOMAINS:
            status = (domains.get(domain) or {}).get("status") or "?"
            cells.append(_STATUS_GLYPHS.get(status, status).ljust(widths[domain]))
        typer.echo((entry.get("name") or entry["source_id"]).ljust(name_width) + "  " + "  ".join(cells))

    # The grid says WHICH cell is short; the lines below say what to do about
    # it. A grid on its own is a scoreboard, and the report is not one.
    for entry in sources:
        gaps = [
            (domain, cell)
            for domain, cell in (entry.get("domains") or {}).items()
            if (cell or {}).get("status") in ("missing", "partial")
        ]
        if not gaps:
            continue
        typer.echo("")
        typer.echo(f"{entry.get('name') or entry['source_id']} ({entry.get('source_type') or 'unknown'}):")
        for domain, cell in gaps:
            action = cell.get("action") or {}
            suffix = f" → {action['label']}: {action['href']}" if action.get("href") else ""
            typer.echo(f"  {domain}: {cell.get('detail') or cell.get('status')}{suffix}")


@coverage_app.callback(invoke_without_command=True)
def coverage(
    ctx: typer.Context,
    source: str | None = typer.Option(
        None, "--source", help="Only this source connection id (`__local__` for tables with no connection)"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """PER SOURCE: what each connected data source still lacks.

    One row per source, one column per domain — semantic model, metrics,
    glossary, skill, agent, knowledge base — as `ok` / `partial` / `MISSING` /
    `n/a`. `n/a` is not a gap: it means the domain cannot be filled for that
    source type in this build (e.g. no semantic-layer adapter exists for it),
    so it is deliberately not reported as work to do.

    Reads `GET /api/admin/semantic-model/coverage` (MCP:
    `semantic_model_coverage`). Two neighbours answer DIFFERENT questions:
    `coverage tables` is a per-TABLE list, and `keboola-import` predicts a
    live Keboola project's import rather than reading anything stored.
    `coverage show` is the explicit form of this bare invocation.
    """
    if ctx.invoked_subcommand is not None:
        return
    _print_coverage(source=source, as_json=as_json)


@coverage_app.command("show")
def coverage_show(
    source: str | None = typer.Option(
        None, "--source", help="Only this source connection id (`__local__` for tables with no connection)"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Show what each connected data source still lacks.

    Explicit form of the bare `agnes admin semantic coverage` (same output).
    """
    _print_coverage(source=source, as_json=as_json)


@coverage_app.command("tables")
def coverage_tables(
    limit: int = typer.Option(0, "--limit", min=0, help="Cap the number of tables listed (0 = no cap)."),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """PER TABLE: which registered tables no valid semantic model describes.

    A flat list of `table_registry` rows, source-agnostic — a table bound
    through ANY semantic source (Keboola, git, manual, upload, connection)
    counts as covered. Reads `GET /api/admin/semantic-coverage` (MCP:
    `admin_semantic_coverage`).

    Different question from its two neighbours: the bare `agnes admin
    semantic coverage` is a per-SOURCE grid across six domains (this one
    only looks at the semantic domain, and only at tables), and
    `keboola-import` predicts what a live Keboola project WOULD import
    rather than reading what is stored.
    """
    resp = api_get(_TABLE_COVERAGE_PATH)
    if resp.status_code != 200:
        _fail(resp)

    body = resp.json()
    tables = body.get("tables") or []
    if as_json:
        if limit and limit > 0 and len(tables) > limit:
            body["tables"] = tables[:limit]
            body["truncated"] = {"limit": limit, "total": len(tables)}
        typer.echo(json.dumps(body, indent=2, default=str))
        return

    if not tables:
        typer.echo("Every registered table has semantic-layer coverage.")
        return

    shown = tables[:limit] if limit and limit > 0 else tables
    typer.echo(f"{len(tables)} table(s) with no semantic-layer coverage:")
    for row in shown:
        typer.echo(f"  {row.get('id')} ({row.get('name')}){_drafter_access_note(row.get('drafter_access'))}")
    if limit and limit > 0 and len(tables) > limit:
        typer.echo(f"  … and {len(tables) - limit} more — raise --limit to see them")
    if any(row.get("drafter_access") for row in tables):
        typer.echo("")
        typer.echo("The auto-draft sweep skips tables marked 'drafter cannot read'.")
        typer.echo("  Let it read them: agnes admin semantic coverage grant-drafter TABLE_ID…")


def _drafter_access_note(access: dict | None) -> str:
    if not access:
        return ""
    package = access.get("package")
    if package:
        return f" — drafter cannot read: Data Package {package.get('name')!r} is not granted to it"
    return " — drafter cannot read: in no Data Package"


@coverage_app.command("grant-drafter")
def coverage_grant_drafter(
    table_ids: list[str] = typer.Argument(..., help="Uncovered table ids the auto-draft sweep cannot read"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Let the semantic auto-draft sweep read these uncovered tables.

    Grants the `Semantic drafter` system group (its only member is the
    identity the sweep runs as) the smallest Data Package holding each
    table, so the next sweep drafts them. Every table of a granted package
    becomes readable to the sweep. Reads `POST /api/admin/semantic-coverage/
    drafter-access`; no MCP tool, since widening data access stays a
    human-witnessed action.
    """
    if not yes and not typer.confirm(
        f"Let the semantic drafter read {len(table_ids)} table(s)? "
        "It is granted each table's smallest Data Package, with every table in it."
    ):
        raise typer.Exit(1)
    resp = api_post(_DRAFTER_ACCESS_PATH, json={"table_ids": table_ids})
    if resp.status_code == 404:
        typer.echo("Drafter access is off on this instance (switch semantic_drafter_access).", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)

    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    for entry in body.get("granted") or []:
        typer.echo(f"Granted Data Package {entry['package_name']!r} for: {', '.join(entry['table_ids'])}")
    unfixable = body.get("not_in_a_data_package") or []
    if unfixable:
        typer.echo(f"In no Data Package, add them to one first: {', '.join(unfixable)}", err=True)


@coverage_app.command("tag")
def coverage_tag(
    resource_type: str = typer.Argument(..., help=f"One of: {', '.join(_COVERAGE_TAGGABLE)}"),
    resource_id: str = typer.Argument(..., help="Same id format the RBAC grant for that type uses"),
    source_id: str = typer.Argument(..., help="source_connections.id this resource is ABOUT"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Record that a skill / agent / knowledge domain is about a data source.

    This is the only input the coverage report cannot derive: those three
    live in their own tables with no notion of a source. Mirrors
    `POST /api/admin/semantic-model/coverage/tags` and the MCP
    `semantic_model_coverage_tag` tool.
    """
    if resource_type not in _COVERAGE_TAGGABLE:
        typer.echo(
            f"Unknown resource type {resource_type!r} — expected one of {', '.join(_COVERAGE_TAGGABLE)}", err=True
        )
        raise typer.Exit(1)

    resp = api_post(
        _COVERAGE_TAGS_PATH,
        json={"resource_type": resource_type, "resource_id": resource_id, "source_id": source_id},
    )
    if resp.status_code == 409:
        typer.echo(f"Already tagged: {resource_type} {resource_id!r} → {source_id}", err=True)
        typer.echo("  See the current tags: agnes admin semantic coverage --json", err=True)
        raise typer.Exit(1)
    if resp.status_code == 404 and _detail(resp).get("error") == "unknown_resource":
        typer.echo(f"No {resource_type} {resource_id!r}.", err=True)
        typer.echo("  Pass its id, not its name: <marketplace_id>/<plugin_name> for a plugin.", err=True)
        raise typer.Exit(1)
    if resp.status_code == 404:
        typer.echo(f"No source connection {source_id!r}.", err=True)
        typer.echo("  List them: agnes admin connection list", err=True)
        raise typer.Exit(1)
    if resp.status_code not in (200, 201):
        _fail(resp)

    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Tagged: {resource_type} {resource_id!r} → {source_id} (tag {body.get('id')})")


@coverage_app.command("untag")
def coverage_untag(
    tag_id: str = typer.Argument(..., help="Tag id from `agnes admin semantic coverage --json`"),
):
    """Remove one source tag.

    Mirrors `DELETE /api/admin/semantic-model/coverage/tags/{tag_id}` and the
    MCP `semantic_model_coverage_untag` tool.
    """
    resp = api_delete(f"{_COVERAGE_TAGS_PATH}/{tag_id}")
    if resp.status_code == 404:
        typer.echo(f"No coverage tag {tag_id!r}.", err=True)
        typer.echo("  Find the id: agnes admin semantic coverage --json", err=True)
        raise typer.Exit(1)
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"Untagged: {tag_id}")


# ---------------------------------------------------------------------------
# Keboola import health — `agnes admin semantic keboola-import`
# ---------------------------------------------------------------------------


@admin_semantic_app.command("keboola-import", rich_help_panel=_SECTION_SOURCES)
def keboola_import(
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
    limit: int = typer.Option(10, "--limit", help="Max unregistered tables / blocked metrics listed per project"),
):
    """PER KEBOOLA PROJECT: how much of its published semantic layer can reach Agnes.

    Computed LIVE against each connected project's Metastore plus
    `table_registry` — it reads no stored counters, so it is accurate
    immediately after a restart and answers a prediction ("what would import")
    rather than a fact about what is stored. That is what separates it from
    the two `coverage` reports; it was called `agnes admin semantic-layer
    coverage`, which made three different questions look like one.

    Reads `GET /api/admin/semantic-layer/coverage` (MCP:
    `admin_semantic_layer_coverage`). Metrics for tables this instance does
    not register are normal and reported as a plain count — a semantic layer
    usually describes far more of a project than any one instance registers.
    """
    resp = api_get(_KEBOOLA_IMPORT_PATH)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return

    sources = data.get("sources") or []
    if not sources:
        typer.echo("No Keboola project has a master (owner) token configured.")
        typer.echo("Add one with: agnes admin connection secret <connection-id> --kind master")
        return

    for source in sources:
        project = source.get("project") or {}
        label = f"{source.get('name', '')}"
        if project.get("id") is not None:
            label += f"  (project {project['id']} {project.get('name', '')!r})"
        typer.echo(f"\n{label}")

        if source.get("error"):
            typer.echo(f"  error: {source['error']}")
            continue

        metrics = source.get("metrics") or {}
        upstream, importable = metrics.get("upstream", 0), metrics.get("importable", 0)
        typer.echo(f"  metrics:  {importable} / {upstream} upstream")
        typer.echo(f"  glossary: {(source.get('glossary') or {}).get('upstream', 0)} upstream")

        for warning in source.get("warnings") or []:
            typer.echo(f"  ! {warning.get('message', '')}")

        blocked = source.get("blocked") or []
        if blocked:
            typer.echo(f"  blocked by their own definition ({len(blocked)}):")
            for row in blocked[:limit]:
                reason = _REASON_LABELS.get(row.get("reason", ""), row.get("reason", ""))
                typer.echo(f"     {row.get('metric', '')} — {reason}")
            if len(blocked) > limit:
                typer.echo(f"     … and {len(blocked) - limit} more")

        unregistered = source.get("unregistered_tables") or []
        if unregistered:
            shown = ", ".join(unregistered[:limit])
            more = f" … and {len(unregistered) - limit} more" if len(unregistered) > limit else ""
            typer.echo(f"  no table registered here for {len(unregistered)} dataset(s): {shown}{more}")
            if importable == 0 and upstream:
                typer.echo("     register one with: agnes admin register-table --help")


# ---------------------------------------------------------------------------
# Health roll-up (F4.2) — `agnes admin semantic health`
# ---------------------------------------------------------------------------


def _synced_but_imported_nothing(source: dict) -> bool:
    """Did this source's last sync work and still bring back nothing? (#1707)

    Three conditions, each load-bearing: it must have SYNCED (a never-synced
    source has not imported nothing, it has not run), the count must be a
    real integer (``null`` is "cannot say" — see ``src/semantic/ownership.py``
    — and must never be reported as empty), and that integer must be zero.
    """
    count = source.get("owned_model_count")
    return source.get("last_sync_status") == "ok" and isinstance(count, int) and count == 0


@admin_semantic_app.command("health", rich_help_panel=_SECTION_HEALTH)
def health(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """Check whether the semantic layer is trustworthy right now (admin only).

    Sync failures, models whose source was deleted or renamed away from under
    them, documents that failed validation, three static quality checks (a
    metric with no description, one name defined twice with a different
    formula, a cross-dataset metric with no declared relationship), a roll-up
    of `coverage`'s missing/partial counts, and every active mute.

    Mirrors `GET /api/admin/semantic-layer/health` and the MCP
    `semantic_layer_health` tool.
    """
    resp = api_get(_HEALTH_PATH)
    _fail_needs_postgres(resp, "The health report")
    if resp.status_code != 200:
        _fail(resp)

    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return

    sources = body.get("sources") or []
    failed = [s for s in sources if s.get("last_sync_status") == "error"]
    if failed:
        typer.echo(f"Sync failures ({len(failed)}):")
        for s in failed:
            typer.echo(f"  {s.get('name') or s['source_id']}: {s.get('last_sync_error') or 'unknown error'}")
        typer.echo("")

    # #1707: the fetch working is not the same as the fetch bringing anything
    # back. Deliberately its own section rather than a line in "Sync
    # failures": nothing failed here, so it must not read as a failure. Only
    # a source that actually SYNCED counts — a never-synced one has not
    # imported nothing, it has not run — and `owned_model_count: null`
    # ("cannot say", see src/semantic/ownership.py) is never reported as
    # empty.
    empty_synced = [s for s in sources if _synced_but_imported_nothing(s)]
    if empty_synced:
        typer.echo(f"Sources that synced but imported nothing ({len(empty_synced)}):")
        for s in empty_synced:
            # The scope is the actionable half: "scanned ESHOP_DEMO.RAW as
            # ESHOP_DEMO_ROLE" points straight at the grant to check, where
            # "check this source's config" alone leaves the reader guessing
            # (finding A17 on #1707).
            scanned = _scan_scope_cell(s).strip()
            detail = f" ({scanned})" if scanned else ""
            typer.echo(f"  {s.get('name') or s['source_id']}{detail} — check this source's scope/config")
        typer.echo("")

    # A source the SWEEP DECLINED to sync — today: its connector is no longer
    # configured on this instance, or another source already imported the
    # same upstream this run. Neither failed, so neither belongs in "Sync
    # failures"; but neither is importing anything either, and without a
    # section of its own an instance whose only source is permanently skipped
    # read "No sync failures, disconnected models, or invalid documents."
    #
    # One section for both producers, each row carrying its OWN recorded
    # reason: `last_sync_status='skipped'` carries no machine-readable kind,
    # so a heading named after one of the two would mislabel the other.
    skipped = [s for s in sources if s.get("last_sync_status") == "skipped"]
    if skipped:
        typer.echo(f"Sources that are not syncing (skipped) ({len(skipped)}):")
        for s in skipped:
            typer.echo(f"  {s.get('name') or s['source_id']}: {s.get('last_sync_error') or 'reason not recorded'}")
        typer.echo("")

    orphaned = body.get("orphaned_models") or []
    if orphaned:
        typer.echo(f"Models whose source is gone ({len(orphaned)}):")
        for m in orphaned:
            typer.echo(f"  {m.get('slug') or m['model_id']} (source_ref={m.get('source_ref')})")
        typer.echo("")

    # Block 5 of #1707 (PR #1717), ported here with the command: a table
    # delete (or a rename that landed under a new id/name) left a metric
    # binding or a profiled column pointing at nothing. `binding` names which
    # half of `src/semantic/orphans.py` produced the finding.
    #
    # This renderer hardcodes one section per health-check key, so a key with
    # no section is swallowed in silence — which is why this block must
    # survive the merge of #1717 and this PR rather than being resolved away
    # as a duplicate.
    table_bindings = body.get("orphaned_table_bindings") or []
    if table_bindings:
        typer.echo(f"Semantic objects bound to a deleted/renamed table ({len(table_bindings)}):")
        for f in table_bindings:
            if f.get("binding") == "metric":
                missing = ", ".join(f.get("missing_tables") or [])
                typer.echo(f"  metric {f.get('name') or f['metric_id']} -> missing table(s): {missing}")
            else:
                typer.echo(f"  table {f.get('table_id')}: {f.get('column_count')} profiled column(s) orphaned")
        typer.echo("")

    unmapped = body.get("unmapped_datasets") or []
    if unmapped:
        typer.echo(f"Datasets with no registered table ({len(unmapped)}):")
        for f in unmapped:
            reason = _LINK_REASONS.get(f.get("reason") or "", f.get("reason") or "unknown")
            typer.echo(f"  {f.get('slug') or f['model_id']} / {f.get('dataset')}: {reason}")
        typer.echo("  Link one: agnes admin semantic link set <model-id> <dataset> <table-id>")
        typer.echo("")

    invalid = body.get("invalid_models") or []
    if invalid:
        typer.echo(f"Invalid documents ({len(invalid)}):")
        for m in invalid:
            typer.echo(f"  {m.get('slug') or m['model_id']}: {m.get('validation_errors')}")
        typer.echo("")

    missing_desc = body.get("metrics_missing_description") or []
    if missing_desc:
        typer.echo(f"Metrics with no description ({len(missing_desc)}):")
        for m in missing_desc:
            typer.echo(f"  {m.get('name')}")
        typer.echo("")

    dupes = body.get("duplicate_metric_names") or []
    if dupes:
        typer.echo(f"Metric names defined more than once, differently ({len(dupes)}):")
        for d in dupes:
            typer.echo(f"  {d.get('name')} — {len(d.get('expressions') or [])} different formula(s)")
        typer.echo("")

    missing_rel = body.get("metrics_missing_relationships") or []
    if missing_rel:
        typer.echo(f"Cross-dataset metrics with no declared relationship ({len(missing_rel)}):")
        for m in missing_rel:
            typer.echo(f"  {m.get('metric_name')} spans {', '.join(m.get('datasets') or [])}")
        typer.echo("")

    fail_to_execute = body.get("metrics_fail_to_execute") or []
    if fail_to_execute:
        typer.echo(f"Metrics whose SQL fails to run ({len(fail_to_execute)}):")
        for m in fail_to_execute:
            typer.echo(f"  {m.get('name') or m['metric_id']}: {m.get('error')}")
        typer.echo("")

    summary = body.get("coverage_summary") or {}
    typer.echo(f"Coverage: {summary.get('missing_count', 0)} missing, {summary.get('partial_count', 0)} partial")

    mutes_list = body.get("mutes") or []
    if mutes_list:
        typer.echo(f"Muted ({len(mutes_list)} of the above are silenced — see `agnes admin semantic mutes`)")

    if not (
        failed
        or empty_synced
        or skipped
        or orphaned
        or table_bindings
        or invalid
        or missing_desc
        or dupes
        or missing_rel
        or fail_to_execute
    ):
        typer.echo("No sync failures, disconnected models, or invalid documents.")


# ---------------------------------------------------------------------------
# Mutes (F4.3) — `agnes admin semantic mute|unmute|mutes`
#
# Top-level verbs, not a `mute` sub-group: the three commands are one action
# each, and a group whose every member is a bare verb reads as `mute mute`.
# ---------------------------------------------------------------------------


@admin_semantic_app.command("mute", rich_help_panel=_SECTION_HEALTH)
def mute(
    scope: str = typer.Argument(..., help=f"What to silence — one of: {', '.join(_MUTE_SCOPE_FORMS)}"),
    reason: str | None = typer.Option(
        None, "--reason", help="Why it is expected — stored on the mute and shown wherever it appears"
    ),
    expires: str | None = typer.Option(
        None,
        "--expires",
        help="ISO-8601 instant to un-silence itself at (e.g. 2026-10-01T00:00:00Z); omit = until unmuted",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Silence one semantic-layer check you already know about (admin only).

    Muting is legitimate — a gap you have read, judged expected and scheduled
    should not shout on every page load. Muting ANONYMOUSLY is not: your
    identity, the time and (if you give one) your reason are stored with it and
    shown wherever the mute appears, so nobody later has to guess whether the
    check was fixed or hidden. Pass `--reason` unless there is genuinely
    nothing to say.

    Scopes: `domain:<domain>` silences one domain across every source,
    `source:<id>` silences one source entirely, and
    `source:<id>:domain:<domain>` silences the single cell. The coverage
    domains are semantic, metrics, glossary, skill, agent, knowledge_base
    (`agnes admin semantic coverage` prints them as columns); `__local__` is
    the source id of the bucket for tables with no connection.

    Mirrors `POST /api/admin/semantic-layer/mutes` and the MCP
    `mute_semantic_check` tool.
    """
    payload = {"scope": scope, "reason": reason, "expires_at": expires}
    resp = api_post(_MUTES_PATH, json={k: v for k, v in payload.items() if v is not None})
    _fail_needs_postgres(resp, "Muting a check")

    if resp.status_code == 400:
        detail = _detail(resp)
        typer.echo(detail.get("message") or f"Could not mute {scope!r}.", err=True)
        if detail.get("error") == "invalid_scope":
            typer.echo(f"  Expected one of: {', '.join(_MUTE_SCOPE_FORMS)}", err=True)
        raise typer.Exit(1)
    if resp.status_code == 404:
        typer.echo(f"No such data source in scope {scope!r}.", err=True)
        typer.echo("  List them: agnes admin connection list", err=True)
        raise typer.Exit(1)
    if resp.status_code == 409:
        typer.echo(f"Already muted: {_detail(resp).get('message') or scope}", err=True)
        typer.echo("  See it: agnes admin semantic mutes", err=True)
        raise typer.Exit(1)
    if resp.status_code == 422:
        # The only field the server parses for us is `--expires`; a 422 here is
        # almost always an unparseable instant, so name the format rather than
        # dumping pydantic's field-path list at the reader.
        typer.echo(f"Could not read --expires {expires!r} — expected ISO-8601, e.g. 2026-10-01T00:00:00Z.", err=True)
        raise typer.Exit(1)
    if resp.status_code not in (200, 201):
        _fail(resp)

    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    until = f" until {body.get('expires_at')}" if body.get("expires_at") else ""
    typer.echo(f"Muted: {body.get('scope')}{until} (mute {body.get('id')})")
    if not body.get("reason"):
        # Not an error — the API allows it — but the whole point of the record
        # is the next reader, and "muted by you, no reason given" is a thin
        # thing to inherit.
        typer.echo("  No reason recorded. To leave one, unmute it and mute it again with --reason:")
        typer.echo(f"    agnes admin semantic unmute {body.get('id')}")


@admin_semantic_app.command("unmute", rich_help_panel=_SECTION_HEALTH)
def unmute(
    mute_id: str = typer.Argument(..., help="Mute id from `agnes admin semantic mutes`"),
):
    """Let one check report again (admin only).

    Mirrors `DELETE /api/admin/semantic-layer/mutes/{mute_id}` and the MCP
    `unmute_semantic_check` tool.
    """
    resp = api_delete(f"{_MUTES_PATH}/{mute_id}")
    _fail_needs_postgres(resp, "Unmuting a check")
    if resp.status_code == 404:
        typer.echo(f"No semantic-layer mute {mute_id!r}.", err=True)
        typer.echo("  Find the id: agnes admin semantic mutes", err=True)
        raise typer.Exit(1)
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"Unmuted: {mute_id}")


@admin_semantic_app.command("mutes", rich_help_panel=_SECTION_HEALTH)
def mutes(
    include_expired: bool = typer.Option(
        False, "--include-expired", help="Also show mutes that have lapsed (the record outlives the silence)"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """What is currently silenced, and who silenced it (admin only).

    Server-side state, so there is no local/server scope to choose — mutes are
    a fact about the instance's own health report.

    Mirrors `GET /api/admin/semantic-layer/mutes` and the MCP
    `semantic_mutes_list` tool.
    """
    resp = api_get(_MUTES_PATH, params={"include_expired": "true"} if include_expired else None)
    _fail_needs_postgres(resp, "The muted-check list")
    if resp.status_code != 200:
        _fail(resp)

    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return

    items = body.get("items") or []
    if not items:
        typer.echo("No muted checks." if include_expired else "No muted checks (nothing is being silenced).")
        typer.echo('  Silence one you already know about: agnes admin semantic mute domain:<domain> --reason "…"')
        return

    for item in items:
        expires = item.get("expires_at")
        window = f"until {expires}" if expires else "no expiry"
        typer.echo(f"{item.get('id')}  {(item.get('scope') or '?'):<44} {window}")
        # Who and when on their own line, always printed: they are the record,
        # not a detail the reader has to ask for with a flag.
        typer.echo(f"    muted by {item.get('muted_by') or 'unknown'} at {item.get('muted_at')}")
        typer.echo(f"    reason: {item.get('reason') or '(none given)'}")


# ---------------------------------------------------------------------------
# The report queue — `agnes admin semantic feedback list|resolve`
#
# `feedback submit` is NOT here: filing "that answer looked wrong" is open to
# anyone signed in and stays in `agnes semantic-model feedback submit`, beside
# the analysis that produced the bad number. Working the queue calls
# `require_admin` endpoints, so it lives on this side of the same split every
# other command in this block follows: placement follows authority.
# ---------------------------------------------------------------------------

feedback_app = typer.Typer(help="Read and close the semantic-feedback queue.")
admin_semantic_app.add_typer(feedback_app, name="feedback", rich_help_panel=_SECTION_REVIEW)

_FEEDBACK_ADMIN_PATH = "/api/admin/semantic-feedback"
_FEEDBACK_STATUSES = ("open", "acknowledged", "resolved")


@feedback_app.command("list")
def feedback_list(
    status: str | None = typer.Option(
        None, "--status", help=f"Only this status ({', '.join(_FEEDBACK_STATUSES)}); omit for all"
    ),
    limit: int = typer.Option(0, "--limit", min=0, help="Cap rows shown (0 = no cap)"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """The report queue, newest first (admin only).

    Reads what anyone signed in filed with `agnes semantic-model feedback
    submit` (or the chat agent's `flag_semantic_issue`). Mirrors
    `GET /api/admin/semantic-feedback` and the MCP `semantic_feedback_list`
    tool.
    """
    if status is not None and status not in _FEEDBACK_STATUSES:
        typer.echo(f"Unknown status {status!r} — expected one of {', '.join(_FEEDBACK_STATUSES)}", err=True)
        raise typer.Exit(1)

    resp = api_get(_FEEDBACK_ADMIN_PATH, params={"status": status} if status else None)
    _fail_needs_postgres(resp, "The feedback queue")
    if resp.status_code != 200:
        _fail(resp)

    body = resp.json()
    items = body.get("items") or []
    total = len(items)
    truncated = limit and limit > 0 and total > limit
    if truncated:
        items = items[:limit]

    if as_json:
        # The JSON surface discloses the cap too — a machine caller must not
        # read a sliced list as "these are all of them" (command-UX standard).
        out: dict = {"items": items, "count": len(items)}
        if truncated:
            out["truncated"] = {"limit": limit, "total": total}
        typer.echo(json.dumps(out, indent=2, default=str))
        return

    if not items:
        scope = f" with status {status}" if status else ""
        typer.echo(f"No feedback reports{scope}.")
        typer.echo('  File one: agnes semantic-model feedback submit "<question>"')
        return

    for item in items:
        typer.echo(
            f"{item.get('id')}  {(item.get('status') or '?'):<12} "
            f"{(item.get('created_by') or 'unknown'):<28} {item.get('question')}"
        )
        if item.get("metric_id"):
            typer.echo(f"    metric: {item['metric_id']}")
        if item.get("comment"):
            typer.echo(f"    comment: {item['comment']}")
        if item.get("sql"):
            typer.echo(f"    sql: {item['sql']}")
        if item.get("resolution_note"):
            typer.echo(f"    resolved by {item.get('resolved_by')}: {item['resolution_note']}")
    if truncated:
        typer.echo(f"… {total - len(items)} more — raise --limit or narrow with --status")


@feedback_app.command("resolve")
def feedback_resolve(
    feedback_id: str = typer.Argument(..., help="Report id from `agnes admin semantic feedback list`"),
    note: str | None = typer.Option(None, "--note", help="What was done about it — recorded on the report"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Close one report, on the record (admin only).

    Mirrors `POST /api/admin/semantic-feedback/{id}/resolve` and the MCP
    `semantic_feedback_resolve` tool.
    """
    resp = api_post(f"{_FEEDBACK_ADMIN_PATH}/{feedback_id}/resolve", json={"resolution_note": note})
    _fail_needs_postgres(resp, "Resolving feedback")
    if resp.status_code == 404:
        typer.echo(f"No semantic feedback {feedback_id!r}.", err=True)
        typer.echo("  Find the id: agnes admin semantic feedback list", err=True)
        raise typer.Exit(1)
    if resp.status_code == 409:
        typer.echo(f"Already resolved: {feedback_id}", err=True)
        typer.echo("  See who closed it: agnes admin semantic feedback list --status resolved", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)

    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Resolved: {feedback_id} by {body.get('resolved_by')}")


findings_app = typer.Typer(help="Submit findings about a semantic model as proposals for review.")
admin_semantic_app.add_typer(findings_app, name="findings", rich_help_panel=_SECTION_REVIEW)

link_app = typer.Typer(help="Link a model's datasets to registered tables when the automatic match fails.")
admin_semantic_app.add_typer(link_app, name="link", rich_help_panel=_SECTION_LINKS)

_LINK_REASONS = {
    "no_source": "the dataset names no source",
    "not_db_schema_table": "its source is not DATABASE.SCHEMA.TABLE",
    "no_registered_table": "no registered table matches its source",
    "link_target_missing": "the table it was linked to is no longer registered",
    "link_dataset_missing": "the model no longer has the dataset this link was set for",
}


def _fail_link(resp) -> None:
    code = _detail(resp).get("error")
    if code == "feature_disabled":
        typer.echo("Dataset links are off on this instance (switch semantic_dataset_links).", err=True)
        raise typer.Exit(1)
    _fail_needs_postgres(resp, "Dataset links")
    if code == "model_not_found":
        typer.echo("Semantic model not found. Try: agnes admin semantic list", err=True)
        raise typer.Exit(1)
    if code == "dataset_not_found":
        typer.echo("The model has no such dataset. Try: agnes admin semantic link list <model-id>", err=True)
        raise typer.Exit(1)
    if code == "table_not_registered":
        typer.echo("That table is not registered. Register it first: agnes admin register-table", err=True)
        raise typer.Exit(1)
    _fail(resp)


def _echo_link_status(item: dict) -> None:
    if item.get("status") == "linked":
        typer.echo(f"{item.get('dataset')}  ->  {item.get('table_id')}  ({item.get('via')})")
        return
    reason = _LINK_REASONS.get(item.get("reason") or "", item.get("reason") or "unknown")
    typer.echo(f"{item.get('dataset')}  UNMAPPED  {reason}")


@link_app.command("list")
def link_list(
    model_id: str = typer.Argument(..., help="Model id, as shown by `agnes admin semantic list`"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Show the table each dataset of a model resolves to.

    Admin only. A dataset with no table says why it has none.

    Mirrors `GET /api/admin/semantic-dataset-links` and the MCP `semantic_dataset_links_list` tool.
    """
    resp = api_get(_DATASET_LINKS_PATH, params={"model_id": model_id})
    if resp.status_code != 200:
        _fail_link(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    for item in body.get("datasets") or []:
        _echo_link_status(item)


@link_app.command("unmapped")
def link_unmapped(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """List datasets that resolve to no registered table.

    Admin only. Also lists links whose dataset the model no longer has.

    Mirrors `GET /api/admin/semantic-dataset-links/unmapped` and the MCP `semantic_dataset_links_unmapped` tool.
    """
    resp = api_get(f"{_DATASET_LINKS_PATH}/unmapped")
    if resp.status_code != 200:
        _fail_link(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    unmapped = body.get("unmapped") or []
    orphaned = body.get("orphaned_links") or []
    if not unmapped and not orphaned:
        typer.echo("Every dataset resolves to a registered table.")
        return
    for item in unmapped:
        typer.echo(f"{item.get('model_id')}  ", nl=False)
        _echo_link_status(item)
    for item in orphaned:
        typer.echo(
            f"{item.get('model_id')}  {item.get('dataset')}  ORPHANED LINK  "
            f"the model no longer has this dataset (was linked to {item.get('table_id')})"
        )


@link_app.command("set")
def link_set(
    model_id: str = typer.Argument(..., help="Model id"),
    dataset: str = typer.Argument(..., help="Dataset name in the model"),
    table_id: str = typer.Argument(..., help="Registered table id"),
):
    """Link a dataset to a registered table.

    Admin only. The link survives every sync of the model's source.

    Mirrors `PUT /api/admin/semantic-dataset-links` and the MCP `semantic_dataset_link_set` tool.
    """
    resp = api_put(_DATASET_LINKS_PATH, params={"model_id": model_id, "dataset": dataset}, json={"table_id": table_id})
    if resp.status_code != 200:
        _fail_link(resp)
    _echo_link_status(resp.json())


@link_app.command("clear")
def link_clear(
    model_id: str = typer.Argument(..., help="Model id"),
    dataset: str = typer.Argument(..., help="Dataset name in the model"),
):
    """Remove a dataset's link to a table.

    Admin only. The dataset falls back to the automatic match.

    Mirrors `DELETE /api/admin/semantic-dataset-links` and the MCP `semantic_dataset_link_clear` tool.
    """
    resp = api_delete(_DATASET_LINKS_PATH, params={"model_id": model_id, "dataset": dataset})
    if resp.status_code != 204:
        if _detail(resp).get("error") == "link_not_found":
            typer.echo("That dataset has no link to remove.", err=True)
            raise typer.Exit(1)
        _fail_link(resp)
    typer.echo(f"Removed the link of {dataset}")


annotations_app = typer.Typer(help="Manage approved caveats and corrections over source-owned semantic models.")
admin_semantic_app.add_typer(annotations_app, name="annotations", rich_help_panel=_SECTION_REVIEW)

_FINDINGS_PATH = "/api/admin/semantic-findings"
_ANNOTATIONS_PATH = "/api/admin/semantic-annotations"
_ANNOTATION_STATUSES = ("active", "suspended", "orphaned", "retired", "superseded", "landed")


def _fail_annotation(resp, what: str) -> None:
    _fail_needs_postgres(resp, what)
    detail = _detail(resp)
    if detail.get("error") == "volatile_count":
        for line in volatile_count_lines(detail.get("counts") or []):
            typer.echo(line, err=True)
        raise typer.Exit(1)
    _fail(resp)


@findings_app.command("submit")
def findings_submit(
    address: str = typer.Argument(
        ...,
        help="<model id>#<path>/<attribute>, e.g. git/repo-a/retail#dataset:orders/field:status/ai_context",
    ),
    statement: str = typer.Option(..., "--statement", help="What you found, in one sentence"),
    text: str | None = typer.Option(None, "--text", help="The caveat, or the full replacement text"),
    op: str | None = typer.Option(None, "--op", help="append_caveat or replace_text"),
    action: str = typer.Option("create", "--action", help="create, update or retire"),
    annotation_id: str | None = typer.Option(None, "--annotation", help="The annotation an update or retire acts on"),
    supersedes: list[str] = typer.Option([], "--supersedes", help="A memory item this finding replaces (repeatable)"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Submit a finding about a source-owned semantic model for review.

    Submit a finding about a source-owned semantic model; it opens a proposal for review (admin only).

    Mirrors `POST /api/admin/semantic-findings`. Approve it in the review queue:
    `agnes admin memory proposals approve <id>`.
    """
    body = {
        "address": address,
        "statement": statement,
        "action": action,
        "new_text": text,
        "op": op,
        "annotation_id": annotation_id,
        "supersedes_memory_item_ids": list(supersedes),
    }
    resp = api_post(_FINDINGS_PATH, json={k: v for k, v in body.items() if v is not None})
    if resp.status_code != 201:
        _fail_annotation(resp, "Submitting a finding")
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    typer.echo(f"Proposal {data['proposal_id']} opened for {data['address']}.")
    typer.echo(f"  Review it: agnes admin memory proposals show {data['proposal_id']}")


@annotations_app.command("list")
def annotations_list(
    model_id: str | None = typer.Option(None, "--model", help="Only this semantic model id"),
    status: str | None = typer.Option(None, "--status", help=", ".join(_ANNOTATION_STATUSES)),
    limit: int = typer.Option(200, "--limit", min=1, max=500),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """List semantic annotations, newest first (admin only).

    Mirrors `GET /api/admin/semantic-annotations`.
    """
    params = {k: v for k, v in {"model_id": model_id, "status": status, "limit": limit}.items() if v is not None}
    resp = api_get(_ANNOTATIONS_PATH, params=params)
    if resp.status_code != 200:
        _fail_annotation(resp, "Semantic annotations")
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    if not data["annotations"]:
        typer.echo("No semantic annotations.")
        return
    for a in data["annotations"]:
        typer.echo(f"{a['id']}  {a['status']:<10}  {a['op']:<13}  {a['address']}")


@annotations_app.command("show")
def annotations_show(
    annotation_id: str = typer.Argument(..., help="Annotation id from `agnes admin semantic annotations list`"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Show one semantic annotation and the source text it was drafted against.

    Show one semantic annotation and the source text it was drafted against (admin only).

    Mirrors `GET /api/admin/semantic-annotations/{id}`.
    """
    resp = api_get(f"{_ANNOTATIONS_PATH}/{annotation_id}")
    if resp.status_code == 404:
        typer.echo(f"No semantic annotation {annotation_id!r}.", err=True)
        typer.echo("  Find the id: agnes admin semantic annotations list", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail_annotation(resp, "Semantic annotations")
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    typer.echo(f"{data['address']}  ({data['status']}, {data['op']})")
    typer.echo(f"Source text: {data['base_text'] or '(empty)'}")
    typer.echo(f"Annotation:  {data['text']}")
