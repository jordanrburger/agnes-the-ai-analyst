"""A chat turn taken with an agent is a run of that agent (#2594).

Before this, `agent_runs` had exactly two writers — `POST /responses` and
the scheduler — so `GET /api/v1/agents/{slug}/runs` was blind to the surface
most people use: asking an agent a question in web chat left `/runs` empty
while `/usage` counted the same turn's tokens. Two metering surfaces, two
different answers to "has this agent ever run".

Three layers here, cheapest first:

* the pure outcome mapping (no backend, no manager);
* the module's two write calls against a fake repository — including every
  way they are allowed to decline, because `agent_runs` is Postgres-only and
  recording a run must never cost the turn it describes;
* the manager's real turn seam, driven end to end through the same
  `_deliver_local_user_message` + frame-pump harness `tests/
  test_chat_turn_spans.py` uses. That layer is what actually answers the
  issue's acceptance criterion, and it is the only one that can tell a run
  that is opened from one that is merely openable.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.chat.agent_run_chat import (
    CHAT_TRIGGER_KIND,
    WITHHELD_PROMPT,
    ChatRun,
    chat_run_outcome,
    close_chat_run,
    open_chat_run,
)
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager, LiveSession, SinkEntry
from app.chat.persistence import ChatRepository
from app.chat.types import SessionState, Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeHandle, FakeWS, _wait_until

_ASSISTANT = {
    "type": "assistant_message",
    "content": "Revenue is up 4%.\nHere is the breakdown.",
    "tokens_in": 2746,
    "tokens_out": 24,
    "cache_read_tokens": 100,
    "cache_creation_tokens": 32_706,
    "model": "claude-sonnet-5",
}


# ── fakes ──────────────────────────────────────────────────────────────


class FakeRunsRepo:
    """Records every write the chat path makes, and can be told to raise."""

    def __init__(self, *, raises: bool = False):
        self.opened: list[dict] = []
        self.closed: list[dict] = []
        self.acknowledged: list[tuple[str, str]] = []
        self._raises = raises

    def open_run(self, **kw):
        if self._raises:
            raise RuntimeError("agent_runs is unreachable")
        self.opened.append(kw)

    def close_run(self, run_id, status, **kw):
        if self._raises:
            raise RuntimeError("agent_runs is unreachable")
        self.closed.append({"id": run_id, "status": status, **kw})
        return True

    def cancelled_run_for_session(self, session_id):
        return None

    def acknowledge(self, run_id, user_id):
        self.acknowledged.append((run_id, user_id))
        return True


class _FakeUsersRepo:
    """Stands in for the manager's own `users_repo().get_by_email(...)`,
    which in this harness has no seeded rows to find.

    Takes either one id (every address resolves to it — the ordinary
    "chatting with your own agent" case) or a per-address mapping, which is
    what a co-session needs: the owner and the participant must resolve to
    DIFFERENT ids or the case under test collapses.
    """

    def __init__(self, user_id: str | dict[str, str]):
        self._by_email = user_id if isinstance(user_id, dict) else None
        self._user_id = None if isinstance(user_id, dict) else user_id

    def get_by_email(self, email):
        if self._by_email is not None:
            found = self._by_email.get(email)
            return {"id": found, "email": email} if found else None
        return {"id": self._user_id, "email": email}


class FakeAgentsRepo:
    def __init__(self, row: dict | None):
        self._row = row

    def get_by_id(self, agent_id):
        return self._row


class _FakePromptBindingsRepo:
    def get(self, agent_id):
        return {"source_mode": "editor", "artifact_id": None}


@pytest.fixture
def runs_repo(monkeypatch):
    """Point the module's late-bound repository lookups at fakes.

    `app/chat/agent_run_chat.py` imports from `src.repositories` inside each
    function (the established pattern in this package), so patching the
    factory module is what the call site actually resolves.
    """
    from src import repositories

    repo = FakeRunsRepo()
    monkeypatch.setattr(repositories, "use_pg", lambda: True)
    monkeypatch.setattr(repositories, "agent_runs_repo", lambda: repo)
    monkeypatch.setattr(
        repositories,
        "agents_repo",
        lambda: FakeAgentsRepo({"id": "ag_1", "owner_user_id": "owner_1"}),
    )
    monkeypatch.setattr(repositories, "agent_prompt_bindings_repo", lambda: _FakePromptBindingsRepo())
    return repo


# ── 1. the outcome mapping ─────────────────────────────────────────────


class TestHowATurnsEndBecomesARunStatus:
    """The run's status is derived from the same two fields the turn SPAN's
    status is, so a run and its trace can never disagree about one turn."""

    def test_an_assistant_frame_is_a_success(self):
        assert chat_run_outcome(dict(_ASSISTANT), error_kind=None, turn_outcome="completed") == (
            "succeeded",
            None,
            None,
        )

    def test_an_error_frame_wins_over_a_late_answer(self):
        # The span already treats `turn_error_kind` as decisive; a turn that
        # reported an error is not a success because some text followed.
        status, code, _ = chat_run_outcome(dict(_ASSISTANT), error_kind="turn_idle_timeout", turn_outcome="error")
        assert (status, code) == ("failed", "turn_idle_timeout")

    def test_an_error_kind_is_stored_as_a_label_not_a_message(self):
        _, code, message = chat_run_outcome({"type": "done"}, error_kind="x" * 400, turn_outcome="error")
        assert code is not None and len(code) <= 120
        assert message is None, "the error MESSAGE is not the kind repeated back"

    def test_a_cancel_is_cancelled_not_failed(self):
        from src.agent_runs import ATTENTION_STATUSES

        status, code, _ = chat_run_outcome({"type": "done"}, error_kind=None, turn_outcome="cancelled")
        assert (status, code) == ("cancelled", "cancelled")
        # The agent did not fail, the person stopped it — so it must not ask
        # anyone for attention afterwards.
        assert status not in ATTENTION_STATUSES

    def test_a_budget_stall_is_named_rather_than_lumped_in(self):
        status, code, message = chat_run_outcome({"type": "done"}, error_kind=None, turn_outcome="budget")
        assert (status, code) == ("failed", "tool_budget_stalled")
        assert "new run" in (message or ""), "the recoverable case must say how it is recovered"

    def test_a_turn_that_simply_produced_nothing_says_so(self):
        status, code, _ = chat_run_outcome({"type": "done"}, error_kind=None, turn_outcome="completed")
        assert (status, code) == ("failed", "no_answer")

    def test_a_reason_beats_the_no_answer_a_bare_done_would_imply(self):
        """A pause, a handover and a dead sandbox all synthesize a `done`.
        On its own that is indistinguishable from a turn that produced
        nothing, and the three deserve different words."""
        from app.chat.agent_run_chat import CLOSE_REASONS

        for reason, (status, code, message) in CLOSE_REASONS.items():
            got = chat_run_outcome({"type": "done"}, error_kind=None, turn_outcome=None, reason=reason)
            assert got == (status, code, message), reason
            assert got[1] != "no_answer"

    def test_the_two_handovers_do_not_ask_the_owner_for_attention(self):
        """A deploy parks every live session at once. If each one badged its
        owner, the badge would be worthless the next morning."""
        from src.agent_runs import ATTENTION_STATUSES

        for reason in ("session_paused", "gateway_handover"):
            status, _, message = chat_run_outcome({"type": "done"}, error_kind=None, turn_outcome=None, reason=reason)
            assert status == "cancelled" and status not in ATTENTION_STATUSES, reason
            # ...and each says plainly that it did not watch the ending.
            assert "may have continued" in (message or ""), reason

    def test_a_teardown_is_not_the_agent_failing(self):
        """An idle reap or a capacity eviction collects conversations by the
        dozen. Marking each one failed would put a red row — and an owner's
        attention badge — on every one of them."""
        from src.agent_runs import ATTENTION_STATUSES

        status, code, message = chat_run_outcome(
            {"type": "done"}, error_kind=None, turn_outcome=None, reason="session_ended"
        )
        assert (status, code) == ("cancelled", "session_ended")
        assert status not in ATTENTION_STATUSES
        assert "transcript" in (message or ""), "it must point at the partial answer that was saved"

    def test_a_dead_sandbox_is_a_real_failure(self):
        # Nothing is continuing anywhere for this one.
        status, code, _ = chat_run_outcome({"type": "done"}, error_kind=None, turn_outcome=None, reason="runner_gone")
        assert (status, code) == ("failed", "subprocess_crashed")

    def test_an_error_the_turn_itself_reported_still_wins(self):
        status, code, _ = chat_run_outcome(
            {"type": "done"}, error_kind="turn_idle_timeout", turn_outcome=None, reason="session_paused"
        )
        assert (status, code) == ("failed", "turn_idle_timeout")

    def test_an_unknown_reason_falls_through_rather_than_inventing_a_status(self):
        status, code, _ = chat_run_outcome({"type": "done"}, error_kind=None, turn_outcome=None, reason="who_knows")
        assert (status, code) == ("failed", "no_answer")

    def test_every_outcome_is_terminal(self):
        """Nothing else will ever write this row — no job, no worker, no
        later request knows it exists — so a non-terminal status here is a
        run parked in-flight forever."""
        from src.agent_runs import TERMINAL_STATUSES

        for outcome in ("completed", "error", "budget", "cancelled", None):
            for frame in ({"type": "done"}, dict(_ASSISTANT)):
                status, _, _ = chat_run_outcome(frame, error_kind=None, turn_outcome=outcome)
                assert status in TERMINAL_STATUSES, (outcome, frame["type"], status)


# ── 2. the two write calls ─────────────────────────────────────────────


class TestOpeningAChatRun:
    def test_it_records_the_turn_as_a_chat_run_of_that_agent(self, runs_repo):
        run = open_chat_run(
            agent_id="ag_1",
            session_id="chat_abc",
            prompt="how did revenue do?",
            triggered_by_user_id="owner_1",
        )
        assert run is not None and run.run_id.startswith("run_")
        (opened,) = runs_repo.opened
        assert opened["trigger_kind"] == CHAT_TRIGGER_KIND
        assert opened["agent_id"] == "ag_1"
        assert opened["session_id"] == "chat_abc", "the transcript must stay reachable from the run"
        assert opened["prompt"] == "how did revenue do?"
        assert opened["triggered_by_user_id"] == "owner_1"
        # Whose AUTHORITY the run held — the agent's owner, not whoever
        # happens to be chatting with a shared agent.
        assert opened["owner_user_id"] == "owner_1"

    def test_it_opens_running_rather_than_queued(self, runs_repo):
        """A chat turn goes straight to a live sandbox. There is no job and
        no queue, so nothing would ever move it off `queued`."""
        open_chat_run(agent_id="ag_1", session_id="c1", prompt="hi", triggered_by_user_id="u1")
        assert runs_repo.opened[0]["status"] == "running"

    def test_the_owner_chatting_with_their_own_agent_can_self_acknowledge(self, runs_repo):
        run = open_chat_run(agent_id="ag_1", session_id="c1", prompt="hi", triggered_by_user_id="owner_1")
        assert run is not None and run.owner_is_chatting is True

    def test_a_grantees_message_is_never_written_into_the_run_row(self, runs_repo):
        """A run row is readable by every grantee of the agent; a chat
        session is readable only by its participants. Writing a grantee's
        message here would publish a private conversation to their
        colleagues through a surface that never showed it before."""
        run = open_chat_run(
            agent_id="ag_1",
            session_id="c1",
            prompt="what is my salary band?",
            triggered_by_user_id="grantee_7",
        )
        assert run is not None and run.owner_is_chatting is False
        (opened,) = runs_repo.opened
        assert opened["prompt"] == WITHHELD_PROMPT
        assert "salary" not in opened["prompt"]
        # Everything a cost or misuse review needs is still there.
        assert opened["triggered_by_user_id"] == "grantee_7"
        assert opened["owner_user_id"] == "owner_1"
        assert opened["session_id"] == "c1", "the transcript stays reachable to whoever the SESSION lets in"

    def test_an_unattributable_participant_is_treated_as_not_the_owner(self, runs_repo):
        # A Slack-only address with no `users` row is not provably the
        # owner, so it must not inherit the owner's identity — neither to
        # publish its text nor to clear a signal the owner never received.
        run = open_chat_run(agent_id="ag_1", session_id="c1", prompt="hi", triggered_by_user_id=None)
        assert run is not None and run.owner_is_chatting is False
        assert runs_repo.opened[0]["prompt"] == WITHHELD_PROMPT
        assert runs_repo.opened[0]["triggered_by_user_id"] is None

    def test_a_duckdb_instance_writes_nothing_and_stays_quiet(self, monkeypatch):
        from src import repositories

        def never():  # pragma: no cover - must not run
            raise AssertionError("a DuckDB app-state instance has no agent_runs table to reach for")

        monkeypatch.setattr(repositories, "use_pg", lambda: False)
        monkeypatch.setattr(repositories, "agent_runs_repo", never)
        monkeypatch.setattr(repositories, "agents_repo", never)
        assert open_chat_run(agent_id="ag_1", session_id="c1", prompt="hi", triggered_by_user_id="u1") is None

    def test_an_agent_with_no_owner_is_not_misattributed(self, monkeypatch, runs_repo):
        from src import repositories

        monkeypatch.setattr(repositories, "agents_repo", lambda: FakeAgentsRepo(None))
        assert open_chat_run(agent_id="ag_1", session_id="c1", prompt="hi", triggered_by_user_id="u1") is None
        assert runs_repo.opened == [], "owner_user_id is NOT NULL — inventing one is worse than no row"

    def test_a_failing_repository_never_reaches_the_caller(self, monkeypatch):
        from src import repositories

        monkeypatch.setattr(repositories, "use_pg", lambda: True)
        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRunsRepo(raises=True))
        monkeypatch.setattr(repositories, "agents_repo", lambda: FakeAgentsRepo({"owner_user_id": "owner_1"}))
        assert open_chat_run(agent_id="ag_1", session_id="c1", prompt="hi", triggered_by_user_id="u1") is None


class TestClosingAChatRun:
    def test_the_turns_own_usage_and_cost_are_what_is_stored(self, runs_repo):
        close_chat_run(
            ChatRun(run_id="run_1", owner_is_chatting=True, owner_user_id="owner_1"),
            status="succeeded",
            summary="Revenue is up 4%.",
            usage={
                "input_tokens": 2746,
                "output_tokens": 24,
                "cache_read_tokens": 100,
                "cache_creation_tokens": 32_706,
            },
            cost_usd=0.236843,
        )
        (closed,) = runs_repo.closed
        assert closed["status"] == "succeeded"
        assert closed["summary"] == "Revenue is up 4%."
        assert closed["tokens_input"] == 2746 and closed["tokens_output"] == 24
        assert closed["tokens_cache_creation"] == 32_706
        assert closed["cost_usd"] == 0.236843

    def test_a_failed_run_the_owner_watched_is_acknowledged_as_it_closes(self, runs_repo):
        """`needs_attention` means "waiting for a person". The owner had one
        — themselves — watching it fail; badging them for an error they just
        saw is how an attention badge stops being worth clicking."""
        close_chat_run(
            ChatRun(run_id="run_1", owner_is_chatting=True, owner_user_id="owner_1"),
            status="failed",
            error_code="no_answer",
        )
        assert runs_repo.acknowledged == [("run_1", "owner_1")]

    def test_a_failed_run_nobody_who_owns_it_watched_keeps_asking(self, runs_repo):
        """A grantee's failed turn on a shared agent. The owner saw nothing,
        so the run must still reach their attention feed."""
        close_chat_run(
            ChatRun(run_id="run_1", owner_is_chatting=False, owner_user_id="owner_1"),
            status="failed",
            error_code="no_answer",
        )
        assert runs_repo.acknowledged == [], "a run the owner never saw must not be marked seen"
        assert runs_repo.closed[0]["status"] == "failed"

    def test_a_grantees_answer_excerpt_is_not_stored_either(self, runs_repo):
        """`summary` is one side of the same conversation `prompt` is
        withheld for — dropping one and keeping the other would publish it
        anyway."""
        close_chat_run(
            ChatRun(run_id="run_1", owner_is_chatting=False, owner_user_id="owner_1"),
            status="succeeded",
            summary="Your band is L5.",
            cost_usd=0.01,
        )
        (closed,) = runs_repo.closed
        assert closed["summary"] is None
        # The measurement survives — only the text is withheld.
        assert closed["status"] == "succeeded" and closed["cost_usd"] == 0.01

    def test_a_successful_run_is_not_acknowledged(self, runs_repo):
        # Acknowledgement is only meaningful for a run that would otherwise
        # be asking; writing it on every turn would be noise in the column.
        close_chat_run(ChatRun(run_id="run_1", owner_is_chatting=True, owner_user_id="owner_1"), status="succeeded")
        assert runs_repo.acknowledged == []

    def test_a_cancelled_run_is_not_acknowledged(self, runs_repo):
        close_chat_run(
            ChatRun(run_id="run_1", owner_is_chatting=True, owner_user_id="owner_1"),
            status="cancelled",
            error_code="cancelled",
        )
        assert runs_repo.acknowledged == []

    def test_an_error_message_is_bounded(self, runs_repo):
        from app.chat.agent_run_chat import ERROR_MESSAGE_MAX_CHARS

        close_chat_run(
            ChatRun(run_id="run_1", owner_is_chatting=True, owner_user_id="owner_1"),
            status="failed",
            error_code="boom",
            error_message="x" * 9000,
        )
        assert len(runs_repo.closed[0]["error_message"]) == ERROR_MESSAGE_MAX_CHARS

    def test_a_failing_repository_never_reaches_the_caller(self, monkeypatch):
        from src import repositories

        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRunsRepo(raises=True))
        close_chat_run(ChatRun(run_id="run_1", owner_is_chatting=True, owner_user_id="owner_1"), status="succeeded")


# ── 3. the manager's real turn seam ────────────────────────────────────


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def manager(tmp_path: Path, monkeypatch) -> ChatManager:
    # The default for these tests is the ordinary case: someone chatting
    # with THEIR OWN agent. The harness seeds no `users` rows, so the
    # manager's own `users_repo().get_by_email(...)` would otherwise resolve
    # to None and every turn would look like a grantee's — the careful side
    # of the rule, but not the one most of this section is about. Tests that
    # want a grantee re-patch this themselves.
    from app.chat import manager as manager_mod

    monkeypatch.setattr(manager_mod, "users_repo", lambda: _FakeUsersRepo("owner_1"))

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("d")
    workdir_mgr = WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )
    provider = MagicMock()
    provider.spawn = AsyncMock()
    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: repo)
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


def _attach_live(mgr: ChatManager, chat_id: str, user_email: str, *, surface: str = Surface.WEB.value):
    live = LiveSession(
        chat_id=chat_id,
        user_email=user_email,
        state=SessionState.ACTIVE,
        handle=FakeHandle(),
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
        surface=surface,
        sinks=[SinkEntry(participant_email=user_email, sink=FakeWS())],
    )
    mgr._live[chat_id] = live
    return live


async def _pump(manager: ChatManager, live: LiveSession, frames: list[dict]):
    pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
    for frame in frames:
        live.handle.emit(frame)
    await _wait_until(lambda: not live.turn_in_flight)
    pump_task.cancel()
    try:
        await pump_task
    except asyncio.CancelledError:
        pass


async def _one_turn(
    manager: ChatManager,
    *,
    agent_id: str | None,
    surface: Surface,
    frames: list[dict],
    prompt: str = "how did revenue do?",
) -> LiveSession:
    session = await manager.create_session(user_email="u@x", surface=surface, agent_id=agent_id)
    live = _attach_live(manager, session.id, "u@x", surface=surface.value)
    await manager._deliver_local_user_message(live, prompt, message_id="msg_1")
    await _pump(manager, live, frames)
    return live


class TestAWebChatTurnIsRecordedAsARun:
    def test_one_question_in_web_chat_lands_in_the_run_history(self, manager, runs_repo):
        """The issue's acceptance criterion, end to end on the real seam."""

        async def _run():
            live = await _one_turn(manager, agent_id="ag_1", surface=Surface.WEB, frames=[dict(_ASSISTANT)])
            assert live.turn_run is None, "the run must be taken off the session when it closes"

        asyncio.run(_run())

        (opened,) = runs_repo.opened
        assert opened["trigger_kind"] == CHAT_TRIGGER_KIND
        assert opened["prompt"] == "how did revenue do?"
        (closed,) = runs_repo.closed
        assert closed["status"] == "succeeded"
        assert closed["id"] == opened["id"], "the row opened is the row closed"
        # The outcome AND the cost — `/usage` already had these numbers; the
        # whole point is that `/runs` now carries the same ones.
        assert closed["summary"] == "Revenue is up 4%."
        assert closed["tokens_input"] == 2746 and closed["tokens_output"] == 24
        assert closed["tokens_cache_creation"] == 32_706
        assert closed["cost_usd"] and closed["cost_usd"] > 0

    def test_the_run_points_back_at_the_conversation(self, manager, runs_repo):
        async def _run():
            live = await _one_turn(manager, agent_id="ag_1", surface=Surface.WEB, frames=[dict(_ASSISTANT)])
            return live.chat_id

        chat_id = asyncio.run(_run())
        assert runs_repo.opened[0]["session_id"] == chat_id

    def test_the_pair_of_frames_that_end_one_turn_closes_it_once(self, manager, runs_repo):
        """`assistant_message` and the `done` behind it both end the turn."""

        async def _run():
            await _one_turn(manager, agent_id="ag_1", surface=Surface.WEB, frames=[dict(_ASSISTANT), {"type": "done"}])

        asyncio.run(_run())
        assert len(runs_repo.opened) == 1
        assert len(runs_repo.closed) == 1, runs_repo.closed

    def test_a_second_turn_is_a_second_run(self, manager, runs_repo):
        """One row per TURN — a long conversation is many runs, not one."""

        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            await manager._deliver_local_user_message(live, "first")
            pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
            live.handle.emit(dict(_ASSISTANT))
            live.handle.emit({"type": "done"})
            await _wait_until(lambda: not live.turns_undone)
            pump_task.cancel()
            try:
                await pump_task
            except asyncio.CancelledError:
                pass
            await manager._deliver_local_user_message(live, "second")
            await _pump(manager, live, [dict(_ASSISTANT)])

        asyncio.run(_run())
        assert [o["prompt"] for o in runs_repo.opened] == ["first", "second"]
        assert len({o["id"] for o in runs_repo.opened}) == 2
        assert len(runs_repo.closed) == 2


