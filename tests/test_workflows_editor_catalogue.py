import hashlib
import json

from app.api.workflows import DslOut
from src.workflows import contracts as contract_registry
from src.workflows import service
from src.workflows.dsl import (
    _STEP_BODY_KEYS,
    EDITOR_CONTROLS,
    editor_catalogue,
    workflow_json_schema,
)
from src.workflows.validator import _ALLOWED_KEYS

SCHEMA = workflow_json_schema()
CATALOGUE = editor_catalogue(contract_registry.list_contracts())


def _entries(part):
    return [*part["fields"], *part["structure"], *part["yaml_only"]]


def _placed(part):
    return {entry["key"].split(".")[0] for entry in _entries(part)}


def _resolves(node, key):
    for segment in key.split("."):
        if segment == "*":
            child = node.get("items", node.get("additionalProperties", {}))
        else:
            options = [node, *node.get("oneOf", [])]
            child = next(
                (o["properties"][segment] for o in options if segment in o.get("properties", {})),
                None,
            )
        if not isinstance(child, dict):
            return False
        node = child
    return True


def _field(kind, key):
    return next(f for f in CATALOGUE["kinds"][kind]["fields"] if f["key"] == key)


def test_every_step_key_is_placed_for_its_kind():
    assert set(CATALOGUE["kinds"]) == set(_ALLOWED_KEYS)
    assert set(_STEP_BODY_KEYS) == set().union(*_ALLOWED_KEYS.values()) | {"title"}
    for kind, allowed in _ALLOWED_KEYS.items():
        part = CATALOGUE["kinds"][kind]
        assert _placed(part) == allowed | {"title"}, kind
        unresolved = [e["key"] for e in _entries(part) if not _resolves(SCHEMA["$defs"]["step_body"], e["key"])]
        assert not unresolved, (kind, unresolved)


def test_every_workflow_key_is_placed():
    part = CATALOGUE["workflow"]
    assert _placed(part) == set(SCHEMA["properties"])
    assert all(_resolves(SCHEMA, e["key"]) for e in _entries(part))


def test_fields_use_known_controls_and_place_each_key_once():
    for part in [CATALOGUE["workflow"], *CATALOGUE["kinds"].values()]:
        keys = [e["key"] for e in _entries(part)]
        assert len(keys) == len(set(keys)), keys
        assert {f["control"] for f in part["fields"]} <= set(EDITOR_CONTROLS)
        assert all(f["label"] and f["help"] for f in part["fields"])
        assert all(e["label"] for e in _entries(part))
    assert {i["kind"] for i in CATALOGUE["insertable"]} <= set(CATALOGUE["kinds"])


def test_action_and_tool_options_come_from_the_contracts():
    actions = {o["value"] for o in _field("call", "call")["options"]}
    tools = {o["value"] for o in _field("agent", "tools")["options"]}
    assert "slack.post_message" in actions and "agent.start" not in actions
    assert tools and all(contract_registry.REGISTRY[name].effect == "read" for name in tools)


def test_contract_labels_stay_out_of_the_fingerprint():
    for contract in contract_registry.REGISTRY.values():
        definition = contract.definition()
        payload = json.dumps(definition, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        public = contract.public()
        assert {entry["control"] for entry in public["inputs"]} <= {*EDITOR_CONTROLS, None}
        assert public["fingerprint"] == "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
        for part in ("inputs", "destinations"):
            assert not any({"label", "help", "control"} & set(entry) for entry in definition[part])
            shown = public[part]
            assert all(entry["label"] and entry["help"] for entry in shown), (
                contract.name,
                part,
            )
            kept = [{k: v for k, v in e.items() if k in d} for e, d in zip(shown, definition[part], strict=True)]
            assert kept == definition[part]


def test_dsl_route_model_keeps_the_whole_catalogue():
    body = service.dsl_description()
    assert DslOut.model_validate(body).model_dump(exclude_none=True)["editor"] == body["editor"]
