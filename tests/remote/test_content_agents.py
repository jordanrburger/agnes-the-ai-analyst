from __future__ import annotations

import json

import pytest

from tests.remote import _corpus_agnes_content as content
from tests.remote._admin import agent_chat_setup_on, delete_action
from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._seed import GROUP_A

pytestmark = pytest.mark.remote

AGENTS = "/api/v1/agents"
AGENT_ENTRIES = content.agnes_entries("agent_profile")
AGENT_IDS = [e["slug"] for e in AGENT_ENTRIES]
KNOWLEDGE_DOC = "documents/en/glossary.md"
TOKEN_PROBE = "/api/v1/jobs/00000000-0000-4000-8000-000000000000"
RUN_UNAVAILABLE = (501, 503)


def _body(response) -> dict:
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}


def _run_unavailable(response) -> bool:
    if response.status_code in RUN_UNAVAILABLE:
        return True
    return response.status_code == 404 and _body(response).get("detail") == "Not Found"


def _data_package(admin, seeder, remote_config, name: str) -> str:
    response = admin.post(
        "/api/admin/data-packages",
        json={
            "name": f"{remote_config.prefix}pkg-{name}",
            "slug": f"{remote_config.slug_prefix}pkg-{name}",
            "description": "RC regression agent knowledge package, safe to delete",
            "status": "prod",
        },
    )
    assert response.status_code == 201, f"agents setup: create data package {name}; {brief(response)}"
    package_id = _body(response)["id"]
    seeder.register_cleanup(f"agent package {name}", delete_action(admin, f"/api/admin/data-packages/{package_id}"))
    grant = admin.post(
        "/api/admin/grants",
        json={
            "group_id": seeder.group_id(GROUP_A),
            "resource_type": "data_package",
            "resource_id": package_id,
            "requirement": "available",
        },
    )
    assert grant.status_code == 201, f"agents setup: grant package {name} to group A; {brief(grant)}"
    seeder.register_cleanup(
        f"agent package grant {name}", delete_action(admin, f"/api/admin/grants/{_body(grant)['id']}")
    )
    return package_id


def _memory_domain(admin, seeder, remote_config, name: str) -> str:
    response = admin.post(
        "/api/admin/memory-domains",
        json={
            "name": f"{remote_config.prefix}domain-{name}",
            "slug": f"{remote_config.slug_prefix}domain-{name}",
            "description": "RC regression agent knowledge domain, safe to delete",
        },
    )
    assert response.status_code == 201, f"agents setup: create memory domain {name}; {brief(response)}"
    domain_id = _body(response)["id"]
    seeder.register_cleanup(
        f"agent memory domain {name}", delete_action(admin, f"/api/admin/memory-domains/{domain_id}")
    )
    grant = admin.post(
        "/api/admin/grants",
        json={"group_id": seeder.group_id(GROUP_A), "resource_type": "memory_domain", "resource_id": domain_id},
    )
    assert grant.status_code == 201, f"agents setup: grant memory domain {name} to group A; {brief(grant)}"
    seeder.register_cleanup(
        f"agent memory domain grant {name}", delete_action(admin, f"/api/admin/grants/{_body(grant)['id']}")
    )
    return domain_id


def _collection(analyst_a, seeder, remote_config, name: str) -> str:
    response = analyst_a.post(
        "/api/collections",
        json={
            "name": f"{remote_config.prefix}{name}",
            "slug": f"{remote_config.slug_prefix}{name}",
            "description": "RC regression agent knowledge collection, safe to delete",
        },
    )
    assert response.status_code == 201, f"agents setup: create collection {name}; {brief(response)}"
    collection_id = _body(response)["id"]
    seeder.register_cleanup(f"agent collection {name}", delete_action(analyst_a, f"/api/collections/{collection_id}"))
    doc = content.corpus_path(KNOWLEDGE_DOC)
    upload = analyst_a.post(
        f"/api/collections/{collection_id}/files", files=[("files", (doc.name, doc.read_bytes(), "text/markdown"))]
    )
    assert upload.status_code == 201, f"agents setup: upload the corpus document; {brief(upload)}"

    def indexed() -> str | None:
        listing = analyst_a.get(f"/api/collections/{collection_id}/files", params={"limit": 50})
        rows = _body(listing).get("files") or []
        status = next((r.get("processing_status") for r in rows if r.get("filename") == doc.name), None)
        return status if status in ("indexed", "rejected", "needs_review") else None

    status = content.poll(indexed, timeout_s=remote_config.ingest_timeout_s, interval_s=remote_config.poll_interval_s)
    assert status == "indexed", f"agents setup: the corpus document must index, ended {status!r}"
    return collection_id


