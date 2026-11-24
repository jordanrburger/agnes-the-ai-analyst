from __future__ import annotations

import asyncio
import dataclasses
import json
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
import yaml

from app import instance_config
from app.api import broker
from app.api.broker_agent_policy import usage_accumulator
from app.chat.copilot_runtime import CopilotBridge, _model_request_handler
from app.chat.manager import (
    ChatManager,
    LiveSession,
    daily_spend_usd,
    frame_spend_usd,
    get_current_chat_manager,
    set_current_chat_manager,
    turn_spend_usd,
)
from app.chat.runner import TurnStopSignal
from app.chat.session_status import publish_executing_turn
from app.chat.turn_context import TurnRecord, publish_turn
from app.chat.types import SessionState, Surface
from app.coordination.factory import reset_coordination_for_tests
from src import db_pg
from src.repositories import (
    agent_runs_repo,
    agents_repo,
    audit_repo,
    chat_session_repo,
    chat_turns_repo,
    ticket_repo,
    users_repo,
)
from tests.db_pg._schema_replay import url_string


def _select_harness(settings, harness, *, update_manager=True):
    from app.chat.config import ChatConfig
    from app.secrets import _state_dir

    settings["chat"]["harness"] = harness
    (_state_dir() / "instance.yaml").write_text(
        yaml.safe_dump({"chat": settings["chat"], "features": settings["features"]})
    )
    manager = get_current_chat_manager() if update_manager else None
    config = getattr(manager, "config", None)
    if config is not None:
        manager._config = (
            dataclasses.replace(config, harness=harness)
            if isinstance(config, ChatConfig)
            else SimpleNamespace(**{**vars(config), "harness": harness})
        )


@pytest.fixture
def routing_app(pg_engine_with_schema, e2e_env, shared_app, monkeypatch, request):
    monkeypatch.setenv("DATABASE_URL", url_string(pg_engine_with_schema))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    settings = {
        "features": {
            "copilot_conversations": True,
            "chat_durable_turns": True,
            "agent_job_durable_runs": True,
            "agent_run_cancel": True,
        },
        "chat": {"enabled": True, "provider": "docker", "harness": "copilot"},
    }
    monkeypatch.delenv("AGNES_CHAT_PROVIDER", raising=False)
    monkeypatch.setenv("STATE_DIR", str(e2e_env["data_dir"] / "state"))
    _select_harness(settings, "copilot", update_manager=False)
    monkeypatch.setattr(instance_config, "_instance_config", settings)
    db_pg.dispose()
    reset_coordination_for_tests()
    old_config = getattr(shared_app.state, "chat_config", None)
    shared_app.state.chat_config = SimpleNamespace(
        enabled=True, provider="docker", harness="copilot", llm_provider="anthropic", agent_api_utility_models=[]
    )
    prior_manager = get_current_chat_manager()
    selected_manager = ChatManager.__new__(ChatManager)
    selected_manager._config = shared_app.state.chat_config
    selected_manager._live = {}
    selected_manager._shutting_down = False
    set_current_chat_manager(selected_manager)
    users_repo().create("route-owner", "route@example.test", "Route owner")
    agents_repo().create(
        id="route-agent", owner_user_id="route-owner", name="Route agent", slug="route-agent", status="ready"
    )
    surface_case = getattr(request, "param", "web")
    session = chat_session_repo().create_session(
        user_email="route@example.test",
        surface=Surface.WEB if surface_case == "web" else Surface.API,
        agent_id="route-agent",
    )
    generation = chat_turns_repo().acquire_owner(session.id, "route-gateway", 120)
    assert generation == 1
    assert chat_session_repo().compare_and_set_runner_ref(
        session.id,
        sandbox_id="route-sandbox",
        runner_pid=42,
        expected_sandbox_id=None,
        expected_runner_pid=None,
        owner_gateway="route-gateway",
        owner_generation=generation,
    )
    if surface_case != "background":
        assert (
            chat_turns_repo()
            .reserve_turn(
                session.id, "route-turn", "route-gateway", generation, "route-sandbox", session.user_email, 120
            )
            .status
            == "ok"
        )
        assert chat_turns_repo().mark_delivered(session.id, "route-turn", "route-gateway", generation)
    publish_executing_turn(session.id, "route-turn")
    publish_turn(
        session.id,
        TurnRecord(
            turn_id="route-turn",
            trace_id=None,
            span_id=None,
            started_at=datetime.now(UTC).isoformat(),
            user_id="route-owner",
            agent_id="route-agent",
            surface=session.surface.value,
            workload="chat" if surface_case == "web" else "agent_api",
        ),
    )
    usage_accumulator.flush()
    try:
        yield shared_app, session, settings, pg_engine_with_schema
    finally:
        usage_accumulator.flush()
        shared_app.state.chat_config = old_config
        set_current_chat_manager(prior_manager)
        db_pg.dispose()
        reset_coordination_for_tests()


async def _ready(session, harness="copilot", version=3, expected=None):
    from app.chat import routing

    manager = ChatManager.__new__(ChatManager)
    manager._repo = chat_session_repo()
    manager._config = SimpleNamespace(provider="docker", harness=harness)
    manager._provider = SimpleNamespace(provides_own_credentials=False)
    manager._known_protocol_sessions = set()

    async def drain():
        return None

    handle = SimpleNamespace(
        sandbox_id="route-sandbox",
        pid=42,
        container_id="a" * 64,
        stdin=SimpleNamespace(write=lambda _: None, drain=drain),
    )
    live = LiveSession(
        session.id, session.user_email, SessionState.ACTIVE, handle, datetime.now(UTC), datetime.now(UTC)
    )
    live.owner_generation = 1
    live.expected_runner_protocol = expected
    if expected == 4:
        current = chat_session_repo().get_session(session.id)
        if current.relay_protocol_version is None:
            assert (
                chat_session_repo().compare_and_set_runner_ref(
                    session.id,
                    sandbox_id="route-sandbox",
                    runner_pid=42,
                    expected_sandbox_id=None,
                    expected_runner_pid=None,
                    owner_gateway="route-gateway",
                    owner_generation=1,
                    new_protocol_version=0,
                )
                is False
            )
            assert chat_session_repo().compare_and_set_runner_ref(
                session.id,
                sandbox_id=None,
                runner_pid=None,
                expected_sandbox_id="route-sandbox",
                expected_runner_pid=42,
                owner_gateway="route-gateway",
                owner_generation=1,
            )
            assert chat_session_repo().compare_and_set_runner_ref(
                session.id,
                sandbox_id="route-sandbox",
                runner_pid=42,
                expected_sandbox_id=None,
                expected_runner_pid=None,
                owner_gateway="route-gateway",
                owner_generation=1,
                new_protocol_version=0,
            )
    live.copilot_preparation_allowed = False
    original = routing.this_gateway_id
    routing.this_gateway_id = lambda: "route-gateway"
    frame = {
        "type": "runner_ready",
        "relay_protocol_version": version,
        "harness": harness,
        "copilot_diagnostics": {
            "runner_origin_ns": 123456789,
            "runner_pid": 42,
            "wheel_install_ms": 7,
            "sdk_start_ms": 999,
            "private_context": "PRIVATE_STARTUP",
        },
    }
    try:
        await manager._confirm_runner_ready(live, handle, live.runner_generation, frame)
        assert "copilot_diagnostics" not in frame
    finally:
        routing.this_gateway_id = original
    return manager, live


@pytest.mark.parametrize("version", [2, 3, 4])
def test_reconnecting_sinks_receive_only_current_confirmed_runtime_readiness(fixed_app, monkeypatch, version):
    from app.chat import routing
    from app.chat.push_notify import ChatPushNotifier
    from tests.chat_fakes import FakeWS

    _, session, _, engine = fixed_app
    if version == 2:
        with engine.begin() as conn:
            conn.execute(sa.text("UPDATE agents SET model='claude-sonnet-5-5' WHERE id='route-agent'"))
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")

    async def run():
        manager, live = await _ready(session, version=version, expected=4 if version == 4 else None)
        manager._live = {session.id: live}
        manager._push = ChatPushNotifier()
        manager._shutting_down = False
        pending = asyncio.Event()
        live.current_pump = asyncio.create_task(pending.wait())
        live.current_wait = asyncio.create_task(pending.wait())
        try:
            primary, participant = FakeWS(), FakeWS()
            await manager._seat_sink(live, primary, is_primary=True)
            await manager._seat_participant_sink(live, participant, session.user_email, replay_history=False)
            assert [f["type"] for f in primary.sent] == ["ready", "runner_ready"]
            assert [f["type"] for f in participant.sent] == ["ready", "runner_ready"]
            assert (
                await manager._confirm_runner_ready(
                    live,
                    live.handle,
                    live.runner_generation,
                    {"type": "runner_ready", "relay_protocol_version": version, "harness": "claude-code"},
                )
                is False
            )
            unconfirmed = FakeWS()
            await manager._seat_sink(live, unconfirmed, is_primary=True)
            assert [f["type"] for f in unconfirmed.sent] == ["ready"]
            assert (
                await manager._confirm_runner_ready(
                    live,
                    live.handle,
                    live.runner_generation,
                    {"type": "runner_ready", "relay_protocol_version": version, "harness": "copilot"},
                )
                is True
            )
            old = live.handle
            live.state = SessionState.PAUSED
            await manager._install_runner(live, None)
            parked = FakeWS()
            await manager._seat_sink(live, parked, is_primary=True)
            assert [f["type"] for f in parked.sent] == ["ready"]
            resumed = SimpleNamespace(**vars(old))
            await manager._install_runner(live, resumed)
            live.state = SessionState.ACTIVE
            await manager._push_ticket_frame(live)
            reconnected = FakeWS()
            await manager._seat_sink(live, reconnected, is_primary=True)
            assert [f["type"] for f in reconnected.sent] == ["ready", "runner_ready"]
            entered, release = asyncio.Event(), asyncio.Event()

            class DelayedSink(FakeWS):
                async def send_json(self, frame):
                    if frame["type"] == "runner_ready":
                        entered.set()
                        await release.wait()
                    await super().send_json(frame)

            delayed = DelayedSink()
            seating = asyncio.create_task(manager._seat_sink(live, delayed, is_primary=True))
            try:
                await asyncio.wait_for(entered.wait(), timeout=5)
                replacement_transport = SimpleNamespace(**vars(resumed))
                installing = asyncio.create_task(manager._install_runner(live, replacement_transport))
                await asyncio.sleep(0)
                assert installing.done()
                await installing
                newer = FakeWS()
                await manager._seat_sink(live, newer, is_primary=True)
                assert [f["type"] for f in newer.sent] == ["ready", "runner_ready"]
            finally:
                release.set()
                await seating
            assert delayed.sent[-1]["seq"] < newer.sent[-1]["seq"]
            live.runner_generation += 1
            replaced = FakeWS()
            await manager._seat_sink(live, replaced, is_primary=True)
            assert [f["type"] for f in replaced.sent] == ["ready"]
            live.runner_generation -= 1
            assert chat_turns_repo().release_owner(session.id, "route-gateway", live.owner_generation)
            expired = FakeWS()
            await manager._seat_participant_sink(live, expired, session.user_email, replay_history=False)
            assert [f["type"] for f in expired.sent] == ["ready"]
            replacement = SimpleNamespace(**{**vars(resumed), "container_id": "b" * 64})
            await manager._install_runner(live, replacement)
            assert live.confirmed_runtime is None
        finally:
            live.current_pump.cancel()
            live.current_wait.cancel()
            await asyncio.gather(live.current_pump, live.current_wait, return_exceptions=True)

    asyncio.run(run())


def _body():
    return {
        "model": "claude-haiku-5-5",
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "low"},
        "messages": [
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "opaque", "signature": "signed"},
                    {"type": "tool_use", "id": "business-once", "name": "fixture", "input": {}},
                ],
            },
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "business-once", "content": "42"}]},
        ],
        "system": "stable system",
        "tools": [{"name": "fixture", "input_schema": {"type": "object"}}],
    }


@pytest.fixture
def fixed_app(routing_app):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    app, session, settings, engine = routing_app
    settings["features"].update(copilot_conversations=True)
    group = user_groups_repo().create("Fixed chat readers")
    resource_grants_repo().create(group["id"], "chat", "chat")
    user_group_members_repo().add_member("route-owner", group["id"], "manual")
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_sessions SET agent_thread = 'topic', origin = 'session' WHERE id = :id"),
            {"id": session.id},
        )
    return app, chat_session_repo().get_session(session.id), settings, engine


