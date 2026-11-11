"""Incremental Keboola extraction — watermark, merge, and orchestration.

Mirrors internal repo's `src/data_sync.py:_incremental_single_file_sync`
(lines 366-527), simplified to a single-file (non-partitioned) flow.
Partitioned tables are handled by `connectors.keboola.partitioned`.

Pipeline per table:
  1. Read watermark (last_sync) from sync_state — caller's job.
  2. compute_changed_since: subtract incremental_window_days from last_sync,
     or use max_history_days for first sync.
  3. KeboolaClient.export_table(changed_since=...) — pulls only delta rows.
  4. If 0 rows, no-op (parquet untouched, log "no changes").
  5. If existing parquet, merge_parquet (concat → drop_duplicates by PK).
  6. If first sync, csv_to_parquet directly.
"""

from __future__ import annotations

import logging
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from connectors.keboola.exact_decimals import (
    decimal_layout_mismatch,
)
from connectors.keboola.parquet_io import (
    apply_schema_to_table,
    convert_date_columns_to_date32,
    csv_to_parquet,
    mark_timestamp_checked,
    normalise_decimal_values,
    timestamp_reload_columns,
    warn_invalid_decimals,
    _convert_column,
)
from src.parquet_publish import atomic_publish

logger = logging.getLogger(__name__)

DEFAULT_WINDOW_DAYS = 7


def compute_changed_since(
    *,
    last_sync: Optional[datetime],
    window_days: Optional[int],
    max_history_days: Optional[int],
    now: datetime,
) -> Optional[str]:
    """Compute the `changedSince` ISO timestamp to pass to Keboola Storage API.

    Args:
        last_sync: When this table was last successfully synced. None on first sync.
        window_days: Backtrack window applied to last_sync. None → DEFAULT_WINDOW_DAYS (7).
        max_history_days: Cap on first-sync history depth. None → unbounded (returns None).
        now: Current time, injected for testability.

    Returns:
        ISO 8601 timestamp string, or None when the first sync should download all rows.
    """
    if window_days is not None and window_days < 0:
        raise ValueError(f"window_days must be >= 0, got {window_days}")

    if last_sync is not None:
        win = window_days if window_days is not None else DEFAULT_WINDOW_DAYS
        return (last_sync - timedelta(days=win)).isoformat()

    if max_history_days is not None:
        return (now - timedelta(days=max_history_days)).isoformat()

    return None


