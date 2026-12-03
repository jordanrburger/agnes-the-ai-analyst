"""`agnes snapshot list/create/refresh/drop/prune` (spec §4.2)."""

from __future__ import annotations

import hashlib
import json as json_lib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import typer

from cli.lib.snapshot import (
    DEFAULT_POLICIED_TTL,
    DEFAULT_SERVER_ONLY_TTL,
    SnapshotError,
    create_snapshot_core,
    drop_snapshot,
    drop_snapshot_views,
    exit_code_for,
    fetch_shape_warnings,
    format_estimate_lines,
    is_safe_name,
    parse_duration,
)
from cli.query_hints import row_scope_note_from_header, scan_truncated_error
from cli.snapshot_meta import (
    SnapshotMeta,
    delete_snapshot,
    list_snapshots,
    read_meta,
    snapshot_lock,
    sweep_expired_snapshots,
    write_meta,
)
from cli.v2_client import V2ClientError, api_post_arrow_with_headers, api_post_json
from src.parquet_publish import atomic_publish

snapshot_app = typer.Typer(help="Manage local snapshots")


def _open_duckdb(*args, **kwargs):
    from src.duckdb_conn import _open_duckdb as _open

    return _open(*args, **kwargs)


# Default TTL applied to a snapshot fetched from a policied table when the
# caller passes no `--ttl` at all -- a policied snapshot with no expiry
# reproduces the "downloaded forever, never re-checked" risk `agnes pull`'s
# own policy_fingerprint invalidation already solves for the normal pull
# path. `--ttl none` opts out explicitly.
_DEFAULT_POLICIED_TTL = DEFAULT_POLICIED_TTL


def _local_dir() -> Path:
    from cli.lib.workspace_resolve import resolve_data_workspace

    return resolve_data_workspace() or Path.cwd().resolve()


def _snap_dir() -> Path:
    return _local_dir() / "user" / "snapshots"


def _format_size(n: int) -> str:
    val = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024 or unit == "TB":
            return f"{val:.1f} {unit}"
        val /= 1024
    return f"{val:.1f} TB"


@snapshot_app.command("list")
def list_cmd(
    json: bool = typer.Option(False, "--json"),
):
    """List local snapshots."""
    snaps = list_snapshots(_snap_dir())
    if json:
        typer.echo(json_lib.dumps([s.__dict__ for s in snaps], indent=2))
        return
    if not snaps:
        typer.echo("(no snapshots)")
        return
    typer.echo(f"{'NAME':30s}  {'ROWS':>10s}  {'SIZE':>10s}  {'AGE':>10s}  {'EXPIRES':>20s}  {'TABLE':30s}  WHERE")
    now = datetime.now(UTC)
    for s in sorted(snaps, key=lambda x: x.name):
        try:
            age = now - datetime.fromisoformat(s.fetched_at.replace("Z", "+00:00"))
            age_str = f"{age.days}d" if age.days else f"{int(age.total_seconds() // 3600)}h"
        except (ValueError, TypeError):
            age_str = "?"
        expires_str = _format_expires(s.expires_at, now)
        where = (s.where or "")[:40]
        typer.echo(
            f"{s.name:30s}  {s.rows:>10,}  {_format_size(s.bytes_local):>10s}  "
            f"{age_str:>10s}  {expires_str:>20s}  {s.table_id:30s}  {where}"
        )


def _format_expires(expires_at: str | None, now: datetime) -> str:
    """Render `expires_at` for `snapshot list`.

    None → "-" (no TTL). A past instant → "expired". A future instant → the
    remaining time until expiry (e.g. "6d", "12h").
    """
    if not expires_at:
        return "-"
    try:
        exp = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return "?"
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    remaining = exp - now
    if remaining.total_seconds() <= 0:
        return "expired"
    if remaining.days:
        return f"in {remaining.days}d"
    return f"in {int(remaining.total_seconds() // 3600)}h"


@snapshot_app.command("drop")
def drop_cmd(name: str):
    """Delete a snapshot."""
    if not drop_snapshot(_local_dir(), name, open_db=_open_duckdb):
        typer.echo(f"Error: snapshot {name!r} not found", err=True)
        raise typer.Exit(2)
    typer.echo(f"Dropped {name}")


