"""Skip a scheduled Keboola extraction when Storage says the table has not
changed since the parquet on disk was written.

The cadence sync used to re-download every due ``query_mode='local'`` table
on every tick, whatever had happened upstream. An operator who wanted fresh
data therefore had to guess when their Keboola flow finishes and place the
``sync_schedule`` after it — and pay for a full download whether or not the
flow had run. Storage already knows when a table last received data
(``lastImportDate``) and when anything about it last changed
(``lastChangeDate``), so a sweep can ask first and download only what moved.
That makes a short schedule (``every 5m``) cost one Storage listing per
bucket per tick instead of one export per table.

What the decision compares:

* **Upstream:** the newer of ``lastImportDate`` / ``lastChangeDate`` from the
  per-bucket ``GET /v2/storage/buckets/{id}/tables`` listing — one call per
  bucket, never one per table. ``lastChangeDate`` moves on metadata edits
  too, which costs a harmless extra extraction; a row deletion or a schema
  change that does not count as an import must never be missed, so the
  wider signal wins.
* **On disk:** ``_meta.extracted_at`` of the table's row in
  ``extracts/keboola/extract.duckdb``. NOT ``sync_state.last_sync`` — the
  orchestrator re-stamps that on every rebuild for every table still in
  ``_meta``, so it says when the views were last rebuilt, not when this
  table's data was last pulled; comparing against it would skip a table
  whose import landed between two rebuilds. ``extracted_at`` is the
  extractor's ``now`` taken at the START of its run, so an import that lands
  while an extraction is in flight sorts as newer and is re-pulled next tick.

Every uncertainty resolves towards extracting: no ``_meta`` row, no
``extracted_at``, no bucket in the registry row, an alias table (its own
dates do not describe its source), a listing that failed or omitted the
table, a table whose last sync errored, or an unparsable timestamp all keep
the row in the pass. The only way to be skipped is positive evidence that
nothing upstream is newer than what is on disk.

The pure decision (:func:`select_unchanged`) is separate from the two I/O
helpers (:func:`read_extracted_at`, :func:`fetch_upstream_change_times`) so
the rule can be unit-tested without a Storage stack or an extract file.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SKIP_REASON_UNCHANGED = "unchanged_upstream"


@dataclass(frozen=True)
class UpstreamChangeTimes:
    """What the Storage listing says about one table."""

    last_import: datetime | None
    last_change: datetime | None
    is_alias: bool = False

    @property
    def newest(self) -> datetime | None:
        """The later of the two stamps; ``None`` when neither is known."""
        stamps = [s for s in (self.last_import, self.last_change) if s is not None]
        return max(stamps) if stamps else None


def parse_storage_timestamp(value: Any) -> datetime | None:
    """Parse a Storage API timestamp (``2026-09-23T10:00:00+0200``) into an
    aware UTC datetime; ``None`` for a missing or unparsable value."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _as_utc(value: Any) -> datetime | None:
    """Coerce a DuckDB ``TIMESTAMP`` (naive, stored as UTC) to aware UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return parse_storage_timestamp(str(value))


def keboola_table_id(row: dict) -> str | None:
    """The Storage table id (``<bucket>.<table>``) a registry row points at,
    or ``None`` for a row with no bucket (nothing to look up)."""
    from connectors.keboola.storage_api import normalize_source_table

    bucket = row.get("bucket") or ""
    if not bucket:
        return None
    source_table = normalize_source_table(bucket, row.get("source_table") or row.get("name") or "")
    if not source_table:
        return None
    return f"{bucket}.{source_table}"


def read_extracted_at(extract_db_path: Path) -> dict[str, datetime]:
    """``table_name -> extracted_at`` for every ``local`` ``_meta`` row of an
    existing extract; ``{}`` when the file is missing or unreadable (then
    nothing can be proven unchanged and nothing is skipped)."""
    if not extract_db_path.exists():
        return {}
    try:
        from src.duckdb_conn import _open_duckdb

        # Through the shared opener (UTC session timezone), never a bare
        # `duckdb.connect` — `extracted_at` is a naive TIMESTAMP and a
        # host-zone session would read it shifted.
        conn = _open_duckdb(str(extract_db_path), read_only=True)
        try:
            rows = conn.execute(
                "SELECT table_name, extracted_at FROM _meta WHERE query_mode = 'local' AND extracted_at IS NOT NULL"
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 — fail open: extract as before
        logger.warning(
            "keboola change detection: cannot read %s (%s) — extracting every due table", extract_db_path, exc
        )
        return {}
    out: dict[str, datetime] = {}
    for name, extracted_at in rows:
        stamp = _as_utc(extracted_at)
        if name and stamp is not None:
            out[str(name)] = stamp
    return out


def fetch_upstream_change_times(
    list_tables: Callable[[str], Iterable[dict]],
    bucket_ids: Iterable[str],
) -> dict[str, UpstreamChangeTimes]:
    """``table_id -> UpstreamChangeTimes`` from one Storage listing per
    bucket. A bucket whose listing fails is logged once and simply absent,
    so every row in it stays in the pass."""
    out: dict[str, UpstreamChangeTimes] = {}
    for bucket_id in sorted(set(bucket_ids)):
        try:
            listing = list(list_tables(bucket_id))
        except Exception as exc:  # noqa: BLE001 — fail open per bucket
            logger.warning(
                "keboola change detection: listing bucket %s failed (%s) — extracting its due tables", bucket_id, exc
            )
            continue
        for table in listing:
            table_id = table.get("id")
            if not table_id:
                continue
            out[str(table_id)] = UpstreamChangeTimes(
                last_import=parse_storage_timestamp(table.get("lastImportDate")),
                last_change=parse_storage_timestamp(table.get("lastChangeDate")),
                is_alias=bool(table.get("isAlias")),
            )
    return out


def has_relative_where_filter(row: dict) -> bool:
    """Does the row's ``where_filters`` use a date placeholder
    (``{{last_3_months}}``, ``{{today}}`` …)? Such a filter selects a moving
    window, so the extracted result changes as the calendar advances even
    when Storage has not received a byte — the row must be re-extracted on
    its schedule regardless of upstream stamps."""
    filters = row.get("where_filters")
    if not filters:
        return False
    text = filters if isinstance(filters, str) else str(filters)
    return "{{" in text


def local_data_present(extract_dir: Path, table_name: str) -> bool:
    """Is the table's data still on disk — ``data/<name>.parquet`` (single
    file) or ``data/<name>/`` (partitioned)? A ``_meta`` row can outlive its
    parquet (a disk clean-up, a half-restored volume), and skipping such a
    table would preserve a view over nothing."""
    data_dir = extract_dir / "data"
    return (data_dir / f"{table_name}.parquet").is_file() or (data_dir / table_name).is_dir()


def select_unchanged(
    rows: list[dict],
    upstream: dict[str, UpstreamChangeTimes],
    extracted_at: dict[str, datetime],
    failed_names: set[str] | frozenset[str] = frozenset(),
    data_present: Callable[[str], bool] | None = None,
) -> list[dict]:
    """The subset of ``rows`` that may be skipped, each as a skip record
    ``{"table", "reason", "table_id", "upstream_changed_at", "extracted_at"}``.

    A row is skipped only when its Storage table is known, is not an alias,
    carries at least one timestamp, has an ``extracted_at`` on disk, its data
    is still present (``data_present(name)``, when given), its
    ``where_filters`` select no moving date window, and that ``extracted_at``
    is not older than the newest upstream stamp. A row named in
    ``failed_names`` (last sync errored) is never skipped: the parquet on
    disk may be stale or absent regardless of what Storage says.
    """
    skipped: list[dict] = []
    for row in rows:
        name = row.get("name")
        if not name or name in failed_names or has_relative_where_filter(row):
            continue
        on_disk = extracted_at.get(name)
        if on_disk is None:
            continue
        if data_present is not None and not data_present(name):
            continue
        table_id = keboola_table_id(row)
        if table_id is None:
            continue
        times = upstream.get(table_id)
        if times is None or times.is_alias:
            continue
        newest = times.newest
        if newest is None or newest > on_disk:
            continue
        skipped.append(
            {
                "table": name,
                "reason": SKIP_REASON_UNCHANGED,
                "table_id": table_id,
                "upstream_changed_at": newest.isoformat(),
                "extracted_at": on_disk.isoformat(),
            }
        )
    return skipped
