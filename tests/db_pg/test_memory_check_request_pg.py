from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import pytest
import yaml

from src.corporate_memory import checks

pytestmark = pytest.mark.pg


def _write_overlay(tmp_path, block: dict) -> None:
    import app.instance_config as ic

    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "instance.yaml").write_text(yaml.safe_dump({"corporate_memory_v2": block}))
    ic.reset_cache()


class World:
    def drafted(self, n: int) -> list[dict]:
        from src.repositories import improvement_proposals_repo

        repo = improvement_proposals_repo()
        return [
            repo.create(
                action="create",
                subject="bench",
                payload={"statement": f"Bench statement {i}.", "domain_ids": ["d1"], "scope": "all"},
            )
            for i in range(n)
        ]

    def rejected(self, n: int) -> list[dict]:
        from src.corporate_memory.review import decide

        proposals = self.drafted(n)
        for proposal in proposals:
            decide(proposal["id"], decision="reject", actor_id="admin1")
        return proposals

    def finish_unverified(self, proposal_id: str, *, reason: str) -> None:
        from src.repositories import improvement_proposals_repo, memory_checks_repo

        proposals, evaluations = improvement_proposals_repo(), memory_checks_repo()
        proposals.claim_for_evaluation(limit=10, proposal_ids=[proposal_id])
        evaluation = evaluations.open_evaluation(
            proposal_id=proposal_id,
            trigger="proposal",
            runs_per_arm=2,
            margin=0.5,
            leased_by="done",
            lease_seconds=420,
            attempt_count=evaluations.evaluation_count(proposal_id, reader=MemoryReader.organisation()) + 1,
        )
        evaluations.close_evaluation(
            evaluation["id"], status="unverified", reason=reason, baseline_rate=None, candidate_rate=None, cost_usd=0.0
        )
        proposals.finish_evaluation(proposal_id, status="unverified")

    def job(self, job_id: str) -> dict:
        from src.repositories import jobs_repo

        return jobs_repo().get(job_id)

    def jobs_of_kind(self, kind: str) -> list[dict]:
        from src.repositories import jobs_repo

        return jobs_repo().list(kind=kind)


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    import app.instance_config as ic

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("STATE_DIR", raising=False)
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    _write_overlay(tmp_path, {"enabled": True, "check_daily_budget_usd": 5})
    yield World()
    ic.reset_cache()


def test_drafted_proposals_are_queued_in_one_prioritised_job(world):
    first, second = world.drafted(2)
    expected = sorted([first["id"], second["id"]])
    out = checks.request_memory_checks([second["id"], first["id"], "prop_missing"])
    assert out["status"] == "queued"
    assert out["proposal_ids"] == expected
    assert out["skipped"] == ["prop_missing"]
    job = world.job(out["job_id"])
    assert job["kind"] == "corporate-memory-check"
    assert job["priority"] > 0
    assert job["payload_json"] == {"proposal_ids": expected}


def test_a_repeat_request_reuses_the_queued_job_and_a_requeued_proposal_gets_a_new_one(world):
    proposal = world.drafted(1)[0]
    first = checks.request_memory_checks([proposal["id"]])
    assert checks.request_memory_checks([proposal["id"]])["job_id"] == first["job_id"]
    world.finish_unverified(proposal["id"], reason="error")
    again = checks.request_memory_checks([proposal["id"]])
    assert again["status"] == "queued"
    assert again["job_id"] != first["job_id"]


def test_nothing_eligible_queues_nothing(world):
    rejected = world.rejected(1)[0]
    out = checks.request_memory_checks([rejected["id"]])
    assert out == {"status": "none", "proposal_ids": [], "skipped": [rejected["id"]]}
    assert world.jobs_of_kind("corporate-memory-check") == []


def test_an_unreachable_database_returns_error_and_never_raises(world, monkeypatch):
    from src import db_pg

    monkeypatch.setenv("AGNES_DB_URL", "postgresql://agnes@127.0.0.1:1/agnes")
    db_pg.dispose()
    out = checks.request_memory_checks(["prop_1"])
    assert out == {"status": "error", "reason": "internal_error", "proposal_ids": ["prop_1"]}
