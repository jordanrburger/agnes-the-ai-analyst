"""The parquet-writing layer for app-owned tables (hosted data apps write-back).

The ONLY module in this feature that writes parquet or touches an
`extract.duckdb`. Everything else — REST handlers, the service layer, CLI,
MCP — calls through here; none of them open DuckDB or a file directly. This
mirrors the split `src/ingest/tabular.py` already draws between validation
and I/O, and is required by the sync-map row on "new/changed parquet-writing
module outside `connectors/*/extractor.py`" (`CONTRIBUTING.md`): it publishes
through `src.parquet_publish.atomic_publish` and is added to the
architecture-review gate globs (`tests/test_review_gate_coverage.py`,
`.claude/agents/agnes-reviewer-architecture.md`, `.claude/commands/agnes-review.md`).

Layout under `${DATA_DIR}/extracts/<source>/`::

    extract.duckdb                                  # _meta row + inner view per table
    .locks/<view>.lock                               # fcntl advisory lock, outside data/
    data/<view>/_schema.parquet                      # 0-row typed part, rewritten on evolve
    data/<view>/<YYYYMMDDTHHMMSSffffffZ>-<uuid8>.parquet   # one part per append
    data/<view>/compact-<YYYYMMDDTHHMMSSZ>-<uuid8>.parquet # nightly/inline merge output
    data/<view>/.compact/                            # staging for in-flight merges + commit manifests
                                                     # (a SUBdirectory: the live `*.parquet` glob never sees it)

Never a flat `data/<view>.parquet` sibling — a flat file wins over a
directory of the same base name in the orchestrator's glob resolution
(#1339), so a table living under `data/<view>/` must never also have a
`data/<view>.parquet` file beside it.

Two DuckDB facts pinned by tests here, both verified on 1.5.2:

- `CREATE VIEW ... FROM read_parquet('<empty glob>')` raises
  `duckdb.IOException` ("No files found") — so `bootstrap_table` writes the
  `_schema.parquet` part FIRST, before ever touching `extract.duckdb`, and a
  table always has at least one parquet part on disk before its view exists.
- A `union_by_name=true` view is never recreated to pick up a new part or a
  new column — the glob re-reads at query time, so `append_part` and
  `write_schema_part` never touch the view/`extract.duckdb` at all (append
  best-effort-refreshes `_meta`'s stats; evolve does not even do that).

All paths derive from validated identifiers (`src.data_apps.tables`) only;
`source_dir_for` enforces containment inside the extracts root, and every
path that reaches SQL does so as an escaped string literal to
`read_parquet`/`COPY` — never in identifier/table position (security
playbook §1, §2, §6).
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import shutil
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb

from src.data_apps.tables import SYSTEM_COLUMNS
from src.duckdb_conn import _open_duckdb
from src.parquet_publish import atomic_publish
from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)

__all__ = [
    "CompactionResult",
    "LockBusyError",
    "RowCastError",
    "append_part",
    "bootstrap_table",
    "compact_parts",
    "dir_size_bytes",
    "drop_table",
    "list_parts",
    "reconcile_compaction",
    "recount",
    "refresh_meta",
    "source_dir_for",
    "table_lock",
    "write_schema_part",
]

# `_meta` table contract — copied verbatim from `src/ingest/tabular.py`'s
# `ingest_tabular` (lines 141-147 at the time of writing). Every extractor in
# the codebase creates this exact shape; app-owned tables are no exception.
_META_TABLE_DDL = """CREATE TABLE IF NOT EXISTS _meta (
    table_name VARCHAR NOT NULL, description VARCHAR, rows BIGINT,
    size_bytes BIGINT, extracted_at TIMESTAMP,
    query_mode VARCHAR DEFAULT 'local'
)"""

_SCHEMA_PART_NAME = "_schema.parquet"

_BOOTSTRAP_RETRIES = 5
_BOOTSTRAP_RETRY_DELAY_S = 0.2
_DROP_RETRIES = 5
_DROP_RETRY_DELAY_S = 0.2


class LockBusyError(Exception):
    """A non-blocking `table_lock` acquisition exhausted its retries."""


class RowCastError(Exception):
    """A row failed to cast to its declared column type during `append_part`.

    `message` is a static, human-readable description — never the offending
    VALUE (only its row index and column name), the same "never echo the
    value" rule `src.data_apps.tables.SchemaError` follows for row-content
    failures.
    """

    def __init__(self, row_index: int | None, column: str | None, message: str) -> None:
        self.row_index = row_index
        self.column = column
        self.message = message
        super().__init__(f"row_cast_failed row_index={row_index} column={column}: {message}")


@dataclass
class CompactionResult:
    """Outcome of one `compact_parts` call for a single table.

    Signature and field names are load-bearing for the nightly compaction
    endpoint and the inline append-time compaction — do not rename.
    """

    merged_path: Path | None
    merged_parts: list[str]
    rows: int
    skipped_reason: str | None


def _escape(path_str: str) -> str:
    """Escape a filesystem path for embedding as a SQL string literal.

    Only ever used in VALUE position (`read_parquet('...')`, `COPY ... TO
    '...'`) — never in identifier/table position (security playbook §2).
    """
    return path_str.replace("'", "''")


def source_dir_for(extracts_dir: Path, source_name: str) -> Path:
    """The extract source directory for `source_name`, contained inside `extracts_dir`.

    Raises `ValueError` if the resolved path would escape `extracts_dir` —
    the containment check the security playbook requires (§6) for any
    filesystem path built from a caller-supplied name, even one that has
    already passed `src.data_apps.tables.source_name_for`'s identifier check.
    """
    base = Path(extracts_dir).resolve()
    candidate = (base / source_name).resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise ValueError(f"source name {source_name!r} escapes extracts dir {base}") from exc
    return candidate


def _table_dir(source_dir: Path, view: str) -> Path:
    return source_dir / "data" / view


@contextmanager
def table_lock(
    source_dir: Path, view: str, *, blocking: bool = True, retries: int = 3, retry_delay_s: float = 0.2
) -> Iterator[None]:
    """Exclusive advisory lock on `<source_dir>/.locks/<view>.lock`.

    Copied in shape (not imported — `src/` must not import connector
    internals) from `connectors/jira/file_lock.py`'s `issue_json_lock` /
    `parquet_month_lock`: `fcntl.flock` on a dedicated lock file outside
    `data/`, so it never appears in a table's parquet glob.

    Blocking mode (the default, used for appends/declare/evolve/delete)
    waits indefinitely. Non-blocking mode (used for compaction, which must
    never contend with a live append) retries `retries` times with
    `retry_delay_s` between attempts and raises `LockBusyError` if none
    succeed.
    """
    locks_dir = source_dir / ".locks"
    locks_dir.mkdir(parents=True, exist_ok=True)
    lock_path = locks_dir / f"{view}.lock"

    with open(lock_path, "w") as fd:
        acquired = False
        try:
            if blocking:
                fcntl.flock(fd, fcntl.LOCK_EX)
                acquired = True
            else:
                attempt = 0
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        acquired = True
                        break
                    except OSError:
                        attempt += 1
                        if attempt >= retries:
                            raise LockBusyError(f"lock busy for view {view!r}") from None
                        time.sleep(retry_delay_s)
            yield
        finally:
            if acquired:
                fcntl.flock(fd, fcntl.LOCK_UN)


def _column_ddl(columns: list[dict]) -> str:
    return ", ".join(f"{quote_ident(c['name'])} {c['type']}" for c in columns)


def _system_column_ddl() -> str:
    return ", ".join(f"{quote_ident(name)} {type_}" for name, type_ in SYSTEM_COLUMNS)


def _full_table_ddl(columns: list[dict]) -> str:
    return f"{_column_ddl(columns)}, {_system_column_ddl()}"


def _write_schema_parquet(dest: Path, columns: list[dict]) -> int:
    """Write a 0-row typed parquet with `columns` + `SYSTEM_COLUMNS`, atomically."""
    with atomic_publish(dest) as tmp:
        conn = _open_duckdb(":memory:")
        try:
            conn.execute(f"CREATE TABLE s ({_full_table_ddl(columns)})")
            conn.execute(f"COPY s TO '{_escape(str(tmp))}' (FORMAT PARQUET)")
        finally:
            conn.close()
    return dest.stat().st_size


def bootstrap_table(
    source_dir: Path,
    view: str,
    columns: list[dict],
    *,
    description: str = "",
    retries: int = _BOOTSTRAP_RETRIES,
    retry_delay_s: float = _BOOTSTRAP_RETRY_DELAY_S,
) -> int:
    """Create a brand-new table: schema part, `_meta` row, and inner view.

    Caller holds `table_lock(source_dir, view)`. Returns the schema part's
    size in bytes.

    The schema part is written BEFORE `extract.duckdb` is ever opened — a
    `CREATE VIEW` over an empty glob raises `duckdb.IOException` on DuckDB
    1.5.2 (verified in `tests/test_data_app_tables_store.py`), so a table
    without at least one parquet part could never get a view at all. The
    `extract.duckdb` write is retried on `duckdb.IOException` (a transient
    concurrent-reader collision, not a permanent failure) but must succeed —
    if every retry fails, the schema part is left behind as an inert file
    (no `_meta` row, no view) and a later retry of the whole declaration is
    idempotent: `_write_schema_parquet` just rewrites the same content.
    """
    table_dir = _table_dir(source_dir, view)
    table_dir.mkdir(parents=True, exist_ok=True)
    schema_path = table_dir / _SCHEMA_PART_NAME
    schema_size = _write_schema_parquet(schema_path, columns)

    ext_db = source_dir / "extract.duckdb"
    glob = str(table_dir / "*.parquet")

    last_exc: duckdb.IOException | None = None
    for attempt in range(retries):
        try:
            conn = _open_duckdb(str(ext_db))
            try:
                conn.execute(_META_TABLE_DDL)
                conn.execute(
                    f"CREATE OR REPLACE VIEW {quote_ident(view)} AS "
                    f"SELECT * FROM read_parquet('{_escape(glob)}', union_by_name=true)"
                )
                conn.execute("DELETE FROM _meta WHERE table_name = ?", [view])
                conn.execute(
                    "INSERT INTO _meta VALUES (?, ?, 0, ?, ?, 'local')",
                    [view, description, schema_size, datetime.now(UTC)],
                )
                conn.execute("CHECKPOINT")
            finally:
                conn.close()
            return schema_size
        except duckdb.IOException as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(retry_delay_s)
    assert last_exc is not None
    raise last_exc


def write_schema_part(
    source_dir: Path,
    view: str,
    columns: list[dict],
    *,
    retries: int = _BOOTSTRAP_RETRIES,
    retry_delay_s: float = _BOOTSTRAP_RETRY_DELAY_S,
) -> int:
    """Additive schema evolution: rewrite `_schema.parquet` with the FULL new
    column set, then re-create the inner view in `extract.duckdb`. Caller
    holds the lock.

    The glob view is `SELECT * FROM read_parquet(..., union_by_name=true)`, and
    DuckDB re-binds a view's SQL text on every query, so a new part with a new
    column IS visible through the existing view (pinned by
    `test_write_schema_part_evolve_old_parts_read_back_null`). The view is
    still re-created here — same DDL, same transient-I/O retry posture as
    `bootstrap_table` — so the stored view definition never depends on that
    re-binding behaviour and a reader that DID cache the bound schema gets a
    fresh one. No orchestrator rebuild is needed: the master view is
    `SELECT * FROM <source>.<view>` over this inner view.
    """
    schema_path = _table_dir(source_dir, view) / _SCHEMA_PART_NAME
    size = _write_schema_parquet(schema_path, columns)
    _recreate_inner_view(source_dir, view, retries=retries, retry_delay_s=retry_delay_s)
    return size


def _recreate_inner_view(source_dir: Path, view: str, *, retries: int, retry_delay_s: float) -> None:
    """`CREATE OR REPLACE` the inner glob view for `view` in `extract.duckdb`,
    retrying transient `duckdb.IOException`s like `bootstrap_table`. Caller
    holds the table lock. Raises the last `IOException` if every retry fails."""
    ext_db = source_dir / "extract.duckdb"
    glob = str(_table_dir(source_dir, view) / "*.parquet")
    last_exc: duckdb.IOException | None = None
    for attempt in range(retries):
        try:
            conn = _open_duckdb(str(ext_db))
            try:
                conn.execute(_META_TABLE_DDL)
                conn.execute(
                    f"CREATE OR REPLACE VIEW {quote_ident(view)} AS "
                    f"SELECT * FROM read_parquet('{_escape(glob)}', union_by_name=true)"
                )
                conn.execute("CHECKPOINT")
            finally:
                conn.close()
            return
        except duckdb.IOException as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(retry_delay_s)
    assert last_exc is not None
    raise last_exc


def _ts_component(*, with_micros: bool) -> str:
    now = datetime.now(UTC)
    fmt = "%Y%m%dT%H%M%S%f" if with_micros else "%Y%m%dT%H%M%S"
    return now.strftime(fmt) + "Z"


def _part_filename() -> str:
    return f"{_ts_component(with_micros=True)}-{uuid.uuid4().hex[:8]}.parquet"


def _compact_filename() -> str:
    return f"compact-{_ts_component(with_micros=False)}-{uuid.uuid4().hex[:8]}.parquet"


def _locate_column_cast_failure(columns: list[dict], row: tuple) -> str | None:
    for i, col in enumerate(columns):
        value = row[i] if i < len(row) else None
        conn = _open_duckdb(":memory:")
        try:
            conn.execute(f"CREATE TABLE t ({quote_ident(col['name'])} {col['type']})")
            conn.execute("INSERT INTO t VALUES (?)", [value])
        except duckdb.Error:
            return col["name"]
        finally:
            conn.close()
    return None


def _locate_row_cast_failure(
    columns: list[dict], rows: list[tuple], submitted_at: datetime, submitted_by: str | None
) -> tuple[int | None, str | None]:
    """Isolate the first offending row/column after a batch `executemany` failed.

    A per-row, then per-column, single-value insert against a throwaway
    in-memory table — simple and correct rather than clever (a binary search
    would save DuckDB round-trips but this only runs on the already-slow
    error path). Never touches or logs the value itself.
    """
    ddl = _full_table_ddl(columns)
    placeholders = ", ".join(["?"] * (len(columns) + 3))
    for row_index, row in enumerate(rows):
        full_row = tuple(row) + (str(uuid.uuid4()), submitted_at, submitted_by)
        conn = _open_duckdb(":memory:")
        try:
            conn.execute(f"CREATE TABLE s ({ddl})")
            conn.execute(f"INSERT INTO s VALUES ({placeholders})", full_row)
        except duckdb.Error:
            column = _locate_column_cast_failure(columns, row)
            return row_index, column
        finally:
            conn.close()
    return None, None


def append_part(
    source_dir: Path,
    view: str,
    columns: list[dict],
    rows: list[tuple],
    *,
    submitted_by: str | None,
) -> tuple[str, int, int]:
    """Write one new parquet part for `rows`. Caller holds the lock.

    Builds an in-memory DuckDB table typed exactly like the declared
    columns + `SYSTEM_COLUMNS`, binds every row as `INSERT ... VALUES (?,
    ...)` parameters (never string-interpolated), and publishes the result
    atomically. Returns `(filename, n_rows, size_bytes)`.
    """
    _reconcile_compaction(source_dir, view)
    table_dir = _table_dir(source_dir, view)
    table_dir.mkdir(parents=True, exist_ok=True)

    submitted_at = datetime.now(UTC)
    full_rows = [tuple(row) + (str(uuid.uuid4()), submitted_at, submitted_by) for row in rows]
    ddl = _full_table_ddl(columns)
    placeholders = ", ".join(["?"] * (len(columns) + 3))

    conn = _open_duckdb(":memory:")
    try:
        conn.execute(f"CREATE TABLE s ({ddl})")
        try:
            conn.executemany(f"INSERT INTO s VALUES ({placeholders})", full_rows)
        except duckdb.Error as exc:
            row_index, column = _locate_row_cast_failure(columns, rows, submitted_at, submitted_by)
            raise RowCastError(row_index, column, "row failed to cast to the declared column type") from exc

        filename = _part_filename()
        dest = table_dir / filename
        with atomic_publish(dest) as tmp:
            conn.execute(f"COPY s TO '{_escape(str(tmp))}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    finally:
        conn.close()

    return filename, len(rows), dest.stat().st_size


def list_parts(source_dir: Path, view: str) -> list[Path]:
    """All parquet parts for `view` EXCLUDING `_schema.parquet`, sorted by name."""
    table_dir = _table_dir(source_dir, view)
    return sorted(p for p in table_dir.glob("*.parquet") if p.name != _SCHEMA_PART_NAME)


def dir_size_bytes(source_dir: Path, view: str) -> int:
    """Total on-disk bytes for `view` — every parquet file, schema part included."""
    table_dir = _table_dir(source_dir, view)
    total = 0
    for p in table_dir.glob("*.parquet"):
        try:
            total += p.stat().st_size
        except OSError:
            continue
    return total


def _part_timestamp(path: Path) -> datetime | None:
    """Best-effort parse of a part's embedded timestamp, for compaction age.

    Handles both shapes: `<ts>-<uuid8>.parquet` (append, always
    microsecond-precision) and `compact-<ts>-<uuid8>.parquet` (compaction
    output, second-precision). Returns `None` for anything else (e.g. a
    foreign file dropped into the directory) rather than raising — an
    unparseable name is simply never a compaction candidate.
    """
    name = path.name
    name = name.removeprefix("compact-")
    if not name.endswith(".parquet"):
        return None
    stem = name[: -len(".parquet")]
    parts = stem.rsplit("-", 1)
    if len(parts) != 2:
        return None
    ts, _suffix = parts
    for fmt in ("%Y%m%dT%H%M%S%fZ", "%Y%m%dT%H%M%SZ"):
        try:
            return datetime.strptime(ts, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def compact_parts(
    source_dir: Path,
    view: str,
    *,
    age_hours: int,
    max_candidate_bytes: int | None = None,
    only_oldest_fraction: float | None = None,
) -> CompactionResult:
    """Merge old parts of `view` into one new `compact-*.parquet` part.

    Caller holds `table_lock(source_dir, view, blocking=False)`. Candidates
    are every part except `_schema.parquet` (a previous `compact-*` output
    is itself a valid candidate for a later merge) whose embedded timestamp
    is older than `age_hours`. `only_oldest_fraction` (e.g. `0.5`) narrows
    the candidate set to the oldest N before the size check — this is what
    lets the inline append-time compaction bound its own cost by only ever
    touching the oldest half.

    Verifies the merged file's row count against the candidates' summed row
    count BEFORE unlinking any candidate — a mismatch aborts without
    touching the source parts, leaving the caller free to retry.
    """
    _reconcile_compaction(source_dir, view)
    table_dir = _table_dir(source_dir, view)
    cutoff = datetime.now(UTC) - timedelta(hours=age_hours)

    dated = []
    for p in list_parts(source_dir, view):
        ts = _part_timestamp(p)
        if ts is not None and ts < cutoff:
            dated.append((ts, p))
    dated.sort(key=lambda pair: pair[0])
    candidates = [p for _ts, p in dated]

    if only_oldest_fraction is not None and candidates:
        n = max(1, int(len(candidates) * only_oldest_fraction))
        candidates = candidates[:n]

    if len(candidates) < 2:
        return CompactionResult(None, [], 0, "too_few_parts")

    total_bytes = sum(p.stat().st_size for p in candidates)
    if max_candidate_bytes is not None and total_bytes > max_candidate_bytes:
        return CompactionResult(None, [], 0, "too_large")

    # Recoverable commit protocol. The merge output is built in a STAGING
    # directory the live glob never sees (`data/<view>/.compact/`, a
    # subdirectory — `*.parquet` at the table level does not descend), then:
    #   1. verify its row count against the candidates;
    #   2. write a manifest naming the merged file and every candidate;
    #   3. rename the merged file into the live directory (atomic);
    #   4. unlink the candidates;
    #   5. remove the manifest.
    # A crash or unlink failure between 3 and 5 leaves BOTH the merged part
    # and some candidates visible — every row in them twice — but only until
    # the next locked operation on the table: `_reconcile_compaction` (run by
    # `compact_parts`, `append_part` and `recount`) reads the manifest and
    # finishes step 4/5. A crash before step 3 leaves an inert staging file the
    # same reconcile deletes. Duplicates are therefore transient (bounded by
    # the next write/compaction), never durable, and a merge is never
    # retried against a half-removed candidate set.
    staging = _staging_dir(table_dir)
    staging.mkdir(parents=True, exist_ok=True)
    filename = _compact_filename()
    staged = staging / filename
    dest = table_dir / filename

    paths_sql = ", ".join(f"'{_escape(str(p))}'" for p in candidates)
    conn = _open_duckdb(":memory:")
    try:
        pre_count = conn.execute(f"SELECT count(*) FROM read_parquet([{paths_sql}], union_by_name=true)").fetchone()[0]
        with atomic_publish(staged) as tmp:
            conn.execute(
                f"COPY (SELECT * FROM read_parquet([{paths_sql}], union_by_name=true) "
                f"ORDER BY _submitted_at) TO '{_escape(str(tmp))}' (FORMAT PARQUET, COMPRESSION ZSTD)"
            )
        merged_count = conn.execute(f"SELECT count(*) FROM read_parquet('{_escape(str(staged))}')").fetchone()[0]
    finally:
        conn.close()

    if merged_count != pre_count:
        # Row-count mismatch: leave every candidate untouched and drop the
        # staged output rather than risk data loss. Caller/nightly job can
        # simply retry later.
        staged.unlink(missing_ok=True)
        raise RuntimeError(f"compaction row-count mismatch for {view}: expected {pre_count}, got {merged_count}")

    merged_names = [p.name for p in candidates]
    _write_manifest(staging / f"{filename}{_MANIFEST_SUFFIX}", filename, merged_names)
    os.replace(staged, dest)  # step 3 — the only instant duplicates can appear
    _finish_compaction(table_dir, filename, merged_names)  # steps 4 + 5

    return CompactionResult(dest, merged_names, merged_count, None)


#: Staging subdirectory (outside the live `*.parquet` glob) for in-flight
#: merge outputs and their commit manifests.
_STAGING_DIR_NAME = ".compact"
_MANIFEST_SUFFIX = ".manifest.json"


def _staging_dir(table_dir: Path) -> Path:
    return table_dir / _STAGING_DIR_NAME


def _write_manifest(path: Path, merged: str, candidates: list[str]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps({"merged": merged, "candidates": candidates}))
    os.replace(tmp, path)


def _finish_compaction(table_dir: Path, merged: str, candidates: list[str]) -> None:
    """Steps 4 + 5 of the commit protocol: unlink every candidate, then drop the
    manifest. A candidate that cannot be unlinked keeps the manifest in place
    (so `_reconcile_compaction` retries it) and raises AFTER the others were
    attempted — one stubborn file must not leave its siblings duplicated too."""
    failed: list[str] = []
    for name in candidates:
        if name == merged:
            continue
        try:
            (table_dir / name).unlink(missing_ok=True)
        except OSError:
            failed.append(name)
    if failed:
        raise RuntimeError(
            f"compaction of {table_dir.name}: could not remove merged candidates {failed}; manifest kept"
        )
    (_staging_dir(table_dir) / f"{merged}{_MANIFEST_SUFFIX}").unlink(missing_ok=True)


def _reconcile_compaction(source_dir: Path, view: str) -> bool:
    """Finish (or discard) any compaction a previous run left half-committed.

    Caller holds the table lock. For every manifest in the staging directory:
    if its merged file already reached the live directory, the candidates it
    lists are the duplicates — remove them and the manifest; otherwise the
    merge never committed, so the staged output is inert — remove it and the
    manifest, leaving the candidates (the only copy) untouched. Best-effort
    on I/O errors: a failure here is retried by the next locked operation.
    """
    table_dir = _table_dir(source_dir, view)
    staging = _staging_dir(table_dir)
    if not staging.is_dir():
        return False
    changed = False
    for manifest in sorted(staging.glob(f"*{_MANIFEST_SUFFIX}")):
        try:
            data = json.loads(manifest.read_text())
            merged = str(data["merged"])
            candidates = [str(c) for c in data.get("candidates", [])]
        except (OSError, ValueError, KeyError):
            logger.warning("data-app tables: unreadable compaction manifest %s, removing", manifest)
            manifest.unlink(missing_ok=True)
            continue
        if (table_dir / merged).exists():
            logger.warning("data-app tables: finishing interrupted compaction of %s (%s)", view, merged)
            changed = True  # the live part set changes → callers must recount
            try:
                _finish_compaction(table_dir, merged, candidates)
            except RuntimeError as exc:
                logger.warning("%s", exc)
        else:
            (staging / merged).unlink(missing_ok=True)
            manifest.unlink(missing_ok=True)
    # Leftover staged outputs with no manifest (crash before the manifest was
    # written) are inert; sweep them too.
    for stray in staging.glob("*.parquet"):
        if not (staging / f"{stray.name}{_MANIFEST_SUFFIX}").exists():
            stray.unlink(missing_ok=True)
    return changed


def reconcile_compaction(source_dir: Path, view: str) -> bool:
    """Public form of `_reconcile_compaction` for callers that keep durable
    counters (`data_app_tables.row_count/size_bytes/part_count`): returns
    True when an interrupted merge was just finished — the live part set
    changed, so the caller must `recount` and persist the stats BEFORE using
    them for quota or fragmentation decisions. Caller holds the table lock."""
    return _reconcile_compaction(source_dir, view)


def recount(source_dir: Path, view: str) -> tuple[int, int, int]:
    """`(row_count over the whole glob, size_bytes, part_count)` for `view`.

    `size_bytes` is the total on-disk footprint (`dir_size_bytes`, schema
    part included); `part_count` counts only real data parts (excludes
    `_schema.parquet`). `row_count` globs `data/<view>/*.parquet` including
    the schema part, which is harmless — it always has 0 rows.
    """
    _reconcile_compaction(source_dir, view)
    table_dir = _table_dir(source_dir, view)
    all_parquets = list(table_dir.glob("*.parquet"))
    part_count = len([p for p in all_parquets if p.name != _SCHEMA_PART_NAME])
    size_bytes = dir_size_bytes(source_dir, view)

    if not all_parquets:
        return 0, size_bytes, part_count

    conn = _open_duckdb(":memory:")
    try:
        glob = str(table_dir / "*.parquet")
        rows = conn.execute(f"SELECT count(*) FROM read_parquet('{_escape(glob)}', union_by_name=true)").fetchone()[0]
    finally:
        conn.close()
    return rows, size_bytes, part_count


def refresh_meta(source_dir: Path, view: str, *, rows: int, size_bytes: int, retries: int = 1) -> bool:
    """Best-effort `_meta` stats refresh. NEVER raises on `duckdb.Error`.

    The legacy read path opens fresh read-only connections and ATTACHes
    every extract per request (`src/db.py`), so a same-process read-write
    open here can transiently collide with one of those. `retries` attempts
    total (default 1 — i.e. no retry) before giving up and logging at INFO;
    nightly compaction's own `refresh_meta` call is the authoritative catch-up.
    """
    ext_db = source_dir / "extract.duckdb"
    last_exc: duckdb.Error | None = None
    for attempt in range(max(1, retries)):
        try:
            conn = _open_duckdb(str(ext_db))
            try:
                conn.execute(
                    "UPDATE _meta SET rows = ?, size_bytes = ?, extracted_at = ? WHERE table_name = ?",
                    [rows, size_bytes, datetime.now(UTC), view],
                )
                conn.execute("CHECKPOINT")
            finally:
                conn.close()
            return True
        except duckdb.Error as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(0.05)
    logger.info("refresh_meta failed for %s (source %s) after %d attempt(s): %s", view, source_dir, retries, last_exc)
    return False


def drop_table(source_dir: Path, view: str) -> bool:
    """Drop `view`'s inner view + `_meta` row, then remove its data directory.

    Caller holds the lock. Returns `True` if `_meta` is now empty (the
    caller is then responsible for removing the whole source directory,
    including `.locks`), `False` if other tables remain in this source.
    """
    ext_db = source_dir / "extract.duckdb"
    remaining = None
    last_exc: duckdb.Error | None = None
    for attempt in range(_DROP_RETRIES):
        try:
            conn = _open_duckdb(str(ext_db))
            try:
                conn.execute(f"DROP VIEW IF EXISTS {quote_ident(view)}")
                conn.execute("DELETE FROM _meta WHERE table_name = ?", [view])
                remaining = conn.execute("SELECT count(*) FROM _meta").fetchone()[0]
                conn.execute("CHECKPOINT")
            finally:
                conn.close()
            break
        except duckdb.Error as exc:
            last_exc = exc
            if attempt < _DROP_RETRIES - 1:
                time.sleep(_DROP_RETRY_DELAY_S)
    if remaining is None:
        assert last_exc is not None
        raise last_exc

    table_dir = _table_dir(source_dir, view)
    if table_dir.exists():
        shutil.rmtree(table_dir)

    return remaining == 0
