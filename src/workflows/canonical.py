from __future__ import annotations

import hashlib
import json
from typing import Any

import yaml

from src.workflows.dsl import MAX_DEFINITION_BYTES


class DefinitionParseError(ValueError):
    pass


class _StrictLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise yaml.constructor.ConstructorError(
                None, None, "YAML aliases are not allowed", self.peek_event().start_mark
            )
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            if not isinstance(key, str):
                raise yaml.constructor.ConstructorError(None, None, f"key {key!r} is not text", key_node.start_mark)
            if key in seen:
                raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


_StrictLoader.add_constructor("tag:yaml.org,2002:timestamp", _StrictLoader.construct_yaml_str)


def parse_definition_text(text: str) -> Any:
    if len(text.encode("utf-8")) > MAX_DEFINITION_BYTES:
        raise DefinitionParseError(f"a definition is at most {MAX_DEFINITION_BYTES // 1024} KB")
    try:
        return yaml.load(text, Loader=_StrictLoader)
    except yaml.YAMLError as exc:
        raise DefinitionParseError(f"not valid YAML: {exc}") from exc
    except RecursionError as exc:
        raise DefinitionParseError("the document nests too deeply") from exc


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def definition_digest(normalized: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(normalized).encode("utf-8")).hexdigest()


def to_yaml(normalized: dict[str, Any]) -> str:
    return yaml.safe_dump(normalized, sort_keys=False, default_flow_style=False, allow_unicode=True, width=100)
