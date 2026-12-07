#!/usr/bin/env python3
"""Benchmark the Activity center leaderboard read and prove it returns what the
baseline SQL returns.

Seeds an embedded Postgres, migrated to head, with synthetic sessions shaped
like a large instance (recent-heavy start times, long-tailed turn counts, some
summaries whose turns do not reconcile, chat sessions keyed by file name, a
chat key two people share, turns with no user and turns with no timestamp),
rolls ``usage_turns`` up with ``rebuild_turn_days``, then for 7, 30 and 90 days:

* asserts the leaderboard equals the one the baseline ``_ACTIVE_SESSION_DAYS``
  (read from ``--baseline-ref`` in git) returns, with the rollup populated and
  with it emptied, so both the rollup and the per-session fallback are covered;
* asserts each sampled user's strip row equals their leaderboard row;
* prints the timings (the rollup read and the strips best of three, the rest one run).

The seed also holds users, groups, ``audit_log`` rows and ``usage_events`` (tools and
skills) for every block of /me/activity, and one heavy user who has data in all of them.

    python scripts/bench_activity_leaderboard.py [--size pr|large|both] [--baseline-ref REF]
    python scripts/bench_activity_leaderboard.py --size large --pgdata DIR --seed-only
    python scripts/bench_activity_leaderboard.py --size large --pgdata DIR --endpoints [--prewarm] [--dump OUT] [--budget]
    python scripts/bench_activity_leaderboard.py --size large --pgdata DIR --phases
    python scripts/bench_activity_leaderboard.py --size large --pgdata DIR --explain
    python scripts/bench_activity_leaderboard.py --compare DIR_A DIR_B

``--pgdata DIR`` reuses the data directory when it already holds a seed (the seed's clock
is stored in the database, so every run on a copy pins the same instant) and seeds it
otherwise; the run migrates it to head. Never run against the seeded original: copy it first.

``--endpoints`` runs 5 calls per cell through a TestClient as the heavy user with the
leaderboard and skills switches on: the first call after the caches are cleared is "cold",
the other four "warm". ``--prewarm`` runs the ``activity-prewarm`` job after each clear, as
the scheduler does on an instance. ``--dump`` writes each cell's first response as sorted JSON,
``--compare`` exits 1 when two dumps differ. ``--budget`` exits 1 when a cell is over budget.

To measure another checkout, point ``BENCH_REPO`` at it and run this file with that
checkout's interpreter, on a copy of the seed:

    BENCH_REPO=/path/to/tree /path/to/tree/.venv/bin/python scripts/bench_activity_leaderboard.py \
        --size large --pgdata /path/to/copy/pgdata --endpoints --dump /path/to/dump

Exits 1 when any result differs.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa

REPO_ROOT = Path(os.environ.get("BENCH_REPO") or Path(__file__).resolve().parents[1]).resolve()
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SIZES = {
    "pr": {
        "sessions": 18_000,
        "users": 300,
        "max_turns": 104,
        "heavy_sessions": 600,
        "groups": 12,
        "history_days": 100,
        "audit": 200_000,
        "heavy_audit": 12_000,
        "events": 300_000,
        "heavy_events": 40_000,
        "tools": 2_000,
        "skills": 120,
    },
    "large": {
        "sessions": 70_000,
        "users": 759,
        "max_turns": 140,
        "heavy_sessions": 2_500,
        "groups": 40,
        "history_days": 100,
        "audit": 2_000_000,
        "heavy_audit": 60_000,
        "events": 3_000_000,
        "heavy_events": 400_000,
        "tools": 6_000,
        "skills": 300,
    },
}
HEAVY_USER = hashlib.md5(b"heavy").hexdigest()
CLOCK_MARK = "bench-clock:"
PERIODS = (7, 30, 90)

_AUDIT_INSERT = """
INSERT INTO audit_log (id, timestamp, user_id, action, resource, result, duration_ms)
SELECT md5(:tag || g),
       now() - power(random(), 2) * :history_days * interval '1 day',
       {user},
       (ARRAY['query.local', 'query.hybrid', 'query.remote', 'manifest.fetch', 'manifest.fetch', 'session.upload',
              'catalog.read', 'auth.login', 'sync.trigger', 'usage.kpis'])[1 + g % 10],
       CASE WHEN g % 3 = 0 THEN 'adhoc' ELSE 'table:t' || (g % 200) || CASE WHEN g % 7 = 0 THEN ',t' || (g % 31) ELSE '' END END,
       'success',
       CAST(random() * 3000 AS int)
