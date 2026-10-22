from __future__ import annotations

import json
import uuid
from collections import Counter
from pathlib import Path

import pytest

from app.agent_avatar import (
    ACCESSORIES,
    AGENT_COLORS,
    BUILTIN_AGENT_COLORS,
    BUILTIN_LOOKS,
    GLASS_COLORS,
    GLASS_SHAPES,
    ROLES,
    avatar_colour,
    avatar_hash,
    glass_colour,
    glass_shape,
    keyword_role,
    new_agent_id,
    purpose_basis,
)
from tests.test_agents_management_api import mgmt_client, mgmt_env  # noqa: F401

LOOKS = Path(__file__).resolve().parents[1] / "web" / "src" / "patterns" / "agentAvatarLooks.json"


def test_predicts_the_same_colour_the_browser_draws():
    cases = json.loads(LOOKS.read_text())
    assert {c["colour"] for c in cases} == set(AGENT_COLORS)
    for case in cases:
        assert avatar_hash(case["seed"]) == case["hash"]
        assert avatar_colour(case["seed"]) == case["colour"]
        assert glass_colour(case["seed"]) == case["glass"]
        assert glass_shape(case["seed"]) == case["shape"]
        assert case["glass"] in GLASS_COLORS
    assert {c["shape"] for c in cases} == set(GLASS_SHAPES)


def _ids_without(colour: str) -> list[str]:
    ids: list[str] = []
    counts = {c: 0 for c in AGENT_COLORS if c != colour}
    while min(counts.values()) < 2:
        candidate = str(uuid.uuid4())
        got = avatar_colour(candidate)
        if got != colour:
            ids.append(candidate)
            counts[got] += 1
    return ids


def test_picks_a_colour_nobody_has_yet():
    assert avatar_colour(new_agent_id(_ids_without("orchid"))) == "orchid"


def test_the_creators_own_agents_decide_before_the_rest_of_the_instance():
    others = [i for i in (str(uuid.uuid4()) for _ in range(400)) if avatar_colour(i) == "orchid"]
    assert avatar_colour(new_agent_id(_ids_without("orchid"), others)) == "orchid"


def test_takes_the_least_used_colour_once_all_are_taken():
    existing = [str(uuid.uuid4()) for _ in range(60)]
    counts = Counter(avatar_colour(i) for i in existing)
    assert counts[avatar_colour(new_agent_id(existing))] == min(counts[c] for c in AGENT_COLORS)


def test_first_agent_gets_a_plain_uuid():
    assert uuid.UUID(new_agent_id([])).version == 4


def test_created_agents_each_get_their_own_colour(mgmt_client):  # noqa: F811
    colours = []
    for i in range(len(AGENT_COLORS)):
        r = mgmt_client.post("/api/v1/agents", json={"name": f"Agent {i}", "slug": f"agent-{i}"})
        assert r.status_code == 201
        colours.append(avatar_colour(r.json()["id"]))
    assert len(set(colours)) == len(AGENT_COLORS)


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (("Weekly KPI digest", "", "Sends a digest of the key numbers every Monday", ""), "writer"),
        (("Support triage", "Customer support", "Sorts incoming tickets and escalations", ""), "support"),
        (("Pipeline hygiene review", "", "Flags stale deals before the forecast call", ""), "sales"),
        (("SQL helper", "", "Writes and explains queries", "Use dbt models and python"), "engineer"),
        (("Close helper", "Finance", "Month-end close and invoice checks", ""), "finance"),
        (("Freshness watch", "", "Alerts when a table goes stale", ""), "monitor"),
        (("Campaign planner", "Marketing", "Plans newsletters and social posts", ""), "marketing"),
        (("Helper", "", "", ""), "general"),
    ],
)
def test_keyword_role_reads_the_purpose(fields, expected):
    assert keyword_role(*fields) == expected


def test_keyword_role_counts_attached_knowledge():
    assert keyword_role("Helper", None, None, None, ["package:revenue-ledger", "plugin:invoice-tools"]) == "finance"


def test_roles_and_builtin_looks_use_the_shared_vocabularies():
    assert set(ACCESSORIES) == set(ROLES.values())
    assert set(BUILTIN_LOOKS) == set(BUILTIN_AGENT_COLORS)
    assert all(
        colour in GLASS_COLORS and accessory in ACCESSORIES and shape in GLASS_SHAPES
        for colour, accessory, shape in BUILTIN_LOOKS.values()
    )


