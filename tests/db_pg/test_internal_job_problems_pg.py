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


def _items(env) -> list[dict]:
    from app.services.service_problems import KIND

    items = env["client"].get("/api/notifications", headers=env["admin"]).json()["items"]
    return [i for i in items if i["kind"] == KIND and str(i.get("target_id", "")).startswith("internal-job:")]


def _open(env) -> list[str]:
    return sorted(i["target_id"] for i in _items(env) if not i["resolved_at"])


PACKAGING = "internal-job:knowledge-packaging"
GRAPH = "internal-job:graph-record-reconcile"


def test_a_failing_job_opens_one_problem_and_the_next_success_closes_it(env, monkeypatch):
    broken = {"built": [], "skipped": ["col_a"], "errors": [{"corpus_id": "col_b", "error": "disk full"}]}
    _run("knowledge-packaging", monkeypatch, handler_result=broken)
    _run("knowledge-packaging", monkeypatch, raises=RuntimeError("pass\x1b[0m blew up"))
    _run("knowledge-packaging", monkeypatch, handler_result=broken)
    assert _open(env) == [PACKAGING]
    assert len(_items(env)) == 1
    assert "col_b: disk full" in _items(env)[0]["body"]

    _run("knowledge-packaging", monkeypatch, handler_result={"skipped": "lock_held"})
    assert _open(env) == [PACKAGING]

    _run("graph-record-reconcile", monkeypatch, raises=RuntimeError("reconcile blew up"))
    partial = {"status": "ran", "kinds": [{"kind": "table", "status": "error"}, {"kind": "metric", "status": "ok"}]}
    _run("graph-record-reconcile", monkeypatch, handler_result=partial)
    assert _open(env) == [GRAPH, PACKAGING]

    _run("knowledge-packaging", monkeypatch, handler_result={"built": [], "skipped": ["col_a"], "errors": []})
    assert _open(env) == [GRAPH]

    clean = {
        "status": "ran",
        "kinds": [{"kind": "table", "status": "ok"}, {"kind": "organisation", "status": "skipped"}],
    }
    _run("graph-record-reconcile", monkeypatch, handler_result=clean)
    assert _open(env) == []


def test_a_business_outcome_is_not_a_failure_but_an_execution_counter_is(env):
    from app.services.internal_job_problems import report_outcome

    report_outcome("corporate-memory-recheck", result={"status": "ok", "failing": 2, "flaky": 1})
    assert _open(env) == []
    report_outcome("corporate-memory-check", result={"status": "ok", "failed": 1})
    assert _open(env) == ["internal-job:corporate-memory-check"]
    report_outcome("corporate-memory-check", result={"status": "skipped", "reason": "another check run is in progress"})
    assert _open(env) == ["internal-job:corporate-memory-check"]
    report_outcome("corporate-memory-check", result={"status": "ok", "failed": 0, "finished": 2})
    assert _open(env) == []


def test_a_job_outside_the_list_raises_nothing(env, monkeypatch):
    _run("jobs-prune", monkeypatch, raises=RuntimeError("boom"))
    assert _items(env) == []


def test_the_digest_pass_reports_failed_digests_but_not_deferred_ones(env, monkeypatch):
    client, admin = env["client"], env["admin"]
    deferred = {
        "generated": [],
        "stale": [{"slug": "weekly", "reason": "deferred: pass deadline exceeded"}],
        "errors": [],
    }
    monkeypatch.setattr("src.knowledge_digests.run_digest_pass", lambda: deferred)
    assert client.post("/api/admin/run-knowledge-digests", headers=admin).status_code == 200
    assert _open(env) == []

    empty = {"generated": [], "stale": [{"slug": "weekly", "reason": "LLM returned empty digest"}], "errors": []}
    monkeypatch.setattr("src.knowledge_digests.run_digest_pass", lambda: empty)
    assert client.post("/api/admin/run-knowledge-digests", headers=admin).status_code == 200
    assert _open(env) == ["internal-job:knowledge-digests"]

    others_fine = {**deferred, "generated": ["monthly"]}
    monkeypatch.setattr("src.knowledge_digests.run_digest_pass", lambda: others_fine)
    assert client.post("/api/admin/run-knowledge-digests", headers=admin).status_code == 200
    assert _open(env) == ["internal-job:knowledge-digests"]

    no_llm = {
        "generated": [],
        "stale": [{"slug": s, "reason": "LLM not configured: no ai block"} for s in ("weekly", "monthly")],
        "errors": [{"slug": "*", "error": "llm_unconfigured: no ai block"}],
    }
    monkeypatch.setattr("src.knowledge_digests.run_digest_pass", lambda: no_llm)
    assert client.post("/api/admin/run-knowledge-digests", headers=admin).status_code == 200
    [item] = [i for i in _items(env) if not i["resolved_at"]]
    assert "llm_unconfigured" in item["body"] and "weekly" not in item["body"] and "monthly" not in item["body"]

    monkeypatch.setattr("src.knowledge_digests.run_digest_pass", lambda: {"generated": ["weekly"], "errors": []})
    assert client.post("/api/admin/run-knowledge-digests", headers=admin).status_code == 200
    assert _open(env) == []


def test_a_job_finished_during_the_shutdown_drain_is_reported_even_when_another_outlasts_it(env, monkeypatch):
    import time

    from app.worker import runtime
    from src.repositories import jobs_repo, service_problem_posts_repo

    sent: list[dict] = []
    monkeypatch.setattr("app.services.sync_notifier._alert_webhook_url", lambda: "https://hooks.example/alerts")
    monkeypatch.setattr("app.services.service_problems._send", lambda url, payload: sent.append(payload) or True)
    repo = jobs_repo()
    claimed = []
    for kind in ("knowledge-packaging", "graph-record-reconcile", "corpus-chunks-embed"):
        repo.enqueue(kind, {}, max_attempts=1, idempotency_key=kind)
        claimed.append(repo.claim_next(kinds=[kind], worker_id="test"))
    statuses_when_reported: list[dict[str, str]] = []
    real_report = runtime.report_internal_outcome

    def report(kind_name, **outcome):
        statuses_when_reported.append({job["kind"]: repo.get(job["id"])["status"] for job in claimed})
        real_report(kind_name, **outcome)

    monkeypatch.setattr(runtime, "report_internal_outcome", report)
    broken = {"built": [], "errors": [{"corpus_id": "col_b", "error": "disk full"}]}

    async def drain():
        loop = asyncio.get_running_loop()
        entries = {}
        for job, result in zip(claimed, (broken, {"status": "ran", "kinds": []}, None), strict=True):
            future = loop.create_future()
            if result is not None:
                future.set_result(result)
            entries[job["id"]] = runtime._InFlightJob(
                job_id=job["id"],
                kind_name=job["kind"],
                worker_id="test",
                lease_token=job["lease_token"],
                retry_in_seconds=None,
                handler_future=future,
                hb_task=asyncio.create_task(asyncio.Event().wait()),
                lane="light",
                started_at=time.monotonic(),
            )
        await runtime._drain_in_flight(entries, "test", budget_s=0.5)

    asyncio.run(drain())
    finished = {"knowledge-packaging": "done", "graph-record-reconcile": "done", "corpus-chunks-embed": "running"}
    assert statuses_when_reported == [finished, finished]
    assert _open(env) == [PACKAGING]
    assert sent == []
    assert service_problem_posts_repo().last_queued_at(
        PACKAGING, ["service_problem:internal-job:knowledge-packaging:failing"]
    )
