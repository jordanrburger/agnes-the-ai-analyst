from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Iterator

import pytest
import sqlalchemy as sa

from app import instance_config
from app.chat.config import ChatConfig
from app.chat.early_admission import (
    AdmissionInterrupted,
    EarlyAdmissionRefused,
    admit_user_message,
    pending_refusal_reason,
    request_digest,
)
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.coordination.factory import reset_coordination_for_tests
from src import db_pg
from src.duckdb_conn import _open_duckdb
from src.repositories import (
    agents_repo,
    chat_turns_repo,
    resource_grants_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from tests.db_pg._schema_replay import url_string


@pytest.fixture
def admission_service(pg_engine_with_schema, monkeypatch) -> Iterator[tuple[ChatRepository, ChatConfig, dict]]:
    monkeypatch.setenv("DATABASE_URL", url_string(pg_engine_with_schema))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    config = {
        "features": {
            "chat_durable_turns": True,
            "copilot_conversations": True,
            "agent_job_durable_runs": True,
            "agent_run_cancel": True,
        }
    }
    monkeypatch.setattr(instance_config, "_instance_config", config)
    db_pg.dispose()
    reset_coordination_for_tests()
    conn = _open_duckdb(":memory:")
    repo = ChatRepository(conn)
    group = user_groups_repo().create("Chat readers")
    resource_grants_repo().create(group["id"], "chat", "chat")
    for user_id, email in (("owner", "owner@example.com"), ("other", "other@example.com")):
        users_repo().create(user_id, email, user_id)
        user_group_members_repo().add_member(user_id, group["id"], "manual")
    try:
        yield (
            repo,
            ChatConfig(
                enabled=True,
                provider="docker",
                harness="copilot",
                rate_messages_per_hour=1,
                daily_anthropic_spend_usd=0,
                max_session_tokens=0,
            ),
            config,
        )
    finally:
        conn.close()
        db_pg.dispose()
        reset_coordination_for_tests()


def test_saved_question_is_atomic_and_duplicate_does_not_spend_another_message(
    admission_service, pg_engine_with_schema
):
    repo, config, _settings = admission_service
    chat = repo.create_session(user_email="owner@example.com", surface=Surface.WEB)
    digest = request_digest("the original question", {})

    async def run():
        legacy_chat = repo.create_session(user_email="owner@example.com", surface=Surface.WEB)
        legacy_message = repo.append_message(
            session_id=legacy_chat.id,
            role="user",
            content="older question",
            sender_email="owner@example.com",
            client_msg_id="older-submit",
            turn_id="historical-turn",
        )
        repo.append_message(
            session_id=legacy_chat.id, role="assistant", content="already answered", turn_id="historical-turn"
        )
        legacy = await admit_user_message(
            repo,
            config,
            legacy_chat.id,
            "older question",
            sender_email="owner@example.com",
            client_msg_id="older-submit",
            request_digest=request_digest("older question", {}),
            dispatch_options={},
        )
        assert (legacy.status, legacy.turn_id, legacy.message_id, legacy.exec_state, legacy.outcome) == (
            "duplicate",
            "historical-turn",
            legacy_message.id,
            None,
            None,
        )
        assert chat_turns_repo().list_pending_turns(legacy_chat.id) == []
        result = await admit_user_message(
            repo,
            config,
            chat.id,
            "first composed fence",
            sender_email="owner@example.com",
            client_msg_id="submit-1",
            request_digest=digest,
            dispatch_options={},
        )
        duplicate = await admit_user_message(
            repo,
            config,
            chat.id,
            "new composed fence",
            sender_email="owner@example.com",
            client_msg_id="submit-1",
            request_digest=digest,
            dispatch_options={},
        )
        assert result.status == "accepted"
        assert duplicate.status == "duplicate"
        assert (duplicate.turn_id, duplicate.message_id, duplicate.seq) == (
            result.turn_id,
            result.message_id,
            result.seq,
        )
        with pytest.raises(RuntimeError, match="rate_limit_exceeded"):
            await admit_user_message(
                repo,
                config,
                chat.id,
                "another question",
                sender_email="owner@example.com",
                client_msg_id="submit-2",
                request_digest=request_digest("another question", {}),
                dispatch_options={},
            )
        return result

    result = asyncio.run(run())
    with pg_engine_with_schema.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT m.content, t.exec_state, t.generation, t.user_message_id FROM chat_messages m JOIN chat_turns t ON t.chat_id=m.session_id AND t.turn_id=m.turn_id WHERE m.session_id=:chat"
            ),
            {"chat": chat.id},
        ).all()
    assert [tuple(row) for row in rows] == [("first composed fence", "pending", None, result.message_id)]


