from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api import chat as chat_api
from app.api.chat import _companion_turn_in_flight, turn_status
from app.auth.dependencies import get_current_user
from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal
from app.chat.session_status import STATUS_KV_PREFIX
from app.chat.types import Surface
from app.coordination.factory import coordination, reset_coordination_for_tests
from tests.test_chat_api import TEST_USER, _make_app

WINDOW = 1800


@pytest.fixture(autouse=True)
def _fresh_coordination(monkeypatch):
    reset_coordination_for_tests()
    monkeypatch.setattr(chat_api, "_companion_copy_stale_after_seconds", lambda: WINDOW)
    yield
    reset_coordination_for_tests()


def _ago(seconds: int) -> datetime:
    return datetime.now(UTC) - timedelta(seconds=seconds)


def _publish(chat_id: str, state: str, at) -> None:
    payload = {"chat_id": chat_id, "state": state, "at": at}
    coordination().kv_set(f"{STATUS_KV_PREFIX}{chat_id}", json.dumps(payload), ttl_s=600)


def _msg(role: str, seconds_ago: int, mid: str) -> SimpleNamespace:
    return SimpleNamespace(id=mid, role=role, created_at=_ago(seconds_ago))


class _Repo:
    def __init__(self, newest_first):
        self._rows = newest_first

    def list_recent_messages(self, chat_id, *, limit=500):
        return self._rows[:limit]


class _Mgr:
    def __init__(self, running=False):
        self._running = running

    def is_turn_in_flight(self, chat_id):
        return self._running


def _state(rows, mgr=None):
    return turn_status(mgr, _Repo(rows), "c1")


class TestResolver:
    def test_local_manager_wins(self):
        assert _state([], _Mgr(running=True)).state == "running"

    def test_fresh_busy_snapshot_is_running(self):
        _publish("c1", "running", _ago(30).isoformat())
        assert _state([_msg("user", 40, "u1")]).state == "running"

    def test_awaiting_states_count_as_busy(self):
        _publish("c1", "awaiting_approval", _ago(30).isoformat())
        assert _state([_msg("user", 40, "u1")]).state == "running"

    def test_idle_snapshot_without_newer_activity_is_idle(self):
        _publish("c1", "idle", _ago(600).isoformat())
        rows = [_msg("assistant", 700, "a1"), _msg("user", 800, "u1")]
        status = _state(rows)
        assert status.state == "idle"
        assert status.last_assistant_message_id == "a1"

    def test_stale_idle_snapshot_is_contradicted_by_a_newer_user_message(self):
        _publish("c1", "idle", _ago(3600).isoformat())
        rows = [_msg("user", 60, "u2"), _msg("assistant", 3700, "a1")]
        assert _state(rows).state == "possibly_running"

    def test_contradicted_idle_snapshot_past_the_window_is_uncertain_not_idle(self):
        _publish("c1", "idle", _ago(7200).isoformat())
        rows = [_msg("user", 3600, "u2"), _msg("assistant", 7300, "a1")]
        assert _state(rows).state == "uncertain"

    def test_long_running_busy_snapshot_is_uncertain_never_idle(self):
        _publish("c1", "running", _ago(7200).isoformat())
        assert _state([_msg("user", 7200, "u1")]).state == "uncertain"

    def test_expired_busy_snapshot_with_a_newer_answer_is_idle(self):
        _publish("c1", "running", _ago(7200).isoformat())
        rows = [_msg("assistant", 600, "a2"), _msg("user", 7200, "u1")]
        status = _state(rows)
        assert status.state == "idle"
        assert status.last_assistant_message_id == "a2"

    @pytest.mark.parametrize("stamp", ["not-a-date", "", None, 12345])
    def test_busy_snapshot_without_a_parseable_time_is_not_trusted(self, stamp):
        _publish("c1", "running", stamp)
        assert _state([_msg("user", 40, "u1")]).state == "possibly_running"

    def test_malformed_busy_snapshot_does_not_keep_an_abandoned_turn_alive(self):
        _publish("c1", "running", "garbage")
        assert _state([_msg("user", 7200, "u1")]).state == "idle"

    def test_no_snapshot_unanswered_user_message_inside_window(self):
        assert _state([_msg("user", 60, "u1")]).state == "possibly_running"

    def test_no_snapshot_unanswered_user_message_outside_window_is_abandoned(self):
        assert _state([_msg("user", WINDOW + 60, "u1")]).state == "idle"

    def test_no_snapshot_answered_tail_is_idle(self):
        assert _state([_msg("assistant", 60, "a1"), _msg("user", 90, "u1")]).state == "idle"

    def test_empty_conversation_is_idle_without_an_answer_id(self):
        status = _state([])
        assert (status.state, status.last_assistant_message_id) == ("idle", None)


class TestCompanionProjection:
    def test_possibly_running_blocks_the_copy(self):
        assert _companion_turn_in_flight(None, _Repo([_msg("user", 60, "u1")]), "c1") is True

    def test_uncertain_does_not_block_the_copy_forever(self):
        _publish("c1", "running", _ago(7200).isoformat())
        assert _companion_turn_in_flight(None, _Repo([_msg("user", 7200, "u1")]), "c1") is False

    def test_idle_snapshot_does_not_hide_a_newer_question(self):
        _publish("c1", "idle", _ago(3600).isoformat())
        assert _companion_turn_in_flight(None, _Repo([_msg("user", 60, "u1")]), "c1") is True