@pytest.mark.parametrize(
    "boundary",
    [
        "current",
        "ordinary",
        "default",
        "main",
        "disabled",
        "routed",
        "deleted_queued",
        "deleted_active",
        "deleted_account",
        "deleted_bound",
        "deleted_historical",
        "deleted_child_result_race",
    ],
)
def test_background_admission_uses_fixed_worker_authority_and_actual_job_cost(fixed_app, monkeypatch, boundary):
    from app.auth import jwt
    from app.chat.manager import copilot_runner_policy
    from app.chat.persistence import ChatRepository
    from src.repositories import agent_job_protocol_repo, copilot_background_runs_repo, jobs_repo

    app, parent, settings, engine = fixed_app
    monkeypatch.setitem(app.state._state, "chat_repo", ChatRepository(None))
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
    settings["features"]["agent_job_durable_runs"] = True
    settings["chat"]["copilot"] = {"background_run_budget_usd": 0.09}
    observed = []

    async def run():
        if boundary in (
            "ordinary",
            "default",
            "main",
            "deleted_queued",
            "deleted_active",
            "deleted_bound",
            "deleted_historical",
        ):
            with engine.begin() as conn:
                conn.execute(
                    sa.text("UPDATE chat_sessions SET agent_thread=:thread WHERE id=:s"),
                    {"thread": "main" if boundary == "main" else None, "s": parent.id},
                )
                if boundary == "default":
                    conn.execute(sa.text("UPDATE agents SET is_default=TRUE WHERE id='route-agent'"))
        if boundary in ("ordinary", "default"):
            assert copilot_background_runs_repo().unseen_results(parent.id) == []
        if boundary in ("current", "routed"):
            settings["chat"]["copilot"].update(
                background_run_model="claude-haiku-5-5" if boundary == "routed" else "claude-sonnet-5-5",
                background_run_time_limit_seconds=120,
            )
        if boundary == "routed":
            with engine.begin() as conn:
                conn.execute(sa.text("UPDATE agents SET model='claude-sonnet-5-5' WHERE id='route-agent'"))
            await _ready(parent)
        else:
            await _ready(parent, version=4, expected=4)
        parent_scope = "main"
        background_path = "/api/broker/copilot-background"
        parent_headers = {}
        if boundary == "disabled":
            _select_harness(settings, "claude-code")
        parent_ticket = ticket_repo().mint(parent.id, parent_scope)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:

            async def delete_parent():
                from app.auth.jwt import create_access_token

                assert chat_session_repo().compare_and_set_runner_ref(
                    parent.id,
                    sandbox_id=None,
                    runner_pid=None,
                    expected_sandbox_id="route-sandbox",
                    expected_runner_pid=42,
                    owner_gateway="route-gateway",
                    owner_generation=1,
                    expected_protocol_version=4,
                )
                monkeypatch.setitem(app.state._state, "chat_manager", None)
                from decimal import Decimal

                from src.observability.llm_context import LlmCallContext
                from src.observability.llm_record import build_record
                from src.repositories import llm_calls_repo

                priced = build_record(
                    kind="generation",
                    context=LlmCallContext(session_id=parent.id, turn_id="route-turn", user_id="route-owner"),
                    provider="anthropic",
                    upstream="anthropic",
                    model_requested="claude-haiku-5-5",
                    model_response=None,
                    usage={"input_tokens": 100, "output_tokens": 10},
                    latency_ms=7,
                    status="ok",
                ).to_row()
                priced["cost_usd"] = 0.0137
                llm_calls_repo().insert_batch([priced])
                with engine.connect() as conn:
                    spend = conn.execute(sa.text("SELECT sum(cost_usd) FROM llm_calls")).scalar_one()
                stale = copilot_background_runs_repo().get_for_job(admitted["job_id"])
                with engine.begin() as conn:
                    conn.execute(
                        sa.text("UPDATE copilot_background_runs SET updates=CAST(:updates AS jsonb) WHERE job_id=:job"),
                        {
                            "job": admitted["job_id"],
                            "updates": json.dumps(
                                [
                                    {
                                        "update_id": "private-update",
                                        "text": "Private instructions",
                                        "digest": "f" * 64,
                                        "parent_turn_id": "route-turn",
                                        "phase": "queued",
                                        "state": "requested",
                                    }
                                ]
                            ),
                        },
                    )
                if boundary == "deleted_historical":
                    settings["features"]["copilot_conversations"] = False
                    _select_harness(settings, "copilot")
                    with engine.begin() as conn:
                        conn.execute(sa.text("UPDATE chat_sessions SET archived=TRUE WHERE id=:id"), {"id": parent.id})
                    agent_job_protocol_repo().lease_due_deliveries(1, 60)
                    assert (
                        copilot_background_runs_repo().get_for_job(admitted["job_id"])["updates"][0]["text"]
                        == "Private instructions"
                    )
                    with engine.begin() as conn:
                        conn.execute(sa.text("DELETE FROM chat_sessions WHERE id=:id"), {"id": parent.id})
                    assert (
                        copilot_background_runs_repo().get_for_job(admitted["job_id"])["updates"][0]["text"]
                        == "Private instructions"
                    )
                    agent_job_protocol_repo().lease_due_deliveries(1, 60)
                elif boundary == "deleted_account":
                    from concurrent.futures import ThreadPoolExecutor

                    from tests._wait import wait_until

                    claim = copilot_background_runs_repo().hold_parent_root(parent.id)
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        deleting = pool.submit(users_repo().delete, "route-owner")

                        def awaiting_privacy_lock():
                            with engine.connect() as conn:
                                return conn.execute(
                                    sa.text(
                                        "SELECT EXISTS(SELECT 1 FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid WHERE l.locktype='advisory' AND NOT l.granted AND a.query LIKE '%copilot-background-privacy%')"
                                    )
                                ).scalar_one()

                        try:
                            wait_until(awaiting_privacy_lock, timeout=5)
                        finally:
                            claim.release()
                        deleting.result(timeout=5)
                    assert users_repo().get_by_id("route-owner") is None
                else:
                    token = create_access_token("route-owner", parent.user_email)
                    deleted = await client.delete(
                        "/api/chat/sessions/" + parent.id + "/permanent",
                        headers={"authorization": "Bearer " + token},
                    )
                    assert deleted.status_code == 204, deleted.text
                    assert chat_session_repo().get_session(parent.id) is None
                from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

                with pytest.raises(BackgroundRunRefused, match="background_parent_inactive"):
                    copilot_background_runs_repo().append_bound_result(stale["job_id"])
                copilot_background_runs_repo().settle_initial_updates(
                    admitted["job_id"], "late-child", "late-turn", "delivered"
                )
                copilot_background_runs_repo().reconcile_updates(admitted["job_id"])
                with engine.connect() as conn:
                    assert conn.execute(sa.text("SELECT sum(cost_usd) FROM llm_calls")).scalar_one() == spend
                    assert conn.execute(
                        sa.text("SELECT cost_usd FROM llm_calls WHERE id=:id"), {"id": priced["id"]}
                    ).scalar_one() == Decimal(str(priced["cost_usd"]))
                retained = copilot_background_runs_repo().get_for_job(admitted["job_id"])
                assert retained is not None and retained["parent_session_id"] != parent.id
                assert retained["actor_user_id"] == ""
                assert retained["agent_id"] == ""
                assert retained["updates"] == []
                assert retained["limits"] == {}
                assert all(value.startswith("deleted-session:") for value in retained["session_ids"])
                assert not set(stale["session_ids"]).intersection(retained["session_ids"])
                for child_id in stale["session_ids"]:
                    assert copilot_background_runs_repo().get_for_session(child_id)["job_id"] == admitted["job_id"]
                assert retained["stop_requested_at"] is not None
                assert retained["run_id"] == admitted["run_id"]

            if boundary == "default":
                empty_token = jwt.create_access_token("route-owner", parent.user_email)
                empty = await client.get(
                    "/api/chat/agents/route-agent/runs",
                    params={"session_id": parent.id},
                    headers={"authorization": "Bearer " + empty_token},
                )
                assert empty.status_code == 200, empty.text
                assert empty.json() == {"items": [], "live": True}

            from app.chat import copilot_background_runs

            original_resolve = copilot_background_runs.resolve_parent
            original_limits = copilot_background_runs._limits

            def unlocked_external_call(callback, *args, **kwargs):
                with engine.begin() as conn:
                    assert (
                        conn.execute(
                            sa.text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"),
                            {"key": copilot_background_runs_repo().root_key(parent.id)},
                        ).scalar_one()
                        is True
                    )
                return callback(*args, **kwargs)

            with monkeypatch.context() as admission:
                admission.setattr(
                    copilot_background_runs,
                    "resolve_parent",
                    lambda *args, **kwargs: unlocked_external_call(original_resolve, *args, **kwargs),
                )
                admission.setattr(
                    copilot_background_runs,
                    "_limits",
                    lambda *args, **kwargs: unlocked_external_call(original_limits, *args, **kwargs),
                )
                admitted_at = datetime.now(UTC).replace(microsecond=0)

                class AdmissionClock(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return admitted_at

                admission.setattr(copilot_background_runs, "datetime", AdmissionClock)
                receipt = await client.post(
                    background_path,
                    json={
                        "operation": "start",
                        "goal": "Analyze completed sales by region and explain uncertainty.",
                        "invocation_id": "native-background-1",
                        "expected_turn_id": "route-turn",
                    },
                    headers={"authorization": "Bearer " + parent_ticket, **parent_headers},
                )
            if boundary == "disabled":
                assert receipt.status_code == 409
                assert receipt.json()["detail"]["code"] in {"background_unavailable", "background_parent_inactive"}
                return
            assert receipt.status_code == 200, receipt.text
            admitted = receipt.json()
            assert (admitted["status"], admitted["budget_usd"], admitted["replayed"]) == ("admitted", 0.09, False)
            assert datetime.fromisoformat(admitted["deadline_at"]) == admitted_at + timedelta(
                seconds=120 if boundary in ("current", "routed") else 600
            )
            if boundary == "default":
                owner_job = await client.get(
                    "/api/v1/jobs/" + admitted["job_id"],
                    headers={"authorization": "Bearer " + jwt.create_access_token("route-owner", parent.user_email)},
                )
                assert owner_job.status_code == 200, owner_job.text
                assert (owner_job.json()["id"], owner_job.json()["status"]) == (admitted["job_id"], "queued")
                from app.chat.copilot_background_runs import update_receipts_for_runs

                assert update_receipts_for_runs([admitted["run_id"]], parent.agent_id, parent.user_email) == {
                    admitted["run_id"]: []
                }
            replay = await client.post(
                background_path,
                json={
                    "operation": "start",
                    "goal": "Analyze completed sales by region and explain uncertainty.",
                    "invocation_id": "native-background-1",
                    "expected_turn_id": "route-turn",
                },
                headers={"authorization": "Bearer " + parent_ticket, **parent_headers},
            )
            assert replay.json() == {**admitted, "replayed": True}
            late = await client.post(
                background_path,
                json={
                    "operation": "start",
                    "goal": "Analyze completed sales by region and explain uncertainty.",
                    "invocation_id": "native-background-1",
                    "expected_turn_id": "different-turn",
                },
                headers={"authorization": "Bearer " + parent_ticket, **parent_headers},
            )
            assert late.status_code == 409
            if boundary == "deleted_queued":
                from app.chat.copilot_background_runs import job_binding
                from app.worker.kinds_agent_run import start_agent_run
                from app.worker.registry import ClaimContext, HandedOff

                await delete_parent()
                with engine.begin() as conn:
                    conn.execute(sa.text("UPDATE jobs SET max_attempts=3 WHERE id=:j"), {"j": admitted["job_id"]})
                first = jobs_repo().claim_next(kinds=["agent_run"], worker_id="worker1")
                assert first["id"] == admitted["job_id"]
                assert (
                    jobs_repo().fail(first["id"], "worker1", first["lease_token"], "transient", retry_in_seconds=0)
                    is False
                )
                retried = jobs_repo().claim_next(kinds=["agent_run"], worker_id="worker2")
                assert retried["id"] == first["id"] and retried["attempts"] == 2
                assert job_binding(retried["id"])["run_id"] == admitted["run_id"]
                result = await asyncio.to_thread(
                    start_agent_run, retried["payload_json"], ClaimContext(retried["id"], retried["lease_token"])
                )
                assert isinstance(result, HandedOff)
                terminal = jobs_repo().get(retried["id"])
                assert terminal["status"] == "failed" and terminal["error"] == "background_parent_inactive"
                assert agent_runs_repo().get(admitted["run_id"])["status"] == "failed"
                assert chat_session_repo().list_agent_sessions(parent.user_email, parent.agent_id) == []
                return
            claimed = jobs_repo().claim_next(kinds=["agent_run"], worker_id="worker1")
            assert claimed["id"] == admitted["job_id"]
            with engine.begin() as conn:
                conn.execute(sa.text("UPDATE agents SET runtime='tools' WHERE id='route-agent'"))
            child = chat_session_repo().create_session(
                user_email=parent.user_email, surface=Surface.API, agent_id=parent.agent_id
            )
            copilot_background_runs_repo().bind_session(claimed["id"], child.id)
            if boundary in ("deleted_bound", "deleted_historical"):
                from app.chat.copilot_background_runs import worker_binding
                from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

                await delete_parent()
                assert worker_binding(child.id)["job_id"] == admitted["job_id"]
                with pytest.raises(BackgroundRunRefused, match="background_parent_inactive"):
                    copilot_runner_policy("route-agent", surface="api", session_id=child.id)
                return
            assert chat_turns_repo().acquire_owner(child.id, "route-gateway", 120) == 1
            assert chat_session_repo().compare_and_set_runner_ref(
                child.id,
                sandbox_id="route-sandbox",
                runner_pid=42,
                expected_sandbox_id=None,
                expected_runner_pid=None,
                owner_gateway="route-gateway",
                owner_generation=1,
            )
            generation = agent_job_protocol_repo().begin_dispatch(
                claimed["id"], claimed["lease_token"], child.id, "worker-turn", "route-gateway"
            )
            assert generation == 1
            publish_executing_turn(child.id, "worker-turn")
            publish_turn(
                child.id,
                TurnRecord(
                    turn_id="worker-turn",
                    trace_id=None,
                    span_id=None,
                    started_at=datetime.now(UTC).isoformat(),
                    user_id="route-owner",
                    agent_id="route-agent",
                    surface="api",
                    workload="agent_api",
                ),
            )
            await _ready(child)
            if boundary == "current":
                settings["chat"]["copilot"]["background_run_model"] = "claude-haiku-5-5"
            selected = await asyncio.to_thread(copilot_runner_policy, "route-agent", surface="api", session_id=child.id)
            assert selected == {
                "model": "claude-sonnet-5-5" if boundary in ("current", "routed") else "claude-opus-5-5",
                "reasoning_effort": "high",
            }

            async def provider(request):
                payload = json.loads(request.content)
                observed.append(payload)
                return httpx.Response(
                    200,
                    json={
                        "id": "msg_background_actual",
                        "type": "message",
                        "model": payload["model"],
                        "content": [{"type": "text", "text": "Completed sales need a consistent status filter."}],
                        "stop_reason": "end_turn",
                        "usage": {"input_tokens": 19, "output_tokens": 3},
                    },
                )

            async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
                monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
                child_ticket = ticket_repo().mint(child.id, "main")
                if boundary in ("deleted_active", "deleted_account"):
                    from app.chat.agent_job_turns import BoundTurn, BoundTurns
                    from app.chat.copilot_background_runs import deliver_result, worker_binding
                    from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

                    await delete_parent()
                    assert worker_binding(child.id)["job_id"] == admitted["job_id"]
                    with pytest.raises(BackgroundRunRefused, match="background_parent_inactive"):
                        await asyncio.to_thread(
                            copilot_runner_policy, "route-agent", surface="api", session_id=child.id
                        )
                    refused = await client.post(
                        "/api/broker/anthropic/v1/messages",
                        json=_body(),
                        headers={"authorization": "Bearer " + child_ticket},
                    )
                    assert refused.status_code == 403 and observed == []
                    monkeypatch.setattr("app.chat.routing.this_gateway_id", lambda: "route-gateway")
                    manager = ChatManager.__new__(ChatManager)
                    manager._agent_job_turns = BoundTurns()
                    manager._agent_job_turns.remember(
                        BoundTurn(child.id, "worker-turn", admitted["job_id"], generation, "route-gateway")
                    )
                    await manager._maintain_background_workers()
                    stopped = agent_runs_repo().get(admitted["run_id"])
                    assert stopped["cancel_requested_at"] is not None and stopped["cancel_confirmed_at"] is None
                    assert deliver_result({"job_id": admitted["job_id"], "destination_id": parent.id}) == "permanent"
                    assert copilot_background_runs_repo().get_for_session(child.id)["run_id"] == admitted["run_id"]
                    return
                worker_body = {**_body(), "model": "claude-sonnet-5-5"} if boundary == "routed" else _body()
                response = await client.post(
                    "/api/broker/anthropic/v1/messages",
                    json=worker_body,
                    headers={"authorization": "Bearer " + child_ticket},
                )
                assert response.status_code == 200, response.text
                worker_model = "claude-sonnet-5-5" if boundary in ("current", "routed") else "claude-opus-5-5"
                assert (observed[0]["model"], observed[0]["output_config"], observed[0]["thinking"]) == (
                    worker_model,
                    {"effort": "high"},
                    {"type": "adaptive"},
                )
                assert observed[0]["messages"] == _body()["messages"]
                usage_accumulator.flush()
                with engine.connect() as conn:
                    row = (
                        conn.execute(
                            sa.text("SELECT job_id,model_response,cost_usd FROM llm_calls WHERE session_id=:s"),
                            {"s": child.id},
                        )
                        .mappings()
                        .one()
                    )
                assert row["job_id"] == admitted["job_id"]
                assert row["model_response"] == worker_model and row["cost_usd"] > 0
                settings["chat"]["copilot"]["background_run_budget_usd"] = float(row["cost_usd"]) / 2
                exhausted = await client.post(
                    "/api/broker/anthropic/v1/messages",
                    json=worker_body,
                    headers={"authorization": "Bearer " + child_ticket},
                )
                assert exhausted.status_code == 429, exhausted.text
                assert exhausted.headers["x-should-retry"] == "false"
                assert "retry-after" not in exhausted.headers
                settings["chat"]["copilot"]["background_run_budget_usd"] = "invalid"
                invalid = await client.post(
                    "/api/broker/anthropic/v1/messages",
                    json=worker_body,
                    headers={"authorization": "Bearer " + child_ticket},
                )
                assert invalid.status_code == 403 and invalid.json()["detail"]["code"] == "background_config_invalid"
                settings["chat"]["copilot"]["background_run_budget_usd"] = 0.09
                with engine.begin() as conn:
                    conn.execute(
                        sa.text("UPDATE copilot_background_runs SET current_session_id=NULL WHERE job_id=:j"),
                        {"j": admitted["job_id"]},
                    )
                retired = await client.post(
                    "/api/broker/anthropic/v1/messages",
                    json=worker_body,
                    headers={"authorization": "Bearer " + child_ticket},
                )
                assert retired.status_code == 403 and len(observed) == 1
                with engine.begin() as conn:
                    conn.execute(
                        sa.text("UPDATE copilot_background_runs SET current_session_id=:s WHERE job_id=:j"),
                        {"j": admitted["job_id"], "s": child.id},
                    )
                from app.auth.jwt import create_access_token
                from app.chat.manager import set_current_chat_manager
                from app.chat.steering_state import persist_steering_result

                writes = []

                async def drain():
                    return None

                manager = ChatManager.__new__(ChatManager)
                manager._repo = ChatRepository(None)
                manager._config = app.state.chat_config
                handle = SimpleNamespace(
                    sandbox_id="route-sandbox", pid=42, stdin=SimpleNamespace(write=writes.append, drain=drain)
                )
                live = LiveSession(
                    child.id, child.user_email, SessionState.ACTIVE, handle, datetime.now(UTC), datetime.now(UTC)
                )
                live.owner_generation = 1
                live.turn_in_flight = True
                live.turns_undone.append("worker-turn")
                manager._live = {child.id: live}
                monkeypatch.setattr("app.chat.routing.this_gateway_id", lambda: "route-gateway")
                set_current_chat_manager(manager)
                try:
                    update = await client.post(
                        background_path,
                        json={
                            "operation": "update",
                            "goal": "Change the task: use only completed US sales; exclude CZ.",
                            "invocation_id": "native-update-1",
                            "expected_turn_id": "route-turn",
                        },
                        headers={"authorization": "Bearer " + parent_ticket, **parent_headers},
                    )
                    assert update.status_code == 200, update.text
                    updated = update.json()
                    assert updated["state"] == "requested" and updated["run_id"] == admitted["run_id"]
                    frame = json.loads(writes[0])
                    assert frame == {
                        "type": "steer",
                        "turn_id": "worker-turn",
                        "text": "Change the task: use only completed US sales; exclude CZ.",
                        "client_msg_id": updated["update_id"],
                    }
                    delivery = {
                        "turn_id": "worker-turn",
                        "client_msg_id": updated["update_id"],
                        "status": "delivered",
                        "reason": None,
                    }
                    if boundary == "default":
                        from app.chat import copilot_background_runs
                        from src.repositories import chat_message_repo

                        receipts = copilot_background_runs.repository()
                        original_get = receipts.get_for_job
                        original_update = type(chat_message_repo()).update_steering_outcome

                        def delayed_receipt(job_id):
                            binding = original_get(job_id)
                            for item in binding["updates"]:
                                if item["update_id"] == updated["update_id"]:
                                    item["attempted_at"] = (datetime.now(UTC) - timedelta(seconds=31)).isoformat()
                            return binding

                        def delivered_before_timeout(repo, *args, **kwargs):
                            original_update(
                                repo,
                                child.id,
                                frame["message_id"]
                                if "message_id" in frame
                                else manager._repo.get_message_by_client_msg_id(
                                    child.id, "steer:" + updated["update_id"]
                                ).id,
                                "worker-turn",
                                updated["update_id"],
                                "delivered",
                                None,
                            )
                            return original_update(repo, *args, **kwargs)

                        with monkeypatch.context() as race:
                            race.setattr(type(receipts), "get_for_job", lambda self, job_id: delayed_receipt(job_id))
                            race.setattr(type(chat_message_repo()), "update_steering_outcome", delivered_before_timeout)
                            canonical = copilot_background_runs.update_receipt(admitted["job_id"], updated["update_id"])
                        assert canonical["state"] == "delivered" and canonical["reason"] is None
                    else:
                        persist_steering_result(manager._repo, child.id, delivery)
                    token = create_access_token("route-owner", parent.user_email)
                    card = await client.get(
                        "/api/chat/agents/route-agent/runs/" + admitted["run_id"],
                        headers={"authorization": "Bearer " + token},
                    )
                    assert card.status_code == 200, card.text
                    public = card.json()
                    assert public["run_id"] == admitted["run_id"] and public["schedule_id"] is None
                    assert public["background_updates"] == [
                        {
                            "update_id": updated["update_id"],
                            "run_id": admitted["run_id"],
                            "state": "delivered",
                            "phase": "running",
                            "reason": None,
                            "child_turn_id": "worker-turn",
                        }
                    ]
                    assert "Change the task" not in card.text
                    if boundary == "default":
                        from app.chat import copilot_background_runs

                        statements = []

                        def capture_receipts(conn, cursor, statement, parameters, context, executemany):
                            statements.append(statement)

                        receipt_repo = copilot_background_runs_repo()
                        sa.event.listen(receipt_repo._engine, "before_cursor_execute", capture_receipts)
                        try:
                            batched = copilot_background_runs.update_receipts_for_runs(
                                [admitted["run_id"], *["ordinary-run-" + str(index) for index in range(20)]],
                                parent.agent_id,
                                parent.user_email,
                            )
                            assert batched == {admitted["run_id"]: public["background_updates"]}
                            assert len(statements) == 1
                            statements.clear()
                            assert (
                                copilot_background_runs.update_receipts_for_runs(
                                    [admitted["run_id"]], parent.agent_id, "foreign@example.test"
                                )
                                == {}
                            )
                            assert len(statements) == 1
                        finally:
                            sa.event.remove(receipt_repo._engine, "before_cursor_execute", capture_receipts)
                        users_repo().create("classify-peer", "classify-peer@example.test", "Classify peer")
                        agents_repo().create(
                            id="classify-agent",
                            owner_user_id="classify-peer",
                            name="Peer agent",
                            slug="classify-agent",
                            status="ready",
                        )
                        peer_parent = chat_session_repo().create_session(
                            user_email="classify-peer@example.test", surface=Surface.WEB, agent_id="classify-agent"
                        )
                        assert chat_turns_repo().acquire_owner(peer_parent.id, "route-gateway", 120) == 1
                        assert (
                            chat_turns_repo().reserve_turn(
                                peer_parent.id,
                                "peer-turn",
                                "route-gateway",
                                1,
                                "peer-sandbox",
                                peer_parent.user_email,
                                120,
                            )
                            is not None
                        )
                        peer_job = agent_job_protocol_repo().create(
                            "agent_run",
                            {"agent_id": "classify-agent"},
                            run={
                                "id": "classify-run",
                                "agent_id": "classify-agent",
                                "owner_user_id": "classify-peer",
                                "trigger_kind": "manual",
                                "prompt": "A peer task",
                            },
                        )
                        with engine.begin() as conn:
                            conn.execute(
                                sa.text(
                                    "INSERT INTO copilot_background_runs SELECT (jsonb_populate_record(NULL::copilot_background_runs,to_jsonb(b)||CAST(:changes AS jsonb))).* FROM copilot_background_runs b WHERE b.job_id=:source"
                                ),
                                {
                                    "source": admitted["job_id"],
                                    "changes": json.dumps(
                                        {
                                            "job_id": peer_job["id"],
                                            "run_id": "classify-run",
                                            "parent_session_id": peer_parent.id,
                                            "parent_turn_id": "peer-turn",
                                            "actor_user_id": "classify-peer",
                                            "agent_id": "classify-agent",
                                            "current_session_id": None,
                                            "session_ids": [],
                                            "updates": [],
                                        }
                                    ),
                                },
                            )
                        authorized_admin_rows = [
                            admitted["run_id"],
                            "classify-run",
                            *["ordinary-run-" + str(index) for index in range(20)],
                        ]
                        statements.clear()
                        sa.event.listen(receipt_repo._engine, "before_cursor_execute", capture_receipts)
                        try:
                            assert receipt_repo.existing_result_run_ids(authorized_admin_rows) == frozenset(
                                {admitted["run_id"], "classify-run"}
                            )
                            assert len(statements) == 1
                        finally:
                            sa.event.remove(receipt_repo._engine, "before_cursor_execute", capture_receipts)
                        users_repo().delete("classify-peer")
                        assert receipt_repo.existing_result_run_ids(authorized_admin_rows) == frozenset(
                            {admitted["run_id"]}
                        )
                    listed = await client.get(
                        "/api/chat/agents/route-agent/runs",
                        params={"session_id": parent.id},
                        headers={"authorization": "Bearer " + token},
                    )
                    assert listed.status_code == 200, listed.text
                    assert [i["run_id"] for i in listed.json()["items"]] == [admitted["run_id"]]
                    assert listed.json()["items"][0]["background_updates"] == public["background_updates"]
                    conversation = await client.get(
                        "/api/chat/agents/route-agent/runs/" + admitted["run_id"] + "/conversation",
                        headers={"authorization": "Bearer " + token},
                    )
                    assert conversation.status_code == 200, conversation.text
                    assert conversation.json() == {"session_id": parent.id, "live": True}
                    if boundary == "default":
                        from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

                        users_repo().create("route-peer", "peer@example.test", "Peer")
                        readers = next(g for g in user_groups_repo().list_all() if g["name"] == "Fixed chat readers")
                        user_group_members_repo().add_member("route-peer", readers["id"], "manual")
                        peer_token = create_access_token("route-peer", "peer@example.test")
                        peer_job = await client.get(
                            "/api/v1/jobs/" + admitted["job_id"],
                            headers={"authorization": "Bearer " + peer_token},
                        )
                        assert peer_job.status_code == 404 and peer_job.json()["detail"]["code"] == "job_not_found"
                        paths = [
                            "/api/chat/agents/route-agent/runs?session_id=" + parent.id,
                            "/api/chat/agents/route-agent/runs/" + admitted["run_id"],
                            "/api/chat/agents/route-agent/runs/" + admitted["run_id"] + "/conversation",
                        ]
                        for path in paths:
                            denied = await client.get(path, headers={"authorization": "Bearer " + peer_token})
                            assert denied.status_code == 404 and denied.json()["detail"]["kind"] == "agent_not_found"
                        resource_grants_repo().create(readers["id"], "agent", parent.agent_id)
                        for path in paths:
                            denied = await client.get(path, headers={"authorization": "Bearer " + peer_token})
                            assert (
                                denied.status_code == 400
                                and denied.json()["detail"]["error"] == "default_agent_has_chats"
                            )
                        unbound = chat_session_repo().create_session(
                            user_email=parent.user_email, surface=Surface.WEB, agent_id=parent.agent_id
                        )
                        for path in (
                            "/api/chat/agents/route-agent/runs",
                            "/api/chat/agents/route-agent/runs/missing-run",
                            "/api/chat/agents/route-agent/runs/missing-run/conversation",
                            "/api/chat/agents/route-agent/conversation",
                        ):
                            refused = await client.get(path, headers={"authorization": "Bearer " + token})
                            assert (
                                refused.status_code == 400
                                and refused.json()["detail"]["error"] == "default_agent_has_chats"
                            )
                        empty = await client.get(
                            "/api/chat/agents/route-agent/runs?session_id=" + unbound.id,
                            headers={"authorization": "Bearer " + token},
                        )
                        assert empty.status_code == 200 and empty.json()["items"] == []
                        for change in ("harness", "pin", "archive"):
                            if change == "harness":
                                _select_harness(settings, "claude-code")
                            elif change == "pin":
                                agents_repo().update("route-agent", model="claude-sonnet-5-5")
                            else:
                                with engine.begin() as conn:
                                    conn.execute(
                                        sa.text("UPDATE chat_sessions SET archived=TRUE WHERE id=:id"),
                                        {"id": parent.id},
                                    )
                            for path in paths:
                                history = await client.get(path, headers={"authorization": "Bearer " + token})
                                assert history.status_code == 200, history.text
                        with engine.begin() as conn:
                            conn.execute(
                                sa.text("UPDATE chat_sessions SET archived=FALSE WHERE id=:id"), {"id": parent.id}
                            )
                        agents_repo().update("route-agent", model=None)
                        _select_harness(settings, "copilot")
                finally:
                    set_current_chat_manager(None)
                from app.chat import agent_jobs
                from app.chat.session_status import status_channel
                from app.coordination.factory import coordination
                from app.worker.kinds_agent_job_deliveries import run_agent_job_deliveries

                notices, foreign_notices = [], []
                unsubscribe = coordination().subscribe(
                    status_channel("route@example.test"), lambda raw: notices.append(json.loads(raw))
                )
                unsubscribe_foreign = coordination().subscribe(
                    status_channel("delivery-peer@example.test"), lambda raw: foreign_notices.append(json.loads(raw))
                )
                if boundary == "ordinary":
                    with engine.begin() as conn:
                        conn.execute(
                            sa.text(
                                "ALTER TABLE jobs ADD CONSTRAINT fixture_refuse_delivery_wakeup CHECK(kind<>'agent-job-deliveries')"
                            )
                        )
                try:
                    assert agent_jobs.finalize_job(
                        jobs_repo().get(admitted["job_id"]),
                        generation,
                        "done",
                        result={"answer": "US completed sales total 200 USD; CZ was excluded."},
                    )
                    agent_jobs.after_terminal(admitted["job_id"])
                finally:
                    if boundary == "ordinary":
                        with engine.begin() as conn:
                            conn.execute(sa.text("ALTER TABLE jobs DROP CONSTRAINT fixture_refuse_delivery_wakeup"))
                with engine.connect() as conn:
                    kicks = conn.execute(
                        sa.text("SELECT kind,payload_json,status FROM jobs WHERE idempotency_key=:k"),
                        {"k": "agent-job-deliveries:" + admitted["job_id"]},
                    ).all()
                assert [
                    (
                        r.kind,
                        json.loads(r.payload_json) if isinstance(r.payload_json, str) else r.payload_json,
                        r.status,
                    )
                    for r in kicks
                ] == ([] if boundary == "ordinary" else [("agent-job-deliveries", {}, "queued")])
                with engine.connect() as conn:
                    destination = conn.execute(
                        sa.text("SELECT destination_type,status FROM agent_job_deliveries WHERE job_id=:j"),
                        {"j": admitted["job_id"]},
                    ).one()
                assert tuple(destination) == ("background_topic", "pending")
                if boundary == "deleted_child_result_race":
                    import threading
                    from concurrent.futures import ThreadPoolExecutor

                    from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

                    repo = copilot_background_runs_repo()
                    stale = repo.get_for_job(admitted["job_id"])
                    reached = threading.Event()
                    resume = threading.Event()
                    publisher_thread = []

                    def before_privacy_lock(conn, cursor, statement, parameters, context, executemany):
                        if (
                            publisher_thread
                            and threading.get_ident() == publisher_thread[0]
                            and "pg_advisory_xact_lock_shared" in statement
                        ):
                            reached.set()
                            assert resume.wait(5)

                    def publish_result():
                        publisher_thread.append(threading.get_ident())
                        return repo.append_bound_result(admitted["job_id"])

                    sa.event.listen(repo._engine, "before_cursor_execute", before_privacy_lock)
                    try:
                        with ThreadPoolExecutor(max_workers=1) as pool:
                            publishing = pool.submit(publish_result)
                            try:
                                assert reached.wait(5)
                                assert chat_session_repo().hard_delete_session(child.id)
                                assert chat_session_repo().get_session(parent.id) is not None
                                assert users_repo().get_by_id("route-owner")["active"] is True
                            finally:
                                resume.set()
                            with pytest.raises(BackgroundRunRefused, match="background_parent_inactive"):
                                publishing.result(timeout=5)
                    finally:
                        sa.event.remove(repo._engine, "before_cursor_execute", before_privacy_lock)
                        unsubscribe()
                        unsubscribe_foreign()
                    with engine.connect() as conn:
                        assert (
                            conn.execute(
                                sa.text(
                                    "SELECT count(*) FROM chat_messages WHERE session_id=:parent AND client_msg_id=:key"
                                ),
                                {
                                    "parent": parent.id,
                                    "key": "agent_post:run:" + admitted["run_id"] + ":background-result-v1",
                                },
                            ).scalar_one()
                            == 0
                        )
                    for callback in (
                        lambda: repo.validate_result_parent(stale),
                        lambda: repo.hold_root(stale),
                        lambda: repo.dispatch_prompt(admitted["job_id"], child.id, "worker-turn", "sensitive prompt"),
                        lambda: repo.claim_update(admitted["job_id"], "late-update", child.id, "worker-turn", 1),
                        lambda: repo.bind_session(admitted["job_id"], child.id),
                    ):
                        with pytest.raises(BackgroundRunRefused, match="background_parent_inactive"):
                            callback()
                    retained = repo.get_for_job(admitted["job_id"])
                    assert retained["updates"] == [] and retained["actor_user_id"] == ""
                    assert notices == foreign_notices == []
                    return
                if boundary == "current":
                    from app.chat.copilot_background_runs import deliver_result

                    for flag in (
                        "copilot_conversations",
                        "chat_durable_turns",
                        "agent_job_durable_runs",
                        "agent_run_cancel",
                    ):
                        settings["features"][flag] = False
                        _select_harness(settings, "copilot")
                        assert deliver_result({"job_id": admitted["job_id"], "destination_id": parent.id}) == "deferred"
                        settings["features"][flag] = True
                    settings["features"]["copilot_conversations"] = False
                    _select_harness(settings, "copilot")
                    users_repo().update("route-owner", active=False)
                    assert deliver_result({"job_id": admitted["job_id"], "destination_id": parent.id}) == "permanent"
                    users_repo().update("route-owner", active=True)
                    settings["features"]["copilot_conversations"] = True
                    _select_harness(settings, "copilot")
                    from concurrent.futures import ThreadPoolExecutor

                    with ThreadPoolExecutor(max_workers=2) as pool:
                        posted = list(
                            pool.map(copilot_background_runs_repo().append_bound_result, [admitted["job_id"]] * 2)
                        )
                    assert sorted(result["created"] for result in posted) == [False, True]
                    assert posted[0]["message_id"] == posted[1]["message_id"]
                assert (await asyncio.to_thread(run_agent_job_deliveries, {}))["delivered"] == 1
                assert (await asyncio.to_thread(run_agent_job_deliveries, {}))["delivered"] == 0
                with engine.connect() as conn:
                    result_post = conn.execute(
                        sa.text(
                            "SELECT id,content,client_msg_id,parts,tokens_in,tokens_out FROM chat_messages WHERE session_id=:s AND client_msg_id=:k"
                        ),
                        {"s": parent.id, "k": "agent_post:run:" + admitted["run_id"] + ":background-result-v1"},
                    ).one()
                if boundary == "current":
                    from app.chat.copilot_background_runs import _publish_result

                    binding = copilot_background_runs_repo().get_for_job(admitted["job_id"])
                    canonical = copilot_background_runs_repo().append_bound_result(admitted["job_id"])
                    users_repo().create("delivery-peer", "delivery-peer@example.test", "Delivery peer")
                    for change in ("inactive", "owner", "disabled"):
                        with engine.begin() as conn:
                            if change == "inactive":
                                conn.execute(sa.text("UPDATE users SET active=FALSE WHERE id='route-owner'"))
                            if change == "owner":
                                conn.execute(
                                    sa.text("UPDATE chat_sessions SET user_email=:email WHERE id=:s"),
                                    {"email": "delivery-peer@example.test", "s": parent.id},
                                )
                        _select_harness(settings, "claude-code" if change == "disabled" else "copilot")
                        try:
                            _publish_result(binding, canonical)
                        finally:
                            _select_harness(settings, "copilot")
                            with engine.begin() as conn:
                                conn.execute(sa.text("UPDATE users SET active=TRUE WHERE id='route-owner'"))
                                conn.execute(
                                    sa.text("UPDATE chat_sessions SET user_email=:email WHERE id=:s"),
                                    {"email": parent.user_email, "s": parent.id},
                                )
                unsubscribe()
                unsubscribe_foreign()
                assert notices == [
                    {
                        "type": "background_result_ready",
                        "chat_id": parent.id,
                        "message_id": result_post.id,
                        "run_id": admitted["run_id"],
                    }
                ]
                assert foreign_notices == []
                assert result_post.content == "US completed sales total 200 USD; CZ was excluded."
                assert result_post.parts[0]["background_run_result"] == {"v": 1, "run_id": admitted["run_id"]}
                assert (result_post.tokens_in, result_post.tokens_out) == (None, None)
                if boundary in ("ordinary", "default"):
                    posts = copilot_background_runs_repo().unseen_results(parent.id)
                    assert [(post.content, post.client_msg_id) for post in posts] == [
                        (result_post.content, result_post.client_msg_id)
                    ]
                    copilot_background_runs_repo().consume_results(parent.id, posts[0].created_at, posts[0].id)
                    assert copilot_background_runs_repo().unseen_results(parent.id) == []
                _select_harness(settings, "claude-code")
                refused = await client.post(
                    "/api/broker/anthropic/v1/messages",
                    json=_body(),
                    headers={"authorization": "Bearer " + child_ticket},
                )
                assert refused.status_code == 403
                assert len(observed) == 1

    asyncio.run(run())


@pytest.mark.parametrize("provider_mode", ["anthropic", "vertex", "sse"])
def test_handler_routes_one_task_and_preserves_opaque_history_and_actual_cost(routing_app, monkeypatch, provider_mode):
    app, session, _, _ = routing_app
    observed = []
    request_sizes = []
    if provider_mode == "vertex":
        app.state.chat_config = SimpleNamespace(
            llm_provider="vertex", vertex_project_id="test-project", vertex_region="global", agent_api_utility_models=[]
        )
        instance_config._instance_config["chat"]["llm"] = {
            "provider": "vertex",
            "vertex": {"project_id": "test-project", "region": "global"},
        }
        monkeypatch.setattr("app.auth.vertex_gcp.get_vertex_access_token", lambda: "fixture-credential")

    async def run():
        await _ready(session)

        async def provider(request):
            payload = json.loads(request.content)
            if provider_mode == "vertex":
                payload["model"] = request.url.path.split("/models/", 1)[1].split(":", 1)[0]
            observed.append((payload, dict(request.headers)))
            message = {
                "id": "msg_route_" + str(len(observed)),
                "type": "message",
                "model": payload["model"],
                "stop_reason": "tool_use",
                "content": [
                    {"type": "text", "text": "Public step " + str(len(observed))},
                    {"type": "thinking", "thinking": "PRIVATE_REASONING_CANARY", "signature": "PRIVATE_SIGNATURE"},
                    {
                        "type": "tool_use",
                        "id": "toolu_step_" + str(len(observed)),
                        "name": "fixture",
                        "input": {"private": "PRIVATE_ARGUMENT_CANARY"},
                    },
                ],
                "usage": {"input_tokens": 1000, "output_tokens": 100},
            }
            if provider_mode != "sse":
                return httpx.Response(200, json=message)
            events = [
                ("message_start", {"type": "message_start", "message": {**message, "content": [], "stop_reason": None}})
            ]
            for index, block in enumerate(message["content"]):
                events.extend(
                    [
                        (
                            "content_block_start",
                            {"type": "content_block_start", "index": index, "content_block": block},
                        ),
                        ("content_block_stop", {"type": "content_block_stop", "index": index}),
                    ]
                )
            events.extend(
                [
                    (
                        "message_delta",
                        {
                            "type": "message_delta",
                            "delta": {"stop_reason": "tool_use"},
                            "usage": {"output_tokens": 100},
                        },
                    ),
                    ("message_stop", {"type": "message_stop"}),
                ]
            )
            body = "".join(f"event: {kind}\ndata: {json.dumps(data)}\n\n" for kind, data in events).encode()
            return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            ticket = ticket_repo().mint(session.id, "main")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:

                async def relay(self, request, context):
                    raw_body = await request.aread()
                    request_sizes.append(len(raw_body))
                    return await client.post(
                        "/api/broker/anthropic/v1/messages",
                        content=raw_body,
                        headers={
                            **dict(request.headers),
                            "authorization": "Bearer " + ticket,
                        },
                    )

                from copilot import CopilotRequestHandler

                monkeypatch.setattr(CopilotRequestHandler, "send_request", relay)
                bridge = CopilotBridge(lambda frame: None, session_id_path, None, None, TurnStopSignal(), 4)
                bridge.native_session_id = "native-routing"
                bridge.begin("route-turn", "claude-haiku-5-5", "low", routing={"max_changes": 8})
                handler = _model_request_handler(bridge)
                for tier, reason in (("light", "routine"), ("heavy", "verification"), ("light", "routine")):
                    if tier != "light" or observed:
                        result = await bridge.request_model_tier(
                            SimpleNamespace(
                                tool_call_id="request-" + str(len(observed)),
                                agent_id=None,
                                session_id="native-routing",
                                arguments={"tier": tier, "reason": reason},
                            )
                        )
                        assert result.result_type == "success"
                    native_body = _body()
                    if provider_mode == "vertex":
                        native_body["messages"][0]["output_config"] = {"effort": "max"}
                    original = json.dumps(native_body, sort_keys=True)
                    response = await handler.send_request(
                        httpx.Request(
                            "POST",
                            "http://127.0.0.1:8765/anthropic/v1/messages",
                            json=native_body,
                        ),
                        SimpleNamespace(parent_agent_id=None, session_id="native-routing"),
                    )
                    assert json.dumps(native_body, sort_keys=True) == original
                    assert response.status_code == 200, response.text
                    actual = broker._otel.summarize_completion(response.content, response.headers["content-type"])
                    assert actual["model"] == ("claude-opus-5-5" if tier == "heavy" else "claude-haiku-5-5")
        usage_accumulator.flush()
        from src.routed_usage import routed_turn_usage

        usage = routed_turn_usage(session.id, "route-turn")
        assert usage["model"] == "mixed"
        assert usage["cost_complete"] is True
        assert len(set(usage["expected_call_ids"])) == len(usage["observed_call_ids"]) == 3
        assert usage["cost_usd"] > 0
        from src import routed_usage

        hydrated = []
        actual_usage = routed_usage.routed_turn_usage

        def tracked_usage(*args, **kwargs):
            hydrated.append(args)
            return actual_usage(*args, **kwargs)

        monkeypatch.setattr(routed_usage, "routed_turn_usage", tracked_usage)
        manager = ChatManager.__new__(ChatManager)
        live = LiveSession(
            session.id, session.user_email, SessionState.ACTIVE, None, datetime.now(UTC), datetime.now(UTC)
        )
        live.turn_id = "route-turn"
        live.copilot_routed_turns.add("route-turn")
        frame = {"type": "assistant_message", "model": "claude-haiku-5-5", "content": "42"}
        manager._hydrate_frame_usage(live, frame)
        assert frame["model"] == "mixed" and frame["cost_usd"] == usage["cost_usd"]
        assert frame["tokens_in"] == 3000
        from app.chat.agent_run_chat import open_chat_run

        live.turn_run = open_chat_run(
            agent_id="route-agent",
            session_id=session.id,
            prompt="fixture",
            triggered_by_user_id="route-owner",
            turn_id="route-turn",
        )
        assert live.turn_run is not None
        run_id = live.turn_run.run_id
        manager._close_turn(live, frame)
        saved_run = agent_runs_repo().get(run_id)
        assert saved_run["status"] == "succeeded"
        assert float(saved_run["cost_usd"]) == usage["cost_usd"]
        assert saved_run["tokens_input"] == 3000
        manager._close_turn(live, {"type": "done"}, turn_id="route-turn")
        assert hydrated == [(session.id, "route-turn")]

    from pathlib import Path

    session_id_path = Path("/tmp")
    asyncio.run(run())
    assert [body["model"] for body, _ in observed] == ["claude-haiku-5-5", "claude-opus-5-5", "claude-haiku-5-5"]
    assert [body["output_config"]["effort"] for body, _ in observed] == ["low", "high", "low"]
    for body, headers in observed:
        assert {key: body[key] for key in ("messages", "system", "tools", "thinking")} == {
            key: _body()[key] for key in ("messages", "system", "tools", "thinking")
        }
        assert "x-agnes-copilot-tier" not in headers and "x-agnes-copilot-reason" not in headers
    decisions, _ = audit_repo().query(action="copilot.model_selected", resource="chat:" + session.id)
    assert {row["params"]["reason"] for row in decisions} == {"routine", "verification"}
    ready, _ = audit_repo().query(action="copilot.runtime_ready", resource="chat:" + session.id)
    assert ready[0]["params"]["copilot_diagnostics"] == {
        "runner_origin_ns": 123456789,
        "runner_pid": 42,
        "wheel_install_ms": 7,
    }
    for row in decisions:
        params = row["params"]
        assert params["request_body_bytes"] == request_sizes[0]
        assert params["request_tool_count"] == 1
        assert params["request_history_messages"] == 2
        assert params["request_system_json_bytes"] == 15
        assert params["request_tools_json_bytes"] == 53
        assert params["request_history_json_bytes"] == (293 if provider_mode == "vertex" else 260)
        assert "opaque" not in json.dumps(params) and "stable system" not in json.dumps(params)
    responses, _ = audit_repo().query(action="copilot.model_response", resource="chat:" + session.id)
    assert {row["correlation_id"] for row in responses} == {row["params"]["call_id"] for row in decisions}
    assert len(responses) == 3
    import hashlib

    for row in responses:
        params = row["params"]
        step = params["provider_message_id"].rsplit("_", 1)[1]
        assert params["call_id"] == row["correlation_id"]
        assert params["model_response"] == ("claude-opus-5-5" if step == "2" else "claude-haiku-5-5")
        assert params["tool_use_ids"] == ["toolu_step_" + step]
        assert params["public_text_blocks"] == [
            {"sha256": hashlib.sha256(("Public step " + step).encode()).hexdigest(), "chars": 13}
        ]
        assert params["public_text_sha256"] == params["public_text_blocks"][0]["sha256"]
        assert params["response_complete"] is params["provenance_complete"] is True
        assert params["response_truncated"] is params["metadata_truncated"] is False
        serialized = json.dumps(params)
        assert "PRIVATE_" not in serialized and "Public step" not in serialized
    with routing_app[3].connect() as conn:
        ledger = {
            row.id: row.model_response
            for row in conn.execute(
                sa.text("SELECT id, model_response FROM llm_calls WHERE session_id = :id"), {"id": session.id}
            )
        }
    assert {row["params"]["call_id"]: row["params"]["model_response"] for row in responses} == ledger


@pytest.mark.parametrize(
    "boundary",
    [
        "off",
        "pinned",
        "old",
        "claude",
        "stopped",
        "owner",
        "audit",
        "ready_audit",
        "ready_audit_old",
        "llm",
        "rollout_off",
        "rollout_off_pinned",
        "pinned_on",
        "claude_control",
    ],
)
def test_untrusted_hint_never_grants_routing_authority(routing_app, monkeypatch, boundary):
    app, session, settings, engine = routing_app
    seen = []

    async def run():
        if boundary == "ready_audit_old":
            await _ready(session)
            assert chat_session_repo().compare_and_set_runner_ref(
                session.id,
                sandbox_id="route-sandbox",
                runner_pid=42,
                expected_sandbox_id="route-sandbox",
                expected_runner_pid=42,
                expected_protocol_version=3,
                owner_gateway="route-gateway",
                owner_generation=1,
            )
        if boundary in {"ready_audit", "ready_audit_old"}:
            from src.repositories.audit_pg import AuditPgRepository

            def failed_readiness(self, **kwargs):
                raise OSError("readiness storage unavailable")

            monkeypatch.setattr(AuditPgRepository, "log", failed_readiness)
        await _ready(
            session,
            harness="claude-code" if boundary in {"claude", "claude_control"} else "copilot",
            version=2 if boundary in {"old", "claude_control"} else 3,
        )
        ticket = ticket_repo().mint(session.id, "llm" if boundary == "llm" else "main")
        if boundary in {"rollout_off", "rollout_off_pinned", "claude_control"}:
            settings["features"]["copilot_conversations"] = False
        if boundary == "claude_control":
            _select_harness(settings, "claude-code")
        if boundary in {"rollout_off_pinned", "pinned_on"}:
            agents_repo().update("route-agent", model="claude-opus-5-5")
        if boundary == "off":
            _select_harness(settings, "claude-code")
        elif boundary == "pinned":
            agents_repo().update("route-agent", model="claude-opus-5-5")
            from app.chat.manager import copilot_runner_policy

            pinned_policy = copilot_runner_policy("route-agent", surface="api")
            assert pinned_policy == {"model": "claude-opus-5-5", "reasoning_effort": "high"}
        elif boundary == "stopped":
            chat_turns_repo().request_stop(session.id, "route-turn", "route-owner")
        elif boundary == "owner":
            with engine.begin() as conn:
                conn.execute(
                    sa.text("UPDATE chat_owner SET lease_expires_at = now() - interval '1 second' WHERE chat_id = :id"),
                    {"id": session.id},
                )
            assert chat_turns_repo().acquire_owner(session.id, "replacement-owner", 120) == 2
        elif boundary == "audit":
            from src.repositories.audit_pg import AuditPgRepository

            original = AuditPgRepository.log

            def fail_selection(self, **kwargs):
                if kwargs.get("action") == "copilot.model_selected":
                    raise OSError("intent storage unavailable")
                return original(self, **kwargs)

            monkeypatch.setattr(AuditPgRepository, "log", fail_selection)

        async def provider(request):
            seen.append(json.loads(request.content))
            return httpx.Response(
                200, json={"model": "claude-haiku-5-5", "usage": {"input_tokens": 1, "output_tokens": 1}}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                hints = (
                    {}
                    if boundary in {"rollout_off", "rollout_off_pinned", "pinned_on", "claude_control"}
                    else {
                        "X-Agnes-Copilot-Tier": "heavy",
                        "X-Agnes-Copilot-Reason": "reasoning",
                    }
                )
                body = _body()
                if boundary in {"rollout_off_pinned", "pinned_on"}:
                    body["model"] = "claude-opus-5-5"
                response = await client.post(
                    "/api/broker/anthropic/v1/messages",
                    json=body,
                    headers={"authorization": "Bearer " + ticket, **hints},
                )
        allowed = boundary in {"pinned_on", "claude_control"}
        expected = 200 if allowed else 503 if boundary == "audit" else 403
        assert response.status_code == expected, response.text
        assert len(seen) == int(allowed)
        if seen:
            assert seen[0]["model"] == ("claude-opus-5-5" if boundary == "pinned_on" else "claude-haiku-5-5")
        intents, _ = audit_repo().query(action="copilot.model_selected", resource="chat:" + session.id)
        assert intents == []
        responses, _ = audit_repo().query(action="copilot.model_response", resource="chat:" + session.id)
        assert responses == []

    asyncio.run(run())


@pytest.mark.parametrize(
    "boundary",
    [
        "retry",
        "malformed_429",
        "malformed_429_exhausted",
        "monthly",
        "flag",
        "flag_monthly",
        "rollout_off",
        "rollout_off_pinned",
        "chat_durable_turns",
        "agent_job_durable_runs",
        "agent_run_cancel",
    ],
)
def test_each_physical_retry_has_an_independent_intent_and_fresh_budget(routing_app, monkeypatch, boundary):
    app, session, settings, _ = routing_app
    seen = []

    async def run():
        await _ready(session)
        ticket = ticket_repo().mint(session.id, "main")
        if boundary == "rollout_off_pinned":
            agents_repo().update("route-agent", model="claude-opus-5-5")

        async def provider(request):
            seen.append(json.loads(request.content))
            if len(seen) == 1 or boundary == "malformed_429_exhausted":
                if boundary in {"monthly", "flag_monthly"}:
                    agents_repo().update("route-agent", token_budget_monthly=0)
                if boundary in {"flag", "flag_monthly"}:
                    _select_harness(settings, "claude-code")
                if boundary in {"rollout_off", "rollout_off_pinned"}:
                    settings["features"]["copilot_conversations"] = False
                if boundary in {"chat_durable_turns", "agent_job_durable_runs", "agent_run_cancel"}:
                    settings["features"][boundary] = False
                if boundary in {"malformed_429", "malformed_429_exhausted"}:

                    class BrokenBody(httpx.AsyncByteStream):
                        async def __aiter__(self):
                            yield b"invalid-rate-limit-body"
                            raise httpx.ReadError("rate limit body truncated")

                    return httpx.Response(429, stream=BrokenBody(), headers={"retry-after": "0"})
                return httpx.Response(429, json={"error": {"type": "rate_limit_error"}}, headers={"retry-after": "0"})
            return httpx.Response(
                200,
                json={"model": json.loads(request.content)["model"], "usage": {"input_tokens": 8, "output_tokens": 2}},
            )

        monkeypatch.setattr(broker, "_retry_after_seconds", lambda *args: 0)
        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                response = await client.post(
                    "/api/broker/anthropic/v1/messages",
                    json={**_body(), "model": "claude-opus-5-5"} if boundary == "rollout_off_pinned" else _body(),
                    headers={"authorization": "Bearer " + ticket}
                    if boundary == "rollout_off_pinned"
                    else {
                        "authorization": "Bearer " + ticket,
                        "X-Agnes-Copilot-Tier": "heavy",
                        "X-Agnes-Copilot-Reason": "reasoning",
                    },
                )
        exhausted = boundary in {"monthly", "flag_monthly", "malformed_429_exhausted"}
        refused = boundary in {
            "flag",
            "flag_monthly",
            "rollout_off",
            "rollout_off_pinned",
            "chat_durable_turns",
            "agent_job_durable_runs",
            "agent_run_cancel",
        }
        assert response.status_code == (403 if refused else 429 if exhausted else 200), response.text
        usage_accumulator.flush()
        intents, _ = audit_repo().query(action="copilot.model_selected", resource="chat:" + session.id)
        if boundary == "malformed_429_exhausted":
            assert response.json()["error"]["type"] == "rate_limit_error"
            assert response.headers["retry-after"] == "0"
        expected_attempts = (
            broker._MAX_UPSTREAM_RETRIES + 1
            if boundary == "malformed_429_exhausted"
            else 2
            if boundary in {"retry", "malformed_429"}
            else 1
        )
        assert len(seen) == expected_attempts
        assert len(intents) == (0 if boundary == "rollout_off_pinned" else expected_attempts)
        assert seen[0]["model"] == "claude-opus-5-5"
        if len(seen) == 2:
            assert seen[1]["model"] == ("claude-haiku-5-5" if boundary == "flag" else "claude-opus-5-5")
        expected = {row["params"]["call_id"] for row in intents}
        with routing_app[3].connect() as conn:
            observed = set(
                conn.execute(sa.text("SELECT id FROM llm_calls WHERE session_id = :id"), {"id": session.id}).scalars()
            )
        assert expected <= observed
        assert len(observed) == (0 if boundary == "rollout_off_pinned" else len(seen))
        responses, _ = audit_repo().query(action="copilot.model_response", resource="chat:" + session.id)
        assert {row["correlation_id"] for row in responses} == expected
        assert all(row["params"]["provenance_complete"] is False for row in responses)

    asyncio.run(run())


def test_cancelled_selection_releases_the_owner_claim_after_the_audit_thread_finishes(routing_app, monkeypatch):
    import threading

    from app.chat.copilot_routing import prepare_attempt_async
    from src.repositories.audit_pg import AuditPgRepository

    _, session, _, engine = routing_app
    entered, release = threading.Event(), threading.Event()
    original = AuditPgRepository.log

    def blocked_selection(self, **kwargs):
        if kwargs.get("action") == "copilot.model_selected":
            entered.set()
            assert release.wait(timeout=3)
        return original(self, **kwargs)

    monkeypatch.setattr(AuditPgRepository, "log", blocked_selection)

    async def run():
        await _ready(session)
        pending = asyncio.create_task(
            prepare_attempt_async(
                {"session_id": session.id, "scope": "main"},
                json.dumps(_body()).encode(),
                "heavy",
                "verification",
                agents_repo().get_by_id("route-agent"),
            )
        )
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            pending.cancel()
            await asyncio.sleep(0)
            assert not pending.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await pending
        with engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL lock_timeout = 500"))
            changed = conn.execute(
                sa.text("UPDATE chat_owner SET generation = generation + 1 WHERE chat_id = :id"), {"id": session.id}
            )
            assert changed.rowcount == 1
        assert chat_turns_repo().get_owner(session.id)["generation"] == 2

    asyncio.run(run())


def test_cancelled_readiness_publication_settles_before_same_reference_replacement(routing_app, monkeypatch):
    import threading

    from app.chat import routing
    from app.chat.copilot_routing import current_ready
    from src.repositories.audit_pg import AuditPgRepository
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    _, session, _, _ = routing_app
    entered, release = threading.Event(), threading.Event()
    original = ChatSessionPgRepository.confirm_runner_protocol
    observed = []

    def delayed_publication(self, *args, **kwargs):
        if kwargs["version"] == 3:
            entered.set()
            assert release.wait(timeout=4)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(ChatSessionPgRepository, "confirm_runner_protocol", delayed_publication)
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")

    async def run():
        manager = ChatManager.__new__(ChatManager)
        manager._repo = chat_session_repo()
        manager._config = SimpleNamespace(provider="docker", harness="copilot")
        manager._provider = SimpleNamespace(provides_own_credentials=False)
        manager._runner_installs = set()
        old = SimpleNamespace(sandbox_id="route-sandbox", pid=42)
        replacement = SimpleNamespace(sandbox_id="route-sandbox", pid=42)
        live = LiveSession(
            session.id, session.user_email, SessionState.ACTIVE, old, datetime.now(UTC), datetime.now(UTC)
        )
        live.owner_generation = 1
        manager._live = {session.id: live}
        pending = asyncio.create_task(
            manager._confirm_runner_ready(
                live,
                old,
                0,
                {
                    "type": "runner_ready",
                    "relay_protocol_version": 3,
                    "harness": "copilot",
                },
            )
        )
        try:
            assert await asyncio.to_thread(entered.wait, 4)
            pending.cancel()
            installing = asyncio.create_task(manager._install_runner(live, replacement, fresh_runner=True))
            await asyncio.sleep(0)
            observed.append((live.handle is old, live.runner_protocol_lock.locked(), pending.done()))
            pending.cancel()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await pending
        await installing
        await asyncio.gather(*manager._runner_installs)
        assert live.handle is replacement
        assert chat_session_repo().get_session(session.id).relay_protocol_version is None
        original_audit = AuditPgRepository.log

        def failed_ready(self, **kwargs):
            if kwargs.get("action") == "copilot.runtime_ready":
                raise OSError("replacement readiness unavailable")
            return original_audit(self, **kwargs)

        monkeypatch.setattr(AuditPgRepository, "log", failed_ready)
        await manager._confirm_runner_ready(
            live,
            replacement,
            live.runner_generation,
            {
                "type": "runner_ready",
                "relay_protocol_version": 3,
                "harness": "copilot",
            },
        )
        current = chat_session_repo().get_session(session.id)
        assert current.relay_protocol_version == 2
        assert current_ready(current) is False

    asyncio.run(run())
    assert observed == [(True, True, False)]


def test_routed_call_latencies_exclude_prior_attempts_and_backoff(routing_app, monkeypatch):
    app, session, _, engine = routing_app
    clock = {"now": 100.0}
    requests = []

    async def run():
        await _ready(session)
        ticket = ticket_repo().mint(session.id, "main")
        monkeypatch.setattr(
            broker, "time", SimpleNamespace(monotonic=lambda: clock["now"], perf_counter=lambda: clock["now"])
        )

        original_sleep = asyncio.sleep

        async def retry_sleep(delay, *args, **kwargs):
            if delay == 0.123456:
                clock["now"] += 1
                return
            await original_sleep(delay, *args, **kwargs)

        monkeypatch.setattr(broker.asyncio, "sleep", retry_sleep)
        monkeypatch.setattr(broker, "_retry_after_seconds", lambda *args: 0.123456)

        async def provider(request):
            requests.append(json.loads(request.content))
            clock["now"] += 2 if len(requests) == 1 else 3
            if len(requests) == 1:
                return httpx.Response(429, json={"error": {"type": "rate_limit_error"}})
            return httpx.Response(
                200, json={"model": "claude-opus-5-5", "usage": {"input_tokens": 8, "output_tokens": 2}}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                response = await client.post(
                    "/api/broker/anthropic/v1/messages",
                    json=_body(),
                    headers={
                        "authorization": "Bearer " + ticket,
                        "X-Agnes-Copilot-Tier": "heavy",
                        "X-Agnes-Copilot-Reason": "reasoning",
                    },
                )
        assert response.status_code == 200, response.text
        usage_accumulator.flush()
        with engine.connect() as conn:
            latencies = dict(
                conn.execute(
                    sa.text("SELECT http_status, latency_ms FROM llm_calls WHERE session_id = :id"), {"id": session.id}
                ).all()
            )
        assert latencies == {429: 2000, 200: 3000}

    asyncio.run(run())


@pytest.mark.parametrize("late_stream_end", ["disconnect", "eof"])
@pytest.mark.parametrize("model_policy", ["automatic", "pinned"])
def test_stopped_stream_usage_does_not_hydrate_next_turn(fixed_app, monkeypatch, late_stream_end, model_policy):
    from app.chat.copilot_policy import FAST_CONVERSATION_SCOPE
    from app.chat.turn_usage import drain_turn_timing, drain_turn_usage

    app, session, _, engine = fixed_app
    selected_model = "claude-opus-5-5" if model_policy == "pinned" else "claude-haiku-5-5"
    if model_policy == "pinned":
        agents_repo().update("route-agent", model=selected_model)
    body = _body()
    body["model"] = selected_model
    body["messages"][0]["content"] = body["messages"][0]["content"][1:]

    async def run():
        manager, live = await _ready(
            session, version=3 if model_policy == "pinned" else 4, expected=None if model_policy == "pinned" else 4
        )
        first_started, first_finish = asyncio.Event(), asyncio.Event()
        observed = []

        class DelayedStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                message = {
                    "id": "msg_stopped",
                    "type": "message",
                    "model": selected_model,
                    "content": [],
                    "stop_reason": None,
                    "usage": {"input_tokens": 4, "output_tokens": 6, "cache_creation_input_tokens": 40972},
                }
                yield f"event: message_start\ndata: {json.dumps({'type': 'message_start', 'message': message})}\n\n".encode()
                first_started.set()
                await first_finish.wait()
                delta = {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 6}}
                yield f'event: message_delta\ndata: {json.dumps(delta)}\n\nevent: message_stop\ndata: {{"type":"message_stop"}}\n\n'.encode()

        async def provider(request):
            observed.append(json.loads(request.content))
            if len(observed) == 1:
                return httpx.Response(200, stream=DelayedStream(), headers={"content-type": "text/event-stream"})
            return httpx.Response(
                200,
                json={
                    "id": "msg_next",
                    "model": selected_model,
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "continued"}],
                    "usage": {
                        "input_tokens": 4,
                        "output_tokens": 7,
                        "cache_read_input_tokens": 40972,
                        "cache_creation_input_tokens": 51,
                    },
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            ticket = ticket_repo().mint(session.id, "main" if model_policy == "pinned" else FAST_CONVERSATION_SCOPE)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                headers = {"authorization": "Bearer " + ticket}
                pending = asyncio.create_task(
                    client.post("/api/broker/anthropic/v1/messages", json=body, headers=headers)
                )
                try:
                    async with asyncio.timeout(5):
                        await first_started.wait()
                    live.turn_id = "route-turn"
                    if model_policy == "automatic":
                        live.copilot_routed_turns.add("route-turn")
                    manager._hydrate_frame_usage(live, {"type": "assistant_message", "content": "stopped"})
                    chat_turns_repo().request_stop(session.id, "route-turn", "route-owner")
                    assert chat_turns_repo().record_done(
                        session.id,
                        "route-turn",
                        "route-gateway",
                        1,
                        evidence="verified",
                        evidence_source="executor_end",
                        failure_reason="cancelled",
                    )
                    stopped = chat_turns_repo().get_turn(session.id, "route-turn")
                    assert stopped["outcome"] == "stopped" and stopped["stop_confirmed_at"] is not None
                    assert (
                        chat_turns_repo()
                        .reserve_turn(
                            session.id, "next-turn", "route-gateway", 1, "route-sandbox", session.user_email, 120
                        )
                        .status
                        == "ok"
                    )
                    assert chat_turns_repo().mark_delivered(session.id, "next-turn", "route-gateway", 1)
                    publish_executing_turn(session.id, "next-turn")
                    publish_turn(
                        session.id,
                        TurnRecord(
                            turn_id="next-turn",
                            trace_id=None,
                            span_id=None,
                            started_at=datetime.now(UTC).isoformat(),
                            user_id="route-owner",
                            agent_id="route-agent",
                            surface="web",
                            workload="chat",
                        ),
                    )
                    if late_stream_end == "disconnect":
                        pending.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await pending
                    else:
                        first_finish.set()
                        assert (await pending).status_code == 200
                    response = await client.post("/api/broker/anthropic/v1/messages", json=body, headers=headers)
                    assert response.status_code == 200, response.text
                finally:
                    first_finish.set()
                    if not pending.done():
                        pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)

        live.turn_id = "next-turn"
        if model_policy == "automatic":
            live.copilot_routed_turns.add("next-turn")
        frame = {"type": "assistant_message", "content": "continued"}
        manager._hydrate_frame_usage(live, frame)
        assert tuple(
            frame[key] for key in ("tokens_in", "tokens_out", "cache_read_tokens", "cache_creation_tokens")
        ) == (
            4,
            7,
            40972,
            51,
        )
        assert frame["llm_calls"] == 1
        assert drain_turn_usage(session.id, turn_id="route-turn") == {
            "input_tokens": 4,
            "output_tokens": 6,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 40972,
            "model": selected_model,
        }
        assert drain_turn_usage(session.id) is None
        assert drain_turn_timing(session.id) is None
        usage_accumulator.flush()
        from src.routed_usage import routed_turn_usage

        current = routed_turn_usage(session.id, "next-turn")
        if model_policy == "automatic":
            assert current["cost_complete"] is True
            assert current["usage"]["cache_creation_tokens"] == 51
        else:
            assert current is None
            assert frame["model"] == selected_model
        with engine.connect() as conn:
            calls = conn.execute(
                sa.text("SELECT turn_id, status, cache_creation_tokens FROM llm_calls WHERE session_id = :id"),
                {"id": session.id},
            ).all()
        assert sorted(tuple(row) for row in calls) == [
            ("next-turn", "ok", 51),
            ("route-turn", "incomplete" if late_stream_end == "disconnect" else "ok", 40972),
        ]

    asyncio.run(run())


@pytest.mark.parametrize("ledger_calls", [0, 3])
def test_partial_routed_usage_preserves_native_and_broker_usage_floor(routing_app, ledger_calls, monkeypatch):
    from uuid import uuid4

    from app.chat.config import ChatConfig
    from app.chat.manager import enforce_sender_limits
    from app.chat.persistence import ChatRepository
    from app.chat.turn_usage import add_turn_timing, add_turn_usage, drain_turn_timing, drain_turn_usage
    from src.audit_helpers import log_safe
    from src.observability.llm_context import LlmCallContext
    from src.observability.llm_record import build_record
    from src.repositories import llm_calls_repo
    from src.routed_usage import routed_turn_usage

    _, session, _, engine = routing_app
    call_id = str(uuid4())
    log_safe(
        action="copilot.model_selected",
        resource="chat:" + session.id,
        correlation_id=str(uuid4()),
        result="success",
        params={
            "schema_version": 1,
            "call_id": call_id,
            "session_id": session.id,
            "turn_id": "route-turn",
            "tier": "heavy",
            "reason": "verification",
            "model": "claude-opus-5-5",
            "reasoning_effort": "high",
            "policy_source": "auto",
        },
    )
    if ledger_calls:
        llm_calls_repo().insert_batch(
            [
                build_record(
                    kind="completion",
                    context=LlmCallContext(session_id=session.id, turn_id="route-turn"),
                    provider="anthropic",
                    upstream="anthropic",
                    model_requested="claude-haiku-5-5",
                    model_response="claude-haiku-5-5",
                    usage={"input_tokens": 100, "output_tokens": 1},
                    latency_ms=300,
                    status="ok",
                ).to_row()
                for _ in range(ledger_calls)
            ]
        )
    routed = routed_turn_usage(session.id, "route-turn")
    assert routed["expected_call_ids"] == [call_id]
    assert routed["cost_complete"] is False
    assert routed["cost_usd"] is None if ledger_calls == 0 else routed["cost_usd"] > 0
    add_turn_usage(
        session.id,
        {
            "model": "claude-haiku-5-5",
            "input_tokens": 50000,
            "output_tokens": 20,
            "cache_read_tokens": 300,
            "cache_creation_tokens": 10,
        },
        turn_id="route-turn",
    )
    add_turn_timing(session.id, duration_ms=40, ttfb_ms=8, turn_id="route-turn")
    add_turn_timing(session.id, duration_ms=60, ttfb_ms=12, turn_id="route-turn")
    live = LiveSession(session.id, session.user_email, SessionState.ACTIVE, None, datetime.now(UTC), datetime.now(UTC))
    live.turn_id = "route-turn"
    live.copilot_routed_turns.add("route-turn")
    manager = ChatManager.__new__(ChatManager)
    manager._repo = ChatRepository(None)
    frame = {
        "type": "assistant_message",
        "content": "Known paid usage",
        "model": "claude-opus-5-5",
        "tokens_in": 60000,
        "tokens_out": 10,
        "cache_read_tokens": 200,
        "cache_creation_tokens": 20,
    }
    from src import routed_usage

    hydrated = []
    actual_usage = routed_usage.routed_turn_usage

    def tracked_usage(*args, **kwargs):
        hydrated.append(args)
        return actual_usage(*args, **kwargs)

    monkeypatch.setattr(routed_usage, "routed_turn_usage", tracked_usage)
    manager._hydrate_frame_usage(live, frame)
    assert (frame["tokens_in"], frame["tokens_out"], frame["cache_read_tokens"], frame["cache_creation_tokens"]) == (
        60000,
        20,
        300,
        20,
    )
    assert frame["model"] == "routed" and frame["cost_complete"] is False
    assert frame["cost_usd"] == routed["cost_usd"]
    assert (frame["llm_calls"], frame["llm_duration_ms"], frame["llm_ttfb_ms"]) == (
        (2, 100, 20) if ledger_calls == 0 else (3, 900, None)
    )
    frame["spend_usd"] = frame_spend_usd(frame)
    manager._repo.append_message(
        session_id=session.id,
        role="assistant",
        turn_id="route-turn",
        **{
            key: frame[key]
            for key in (
                "content",
                "model",
                "tokens_in",
                "tokens_out",
                "cache_read_tokens",
                "cache_creation_tokens",
                "llm_calls",
                "llm_duration_ms",
                "llm_ttfb_ms",
                "spend_usd",
            )
        },
    )
    manager._record_daily_spend(session.user_email, frame["spend_usd"])
    manager._record_turn_usage(live, frame)
    assert manager._repo.session_total_tokens(session.id) == 60040
    assert frame["spend_usd"] == pytest.approx(
        turn_spend_usd("routed", tokens_in=60000, tokens_out=20, cache_read_tokens=300, cache_creation_tokens=20),
        abs=1e-6,
    )
    assert daily_spend_usd(manager._repo, session.user_email) == pytest.approx(frame["spend_usd"])
    assert [row["spend_usd"] for row in manager._repo.daily_usage_by_model(session.user_email)] == [
        pytest.approx(frame["spend_usd"])
    ]
    with engine.connect() as conn:
        usage_row = conn.execute(
            sa.text(
                "SELECT model, input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens "
                "FROM usage_turns WHERE session_id = :id AND turn_uuid = 'route-turn'"
            ),
            {"id": session.id},
        ).one()
    assert tuple(usage_row) == ("routed", 60000, 20, 300, 20)
    assert drain_turn_usage(session.id, turn_id="route-turn") is None
    assert drain_turn_timing(session.id, turn_id="route-turn") is None
    with pytest.raises(RuntimeError, match="max_session_tokens_exhausted"):
        asyncio.run(
            enforce_sender_limits(
                manager._repo,
                ChatConfig(daily_anthropic_spend_usd=0, max_session_tokens=60040),
                session.user_email,
                session.id,
            )
        )

    from app.chat.agent_run_chat import open_chat_run

    live.turn_run = open_chat_run(
        agent_id="route-agent",
        session_id=session.id,
        prompt="fixture",
        triggered_by_user_id="route-owner",
        turn_id="route-turn",
    )
    assert live.turn_run is not None
    run_id = live.turn_run.run_id
    manager._close_turn(live, frame)
    manager._close_turn(live, {"type": "done"}, turn_id="route-turn")
    assert hydrated == [(session.id, "route-turn")]
    recorded_run = agent_runs_repo().get(run_id)
    assert (recorded_run["tokens_input"], recorded_run["tokens_output"], recorded_run["tokens_cache_creation"]) == (
        60000,
        20,
        20,
    )
    assert (float(recorded_run["cost_usd"]) if recorded_run["cost_usd"] is not None else None) == routed["cost_usd"]


def test_body_dispatch_releases_owner_fence_before_provider_response_headers(routing_app, monkeypatch):
    app, session, _, engine = routing_app
    received = []
    monkeypatch.setattr("app.chat.copilot_routing.BODY_DISPATCH_SECONDS", 0.5)

    async def run():
        await _ready(session)
        body_received, send_headers = asyncio.Event(), asyncio.Event()

        async def provider(reader, writer):
            try:
                head = await reader.readuntil(b"\r\n\r\n")
                length = next(
                    int(line.split(b":", 1)[1])
                    for line in head.split(b"\r\n")
                    if line.lower().startswith(b"content-length:")
                )
                received.append(json.loads(await reader.readexactly(length)))
                body_received.set()
                await send_headers.wait()
                payload = json.dumps(
                    {"model": "claude-opus-5-5", "usage": {"input_tokens": 8, "output_tokens": 2}}
                ).encode()
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
                    + str(len(payload)).encode()
                    + b"\r\n\r\n"
                    + payload
                )
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(provider, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(broker, "_ANTHROPIC_BASE_URL", f"http://127.0.0.1:{port}")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
        ticket = ticket_repo().mint(session.id, "main")
        try:
            async with httpx.AsyncClient(transport=broker._upstream_transport(), trust_env=False) as upstream:
                monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                    headers = {
                        "authorization": "Bearer " + ticket,
                        "X-Agnes-Copilot-Tier": "heavy",
                        "X-Agnes-Copilot-Reason": "verification",
                    }
                    pending = asyncio.create_task(
                        client.post("/api/broker/anthropic/v1/messages", json=_body(), headers=headers)
                    )
                    try:
                        async with asyncio.timeout(5):
                            await body_received.wait()
                        with pytest.raises(TimeoutError):
                            await asyncio.wait_for(asyncio.shield(pending), timeout=1.0)
                        assert not pending.done()

                        def renew_and_quiesce():
                            with engine.begin() as conn:
                                conn.execute(sa.text("SET LOCAL lock_timeout = 500"))
                                changed = conn.execute(
                                    sa.text(
                                        "UPDATE chat_owner SET lease_expires_at = now() + interval '120 seconds', quiesce_generation = generation WHERE chat_id = :id"
                                    ),
                                    {"id": session.id},
                                )
                                return changed.rowcount

                        assert await asyncio.to_thread(renew_and_quiesce) == 1
                        refused = await client.post("/api/broker/anthropic/v1/messages", json=_body(), headers=headers)
                        assert refused.status_code == 403, refused.text
                        assert len(received) == 1
                    finally:
                        send_headers.set()
                    response = await pending
                    assert response.status_code == 200, response.text
        finally:
            send_headers.set()
            server.close()
            await server.wait_closed()

    asyncio.run(run())
    assert [body["model"] for body in received] == ["claude-opus-5-5"]


@pytest.mark.parametrize(
    ("routing_app", "boundary"),
    [
        ("api", "ordinary"),
        ("background", "dispatching"),
        ("background", "running"),
        ("background", "cancelled"),
        ("background", "paused"),
        ("background", "expired"),
        ("background", "owner"),
    ],
    indirect=["routing_app"],
)
def test_real_job_binding_routes_background_work_and_refuses_revoked_authority(routing_app, monkeypatch, boundary):
    from pathlib import Path

    from copilot import CopilotRequestHandler

    from app.chat.manager import copilot_runner_policy
    from src.repositories import agent_job_protocol_repo, agent_pauses_repo, jobs_repo

    app, session, _, engine = routing_app
    observed = []

    async def run():
        await _ready(session)
        if boundary != "ordinary":
            protocol = agent_job_protocol_repo()
            job = protocol.create(
                "agent_run",
                {"agent_id": "route-agent"},
                run={
                    "id": "background-run",
                    "agent_id": "route-agent",
                    "owner_user_id": "route-owner",
                    "trigger_kind": "schedule",
                    "prompt": "fixture",
                },
            )
            claimed = jobs_repo().claim_next(kinds=["agent_run"], worker_id="route-worker")
            assert claimed["id"] == job["id"]
            generation = protocol.begin_dispatch(
                job["id"], claimed["lease_token"], session.id, "route-turn", "route-gateway"
            )
            assert generation == 1
            if boundary != "dispatching":
                assert protocol.hand_off(job["id"], claimed["lease_token"], generation, "route-gateway", 120)
            assert chat_turns_repo().get_turn(session.id, "route-turn") is None
            if boundary == "cancelled":
                agent_runs_repo().request_cancel("background-run", "route-owner")
            elif boundary == "paused":
                agent_pauses_repo().pause("route-agent", "route-owner")
            elif boundary == "expired":
                with engine.begin() as conn:
                    conn.execute(
                        sa.text(
                            "UPDATE agent_job_bindings SET owner_lease_expires_at = now() - interval '1 second' WHERE job_id = :id"
                        ),
                        {"id": job["id"]},
                    )
            elif boundary == "owner":
                with engine.begin() as conn:
                    conn.execute(
                        sa.text("UPDATE agent_job_bindings SET owner_gateway = 'another-gateway' WHERE job_id = :id"),
                        {"id": job["id"]},
                    )
        ticket = ticket_repo().mint(session.id, "main")
        policy = copilot_runner_policy("route-agent", surface="api")
        bridge = CopilotBridge(lambda frame: None, Path("/tmp"), None, None, TurnStopSignal(), 4)
        bridge.native_session_id = "native-background"
        bridge.begin("route-turn", policy["model"], policy["reasoning_effort"], routing=policy["copilot_routing"])
        handler = _model_request_handler(bridge)

        async def provider(request):
            payload = json.loads(request.content)
            observed.append(payload["model"])
            return httpx.Response(
                200, json={"model": payload["model"], "usage": {"input_tokens": 8, "output_tokens": 2}}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:

                async def relay(self, request, context):
                    return await client.post(
                        "/api/broker/anthropic/v1/messages",
                        content=await request.aread(),
                        headers={**dict(request.headers), "authorization": "Bearer " + ticket},
                    )

                monkeypatch.setattr(CopilotRequestHandler, "send_request", relay)
                response = await handler.send_request(
                    httpx.Request("POST", "http://127.0.0.1:8765/anthropic/v1/messages", json=_body()),
                    SimpleNamespace(parent_agent_id=None, session_id="native-background"),
                )
                allowed = boundary in {"ordinary", "dispatching", "running"}
                assert response.status_code == (200 if allowed else 403), response.text
                if allowed:
                    result = await bridge.request_model_tier(
                        SimpleNamespace(
                            session_id="native-background",
                            agent_id=None,
                            tool_call_id="background-heavy",
                            arguments={"tier": "heavy", "reason": "reasoning"},
                        )
                    )
                    assert result.result_type == "success"
                    response = await handler.send_request(
                        httpx.Request("POST", "http://127.0.0.1:8765/anthropic/v1/messages", json=_body()),
                        SimpleNamespace(parent_agent_id=None, session_id="native-background"),
                    )
                    assert response.status_code == 200, response.text

    asyncio.run(run())
    assert observed == (
        ["claude-haiku-5-5", "claude-opus-5-5"] if boundary in {"ordinary", "dispatching", "running"} else []
    )


@pytest.mark.parametrize(
    "boundary",
    ["budget", "rollout_off", "rollout_off_pinned", "chat_durable_turns", "agent_job_durable_runs", "agent_run_cancel"],
)
def test_connected_transport_rechecks_budget_before_first_provider_body(routing_app, monkeypatch, boundary):
    app, session, settings, _ = routing_app
    accepted_bodies = []

    class ConnectedTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            if boundary == "budget":
                agents_repo().update("route-agent", token_budget_monthly=0)
            else:
                settings["features"]["copilot_conversations"] = False
            accepted_bodies.append(await request.aread())
            return httpx.Response(
                200, json={"model": "claude-opus-5-5", "usage": {"input_tokens": 8, "output_tokens": 2}}
            )

    async def run():
        await _ready(session)
        ticket = ticket_repo().mint(session.id, "main")
        if boundary == "rollout_off_pinned":
            agents_repo().update("route-agent", model="claude-opus-5-5")
        async with httpx.AsyncClient(transport=ConnectedTransport()) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                response = await client.post(
                    "/api/broker/anthropic/v1/messages",
                    json={**_body(), "model": "claude-opus-5-5"} if boundary == "rollout_off_pinned" else _body(),
                    headers={"authorization": "Bearer " + ticket}
                    if boundary == "rollout_off_pinned"
                    else {
                        "authorization": "Bearer " + ticket,
                        "X-Agnes-Copilot-Tier": "heavy",
                        "X-Agnes-Copilot-Reason": "verification",
                    },
                )
        assert response.status_code == (429 if boundary == "budget" else 403), response.text
        assert response.json()["detail"] == {
            "code": "budget_exhausted" if boundary == "budget" else "copilot_routing_unavailable"
        }
        if boundary == "budget":
            assert response.headers["x-should-retry"] == "false"
            assert response.headers["x-agnes-budget-refusal"] == "budget_exhausted"
        assert accepted_bodies == []

    asyncio.run(run())


def test_body_dispatch_holds_immutable_runner_reference_only_until_bytes_are_consumed(routing_app, monkeypatch):
    app, session, _, engine = routing_app
    accepted = []

    class ReferenceTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            async for chunk in request.stream:
                with pytest.raises(sa.exc.DBAPIError), engine.begin() as conn:
                    conn.execute(sa.text("SET LOCAL lock_timeout = 250"))
                    conn.execute(sa.text("UPDATE chat_sessions SET runner_pid = 99 WHERE id = :id"), {"id": session.id})
                accepted.append(chunk)
            with engine.begin() as conn:
                conn.execute(sa.text("SET LOCAL lock_timeout = 250"))
                changed = conn.execute(
                    sa.text("UPDATE chat_sessions SET runner_pid = 99 WHERE id = :id"), {"id": session.id}
                )
                assert changed.rowcount == 1
            return httpx.Response(
                200, json={"model": "claude-opus-5-5", "usage": {"input_tokens": 8, "output_tokens": 2}}
            )

    async def run():
        await _ready(session)
        ticket = ticket_repo().mint(session.id, "main")
        async with httpx.AsyncClient(transport=ReferenceTransport()) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                headers = {
                    "authorization": "Bearer " + ticket,
                    "X-Agnes-Copilot-Tier": "heavy",
                    "X-Agnes-Copilot-Reason": "verification",
                }
                first = await client.post("/api/broker/anthropic/v1/messages", json=_body(), headers=headers)
                assert first.status_code == 200, first.text
                second = await client.post("/api/broker/anthropic/v1/messages", json=_body(), headers=headers)
                assert second.status_code == 403, second.text
        assert len(accepted) == 1
        assert json.loads(accepted[0])["model"] == "claude-opus-5-5"

    asyncio.run(run())


@pytest.mark.parametrize("writer", ["auto_title", "event_loop"])
def test_session_write_during_body_dispatch_cannot_stall_the_routed_call(routing_app, monkeypatch, writer):
    from app.chat import auto_title, copilot_routing

    app, session, _, engine = routing_app
    monkeypatch.setattr(copilot_routing, "BODY_DISPATCH_SECONDS", 0.5)

    async def titled(*_args, **_kwargs):
        return "Greeting"

    async def announced(_chat_id):
        return True

    monkeypatch.setattr(auto_title, "generate_title", titled)
    manager = ChatManager.__new__(ChatManager)
    manager._repo = SimpleNamespace(
        get_first_user_message=lambda _chat_id: "ahoj", set_title_if_unset=chat_session_repo().set_title_if_unset
    )
    manager._config = SimpleNamespace(llm_auth=None)
    manager.announce_title = announced
    live = LiveSession(session.id, session.user_email, SessionState.ACTIVE, None, datetime.now(UTC), datetime.now(UTC))
    titling = []

    def title_waits_on_claim():
        with engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                    "AND query LIKE 'UPDATE chat_sessions SET title%'"
                )
            ).scalar_one()

    class WriterTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            async for _chunk in request.stream:
                if writer == "auto_title":
                    titling.append(asyncio.create_task(manager._run_auto_title(live)))
                    async with asyncio.timeout(3):
                        while not await asyncio.to_thread(title_waits_on_claim):
                            pass
                else:
                    chat_session_repo().set_pinned(session.id, True)
            return httpx.Response(
                200, json={"model": "claude-opus-5-5", "usage": {"input_tokens": 8, "output_tokens": 2}}
            )

    async def run():
        await _ready(session)
        ticket = ticket_repo().mint(session.id, "main")
        async with httpx.AsyncClient(transport=WriterTransport()) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                async with asyncio.timeout(5):
                    response = await client.post(
                        "/api/broker/anthropic/v1/messages",
                        json=_body(),
                        headers={
                            "authorization": "Bearer " + ticket,
                            "X-Agnes-Copilot-Tier": "heavy",
                            "X-Agnes-Copilot-Reason": "verification",
                        },
                    )
                    await asyncio.gather(*titling)
        return response

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    if writer == "auto_title":
        assert chat_session_repo().get_session(session.id).title == "Greeting"
    with engine.begin() as conn:
        conn.execute(sa.text("SET LOCAL lock_timeout = 500"))
        changed = conn.execute(sa.text("UPDATE chat_sessions SET runner_pid = 99 WHERE id = :id"), {"id": session.id})
        assert changed.rowcount == 1


