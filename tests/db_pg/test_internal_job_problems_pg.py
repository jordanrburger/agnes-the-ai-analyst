from __future__ import annotations

import asyncio

import pytest

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    from app.worker.kinds import register_all_kinds

    register_all_kinds()
    monkeypatch.setattr("app.services.sync_notifier._alert_webhook_url", lambda: None)
    return {
        "client": seeded_app_both["client"],
        "admin": {"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
    }


def _run(kind_name: str, monkeypatch, handler_result=None, raises: Exception | None = None) -> None:
    from app.worker import runtime
    from app.worker.registry import JOB_KINDS
    from src.repositories import jobs_repo

    kind = JOB_KINDS[kind_name]

    def handler(payload):
        if raises is not None:
            raise raises
        return handler_result

    monkeypatch.setattr(kind, "handler", handler)
    jobs_repo().enqueue(kind_name, {}, max_attempts=1, idempotency_key=kind_name)
    job = jobs_repo().claim_next(kinds=[kind_name], worker_id="test")
    assert job is not None
    asyncio.run(runtime._run_one(job, kind, "test", {}))


def _problems(env) -> list[dict]:
    from app.services.service_problems import KIND

    items = env["client"].get("/api/notifications", headers=env["admin"]).json()["items"]
    return sorted(
        (i for i in items if i["kind"] == KIND and str(i.get("target_id", "")).startswith("internal-job:")),
        key=lambda i: i["title"],
    )


def _open(env) -> list[str]:
    return [i["title"] for i in _problems(env) if not i["resolved_at"]]


def test_a_failing_job_opens_one_problem_and_the_next_success_closes_it(env, monkeypatch):
    broken = {"built": [], "skipped": ["col_a"], "errors": [{"corpus_id": "col_b", "error": "disk full"}]}
    _run("knowledge-packaging", monkeypatch, handler_result=broken)
    _run("knowledge-packaging", monkeypatch, handler_result=broken)
    assert _open(env) == ["Knowledge packaging: The last run finished with 1 error"]
    assert "col_b: disk full" in _problems(env)[0]["body"]

    _run("knowledge-packaging", monkeypatch, handler_result={"skipped": "lock_held"})
    assert len(_open(env)) == 1

    _run("graph-record-reconcile", monkeypatch, raises=RuntimeError("reconcile\x1b[0m blew up"))
    assert _open(env) == [
        "Knowledge graph record reconcile: The last run failed",
        "Knowledge packaging: The last run finished with 1 error",
    ]

    _run("knowledge-packaging", monkeypatch, handler_result={"built": [], "skipped": ["col_a"], "errors": []})
    assert _open(env) == ["Knowledge graph record reconcile: The last run failed"]

    _run("graph-record-reconcile", monkeypatch, handler_result={"status": "ran", "kinds": []})
    assert _open(env) == []


def test_a_job_outside_the_list_raises_nothing(env, monkeypatch):
    _run("jobs-prune", monkeypatch, raises=RuntimeError("boom"))
    assert _problems(env) == []


def test_the_digest_pass_reports_its_errors_and_clears_them(env, monkeypatch):
    client, admin = env["client"], env["admin"]
    failing = {"generated": [], "skipped": [], "stale": [], "errors": [{"slug": "weekly", "error": "llm timeout"}]}
    monkeypatch.setattr("src.knowledge_digests.run_digest_pass", lambda: failing)
    assert client.post("/api/admin/run-knowledge-digests", headers=admin).status_code == 200
    assert _open(env) == ["Knowledge digests: The last run finished with 1 error"]

    monkeypatch.setattr("src.knowledge_digests.run_digest_pass", lambda: {"generated": ["weekly"], "errors": []})
    assert client.post("/api/admin/run-knowledge-digests", headers=admin).status_code == 200
    assert _open(env) == []
