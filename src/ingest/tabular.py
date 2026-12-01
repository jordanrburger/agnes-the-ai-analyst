"""Tabular-file ingestion — uploaded CSV/TSV/Parquet/JSON/XLSX become queryable
DuckDB tables via the ``extract.duckdb`` contract.

A tabular file is converted to parquet under
``$DATA_DIR/extracts/collection_<corpus_id>/data/<table>.parquet``, exposed
through that source's ``extract.duckdb`` (``_meta`` row + view), and registered
in ``table_registry`` so it flows through the normal catalog / sync path. This
is Agnes's structural advantage over generic "chat with your files" tools: the
table is answered with SQL, not embedding similarity.
"""

from __future__ import annotations

import contextlib
import logging
import re
import zipfile
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from xml.sax.saxutils import unescape

import duckdb

from src.duckdb_conn import _open_duckdb
from src.extract_edit import edit_extract
from src.identifier_validation import MAX_IDENTIFIER_CHARS, is_safe_identifier
from src.ingest.csv_types import csv_relation
from src.ingest.spreadsheet import (
    LEGACY_XLS_REFUSAL,
    XLSX_EXTENSIONS,
    ExcelExtensionUnavailable,
    SpreadsheetTypeMismatch,
    SpreadsheetUnreadable,
    XlsxSchema,
    XlsxWorkbook,
    fallback_columns_note,
    is_legacy_xls,
    open_xlsx,
    xlsx_column_types,
)
from src.parquet_publish import atomic_publish
from src.registry_view_name import collection_label, upload_description
from src.repositories import file_corpora_repo, table_registry_repo
from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)

# Extensions handled by DuckDB native readers (no extra dependency).
_NATIVE_READERS = {
    "csv": "read_csv_auto",
    "txt": "read_csv_auto",
    "tsv": "read_csv_auto",
    "parquet": "read_parquet",
    "json": "read_json_auto",
    "jsonl": "read_json_auto",
}
_XLSX_MAX_WORKBOOK_BYTES = 1024 * 1024
_XLSX_MAX_SHEETS = 64
_SHEET_TAG = re.compile(r"<(?:[\w.-]{1,64}:)?sheet\b[^>]{0,4096}>", re.IGNORECASE)
_SHEET_NAME_ATTR = re.compile(r"""(?:^|\s)name\s*=\s*(["'])([^"']{0,512})\1""")
_SHEET_NAME_CHARS = 24
_FILE_NAME_CHARS = 24


class UnsupportedTabular(Exception):
    """Raised when a file's extension has no tabular reader."""


class CollectionDeleted(UnsupportedTabular):
    pass


class SheetUnreadable(UnsupportedTabular):
    pass


class SheetTypeMismatch(SheetUnreadable):
    def __init__(self, table_id: str, message: str):
        super().__init__(message)
        self.table_id = table_id


class IngestedTable(str):
    columns_read_as_text: bool = False
    fallback_columns: tuple[str, ...] = ()
    xlsx_schema: XlsxSchema | None = None
    extract_source: str = ""


@dataclass
class TabularIngest:
    table_ids: list[IngestedTable]
    skipped: list[str] = field(default_factory=list)
    columns_read_as_text: bool = False
    text_sheets: list[str] = field(default_factory=list)
    typing_notes: list[str] = field(default_factory=list)
    retained_tables: list[str] = field(default_factory=list)


class EmptyExtraction(Exception):
    """Parsing succeeded but produced an empty table (0 rows).

    Distinct from UnsupportedTabular (→ rejected): the format was readable,
    the content just didn't survive — the file needs a human or a smarter
    extractor (→ needs_review), not a permanent reject.
    """


def _extracts_dir() -> Path:
    # Use the canonical data-root helper so tabular extracts land under the same
    # root as uploaded blobs (src/file_storage.py) and the orchestrator's
    # rebuild scan — a divergent env-var fallback would split them.
    from src.db import _get_data_dir

    return _get_data_dir() / "extracts"


