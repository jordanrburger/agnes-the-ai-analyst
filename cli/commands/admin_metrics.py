"""`agnes admin metrics {import,export,validate}` — lifted from cli/commands/metrics.py.

Write paths to metric definitions live under `admin` because they mutate the
server-side metric registry. Read paths (list/show) live in `agnes catalog --metrics`.
"""

import json as json_lib
from pathlib import Path

import typer

from cli.client import api_delete, api_get, api_post, api_put, error_detail, error_detail_object
from cli.config import get_token, resolve_server_url
from cli.lib.user_input import decode_user_text
from src.metric_yaml import SINGLE_FILE_PRUNE_REFUSAL, discover_metric_files

admin_metrics_app = typer.Typer(help="Manage metric definitions.")


IMPORT_SCOPES = ("auto", "local", "server")


def use_pg() -> bool:
    from src.repositories import use_pg as _use_pg

    return _use_pg()


def metric_repo():
    from src.repositories import metric_repo as _metric_repo

    return _metric_repo()


def table_registry_repo():
    from src.repositories import table_registry_repo as _table_registry_repo

    return _table_registry_repo()


@admin_metrics_app.command("import")
def import_metrics(
    path: str = typer.Argument(..., help="Path to a YAML file or directory of YAML files"),
    source_ref: str | None = typer.Option(
        None,
        "--source-ref",
        help="Label this export. Narrows --prune to metrics from the same label, so two exports can coexist.",
    ),
    prune: bool = typer.Option(
        False,
        "--prune",
        help="Delete previously imported metrics the directory no longer contains (never touches other sources).",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Report what would be added, updated and deleted. Writes nothing.",
    ),
    scope: str = typer.Option(
        "auto",
        "--scope",
        help=(
            "Where the import runs: server = through the API of the configured instance, "
            "local = straight into this host's database (server host only), "
            "auto = server when a server and token are configured, otherwise local."
        ),
    ),
):
    """Import metric definitions from YAML, through the API or into the database.

    Reads `<dir>/<category>/<name>.yml` (one level deep); a metric with no
    `category:` of its own takes its directory name. Files outside that shape
    are listed on stderr as skipped. Upsert-only by default, so the registry
    can grow but never shrink. Add ``--prune`` to make it MATCH the directory
    — scoped to the rows this importer wrote, so a metric authored in the UI
    or created by another connector is out of reach by construction. Run
    ``--dry-run`` first: a rename is indistinguishable from delete + create at
    the id level.
    """
    if scope not in IMPORT_SCOPES:
        typer.echo(f"--scope must be one of: {', '.join(IMPORT_SCOPES)}", err=True)
        raise typer.Exit(2)

    import_path = Path(path)
    if not import_path.exists():
        typer.echo(f"Path not found: {path}", err=True)
        raise typer.Exit(1)

    configured = bool(resolve_server_url() and get_token())
    if scope == "server" and not configured:
        typer.echo(
            "No server and token configured for --scope server. Run `agnes auth login --server <url>` first.",
            err=True,
        )
        raise typer.Exit(1)

    if scope == "server" or (scope == "auto" and configured):
        report = _import_through_api(import_path, source_ref=source_ref, prune=prune, dry_run=dry_run)
    else:
        report = _import_directly(import_path, source_ref=source_ref, prune=prune, dry_run=dry_run)
    _echo_report(report, path=path, dry_run=dry_run, prune=prune)


def _import_directly(import_path: Path, *, source_ref: str | None, prune: bool, dry_run: bool) -> dict:
    from src.db import get_system_db

    # Repo work routes through the factory (PG or DuckDB); the system DuckDB
    # must never be opened on a Postgres instance (get_system_db raises there).
    conn = None if use_pg() else get_system_db()
    try:
        repo = metric_repo()
        try:
            return repo.reconcile_from_yaml(
                import_path,
                source_ref=source_ref,
                prune=prune,
                dry_run=dry_run,
                on_delete=lambda mid: _audit_prune(mid, source_ref=source_ref),
            )
        except ValueError as e:
            # The repo refuses prune shapes that would delete the whole scope.
            # Surface the reason, not a traceback — the operator is one flag
            # away from the safe form.
            typer.echo(f"Error: {e}", err=True)
            raise typer.Exit(1)
    finally:
        if conn is not None:
            conn.close()


