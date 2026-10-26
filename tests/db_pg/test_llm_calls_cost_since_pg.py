from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.observability.llm_context import LlmCallContext
from src.observability.llm_record import build_record

pytestmark = pytest.mark.pg

REPO_ROOT = Path(__file__).resolve().parents[2]
_USAGE = {"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 0, "cache_creation_tokens": 0}


def _row(*, workload: str, purpose: str, created_at: datetime, cost: float) -> dict:
    row = build_record(
        kind="generation",
        context=LlmCallContext(workload=workload, purpose=purpose),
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
def repo(pg_engine_at_head):
    from src.repositories.llm_calls_pg import LlmCallsPgRepository

    return LlmCallsPgRepository(pg_engine_at_head)


def test_cost_since_sums_only_the_workload_and_purposes_inside_the_window(repo):
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    repo.insert_batch(
        [
            _row(
                workload="corporate_memory",
                purpose="memory_check_run",
                created_at=midnight + timedelta(hours=1),
                cost=0.4,
            ),
            _row(
                workload="corporate_memory",
                purpose="memory_check_draft",
                created_at=midnight + timedelta(hours=2),
                cost=0.1,
            ),
            _row(
                workload="corporate_memory",
                purpose="memory_improvement",
                created_at=midnight + timedelta(hours=3),
                cost=5,
            ),
            _row(workload="agent_api", purpose="completion", created_at=midnight + timedelta(hours=3), cost=5),
            _row(
                workload="corporate_memory",
                purpose="memory_check_run",
                created_at=midnight - timedelta(minutes=1),
                cost=7,
            ),
        ]
    )
    spent = repo.cost_usd_since(
        workload="corporate_memory", purposes=("memory_check_run", "memory_check_draft"), since=midnight
    )
    assert spent == pytest.approx(0.5)


def test_cost_since_with_no_matching_rows_is_zero(repo):
    assert (
        repo.cost_usd_since(workload="corporate_memory", purposes=("memory_check_run",), since=datetime.now(UTC)) == 0.0
    )
