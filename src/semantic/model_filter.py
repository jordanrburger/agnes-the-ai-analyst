from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import yaml

from src.semantic.dialect import UNKNOWN_DIALECT_METRICS_KEY
from src.semantic.projection import _is_agnes_vendor

INCLUDE_KEY = "include_models"
EXCLUDE_KEY = "exclude_models"
OBJECTS_KEY = "exclude_objects"
INTERVAL_KEY = "sync_interval_hours"
SETTING_KEYS = (INCLUDE_KEY, EXCLUDE_KEY, OBJECTS_KEY, INTERVAL_KEY)
OBJECT_KINDS = ("datasets", "fields", "metrics", "relationships", "glossary")

DEFAULT_SYNC_INTERVAL_HOURS = 6
SYNC_INTERVAL_CHOICES = (0, 1, 6, 12, 24, 168)
MAX_MODEL_NAMES = 500
MAX_OBJECT_NAMES = 5000
MAX_MODEL_NAME_LENGTH = 200
MAX_OBJECT_NAME_LENGTH = 500

_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_DUMPER = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


class ModelSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class ModelFilter:
    include: frozenset[str] | None
    exclude: frozenset[str]
    objects: dict[str, dict[str, frozenset[str]]] = field(default_factory=dict)

    @property
    def active(self) -> bool:
        return self.include is not None or bool(self.exclude) or bool(self.objects)

    def allows(self, name: str | None) -> bool:
        if name is None:
            return True
        if self.include is not None and name not in self.include:
            return False
        return name not in self.exclude


def _names(value: Any) -> frozenset[str] | None:
    if value is None:
        return None
    return frozenset(str(item) for item in value if isinstance(item, str) and item.strip())


def _objects(value: Any) -> dict[str, dict[str, frozenset[str]]]:
    if not isinstance(value, dict):
        return {}
    out: dict[str, dict[str, frozenset[str]]] = {}
    for model, kinds in value.items():
        if not isinstance(model, str) or not isinstance(kinds, dict):
            continue
        picked = {kind: _names(kinds.get(kind)) or frozenset() for kind in OBJECT_KINDS}
        if any(picked.values()):
            out[model] = picked
    return out


def model_filter(config: dict[str, Any] | None) -> ModelFilter:
    config = config or {}
    return ModelFilter(
        include=_names(config.get(INCLUDE_KEY)),
        exclude=_names(config.get(EXCLUDE_KEY)) or frozenset(),
        objects=_objects(config.get(OBJECTS_KEY)),
    )


def adapter_config(config: dict[str, Any] | None) -> dict[str, Any]:
    return {key: value for key, value in (config or {}).items() if key not in SETTING_KEYS}


def _parse(text: str) -> dict[str, Any] | None:
    try:
        parsed = yaml.load(text, Loader=_LOADER)
    except yaml.YAMLError:
        return None
    return parsed if isinstance(parsed, dict) else None


