from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.chat import agent_start_deadline


def _deadline(monkeypatch, value):
    def fake_get_value(section, key, default=None):
        if (section, key) == ("agents", "run_start_deadline_seconds"):
            return value
        return default

    monkeypatch.setattr(agent_start_deadline, "get_value", fake_get_value)


class _RecordingManager:
    def __init__(self):
        self.calls: list[str] = []

    async def create_session(self, **kwargs):
        self.calls.append("create_session")
        raise AssertionError("a session must not be created for a run past its start deadline")

    async def send_user_message(self, *args, **kwargs):
        self.calls.append("send_user_message")
        raise AssertionError("a prompt must not be sent for a run past its start deadline")


@pytest.fixture
def chat_loop(monkeypatch):
    from app.chat import agent_usage
    from app.chat import manager as chat_manager
    from app.worker import kinds

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    manager = _RecordingManager()
    monkeypatch.setattr(chat_manager, "get_current_chat_manager", lambda: manager)
    monkeypatch.setattr(chat_manager, "get_current_chat_loop", lambda: loop)
    monkeypatch.setattr(agent_usage, "usage_for_session", lambda a, c: {})
    monkeypatch.setattr(kinds, "_flush_usage_accumulator", lambda: None)
    try:
        yield manager
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)


def _fresh_payload(created_at):
    from app.worker.kinds import JOB_CREATED_AT_PAYLOAD_KEY

    return {
        "mode": "fresh",
        "owner_email": "owner@example.com",
        "agent_id": "a1",
        "prompt": "buy the thing",
        JOB_CREATED_AT_PAYLOAD_KEY: created_at,
    }


def _hours_ago(hours: float) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours)


class TestAQueuedFreshRunPastTheDeadline:
    def test_is_failed_without_creating_a_session_or_sending_the_prompt(self, monkeypatch, chat_loop):
        from app.worker import kinds

        _deadline(monkeypatch, 900)
        with pytest.raises(RuntimeError) as exc:
            kinds._run_agent_response(_fresh_payload(_hours_ago(5)))

        assert chat_loop.calls == []
        message = str(exc.value)
        assert message.startswith(agent_start_deadline.START_DEADLINE_ERROR_PREFIX)
        body = json.loads(message[len(agent_start_deadline.START_DEADLINE_ERROR_PREFIX) :])
        assert body["code"] == "start_deadline_passed"
        assert body["deadline_seconds"] == 900
        assert body["waited_seconds"] >= 5 * 3600 - 5
        assert "was not started" in body["message"]

    def test_a_busy_chat_loop_does_not_let_an_expired_run_start(self, monkeypatch, chat_loop):
        from app.chat import manager as chat_manager
        from app.worker import kinds

        _deadline(monkeypatch, 1)
        loop = chat_manager.get_current_chat_loop()
        loop.call_soon_threadsafe(time.sleep, 1.5)
        accepted = datetime.now(UTC) - timedelta(seconds=0.5)
        with pytest.raises(RuntimeError) as exc:
            kinds._run_agent_response(_fresh_payload(accepted))

        assert chat_loop.calls == []
        assert str(exc.value).startswith(agent_start_deadline.START_DEADLINE_ERROR_PREFIX)

    def test_a_slow_session_start_past_the_deadline_binds_no_mandate_and_sends_no_prompt(self, monkeypatch):
        from app.chat import agent_usage, headless
        from app.chat import manager as chat_manager
        from app.worker import kinds

        calls: list[str] = []

        class SlowManager:
            async def create_session(self, **kwargs):
                calls.append("create_session")
                await asyncio.sleep(1.5)
                return SimpleNamespace(id="chat-slow")

            async def attach(self, *args, **kwargs):
                calls.append("attach")

            async def send_user_message(self, *args, **kwargs):
                calls.append("send_user_message")

        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, daemon=True)
        thread.start()
        monkeypatch.setattr(chat_manager, "get_current_chat_manager", lambda: SlowManager())
        monkeypatch.setattr(chat_manager, "get_current_chat_loop", lambda: loop)
        monkeypatch.setattr(agent_usage, "usage_for_session", lambda a, c: {})
        monkeypatch.setattr(kinds, "_flush_usage_accumulator", lambda: None)

        async def record_mandate(*args, **kwargs):
            calls.append("bind_mandate")

        monkeypatch.setattr(headless, "_bind_mandate", record_mandate)
        _deadline(monkeypatch, 1)
        payload = {
            **_fresh_payload(datetime.now(UTC) - timedelta(seconds=0.5)),
            "mandate": {"amount_usd": "5.00", "task": "buy one report"},
        }
        try:
            with pytest.raises(RuntimeError) as exc:
                kinds._run_agent_response(payload)
        finally:
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=5)

        assert calls == ["create_session"]
        message = str(exc.value)
        body = json.loads(message[len(agent_start_deadline.START_DEADLINE_ERROR_PREFIX) :])
        assert body["code"] == "start_deadline_passed"
        assert body["session_id"] == "chat-slow"
        assert "no prompt was sent" in body["message"]
        assert "no session was created" not in body["message"]

    def test_a_naive_or_iso_timestamp_counts_as_utc(self, monkeypatch):
        _deadline(monkeypatch, 900)
        naive = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=2)
        assert agent_start_deadline.start_deadline_refusal(naive) is not None
        assert agent_start_deadline.start_deadline_refusal(naive.isoformat()) is not None


