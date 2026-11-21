from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import yaml

from src.sql_ident import quote_ident

SPEC_VERSION = "0.3.0.dev0"
AGNES_VENDOR = "AGNES"
STASH_VERSION = 1
SOURCE_PREFIX = "powerbi:"
GENERATED_TABLE_PREFIXES = ("LocalDateTable_", "DateTableTemplate_")
DATA_TYPES = {
    "string": "String",
    "int64": "Integer",
    "double": "Float",
    "decimal": "Decimal",
    "boolean": "Boolean",
    "dateTime": "DateTime",
    "binary": "Opaque",
    "variant": "Opaque",
    "unknown": "Opaque",
}
COLUMN_STASH_KEYS = ("isHidden", "formatString", "summarizeBy", "sortByColumn", "displayFolder", "dataCategory")
MEASURE_STASH_KEYS = ("isHidden", "formatString", "displayFolder", "dataCategory")


class PowerBiModelError(ValueError):
    pass


@dataclass
class ConvertResult:
    document: dict[str, Any]
    notes: list[str] = field(default_factory=list)

    def to_yaml(self) -> str:
        return yaml.safe_dump(self.document, sort_keys=False, allow_unicode=True, width=120)


def _text(value: Any) -> str:
    if isinstance(value, list):
        return "\n".join(str(line) for line in value)
    return value if isinstance(value, str) else ""


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _text(item) if key.lower().endswith("expression") and isinstance(item, list) else _plain(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def _stash(payload: dict[str, Any]) -> dict[str, str]:
    return {"vendor_name": AGNES_VENDOR, "data": json.dumps({"_v": STASH_VERSION, **payload}, sort_keys=True)}


def _model_of(parsed: Any) -> tuple[dict[str, Any], str | None]:
    if not isinstance(parsed, dict):
        raise PowerBiModelError("a TMSL model must be a JSON object")
    name = parsed.get("name") if isinstance(parsed.get("name"), str) else None
    node: Any = parsed
    for key in ("createOrReplace", "database"):
        if isinstance(node, dict) and isinstance(node.get(key), dict):
            node = node[key]
            name = node.get("name") if isinstance(node.get("name"), str) else name
    if isinstance(node, dict) and isinstance(node.get("model"), dict):
        return node["model"], name
    if isinstance(node, dict) and isinstance(node.get("tables"), list):
        return node, name
    raise PowerBiModelError("no model with tables found in the TMSL document")


def _picked(source: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: source[key] for key in keys if source.get(key) not in (None, "", False)}


def _excluded_reason(table: dict[str, Any]) -> str | None:
    name = str(table.get("name") or "")
    if table.get("isPrivate"):
        return "private"
    if name.startswith(GENERATED_TABLE_PREFIXES):
        return "auto_date_table"
    if table.get("calculationGroup") is not None:
        return "calculation_group"
    return None


def _field(column: dict[str, Any]) -> dict[str, Any]:
    name = str(column["name"])
    if column.get("type") == "calculated":
        expression = {"dialects": [{"dialect": "DAX", "expression": _text(column.get("expression")) or name}]}
    else:
        expression = {
            "dialects": [{"dialect": "ANSI_SQL", "expression": quote_ident(str(column.get("sourceColumn") or name))}]
        }
    out: dict[str, Any] = {"name": name, "expression": expression}
    datatype = DATA_TYPES.get(str(column.get("dataType") or ""))
    if datatype:
        out["datatype"] = datatype
    if datatype == "DateTime":
        out["dimension"] = {"is_time": True}
    if column.get("description"):
        out["description"] = str(column["description"])
    stash = _picked(column, COLUMN_STASH_KEYS)
    if stash:
        out["custom_extensions"] = [_stash({"powerbi": stash})]
    return out


def _dataset(table: dict[str, Any]) -> dict[str, Any]:
    name = str(table["name"])
    fields = [
        _field(column)
        for column in table.get("columns") or []
        if isinstance(column, dict) and column.get("name") and column.get("type") != "rowNumber"
    ]
    powerbi: dict[str, Any] = _picked(table, ("isHidden", "dataCategory", "description"))
    powerbi.pop("description", None)
    powerbi["table"] = name
    for key in ("partitions", "hierarchies"):
        if table.get(key):
            powerbi[key] = _plain(table[key])
    dataset: dict[str, Any] = {"name": name, "source": f"{SOURCE_PREFIX}{name}"}
    if table.get("description"):
        dataset["description"] = str(table["description"])
    if fields:
        dataset["fields"] = fields
    dataset["custom_extensions"] = [_stash({"powerbi": powerbi})]
    return dataset


def _metrics(
    table: dict[str, Any], taken: set[str], notes: list[str], skipped: list[dict[str, str]]
) -> list[dict[str, Any]]:
    table_name = str(table["name"])
    metrics: list[dict[str, Any]] = []
    for measure in table.get("measures") or []:
        if not isinstance(measure, dict) or not measure.get("name"):
            continue
        expression = _text(measure.get("expression")).strip()
        name = str(measure["name"])
        if not expression:
            notes.append(f"measure {name!r} on {table_name!r} has no expression and was skipped")
            skipped.append({"name": name, "dataset": table_name})
            continue
        if name in taken:
            renamed = f"{name} ({table_name})"
            notes.append(f"measure {name!r} on {table_name!r} repeats a measure name and was renamed {renamed!r}")
            name = renamed
        taken.add(name)
        metric: dict[str, Any] = {
            "name": name,
            "expression": {"dialects": [{"dialect": "DAX", "expression": expression}]},
        }
        if measure.get("description"):
            metric["description"] = str(measure["description"])
        datatype = DATA_TYPES.get(str(measure.get("dataType") or ""))
        if datatype:
            metric["datatype"] = datatype
        powerbi = _picked(measure, MEASURE_STASH_KEYS)
        if measure.get("kpi"):
            powerbi["kpi"] = _plain(measure["kpi"])
        metric["custom_extensions"] = [_stash({"dataset": table_name, "powerbi": powerbi})]
        metrics.append(metric)
    return metrics


def _relationship_problem(rel: dict[str, Any], included: set[str]) -> str | None:
    if rel.get("isActive") is False:
        return "inactive"
    if rel.get("fromCardinality", "many") == "many" and rel.get("toCardinality", "one") == "many":
        return "many_to_many"
    if rel.get("fromTable") not in included or rel.get("toTable") not in included:
        return "table_not_modelled"
    return None


def _relationships(model: dict[str, Any], included: set[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    modelled: list[dict[str, Any]] = []
    left_out: list[dict[str, Any]] = []
    for rel in model.get("relationships") or []:
        if not isinstance(rel, dict) or not all(rel.get(k) for k in ("fromTable", "fromColumn", "toTable", "toColumn")):
            continue
        problem = _relationship_problem(rel, included)
        if problem:
            left_out.append({"reason": problem, **_plain(rel)})
            continue
        name = str(rel.get("name") or f"{rel['fromTable']}_{rel['fromColumn']}_to_{rel['toTable']}_{rel['toColumn']}")
        out: dict[str, Any] = {
            "name": name,
            "from": str(rel["fromTable"]),
            "to": str(rel["toTable"]),
            "from_columns": [str(rel["fromColumn"])],
            "to_columns": [str(rel["toColumn"])],
        }
        stash = _picked(rel, ("crossFilteringBehavior", "securityFilteringBehavior", "joinOnDateBehavior"))
        if stash:
            out["custom_extensions"] = [_stash({"powerbi": stash})]
        modelled.append(out)
    return modelled, left_out


def _model_stash(
    model: dict[str, Any],
    excluded: list[dict[str, str]],
    left_out: list[dict[str, Any]],
    skipped_measures: list[dict[str, str]],
) -> dict[str, Any]:
    powerbi: dict[str, Any] = {}
    for key in ("roles", "perspectives", "expressions", "queryGroups"):
        if model.get(key):
            powerbi[key] = _plain(model[key])
    if model.get("cultures"):
        powerbi["cultures"] = [c.get("name") for c in model["cultures"] if isinstance(c, dict) and c.get("name")]
    for key in ("culture", "defaultMode"):
        if model.get(key):
            powerbi[key] = model[key]
    if excluded:
        powerbi["excluded_tables"] = excluded
    if left_out:
        powerbi["relationships_not_modelled"] = left_out
    if skipped_measures:
        powerbi["measures_skipped"] = skipped_measures
    return powerbi


def convert_tmsl(text: str, name: str | None = None) -> ConvertResult:
    try:
        return _convert(json.loads(text.lstrip("\ufeff")), name)
    except json.JSONDecodeError as exc:
        raise PowerBiModelError(f"the model is not valid JSON: {exc.msg}") from exc
    except RecursionError as exc:
        raise PowerBiModelError("the model is nested too deeply") from exc


def _convert(parsed: Any, name: str | None) -> ConvertResult:
    model, declared_name = _model_of(parsed)
    notes: list[str] = []
    datasets: list[dict[str, Any]] = []
    metrics: list[dict[str, Any]] = []
    excluded: list[dict[str, str]] = []
    skipped_measures: list[dict[str, str]] = []
    taken: set[str] = set()
    for table in model.get("tables") or []:
        if not isinstance(table, dict) or not table.get("name"):
            continue
        reason = _excluded_reason(table)
        if reason:
            excluded.append({"name": str(table["name"]), "reason": reason})
            continue
        datasets.append(_dataset(table))
        metrics.extend(_metrics(table, taken, notes, skipped_measures))
    if not datasets:
        raise PowerBiModelError("the model has no tables Agnes can describe")
    relationships, left_out = _relationships(model, {d["name"] for d in datasets})
    for skipped in left_out:
        notes.append(
            f"relationship {skipped.get('name') or skipped.get('fromTable')!r} is {skipped['reason']} "
            "and is not offered as a join"
        )
    document: dict[str, Any] = {"version": SPEC_VERSION, "name": name or declared_name or "powerbi_model"}
    if model.get("description"):
        document["description"] = str(model["description"])
    document["datasets"] = datasets
    if relationships:
        document["relationships"] = relationships
    if metrics:
        document["metrics"] = metrics
    stash = _model_stash(model, excluded, left_out, skipped_measures)
    if stash:
        document["custom_extensions"] = [_stash({"powerbi": stash})]
    return ConvertResult(document=document, notes=notes)