def test_http2_flow_control_cannot_hold_routing_authority_past_body_deadline(routing_app, monkeypatch):
    from h2.config import H2Configuration
    from h2.connection import H2Connection
    from h2.events import DataReceived, RequestReceived

    from app.chat import copilot_routing

    app, session, _, engine = routing_app
    stream_ids = []

    async def run():
        await _ready(session)
        partial_body = asyncio.Event()

        async def provider(reader, writer):
            connection = H2Connection(config=H2Configuration(client_side=False))
            connection.initiate_connection()
            writer.write(connection.data_to_send())
            await writer.drain()
            try:
                while data := await reader.read(65536):
                    for event in connection.receive_data(data):
                        if isinstance(event, RequestReceived):
                            stream_ids.append(event.stream_id)
                        elif isinstance(event, DataReceived):
                            partial_body.set()
                    writer.write(connection.data_to_send())
                    await writer.drain()
            except (ConnectionResetError, BrokenPipeError):
                pass
            finally:
                writer.close()
                try:
                    await writer.wait_closed()
                except (ConnectionResetError, BrokenPipeError):
                    pass

        server = await asyncio.start_server(provider, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(broker, "_ANTHROPIC_BASE_URL", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(copilot_routing, "BODY_DISPATCH_SECONDS", 1.0)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
        body = _body()
        body["messages"].append({"role": "user", "content": "x" * 100000})
        ticket = ticket_repo().mint(session.id, "main")
        try:
            transport = broker._UpstreamTransport(limits=broker._UPSTREAM_LIMITS, http1=False)
            async with httpx.AsyncClient(transport=transport, trust_env=False, timeout=10) as upstream:
                monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                    headers = {
                        "authorization": "Bearer " + ticket,
                        "X-Agnes-Copilot-Tier": "heavy",
                        "X-Agnes-Copilot-Reason": "verification",
                    }
                    pending = asyncio.create_task(
                        client.post("/api/broker/anthropic/v1/messages", json=body, headers=headers)
                    )
                    async with asyncio.timeout(5):
                        await partial_body.wait()
                        response = await pending
                    assert response.status_code == 503, response.text
                    with engine.begin() as conn:
                        conn.execute(sa.text("SET LOCAL lock_timeout = 500"))
                        changed = conn.execute(
                            sa.text("UPDATE chat_owner SET quiesce_generation = generation WHERE chat_id = :id"),
                            {"id": session.id},
                        )
                        assert changed.rowcount == 1
                        changed = conn.execute(
                            sa.text("UPDATE chat_sessions SET runner_pid = 99 WHERE id = :id"), {"id": session.id}
                        )
                        assert changed.rowcount == 1
                    refused = await client.post("/api/broker/anthropic/v1/messages", json=body, headers=headers)
                    assert refused.status_code == 403, refused.text
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(run())
    assert stream_ids == [1]


@pytest.mark.parametrize("boundary", ["cut", "overflow", "audit_failure", "unrouted"])
def test_response_provenance_failure_preserves_forwarded_bytes_and_metering(routing_app, monkeypatch, boundary):
    app, session, _, engine = routing_app
    message = {
        "id": "msg_boundary",
        "type": "message",
        "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": "Public result"}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 9, "output_tokens": 2},
    }
    if boundary in {"cut", "overflow"}:
        events = [
            ("message_start", {"type": "message_start", "message": {**message, "content": [], "stop_reason": None}}),
            (
                "content_block_start",
                {"type": "content_block_start", "index": 0, "content_block": message["content"][0]},
            ),
        ]
        if boundary == "overflow":
            monkeypatch.setattr(broker, "_SSE_USAGE_COLLECT_MAX_BYTES", 64)
            events += [
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                (
                    "message_delta",
                    {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
                ),
                ("message_stop", {"type": "message_stop"}),
            ]
        wire = "".join(f"event: {kind}\ndata: {json.dumps(data)}\n\n" for kind, data in events).encode()
        content_type = "text/event-stream"
    else:
        wire, content_type = json.dumps(message).encode(), "application/json"
    if boundary == "audit_failure":
        from src.repositories.audit_pg import AuditPgRepository

        original = AuditPgRepository.log

        def fail_response(self, **kwargs):
            if kwargs.get("action") == "copilot.model_response":
                raise OSError("response audit unavailable")
            return original(self, **kwargs)

        monkeypatch.setattr(AuditPgRepository, "log", fail_response)

    async def run():
        await _ready(session)
        ticket = ticket_repo().mint(session.id, "main")

        async def provider(request):
            return httpx.Response(200, content=wire, headers={"content-type": content_type})

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                headers = {"authorization": "Bearer " + ticket}
                if boundary != "unrouted":
                    headers.update({"X-Agnes-Copilot-Tier": "heavy", "X-Agnes-Copilot-Reason": "verification"})
                response = await client.post("/api/broker/anthropic/v1/messages", json=_body(), headers=headers)
        assert response.status_code == 200 and response.content == wire

    asyncio.run(run())
    usage_accumulator.flush()
    responses, _ = audit_repo().query(action="copilot.model_response", resource="chat:" + session.id)
    intents, _ = audit_repo().query(action="copilot.model_selected", resource="chat:" + session.id)
    if boundary in {"audit_failure", "unrouted"}:
        assert responses == []
    else:
        assert len(responses) == len(intents) == 1
        params = responses[0]["params"]
        assert params["call_id"] == intents[0]["params"]["call_id"]
        assert params["provenance_complete"] is params["response_complete"] is False
        assert params["response_truncated"] is (boundary == "overflow")
        assert params["model_response"] == (None if boundary == "overflow" else "claude-opus-5-5")
    with engine.connect() as conn:
        rows = (
            conn.execute(
                sa.text("SELECT id, model_response, input_tokens, output_tokens FROM llm_calls WHERE session_id = :id"),
                {"id": session.id},
            )
            .mappings()
            .all()
        )
    assert len(rows) == 1
    assert rows[0]["model_response"] == "claude-opus-5-5"
    assert rows[0]["input_tokens"] == 9
    assert (rows[0]["output_tokens"] > 2) is (boundary == "cut")
    assert boundary == "cut" or rows[0]["output_tokens"] == 2
    if intents:
        assert rows[0]["id"] == intents[0]["params"]["call_id"]


def test_fixed_model_contract_is_negotiated_and_scope_isolated(fixed_app, monkeypatch):
    from app.chat.copilot_policy import FAST_CONVERSATION_SCOPE

    app, session, settings, engine = fixed_app
    body = _body()
    body["messages"][0]["content"] = body["messages"][0]["content"][1:]
    observed = []

    async def run():
        await _ready(session, version=4)
        assert chat_session_repo().get_session(session.id).relay_protocol_version is None
        await _ready(session, version=4, expected=4)
        assert chat_session_repo().get_session(session.id).relay_protocol_version == 4
        for version in (2, 3, 99):
            await _ready(session, version=version, expected=4)
        assert chat_session_repo().get_session(session.id).relay_protocol_version == 4

        async def provider(request):
            observed.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "id": "msg_fixed",
                    "type": "message",
                    "model": "claude-haiku-5-5",
                    "content": [{"type": "text", "text": "37"}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 19, "output_tokens": 3},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                main = ticket_repo().mint(session.id, "main")
                fixed = ticket_repo().mint(session.id, FAST_CONVERSATION_SCOPE)
                for token, path in ((main, "/api/broker/anthropic/v1/messages"), (fixed, "/api/broker/agnes-api")):
                    refused = await client.post(path, json=body, headers={"authorization": "Bearer " + token})
                    assert refused.status_code in (401, 403)
                for _ in range(2):
                    fixed = ticket_repo().mint(session.id, FAST_CONVERSATION_SCOPE)
                    response = await client.post(
                        "/api/broker/anthropic/v1/messages", json=body, headers={"authorization": "Bearer " + fixed}
                    )
                    assert response.status_code == 200, response.text
                _select_harness(settings, "claude-code")
                refused = await client.post(
                    "/api/broker/anthropic/v1/messages", json=body, headers={"authorization": "Bearer " + fixed}
                )
                assert refused.status_code == 403
                _select_harness(settings, "copilot")
                with engine.begin() as conn:
                    conn.execute(sa.text("UPDATE agents SET model = 'claude-opus-5-5' WHERE id = 'route-agent'"))
                refused = await client.post(
                    "/api/broker/anthropic/v1/messages", json=body, headers={"authorization": "Bearer " + fixed}
                )
                assert refused.status_code == 403
        assert chat_session_repo().get_session(session.id).relay_protocol_version == 4

    asyncio.run(run())
    assert observed == [{**body, "thinking": {"type": "disabled"}}] * 2


def test_fixed_authority_refuses_quiesce_and_stop_before_provider_bytes(fixed_app, monkeypatch):
    from app.chat.copilot_policy import FAST_CONVERSATION_SCOPE

    app, session, _settings, engine = fixed_app
    body = _body()
    body["messages"][0]["content"] = body["messages"][0]["content"][1:]
    observed = []

    async def run():
        await _ready(session, version=4, expected=4)
        fixed = ticket_repo().mint(session.id, FAST_CONVERSATION_SCOPE)

        async def provider(request):
            observed.append(request.content)
            return httpx.Response(200, json={})

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                with engine.begin() as conn:
                    conn.execute(
                        sa.text("UPDATE chat_owner SET quiesce_generation = generation WHERE chat_id = :id"),
                        {"id": session.id},
                    )
                refused = await client.post(
                    "/api/broker/anthropic/v1/messages", json=body, headers={"authorization": "Bearer " + fixed}
                )
                assert refused.status_code == 403
                assert not chat_session_repo().confirm_runner_protocol(
                    session.id,
                    sandbox_id="route-sandbox",
                    runner_pid=42,
                    version=4,
                    owner_gateway="route-gateway",
                    owner_generation=1,
                    require_not_quiescing=True,
                )
                with engine.begin() as conn:
                    conn.execute(
                        sa.text("UPDATE chat_owner SET quiesce_generation = NULL WHERE chat_id = :id"),
                        {"id": session.id},
                    )
                    conn.execute(
                        sa.text("UPDATE chat_turns SET stop_requested_at = now() WHERE chat_id = :id"),
                        {"id": session.id},
                    )
                refused = await client.post(
                    "/api/broker/anthropic/v1/messages", json=body, headers={"authorization": "Bearer " + fixed}
                )
                assert refused.status_code == 403
        assert observed == []

    asyncio.run(run())


@pytest.mark.parametrize("thread", [None, "main", "topic"])
def test_fixed_selection_accepts_the_first_admitted_user_message_only(fixed_app, thread):
    from datetime import timedelta

    from app.chat import early_admission
    from app.chat.copilot_policy import fast_conversation_allowed, fast_conversation_fresh
    from app.chat.persistence import ChatRepository

    _, _, _, engine = fixed_app
    fresh = chat_session_repo().create_session(
        user_email="route@example.test", surface=Surface.WEB, agent_id="route-agent", origin="session"
    )
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_sessions SET agent_thread = :thread WHERE id = :id"),
            {"id": fresh.id, "thread": thread},
        )
    fresh = chat_session_repo().get_session(fresh.id)
    repository = ChatRepository(None)
    assert fast_conversation_allowed(fresh)
    assert fast_conversation_fresh(fresh, repository)
    admitted = chat_turns_repo().admit_user_turn(
        fresh.id,
        sender_email=fresh.user_email,
        actor_user_id="route-owner",
        client_msg_id="first-immediate-send",
        content="First question",
        request_digest=early_admission.request_digest("First question", {}),
        admission_payload={},
        start_deadline_at=datetime.now(UTC) + timedelta(seconds=60),
        max_pending=4,
        concurrency_limit=None,
    )
    assert admitted.status == "accepted"
    fresh = chat_session_repo().get_session(fresh.id)
    assert fresh.message_count == 1
    assert fast_conversation_fresh(fresh, repository)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE chat_turns SET exec_state = 'reserved', generation = 1, sandbox_id = 'fresh-box' WHERE chat_id = :id"
            ),
            {"id": fresh.id},
        )
    assert fast_conversation_fresh(fresh, repository)
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_turns SET exec_state = 'delivered' WHERE chat_id = :id"), {"id": fresh.id})
    assert not fast_conversation_fresh(fresh, repository)


