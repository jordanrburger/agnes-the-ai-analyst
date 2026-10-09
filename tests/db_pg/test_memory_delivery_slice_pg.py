from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.db_pg._memory_delivery_util import consumer_texts, manifest_hashes_match, memory_world

pytestmark = pytest.mark.pg

SLICE = yaml.safe_load((Path(__file__).parents[1] / "fixtures" / "memory_delivery" / "regression_slice.yaml").read_text())


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    for domain in SLICE["domains"]:
        w.add_domain(domain["id"], domain["slug"], domain["name"])
    for group in SLICE["groups"]:
        w.add_group(group["name"], group["members"], group["domains"])
    for lesson in SLICE["lessons"]:
        lesson["item_id"] = w.approve(
            lesson["statement"], domains=lesson["domains"], audience=lesson["audience"], title=lesson["id"]
        )
    return w


def _search_text(world, user_id, query):
    response = world.client.get("/api/knowledge/search", params={"q": query, "k": 50}, headers=world.headers(user_id))
    assert response.status_code == 200, response.text
    return "\n".join(r.get("snippet") or "" for r in response.json()["results"] if r["type"] == "knowledge")


def test_every_lesson_reaches_exactly_its_receivers_on_every_consumer(world):
    leaks, misses, probes = [], [], 0
    for user_id in SLICE["users"]:
        texts = consumer_texts(world, user_id)
        for lesson in SLICE["lessons"]:
            texts_with_search = {**texts, "knowledge_search": _search_text(world, user_id, lesson["query"])}
            receives = user_id in lesson["receivers"]
            for consumer, text in texts_with_search.items():
                probes += 1
                found = lesson["marker"] in text
                if found and not receives:
                    leaks.append((lesson["id"], user_id, consumer))
                if receives and not found:
                    misses.append((lesson["id"], user_id, consumer))
    assert probes == len(SLICE["users"]) * len(SLICE["lessons"]) * 5
    assert leaks == [], f"leak rate {len(leaks)}/{probes}: {leaks}"
    assert misses == [], f"undelivered {len(misses)}/{probes}: {misses}"


def test_every_manifest_hash_matches_its_bundle_for_every_user(world):
    assert all(manifest_hashes_match(world, user_id) for user_id in SLICE["users"])


def test_a_scoped_agent_receives_only_its_scope(world):
    from app.auth.session_principal import AgentPrincipal
    from app.chat.memory_rules import render_memory_rule_files

    for agent in SLICE["agents"]:
        principal = AgentPrincipal(
            session_id=f"chat-{agent['id']}",
            agent_id=agent["id"],
            owner_user_id=agent["owner"],
            owner_email=f"{agent['owner']}@example.com",
            intersection={"memory_domain": frozenset(agent["scope"])},
            caller_user_id=agent["owner"],
            caller_email=f"{agent['owner']}@example.com",
        )
        text = "\n".join((render_memory_rule_files(f"{agent['owner']}@example.com", principal=principal) or {}).values())
        for lesson in SLICE["lessons"]:
            assert (lesson["marker"] in text) is (lesson["id"] in agent["receivers_of"]), (agent["id"], lesson["id"])