def test_early_socket_admission_echoes_once_after_ack_to_live_sinks(admission_service, tmp_path):
    from dataclasses import replace

    from app.api.chat import _admit_on_socket, _RefusalBudget
    from tests.chat_fakes import FakeWS
    from tests.test_chat_durable_turns import VerifyingProvider, _manager

    repo, _config, settings = admission_service
    manager = _manager(tmp_path, VerifyingProvider(), repo)
    manager._config = replace(manager._config, harness="copilot")
    chat = repo.create_session(user_email="owner@example.com", surface=Surface.WEB)

    async def run():
        sender, peer = FakeWS(), FakeWS()
        await manager.attach(chat.id, sender)
        await manager.add_sink(chat.id, peer, chat.user_email, replay_history=False)
        sender.sent.clear()
        peer.sent.clear()
        frame = {
            "type": "user_msg",
            "text": "Keep both tabs in sync",
            "client_msg_id": "echo-submit",
            "admission_protocol": 1,
        }
        try:
            await _admit_on_socket(
                sender, manager, repo, chat.id, chat.user_email, frame, advertised=True, budget=_RefusalBudget()
            )
            ack = next(item for item in sender.sent if item["type"] == "user_message_ack")
            saved = repo.get_message_by_client_msg_id(chat.id, "echo-submit")
            assert saved is not None and ack["message_id"] == saved.id
            echoed = [item for item in peer.sent if item["type"] == "user_msg"]
            assert len(echoed) == 1
            keys = ("content", "sender_email", "message_id", "client_msg_id", "turn_id")
            assert {key: echoed[0][key] for key in keys} == {
                "content": frame["text"],
                "sender_email": chat.user_email,
                "message_id": saved.id,
                "client_msg_id": "echo-submit",
                "turn_id": saved.turn_id,
            }
            ordered = [item["type"] for item in sender.sent if item["type"] in {"user_message_ack", "user_msg"}]
            assert ordered == ["user_message_ack", "user_msg"]
            assert [item for item in sender.sent if item["type"] == "user_msg"] == echoed
            settings["features"]["copilot_conversations"] = False
            await _admit_on_socket(
                sender, manager, repo, chat.id, chat.user_email, frame, advertised=False, budget=_RefusalBudget()
            )
            assert [item for item in sender.sent if item["type"] == "user_message_ack"][-1]["duplicate"] is True
            assert [item for item in sender.sent if item["type"] == "user_msg"] == echoed
            assert [item for item in peer.sent if item["type"] == "user_msg"] == echoed
            await _admit_on_socket(
                sender,
                manager,
                repo,
                chat.id,
                chat.user_email,
                {**frame, "admission_protocol": 2},
                advertised=True,
                budget=_RefusalBudget(),
            )
            assert sender.sent[-1] == {
                "type": "user_message_nack",
                "reason": "invalid_submit",
                "client_msg_id": "echo-submit",
            }
            assert [item for item in sender.sent if item["type"] == "user_msg"] == echoed
            assert [item for item in peer.sent if item["type"] == "user_msg"] == echoed
        finally:
            await manager.shutdown(budget_s=2)

    asyncio.run(run())



def test_a_plain_submit_ack_and_echo_carry_the_turn_of_the_saved_message(admission_service):
    from types import SimpleNamespace

    from app.api.chat import _deliver_user_msg
    from tests.chat_fakes import FakeWS

    repo, _config, _settings = admission_service
    chat = repo.create_session(user_email="owner@example.com", surface=Surface.WEB)
    echoes: list[dict] = []

    class Manager:
        async def send_user_message(self, chat_id, text, *, sender_email, client_msg_id):
            return repo.append_message(
                session_id=chat_id,
                role="user",
                content=text,
                sender_email=sender_email,
                turn_id="turn-plain",
                client_msg_id=client_msg_id,
            ).id

        async def announce_user_message(self, chat_id, **kwargs):
            echoes.append(kwargs)

    ws = FakeWS()
    ws.app = SimpleNamespace(state=SimpleNamespace(chat_repo=repo))
    asyncio.run(
        _deliver_user_msg(ws, Manager(), chat.id, "A second topic", sender_email=chat.user_email, client_msg_id="plain")
    )
    assert ws.sent[-1]["type"] == "user_message_ack" and ws.sent[-1]["turn_id"] == "turn-plain"
    assert echoes[-1]["turn_id"] == "turn-plain"


def test_live_switch_denies_new_work_but_saved_work_is_revalidated_and_can_settle(admission_service):
    repo, config, settings = admission_service
    chat = repo.create_session(user_email="owner@example.com", surface=Surface.WEB)

    async def run():
        with pytest.raises(EarlyAdmissionRefused, match="actor_access_revoked"):
            await admit_user_message(
                repo,
                config,
                chat.id,
                "foreign question",
                sender_email="other@example.com",
                client_msg_id="foreign",
                request_digest=request_digest("foreign question", {}),
                dispatch_options={},
            )
        result = await admit_user_message(
            repo,
            config,
            chat.id,
            "saved question",
            sender_email="owner@example.com",
            client_msg_id="saved",
            request_digest=request_digest("saved question", {}),
            dispatch_options={},
        )
        assert result.status == "accepted"
        from collections import OrderedDict

        from app.chat.context_clear import ContextClearRefused
        from app.chat.manager import ChatManager

        manager = ChatManager.__new__(ChatManager)
        manager._repo = repo
        manager._live = {}
        manager._session_locks = OrderedDict()
        with pytest.raises(ContextClearRefused, match="Wait for the answer"):
            await manager.clear_context(chat.id, sender_email=chat.user_email)
        assert chat_turns_repo().get_turn(chat.id, result.turn_id)["exec_state"] == "pending"
        settings["features"]["copilot_conversations"] = False
        duplicate = await admit_user_message(
            repo,
            config,
            chat.id,
            "a recomposed saved question",
            sender_email="owner@example.com",
            client_msg_id="saved",
            request_digest=request_digest("saved question", {}),
            dispatch_options={},
        )
        assert (duplicate.status, duplicate.turn_id, duplicate.message_id) == (
            "duplicate",
            result.turn_id,
            result.message_id,
        )
        with pytest.raises(EarlyAdmissionRefused, match="early_admission_unavailable"):
            await admit_user_message(
                repo,
                config,
                chat.id,
                "later",
                sender_email="owner@example.com",
                client_msg_id="later",
                request_digest=request_digest("later", {}),
                dispatch_options={},
            )
        assert (
            await pending_refusal_reason(
                repo, config, chat.id, sender_email="owner@example.com", actor_user_id="owner", dispatch_options={}
            )
            is None
        )
        assert (
            await pending_refusal_reason(
                repo,
                config,
                chat.id,
                sender_email="owner@example.com",
                actor_user_id="owner",
                dispatch_options={"selection": {}},
            )
            == "companion_access_revoked"
        )
        users_repo().update("owner", active=False)
        reason = await pending_refusal_reason(
            repo, config, chat.id, sender_email="owner@example.com", actor_user_id="owner", dispatch_options={}
        )
        assert reason == "actor_access_revoked"
        assert chat_turns_repo().settle_pending(chat.id, result.turn_id, actor_user_id="owner", reason=reason)
        row = chat_turns_repo().get_turn(chat.id, result.turn_id)
        assert (row["exec_state"], row["outcome"], row["evidence_source"]) == ("ended", "not_answered", "not_submitted")
        assert repo.get_message_by_client_msg_id(chat.id, "foreign") is None
        assert repo.get_message_by_client_msg_id(chat.id, "later") is None

    asyncio.run(run())