@snapshot_app.command("refresh")
def refresh_cmd(
    name: str,
    where: str = typer.Option(None, "--where", help="Override stored WHERE"),
    ttl: str = typer.Option(
        None,
        "--ttl",
        help=(
            "Reset the snapshot's TTL (e.g. 7d / 24h / 90m), re-anchored to "
            "now. Omit to keep the existing expiry unchanged."
        ),
    ),
):
    """Re-fetch a snapshot using its stored fetch parameters (spec §4.2)."""
    snap_dir = _snap_dir()
    meta = read_meta(snap_dir, name) if is_safe_name(name) else None
    if meta is None:
        typer.echo(f"Error: snapshot {name!r} not found", err=True)
        raise typer.Exit(2)

    if ttl is not None:
        try:
            _parse_duration(ttl)
        except ValueError as exc:
            typer.echo(
                f"Error: invalid --ttl {ttl!r}. Use a duration like 7d, 24h, or 90m.",
                err=True,
            )
            raise typer.Exit(2) from exc

    if meta.from_query is not None and where:
        typer.echo("Error: --where cannot change a snapshot made with --from-query.", err=True)
        raise typer.Exit(2)
    req: dict[str, Any]
    if meta.from_query is not None:
        req = {"table_id": meta.table_id, "from_query": meta.from_query, "as": name}
    else:
        req = {
            "table_id": meta.table_id,
            "select": meta.select,
            "where": where if where else meta.where,
            "limit": meta.limit,
            "order_by": meta.order_by,
        }
    try:
        table, resp_headers = api_post_arrow_with_headers("/api/v2/scan", req)
    except V2ClientError as e:
        typer.echo(f"Error: refresh failed: {e}", err=True)
        raise typer.Exit(5 if e.status_code >= 500 else 8 if e.status_code == 403 else 2) from e
    # Devin review, PR #2618, round 7 analysis — the truncation check
    # `agnes pull`'s auto-snapshot got in round 6 applies equally here:
    # `/api/v2/scan` silently caps its response near
    # `api.scan.max_result_bytes`, and refreshing a snapshot with a
    # truncated result would replace a valid prior parquet with a
    # provably incomplete one under the SAME name, no different from
    # auto-snapshot's own risk.
    if resp_headers.get("X-Agnes-Scan-Truncated"):
        typer.echo(f"Error: {scan_truncated_error(name)}", err=True)
        raise typer.Exit(2)
    # Table access policies §3.4/§10.3 (plan Task 18): re-fetching MUST
    # re-stamp the fingerprint too, not just the rows -- otherwise a
    # refresh of a snapshot whose policy changed would fetch CURRENT
    # (correctly filtered) rows but keep the STALE fingerprint from the
    # original `create`, and `agnes pull` would go on blocking a view that
    # is actually fresh. Same for the table id the fingerprint belongs to
    # -- the two are always stamped and stored together.
    policy_fingerprint_header = resp_headers.get("X-Agnes-Policy-Fingerprint") or None
    policy_table_id_header = resp_headers.get("X-Agnes-Policy-Table-Id") or None
    # Table access policies (§10 disclosure): `/api/v2/scan` has no JSON
    # body to carry `row_scope` in, so it ships the same envelope via the
    # `X-Agnes-Row-Scope` response header instead -- print the same
    # `[scope]` line `agnes query` prints, unconditionally on stderr.
    # Malformed/missing header is a silent no-op (never crashes a refresh).
    scope_note = row_scope_note_from_header(resp_headers.get("X-Agnes-Row-Scope"))
    if scope_note:
        typer.echo(scope_note, err=True)

    parquet_path = snap_dir / f"{name}.parquet"
    with snapshot_lock(snap_dir):
        with atomic_publish(parquet_path) as staged:
            import pyarrow.parquet as pq

            pq.write_table(table, staged)
        new_hash = hashlib.md5(parquet_path.read_bytes()[:1_000_000]).hexdigest()
        identical = new_hash == meta.result_hash_md5
        old_rows = meta.rows
        old_bytes = meta.bytes_local
        new_rows = int(table.num_rows)
        new_bytes = parquet_path.stat().st_size
        now_dt = datetime.now(UTC)
        now = now_dt.isoformat()
        # --ttl re-anchors the expiry to now; otherwise keep the stored one.
        expires_at = (now_dt + _parse_duration(ttl)).isoformat() if ttl is not None else meta.expires_at
        new_meta = SnapshotMeta(
            name=name,
            table_id=meta.table_id,
            select=req.get("select"),
            where=req.get("where"),
            limit=req.get("limit"),
            order_by=req.get("order_by"),
            fetched_at=now,
            effective_as_of=now,
            rows=new_rows,
            bytes_local=new_bytes,
            estimated_scan_bytes_at_fetch=meta.estimated_scan_bytes_at_fetch,
            result_hash_md5=new_hash,
            expires_at=expires_at,
            policy_fingerprint=policy_fingerprint_header,
            policy_table_id=policy_table_id_header,
            from_query=meta.from_query,
        )
        write_meta(snap_dir, new_meta)

    typer.echo(f"Refreshed {name}")
    typer.echo(f"  rows:           {old_rows:>10,}  ->  {new_rows:>10,}  ({new_rows - old_rows:+,})")
    typer.echo(f"  bytes_local:    {_format_size(old_bytes)}  ->  {_format_size(new_bytes)}")
    typer.echo(f"  effective_as_of:{meta.effective_as_of}  ->  {now}")
    typer.echo(f"  identical:      {'yes' if identical else 'no'}")


