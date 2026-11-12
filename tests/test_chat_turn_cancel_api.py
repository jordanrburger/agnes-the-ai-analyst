from __future__ import annotations

import pytest

from app.api import chat as chat_api
from app.auth.dependencies import get_current_user
from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal
from app.chat import agent_run_cancel, durable_turns
from app.chat.types import Surface
from app.coordination.factory import reset_coordination_for_tests
from app.middleware.csrf_origin import CsrfOriginMiddleware
from tests import test_chat_api
from tests._fake_chat_turns import FakeTurnsRepo
from tests.test_chat_api import TEST_USER
from tests.test_chat_turn_status import _client_and_session

socket_client = test_chat_api.fake_provider_client


@pytest.fixture(autouse=True)
def _fresh_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def signals(monkeypatch):
    sent: list[tuple[str, str, str]] = []

    def signal(chat_id, turn_id, run_id):
        sent.append((chat_id, turn_id, run_id))
        return "delivered"

    monkeypatch.setattr(agent_run_cancel, "signal_run", signal)
    monkeypatch.setattr(agent_run_cancel, "signal_turn", lambda chat_id, turn_id: signal(chat_id, turn_id, ""))
    return sent


@pytest.fixture
def durable(monkeypatch):
    fake = FakeTurnsRepo(sessions=None)
    monkeypatch.setattr(chat_api, "durable_turns_enabled", lambda: True)
    monkeypatch.setattr(durable_turns, "enabled", lambda: True)
    monkeypatch.setattr(durable_turns, "chat_turns_repo", lambda: fake)
    monkeypatch.setattr("src.repositories.chat_turns_repo", lambda: fake)
    return fake


def _seed(fake: FakeTurnsRepo, chat_id: str, *turn_ids: str) -> None:
    fake.owners[chat_id] = {
        "chat_id": chat_id,
        "owner_gateway": "gw-a",
        "generation": 1,
        "lease_live": True,
        "quiesce_generation": None,
        "quiesce_sandbox_id": None,
    }
    for seq, turn_id in enumerate(turn_ids, start=1):
        fake.turns[(chat_id, turn_id)] = fake.new_row(
            chat_id, turn_id, seq=seq, sandbox_id="sbx", exec_state="delivered"
        )


def _cancel(client, chat_id, turn_ids):
    return client.post(f"/api/chat/sessions/{chat_id}/turns/cancel", json={"turn_ids": turn_ids})


def test_an_owner_stop_is_recorded_signalled_and_reported_as_requested(durable, signals):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id, "t1", "t2")
    response = _cancel(client, session.id, ["t1"])
    assert response.status_code == 202
    body = response.json()
    assert body["durable"] is True
    assert body["poll_url"] == f"/api/chat/sessions/{session.id}/status"
    assert body["turns"] == [{"turn_id": "t1", "state": "requested", "signal": "delivered"}]
    assert signals == [(session.id, "t1", "")]
    assert durable.turn(session.id, "t1")["stop_requested_at"] is True
    assert durable.turn(session.id, "t2")["stop_requested_at"] is None


def test_the_status_poll_reports_the_stop_until_it_is_confirmed(durable, signals):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id, "t1")
    _cancel(client, session.id, ["t1"])
    polled = client.get(f"/api/chat/sessions/{session.id}/status").json()
    assert [(t["turn_id"], t["stop"]) for t in polled["turns"]] == [("t1", "requested")]
    durable.turn(session.id, "t1").update(
        exec_state="quiesced", outcome="stopped", evidence="verified", stop_confirmed_at=True
    )
    after = client.get(f"/api/chat/sessions/{session.id}/status?turn_ids=t1").json()
    assert [(t["turn_id"], t["state"], t["stop"]) for t in after["turns"]] == [("t1", "stopped", "confirmed")]


def test_a_repeated_stop_keeps_one_request_and_a_confirmed_one_reports_stopped(durable, signals):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id, "t1")
    first = _cancel(client, session.id, ["t1"])
    second = _cancel(client, session.id, ["t1"])
    assert first.json()["turns"][0]["state"] == second.json()["turns"][0]["state"] == "requested"
    durable.turn(session.id, "t1").update(stop_confirmed_at=True)
    third = _cancel(client, session.id, ["t1"])
    assert third.status_code == 200
    assert third.json()["turns"] == [{"turn_id": "t1", "state": "stopped", "signal": None}]


