from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from src.workflows.actions.errors import ActionRefused

PRESET_DIR = Path(__file__).parent

NAME = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
KEY = re.compile(r"^[a-z][a-z0-9_]*$")
ARGUMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TOOL = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
PATH = re.compile(r"^(\$|[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*)$")
FINGERPRINT = re.compile(r"^sha256:[0-9a-f]{64}$")
ERROR_CODE = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")
UNIX_SECONDS = re.compile(r"^\d{1,12}(\.\d{1,6})?$")

NOT_CONNECTIONS = frozenset({"agnes", "connection"})
EFFECTS = ("read",)
RETRY_BY_EFFECT = {"read": ("safe",)}
INPUT_TYPES = ("string", "integer", "string_list")
INPUT_FORMATS = ("unix_seconds",)
OUTPUT_TYPES = ("string", "integer", "number", "boolean")
MAX_TITLE = 80
MAX_DESCRIPTION = 200
MAX_FIELDS = 30

_TOP_KEYS = frozenset(
    {
        "name",
        "title",
        "description",
        "service",
        "provider",
        "tool",
        "effect",
        "retry",
        "inputs",
        "fixed_arguments",
        "forbidden_arguments",
        "output",
        "source",
        "flows_to",
        "earlier_fingerprints",
    }
)
_REQUIRED_TOP_KEYS = ("name", "title", "description", "service", "provider", "tool", "effect", "retry", "output")
_INPUT_KEYS = frozenset({"argument", "required", "type", "destination", "allow_literal", "format", "label", "help"})
_FIELD_KEYS = frozenset({"from", "type", "default"})
_LIST_KEYS = frozenset({"each", "fields"})


class PresetError(ValueError):
    pass


class UnreadableReply(Exception):
    pass


@dataclass(frozen=True)
class PresetInput:
    name: str
    argument: str
    required: bool = True
    type: str = "string"
    destination: str | None = None
    allow_literal: bool = True
    format: str | None = None
    label: str | None = None
    help: str | None = None


@dataclass(frozen=True)
class OutputField:
    name: str
    paths: tuple[str, ...]
    type: str = "string"
    required: bool = True
    default: Any = None
    has_default: bool = False


@dataclass(frozen=True)
class OutputList:
    name: str
    paths: tuple[str, ...]
    fields: tuple[OutputField, ...]


@dataclass(frozen=True)
class Preset:
    name: str
    title: str
    description: str
    service: str
    provider: str
    tool: str
    effect: str
    retry: str
    inputs: tuple[PresetInput, ...]
    fixed_arguments: tuple[tuple[str, Any], ...]
    forbidden_arguments: tuple[str, ...]
    output: tuple[OutputField | OutputList, ...]
    source: str | None
    flows_to: tuple[str, ...]
    earlier_fingerprints: tuple[str, ...]


def load(directory: Path = PRESET_DIR) -> tuple[Preset, ...]:
    presets: list[Preset] = []
    for path in sorted(directory.glob("*.yaml")):
        try:
            body = yaml.safe_load(path.read_text(encoding="utf-8"))
            presets.append(parse(body, expected_name=path.stem))
        except (PresetError, yaml.YAMLError) as exc:
            raise PresetError(f"{path.name}: {exc}") from None
    return tuple(presets)


