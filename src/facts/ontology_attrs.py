from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

CONTROLLED_VOCABULARIES_KEY = "controlled_vocabularies"
VOCAB_REF_KEY = "vocab"
NODE_TYPE_SOURCE = "ontology_node_type:"

_AGNES_VENDOR = "agnes"


def _is_scalar(value: Any) -> bool:
    return not isinstance(value, (dict, list)) and value is not None


def vocabulary_values(entry: Any) -> Optional[List[Any]]:
    values = entry.get("values") if isinstance(entry, Mapping) else entry
    if isinstance(values, list) and values and all(_is_scalar(v) for v in values):
        return list(values)
    return None


def resolve_vocabulary_refs(ontology: Mapping[str, Any]) -> Tuple[Dict[str, Any], List[str], List[str]]:
    vocabularies = ontology.get(CONTROLLED_VOCABULARIES_KEY)
    vocabularies = vocabularies if isinstance(vocabularies, Mapping) else {}
    resolved_notes: List[str] = []
    unresolved_notes: List[str] = []
    out = dict(ontology)
    for section in ("node_types", "edge_types"):
        types = ontology.get(section)
        if not isinstance(types, Mapping):
            continue
        new_types: Dict[str, Any] = {}
        for type_name, type_spec in types.items():
            if not isinstance(type_spec, Mapping) or not isinstance(type_spec.get("attrs"), Mapping):
                new_types[type_name] = type_spec
                continue
            new_attrs: Dict[str, Any] = {}
            for attr_name, attr_spec in type_spec["attrs"].items():
                if not isinstance(attr_spec, Mapping) or not attr_spec.get(VOCAB_REF_KEY):
                    new_attrs[attr_name] = attr_spec
                    continue
                ref = str(attr_spec[VOCAB_REF_KEY])
                where = f"{type_name}.{attr_name} -> {ref}"
                if "enum" in attr_spec:
                    new_attrs[attr_name] = {k: v for k, v in attr_spec.items() if k != VOCAB_REF_KEY}
                    resolved_notes.append(where + " (explicit enum kept, reference dropped)")
                    continue
                values = vocabulary_values(vocabularies.get(ref))
                if values is None:
                    new_attrs[attr_name] = attr_spec
                    unresolved_notes.append(where)
                    continue
                spec = dict(attr_spec)
                spec["enum"] = values
                new_attrs[attr_name] = spec
                resolved_notes.append(where)
            spec = dict(type_spec)
            spec["attrs"] = new_attrs
            new_types[type_name] = spec
        out[section] = new_types
    return out, resolved_notes, unresolved_notes


LIST_KEY = "list"


def format_attribute(
    name: Any, type_label: Any = None, allowed: Any = None, description: Any = None, *, is_list: bool = False
) -> str:
    details: List[str] = []
    label = str(type_label).strip() if type_label else ""
    if is_list:
        details.append((f"list of {label}" if label else "list") + ", as a JSON array")
    elif label:
        details.append(label)
    if isinstance(allowed, list) and allowed:
        details.append("one of: " + " | ".join(str(v).strip() for v in allowed))
    line = str(name)
    if details:
        line += f" ({'; '.join(details)})"
    text = " ".join(str(description or "").split())
    if text:
        line += f": {text}"
    return line


def field_type_label(field: Mapping[str, Any], extension: Mapping[str, Any]) -> Optional[str]:
    if extension.get("ontology_type"):
        return str(extension["ontology_type"])
    if field.get("datatype"):
        return str(field["datatype"]).lower()
    return None


def vocabulary_line_prefixes(names: Iterable[str]) -> Tuple[str, ...]:
    prefixes: List[str] = []
    for name in names:
        base = f"{CONTROLLED_VOCABULARIES_KEY}.{name}"
        prefixes.extend((base + ":", base + ".", base + "["))
    return tuple(prefixes)


def agnes_extension(item: Mapping[str, Any]) -> Dict[str, Any]:
    merged: Dict[str, Any] = {}
    for ext in item.get("custom_extensions") or []:
        if not isinstance(ext, Mapping) or str(ext.get("vendor_name") or "").lower() != _AGNES_VENDOR:
            continue
        data = ext.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                continue
        if isinstance(data, Mapping):
            merged.update(data)
    return merged


def _node_datasets(model: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    for dataset in model.get("datasets") or []:
        if isinstance(dataset, Mapping) and str(dataset.get("source") or "").startswith(NODE_TYPE_SOURCE):
            yield dataset


def attribute_vocabularies(models: Sequence[Mapping[str, Any]]) -> Dict[Tuple[str, str], frozenset]:
    found: Dict[Tuple[str, str], frozenset] = {}
    for entry in models:
        model = entry.get("model") if isinstance(entry.get("model"), Mapping) else entry
        model = model or {}
        for dataset in _node_datasets(model):
            for field in dataset.get("fields") or []:
                if not isinstance(field, Mapping) or not field.get("name"):
                    continue
                enum = agnes_extension(field).get("enum")
                if isinstance(enum, list) and enum:
                    found[(str(dataset.get("name")), str(field["name"]))] = frozenset(_norm(v) for v in enum)
        for rel in model.get("relationships") or []:
            if not isinstance(rel, Mapping) or not rel.get("name"):
                continue
            edge_attrs = agnes_extension(rel).get("edge_attrs")
            if not isinstance(edge_attrs, Mapping):
                continue
            for attr_name, spec in edge_attrs.items():
                enum = spec.get("enum") if isinstance(spec, Mapping) else None
                if isinstance(enum, list) and enum:
                    found[(str(rel["name"]), str(attr_name))] = frozenset(_norm(v) for v in enum)
    return found


def _norm(value: Any) -> str:
    return str(value).strip().casefold()


def attribute_elements(value: Any) -> List[Any]:
    if isinstance(value, list):
        return [v for v in value if _is_scalar(v)]
    if isinstance(value, str) and value.strip().startswith("["):
        try:
            decoded = json.loads(value)
        except ValueError:
            return [value]
        if isinstance(decoded, list):
            return [v for v in decoded if _is_scalar(v)]
    return [value] if _is_scalar(value) else []


def off_vocabulary_values(type_name: str, attrs: Any, vocabularies: Mapping[Tuple[str, str], frozenset]) -> List[str]:
    if not isinstance(attrs, Mapping):
        return []
    off: List[str] = []
    for attr_name, value in attrs.items():
        allowed = vocabularies.get((str(type_name), str(attr_name)))
        if allowed is None:
            continue
        for element in attribute_elements(value):
            if str(element).strip() and _norm(element) not in allowed:
                off.append(f"{type_name}.{attr_name}")
    return off


def count_off_vocabulary(
    items: Iterable[Mapping[str, Any]], vocabularies: Mapping[Tuple[str, str], frozenset]
) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    if not vocabularies:
        return counts
    for item in items:
        for key in off_vocabulary_values(str(item.get("type") or ""), item.get("attrs"), vocabularies):
            counts[key] = counts.get(key, 0) + 1
    return counts
