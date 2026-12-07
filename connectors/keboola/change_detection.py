"""Skip a scheduled Keboola extraction when Storage says the table has not
changed since the parquet on disk was written.

The cadence sync used to re-download every due ``query_mode='local'`` table
on every tick, whatever had happened upstream. An operator who wanted fresh
data therefore had to guess when their Keboola flow finishes and place the
``sync_schedule`` after it — and pay for a full download whether or not the
flow had run. Storage already knows when a table last received data
(``lastImportDate``) and when anything about it last changed
(``lastChangeDate``), so a sweep can ask first and download only what moved.

This check is a PER-TABLE opt-in, not a blanket behavior: it only applies to
a row whose ``sync_schedule`` is the ``on_change`` refresh mode (see
:func:`src.scheduler.classify_schedule`). Any other schedule — empty,
``daily HH:MM``, ``every Nm``/``Nh``, ``cron ...`` — downloads unconditionally
whenever due, exactly as before this module existed; ``daily 03:00``
continues to mean "download at 03:00". With ``on_change`` a short check
cadence costs one Storage listing per bucket per tick instead of one export
per table.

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

* **Extraction inputs:** the registry row shapes what gets extracted —
  ``where_filters``, strategy, source coordinates, primary key, the
  incremental/partition knobs — and an admin can change any of them without
  Storage moving at all. ``table_registry`` has no ``updated_at`` (``PUT``
  keeps ``registered_at``), so each successful extraction records a
  fingerprint of those fields (``extracts/keboola/change_detection.json``,
  :func:`write_extraction_fingerprints`) and a row is skipped only while
  its current fingerprint still matches the recorded one. No record — the
  first sweep after an upgrade, or a table never extracted since — means
  extract.
* **Precision and skew:** Storage reports whole seconds and its clock is
  not this host's. An import that landed 300 ms after the extraction
  snapshot can carry a stamp *equal to or earlier than* ``extracted_at``.
  So the comparison is not ``newest <= extracted_at`` but ``newest <=
  extracted_at - SKIP_SAFETY_MARGIN``: an import within the last minute
  before an extraction started costs one redundant re-extraction, never a
  missed one.

Every uncertainty resolves towards extracting: no ``_meta`` row, no
``extracted_at``, no bucket in the registry row, a filtered alias or an alias
with no import date (an unfiltered alias, such as every table of a linked
bucket, carries its source table's import date), a listing that failed or
omitted the table, a table whose last sync errored, no or a mismatched fingerprint, or
an unparsable timestamp all keep the row in the pass. The only way to be
skipped is positive evidence that nothing upstream is newer than what is on
disk and that what is on disk was produced by the row's current settings.

The pure decision (:func:`select_unchanged`) is separate from the two I/O
helpers (:func:`read_extracted_at`, :func:`fetch_upstream_change_times`) so
the rule can be unit-tested without a Storage stack or an extract file.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SKIP_REASON_UNCHANGED = "unchanged_upstream"

# An upstream stamp must be at least this much OLDER than `extracted_at` to
# count as "seen by that extraction". Storage reports whole seconds, and its
# clock is not this host's; a minute covers both with room to spare, and the
# cost of being wrong in this direction is one redundant download.
SKIP_SAFETY_MARGIN = timedelta(seconds=60)

# The registry fields that shape WHAT an extraction produces. A change to any
# of them must invalidate the parquet on disk even though Storage has not
# moved; nothing else on the row (description, schedule, docs, RBAC) does.
FINGERPRINT_FIELDS: tuple[str, ...] = (
    "bucket",
    "source_table",
    "source_query",
    "query_mode",
    "sync_strategy",
    "primary_key",
    "connection_id",
    "where_filters",
    "incremental_window_days",
    "max_history_days",
    "incremental_column",
    "partition_by",
    "partition_col",
    "partition_granularity",
    "initial_load_chunk_days",
)

NUMERIC_TYPES_REVISION = 2
TIMESTAMP_TYPES_REVISION = 1

FINGERPRINT_FILE = "change_detection.json"


@dataclass(frozen=True)
class UpstreamChangeTimes:
    """What the Storage listing says about one table."""

    last_import: datetime | None
    last_change: datetime | None
    opaque_alias: bool = False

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
    listed_buckets: set[str] | None = None,
) -> dict[str, UpstreamChangeTimes]:
    """``table_id -> UpstreamChangeTimes`` from one Storage listing per
    bucket. The first failed listing ends the loop — an unreachable stack
    would otherwise cost one HTTP timeout per bucket before the fail-open
    extraction even starts — and every bucket not listed is simply absent,
    so all its rows stay in the pass.

    ``listed_buckets``, when given, receives the id of every bucket whose
    listing SUCCEEDED (an empty bucket included). The result alone cannot
    tell an empty bucket from a failed one, and a caller stamping "checked
    at" must stamp only tables Storage actually answered for."""
    out: dict[str, UpstreamChangeTimes] = {}
    pending = sorted(set(bucket_ids))
    for i, bucket_id in enumerate(pending):
        try:
            listing = list(list_tables(bucket_id))
        except Exception as exc:  # noqa: BLE001 — fail open for this and every remaining bucket
            logger.warning(
                "keboola change detection: listing bucket %s failed (%s) — extracting the due tables of %d bucket(s)",
                bucket_id,
                exc,
                len(pending) - i,
            )
            break
        if listed_buckets is not None:
            listed_buckets.add(bucket_id)
        for table in listing:
            table_id = table.get("id")
            if not table_id:
                continue
            out[str(table_id)] = UpstreamChangeTimes(
                last_import=parse_storage_timestamp(table.get("lastImportDate")),
                last_change=parse_storage_timestamp(table.get("lastChangeDate")),
                opaque_alias=_is_opaque_alias(table),
            )
    return out