def test_fresh_default_preparation_is_owned_deduplicated_and_has_no_paid_turn(fixed_app, monkeypatch, tmp_path):
    from app.chat import manager as manager_mod
    from app.chat import routing
    from app.chat.config import ChatConfig
    from app.chat.persistence import ChatRepository
    from tests.chat_fakes import FakeHandle, _wait_until
    from tests.test_chat_manager import _make_workdir_mgr

    _, _, settings, engine = fixed_app
    settings["features"]["copilot_conversation_prewarm"] = True
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")
    fresh = chat_session_repo().create_session(
        user_email="route@example.test", surface=Surface.WEB, agent_id="route-agent", origin="session"
    )

    async def run():
        handle = FakeHandle()
        handles = {}
        entered, release = asyncio.Event(), asyncio.Event()
        spawned = []

        async def spawn(**kwargs):
            spawned.append(kwargs)
            if len(spawned) > 1:
                extra = FakeHandle()
                extra.sandbox_id = f"routed-sbx-{len(spawned)}"
                handles[extra.sandbox_id] = extra
                return extra
            entered.set()
            await release.wait()
            handle.emit({"type": "runner_ready", "relay_protocol_version": 4, "harness": "copilot"})
            return handle

        async def prepare(**kwargs):
            raise AssertionError("Native preparation used the remote provider path")

        async def destroy(**kwargs):
            await handles.get(kwargs.get("sandbox_id"), handle).kill()

        async def verify(**kwargs):
            return handles.get(kwargs.get("sandbox_id"), handle).killed

        repo = ChatRepository(None)
        manager = ChatManager(
            provider=SimpleNamespace(
                can_prepare=False,
                provides_own_credentials=False,
                syncs_workspace=True,
                spawn=spawn,
                prepare=prepare,
                destroy=destroy,
                verify_terminated=verify,
                stage_file=None,
            ),
            workdir_mgr=_make_workdir_mgr(tmp_path, repo),
            repo=repo,
            config=ChatConfig(enabled=True, provider="docker", harness="copilot"),
        )
        try:
            assert not await manager.prepare_session(fresh.id, "other@example.test")
            manager._config = dataclasses.replace(manager.config, harness="claude-code")
            assert not await manager.prepare_session(fresh.id, fresh.user_email)
            manager._config = dataclasses.replace(manager.config, harness="copilot")
            assert await manager.prepare_session(fresh.id, fresh.user_email)
            assert not await manager.prepare_session(fresh.id, fresh.user_email)
            await asyncio.wait_for(entered.wait(), timeout=15)
            assert repo.list_messages(fresh.id) == []
            release.set()
            assert await _wait_until(lambda: repo.get_session(fresh.id).relay_protocol_version == 4)
            assert len(spawned) == 1
            assert not manager.is_turn_in_flight(fresh.id)
            assert all(json.loads(frame)["type"] in {"ticket_push", "copilot_prepare"} for frame in handle._stdin_buf)
            with engine.connect() as conn:
                assert (
                    conn.execute(
                        sa.text("SELECT count(*) FROM llm_calls WHERE session_id = :id"), {"id": fresh.id}
                    ).scalar_one()
                    == 0
                )
            monkeypatch.setattr(manager_mod, "_PREWARM_IDLE_SECONDS", 0)
            await manager._expire_prepared_conversation(manager._live[fresh.id])
            assert fresh.id not in manager._live
            assert handle.killed
            stored = repo.get_session(fresh.id)
            assert stored.sandbox_id is None and stored.runner_pid is None
            assert stored.message_count == 0

            with engine.begin() as conn:
                conn.execute(sa.text("UPDATE agents SET model = 'claude-haiku-5-5' WHERE id = 'route-agent'"))
            routed = chat_session_repo().create_session(
                user_email="route@example.test", surface=Surface.WEB, agent_id="route-agent", origin="session"
            )
            manager._config = dataclasses.replace(manager.config, on_detach="kill")
            assert not await manager.prepare_session(routed.id, "other@example.test")
            assert await manager.prepare_session(routed.id, routed.user_email)
            assert not await manager.prepare_session(routed.id, routed.user_email)
            assert await _wait_until(lambda: len(handles) == 1)
            assert routed.id not in manager._prewarm_fast_ids
            assert await _wait_until(lambda: routed.id not in manager._live and handles["routed-sbx-2"].killed)
            assert repo.list_messages(routed.id) == []
        finally:
            release.set()
            await manager.shutdown()

    asyncio.run(run())