def _empty_report(*, skipped: list[str], unreadable: list[str]) -> dict:
    return {
        "added": [],
        "updated": [],
        "adopted": [],
        "written": [],
        "deleted": [],
        "unreadable": unreadable,
        "skipped": skipped,
    }


def _import_through_api(import_path: Path, *, source_ref: str | None, prune: bool, dry_run: bool) -> dict:
    found, skipped_paths = discover_metric_files(import_path)
    skipped = [str(p) for p in skipped_paths]
    if prune and import_path.is_file():
        typer.echo(f"Error: {SINGLE_FILE_PRUNE_REFUSAL}", err=True)
        raise typer.Exit(1)

    root = import_path if import_path.is_dir() else import_path.resolve().parent
    files = []
    unreadable: list[str] = []
    for file_path in found:
        relative = file_path.relative_to(root) if import_path.is_dir() else Path(root.name) / file_path.name
        try:
            content = file_path.read_bytes()
        except OSError:
            unreadable.append(str(file_path))
            continue
        files.append(("file", (relative.as_posix(), content, "application/x-yaml")))

    if prune and unreadable:
        typer.echo(
            f"Error: refusing to prune: {len(unreadable)} file(s) could not be read ({', '.join(unreadable[:5])}). "
            "A half-written export is indistinguishable from one that dropped those metrics.",
            err=True,
        )
        raise typer.Exit(1)
    if prune and not files:
        typer.echo(
            f"Error: refusing to prune: no metrics found under {import_path} — expected "
            "<dir>/<category>/<name>.yml files. Pruning on an empty read would delete every metric "
            "this importer previously wrote.",
            err=True,
        )
        raise typer.Exit(1)
    if not files:
        return _empty_report(skipped=skipped, unreadable=unreadable)

    data = {"mode": "directory", "dry_run": str(dry_run).lower(), "prune": str(prune).lower()}
    if source_ref:
        data["source_ref"] = source_ref
    resp = api_post("/api/admin/metrics/import", files=files, data=data, timeout=600)
    if resp.status_code != 200:
        typer.echo(f"Error: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    report = resp.json()
    report["written"] = [*report["added"], *report["updated"], *report["adopted"]]
    report["unreadable"] = unreadable + report.get("unreadable", [])
    report["skipped"] = skipped + report.get("skipped", [])
    return report


def _echo_report(report: dict, *, path: str, dry_run: bool, prune: bool) -> None:
    """Print the reconcile outcome, naming what was NOT done as well as what was.

    A silent cap reads as "covered everything": without the closing hint, an
    operator who forgot ``--prune`` sees a clean import and no sign that stale
    metrics are still there.
    """
    prefix = "Would import" if dry_run else "Imported"
    typer.echo(f"{prefix} {len(report['written'])} metric(s) from {path}")
    typer.echo(f"  added   {len(report['added'])}")
    typer.echo(f"  updated {len(report['updated'])}")
    for metric_id in report.get("adopted", []):
        typer.echo(f"  {'would take over' if dry_run else 'took over'} {metric_id} (was owned by another source)")
    for bad in report.get("unreadable", []):
        typer.echo(f"  skipped {bad} (no metric could be parsed from it)", err=True)
    for ignored in report.get("skipped", []):
        typer.echo(f"  skipped {ignored} (not at <dir>/<category>/<name>.yml, so not read)", err=True)
    for metric_id in report["deleted"]:
        typer.echo(f"  {'would delete' if dry_run else 'deleted'} {metric_id}")
    if not prune:
        typer.echo("  (--prune not set: metrics missing from this directory were left in place)")
    elif not report["deleted"]:
        typer.echo("  nothing to prune")
    else:
        # One-time migration caveat, surfaced where the deletions are listed
        # rather than left in the release notes: uploads made through the admin
        # page before the web_upload split are stamped yaml_import and cannot be
        # told apart from CLI-imported rows, so they land in this scope.
        typer.echo(
            "  note: metrics uploaded via /admin before this release are indistinguishable "
            "from CLI-imported ones — check the list above before running without --dry-run"
        )


def _audit_prune(metric_id: str, *, source_ref: str | None) -> None:
    """Audit one deletion, called by the repo BEFORE the row goes.

    This is the only destructive metric path and it runs direct against the
    repo, with no API request behind it to be audited instead — so the record
    has to be written here, and written first: an interruption between the two
    otherwise leaves a metric deleted with nothing saying so.
    """
    from src.repositories import audit_repo

    try:
        audit_repo().log(
            user_id=None,
            action="metrics.prune",
            resource=f"metric:{metric_id}"[:256],
            params={"source_ref": source_ref},
            # Not "success": this is written BEFORE the delete so an
            # interruption cannot lose the record, and a row claiming an
            # outcome that has not happened yet is worse than a vague one.
            result="attempted",
            client_kind="cli",
        )
    except Exception:  # noqa: BLE001 - an audit outage must not abort the import
        typer.echo(f"  (audit write failed for {metric_id})", err=True)


@admin_metrics_app.command("export")
def export_metrics(
    output_dir: str = typer.Option("./export/", "--dir", help="Output directory for YAML files"),
):
    """Export metric definitions from DuckDB to YAML files (direct, no API)."""
    from src.db import get_system_db

    # Repo work routes through the factory (PG or DuckDB); the system DuckDB
    # must never be opened on a Postgres instance (get_system_db raises there).
    conn = None if use_pg() else get_system_db()
    try:
        repo = metric_repo()
        count = repo.export_to_yaml(output_dir)
        typer.echo(f"Exported {count} metric(s) to {output_dir}")
    finally:
        if conn is not None:
            conn.close()


@admin_metrics_app.command("validate")
def validate_metrics():
    """Check each metric's table reference against registered tables (direct, no API)."""
    from src.db import get_system_db

    # Repo work routes through the factory (PG or DuckDB); the system DuckDB
    # must never be opened on a Postgres instance (get_system_db raises there).
    conn = None if use_pg() else get_system_db()
    try:
        metrics_r = metric_repo()
        registry_repo = table_registry_repo()

        metrics = metrics_r.list()
        registered_tables = {t["name"] for t in registry_repo.list_all()}

        ok_count = 0
        warn_count = 0

        for m in metrics:
            name = m.get("name", m.get("id", "?"))
            table = m.get("table_name")
            if not table:
                typer.echo(f"  OK   {name:30s} (no table reference)")
                ok_count += 1
            elif table in registered_tables:
                typer.echo(f"  OK   {name:30s} table={table}")
                ok_count += 1
            else:
                typer.echo(f"  WARN {name:30s} table={table} (not registered)")
                warn_count += 1

        typer.echo(f"\nTotal: {len(metrics)} metric(s) — {ok_count} OK, {warn_count} WARN")
        if warn_count > 0:
            raise typer.Exit(1)
    finally:
        if conn is not None:
            conn.close()


def _fail(resp) -> None:
    detail = error_detail_object(resp)
    if resp.status_code == 404 and isinstance(detail, dict) and detail.get("code") == "feature_disabled":
        typer.echo("Error: metric governance is turned off on this instance.", err=True)
        raise typer.Exit(1)
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_metrics_app.command("owner")
def metric_owner(
    metric_id: str = typer.Argument(..., help="Metric id, e.g. revenue/mrr"),
    owner: str | None = typer.Argument(None, help="Owner email or user id"),
    remove: bool = typer.Option(False, "--remove", help="Remove the owner instead of assigning one"),
):
    """Assign or clear the owner of a metric.

    Clear it with --remove. The owner can approve the metric.
    """
    if remove == (owner is not None):
        typer.echo("Error: give an owner email, or --remove without one.", err=True)
        raise typer.Exit(2)
    if remove:
        resp = api_delete(f"/api/admin/metric-owners/{metric_id}")
        if resp.status_code != 204:
            _fail(resp)
        typer.echo(f"Removed the owner of {metric_id}.")
        return
    resp = api_put(f"/api/admin/metric-owners/{metric_id}", json={"owner": owner})
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    typer.echo(f"{metric_id} is now owned by {data['owner'].get('email') or data['owner']['user_id']}.")


@admin_metrics_app.command("approval-preview")
def metric_approval_preview(
    metric_id: str = typer.Argument(..., help="Metric id, e.g. revenue/mrr"),
    as_json: bool = typer.Option(False, "--json", help="Print the full preview as JSON"),
    time_column_cast: str | None = typer.Option(
        None,
        "--time-column-cast",
        help="DATE or TIMESTAMP: convert a text time column; rows that cannot be converted are counted in the preview",
    ),
    draft_file: Path | None = typer.Option(
        None,
        "--draft",
        help="JSON file with the contract draft to check (time_column, time_column_cast, required_predicates, dimensions, grains) instead of the metric's stored values",
    ),
):
    """Show the contract prefilled from the metric and the hash to approve against.

    The time column must be a DATE or TIMESTAMP column, or a text column approved with a
    time_column_cast of DATE or TIMESTAMP in the contract.
    """
    if draft_file is not None:
        try:
            loaded = json_lib.loads(decode_user_text(draft_file))
        except (OSError, ValueError) as e:
            typer.echo(f"Error: cannot read the draft file: {e}", err=True)
            raise typer.Exit(2)
        if not isinstance(loaded, dict):
            typer.echo("Error: the draft file must hold a JSON object.", err=True)
            raise typer.Exit(2)
        draft = {
            key: loaded[key]
            for key in ("time_column", "time_column_cast", "required_predicates", "dimensions", "grains")
            if key in loaded
        }
        if time_column_cast:
            draft["time_column_cast"] = time_column_cast
        resp = api_post(f"/api/metric-approvals/{metric_id}/preview", json=draft)
    else:
        resp = api_get(
            f"/api/metric-approvals/{metric_id}/preview",
            params={"time_column_cast": time_column_cast} if time_column_cast else None,
        )
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2, default=str))
        return
    typer.echo(f"Metric:                 {data['metric_id']}")
    owner = data.get("owner")
    typer.echo(f"Owner:                  {(owner or {}).get('email') or 'none (assign one first)'}")
    typer.echo(f"Definition hash:        {data['definition_hash']}")
    typer.echo(f"Metric-only hash:       {data['metric_definition_hash']}  (pass this as --expected-hash to approve)")
    typer.echo(f"Eligible as prefilled:  {'yes' if data['eligible'] else 'no'}")
    for finding in data["findings"]:
        typer.echo(f"  - {finding['path']}: {finding['message']} ({finding['code']})")
    typer.echo("Contract:")
    typer.echo(json_lib.dumps(data["contract"], indent=2))
    typer.echo("Canonical SQL:")
    typer.echo(f"  {data.get('canonical_sql')}")
    for warning in data["warnings"]:
        typer.echo(f"Warning: {warning}")


