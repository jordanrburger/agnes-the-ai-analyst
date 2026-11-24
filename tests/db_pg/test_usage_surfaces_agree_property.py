from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.services import usage_stats
from src.db import close_system_db
from src.repositories import usage_repo, usage_turns_repo

USERS = ("u1", "u2", "u3")
MODELS = ("claude-sonnet-5", "claude-haiku-4-5", "claude-haiku-5-5")
PERIODS = (1, 7, 30, 90)
USD = 1e-6
HOME_TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read", "cache_creation")

_turn = st.tuples(
    st.integers(0, 4),
    st.integers(0, 23),
    st.sampled_from(MODELS),
    st.integers(0, 120_000),
    st.integers(0, 5_000),
    st.booleans(),
    st.one_of(st.none(), st.integers(0, 2)),
)
_session = st.fixed_dictionaries(
    {
        "user": st.sampled_from((*USERS, None)),
        "days_ago": st.integers(0, 100),
        "hour": st.integers(0, 23),
        "length": st.integers(0, 4),
        "model": st.sampled_from(MODELS),
        "turns": st.lists(_turn, max_size=4),
        "recording": st.sampled_from(("full", "partial", "none")),
        "turn_user": st.sampled_from(("owner", "null")),
        "chat": st.sampled_from((None, "a", "b")),
        "prompts": st.integers(0, 4),
    }
)
_orphan = st.tuples(st.sampled_from(USERS), st.integers(0, 40), st.sampled_from(MODELS), st.integers(1, 9_000))


@pytest.fixture
def backend(state_backend, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "state").mkdir(exist_ok=True)
    close_system_db()
    yield state_backend
    close_system_db()


def _clear(backend: str) -> None:
    if backend == "pg":
        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            for table in ("usage_turn_days", "usage_turns", "usage_session_summary"):
                conn.execute(sa.text(f"DELETE FROM {table}"))
    else:
        from src.db import get_system_db

        get_system_db().execute("DELETE FROM usage_session_summary")


def _seed(backend: str, sessions: list[dict], orphans: list[tuple]) -> None:
    now = datetime.now(UTC) - timedelta(minutes=1)
    turns: list[dict] = []
    seen: set[str] = set()
    for n, s in enumerate(sessions):
        owner = s["user"] or "legacy"
        session_id = s["chat"] or f"s{n}"
        session_file = f"{owner}/chat-{session_id}.jsonl" if s["chat"] else f"{owner}/{session_id}.jsonl"
        if session_file in seen:
            continue
        seen.add(session_file)
        started = min(now, now - timedelta(days=s["days_ago"]) + timedelta(hours=s["hour"]))
        ended = min(now, started + timedelta(days=s["length"]))
        recorded = []
        for k, (offset, hour, model, input_tokens, output_tokens, placed, prompts) in enumerate(s["turns"]):
            at = min(ended, started + timedelta(days=min(offset, s["length"]), hours=hour))
            recorded.append(
                {
                    "session_file": f"chat-{session_id}.jsonl" if s["chat"] else session_file,
                    "session_id": session_id,
                    "user_id": s["user"] if s["turn_user"] == "owner" else None,
                    "turn_uuid": f"{session_file}#{k}",
                    "model": model,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "occurred_at": at if placed else None,
                    "prompts": prompts,
                }
            )
        input_total = sum(t["input_tokens"] for t in recorded)
        output_total = sum(t["output_tokens"] for t in recorded)
        if s["recording"] == "partial":
            input_total += 777
        usage_repo().upsert_summary(
            {
                "session_file": session_file,
                "session_id": session_id,
                "username": owner,
                "user_id": s["user"],
                "started_at": started,
                "ended_at": ended,
                "user_messages": s["prompts"],
                "primary_model": s["model"],
                "input_tokens": input_total,
                "output_tokens": output_total,
            },
            processor_version=13,
        )
        if s["recording"] != "none":
            turns.extend(recorded)
    for k, (user, days_ago, model, tokens) in enumerate(orphans):
        turns.append(
            {
                "session_file": f"{user}/orphan-{k}.jsonl",
                "user_id": user,
                "turn_uuid": f"orphan-{k}",
                "model": model,
                "input_tokens": tokens,
                "occurred_at": now - timedelta(days=days_ago),
            }
        )
    if backend == "pg" and turns:
        usage_turns_repo().insert_batch(turns)


def _assert_surfaces_agree() -> dict:
    repo = usage_repo()
    seen = {}
    for period in PERIODS:
        since = usage_stats.period_start(period)
        board = {r["user_id"]: r for r in repo.summary_active_days_by_user(since)}
        usage = usage_stats.usage_by_user(list(USERS), since)
        for user in USERS:
            strip = repo.summary_active_days_by_user(since, user_id=user)
            strip_tokens = strip[0]["tokens"] if strip else 0
            view = usage_stats.tokens_view(user, period)
            assert view["total"] == strip_tokens == board.get(user, {"tokens": 0})["tokens"], (user, period)
            assert view["total"] == sum(d["total"] for d in view["daily"]) == sum(m["total"] for m in view["by_model"])
            assert view["sessions"] == (strip[0]["sessions"] if strip else 0), (user, period)
            mine = usage_stats.summed_cost([usage[user]])
            assert mine == pytest.approx(view["cost_usd"], abs=USD)
            assert usage_stats.cost_usd_for_user(user, period) == pytest.approx(view["cost_usd"], abs=USD)
            prompts = strip[0]["prompts"] if strip else 0
            by_day = repo.summary_activity_by_day(user, since)
            assert prompts == sum(d["prompts"] for d in by_day) == usage[user]["prompts"], (user, period)
            assert prompts == board.get(user, {"prompts": 0})["prompts"], (user, period)
            home = repo.home_stats(user, user, since)
            assert sum(home[k] for k in HOME_TOKEN_KEYS) == view["total"], (user, period)
            assert (home["sessions"], home["prompts"]) == (view["sessions"], prompts), (user, period)
            seen[user, period] = view, by_day
        instance = usage_stats.cost_usd_for_user(None, period)
        assert instance == pytest.approx(usage_stats.summed_cost(usage.values()), abs=USD * len(USERS))
    return seen


