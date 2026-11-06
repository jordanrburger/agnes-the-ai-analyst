from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from src.semantic.metric_names import readable_name

YAML_SUFFIXES = (".yml", ".yaml")
DIRECTORY_IMPORT_DEPTH = 2
DIRECTORY_IMPORT_SOURCE = "yaml_import"
UPLOAD_SOURCE = "web_upload"
SINGLE_FILE_PRUNE_REFUSAL = (
    "refusing to prune against a single file: a file describes some metrics, "
    "not the whole scope. Point --prune at the export directory."
)


@dataclass(frozen=True)
class MetricDocument:
    label: str
    directory: str
    text: str | None


@dataclass
class ParsedMetrics:
    rows: list[dict[str, Any]] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)


def is_directory_import_location(parts: tuple[str, ...]) -> bool:
    return len(parts) == DIRECTORY_IMPORT_DEPTH and parts[-1].lower().endswith(YAML_SUFFIXES)


def is_yaml_name(name: str) -> bool:
    return name.lower().endswith(YAML_SUFFIXES)


def split_upload_name(filename: str) -> tuple[str, ...]:
    parts = tuple(p for p in PurePosixPath(filename.replace("\\", "/")).parts if p not in ("/", "", "."))
    if any(p == ".." for p in parts):
        return ()
    return parts


def discover_metric_files(path: Path) -> tuple[list[Path], list[Path]]:
    path = Path(path)
    if path.is_file():
        return [path], []
    if not path.is_dir():
        return [], []
    found: list[Path] = []
    skipped: list[Path] = []
    for candidate in sorted(p for p in path.rglob("*") if p.is_file() and is_yaml_name(p.name)):
        parts = candidate.relative_to(path).parts
        if any(part.startswith(".") for part in parts):
            continue
        (found if is_directory_import_location(parts) else skipped).append(candidate)
    return found, skipped


def load_documents(files: Iterable[Path]) -> tuple[list[MetricDocument], list[str]]:
    documents: list[MetricDocument] = []
    unreadable: list[str] = []
    for file_path in files:
        try:
            text = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            unreadable.append(str(file_path))
            continue
        documents.append(MetricDocument(label=str(file_path), directory=file_path.resolve().parent.name, text=text))
    return documents, unreadable


def parse_documents(documents: Iterable[MetricDocument]) -> ParsedMetrics:
    parsed = ParsedMetrics()
    for document in documents:
        try:
            raw = yaml.safe_load(document.text or "")
        except yaml.YAMLError:
            parsed.unreadable.append(document.label)
            continue
        if isinstance(raw, list):
            entries = raw
        elif isinstance(raw, dict):
            entries = [raw]
        else:
            parsed.unreadable.append(document.label)
            continue

        named = [d for d in entries if isinstance(d, dict) and d.get("name")]
        if not named:
            parsed.unreadable.append(document.label)
            continue

        rows = [_row_from_entry(d, document.directory) for d in named]
        if len(named) < len(entries) or any(row is None for row in rows):
            parsed.unreadable.append(document.label)
        parsed.rows.extend(row for row in rows if row is not None)
    return parsed


def _row_from_entry(data: dict[str, Any], directory: str) -> dict[str, Any] | None:
    name = data["name"]
    category = data.get("category") or directory
    if not category:
        return None
    sql_variants: dict[str, str] = {}
    for key, value in data.items():
        if key.startswith("sql_by_"):
            sql_variants[key[len("sql_") :]] = value
    return {
        "id": f"{category}/{name}",
        "name": name,
        "display_name": data.get("display_name") or readable_name(str(name)),
        "category": category,
        "sql": data.get("sql", ""),
        "description": data.get("description"),
        "type": data.get("type", "sum"),
        "unit": data.get("unit"),
        "grain": data.get("grain", "monthly"),
        "table_name": data.get("table") or data.get("table_name"),
        "tables": data.get("tables"),
        "expression": data.get("expression"),
        "time_column": data.get("time_column"),
        "dimensions": data.get("dimensions"),
        "filters": data.get("filters"),
        "synonyms": data.get("synonyms"),
        "notes": data.get("notes"),
        "sql_variants": sql_variants if sql_variants else None,
        "validation": data.get("validation"),
    }
