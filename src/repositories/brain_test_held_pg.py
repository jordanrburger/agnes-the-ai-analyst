from __future__ import annotations

import secrets
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.models.brain_testing import BrainTestHeld


class BrainTestHeldPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._held = cast(sa.Table, BrainTestHeld.__table__)

    def record(
        self,
        *,
        effect: str,
        name: str | None = None,
        recipient: str | None = None,
        title: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
    ) -> str:
        held_id = "bth_" + secrets.token_hex(8)
        with self._engine.begin() as conn:
            conn.execute(
                sa.insert(self._held).values(
                    id=held_id,
                    effect=effect,
                    name=name,
                    recipient=recipient,
                    title=title,
                    target_type=target_type,
                    target_id=target_id,
                )
            )
        return held_id

    def for_run(self, run_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(self._held)
                .where(self._held.c.test_run_id == run_id)
                .order_by(self._held.c.held_at, self._held.c.id)
            ).mappings()
            return [dict(row) for row in rows]