@pytest.mark.parametrize("commit_succeeds", [True, False])
def test_cancelled_caller_keeps_claim_until_database_admission_settles(
    admission_service, pg_engine_with_schema, commit_succeeds, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace
    from threading import Event

    from app.chat.manager import UserMessageClaimBusy, _msg_claim_key
    from app.coordination.factory import coordination
    from tests._wait import wait_until

    repo, base_config, _settings = admission_service
    config = replace(base_config, rate_messages_per_hour=2)
    chat = repo.create_session(user_email="owner@example.com", surface=Surface.WEB)
    entered = Event()
    release = Event()

    def gate(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().startswith("INSERT INTO chat_turns") and not entered.is_set():
            entered.set()
            assert release.wait(5)
            if not commit_succeeds:
                raise RuntimeError("admission transaction rejected")

    factory_engine = db_pg.get_engine()
    sa.event.listen(factory_engine, "before_cursor_execute", gate)

    async def submit(client_id="cancelled-submit", text="saved once"):
        return await admit_user_message(
            repo,
            config,
            chat.id,
            text,
            sender_email="owner@example.com",
            client_msg_id=client_id,
            request_digest=request_digest(text, {}),
            dispatch_options={},
        )

    settled = Event()
    receipts = []

    def collect_receipt(completion):
        receipts.append(completion.exception() or completion.result())
        settled.set()

    def reject_telemetry(**_kwargs):
        raise RuntimeError("audit sink unavailable after commit")

    monkeypatch.setattr("app.chat.early_admission.write_audit", reject_telemetry)

    async def cancel_while_committing():
        original = asyncio.create_task(submit())
        assert await asyncio.to_thread(entered.wait, 5)
        original.cancel()
        with pytest.raises(AdmissionInterrupted) as interrupted:
            await original
        interrupted.value.completion.add_done_callback(collect_receipt)
        with pytest.raises(UserMessageClaimBusy):
            await submit()
        return interrupted.value.completion

    async def verify_retry():
        if commit_succeeds:
            accepted = await submit()
            assert accepted.status == "duplicate"
            assert receipts[0].status == "accepted"
            assert (accepted.turn_id, accepted.message_id) == (receipts[0].turn_id, receipts[0].message_id)
            assert (await submit("second-submit", "second allowed question")).status == "accepted"
        else:
            await wait_until_claim_released()
            assert isinstance(receipts[0], RuntimeError)
            accepted = await submit()
            assert accepted.status == "accepted"
        with pytest.raises(RuntimeError, match="rate_limit_exceeded"):
            await submit("over-limit", "do not accept")
        assert len(repo.list_messages(chat.id)) == (2 if commit_succeeds else 1)

    async def wait_until_claim_released():
        await asyncio.to_thread(
            wait_until,
            lambda: coordination().lease_owner(_msg_claim_key(chat.id, "cancelled-submit")) is None,
            timeout=5,
        )

    loop = asyncio.new_event_loop()
    try:
        with ThreadPoolExecutor() as executor:
            loop.set_default_executor(executor)
            completion = loop.run_until_complete(cancel_while_committing())
            loop.close()
            release.set()
            if commit_succeeds:
                assert completion.result(timeout=5).status == "accepted"
            else:
                with pytest.raises(RuntimeError, match="admission transaction rejected"):
                    completion.result(timeout=5)
            assert settled.wait(5)
        asyncio.run(verify_retry())
    finally:
        release.set()
        if not loop.is_closed():
            loop.close()
        sa.event.remove(factory_engine, "before_cursor_execute", gate)


@pytest.mark.parametrize("startup_stage", ["provider", "workspace", "workspace_resume"])
def test_web_admission_persists_and_stops_before_the_provider_is_ready(
    shared_app, admission_service, tmp_path, monkeypatch, startup_stage
):
    import functools
    import json
    from concurrent.futures import CancelledError
    from dataclasses import replace
    from threading import Event

    from fastapi.testclient import TestClient

    from app.api.chat import _issue_ticket
    from app.auth.dependencies import get_current_user
    from tests.chat_fakes import FakeHandle, FakeProvider
    from tests.test_chat_durable_turns import _manager

    repo, _config, settings = admission_service
    entered = Event()
    release = Event()

    expired = Event()

    class StartingProvider(FakeProvider):
        resume_attempts = 0

        async def resume(self, **kwargs):
            self.resume_attempts += 1
            return await super().resume(**kwargs)

        async def spawn(self, **kwargs):
            if startup_stage == "provider":
                entered.set()
                assert await asyncio.to_thread(release.wait, 30)
            return await super().spawn(**kwargs)

    provider = StartingProvider()
    manager = _manager(tmp_path, provider, repo)
    manager._config = replace(manager._config, harness="copilot")
    if startup_stage != "provider":
        settings["features"]["copilot_harness"] = True
        manager._config = replace(manager._config, harness="copilot")
        original_ensure = manager._workdir_mgr.ensure_user_workdir

        def held_workspace(email):
            entered.set()
            if not release.wait(5):
                expired.set()
                raise RuntimeError("workspace fixture released after gateway stalled")
            return original_ensure(email)

        monkeypatch.setattr(manager._workdir_mgr, "ensure_user_workdir", held_workspace)
    monkeypatch.setitem(shared_app.state._state, "chat_repo", repo)
    monkeypatch.setitem(shared_app.state._state, "chat_manager", manager)
    monkeypatch.setitem(shared_app.dependency_overrides, get_current_user, lambda: users_repo().get_by_id("owner"))
    chat = repo.create_session(user_email="owner@example.com", surface=Surface.WEB)
    if startup_stage == "workspace_resume":
        from datetime import UTC, datetime

        from app.chat.copilot_routing import current_ready
        from app.chat.manager import LiveSession
        from app.chat.types import COPILOT_ROUTING_PROTOCOL_VERSION, SessionState

        handle = FakeHandle()
        handle.sandbox_id = "existing-paused-workspace"
        provider.paused[handle.sandbox_id] = handle
        repo.set_sandbox_ref(chat.id, sandbox_id=handle.sandbox_id, runner_pid=handle.pid)

        async def confirm_paused_runner():
            generation = await manager._durable.prepare(chat.id)
            live = LiveSession(
                chat_id=chat.id,
                user_email=chat.user_email,
                state=SessionState.PAUSED,
                handle=handle,
                started_at=datetime.now(UTC),
                last_activity=datetime.now(UTC),
                owner_generation=generation,
            )
            assert await manager._confirm_runner_ready(
                live,
                handle,
                live.runner_generation,
                {"relay_protocol_version": COPILOT_ROUTING_PROTOCOL_VERSION, "harness": "copilot"},
            )

        asyncio.run(confirm_paused_runner())
        assert current_ready(repo.get_session(chat.id))
    socket_finished = Event()
    socket_returned = Event()
    socket_path = f"/api/chat/sessions/{chat.id}/stream"

    async def observed_app(scope, receive, send):
        if scope["type"] != "websocket" or scope["path"] != socket_path:
            return await shared_app(scope, receive, send)
        try:
            await shared_app(scope, receive, send)
            socket_returned.set()
        finally:
            socket_finished.set()

    client = TestClient(observed_app)
    ticket = _issue_ticket(chat.id, "owner@example.com")
    proof_complete = False
    closing = None
    try:
        with client.websocket_connect(f"/api/chat/sessions/{chat.id}/stream?ticket={ticket}") as ws:
            closing = None
            try:
                assert ws.receive_json() == {"type": "admission_ready", "protocol": 1}
                ws.send_json(
                    {
                        "type": "user_msg",
                        "text": "save before startup",
                        "client_msg_id": "startup",
                        "admission_protocol": 1,
                    }
                )
                ack = ws.receive_json()
                assert ack["type"] == "user_message_ack" and ack["state"] == "queued"
                saved = repo.get_message_by_client_msg_id(chat.id, "startup")
                assert saved is not None and saved.id == ack["message_id"] and saved.content == "save before startup"
                assert entered.wait(5) and not provider.spawned
                assert not expired.is_set(), "gateway could not acknowledge while workspace preparation was held"
                if startup_stage != "provider":
                    assert provider.resume_attempts == 0
                row = chat_turns_repo().get_turn(chat.id, ack["turn_id"])
                assert row["exec_state"] == "pending" and row["user_message_id"] == saved.id
                stopped = client.post(f"/api/chat/sessions/{chat.id}/turns/cancel", json={"turn_ids": [ack["turn_id"]]})
                assert stopped.status_code == 200
                assert stopped.json()["turns"] == [{"turn_id": ack["turn_id"], "state": "stopped", "signal": None}]
                row = chat_turns_repo().get_turn(chat.id, ack["turn_id"])
                assert (row["exec_state"], row["outcome"], row["evidence_source"]) == (
                    "ended",
                    "stopped",
                    "not_submitted",
                )
                settings["features"]["chat_durable_turns"] = False
                repeated = client.post(
                    f"/api/chat/sessions/{chat.id}/turns/cancel", json={"turn_ids": [ack["turn_id"]]}
                )
                assert repeated.json()["turns"] == stopped.json()["turns"]
                assert repo.get_message_by_client_msg_id(chat.id, "startup").id == saved.id
                assert not provider.spawned
                if startup_stage != "provider":
                    closing = ws.portal.start_task_soon(functools.partial(manager.shutdown, budget_s=0))
                    assert ws.portal.call(lambda: manager._shutting_down)
                    assert not closing.done()
                    assert provider.resume_attempts == 0 and not provider.spawned
                proof_complete = True
            finally:
                release.set()
                if closing is None:
                    ws.portal.call(functools.partial(manager.shutdown, budget_s=2))
                else:
                    closing.result(timeout=10)
                if startup_stage == "provider" and proof_complete:
                    ws.close()
                    assert socket_finished.wait(5)
                    assert socket_returned.is_set()
    except CancelledError:
        if not proof_complete or closing is None:
            raise
        closing.result(timeout=10)
    assert proof_complete
    if startup_stage != "provider":
        assert provider.resume_attempts == 0 and not provider.spawned
        workspace = manager._workdir_mgr.user_workspace("owner@example.com")
        assert (workspace / "CLAUDE.md").read_text() == "d"
    if startup_stage == "workspace_resume":
        assert provider.destroyed == []
        assert repo.get_session(chat.id).sandbox_id == "existing-paused-workspace"
    assert all(
        json.loads(frame).get("type") != "user_msg" for handle in provider.spawned for frame in handle._stdin_buf
    )


@pytest.mark.parametrize("boundary", ["retained", "stolen", "database_error", "cancelled"])
def test_expired_paused_owner_resumes_without_replacing_or_replaying_the_runner(
    admission_service, pg_engine_with_schema, tmp_path, monkeypatch, boundary
):
    import contextlib
    import json
    from dataclasses import replace
    from threading import Event

    from app.chat import routing
    from app.chat.copilot_routing import current_ready
    from app.chat.durable_turns import ChatOwnedElsewhere
    from app.chat.types import SessionState
    from tests.chat_fakes import FakeWS, _wait_until
    from tests.test_chat_durable_turns import VerifyingProvider, _manager

    repo, _config, settings = admission_service
    settings["features"].update(copilot_conversations=True, copilot_model_routing=True)
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "resume-gateway")
    provider = VerifyingProvider()
    manager = _manager(tmp_path, provider, repo)
    manager._config = replace(manager._config, harness="copilot", rate_messages_per_hour=10)
    entered, release = Event(), Event()
    factory_engine = db_pg.get_engine()

    def renewal_boundary(_conn, _cursor, statement, _parameters, _context, _executemany):
        if not statement.startswith("UPDATE chat_owner SET lease_expires_at"):
            return
        entered.set()
        if boundary == "database_error":
            raise RuntimeError("resume ownership unavailable")
        if boundary == "cancelled":
            assert release.wait(5)

    async def run():
        chat = repo.create_session(user_email="owner@example.com", surface=Surface.WEB)
        ws = FakeWS()
        await manager.attach(chat.id, ws)
        live = manager._live[chat.id]
        original = live.handle
        await manager._confirm_runner_ready(
            live,
            original,
            live.runner_generation,
            {"type": "runner_ready", "relay_protocol_version": 3, "harness": "copilot"},
        )
        assert current_ready(repo.get_session(chat.id))
        await manager.send_user_message(chat.id, "first question", sender_email=chat.user_email, turn_id="first")
        original.emit({"type": "assistant_message", "content": "first answer"})
        original.emit({"type": "done"})
        assert await _wait_until(lambda: chat_turns_repo().get_turn(chat.id, "first")["exec_state"] == "ended")
        assert chat_turns_repo().get_turn(chat.id, "first")["outcome"] == "completed"
        await manager._pause_live(live)
        assert live.state == SessionState.PAUSED and not live.turns_undone
        previous = repo.get_session(chat.id)
        with pg_engine_with_schema.begin() as connection:
            connection.execute(
                sa.text("UPDATE chat_owner SET lease_expires_at=now()-interval '1 second' WHERE chat_id=:chat"),
                {"chat": chat.id},
            )
        assert chat_turns_repo().get_owner(chat.id)["lease_live"] is False
        admitted = await admit_user_message(
            repo,
            manager._config,
            chat.id,
            "second question",
            sender_email=chat.user_email,
            client_msg_id="second-submit",
            request_digest=request_digest("second question", {}),
            dispatch_options={},
        )
        assert admitted.status == "accepted"
        if boundary == "stolen":
            assert chat_turns_repo().acquire_owner(chat.id, "successor-gateway", 120) == 2
            repo.set_sandbox_ref(chat.id, sandbox_id="successor-sandbox", runner_pid=77)
            with pytest.raises(ChatOwnedElsewhere):
                await manager._resume_live(live)
            successor = repo.get_session(chat.id)
            assert (successor.sandbox_id, successor.runner_pid) == ("successor-sandbox", 77)
            assert chat_turns_repo().get_owner(chat.id)["generation"] == 2
            assert live.fenced and chat.id not in manager._live
        elif boundary == "database_error":
            sa.event.listen(factory_engine, "before_cursor_execute", renewal_boundary)
            with pytest.raises(RuntimeError, match="resume ownership unavailable"):
                await manager._resume_live(live)
            assert entered.is_set()
        elif boundary == "cancelled":
            sa.event.listen(factory_engine, "before_cursor_execute", renewal_boundary)
            resuming = asyncio.create_task(manager._resume_live(live))
            assert await asyncio.to_thread(entered.wait, 5)
            resuming.cancel()
            await asyncio.sleep(0)
            resuming.cancel()
            await asyncio.sleep(0)
            assert not resuming.done() and live._resume_lock.locked()
            assert provider.paused[original.sandbox_id] is original
            assert provider.destroyed == []
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await resuming
            sa.event.remove(factory_engine, "before_cursor_execute", renewal_boundary)
        if boundary != "stolen":
            after = repo.get_session(chat.id)
            assert (after.sandbox_id, after.runner_pid, after.relay_protocol_version) == (
                previous.sandbox_id,
                previous.runner_pid,
                3,
            )
        if boundary in {"retained", "cancelled"}:
            await manager._dispatch_pending_chat(chat.id)
            assert live.handle is original and live.state == SessionState.ACTIVE
            assert chat_turns_repo().get_owner(chat.id)["lease_live"] is True
            row = chat_turns_repo().get_turn(chat.id, admitted.turn_id)
            assert (row["exec_state"], row["generation"], row["sandbox_id"]) == (
                "delivered",
                1,
                original.sandbox_id,
            )
            await manager._dispatch_pending_chat(chat.id)
            sent = [json.loads(frame) for frame in original._stdin_buf]
            assert [frame["turn_id"] for frame in sent if frame.get("type") == "user_msg"] == [
                "first",
                admitted.turn_id,
            ]
            original.emit({"type": "assistant_message", "content": "second answer"})
            original.emit({"type": "done"})
            assert await _wait_until(
                lambda: chat_turns_repo().get_turn(chat.id, admitted.turn_id)["exec_state"] == "ended"
            )
        else:
            assert chat_turns_repo().get_turn(chat.id, admitted.turn_id)["exec_state"] == "pending"
            assert [
                json.loads(frame).get("turn_id")
                for frame in original._stdin_buf
                if json.loads(frame).get("type") == "user_msg"
            ] == ["first"]
        assert provider.spawned == [original] and provider.destroyed == []
        await manager.shutdown(budget_s=2)

    try:
        asyncio.run(run())
    finally:
        release.set()
        with contextlib.suppress(sa.exc.InvalidRequestError):
            sa.event.remove(factory_engine, "before_cursor_execute", renewal_boundary)
        for handle in provider.spawned:
            handle.emit_eof()


def _routed_copilot_world(admission_service, tmp_path, monkeypatch, *, announce):
    import json
    from dataclasses import replace

    from app.chat import routing
    from app.chat.copilot_routing import current_ready
    from tests.chat_fakes import FakeHandle
    from tests.test_chat_durable_turns import VerifyingProvider, _manager

    repo, _config, settings = admission_service
    settings["features"].update(copilot_conversations=True, copilot_model_routing=True)
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "ready-gateway")
    chat = repo.create_session(user_email="owner@example.com", surface=Surface.WEB)
    ready_at_write = []

    class RecordingHandle(FakeHandle):
        @property
        def stdin(self):
            outer = self

            class Writer:
                def write(self, data):
                    if json.loads(data).get("type") == "user_msg":
                        ready_at_write.append(current_ready(repo.get_session(chat.id)))
                    outer._stdin_buf.append(data)

                async def drain(self):
                    return None

            return Writer()

    class RecordingProvider(VerifyingProvider):
        announce = False

        async def spawn(self, **kwargs):
            handle = RecordingHandle()
            handle.sandbox_id = f"ready-sbx-{len(self.spawned)}"
            if self.announce:
                handle.emit({"type": "runner_ready", "relay_protocol_version": 3, "harness": "copilot"})
            self.spawned.append(handle)
            return handle

    provider = RecordingProvider()
    provider.announce = announce
    manager = _manager(tmp_path, provider, repo)
    manager._config = replace(manager._config, harness="copilot", rate_messages_per_hour=10)
    return repo, manager, provider, chat, ready_at_write