class TestRunsTheDeadlineDoesNotStop:
    def test_a_fresh_run_within_the_deadline_starts(self, monkeypatch, chat_loop):
        from app.chat import headless
        from app.worker import kinds

        reached: list[dict] = []

        async def fake_one_shot(manager, **kwargs):
            reached.append(kwargs)
            return {"chat_id": "c1", "answer": "done", "timed_out": False}

        monkeypatch.setattr(headless, "run_one_shot", fake_one_shot)
        _deadline(monkeypatch, 900)
        result = kinds._run_agent_response(_fresh_payload(datetime.now(UTC) - timedelta(seconds=30)))
        assert result["answer"] == "done"
        assert len(reached) == 1

    def test_a_continue_job_waiting_on_a_running_turn_is_exempt(self, monkeypatch, chat_loop):
        from app.chat import headless
        from app.worker import kinds
        from app.worker.kinds import JOB_CREATED_AT_PAYLOAD_KEY

        waited: list[str] = []

        async def fake_await_completion(manager, *, chat_id, **kwargs):
            waited.append(chat_id)
            return {"chat_id": chat_id, "answer": "finished", "timed_out": False}

        monkeypatch.setattr(headless, "await_completion", fake_await_completion)
        _deadline(monkeypatch, 60)
        payload = {
            "mode": "continue",
            "chat_id": "c-running",
            "agent_id": "a1",
            JOB_CREATED_AT_PAYLOAD_KEY: _hours_ago(6),
        }
        result = kinds._run_agent_response(payload)
        assert waited == ["c-running"]
        assert result["answer"] == "finished"

    def test_zero_disables_the_deadline(self, monkeypatch, chat_loop):
        from app.chat import headless
        from app.worker import kinds

        reached: list[dict] = []

        async def fake_one_shot(manager, **kwargs):
            reached.append(kwargs)
            return {"chat_id": "c1", "answer": "late but wanted", "timed_out": False}

        monkeypatch.setattr(headless, "run_one_shot", fake_one_shot)
        _deadline(monkeypatch, 0)
        result = kinds._run_agent_response(_fresh_payload(_hours_ago(24)))
        assert result["answer"] == "late but wanted"
        assert len(reached) == 1

    def test_a_payload_without_an_acceptance_time_is_not_refused(self, monkeypatch):
        _deadline(monkeypatch, 60)
        assert agent_start_deadline.start_deadline_refusal(None) is None


class TestTheDeadlineSetting:
    def test_default_is_fifteen_minutes(self, monkeypatch):
        _deadline(monkeypatch, None)
        assert agent_start_deadline.run_start_deadline_seconds() == 900

    def test_it_is_read_on_every_check(self, monkeypatch):
        accepted = datetime.now(UTC) - timedelta(minutes=10)
        _deadline(monkeypatch, 900)
        assert agent_start_deadline.start_deadline_refusal(accepted) is None
        _deadline(monkeypatch, 300)
        assert agent_start_deadline.start_deadline_refusal(accepted) is not None

    @pytest.mark.parametrize("raw", ["soon", -5, True])
    def test_an_unreadable_value_falls_back_to_the_default(self, monkeypatch, raw):
        _deadline(monkeypatch, raw)
        assert agent_start_deadline.run_start_deadline_seconds() == 900