def existing_xlsx_schemas(table_ids: Sequence[str], known: dict[str, XlsxSchema], row: dict) -> dict[str, XlsxSchema]:
    schemas = {table_id: known[table_id].copy() for table_id in table_ids if table_id in known}
    unresolved = [
        table_id
        for table_id in table_ids
        if is_safe_identifier(table_id)
        and (table_id not in schemas or "sheet_name" not in schemas[table_id] or not schemas[table_id]["column_types"])
    ]
    if not unresolved:
        return schemas
    sheets = _xlsx_sheet_names(row.get("storage_path") or "")[:_XLSX_MAX_SHEETS]
    root = _extracts_dir()
    with _open_duckdb(":memory:") as con:
        for table_id in unresolved:
            parquet = next(root.glob(f"collection_*/data/{table_id}.parquet"), None)
            schema = schemas.setdefault(table_id, {"column_types": {}, "legacy": True})
            if not schema["column_types"] and parquet is not None:
                try:
                    rows = con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [str(parquet)]).fetchall()
                    schema["column_types"] = {r[0]: r[1] for r in rows}
                except duckdb.Error:
                    logger.warning("Could not read the previous spreadsheet schema for %s", table_id, exc_info=True)
            if "sheet_name" in schema:
                continue
            if len(sheets) == 1 and len(table_ids) == 1:
                schema["sheet_name"] = sheets[0]
                schema["single_sheet"] = True
            elif sheets:
                source = (
                    parquet.parent.parent.name.removeprefix("collection_") if parquet is not None else row["corpus_id"]
                )
                file_id, filename = row["id"], row.get("filename") or ""
                room = _table_name_room(source, file_id)
                for sheet, base in zip(sheets, _sheet_bases(filename, sheets, room)):
                    if _table_id(source, file_id, base) == table_id:
                        schema["sheet_name"] = sheet
                        break
    return schemas


def _sanitize_identifier(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_]+", "_", text).strip("_").lower()
    return s or "table"


def _sanitize(filename: str) -> str:
    base = filename.rsplit("/", 1)[-1]
    if "." in base:
        base = base.rsplit(".", 1)[0]
    return _sanitize_identifier(base)


def file_id_suffix(file_id: str) -> str:
    return (file_id or "").replace("cf_", "")[:8]


def _table_name_room(corpus_id: str, file_id: str) -> int:
    fid_suffix = file_id_suffix(file_id)
    tail = len(fid_suffix) + 1 if fid_suffix else 0
    return MAX_IDENTIFIER_CHARS - len(f"collection_{corpus_id}_") - tail


def _table_base(filename: str, room: int) -> str:
    return _sanitize(filename)[: max(min(_FILE_NAME_CHARS, room), 0)]


def _table_id(corpus_id: str, file_id: str, base: str) -> str:
    suffix = file_id_suffix(file_id)
    return f"collection_{corpus_id}_{base}_{suffix}" if suffix else f"collection_{corpus_id}_{base}"


def _xlsx_sheet_names(storage_path: str) -> list[str]:
    try:
        with zipfile.ZipFile(storage_path) as zf, zf.open("xl/workbook.xml") as fh:
            workbook = fh.read(_XLSX_MAX_WORKBOOK_BYTES).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return []
    names: list[str] = []
    for tag in _SHEET_TAG.finditer(workbook):
        attr = _SHEET_NAME_ATTR.search(tag.group(0))
        if attr:
            names.append(unescape(attr.group(2), {"&quot;": '"', "&apos;": "'"}))
    return names


def _reader_expr(con, ext: str, storage_path: str) -> tuple[str | None, list]:
    safe = str(storage_path).replace("'", "''")
    fn = _NATIVE_READERS.get(ext)
    if fn == "read_csv_auto":
        return csv_relation(con, storage_path, delim="\t" if ext == "tsv" else None)
    if fn:
        return f"{fn}('{safe}')", []
    if ext in XLSX_EXTENSIONS:
        return None, []
    raise UnsupportedTabular(f"no tabular reader for '.{ext}'")


