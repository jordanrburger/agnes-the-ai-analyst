from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.brain_score import run_service
from src.brain_score.grading.answer import grade_answer
from src.brain_score.grading.judge import JudgeVerdict
from src.brain_score.grading.path import classify_path
from src.brain_score.plan import Plan, pair_key
from src.brain_score.score import attempt_points
from src.brain_score.types import Checks, ExpectedValue
from src.repositories import brain_score_repo, jobs_repo, users_repo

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


class StubJudge:
    def compare(self, *, question, expected_text, answer, claims=()):
        return JudgeVerdict(same=None, claims=[], reason="stub")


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


def _finished_run(scored_set, monkeypatch, answers=ANSWERS):
    c, h, set_id = scored_set["client"], scored_set["admin_headers"], scored_set["set_id"]
    run_id = c.post(f"/api/admin/brain-score/sets/{set_id}/runs", json={"confirm": True}, headers=h).json()["run_id"]
    repo = brain_score_repo()
    repo.transition_run(run_id, ("queued",), "running")
    plan = Plan.from_json(repo.get_run(run_id)["plan"])
    names = {qid: name for name, qid in scored_set["questions"].items()}
    expectations = {(e["question_id"], e["persona_id"]): e for e in repo.list_expectations(set_id)}
    for persona in repo.list_personas(set_id):
        while (slot := repo.claim_next_slot(run_id, persona["id"])) is not None:
            expectation = expectations[(slot["question_id"], persona["id"])]
            checks = Checks.from_json(expectation["checks"])
            answer = answers[(persona["user_id"], names[slot["question_id"]])]
            grade = grade_answer(answer, checks, expectation["expected_text"], judge=StubJudge())
            path = classify_path([], answer, checks, None, {})
            outcome = plan.outcomes[pair_key(slot["question_id"], persona["id"])]
            repo.record_attempt(
                slot["id"],
                status="done",
                answer=answer,
                answer_grade=grade.grade,
                original_answer_grade=grade.grade,
                answer_detail=grade.detail,
                path_grade=path.grade,
                points=attempt_points(outcome, grade.grade, path.grade, plan.weights),
                leak=grade.grade == "leak",
                steps=0,
                tools=[],
                finished_at=datetime.now(UTC),
            )
    repo.transition_run(run_id, ("running",), "finished", finished_at=datetime.now(UTC))
    run_service.rescore(run_id)
    return run_id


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
    compare = c.get(f"/api/admin/brain-score/compare?run={second}&against={first}", headers=h).json()
    assert compare["comparable"] is True
    assert [ch["to"] for ch in compare["changes"]] == ["right"]
    assert all("from_answer" not in ch and "to_answer" not in ch and ch["content_hidden"] for ch in compare["changes"])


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
