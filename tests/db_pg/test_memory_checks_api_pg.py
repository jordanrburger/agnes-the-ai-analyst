from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import json

import pytest

pytestmark = [pytest.mark.pg, pytest.mark.usefixtures("corporate_memory_on")]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client_duckdb(state_backend, seeded_app_both):
    if state_backend != "duckdb":
        pytest.skip("the DuckDB leg pins the typed 501")
    return seeded_app_both["client"]


@pytest.fixture
def client(state_backend, seeded_app_both):
    from src.repositories import memory_domains_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    memory_domains_repo().ensure_seed(domain_id="md_data", slug="data", name="Data")
    group = user_groups_repo().create("Finance curators", created_by="admin1")
    user_group_members_repo().add_member("analyst1", group["id"], "admin", "admin1")
    resource_grants_repo().create(group["id"], "memory_domain_curation", "md_finance", assigned_by="admin1")
    return seeded_app_both["client"]


@pytest.fixture
def admin_headers(seeded_app_both):
    return _auth(seeded_app_both["admin_token"])


@pytest.fixture
def curator_headers(seeded_app_both):
    return _auth(seeded_app_both["analyst_token"])


@pytest.fixture
def analyst_headers(client):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
    return _auth(create_access_token("stranger1", "stranger@test.com"))


def _propose(domains=("md_finance",), statement="Bench means the is_bench flag."):
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo().create(
        action="create",
        subject="definition of bench",
        payload={
            "title": "definition of bench",
            "statement": statement,
            "entities": [],
            "scope": "all",
            "domain_ids": list(domains),
            "conflict_item_ids": [],
        },
    )


def _check(*, proposal_id=None, item_id=None, title="bench check", question="Who counts as on bench?"):
    from src.repositories import memory_checks_repo

    return memory_checks_repo().create_check(
        question=question,
        expectations={"must_contain": ["is_bench"], "must_not_contain": [], "tables": [], "metrics": []},
        runs_per_check=3,
        created_by="memory-check-runner",
        proposal_id=proposal_id,
        item_id=item_id,
        title=title,
        origin="from_proposal" if proposal_id else "authored",
    )


def _item(domains):
    from src.corporate_memory.review import decide

    return decide(_propose(domains)["id"], decision="approve", actor_id="admin1")["item"]["id"]


def _to_status(proposal_id, status):
    from src.repositories import improvement_proposals_repo

    proposals = improvement_proposals_repo()
    claimed = [p["id"] for p in proposals.claim_for_evaluation(limit=50)]
    assert proposal_id in claimed
    if status != "evaluating":
        assert proposals.finish_evaluation(proposal_id, status=status) is True
    return proposals.get(proposal_id, reader=MemoryReader.organisation())


def _evaluate(proposal_id, check_id):
    from src.repositories import memory_checks_repo

    checks = memory_checks_repo()
    evaluation = checks.open_evaluation(
        proposal_id=proposal_id,
        trigger="proposal",
        runs_per_arm=3,
        margin=0.2,
        leased_by="worker-a",
        lease_seconds=600,
    )
    for arm, verdict, passes in (("baseline", "fail", 0), ("candidate", "pass", 3)):
        run = checks.ensure_run(
            evaluation_id=evaluation["id"], check_id=check_id, arm=arm, role="proposal", overlay=None
        )
        session_id = f"{evaluation['id']}-{arm}"
        checks.add_attempt(
            session_id=session_id,
            run_id=run["id"],
            evaluation_id=evaluation["id"],
            check_id=check_id,
            arm=arm,
            ordinal=0,
            proposal_ids=[],
        )
        status = "passed" if passes else "failed"
        checks.finish_attempt(session_id, status=status, detail={"answer": f"{arm} answer"}, cost_usd=0.01)
        checks.close_run(
            run["id"],
            verdict=verdict,
            passes=passes,
            attempts=3,
            detail={"arm": arm},
            retrieval_set=[],
            attempts_detail=[],
            knowledge_fingerprint=None,
            cost_usd=0.05,
        )
    checks.close_evaluation(
        evaluation["id"], status="verified", reason="lift", baseline_rate=0.0, candidate_rate=1.0, cost_usd=0.1
    )
    return evaluation["id"]


@pytest.fixture
def proposal_with_checks(client):
    proposal = _propose()
    first = _check(proposal_id=proposal["id"], title="first")
    second = _check(proposal_id=proposal["id"], title="second", question="Is bench a flag?")
    _check(proposal_id=_propose(statement="Something else.")["id"], title="elsewhere")
    return {"proposal": proposal, "check_ids": [first["id"], second["id"]]}


