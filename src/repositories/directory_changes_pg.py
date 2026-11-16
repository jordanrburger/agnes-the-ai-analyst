from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class DirectoryChangesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def since(self, since: datetime, limit: int, skip_emails: list[str] | None = None) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, email, kind, before, after, source, at FROM directory_changes "
                        "WHERE at >= :since AND NOT (lower(email) = ANY(:skip)) "
                        "ORDER BY at DESC, id DESC LIMIT :limit"
                    ),
                    {"since": since, "limit": limit, "skip": sorted(skip_emails or [])},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
