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

    python scripts/bench_activity_leaderboard.py [--size pr|large|both] [--baseline-ref REF]

Exits 1 when any result differs.
"""

from __future__ import annotations

import argparse
import ast
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SIZES = {
    "pr": {"sessions": 18_000, "users": 300, "max_turns": 104},
    "large": {"sessions": 70_000, "users": 759, "max_turns": 140},
}
PERIODS = (7, 30, 90)

_SEED = [
    """CREATE TEMP TABLE s AS
    SELECT g AS n,
           md5('user' || (g % :users)) AS user_id,
           md5('sess' || g) AS sid,
           now() - (CASE WHEN r < 0.60 THEN random() * 7 WHEN r < 0.80 THEN 7 + random() * 23
                         WHEN r < 0.96 THEN 30 + random() * 60 ELSE 90 + random() * 80 END) * interval '1 day'
               AS started_at,
           CASE WHEN random() < 0.05 THEN random() * 6 * 86400 ELSE random() * 4 * 3600 END AS dur_s,
           CAST(floor(power(random(), 3) * :max_turns) AS int) + 1 AS nturns,
           random() < 0.05 AS mismatched,
           g % 50 = 0 AS chat
    FROM (SELECT g, random() AS r FROM generate_series(1, :sessions) g) x""",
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
    "ANALYZE usage_turns",
    "ANALYZE usage_session_summary",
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


def _run(size: str, baseline_ref: str) -> bool:
    import pixeltable_pgserver
    from alembic import command
    from alembic.config import Config

    from src import db_pg
    from src.db_state_machine import reset_backend_state_cache
    from src.repositories import usage_repo, usage_turns_repo

    scratch = Path(tempfile.mkdtemp(prefix=f"bench-leaderboard-{size}-"))
    server = pixeltable_pgserver.get_server(scratch / "pgdata")
    url = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    engine = sa.create_engine(url)
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = engine.url.render_as_string(hide_password=False)
    command.upgrade(cfg, "heads")

    os.environ["DATA_DIR"] = str(scratch / "data")
    os.environ["DATABASE_URL"] = engine.url.render_as_string(hide_password=False)
    os.environ.pop("AGNES_DB_URL", None)
    reset_backend_state_cache()
    db_pg.dispose()
    if db_pg.get_engine().url.render_as_string(hide_password=False) != os.environ["DATABASE_URL"]:
        raise SystemExit("the repository factories do not resolve to the benchmark database; refusing to seed")

    seed_ms, _ = _timed(lambda: _seed(engine, SIZES[size]))
    rollup_ms, files = _timed(lambda: usage_turns_repo().rebuild_turn_days(batch_size=5000))
    with engine.begin() as conn:
        conn.execute(sa.text("ANALYZE usage_turn_days"))
    with engine.connect() as conn:
        turns, summaries, rolled = (
            conn.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar_one()
            for t in ("usage_turns", "usage_session_summary", "usage_turn_days")
        )
    print(
        f"[{size}] {summaries:,} summaries, {turns:,} turns -> {rolled:,} rollup rows for {files:,} files; "
        f"seed {seed_ms / 1000:.0f}s, rollup {rollup_ms / 1000:.1f}s"
    )

    usage = usage_repo()
    baseline = sa.text(_baseline_sql(baseline_ref))
    results = [_compare(size, engine, usage, baseline, days) for days in PERIODS]
    engine.dispose()
    db_pg.dispose()
    return all(results)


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


def _seed(engine: sa.Engine, size: dict[str, int]) -> None:
    with engine.begin() as conn:
        for statement in _SEED:
            conn.execute(sa.text(statement), size)


def _shared_key_users(engine: sa.Engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                sa.text(
                    "SELECT DISTINCT user_id FROM usage_session_summary WHERE username = 'shared' ORDER BY 1 LIMIT 2"
                )
            ).scalars()
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--size", choices=("pr", "large", "both"), default="both")
    parser.add_argument("--baseline-ref", default="79658c60e3", help="git ref holding the baseline query")
    args = parser.parse_args(argv)
    sizes = ("pr", "large") if args.size == "both" else (args.size,)
    results = [_run(size, args.baseline_ref) for size in sizes]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
