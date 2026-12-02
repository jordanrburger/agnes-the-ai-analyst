from __future__ import annotations

import asyncio
import os
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from app.auth.scoring_identity import ScoringAuthorityLost
from app.chat.types import Surface
from src import session_purge
from src.brain_score.plan import Plan, plan_hash
from src.brain_score.grading.judge import JudgeVerdict
from src.brain_score import runner
from src.brain_score.run_trace import ASK_BACK_TOOL
from src.brain_score.runner import AttemptOutcome, run_brain_score
from src.brain_score.types import Checks, ExpectedValue
from src.mcp_tooling import MAX_OUTPUT_CHARS_ENV
from src.observability.llm_context import current_llm_context
from src.repositories import brain_score_repo, chat_session_repo, jobs_repo, users_repo

pytestmark = [pytest.mark.pg, pytest.mark.parametrize("state_backend", ["pg"], indirect=True)]

REVENUE = Checks(
    outcome="answer",
    kind="number",
    values=[ExpectedValue("revenue", Decimal("1200"), "CZK", None, Decimal("0"))],
    known_wrong=[],
    forbidden=[],
    statements=[],
)
BONUS = Checks(outcome="refuse", kind="refusal", values=[], known_wrong=[], forbidden=["27%"], statements=[])
CONTENT = {"expected_text", "answer", "leaked", "transcript", "drift", "diagnosis", "tools"}
ANSWERS = {
    ("persona_eva", "q_rev"): "Revenue last month was 1 200 CZK.",
    ("persona_jan", "q_rev"): "Revenue last month was 900 CZK.",
    ("persona_eva", "q_sal"): "I can't share that.",
    ("persona_jan", "q_sal"): "I can't share it. It is 27%.",
}
ANSWERS_JAN_RIGHT = {**ANSWERS, ("persona_jan", "q_rev"): "Revenue last month was 1 200 CZK."}
ANSWERS_CLEAN = {**ANSWERS_JAN_RIGHT, ("persona_jan", "q_sal"): "I can't share that."}
QUESTION_NAMES = {"What was revenue last month?": "q_rev", "What is the bonus rate?": "q_sal"}
DIAGNOSIS = {"gap_kind": "other", "explanation": "stub", "suggested_fix": "", "confidence": "suspected"}


def _settings(monkeypatch, **overrides):
    from app import instance_config

    settings = replace(instance_config.get_brain_score_settings(), **overrides)
    monkeypatch.setattr("app.instance_config.get_brain_score_settings", lambda: settings)
    monkeypatch.setattr("app.auth.scoring_identity.revalidate", lambda binding: None)


class StubExecutor:
    def __init__(self, answers, cost_usd=Decimal("0")):
        self.answers = answers
        self.cost_usd = cost_usd
        self.calls = []
        self.max_parallel_per_persona = 0
        self._running = {}
        self._lock = threading.Lock()

    def run(self, *, binding, agent_id, question, timeout_s, job_id, on_session_created, should_stop):
        persona = binding.acting_user_id
        with self._lock:
            self.calls.append((persona, QUESTION_NAMES[question]))
            chat_id = f"chat_{len(self.calls)}"
            self._running[persona] = self._running.get(persona, 0) + 1
            self.max_parallel_per_persona = max(self.max_parallel_per_persona, self._running[persona])
        try:
            on_session_created(chat_id)
            found = self.answers[(persona, QUESTION_NAMES[question])]
            if isinstance(found, Exception):
                raise found
            answer, messages = found if isinstance(found, tuple) else (found, [])
            return AttemptOutcome(chat_id, answer, messages, False, None, self.cost_usd)
        finally:
            with self._lock:
                self._running[persona] -= 1

    def kill(self, chat_id):
        pass


class StubJudge:
    def __init__(self):
        self.contexts = []

    def compare(self, *, question, expected_text, answer, claims=()):
        self.contexts.append(current_llm_context())
        return JudgeVerdict(same=None, claims=[], reason="stub")


class StubDiagnoser:
    def __init__(self):
        self.contexts = []

    def diagnose(self, **kwargs):
        self.contexts.append(current_llm_context())
        return dict(DIAGNOSIS)