@pytest.fixture
def two_domain_world(client):
    finance = _propose(("md_finance",))
    data = _propose(("md_data",), statement="Data proposal.")
    finance_item = _item(("md_finance",))
    data_item = _item(("md_data",))
    return {
        "finance_proposal": finance["id"],
        "data_proposal": data["id"],
        "finance_proposal_check": _check(proposal_id=finance["id"])["id"],
        "finance_item_check": _check(item_id=finance_item)["id"],
        "data_proposal_check": _check(proposal_id=data["id"])["id"],
        "data_item_check": _check(item_id=data_item)["id"],
        "straddling_check": _check(proposal_id=data["id"], item_id=finance_item, title="straddling")["id"],
    }


@pytest.fixture
def evaluated_proposal(client):
    proposal = _propose()
    check = _check(proposal_id=proposal["id"])
    _to_status(proposal["id"], "evaluating")
    evaluation_id = _evaluate(proposal["id"], check["id"])
    from src.repositories import improvement_proposals_repo

    improvement_proposals_repo().finish_evaluation(proposal["id"], status="verified")
    return {"proposal_id": proposal["id"], "check_id": check["id"], "evaluation_id": evaluation_id}


@pytest.fixture
def unverified_proposal(client):
    proposal = _propose()
    _check(proposal_id=proposal["id"])
    return _to_status(proposal["id"], "unverified")


@pytest.fixture
def evaluating_proposal(client):
    proposal = _propose()
    return _to_status(proposal["id"], "evaluating")


@pytest.mark.pg_only
def test_an_admin_lists_a_proposals_checks(client, admin_headers, proposal_with_checks):
    proposal_id = proposal_with_checks["proposal"]["id"]
    listed = client.get("/api/memory/checks", params={"proposal_id": proposal_id}, headers=admin_headers)
    assert listed.status_code == 200, listed.text
    checks = listed.json()["checks"]
    assert [c["id"] for c in checks] == proposal_with_checks["check_ids"]
    first = checks[0]
    assert set(first) == {
        "id",
        "title",
        "question",
        "expectations",
        "expected_answer",
        "must_not_say",
        "origin",
        "proposal_id",
        "item_id",
        "status",
        "runs_per_check",
        "created_at",
    }
    assert (first["title"], first["origin"], first["proposal_id"], first["status"]) == (
        "first",
        "from_proposal",
        proposal_id,
        "active",
    )
    assert first["expectations"]["must_contain"] == ["is_bench"]
    assert first["runs_per_check"] == 3
    everything = client.get("/api/memory/checks", headers=admin_headers).json()["checks"]
    assert len(everything) == 3
    limited = client.get("/api/memory/checks", params={"limit": 1}, headers=admin_headers).json()["checks"]
    assert len(limited) == 1
    retired = client.get("/api/memory/checks", params={"status": "retired"}, headers=admin_headers)
    assert retired.status_code == 200 and retired.json() == {"checks": []}
    assert client.get("/api/memory/checks", params={"status": "bogus"}, headers=admin_headers).status_code == 422


@pytest.mark.pg_only
def test_a_curator_sees_only_their_domains_checks(client, curator_headers, two_domain_world):
    world = two_domain_world
    listed = client.get("/api/memory/checks", headers=curator_headers)
    assert listed.status_code == 200, listed.text
    assert {c["id"] for c in listed.json()["checks"]} == {world["finance_proposal_check"], world["finance_item_check"]}
    narrowed = client.get(
        "/api/memory/checks", params={"proposal_id": world["data_proposal"]}, headers=curator_headers
    ).json()
    assert narrowed == {"checks": []}
    assert client.get(f"/api/memory/checks/{world['finance_item_check']}", headers=curator_headers).status_code == 200
    for foreign in (world["data_proposal_check"], world["data_item_check"], world["straddling_check"]):
        refused = client.get(f"/api/memory/checks/{foreign}", headers=curator_headers)
        assert refused.status_code == 403
        assert refused.json()["detail"] == {"error": "not_a_curator"}
    requeue = client.post(f"/api/memory/proposals/{world['data_proposal']}/evaluations", headers=curator_headers)
    assert requeue.status_code == 403
    assert requeue.json()["detail"] == {"error": "not_a_curator"}