@pytest.fixture
def fixed_app_with_one_pg_connection(fixed_app, monkeypatch):
    with ExitStack() as stack:
        config = stack.enter_context(monkeypatch.context())
        config.setenv("AGNES_PG_POOL_SIZE", "1")
        config.setenv("AGNES_PG_MAX_OVERFLOW", "0")
        config.setenv("AGNES_PG_POOL_TIMEOUT_S", "1")
        db_pg.dispose()
        stack.callback(db_pg.dispose)
        yield fixed_app, stack.close


def test_active_fixed_copilot_keeps_its_model_authority_past_ticket_expiry(
    fixed_app_with_one_pg_connection, monkeypatch, tmp_path
):
    import time
    from unittest.mock import Mock

    from app.auth.jwt import create_access_token
    from app.chat import manager as manager_mod
    from app.chat import routing, runner
    from app.chat.config import ChatConfig
    from app.chat.persistence import ChatRepository
    from app.chat.relay import Relay
    from src.repositories import ticket_pg
    from tests.chat_fakes import FakeProvider
    from tests.test_chat_manager import _make_workdir_mgr

    (app, session, _, _), restore_pg_pool = fixed_app_with_one_pg_connection
    elapsed = timedelta()

    wall_clock = SimpleNamespace(now=lambda tz: datetime.now(tz) + elapsed)
    clock = Mock(wraps=time)
    clock.monotonic.side_effect = lambda: time.monotonic() + elapsed.total_seconds()
    monkeypatch.setattr(manager_mod, "time", clock)
    monkeypatch.setattr(ticket_pg, "datetime", wall_clock)
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")

    async def run():
        nonlocal elapsed
        _, live = await _ready(session, version=4, expected=4)
        repo = ChatRepository(None)
        manager = ChatManager(
            provider=FakeProvider(),
            workdir_mgr=_make_workdir_mgr(tmp_path, repo),
            repo=repo,
            config=ChatConfig(enabled=True, provider="docker", harness="copilot"),
        )
        manager._live[session.id] = live
        live.turn_in_flight = True
        live.turn_id = "route-turn"
        frames = []
        relay = Relay("http://test")
        monkeypatch.setattr(runner, "_relay", relay)
        queue = asyncio.Queue()

        renewal_writing = asyncio.Event()
        release_write = asyncio.Event()

        async def drain():
            if len(frames) > 1:
                renewal_writing.set()
                await release_write.wait()
            await runner._dispatch_frame(frames[-1], queue)

        live.handle.stdin.drain = drain
        live.handle.stdin.write = lambda data: frames.append(json.loads(data))
        await manager._claim_routing_lease(session.id)
        await manager._push_ticket_frame(live)
        original = frames[-1]
        elapsed = timedelta(minutes=59)
        async with live._stdin_lock:
            await manager._renew_routing_leases()
            other = repo.create_session(user_email=session.user_email, surface=Surface.WEB)
            now = datetime.now(UTC)
            other_live = LiveSession(other.id, other.user_email, SessionState.ACTIVE, None, now, now)
            other_live.owner_generation = chat_turns_repo().acquire_owner(other.id, "route-gateway", 1)
            manager._live[other.id] = other_live
            await manager._claim_routing_lease(other.id)
            other_expiry = chat_turns_repo().get_owner(other.id)["lease_expires_at"]
            await manager._renew_routing_leases()
            assert chat_turns_repo().get_owner(other.id)["lease_expires_at"] > other_expiry
        await asyncio.wait_for(renewal_writing.wait(), timeout=3)
        try:
            token = create_access_token("route-owner", session.user_email)
            with monkeypatch.context() as pin_state:
                pin_state.setattr(app.state, "chat_repo", repo, raising=False)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                    pinned = await client.put(
                        f"/api/chat/sessions/{session.id}/pin",
                        json={"pinned": True},
                        headers={"Authorization": f"Bearer {token}"},
                    )
            assert pinned.status_code == 200, pinned.text
            assert pinned.json()["pinned"]
        finally:
            release_write.set()
        await asyncio.gather(*live.tasks)
        elapsed = timedelta(minutes=61)
        current = frames[-1]
        restore_pg_pool()
        body = _body()
        body["messages"][0]["content"] = body["messages"][0]["content"][1:]

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"model": "claude-haiku-5-5"}))
        ) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                relay._client = client
                expired = await client.post(
                    "/api/broker/anthropic/v1/messages",
                    json=body,
                    headers={"authorization": "Bearer " + original["model"]},
                )
                assert expired.status_code == 401
                assert expired.json()["detail"] == "invalid_or_expired_ticket"
                renewed = await relay._forward(
                    "/anthropic/v1/messages", json.dumps(body).encode(), {"content-type": "application/json"}
                )
                assert renewed.status_code == 200, renewed.text
                assert renewed.json()["model"] == "claude-haiku-5-5"

        for scope in ("main", "mcp", "data_apps", "foundation_mcp"):
            assert ticket_repo().resolve(original[scope]) is None
            assert ticket_repo().resolve(current[scope])["scope"] == scope

        assert chat_turns_repo().begin_quiesce(
            session.id, "route-gateway", live.owner_generation, live.handle.sandbox_id
        )
        elapsed = timedelta(minutes=118)
        await manager._renew_routing_leases()
        await asyncio.gather(*live.tasks)
        assert frames[-1] == current

    asyncio.run(run())


