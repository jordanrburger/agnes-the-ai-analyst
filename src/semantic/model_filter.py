"""Which of a source's upstream models a sync imports, and how often the sweep syncs it.

Both settings live in the source's ``config`` beside the transport keys, are
written through ``POST``/``PUT /api/admin/semantic-sources`` as top-level fields,
and are stripped before the config reaches an adapter.

``include_models``: when set, only these model names are imported.
``exclude_models``: these model names are never imported.
A model a filter leaves out is treated like a model upstream no longer has: the
sync prunes it, so it stays gone.

``exclude_objects``: per model name, the datasets, fields (``dataset.field``),
metrics, relationships and glossary terms left out of the stored document. A
left-out dataset takes the relationships that join it and the metrics that read
it along; a left-out field takes the relationships that join on it and the
metrics that read it as ``dataset.field``.

``sync_interval_hours``: how often the scheduled sweep syncs the source; ``0``
means only a manual sync runs it. Unset means :data:`DEFAULT_SYNC_INTERVAL_HOURS`.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import yaml

from src.semantic.projection import _agnes_payload, _is_agnes_vendor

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


def _first_model(parsed: dict[str, Any] | None) -> dict[str, Any] | None:
    models = (parsed or {}).get("semantic_model")
    if not isinstance(models, list) or not models or not isinstance(models[0], dict):
        return None
    return models[0]


def document_model_name(text: str) -> str | None:
    name = (_first_model(_parse(text)) or {}).get("name")
    return name if isinstance(name, str) and name else None


def _expressions(metric: dict[str, Any]) -> list[str]:
    expression = metric.get("expression")
    if isinstance(expression, str):
        return [expression]
    dialects = expression.get("dialects") if isinstance(expression, dict) else None
    return [d["expression"] for d in dialects or [] if isinstance(d, dict) and isinstance(d.get("expression"), str)]


_PART = r'(?:"([^"]+)"|`([^`]+)`|([A-Za-z_][\w$]*))'
_QUALIFIED = re.compile(r"(?<![\w.\"`])" + _PART + r"\s*\.\s*" + _PART)


def metric_refs(metric: dict[str, Any], source_to_dataset: dict[str, str]) -> tuple[set[str], set[tuple[str, str]]]:
    datasets: set[str] = set()
    fields: set[tuple[str, str]] = set()
    for text in _expressions(metric):
        for match in _QUALIFIED.finditer(text):
            dataset = next(group for group in match.groups()[:3] if group is not None)
            column = next(group for group in match.groups()[3:] if group is not None)
            datasets.add(dataset.casefold())
            fields.add((dataset.casefold(), column.casefold()))
    bound = _agnes_payload(metric).get("dataset")
    if isinstance(bound, str) and bound in source_to_dataset:
        datasets.add(source_to_dataset[bound].casefold())
    return datasets, fields


@dataclass
class _Cut:
    datasets: set[str]
    fields: set[tuple[str, str]]
    source_to_dataset: dict[str, str]


def _metric_cut(metric: dict[str, Any], cut: _Cut) -> bool:
    datasets, fields = metric_refs(metric, cut.source_to_dataset)
    if datasets & {name.casefold() for name in cut.datasets}:
        return True
    return bool(fields & {(ds.casefold(), col.casefold()) for ds, col in cut.fields})


def _relationship_cut(rel: dict[str, Any], cut: _Cut) -> bool:
    if rel.get("from") in cut.datasets or rel.get("to") in cut.datasets:
        return True
    pairs = [(rel.get("from"), c) for c in rel.get("from_columns") or []]
    pairs += [(rel.get("to"), c) for c in rel.get("to_columns") or []]
    return any(pair in cut.fields for pair in pairs)


def _source_map(datasets: list[dict[str, Any]]) -> dict[str, str]:
    return {d["source"]: str(d.get("name")) for d in datasets if isinstance(d.get("source"), str) and d.get("name")}


def _prune_glossary(model: dict[str, Any], terms: frozenset[str]) -> list[str]:
    removed: list[str] = []
    if not terms:
        return removed
    for ext in model.get("custom_extensions") or []:
        if not isinstance(ext, dict) or not _is_agnes_vendor(ext.get("vendor_name")):
            continue
        try:
            data = json.loads(ext.get("data") or "")
        except (TypeError, ValueError):
            continue
        glossary = data.get("glossary") if isinstance(data, dict) else None
        if not isinstance(glossary, list):
            continue
        kept = [g for g in glossary if not (isinstance(g, dict) and g.get("term") in terms)]
        if len(kept) != len(glossary):
            removed.extend(str(g.get("term")) for g in glossary if isinstance(g, dict) and g.get("term") in terms)
            data["glossary"] = kept
            ext["data"] = json.dumps(data, sort_keys=True)
    return removed


def prune_model(model: dict[str, Any], excluded: dict[str, frozenset[str]]) -> dict[str, list[str]]:
    datasets_out = excluded.get("datasets", frozenset())
    fields_out = excluded.get("fields", frozenset())
    datasets = [d for d in model.get("datasets") or [] if isinstance(d, dict)]
    cut = _Cut(
        datasets={str(d["name"]) for d in datasets if d.get("name") in datasets_out},
        fields=set(),
        source_to_dataset=_source_map(datasets),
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

    def keep_metric(metric: Any) -> bool:
        if not isinstance(metric, dict):
            return True
        if metric.get("name") in metrics_out or _metric_cut(metric, cut):
            removed["metrics"].append(str(metric.get("name")))
            return False
        return True

    if isinstance(model.get("metrics"), list):
        model["metrics"] = [m for m in model["metrics"] if keep_metric(m)]
    for dataset in kept_datasets:
        if isinstance(dataset.get("metrics"), list):
            dataset["metrics"] = [m for m in dataset["metrics"] if keep_metric(m)]

    relationships_out = excluded.get("relationships", frozenset())
    if isinstance(model.get("relationships"), list):
        kept_relationships = []
        for rel in model["relationships"]:
            if isinstance(rel, dict) and (rel.get("name") in relationships_out or _relationship_cut(rel, cut)):
                removed["relationships"].append(str(rel.get("name")))
                continue
            kept_relationships.append(rel)
        model["relationships"] = kept_relationships

    removed["glossary"] = _prune_glossary(model, excluded.get("glossary", frozenset()))
    return removed


def apply_object_exclusions(text: str, excluded: dict[str, frozenset[str]]) -> str:
    parsed = _parse(text)
    model = _first_model(parsed)
    if parsed is None or model is None:
        return text
    if not any(prune_model(model, excluded).values()):
        return text
    return yaml.dump(parsed, Dumper=_DUMPER, sort_keys=False, allow_unicode=True)


def split_documents(documents: Iterable[str], flt: ModelFilter) -> tuple[list[str], list[str]]:
    kept: list[str] = []
    skipped: list[str] = []
    for text in documents:
        if not flt.active:
            kept.append(text)
            continue
        name = document_model_name(text)
        if not flt.allows(name):
            skipped.append(name or "")
            continue
        excluded = flt.objects.get(name or "")
        kept.append(apply_object_exclusions(text, excluded) if excluded else text)
    return kept, skipped


def _named(items: Any) -> list[str]:
    return [str(item.get("name")) for item in items or [] if isinstance(item, dict) and item.get("name")]


def _safe_json(raw: Any) -> dict[str, Any]:
    try:
        data = json.loads(raw or "")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _glossary_terms(model: dict[str, Any]) -> list[str]:
    return [
        str(entry.get("term"))
        for ext in model.get("custom_extensions") or []
        if isinstance(ext, dict) and _is_agnes_vendor(ext.get("vendor_name"))
        for entry in (_safe_json(ext.get("data")).get("glossary") or [])
        if isinstance(entry, dict) and entry.get("term")
    ]


def _describe_metric(
    metric: dict[str, Any], names: dict[str, str], columns: dict[tuple[str, str], str], sources: dict[str, str]
) -> dict[str, Any]:
    datasets, fields = metric_refs(metric, sources)
    return {
        "name": str(metric.get("name")),
        "reads_datasets": sorted(names[d] for d in datasets if d in names),
        "reads_fields": sorted(columns[f] for f in fields if f in columns),
    }


def describe_document(text: str, flt: ModelFilter) -> dict[str, Any]:
    model = _first_model(_parse(text))
    if model is None:
        return {"name": None, "valid": False}
    name = model.get("name") if isinstance(model.get("name"), str) else None
    datasets = [d for d in model.get("datasets") or [] if isinstance(d, dict) and d.get("name")]
    names = {str(d["name"]).casefold(): str(d["name"]) for d in datasets}
    columns = {
        (str(d["name"]).casefold(), str(f["name"]).casefold()): f"{d['name']}.{f['name']}"
        for d in datasets
        for f in d.get("fields") or []
        if isinstance(f, dict) and f.get("name")
    }
    sources = _source_map(datasets)

    def metrics(items: Any) -> list[dict[str, Any]]:
        return [
            _describe_metric(m, names, columns, sources) for m in items or [] if isinstance(m, dict) and m.get("name")
        ]

    excluded = flt.objects.get(name or "", {})
    removed = prune_model(copy.deepcopy(model), excluded) if excluded else {kind: [] for kind in OBJECT_KINDS}
    return {
        "name": name,
        "description": model.get("description") if isinstance(model.get("description"), str) else None,
        "valid": True,
        "selected": flt.allows(name),
        "datasets": [
            {
                "name": str(d["name"]),
                "source": d.get("source") if isinstance(d.get("source"), str) else None,
                "fields": _named(d.get("fields")),
                "metrics": metrics(d.get("metrics")),
            }
            for d in datasets
        ],
        "metrics": metrics(model.get("metrics")),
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
