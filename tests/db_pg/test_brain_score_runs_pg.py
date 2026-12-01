from __future__ import annotations

from decimal import Decimal

import pytest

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