def test_fixed_ticket_rotation_and_cold_reconstruction_keep_the_confirmed_role(
    fixed_app_with_one_pg_connection, monkeypatch
):
    from app.chat import manager as manager_mod
    from app.chat import routing
    from app.chat.copilot_policy import FAST_CONVERSATION_SCOPE

    (_, session, _, _), _ = fixed_app_with_one_pg_connection
    frames = []
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")
    monkeypatch.setattr(
        manager_mod,
        "copilot_runner_policy",
        lambda *args, **kwargs: {
            "model": "claude-opus-5-5",
            "reasoning_effort": "high",
            "copilot_routing": {"max_changes": 8},
            "copilot_context": "same-context",
        },
    )

    async def drain():
        return None

    async def run():
        manager = ChatManager.__new__(ChatManager)
        manager._repo = chat_session_repo()
        manager._provider = SimpleNamespace(provides_own_credentials=False)
        manager._config = SimpleNamespace(provider="docker", harness="copilot")
        manager._known_protocol_sessions = set()
        manager._copilot_contracts = {session.id: ("route-sandbox", 42, 4)}
        initial_handle = SimpleNamespace(
            sandbox_id="route-sandbox", pid=42, stdin=SimpleNamespace(write=frames.append, drain=drain)
        )
        initial = LiveSession(
            session.id,
            session.user_email,
            SessionState.ACTIVE,
            initial_handle,
            datetime.now(UTC),
            datetime.now(UTC),
            agent_id="route-agent",
            expected_runner_protocol=4,
            copilot_preparation_allowed=True,
        )
        initial.owner_generation = 1
        assert manager._repo.compare_and_set_runner_ref(
            session.id,
            sandbox_id=None,
            runner_pid=None,
            expected_sandbox_id="route-sandbox",
            expected_runner_pid=42,
            owner_gateway="route-gateway",
            owner_generation=1,
        )
        assert manager._repo.compare_and_set_runner_ref(
            session.id,
            sandbox_id="route-sandbox",
            runner_pid=42,
            expected_sandbox_id=None,
            expected_runner_pid=None,
            owner_gateway="route-gateway",
            owner_generation=1,
            new_protocol_version=0,
        )
        stale = LiveSession(
            session.id, session.user_email, SessionState.ACTIVE, initial_handle, datetime.now(UTC), datetime.now(UTC)
        )
        stale.owner_generation = 1
        async with stale._stdin_lock:
            stale_push = asyncio.create_task(manager._push_ticket_frame(stale))
            await asyncio.sleep(0)
            await manager._install_runner(stale, SimpleNamespace(**vars(initial_handle)))
            replacement_ticket = ticket_repo().mint(session.id, "main")
        with pytest.raises(manager_mod.SessionRuntimeUnavailable):
            await stale_push
        assert frames == []
        assert ticket_repo().resolve(replacement_ticket)["scope"] == "main"

        await manager._push_ticket_frame(initial)
        assert not initial.fixed_credentials_ready.is_set()
        assert json.loads(frames[0])["main"] == json.loads(frames[0])["mcp"] == ""
        await manager._confirm_runner_ready(
            initial,
            initial_handle,
            initial.runner_generation,
            {"type": "runner_ready", "harness": "copilot", "relay_protocol_version": 4},
        )
        assert initial.fixed_credentials_ready.is_set()
        decoded = [json.loads(frame) for frame in frames]
        assert [frame["type"] for frame in decoded] == ["ticket_push", "ticket_push", "copilot_prepare"]
        assert ticket_repo().resolve(decoded[1]["main"])["scope"] == "main"
        assert ticket_repo().resolve(decoded[1]["mcp"])["scope"] == "mcp"
        assert ticket_repo().resolve(decoded[1]["foundation_mcp"])["scope"] == "foundation_mcp"
        assert decoded[2]["copilot_fast_conversation"] is True
        frames.clear()
        for _ in range(2):
            handle = SimpleNamespace(
                sandbox_id="route-sandbox", pid=42, stdin=SimpleNamespace(write=frames.append, drain=drain)
            )
            live = LiveSession(
                session.id,
                session.user_email,
                SessionState.ACTIVE,
                handle,
                datetime.now(UTC),
                datetime.now(UTC),
                agent_id="route-agent",
            )
            live.owner_generation = 1
            ticket_repo().revoke_session(session.id)
            await manager._push_ticket_frame(live)
            assert live.fixed_credentials_ready.is_set()
            frame = json.loads(frames[-1])
            assert ticket_repo().resolve(frame["main"])["scope"] == "main"
            assert ticket_repo().resolve(frame["model"])["scope"] == FAST_CONVERSATION_SCOPE
            assert await manager._copilot_live_policy(live) == {
                "model": "claude-haiku-5-5",
                "reasoning_effort": "low",
                "copilot_fast_conversation": True,
                "copilot_context": "same-context",
                "copilot_background_runs": True,
            }
            assert manager._is_current_protocol(chat_session_repo().get_session(session.id))
        assert len(frames) == 2
        assert json.loads(frames[0])["model"] != json.loads(frames[1])["model"]

    asyncio.run(run())


@pytest.mark.parametrize(
    "proof,verified,replacement",
    [(4, False, False), (4, None, False), (4, True, False), (4, True, True), (0, False, False)],
)
def test_fixed_retirement_requires_verified_termination_and_exact_current_refs(
    fixed_app, monkeypatch, proof, verified, replacement
):
    from app.chat import routing

    _, session, _, engine = fixed_app
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")

    async def run():
        await _ready(session, version=4 if proof == 4 else 2, expected=4)
        manager = ChatManager.__new__(ChatManager)
        manager._repo = chat_session_repo()
        manager._provider = SimpleNamespace(provides_own_credentials=False)
        retired = []

        async def terminate(sandbox_id):
            retired.append(sandbox_id)
            return verified

        monkeypatch.setattr(manager, "_terminate_within_deadline", terminate)
        current = chat_session_repo().get_session(session.id)
        if replacement:
            with engine.begin() as conn:
                conn.execute(
                    sa.text(
                        "UPDATE chat_sessions SET sandbox_id = 'replacement', runner_pid = 43, relay_protocol_version = 2 WHERE id = :id"
                    ),
                    {"id": session.id},
                )
        assert await manager._retire_fixed_refs(current) is (verified is True and not replacement)
        after = chat_session_repo().get_session(session.id)
        expected = (
            ("replacement", 2) if replacement else ((None, None) if verified is True else ("route-sandbox", proof))
        )
        assert (after.sandbox_id, after.relay_protocol_version) == expected
        assert retired == ([] if replacement else ["route-sandbox"])
        owner = chat_turns_repo().get_owner(session.id)
        assert (owner["quiesce_generation"], owner["quiesce_sandbox_id"]) == (
            (1, "route-sandbox") if not replacement and verified is not True else (None, None)
        )

    asyncio.run(run())


def test_pending_fast_contract_publication_is_atomic_owned_and_not_a_downgrade(routing_app):
    _, _, _, engine = routing_app
    session = chat_session_repo().create_session(
        user_email="route@example.test", surface=Surface.WEB, agent_id="route-agent"
    )
    repo = chat_session_repo()
    args = {
        "sandbox_id": "pending-box",
        "runner_pid": 1,
        "expected_sandbox_id": None,
        "expected_runner_pid": None,
        "new_protocol_version": 0,
    }
    assert not repo.compare_and_set_runner_ref(session.id, **args)
    generation = chat_turns_repo().acquire_owner(session.id, "route-gateway", 60)
    assert not repo.compare_and_set_runner_ref(
        session.id, owner_gateway="route-gateway", owner_generation=generation + 1, **args
    )
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_owner SET quiesce_generation = generation WHERE chat_id = :id"), {"id": session.id}
        )
    assert not repo.compare_and_set_runner_ref(
        session.id, owner_gateway="route-gateway", owner_generation=generation, **args
    )
    assert repo.get_session(session.id).sandbox_id is None
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_owner SET quiesce_generation = NULL WHERE chat_id = :id"), {"id": session.id})
    assert repo.compare_and_set_runner_ref(
        session.id, owner_gateway="route-gateway", owner_generation=generation, **args
    )
    row = repo.get_session(session.id)
    assert (row.sandbox_id, row.runner_pid, row.relay_protocol_version) == ("pending-box", 1, 0)
    pending = dict(args, expected_sandbox_id="pending-box", expected_runner_pid=1, expected_protocol_version=0)
    assert repo.compare_and_set_runner_ref(
        session.id, owner_gateway="route-gateway", owner_generation=generation, **pending
    )
    assert repo.confirm_runner_protocol(
        session.id,
        sandbox_id="pending-box",
        runner_pid=1,
        version=4,
        owner_gateway="route-gateway",
        owner_generation=generation,
        require_not_quiescing=True,
    )
    assert not repo.compare_and_set_runner_ref(
        session.id, owner_gateway="route-gateway", owner_generation=generation, **pending
    )
    assert not repo.compare_and_set_runner_ref(
        session.id,
        owner_gateway="route-gateway",
        owner_generation=generation,
        **dict(pending, expected_protocol_version=4),
    )
    assert repo.get_session(session.id).relay_protocol_version == 4


@pytest.mark.parametrize("case", ["idle_crash", "unconfirmed_crash", "replaced_crash", "spawn_failed", "foreign_kill"])
def test_fixed_executor_crash_recovery_and_remote_stop_preserve_ownership(fixed_app, monkeypatch, tmp_path, case):
    from app.chat import inbound, routing
    from app.chat.persistence import ChatRepository
    from tests.chat_fakes import FakeHandle, FakeProvider
    from tests.test_chat_durable_turns import _manager

    _, session, _, engine = fixed_app
    reference = "agnes-chatsbx-route"
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway" if case != "foreign_kill" else "observer")
    monkeypatch.setattr(routing, "owner_of", lambda chat_id: "route-gateway")

    async def run():
        await _ready(session, version=4, expected=4)
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_sessions SET sandbox_id=:ref, agent_thread=NULL WHERE id=:id"),
                {"ref": reference, "id": session.id},
            )
        assert chat_turns_repo().record_done(
            session.id,
            "route-turn",
            "route-gateway",
            1,
            evidence="verified",
            evidence_source="done",
            failure_reason="no_answer",
        )
        assert chat_turns_repo().open_turn_sandboxes(session.id, 1) == []
        manager = _manager(tmp_path, FakeProvider(), ChatRepository(None))
        manager._config = dataclasses.replace(manager.config, harness="copilot")
        calls = []
        old_ticket = ticket_repo().mint(session.id, "main")

        async def release_old(row, *, verify):
            calls.append(("retire", row.sandbox_id))
            return case != "unconfirmed_crash"

        monkeypatch.setattr(manager, "_release_foreign_docker_sandbox", release_old)
        if case == "foreign_kill":

            async def forward(chat_id, kind, **kwargs):
                calls.append((kind, chat_id))

            monkeypatch.setattr(inbound, "publish_control", forward)
            await manager.kill(session.id, reason="admin")
            assert calls == [("kill", session.id)]
            assert chat_session_repo().get_session(session.id).sandbox_id == reference
            assert chat_session_repo().get_session(session.id).archived
            assert ticket_repo().resolve(old_ticket) is None
            return

        old = FakeHandle()
        old.sandbox_id, old.pid, old.killed = reference, 42, True
        if case == "replaced_crash":

            async def replaced_wait():
                with engine.begin() as conn:
                    conn.execute(
                        sa.text("UPDATE chat_sessions SET sandbox_id='replacement' WHERE id=:id"), {"id": session.id}
                    )
                return 137

            old.wait = replaced_wait
        replacement = FakeHandle()
        replacement.sandbox_id = "replacement"

        async def clean_wait():
            return 0

        replacement.wait = clean_wait
        live = LiveSession(
            session.id, session.user_email, SessionState.ACTIVE, old, datetime.now(UTC), datetime.now(UTC)
        )
        live.owner_generation = 1
        manager._live[session.id] = live

        async def spawn(row, directory):
            assert (row.sandbox_id, row.runner_pid, row.relay_protocol_version) == (None, None, None)
            calls.append(("spawn", row.id))
            if case == "spawn_failed":
                raise RuntimeError("Replacement startup failed")
            return replacement

        async def install(current, handle, **kwargs):
            current.handle = handle
            assert chat_session_repo().compare_and_set_runner_ref(
                session.id,
                sandbox_id=handle.sandbox_id,
                runner_pid=handle.pid,
                expected_sandbox_id=None,
                expected_runner_pid=None,
                owner_gateway="route-gateway",
                owner_generation=1,
                new_protocol_version=0,
            )

        async def no_op(*args, **kwargs):
            return None

        monkeypatch.setattr(manager, "_spawn_runner", spawn)
        monkeypatch.setattr(manager, "_install_runner", install)
        monkeypatch.setattr(manager, "_push_ticket_frame", no_op)
        monkeypatch.setattr(manager, "_redeliver_pending_question", no_op)
        try:
            if case == "spawn_failed":
                with pytest.raises(RuntimeError, match="Replacement startup failed"):
                    await manager._wait_for_exit_and_respawn(live, tmp_path)
            else:
                await manager._wait_for_exit_and_respawn(live, tmp_path)
            row = chat_session_repo().get_session(session.id)
            if case == "idle_crash":
                assert calls == [("retire", reference), ("spawn", session.id)]
                assert live.state == SessionState.ACTIVE
                assert row.sandbox_id == "replacement"
            elif case == "unconfirmed_crash":
                assert calls == [("retire", reference)]
                assert live.state == SessionState.DEAD
                assert row.sandbox_id == reference
            elif case == "spawn_failed":
                assert calls == [("retire", reference), ("spawn", session.id)]
                assert live.state == SessionState.DEAD
                assert row.sandbox_id is None
            else:
                assert calls == []
                assert row.sandbox_id == "replacement"
                assert ticket_repo().resolve(old_ticket) is not None
                return
            assert ticket_repo().resolve(old_ticket) is None
        finally:
            for task in live.tasks:
                task.cancel()
            await asyncio.gather(*live.tasks, return_exceptions=True)

    asyncio.run(run())


@pytest.mark.parametrize("own_credentials", [False, True])
def test_legacy_pg_unknown_refs_keep_the_default_off_retirement_contract(routing_app, own_credentials):
    _, session, _, _ = routing_app
    removed = []

    async def destroy(*, sandbox_id):
        removed.append(sandbox_id)

    async def run():
        manager = ChatManager.__new__(ChatManager)
        manager._repo = chat_session_repo()
        manager._provider = SimpleNamespace(provides_own_credentials=own_credentials, destroy=destroy)
        manager._config = SimpleNamespace(harness="claude-code")
        current = manager._repo.get_session(session.id)
        assert current.relay_protocol_version is None
        await manager._destroy_old_sandbox(current)
        assert removed == ["route-sandbox"]
        manager._repo.clear_sandbox_ref(session.id)
        assert manager._repo.get_session(session.id).sandbox_id is None

    asyncio.run(run())


def test_pending_fast_restart_and_harness_change_cannot_authorize_or_forget_the_role(fixed_app, monkeypatch):
    from app.chat import routing
    from app.chat.copilot_policy import FAST_CONVERSATION_SCOPE
    from app.chat.manager import SessionRuntimeUnavailable

    app, session, settings, _ = fixed_app
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")

    async def run():
        await _ready(session, version=2, expected=4)
        assert chat_session_repo().get_session(session.id).relay_protocol_version == 0
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            for scope in ("main", "llm", FAST_CONVERSATION_SCOPE):
                token = ticket_repo().mint(session.id, scope)
                response = await client.post(
                    "/api/broker/anthropic/v1/messages", json=_body(), headers={"authorization": "Bearer " + token}
                )
                assert response.status_code == 403
                assert response.json()["detail"]["code"] == "copilot_model_contract_pending"
        manager = ChatManager.__new__(ChatManager)
        manager._repo = chat_session_repo()
        manager._provider = SimpleNamespace(provides_own_credentials=True)
        manager._config = SimpleNamespace(harness="claude-code")
        _select_harness(settings, "claude-code")
        current = manager._repo.get_session(session.id)
        assert manager._is_current_protocol(current) is False

        async def not_terminated(sandbox_id):
            return None

        monkeypatch.setattr(manager, "_terminate_within_deadline", not_terminated)
        with pytest.raises(SessionRuntimeUnavailable):
            await manager._destroy_old_sandbox(current)
        after = manager._repo.get_session(session.id)
        assert (after.sandbox_id, after.runner_pid, after.relay_protocol_version) == ("route-sandbox", 42, 0)

    asyncio.run(run())