def merge_parquet(
    *,
    existing_parquet: Path,
    new_csv: Path,
    primary_key: List[str],
    dtypes: Dict[str, str],
    date_columns: List[str],
    pyarrow_schema: Optional[pa.Schema],
) -> Dict[str, int]:
    """Merge a CSV delta into an existing parquet by primary key.

    Read existing parquet → load delta CSV with explicit dtypes → concat →
    drop_duplicates(subset=primary_key, keep='last') → write to a sibling
    `.tmp` → atomic rename. The .tmp lives in the same directory as the
    target so the rename is atomic on the same filesystem.

    No primary key = pure append (matches legacy behavior; logs a warning
    so operators notice the missing PK on a sync that needed dedup).

    Reuses the typed-schema helpers from `parquet_io.py` so the merged
    parquet has the same column types as a fresh `csv_to_parquet` write.

    NOTE on memory: this loads both existing parquet and delta CSV into
    pandas RAM. For tables in the multi-million-row range this may OOM.
    Switch to partitioned strategy for those tables (per-partition merge
    keeps memory bounded) — see `connectors.keboola.partitioned`.
    """
    existing_parquet = Path(existing_parquet)
    new_csv = Path(new_csv)

    existing_df = pq.read_table(existing_parquet).to_pandas()
    # Memory-pressure heuristic. pandas concat + drop_duplicates loads
    # both sides into RAM; large slowly-changing tables can OOM the
    # extractor subprocess. Surface a WARNING at the merge call site —
    # operators see the signal at the point the work is happening
    # instead of post-mortem after a kill. 5M rows is roughly 0.5-2 GB
    # depending on column count + dtype mix; for tables that consistently
    # cross this, switch to sync_strategy='partitioned' (per-partition
    # merge keeps memory bounded).
    if len(existing_df) > 5_000_000:
        logger.warning(
            "merge: %s has %d existing rows — pandas merge loads the full "
            "parquet + delta into RAM and may OOM. Consider switching this "
            "table to sync_strategy='partitioned' (per-partition merge "
            "keeps memory bounded). See CHANGELOG ### Internal for the "
            "OOM caveat.",
            existing_parquet.name,
            len(existing_df),
        )

    delta_df = pd.read_csv(new_csv, dtype=str)
    if dtypes:
        for col, dtype in dtypes.items():
            if col in delta_df.columns and "datetime" not in dtype:
                try:
                    delta_df[col] = _convert_column(delta_df[col], dtype, col_name=col)
                except Exception as e:
                    # Devin Review finding 0004: a primary_key column whose
                    # dtype conversion fails leaves delta_df[col] as object
                    # (string) while existing_df has it typed (e.g. int64).
                    # `pd.concat` then produces an object column for that PK,
                    # and `drop_duplicates` compares int `1` against string
                    # `'1'` as unequal — silent dedup failure. Fail loudly
                    # for PK columns instead of warn-and-continue, since PK
                    # integrity is load-bearing for the merge contract.
                    if primary_key and col in primary_key:
                        raise RuntimeError(
                            f"merge: PK column {col!r} dtype conversion failed "
                            f"({e}); refusing to silently dedup with mixed "
                            f"int/string types. Fix the upstream Keboola "
                            f"data quality issue or change sync_strategy "
                            f"to full_refresh."
                        ) from e
                    logger.warning("merge: failed to apply dtype %s to %r: %s", dtype, col, e)

    decimal_targets = {
        f.name: f.type for f in (pyarrow_schema or []) if pa.types.is_decimal(f.type) and f.name in delta_df.columns
    }
    if decimal_targets:
        delta_df = _reread_decimal_columns(new_csv, delta_df, list(decimal_targets))
        for col, target in decimal_targets.items():
            delta_values, delta_invalid = normalise_decimal_values(delta_df[col].tolist(), target)
            if delta_invalid and primary_key and col in primary_key:
                raise RuntimeError(
                    f"merge: PK column {col!r} holds {len(delta_invalid)} value(s) that cannot be stored "
                    f"as {target}; refusing to dedup on it. Fix the upstream Keboola data quality issue "
                    f"or change sync_strategy to full_refresh."
                )
            if delta_invalid:
                warn_invalid_decimals(col, target, delta_invalid)
            delta_df[col] = pd.Series(delta_values, index=delta_df.index, dtype=object)
            if col in existing_df.columns:
                existing_values, _ = normalise_decimal_values(existing_df[col].tolist(), target)
                existing_df[col] = pd.Series(existing_values, index=existing_df.index, dtype=object)

    combined = pd.concat([existing_df, delta_df], ignore_index=True)

    if primary_key:
        # Defensive coercion: if the concat produced an object-dtype PK column
        # (existing typed + delta string), drop_duplicates would compare
        # heterogeneous values via Python equality which doesn't bridge
        # int↔string. Coerce both sides to string for the dedup comparison
        # so the result is deterministic; the post-dedup pa.Table.from_pandas
        # + apply_schema_to_table cast restores the canonical type.
        for pk in primary_key:
            if pk in combined.columns and combined[pk].dtype == object and pk not in decimal_targets:
                combined[pk] = combined[pk].astype(str)
        combined = combined.drop_duplicates(subset=primary_key, keep="last")
        logger.info(
            "merge: %s, %d existing + %d delta rows → %d after dedup on %s",
            existing_parquet.name,
            len(existing_df),
            len(delta_df),
            len(combined),
            primary_key,
        )
    else:
        logger.warning(
            "merge: %s has no primary_key configured — appending without dedup. "
            "Duplicates between existing and delta will accumulate.",
            existing_parquet.name,
        )

    table = pa.Table.from_pandas(combined, preserve_index=False)
    if date_columns:
        table = convert_date_columns_to_date32(table, date_columns)
    if pyarrow_schema is not None:
        table = apply_schema_to_table(table, pyarrow_schema)

    # Published atomically (#1359) via `atomic_publish` — per-process temp,
    # chmod 0644, os.replace. The previous shared (non-per-process) temp name
    # raced two writers (#1274) and skipped the chmod a restrictive umask
    # needs (#203); see that module's docstring for the full mechanism.
    with atomic_publish(existing_parquet) as tmp_path:
        pq.write_table(table, tmp_path, compression="snappy")

    return {"rows": len(combined), "delta_rows": len(delta_df)}