def _client_and_session(*, with_manager=True):
    app = _make_app(chat_enabled=True)
    repo = app.state.chat_repo
    session = repo.create_session(user_email=TEST_USER["email"], surface=Surface.WEB)
    if not with_manager:
        del app.state.chat_manager
    return TestClient(app), repo, session


class TestStatusEndpoint:
    def test_owner_reads_the_resolved_state(self):
        client, repo, session = _client_and_session()
        repo.append_message(session_id=session.id, role="user", content="q")
        answer = repo.append_message(session_id=session.id, role="assistant", content="a")
        r = client.get(f"/api/chat/sessions/{session.id}/status")
        assert r.status_code == 200
        assert r.json() == {"state": "idle", "last_assistant_message_id": answer.id}

    def test_api_role_without_a_manager_reports_running_from_the_snapshot(self):
        client, repo, session = _client_and_session(with_manager=False)
        repo.append_message(session_id=session.id, role="user", content="q")
        _publish(session.id, "running", datetime.now(UTC).isoformat())
        r = client.get(f"/api/chat/sessions/{session.id}/status")
        assert r.status_code == 200
        assert r.json()["state"] == "running"

    def test_stale_idle_snapshot_does_not_hide_a_newer_question(self):
        client, repo, session = _client_and_session(with_manager=False)
        _publish(session.id, "idle", _ago(3600).isoformat())
        repo.append_message(session_id=session.id, role="user", content="q")
        assert client.get(f"/api/chat/sessions/{session.id}/status").json()["state"] == "possibly_running"

    def test_get_never_writes(self):
        client, repo, session = _client_and_session()
        repo.append_message(session_id=session.id, role="user", content="q")
        before = [m.id for m in repo.list_messages(session.id)]
        for _ in range(3):
            client.get(f"/api/chat/sessions/{session.id}/status")
        assert [m.id for m in repo.list_messages(session.id)] == before

    def test_unknown_session_is_404(self):
        client, _repo, _session = _client_and_session()
        assert client.get("/api/chat/sessions/chat_nope/status").status_code == 404

    def test_someone_elses_session_is_the_same_404(self):
        client, repo, _session = _client_and_session()
        other = repo.create_session(user_email="bob@test.com", surface=Surface.WEB)
        missing = client.get("/api/chat/sessions/chat_nope/status")
        foreign = client.get(f"/api/chat/sessions/{other.id}/status")
        assert foreign.status_code == 404
        assert foreign.json() == missing.json()

    def test_restricted_principal_gets_404_before_any_lookup(self):
        client, _repo, session = _client_and_session()
        principal = AgentPrincipal(
            session_id=session.id,
            agent_id="agent-1",
            owner_user_id=TEST_USER["id"],
            owner_email=TEST_USER["email"],
            intersection={},
        )
        client.app.dependency_overrides[get_current_user] = lambda: principal
        r = client.get(f"/api/chat/sessions/{session.id}/status")
        assert r.status_code == 404
        assert r.json() == client.get("/api/chat/sessions/chat_nope/status").json()

    def test_hidden_under_view_as_is_404(self, monkeypatch):
        client, _repo, session = _client_and_session()
        monkeypatch.setattr(chat_api.session_audience, "hidden_under_view_as", lambda s, u: True)
        assert client.get(f"/api/chat/sessions/{session.id}/status").status_code == 404


class TestTicketCarriesTheStatus:
    def test_ticket_adds_turn_status_and_keeps_the_boolean(self):
        client, repo, session = _client_and_session()
        repo.append_message(session_id=session.id, role="user", content="q")
        answer = repo.append_message(session_id=session.id, role="assistant", content="a")
        body = client.post(f"/api/chat/sessions/{session.id}/ticket").json()
        assert body["turn_in_flight"] is False
        assert body["turn_status"] == {"state": "idle", "last_assistant_message_id": answer.id}

    def test_boolean_is_true_only_for_running(self):
        client, repo, session = _client_and_session(with_manager=False)
        repo.append_message(session_id=session.id, role="user", content="q")
        body = client.post(f"/api/chat/sessions/{session.id}/ticket").json()
        assert body["turn_status"]["state"] == "possibly_running"
        assert body["turn_in_flight"] is False
        _publish(session.id, "running", datetime.now(UTC).isoformat())
        body = client.post(f"/api/chat/sessions/{session.id}/ticket").json()
        assert body["turn_status"]["state"] == "running"
        assert body["turn_in_flight"] is True


class TestHideRestrictedPrincipal:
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
    def test_each_restricted_principal_gets_404(self, principal):
        with pytest.raises(chat_api.HTTPException) as exc:
            chat_api._hide_restricted_principal(principal)
        assert exc.value.status_code == 404

    def test_a_regular_user_passes(self):
        assert chat_api._hide_restricted_principal(TEST_USER) is None
