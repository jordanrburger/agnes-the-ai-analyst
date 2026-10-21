from __future__ import annotations

import json
import uuid
from collections import Counter
from pathlib import Path

from app.agent_avatar import AGENT_COLORS, avatar_colour, avatar_hash, new_agent_id
from tests.test_agents_management_api import mgmt_client, mgmt_env  # noqa: F401

LOOKS = Path(__file__).resolve().parents[1] / "web" / "src" / "patterns" / "agentAvatarLooks.json"


def test_predicts_the_same_colour_the_browser_draws():
    cases = json.loads(LOOKS.read_text())
    assert {c["colour"] for c in cases} == set(AGENT_COLORS)
    for case in cases:
        assert avatar_hash(case["seed"]) == case["hash"]
        assert avatar_colour(case["seed"]) == case["colour"]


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

