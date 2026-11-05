from __future__ import annotations

import asyncio
import json
from collections import deque
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from tests.db_pg.test_agent_schedule_proposals_pg import GRANTEE, OWNER, _live_turn
from tests.db_pg.test_agent_schedule_proposals_pg import world as _steering_world

steering_world = _steering_world

pytestmark = pytest.mark.pg_only


def test_steering_preserves_original_turn_and_refuses_foreign_or_finished_turn(steering_world):
    from app.chat import inbound, routing
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager, LiveSession, SinkEntry
    from app.chat.persistence import ChatRepository
    from app.chat.steering import SteeringRefused
    from app.chat.steering_state import steering_of
    from app.chat.turn_context import publish_turn, read_turn
    from app.chat.types import SessionState
    from src.repositories import audit_repo, chat_message_repo

    session = _live_turn(steering_world)
    turn_id = read_turn(session.id).turn_id
    writes = []

    async def drain():
        return None

    transport = SimpleNamespace(write=lambda value: writes.append(json.loads(value)), drain=drain)
    manager = ChatManager(
        provider=SimpleNamespace(),
        workdir_mgr=None,
        repo=ChatRepository(None),
        config=ChatConfig(enabled=True, harness="copilot", provider="docker"),
    )
    live = LiveSession(
        chat_id=session.id,
        user_email=OWNER,
        state=SessionState.ACTIVE,
        handle=SimpleNamespace(stdin=transport),
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
        agent_id=steering_world.agent_id,
        turn_id=turn_id,
        turn_in_flight=True,
        turns_undone=deque([turn_id, "queued-next"]),
    )
    manager._live[session.id] = live
    assert routing.claim_session(session.id, routing.this_gateway_id())

    async def run():
        with pytest.raises(SteeringRefused):
            await manager.steer(session.id, turn_id, "Use euros", sender_email=GRANTEE, client_msg_id="foreign")
        await manager.steer(session.id, turn_id, "Use euros", sender_email=OWNER, client_msg_id="amendment")
        assert writes == [{"type": "steer", "turn_id": turn_id, "text": "Use euros", "client_msg_id": "amendment"}]
        assert list(live.turns_undone) == [turn_id, "queued-next"]
        assert live.turn_id == turn_id
        amendment = chat_message_repo().get_message_by_client_msg_id(session.id, "steer:amendment")
        assert (amendment.content, amendment.sender_email, amendment.turn_id) == ("Use euros", OWNER, turn_id)
        assert read_turn(session.id).message_id != amendment.id
        results = []

        class RecordingSocket:
            async def send_json(self, frame):
                results.append(dict(frame))

        live.sinks = [SinkEntry(participant_email=OWNER, sink=RecordingSocket())]
        messages_before = chat_message_repo().list_messages(session.id)
        audits_before = audit_repo().count_for_user("owner1")
        for status in ("requested", "unconfirmed", "delivered"):
            if status != "requested":
                await manager._broadcast_steering_result(
                    live,
                    {
                        "type": "steer_result",
                        "turn_id": turn_id,
                        "client_msg_id": "amendment",
                        "status": status,
                    },
                )
            await manager.steer(session.id, turn_id, "Use euros", sender_email=OWNER, client_msg_id="amendment")
            assert results[-1]["status"] == status
            assert results[-1]["message_id"] == amendment.id
        with pytest.raises(SteeringRefused, match="client_msg_id_conflict"):
            await manager.steer(session.id, turn_id, "Use dollars", sender_email=OWNER, client_msg_id="amendment")
        preserved = chat_message_repo().get_message_by_client_msg_id(session.id, "steer:amendment")
        assert preserved.content == "Use euros"
        assert steering_of(preserved).status == "delivered"
        assert [message.id for message in chat_message_repo().list_messages(session.id)] == [
            message.id for message in messages_before
        ]
        assert audit_repo().count_for_user("owner1") == audits_before
        assert len(writes) == 1
        original_handle = live.handle
        original_generation = live.runner_generation

        for mutation in ("owner", "fenced", "quiescing", "paused", "handle", "generation", "finished"):
            results.clear()

            class AuthorityChangingSocket:
                async def send_json(self, frame, change=mutation):
                    results.append(dict(frame))
                    if frame.get("type") != "steer_result" or frame.get("status") != "requested":
                        return
                    if change == "owner":
                        routing.release_session(session.id, routing.this_gateway_id())
                        assert routing.claim_session(session.id, "new-review-owner")
                        live.fenced = True
                    elif change == "fenced":
                        live.fenced = True
                    elif change == "quiescing":
                        live.quiescing = True
                    elif change == "paused":
                        live.state = SessionState.PAUSED
                    elif change == "handle":
                        live.handle = SimpleNamespace(stdin=transport)
                    elif change == "generation":
                        live.runner_generation += 1
                    else:
                        live.turn_in_flight = False

            live.sinks = [SinkEntry(participant_email=OWNER, sink=AuthorityChangingSocket())]
            await manager.steer(
                session.id, turn_id, f"Race with {mutation}", sender_email=OWNER, client_msg_id=f"race-{mutation}"
            )
            assert results[-1]["status"] == "rejected", mutation
            assert results[-1]["reason"] == ("owner_changed" if mutation == "owner" else "too_late"), mutation
            assert [value["text"] for value in writes] == ["Use euros"], mutation
            assert (
                chat_message_repo().get_message_by_client_msg_id(session.id, f"steer:race-{mutation}").turn_id
                == turn_id
            )
            if mutation == "owner":
                routing.release_session(session.id, "new-review-owner")
                assert routing.claim_session(session.id, routing.this_gateway_id())
            live.fenced = False
            live.quiescing = False
            live.state = SessionState.ACTIVE
            live.handle = original_handle
            live.runner_generation = original_generation
            live.turn_in_flight = True

        live.sinks = [SinkEntry(participant_email=OWNER, sink=RecordingSocket())]
        await manager.steer(
            session.id, turn_id, "Race with finished", sender_email=OWNER, client_msg_id="race-finished"
        )
        assert results[-1]["status"] == "rejected"
        assert results[-1]["reason"] == "too_late"
        assert len(writes) == 1
        results.clear()

        class FinishingSocket:
            async def send_json(self, frame):
                results.append(dict(frame))
                if frame.get("type") == "steer_result" and frame.get("status") == "requested":
                    live.turns_undone.popleft()

        live.sinks = [SinkEntry(participant_email=OWNER, sink=FinishingSocket())]
        await manager.steer(session.id, turn_id, "Race with completion", sender_email=OWNER, client_msg_id="racing")
        assert results[-1]["status"] == "rejected" and results[-1]["reason"] == "too_late"
        assert [value["text"] for value in writes] == ["Use euros"]
        assert chat_message_repo().get_message_by_client_msg_id(session.id, "steer:racing").turn_id == turn_id
        with pytest.raises(SteeringRefused, match="too_late"):
            await manager.steer(session.id, turn_id, "A late update", sender_email=OWNER, client_msg_id="late")
        assert chat_message_repo().get_message_by_client_msg_id(session.id, "steer:late") is None
        assert len(writes) == 1
        manager._live.pop(session.id)
        routing.release_session(session.id, routing.this_gateway_id())
        assert routing.claim_session(session.id, "another-gateway")
        await manager.steer(session.id, turn_id, "Forwarded update", sender_email=OWNER, client_msg_id="forwarded")
        forwarded = inbound.read_new(session.id, 0)
        assert [(entry["command"], entry["turn_id"], entry["sender"]) for entry in forwarded] == [
            ("steer", turn_id, OWNER)
        ]
        assert chat_message_repo().get_message_by_client_msg_id(session.id, "steer:forwarded") is None
        publish_turn(session.id, replace(read_turn(session.id), user_id="grantee1"))
        with pytest.raises(SteeringRefused, match="human_turn_required"):
            await manager.steer(
                session.id, turn_id, "Wrong source principal", sender_email=OWNER, client_msg_id="wrong-source"
            )
        assert len(inbound.read_new(session.id, 0)) == 1

    asyncio.run(run())