class TestWhichTurnsAreNotRecorded:
    def test_a_session_with_no_agent_opens_no_run(self, manager, runs_repo):
        async def _run():
            await _one_turn(manager, agent_id=None, surface=Surface.WEB, frames=[dict(_ASSISTANT)])

        asyncio.run(_run())
        assert runs_repo.opened == [] and runs_repo.closed == []

    def test_the_api_surface_is_left_to_the_responses_path(self, manager, runs_repo):
        """`Surface.API` IS `POST /responses` and delegation, which open
        their own row at dispatch — a second one here would file every API
        run twice and double its cost in any roll-up."""

        async def _run():
            await _one_turn(manager, agent_id="ag_1", surface=Surface.API, frames=[dict(_ASSISTANT)])

        asyncio.run(_run())
        assert runs_repo.opened == [], "the responses path already recorded this run"


class TestATurnThatEndsBadlyStillEndsItsRun:
    def test_an_error_frame_closes_the_run_failed_with_its_kind(self, manager, runs_repo):
        async def _run():
            await _one_turn(
                manager,
                agent_id="ag_1",
                surface=Surface.WEB,
                frames=[{"type": "error", "kind": "turn_idle_timeout", "message": "gave up"}, {"type": "done"}],
            )

        asyncio.run(_run())
        (closed,) = runs_repo.closed
        assert closed["status"] == "failed" and closed["error_code"] == "turn_idle_timeout"
        assert closed["summary"] is None, "a failed turn must not have a 'what I did' invented for it"

    def test_the_owner_watching_their_own_agent_fail_is_not_badged_for_it(self, manager, runs_repo):
        """End to end on the manager: the owner IS the one chatting (the
        fixture's default), so the failure they just watched does not come
        back as an attention badge."""

        async def _run():
            await _one_turn(manager, agent_id="ag_1", surface=Surface.WEB, frames=[{"type": "done"}])

        asyncio.run(_run())
        (closed,) = runs_repo.closed
        assert closed["status"] == "failed"
        assert runs_repo.acknowledged == [(closed["id"], "owner_1")]

    def test_a_grantees_failed_turn_still_reaches_the_owners_attention_feed(self, manager, runs_repo, monkeypatch):
        """The same turn, driven by someone the agent was SHARED with. The
        owner saw nothing, so the run must stay unacknowledged — otherwise
        a grantee's failures are silently kept out of the one feed a misuse
        review reads."""
        from app.chat import manager as manager_mod

        monkeypatch.setattr(manager_mod, "users_repo", lambda: _FakeUsersRepo("grantee_7"))

        async def _run():
            await _one_turn(manager, agent_id="ag_1", surface=Surface.WEB, frames=[{"type": "done"}])

        asyncio.run(_run())
        (opened,) = runs_repo.opened
        assert opened["triggered_by_user_id"] == "grantee_7" and opened["owner_user_id"] == "owner_1"
        assert runs_repo.closed[0]["status"] == "failed"
        assert runs_repo.acknowledged == []
        # ...and end to end on the same seam: their message never reaches a
        # row their colleagues can read.
        assert opened["prompt"] == WITHHELD_PROMPT

    def test_a_cancelled_turn_is_cancelled_rather_than_failed(self, manager, runs_repo):
        """The agent did not fail — the person stopped it. It must not then
        ask that same person for attention about it."""

        async def _run():
            await _one_turn(
                manager,
                agent_id="ag_1",
                surface=Surface.WEB,
                frames=[{"type": "cancelled"}, {"type": "done"}],
            )

        asyncio.run(_run())
        (closed,) = runs_repo.closed
        assert closed["status"] == "cancelled" and closed["error_code"] == "cancelled"
        assert runs_repo.acknowledged == []

    def test_a_turn_that_produced_no_answer_is_not_left_running(self, manager, runs_repo):
        async def _run():
            await _one_turn(manager, agent_id="ag_1", surface=Surface.WEB, frames=[{"type": "done"}])

        asyncio.run(_run())
        (closed,) = runs_repo.closed
        assert closed["status"] == "failed" and closed["error_code"] == "no_answer"

    def test_the_next_turn_opens_once_the_one_it_queued_behind_closes(self, manager, runs_repo):
        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            await manager._deliver_local_user_message(live, "first")
            first_run = live.turn_run
            assert first_run is not None
            await manager._deliver_local_user_message(live, "second")
            assert live.turn_run is not None and live.turn_run.run_id == first_run.run_id, (
                "the queued turn must not steal the executing one's run"
            )

            await _pump(manager, live, [{"type": "done"}])
            second_run = live.turn_run
            assert second_run is not None and second_run.run_id != first_run.run_id
            return first_run.run_id, second_run.run_id

        first_run_id, second_run_id = asyncio.run(_run())
        assert [c["id"] for c in runs_repo.closed] == [first_run_id]
        assert [o["id"] for o in runs_repo.opened] == [first_run_id, second_run_id]

    def test_a_turn_whose_span_never_opened_still_closes_its_run(self, manager, runs_repo, monkeypatch):
        """The span and the run are independent: a tracer that raises must
        not leave a run `running` forever, which is the very shape of the
        bug this whole file exists to have fixed."""
        from src.observability import otel as _otel

        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            monkeypatch.setattr(
                _otel, "start_turn_span", MagicMock(side_effect=RuntimeError("the tracer is misconfigured"))
            )
            await manager._deliver_local_user_message(live, "hello")
            assert live.turn_run is not None, "tracing must not decide whether a run is recorded"
            await _pump(manager, live, [dict(_ASSISTANT)])

        asyncio.run(_run())
        assert len(runs_repo.closed) == 1 and runs_repo.closed[0]["status"] == "succeeded"