@admin_metrics_app.command("approve")
def metric_approve(
    metric_id: str = typer.Argument(..., help="Metric id, e.g. revenue/mrr"),
    contract: Path = typer.Option(..., "--contract", help="JSON file holding the approval contract"),
    max_age: int = typer.Option(..., "--max-age", help="Maximum age of a number, in seconds (at least 60)"),
    expected_hash: str = typer.Option(
        ...,
        "--expected-hash",
        help="metric_definition_hash from `approval-preview` (the Metric-only hash); it stays valid after you edit the contract",
    ),
):
    """Approve a metric under a contract (metric owner or admin)."""
    try:
        contract_body = json_lib.loads(decode_user_text(contract))
    except (OSError, ValueError) as e:
        typer.echo(f"Error: cannot read the contract file: {e}", err=True)
        raise typer.Exit(2)
    resp = api_put(
        f"/api/metric-approvals/{metric_id}",
        json={"contract": contract_body, "max_age_s": max_age, "expected_definition_hash": expected_hash},
    )
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    typer.echo(f"{metric_id} is {data['state']} (approval {data['approval_id']}).")


@admin_metrics_app.command("revoke")
def metric_revoke(
    metric_id: str = typer.Argument(..., help="Metric id, e.g. revenue/mrr"),
    reason: str = typer.Option(..., "--reason", help="Why the approval is withdrawn"),
):
    """Revoke the approval of a metric (metric owner or admin)."""
    resp = api_post(f"/api/metric-approvals/{metric_id}/revoke", json={"reason": reason})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Revoked the approval of {metric_id}.")