def parse(body: Any, *, expected_name: str | None = None) -> Preset:
    from src.workflows.dsl import BINDING_KINDS

    if not isinstance(body, Mapping):
        raise PresetError("a preset is a mapping")
    unknown = sorted(set(body) - _TOP_KEYS)
    if unknown:
        raise PresetError(f"unknown key {unknown[0]!r}")
    missing = [key for key in _REQUIRED_TOP_KEYS if key not in body]
    if missing:
        raise PresetError(f"missing key {missing[0]!r}")
    name = _text(body, "name", NAME)
    if expected_name is not None and name != expected_name:
        raise PresetError(f"the name {name!r} must match the file name {expected_name!r}")
    title = _text(body, "title", max_length=MAX_TITLE)
    description = _text(body, "description", max_length=MAX_DESCRIPTION)
    service = _text(body, "service", KEY)
    provider = _text(body, "provider", KEY)
    if provider in NOT_CONNECTIONS:
        raise PresetError(f"provider {provider!r} is not a connection; a preset calls a tool of a connection")
    tool = _text(body, "tool", TOOL)
    effect = _choice(body["effect"], EFFECTS, "effect")
    retry = _choice(body["retry"], RETRY_BY_EFFECT[effect], "retry")
    inputs = _inputs(body.get("inputs") or {}, BINDING_KINDS)
    fixed = _fixed(body.get("fixed_arguments") or {})
    forbidden = _names(body.get("forbidden_arguments") or [], "forbidden_arguments", ARGUMENT)
    taken = [spec.argument for spec in inputs] + [key for key, _ in fixed]
    if len(taken) != len(set(taken)):
        raise PresetError("each tool argument is set by one input or one fixed argument")
    clash = sorted(set(taken) & set(forbidden))
    if clash:
        raise PresetError(f"the argument {clash[0]!r} is both set and forbidden")
    source = body.get("source")
    if source is not None and (not isinstance(source, str) or not KEY.match(source)):
        raise PresetError("source is a source kind such as linear_project")
    if effect == "read" and source is None:
        raise PresetError("a read preset names its source kind")
    flows_to = _names(body.get("flows_to") or [], "flows_to", KEY)
    stray = sorted(set(flows_to) - set(BINDING_KINDS))
    if stray:
        raise PresetError(f"flows_to names {stray[0]!r}, which is not a destination kind")
    if flows_to and source is None:
        raise PresetError("flows_to needs a source")
    earlier = _names(body.get("earlier_fingerprints") or [], "earlier_fingerprints", FINGERPRINT)
    return Preset(
        name=name,
        title=title,
        description=description,
        service=service,
        provider=provider,
        tool=tool,
        effect=effect,
        retry=retry,
        inputs=inputs,
        fixed_arguments=fixed,
        forbidden_arguments=forbidden,
        output=_output(body["output"]),
        source=source,
        flows_to=flows_to,
        earlier_fingerprints=earlier,
    )


def _text(body: Mapping[str, Any], key: str, pattern: re.Pattern[str] | None = None, max_length: int = 128) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise PresetError(f"{key} is text of at most {max_length} characters")
    if pattern is not None and not pattern.match(value):
        raise PresetError(f"{key} {value!r} is not allowed here")
    return value


def _choice(value: Any, allowed: tuple[str, ...], key: str) -> str:
    if value not in allowed:
        raise PresetError(f"{key} must be one of {', '.join(allowed)}")
    return str(value)


