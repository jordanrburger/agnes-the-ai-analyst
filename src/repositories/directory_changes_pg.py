from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class DirectoryChangesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def since(
        self,
        since: datetime,
        limit: int,
        skip_emails: list[str] | None = None,
        *,
        before_at: datetime | None = None,
        before_id: int | None = None,
        skip_kinds: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        after_cursor = ""
        params: dict[str, Any] = {"since": since, "limit": limit, "skip": sorted(skip_emails or []), "kinds": sorted(skip_kinds or [])}
        if before_at is not None:
            params["bat"] = before_at
            if before_id is None:
                after_cursor = "AND at < :bat "
            else:
                params["bid"] = before_id
                after_cursor = "AND (at < :bat OR (at = :bat AND id < :bid)) "
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, email, kind, before, after, source, at FROM directory_changes "
                        f"WHERE at >= :since AND NOT (lower(email) = ANY(:skip)) AND NOT (kind = ANY(:kinds)) {after_cursor}"
                        "ORDER BY at DESC, id DESC LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
