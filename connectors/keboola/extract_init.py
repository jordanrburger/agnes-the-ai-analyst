"""Synchronously rebuild `extracts/keboola/extract.duckdb`'s local+remote
surface from the current `table_registry` (#2624).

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
role, but not in shape: those two connectors write a SEPARATE, remote-rows-
only builder because their extractors never touch `remote` rows at all.
Keboola's `local` and `remote` rows already share ONE extractor
(`connectors.keboola.extractor.run()`, which writes both a parquet-backed
view and a `kbc*`-aliased view + `_remote_attach` row in the same pass), so
this module does not reimplement that — it is the same per-`connection_id`
grouping `_run_sync`'s scheduled dispatch already performs
(`group_keboola_rows_by_connection`, shared so the two can never disagree),
run once, synchronously, right now.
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
    """Regenerate `extracts/keboola/extract.duckdb`'s local+remote surface
    from the current registry.

    One `extractor.run()` call per `connection_id` credential group — the
    first group runs fresh (`merge=False`), every later group merges, same
    as `_run_sync`. Returns
    `{"skipped": True, "reason": "no_rows", "tables_extracted": 0,
    "tables_failed": 0, "errors": []}` when the source has no `local`/
    `remote` rows at all (nothing to build — and nothing to disarm: unlike
    the Databricks/Snowflake extracts, which exist ONLY to serve `remote`
    rows, Keboola's extract can legitimately hold only `local` rows this
    function then has nothing new to say about).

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
    from src.repositories import sync_state_repo, table_registry_repo
    from src.sync_state_key import resolve_sync_state_key_and_kind

    rows = [
        r
        for r in table_registry_repo().list_by_source("keboola")
        if (r.get("query_mode") or "local") in ("local", "remote")
    ]
    if not rows:
        return {
            "skipped": True,
            "reason": "no_rows",
            "tables_extracted": 0,
            "tables_failed": 0,
            "errors": [],
        }

    target_dir = output_dir or _default_output_dir()
    by_connection = group_keboola_rows_by_connection(rows)

    combined: dict[str, Any] = {"skipped": False, "tables_extracted": 0, "tables_failed": 0, "errors": []}
    first_group = True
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
            # Devin review (#2624/#2711, BUG_..._0002): `first_group` means
            # "has any group actually WRITTEN this rebuild yet", not "have we
            # visited the first group" — a group skipped here never called
            # `extractor.run()`, so it must not be the one that flips
            # `merge=True` onto the next group. Advancing it here made the
            # first group to actually run seed (`merge=True`) from whatever
            # extract.duckdb already existed on disk instead of starting
            # fresh, so a row the registry no longer has kept surviving in
            # `_meta` — a "full-registry rebuild" that silently wasn't one.
            continue

        result = extractor.run(target_dir, group_rows, url, token, merge=not first_group)
        combined["tables_extracted"] += result.get("tables_extracted", 0)
        combined["tables_failed"] += result.get("tables_failed", 0)
        combined["errors"].extend(result.get("errors") or [])
        first_group = False

    return combined
