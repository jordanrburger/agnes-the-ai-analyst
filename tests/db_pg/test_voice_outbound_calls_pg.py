from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest

from tests.db_pg.test_workflows_pg import (  # noqa: F401
    _activate,
    _artifacts_env,
    _running_run,
    _save,
    svc,
)

pytestmark = pytest.mark.pg_only


def NO_COSTS(row, conn=None):
    return None, None, None, None, False


def _reserve(repo, run, n, *, to="+420000000006", max_per_day=20, now=None):
    return repo.reserve(
        call_id=f"call{n}",
        correlation_id=f"corr{n}",
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        step_run_id=f"step{n}",
        invocation_id=f"inv{n}",
        invocation_key=f"key{n}",
        owner_user_id="owner",
        agent_id="agent",
        to_e164=to,
        caller_id="+420000000005",
        brief="Ask",
        questions=["q"],
        language="en",
        payload_digest="sha256:x",
        plan={"payload": {}},
        conversation_limit_s=600,
        max_per_day=max_per_day,
        now=now or datetime.now(UTC),
    )


@pytest.fixture
def run(svc):  # noqa: F811
    return _running_run(_activate(_save(svc)))


def test_parallel_reservations_never_exceed_the_daily_cap(run):
    from src.repositories import voice_outbound_calls_repo

    repo = voice_outbound_calls_repo()
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda n: _reserve(repo, run, n, to=f"+42000000{n:04d}", max_per_day=3), range(8)))
    assert sum(1 for r in results if r.created) == 3
    assert {r.reason for r in results if not r.created} == {"daily_cap"}


def test_same_invocation_reserves_once_and_the_same_number_may_be_reserved_again_at_once(run):
    from src.repositories import voice_outbound_calls_repo

    repo = voice_outbound_calls_repo()
    first = _reserve(repo, run, 1)
    again = _reserve(repo, run, 1)
    assert first.created and not again.created and again.row["id"] == first.row["id"]
    second = _reserve(repo, run, 2)
    assert second.created and second.row["to_e164"] == first.row["to_e164"]


def test_submit_is_claimed_once_and_states_never_regress(run):
    from src.repositories import voice_outbound_calls_repo

    repo = voice_outbound_calls_repo()
    row = _reserve(repo, run, 1).row
    now = datetime.now(UTC)
    assert repo.claim_submit(row["id"], now) is not None
    assert repo.claim_submit(row["id"], now) is None
    assert repo.submit_unknown(row["id"])["state"] == "placement_unknown"
    assert repo.bind_sid(row["id"], "CA" + "a" * 32)["state"] == "queued"
    assert repo.advance(row["id"], "in_progress", provider_status="in-progress", now=now)["state"] == "in_progress"
    assert repo.advance(row["id"], "ringing", provider_status="ringing", now=now) is None
    assert repo.advance(row["id"], "ended", provider_status="completed", now=now, call_seconds=30)["state"] == "ended"
    assert repo.advance(row["id"], "in_progress", provider_status="in-progress", now=now) is None
    published = repo.publish_result(
        row["id"],
        {"outcome": "answered"},
        state="done",
        now=now,
        resolve=NO_COSTS,
    )
    assert published["state"] == "done"
    assert (
        repo.publish_result(
            row["id"],
            {"outcome": "failed"},
            state="done",
            now=now,
            resolve=NO_COSTS,
        )
        is None
    )


def test_a_model_attempt_cannot_begin_once_the_result_is_published(run):
    from src.repositories import voice_outbound_calls_repo

    repo = voice_outbound_calls_repo()
    row = _reserve(repo, run, 1).row
    now = datetime.now(UTC)
    assert repo.begin_model_attempt(row["id"], now) is True
    repo.end_model_attempt(row["id"])
    assert repo.publish_result(row["id"], {"outcome": "unknown"}, state="done", now=now, resolve=NO_COSTS)
    assert repo.begin_model_attempt(row["id"], now) is False
    assert repo.get(row["id"])["model_attempts_started"] == 1