def _user_turns(handle):
    import json

    return [json.loads(frame)["turn_id"] for frame in handle._stdin_buf if json.loads(frame).get("type") == "user_msg"]


def _run_routed(provider, run):
    try:
        asyncio.run(run())
    finally:
        for handle in provider.spawned:
            handle.emit_eof()


def test_routed_delivery_waits_for_runtime_readiness_before_writing_the_turn(admission_service, tmp_path, monkeypatch):
    from app.chat.copilot_routing import current_ready
    from tests.chat_fakes import FakeWS, _wait_until

    repo, manager, provider, chat, ready_at_write = _routed_copilot_world(
        admission_service, tmp_path, monkeypatch, announce=False
    )

    async def run():
        await manager.attach(chat.id, FakeWS())
        live = manager._live[chat.id]
        handle = live.handle
        assert not current_ready(repo.get_session(chat.id))
        sending = asyncio.create_task(
            manager.send_user_message(chat.id, "first question", sender_email=chat.user_email, turn_id="first")
        )
        done, _ = await asyncio.wait({sending}, timeout=1)
        assert not done
        assert _user_turns(handle) == []
        assert await manager._confirm_runner_ready(
            live,
            handle,
            live.runner_generation,
            {"type": "runner_ready", "relay_protocol_version": 3, "harness": "copilot"},
        )
        await asyncio.wait_for(sending, 5)
        assert _user_turns(handle) == ["first"]
        assert ready_at_write == [True]
        handle.emit({"type": "assistant_message", "content": "first answer"})
        handle.emit({"type": "done"})
        assert await _wait_until(lambda: chat_turns_repo().get_turn(chat.id, "first")["exec_state"] == "ended")
        live.routing_ready.clear()
        await asyncio.wait_for(
            manager.send_user_message(chat.id, "second question", sender_email=chat.user_email, turn_id="second"),
            5,
        )
        assert _user_turns(handle) == ["first", "second"]
        assert ready_at_write == [True, True]
        agents_repo().create(
            id="pinned-agent",
            owner_user_id="owner",
            name="Pinned agent",
            slug="pinned-agent",
            model="claude-sonnet-5-5",
            status="ready",
        )
        pinned = repo.create_session(user_email="owner@example.com", surface=Surface.WEB, agent_id="pinned-agent")
        await manager.attach(pinned.id, FakeWS())
        pinned_live = manager._live[pinned.id]
        assert pinned_live.copilot_preparation_allowed and not pinned_live.routing_ready.is_set()
        await asyncio.wait_for(
            manager.send_user_message(pinned.id, "pinned question", sender_email=chat.user_email, turn_id="pinned"),
            5,
        )
        assert _user_turns(pinned_live.handle) == ["pinned"]
        await manager.shutdown(budget_s=2)

    _run_routed(provider, run)


