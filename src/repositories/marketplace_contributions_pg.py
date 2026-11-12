from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class MarketplaceContributionsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def list_since(self, since: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT h.marketplace_id, h.name, h.author_name, r.name AS marketplace_name, "
                        "h.first_seen_at AS occurred_at, 'new' AS kind "
                        "FROM marketplace_plugin_history h "
                        "JOIN marketplace_registry r ON r.id = h.marketplace_id "
                        "WHERE NOT r.is_builtin AND h.first_seen_at > r.first_synced_at "
                        "AND h.first_seen_at > r.contribution_history_started_at "
                        "AND h.first_seen_at >= :since "
                        "UNION ALL "
                        "SELECT e.marketplace_id, e.name, h.author_name, r.name AS marketplace_name, "
                        "e.occurred_at, 'updates' AS kind "
                        "FROM marketplace_plugin_version_events e "
                        "JOIN marketplace_plugin_history h ON h.marketplace_id = e.marketplace_id AND h.name = e.name "
                        "JOIN marketplace_registry r ON r.id = e.marketplace_id "
                        "WHERE NOT r.is_builtin AND e.occurred_at > r.first_synced_at "
                        "AND e.occurred_at > r.contribution_history_started_at "
                        "AND e.occurred_at >= :since"
                    ),
                    {"since": since},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]