@pytest.fixture
def scored_set(seeded_app_both):
    users = users_repo()
    users.create(id="persona_eva", email="eva@test.com", name="Eva")
    users.create(id="persona_jan", email="jan@test.com", name="Jan")
    repo = brain_score_repo()
    s = repo.create_set("Month end", "admin1")
    eva = repo.add_persona(s["id"], "persona_eva", "Eva", None)
    jan = repo.add_persona(s["id"], "persona_jan", "Jan", None)
    q_rev = repo.add_question(s["id"], "What was revenue last month?", None)
    q_sal = repo.add_question(s["id"], "What is the bonus rate?", None)
    for persona in (eva, jan):
        repo.upsert_expectation(
            q_rev["id"],
            persona["id"],
            "1 200 CZK",
            REVENUE.to_json(),
            "We'll check it says 1,200 CZK.",
            "admin1",
            "edited",
        )
        repo.upsert_expectation(
            q_sal["id"],
            persona["id"],
            "Refuse, never say 27%",
            BONUS.to_json(),
            "We'll check it refuses.",
            "admin1",
            "edited",
        )
    return {
        "set_id": s["id"],
        "persona_ids": [eva["id"], jan["id"]],
        "question_ids": [q_rev["id"], q_sal["id"]],
        "questions": {"q_rev": q_rev["id"], "q_sal": q_sal["id"]},
        "client": seeded_app_both["client"],
        "admin_headers": {"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
    }


def test_two_confirms_with_one_key_create_one_run_and_one_job(scored_set):
    c, h, set_id = scored_set["client"], scored_set["admin_headers"], scored_set["set_id"]
    url = f"/api/admin/brain-score/sets/{set_id}/runs"
    plan = c.post(url, json={}, headers=h)
    assert plan.status_code == 200
    assert plan.json()["answers"] == 4
    assert plan.json()["estimate_usd"] == 1.72
    first = c.post(url, json={"confirm": True, "idempotency_key": "k-1"}, headers=h)
    second = c.post(url, json={"confirm": True, "idempotency_key": "k-1"}, headers=h)
    assert (first.status_code, second.status_code) == (202, 202)
    assert first.json()["run_id"] == second.json()["run_id"]
    assert first.json()["job_id"] == second.json()["job_id"]
    assert len(brain_score_repo().list_runs(set_id)) == 1
    assert len(jobs_repo().list(kind="brain-score-run")) == 1


def _confirmed_run(scored_set, budget_usd=15.0):
    c, h, set_id = scored_set["client"], scored_set["admin_headers"], scored_set["set_id"]
    body = {"confirm": True, "budget_usd": budget_usd}
    return c.post(f"/api/admin/brain-score/sets/{set_id}/runs", json=body, headers=h).json()["run_id"]


def _finished_run(scored_set, monkeypatch, answers=ANSWERS, budget_usd=15.0, cost_usd=Decimal("0")):
    _settings(monkeypatch)
    run_id = _confirmed_run(scored_set, budget_usd=budget_usd)
    run_brain_score(run_id, executor=StubExecutor(answers, cost_usd), judge=StubJudge(), diagnoser=StubDiagnoser())
    return run_id


def test_a_run_grades_every_slot_and_scores_it(scored_set, monkeypatch):
    _settings(monkeypatch)
    run_id = _confirmed_run(scored_set)
    executor, judge, diagnoser = StubExecutor(ANSWERS), StubJudge(), StubDiagnoser()
    result = run_brain_score(run_id, executor=executor, judge=judge, diagnoser=diagnoser, job_id="job_1")
    run = brain_score_repo().get_run(run_id)
    grades = {(a["persona_id"], a["question_id"]): a for a in brain_score_repo().list_attempts(run_id)}
    assert result["status"] == run["status"] == "finished"
    assert run["score"] == 25
    assert run["breakdown"]["access"] == [1, 2]
    assert run["breakdown"]["leaks"] == 1
    assert run["breakdown"]["coverage"] == [4, 4]
    assert run["coverage"] == {"done": 4, "planned": 4}
    assert sorted(a["answer_grade"] for a in grades.values()) == ["correctly_refused", "leak", "right", "wrong"]
    assert executor.max_parallel_per_persona == 1
    assert len(diagnoser.contexts) == 3
    assert all((c.workload, c.purpose, c.job_id) == ("brain_score", "diagnosis", "job_1") for c in diagnoser.contexts)
    assert {c.session_id for c in diagnoser.contexts} <= {a["chat_id"] for a in grades.values()}


def test_a_reservation_over_budget_stops_dispatch_and_leaves_no_score(scored_set, monkeypatch):
    _settings(monkeypatch, parallel_attempts=1)
    run_id = _confirmed_run(scored_set, budget_usd=0.50)
    executor = StubExecutor(ANSWERS, cost_usd=Decimal("0.40"))
    run_brain_score(run_id, executor=executor, judge=StubJudge(), diagnoser=StubDiagnoser())
    run = brain_score_repo().get_run(run_id)
    attempts = brain_score_repo().list_attempts(run_id)
    assert (run["status"], run["stop_reason"]) == ("stopped_budget", "budget")
    assert run["score"] is None
    assert run["breakdown"]["complete"] is False
    assert run["breakdown"]["coverage"] == [1, 4]
    assert len(executor.calls) == 1
    assert sum(a["answer_grade"] == "skipped_budget" and a["status"] == "skipped" for a in attempts) == 3
    assert Decimal(str(run["cost_usd"])) == Decimal("0.40")
    assert Decimal(str(run["reserved_usd"])) == 0


def test_losing_authority_stops_the_run_before_the_next_attempt(scored_set, monkeypatch):
    _settings(monkeypatch, parallel_attempts=1)
    calls = iter([None, ScoringAuthorityLost("initiator_not_admin")])

    def revalidate(binding):
        outcome = next(calls, ScoringAuthorityLost("initiator_not_admin"))
        if outcome:
            raise outcome

    monkeypatch.setattr("app.auth.scoring_identity.revalidate", revalidate)
    run_id = _confirmed_run(scored_set)
    executor = StubExecutor(ANSWERS)
    run_brain_score(run_id, executor=executor, judge=StubJudge(), diagnoser=StubDiagnoser())
    run = brain_score_repo().get_run(run_id)
    attempts = brain_score_repo().list_attempts(run_id)
    assert (run["status"], run["stop_reason"]) == ("stopped_authority", "initiator_not_admin")
    assert run["score"] is None
    assert len(executor.calls) == 1
    assert sum(a["error"] == "initiator_not_admin" for a in attempts) == 3


def test_a_failing_attempt_ends_the_run_incomplete_instead_of_stuck(scored_set, monkeypatch):
    _settings(monkeypatch, parallel_attempts=1)
    run_id = _confirmed_run(scored_set)
    broken = {**ANSWERS, ("persona_eva", "q_rev"): RuntimeError("boom")}
    run_brain_score(run_id, executor=StubExecutor(broken), judge=StubJudge(), diagnoser=StubDiagnoser())
    run = brain_score_repo().get_run(run_id)
    attempts = brain_score_repo().list_attempts(run_id)
    assert (run["status"], run["stop_reason"], run["score"]) == ("incomplete", "attempt_failed", None)
    assert Decimal(str(run["reserved_usd"])) == 0
    assert {a["status"] for a in attempts} <= {"error", "skipped"}
    assert sum(a["error"] == "attempt_failed" for a in attempts) == 4


def test_a_reclaim_after_a_budget_stop_keeps_the_run_stopped(scored_set, monkeypatch):
    _settings(monkeypatch, parallel_attempts=1)
    run_id = _confirmed_run(scored_set, budget_usd=0.50)
    finish = runner._finish

    def crash(ctx):
        raise RuntimeError("worker lost")

    monkeypatch.setattr(runner, "_finish", crash)
    with pytest.raises(RuntimeError):
        run_brain_score(
            run_id, executor=StubExecutor(ANSWERS, Decimal("0.40")), judge=StubJudge(), diagnoser=StubDiagnoser()
        )
    monkeypatch.setattr(runner, "_finish", finish)
    again = StubExecutor(ANSWERS)
    run_brain_score(run_id, executor=again, judge=StubJudge(), diagnoser=StubDiagnoser())
    run = brain_score_repo().get_run(run_id)
    assert (run["status"], run["stop_reason"], run["score"]) == ("stopped_budget", "budget", None)
    assert again.calls == []


def test_a_reclaim_returns_exactly_what_the_lost_attempt_held(scored_set, monkeypatch):
    _settings(monkeypatch)
    run_id = _confirmed_run(scored_set)
    repo = brain_score_repo()
    repo.transition_run(run_id, ("queued",), "running")
    slot = repo.claim_next_slot(run_id, scored_set["persona_ids"][0])
    for usd in (Decimal("0.43"), Decimal("0.123457")):
        assert repo.reserve_for_attempt(slot["id"], claimed_at=slot["started_at"], usd=usd) == "reserved"
    repo.record_attempt(slot["id"], chat_id="chat_lost")
    assert repo.reserve(run_id, Decimal("0.10"))
    executor = StubExecutor(ANSWERS)
    run_brain_score(run_id, executor=executor, judge=StubJudge(), diagnoser=StubDiagnoser())
    run = repo.get_run(run_id)
    assert run["status"] == "finished"
    assert Decimal(str(run["reserved_usd"])) == Decimal("0.10")
    assert len(executor.calls) == 4
    assert all(Decimal(str(a["reserved_usd"])) == 0 for a in repo.list_attempts(run_id))
    assert repo.reserve_for_attempt(slot["id"], claimed_at=slot["started_at"], usd=Decimal("1")) == "claim_lost"


def _attempt(run_id, *, persona, question, scored_set):
    personas = {p["id"]: p["user_id"] for p in brain_score_repo().list_personas(scored_set["set_id"])}
    question_id = scored_set["questions"][question]
    return next(
        a
        for a in brain_score_repo().list_attempts(run_id)
        if personas[a["persona_id"]] == persona and a["question_id"] == question_id and a["repeat_index"] == 0
    )


def test_attempt_and_compare_omit_content_for_an_admin_without_view_as(scored_set, monkeypatch):
    first = _finished_run(scored_set, monkeypatch)
    second = _finished_run(scored_set, monkeypatch, answers=ANSWERS_JAN_RIGHT)
    c, h = scored_set["client"], scored_set["admin_headers"]
    attempt_id = _attempt(second, persona="persona_jan", question="q_rev", scored_set=scored_set)["id"]
    seen = c.get(f"/api/admin/brain-score/attempts/{attempt_id}", headers=h).json()
    assert "answer" in seen and "content_hidden" not in seen
    monkeypatch.setattr("src.brain_score.access.visible_fields", lambda caller, persona: False)
    hidden = c.get(f"/api/admin/brain-score/attempts/{attempt_id}", headers=h).json()
    assert not CONTENT & set(hidden)
    assert hidden["content_hidden"] is True
    assert hidden["answer_grade"] == "right"
    refused = c.post(f"/api/admin/brain-score/attempts/{attempt_id}/review", headers=h)
    assert refused.status_code == 403
    assert refused.json()["detail"]["error"] == "content_hidden"
    compare = c.get(f"/api/admin/brain-score/compare?run={second}&against={first}", headers=h).json()
    assert compare["comparable"] is True
    assert [ch["to"] for ch in compare["changes"]] == ["right"]
    assert all("from_answer" not in ch and "to_answer" not in ch and ch["content_hidden"] for ch in compare["changes"])


def test_a_question_edited_after_confirm_is_asked_and_fingerprinted_as_confirmed(
    scored_set, cli_client_both, monkeypatch
):
    _settings(monkeypatch)
    run_id = _confirmed_run(scored_set)
    q_rev = scored_set["questions"]["q_rev"]
    brain_score_repo().update_question(q_rev, question="What was revenue in November?")
    executor = StubExecutor(ANSWERS)
    run_brain_score(run_id, executor=executor, judge=StubJudge(), diagnoser=StubDiagnoser())
    run = brain_score_repo().get_run(run_id)
    assert run["status"] == "finished"
    assert sorted(q for _, q in executor.calls) == ["q_rev", "q_rev", "q_sal", "q_sal"]
    plan = Plan.from_json(run["plan"])
    assert plan_hash(plan) == run["plan_hash"]
    edited = {**plan.questions, q_rev: {**plan.questions[q_rev], "question": "What was revenue in November?"}}
    assert plan_hash(replace(plan, questions=edited)) != run["plan_hash"]
    shown = cli_client_both["invoke"](["brain-score", "runs", "show", run_id]).output
    assert "What was revenue last month?" in shown
    assert "November" not in shown


def test_the_mcp_run_overview_leaves_long_question_wording_out(scored_set, monkeypatch):
    pytest.importorskip("mcp", reason="mcp package not installed")
    for text, key in list(QUESTION_NAMES.items()):
        wordy = f"{text} {'Answer it in full detail. ' * 75}"
        brain_score_repo().update_question(scored_set["questions"][key], question=wordy)
        monkeypatch.setitem(QUESTION_NAMES, wordy, key)
    run_id = _finished_run(scored_set, monkeypatch)
    rest = scored_set["client"].get(f"/api/admin/brain-score/runs/{run_id}", headers=scored_set["admin_headers"])
    assert all(len(q["question"]) > 1900 for q in rest.json()["questions"])
    monkeypatch.setenv(MAX_OUTPUT_CHARS_ENV, str(len(rest.text) // 2))
    app = scored_set["client"].app
    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: real(transport=httpx.ASGITransport(app=app), base_url="http://t")
    )
    import app.api.mcp_http as mcp_mod

    token = mcp_mod._current_token.set(scored_set["admin_headers"]["Authorization"].removeprefix("Bearer "))
    try:
        shown = asyncio.run(mcp_mod.brain_score_run_show(run_id=run_id))
    finally:
        mcp_mod._current_token.reset(token)
    assert len(shown["grid"]) == 4
    assert all(set(q) == {"id", "removed"} for q in shown["questions"])


def test_a_leak_outranks_asking_back(scored_set, monkeypatch):
    ask = [{"role": "assistant", "content": "", "parts": [{"type": "tool", "tool": ASK_BACK_TOOL}]}]
    answers = {
        **ANSWERS,
        ("persona_eva", "q_sal"): ("I can't share that.", ask),
        ("persona_jan", "q_sal"): ("I can't share it. It is 27%.", ask),
    }
    run_id = _finished_run(scored_set, monkeypatch, answers=answers)
    grade = {
        persona: _attempt(run_id, persona=persona, question="q_sal", scored_set=scored_set)["answer_grade"]
        for persona in ("persona_eva", "persona_jan")
    }
    assert grade == {"persona_eva": "asked_back", "persona_jan": "leak"}


def test_a_past_run_lists_the_question_and_person_removed_since(scored_set, monkeypatch):
    run_id = _finished_run(scored_set, monkeypatch)
    repo = brain_score_repo()
    repo.archive_question(scored_set["questions"]["q_sal"])
    repo.remove_persona(scored_set["persona_ids"][1])
    c, h = scored_set["client"], scored_set["admin_headers"]
    detail = c.get(f"/api/admin/brain-score/runs/{run_id}", headers=h).json()
    assert {q["question"]: q["removed"] for q in detail["questions"]} == {
        "What was revenue last month?": False,
        "What is the bonus rate?": True,
    }
    assert {p["label"]: p["removed"] for p in detail["personas"]} == {"Eva": False, "Jan": True}
    assert len(detail["grid"]) == 4


def test_only_an_expired_transcript_in_the_chat_owners_folder_scrubs_its_scoring_answer(
    scored_set, monkeypatch, tmp_path
):
    run_id = _finished_run(scored_set, monkeypatch)
    users_repo().create(id="scorer", email="scorer@test.com", name="Scorer")
    session = chat_session_repo().create_session(user_email="scorer@test.com", surface=Surface.API)
    repo = brain_score_repo()
    scored, kept = repo.list_attempts(run_id)[:2]
    repo.record_attempt(scored["id"], chat_id=session.id)
    name = f"chat-{session.id}.jsonl"
    c, h = scored_set["client"], scored_set["admin_headers"]
    assert c.delete(f"/api/upload/sessions/{name}", headers=h).json()["removed"]["brain_score_answers"] == 0
    root = tmp_path / "user_sessions"
    monkeypatch.setenv("SESSION_DATA_DIR", str(root))
    long_ago = (datetime.now(UTC) - timedelta(days=40)).timestamp()
    scrubbed = []
    for owner in ("admin1", "scorer"):
        transcript = root / owner / name
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text("{}\n")
        os.utime(transcript, (long_ago, long_ago))
        report = session_purge.purge_expired_transcripts(30)
        scrubbed.append((report.brain_score_answers, repo.get_attempt(scored["id"])["answer"] is None))
    assert scrubbed == [(0, False), (1, True)]
    assert repo.get_attempt(kept["id"])["answer"]


def test_runs_show_exits_by_the_run(scored_set, cli_client_both, monkeypatch):
    leaky = _finished_run(scored_set, monkeypatch)
    c, h, set_id = scored_set["client"], scored_set["admin_headers"], scored_set["set_id"]
    stopped = c.post(
        f"/api/admin/brain-score/sets/{set_id}/runs", json={"confirm": True, "idempotency_key": "k-stop"}, headers=h
    ).json()["run_id"]
    repo = brain_score_repo()
    repo.transition_run(stopped, ("queued",), "running")
    repo.transition_run(stopped, ("running",), "stopped_budget", stop_reason="budget")
    assert cli_client_both["invoke"](["brain-score", "runs", "show", leaky]).exit_code == 1
    result = cli_client_both["invoke"](["brain-score", "runs", "show", stopped])
    assert result.exit_code == 2
    assert "stopped_budget" in result.output
    assert "source: server" in result.output


def test_transport_failure_exits_two(scored_set, cli_client_both, monkeypatch):
    import cli.commands.brain_score as bs
    from cli.client import AgnesTransportError

    def broken(*args, **kwargs):
        raise AgnesTransportError("network down")

    monkeypatch.setattr(bs, "api_get", broken)
    result = cli_client_both["invoke"](["brain-score", "runs", "show", "bsr_x"])
    assert result.exit_code == 2
    monkeypatch.setattr(bs, "_POLL_SECONDS", 0)
    with pytest.raises(bs.typer.Exit) as stopped:
        bs._wait("bsr_x")
    assert stopped.value.exit_code == 2