def _is_opaque_alias(table: dict) -> bool:
    if not table.get("isAlias"):
        return False
    return bool(table.get("aliasFilter")) or not table.get("lastImportDate")


def has_relative_where_filter(row: dict) -> bool:
    """Does the row's ``where_filters`` use a date placeholder
    (``{{last_3_months}}``, ``{{today}}`` …)? Such a filter selects a moving
    window, so the extracted result changes as the calendar advances even
    when Storage has not received a byte — the row must be re-extracted on
    its schedule regardless of upstream stamps.

    A materialized row carries its filter spec as JSON in ``source_query``
    (``connectors.keboola.extractor.materialize_query`` resolves the same
    placeholders there at export time), so that field is scanned too."""
    for value in (row.get("where_filters"), row.get("source_query")):
        if not value:
            continue
        text = value if isinstance(value, str) else str(value)
        if "{{" in text:
            return True
    return False


def local_data_present(extract_dir: Path, table_name: str) -> bool:
    """Is the table's data still on disk — ``data/<name>.parquet`` (single
    file) or at least one ``data/<name>/*.parquet`` (partitioned; the view
    reads that glob, so a directory emptied by a clean-up is not data)? A
    ``_meta`` row can outlive its parquet (a disk clean-up, a half-restored
    volume), and skipping such a table would preserve a view over nothing."""
    data_dir = extract_dir / "data"
    if (data_dir / f"{table_name}.parquet").is_file():
        return True
    partition_dir = data_dir / table_name
    return partition_dir.is_dir() and any(partition_dir.glob("*.parquet"))


