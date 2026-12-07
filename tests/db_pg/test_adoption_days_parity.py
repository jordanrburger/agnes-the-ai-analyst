from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.api import admin_adoption as adoption
from src.repositories import audit_repo, usage_days_repo, usage_repo, users_repo
from src.repositories.usage_days_pg import BACKLOG_LIMIT, FAMILIES, UsageDaysPgRepository
from tests.db_pg._schema_replay import url_string
from tests.db_pg.test_usage_surfaces_agree_property import MODELS, _seed

ADMIN = {"id": "admin", "email": "admin@example.com", "role": "admin"}
USD = 1e-5
READS = {
    "activity": ("token_sums", "activity_by_day"),
    "sessions": ("adoption_kpis", "adoption_top_users", "adoption_sessions_series", "adoption_session_days"),
    "events": ("adoption_kpis", "adoption_events_series"),
}

SESSIONS = [
    {
        "user": "u1",
        "days_ago": 0,
        "hour": 1,
        "length": 0,
        "model": MODELS[0],
        "chat": None,
        "prompts": 3,
        "recording": "full",
        "turn_user": "owner",
        "turns": [(0, 0, MODELS[0], 4_000, 300, True, 1), (0, 0, MODELS[1], 900, 20, True, 2)],
    },
    {
        "user": "u1",
        "days_ago": 6,
        "hour": 5,
        "length": 3,
        "model": MODELS[1],
        "chat": None,
        "prompts": 2,
        "recording": "full",
        "turn_user": "owner",
        "turns": [
            (0, 2, MODELS[1], 7_000, 50, True, 1),
            (2, 4, MODELS[2], 2_000, 10, True, None),
            (3, 1, MODELS[0], 1_500, 5, False, 1),
        ],
    },
    {
        "user": "u2",
        "days_ago": 2,
        "hour": 3,
        "length": 1,
        "model": MODELS[2],
        "chat": None,
        "prompts": 4,
        "recording": "partial",
        "turn_user": "owner",
        "turns": [(0, 1, MODELS[2], 3_000, 40, True, 2), (1, 2, MODELS[0], 800, 8, True, 1)],
    },
    {
        "user": "u2",
        "days_ago": 9,
        "hour": 2,
        "length": 0,
        "model": MODELS[0],
        "chat": "a",
        "prompts": 1,
        "recording": "full",
        "turn_user": "owner",
        "turns": [(0, 3, MODELS[0], 1_200, 30, True, 1)],
    },
    {
        "user": "u3",
        "days_ago": 9,
        "hour": 4,
        "length": 0,
        "model": MODELS[0],
        "chat": "a",
        "prompts": 2,
        "recording": "full",
        "turn_user": "null",
        "turns": [(0, 4, MODELS[1], 600, 6, True, 1)],
    },
    {
        "user": "u3",
        "days_ago": 20,
        "hour": 6,
        "length": 2,
        "model": MODELS[1],
        "chat": None,
        "prompts": 5,
        "recording": "none",
        "turn_user": "owner",
        "turns": [(0, 1, MODELS[1], 9_000, 90, True, 1)],
    },
    {
        "user": None,
        "days_ago": 4,
        "hour": 8,
        "length": 0,
        "model": MODELS[0],
        "chat": None,
        "prompts": 2,
        "recording": "none",
        "turn_user": "owner",
        "turns": [],
    },
    {
        "user": "u1",
        "days_ago": 35,
        "hour": 9,
        "length": 30,
        "model": MODELS[2],
        "chat": "b",
        "prompts": 6,
        "recording": "full",
        "turn_user": "owner",
        "turns": [(0, 1, MODELS[2], 5_000, 70, True, 2), (4, 2, MODELS[2], 6_000, 60, True, 1)],
    },
]
ORPHANS = [("u2", 3, MODELS[1], 4_400), ("u3", 12, MODELS[0], 2_200)]


@pytest.fixture
def engine(pg_engine_with_schema, monkeypatch, tmp_path) -> Iterator[sa.Engine]:
    import src.db_pg as db_pg

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", url_string(pg_engine_with_schema))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setattr(adoption, "switch_value", lambda name: True)
    db_pg.dispose()
    yield db_pg.get_engine()
    db_pg.dispose()


