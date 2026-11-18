#!/usr/bin/env python3
"""Seed a Postgres shaped like a large instance and time the reads behind
``/admin/telemetry``: the KPI cards, their cost figure, the quiet-telemetry
list and the ingest status.

    python scripts/bench_admin_telemetry.py seed --pgdata DIR [--history-days 30]
    python scripts/bench_admin_telemetry.py measure --pgdata DIR [--explain]

``seed`` creates an embedded Postgres in ``DIR`` (keep it outside the repo),
migrates it to head and fills it: 922 people, 906 telemetry token holders,
842,505 usage events in the last day and 5,032,835 in the last seven, older
events at the same daily rate back to ``--history-days``, 508,609 client
sessions, the audit rows the quiet list reads and session summaries with
their turns. ``measure`` reuses that database, times each read alone, then
the KPI cards and the quiet list together, and with ``--explain`` prints
``EXPLAIN (ANALYZE, BUFFERS)`` for the SQL behind each.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SCALE = {
    "users": 922,
    "holders": 906,
    "tools": 6_223,
    "events_1d": 842_505,
    "events_7d": 5_032_835,
    "client_sessions": 508_609,
    "summaries": 150_000,
    "max_turns": 104,
    "audit_per_day": 300_000,
    "uploads_per_day": 12_000,
}

_EVENT_INSERT = """
INSERT INTO usage_events (id, session_id, session_file, username, event_type, tool_name, is_error, source,
                          occurred_at, processor_version, user_id)
SELECT md5(:tag || g), 's' || (g % 200000), '/data/user_sessions/f' || (g % 200000) || '.jsonl',
       'user' || (g % :users) || '@example.com',
       (ARRAY['tool_use','skill','subagent','command'])[1 + g % 4],
       't' || floor(power(random(), 4) * :tools)::int,
       random() < 0.03,
       (ARRAY['claude_code','chat','codex'])[1 + g % 3],
       now() - (:lo + random() * (:hi - :lo)) * interval '1 day',
       13,
       md5('user' || (g % :users))