def test_routed_recovery_redelivers_the_unanswered_turn_once_the_replacement_is_ready(
    admission_service, tmp_path, monkeypatch
):
    from tests.chat_fakes import FakeWS, _wait_until
    from tests.test_chat_durable_turns import _crash

    repo, manager, provider, chat, ready_at_write = _routed_copilot_world(
        admission_service, tmp_path, monkeypatch, announce=True
    )

    async def run():
        await manager.attach(chat.id, FakeWS())
        live = manager._live[chat.id]
        await asyncio.wait_for(live.routing_ready.wait(), 5)
        old = live.handle
        await asyncio.wait_for(
            manager.send_user_message(chat.id, "first question", sender_email=chat.user_email, turn_id="first"), 5
        )
        old.emit({"type": "assistant_message", "content": "first answer"})
        old.emit({"type": "done"})
        assert await _wait_until(lambda: chat_turns_repo().get_turn(chat.id, "first")["exec_state"] == "ended")
        repo.append_message(
            session_id=chat.id, role="user", content="unanswered question", sender_email=chat.user_email
        )
        _crash(live)
        await asyncio.wait_for(manager._respawn_fresh(live), 5)
        replacement = live.handle
        assert replacement is not old
        assert len(_user_turns(replacement)) == 1
        assert ready_at_write == [True, True]
        assert live.current_pump is not None and not live.current_pump.done()
        assert live.current_wait is not None and not live.current_wait.done()
        await manager.shutdown(budget_s=2)

    _run_routed(provider, run)