def ingest_tabular(
    corpus_id: str,
    file_id: str,
    storage_path: str,
    file_type: str | None,
    *,
    filename: str = "",
    registered_by: str = "ingest",
    sheet: str | None = None,
    table_base: str = "",
    rebuild: bool = True,
    table_id_override: str | None = None,
    previous_schema: XlsxSchema | None = None,
    workbook: XlsxWorkbook | None = None,
) -> IngestedTable:
    """Convert a tabular file to a registered DuckDB table. Returns its table id."""
    ext = (file_type or "").lower().lstrip(".")
    if not ext and "." in storage_path:
        ext = storage_path.rsplit(".", 1)[-1].lower()
    if is_legacy_xls(ext):
        raise UnsupportedTabular(LEGACY_XLS_REFUSAL)

    if _collection_is_deleted(corpus_id):
        raise CollectionDeleted(f"collection_deleted: {corpus_id}")
    source_name = f"collection_{corpus_id}"
    label = _collection_name(corpus_id)

    base = table_base or _table_base(filename or storage_path, _table_name_room(corpus_id, file_id))
    # Append a slice of the unique file_id so two files whose names sanitize to
    # the same base (e.g. sales.csv + sales.xlsx, or two data.csv) don't collide
    # on the derived table — parquet path, _meta row, view, and table_registry id
    # all key off table_id, so a collision would silently overwrite the first.
    table_id = table_id_override or _table_id(corpus_id, file_id, base)
    if not is_safe_identifier(table_id):
        raise UnsupportedTabular(f"table_id_unavailable: {table_id!r} is not a valid table name")
    root = _extracts_dir()
    out_dir = root / source_name
    if previous_schema is not None and not (out_dir / "data" / f"{table_id}.parquet").exists():
        existing_parquet = next(root.glob(f"collection_*/data/{table_id}.parquet"), None)
        if existing_parquet is not None:
            out_dir = existing_parquet.parent.parent
    data_dir = out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    parquet_path = data_dir / f"{table_id}.parquet"
    if previous_schema is not None and not previous_schema["column_types"]:
        raise SheetTypeMismatch(table_id, "The existing column types are unavailable. Try re-ingesting the file again.")

    # Published atomically (#1359): a direct COPY onto `parquet_path` let a
    # reader (the orchestrator's hasher, the master views, `agnes pull`)
    # observe a half-written file. Raising `EmptyExtraction` from INSIDE the
    # `atomic_publish` block is deliberate too — it aborts the publish (the
    # temp is cleaned up, `parquet_path` is never touched) instead of the old
    # write-then-unlink dance, which had its own brief window where a 0-row
    # parquet was visible at the served path.
    columns_read_as_text = False
    fallback_columns: tuple[str, ...] = ()
    xlsx_schema: XlsxSchema | None = None
    from src.orchestrator import rebuild_mutex

    with contextlib.ExitStack() as held:
        with atomic_publish(parquet_path) as tmp_pq:
            con = _open_duckdb(":memory:")
            try:
                reader, reader_params = _reader_expr(con, ext, storage_path)
                if reader is None:
                    try:
                        if previous_schema is not None:
                            xlsx = open_xlsx(
                                con,
                                storage_path,
                                sheet=sheet,
                                workbook=workbook,
                                column_types=previous_schema["column_types"],
                                legacy=previous_schema["legacy"],
                            )
                        elif workbook is not None:
                            xlsx = open_xlsx(con, storage_path, sheet=sheet, workbook=workbook)
                        else:
                            xlsx = open_xlsx(con, storage_path, sheet=sheet)
                    except ExcelExtensionUnavailable as exc:
                        raise UnsupportedTabular(f"xlsx needs the DuckDB excel extension (unavailable): {exc}") from exc
                    except SpreadsheetTypeMismatch as exc:
                        availability = " The previous table is still available." if parquet_path.is_file() else ""
                        raise SheetTypeMismatch(table_id, f"{exc}{availability}") from exc
                    except SpreadsheetUnreadable as exc:
                        raise SheetUnreadable(str(exc)) from exc
                    reader = xlsx.relation
                    columns_read_as_text = xlsx.columns_read_as_text
                    fallback_columns = xlsx.fallback_columns
                    xlsx_schema = {
                        "column_types": xlsx_column_types(con, reader),
                        "legacy": bool(previous_schema and previous_schema["legacy"]),
                    }
                safe_tmp_pq = str(tmp_pq).replace("'", "''")
                try:
                    con.execute(f"COPY (SELECT * FROM {reader}) TO '{safe_tmp_pq}' (FORMAT PARQUET)", reader_params)
                except duckdb.ConversionException as exc:
                    if previous_schema and xlsx_schema:
                        raise SheetUnreadable(
                            "A spreadsheet value does not fit the table's existing column type."
                        ) from exc
                    raise
                rows = con.execute(f"SELECT COUNT(*) FROM read_parquet('{safe_tmp_pq}')").fetchone()[0]
            finally:
                con.close()

            if rows == 0:
                raise EmptyExtraction(f"extraction produced empty table (0 rows) from {filename!r}")
            held.enter_context(rebuild_mutex())
            if _collection_is_deleted(corpus_id):
                raise CollectionDeleted(f"collection_deleted: {corpus_id}")

        size_bytes = parquet_path.stat().st_size
        with edit_extract(out_dir / "extract.duckdb") as ec:
            ec.execute(
                """CREATE TABLE IF NOT EXISTS _meta (
                    table_name VARCHAR NOT NULL, description VARCHAR, rows BIGINT,
                    size_bytes BIGINT, extracted_at TIMESTAMP,
                    query_mode VARCHAR DEFAULT 'local'
                )"""
            )
            ec.execute("DELETE FROM _meta WHERE table_name = ?", [table_id])
            ec.execute(
                "INSERT INTO _meta VALUES (?, ?, ?, ?, ?, 'local')",
                [table_id, f"Uploaded file in collection {label}", rows, size_bytes, datetime.now(UTC)],
            )
            safe_pq2 = str(parquet_path).replace("'", "''")
            ec.execute(f"CREATE OR REPLACE VIEW {quote_ident(table_id)} AS SELECT * FROM read_parquet('{safe_pq2}')")

        table_registry_repo().register(
            id=table_id,
            name=table_id,
            source_type="collection",
            bucket=corpus_id,
            source_table=table_id,
            query_mode="local",
            description=upload_description(base, label),
            registered_by=registered_by,
        )

    # Refresh the master views so the table is immediately queryable. Best-effort:
    # the durable contract (parquet + extract.duckdb + registry row) is already
    # written; a rebuild hiccup must not fail ingestion.
    if rebuild:
        _rebuild_source(out_dir.name)
        _invalidate_catalog([table_id])

    ingested = IngestedTable(table_id)
    ingested.columns_read_as_text = columns_read_as_text
    ingested.fallback_columns = fallback_columns
    ingested.xlsx_schema = xlsx_schema
    ingested.extract_source = out_dir.name
    return ingested