class TestWhoTheRunSaysCausedIt:
    """`live.user_email` is the session's OWNER. Using it as the sender is
    exact on an ordinary session and wrong on a co-session — and here that
    is not a bookkeeping nicety, because both of the run's
    owner-conditioned rules key on it."""

    def test_an_ordinary_session_names_its_only_possible_sender(self, manager, runs_repo):
        async def _run():
            await _one_turn(manager, agent_id="ag_1", surface=Surface.WEB, frames=[dict(_ASSISTANT)])

        asyncio.run(_run())
        (opened,) = runs_repo.opened
        assert opened["triggered_by_user_id"] == "owner_1"
        assert opened["prompt"] == "how did revenue do?"

    def test_a_co_participants_message_is_not_filed_under_the_owner(self, manager, runs_repo, monkeypatch):
        """The owner created the session; someone else typed this turn. If
        the run took `live.user_email` it would publish their message to
        every grantee of the agent and self-acknowledge on their behalf."""
        from app.chat import manager as manager_mod

        monkeypatch.setattr(
            manager_mod,
            "users_repo",
            lambda: _FakeUsersRepo({"u@x": "owner_1", "guest@x": "guest_2"}),
        )

        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            live.participant_emails = ["u@x", "guest@x"]
            await manager._deliver_local_user_message(live, "what is my salary band?", sender_email="guest@x")
            await _pump(manager, live, [dict(_ASSISTANT)])

        asyncio.run(_run())
        (opened,) = runs_repo.opened
        assert opened["triggered_by_user_id"] == "guest_2", "the run records who CAUSED it"
        assert opened["owner_user_id"] == "owner_1", "...under the agent owner's authority"
        assert opened["prompt"] == WITHHELD_PROMPT
        assert runs_repo.closed[0]["summary"] is None

    def test_an_unattributed_delivery_to_a_co_session_is_not_guessed(self, manager, runs_repo):
        """A chat-in entry published by a replica too old to carry the
        sender. The owner is a guess, not a fact, so it is not made."""

        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            live.participant_emails = ["u@x", "guest@x"]
            await manager._deliver_local_user_message(live, "something private", sender_email=None)
            await _pump(manager, live, [dict(_ASSISTANT)])

        asyncio.run(_run())
        (opened,) = runs_repo.opened
        assert opened["triggered_by_user_id"] is None
        assert opened["prompt"] == WITHHELD_PROMPT

    def test_the_helper_only_names_the_owner_when_nobody_else_could_have_sent_it(self):
        from app.chat.manager import ChatManager as _CM

        class _Live:
            user_email = "owner@x"
            participant_emails: list = []

        live = _Live()
        assert _CM._turn_actor_email(live, "guest@x") == "guest@x"
        assert _CM._turn_actor_email(live, None) == "owner@x", "a solo session has exactly one possible sender"
        live.participant_emails = ["owner@x", "guest@x"]
        assert _CM._turn_actor_email(live, None) is None, "a co-session's unattributed turn is not the owner's"


