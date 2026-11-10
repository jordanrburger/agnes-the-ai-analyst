"""`agnes admin autodoc-tables` — LLM-generate descriptions for tables that
have none (#399).

Reads each undescribed registered table's stored profile (columns + sample
rows) and asks the configured LLM (Haiku by default) for a short factual
description, then saves it. Never overwrites a description that already exists.
The pure prompt/parse logic lives in :mod:`src.table_autodoc`; this command
just wires the repositories + extractor to it.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import TYPE_CHECKING

import typer

if TYPE_CHECKING:
    from src.source_access.modes import ModeResolver


def _build_extractor():
    """Construct the configured StructuredExtractor.

    Reads the instance ``ai:`` block via the overlay-aware
    ``app.instance_config.load_instance_config`` (so an ``ai:`` block written
    to ``${DATA_DIR}/state/instance.yaml`` is honoured), and falls back to
    ``ANTHROPIC_API_KEY`` / ``LLM_API_KEY`` from the environment. Raises
    ``ValueError`` with an actionable message when no LLM is configured.

    Isolated as a module-level seam so tests can substitute a fake extractor.
    """
    from connectors.llm import create_routed_extractor

    ai_config = None
    try:
        from app.instance_config import load_instance_config

        try:
            instance_config = load_instance_config()
        except (ValueError, FileNotFoundError):
            instance_config = {}
        ai_config = instance_config.get("ai") if instance_config else None
    except Exception:
        ai_config = None

    return create_routed_extractor("knowledge", purpose="autodoc", ai_config=ai_config)


def _skip_reason(row: dict, resolver: Callable[[], ModeResolver]) -> str | None:
    """Why autodoc must not describe this table from its stored sample rows, or None.

    A table with an access policy is skipped because its sample rows may hold
    values some people cannot see, and the description is shown to everyone. A
    materialized BigQuery table read as each person is skipped because its
    profile was read under the service account.
    """
    from src.source_access.refusals import EnforcementUnresolvable, is_materialized_bigquery

    if (row.get("access_policy_sql") or "").strip():
        return "has an access policy; its sample rows may hold values some people cannot see"
    if not is_materialized_bigquery(row):
        return None
    try:
        passthrough = resolver().is_passthrough(row)
    except EnforcementUnresolvable as exc:
        return f"BigQuery read mode is unresolvable ({exc.cause})"
    if passthrough:
        return "BigQuery reads as each person (passthrough); its stored profile was read under the service account"
    return None


def autodoc_tables(
    table: str | None = typer.Option(None, "--table", help="Only document this one table id."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print the generated descriptions; save nothing."),
    limit: int = typer.Option(0, "--limit", min=0, help="Max tables to process (0 = no limit)."),
):
    """Generate descriptions for undescribed tables from their sample data.

    Only tables whose ``description`` is empty are touched, and only those that
    have already been profiled (so sample rows exist). Tables with an access
    policy are skipped, so a description never shows values some people cannot see.
    Re-run any time; an existing description is never clobbered.
    """
    from cli.lib.local_state import require_local_state
    from connectors.llm.exceptions import LLMError
    from src.repositories import profile_repo, table_registry_repo
    from src.table_autodoc import generate_description

    require_local_state()
    # Backend-aware repos (DuckDB or Postgres) — see CLAUDE.md dual-backend
    # discipline. set_description() and the profile reads must hit the active
    # backend, not a raw DuckDB connection.
    reg = table_registry_repo()
    profiles = profile_repo()

    rows = reg.list_all()
    if table:
        rows = [r for r in rows if r.get("id") == table]
        if not rows:
            typer.echo(f"No registered table with id {table!r}.", err=True)
            raise typer.Exit(1)

    targets = [r for r in rows if not (r.get("description") or "").strip()]
    if not targets:
        typer.echo("All matching tables already have descriptions. Nothing to do.")
        return
    if limit:
        targets = targets[:limit]

    try:
        extractor = _build_extractor()
    except ValueError as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)

    described = 0
    skipped = 0
    from src.source_access import modes

    resolver = functools.cache(modes.ModeResolver)
    for r in targets:
        tid = r["id"]
        reason = _skip_reason(r, resolver)
        if reason:
            typer.echo(f"  skip {tid}: {reason}", err=True)
            skipped += 1
            continue
        profile = profiles.get(tid)
        if not profile or not (profile.get("sample_rows") or profile.get("columns")):
            typer.echo(
                f"  skip {tid}: no profile/sample data yet (sync + profile first)",
                err=True,
            )
            skipped += 1
            continue
        try:
            desc = generate_description(
                extractor,
                r.get("name") or tid,
                profile.get("columns"),
                profile.get("sample_rows"),
                source=r.get("source_type"),
            )
        except LLMError as e:
            typer.echo(f"  skip {tid}: LLM error: {e}", err=True)
            skipped += 1
            continue
        if not desc:
            typer.echo(f"  skip {tid}: model returned an empty description", err=True)
            skipped += 1
            continue

        if dry_run:
            typer.echo(f"\n[{tid}] (dry-run, not saved)\n  {desc}")
        else:
            reg.set_description(tid, desc)
            typer.echo(f"  ✓ {tid}: {desc}")
        described += 1

    verb = "would describe" if dry_run else "described"
    typer.echo(f"\n{verb} {described} table(s); skipped {skipped}.")