def extraction_fingerprint(row: dict, connection_identity: str | None = None) -> str:
    """Hash of the row's extraction-shaping fields (:data:`FINGERPRINT_FIELDS`)
    plus, when given, the identity of the connection the data came THROUGH.
    Stable across dict ordering and value types; ``None`` and a missing key
    hash the same, so an upgrade that adds a column does not invalidate
    every table.

    ``connection_identity`` matters because the row only names a connection
    (``connection_id``, or the instance default when null); the stack URL and
    project behind that name can be repointed without the row changing, and
    the parquet on disk would then be another project's data. See
    :func:`resolve_connection_identity`.
    """
    payload: dict[str, Any] = {k: row.get(k) for k in FINGERPRINT_FIELDS if row.get(k) is not None}
    if connection_identity:
        payload["__connection__"] = connection_identity
    payload["__numeric_types__"] = NUMERIC_TYPES_REVISION
    payload["__timestamp_types__"] = TIMESTAMP_TYPES_REVISION
    text = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def resolve_connection_identity(verify_token: Callable[[], dict], stack_url: str) -> str | None:
    """A non-secret identity for the credential a group of rows is extracted
    with: the normalised stack URL plus the project the token belongs to
    (``GET /tokens/verify`` → ``owner.id``). ``None`` when the project cannot
    be established — the caller must then neither skip nor record, since a
    fingerprint that does not pin the project proves nothing about whose
    data is on disk. Never raises."""
    try:
        info = verify_token() or {}
        owner_id = (info.get("owner") or {}).get("id")
    except Exception as exc:  # noqa: BLE001 — fail open: no identity, no skip
        logger.warning("keboola change detection: token verify failed (%s) — extracting every due table", exc)
        return None
    if owner_id is None:
        return None
    return f"{(stack_url or '').strip().rstrip('/').lower()}|project:{owner_id}"


#: Sidecar schema version. v1 was ``{"tables": {name: "<fp>"}}`` (bare
#: fingerprint strings). v2 upgrades each entry to a small record
#: (``fp``, ``checked_at``, ``upstream_changed_at``, ``last_outcome``) so the
#: admin UI can show per-table freshness without a second file. Reading stays
#: backward compatible with a v1 file — a bare string entry is normalised to
#: a record with everything but ``fp`` set to ``None``. ``extracted_at`` is
#: recorded only for rows whose export time lives nowhere else — a
#: materialized row, stamped with the export's START (a local row's is
#: ``_meta.extracted_at``); the change check compares upstream stamps against
#: the start, never the finish, so an import landing mid-export is caught by
#: the next sweep.
SIDECAR_VERSION = 2

_EMPTY_STATUS_FIELDS = {"checked_at": None, "upstream_changed_at": None, "last_outcome": None, "extracted_at": None}


def _normalize_table_entry(value: object) -> dict:
    """Coerce one raw ``tables[name]`` JSON value (v1 bare string or v2
    record) into the full v2 shape. Anything else (wrong type) is dropped by
    the caller before this is reached."""
    if isinstance(value, str):
        return {"fp": value, **_EMPTY_STATUS_FIELDS}
    if isinstance(value, dict):
        return {
            "fp": value.get("fp") if isinstance(value.get("fp"), str) else None,
            "checked_at": value.get("checked_at") if isinstance(value.get("checked_at"), str) else None,
            "upstream_changed_at": value.get("upstream_changed_at")
            if isinstance(value.get("upstream_changed_at"), str)
            else None,
            "last_outcome": value.get("last_outcome") if isinstance(value.get("last_outcome"), str) else None,
            "extracted_at": value.get("extracted_at") if isinstance(value.get("extracted_at"), str) else None,
        }
    return dict(_EMPTY_STATUS_FIELDS, fp=None)


def read_table_status(extract_dir: Path) -> dict[str, dict]:
    """``table_name -> {"fp", "checked_at", "upstream_changed_at",
    "last_outcome"}`` recorded by earlier extractions and change checks;
    ``{}`` when the file is missing or unreadable. Normalises a v1 file (bare
    fingerprint strings) into the same shape with every status field
    ``None``, so a caller never needs to branch on sidecar version."""
    path = extract_dir / FINGERPRINT_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception as exc:  # noqa: BLE001 — fail open
        logger.warning("keboola change detection: cannot read %s (%s) — extracting every due table", path, exc)
        return {}
    tables = raw.get("tables") if isinstance(raw, dict) else None
    if not isinstance(tables, dict):
        return {}
    out: dict[str, dict] = {}
    for name, value in tables.items():
        entry = _normalize_table_entry(value)
        if entry["fp"] is not None:
            out[str(name)] = entry
    return out


