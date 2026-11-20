from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest

from src.observability.llm_context import LlmCallContext
from src.observability.llm_record import build_record

pytestmark = pytest.mark.pg

_USAGE = {"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 0, "cache_creation_tokens": 0}


def _row(*, workload, purpose, created_at, cost, session_id=None):
    row = build_record(
        kind="generation",
        context=LlmCallContext(workload=workload, purpose=purpose, session_id=session_id),
        provider="anthropic",
        upstream="anthropic",
        model_requested="claude-haiku-4-5",
        model_response=None,
        usage=_USAGE,
        latency_ms=7,
        status="ok",
        created_at=created_at,
    ).to_row()
    row["cost_usd"] = cost
    return row


@pytest.fixture
def now():
    return datetime.now(UTC)


@pytest.fixture
def stores(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import improvement_proposals_repo, llm_calls_repo, memory_checks_repo, memory_domains_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    return improvement_proposals_repo(), memory_checks_repo(), llm_calls_repo()


@pytest.fixture
def ledger(stores):
    return stores[2]


@pytest.fixture
def check_session(stores):
    proposals, checks, _ = stores
    proposal_id = proposals.create(
        action="create", subject="bench", payload={"statement": "Bench means is_bench.", "domain_ids": ["md_finance"]}
    )["id"]
    evaluation = checks.open_evaluation(
        proposal_id=proposal_id, trigger="proposal", runs_per_arm=3, margin=0.2, leased_by="w", lease_seconds=600
    )
    check = checks.create_check(
        question="Who is on bench?",
        expectations={
            "must_contain": ["is_bench"],
            "must_not_contain": [],
            "tables": [],
            "metrics": [],
            "expected_source": None,
        },
        runs_per_check=3,
        created_by="memory-check-runner",
        proposal_id=proposal_id,
    )
    run = checks.ensure_run(
        evaluation_id=evaluation["id"], check_id=check["id"], arm="candidate", role="proposal", overlay=None
    )
    checks.add_attempt(
        session_id="sess_check_1",
        run_id=run["id"],
        evaluation_id=evaluation["id"],
        check_id=check["id"],
        arm="candidate",
        ordinal=1,
        proposal_ids=[proposal_id],
    )
    return "sess_check_1"


def test_spend_counts_only_todays_check_purposes(ledger, now):
    from src.corporate_memory import check_budget

    midnight = check_budget.day_start(now)
    ledger.insert_batch(
        [
            _row(workload="corporate_memory", purpose="memory_check_run", created_at=now, cost=0.4),
            _row(workload="corporate_memory", purpose="memory_check_draft", created_at=now, cost=0.1),
            _row(workload="corporate_memory", purpose="memory_improvement", created_at=now, cost=5),
            _row(workload="agent_api", purpose="completion", created_at=now, cost=5),
            _row(
                workload="corporate_memory",
                purpose="memory_check_run",
                created_at=midnight - timedelta(days=365),
                cost=7,
            ),
        ]
    )
    assert check_budget.spent_today(now) == pytest.approx(0.5)


def test_spend_counts_an_unlabelled_completion_of_a_check_session_once(ledger, check_session, now):
    from src.corporate_memory import check_budget

    ledger.insert_batch(
        [
            _row(workload="agent_api", purpose="completion", created_at=now, cost=0.3, session_id=check_session),
            _row(
                workload="corporate_memory",
                purpose="memory_check_run",
                created_at=now,
                cost=0.2,
                session_id=check_session,
            ),
            _row(workload="agent_api", purpose="completion", created_at=now, cost=9, session_id="sess_other"),
            _row(workload="agent_api", purpose="completion", created_at=now, cost=9),
        ]
    )
    assert check_budget.spent_today(now) == pytest.approx(0.5)


def test_no_check_has_room_when_the_budget_is_zero(ledger, now):
    from src.corporate_memory import check_budget

    assert not check_budget.CheckBudget({"check_daily_budget_usd": 0}).has_room()
    assert not check_budget.CheckBudget({}).has_room()


def test_no_check_has_room_when_the_ledger_cannot_be_read(monkeypatch, now):
    from src.corporate_memory import check_budget

    def boom(**_):
        raise RuntimeError("db down")

    monkeypatch.setattr(check_budget, "_cost_since", boom)
    assert not check_budget.CheckBudget({"check_daily_budget_usd": 5.0}).has_room()


def test_concurrent_attempts_reserve_atomically(ledger, monkeypatch):
    from src.corporate_memory import check_budget

    monkeypatch.setattr(check_budget, "DEFAULT_ATTEMPT_ESTIMATE_USD", 0.25)
    budget = check_budget.CheckBudget({"check_daily_budget_usd": 1.0})
    tried = threading.Barrier(9, timeout=30)
    release = threading.Event()
    granted: list[bool] = []
    lock = threading.Lock()

    def worker():
        with budget.attempt() as ok:
            with lock:
                granted.append(ok)
            tried.wait()
            if ok:
                release.wait(30)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    tried.wait()
    release.set()
    for thread in threads:
        thread.join(30)
    assert sorted(granted) == [False] * 4 + [True] * 4
    assert budget.has_room()


def test_a_finished_attempt_holds_its_estimate_until_its_cost_reaches_the_ledger(stores, check_session, now, monkeypatch):
    from src.corporate_memory import check_budget

    _, checks, ledger = stores
    monkeypatch.setattr(check_budget, "DEFAULT_ATTEMPT_ESTIMATE_USD", 0.25)
    config = {"check_daily_budget_usd": 0.45}
    checks.finish_attempt(check_session, status="passed", detail={}, cost_usd=0.0)
    assert not check_budget.CheckBudget(config).has_room()
    ledger.insert_batch([_row(workload="chat", purpose="chat_turn", created_at=now, cost=0.2, session_id=check_session)])
    assert check_budget.CheckBudget(config).has_room()


def test_an_attempt_is_estimated_at_the_dearest_finished_session_plus_the_dearest_grade(stores, check_session, now):
    from src.corporate_memory import check_budget

    _, checks, ledger = stores
    ledger.insert_batch(
        [
            _row(workload="chat", purpose="chat_turn", created_at=now, cost=0.3, session_id=check_session),
            _row(workload="chat", purpose="chat_turn", created_at=now, cost=0.2, session_id=check_session),
            _row(workload="corporate_memory", purpose="memory_check_grade", created_at=now, cost=0.05),
        ]
    )
    assert check_budget.attempt_estimate(now) == check_budget.DEFAULT_ATTEMPT_ESTIMATE_USD
    checks.finish_attempt(check_session, status="passed", detail={}, cost_usd=0.5)
    assert check_budget.attempt_estimate(now) == pytest.approx(0.55)


def _finished_evaluation(stores, *, name, cost, reason):
    proposals, checks, _ = stores
    proposal_id = proposals.create(
        action="create", subject=name, payload={"statement": f"{name} is known.", "domain_ids": ["md_finance"]}
    )["id"]
    evaluation = checks.open_evaluation(
        proposal_id=proposal_id, trigger="proposal", runs_per_arm=3, margin=0.2, leased_by="w", lease_seconds=600
    )
    check = checks.create_check(
        question=f"What is {name}?",
        expectations={"must_contain": [name], "must_not_contain": [], "tables": [], "metrics": [], "expected_source": None},
        runs_per_check=3,
        created_by="memory-check-runner",
        proposal_id=proposal_id,
    )
    run = checks.ensure_run(
        evaluation_id=evaluation["id"], check_id=check["id"], arm="candidate", role="proposal", overlay=None
    )
    checks.add_attempt(
        session_id=f"sess_{name}",
        run_id=run["id"],
        evaluation_id=evaluation["id"],
        check_id=check["id"],
        arm="candidate",
        ordinal=1,
        proposal_ids=[proposal_id],
    )
    checks.close_evaluation(
        evaluation["id"], status="unverified", reason=reason, baseline_rate=None, candidate_rate=None, cost_usd=cost
    )


def test_recovery_counts_an_evaluation_at_the_mean_cost_of_recent_ones_when_measured(stores, now, monkeypatch):
    from app import switches
    from src.corporate_memory import check_budget, check_recovery
    from src.corporate_memory.checks import BUDGET_REASON

    config = {"check_daily_budget_usd": 5.0, "check_runs_per_arm": 3}
    measured = {"on": True}
    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: measured["on"] if name == check_recovery.MEASURED_ESTIMATE_SWITCH else real(name),
    )
    monkeypatch.setattr(check_budget, "typical_attempt_cost", lambda _now: 0.2)
    assert check_recovery.evaluation_estimate(config, now) == pytest.approx(4.8)
    _finished_evaluation(stores, name="alpha", cost=1.0, reason="lift")
    _finished_evaluation(stores, name="beta", cost=2.0, reason="no_lift")
    _finished_evaluation(stores, name="gamma", cost=0.3, reason=BUDGET_REASON)
    _finished_evaluation(stores, name="delta", cost=0.0, reason="lift")
    assert check_recovery.evaluation_estimate(config, now) == pytest.approx(1.5)
    measured["on"] = False
    assert check_recovery.evaluation_estimate(config, now) == pytest.approx(4.8)
