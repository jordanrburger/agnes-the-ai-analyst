import hashlib
import json

from app.api.workflows import DslOut
from src.workflows import contracts as contract_registry
from src.workflows import dsl, service
from src.workflows.dsl import (
    _STEP_BODY_KEYS,
    EDITOR_CONTROLS,
    EDITOR_ICONS,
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
    hours = _field("human", "escalate.after_hours")["limits"]
    assert (hours["minimum"], hours["maximum"]) == (dsl.MIN_ESCALATE_HOURS, dsl.MAX_ESCALATE_HOURS)
    assert [o["value"] for o in _field("human", "escalate.to")["options"]] == [dsl.ESCALATE_TO_MANAGER]
    assert [o["value"] for o in _field("human", "escalate.mode")["options"]] == list(dsl.ESCALATE_MODES)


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
    assert all(o["group"] for o in _field("agent", "tools")["options"])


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


def test_every_insertable_kind_says_what_it_is():
    for entry in CATALOGUE["insertable"]:
        assert entry["category"] and entry["description"], entry["kind"]
        assert entry["icon"] in EDITOR_ICONS, entry["kind"]


def test_every_contract_names_its_service_outside_the_fingerprint():
    for contract in contract_registry.REGISTRY.values():
        public = contract.public()
        assert public["service"] and public["description"], contract.name
        assert public["service_icon"] in EDITOR_ICONS, contract.name
        assert not {"service", "service_icon", "description"} & set(contract.definition())


def test_an_app_job_that_cannot_be_added_says_why(monkeypatch):
    def held(**kwargs):
        editor = service.dsl_description(**kwargs)["editor"]
        return {entry["name"]: entry["reason"] for entry in editor["unavailable_actions"]}

    monkeypatch.setattr(contract_registry, "switch_on", lambda contract: False)
    assert "turn" in held()[contract_registry.APP_JOB_CONTRACT]
    monkeypatch.setattr(contract_registry, "switch_on", lambda contract: True)
    assert "service workflow" in held()[contract_registry.APP_JOB_CONTRACT]
    monkeypatch.setattr(service, "_service_app_ready", lambda: False)
    assert "service account" in held(instance=True)[contract_registry.APP_JOB_CONTRACT]
    monkeypatch.setattr(service, "_service_app_ready", lambda: True)
    assert contract_registry.APP_JOB_CONTRACT not in held(instance=True)


def test_dsl_route_model_keeps_the_whole_catalogue():
    body = service.dsl_description()
    assert DslOut.model_validate(body).model_dump(exclude_none=True)["editor"] == body["editor"]


def test_every_offered_or_held_action_sits_in_exactly_one_group_with_a_summary():
    job = contract_registry.REGISTRY[contract_registry.APP_JOB_CONTRACT]
    catalogue = editor_catalogue(contract_registry.list_contracts(), [(job, "Not here.")])
    grouped = [name for group in catalogue["action_groups"] for name in group["actions"]]
    offered = [c.name for c in contract_registry.list_contracts() if c.via == "call"]
    assert sorted(grouped) == sorted({*offered, job.name})
    assert len(grouped) == len(set(grouped))
    for group in catalogue["action_groups"]:
        assert group["description"] and group["icon"] in EDITOR_ICONS
    options = next(f for f in catalogue["kinds"]["call"]["fields"] if f["key"] == "call")["options"]
    order = [group["label"] for group in catalogue["action_groups"]]
    shown = list(dict.fromkeys(option["group"] for option in options))
    assert shown == [label for label in order if label in shown]


def test_the_action_field_disables_an_action_this_workflow_cannot_use_with_its_reason():
    job = contract_registry.REGISTRY[contract_registry.APP_JOB_CONTRACT]
    offered = [c for c in contract_registry.list_contracts() if c.name != job.name] + [job]
    catalogue = editor_catalogue(offered, [(job, "Only a service workflow.")])
    options = next(f for f in catalogue["kinds"]["call"]["fields"] if f["key"] == "call")["options"]
    held = [(option["value"], option["unavailable"]) for option in options if option.get("unavailable")]
    assert held == [(job.name, "Only a service workflow.")]


def test_every_edit_operation_is_described_once_with_its_fields():
    from src.workflows.edits import OPERATIONS

    described = [op["op"] for op in CATALOGUE["operations"]]
    assert sorted(described) == sorted(OPERATIONS) and len(described) == len(set(described))
    assert all(op["fields"] and op["description"] for op in CATALOGUE["operations"])
    assert '"after"' in CATALOGUE["slot"]


def test_the_step_budget_says_what_applies_while_it_is_empty(monkeypatch):
    from types import SimpleNamespace

    from app import agent_execution_policy

    def default_of_step_budget() -> float:
        fields = service.dsl_description()["editor"]["kinds"]["agent"]["fields"]
        return next(field for field in fields if field["key"] == "budget.usd")["default"]

    assert default_of_step_budget() == 5.0
    monkeypatch.setattr(
        agent_execution_policy, "get_execution_policy", lambda: SimpleNamespace(run_budget_usd_ceiling=2.0)
    )
    assert default_of_step_budget() == 2.0