@pytest.mark.pg_only
def test_check_detail_shows_runs_per_arm(client, admin_headers, evaluated_proposal):
    detail = client.get(f"/api/memory/checks/{evaluated_proposal['check_id']}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["id"] == evaluated_proposal["check_id"]
    assert body["proposal_id"] == evaluated_proposal["proposal_id"]
    runs = {r["arm"]: r for r in body["runs"]}
    assert set(runs) == {"baseline", "candidate"}
    assert (runs["baseline"]["verdict"], runs["baseline"]["passes"]) == ("fail", 0)
    assert (runs["candidate"]["verdict"], runs["candidate"]["passes"]) == ("pass", 3)
    for run in runs.values():
        assert run["role"] == "proposal"
        assert run["attempts"] == 3
        assert run["cost_usd"] == pytest.approx(0.05)
        assert run["evaluation_id"] == evaluated_proposal["evaluation_id"]
        assert run["detail"] == {"arm": run["arm"]}
        assert run["created_at"]
    assert body["expected_answer"] == "is_bench"
    assert body["latest"]["evaluation_id"] == evaluated_proposal["evaluation_id"]
    assert {a["answer"] for a in body["latest"]["answers"]} == {"baseline answer", "candidate answer"}
    missing = client.get("/api/memory/checks/mchk_missing", headers=admin_headers)
    assert missing.status_code == 404
    assert missing.json()["detail"] == {"error": "check_not_found"}


@pytest.mark.pg_only
def test_requesting_a_reevaluation_requeues_the_proposal_and_audits_it(client, admin_headers, unverified_proposal):
    from src.repositories import audit_repo, improvement_proposals_repo

    proposal_id = unverified_proposal["id"]
    queued = client.post(f"/api/memory/proposals/{proposal_id}/evaluations", headers=admin_headers)
    assert queued.status_code == 202, queued.text
    assert queued.json() == {"proposal_id": proposal_id, "status": "drafted"}
    assert improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())["status"] == "drafted"
    rows, _ = audit_repo().query(action="memory_check.evaluation_requested", limit=10)
    assert len(rows) == 1
    assert rows[0]["user_id"] == "admin1"
    assert rows[0]["resource"] == f"improvement_proposal:{proposal_id}"
    params = rows[0]["params"]
    params = json.loads(params) if isinstance(params, str) else params
    assert params == {"previous_status": "unverified"}
    again = client.post(f"/api/memory/proposals/{proposal_id}/evaluations", headers=admin_headers)
    assert again.status_code == 409
    assert again.json()["detail"] == {"error": "proposal_not_reevaluable"}


@pytest.mark.pg_only
def test_an_evaluating_or_applied_proposal_cannot_be_requeued(client, admin_headers, evaluating_proposal):
    from src.corporate_memory.review import decide
    from src.repositories import improvement_proposals_repo

    refused = client.post(f"/api/memory/proposals/{evaluating_proposal['id']}/evaluations", headers=admin_headers)
    assert refused.status_code == 409
    assert refused.json()["detail"] == {"error": "proposal_not_reevaluable"}
    assert (
        improvement_proposals_repo().get(evaluating_proposal["id"], reader=MemoryReader.organisation())["status"]
        == "evaluating"
    )
    applied = _propose(statement="Applied one.")
    decide(applied["id"], decision="approve", actor_id="admin1")
    refused = client.post(f"/api/memory/proposals/{applied['id']}/evaluations", headers=admin_headers)
    assert refused.status_code == 409
    assert refused.json()["detail"] == {"error": "proposal_not_reevaluable"}
    missing = client.post("/api/memory/proposals/prop_missing/evaluations", headers=admin_headers)
    assert missing.status_code == 404
    assert missing.json()["detail"] == {"error": "proposal_not_found"}


@pytest.mark.pg_only
def test_a_person_without_review_rights_gets_403(client, analyst_headers, unverified_proposal):
    from src.repositories import improvement_proposals_repo

    responses = [
        client.get("/api/memory/checks", headers=analyst_headers),
        client.get("/api/memory/checks/mchk_x", headers=analyst_headers),
        client.post(f"/api/memory/proposals/{unverified_proposal['id']}/evaluations", headers=analyst_headers),
    ]
    assert [r.status_code for r in responses] == [403, 403, 403]
    assert {json.dumps(r.json()["detail"]) for r in responses} == {json.dumps({"error": "not_a_curator"})}
    assert (
        improvement_proposals_repo().get(unverified_proposal["id"], reader=MemoryReader.organisation())["status"]
        == "unverified"
    )