@pytest.fixture(scope="module")
def knowledge(admin, analyst_a, seeder, personas, remote_config) -> dict[tuple[str, str], str]:
    resolved: dict[tuple[str, str], str] = {}
    for kind, name in content.all_knowledge_refs():
        if kind == "data_package":
            resolved[(kind, name)] = _data_package(admin, seeder, remote_config, name)
        elif kind == "memory_domain":
            resolved[(kind, name)] = _memory_domain(admin, seeder, remote_config, name)
        elif kind == "collection":
            resolved[(kind, name)] = _collection(analyst_a, seeder, remote_config, name)
        else:
            pytest.fail(f"agents setup: no creator for knowledge kind {kind!r}", pytrace=False)
    return resolved


@pytest.fixture(scope="module", params=AGENT_IDS)
def agent(request, analyst_a_session, knowledge, seeder, remote_config) -> dict:
    entry = next(e for e in AGENT_ENTRIES if e["slug"] == request.param)
    create, update = content.agent_payload(
        entry, prefix=remote_config.prefix, resolve=lambda kind, name: knowledge[(kind, name)]
    )
    response = analyst_a_session.post(AGENTS, json=create)
    if response.status_code in (404, 501) or (
        response.status_code == 403 and (json_or_none(response) or {}).get("kind") == "agent_profiles_disabled"
    ):
        pytest.skip(f"agent profiles unavailable on the instance; {brief(response)}")
    assert response.status_code == 201, f"agents: create {entry['slug']} as the analyst session; {brief(response)}"
    body = _body(response)
    seeder.register_cleanup(
        f"agent {entry['slug']} ({body['id']})", delete_action(analyst_a_session, f"{AGENTS}/{body['id']}")
    )
    return {"entry": entry, "create": create, "update": update, "body": body}


def _scope_pairs(rows: list[dict]) -> set[tuple[str, str]]:
    return {(str(r.get("item_type")), str(r.get("item_id"))) for r in rows}


def _expected_pairs(entry: dict, knowledge: dict) -> set[tuple[str, str]]:
    return {(kind, knowledge[(kind, name)]) for kind, name in content.knowledge_refs(entry)}


def test_agent_create_needs_a_session(admin, analyst_a, analyst_a_session, knowledge, seeder, remote_config):
    entry = AGENT_ENTRIES[0]
    create, _ = content.agent_payload(entry, prefix=remote_config.prefix, resolve=lambda k, n: knowledge[(k, n)])
    create["slug"] = content.prefixed_slug(remote_config.prefix, f"pat-{entry['slug']}")
    response = analyst_a.post(AGENTS, json=create)
    if response.status_code == 201:
        leaked = _body(response)["id"]
        seeder.register_cleanup(f"agent pat ({leaked})", delete_action(analyst_a_session, f"{AGENTS}/{leaked}"))
    if agent_chat_setup_on(admin):
        assert response.status_code == 201, (
            f"agents: with agent_chat_setup on, a person's own token creates an agent; {brief(response)}"
        )
    else:
        assert response.status_code in (401, 403), f"agents: a PAT must not create an agent; {brief(response)}"


def test_agent_create_resolves_knowledge(agent, analyst_a_session, knowledge):
    entry, create, body = agent["entry"], agent["create"], agent["body"]
    assert body.get("slug") == create["slug"], "agents: the prefixed slug must be kept"
    assert body.get("name") == create["name"], "agents: the prefixed name must be kept"
    assert body.get("status") == entry["status"], f"agents: status must be {entry['status']!r}"
    assert sorted(body.get("knowledge") or []) == sorted(create["knowledge"]), (
        "agents: the declared knowledge must be the resolved resource ids"
    )
    detail = analyst_a_session.get(f"{AGENTS}/{body['id']}")
    assert detail.status_code == 200, f"agents: the owner must read the agent; {brief(detail)}"
    got = _body(detail)
    assert _expected_pairs(entry, knowledge) <= _scope_pairs(got.get("scope") or []), (
        "agents: every knowledge id must be classified into its scope row (data_package, memory_domain, collection)"
    )
    missing = [t for t in content.planted_tokens(entry) if t not in str(got.get("system_prompt"))]
    assert not missing, f"agents: the system prompt lost planted tokens {missing}"


def test_agent_update_sets_memory_write_mode(agent, analyst_a_session):
    body, update = agent["body"], agent["update"]
    response = analyst_a_session.put(f"{AGENTS}/{body['id']}", json=update)
    assert response.status_code == 200, f"agents: PUT with memory_write_mode must succeed; {brief(response)}"
    detail = _body(analyst_a_session.get(f"{AGENTS}/{body['id']}"))
    assert detail.get("memory_write_mode") == update["memory_write_mode"], (
        f"agents: memory_write_mode must read back as {update['memory_write_mode']!r}, got {detail.get('memory_write_mode')!r}"
    )
    assert sorted(detail.get("knowledge") or []) == sorted(agent["create"]["knowledge"]), (
        "agents: an update that does not name knowledge must keep it"
    )