def test_a_turn_that_ended_with_proof_is_finished_and_unknown_ids_are_not_found(durable, signals):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id, "t1")
    durable.turn(session.id, "t1").update(exec_state="ended", outcome="completed", evidence="verified")
    response = _cancel(client, session.id, ["t1", "other-chats-turn"])
    assert response.status_code == 200
    assert [(t["turn_id"], t["state"]) for t in response.json()["turns"]] == [
        ("t1", "finished"),
        ("other-chats-turn", "not_found"),
    ]
    assert signals == []


def test_the_body_is_bounded(durable, signals):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id, "t1")
    assert _cancel(client, session.id, []).status_code == 422
    assert _cancel(client, session.id, [f"t{i}" for i in range(9)]).status_code == 422
    assert client.post(f"/api/chat/sessions/{session.id}/turns/cancel", json={}).status_code == 422


def test_an_empty_stop_on_an_untracked_conversation_signals_the_running_turn(monkeypatch):
    sent: list[tuple] = []

    def signal(chat_id, turn_id, run_id, *, running_only=False):
        sent.append((chat_id, turn_id, run_id, running_only))
        return "delivered"

    monkeypatch.setattr(agent_run_cancel, "signal_run", signal)
    client, _repo, session = _client_and_session()
    response = _cancel(client, session.id, [])
    assert response.status_code == 202
    assert response.json()["turns"] == [] and response.json()["signal"] == "delivered"
    assert sent == [(session.id, None, "", True)]


def test_a_live_participant_may_stop_a_turn_and_a_stranger_may_not(durable, signals, monkeypatch):
    client, repo, _own = _client_and_session()
    other = repo.create_session(user_email="bob@test.com", surface=Surface.WEB)
    _seed(durable, other.id, "t1")
    stranger = _cancel(client, other.id, ["t1"])
    missing = _cancel(client, "chat_nope", ["t1"])
    assert stranger.status_code == 404
    assert stranger.json() == missing.json()
    assert durable.calls == [] and signals == []
    monkeypatch.setattr(chat_api, "_is_live_participant", lambda repo, session, user: True)
    allowed = _cancel(client, other.id, ["t1"])
    assert allowed.status_code == 202
    assert durable.turn(other.id, "t1")["stop_requested_at"] is True


@pytest.mark.parametrize(
    "principal",
    [
        SessionPrincipal(session_id="s", participant_user_ids=[], participant_emails=[], intersection={}),
        AgentPrincipal(session_id="s", agent_id="a", owner_user_id="u", owner_email="o@x", intersection={}),
        DataAppViewerPrincipal(
            slug="x",
            app_id="a",
            owner_user_id="u",
            owner_email="o@x",
            viewer_user_id="v",
            viewer_email="v@x",
            intersection={},
        ),
    ],
)
def test_a_restricted_principal_gets_the_uniform_404_and_changes_nothing(durable, signals, principal):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id, "t1")
    client.app.dependency_overrides[get_current_user] = lambda: principal
    response = _cancel(client, session.id, ["t1"])
    assert response.status_code == 404
    assert response.json() == _cancel(client, "chat_nope", ["t1"]).json()
    assert durable.calls == [] and signals == []


def test_a_conversation_hidden_under_view_as_is_a_404(durable, signals, monkeypatch):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id, "t1")
    monkeypatch.setattr(chat_api.session_audience, "hidden_under_view_as", lambda s, u: True)
    assert _cancel(client, session.id, ["t1"]).status_code == 404
    assert durable.calls == [] and signals == []


def test_a_credential_issued_for_another_conversation_is_refused(durable, signals, monkeypatch):
    client, _repo, session = _client_and_session()
    _seed(durable, session.id, "t1")
    monkeypatch.setattr("app.auth.session_binding.drives_another_session", lambda request, user, chat_id: True)
    response = _cancel(client, session.id, ["t1"])
    assert response.status_code == 403
    assert durable.calls == [] and signals == []