FROM generate_series(1, :n) g
"""

_SEED = [
    """INSERT INTO users (id, email, name, active, kind)
       SELECT md5('user' || g), 'user' || g || '@example.com', 'User ' || g, TRUE, 'human'
       FROM generate_series(0, :users - 1) g""",
    """INSERT INTO personal_access_tokens (id, user_id, name, token_hash, prefix, scopes, created_at)
       SELECT md5('pat' || g), md5('user' || g), 'telemetry', md5('h' || g), 'agt_', 'telemetry',
              now() - interval '20 days'
       FROM generate_series(0, :holders - 1) g""",
    """INSERT INTO client_sessions (id, client, client_session_id, part, owner_user_id, owner_source, legacy_key,
                                    has_telemetry, first_received_at, last_received_at, last_telemetry_at)
       SELECT md5('cs' || g), 'claude_code', 'c' || g, CAST(t AS date),
              CASE WHEN g % 20 = 0 THEN NULL ELSE md5('user' || (g % :users)) END,
              CASE WHEN g % 20 = 0 THEN NULL ELSE 'token' END,
              CASE WHEN g % 3 = 0 THEN '/data/user_sessions/f' || g || '.jsonl' END,
              g % 10 < 7, t, t, CASE WHEN g % 10 < 7 THEN t END
       FROM (SELECT g, now() - random() * 30 * interval '1 day' AS t
             FROM generate_series(1, :client_sessions) g) x""",
    """INSERT INTO audit_log (id, timestamp, user_id, action, resource, result)
       SELECT md5('a' || g), now() - random() * :history_days * interval '1 day',
              md5('user' || (g % :users)),
              CASE WHEN g % 1000 < 1000 * :uploads_per_day / :audit_per_day THEN 'session.upload'
                   ELSE (ARRAY['query.local','catalog.read','usage.kpis','auth.login','sync.read'])[1 + g % 5] END,
              'r', 'success'
       FROM generate_series(1, :history_days * :audit_per_day) g""",
    """CREATE TEMP TABLE s AS
       SELECT g AS n, md5('user' || (g % :users)) AS user_id, md5('sess' || g) AS sid,
              now() - power(random(), 2) * :history_days * interval '1 day' AS started_at,
              random() * 4 * 3600 AS dur_s,
              CAST(floor(power(random(), 3) * :max_turns) AS int) + 1 AS nturns
       FROM generate_series(1, :summaries) g""",
    """INSERT INTO usage_turns (id, session_file, session_id, user_id, turn_uuid, model, input_tokens,
                                output_tokens, cache_read_tokens, cache_creation_tokens, occurred_at)
       SELECT md5(s.sid || k) || md5(CAST(k AS text)),
              '/data/user_sessions/' || s.user_id || '/projects/w/' || s.sid || '.jsonl',
              s.sid, s.user_id, md5('t' || s.sid || k), 'claude-opus-4-5',
              3 + k % 7, 200 + k % 300, 40000 + k * 13 % 9000, k % 2 * 1500,
              LEAST(s.started_at + s.dur_s * interval '1 second' * k / s.nturns, now())
       FROM s, generate_series(1, s.nturns) k""",
    """INSERT INTO usage_session_summary
           (session_file, session_id, username, user_id, started_at, ended_at, uploaded_at, user_messages,
            assistant_messages, distinct_tools, tool_calls, input_tokens, output_tokens, cache_read_tokens,
            cache_creation_tokens, primary_model, processor_version)
       SELECT f.session_file, s.sid, 'user', s.user_id, s.started_at,
              LEAST(s.started_at + s.dur_s * interval '1 second', now()), now(),
              s.nturns / 4 + 1, s.nturns, 7, s.nturns, f.i, f.o, f.cr, f.cc, 'claude-opus-4-5', 13
       FROM s JOIN (
           SELECT session_id, min(session_file) AS session_file, sum(input_tokens) AS i,
                  sum(output_tokens) AS o, sum(cache_read_tokens) AS cr, sum(cache_creation_tokens) AS cc
           FROM usage_turns GROUP BY session_id
       ) f ON f.session_id = s.sid""",
]


def _connect(pgdata: Path) -> sa.Engine:
    import pixeltable_pgserver

    server = pixeltable_pgserver.get_server(pgdata)
    url = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    return sa.create_engine(url)


def _point_repositories_at(engine: sa.Engine, pgdata: Path) -> None:
    from src import db_pg
    from src.db_state_machine import reset_backend_state_cache

    os.environ["DATA_DIR"] = str(pgdata.parent / "data")
    os.environ["DATABASE_URL"] = engine.url.render_as_string(hide_password=False)
    os.environ.pop("AGNES_DB_URL", None)
    reset_backend_state_cache()
    db_pg.dispose()
    if db_pg.get_engine().url.render_as_string(hide_password=False) != os.environ["DATABASE_URL"]:
        raise SystemExit("the repository factories do not resolve to the benchmark database; refusing to run")


def seed(pgdata: Path, history_days: int) -> None:
    from alembic import command
    from alembic.config import Config

    if pgdata.exists():
        raise SystemExit(f"{pgdata} exists; seed into a fresh directory")
    pgdata.parent.mkdir(parents=True, exist_ok=True)
    engine = _connect(pgdata)
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = engine.url.render_as_string(hide_password=False)
    command.upgrade(cfg, "head")
    params = {**SCALE, "history_days": history_days}
    per_day = (SCALE["events_7d"] - SCALE["events_1d"]) / 6
    chunks = [
        (0, 1, SCALE["events_1d"]),
        (1, 7, SCALE["events_7d"] - SCALE["events_1d"]),
        (7, history_days, int(per_day * (history_days - 7))),
    ]
    started = time.perf_counter()
    with engine.begin() as conn:
        for statement in _SEED:
            conn.execute(sa.text(statement), params)
        for index, (lo, hi, n) in enumerate(chunks):
            if n > 0:
                conn.execute(sa.text(_EVENT_INSERT), {**params, "tag": f"e{index}-", "lo": lo, "hi": hi, "n": n})
    with engine.connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT").execute(sa.text("VACUUM ANALYZE"))
    _point_repositories_at(engine, pgdata)
    from src.repositories import usage_turns_repo

    usage_turns_repo().rebuild_turn_days(batch_size=5000)
    with engine.connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT").execute(sa.text("ANALYZE usage_turn_days"))
        counts = {
            t: conn.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar_one()
            for t in ("usage_events", "audit_log", "client_sessions", "usage_session_summary", "usage_turns")
        }
    print(f"seeded in {time.perf_counter() - started:.0f}s: " + ", ".join(f"{t} {n:,}" for t, n in counts.items()))


def _timed(fn: Callable[[], Any]) -> tuple[float, Any]:
    started = time.perf_counter()
    result = fn()
    return time.perf_counter() - started, result


def _reads() -> dict[str, Callable[[], Any]]:
    from app.api.admin_usage_summary import _usage_window_cutoff, _window_cost
    from src.repositories import client_sessions_repo, usage_repo
    from src.session_telemetry.quiet import reception

    def kpis(minutes: int) -> Callable[[], Any]:
        return lambda: usage_repo().telemetry_kpis({"since": _usage_window_cutoff(minutes)})

    return {
        "kpis counts 7d": kpis(10080),
        "kpis counts 1d": kpis(1440),
        "kpis cost 7d": lambda: _window_cost(None, 10080),
        "kpis cost 1d": lambda: _window_cost(None, 1440),
        "quiet": lambda: len(reception().rows),
        "ingest": lambda: client_sessions_repo().ingest_status(),
    }


def _explain(engine: sa.Engine) -> None:
    from src.repositories import usage_repo
    from src.repositories.client_sessions_pg import _DUPLICATE_SUMMARIES_SQL, _RECEPTION_OF_HOLDERS
    from src.repositories.usage import _TOKEN_GROUPS

    now = datetime.now(UTC)
    since = now - timedelta(days=7)
    where_sql, params = usage_repo()._events_where({"since": since})
    ctes, cost_params = usage_repo()._active_session_days(since.replace(hour=0, minute=0, second=0, microsecond=0))
    statements = {
        "kpis counts 7d": (
            "SELECT GROUPING(username), username, tool_name, COUNT(*), SUM(CASE WHEN is_error THEN 1 ELSE 0 END) "
            f"FROM usage_events WHERE {where_sql} GROUP BY GROUPING SETS ((username), (tool_name))",
            params,
        ),
        "kpis cost 7d": (f"WITH {ctes} {_TOKEN_GROUPS}", cost_params),
        "quiet": (_RECEPTION_OF_HOLDERS.text, {"since": now - timedelta(hours=24), "now": now, "scope": "telemetry"}),
        "ingest duplicates": (_DUPLICATE_SUMMARIES_SQL, {}),
    }
    for name, (sql, bind) in statements.items():
        with engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL jit = off"))
            plan = conn.execute(sa.text(f"EXPLAIN (ANALYZE, BUFFERS) {sql}"), bind).scalars().all()
        print(f"--- {name}")
        print("\n".join(plan))


def measure(pgdata: Path, explain: bool) -> None:
    engine = _connect(pgdata)
    _point_repositories_at(engine, pgdata)
    reads = _reads()
    for name, fn in reads.items():
        seconds, result = _timed(fn)
        print(f"{name:<16} alone {seconds:8.2f}s  {str(result)[:120]}")

    def page() -> tuple[float, float]:
        with ThreadPoolExecutor(max_workers=3) as pool:
            counts = pool.submit(_timed, reads["kpis counts 7d"])
            cost = pool.submit(_timed, reads["kpis cost 7d"])
            quiet = pool.submit(_timed, reads["quiet"])
            return max(counts.result()[0], cost.result()[0]), quiet.result()[0]

    kpis_s, quiet_s = page()
    print(f"together: kpis 7d {kpis_s:.2f}s, quiet {quiet_s:.2f}s")
    if explain:
        _explain(engine)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    seed_cmd = sub.add_parser("seed")
    seed_cmd.add_argument("--pgdata", type=Path, required=True)
    seed_cmd.add_argument("--history-days", type=int, default=30)
    measure_cmd = sub.add_parser("measure")
    measure_cmd.add_argument("--pgdata", type=Path, required=True)
    measure_cmd.add_argument("--explain", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "seed":
        seed(args.pgdata, args.history_days)
    else:
        measure(args.pgdata, args.explain)
    return 0


if __name__ == "__main__":
    sys.exit(main())