def test_routed_delivery_waits_again_when_the_turn_boundary_replaces_the_runner(
    admission_service, tmp_path, monkeypatch
):
    from tests.chat_fakes import FakeWS, _wait_until

    repo, manager, provider, chat, ready_at_write = _routed_copilot_world(
        admission_service, tmp_path, monkeypatch, announce=True
    )
    replaced = []

    async def replacing_refresh(live):
        if not replaced:
            await manager._respawn_native_runner_for_profile_change(live)
            replaced.append(live.handle)

    async def run():
        await manager.attach(chat.id, FakeWS())
        live = manager._live[chat.id]
        await asyncio.wait_for(live.routing_ready.wait(), 5)
        old = live.handle
        provider.announce = False
        monkeypatch.setattr(manager, "_refresh_native_exec_profile", replacing_refresh)
        sending = asyncio.create_task(
            manager.send_user_message(chat.id, "first question", sender_email=chat.user_email, turn_id="first")
        )
        assert await _wait_until(lambda: bool(replaced))
        replacement = replaced[0]
        assert replacement is not old and not live.routing_ready.is_set()
        done, _ = await asyncio.wait({sending}, timeout=1)
        assert not done
        assert _user_turns(replacement) == [] and _user_turns(old) == []
        replacement.emit({"type": "runner_ready", "relay_protocol_version": 3, "harness": "copilot"})
        await asyncio.wait_for(sending, 5)
        assert _user_turns(replacement) == ["first"] and _user_turns(old) == []
        assert ready_at_write == [True]
        await manager.shutdown(budget_s=2)

    _run_routed(provider, run)


