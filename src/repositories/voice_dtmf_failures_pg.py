from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class VoiceDtmfFailuresPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(
        self,
        *,
        call_sid: str,
        kind: str,
        seq: int,
        caller_number: str | None,
        user_id: str | None,
        agent_id: str | None,
    ) -> bool:
        with self._engine.begin() as conn:
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO voice_dtmf_failures (call_sid, kind, seq, caller_number, user_id, agent_id, created_at) "
                    "VALUES (:s, :k, :q, :c, :u, :a, :t) ON CONFLICT DO NOTHING RETURNING seq"
                ),
                {
                    "s": call_sid,
                    "k": kind,
                    "q": seq,
                    "c": caller_number,
                    "u": user_id,
                    "a": agent_id,
                    "t": datetime.now(UTC),
                },
            ).scalar()
        return inserted is not None

    def _count(self, where: str, params: dict[str, Any]) -> int:
        with self._engine.connect() as conn:
            value = conn.execute(sa.text(f"SELECT count(*) FROM voice_dtmf_failures WHERE {where}"), params).scalar()
        return int(value or 0)

    def count_for_call(self, call_sid: str, kind: str) -> int:
        return self._count("call_sid = :s AND kind = :k", {"s": call_sid, "k": kind})

    def count_for_caller_since(self, caller_number: str, kind: str, since: datetime) -> int:
        return self._count(
            "caller_number = :c AND kind = :k AND created_at >= :t", {"c": caller_number, "k": kind, "t": since}
        )

    def count_for_user_since(self, user_id: str, kind: str, since: datetime) -> int:
        return self._count("user_id = :u AND kind = :k AND created_at >= :t", {"u": user_id, "k": kind, "t": since})

    def count_since(self, kind: str, since: datetime) -> int:
        return self._count("kind = :k AND created_at >= :t", {"k": kind, "t": since})