@pytest.mark.parametrize("published", [False, True])
def test_failed_fast_candidate_cleanup_never_targets_a_replacement_with_reused_refs(fixed_app, published):
    _, session, _, _ = fixed_app
    disposed = []

    async def dispose(*, grace_sec):
        disposed.append(("candidate-container", grace_sec))

    async def forbidden(*args, **kwargs):
        raise AssertionError("A replacement must never be destroyed or verified by its reused name")

    async def run():
        await _ready(session, version=4, expected=4)
        replacement_ticket = ticket_repo().mint(session.id, "main")
        candidate = SimpleNamespace(
            sandbox_id="route-sandbox",
            pid=42,
            container_id="candidate-container",
            dispose_unseated=dispose,
            kill=forbidden,
        )
        replacement = SimpleNamespace(sandbox_id="route-sandbox", pid=42, container_id="replacement-container")
        manager = ChatManager.__new__(ChatManager)
        manager._repo = chat_session_repo()
        manager._provider = SimpleNamespace(destroy=forbidden, verify_terminated=forbidden)
        live = LiveSession(
            session.id, session.user_email, SessionState.ACTIVE, candidate, datetime.now(UTC), datetime.now(UTC)
        )
        live.owner_generation = 1
        manager._live = {session.id: SimpleNamespace(handle=replacement)}
        await manager._cleanup_fast_candidate(live, candidate, ref_published=published)
        assert disposed == [("candidate-container", 1.0)]
        assert ticket_repo().resolve(replacement_ticket)["scope"] == "main"
        assert manager._repo.get_session(session.id).relay_protocol_version == 4
        assert manager._live[session.id].handle is replacement

    asyncio.run(run())


@pytest.mark.parametrize("expired", [False, True])
def test_fixed_retirement_holds_owner_and_exact_refs_through_physical_teardown(fixed_app, monkeypatch, expired):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from app.chat import routing
    from tests._wait import wait_until

    _, session, _, engine = fixed_app
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")
    entered = asyncio.Event()
    release = asyncio.Event()
    attempting = threading.Event()
    backend = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO chat_owner"):
            backend.append(conn.connection.driver_connection.info.backend_pid)
            attempting.set()

    def blocked():
        if not backend:
            return False
        with engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), {"pid": backend[0]}
            ).scalar_one()

    async def run():
        await _ready(session, version=4, expected=4)
        if expired:
            with engine.begin() as conn:
                conn.execute(
                    sa.text("UPDATE chat_owner SET lease_expires_at = now() - interval '1 second' WHERE chat_id = :id"),
                    {"id": session.id},
                )
        manager = ChatManager.__new__(ChatManager)
        manager._repo = chat_session_repo()
        manager._provider = SimpleNamespace(provides_own_credentials=False)

        async def terminate(sandbox_id):
            entered.set()
            await release.wait()
            return True

        monkeypatch.setattr(manager, "_terminate_within_deadline", terminate)
        retirement = asyncio.create_task(manager._retire_fixed_refs(manager._repo.get_session(session.id)))
        await asyncio.wait_for(entered.wait(), timeout=3)
        owner_engine = chat_turns_repo()._engine
        sa.event.listen(owner_engine, "before_cursor_execute", observe)
        gateway = "next-gateway" if expired else "route-gateway"
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                successor = pool.submit(chat_turns_repo().acquire_owner, session.id, gateway, 60)
                try:
                    assert await asyncio.to_thread(attempting.wait, 2)
                    assert await asyncio.to_thread(wait_until, blocked, timeout=2)
                    assert not successor.done()
                finally:
                    release.set()
                    retired = await retirement
                assert retired is True
                assert successor.result(timeout=3) == 2
        finally:
            release.set()
            await retirement
            sa.event.remove(owner_engine, "before_cursor_execute", observe)
        after = manager._repo.get_session(session.id)
        assert (after.sandbox_id, after.runner_pid, after.relay_protocol_version) == (None, None, None)
        assert chat_turns_repo().get_owner(session.id)["generation"] == 2
        token = ticket_repo().mint(session.id, "main")
        assert ticket_repo().resolve(token)["scope"] == "main"

    asyncio.run(run())


@pytest.mark.parametrize("proof,verified", [(0, None), (4, False), (4, True)])
def test_cold_topic_renewal_requires_verified_retirement_and_keeps_history(fixed_app, monkeypatch, proof, verified):
    from collections import OrderedDict

    from app.chat import routing
    from app.chat.persistence import ChatRepository

    _, session, settings, _ = fixed_app
    settings["features"].update(agent_conversations_enabled=True, agent_topics_enabled=True)
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")
    attempted = []

    async def run():
        await _ready(session, version=4 if proof == 4 else 2, expected=4)
        manager = ChatManager.__new__(ChatManager)
        manager._repo = ChatRepository(None)
        manager._live = {}
        manager._session_locks = OrderedDict()
        manager._config = SimpleNamespace(max_session_tokens=1, max_session_seconds=1)

        async def destroy(*, sandbox_id):
            attempted.append(sandbox_id)

        async def verify(*, sandbox_id):
            return verified

        manager._provider = SimpleNamespace(provides_own_credentials=False, destroy=destroy, verify_terminated=verify)
        message = manager._repo.append_message(
            session_id=session.id, role="assistant", content="Keep this Topic history"
        )
        assert await manager.renew_conversation_segment(session.id) is (verified is True)
        after = manager._repo.get_session(session.id)
        expected = (None, None) if verified is True else ("route-sandbox", proof)
        assert (after.sandbox_id, after.relay_protocol_version) == expected
        assert (after.thread_segment_started_at is not None) is (verified is True)
        assert [(row.id, row.content) for row in manager._repo.list_messages(session.id)] == [
            (message.id, "Keep this Topic history")
        ]
        assert after.id == session.id
        assert attempted == ["route-sandbox"]

    asyncio.run(run())


@pytest.mark.parametrize("owner_state", ["missing", "renewed"])
def test_fixed_retirement_refuses_missing_or_newly_renewed_owner_before_destructive_actions(
    fixed_app, monkeypatch, owner_state
):
    from app.chat import routing

    _, session, _, engine = fixed_app
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")

    async def run():
        await _ready(session, version=4, expected=4)
        current = chat_session_repo().get_session(session.id)
        turns = chat_turns_repo()
        if owner_state == "missing":
            with engine.begin() as conn:
                conn.execute(sa.text("DELETE FROM chat_owner WHERE chat_id = :id"), {"id": session.id})
        else:
            with engine.begin() as conn:
                conn.execute(
                    sa.text("UPDATE chat_owner SET lease_expires_at = now() - interval '1 second' WHERE chat_id = :id"),
                    {"id": session.id},
                )
            original = turns.get_owner

            def renewed(chat_id):
                old = original(chat_id)
                assert old["lease_live"] is False
                assert turns.renew_owner(chat_id, "route-gateway", 1, 60)
                return old

            monkeypatch.setattr(turns, "get_owner", renewed)
            monkeypatch.setattr("app.chat.manager.chat_turns_repo", lambda: turns)
        manager = ChatManager.__new__(ChatManager)
        manager._repo = chat_session_repo()
        manager._provider = SimpleNamespace(provides_own_credentials=False)

        async def forbidden(sandbox_id):
            raise AssertionError("Retirement without the held owner condition must not reach physical teardown")

        monkeypatch.setattr(manager, "_terminate_within_deadline", forbidden)
        token = ticket_repo().mint(session.id, "main")
        assert await manager._retire_fixed_refs(current) is False
        assert ticket_repo().resolve(token)["scope"] == "main"
        assert manager._repo.get_session(session.id).relay_protocol_version == 4

    asyncio.run(run())


def test_verified_foreign_native_retirement_keeps_the_topic_for_the_next_runtime(fixed_app, monkeypatch):
    from app.chat import routing
    from app.chat.persistence import ChatRepository
    from app.chat.sandbox_runner_client import SandboxRunnerClient

    _, session, _, engine = fixed_app
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")
    calls = []
    container_id = "a" * 64

    async def remove(self, name, *args, **kwargs):
        calls.append(("native-remove", name, kwargs.get("expected_container_id")))

    async def status(self, name):
        calls.append(("native-verify", name))
        return {"container": "running", "container_id": container_id} if len(calls) == 1 else {"container": "absent"}

    async def forbidden(*args, **kwargs):
        raise AssertionError("The new runtime must not destroy the previous native runtime by name")

    monkeypatch.setattr(SandboxRunnerClient, "rm", remove)
    monkeypatch.setattr(SandboxRunnerClient, "status", status)

    async def run():
        await _ready(session, version=4, expected=4)
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_sessions SET sandbox_id = 'agnes-chatsbx-previous' WHERE id = :id"),
                {"id": session.id},
            )
        manager = ChatManager.__new__(ChatManager)
        manager._repo = ChatRepository(None)
        manager._provider = SimpleNamespace(provides_own_credentials=True, destroy=forbidden)
        manager._config = SimpleNamespace(harness="claude-code")
        message = manager._repo.append_message(
            session_id=session.id, role="assistant", content="Same Topic after runtime switch"
        )
        current = manager._repo.get_session(session.id)
        assert manager._is_current_protocol(current) is False
        assert await manager._handoff_from_foreign_runtime(current, previous="docker") is True
        after = manager._repo.get_session(session.id)
        assert (after.id, after.sandbox_id, after.relay_protocol_version) == (session.id, None, None)
        assert [(row.id, row.content) for row in manager._repo.list_messages(session.id)] == [
            (message.id, "Same Topic after runtime switch")
        ]
        assert calls == [
            ("native-verify", "agnes-chatsbx-previous"),
            ("native-remove", "agnes-chatsbx-previous", container_id),
            ("native-verify", "agnes-chatsbx-previous"),
        ]

    asyncio.run(run())


@pytest.mark.parametrize("interruption", ["timeout", "cancel"])
def test_fixed_retirement_intent_survives_a_remote_delete_after_local_interruption(
    fixed_app, monkeypatch, interruption
):
    from app.chat import agent_run_cancel, routing
    from app.chat.copilot_policy import FAST_CONVERSATION_SCOPE
    from app.chat.durable_turns import REASON_OWNER_LOST, DurableTurns
    from app.chat.manager import SessionRuntimeUnavailable
    from app.chat.sandbox_runner_client import SandboxRunnerClient

    app, session, _, engine = fixed_app
    sandbox = "agnes-chatsbx-delayed-delete"
    old_container = "a" * 64
    new_container = "b" * 64
    remote = {"container": "running", "container_id": old_container}
    requests = []
    intents_at_rpc = []
    deletes = []
    remote_tasks = []
    started = asyncio.Event()
    release = asyncio.Event()
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")
    monkeypatch.setattr(agent_run_cancel, "teardown_deadline_seconds", lambda: 0.05 if interruption == "timeout" else 3)

    async def request(self, method, path, **kwargs):
        requests.append((method, path, kwargs.get("json")))
        if method == "GET":
            assert path == f"/sandboxes/{sandbox}/status"
            return dict(remote)
        address = path.split("/")[2]
        owner = await asyncio.to_thread(chat_turns_repo().get_owner, session.id)
        intents_at_rpc.append((owner["quiesce_generation"], owner["quiesce_sandbox_id"]))
        first = not remote_tasks

        async def complete_delete():
            if first:
                await release.wait()
            matched = address == sandbox or remote.get("container_id") == address
            deletes.append((address, matched))
            if matched:
                remote.clear()
                remote["container"] = "absent"
            return {}

        task = asyncio.create_task(complete_delete())
        remote_tasks.append(task)
        started.set()
        return await asyncio.shield(task)

    async def forbidden(*args, **kwargs):
        raise AssertionError("Fixed native retirement must use the captured immutable sidecar identity")

    monkeypatch.setattr(SandboxRunnerClient, "_request", request)

    async def run():
        await _ready(session, version=4, expected=4)
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_sessions SET sandbox_id = :sandbox WHERE id = :id"),
                {"id": session.id, "sandbox": sandbox},
            )
            conn.execute(
                sa.text("UPDATE chat_turns SET sandbox_id = :sandbox WHERE chat_id = :id"),
                {"id": session.id, "sandbox": sandbox},
            )
        manager = ChatManager.__new__(ChatManager)
        manager._repo = chat_session_repo()
        manager._live = {}
        manager._provider = SimpleNamespace(
            provides_own_credentials=False, destroy=forbidden, verify_terminated=forbidden
        )
        manager._config = SimpleNamespace(provider="docker", harness="copilot")
        current = manager._repo.get_session(session.id)
        retiring = asyncio.create_task(manager._retire_fixed_refs(current))
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            if interruption == "cancel":
                retiring.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await retiring
            else:
                assert await retiring is False
            assert intents_at_rpc == [(1, sandbox)]
            assert not remote_tasks[0].done()
            assert requests[:2] == [
                ("GET", f"/sandboxes/{sandbox}/status", None),
                (
                    "POST",
                    f"/sandboxes/{old_container}/rm",
                    {"grace_sec": 0.0, "expected_container_id": old_container, "expected_sandbox_name": sandbox},
                ),
            ]
            after = manager._repo.get_session(session.id)
            assert (after.sandbox_id, after.runner_pid, after.relay_protocol_version) == (sandbox, 42, 4)
            owner = chat_turns_repo().get_owner(session.id)
            assert (owner["quiesce_generation"], owner["quiesce_sandbox_id"]) == (1, sandbox)
            assert not manager._repo.confirm_runner_protocol(
                session.id,
                sandbox_id=sandbox,
                runner_pid=42,
                version=4,
                owner_gateway="route-gateway",
                owner_generation=1,
                require_not_quiescing=True,
            )
            assert manager._is_current_protocol(after) is False
            handle = SimpleNamespace(sandbox_id=sandbox, pid=42)
            live = LiveSession(
                session.id,
                session.user_email,
                SessionState.ACTIVE,
                handle,
                datetime.now(UTC),
                datetime.now(UTC),
                agent_id="route-agent",
                expected_runner_protocol=4,
            )
            live.owner_generation = 1
            with pytest.raises(SessionRuntimeUnavailable):
                await manager._copilot_live_policy(live)
            provider_calls = []

            async def provider(request):
                provider_calls.append(request.content)
                return httpx.Response(200, json={})

            token = ticket_repo().mint(session.id, FAST_CONVERSATION_SCOPE)
            body = _body()
            body["messages"][0]["content"] = body["messages"][0]["content"][1:]
            async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
                monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                    response = await client.post(
                        "/api/broker/anthropic/v1/messages", json=body, headers={"authorization": "Bearer " + token}
                    )
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "copilot_routing_capability_required"
            assert provider_calls == []
            assert chat_turns_repo().acquire_owner(session.id, "route-gateway", 60) == 2
            owner = chat_turns_repo().get_owner(session.id)
            assert (owner["generation"], owner["quiesce_generation"], owner["quiesce_sandbox_id"]) == (2, 1, sandbox)
            assert await DurableTurns(manager).quiesce_and_recover(session.id, 2, sandbox, 1, REASON_OWNER_LOST)
            recovered_turn = chat_turns_repo().get_turn(session.id, "route-turn")
            assert (recovered_turn["exec_state"], recovered_turn["outcome"], recovered_turn["evidence"]) == (
                "quiesced",
                "interrupted",
                "verified",
            )
            assert intents_at_rpc == [(1, sandbox), (2, sandbox)]
            cleared = manager._repo.get_session(session.id)
            assert (cleared.sandbox_id, cleared.runner_pid, cleared.relay_protocol_version) == (None, None, None)
            owner = chat_turns_repo().get_owner(session.id)
            assert (owner["quiesce_generation"], owner["quiesce_sandbox_id"]) == (None, None)
            remote.update(container="running", container_id=new_container)
            assert manager._repo.compare_and_set_runner_ref(
                session.id,
                sandbox_id=sandbox,
                runner_pid=42,
                expected_sandbox_id=None,
                expected_runner_pid=None,
                owner_gateway="route-gateway",
                owner_generation=2,
                new_protocol_version=0,
            )
            assert manager._repo.confirm_runner_protocol(
                session.id,
                sandbox_id=sandbox,
                runner_pid=42,
                version=4,
                owner_gateway="route-gateway",
                owner_generation=2,
                require_not_quiescing=True,
            )
            release.set()
            await remote_tasks[0]
            assert remote == {"container": "running", "container_id": new_container}
            assert deletes == [(old_container, True), (old_container, False)]
            assert manager._repo.get_session(session.id).relay_protocol_version == 4
        finally:
            release.set()
            if not retiring.done():
                retiring.cancel()
            await asyncio.gather(retiring, *remote_tasks, return_exceptions=True)

    asyncio.run(run())


def test_selected_copilot_requires_rollout_and_honors_each_prerequisite(fixed_app, monkeypatch):
    from app.chat import agent_jobs, agent_run_cancel, copilot_background_runs, durable_turns, early_admission
    from app.chat.config import ChatConfig
    from app.chat.copilot_policy import copilot_enabled, selected_copilot
    from app.main import _chat_harness_ok
    from app.web import spa

    app, session, settings, _ = fixed_app
    settings["features"].clear()
    assert settings["features"] == {}
    config = ChatConfig(enabled=True, provider="docker", harness="copilot")
    assert not _chat_harness_ok(config)
    assert not copilot_enabled(config)
    assert durable_turns.enabled()
    assert not any(
        (
            early_admission.enabled(),
            agent_jobs.durable_runs_enabled(),
            agent_run_cancel.enabled(),
        )
    )
    assert not copilot_background_runs.enabled()
    settings["features"]["chat_durable_turns"] = False
    assert not durable_turns.enabled()
    settings["features"]["copilot_conversations"] = True
    assert not copilot_enabled(config)
    assert not _chat_harness_ok(config)
    assert not any(
        (
            durable_turns.enabled(),
            early_admission.enabled(),
            agent_jobs.durable_runs_enabled(),
            agent_run_cancel.enabled(),
        )
    )
    assert not copilot_background_runs.enabled()
    prerequisites = {
        "chat_durable_turns": durable_turns.enabled,
        "agent_job_durable_runs": agent_jobs.durable_runs_enabled,
        "agent_run_cancel": agent_run_cancel.enabled,
    }
    settings["features"].update({flag: True for flag in prerequisites})
    assert _chat_harness_ok(config)
    assert copilot_background_runs.enabled()
    for flag, enabled in prerequisites.items():
        settings["features"][flag] = False
        assert not enabled()
        assert not _chat_harness_ok(config)
        settings["features"][flag] = True
    route = spa.SpaRoute(path="/chat", title="Chat", spa=True, admin=False)
    monkeypatch.setattr("app.chat.config.foundation_mcp_enabled", lambda: True)
    from starlette.requests import Request

    request = Request(
        {
            "type": "http",
            "app": app,
            "method": "GET",
            "path": "/chat",
            "root_path": "",
            "query_string": b"",
            "headers": [],
            "server": ("testserver", 80),
            "scheme": "http",
        }
    )
    bootstrap = spa.build_bootstrap({"id": "route-owner"}, "csrf", route, [route], request=request)
    assert bootstrap["switches"]["copilot_conversation_prewarm"] is True
    assert bootstrap["switches"]["copilot_conversation_background_runs"] is True
    monkeypatch.setattr("app.chat.config.foundation_mcp_enabled", lambda: False)
    bootstrap = spa.build_bootstrap({"id": "route-owner"}, "csrf", route, [route], request=request)
    assert bootstrap["switches"]["copilot_conversation_prewarm"] is False
    assert bootstrap["switches"]["copilot_conversation_background_runs"] is True
    from app.api.mcp.foundation_tools import feature_hidden_tool_names
    from app.auth.jwt import create_access_token

    assert "agent_run_cancel" not in feature_hidden_tool_names()

    async def stop_selected_run():
        await _ready(session, version=4, expected=4)
        parent_ticket = ticket_repo().mint(session.id, "main")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            admitted = await client.post(
                "/api/broker/copilot-background",
                json={
                    "operation": "start",
                    "goal": "Inspect completed sales with the governed tools.",
                    "invocation_id": "coherent-activation",
                    "expected_turn_id": "route-turn",
                },
                headers={"authorization": "Bearer " + parent_ticket},
            )
            assert admitted.status_code == 200, admitted.text
            receipt = admitted.json()
            token = create_access_token("route-owner", session.user_email)
            headers = {"authorization": "Bearer " + token}
            run = await client.get("/api/v1/agents/route-agent/runs/" + receipt["run_id"], headers=headers)
            assert run.status_code == 200 and run.json()["can_cancel"] is True
            users_repo().create("coherent-peer", "coherent-peer@example.test", "Coherent peer")
            peer_token = create_access_token("coherent-peer", "coherent-peer@example.test")
            foreign = await client.post(
                "/api/v1/agent-runs/" + receipt["run_id"] + "/cancel", headers={"authorization": "Bearer " + peer_token}
            )
            assert foreign.status_code == 404 and foreign.json()["detail"]["code"] == "run_not_found"
            settings["features"]["agent_run_cancel"] = False
            settings["features"]["copilot_conversations"] = False
            existing_run = await client.get("/api/v1/agents/route-agent/runs/" + receipt["run_id"], headers=headers)
            assert existing_run.status_code == 200 and existing_run.json()["can_cancel"] is True
            cancelled = await client.post("/api/v1/agent-runs/" + receipt["run_id"] + "/cancel", headers=headers)
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()["state"] == "stopped" and cancelled.json()["run"]["confirmed"] is True

    asyncio.run(stop_selected_run())
    settings["features"].clear()
    _select_harness(settings, "claude-code")
    assert not selected_copilot()
    assert "agent_run_cancel" in feature_hidden_tool_names()
    assert durable_turns.enabled()
    assert not any(
        (
            early_admission.enabled(),
            agent_jobs.durable_runs_enabled(),
            agent_run_cancel.enabled(),
        )
    )
    assert not copilot_background_runs.enabled()
    settings["features"].update(chat_durable_turns=True, agent_job_durable_runs=True, agent_run_cancel=True)
    assert not early_admission.enabled()
    assert all((durable_turns.enabled(), agent_jobs.durable_runs_enabled(), agent_run_cancel.enabled()))


def test_historical_gateway_reference_never_gets_native_authority_or_unverified_retirement(fixed_app, monkeypatch):
    from app.chat import routing
    from app.chat.durable_turns import DurableTurns

    app, session, _settings, _engine = fixed_app
    repo = chat_session_repo()
    ref = "copilot-gateway:" + "a" * 32
    assert repo.compare_and_set_runner_ref(
        session.id,
        sandbox_id=None,
        runner_pid=None,
        expected_sandbox_id="route-sandbox",
        expected_runner_pid=42,
        owner_gateway="route-gateway",
        owner_generation=1,
    )
    assert (
        repo.reserve_gateway_ref(
            session.id,
            executor_ref=ref,
            owner_gateway="route-gateway",
            owner_generation=1,
            expected_ref=(None, None, None),
            capacity=1,
        )
        == "reserved"
    )
    assert repo.bind_gateway_pid(
        session.id, executor_ref=ref, runner_pid=42, owner_gateway="route-gateway", owner_generation=1
    )
    manager = ChatManager.__new__(ChatManager)
    manager._repo = repo
    manager._provider = SimpleNamespace(provides_own_credentials=False)
    manager._config = SimpleNamespace(provider="docker", harness="copilot")
    manager._live = {}
    manager._durable = DurableTurns(manager)
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "route-gateway")

    async def run():
        token = ticket_repo().mint(session.id, "main")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            refused = await client.post(
                "/api/broker/anthropic/v1/messages",
                json=_body(),
                headers={"authorization": "Bearer " + token},
            )
            assert refused.status_code == 401
            assert refused.json() == {"detail": "ticket_scope_mismatch"}
            retired = await client.post("/api/broker/copilot-gateway/anthropic/v1/messages", json=_body())
            assert retired.status_code in {404, 405}
        current = repo.get_session(session.id)
        binding = manager._runtime_for_session(current, fresh=True)
        assert binding.kind == "copilot-gateway"
        assert await binding.provider.verify_terminated(sandbox_id=ref) is False
        assert await manager._retire_fixed_refs(current) is False
        retained = repo.get_session(session.id)
        assert (retained.sandbox_id, retained.runner_pid, retained.relay_protocol_version) == (ref, 42, 5)

    asyncio.run(run())