class TestAPausedTurnDoesNotLeaveAPhantomRun:
    """A pause hands the sandbox to a successor that redelivers the message
    as a NEW turn. The run id lives only in this process's `LiveSession`, so
    without a close at the pause the original sits `running` for ever while
    the redelivery opens a second."""

    def test_pausing_mid_turn_ends_the_run_it_opened(self, manager, runs_repo):
        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            await manager._deliver_local_user_message(live, "long question")
            assert live.turn_run is not None and live.turn_in_flight
            manager._provider.pause = AsyncMock()
            await manager._pause_live(live)
            assert live.turn_run is None, "the run must be taken off the parked session"

        asyncio.run(_run())
        assert len(runs_repo.opened) == 1
        (closed,) = runs_repo.closed
        # Not `no_answer`: a pause snapshots the sandbox rather than ending
        # the turn, so the successor may resume it and deliver the answer.
        assert closed["status"] == "cancelled" and closed["error_code"] == "session_paused"
        assert "may have continued" in closed["error_message"]
        assert closed["id"] == runs_repo.opened[0]["id"]

    def test_parking_a_session_between_turns_writes_nothing(self, manager, runs_repo):
        """The ordinary idle pause. `_close_turn` is idempotent, so a
        session with no turn in flight must not manufacture a run close."""

        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            await manager._deliver_local_user_message(live, "q")
            await _pump(manager, live, [dict(_ASSISTANT)])
            manager._provider.pause = AsyncMock()
            await manager._pause_live(live)

        asyncio.run(_run())
        assert len(runs_repo.closed) == 1, "the answered turn closed once; the pause added nothing"
        assert runs_repo.closed[0]["status"] == "succeeded"


