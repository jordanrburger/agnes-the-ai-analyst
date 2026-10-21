from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import asyncio
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.coordination.factory import reset_coordination_for_tests
from tests.chat_fakes import FakeHandle, FakeProvider
from tests.db_pg._memory_delivery_util import memory_world

pytestmark = pytest.mark.pg

CANDIDATE = "BENCH-NEW Bench is the is_bench flag."
CURRENT = "BENCH-OLD Bench is anyone with zero billable hours."


class _AnsweringHandle(FakeHandle):
    @property
    def stdin(self):
        outer = self

        class _Stdin:
            def write(self, raw: bytes) -> None:
                outer._stdin_buf.append(raw)
                try:
                    frame = json.loads(raw.decode("utf-8"))
                except ValueError:
                    return
                if frame.get("type") == "user_msg":
                    outer.emit({"type": "assistant_message", "content": "Bench is the is_bench flag."})
                    outer.emit({"type": "done"})

            async def drain(self) -> None:
                return None

        return _Stdin()


class _RecordingProvider(FakeProvider):
    def __init__(self) -> None:
        super().__init__()
        self.rules_at_spawn: list[str | None] = []

    async def spawn(self, *, workdir, env, argv, **_kwargs):
        rules = Path(workdir) / ".claude" / "rules" / "km_approved.md"
        self.rules_at_spawn.append(rules.read_text() if rules.exists() else None)
        handle = _AnsweringHandle()
        handle.sandbox_id = f"fake-sbx-{len(self.spawned)}"
        self.spawned.append(handle)
        return handle


def _grant_everyone(domain_id):
    from src.grant_scopes import EVERYONE, carrier_group_id
    from src.repositories import resource_grants_repo

    resource_grants_repo().create(carrier_group_id(), "memory_domain", domain_id, assigned_by="admin1", scope=EVERYONE)


def _evaluating_update(world):
    from src.repositories import improvement_proposals_repo, memory_checks_repo

    item_id = world.approve(CURRENT, domains=["md_company"])
    proposals = improvement_proposals_repo()
    proposal = proposals.create(
        action="update",
        subject="bench",
        target_id=item_id,
        payload={"title": "Bench", "statement": CANDIDATE, "domain_ids": ["md_company"], "scope": "all"},
    )
    proposals.claim_for_evaluation(limit=10)
    checks = memory_checks_repo()
    check = checks.create_check(
        question="Who counts as on bench?",
        expectations={
            "must_contain": ["is_bench"],
            "must_not_contain": [],
            "tables": [],
            "metrics": [],
            "expected_source": {"memory_item": item_id},
        },
        runs_per_check=3,
        created_by="memory-check-runner",
        proposal_id=proposal["id"],
    )
    evaluation = checks.open_evaluation(
        proposal_id=proposal["id"],
        trigger="proposal",
        runs_per_arm=3,
        margin=0.5,
        leased_by="test",
        lease_seconds=420,
    )
    return proposal, check, evaluation


async def _cancel_pending() -> None:
    pending = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)


@pytest.fixture
def env(pg_engine_with_schema, monkeypatch, tmp_path):
    from app.auth.system_users import ensure_memory_check_runner_user
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from app.chat.workdir import WorkdirManager
    from src.duckdb_conn import _open_duckdb

    world = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    ensure_memory_check_runner_user()
    world.add_domain("md_company", "md_company", "md_company")
    _grant_everyone("md_company")
    reset_coordination_for_tests()

    repo = ChatRepository(_open_duckdb(":memory:"))
    assert repo._sessions_pg is not None
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("d")
    workdir_mgr = WorkdirManager(
        data_dir=tmp_path / "chatdata",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )
    provider = _RecordingProvider()
    manager = ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(world=world, manager=manager, provider=provider, repo=repo, loop=loop)
    asyncio.run_coroutine_threadsafe(_cancel_pending(), loop).result(timeout=10)
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()
    reset_coordination_for_tests()


def test_a_check_attempt_runs_through_the_real_chat_manager_and_closes(env, monkeypatch):
    from app.chat.check_executor import ChatTurnExecutor

    from app.chat.turn_context import read_turn
    from src.repositories import memory_checks_repo

    proposal, check, evaluation = _evaluating_update(env.world)
    checks = memory_checks_repo()
    run = checks.ensure_run(
        evaluation_id=evaluation["id"],
        check_id=check["id"],
        arm="candidate",
        role="proposal",
        overlay=[proposal["id"]],
    )

    def register(session_id: str) -> None:
        checks.add_attempt(
            session_id=session_id,
            run_id=run["id"],
            evaluation_id=evaluation["id"],
            check_id=check["id"],
            arm="candidate",
            ordinal=0,
            proposal_ids=[proposal["id"]],
        )

    killed: list[str] = []
    real_kill = env.manager.kill

    async def recording_kill(chat_id, **kwargs):
        killed.append(chat_id)
        await real_kill(chat_id, **kwargs)

    monkeypatch.setattr(env.manager, "kill", recording_kill)
    executor = ChatTurnExecutor(env.manager, env.loop)
    outcome = executor.run(question="Who counts as on bench?", on_session_created=register, timeout_s=20)

    assert outcome.error is None, outcome
    assert outcome.answer == "Bench is the is_bench flag."
    chat_id = outcome.session_id
    assert chat_id

    assert len(env.provider.rules_at_spawn) == 1
    rules = env.provider.rules_at_spawn[0]
    assert rules is not None and "BENCH-NEW" in rules and "BENCH-OLD" not in rules

    assert checks.attempt_for_session(chat_id, reader=MemoryReader.organisation())["overlay_fingerprint"]

    assert killed == [chat_id]
    assert env.repo.get_session(chat_id).archived is True

    record = read_turn(chat_id)
    assert record is not None
    assert (record.workload, record.purpose) == ("corporate_memory", "memory_check_run")