def _drop_rollup() -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_turn_days"))


@settings(
    max_examples=int(os.environ.get("AGNES_PROPERTY_EXAMPLES", "25")),
    deadline=None,
    database=None,
    derandomize=bool(os.environ.get("CI")),
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(sessions=st.lists(_session, max_size=6), orphans=st.lists(_orphan, max_size=2))
def test_every_surface_reports_the_same_tokens_and_cost(backend, sessions, orphans):
    _clear(backend)
    _seed(backend, sessions, orphans)
    rolled_up = _assert_surfaces_agree()
    if backend == "pg":
        _drop_rollup()
        assert _assert_surfaces_agree() == rolled_up
        usage_turns_repo().rebuild_turn_days()
        assert _assert_surfaces_agree() == rolled_up


def test_a_straddling_session_is_priced_per_model_from_its_turns(backend):
    if backend != "pg":
        pytest.skip("turns are recorded on Postgres only")
    today = usage_stats.period_start(1)
    started = today - timedelta(days=3) + timedelta(hours=10)
    turns = [
        (started, MODELS[0], 1_000, 0),
        (today, MODELS[0], 2_000, 100),
        (today, MODELS[1], 3_000, 0),
    ]
    _clear(backend)
    usage_repo().upsert_summary(
        {
            "session_file": "u1/s.jsonl",
            "session_id": "s",
            "username": "u1",
            "user_id": "u1",
            "started_at": started,
            "ended_at": today,
            "user_messages": 1,
            "primary_model": MODELS[0],
            "input_tokens": 6_000,
            "output_tokens": 100,
        },
        processor_version=13,
    )
    usage_turns_repo().insert_batch(
        [
            {
                "session_file": "u1/s.jsonl",
                "session_id": "s",
                "user_id": "u1",
                "turn_uuid": f"t{k}",
                "model": model,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "occurred_at": at,
            }
            for k, (at, model, input_tokens, output_tokens) in enumerate(turns)
        ]
    )

    def tokens(input_tokens, output_tokens=0):
        return {"input": input_tokens, "output": output_tokens, "cache_read": 0, "cache_creation": 0}

    want = {
        1: {MODELS[0]: tokens(2_000, 100), MODELS[1]: tokens(3_000)},
        7: {MODELS[0]: tokens(3_000, 100), MODELS[1]: tokens(3_000)},
    }
    for rollup in (True, False):
        if not rollup:
            _drop_rollup()
        for period, by_model in want.items():
            view = usage_stats.tokens_view("u1", period)
            assert {r["model"]: {k: r[k] for k in usage_stats.TOKEN_KEYS} for r in view["by_model"]} == by_model
            cost = sum(usage_stats.price(model, counts) for model, counts in by_model.items())
            assert view["cost_usd"] == pytest.approx(cost, abs=USD), (rollup, period)
            assert view["tokens_source"] == "turns"


def test_home_counts_the_turns_inside_its_window(backend):
    if backend != "pg":
        pytest.skip("turns are recorded on Postgres only")
    since = usage_stats.period_start(2) + timedelta(hours=12)
    _clear(backend)
    sessions = {
        "resumed": (
            since - timedelta(days=20),
            [(since - timedelta(days=20), 1_000, 1), (since + timedelta(hours=1), 70, 2)],
        ),
        "straddling": (
            since - timedelta(hours=3),
            [(since - timedelta(hours=1), 500, 1), (since + timedelta(hours=13), 9, 1)],
        ),
        "partial": (since + timedelta(hours=1), [(since + timedelta(hours=2), 40_000, 1)]),
    }
    for name, (started, turns) in sessions.items():
        usage_repo().upsert_summary(
            {
                "session_file": f"u1/{name}.jsonl",
                "session_id": name,
                "username": "u1",
                "user_id": "u1",
                "started_at": started,
                "ended_at": turns[-1][0],
                "user_messages": 50,
                "primary_model": MODELS[0],
                "input_tokens": sum(t[1] for t in turns) + (1 if name == "partial" else 0),
            },
            processor_version=13,
        )
        usage_turns_repo().insert_batch(
            [
                {
                    "session_file": f"u1/{name}.jsonl",
                    "session_id": name,
                    "user_id": "u1",
                    "turn_uuid": f"{name}#{k}",
                    "model": MODELS[0],
                    "input_tokens": input_tokens,
                    "occurred_at": at,
                    "prompts": prompts,
                }
                for k, (at, input_tokens, prompts) in enumerate(turns)
            ]
        )
    for rollup in (True, False):
        if not rollup:
            _drop_rollup()
        home = usage_repo().home_stats("u1", "u1", since)
        assert (home["sessions"], home["prompts"], home["input_tokens"]) == (3, 53, 40_080), rollup