class TestATurnThisProcessCanNoLongerSeeStillEnds:
    """Every seam that drops a `LiveSession` drops the only handle on its
    run. Each one has to end that run, and say honestly whether the turn
    died with it or merely moved somewhere this process cannot watch."""

    def test_a_sandbox_that_crashed_for_good_fails_its_run(self, manager, runs_repo, monkeypatch):
        from app.chat import routing

        # Own the routing lease, or the exit is treated as a takeover
        # elsewhere and takes the handover path below instead of the crash
        # branch this test is about.
        monkeypatch.setattr(routing, "owner_of", lambda chat_id: routing.this_gateway_id())

        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            await manager._deliver_local_user_message(live, "q")
            assert live.turn_run is not None
            live.crash_count = 2  # this exit is the third
            live.handle.killed = True
            await manager._wait_for_exit_and_respawn(live, session_dir=None)
            assert live.state == SessionState.DEAD and live.turn_run is None

        asyncio.run(_run())
        (closed,) = runs_repo.closed
        assert closed["status"] == "failed" and closed["error_code"] == "subprocess_crashed"

    def test_a_gateway_handover_hands_the_turn_over_rather_than_failing_it(self, manager, runs_repo):
        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            await manager._deliver_local_user_message(live, "q")
            await manager._teardown_lost_ownership(live.chat_id, live)
            assert live.turn_run is None

        asyncio.run(_run())
        (closed,) = runs_repo.closed
        assert closed["status"] == "cancelled" and closed["error_code"] == "gateway_handover"
        assert "may have continued" in closed["error_message"]