def test_agent_scope_replace(agent, analyst_a_session, knowledge):
    entry, body = agent["entry"], agent["body"]
    kind, name = content.knowledge_refs(entry)[0]
    item = {"item_type": kind, "item_id": knowledge[(kind, name)]}
    response = analyst_a_session.put(f"{AGENTS}/{body['id']}/scope", json={"items": [item]})
    assert response.status_code == 200, f"agents: PUT scope must succeed; {brief(response)}"
    assert _scope_pairs(_body(response).get("items") or []) == {(kind, item["item_id"])}, (
        "agents: the scope response must echo the one item"
    )
    detail = _body(analyst_a_session.get(f"{AGENTS}/{body['id']}"))
    assert _scope_pairs(detail.get("scope") or []) == {(kind, item["item_id"])}, "agents: scope PUT replaces the set"


def test_agent_token_mint_and_revoke(agent, analyst_a_session, seeder, remote_config):
    body = agent["body"]
    minted = analyst_a_session.post(
        f"{AGENTS}/{body['id']}/tokens",
        json={"name": f"{remote_config.prefix}agent-{agent['entry']['slug']}", "expires_in_days": 1},
    )
    assert minted.status_code in (200, 201), f"agents: the owner session must mint an agent token; {brief(minted)}"
    token = _body(minted)
    assert token.get("token") and token.get("agent_id") == body["id"], "agents: the mint must return a bound token"
    seeder.register_cleanup(
        f"agent token ({token['id']})", delete_action(analyst_a_session, f"/auth/tokens/{token['id']}")
    )
    with RemoteClient(remote_config.base_url, token["token"], remote_config.http_timeout_s, label="agent-pat") as c:
        before = c.get(TOKEN_PROBE)
        assert before.status_code not in (401, 403), f"agents: a fresh agent token must authenticate; {brief(before)}"
        revoked = analyst_a_session.delete(f"/auth/tokens/{token['id']}")
        assert revoked.status_code == 204, f"agents: the owner must revoke the agent token; {brief(revoked)}"
        after = c.get(TOKEN_PROBE)
        assert after.status_code == 401, f"agents: a revoked agent token must be refused; {brief(after)}"
    row = _body(analyst_a_session.get(f"/auth/tokens/{token['id']}"))
    assert row.get("revoked_at"), "agents: the token row must record the revocation"


def test_agent_memory_listing_is_empty(agent, analyst_a_session):
    response = analyst_a_session.get(f"{AGENTS}/{agent['body']['id']}/memories")
    assert response.status_code == 200, f"agents: the owner must list memories; {brief(response)}"
    assert _body(response).get("data") == [], "agents: a new agent has no memories"


def test_agent_hidden_from_other_analyst(agent, persona_clients):
    response = persona_clients["analyst_b"].get(f"{AGENTS}/{agent['body']['id']}")
    assert response.status_code == 404, f"agents: another analyst must not read the agent; {brief(response)}"


@pytest.mark.llm
def test_agent_answers_with_its_code_word(analyst_a_session, knowledge, seeder, personas, remote_config):
    entry = next(e for e in AGENT_ENTRIES if e["status"] == "ready")
    create, _ = content.agent_payload(entry, prefix=remote_config.prefix, resolve=lambda k, n: knowledge[(k, n)])
    create["slug"] = content.prefixed_slug(remote_config.prefix, f"run-{entry['slug']}")
    response = analyst_a_session.post(AGENTS, json=create)
    assert response.status_code == 201, f"agents: create the run agent; {brief(response)}"
    agent_id = _body(response)["id"]
    seeder.register_cleanup(f"agent run ({agent_id})", delete_action(analyst_a_session, f"{AGENTS}/{agent_id}"))
    question = entry["questions"][0]
    with RemoteClient(
        remote_config.base_url, personas["analyst_a"].pat, remote_config.stream_timeout_s, label="analyst_a:pat"
    ) as caller:
        answer = caller.post(f"{AGENTS}/{create['slug']}/responses", json={"input": question["q"]})
    if _run_unavailable(answer):
        pytest.skip(f"agent runs are unavailable on this instance; {brief(answer)}")
    assert answer.status_code == 200, f"agents: the run must answer; {brief(answer)}"
    found = question["expect"] in json.dumps(_body(answer))
    assert found, "agents: the answer must carry the planted code word"


def test_agent_delete(agent, analyst_a_session):
    body = agent["body"]
    response = analyst_a_session.delete(f"{AGENTS}/{body['id']}")
    assert response.status_code == 204, f"agents: the owner must delete the agent; {brief(response)}"
    after = analyst_a_session.get(f"{AGENTS}/{body['id']}")
    assert after.status_code == 404, f"agents: a deleted agent must be gone; {brief(after)}"
