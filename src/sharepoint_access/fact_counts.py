from __future__ import annotations

import logging
import time
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.db_pg import exceeded_statement_bound

logger = logging.getLogger(__name__)

ONE_COLLECTION_MS = 2_000


def counts_within_budget(
    engine: Engine, count_sql: Any, params: dict[str, Any], corpus_ids: list[str], *, budget_ms: int
) -> dict[str, int]:
    out: dict[str, int] = {}
    deadline = time.monotonic() + budget_ms / 1000
    with engine.connect() as conn:
        for corpus_id in corpus_ids:
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                break
            try:
                with conn.begin():
                    conn.execute(sa.text(f"SET LOCAL statement_timeout = {min(remaining_ms, ONE_COLLECTION_MS)}"))
                    row = conn.execute(count_sql, {**params, "corpus_id": corpus_id}).first()
            except sa.exc.DBAPIError as exc:
                if not exceeded_statement_bound(exc):
                    raise
                continue
            out[corpus_id] = int(row[0]) if row else 0
    if len(out) < len(corpus_ids):
        logger.warning("fact counts: %d of %d collections counted within %d ms", len(out), len(corpus_ids), budget_ms)
    return out