def _collection_is_deleted(corpus_id: str) -> bool:
    collection = file_corpora_repo().get(corpus_id, include_deleted=True)
    return collection is not None and collection.get("deleted_at") is not None


def _collection_name(corpus_id: str) -> str:
    try:
        corpus = file_corpora_repo().get(corpus_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("collection %s name lookup for an uploaded table failed: %s", corpus_id, exc)
        corpus = None
    return collection_label(str((corpus or {}).get("name") or ""), corpus_id)


def _rebuild_source(source_name: str) -> None:
    try:
        from src.orchestrator import SyncOrchestrator

        SyncOrchestrator().rebuild_source(source_name)
    except Exception as exc:  # pragma: no cover - rebuild env-dependent
        logger.warning("rebuild_source(%s) after tabular ingest failed: %s", source_name, exc)


def _invalidate_catalog(table_ids: Sequence[str]) -> None:
    from app.api.v2_catalog import invalidate_for_table

    for table_id in table_ids:
        try:
            invalidate_for_table(table_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("catalog cache invalidation for %s failed: %s", table_id, exc)


def _sheet_suffixes(sheets: list[str]) -> list[str]:
    used: set[str] = set()
    suffixes: list[str] = []
    for name in sheets:
        stem = _sanitize_identifier(name)[:_SHEET_NAME_CHARS]
        candidate, ordinal = stem, 1
        while candidate in used:
            ordinal += 1
            candidate = f"{stem}_{ordinal}"
        used.add(candidate)
        suffixes.append(candidate)
    return suffixes


def _fit_sheet_base(stem: str, suffix: str, room: int, mark: str = "") -> str:
    keep = max(room // 2, room - len(stem) - 1, 1)
    suffix = f"{suffix[: max(keep - len(mark), 0)]}{mark}"
    head = stem[: max(room - len(suffix) - 1, 0)]
    return f"{head}_{suffix}" if head else suffix


def _sheet_bases(filename: str, sheets: list[str], room: int) -> list[str]:
    stem = _sanitize(filename)[:_FILE_NAME_CHARS]
    suffixes = _sheet_suffixes(sheets)
    bases = [f"{stem}_{suffix}" for suffix in suffixes]
    used = {base for base in bases if len(base) <= room}
    fitted: list[str] = []
    for base, suffix in zip(bases, suffixes):
        if len(base) <= room:
            fitted.append(base)
            continue
        candidate, ordinal = _fit_sheet_base(stem, suffix, room), 1
        while candidate in used:
            ordinal += 1
            candidate = _fit_sheet_base(stem, suffix, room, f"_{ordinal}")
        used.add(candidate)
        fitted.append(candidate)
    return fitted


def _xlsx_table_targets(
    corpus_id: str, file_id: str, sheets: list[str | None], bases: list[str], schemas: dict[str, XlsxSchema]
) -> list[str]:
    if len(sheets) == len(schemas) == 1:
        table_id, schema = next(iter(schemas.items()))
        if schema.get("single_sheet"):
            return [table_id]
    by_sheet = {schema["sheet_name"]: table_id for table_id, schema in schemas.items() if "sheet_name" in schema}
    exact = [by_sheet.pop(sheet, None) if sheet is not None else None for sheet in sheets]
    by_case = {name.casefold(): table_id for name, table_id in by_sheet.items()}
    old_counts = Counter(name.casefold() for name in by_sheet)
    new_counts = Counter(
        sheet.casefold() for sheet, table_id in zip(sheets, exact) if sheet is not None and not table_id
    )
    reserved = set(schemas) | {_table_id(corpus_id, file_id, base) for base in bases}
    assigned = {table_id for table_id in exact if table_id is not None}
    room = _table_name_room(corpus_id, file_id)
    targets = []
    for sheet, base, matched in zip(sheets, bases, exact):
        candidate = _table_id(corpus_id, file_id, base)
        if matched is None and sheet is not None:
            folded = sheet.casefold()
            if old_counts[folded] == new_counts[folded] == 1:
                matched = by_case[folded]
        if matched:
            targets.append(matched)
            assigned.add(matched)
            continue
        ordinal = 1
        if candidate in assigned or (candidate in schemas and "sheet_name" in schemas[candidate]):
            while candidate in reserved:
                ordinal += 1
                suffix = f"_{ordinal}"
                candidate = _table_id(corpus_id, file_id, base[: max(room - len(suffix), 0)] + suffix)
            reserved.add(candidate)
        targets.append(candidate)
        assigned.add(candidate)
    return targets


def _refresh_spreadsheet_sources(corpus_id: str, tables: list[IngestedTable], *, rebuild: bool) -> None:
    own_source = f"collection_{corpus_id}"
    moved_sources = {table.extract_source for table in tables if isinstance(table, IngestedTable)} - {"", own_source}
    for source in sorted(moved_sources):
        _rebuild_source(source)
    if rebuild:
        _rebuild_source(own_source)
    if rebuild or moved_sources:
        _invalidate_catalog(tables)


def ingest_tabular_detailed(
    corpus_id: str,
    file_id: str,
    storage_path: str,
    file_type: str | None,
    *,
    filename: str = "",
    registered_by: str = "ingest",
    rebuild: bool = True,
    xlsx_schemas: dict[str, XlsxSchema] | None = None,
) -> TabularIngest:
    ext = (file_type or "").lower().lstrip(".")
    if not ext and "." in storage_path:
        ext = storage_path.rsplit(".", 1)[-1].lower()

    sheets = _xlsx_sheet_names(storage_path) if ext in XLSX_EXTENSIONS else []
    schemas = xlsx_schemas or {}
    display_filename = filename or storage_path
    room = _table_name_room(corpus_id, file_id)
    if len(sheets) < 2:
        sheet = sheets[0] if sheets else None
        base = _table_base(display_filename, room)
        target = _xlsx_table_targets(corpus_id, file_id, [sheet], [base], schemas)[0]
        table_id = ingest_tabular(
            corpus_id,
            file_id,
            storage_path,
            file_type,
            filename=filename,
            registered_by=registered_by,
            rebuild=rebuild,
            table_id_override=target,
            previous_schema=schemas.get(target),
        )
        schema = getattr(table_id, "xlsx_schema", None)
        if sheet is not None and schema is not None:
            schema["sheet_name"] = sheet
            schema["single_sheet"] = True
        if not rebuild:
            _refresh_spreadsheet_sources(corpus_id, [table_id], rebuild=False)
        columns = getattr(table_id, "fallback_columns", ())
        return TabularIngest(
            table_ids=[table_id],
            columns_read_as_text=getattr(table_id, "columns_read_as_text", False),
            typing_notes=[fallback_columns_note(columns)] if columns else [],
        )

    table_ids: list[IngestedTable] = []
    skipped: list[str] = []
    if len(sheets) > _XLSX_MAX_SHEETS:
        skipped.append(
            f"Skipped {len(sheets) - _XLSX_MAX_SHEETS} sheets: only the first {_XLSX_MAX_SHEETS} are loaded."
        )
        sheets = sheets[:_XLSX_MAX_SHEETS]
    unreadable_error: Exception | None = None
    text_sheets: list[str] = []
    typing_notes: list[str] = []
    retained_tables: list[str] = []
    bases = _sheet_bases(display_filename, sheets, room)
    targets = _xlsx_table_targets(corpus_id, file_id, list(sheets), bases, schemas)
    with contextlib.closing(XlsxWorkbook(storage_path)) as workbook:
        for sheet, base, target in zip(sheets, bases, targets):
            try:
                table = ingest_tabular(
                    corpus_id,
                    file_id,
                    storage_path,
                    file_type,
                    filename=filename,
                    registered_by=registered_by,
                    sheet=sheet,
                    table_base=base,
                    rebuild=False,
                    table_id_override=target,
                    previous_schema=schemas.get(target),
                    workbook=workbook,
                )
            except SheetTypeMismatch as exc:
                unreadable_error = unreadable_error or exc
                retained_tables.append(exc.table_id)
                typing_notes.append(f"Sheet {sheet!r}. {exc}")
                continue
            except SheetUnreadable as exc:
                unreadable_error = unreadable_error or exc
                skipped.append(f"Skipped sheet {sheet!r}: it could not be read as a table.")
                continue
            except UnsupportedTabular:
                raise
            except EmptyExtraction:
                skipped.append(f"Skipped sheet {sheet!r}: it has no rows.")
                continue
            except Exception as exc:  # noqa: BLE001
                unreadable_error = unreadable_error or exc
                skipped.append(f"Skipped sheet {sheet!r}: it could not be read ({exc}).")
                continue
            table_ids.append(table)
            schema = getattr(table, "xlsx_schema", None)
            if schema is not None:
                schema["sheet_name"] = sheet
                schema["single_sheet"] = False
            columns = getattr(table, "fallback_columns", ())
            if columns:
                typing_notes.append(fallback_columns_note(columns, sheet=sheet))
            elif getattr(table, "columns_read_as_text", False):
                text_sheets.append(sheet)
    if not table_ids:
        if unreadable_error is not None:
            raise unreadable_error
        raise EmptyExtraction(f"every sheet of {filename!r} is empty")
    _refresh_spreadsheet_sources(corpus_id, table_ids, rebuild=rebuild)
    return TabularIngest(
        table_ids=table_ids,
        skipped=skipped,
        columns_read_as_text=bool(text_sheets or any(getattr(table, "fallback_columns", ()) for table in table_ids)),
        text_sheets=text_sheets,
        typing_notes=typing_notes,
        retained_tables=retained_tables,
    )
