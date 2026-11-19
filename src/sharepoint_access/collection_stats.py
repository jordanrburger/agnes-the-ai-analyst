from __future__ import annotations

from typing import Optional, Sequence, Union

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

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