FROM generate_series(1, :n) g
"""

_EVENT_INSERT = """
INSERT INTO usage_events (id, session_id, session_file, username, event_type, tool_name, skill_name, source, ref_id,
                          is_error, occurred_at, processor_version, user_id)
SELECT md5(:tag || g), 's' || (g % 200000), '/data/user_sessions/f' || (g % 200000) || '.jsonl',
       {username},
       CASE WHEN g % 4 = 1 THEN 'skill' ELSE 'tool_use' END,
       't' || floor(power(random(), 4) * :tools)::int,
       CASE WHEN g % 4 = 1 THEN 'skill-' || floor(power(random(), 3) * :skills)::int END,
       CASE WHEN g % 4 = 1 THEN (ARRAY['curated', 'flea', 'builtin'])[1 + g % 3] ELSE 'builtin' END,
       CASE WHEN g % 4 = 1 THEN 'ref' || (g % 40) END,
       random() < 0.03,
       now() - power(random(), 1.5) * :history_days * interval '1 day',
       13,
       {user}
FROM generate_series(1, :n) g
"""

_SEED = [
    """INSERT INTO users (id, email, name, active, kind)
    SELECT md5('user' || g), 'user' || g || '@example.com', 'User ' || g, TRUE, 'human'
    FROM generate_series(0, :users - 1) g""",
    """INSERT INTO users (id, email, name, active, kind, last_pull_at)
    VALUES (md5('heavy'), 'heavy@example.com', 'Heavy User', TRUE, 'human', now() - interval '3 hours')""",
    """INSERT INTO user_groups (id, name, is_system)
    SELECT md5('grp' || g), 'Team ' || g, FALSE FROM generate_series(0, :groups - 1) g""",
    """INSERT INTO user_group_members (user_id, group_id, source)
    SELECT md5('user' || g), md5('grp' || (g % :groups)), 'admin' FROM generate_series(0, :users - 1) g""",
    """INSERT INTO user_group_members (user_id, group_id, source) VALUES (md5('heavy'), md5('grp0'), 'admin')""",
    """CREATE TEMP TABLE s AS
    SELECT g AS n,
           CASE WHEN g > :sessions THEN md5('heavy') ELSE md5('user' || (g % :users)) END AS user_id,
           md5('sess' || g) AS sid,
           now() - (CASE WHEN r < 0.60 THEN random() * 7 WHEN r < 0.80 THEN 7 + random() * 23
                         WHEN r < 0.96 THEN 30 + random() * 60 ELSE 90 + random() * 80 END) * interval '1 day'
               AS started_at,
           CASE WHEN random() < 0.05 THEN random() * 6 * 86400 ELSE random() * 4 * 3600 END AS dur_s,
           CAST(floor(power(random(), 3) * :max_turns) AS int) + 1 AS nturns,
           random() < 0.05 AS mismatched,
           g % 50 = 0 AS chat
    FROM (SELECT g, random() AS r FROM generate_series(1, :sessions + :heavy_sessions) g) x""",
    """INSERT INTO usage_turns (id, session_file, session_id, user_id, turn_uuid, model, input_tokens,
                                output_tokens, cache_read_tokens, cache_creation_tokens, occurred_at)
    SELECT md5(s.sid || k) || md5(CAST(k AS text)),
           CASE WHEN s.chat THEN 'chat-' || s.sid || '.jsonl'
                ELSE '/data/user_sessions/' || s.user_id || '/projects/-home-agent-work/' || s.sid || '.jsonl' END,
           s.sid,
           CASE WHEN k % 97 = 0 THEN NULL ELSE s.user_id END,
           md5('t' || s.sid || k),
           'claude-opus',
           3 + k % 7, 200 + k % 300, 40000 + k * 13 % 9000, k % 2 * 1500,
           CASE WHEN k % 211 = 0 THEN NULL
                ELSE LEAST(s.started_at + s.dur_s * interval '1 second' * k / s.nturns, now()) END
    FROM s, generate_series(1, s.nturns) k""",
    """INSERT INTO usage_session_summary
        (session_file, session_id, username, user_id, started_at, ended_at, uploaded_at, user_messages,
         assistant_messages, distinct_tools, tool_calls, input_tokens, output_tokens, cache_read_tokens,
         cache_creation_tokens, primary_model, processor_version)
    SELECT CASE WHEN s.chat THEN '/data/user_sessions/' || s.user_id || '/chat-' || s.sid || '.jsonl'
                ELSE f.session_file END,
           s.sid, 'user' || s.user_id, s.user_id, s.started_at,
           LEAST(s.started_at + s.dur_s * interval '1 second', now()), now(),
           s.nturns / 4 + 1, s.nturns, 7, s.nturns,
           f.i + CASE WHEN s.mismatched THEN 1 ELSE 0 END, f.o, f.cr, f.cc, 'claude-opus', 13
    FROM s JOIN (
        SELECT session_id, min(session_file) AS session_file, sum(input_tokens) AS i, sum(output_tokens) AS o,
               sum(cache_read_tokens) AS cr, sum(cache_creation_tokens) AS cc
        FROM usage_turns GROUP BY session_id
    ) f ON f.session_id = s.sid""",
    """INSERT INTO usage_session_summary
        (session_file, session_id, username, user_id, started_at, ended_at, user_messages, input_tokens,
         processor_version)
    SELECT '/data/user_sessions/' || md5('user' || ((s.n + 1) % :users)) || '/chat-' || s.sid || '.jsonl',
           s.sid, 'shared', md5('user' || ((s.n + 1) % :users)), s.started_at, s.started_at, 1, 1, 13
    FROM s WHERE s.chat AND s.n % 200 = 0""",
    _AUDIT_INSERT.format(user="md5('user' || (g % :users))"),
    _EVENT_INSERT.format(username="'user' || (g % :users) || '@example.com'", user="md5('user' || (g % :users))"),
]

_HEAVY_SEED = [
    _AUDIT_INSERT.format(user="md5('heavy')"),
    _EVENT_INSERT.format(username="'heavy@example.com'", user="md5('heavy')"),
]


def _baseline_sql(ref: str) -> str:
    namespace: dict[str, Any] = {}
    pg_source = subprocess.run(
        ["git", "show", f"{ref}:src/repositories/usage_pg.py"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    for node in ast.parse(pg_source).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in (
            "_TOKENS_SUM",
            "_CHAT_FILE_PREDICATE",
            "_TURN_KEY",
        ):
            exec(compile(ast.Module([node], []), "baseline", "exec"), namespace)  # noqa: S102
        if isinstance(node, ast.ClassDef) and node.name == "UsagePgRepository":
            for sub in node.body:
                if isinstance(sub, ast.Assign) and getattr(sub.targets[0], "id", None) == "_ACTIVE_SESSION_DAYS":
                    exec(compile(ast.Module([sub], []), "baseline", "exec"), namespace)  # noqa: S102
    duck_source = subprocess.run(
        ["git", "show", f"{ref}:src/repositories/usage.py"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    for node in ast.parse(duck_source).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in (
            "_ACTIVITY_ROLLUP",
            "_ACTIVE_FROM_TOKEN_GROUPS",
        ):
            exec(compile(ast.Module([node], []), "baseline", "exec"), namespace)  # noqa: S102
    ctes = namespace["_ACTIVE_SESSION_DAYS"].format(
        user_filter="", active=namespace.get("_ACTIVE_FROM_TOKEN_GROUPS", "")
    )
    return f"WITH {ctes}, {namespace['_ACTIVITY_ROLLUP']}"


def _timed(fn: Callable[[], Any], runs: int = 1) -> tuple[float, Any]:
    best = float("inf")
    for _ in range(runs):
        started = time.perf_counter()
        result = fn()
        best = min(best, time.perf_counter() - started)
    return best * 1000, result


def _open(size: str, pgdata: Path | None) -> tuple[sa.Engine, Path, datetime]:
    import pixeltable_pgserver
    from alembic import command
    from alembic.config import Config

    from src import db_pg
    from src.db_state_machine import reset_backend_state_cache

    if pgdata is None:
        pgdata = Path(tempfile.mkdtemp(prefix=f"bench-leaderboard-{size}-")) / "pgdata"
    pgdata = pgdata.resolve()
    pgdata.parent.mkdir(parents=True, exist_ok=True)
    server = pixeltable_pgserver.get_server(pgdata)
    url = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    engine = sa.create_engine(url)
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = engine.url.render_as_string(hide_password=False)
    command.upgrade(cfg, "heads")

    os.environ["DATA_DIR"] = str(pgdata.parent / "data")
    os.environ["AGNES_SESSION_DATA_DIR"] = str(pgdata.parent / "data" / "user_sessions")
    os.environ["DATABASE_URL"] = engine.url.render_as_string(hide_password=False)
    os.environ.pop("AGNES_DB_URL", None)
    reset_backend_state_cache()
    db_pg.dispose()
    if db_pg.get_engine().url.render_as_string(hide_password=False) != os.environ["DATABASE_URL"]:
        raise SystemExit("the repository factories do not resolve to the benchmark database; refusing to seed")

    pinned = _pinned_clock(engine)
    if pinned is None:
        pinned = _seed_all(engine, size)
    return engine, pgdata, pinned


def _pinned_clock(engine: sa.Engine) -> datetime | None:
    with engine.connect() as conn:
        mark = conn.execute(
            sa.text("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = current_database()")
        ).scalar()
    if not mark or not mark.startswith(CLOCK_MARK):
        return None
    return datetime.fromisoformat(mark[len(CLOCK_MARK) :])


def _seed_all(engine: sa.Engine, size: str) -> datetime:
    from src.repositories import usage_turns_repo
    from src.sql_ident import quote_ident

    seed_ms, pinned = _timed(lambda: _seed(engine, SIZES[size]))
    with engine.connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT").execute(sa.text("VACUUM ANALYZE"))
    rollup_ms, files = _timed(lambda: usage_turns_repo().rebuild_turn_days(batch_size=5000))
    with engine.connect() as conn:
        conn = conn.execution_options(isolation_level="AUTOCOMMIT")
        conn.execute(sa.text("ANALYZE usage_turn_days"))
        counts = {
            t: conn.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar_one()
            for t in (
                "users",
                "usage_session_summary",
                "usage_turns",
                "usage_turn_days",
                "usage_events",
                "audit_log",
            )
        }
        database = conn.execute(sa.text("SELECT current_database()")).scalar_one()
        conn.execute(sa.text(f"COMMENT ON DATABASE {quote_ident(database)} IS '{CLOCK_MARK}{pinned.isoformat()}'"))
    print(
        f"[{size}] seeded: "
        + ", ".join(f"{t} {n:,}" for t, n in counts.items())
        + f"; rollup files {files:,}; seed {seed_ms / 1000:.0f}s, rollup {rollup_ms / 1000:.1f}s; clock {pinned.isoformat()}"
    )
    return pinned


def _run(size: str, baseline_ref: str, pgdata: Path | None) -> bool:
    from src.repositories import usage_repo

    engine, _, _ = _open(size, pgdata)
    usage = usage_repo()
    baseline = sa.text(_baseline_sql(baseline_ref))
    results = [_compare(size, engine, usage, baseline, days) for days in PERIODS]
    _close(engine)
    return all(results)


def _close(engine: sa.Engine) -> None:
    from src import db_pg

    engine.dispose()
    db_pg.dispose()


def _compare(size: str, engine: sa.Engine, usage: Any, baseline: sa.TextClause, days: int) -> bool:
    from app.services.usage_stats import period_start
    from src.repositories.usage import _ACTIVITY_ROLLUP, _activity_params, _activity_rows

    since = period_start(days)
    params = _activity_params(since)
    with engine.connect() as conn:
        old_ms, old = _timed(lambda: _activity_rows(conn.execute(baseline, params).fetchall()))
    new_ms, new = _timed(lambda: usage.summary_active_days_by_user(since), runs=3)
    ctes, new_params = usage._active_session_days(since, None)
    with engine.connect() as conn, conn.begin() as transaction:
        conn.execute(sa.text("DELETE FROM usage_turn_days"))
        fallback_ms, fallback = _timed(
            lambda: _activity_rows(conn.execute(sa.text(f"WITH {ctes}, {_ACTIVITY_ROLLUP}"), new_params).fetchall())
        )
        transaction.rollback()
    sample = [r["user_id"] for r in new[:3]] + _shared_key_users(engine)
    strip_ms, strips = _timed(lambda: [usage.summary_active_days_by_user(since, user_id=u) for u in sample], runs=3)
    by_user = {r["user_id"]: r for r in new}
    same = old == new == fallback
    agree = all(strip == [by_user[u]] for u, strip in zip(sample, strips, strict=True) if u in by_user)
    print(
        f"[{size}] {days:>2}d leaderboard: baseline {old_ms:7.0f} ms, rollup {new_ms:7.0f} ms, "
        f"empty rollup {fallback_ms:7.0f} ms, {len(sample)} strips {strip_ms:5.0f} ms; "
        f"identical={same} strip_agrees={agree} ({len(new)} users)"
    )
    return same and agree


def _seed(engine: sa.Engine, size: dict[str, int]) -> datetime:
    with engine.begin() as conn:
        pinned = conn.execute(sa.text("SELECT now() AT TIME ZONE 'UTC'")).scalar_one().replace(tzinfo=UTC)
        for statement in _SEED[:-2]:
            conn.execute(sa.text(statement), size)
        conn.execute(sa.text(_SEED[-2]), {**size, "tag": "a", "n": size["audit"]})
        conn.execute(sa.text(_SEED[-1]), {**size, "tag": "e", "n": size["events"]})
        conn.execute(sa.text(_HEAVY_SEED[0]), {**size, "tag": "ah", "n": size["heavy_audit"]})
        conn.execute(sa.text(_HEAVY_SEED[1]), {**size, "tag": "eh", "n": size["heavy_events"]})
    return pinned


def _shared_key_users(engine: sa.Engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                sa.text(
                    "SELECT DISTINCT user_id FROM usage_session_summary WHERE username = 'shared' ORDER BY 1 LIMIT 2"
                )
            ).scalars()
        )


class _InstantMeta(type):
    def __instancecheck__(cls, obj: Any) -> bool:
        return isinstance(obj, datetime)


def _pin_clock(monkeypatch: Any, pinned: datetime) -> None:
    class _Pinned(datetime, metaclass=_InstantMeta):
        @classmethod
        def now(cls, tz=None):
            return pinned.astimezone(tz) if tz else pinned.replace(tzinfo=None)

    from app.services import activity_summary, usage_stats

    monkeypatch.setattr(usage_stats, "datetime", _Pinned)
    monkeypatch.setattr(activity_summary, "datetime", _Pinned)


def _enable_switches(monkeypatch: Any) -> None:
    from app import switches

    real = switches.switch_value
    forced = {"activity_leaderboard": True, "activity_skills": True, "telemetry_off_notice": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: forced[name] if name in forced else real(name))
    monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")


def _write_session_files(pinned: datetime, size: dict[str, int]) -> None:
    root = Path(os.environ["AGNES_SESSION_DATA_DIR"]) / HEAVY_USER
    root.mkdir(parents=True, exist_ok=True)
    for age, name in ((2, "pending-a.jsonl"), (10, "pending-b.jsonl"), (40, "pending-c.jsonl")):
        path = root / name
        path.write_text("{}\n")
        stamp = (pinned - timedelta(days=age)).timestamp()
        os.utime(path, (stamp, stamp))
    first = size["sessions"] + 1
    for g in range(first, first + 40):
        if g % 50:
            (root / f"{hashlib.md5(f'sess{g}'.encode()).hexdigest()}.jsonl").write_text("{}\n")


def _client() -> Any:
    from fastapi.testclient import TestClient

    from app.auth.dependencies import get_current_user
    from app.main import app

    user = {"id": HEAVY_USER, "email": "heavy@example.com", "name": "Heavy User", "role": "user"}
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def _reset_caches() -> None:
    from app.coordination import reset_coordination_for_tests

    reset_coordination_for_tests()


def _cells(client: Any) -> list[tuple[str, str, dict[str, Any], bool]]:
    cells: list[tuple[str, str, dict[str, Any], bool]] = []
    for days in PERIODS:
        cells.append((f"summary-d{days}", "/api/me/stats/summary", {"days": days}, False))
    for days in PERIODS:
        cells.append((f"tokens-d{days}", "/api/me/stats/tokens", {"days": days}, False))
    for days in PERIODS:
        total = client.get("/api/me/stats/sessions", params={"days": days, "limit": 50}).json()["total"]
        last = max(total - 1, 0) // 50 * 50
        for name, offset in (("first", 0), ("o25", 25), ("last", last)):
            cells.append(
                (
                    f"sessions-d{days}-{name}",
                    "/api/me/stats/sessions",
                    {"days": days, "limit": 50, "offset": offset},
                    False,
                )
            )
    for endpoint in ("queries", "sync"):
        for days in PERIODS:
            cells.append((f"{endpoint}-d{days}-p1", f"/api/me/stats/{endpoint}", {"days": days, "limit": 50}, False))
            cells.append((f"{endpoint}-d{days}-p2", f"/api/me/stats/{endpoint}", {"days": days, "limit": 50}, True))
    return cells


def _canonical(body: Any) -> str:
    return json.dumps(body, sort_keys=True, indent=1, ensure_ascii=False) + "\n"


def _measure_cell(client: Any, url: str, params: dict[str, Any], runs: int, prewarm: bool) -> dict[str, Any]:
    _reset_caches()
    if prewarm:
        from app.services.activity_summary import prewarm_activity_cache

        prewarm_activity_cache()
    millis: list[float] = []
    bodies: list[str] = []
    timing = ""
    for _ in range(runs):
        started = time.perf_counter()
        response = client.get(url, params=params)
        millis.append((time.perf_counter() - started) * 1000)
        if response.status_code != 200:
            raise SystemExit(f"{url} {params} answered {response.status_code}: {response.text[:300]}")
        bodies.append(_canonical(response.json()))
        timing = response.headers.get("server-timing", timing)
    warm = millis[1:] or millis
    return {
        "cold": millis[0],
        "p50": statistics.median(warm),
        "max": max(warm),
        "body": bodies[0],
        "stable": len(set(bodies)) == 1,
        "timing": timing,
    }


def _over_budget(label: str, row: dict[str, Any]) -> list[str]:
    heavy = label.startswith(("summary", "tokens"))
    limits = {"cold": 750.0, "p50": 600.0, "max": 750.0} if heavy else {"cold": 500.0, "p50": 300.0, "max": 500.0}
    return [f"{label} {key} {row[key]:.0f} ms > {limit:.0f} ms" for key, limit in limits.items() if row[key] > limit]


def _endpoints(client: Any, runs: int, dump: Path | None, budget: bool, prewarm: bool) -> bool:
    cells = _cells(client)
    results: dict[str, dict[str, Any]] = {}
    cursors: dict[str, dict[str, Any]] = {}
    print(f"{'cell':<26}{'cold ms':>10}{'warm p50':>10}{'warm max':>10}  server-timing")
    for label, url, params, follow in cells:
        if follow:
            first = cursors[label[:-1] + "1"]
            if not first:
                continue
            params = {**params, "cursor_ts": first["timestamp"], "cursor_id": first["id"]}
        row = _measure_cell(client, url, params, runs, prewarm)
        results[label] = row
        body = json.loads(row["body"])
        cursors[label] = body.get("next_cursor") if isinstance(body, dict) else None
        flag = "" if row["stable"] else "  UNSTABLE"
        print(f"{label:<26}{row['cold']:>10.0f}{row['p50']:>10.0f}{row['max']:>10.0f}  {row['timing']}{flag}")
    if dump is not None:
        dump.mkdir(parents=True, exist_ok=True)
        for label, row in results.items():
            (dump / f"{label}.json").write_text(row["body"])
    failures = [line for label, row in results.items() for line in _over_budget(label, row)]
    unstable = [label for label, row in results.items() if not row["stable"]]
    for line in failures:
        print(f"BUDGET {line}")
    for label in unstable:
        print(f"UNSTABLE {label}: the responses of one cell differ")
    print(f"{len(results)} cells, {len(failures)} over budget, {len(unstable)} unstable")
    return not unstable and not (budget and failures)


def _compare_dumps(left: Path, right: Path) -> int:
    names = sorted(p.name for p in left.glob("*.json"))
    other = sorted(p.name for p in right.glob("*.json"))
    differences = [f"only in one dump: {n}" for n in sorted(set(names) ^ set(other))]
    for name in sorted(set(names) & set(other)):
        if (left / name).read_text() != (right / name).read_text():
            differences.append(f"differs: {name}")
    for line in differences:
        print(line)
    print(f"{len(set(names) & set(other))} cells compared, {len(differences)} differences")
    return 1 if differences or not names else 0


_STATEMENTS: list[tuple[str, Any, float]] | None = None


def _capture_statements(engine: sa.Engine) -> None:
    from sqlalchemy import event

    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):
        conn.info.setdefault("started", []).append(time.perf_counter())

    @event.listens_for(engine, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):
        elapsed = (time.perf_counter() - conn.info["started"].pop()) * 1000
        if _STATEMENTS is not None:
            _STATEMENTS.append((statement, parameters, elapsed))


def _phases() -> list[tuple[str, Callable[[], Any]]]:
    from app.services import activity_summary as act
    from app.services import usage_stats
    from src.repositories import audit_repo, usage_repo

    uid = HEAVY_USER
    since = act.period_start(30)
    email_local = "heavy"
    return [
        ("strip: per-user CTE, active days", lambda: usage_repo().summary_active_days_by_user(since, user_id=uid)),
        ("strip: per-user CTE, by day", lambda: usage_repo().summary_activity_by_day(uid, since)),
        (
            "strip: audit read query.*",
            lambda: audit_repo().query(
                user_id=uid, action_prefix="query.", since=since, limit=act._QUERY_EVENTS_SCAN_LIMIT
            ),
        ),
        (
            "strip: top tools",
            lambda: usage_repo().adoption_user_top_tools(since, uid, uid, limit=act._TOOLS_SCAN_LIMIT),
        ),
        ("strip: sessions_for_user", lambda: usage_stats.sessions_for_user(uid)),
        ("strip: pending files", lambda: usage_stats.pending_session_files(uid, email_local, set())),
        ("strip: whole", lambda: act.build_activity_strip(uid, 30, username=email_local)),
        ("leaderboard: all-user CTE read", lambda: usage_repo().summary_active_days_by_user(since)),
        ("leaderboard: whole, cache cold", lambda: (_reset_caches(), act.build_activity_leaderboard(uid, 30))),
        ("leaderboard: whole, cache warm", lambda: act.build_activity_leaderboard(uid, 30)),
        (
            "skills: top skills read",
            lambda: usage_repo().activity_top_skills(since, limit=act._SKILLS_TOP_N, min_users=act._SKILLS_MIN_USERS),
        ),
        ("skills: whole", lambda: act.build_activity_skills(30)),
        ("last upload read", lambda: act.last_session_upload_at(uid)),
        (
            "upload_only",
            lambda: __import__("src.session_telemetry.upload_only", fromlist=["x"]).upload_only([uid], since),
        ),
        ("tokens: token groups CTE", lambda: usage_repo().activity_token_groups(since, [uid])),
        ("tokens: tokens_view", lambda: usage_stats.tokens_view(uid, 30)),
        ("tokens: top sessions", lambda: usage_stats.top_token_sessions(uid, since_days=30)),
    ]


def _phase_table(runs: int) -> None:
    global _STATEMENTS
    print(f"{'phase':<36}{'first ms':>10}{'median ms':>11}{'sql n':>7}{'sql ms':>9}  slowest statement")
    for name, fn in _phases():
        millis: list[float] = []
        first_sql: list[tuple[str, Any, float]] = []
        try:
            for index in range(runs):
                _STATEMENTS = []
                started = time.perf_counter()
                fn()
                millis.append((time.perf_counter() - started) * 1000)
                if index == 0:
                    first_sql = _STATEMENTS
        except Exception as error:
            print(f"{name:<36} FAILED {type(error).__name__}: {error}")
            continue
        finally:
            _STATEMENTS = None
        slowest = max(first_sql, key=lambda row: row[2], default=("", None, 0.0))
        print(
            f"{name:<36}{millis[0]:>10.0f}{statistics.median(millis):>11.0f}{len(first_sql):>7}"
            f"{sum(r[2] for r in first_sql):>9.0f}  {' '.join(slowest[0].split())[:70]}"
        )


def _facts(engine: sa.Engine) -> None:
    with engine.connect() as conn:
        print(
            "shared_buffers",
            conn.execute(sa.text("SHOW shared_buffers")).scalar(),
            "work_mem",
            conn.execute(sa.text("SHOW work_mem")).scalar(),
        )
        for row in conn.execute(
            sa.text(
                """SELECT relname, reltuples::bigint, pg_size_pretty(pg_total_relation_size(oid))
                   FROM pg_class WHERE relkind = 'r' AND relname IN
                   ('usage_session_summary', 'usage_turns', 'usage_turn_days', 'usage_events', 'audit_log', 'users')
                   ORDER BY relname"""
            )
        ):
            print(f"table {row[0]:<24}{row[1]:>12,} rows {row[2]:>10}")
        print(
            "sessions in summary:",
            conn.execute(sa.text("SELECT count(*) FROM usage_session_summary")).scalar(),
            "distinct files in usage_turn_days:",
            conn.execute(sa.text("SELECT count(DISTINCT session_file) FROM usage_turn_days")).scalar(),
        )
        for row in conn.execute(
            sa.text(
                """SELECT tablename, indexname FROM pg_indexes
                   WHERE tablename IN ('audit_log', 'usage_events', 'usage_session_summary', 'usage_turn_days', 'usage_turns')
                   ORDER BY 1, 2"""
            )
        ):
            print(f"index {row[0]}.{row[1]}")


def _explain(engine: sa.Engine, threshold_ms: float) -> None:
    global _STATEMENTS
    from app.services import activity_summary as act
    from src.repositories import audit_repo

    _facts(engine)
    _reset_caches()
    runs = [(f"summary {days}d", lambda days=days: _summary_once(days)) for days in PERIODS] + [
        (f"tokens {days}d", lambda days=days: _tokens_once(days)) for days in PERIODS
    ]
    runs.append(
        (
            "sync audit read 30d",
            lambda: audit_repo().query(
                user_id=HEAVY_USER,
                action_in=["sync.trigger", "manifest.fetch", "session.upload"],
                since=act.period_start(30),
                limit=50,
            ),
        )
    )
    runs.append(
        (
            "queries audit read 30d",
            lambda: audit_repo().query(
                user_id=HEAVY_USER, action_prefix="query.", since=act.period_start(30), limit=50
            ),
        )
    )
    seen: set[str] = set()
    for label, fn in runs:
        _STATEMENTS = []
        fn()
        captured, _STATEMENTS = _STATEMENTS, None
        for statement, parameters, elapsed in captured:
            head = statement.lstrip().upper()
            key = " ".join(statement.split()) + json.dumps(parameters, default=str, sort_keys=True)
            if not head.startswith(("SELECT", "WITH")) or elapsed < threshold_ms or key in seen:
                continue
            seen.add(key)
            print(f"\n=== {label}: statement of {elapsed:.0f} ms")
            print(" ".join(statement.split())[:400])
            with engine.begin() as conn:
                conn.exec_driver_sql("SET LOCAL jit = off")
                plan = conn.exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS) " + statement, parameters).fetchall()
            print("\n".join(row[0] for row in plan))


def _summary_once(days: int) -> None:
    from fastapi import Response

    from app.api.me_stats import get_activity_summary

    get_activity_summary(Response(), str(days), {"id": HEAVY_USER, "email": "heavy@example.com"}, None)


def _tokens_once(days: int) -> None:
    from fastapi import Response

    from app.api.me_stats import get_tokens

    get_tokens(Response(), days, {"id": HEAVY_USER, "email": "heavy@example.com"}, None)


def _measure(args: argparse.Namespace) -> bool:
    from _pytest.monkeypatch import MonkeyPatch

    from src import db_pg

    engine, pgdata, pinned = _open(args.size, args.pgdata)
    print(f"code {REPO_ROOT}; data {pgdata}; clock {pinned.isoformat()}")
    import app

    if not str(Path(app.__file__).resolve()).startswith(str(REPO_ROOT)):
        raise SystemExit(f"app imported from {app.__file__}, not from {REPO_ROOT}")
    monkeypatch = MonkeyPatch()
    ok = True
    try:
        _pin_clock(monkeypatch, pinned)
        _enable_switches(monkeypatch)
        _write_session_files(pinned, SIZES[args.size])
        _capture_statements(db_pg.get_engine())
        if args.endpoints:
            ok = _endpoints(_client(), args.runs, args.dump, args.budget, args.prewarm)
        if args.phases:
            _phase_table(args.runs)
        if args.explain:
            _explain(db_pg.get_engine(), args.explain_ms)
    finally:
        monkeypatch.undo()
        _close(engine)
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--size", choices=("pr", "large", "both"), default="both")
    parser.add_argument("--baseline-ref", default="79658c60e3", help="git ref holding the baseline query")
    parser.add_argument("--pgdata", type=Path, help="data directory to seed or reuse")
    parser.add_argument("--seed-only", action="store_true", help="seed --pgdata and stop")
    parser.add_argument("--endpoints", action="store_true", help="time every /api/me/stats cell")
    parser.add_argument("--phases", action="store_true", help="time each builder behind /summary and /tokens")
    parser.add_argument("--explain", action="store_true", help="EXPLAIN ANALYZE the slow statements of the page")
    parser.add_argument("--explain-ms", type=float, default=20.0, help="smallest statement to explain")
    parser.add_argument("--runs", type=int, default=5, help="calls for each cell")
    parser.add_argument("--dump", type=Path, help="write each cell's response as sorted JSON into this directory")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("DIR_A", "DIR_B"))
    parser.add_argument("--budget", action="store_true", help="exit 1 when a cell is over its budget")
    parser.add_argument("--prewarm", action="store_true", help="run the activity-prewarm job after each cache reset")
    args = parser.parse_args(argv)
    if args.compare:
        return _compare_dumps(*args.compare)
    if args.size == "both" and (args.pgdata or args.seed_only or args.endpoints or args.phases or args.explain):
        parser.error("--pgdata and the measuring modes need --size pr or --size large")
    if args.seed_only:
        engine, _, _ = _open(args.size, args.pgdata)
        _close(engine)
        return 0
    if args.endpoints or args.phases or args.explain:
        return 0 if _measure(args) else 1
    sizes = ("pr", "large") if args.size == "both" else (args.size,)
    results = [_run(size, args.baseline_ref, args.pgdata) for size in sizes]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
