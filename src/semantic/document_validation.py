"""Validation of Apache Ossie semantic-model documents.

The JSON schema in ``schema/osi-schema.json`` is vendored from the upstream
Apache Ossie repository (incubating) and pinned deliberately: the project
describes its pre-release schema as mutable, so an upgrade is a reviewed
change with its own test run, never an implicit dependency bump.

Vendored from apache/ossie @ 88e0011148283302c9a04cd0287e00e0b9d87354
(``core-spec/osi-schema.json`` and ``tests/fixtures/ossie/tpcds_semantic_model.yaml``
were fetched from this same commit so the vendored example is guaranteed to
validate against the vendored schema).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

_SCHEMA_DIR = Path(__file__).parent / "schema"
SPEC_VERSION: str = (_SCHEMA_DIR / "VERSION").read_text().strip()
SPEC_VERSION_0_3 = "0.3.0.dev0"
TRANSLATOR_VERSION = 1
_SCHEMA: dict[str, Any] = json.loads((_SCHEMA_DIR / "osi-schema.json").read_text())
_VALIDATOR = Draft202012Validator(_SCHEMA)
_SCHEMA_0_3: dict[str, Any] = json.loads((_SCHEMA_DIR / "ossie-schema-0.3.0.json").read_text())
_VALIDATOR_0_3 = Draft202012Validator(_SCHEMA_0_3)


@dataclass
class ValidationResult:
    ok: bool
    spec_version: str = SPEC_VERSION
    errors: list[str] = field(default_factory=list)
    parsed: dict[str, Any] | None = None


def get_schema_defs() -> dict[str, Any]:
    """The vendored schema's ``$defs`` bag (``Dataset``, ``Metric``,
    ``Relationship``, ...).

    The single read point for anything that needs to introspect the schema
    itself rather than validate a document against it -- e.g.
    ``src.semantic_context.get_semantic_schema``. Returns the module-level
    parsed schema directly (not a copy): callers must treat it as read-only,
    same contract as every other in-process constant this module exposes.
    """
    return _SCHEMA_0_3["$defs"] if ossie_0_3_enabled() else _SCHEMA["$defs"]


def ossie_0_3_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("semantic_ossie_0_3"))


def accepted_versions(accept_all: bool = False) -> tuple[str, ...]:
    return (SPEC_VERSION, SPEC_VERSION_0_3) if accept_all or ossie_0_3_enabled() else (SPEC_VERSION,)


def current_spec_version() -> str:
    return SPEC_VERSION_0_3 if ossie_0_3_enabled() else SPEC_VERSION


def validate_document(text: str, accept_all_versions: bool = False) -> ValidationResult:
    """Parse and schema-check one Ossie document.

    Never raises on bad input — a malformed document is a result with
    ``ok=False``, because every caller stores the failure rather than
    aborting a whole sync over one bad file.
    """
    try:
        parsed = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return ValidationResult(ok=False, errors=[f"YAML parse error: {exc}"])

    if not isinstance(parsed, dict):
        return ValidationResult(ok=False, errors=["Document root must be a mapping"])

    if accept_all_versions or ossie_0_3_enabled():
        return _validate_versioned(parsed, accept_all_versions)

    errors = _schema_errors(_VALIDATOR, parsed)
    if errors:
        return ValidationResult(ok=False, errors=errors)
    return ValidationResult(ok=True, parsed=parsed)


def _schema_errors(validator: Draft202012Validator, document: Any, prefix: str = "") -> list[str]:
    return sorted(
        f"{prefix}{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
        for e in validator.iter_errors(document)
    )


def _version_error(declared: Any, accept_all: bool) -> str:
    accepted = ", ".join(accepted_versions(accept_all))
    shown = "no version" if declared is None else repr(declared)
    return f"version: this instance accepts {accepted}; the document declares {shown}"


def _lift_dataset_metrics(model: dict[str, Any], prefix: str = "") -> tuple[dict[str, Any], list[str]]:
    taken = {m.get("name") for m in model.get("metrics") or [] if isinstance(m, dict)}
    lifted: list[dict[str, Any]] = []
    errors: list[str] = []
    datasets: list[Any] = []
    for d_index, dataset in enumerate(model.get("datasets") or []):
        for m_index, metric in enumerate(dataset.get("metrics") or []):
            name = metric.get("name")
            if name in taken and dataset.get("name"):
                name = f"{dataset['name']}_{name}"
            if name in taken:
                errors.append(
                    f"{prefix}datasets/{d_index}/metrics/{m_index}: metric {metric.get('name')!r} is already "
                    "defined on the model or another dataset and cannot be told apart; give it a unique name"
                )
                continue
            taken.add(name)
            lifted.append(_with_dataset_binding({**metric, "name": name}, dataset))
        datasets.append({k: v for k, v in dataset.items() if k != "metrics"})
    out = {**model, "datasets": datasets}
    if lifted:
        out["metrics"] = [*(model.get("metrics") or []), *lifted]
    return out, errors


def _with_dataset_binding(metric: dict[str, Any], dataset: dict[str, Any]) -> dict[str, Any]:
    binding = dataset.get("source") or dataset.get("name")
    if not binding:
        return metric
    extension = {"vendor_name": "AGNES", "data": json.dumps({"dataset": binding})}
    return {**metric, "custom_extensions": [extension, *(metric.get("custom_extensions") or [])]}


def _extension_entry(entry: Any) -> Any:
    if isinstance(entry, dict) and not isinstance(entry.get("data"), str) and "data" in entry:
        try:
            data = json.dumps(entry["data"], ensure_ascii=False, allow_nan=False, default=str)
        except (TypeError, ValueError):
            return entry
        return {**entry, "data": data}
    return entry


def _normalize_extensions(node: Any) -> Any:
    if isinstance(node, list):
        return [_normalize_extensions(item) for item in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    carried: list[Any] = []
    for key, value in node.items():
        if key == "nonportable_extensions" and isinstance(value, list):
            carried.extend(_extension_entry(entry) for entry in value)
        elif key == "custom_extensions":
            out[key] = value
        else:
            out[key] = _normalize_extensions(value)
    if carried:
        out["custom_extensions"] = [*(out.get("custom_extensions") or []), *carried]
    return out


def _validate_versioned(parsed: dict[str, Any], accept_all: bool = False) -> ValidationResult:
    declared = parsed.get("version")
    if declared == SPEC_VERSION and "semantic_model" not in parsed and "datasets" in parsed:
        declared = SPEC_VERSION_0_3
    if declared == SPEC_VERSION:
        errors = _schema_errors(_VALIDATOR, parsed)
        if errors:
            return ValidationResult(ok=False, spec_version=declared, errors=errors)
        return ValidationResult(ok=True, spec_version=declared, parsed=parsed)
    if declared != SPEC_VERSION_0_3:
        return ValidationResult(ok=False, errors=[_version_error(declared, accept_all)])

    if "semantic_model" not in parsed:
        parsed = _normalize_extensions(parsed)
        errors = _schema_errors(_VALIDATOR_0_3, {**parsed, "version": declared})
        if errors:
            return ValidationResult(ok=False, spec_version=declared, errors=errors)
        model, lift_errors = _lift_dataset_metrics({k: v for k, v in parsed.items() if k != "version"})
        if lift_errors:
            return ValidationResult(ok=False, spec_version=declared, errors=sorted(lift_errors))
        return ValidationResult(ok=True, spec_version=declared, parsed={"version": declared, "semantic_model": [model]})

    if not accept_all:
        return ValidationResult(
            ok=False,
            spec_version=declared,
            errors=["<root>: a 0.3.0.dev0 document is one model at the root, not a 'semantic_model' list"],
        )
    models = parsed.get("semantic_model")
    extra = sorted(set(parsed) - {"version", "semantic_model"})
    errors = [f"<root>: unexpected key {key!r}" for key in extra]
    if not isinstance(models, list) or not models or not all(isinstance(m, dict) for m in models):
        errors.append("semantic_model: must be a non-empty list of models")
    else:
        lifted_models: list[dict[str, Any]] = []
        for index, model in enumerate(models):
            model = _normalize_extensions(model)
            prefix = f"semantic_model/{index}/"
            schema_errors = _schema_errors(_VALIDATOR_0_3, {"version": declared, **model}, prefix)
            errors.extend(schema_errors)
            if not schema_errors:
                lifted, lift_errors = _lift_dataset_metrics(model, prefix)
                errors.extend(lift_errors)
                lifted_models.append(lifted)
    if errors:
        return ValidationResult(ok=False, spec_version=declared, errors=sorted(errors))
    return ValidationResult(
        ok=True, spec_version=declared, parsed={"version": declared, "semantic_model": lifted_models}
    )