class TestTheAgeCountsFromTheOriginalAcceptance:
    def test_the_worker_hands_the_job_creation_time_to_the_handler(self):
        from app.worker.kinds import JOB_CREATED_AT_PAYLOAD_KEY, _payload_for_handler

        created = _hours_ago(3)
        job = {"id": "j1", "kind": "agent_response", "created_at": created, "payload_json": {"mode": "fresh"}}
        payload = _payload_for_handler(job)
        assert payload[JOB_CREATED_AT_PAYLOAD_KEY] == created
        assert JOB_CREATED_AT_PAYLOAD_KEY not in job["payload_json"]

    def test_other_kinds_are_untouched(self):
        from app.worker.kinds import JOB_CREATED_AT_PAYLOAD_KEY, _payload_for_handler

        job = {"id": "j1", "kind": "jira-refresh", "created_at": _hours_ago(3), "payload_json": {"x": 1}}
        assert JOB_CREATED_AT_PAYLOAD_KEY not in _payload_for_handler(job)

    def test_a_deferred_job_keeps_its_original_age(self, monkeypatch, chat_loop):
        from app.worker import kinds
        from app.worker.kinds import _payload_for_handler

        _deadline(monkeypatch, 900)
        job = {
            "id": "j1",
            "kind": "agent_response",
            "created_at": _hours_ago(2),
            "run_after": datetime.now(UTC) - timedelta(seconds=5),
            "attempts": 1,
            "payload_json": {"mode": "fresh", "owner_email": "owner@example.com", "agent_id": "a1", "prompt": "p"},
        }
        with pytest.raises(RuntimeError) as exc:
            kinds._run_agent_response(_payload_for_handler(job))
        assert str(exc.value).startswith(agent_start_deadline.START_DEADLINE_ERROR_PREFIX)
        assert chat_loop.calls == []


class TestTheRunAndTheJobSayWhy:
    def _error(self, monkeypatch) -> str:
        _deadline(monkeypatch, 900)
        refusal = agent_start_deadline.start_deadline_refusal(_hours_ago(4))
        assert refusal is not None
        return agent_start_deadline.start_deadline_error(refusal)

    def test_the_run_closes_failed_with_the_code(self, monkeypatch):
        from app.chat.agent_run_close import close_agent_run_for_job
        from src import repositories

        calls: list[dict] = []

        class FakeRepo:
            def close_by_job_id(self, job_id, status, **kw):
                calls.append({"job_id": job_id, "status": status, **kw})
                return True

        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRepo())
        error = self._error(monkeypatch)
        close_agent_run_for_job({"id": "job_1", "kind": "agent_response"}, "failed", error=error)

        assert len(calls) == 1
        assert calls[0]["status"] == "failed"
        assert calls[0]["error_code"] == "start_deadline_passed"
        assert "was not started" in calls[0]["error_message"]
        assert calls[0]["session_id"] is None

    def test_the_job_error_is_structured(self, monkeypatch):
        from app.api.agent_runtime import _serialize_error

        body = _serialize_error(self._error(monkeypatch))
        assert body["code"] == "start_deadline_passed"
        assert body["deadline_seconds"] == 900

    def test_the_schedules_tab_offers_a_retry(self):
        from src.agent_runs import fix_for

        fix = fix_for({"status": "failed", "error_code": "start_deadline_passed", "agent_id": "a1"})
        assert fix["kind"] == "retry"


class TestTheAdminSetting:
    def test_it_is_declared_for_server_config(self):
        from app.api import admin

        assert "agents" in admin._EDITABLE_SECTIONS
        assert admin._SECTION_BASELINE_EFFECT["agents"] == "live"
        field = admin._KNOWN_FIELDS["agents"]["run_start_deadline_seconds"]
        assert field["kind"] == "int"
        assert field["default"] == agent_start_deadline.DEFAULT_RUN_START_DEADLINE_SECONDS

    @pytest.mark.parametrize("value", [0, 60, 900, 7200])
    def test_a_whole_number_of_seconds_is_accepted(self, value):
        from app.api.admin import _validate_agents_section

        _validate_agents_section({"agents": {"run_start_deadline_seconds": value}})

    @pytest.mark.parametrize(
        "patch",
        [
            {"run_start_deadline_seconds": -1},
            {"run_start_deadline_seconds": "15m"},
            {"run_start_deadline_seconds": True},
            {"run_start_deadline_seconds": 1.5},
            {"execution": {"max_turns_ceiling": 5}},
            {"inbound_triggers": {"enabled": True}},
        ],
    )
    def test_anything_else_is_refused(self, patch):
        from fastapi import HTTPException

        from app.api.admin import _validate_agents_section

        with pytest.raises(HTTPException) as exc:
            _validate_agents_section({"agents": patch})
        assert exc.value.status_code == 422