def test_purpose_basis_changes_with_purpose_not_with_json_shape():
    row = {"name": "A", "role": "r", "description": "d", "system_prompt": "p", "plugins": ["x", "y"], "knowledge": []}
    same = {**row, "plugins": '["y", "x"]', "knowledge": None}
    assert purpose_basis(row) == purpose_basis(same)
    assert purpose_basis(row) != purpose_basis({**row, "system_prompt": "other"})


def _create_agent(client, name="Support triage", **extra):
    r = client.post("/api/v1/agents", json={"name": name, "slug": name.lower().replace(" ", "-"), **extra})
    assert r.status_code == 201
    return r.json()


def test_avatar_routes_and_fields_are_absent_while_the_switch_is_off(mgmt_client):  # noqa: F811
    agent = _create_agent(mgmt_client)
    assert "avatar" not in agent
    assert mgmt_client.get("/api/v1/agents/avatar-looks").status_code == 404
    assert mgmt_client.put(f"/api/v1/agents/{agent['id']}/avatar", json={"colour": "rose"}).status_code == 404
    assert mgmt_client.delete(f"/api/v1/agents/{agent['id']}/avatar").status_code == 404
    assert all("avatar" not in item for item in mgmt_client.get("/api/v1/agents").json()["data"])
    assert all("avatar" not in item for item in mgmt_client.get("/api/v1/agents/index").json()["agents"])
    assert "avatar" not in mgmt_client.get(f"/api/v1/agents/{agent['id']}").json()


def test_avatar_is_computed_from_the_purpose_on_duckdb_when_the_switch_is_on(mgmt_client, monkeypatch):  # noqa: F811
    agent = _create_agent(mgmt_client, description="Sorts customer tickets and escalations")
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "agent_glass_avatars")
    avatar = mgmt_client.get(f"/api/v1/agents/{agent['id']}").json()["avatar"]
    assert avatar["accessory"] == "headset"
    assert avatar["colour"] in GLASS_COLORS
    assert avatar["source"] == "auto"
    listed = {a["id"]: a for a in mgmt_client.get("/api/v1/agents").json()["data"]}
    assert listed[agent["id"]]["avatar"] == avatar
    indexed = {a["id"]: a for a in mgmt_client.get("/api/v1/agents/index").json()["agents"]}
    assert indexed[agent["id"]]["avatar"] == avatar
    payload = mgmt_client.get("/api/v1/agents/avatar-looks").json()
    assert payload["v"] == 1
    assert payload["looks"][agent["id"]] == [avatar["colour"], "headset", glass_shape(agent["id"])]
    assert payload["looks"]["builtin:sql-helper"] == list(BUILTIN_LOOKS["builtin:sql-helper"])
    assert mgmt_client.put(f"/api/v1/agents/{agent['id']}/avatar", json={"colour": "rose"}).status_code == 501


def test_rail_bootstrap_json_is_empty_when_off_and_script_safe_when_on(mgmt_client, mgmt_env, monkeypatch):  # noqa: F811
    from app.web.router import _agent_avatar_looks_json

    agent = _create_agent(mgmt_client)
    ctx = {"session": {"user": {"id": mgmt_env["owner"]["id"]}}}
    assert _agent_avatar_looks_json(ctx) == ""
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "agent_glass_avatars")
    raw = _agent_avatar_looks_json(ctx)
    assert "<" not in raw and ">" not in raw
    assert json.loads(raw)["looks"][agent["id"]][1] == "headset"
    assert _agent_avatar_looks_json({"session": {}}) == ""


def test_model_reply_must_be_a_known_role_and_a_missing_credential_is_not_an_error(monkeypatch):
    from app import agent_avatar_ai
    from src import llm_client_select

    assert agent_avatar_ai._parse(" Support.\n") == "support"
    assert agent_avatar_ai._parse("I think it is a wizard") is None
    assert agent_avatar_ai._parse("") is None

    def unavailable():
        raise llm_client_select.LlmCredentialsUnavailable("none")

    monkeypatch.setattr(llm_client_select, "instance_credentials", unavailable)
    monkeypatch.setattr(agent_avatar_ai, "_unavailable_until", 0.0)
    assert agent_avatar_ai.infer_role({"id": "a", "name": "x"}) is None
    assert agent_avatar_ai._cooling_down()
    monkeypatch.setattr(agent_avatar_ai, "_unavailable_until", 0.0)