def _summary(session_file: str, user_id: str | None, username: str, days_ago: int, **over) -> dict:
    started = datetime.now(UTC) - timedelta(days=days_ago, minutes=3)
    return {
        "session_file": session_file,
        "session_id": session_file.rsplit("/", 1)[-1].removesuffix(".jsonl"),
        "username": username,
        "user_id": user_id,
        "started_at": started,
        "ended_at": started + timedelta(minutes=1),
        "user_messages": 3,
        "primary_model": MODELS[0],
        "input_tokens": 2_000,
        "output_tokens": 20,
        **over,
    }


def _populate(engine) -> None:
    for uid in ("u1", "u2", "u3"):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=uid.upper())
    _seed("pg", SESSIONS, ORPHANS)
    for row in (
        _summary("u1/legacy.jsonl", None, "u1", 1, active_seconds=11),
        _summary("ghost/legacy.jsonl", None, "ghost", 5, active_seconds=13, primary_model="mystery-model"),
        _summary("u2/syn.jsonl", "u2", "u2", 1, primary_model="<synthetic>", tool_calls=0, active_seconds=0),
        _summary("u3/odd.jsonl", "u3", "u3", 3, primary_model="gpt-unknown", active_seconds=17),
    ):
        usage_repo().upsert_summary(row, processor_version=13)
    now = datetime.now(UTC) - timedelta(minutes=2)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE usage_session_summary SET active_seconds = 100 + length(session_file) * 7 + "
                "CAST(EXTRACT(DAY FROM started_at) AS int), wall_seconds = 400, tool_calls = 2, mcp_calls = 1 "
                "WHERE active_seconds IS NULL OR active_seconds = 0 AND primary_model <> '<synthetic>'"
            )
        )
        for n in range(15):
            conn.execute(
                sa.text(
                    "INSERT INTO usage_events (id, session_id, session_file, username, event_type, source, "
                    "occurred_at, processor_version, user_id, skill_name) "
                    "VALUES (:id, 's', 's.jsonl', :who, 'tool_use', 'claude_code', :at, 1, :uid, :skill)"
                ),
                {
                    "id": f"ev{n}",
                    "who": ("u1", "u2", "ghost")[n % 3],
                    "uid": None if n % 3 == 2 else ("u1", "u2")[n % 3],
                    "at": now - timedelta(days=n * 2),
                    "skill": ("alpha", None, "beta")[n % 3],
                },
            )
    for uid, ip, client in (("u1", "8.8.8.8", None), ("u2", "10.0.0.1", "claude_ai"), ("u4", "1.1.1.1", None)):
        audit_repo().log(user_id=uid, action="mcp.tool_call", params={"client": client}, client_ip=ip)


def _build_tables() -> None:
    repo = usage_days_repo()
    for _ in range(50):
        left = repo.apply_pending()["left"]
        if left == 0:
            break
    for _ in range(20):
        if repo.backfill_step(20.0) == {"complete": True}:
            break
    assert all(repo.ready(family) for family in FAMILIES)
    for family in FAMILIES:
        assert repo.compare(family) == [], family


def _set_complete(engine, families, complete: bool) -> None:
    with engine.begin() as conn:
        for family in families:
            UsageDaysPgRepository._set_state(conn, family, complete, None)


def _body(response) -> dict:
    async def read() -> bytes:
        return b"".join([chunk async for chunk in response.body_iterator])

    return json.loads(asyncio.run(read()))


def _report(by: str, since_days: int = 45, limit: int = 10_000, after: str | None = None) -> dict:
    since = datetime.now(UTC).date() - timedelta(days=since_days)
    return _body(adoption.adoption_usage(since=since, until=None, by=by, limit=limit, after=after, user=ADMIN))


def _calls() -> dict:
    return {
        **{f"kpis {w}": adoption.adoption_kpis(window=w, user=ADMIN) for w in ("24h", "7d", "30d")},
        "series": adoption.adoption_series(_user=ADMIN),
        "top 10": adoption.adoption_top_users(window="30d", q=None, limit=10, _user=ADMIN),
        "top 2000": adoption.adoption_top_users(window="30d", q=None, limit=2000, _user=ADMIN),
        "top 7d": adoption.adoption_top_users(window="7d", q=None, limit=2000, _user=ADMIN),
        "usage by person": _report("person"),
        "usage by day": _report("day"),
        "usage by day, 7 days": _report("day", since_days=6),
        "active people": adoption.active_people(adoption._cutoff("30d")),
        "unattributed prompts": adoption.unattributed_prompts(adoption._cutoff("30d")),
    }


