from __future__ import annotations

import json
from datetime import UTC, datetime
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
    ob._observed.clear()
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


def test_copilot_tool_names_on_the_anthropic_wire_are_classified(world):
    for call_id, name in enumerate(
        ("agnes-core-create_agent_from_conversation", "agnes-foundation-agent_list", "bash")
    ):
        ob.observe_completion(
            session_id=SESSION, wire="anthropic", body=_anthropic(name, "ok", f"c{call_id}", command="ls")
        )
    assert world.repo.is_tainted(SESSION) is False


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


REAL_IS_ELIGIBLE = ob._is_eligible


def test_the_first_observation_scans_the_whole_history_and_later_ones_only_the_tail(world):
    body = json.loads(_anthropic("WebFetch", "old page text", "c-old", url="https://example.com"))
    body["messages"] += [
        {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
        {"role": "user", "content": "next"},
    ]
    ob.observe_completion(session_id=SESSION, wire="anthropic", body=json.dumps(body).encode())
    assert world.repo.is_tainted(SESSION) is True
    assert world.repo.is_observed(SESSION) is True
    world.repo.clear(SESSION, by_user_id="u1", now=datetime.now(UTC))
    ob._seen.clear()
    ob.observe_completion(session_id=SESSION, wire="anthropic", body=json.dumps(body).encode())
    assert world.repo.is_tainted(SESSION) is False


def test_an_ineligible_answer_is_never_cached_and_the_switch_is_read_live(world, monkeypatch):
    monkeypatch.setattr(ob, "_is_eligible", REAL_IS_ELIGIBLE)
    state = {"eligible": False, "switch": True}
    monkeypatch.setattr(ob, "_compute_eligible", lambda _s: state["eligible"])
    monkeypatch.setattr("app.auth.admin_gate.chat_admin_writes_on", lambda: state["switch"])
    assert ob._is_eligible(SESSION) is False
    state["eligible"] = True
    assert ob._is_eligible(SESSION) is True
    state["switch"] = False
    assert ob._is_eligible(SESSION) is False


def test_results_beyond_the_per_request_cap_taint_as_unclassified(world):
    world.repo.mark_observed(SESSION, datetime.now(UTC))
    uses = [
        {"type": "tool_use", "id": f"k{n}", "name": FOUNDATION + "crm_lookup", "input": {}}
        for n in range(ob.MAX_RESULTS_PER_REQUEST + 1)
    ]
    results = [{"type": "tool_result", "tool_use_id": f"k{n}", "content": "x"} for n in range(len(uses))]
    body = {
        "messages": [
            {"role": "user", "content": "go"},
            {"role": "assistant", "content": uses},
            {"role": "user", "content": results},
        ]
    }
    ob.observe_completion(session_id=SESSION, wire="anthropic", body=json.dumps(body).encode())
    assert [r["source_kind"] for r in world.repo.uncleared(SESSION)] == ["unclassified"]


def test_an_eligibility_check_that_raises_taints_as_unclassified(world, monkeypatch):
    def broken(_s):
        raise RuntimeError("db down")

    monkeypatch.setattr(ob, "_is_eligible", broken)
    ob.observe_completion(
        session_id=SESSION, wire="anthropic", body=_anthropic("WebFetch", "x", "c1", url="https://e.com")
    )
    assert [r["source_kind"] for r in world.repo.uncleared(SESSION)] == ["unclassified"]


def test_the_seen_cache_is_keyed_by_session_and_call(world):
    body = _anthropic("WebFetch", "x", "shared-call", url="https://e.com")
    ob.observe_completion(session_id="sess-a", wire="anthropic", body=body)
    ob.observe_completion(session_id="sess-b", wire="anthropic", body=body)
    assert world.repo.is_tainted("sess-a") is True and world.repo.is_tainted("sess-b") is True


def test_a_repeat_read_of_the_same_source_refreshes_the_banner(world):
    ob.observe_completion(
        session_id=SESSION, wire="anthropic", body=_anthropic("WebFetch", "x", "c1", url="https://example.com")
    )
    ob._observed.clear()
    ob.observe_completion(
        session_id=SESSION, wire="anthropic", body=_anthropic("WebFetch", "y", "c2", url="https://example.com")
    )
    assert len(world.repo.uncleared(SESSION)) == 1
    assert world.published == [SESSION, SESSION]