def _names(value: Any, key: str, pattern: re.Pattern[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and pattern.match(item) for item in value):
        raise PresetError(f"{key} is a list of names")
    if len(value) != len(set(value)):
        raise PresetError(f"{key} names each value once")
    return tuple(value)


def _inputs(value: Any, binding_kinds: tuple[str, ...]) -> tuple[PresetInput, ...]:
    if not isinstance(value, Mapping):
        raise PresetError("inputs is a mapping of input names")
    out: list[PresetInput] = []
    for name, spec in value.items():
        if not isinstance(name, str) or not KEY.match(name):
            raise PresetError(f"input name {name!r} is not allowed")
        if not isinstance(spec, Mapping):
            raise PresetError(f"input {name!r} is a mapping")
        unknown = sorted(set(spec) - _INPUT_KEYS)
        if unknown:
            raise PresetError(f"input {name!r} has unknown key {unknown[0]!r}")
        argument = spec.get("argument")
        if not isinstance(argument, str) or not ARGUMENT.match(argument):
            raise PresetError(f"input {name!r} names the tool argument it fills")
        required = spec.get("required", True)
        allow_literal = spec.get("allow_literal", True)
        if not isinstance(required, bool) or not isinstance(allow_literal, bool):
            raise PresetError(f"input {name!r}: required and allow_literal are true or false")
        kind = _choice(spec.get("type", "string"), INPUT_TYPES, f"input {name!r} type")
        destination = spec.get("destination")
        if destination is not None:
            if destination not in binding_kinds:
                raise PresetError(f"input {name!r}: {destination!r} is not a binding kind")
            if not required or kind != "string":
                raise PresetError(f"input {name!r}: a destination is one required text value")
        elif "allow_literal" in spec:
            raise PresetError(f"input {name!r}: allow_literal applies to a destination only")
        fmt = spec.get("format")
        if fmt is not None:
            _choice(fmt, INPUT_FORMATS, f"input {name!r} format")
            if kind != "string" or destination is not None:
                raise PresetError(f"input {name!r}: a format applies to a text input that is not a destination")
        label, help_text = spec.get("label"), spec.get("help")
        if (label is None) != (help_text is None) or any(
            t is not None and (not isinstance(t, str) or not t.strip()) for t in (label, help_text)
        ):
            raise PresetError(f"input {name!r}: give label and help together, as text")
        out.append(
            PresetInput(
                name=name,
                argument=argument,
                required=required,
                type=kind,
                destination=destination,
                allow_literal=allow_literal,
                format=fmt,
                label=label,
                help=help_text,
            )
        )
    return tuple(out)


def _fixed(value: Any) -> tuple[tuple[str, Any], ...]:
    if not isinstance(value, Mapping):
        raise PresetError("fixed_arguments is a mapping of tool arguments")
    out: list[tuple[str, Any]] = []
    for key, item in value.items():
        if not isinstance(key, str) or not ARGUMENT.match(key):
            raise PresetError(f"fixed argument {key!r} is not allowed")
        if item is None or not isinstance(item, str | int | float | bool):
            raise PresetError(f"fixed argument {key!r} is text, a number or true or false")
        out.append((key, item))
    return tuple(out)


def _paths(value: Any, where: str) -> tuple[str, ...]:
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not items or not all(isinstance(p, str) and PATH.match(p) for p in items):
        raise PresetError(f"{where} reads a dotted path in the reply, or a list of them")
    if len(items) != len(set(items)):
        raise PresetError(f"{where} names each path once")
    return tuple(items)


def _field_name(key: Any, where: str) -> tuple[str, bool]:
    if not isinstance(key, str):
        raise PresetError(f"{where}: field names are text")
    optional = key.endswith("?")
    name = key[:-1] if optional else key
    if not KEY.match(name):
        raise PresetError(f"{where}: field name {key!r} is not allowed")
    return name, optional


def _scalar(key: Any, spec: Any, where: str) -> OutputField:
    name, optional = _field_name(key, where)
    if isinstance(spec, Mapping):
        unknown = sorted(set(spec) - _FIELD_KEYS)
        if unknown:
            raise PresetError(f"{where}.{name} has unknown key {unknown[0]!r}")
        if "from" not in spec:
            raise PresetError(f"{where}.{name} names the path it reads with from")
        paths = _paths(spec["from"], f"{where}.{name}")
        kind = _choice(spec.get("type", "string"), OUTPUT_TYPES, f"{where}.{name} type")
        has_default = "default" in spec
        default = spec.get("default")
        if has_default and (optional or not _fits(default, kind)):
            raise PresetError(
                f"{where}.{name}: a default is a value of the field's type on a field that is not optional"
            )
        return OutputField(name, paths, kind, not optional, default, has_default)
    return OutputField(name, _paths(spec, f"{where}.{name}"), "string", not optional)


def _output(value: Any) -> tuple[OutputField | OutputList, ...]:
    if not isinstance(value, Mapping) or not value:
        raise PresetError("output is a mapping of output fields")
    if len(value) > MAX_FIELDS:
        raise PresetError(f"output has at most {MAX_FIELDS} fields")
    out: list[OutputField | OutputList] = []
    lists = 0
    for key, spec in value.items():
        if isinstance(spec, Mapping) and "each" in spec:
            name, optional = _field_name(key, "output")
            lists += 1
            unknown = sorted(set(spec) - _LIST_KEYS)
            if unknown:
                raise PresetError(f"output.{name} has unknown key {unknown[0]!r}")
            if optional:
                raise PresetError(f"output.{name}: a list is always returned, so it is not optional")
            fields = spec.get("fields")
            if not isinstance(fields, Mapping) or not fields or len(fields) > MAX_FIELDS:
                raise PresetError(f"output.{name} lists the fields of each item")
            items = tuple(_scalar(k, v, f"output.{name}") for k, v in fields.items())
            if not any(f.required for f in items):
                raise PresetError(f"output.{name}: at least one field of an item is not optional")
            out.append(OutputList(name, _paths(spec["each"], f"output.{name}.each"), items))
            continue
        out.append(_scalar(key, spec, "output"))
    if lists > 1:
        raise PresetError("output has at most one each")
    return tuple(out)


def _object_schema(fields: tuple[OutputField | OutputList, ...]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    required: list[str] = []
    for field in fields:
        if isinstance(field, OutputList):
            properties[field.name] = {"type": "array", "items": _object_schema(field.fields)}
            required.append(field.name)
            continue
        properties[field.name] = {"type": field.type}
        if field.required:
            required.append(field.name)
    return {"type": "object", "properties": properties, "required": required}


def output_schema(preset: Preset) -> dict[str, Any]:
    return _object_schema(preset.output)


def unix_seconds(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ActionRefused(f"{name!r} must be a time", code="invalid_input")
    text = value.strip()
    if UNIX_SECONDS.match(text):
        return text
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ActionRefused(f"{name!r} must be a time such as 2026-11-24T08:00:00Z", code="invalid_input") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return str(int(moment.timestamp()))


def arguments(preset: Preset, content: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for spec in preset.inputs:
        if spec.name not in content:
            continue
        value = content[spec.name]
        if spec.format == "unix_seconds":
            value = unix_seconds(value, spec.name)
        out[spec.argument] = value
    out.update(dict(preset.fixed_arguments))
    blocked = sorted(set(out) & set(preset.forbidden_arguments))
    if blocked:
        raise ActionRefused(f"{preset.name} may not set the tool argument {blocked[0]!r}", code="invalid_input")
    return out


def _at(value: Any, path: str) -> Any:
    if path == "$":
        return value
    for key in path.split("."):
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def _typed(value: Any, kind: str) -> Any:
    if isinstance(value, bool):
        return value if kind == "boolean" else None
    if kind == "string":
        if isinstance(value, str):
            return value if value != "" else None
        return str(value) if isinstance(value, int | float) else None
    if kind == "integer":
        return value if isinstance(value, int) else None
    if kind == "number":
        return value if isinstance(value, int | float) else None
    return None


def _fits(value: Any, kind: str) -> bool:
    if kind == "boolean":
        return isinstance(value, bool)
    if isinstance(value, bool):
        return False
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return isinstance(value, int)
    return isinstance(value, int | float)


def _read(field: OutputField, value: Any) -> Any:
    for path in field.paths:
        found = _typed(_at(value, path), field.type)
        if found is not None:
            return found
    return field.default if field.has_default else None


def _item(fields: tuple[OutputField, ...], item: Any) -> dict[str, Any] | None:
    row: dict[str, Any] = {}
    for field in fields:
        found = _read(field, item)
        if found is None:
            if field.required:
                return None
            continue
        row[field.name] = found
    return row


def _reported_error(data: Any) -> str | None:
    if not isinstance(data, Mapping):
        return None
    for key in ("error", "errors"):
        value = data.get(key)
        if value:
            return value if isinstance(value, str) and ERROR_CODE.match(value) else ""
    return None


def map_reply(preset: Preset, data: Any, who: str) -> dict[str, Any]:
    from jsonschema import Draft202012Validator

    code = _reported_error(data)
    if code is not None:
        raise UnreadableReply(f"the {who} reply reported an error" + (f": {code}" if code else ""))
    out: dict[str, Any] = {}
    for field in preset.output:
        if isinstance(field, OutputList):
            items = next((v for p in field.paths if isinstance(v := _at(data, p), list)), None)
            if items is None:
                raise UnreadableReply(f"the {who} reply was not a list of {field.name}")
            rows = [row for row in (_item(field.fields, item) for item in items) if row is not None]
            if items and not rows:
                raise UnreadableReply(f"none of the {field.name} in the {who} reply could be read")
            out[field.name] = rows
            continue
        found = _read(field, data)
        if found is None:
            if field.required:
                raise UnreadableReply(f"the {who} reply has no {field.name}")
            continue
        out[field.name] = found
    problem = next(iter(Draft202012Validator(output_schema(preset)).iter_errors(out)), None)
    if problem is not None:
        raise UnreadableReply(f"the {who} reply does not fit the action's output: {problem.message[:200]}")
    return out
