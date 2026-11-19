from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Any

from src.directory.sync import SYNC_FIELDS
from src.user_identity import normalize_email

DEFAULT_SEPARATOR = "/"
LOGICAL_FIELDS = ("email", "unit", "unit_path", "manager_email", "title", "name")
MAX_ROWS = 100_000
MAX_CSV_BYTES = 32_000_000
MAX_SEPARATOR = 8

_EMAIL_ADDRESS = re.compile(r"[^@\s]+@(localhost|[^@\s.]+(\.[^@\s.]+)+)")

_ALIASES = {
    "email": "email",
    "e-mail": "email",
    "mail": "email",
    "email address": "email",
    "e-mail address": "email",
    "work email": "email",
    "unit": "unit",
    "department": "unit",
    "team": "unit",
    "org unit": "unit",
    "organization unit": "unit",
    "unit path": "unit_path",
    "unit_path": "unit_path",
    "department path": "unit_path",
    "org path": "unit_path",
    "manager": "manager_email",
    "manager email": "manager_email",
    "manager_email": "manager_email",
    "manager e-mail": "manager_email",
    "reports to": "manager_email",
    "title": "title",
    "job title": "title",
    "position": "title",
    "name": "name",
    "full name": "name",
    "display name": "name",
}


class ImportParseError(ValueError):
    def __init__(self, code: str, message: str, **detail: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


@dataclass
class ParsedImport:
    rows: list[dict[str, Any]]
    header: list[str] = field(default_factory=list)
    columns: dict[str, str] = field(default_factory=dict)
    unmapped: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    invalid_emails: list[str] = field(default_factory=list)
    blank_rows: int = 0
    received: int = 0


def is_email_address(value: str) -> bool:
    return _EMAIL_ADDRESS.fullmatch(normalize_email(value)) is not None


def header_key(value: Any) -> str:
    return str(value or "").lstrip("﻿").strip().lower()


def auto_field(header: str) -> str | None:
    key = re.sub(r"\s+", " ", header_key(header).replace("_", " ").replace(".", " ")).strip()
    return _ALIASES.get(key) or _ALIASES.get(header_key(header))


def _remember(originals: dict[str, str], key: str, header: Any) -> None:
    if key in originals:
        raise ImportParseError(
            "import_columns_invalid",
            f"Columns {originals[key]!r} and {str(header)!r} name the same header once case and surrounding "
            "spaces are ignored; keep one of them.",
            headers=[originals[key], str(header)],
        )
    originals[key] = str(header)


def validate_columns(columns: dict[str, Any] | None) -> dict[str, str | None]:
    if columns is None:
        return {}
    if not isinstance(columns, dict):
        raise ImportParseError("import_columns_invalid", "`columns` must map a file header to a field.")
    cleaned: dict[str, str | None] = {}
    originals: dict[str, str] = {}
    for header, target in columns.items():
        key = header_key(header)
        if target is None and key:
            _remember(originals, key, header)
            cleaned[key] = None
            continue
        if not key or not isinstance(target, str) or target.strip() not in LOGICAL_FIELDS:
            raise ImportParseError(
                "import_columns_invalid",
                f"Column {header!r} must map to one of: {', '.join(LOGICAL_FIELDS)}, or null to leave it out.",
            )
        _remember(originals, key, header)
        cleaned[key] = target.strip()
    targets = [t for t in cleaned.values() if t is not None]
    for target in LOGICAL_FIELDS:
        if targets.count(target) > 1:
            raise ImportParseError("import_columns_invalid", f"More than one column maps to {target!r}.")
    return cleaned


def map_headers(headers: list[str], columns: dict[str, str | None] | None) -> tuple[dict[str, str], list[str]]:
    explicit = columns or {}
    mapping: dict[str, str] = {}
    for header in headers:
        key = header_key(header)
        chosen = explicit.get(key)
        if chosen is not None:
            mapping[header] = chosen
    claimed = set(mapping.values())
    for header in headers:
        if header in mapping or (header_key(header) in explicit and explicit[header_key(header)] is None):
            continue
        guess = auto_field(header)
        if guess and guess not in claimed and guess not in mapping.values():
            mapping[header] = guess
    unmapped = [h for h in headers if h not in mapping]
    return mapping, unmapped


def ignored_headers(headers: list[str], columns: dict[str, str | None] | None) -> list[str]:
    explicit = columns or {}
    return [h for h in headers if header_key(h) in explicit and explicit[header_key(h)] is None]


def saved_map_hides_email(headers: list[str], explicit: dict[str, str | None]) -> str | None:
    for header in headers:
        if header_key(header) in explicit and explicit[header_key(header)] is None and auto_field(header) == "email":
            return header
    return None


def _email_missing(
    headers: list[str], explicit: dict[str, str | None], strict_columns: bool, mapping: dict[str, str]
) -> ImportParseError:
    hidden = None if strict_columns else saved_map_hides_email(headers, explicit)
    if hidden is not None:
        return ImportParseError(
            "import_email_column_missing",
            f"The source's saved column map leaves the email column {hidden!r} out. Pass `columns` to map it to "
            "`email`, or change the saved map with `set-source --columns` (REST `PATCH /api/admin/directory/sources/"
            "{source}`).",
            header=headers,
            columns=mapping,
        )
    return ImportParseError(
        "import_email_column_missing",
        "No column holds the email address; map one to `email` with `columns`.",
        header=headers,
        columns=mapping,
    )


def check_known_columns(headers: list[str], explicit: dict[str, str | None]) -> None:
    known = {header_key(h) for h in headers}
    missing = sorted(key for key in explicit if key not in known)
    if missing:
        raise ImportParseError(
            "import_columns_invalid",
            f"`columns` names headers the file does not have: {', '.join(missing)}.",
            headers=missing,
        )


def check_unique_headers(headers: list[str]) -> None:
    seen: set[str] = set()
    repeated: list[str] = []
    for h in headers:
        key = header_key(h)
        if key in seen and key not in repeated:
            repeated.append(key)
        seen.add(key)
    if repeated:
        raise ImportParseError(
            "import_header_duplicate",
            f"The file has more than one column named {', '.join(repr(h) for h in repeated)}.",
            headers=repeated,
        )


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def split_path(value: Any, separator: str) -> list[str] | None:
    if isinstance(value, list):
        parts = [_text(v) for v in value]
    else:
        text = _text(value)
        parts = [_text(v) for v in text.split(separator)] if text else []
    cleaned = [p for p in parts if p]
    return cleaned or None


def _clean_separator(separator: str | None) -> str:
    value = separator if separator else DEFAULT_SEPARATOR
    if len(value) > MAX_SEPARATOR:
        raise ImportParseError("import_separator_invalid", "`unit_path_separator` is at most 8 characters.")
    return value


def _present(fields_seen: set[str]) -> list[str]:
    spoken = {"unit" if f == "unit_path" else f for f in fields_seen if f != "email"}
    return sorted(spoken & set(SYNC_FIELDS))


def _build(records: list[tuple[dict[str, Any], set[str]]], separator: str) -> ParsedImport:
    parsed = ParsedImport(rows=[], received=len(records))
    by_email: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    duplicates: set[str] = set()
    invalid: list[str] = []
    inconsistent: set[str] = set()
    for record, spoken in records:
        raw_email = _text(record.get("email"))
        if raw_email is None and not any(_text(v) for k, v in record.items() if k != "email" and v is not None):
            parsed.blank_rows += 1
            continue
        email = normalize_email(raw_email)
        if not email or not is_email_address(email):
            invalid.append(raw_email or "")
            continue
        path = split_path(record.get("unit_path"), separator) if "unit_path" in spoken else None
        unit = _text(record.get("unit")) if "unit" in spoken else None
        unit = unit or (path[-1] if path else None)
        manager = normalize_email(_text(record.get("manager_email"))) or None
        row = {
            "email": email,
            "unit": unit,
            "unit_path": path,
            "manager_email": manager,
            "title": _text(record.get("title")),
            "name": _text(record.get("name")),
            "present_fields": _present(spoken),
        }
        if email in seen:
            duplicates.add(email)
        seen.add(email)
        by_email[email] = row
        if path and unit != path[-1]:
            inconsistent.add(email)
        else:
            inconsistent.discard(email)
    if inconsistent:
        raise ImportParseError(
            "directory_rows_inconsistent",
            f"For some rows `unit` is not the last level of `unit_path` split by `{separator}`; set the separator "
            "the file uses between levels, or fix those rows and import again.",
            emails=sorted(inconsistent)[:50],
        )
    parsed.rows = list(by_email.values())
    parsed.duplicates = sorted(duplicates)
    parsed.invalid_emails = invalid
    if len(parsed.rows) > MAX_ROWS:
        raise ImportParseError("import_too_many_rows", f"An import holds at most {MAX_ROWS} rows.")
    return parsed


def parse_csv(
    text: str,
    *,
    columns: dict[str, Any] | None = None,
    unit_path_separator: str | None = None,
    strict_columns: bool = False,
) -> ParsedImport:
    separator = _clean_separator(unit_path_separator)
    explicit = validate_columns(columns)
    if len(text) > MAX_CSV_BYTES or len(text.encode("utf-8")) > MAX_CSV_BYTES:
        raise ImportParseError(
            "import_too_large", f"The file is larger than {MAX_CSV_BYTES // 1_000_000} MB; split it or send fewer rows."
        )
    reader = csv.reader(io.StringIO(text.lstrip("﻿"), newline=""), strict=True)
    try:
        header = next(reader)
    except StopIteration:
        raise ImportParseError("import_file_empty", "The file has no header row.") from None
    except csv.Error as exc:
        raise ImportParseError(
            "import_csv_invalid", f"The file is not valid CSV: {exc}", line=reader.line_num
        ) from None
    header = [h.strip() for h in header]
    check_unique_headers(header)
    if strict_columns:
        check_known_columns(header, explicit)
    mapping, unmapped = map_headers(header, explicit)
    if "email" not in mapping.values():
        raise _email_missing(header, explicit, strict_columns, mapping)
    spoken = set(mapping.values())
    records: list[tuple[dict[str, Any], set[str]]] = []
    number = 0
    try:
        for cells in reader:
            number += 1
            if not any(c.strip() for c in cells):
                continue
            if len(cells) > len(header):
                raise ImportParseError(
                    "import_csv_invalid",
                    f"Record {number} (ending on line {reader.line_num}) has {len(cells)} cells but the header "
                    f"has {len(header)}; quote cells that contain commas.",
                    record=number,
                    line=reader.line_num,
                )
            record = {mapping[h]: (cells[i] if i < len(cells) else "") for i, h in enumerate(header) if h in mapping}
            records.append((record, spoken))
            if len(records) > MAX_ROWS:
                raise ImportParseError("import_too_many_rows", f"An import holds at most {MAX_ROWS} rows.")
    except csv.Error as exc:
        raise ImportParseError(
            "import_csv_invalid",
            f"The file is not valid CSV: {exc} (record {number + 1}, line {reader.line_num}).",
            record=number + 1,
            line=reader.line_num,
        ) from None
    parsed = _build(records, separator)
    parsed.header = header
    parsed.columns = {h: f for h, f in mapping.items()}
    parsed.unmapped = unmapped
    parsed.ignored = ignored_headers(header, explicit)
    return parsed


def parse_json_rows(
    rows: list[Any],
    *,
    columns: dict[str, Any] | None = None,
    unit_path_separator: str | None = None,
    strict_columns: bool = False,
) -> ParsedImport:
    separator = _clean_separator(unit_path_separator)
    explicit = validate_columns(columns)
    records: list[tuple[dict[str, Any], set[str]]] = []
    headers: list[str] = []
    mapped: dict[str, str] = {}
    if len(rows) > MAX_ROWS:
        raise ImportParseError("import_too_many_rows", f"An import holds at most {MAX_ROWS} rows.")
    for row in rows:
        if not isinstance(row, dict):
            raise ImportParseError("import_rows_invalid", "Every row must be an object.")
        keys = [k for k in row if k not in headers]
        headers.extend(keys)
        mapping, _ = map_headers(list(row), explicit)
        mapped.update(mapping)
        record = {mapping[k]: v for k, v in row.items() if k in mapping}
        records.append((record, set(record)))
    if strict_columns:
        check_known_columns(headers, explicit)
    parsed = _build(records, separator)
    parsed.header = headers
    parsed.columns = mapped
    parsed.unmapped = [h for h in headers if h not in mapped]
    parsed.ignored = ignored_headers(headers, explicit)
    return parsed