def document_models(parsed: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(parsed, dict):
        return []
    models = parsed.get("semantic_model")
    if isinstance(models, list):
        return [model for model in models if isinstance(model, dict)]
    if "semantic_model" not in parsed and isinstance(parsed.get("datasets"), list):
        return [parsed]
    return []


def _model_name(model: dict[str, Any]) -> str | None:
    name = model.get("name")
    return name if isinstance(name, str) and name else None


def _agnes_data(ext: Any) -> tuple[dict[str, Any], bool] | None:
    if not isinstance(ext, dict) or not _is_agnes_vendor(ext.get("vendor_name")):
        return None
    raw = ext.get("data")
    if isinstance(raw, dict):
        return raw, False
    data = _safe_json(raw)
    return (data, True) if data else None


_EXTENSION_KEYS = ("custom_extensions", "nonportable_extensions")


def _extensions(obj: dict[str, Any]) -> list[Any]:
    return [ext for key in _EXTENSION_KEYS for ext in obj.get(key) or []]


def _payload(obj: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for ext in _extensions(obj):
        found = _agnes_data(ext)
        if found:
            merged.update(found[0])
    return merged


def _agnes_entries(model: dict[str, Any], key: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for ext in _extensions(model):
        found = _agnes_data(ext)
        stored = found[0].get(key) if found else None
        if isinstance(stored, list):
            entries.extend(entry for entry in stored if isinstance(entry, dict))
    return entries


def _drop_agnes_entries(model: dict[str, Any], key: str, drop: Callable[[dict[str, Any]], bool]) -> None:
    for ext in _extensions(model):
        found = _agnes_data(ext)
        if found is None:
            continue
        data, encoded = found
        entries = data.get(key)
        if not isinstance(entries, list):
            continue
        kept = [entry for entry in entries if not (isinstance(entry, dict) and drop(entry))]
        if len(kept) != len(entries):
            data[key] = kept
            ext["data"] = json.dumps(data, sort_keys=True) if encoded else data


def _expressions(metric: dict[str, Any]) -> list[str]:
    if isinstance(metric.get("sql"), str):
        return [metric["sql"]]
    expression = metric.get("expression")
    if isinstance(expression, str):
        return [expression]
    dialects = expression.get("dialects") if isinstance(expression, dict) else None
    return [d["expression"] for d in dialects or [] if isinstance(d, dict) and isinstance(d.get("expression"), str)]


_PART = r'(?:"([^"]+)"|`([^`]+)`|([A-Za-z_][\w$]*))'
_QUALIFIED = re.compile(r"(?<![\w.\"`])" + _PART + r"\s*\.\s*" + _PART)
_STRING = re.compile(r"'(?:[^']|'')*'")
_IDENTIFIER = re.compile(r'"([^"]+)"|`([^`]+)`|(?<![\w$.])([A-Za-z_][\w$]*)(?!\s*\()')


@dataclass(frozen=True)
class _Datasets:
    by_source: dict[str, str]
    by_name: dict[str, str]
    fields: dict[str, frozenset[str]]


def _dataset_index(datasets: list[dict[str, Any]]) -> _Datasets:
    named = [d for d in datasets if d.get("name")]
    return _Datasets(
        by_source={d["source"]: str(d["name"]) for d in named if isinstance(d.get("source"), str)},
        by_name={str(d["name"]).casefold(): str(d["name"]) for d in named},
        fields={
            str(d["name"]).casefold(): frozenset(
                str(f["name"]).casefold() for f in d.get("fields") or [] if isinstance(f, dict) and f.get("name")
            )
            for d in named
        },
    )


def _bound_dataset(metric: dict[str, Any], index: _Datasets, home: str | None = None) -> str | None:
    payload = _payload(metric)
    for key in ("dataset", "table"):
        bound = payload.get(key) or metric.get(key)
        if not isinstance(bound, str) or not bound:
            continue
        if bound in index.by_source:
            return index.by_source[bound].casefold()
        if bound.casefold() in index.by_name:
            return bound.casefold()
    return home.casefold() if home else None


def metric_refs(
    metric: dict[str, Any], index: _Datasets, home: str | None = None
) -> tuple[set[str], set[tuple[str, str]]]:
    datasets: set[str] = set()
    fields: set[tuple[str, str]] = set()
    bound = _bound_dataset(metric, index, home)
    if bound is not None:
        datasets.add(bound)
    for text in _expressions(metric):
        text = _STRING.sub(" ", text)
        for match in _QUALIFIED.finditer(text):
            dataset = next(group for group in match.groups()[:3] if group is not None)
            column = next(group for group in match.groups()[3:] if group is not None)
            datasets.add(dataset.casefold())
            fields.add((dataset.casefold(), column.casefold()))
        if bound is None:
            continue
        columns = index.fields.get(bound, frozenset())
        for match in _IDENTIFIER.finditer(_QUALIFIED.sub(" ", text)):
            word = next(group for group in match.groups() if group is not None).casefold()
            if word in columns:
                fields.add((bound, word))
    return datasets, fields


@dataclass
class _Cut:
    datasets: set[str]
    fields: set[tuple[str, str]]
    index: _Datasets


def _metric_cut(metric: dict[str, Any], cut: _Cut, home: str | None = None) -> bool:
    datasets, fields = metric_refs(metric, cut.index, home)
    if datasets & {name.casefold() for name in cut.datasets}:
        return True
    return bool(fields & {(ds.casefold(), col.casefold()) for ds, col in cut.fields})


def _relationship_cut(rel: dict[str, Any], cut: _Cut) -> bool:
    if rel.get("from") in cut.datasets or rel.get("to") in cut.datasets:
        return True
    pairs = [(rel.get("from"), c) for c in rel.get("from_columns") or []]
    pairs += [(rel.get("to"), c) for c in rel.get("to_columns") or []]
    return any(pair in cut.fields for pair in pairs)


def prune_model(model: dict[str, Any], excluded: dict[str, frozenset[str]]) -> dict[str, list[str]]:
    datasets_out = excluded.get("datasets", frozenset())
    fields_out = excluded.get("fields", frozenset())
    datasets = [d for d in model.get("datasets") or [] if isinstance(d, dict)]
    cut = _Cut(
        datasets={str(d["name"]) for d in datasets if d.get("name") in datasets_out},
        fields=set(),
        index=_dataset_index(datasets),
    )
    removed: dict[str, list[str]] = {kind: [] for kind in OBJECT_KINDS}
    kept_datasets = []
    for dataset in datasets:
        name = str(dataset.get("name"))
        if name in cut.datasets:
            removed["datasets"].append(name)
            continue
        fields = [f for f in dataset.get("fields") or [] if isinstance(f, dict)]
        dropped = [str(f.get("name")) for f in fields if f"{name}.{f.get('name')}" in fields_out]
        if dropped:
            dataset["fields"] = [f for f in fields if f.get("name") not in dropped]
            cut.fields.update((name, col) for col in dropped)
            removed["fields"].extend(f"{name}.{col}" for col in dropped)
        kept_datasets.append(dataset)
    model["datasets"] = kept_datasets

    metrics_out = excluded.get("metrics", frozenset())

    def cut_metric(metric: dict[str, Any], home: str | None = None) -> bool:
        if metric.get("name") in metrics_out or _metric_cut(metric, cut, home):
            removed["metrics"].append(str(metric.get("name")))
            return True
        return False

    if isinstance(model.get("metrics"), list):
        model["metrics"] = [m for m in model["metrics"] if not (isinstance(m, dict) and cut_metric(m))]
    for dataset in kept_datasets:
        home = str(dataset.get("name"))
        if isinstance(dataset.get("metrics"), list):
            dataset["metrics"] = [m for m in dataset["metrics"] if not (isinstance(m, dict) and cut_metric(m, home))]
    _drop_agnes_entries(model, UNKNOWN_DIALECT_METRICS_KEY, cut_metric)

    relationships_out = excluded.get("relationships", frozenset())
    if isinstance(model.get("relationships"), list):
        kept_relationships = []
        for rel in model["relationships"]:
            if isinstance(rel, dict) and (rel.get("name") in relationships_out or _relationship_cut(rel, cut)):
                removed["relationships"].append(str(rel.get("name")))
                continue
            kept_relationships.append(rel)
        model["relationships"] = kept_relationships

    terms_out = excluded.get("glossary", frozenset())

    def cut_term(entry: dict[str, Any]) -> bool:
        if entry.get("term") in terms_out:
            removed["glossary"].append(str(entry.get("term")))
            return True
        return False

    if terms_out:
        _drop_agnes_entries(model, "glossary", cut_term)
    return removed


def _definition_count(model: dict[str, Any]) -> int:
    metrics = [m for m in model.get("metrics") or [] if isinstance(m, dict)]
    metrics += [m for d in model.get("datasets") or [] if isinstance(d, dict) for m in d.get("metrics") or []]
    return len(metrics) + len(_agnes_entries(model, UNKNOWN_DIALECT_METRICS_KEY)) + len(_glossary_terms(model))


@dataclass
class SplitResult:
    kept: list[str] = field(default_factory=list)
    identities: list[str | None] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    changed: bool = False
    definitions_removed: bool = False


def split_documents(documents: Iterable[str], flt: ModelFilter) -> SplitResult:
    from src.semantic.document_validation import validate_document

    result = SplitResult()
    for text in documents:
        parsed = _parse(text) if flt.active else None
        models = document_models(parsed)
        if not models or not validate_document(text).ok:
            result.kept.append(text)
            result.identities.append(None)
            continue
        changed = False
        survivors = []
        for model in models:
            name = _model_name(model)
            excluded = flt.objects.get(name or "")
            if flt.allows(name) and excluded:
                removed = prune_model(model, excluded)
                if any(removed.values()):
                    changed = True
                    result.definitions_removed |= bool(removed["metrics"] or removed["glossary"])
            if flt.allows(name) and model.get("datasets"):
                survivors.append(model)
                continue
            changed = True
            result.skipped.append(name or "")
            result.definitions_removed |= _definition_count(model) > 0
        result.changed |= changed
        if not survivors:
            continue
        if not changed:
            result.kept.append(text)
            result.identities.append(None)
            continue
        first = _model_name(models[0])
        if parsed is not models[0] or len(models) > 1:
            parsed["semantic_model"] = survivors  # type: ignore[index]
        result.kept.append(yaml.dump(parsed, Dumper=_DUMPER, sort_keys=False, allow_unicode=True))
        result.identities.append(first if survivors[0] is not models[0] else None)
    return result


def _named(items: Any) -> list[str]:
    return [str(item.get("name")) for item in items or [] if isinstance(item, dict) and item.get("name")]


def _safe_json(raw: Any) -> dict[str, Any]:
    try:
        data = json.loads(raw or "")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _glossary_terms(model: dict[str, Any]) -> list[str]:
    return [str(entry["term"]) for entry in _agnes_entries(model, "glossary") if entry.get("term")]


def _describe_metric(
    metric: dict[str, Any], index: _Datasets, columns: dict[tuple[str, str], str], home: str | None = None
) -> dict[str, Any]:
    datasets, fields = metric_refs(metric, index, home)
    return {
        "name": str(metric.get("name")),
        "reads_datasets": sorted(index.by_name[d] for d in datasets if d in index.by_name),
        "reads_fields": sorted(columns[f] for f in fields if f in columns),
    }


def _describe_model(model: dict[str, Any], flt: ModelFilter) -> dict[str, Any]:
    name = _model_name(model)
    datasets = [d for d in model.get("datasets") or [] if isinstance(d, dict) and d.get("name")]
    index = _dataset_index(datasets)
    columns = {
        (str(d["name"]).casefold(), str(f["name"]).casefold()): f"{d['name']}.{f['name']}"
        for d in datasets
        for f in d.get("fields") or []
        if isinstance(f, dict) and f.get("name")
    }

    def metrics(items: Any, home: str | None = None) -> list[dict[str, Any]]:
        return [_describe_metric(m, index, columns, home) for m in items or [] if isinstance(m, dict) and m.get("name")]

    excluded = flt.objects.get(name or "", {})
    removed = prune_model(copy.deepcopy(model), excluded) if excluded else {kind: [] for kind in OBJECT_KINDS}
    every_table_out = bool(datasets) and len(set(removed["datasets"])) >= len(datasets)
    return {
        "name": name,
        "description": model.get("description") if isinstance(model.get("description"), str) else None,
        "valid": True,
        "selected": flt.allows(name) and not every_table_out,
        "datasets": [
            {
                "name": str(d["name"]),
                "source": d.get("source") if isinstance(d.get("source"), str) else None,
                "fields": _named(d.get("fields")),
                "metrics": metrics(d.get("metrics"), str(d["name"])),
            }
            for d in datasets
        ],
        "metrics": metrics(model.get("metrics")) + metrics(_agnes_entries(model, UNKNOWN_DIALECT_METRICS_KEY)),
        "relationships": [
            {
                "name": str(r.get("name")),
                "from": str(r.get("from")),
                "to": str(r.get("to")),
                "from_columns": [str(c) for c in r.get("from_columns") or []],
                "to_columns": [str(c) for c in r.get("to_columns") or []],
            }
            for r in model.get("relationships") or []
            if isinstance(r, dict) and r.get("name")
        ],
        "glossary": _glossary_terms(model),
        "excluded": {kind: sorted(excluded.get(kind, frozenset())) for kind in OBJECT_KINDS},
        "removed": {kind: sorted(set(items)) for kind, items in removed.items()},
    }


def describe_document(text: str, flt: ModelFilter) -> list[dict[str, Any]]:
    from src.semantic.document_validation import validate_document

    models = document_models(_parse(text))
    if not models or not validate_document(text).ok:
        return [{"name": None, "valid": False}]
    return [_describe_model(model, flt) for model in models]


def _clean_names(field: str, value: Any) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ModelSettingsError(f"{field} must be a list of model names")
    names = sorted({item.strip() for item in value if item.strip()})
    if len(names) > MAX_MODEL_NAMES:
        raise ModelSettingsError(f"{field} takes at most {MAX_MODEL_NAMES} model names")
    if any(len(name) > MAX_MODEL_NAME_LENGTH for name in names):
        raise ModelSettingsError(f"a model name in {field} is longer than {MAX_MODEL_NAME_LENGTH} characters")
    return names


def _clean_objects(value: Any) -> dict[str, dict[str, list[str]]] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ModelSettingsError(f"{OBJECTS_KEY} must map a model name to the objects it leaves out")
    out: dict[str, dict[str, list[str]]] = {}
    total = 0
    for model, kinds in value.items():
        if not isinstance(model, str) or not model.strip() or len(model) > MAX_MODEL_NAME_LENGTH:
            raise ModelSettingsError(f"{OBJECTS_KEY} has an invalid model name")
        if not isinstance(kinds, dict) or set(kinds) - set(OBJECT_KINDS):
            allowed = ", ".join(OBJECT_KINDS)
            raise ModelSettingsError(f"{OBJECTS_KEY}[{model!r}] takes only: {allowed}")
        picked: dict[str, list[str]] = {}
        for kind, names in kinds.items():
            if not isinstance(names, list) or not all(isinstance(item, str) for item in names):
                raise ModelSettingsError(f"{OBJECTS_KEY}[{model!r}].{kind} must be a list of names")
            cleaned = sorted({item.strip() for item in names if item.strip()})
            if any(len(item) > MAX_OBJECT_NAME_LENGTH for item in cleaned):
                raise ModelSettingsError(f"a name in {OBJECTS_KEY}[{model!r}].{kind} is too long")
            if cleaned:
                picked[kind] = cleaned
                total += len(cleaned)
        if picked:
            out[model.strip()] = picked
    if total > MAX_OBJECT_NAMES:
        raise ModelSettingsError(f"{OBJECTS_KEY} takes at most {MAX_OBJECT_NAMES} names in all")
    return out


def apply_settings(config: dict[str, Any] | None, settings: dict[str, Any]) -> dict[str, Any]:
    merged = dict(config or {})
    for key in (INCLUDE_KEY, EXCLUDE_KEY):
        if key not in settings:
            continue
        names = _clean_names(key, settings[key])
        if names is None or (key == EXCLUDE_KEY and not names):
            merged.pop(key, None)
        else:
            merged[key] = names
    if OBJECTS_KEY in settings:
        objects = _clean_objects(settings[OBJECTS_KEY])
        if objects:
            merged[OBJECTS_KEY] = objects
        else:
            merged.pop(OBJECTS_KEY, None)
    if INTERVAL_KEY in settings:
        hours = settings[INTERVAL_KEY]
        if hours is None:
            merged.pop(INTERVAL_KEY, None)
        elif isinstance(hours, bool) or not isinstance(hours, int) or hours not in SYNC_INTERVAL_CHOICES:
            choices = ", ".join(str(choice) for choice in SYNC_INTERVAL_CHOICES)
            raise ModelSettingsError(f"{INTERVAL_KEY} must be one of {choices} (0 = manual sync only)")
        else:
            merged[INTERVAL_KEY] = hours
    return merged


def sync_interval_hours(config: dict[str, Any] | None) -> int:
    hours = (config or {}).get(INTERVAL_KEY)
    if isinstance(hours, int) and not isinstance(hours, bool) and hours >= 0:
        return hours
    return DEFAULT_SYNC_INTERVAL_HOURS


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def not_due_reason(source: dict[str, Any], now: datetime | None = None) -> str | None:
    hours = sync_interval_hours(source.get("config"))
    if hours == 0:
        return "Manual sync only."
    if source.get("last_sync_status") != "ok":
        return None
    last = _as_datetime(source.get("last_sync_at"))
    if last is None:
        return None
    due_at = last + timedelta(hours=hours) - timedelta(minutes=5)
    if (now or datetime.now(UTC)) >= due_at:
        return None
    return f"Syncs every {hours} h; next sync after {due_at.isoformat(timespec='minutes')}."