class TestEveryRespawnFailureEndsTheRunToo:
    """The watcher keeps a run open across the first two crashes because a
    successful respawn redelivers the turn and closes it on the way. Every
    path that does NOT reach that redelivery owes the run a close."""

    def _crashing(self, manager, monkeypatch):
        from app.chat import routing

        monkeypatch.setattr(routing, "owner_of", lambda chat_id: routing.this_gateway_id())

    def test_a_vanished_session_row_does_not_strand_the_run(self, manager, runs_repo, monkeypatch):
        self._crashing(manager, monkeypatch)

        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            await manager._deliver_local_user_message(live, "q")
            assert live.turn_run is not None
            # First crash — a respawn would normally follow, but the row is
            # gone, so the watcher returns without one.
            monkeypatch.setattr(manager._repo, "get_session", lambda _cid: None)
            live.handle.killed = True
            await manager._wait_for_exit_and_respawn(live, session_dir=None)
            assert live.turn_run is None

        asyncio.run(_run())
        (closed,) = runs_repo.closed
        assert closed["status"] == "failed" and closed["error_code"] == "subprocess_crashed"

    def test_a_respawn_that_raises_closes_before_it_propagates(self, manager, runs_repo, monkeypatch):
        self._crashing(manager, monkeypatch)

        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            await manager._deliver_local_user_message(live, "q")

            async def _boom(*a, **kw):
                raise RuntimeError("no sandbox capacity")

            monkeypatch.setattr(manager, "_spawn_runner", _boom)
            live.handle.killed = True
            with pytest.raises(RuntimeError, match="no sandbox capacity"):
                await manager._wait_for_exit_and_respawn(live, session_dir=None)
            assert live.turn_run is None

        asyncio.run(_run())
        assert len(runs_repo.closed) == 1
        assert runs_repo.closed[0]["error_code"] == "subprocess_crashed"

    def test_cancelling_the_watcher_is_not_recorded_as_a_crash(self, manager, runs_repo, monkeypatch):
        """`_pause_live`, `kill()` and `_respawn_co_runner` all cancel this
        task on purpose. Catching that here would file an intentional pause
        as a sandbox failure — and would close the run with the wrong reason
        just before the canceller closes it with the right one."""
        self._crashing(manager, monkeypatch)

        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            await manager._deliver_local_user_message(live, "q")

            started = asyncio.Event()

            async def _hang(*a, **kw):
                started.set()
                await asyncio.Event().wait()  # never completes

            monkeypatch.setattr(manager, "_spawn_runner", _hang)
            live.handle.killed = True
            watcher = asyncio.create_task(manager._wait_for_exit_and_respawn(live, session_dir=None))
            await started.wait()
            watcher.cancel()
            with pytest.raises(asyncio.CancelledError):
                await watcher
            # Still open, for whoever did the cancelling to close with the
            # reason they actually know.
            assert live.turn_run is not None

        asyncio.run(_run())
        assert runs_repo.closed == [], "a cancellation is not a sandbox crash"