def test_a_cross_origin_cookie_post_is_blocked_before_anything_is_recorded(durable, signals):
    client, _repo, session = _client_and_session()
    client.app.add_middleware(CsrfOriginMiddleware, allowed_origins=set(), enabled=True)
    _seed(durable, session.id, "t1")
    client.cookies.set("access_token", "cookie-value-irrelevant-to-the-origin-check")
    blocked = client.post(
        f"/api/chat/sessions/{session.id}/turns/cancel",
        json={"turn_ids": ["t1"]},
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
    )
    assert blocked.status_code == 403
    assert durable.calls == [] and signals == []
    same_origin = client.post(
        f"/api/chat/sessions/{session.id}/turns/cancel",
        json={"turn_ids": ["t1"]},
        headers={"Sec-Fetch-Site": "same-origin"},
    )
    assert same_origin.status_code == 202


def test_with_the_switch_off_the_signal_is_sent_and_nothing_is_recorded(monkeypatch, signals):
    monkeypatch.setattr(chat_api, "durable_turns_enabled", lambda: False)
    fake = FakeTurnsRepo(sessions=None)
    monkeypatch.setattr("src.repositories.chat_turns_repo", lambda: fake)
    client, _repo, session = _client_and_session()
    response = _cancel(client, session.id, ["t1"])
    assert response.status_code == 202
    assert response.json()["durable"] is False
    assert response.json()["turns"] == [{"turn_id": "t1", "state": "requested", "signal": "delivered"}]
    assert signals == [(session.id, "t1", "")]
    assert fake.calls == []


def test_a_failed_signal_is_reported_as_pending_retry_and_the_request_stays(durable, monkeypatch):
    def broken(chat_id, turn_id, run_id):
        raise RuntimeError("no route to the owner")

    monkeypatch.setattr(agent_run_cancel, "signal_turn", lambda chat_id, turn_id: broken(chat_id, turn_id, ""))
    client, _repo, session = _client_and_session()
    _seed(durable, session.id, "t1")
    response = _cancel(client, session.id, ["t1"])
    assert response.status_code == 202
    assert response.json()["turns"][0]["signal"] == agent_run_cancel.SIGNAL_PENDING_RETRY
    assert durable.turn(session.id, "t1")["stop_requested_at"] is True


def test_each_turn_id_has_a_length_bound(durable, signals):
    client, _repo, session = _client_and_session()
    assert _cancel(client, session.id, ["x" * 129]).status_code == 422
    assert _cancel(client, session.id, [""]).status_code == 422
    assert _cancel(client, session.id, ["x" * 128]).status_code in (200, 202)


@pytest.mark.parametrize("state", ["running", "same_sequence", "completed", "stale"])
def test_socket_stop_records_only_current_live_turns_before_signalling(
    socket_client, durable, signals, monkeypatch, state
):
    from src.repositories import users_repo
    from tests.test_chat_frames_contract import _receive_until

    if users_repo().get_by_id(TEST_USER["id"]) is None:
        users_repo().create(id=TEST_USER["id"], email=TEST_USER["email"], name="Owner")
    monkeypatch.setattr(durable_turns, "enabled", lambda: False)
    chat_id = socket_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    ws_url = socket_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]
    with socket_client.websocket_connect(ws_url) as ws:
        _receive_until(ws, "ready")
        _seed(durable, chat_id, "current", "queued")
        durable.turn(chat_id, "queued")["exec_state"] = "reserved"
        if state == "same_sequence":
            durable.turn(chat_id, "queued").update(exec_state="delivered", seq=durable.turn(chat_id, "current")["seq"])
        elif state == "completed":
            durable.turn(chat_id, "current").update(exec_state="ended", outcome="completed", evidence="verified")
            durable.turn(chat_id, "queued").update(exec_state="ended", outcome="completed", evidence="verified")
        elif state == "stale":
            durable.owners[chat_id]["lease_live"] = False
        monkeypatch.setattr(durable_turns, "enabled", lambda: True)
        ws.send_json({"type": "cancel"})
        result = _receive_until(ws, "cancel_result")[-1]
        active = state in {"running", "same_sequence"}
        assert result["outcome"] == ("delivered" if active else "not_running")
        assert durable.turn(chat_id, "current")["stop_requested_at"] is (True if active else None)
        assert durable.turn(chat_id, "queued")["stop_requested_at"] is (True if state == "same_sequence" else None)
        expected = [(chat_id, "current", "")] if active else []
        if state == "same_sequence":
            expected.append((chat_id, "queued", ""))
        assert signals == expected
        if state == "completed":
            assert durable.turn(chat_id, "current")["outcome"] == "completed"
