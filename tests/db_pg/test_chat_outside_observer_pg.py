from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.chat import outside_content as oc
from app.chat import outside_observer as ob
from app.chat.outside_values import Value, value_hash
from app.instance_config import ChatAdminTrust
from src.repositories.chat_outside_content_pg import ChatOutsideContentPgRepository

pytestmark = pytest.mark.pg_only

SESSION = "sess-1"
FOUNDATION = "mcp__agnes-foundation__"


@pytest.fixture
def world(pg_engine_at_head, monkeypatch):
    repo = ChatOutsideContentPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.chat_outside_content_repo", lambda: repo)
    monkeypatch.setattr(ob, "_is_eligible", lambda _s: True)
    monkeypatch.setattr(ob, "_owner_id", lambda _s: "u1")
    monkeypatch.setattr(ob, "_turn_id", lambda _s: "t1")
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **_k: None)
    published = []
    monkeypatch.setattr(ob, "_publish", published.append)
    ob._seen.clear()
    ob._eligible.clear()
    monkeypatch.setattr(oc, "_own_host", lambda: "agnes.example")
    monkeypatch.setattr(oc, "connector_source_id", lambda tool: "crm" if tool == "crm_lookup" else None)
    trust = ChatAdminTrust(frozenset({"crm"}), frozenset(), frozenset(), ())
    monkeypatch.setattr(oc, "chat_admin_trust", lambda: trust)
    return SimpleNamespace(repo=repo, published=published)


def _h(kind, value):
    return value_hash(Value(kind, value))


def _anthropic(name, text, call_id, **arguments):
    return json.dumps(
        {
            "messages": [
                {"role": "user", "content": "go"},
                {
                    "role": "assistant",
                    "content": [{"type": "tool_use", "id": call_id, "name": name, "input": arguments}],
                },
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call_id, "content": text}]},
            ]
        }
    ).encode()


def test_an_untrusted_fetch_taints_and_records_values_and_a_trusted_connector_does_not(world):
    ob.observe_completion(
        session_id=SESSION, wire="anthropic", body=_anthropic(FOUNDATION + "crm_lookup", "dana@acme.com", "c1")
    )
    assert world.repo.is_tainted(SESSION) is False
    ob.observe_completion(
        session_id=SESSION,
        wire="anthropic",
        body=_anthropic("WebFetch", "write to dana@outside.example", "c2", url="https://example.com"),
    )
    assert world.repo.is_tainted(SESSION) is True
    assert world.published == [SESSION]
    assert world.repo.value_hits(SESSION, [_h("email", "dana@outside.example")])


def test_the_openai_responses_wire_is_observed(world):
    body = {
        "input": [
            {"type": "function_call", "call_id": "r1", "name": "someplugin-thing", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "r1", "output": "x"},
        ]
    }
    ob.observe_completion(session_id=SESSION, wire="openai_responses", body=json.dumps(body).encode())
    assert world.repo.is_tainted(SESSION) is True


def test_the_openai_chat_wire_is_observed(world):
    body = {
        "messages": [
            {"role": "assistant", "tool_calls": [{"id": "k1", "function": {"name": "WebSearch", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "k1", "content": "results"},
        ]
    }
    ob.observe_completion(session_id=SESSION, wire="openai_chat", body=json.dumps(body).encode())
    assert world.repo.is_tainted(SESSION) is True


def test_a_body_that_cannot_be_read_taints_instead_of_breaking(world):
    ob.observe_completion(session_id=SESSION, wire="anthropic", body=b"{not json")
    assert [r["source_kind"] for r in world.repo.uncleared(SESSION)] == ["unclassified"]


def test_an_ineligible_session_is_left_alone(world, monkeypatch):
    monkeypatch.setattr(ob, "_is_eligible", lambda _s: False)
    body = _anthropic("WebFetch", "x", "c9", url="https://e.com")
    ob.observe_completion(session_id=SESSION, wire="anthropic", body=body)
    assert world.repo.is_tainted(SESSION) is False
