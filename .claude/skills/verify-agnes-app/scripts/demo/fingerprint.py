from __future__ import annotations

import re
from typing import Any

VOLATILE = re.compile(
    r"^(audit_log|audit_.*|alembic_version|jobs|job_.*|.*_events|.*_heartbeats?|.*_leases?|usage_.*|request_.*|"
    r"worker_.*|coordination_.*|rate_limit.*|.*_visits|.*_reads|idempotency.*|scheduler_.*|session_tokens?|"
    r"access_tokens?|user_sessions?|.*_cache|.*_snapshots?)$"
)


def counts() -> dict[str, int]:
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.sql_ident import quote_ident

    engine = get_engine()
    with engine.connect() as conn:
        names = conn.execute(
            sa.text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
        ).scalars()
        return {
            name: int(conn.execute(sa.text(f"SELECT count(*) FROM {quote_ident(name)}")).scalar_one())
            for name in list(names)
            if not VOLATILE.match(name)
        }


def report(rows: dict[str, Any]) -> dict[str, Any]:
    filled = {name: n for name, n in rows.items() if n}
    return {"tables_with_rows": len(filled), "rows": sum(filled.values()), "counts": filled}
