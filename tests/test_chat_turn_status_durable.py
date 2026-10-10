from __future__ import annotations

import pytest

from app.chat import durable_turns
from app.chat.types import Surface
from app.coordination.factory import reset_coordination_for_tests
from tests._fake_chat_turns import FakeTurnsRepo
from tests.test_chat_turn_status import _client_and_session

READ_CALLS = {"list_turns", "get_owner"}


@pytest.fixture(autouse=True)
def _fresh_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _seed(fake: FakeTurnsRepo, chat_id: str) -> None:
    fake.owners[chat_id] = {
        "chat_id": chat_id,
        "owner_gateway": "gw-a",
        "generation": 1,
        "lease_live": True,
        "quiesce_generation": None,
        "quiesce_sandbox_id": None,
    }
    base = {"chat_id": chat_id, "generation": 1, "sandbox_id": "sbx", "user_email": "u@x", "evidence": "unknown"}
    fake.turns[(chat_id, "done-one")] = {
        **base,
        "turn_id": "done-one",
        "seq": 1,
        "exec_state": "ended",
        "outcome": "completed",
        "evidence": "verified",
    }
    fake.turns[(chat_id, "running-one")] = {
        **base,
        "turn_id": "running-one",
        "seq": 2,
        "exec_state": "delivered",
        "outcome": None,
    }
    fake.turns[(chat_id, "queued-one")] = {
        **base,
        "turn_id": "queued-one",
        "seq": 3,
        "exec_state": "delivered",
        "outcome": None,
    }


@pytest.fixture
def durable(monkeypatch):
    fake = FakeTurnsRepo(sessions=None)
    monkeypatch.setattr(durable_turns, "enabled", lambda: True)
    monkeypatch.setattr(durable_turns, "chat_turns_repo", lambda: fake)
    return fake


def test_with_the_switch_off_the_answers_carry_no_turns_block(monkeypatch):
    monkeypatch.setattr(durable_turns, "enabled", lambda: False)
    client, _repo, session = _client_and_session()
    assert "turns" not in client.get(f"/api/chat/sessions/{session.id}/status").json()
    assert "turns" not in client.post(f"/api/chat/sessions/{session.id}/ticket").json()["turn_status"]


def test_pending_turns_are_always_listed_and_terminal_ones_only_when_asked_for(durable):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id)
    plain = client.get(f"/api/chat/sessions/{session.id}/status").json()["turns"]
    assert [(t["turn_id"], t["state"]) for t in plain] == [("running-one", "running"), ("queued-one", "queued")]
    asked = client.get(f"/api/chat/sessions/{session.id}/status?turn_ids=done-one").json()["turns"]
    assert [(t["turn_id"], t["state"], t["evidence"]) for t in asked] == [
        ("done-one", "completed", "verified"),
        ("running-one", "running", "unknown"),
        ("queued-one", "queued", "unknown"),
    ]


def test_an_expired_lease_reports_the_pending_turns_as_stale(durable):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id)
    durable.owners[session.id]["lease_live"] = False
    turns = client.get(f"/api/chat/sessions/{session.id}/status").json()["turns"]
    assert {t["state"] for t in turns} == {"stale"}


def test_a_quiescing_conversation_reports_quiescing(durable):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id)
    durable.owners[session.id]["quiesce_generation"] = 1
    turns = client.get(f"/api/chat/sessions/{session.id}/status").json()["turns"]
    assert {t["state"] for t in turns} == {"quiescing"}


def test_more_than_twenty_ids_is_refused(durable):
    client, _repo, session = _client_and_session()
    ids = ",".join(f"t{i}" for i in range(21))
    assert client.get(f"/api/chat/sessions/{session.id}/status?turn_ids={ids}").status_code == 422
    ids = ",".join(f"t{i}" for i in range(20))
    assert client.get(f"/api/chat/sessions/{session.id}/status?turn_ids={ids}").status_code == 200


def test_the_status_read_only_reads(durable):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id)
    for _ in range(3):
        client.get(f"/api/chat/sessions/{session.id}/status?turn_ids=done-one")
    assert set(durable.calls) <= READ_CALLS
    assert durable.turn(session.id, "running-one")["exec_state"] == "delivered"


def test_someone_elses_conversation_is_still_a_404_and_reads_nothing(durable):
    client, repo, _session = _client_and_session()
    from app.chat.types import Surface

    other = repo.create_session(user_email="bob@test.com", surface=Surface.WEB)
    _seed(durable, other.id)
    assert client.get(f"/api/chat/sessions/{other.id}/status?turn_ids=done-one").status_code == 404
    assert durable.calls == []


def test_the_ticket_carries_the_same_turns(durable):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id)
    body = client.post(f"/api/chat/sessions/{session.id}/ticket").json()
    assert [t["turn_id"] for t in body["turn_status"]["turns"]] == ["running-one", "queued-one"]
    assert "turn_in_flight" in body


def test_durability_is_reported_per_conversation_not_from_the_switch_alone(durable):
    client, repo, tracked = _client_and_session()
    untracked = repo.create_session(user_email=tracked.user_email, surface=Surface.WEB)
    _seed(durable, tracked.id)
    tracked_body = client.get(f"/api/chat/sessions/{tracked.id}/status").json()
    untracked_body = client.get(f"/api/chat/sessions/{untracked.id}/status").json()
    assert tracked_body["durable"] is True
    assert untracked_body["durable"] is False and untracked_body["turns"] == []
    ticket = client.post(f"/api/chat/sessions/{untracked.id}/ticket").json()
    assert ticket["turn_status"]["durable"] is False


def test_a_conversation_with_an_owner_but_no_turns_yet_is_tracked(durable):
    client, _repo, session = _client_and_session()
    durable.acquire_owner(session.id, "gw-a", 60.0)
    body = client.get(f"/api/chat/sessions/{session.id}/status").json()
    assert body["durable"] is True and body["turns"] == []