def test_steering_outcomes_survive_history_and_restore_without_redelivering_rejected_input(steering_world, monkeypatch):
    from app.chat import routing
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager, LiveSession, SinkEntry
    from app.chat.persistence import ChatRepository
    from app.chat.steering_state import steering_of
    from app.chat.turn_context import read_turn
    from app.chat.types import SessionState
    from tests.db_pg.test_agent_schedule_proposals_pg import _auth

    world = steering_world
    session = _live_turn(world)
    turn_id = read_turn(session.id).turn_id
    repo = ChatRepository(None)
    manager = ChatManager(
        provider=SimpleNamespace(),
        workdir_mgr=None,
        repo=repo,
        config=ChatConfig(enabled=True, harness="copilot", provider="docker"),
    )
    repo.append_message(session_id=session.id, role="assistant", content="Earlier answer", turn_id=turn_id)
    writes = []

    async def drain():
        return None

    transport = SimpleNamespace(write=lambda value: writes.append(json.loads(value)), drain=drain)
    live = LiveSession(
        chat_id=session.id,
        user_email=OWNER,
        state=SessionState.ACTIVE,
        handle=SimpleNamespace(stdin=transport),
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
        agent_id=world.agent_id,
        turn_id=turn_id,
        turn_in_flight=True,
        turns_undone=deque([turn_id]),
    )
    manager._live[session.id] = live
    assert routing.claim_session(session.id, routing.this_gateway_id())
    feedback = []
    persisted_feedback = []

    class FeedbackSocket:
        async def send_json(self, frame):
            if frame.get("type") != "steer_result":
                return
            feedback.append(dict(frame))
            row = repo.get_message_by_client_msg_id(session.id, f"steer:{frame['client_msg_id']}")
            persisted_feedback.append((frame["status"], steering_of(row).status))
            if frame["client_msg_id"] == "rejected" and frame["status"] == "requested":
                live.turns_undone.clear()

    live.sinks = [SinkEntry(participant_email=OWNER, sink=FeedbackSocket())]

    async def run():
        await manager.steer(
            session.id, turn_id, "Rejected currency change", sender_email=OWNER, client_msg_id="rejected"
        )
        rejected = repo.get_message_by_client_msg_id(session.id, "steer:rejected")
        assert steering_of(rejected).status == "rejected"
        assert rejected.content == "Rejected currency change" and writes == []
        repo.append_message(
            session_id=session.id,
            role="user",
            content="Unconfirmed legacy change",
            sender_email=OWNER,
            client_msg_id="steer:legacy",
            turn_id=turn_id,
        )
        fresh = ChatManager(provider=SimpleNamespace(), workdir_mgr=None, repo=repo, config=manager._config)
        excerpt, archive = fresh._build_restore_bundle(session)
        assert "Rejected currency change" not in excerpt + archive
        assert "Unconfirmed legacy change" not in excerpt + archive
        await fresh._redeliver_pending_question(live)
        assert writes == []
        with monkeypatch.context() as state_patch:
            state_patch.setattr(world.client.app.state, "chat_repo", repo, raising=False)
            history = world.client.get(f"/api/chat/sessions/{session.id}/messages", headers=_auth(world.owner))
        assert history.status_code == 200, history.text
        rows = {row["client_msg_id"]: row for row in history.json() if row.get("client_msg_id")}
        assert rows["steer:rejected"]["parts"][0]["steering"]["status"] == "rejected"
        assert rows["steer:legacy"]["parts"][0]["steering"]["status"] == "unconfirmed"
        live.turns_undone.append(turn_id)
        acknowledgments = iter(
            [
                json.dumps(
                    {"type": "steer_result", "turn_id": turn_id, "client_msg_id": "accepted", "status": "delivered"}
                ).encode(),
                b"",
            ]
        )

        async def readline():
            return next(acknowledgments)

        async def acknowledge_then_fail_drain():
            await manager._pump_frames(live)
            raise ConnectionError("transport confirmation lost after SDK acknowledgment")

        live.handle.stdout = SimpleNamespace(readline=readline)
        transport.drain = acknowledge_then_fail_drain
        await manager.steer(
            session.id, turn_id, "Accepted currency change", sender_email=OWNER, client_msg_id="accepted"
        )
        accepted = repo.get_message_by_client_msg_id(session.id, "steer:accepted")
        assert steering_of(accepted).status == "delivered"
        assert feedback[-1]["status"] == "delivered"
        assert steering_of(repo.get_message_by_client_msg_id(session.id, "steer:rejected")).status == "rejected"
        excerpt, archive = fresh._build_restore_bundle(session)
        assert "Accepted currency change" in excerpt and "Accepted currency change" in archive
        assert "User update (delivered)" in excerpt
        assert persisted_feedback
        assert persisted_feedback == [(frame["status"], frame["status"]) for frame in feedback]

    asyncio.run(run())