@pytest.mark.pg_only
def test_the_proposal_shows_its_latest_verification(client, admin_headers, evaluated_proposal):
    detail = client.get(f"/api/memory/proposals/{evaluated_proposal['proposal_id']}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    verification = detail.json()["verification"]
    assert verification["evaluation_id"] == evaluated_proposal["evaluation_id"]
    assert (verification["status"], verification["reason"]) == ("verified", "lift")
    assert (verification["baseline_rate"], verification["candidate_rate"]) == (0.0, 1.0)
    assert (verification["runs_per_arm"], verification["margin"]) == (3, pytest.approx(0.2))
    assert verification["cost_usd"] == pytest.approx(0.1)
    assert verification["started_at"] and verification["finished_at"]
    counts = [
        verification[k] for k in ("baseline_passes", "baseline_attempts", "candidate_passes", "candidate_attempts")
    ]
    assert counts == [0, 3, 3, 3]
    assert verification["worse_checks"] == []
    fresh = _propose(statement="Never checked.")
    unchecked = client.get(f"/api/memory/proposals/{fresh['id']}", headers=admin_headers)
    assert unchecked.status_code == 200
    assert unchecked.json()["verification"] is None


@pytest.mark.pg_only
def test_a_check_the_budget_stopped_gives_no_verdict_and_marks_its_answers_partial(client, admin_headers):
    from src.repositories import improvement_proposals_repo, memory_checks_repo

    proposal = _propose()
    check = _check(proposal_id=proposal["id"])
    _to_status(proposal["id"], "evaluating")
    checks = memory_checks_repo()
    evaluation = checks.open_evaluation(
        proposal_id=proposal["id"], trigger="proposal", runs_per_arm=3, margin=0.2, leased_by="w", lease_seconds=600
    )
    for arm, statuses in (("candidate", ["passed"]), ("baseline", ["failed", "failed"])):
        run = checks.ensure_run(
            evaluation_id=evaluation["id"], check_id=check["id"], arm=arm, role="proposal", overlay=None
        )
        for ordinal, status in enumerate(statuses):
            session_id = f"{evaluation['id']}-{arm}-{ordinal}"
            checks.add_attempt(
                session_id=session_id,
                run_id=run["id"],
                evaluation_id=evaluation["id"],
                check_id=check["id"],
                arm=arm,
                ordinal=ordinal,
                proposal_ids=[],
            )
            checks.finish_attempt(session_id, status=status, detail={"answer": f"{arm} answer"}, cost_usd=0.01)
    checks.close_evaluation(
        evaluation["id"],
        status="unverified",
        reason="budget_exhausted",
        baseline_rate=None,
        candidate_rate=None,
        cost_usd=0.03,
    )
    improvement_proposals_repo().finish_evaluation(proposal["id"], status="unverified")

    from src.corporate_memory.check_summary import (
        ANSWERS_PARTIAL,
        partial_outcome_text,
        summarise_run,
        unfinished_verdict,
        verdict_text,
    )

    summary = client.get(f"/api/memory/proposals/{proposal['id']}", headers=admin_headers).json()["verification"]
    assert (summary["status"], summary["reason"]) == ("unverified", "budget_exhausted")
    latest = client.get(f"/api/memory/checks/{check['id']}", headers=admin_headers).json()["latest"]
    stored = checks.get_evaluation(evaluation["id"], reader=MemoryReader.organisation())
    assert latest["verdict"] == unfinished_verdict(stored, answers=ANSWERS_PARTIAL)
    runs = checks.runs_for_evaluation(evaluation["id"], reader=MemoryReader.organisation())
    arms = {
        r["arm"]: summarise_run(r, checks.attempts_for_run(r["id"], reader=MemoryReader.organisation())) for r in runs
    }
    assert latest["verdict"] != verdict_text("proposal", arms["candidate"], arms["baseline"], margin=0.2)
    assert {a["outcome"] for a in latest["answers"]} == {partial_outcome_text(s) for s in arms.values()}


def test_duckdb_answers_501(client_duckdb, admin_headers):
    responses = [
        client_duckdb.get("/api/memory/checks", headers=admin_headers),
        client_duckdb.get("/api/memory/checks/mchk_x", headers=admin_headers),
        client_duckdb.post("/api/memory/proposals/prop_x/evaluations", headers=admin_headers),
    ]
    assert [r.status_code for r in responses] == [501, 501, 501], [r.text for r in responses]
    assert {r.json()["error"] for r in responses} == {"requires_postgres_backend"}