def read_extraction_fingerprints(extract_dir: Path) -> dict[str, str]:
    """``table_name -> fingerprint`` recorded by earlier extractions; ``{}``
    when the file is missing or unreadable (nothing can then be proven to
    match, so nothing is skipped). Reads either sidecar version — see
    :func:`read_table_status` for the full per-table record."""
    return {name: entry["fp"] for name, entry in read_table_status(extract_dir).items()}


def _write_sidecar(extract_dir: Path, tables: dict[str, dict]) -> None:
    """Atomic write of the v2 sidecar. Caller holds the lock."""
    path = extract_dir / FINGERPRINT_FILE
    fd, tmp = tempfile.mkstemp(prefix=".change_detection.", suffix=".json.tmp", dir=str(extract_dir))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"version": SIDECAR_VERSION, "tables": tables}, fh, sort_keys=True, indent=1)
    os.replace(tmp, path)


def prune_extraction_fingerprints(extract_dir: Path, live_names: set[str] | frozenset[str]) -> None:
    """Remove every recorded entry whose table is not in ``live_names`` (the
    registry's current Keboola ``local`` rows). A record for an unregistered
    or renamed table can never match again, so without this the derived-state
    file only ever grows. Same lock and atomic replace as
    :func:`write_extraction_fingerprints`; a no-op when nothing is stale.
    Never raises."""
    path = extract_dir / FINGERPRINT_FILE
    if not path.exists():
        return
    try:
        import fcntl

        with open(extract_dir / "change_detection.lock", "a+", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            try:
                current = read_table_status(extract_dir)
                kept = {name: entry for name, entry in current.items() if name in live_names}
                if len(kept) == len(current):
                    return
                _write_sidecar(extract_dir, kept)
                logger.info(
                    "keboola change detection: pruned %d record(s) for tables no longer registered as local",
                    len(current) - len(kept),
                )
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
    except Exception as exc:  # noqa: BLE001 — fail open: a stale record only costs disk
        logger.warning("keboola change detection: cannot prune %s (%s)", path, exc)


def write_extraction_fingerprints(
    extract_dir: Path,
    rows: Iterable[dict],
    connection_identity: str | None = None,
    extracted_at: datetime | None = None,
) -> None:
    """Record the current fingerprint of every row in ``rows`` — the tables
    an extraction just produced through the connection ``connection_identity``
    names — merging into what earlier runs recorded. Sets ``fp`` and
    ``last_outcome="extracted"``, preserving any ``checked_at`` /
    ``upstream_changed_at`` an earlier change check already recorded for the
    table. ``extracted_at`` (the export's START time) is recorded when given —
    the materialized pass, whose rows have no ``_meta`` row — and otherwise
    left as it was. The read-merge-write runs under an advisory ``flock``
    (``change_detection.lock``) so two processes recording at once (a cadence
    sweep and a registration-time rebuild) cannot drop each other's entries,
    and the file itself is replaced atomically so a crash mid-write leaves
    the previous file, never a truncated one. Never raises: a failure here
    only means the next sweep re-extracts these tables."""
    rows = list(rows)
    if not rows:
        return
    path = extract_dir / FINGERPRINT_FILE
    try:
        import fcntl

        extract_dir.mkdir(parents=True, exist_ok=True)
        with open(extract_dir / "change_detection.lock", "a+", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            try:
                merged = read_table_status(extract_dir)
                for row in rows:
                    name = row.get("name")
                    if name:
                        existing = merged.get(str(name), dict(_EMPTY_STATUS_FIELDS, fp=None))
                        merged[str(name)] = {
                            "fp": extraction_fingerprint(row, connection_identity),
                            "checked_at": existing.get("checked_at"),
                            "upstream_changed_at": existing.get("upstream_changed_at"),
                            "last_outcome": "extracted",
                            "extracted_at": extracted_at.isoformat()
                            if extracted_at is not None
                            else existing.get("extracted_at"),
                        }
                _write_sidecar(extract_dir, merged)
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
    except Exception as exc:  # noqa: BLE001 — fail open
        logger.warning("keboola change detection: cannot write %s (%s) — next sweep re-extracts", path, exc)


def record_change_checks(extract_dir: Path, checks: dict[str, dict]) -> None:
    """Stamp the sidecar with what an ``on_change`` Storage lookup just found
    for each named table, without touching ``fp``.

    ``checks[name]`` is ``{"checked_at": <ISO UTC>, "upstream_changed_at":
    <ISO UTC>|None, "outcome": "skipped"|None}``: ``outcome="skipped"`` sets
    ``last_outcome="skipped"``; ``outcome=None`` (the row goes on to be
    extracted, or extraction fails) leaves ``last_outcome`` as it was — the
    extraction itself stamps ``"extracted"`` via
    :func:`write_extraction_fingerprints`, and a table that failed to extract
    should keep whatever it last had, not be overwritten with a guess.
    A table with no existing record (never extracted) is skipped: a check
    stamp with no ``fp`` describes nothing that has ever landed on disk.
    Never raises."""
    if not checks:
        return
    path = extract_dir / FINGERPRINT_FILE
    try:
        import fcntl

        extract_dir.mkdir(parents=True, exist_ok=True)
        with open(extract_dir / "change_detection.lock", "a+", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            try:
                merged = read_table_status(extract_dir)
                changed = False
                for name, check in checks.items():
                    entry = merged.get(str(name))
                    if entry is None:
                        continue
                    entry["checked_at"] = check.get("checked_at")
                    entry["upstream_changed_at"] = check.get("upstream_changed_at")
                    outcome = check.get("outcome")
                    if outcome is not None:
                        entry["last_outcome"] = outcome
                    changed = True
                if not changed:
                    return
                _write_sidecar(extract_dir, merged)
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
    except Exception as exc:  # noqa: BLE001 — fail open: a stale status only affects the UI
        logger.warning("keboola change detection: cannot record change checks in %s (%s)", path, exc)


def select_unchanged(
    rows: list[dict],
    upstream: dict[str, UpstreamChangeTimes],
    extracted_at: dict[str, datetime],
    failed_names: set[str] | frozenset[str] = frozenset(),
    data_present: Callable[[str], bool] | None = None,
    fingerprints: dict[str, str] | None = None,
    connection_identity: str | None = None,
) -> list[dict]:
    """The subset of ``rows`` that may be skipped, each as a skip record
    ``{"table", "row_id", "reason", "table_id", "upstream_changed_at",
    "extracted_at"}``.

    A row is skipped only when its Storage table is known, is not a filtered
    alias or an alias without an import date, carries at least one timestamp, has an ``extracted_at`` on disk, its data
    is still present (``data_present(name)``, when given), its recorded
    extraction fingerprint equals the row's current one (when
    ``fingerprints`` is given — a missing record never matches), its
    ``where_filters`` select no moving date window, and the newest upstream
    stamp is older than ``extracted_at`` by at least
    :data:`SKIP_SAFETY_MARGIN`. A row named in ``failed_names`` (last sync
    errored) is never skipped: the parquet on disk may be stale or absent
    regardless of what Storage says.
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
        if fingerprints is not None and fingerprints.get(name) != extraction_fingerprint(row, connection_identity):
            continue
        table_id = keboola_table_id(row)
        if table_id is None:
            continue
        times = upstream.get(table_id)
        if times is None or times.opaque_alias:
            continue
        newest = times.newest
        if newest is None or newest > on_disk - SKIP_SAFETY_MARGIN:
            continue
        skipped.append(
            {
                "table": name,
                "row_id": row.get("id"),
                "reason": SKIP_REASON_UNCHANGED,
                "table_id": table_id,
                "upstream_changed_at": newest.isoformat(),
                "extracted_at": on_disk.isoformat(),
            }
        )
    return skipped