@snapshot_app.command("prune")
def prune_cmd(
    older_than: str = typer.Option(None, "--older-than", help="e.g. 7d, 24h"),
    larger_than: str = typer.Option(None, "--larger-than", help="e.g. 1g, 500m"),
    expired: bool = typer.Option(
        False,
        "--expired",
        help="Drop snapshots whose --ttl has elapsed (same sweep `agnes pull` runs).",
    ),
    dry_run: bool = typer.Option(False, "--dry-run"),
):
    """Drop snapshots matching predicates."""
    snap_dir = _snap_dir()

    # --expired delegates to the shared sweep helper so the manual command
    # and the lazy `agnes pull` sweep can never drift apart (#407). It's a
    # standalone selector — combining it with --older-than / --larger-than
    # would mix TTL-expiry with age/size predicates, so treat it exclusively.
    if expired:
        if dry_run:
            now = datetime.now(UTC)
            matched = False
            for s in list_snapshots(snap_dir):
                if not s.expires_at:
                    continue
                try:
                    exp = datetime.fromisoformat(s.expires_at.replace("Z", "+00:00"))
                except (ValueError, TypeError):
                    continue
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=UTC)
                if exp <= now:
                    matched = True
                    typer.echo(f"would drop: {s.name}  (expired {s.expires_at})")
            if not matched:
                typer.echo("(no matches)")
            return
        swept = sweep_expired_snapshots(snap_dir)
        drop_snapshot_views(_local_dir(), swept, open_db=_open_duckdb)
        for name in swept:
            typer.echo(f"dropped: {name}")
        if not swept:
            typer.echo("(no matches)")
        return

    snaps = list_snapshots(snap_dir)

    matches = []
    for s in snaps:
        ok = True
        if older_than:
            try:
                age = datetime.now(UTC) - datetime.fromisoformat(s.fetched_at.replace("Z", "+00:00"))
                if age < _parse_duration(older_than):
                    ok = False
            except (ValueError, TypeError):
                ok = False
        if larger_than and s.bytes_local < _parse_size(larger_than):
            ok = False
        if ok:
            matches.append(s)

    for s in matches:
        if dry_run:
            typer.echo(f"would drop: {s.name}  ({_format_size(s.bytes_local)}, {s.fetched_at})")
        else:
            with snapshot_lock(snap_dir):
                delete_snapshot(snap_dir, s.name)
            drop_snapshot_views(_local_dir(), [s.name], open_db=_open_duckdb)
            typer.echo(f"dropped: {s.name}")
    if not matches:
        typer.echo("(no matches)")


def _print_estimate(d: dict) -> None:
    for line in format_estimate_lines(d):
        typer.echo(line)


_exit_code_for = exit_code_for


