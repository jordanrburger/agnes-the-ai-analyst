"""Synchronously rebuild `extracts/keboola/extract.duckdb`'s `remote` surface
from the current `table_registry` (#2624).

Unlike Databricks/Snowflake — whose `remote` rows are served live at query
time by the warehouse path, so an extract is an OPTIONAL local view on top —
a Keboola `remote` row's `kbc*.<bucket>.<table>` view IS its only query path.
Pre-fix, only `app.api.sync._run_sync`'s SCHEDULED sweep ever reached a
`remote` Keboola row at all (and only once folded into that sweep's
`table_configs`, see the fix beside this module), so a freshly-registered
`remote` row had no working view until the next tick happened to pick it up.

This module is the SYNCHRONOUS counterpart, called from
`app.api.admin.register_table` right after a `remote` Keboola row is
registered — mirroring `connectors.databricks.extract_init.rebuild_from_
registry` / `connectors.snowflake.extract_init.rebuild_from_registry` in
role AND, since Devin review on #2624/#2711 (BUG_..._0002), in shape too:
ONLY `remote` rows. A `local` row is refreshed on its own `sync_schedule` by
`app.api.sync._run_sync`, which already respects due-time, incremental
bookkeeping and sync_state — running it again here, synchronously, inside an
admin's HTTP request, would ignore all of that and could block the request
behind an arbitrarily large re-download. Every group therefore runs with
`merge=True` — never the from-scratch/prune mode — so an existing `local`
row's `_meta`/view is always preserved untouched, and a `remote` row this
pass does not visit (a different connection's) survives too.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# One rebuild at a time per process — mirrors `connectors.databricks.
# extract_init._REBUILD_LOCK`. `connectors.keboola.extractor.run()` already
# guards the file swap itself (temp-then-move), but the read-registry →
# group-by-connection → call-run()-per-group span is not otherwise atomic,
# and two synchronous rebuilds racing (two admins registering rows at once)
# could interleave their `merge=False` first groups against each other.
_REBUILD_LOCK = threading.RLock()


def group_keboola_rows_by_connection(
    rows: list[dict[str, Any]],
) -> dict[str | None, list[dict[str, Any]]]:
    """Group Keboola registry rows by `connection_id`, the `None`
    (global/default project) group ALWAYS first.

    Shared by `app.api.sync._run_sync`'s scheduled-sweep dispatch and this
    module's synchronous one so the two can never disagree about which rows
    share a credential, or about dispatch order — the global group must run
    first (fresh, when it covers the pass) so it keeps first-writer ownership
    the way it always has; every later group merges.
    """
    by_connection: dict[str | None, list[dict[str, Any]]] = {}
    for row in rows:
        by_connection.setdefault(row.get("connection_id"), []).append(row)
    return dict(sorted(by_connection.items(), key=lambda item: (item[0] is not None, item[0] or "")))


def _default_output_dir() -> str:
    return str(Path(os.environ.get("DATA_DIR", "./data")) / "extracts" / "keboola")


def rebuild_from_registry(output_dir: str | None = None) -> dict[str, Any]:
    """Regenerate `extracts/keboola/extract.duckdb`'s `remote` surface from
    the current registry — `local`/`materialized` rows are never touched
    here (see the module docstring).

    One `extractor.run(..., merge=True)` call per `connection_id` credential
    group. Always `merge=True`: this path only ever sees `remote` rows, so it
    never has the whole extract surface in view and must never prune — a
    `local` row's `_meta`/view, or a DIFFERENT connection's `remote` row this
    call was not asked about, must survive untouched.

    Returns `{"skipped": True, "reason": "no_remote_rows", "tables_extracted":
    0, "tables_failed": 0, "errors": []}` when the source has no `remote`
    rows at all — and, unlike the pre-fix version of this function, DISARMS
    any stale `_remote_attach`/remote views left over from before the last
    `remote` row was unregistered (`src.remote_attach_cleanup.
    disarm_remote_attach` — every connector's `rebuild_from_registry` calls
    it on this branch; leaving the file untouched here left an orphaned
    attach on disk that `src.remote_attach_gate` merely stops from being
    *replayed*, not removes).

    A per-group credential failure is recorded the same way `_run_sync`
    records one (`sync_state.set_error(..., "missing_connection_token")`)
    and that group's rows are skipped — one broken connection must not cost
    every other connection's rows their rebuild.

    Never raises for a per-group failure; a hard failure reading the
    registry itself propagates (mirrors the other two connectors' rebuilds —
    the caller, `app.api.admin._rebuild_keboola_remote_extract`, catches and
    degrades to a message rather than a 500).
    """
    with _REBUILD_LOCK:
        return _rebuild_from_registry_locked(output_dir)


def _rebuild_from_registry_locked(output_dir: str | None) -> dict[str, Any]:
    from app.api.sync import _KeboolaCredentialError, _resolve_keboola_credentials
    from connectors.keboola import extractor
    from src.remote_attach_cleanup import disarm_remote_attach
    from src.repositories import sync_state_repo, table_registry_repo
    from src.sync_state_key import resolve_sync_state_key_and_kind

    target_dir = output_dir or _default_output_dir()

    def remote_rows() -> list[dict]:
        return [
            r for r in table_registry_repo().list_by_source("keboola") if (r.get("query_mode") or "local") == "remote"
        ]

    rows = remote_rows()
    if not rows:
        with extractor._extract_write_lock(Path(target_dir)):
            rows = remote_rows()
            if not rows:
                disarm_remote_attach(target_dir, source="keboola")
    if not rows:
        return {
            "skipped": True,
            "reason": "no_remote_rows",
            "tables_extracted": 0,
            "tables_failed": 0,
            "errors": [],
        }

    by_connection = group_keboola_rows_by_connection(rows)

    combined: dict[str, Any] = {"skipped": False, "tables_extracted": 0, "tables_failed": 0, "errors": []}
    for connection_id, group_rows in by_connection.items():
        try:
            url, token = _resolve_keboola_credentials(connection_id)
        except _KeboolaCredentialError as exc:
            state = sync_state_repo()
            for row in group_rows:
                name = row.get("name")
                if not name:
                    continue
                key, kind = resolve_sync_state_key_and_kind(name, row)
                state.set_error(key, "missing_connection_token", key_kind=kind)
            combined["errors"].append({"table": f"(connection: {connection_id})", "error": str(exc)})
            continue

        result = extractor.run(target_dir, group_rows, url, token, merge=True)
        combined["tables_extracted"] += result.get("tables_extracted", 0)
        combined["tables_failed"] += result.get("tables_failed", 0)
        combined["errors"].extend(result.get("errors") or [])

    return combined
