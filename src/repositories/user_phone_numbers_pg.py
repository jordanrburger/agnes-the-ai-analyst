from __future__ import annotations

import enum
import hmac
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

MAX_ATTEMPTS = 5


class VerifyResult(enum.Enum):
    VERIFIED = "verified"
    WRONG_CODE = "wrong_code"
    BURNED = "burned"
    EXPIRED = "expired"
    TAKEN = "taken"


class UserPhoneNumbersPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id, user_id, e164, verified_at FROM user_phone_numbers "
                    "WHERE user_id = :u ORDER BY verified_at, id"
                ),
                {"u": user_id},
            ).fetchall()
        return [dict(r._mapping) for r in rows]

    def delete(self, user_id: str, number_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM user_phone_numbers WHERE id = :id AND user_id = :u"),
                {"id": number_id, "u": user_id},
            )
        return result.rowcount == 1

    def lookup_active_user(self, e164: str) -> str | None:
        with self._engine.connect() as conn:
            user_id = conn.execute(
                sa.text(
                    "SELECT p.user_id FROM user_phone_numbers p JOIN users u ON u.id = p.user_id "
                    "WHERE p.e164 = :e AND u.active"
                ),
                {"e": e164},
            ).scalar()
        return None if user_id is None else str(user_id)

    def number_owner(self, e164: str) -> str | None:
        with self._engine.connect() as conn:
            user_id = conn.execute(
                sa.text("SELECT user_id FROM user_phone_numbers WHERE e164 = :e"), {"e": e164}
            ).scalar()
        return None if user_id is None else str(user_id)

    def get_challenge(self, challenge_id: str, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT id, user_id, e164, expires_at, attempts, consumed_at, created_at "
                    "FROM phone_enrolment_challenges WHERE id = :id AND user_id = :u"
                ),
                {"id": challenge_id, "u": user_id},
            ).first()
        return None if row is None else dict(row._mapping)

    def create_challenge(
        self,
        *,
        user_id: str,
        e164: str,
        code_hash: str,
        expires_at: datetime,
        challenge_id: str | None = None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    """INSERT INTO phone_enrolment_challenges (id, user_id, e164, code_hash, expires_at, created_at)
                       VALUES (:id, :u, :e, :h, :exp, :now)
                       RETURNING id, user_id, e164, expires_at, attempts, consumed_at, created_at"""
                ),
                {
                    "id": challenge_id or str(uuid.uuid4()),
                    "u": user_id,
                    "e": e164,
                    "h": code_hash,
                    "exp": expires_at,
                    "now": datetime.now(UTC),
                },
            ).one()
        return dict(row._mapping)

    def challenges_since(self, user_id: str, since: datetime) -> int:
        with self._engine.connect() as conn:
            count = conn.execute(
                sa.text("SELECT count(*) FROM phone_enrolment_challenges WHERE user_id = :u AND created_at >= :s"),
                {"u": user_id, "s": since},
            ).scalar()
        return int(count or 0)

    def verify(
        self,
        challenge_id: str,
        user_id: str,
        code_hash_fn: Callable[[str], str],
        code: str,
        now: datetime,
    ) -> VerifyResult:
        with self._engine.begin() as conn:
            challenge = conn.execute(
                sa.text(
                    "SELECT e164, code_hash, expires_at, attempts, consumed_at FROM phone_enrolment_challenges "
                    "WHERE id = :id AND user_id = :u FOR UPDATE"
                ),
                {"id": challenge_id, "u": user_id},
            ).first()
            if challenge is None:
                return VerifyResult.EXPIRED
            if challenge.consumed_at is not None or challenge.attempts >= MAX_ATTEMPTS:
                return VerifyResult.BURNED
            if challenge.expires_at <= now:
                return VerifyResult.EXPIRED
            if not hmac.compare_digest(code_hash_fn(code), challenge.code_hash):
                conn.execute(
                    sa.text("UPDATE phone_enrolment_challenges SET attempts = attempts + 1 WHERE id = :id"),
                    {"id": challenge_id},
                )
                return VerifyResult.WRONG_CODE
            conn.execute(
                sa.text("UPDATE phone_enrolment_challenges SET consumed_at = :now WHERE id = :id"),
                {"id": challenge_id, "now": now},
            )
            inserted = conn.execute(
                sa.text(
                    """INSERT INTO user_phone_numbers (id, user_id, e164, verified_at)
                       VALUES (:id, :u, :e, :now)
                       ON CONFLICT (e164) DO NOTHING
                       RETURNING id"""
                ),
                {"id": str(uuid.uuid4()), "u": user_id, "e": challenge.e164, "now": now},
            ).scalar()
            if inserted is not None:
                return VerifyResult.VERIFIED
            owner = conn.execute(
                sa.text("SELECT user_id FROM user_phone_numbers WHERE e164 = :e"), {"e": challenge.e164}
            ).scalar()
        return VerifyResult.VERIFIED if owner == user_id else VerifyResult.TAKEN