class TestTwoParticipantsSendingAtOnce:
    def test_the_second_arrivals_run_opens_once_the_first_ones_closes(self, manager, runs_repo):
        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")

            # Record which run the session is "in" at the moment each
            # message is handed to the runner. That pairing is the whole
            # invariant; the final state alone cannot show it.
            at_write: list[tuple[str | None, str]] = []
            real_handle = live.handle

            class _RecordingHandle:
                def __getattr__(self, name):
                    return getattr(real_handle, name)

                @property
                def stdin(self):
                    class S:
                        def write(_self, b: bytes) -> None:
                            run = live.turn_run
                            at_write.append((run.run_id if run else None, json.loads(b.decode())["text"]))

                        async def drain(_self) -> None:
                            return None

                    return S()

            live.handle = _RecordingHandle()

            # Hold the lock so both deliveries queue behind it — the window
            # in which one participant's bookkeeping could otherwise run
            # while the other sits between its own bookkeeping and its write.
            await live._stdin_lock.acquire()
            alice = asyncio.create_task(manager._deliver_local_user_message(live, "alice asks"))
            bob = asyncio.create_task(manager._deliver_local_user_message(live, "bob asks"))
            await asyncio.sleep(0)  # let both reach the lock
            live._stdin_lock.release()
            await asyncio.gather(alice, bob)
            await _pump(manager, live, [{"type": "done"}])
            return at_write

        at_write = asyncio.run(_run())

        assert len(at_write) == 2
        first_run_id, first_written = at_write[0]
        second_run_id, second_written = at_write[1]
        assert first_run_id is not None, "the winner of the lock race must open its own run before writing"
        prompt_for_run = {o["id"]: o["prompt"] for o in runs_repo.opened}
        assert prompt_for_run[first_run_id] == first_written

        assert second_run_id == first_run_id, "the queued message must not open (or steal) a run before its turn comes"

        assert len(runs_repo.opened) == 2
        (second_opened,) = [o for o in runs_repo.opened if o["id"] != first_run_id]
        assert second_opened["prompt"] == second_written
        assert [c["id"] for c in runs_repo.closed] == [first_run_id]

    def test_a_queued_deliverys_drain_failure_closes_the_run_the_done_handler_already_opened(self, manager, runs_repo):
        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")

            await manager._deliver_local_user_message(live, "alice asks")
            first_run = live.turn_run
            assert first_run is not None

            real_handle = live.handle
            drain_called = asyncio.Event()
            release_drain = asyncio.Event()

            class _FailingStdin:
                def write(_self, b: bytes) -> None:
                    real_handle._stdin_buf.append(b)

                async def drain(_self) -> None:
                    drain_called.set()
                    await release_drain.wait()
                    raise ConnectionResetError("boom")

            class _FailingHandle:
                def __getattr__(self, name):
                    return getattr(real_handle, name)

                @property
                def stdin(self):
                    return _FailingStdin()

            live.handle = _FailingHandle()

            bob = asyncio.create_task(manager._deliver_local_user_message(live, "bob asks"))
            await drain_called.wait()

            pump_task = asyncio.create_task(manager._pump_subprocess_to_ws(live))
            real_handle.emit({"type": "done"})
            await _wait_until(lambda: live.turn_run is not None and live.turn_run.run_id != first_run.run_id)
            second_run_id = live.turn_run.run_id

            release_drain.set()
            with pytest.raises(ConnectionResetError):
                await bob

            pump_task.cancel()
            try:
                await pump_task
            except asyncio.CancelledError:
                pass
            return first_run.run_id, second_run_id

        first_run_id, second_run_id = asyncio.run(_run())

        assert second_run_id != first_run_id
        closed_ids = {c["id"]: c for c in runs_repo.closed}
        assert second_run_id in closed_ids, (
            "bob's run, opened by the done handler while his delivery was stuck in drain(), "
            "must not be left running forever once that delivery fails"
        )
        assert closed_ids[second_run_id]["status"] == "failed"