def test_routed_recovery_settles_an_unredelivered_turn_and_tells_the_person(admission_service, tmp_path, monkeypatch):
    from app.chat import manager as manager_mod
    from tests.chat_fakes import FakeWS, _wait_until

    repo, manager, provider, chat, ready_at_write = _routed_copilot_world(
        admission_service, tmp_path, monkeypatch, announce=True
    )

    async def run():
        sink = FakeWS()
        await manager.attach(chat.id, sink)
        live = manager._live[chat.id]
        await asyncio.wait_for(live.routing_ready.wait(), 5)
        old = live.handle
        await asyncio.wait_for(
            manager.send_user_message(chat.id, "first question", sender_email=chat.user_email, turn_id="first"), 5
        )
        old.emit({"type": "assistant_message", "content": "first answer"})
        old.emit({"type": "done"})
        assert await _wait_until(lambda: chat_turns_repo().get_turn(chat.id, "first")["exec_state"] == "ended")
        assert await manager._durable.reserve(live, "unanswered", chat.user_email)
        unanswered = repo.append_message(
            session_id=chat.id,
            role="user",
            content="unanswered question",
            sender_email=chat.user_email,
            turn_id="unanswered",
        )
        provider.announce = False
        await manager._respawn_native_runner_for_profile_change(live)
        replacement = live.handle
        assert replacement is not old and not live.routing_ready.is_set()
        assert manager._durable.tracks(live, "unanswered")
        monkeypatch.setattr(manager_mod, "_ROUTING_READY_TIMEOUT_SEC", 0.5)
        await asyncio.wait_for(manager._redeliver_pending_question(live), 5)
        assert _user_turns(replacement) == []
        assert ready_at_write == [True]
        assert live.current_pump is not None and not live.current_pump.done()
        assert live.current_wait is not None and not live.current_wait.done()
        row = chat_turns_repo().get_turn(chat.id, "unanswered")
        assert (row["outcome"], row["outcome_reason"], row["evidence_source"]) == (
            "not_answered",
            "delivery_failed",
            "not_submitted",
        )
        assert not manager._durable.tracks(live, "unanswered")
        failures = [frame for frame in sink.sent if frame.get("kind") == "delivery_failed"]
        assert len(failures) == 1
        assert failures[0]["persisted"] is True
        assert failures[0]["turn_id"] == "unanswered"
        assert failures[0]["persisted_message_id"] == unanswered.id
        await manager.shutdown(budget_s=2)

    _run_routed(provider, run)


