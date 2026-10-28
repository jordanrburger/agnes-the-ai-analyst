from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from tests.db_pg.test_workflows_pg import (  # noqa: F401
    _activate,
    _artifacts_env,
    _running_run,
    _save,
    svc,
)

pytestmark = pytest.mark.pg_only


def _reserve(repo, run, n, *, to="+420111222333", max_per_day=20, cooldown=0, now=None):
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
        caller_id="+420999000111",
        brief="Ask",
        questions=["q"],
        language="en",
        payload_digest="sha256:x",
        plan={"payload": {}},
        conversation_limit_s=600,
        max_per_day=max_per_day,
        cooldown_minutes=cooldown,
        now=now or datetime.now(UTC),
    )


@pytest.fixture
def run(svc):  # noqa: F811
    return _running_run(_activate(_save(svc)))


def test_parallel_reservations_never_exceed_the_daily_cap(run):
    from src.repositories import voice_outbound_calls_repo

    repo = voice_outbound_calls_repo()
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda n: _reserve(repo, run, n, to=f"+42011100{n:04d}", max_per_day=3), range(8)))
    assert sum(1 for r in results if r.created) == 3
    assert {r.reason for r in results if not r.created} == {"daily_cap"}


def test_same_invocation_reserves_once_and_cooldown_blocks_the_same_number(run):
    from src.repositories import voice_outbound_calls_repo

    repo = voice_outbound_calls_repo()
    first = _reserve(repo, run, 1, cooldown=10)
    again = _reserve(repo, run, 1, cooldown=10)
    assert first.created and not again.created and again.row["id"] == first.row["id"]
    assert _reserve(repo, run, 2, cooldown=10).reason == "cooldown"
    later = _reserve(repo, run, 3, cooldown=10, now=datetime.now(UTC) + timedelta(minutes=11))
    assert later.created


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
        gemini_cost_usd=None,
        twilio_cost=None,
        twilio_currency=None,
        summary_cost_usd=None,
        cost_final=False,
    )
    assert published["state"] == "done"
    assert (
        repo.publish_result(
            row["id"],
            {"outcome": "failed"},
            state="done",
            now=now,
            gemini_cost_usd=None,
            twilio_cost=None,
            twilio_currency=None,
            summary_cost_usd=None,
            cost_final=False,
        )
        is None
    )