class TestATornDownSessionEndsItsRunGently:
    def test_killing_a_session_mid_turn_does_not_file_a_failure(self, manager, runs_repo):
        """`kill()` reaches `_partial_save`, which saves whatever arrived and
        marks it interrupted. The run must say the same thing."""

        async def _run():
            session = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag_1")
            live = _attach_live(manager, session.id, "u@x")
            await manager._deliver_local_user_message(live, "q")
            assert live.turn_run is not None
            await manager._partial_save(live, reason="idle_reap")
            assert live.turn_run is None

        asyncio.run(_run())
        (closed,) = runs_repo.closed
        assert closed["status"] == "cancelled" and closed["error_code"] == "session_ended"
        assert runs_repo.acknowledged == [], "a cancel never asks for attention in the first place"


class TestRecordingARunNeverCostsTheTurn:
    def test_a_repository_that_raises_leaves_the_answer_untouched(self, manager, monkeypatch):
        from src import repositories

        monkeypatch.setattr(repositories, "use_pg", lambda: True)
        monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRunsRepo(raises=True))
        monkeypatch.setattr(repositories, "agents_repo", lambda: FakeAgentsRepo({"owner_user_id": "owner_1"}))

        async def _run():
            live = await _one_turn(manager, agent_id="ag_1", surface=Surface.WEB, frames=[dict(_ASSISTANT)])
            return manager._repo.list_messages(live.chat_id)

        messages = asyncio.run(_run())
        # `_deliver_local_user_message` is the delivery seam, not the persist
        # one (`send_user_message` writes the user row), so the assistant
        # message is the whole transcript here — and it is the part that
        # would be lost if a bookkeeping write could escape.
        assert [m.role for m in messages] == ["assistant"]
        assert messages[-1].content == _ASSISTANT["content"]