def _reread_decimal_columns(new_csv: Path, delta_df: pd.DataFrame, columns: List[str]) -> pd.DataFrame:
    raw = pd.read_csv(new_csv, dtype=str, usecols=columns, keep_default_na=False, na_values=[""])
    for col in columns:
        delta_df[col] = raw[col]
    return delta_df


def _require_storable_decimal_keys(csv_path: Path, schema: Optional[pa.Schema], primary_key: List[str]) -> None:
    if schema is None or not primary_key:
        return
    header = set(pd.read_csv(csv_path, dtype=str, nrows=0).columns)
    targets = {
        f.name: f.type for f in schema if pa.types.is_decimal(f.type) and f.name in primary_key and f.name in header
    }
    if not targets:
        return
    raw = pd.read_csv(csv_path, dtype=str, usecols=list(targets), keep_default_na=False, na_values=[""])
    for col, target in targets.items():
        _, invalid = normalise_decimal_values(raw[col].tolist(), target)
        if invalid:
            raise RuntimeError(
                f"incremental: PK column {col!r} holds {len(invalid)} value(s) that cannot be stored as {target}; "
                f"refusing to publish. Fix the upstream Keboola data quality issue or change sync_strategy "
                f"to full_refresh."
            )


def _publish_empty(parquet_path: Path, schema: pa.Schema, table_id: str) -> int:
    empty = schema.empty_table().replace_schema_metadata({b"table_id": table_id.encode()})
    with atomic_publish(parquet_path) as tmp_path:
        pq.write_table(empty, tmp_path, compression="snappy")
        if pq.read_metadata(tmp_path).num_rows != 0:
            raise RuntimeError(f"incremental: empty rebuild of {table_id} did not produce an empty parquet")
    return 0


def _timestamp_marker(parquet_path: Path) -> Path:
    return parquet_path.parent / f"{parquet_path.stem}.timestamp_checked"


def extract_incremental(*args, **kwargs):
    result = _extract_incremental(*args, **kwargs)
    mark_timestamp_checked(_timestamp_marker(kwargs["parquet_path"]))
    return result