def _canonical(value):
    if isinstance(value, dict):
        return {k: _canonical(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        items = [_canonical(v) for v in value]
        if items and isinstance(items[0], dict):
            items.sort(key=lambda r: (str(r.get("day")), str(r.get("user_id")), str(r.get("username"))))
        return items
    return value


def _differences(a, b, path: str = "") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for key in sorted(set(a) | set(b)) for d in _differences(a.get(key), b.get(key), f"{path}.{key}")]
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{path}: {len(a)} rows vs {len(b)}"]
        return [d for n, (x, y) in enumerate(zip(a, b, strict=True)) for d in _differences(x, y, f"{path}[{n}]")]
    if isinstance(a, float) or isinstance(b, float):
        if a is None or b is None or isinstance(a, bool) or isinstance(b, bool) or abs(a - b) > USD:
            return [f"{path}: {a!r} vs {b!r}"]
        return []
    return [] if a == b else [f"{path}: {a!r} vs {b!r}"]


def _spy(monkeypatch) -> list[str]:
    called: list[str] = []
    for name in {n for names in READS.values() for n in names}:
        original = getattr(UsageDaysPgRepository, name)

        def wrapper(self, *args, _name=name, _original=original, **kwargs):
            called.append(_name)
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(UsageDaysPgRepository, name, wrapper)
    return called


def test_endpoints_equal_on_both_paths(engine, monkeypatch):
    _populate(engine)
    _build_tables()
    called = _spy(monkeypatch)
    tables = _calls()
    assert set(called) == {n for names in READS.values() for n in names}
    _set_complete(engine, FAMILIES, False)
    called.clear()
    today = _calls()
    assert called == []
    assert today["usage by day"]["rows"] and today["top 2000"]["rows"] and today["kpis 30d"]["sessions"]
    assert any(r["cost_usd"] is None for r in today["usage by person"]["rows"])
    assert today["kpis 30d"]["connector_calls"] == 3
    assert _differences(_canonical(today), _canonical(tables)) == []


def _pages(by: str, limit: int) -> list[dict]:
    rows: list[dict] = []
    after = None
    for _ in range(200):
        page = _report(by, limit=limit, after=after)
        assert len(page["rows"]) <= limit
        rows += page["rows"]
        after = page["next_cursor"]
        if after is None:
            assert len(page["rows"]) <= limit
            return rows
        assert len(page["rows"]) == limit
    raise AssertionError("the cursor never ended")


def test_report_pages_cover_the_whole_report(engine):
    _populate(engine)
    _build_tables()
    for complete in (True, False):
        _set_complete(engine, FAMILIES, complete)
        for by in ("day", "person"):
            whole = _report(by)["rows"]
            assert len(whole) > 3
            for limit in (1, 2, 3, len(whole) - 1, len(whole), len(whole) + 1):
                assert _pages(by, limit) == whole, (complete, by, limit)


def test_backlog_or_incomplete_family_uses_todays_path(engine, monkeypatch):
    _populate(engine)
    _build_tables()
    _set_complete(engine, FAMILIES, False)
    today = _calls()
    _set_complete(engine, FAMILIES, True)
    called = _spy(monkeypatch)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_days_pending (kind, session_key, day) SELECT k.kind, "
                "CASE WHEN k.kind = 'session' THEN 'x.jsonl' END, CURRENT_DATE "
                "FROM (VALUES ('session'), ('summary_day')) AS k(kind), generate_series(1, :n)"
            ),
            {"n": BACKLOG_LIMIT + 1},
        )
        conn.execute(
            sa.text(
                "INSERT INTO usage_event_day_deltas (day, who, events) "
                "SELECT CURRENT_DATE, 'x', 0 FROM generate_series(1, :n)"
            ),
            {"n": BACKLOG_LIMIT + 1},
        )
    assert _differences(_canonical(today), _canonical(_calls())) == []
    assert called == []
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_days_pending"))
        conn.execute(sa.text("DELETE FROM usage_event_day_deltas"))
    for family in FAMILIES:
        _set_complete(engine, FAMILIES, True)
        _set_complete(engine, [family], False)
        called.clear()
        assert _differences(_canonical(today), _canonical(_calls())) == [], family
        assert not set(called) & set(READS[family]), family
        assert called, family
