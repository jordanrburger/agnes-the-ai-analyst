from __future__ import annotations

from typing import Optional

import sqlalchemy as sa
from sqlalchemy.engine import Connection


def unbuilt(conn: Connection, excluding_claim_id: Optional[str] = None) -> bool:
    return bool(
        conn.execute(
            sa.text(
                "SELECT NOT EXISTS (SELECT 1 FROM graph_collection_stats) "
                "AND EXISTS (SELECT 1 FROM claims WHERE id IS DISTINCT FROM :excluding)"
            ),
            {"excluding": excluding_claim_id},
        ).scalar()
    )