def _extract_incremental(
    *,
    table_config: Dict[str, Any],
    parquet_path: Path,
    last_sync: Optional[datetime],
    keboola_url: str,
    keboola_token: str,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Extract one Keboola table incrementally.

    `table_config` keys consumed: id, name, bucket, source_table,
    primary_key, incremental_window_days, max_history_days.

    Returns:
        {
            "rows": total rows in the parquet after merge,
            "delta_rows": rows in the delta export (may be 0),
            "changed_since_used": ISO string passed to Storage API
                (None on first sync without max_history_days),
        }
    """
    from connectors.keboola.client import KeboolaClient

    parquet_path = Path(parquet_path)
    parquet_path.parent.mkdir(parents=True, exist_ok=True)

    # Build the Keboola Storage API table_id from bucket + source_table (the
    # canonical KBC reference, e.g. `in.c-finance.circle`). Fall back to the
    # registry's `id` only when bucket is empty — the registry id is the
    # slugified agnes view name (e.g. `circle_inc`), NOT a valid KBC ref.
    from connectors.keboola.storage_api import normalize_source_table

    bucket = table_config.get("bucket", "")
    # Strip a legacy bucket prefix (pre-fix Data-sources wizard rows stored the
    # full KBC id in source_table) so the composition below can't double it.
    source_table = normalize_source_table(bucket, table_config.get("source_table") or table_config.get("name"))
    if bucket and source_table:
        table_id = f"{bucket}.{source_table}"
    else:
        table_id = table_config.get("id") or table_config.get("name")
    primary_key = table_config.get("primary_key") or []
    if isinstance(primary_key, str):
        primary_key = [primary_key]

    now = now or datetime.now(timezone.utc)
    changed_since = compute_changed_since(
        last_sync=last_sync,
        window_days=table_config.get("incremental_window_days"),
        max_history_days=table_config.get("max_history_days"),
        now=now,
    )

    client = KeboolaClient(token=keboola_token, url=keboola_url)

    try:
        pyarrow_schema = client.get_pyarrow_schema(table_id)
    except Exception as e:
        logger.warning("Schema unavailable for %s: %s", table_id, e)
        pyarrow_schema = None

    try:
        dtypes = client.get_pandas_dtypes(table_id, pyarrow_schema=pyarrow_schema) if pyarrow_schema else {}
    except Exception:
        dtypes = {}

    try:
        date_columns = client.get_date_columns(table_id) if pyarrow_schema else []
    except Exception:
        date_columns = []

    rebuild_columns: List[str] = []
    if parquet_path.exists():
        stored_schema = pq.read_schema(parquet_path)
        if pyarrow_schema is None:
            raise RuntimeError(
                f"incremental: {table_id} has stored data but its Storage schema is unavailable; "
                f"refusing to merge or republish without it"
            )
        rebuild_columns = decimal_layout_mismatch(stored_schema, pyarrow_schema)
        rebuild_columns += timestamp_reload_columns(_timestamp_marker(parquet_path), [parquet_path], pyarrow_schema)

    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tmp:
        csv_path = Path(tmp.name)

    try:
        if rebuild_columns:
            logger.info(
                "incremental: %s changes storage layout for column(s) %s; downloading the whole table",
                table_id,
                rebuild_columns,
            )
            export_info = client.export_table(table_id, csv_path, changed_since=None)
            full_rows = export_info.get("exported_rows", 0)
            if full_rows == 0:
                assert pyarrow_schema is not None
                rebuilt_rows = _publish_empty(parquet_path, pyarrow_schema, table_id)
            else:
                _require_storable_decimal_keys(csv_path, pyarrow_schema, primary_key)
                rebuilt_rows = csv_to_parquet(
                    csv_path=csv_path,
                    parquet_path=parquet_path,
                    dtypes=dtypes,
                    date_columns=date_columns,
                    pyarrow_schema=pyarrow_schema,
                    table_id=table_id,
                )["rows"]
            return {
                "rows": rebuilt_rows,
                "delta_rows": full_rows,
                "changed_since_used": None,
            }

        export_info = client.export_table(
            table_id,
            csv_path,
            changed_since=changed_since,
        )
        delta_rows = export_info.get("exported_rows", 0)

        if delta_rows == 0:
            existing_rows = 0
            if parquet_path.exists():
                existing_rows = pq.read_metadata(parquet_path).num_rows
            logger.info("incremental: %s — no changes since %s", table_id, changed_since)
            return {
                "rows": existing_rows,
                "delta_rows": 0,
                "changed_since_used": changed_since,
            }

        if parquet_path.exists():
            merge_info = merge_parquet(
                existing_parquet=parquet_path,
                new_csv=csv_path,
                primary_key=primary_key,
                dtypes=dtypes,
                date_columns=date_columns,
                pyarrow_schema=pyarrow_schema,
            )
            return {
                "rows": merge_info["rows"],
                "delta_rows": delta_rows,
                "changed_since_used": changed_since,
            }
        else:
            _require_storable_decimal_keys(csv_path, pyarrow_schema, primary_key)
            csv_to_parquet(
                csv_path=csv_path,
                parquet_path=parquet_path,
                dtypes=dtypes,
                date_columns=date_columns,
                pyarrow_schema=pyarrow_schema,
                table_id=table_id,
            )
            rows = pq.read_metadata(parquet_path).num_rows
            return {
                "rows": rows,
                "delta_rows": delta_rows,
                "changed_since_used": changed_since,
            }
    finally:
        if csv_path.exists():
            csv_path.unlink()