@admin_metrics_app.command("reference")
def metric_reference(
    metric_id: str = typer.Argument(..., help="Metric id, e.g. revenue/mrr"),
    certified_query: str | None = typer.Option(None, "--certified-query", help="Certified query slug or id"),
    date_from: str | None = typer.Option(None, "--from", help="First day of the period (YYYY-MM-DD)"),
    date_to: str | None = typer.Option(None, "--to", help="Day after the last day of the period (YYYY-MM-DD)"),
    filter_: list[str] = typer.Option([], "--filter", help="Filter as column=value; repeat for several"),
    remove: bool = typer.Option(False, "--remove", help="Remove the coupling instead of setting one"),
):
    """Couple an approved metric to a certified query's result (metric owner or admin).

    The metric's approved contract is run for the half-open period as the query's
    owner and its value must match the certified single-value result.
    """
    if remove:
        resp = api_delete(f"/api/metric-approvals/{metric_id}/reference")
        if resp.status_code != 204:
            _fail(resp)
        typer.echo(f"Removed the certified query coupling of {metric_id}.")
        return
    if not (certified_query and date_from and date_to):
        typer.echo("Error: give --certified-query, --from and --to, or --remove.", err=True)
        raise typer.Exit(2)
    filters: dict[str, str] = {}
    for item in filter_:
        name, separator, value = item.partition("=")
        if not separator or not name:
            typer.echo(f"Error: --filter must look like column=value, got {item!r}.", err=True)
            raise typer.Exit(2)
        filters[name] = value
    resp = api_put(
        f"/api/metric-approvals/{metric_id}/reference",
        json={
            "certified_query_id": certified_query,
            "reference_request": {"from": date_from, "to": date_to, "filters": filters},
        },
    )
    if resp.status_code != 200:
        _fail(resp)
    link = resp.json().get("reference") or {}
    typer.echo(f"{metric_id} matches certified query {link.get('certified_query_slug') or certified_query}.")