@snapshot_app.command("create")
def create_cmd(
    table_id: str = typer.Argument(...),
    select: str = typer.Option(None, "--select", help="Comma-separated column list"),
    where: str = typer.Option(None, "--where", help="WHERE predicate (BQ flavor for remote tables)"),
    limit: int = typer.Option(None, "--limit"),
    order_by: str = typer.Option(None, "--order-by", help="Comma-separated"),
    as_name: str = typer.Option(None, "--as", help="Local snapshot name (default: <table_id>)"),
    estimate: bool = typer.Option(
        False,
        "--estimate",
        help="Run the estimate only, do not fetch. With --from-query, prices that statement on the server.",
    ),
    no_estimate: bool = typer.Option(False, "--no-estimate", help="Skip the pre-fetch estimate"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing snapshot of the same name"),
    from_query: str = typer.Option(
        None,
        "--from-query",
        help=(
            "Materialize a snapshot from a raw SELECT executed remotely "
            "(BigQuery does the projection in the query — no --select/--where "
            "parsing). Mutually exclusive with --select/--where/--order-by. "
            "Backs `agnes query --remote --auto-snapshot`."
        ),
    ),
    ttl: str = typer.Option(
        None,
        "--ttl",
        help=(
            "Time-to-live, e.g. 7d / 24h / 90m. After it elapses the snapshot "
            "is removed by the lazy sweep on the next `agnes pull` (or "
            "`agnes snapshot prune --expired`). Omitting it defaults to "
            f"{_DEFAULT_POLICIED_TTL} when the source table carries an access "
            f"policy, {DEFAULT_SERVER_ONLY_TTL} when it is server_only and not --from-query "
            "(no expiry otherwise). Pass `--ttl none` to opt out of any expiry."
        ),
    ),
):
    """Create a snapshot — fetch a filtered subset of a remote table locally."""
    # Thin Typer wrapper → plain function so other code (e.g. the
    # `agnes query --remote --auto-snapshot` fallback in cli/commands/query.py)
    # can invoke the create logic directly without re-deriving Typer
    # OptionInfo defaults (#616).
    _create_snapshot(
        table_id=table_id,
        select=select,
        where=where,
        limit=limit,
        order_by=order_by,
        as_name=as_name,
        estimate=estimate,
        no_estimate=no_estimate,
        force=force,
        from_query=from_query,
        ttl=ttl,
    )


_fetch_shape_warnings = fetch_shape_warnings
_parse_duration = parse_duration


def _create_snapshot(
    *,
    table_id: str,
    select: str | None = None,
    where: str | None = None,
    limit: int | None = None,
    order_by: str | None = None,
    as_name: str | None = None,
    estimate: bool = False,
    no_estimate: bool = False,
    force: bool = False,
    from_query: str | None = None,
    ttl: str | None = None,
    quiet: bool = False,
    refusal_hints: dict[str, str] | None = None,
) -> None:
    """Create-snapshot implementation (plain function, no Typer types).

    ``quiet=True`` routes the final ``Fetched … rows`` success line to stderr
    instead of stdout — used by the ``agnes query --remote --auto-snapshot``
    fallback so the snapshot chatter doesn't pollute the query's stdout
    (which may be `--format json`)."""

    def emit(text: str, err: bool) -> None:
        typer.echo(text, err=err)

    try:
        create_snapshot_core(
            table_id=table_id,
            workspace=_local_dir(),
            emit=emit,
            post_json=api_post_json,
            post_arrow=api_post_arrow_with_headers,
            select=select,
            where=where,
            limit=limit,
            order_by=order_by,
            as_name=as_name,
            estimate=estimate,
            no_estimate=no_estimate,
            force=force,
            from_query=from_query,
            ttl=ttl,
            quiet=quiet,
            open_db=_open_duckdb,
            refusal_hints=refusal_hints,
        )
    except SnapshotError as e:
        typer.echo(e.message, err=True)
        raise typer.Exit(e.exit_code) from e


def _parse_size(s: str) -> int:
    s = s.strip().lower()
    multipliers = {"k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}
    if s[-1] in multipliers:
        return int(float(s[:-1]) * multipliers[s[-1]])
    return int(s)