def test_a_crash_respawn_that_finds_the_turn_settled_ends_it_for_the_client(admission_service, tmp_path, monkeypatch):
    from tests.chat_fakes import FakeWS, _wait_until

    repo, manager, provider, chat, _ready_at_write = _routed_copilot_world(
        admission_service, tmp_path, monkeypatch, announce=True
    )

    redelivered: list[asyncio.Future] = []
    redeliver = manager._redeliver_pending_question

    async def tracked_redeliver(live):
        done = asyncio.get_running_loop().create_future()
        redelivered.append(done)
        try:
            await redeliver(live)
        except BaseException as exc:
            done.set_exception(exc)
            raise
        done.set_result(None)

    monkeypatch.setattr(manager, "_redeliver_pending_question", tracked_redeliver)

    async def run():
        sink = FakeWS()
        await manager.attach(chat.id, sink)
        live = manager._live[chat.id]
        await asyncio.wait_for(live.routing_ready.wait(), 5)
        old = live.handle
        await asyncio.wait_for(
            manager.send_user_message(chat.id, "crashing question", sender_email=chat.user_email, turn_id="crashing"),
            5,
        )
        assert live.turn_in_flight
        old.emit_eof()
        old.killed = True
        assert await _wait_until(lambda: len(provider.spawned) == 2 and live.handle is provider.spawned[1])
        assert await _wait_until(lambda: bool(redelivered))
        await asyncio.wait_for(redelivered[0], 15)
        row = chat_turns_repo().get_turn(chat.id, "crashing")
        assert (row["outcome"], row["outcome_reason"]) == ("interrupted", "runner_lost")
        done = [frame for frame in sink.sent if frame.get("type") == "done"]
        assert [(frame.get("turn_id"), frame.get("completion")) for frame in done] == [("crashing", "unverified")]
        assert live.turn_in_flight is False
        assert not live.turns_undone
        assert _user_turns(provider.spawned[1]) == []
        await manager.shutdown(budget_s=2)

    _run_routed(provider, run)


def test_early_socket_admission_quotes_the_replied_bubble_and_keeps_only_its_hash(admission_service, tmp_path):
    from dataclasses import replace

    from app.api.chat import _admit_on_socket, _RefusalBudget
    from app.chat.reply_context import split
    from tests.chat_fakes import FakeWS
    from tests.test_chat_durable_turns import VerifyingProvider, _manager

    repo, _config, _settings = admission_service
    manager = _manager(tmp_path, VerifyingProvider(), repo)
    manager._config = replace(manager._config, harness="copilot")
    chat = repo.create_session(user_email="owner@example.com", surface=Surface.WEB)
    repo.append_message(session_id=chat.id, role="assistant", content="Revenue grew 8 %.", turn_id="t-answer")
    quote = "Revenue grew 8 %. " * 400

    async def run():
        sender = FakeWS()
        await manager.attach(chat.id, sender)
        frame = {
            "type": "user_msg",
            "text": "Why so little?",
            "client_msg_id": "reply-submit",
            "admission_protocol": 1,
            "reply_to": {"turn_id": "t-answer", "text": quote},
        }
        try:
            await _admit_on_socket(
                sender, manager, repo, chat.id, chat.user_email, frame, advertised=True, budget=_RefusalBudget()
            )
            assert any(item["type"] == "user_message_ack" for item in sender.sent)
            saved = repo.get_message_by_client_msg_id(chat.id, "reply-submit")
            assert saved is not None
            payload, question = split(saved.content)
            assert question == "Why so little?"
            assert payload["turn_id"] == "t-answer" and payload["text"].startswith("Revenue grew 8 %.")
            assert len(payload["text"]) <= 1000
            with db_pg.get_engine().connect() as conn:
                dispatch = conn.execute(
                    sa.text("SELECT admission_payload -> 'dispatch' FROM chat_turns WHERE chat_id = :c"),
                    {"c": chat.id},
                ).scalar_one()
            assert dispatch["reply_to"] == {
                "turn_id": "t-answer",
                "text_sha256": hashlib.sha256(payload["text"].encode("utf-8")).hexdigest(),
            }
        finally:
            await manager.shutdown(budget_s=2)

    asyncio.run(run())