@admin_metrics_app.command("policy")
def metric_policy(
    metric_id: str = typer.Argument(..., help="Metric id, e.g. revenue/mrr"),
    refresh_on_open: bool | None = typer.Option(
        None,
        "--refresh-on-open/--no-refresh-on-open",
        help="Let reports refresh this metric's numbers when a reader opens them",
    ),
    filterable_dimension: list[str] | None = typer.Option(
        None,
        "--filterable-dimension",
        help="An approved dimension readers may filter by (repeat; pass --no-filterable-dimensions to clear)",
    ),
    no_filterable_dimensions: bool = typer.Option(
        False, "--no-filterable-dimensions", help="Stop readers filtering by any dimension"
    ),
    reader_time_range: bool | None = typer.Option(
        None,
        "--reader-time-range/--no-reader-time-range",
        help="Let readers narrow the time range of a report entry",
    ),
):
    """Set the live execution policy of a metric.

    Metric owner or admin: refresh on open, reader filters, reader time range.
    """
    body: dict = {}
    if refresh_on_open is not None:
        body["refresh_on_open"] = refresh_on_open
    if filterable_dimension and no_filterable_dimensions:
        typer.echo("Error: --filterable-dimension and --no-filterable-dimensions conflict.", err=True)
        raise typer.Exit(2)
    if filterable_dimension:
        body["filterable_dimensions"] = list(filterable_dimension)
    elif no_filterable_dimensions:
        body["filterable_dimensions"] = []
    if reader_time_range is not None:
        body["reader_time_range"] = reader_time_range
    if not body:
        typer.echo("Error: pass at least one policy option.", err=True)
        raise typer.Exit(2)
    resp = api_put(f"/api/metric-approvals/{metric_id}/policy", json=body)
    if resp.status_code != 200:
        _fail(resp)
    block = resp.json()
    state = "on" if block.get("refresh_on_open") else "off"
    dimensions = ", ".join(block.get("filterable_dimensions") or []) or "none"
    time_range = "on" if block.get("reader_time_range") else "off"
    typer.echo(f"{metric_id}: refresh on open {state}; reader filters: {dimensions}; reader time range {time_range}.")