def test_gateway_capacity_retains_preparation_until_verified_cleanup(routing_app):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    _app, session, _settings, _engine = routing_app
    repo = chat_session_repo()
    candidates = [repo.create_session(user_email=session.user_email, surface=Surface.WEB) for _ in range(2)]
    for candidate in candidates:
        assert chat_turns_repo().acquire_owner(candidate.id, "other-gateway", 120) == 1
    barrier = Barrier(2)
    refs = ["copilot-gateway:" + "b" * 32, "copilot-gateway:" + "c" * 32]

    def reserve(index):
        barrier.wait(timeout=5)
        return repo.reserve_gateway_ref(
            candidates[index].id,
            executor_ref=refs[index],
            owner_gateway="other-gateway",
            owner_generation=1,
            expected_ref=(None, None, None),
            capacity=1,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, range(2)))
    assert sorted(results) == ["capacity", "reserved"]
    admitted = results.index("reserved")
    retained = repo.get_session(candidates[admitted].id)
    assert (retained.sandbox_id, retained.runner_pid, retained.relay_protocol_version) == (refs[admitted], None, 5)
    assert (
        repo.reserve_gateway_ref(
            retained.id,
            executor_ref=retained.sandbox_id,
            owner_gateway="other-gateway",
            owner_generation=1,
            expected_ref=(retained.sandbox_id, None, 5),
            capacity=1,
        )
        == "reserved"
    )
    assert repo.get_session(retained.id).sandbox_id == refs[admitted]


def test_admin_copilot_activation_validates_merged_policy_pins_and_independent_controls(routing_app):
    from fastapi.testclient import TestClient

    from app.auth.jwt import create_access_token
    from app.secrets import _state_dir
    from src.repositories import user_group_members_repo, user_groups_repo

    app, _, settings, engine = routing_app
    with engine.begin() as connection:
        user_groups_repo().create_if_absent("Admin", "System administrators", "system:seed", True, conn=connection)
    group = user_groups_repo().get_by_name("Admin")
    user_group_members_repo().add_member("route-owner", group["id"], "system_seed")
    headers = {"Authorization": "Bearer " + create_access_token("route-owner", "route@example.test")}
    path = _state_dir() / "instance.yaml"
    settings["features"]["copilot_conversations"] = False
    _select_harness(settings, "copilot")
    client = TestClient(app)
    payload = {"sections": {"features": {"copilot_conversations": True}}}
    agents_repo().update("route-agent", model="claude-sonnet-4-6")
    before = path.read_bytes()
    refused = client.post("/api/admin/server-config", json=payload, headers=headers)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["error"] == "copilot_agent_model_incompatible"
    assert refused.json()["detail"]["field"] == "agents.route-agent.model"
    assert path.read_bytes() == before
    agents_repo().update("route-agent", model="claude-sonnet-5-5")
    invalid_policy = {
        "sections": {
            "features": {"copilot_conversations": True},
            "chat": {"copilot": {"routing": {"max_changes": 0}}},
        }
    }
    refused = client.post("/api/admin/server-config", json=invalid_policy, headers=headers)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["error"] == "copilot_policy_invalid"
    assert path.read_bytes() == before
    accepted = client.post("/api/admin/server-config", json=payload, headers=headers)
    assert accepted.status_code == 200, accepted.text
    assert yaml.safe_load(path.read_text())["features"]["copilot_conversations"] is True
    paused = client.post(
        "/api/admin/server-config",
        json={
            "sections": {
                "features": {"chat_durable_turns": False, "agent_job_durable_runs": False},
                "chat": {"copilot": {"routing": {"max_changes": 0}}},
            }
        },
        headers=headers,
    )
    assert paused.status_code == 200, paused.text
    independent = client.post(
        "/api/admin/server-config",
        json={"sections": {"features": {"agent_job_durable_runs": True}}},
        headers=headers,
    )
    assert independent.status_code == 200, independent.text
    from app.chat.copilot_policy import copilot_enabled

    assert not copilot_enabled()
    before = path.read_bytes()
    refused = client.post(
        "/api/admin/server-config",
        json={"sections": {"features": {"chat_durable_turns": True}}},
        headers=headers,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["error"] == "copilot_policy_invalid"
    assert path.read_bytes() == before
    staged = client.post(
        "/api/admin/server-config",
        json={"sections": {"chat": {"copilot": {"routing": {"max_changes": 1}}}}},
        headers=headers,
    )
    assert staged.status_code == 200, staged.text
    assert not copilot_enabled()
    enabled = client.post(
        "/api/admin/server-config",
        json={"sections": {"features": {"chat_durable_turns": True}}},
        headers=headers,
    )
    assert enabled.status_code == 200, enabled.text
    assert copilot_enabled()


def test_broker_enforces_routing_transitions_and_rejects_ungoverned_batches(routing_app, monkeypatch):
    app, session, settings, _engine = routing_app
    settings["chat"]["copilot"] = {"routing": {"max_changes": 1}}
    observed = []

    async def run():
        await _ready(session)
        token = ticket_repo().mint(session.id, "main")

        async def provider(request):
            observed.append(json.loads(request.content))
            return httpx.Response(200, json={"model": observed[-1]["model"], "usage": {"input_tokens": 2}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                for path in ("v1/messages/batches", "v1/messages/batches/result", "v1//messages/batches/"):
                    denied = await client.post(
                        "/api/broker/anthropic/" + path,
                        json=_body(),
                        headers={"authorization": "Bearer " + token},
                    )
                    assert denied.status_code == 403, denied.text
                    assert denied.json()["detail"]["code"] == "anthropic_batch_unsupported"
                for tier, status in (("light", 200), ("heavy", 200), ("heavy", 200), ("light", 403)):
                    result = await client.post(
                        "/api/broker/anthropic/v1/messages",
                        json=_body(),
                        headers={
                            "authorization": "Bearer " + token,
                            "X-Agnes-Copilot-Tier": tier,
                            "X-Agnes-Copilot-Reason": "reasoning",
                        },
                    )
                    assert result.status_code == status, result.text
                    if status == 403:
                        assert result.json()["detail"]["code"] == "copilot_routing_change_limit"
        assert [item["model"] for item in observed] == ["claude-haiku-5-5", "claude-opus-5-5", "claude-opus-5-5"]

    asyncio.run(run())


@pytest.mark.parametrize(
    ("fixed_by", "unattended_model", "kind"),
    [
        pytest.param("agent_pin", "qwen-3", "openai_compat", id="agent-pin"),
        pytest.param("conversation_default", "claude-haiku-5-5", "openai_compat", id="TEAG-1747-conversation-default"),
        pytest.param("agent_pin", "qwen-3", "openai", id="TEAG-1758-openai-responses"),
        pytest.param("agent_pin", "qwen-3", "vertex", id="TEAG-1771-vertex-keyless"),
    ],
)
def test_fixed_provider_model_runs_on_its_named_provider_with_its_own_key(
    routing_app, monkeypatch, fixed_by, unattended_model, kind
):
    from cryptography.fernet import Fernet

    from app.chat.manager import copilot_runner_policy
    from app.secrets_vault import _reset_ephemeral_key_for_tests
    from connectors.llm.providers import provider_key_secret
    from src.repositories import system_secrets_repo

    app, session, settings, engine = routing_app
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "llm.internal:8000")
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    settings["features"].update(llm_model_routing_enabled=True, inprocess_llm_runtime_enabled=True)
    messages = [{"role": "user", "content": "ping"}]
    completions = "/api/broker/openai/chat/completions"
    responses = "/api/broker/openai/responses"
    bearer, upstream_model = "Bearer provider-key-1", "qwen-3"
    if kind == "vertex":
        from app.auth import vertex_gcp

        monkeypatch.setattr(vertex_gcp, "get_vertex_access_token", lambda: "google-token-1")
        bearer, upstream_model = "Bearer google-token-1", "google/qwen-3"
        endpoint = {"vertex": {"project_id": "proj-1", "region": "europe-west1"}}
        path, other_path = completions, responses
        upstream_url = (
            "https://europe-west1-aiplatform.googleapis.com/v1/projects/proj-1/locations/europe-west1"
            "/endpoints/openapi/chat/completions"
        )
        wire, stop_reason = "openai_completions", "stop"
        call = {"id": "call-1", "type": "function", "function": {"name": "bash", "arguments": "{}"}}
        tool_result = {"role": "tool", "tool_call_id": "call-1", "content": "ok"}
        body = {
            "model": "qwen-3",
            "stream": True,
            "messages": [*messages, {"role": "assistant", "tool_calls": [call]}, tool_result],
        }
        signed = {**call, "extra_content": {"google": {"thought_signature": "skip_thought_signature_validator"}}}
        forwarded = {
            "model": upstream_model,
            "stream": True,
            "messages": [*messages, {"role": "assistant", "tool_calls": [signed]}, tool_result],
            "stream_options": {"include_usage": True},
        }
        stream = (
            'data: {"model":"google/qwen-3","choices":[{"delta":{"content":"pong"},"finish_reason":"stop"}]}\n\n'
            'data: {"model":"google/qwen-3","choices":[],"usage":{"prompt_tokens":1200,"completion_tokens":7,'
            '"prompt_tokens_details":{"cached_tokens":1000}}}\n\n'
            "data: [DONE]\n\n"
        )
    elif kind == "openai":
        endpoint = {}
        path, other_path, upstream_url = responses, completions, "https://api.openai.com/v1/responses"
        wire, stop_reason = "openai_responses", "completed"
        body = {"model": "qwen-3", "stream": True, "input": messages}
        forwarded = {**body, "store": False}
        stream = (
            'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"pong"}\n\n'
            'event: response.completed\ndata: {"type":"response.completed","response":{"model":"qwen-3",'
            '"status":"completed","usage":{"input_tokens":1200,"output_tokens":7,'
            '"input_tokens_details":{"cached_tokens":1000}}}}\n\n'
        )
    else:
        endpoint = {"base_url": "http://llm.internal:8000/v1"}
        path, other_path, upstream_url = completions, responses, "http://llm.internal:8000/v1/chat/completions"
        wire, stop_reason = "openai_completions", "stop"
        body = {"model": "qwen-3", "stream": True, "messages": messages}
        forwarded = {**body, "stream_options": {"include_usage": True}}
        stream = (
            'data: {"model":"qwen-3","choices":[{"delta":{"content":"pong"},"finish_reason":null}]}\n\n'
            'data: {"model":"qwen-3","choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
            'data: {"model":"qwen-3","choices":[],"usage":{"prompt_tokens":1200,"completion_tokens":7,'
            '"prompt_tokens_details":{"cached_tokens":1000}}}\n\n'
            "data: [DONE]\n\n"
        )
    settings["ai"] = {
        "providers": {
            "local": {"provider": kind, **endpoint, "models": ["qwen-3", "qwen@3"], "reasoning_effort": "low"}
        }
    }
    if kind != "vertex":
        system_secrets_repo().upsert(provider_key_secret("local"), "provider-key-1")
    if fixed_by == "agent_pin":
        agents_repo().update("route-agent", model="qwen-3")
    else:
        settings["chat"]["copilot"] = {"conversation": {"model": "qwen-3"}}
    seen = []

    async def provider(request):
        seen.append((str(request.url), request.headers.get("authorization"), json.loads(request.content)))
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=stream.encode())

    async def run():
        await _ready(session)
        policy = await asyncio.to_thread(copilot_runner_policy, "route-agent", surface="web", session_id=session.id)
        assert {key: policy.get(key) for key in ("model", "reasoning_effort", "copilot_wire", "copilot_routing")} == {
            "model": "qwen-3",
            "reasoning_effort": "low",
            "copilot_wire": wire,
            "copilot_routing": None,
        }
        unattended = await asyncio.to_thread(copilot_runner_policy, "route-agent", surface="api")
        assert unattended["model"] == unattended_model
        headers = {"authorization": "Bearer " + ticket_repo().mint(session.id, "main")}
        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                served = await client.post(path, json=body, headers=headers)
                assert served.status_code == 200 and "pong" in served.text
                assert seen == [(upstream_url, bearer, forwarded)]
                foreign = await client.post(path, json={**body, "model": "qwen@3"}, headers=headers)
                assert (foreign.status_code, foreign.json()["detail"]["code"]) == (403, "model_not_allowed")
                other_wire = await client.post(other_path, json=body, headers=headers)
                assert (other_wire.status_code, other_wire.json()["detail"]["code"]) == (403, "model_not_allowed")
                claude = await client.post(
                    "/api/broker/anthropic/v1/messages",
                    json={"model": "claude-haiku-5-5", "max_tokens": 8, "messages": messages},
                    headers=headers,
                )
                assert (claude.status_code, claude.json()["detail"]["code"]) == (403, "model_not_allowed")
                settings["features"]["llm_model_routing_enabled"] = False
                switched_off = await client.post(path, json=body, headers=headers)
                assert (switched_off.status_code, switched_off.json()["detail"]["code"]) == (
                    503,
                    "copilot_model_providers_disabled",
                )
                assert len(seen) == 1
        usage_accumulator.flush()
        with engine.connect() as conn:
            call = (
                conn.execute(
                    sa.text(
                        "SELECT provider, upstream, model_response, input_tokens, cache_read_tokens, output_tokens, "
                        "status, stop_reason FROM llm_calls WHERE session_id = :id"
                    ),
                    {"id": session.id},
                )
                .mappings()
                .one()
            )
        assert dict(call) == {
            "provider": kind,
            "upstream": "local",
            "model_response": "qwen-3",
            "input_tokens": 200,
            "cache_read_tokens": 1000,
            "output_tokens": 7,
            "status": "ok",
            "stop_reason": stop_reason,
        }

    try:
        asyncio.run(run())
    finally:
        _reset_ephemeral_key_for_tests()


def test_named_provider_tiers_pick_each_calls_model_on_the_provider_path(routing_app, monkeypatch):
    from cryptography.fernet import Fernet

    from app.chat.manager import copilot_runner_policy
    from app.chat.turn_context import read_turn
    from app.secrets_vault import _reset_ephemeral_key_for_tests
    from connectors.llm.providers import provider_key_secret
    from src.repositories import system_secrets_repo
    from src.routed_usage import routed_turn_usage

    app, session, settings, _engine = routing_app
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "llm.internal:8000")
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    settings["features"].update(llm_model_routing_enabled=True)
    settings["ai"] = {
        "providers": {
            "local": {
                "provider": "openai_compat",
                "base_url": "http://llm.internal:8000/v1",
                "models": ["small", "big"],
                "reasoning_effort": "low",
            }
        }
    }
    settings["chat"]["copilot"] = {
        "routing": {
            "light": {"model": "small"},
            "standard": {"model": "small"},
            "heavy": {"model": "big", "reasoning_effort": "high"},
        }
    }
    system_secrets_repo().upsert(provider_key_secret("local"), "provider-key-1")
    seen = []

    async def provider(request):
        sent = json.loads(request.content)
        seen.append((sent["model"], sent.get("reasoning_effort")))
        usage = {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
        call = {"id": "call-" + sent["model"], "type": "function", "function": {"name": "bash", "arguments": "{}"}}
        choice = {"message": {"content": "pong", "tool_calls": [call]}, "finish_reason": "tool_calls"}
        answer = {"id": "answer-" + sent["model"], "model": sent["model"], "usage": usage, "choices": [choice]}
        return httpx.Response(200, json=answer)

    async def run():
        await _ready(session)
        policy = await asyncio.to_thread(copilot_runner_policy, "route-agent", surface="web", session_id=session.id)
        assert {key: policy.get(key) for key in ("model", "reasoning_effort", "copilot_wire", "copilot_routing")} == {
            "model": "small",
            "reasoning_effort": "low",
            "copilot_wire": "openai_completions",
            "copilot_routing": {"max_changes": 8},
        }
        path = "/api/broker/openai/chat/completions"
        body = {"model": "small", "reasoning_effort": "low", "messages": [{"role": "user", "content": "ping"}]}
        token = {"authorization": "Bearer " + ticket_repo().mint(session.id, "main")}

        def tier(name):
            return {**token, "X-Agnes-Copilot-Tier": name, "X-Agnes-Copilot-Reason": "reasoning"}

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
            monkeypatch.setattr(broker, "_upstream_client", lambda: upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                for name in ("light", "heavy"):
                    served = await client.post(path, json=body, headers=tier(name))
                    assert served.status_code == 200, served.text
                assert seen == [("small", "low"), ("big", "high")]
                refusals = (
                    (path, body, token, "model_not_allowed"),
                    (path, {**body, "model": "big"}, tier("heavy"), "model_not_allowed"),
                    ("/api/broker/openai/responses", body, tier("heavy"), "copilot_routing_unavailable"),
                    ("/api/broker/anthropic/v1/messages", _body(), tier("heavy"), "model_not_allowed"),
                )
                for refused_path, refused_body, headers, code in refusals:
                    refused = await client.post(refused_path, json=refused_body, headers=headers)
                    assert (refused.status_code, refused.json()["detail"]["code"]) == (403, code), refused.text
                assert len(seen) == 2
        usage_accumulator.flush()
        turn = read_turn(session.id)
        routed = routed_turn_usage(session.id, turn.turn_id)
        assert (sorted(routed["models"]), routed["cost_complete"]) == (["big", "small"], True)
        answers, _ = audit_repo().query(action="copilot.model_response", resource="chat:" + session.id, limit=10)
        recorded = [json.loads(row["params"]) if isinstance(row["params"], str) else row["params"] for row in answers]
        assert sorted((row["model_response"], row["tool_use_ids"], row["provenance_complete"]) for row in recorded) == [
            ("big", ["call-big"], True),
            ("small", ["call-small"], True),
        ]

    try:
        asyncio.run(run())
    finally:
        _reset_ephemeral_key_for_tests()


def test_a_person_holds_a_conversation_to_a_model_the_admin_allowed(fixed_app, monkeypatch):
    from app.auth import jwt
    from app.chat.manager import copilot_runner_policy
    from app.chat.persistence import ChatRepository

    app, session, settings, _engine = fixed_app
    monkeypatch.setitem(app.state._state, "chat_repo", ChatRepository(None))
    settings["chat"]["copilot"] = {"choice": {"models": ["claude-opus-5-5", "not-served"]}}
    path = f"/api/chat/sessions/{session.id}/model"
    owner = {"authorization": "Bearer " + jwt.create_access_token("route-owner", session.user_email)}

    async def run():
        await _ready(session)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:

            async def choose(model):
                answer = await client.put(path, json={"model": model}, headers=owner)
                body = answer.json()
                return answer.status_code, body["model"] if answer.status_code == 200 else body["detail"]["kind"]

            async def frame():
                return await asyncio.to_thread(
                    copilot_runner_policy, "route-agent", surface="web", session_id=session.id
                )

            offered = await client.get("/api/chat/models", headers=owner)
            assert offered.json() == {"models": ["claude-opus-5-5"], "cache_seconds": 300}
            assert await choose("not-served") == (422, "model_not_allowed")
            assert await choose("claude-opus-5-5") == (409, "turn_in_progress")
            publish_executing_turn(session.id, None)
            assert await choose("claude-opus-5-5") == (200, "claude-opus-5-5")
            policy = await frame()
            assert (policy["model"], policy.get("copilot_routing")) == ("claude-opus-5-5", None)
            ticket = {"authorization": "Bearer " + ticket_repo().mint(session.id, "main")}
            other = await client.post(
                "/api/broker/anthropic/v1/messages", json={**_body(), "model": "claude-haiku-5-5"}, headers=ticket
            )
            assert (other.status_code, other.json()["detail"]["code"]) == (403, "model_not_allowed")
            agents_repo().update("route-agent", model="claude-sonnet-5-5")
            assert await choose("claude-opus-5-5") == (409, "model_choice_locked")
            assert (await frame())["model"] == "claude-sonnet-5-5"
            agents_repo().update("route-agent", model=None)
            assert await choose(None) == (200, None)
            assert (await frame()).get("copilot_routing") == {"max_changes": 8}

    asyncio.run(run())


def test_account_session_deletion_preserves_the_case_variant_accounts_background_binding(fixed_app):
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface
    from src.models.copilot_background_runs import CopilotBackgroundRun
    from src.repositories import copilot_background_runs_repo

    _app, parent, _settings, engine = fixed_app
    sibling_email = parent.user_email.replace("route", "Route")
    users_repo().create("case-sibling", sibling_email, "Case sibling")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agents(id,owner_user_id,name,slug) "
                "VALUES ('case-agent','case-sibling','Case sibling','case-sibling')"
            )
        )
    sibling = chat_session_repo().create_session(user_email=sibling_email, surface=Surface.WEB, agent_id="case-agent")
    chats = ChatRepository(None)
    for label, session, actor, agent in (
        ("target", parent, "route-owner", "route-agent"),
        ("sibling", sibling, "case-sibling", "case-agent"),
    ):
        chats.append_message(session_id=session.id, role="user", content=f"Private {label} message")
        with engine.begin() as conn:
            conn.execute(
                sa.insert(CopilotBackgroundRun).values(
                    job_id=f"case-{label}-job",
                    run_id=f"case-{label}-run",
                    parent_session_id=session.id,
                    parent_turn_id=f"case-{label}-turn",
                    actor_user_id=actor,
                    agent_id=agent,
                    invocation_id=f"case-{label}-invocation",
                    goal_digest="a" * 64,
                    owner_gateway="route-gateway",
                    owner_generation=1,
                    sandbox_id=f"case-{label}-sandbox",
                    runner_pid=42,
                    limits={"max_turns": 2},
                    current_session_id=session.id,
                    session_ids=[session.id],
                    updates=[{"text": f"Private {label} instructions"}],
                )
            )
    bindings = copilot_background_runs_repo()
    sibling_before = bindings.get_for_job("case-sibling-job")
    assert chat_session_repo().hard_delete_user_sessions(parent.user_email) == 1
    assert chat_session_repo().get_session(parent.id) is None
    assert chats.list_messages(parent.id) == []
    target_after = bindings.get_for_job("case-target-job")
    assert target_after["actor_user_id"] == ""
    assert target_after["updates"] == []
    assert target_after["stop_requested_at"] is not None
    assert chat_session_repo().get_session(sibling.id).user_email == sibling_email
    assert [message.content for message in chats.list_messages(sibling.id)] == ["Private sibling message"]
    assert bindings.get_for_job("case-sibling-job") == sibling_before
    assert users_repo().get_by_id("case-sibling")["email"] == sibling_email
