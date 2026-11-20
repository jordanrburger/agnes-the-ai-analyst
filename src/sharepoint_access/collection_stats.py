from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Optional, Union

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_BOOTSTRAP_LOCK = {"class_id": 0x424F4F54, "key": 0}
_UNBUILT = sa.text(
    "SELECT NOT EXISTS (SELECT 1 FROM graph_collection_stats) "
    "AND EXISTS (SELECT 1 FROM claims WHERE id IS DISTINCT FROM :excluding)"
)
_UNBUILT_OUTSIDE = sa.text(
    "SELECT NOT EXISTS (SELECT 1 FROM graph_collection_stats) "
    "AND EXISTS (SELECT 1 FROM claims WHERE corpus_id <> ALL(:ids))"
)


def unbuilt(
    bind: Union[Connection, Engine],
    excluding_claim_id: Optional[str] = None,
    *,
    outside: Optional[Sequence[str]] = None,
) -> bool:
    if isinstance(bind, Engine):
        with bind.connect() as conn:
            return unbuilt(conn, excluding_claim_id, outside=outside)
    if outside is not None:
        return bool(bind.execute(_UNBUILT_OUTSIDE, {"ids": list(outside)}).scalar())
    return bool(bind.execute(_UNBUILT, {"excluding": excluding_claim_id}).scalar())


def skip_bump(conn: Connection, new_claim_id: str) -> bool:
    if not unbuilt(conn, new_claim_id):
        return False
    conn.execute(sa.text("SELECT pg_advisory_xact_lock_shared(:class_id, :key)"), _BOOTSTRAP_LOCK)
    return unbuilt(conn, new_claim_id)


@contextmanager
def _bootstrap(engine: Engine) -> Iterator[None]:
    if not unbuilt(engine):
        yield
        return
    with engine.connect() as lock_conn:
        lock_conn.execute(sa.text("SELECT pg_advisory_lock(:class_id, :key)"), _BOOTSTRAP_LOCK)
        lock_conn.commit()
        try:
            yield
        finally:
            lock_conn.execute(sa.text("SELECT pg_advisory_unlock(:class_id, :key)"), _BOOTSTRAP_LOCK)
            lock_conn.commit()


def rebuild(
    engine: Engine, rebuild_one: Callable[[Connection, str], None], corpus_ids: Optional[Sequence[str]]
) -> dict[str, int]:
    with _bootstrap(engine):
        if corpus_ids is None:
            with engine.connect() as conn:
                touched = conn.execute(sa.text("SELECT DISTINCT corpus_id FROM claims")).scalars().all()
                stale = conn.execute(sa.text("SELECT corpus_id FROM graph_collection_stats")).scalars().all()
            targets = sorted({*touched, *stale})
        elif unbuilt(engine, outside=corpus_ids):
            return {"collections_rebuilt": 0}
        else:
            targets = sorted(set(corpus_ids))
        for corpus_id in targets:
            with engine.begin() as conn:
                rebuild_one(conn, corpus_id)
    return {"collections_rebuilt": len(targets)}
