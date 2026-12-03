from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.chat_admin_changes import ChatAdminChange

_TABLE = ChatAdminChange.__table__
_SESSIONS = sa.table("chat_sessions", sa.column("id"))
_NO_SESSION = ~sa.exists().where(_SESSIONS.c.id == _TABLE.c.chat_session_id)
CONTEXT_CLOSED = "context_closed"
_LISTED = tuple(c for c in _TABLE.c if c.name not in ("request_encrypted", "result_encrypted"))
_STALE_APPROVED = timedelta(minutes=5)
_RESULT_RETENTION = timedelta(hours=1)
_TERMINAL = ("executed", "failed", "declined", "expired")


@dataclass(frozen=True)
class HoldLimits:
    per_session: int
    per_person: int
    per_session_since: int
    since: datetime


class HoldLimitExceeded(Exception):
    pass


def _seal(payload: dict[str, Any] | bytes | None) -> bytes | None:
    if payload is None:
        return None
    from app.secrets_vault import encrypt_secret

    if isinstance(payload, (bytes, bytearray)):
        return encrypt_secret(json.dumps({"b64": base64.b64encode(bytes(payload)).decode("ascii")}))
    return encrypt_secret(json.dumps({"json": payload}))


def _unseal(token: Any) -> dict[str, Any] | bytes | None:
    if token is None:
        return None
    from app.secrets_vault import decrypt_secret

    data = json.loads(decrypt_secret(bytes(token)))
    return base64.b64decode(data["b64"]) if "b64" in data else data["json"]


class ChatAdminChangesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def _transition(
        self,
        change_id: str,
        *,
        from_states: tuple[str, ...],
        values: dict[str, Any],
        extra_where: list[Any] | None = None,
        terminal: bool = False,
        now: datetime,
    ) -> dict[str, Any] | None:
        values = dict(values)
        if terminal:
            values["finished_at"] = now
            values["request_encrypted"] = None
        stmt = (
            sa.update(_TABLE)
            .where(_TABLE.c.id == change_id, _TABLE.c.state.in_(from_states), *(extra_where or []))
            .values(**values)
            .returning(*_TABLE.c)
        )
        with self._engine.begin() as conn:
            row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None

    def create_ask(
        self,
        *,
        id: str,
        chat_session_id: str,
        user_id: str,
        turn_id: str | None,
        category: str,
        ask_reason: Any,
        initiator: str,
        tool_name: str | None,
        method: str,
        path: str,
        route_template: str | None,
        content_type: str | None,
        request_digest: str,
        request: dict[str, Any] | bytes | None,
        preview: dict[str, Any] | None,
        expires_at: datetime | None,
        now: datetime,
        limits: HoldLimits | None = None,
        expired_out: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        stmt = (
            pg_insert(_TABLE)
            .values(
                id=id,
                chat_session_id=chat_session_id,
                user_id=user_id,
                turn_id=turn_id,
                category=category,
                policy="ask",
                ask_reason=ask_reason,
                initiator=initiator,
                tool_name=tool_name,
                method=method,
                path=path,
                route_template=route_template,
                content_type=content_type,
                request_digest=request_digest,
                request_encrypted=_seal(request),
                preview=preview,
                state="pending",
                created_at=now,
                expires_at=expires_at,
            )
            .on_conflict_do_nothing(
                index_elements=["chat_session_id", "request_digest"],
                index_where=sa.text("state = 'pending'"),
            )
            .returning(*_TABLE.c)
        )
        with self._engine.begin() as conn:
            if limits is not None:
                conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"chat_admin_hold:{user_id}"})
                due = conn.execute(
                    sa.update(_TABLE)
                    .where(_TABLE.c.user_id == user_id, _TABLE.c.state == "pending", _TABLE.c.expires_at <= now)
                    .values(state="expired", state_reason="timeout", finished_at=now, request_encrypted=None)
                    .returning(*_LISTED)
                ).mappings()
                if expired_out is not None:
                    expired_out.extend(dict(r) for r in due)
                orphaned = conn.execute(
                    sa.update(_TABLE)
                    .where(_TABLE.c.user_id == user_id, _TABLE.c.state == "pending", _NO_SESSION)
                    .values(state="expired", state_reason=CONTEXT_CLOSED, finished_at=now, request_encrypted=None)
                    .returning(*_LISTED)
                ).mappings()
                if expired_out is not None:
                    expired_out.extend(dict(r) for r in orphaned)
                identical = (
                    conn.execute(
                        sa.select(*_TABLE.c).where(
                            _TABLE.c.chat_session_id == chat_session_id,
                            _TABLE.c.request_digest == request_digest,
                            _TABLE.c.state == "pending",
                        )
                    )
                    .mappings()
                    .first()
                )
                if identical is not None:
                    return dict(identical), False
                pending = sa.select(sa.func.count()).select_from(_TABLE).where(_TABLE.c.state == "pending")
                in_session = conn.execute(pending.where(_TABLE.c.chat_session_id == chat_session_id)).scalar_one()
                for_person = conn.execute(pending.where(_TABLE.c.user_id == user_id)).scalar_one()
                asked = conn.execute(
                    sa.select(sa.func.count())
                    .select_from(_TABLE)
                    .where(
                        _TABLE.c.chat_session_id == chat_session_id,
                        _TABLE.c.policy == "ask",
                        _TABLE.c.created_at >= limits.since,
                    )
                ).scalar_one()
                if (
                    in_session >= limits.per_session
                    or for_person >= limits.per_person
                    or asked >= limits.per_session_since
                ):
                    raise HoldLimitExceeded()
            row = conn.execute(stmt).mappings().first()
            if row is not None:
                return dict(row), True
            existing = (
                conn.execute(
                    sa.select(*_TABLE.c).where(
                        _TABLE.c.chat_session_id == chat_session_id,
                        _TABLE.c.request_digest == request_digest,
                        _TABLE.c.state == "pending",
                    )
                )
                .mappings()
                .first()
            )
        if existing is None:
            return self.create_ask(
                id=id,
                chat_session_id=chat_session_id,
                user_id=user_id,
                turn_id=turn_id,
                category=category,
                ask_reason=ask_reason,
                initiator=initiator,
                tool_name=tool_name,
                method=method,
                path=path,
                route_template=route_template,
                content_type=content_type,
                request_digest=request_digest,
                request=request,
                preview=preview,
                expires_at=expires_at,
                now=now,
                limits=limits,
                expired_out=expired_out,
            )
        return dict(existing), False

    def record_allow(
        self,
        *,
        id: str,
        chat_session_id: str,
        user_id: str,
        turn_id: str | None,
        category: str,
        initiator: str,
        tool_name: str | None,
        method: str,
        path: str,
        route_template: str | None,
        content_type: str | None,
        request_digest: str,
        preview: dict[str, Any] | None,
        state: str,
        result_status: int | None,
        now: datetime,
    ) -> dict[str, Any]:
        stmt = (
            sa.insert(_TABLE)
            .values(
                id=id,
                chat_session_id=chat_session_id,
                user_id=user_id,
                turn_id=turn_id,
                category=category,
                policy="allow",
                initiator=initiator,
                tool_name=tool_name,
                method=method,
                path=path,
                route_template=route_template,
                content_type=content_type,
                request_digest=request_digest,
                preview=preview,
                state=state,
                created_at=now,
                executed_at=now,
                finished_at=now,
                result_status=result_status,
            )
            .returning(*_TABLE.c)
        )
        with self._engine.begin() as conn:
            return dict(conn.execute(stmt).mappings().one())

    def get(self, change_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(*_TABLE.c).where(_TABLE.c.id == change_id)).mappings().first()
        return dict(row) if row else None

    def get_request(self, change_id: str) -> dict[str, Any] | bytes | None:
        with self._engine.connect() as conn:
            token = conn.execute(
                sa.select(_TABLE.c.request_encrypted).where(_TABLE.c.id == change_id)
            ).scalar_one_or_none()
        return _unseal(token)

    def get_result(self, change_id: str) -> dict[str, Any] | bytes | None:
        with self._engine.connect() as conn:
            token = conn.execute(
                sa.select(_TABLE.c.result_encrypted).where(_TABLE.c.id == change_id)
            ).scalar_one_or_none()
        return _unseal(token)

    def list_for_session(self, chat_session_id: str, user_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        stmt = (
            sa.select(*_LISTED)
            .where(_TABLE.c.chat_session_id == chat_session_id, _TABLE.c.user_id == user_id)
            .order_by(_TABLE.c.created_at.desc(), _TABLE.c.id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def list_for_user(self, user_id: str, *, before: datetime | None = None, limit: int = 50) -> list[dict[str, Any]]:
        stmt = sa.select(*_LISTED).where(_TABLE.c.user_id == user_id)
        if before is not None:
            stmt = stmt.where(_TABLE.c.created_at < before)
        stmt = stmt.order_by(_TABLE.c.created_at.desc(), _TABLE.c.id).limit(limit)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def count_pending(self, *, user_id: str | None = None, chat_session_id: str | None = None) -> int:
        stmt = sa.select(sa.func.count()).select_from(_TABLE).where(_TABLE.c.state == "pending")
        if user_id is not None:
            stmt = stmt.where(_TABLE.c.user_id == user_id)
        if chat_session_id is not None:
            stmt = stmt.where(_TABLE.c.chat_session_id == chat_session_id)
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar_one())

    def count_asked_since(self, chat_session_id: str, since: datetime) -> int:
        stmt = (
            sa.select(sa.func.count())
            .select_from(_TABLE)
            .where(
                _TABLE.c.chat_session_id == chat_session_id,
                _TABLE.c.policy == "ask",
                _TABLE.c.created_at >= since,
            )
        )
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar_one())

    def declined_digest_since(self, chat_session_id: str, request_digest: str, since: datetime) -> bool:
        stmt = (
            sa.select(sa.literal(1))
            .where(
                _TABLE.c.chat_session_id == chat_session_id,
                _TABLE.c.request_digest == request_digest,
                _TABLE.c.state == "declined",
                _TABLE.c.decided_at >= since,
            )
            .limit(1)
        )
        with self._engine.connect() as conn:
            return conn.execute(stmt).first() is not None

    def declines_since(self, chat_session_id: str, since: datetime) -> int:
        stmt = (
            sa.select(sa.func.count())
            .select_from(_TABLE)
            .where(
                _TABLE.c.chat_session_id == chat_session_id,
                _TABLE.c.state == "declined",
                _TABLE.c.decided_at >= since,
            )
        )
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar_one())

    def executed_identical_since(self, chat_session_id: str, request_digest: str, since: datetime) -> datetime | None:
        ran_at = sa.func.coalesce(_TABLE.c.executed_at, _TABLE.c.finished_at)
        stmt = sa.select(sa.func.max(ran_at)).where(
            _TABLE.c.chat_session_id == chat_session_id,
            _TABLE.c.request_digest == request_digest,
            sa.or_(
                _TABLE.c.state == "executed",
                sa.and_(_TABLE.c.state == "failed", _TABLE.c.state_reason == "outcome_unknown"),
            ),
            ran_at >= since,
        )
        with self._engine.connect() as conn:
            return conn.execute(stmt).scalar_one()

    def count_allow_in_turn(self, chat_session_id: str, turn_id: str) -> int:
        stmt = (
            sa.select(sa.func.count())
            .select_from(_TABLE)
            .where(
                _TABLE.c.chat_session_id == chat_session_id,
                _TABLE.c.turn_id == turn_id,
                _TABLE.c.policy == "allow",
            )
        )
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar_one())

    def approve(self, change_id: str, *, by_user_id: str, execution_jti: str, now: datetime) -> dict[str, Any] | None:
        return self._transition(
            change_id,
            from_states=("pending",),
            extra_where=[sa.or_(_TABLE.c.expires_at.is_(None), _TABLE.c.expires_at > now)],
            values={
                "state": "approved",
                "decided_at": now,
                "decided_by_user_id": by_user_id,
                "execution_jti": execution_jti,
            },
            now=now,
        )

    def decline(
        self, change_id: str, *, by_user_id: str, now: datetime, reason: str | None = None
    ) -> dict[str, Any] | None:
        return self._transition(
            change_id,
            from_states=("pending",),
            values={
                "state": "declined",
                "state_reason": reason,
                "decided_at": now,
                "decided_by_user_id": by_user_id,
            },
            terminal=True,
            now=now,
        )

    def expire(self, change_id: str, *, reason: str, now: datetime) -> dict[str, Any] | None:
        return self._transition(
            change_id,
            from_states=("pending",),
            values={"state": "expired", "state_reason": reason},
            terminal=True,
            now=now,
        )

    def claim_execution(self, change_id: str, *, execution_jti: str, now: datetime) -> dict[str, Any] | None:
        return self._transition(
            change_id,
            from_states=("approved",),
            extra_where=[_TABLE.c.execution_jti == execution_jti, _TABLE.c.execution_started_at.is_(None)],
            values={"execution_started_at": now},
            now=now,
        )

    def finish(
        self,
        change_id: str,
        *,
        state: str,
        now: datetime,
        state_reason: str | None = None,
        result_status: int | None = None,
        result_content_type: str | None = None,
        result: dict[str, Any] | bytes | None = None,
        result_truncated: bool = False,
    ) -> dict[str, Any] | None:
        if state not in ("executed", "failed"):
            raise ValueError(f"finish state must be executed or failed, got {state!r}")
        return self._transition(
            change_id,
            from_states=("approved",),
            extra_where=[_TABLE.c.execution_started_at.is_not(None)],
            values={
                "state": state,
                "state_reason": state_reason,
                "executed_at": now,
                "result_status": result_status,
                "result_content_type": result_content_type,
                "result_encrypted": _seal(result),
                "result_truncated": result_truncated,
            },
            terminal=True,
            now=now,
        )

    def mark_result_read(self, change_id: str, *, now: datetime) -> bool:
        stmt = (
            sa.update(_TABLE)
            .where(
                _TABLE.c.id == change_id,
                _TABLE.c.state.in_(_TERMINAL),
                _TABLE.c.result_read_at.is_(None),
            )
            .values(result_read_at=now)
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount == 1

    def reap_stale_approved(self, *, now: datetime) -> list[dict[str, Any]]:
        stmt = (
            sa.update(_TABLE)
            .where(_TABLE.c.state == "approved", _TABLE.c.decided_at < now - _STALE_APPROVED)
            .values(
                state="failed",
                state_reason="outcome_unknown",
                finished_at=now,
                request_encrypted=None,
            )
            .returning(*_LISTED)
        )
        with self._engine.begin() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def expire_due(self, *, now: datetime) -> list[dict[str, Any]]:
        stmt = (
            sa.update(_TABLE)
            .where(_TABLE.c.state == "pending", _TABLE.c.expires_at <= now)
            .values(state="expired", state_reason="timeout", finished_at=now, request_encrypted=None)
            .returning(*_LISTED)
        )
        with self._engine.begin() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def expire_orphaned(self, *, now: datetime) -> list[dict[str, Any]]:
        stmt = (
            sa.update(_TABLE)
            .where(_TABLE.c.state == "pending", _NO_SESSION)
            .values(state="expired", state_reason=CONTEXT_CLOSED, finished_at=now, request_encrypted=None)
            .returning(*_LISTED)
        )
        with self._engine.begin() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def purge(self, *, now: datetime) -> int:
        stmt = (
            sa.update(_TABLE)
            .where(
                _TABLE.c.finished_at < now - _RESULT_RETENTION,
                sa.or_(
                    _TABLE.c.result_encrypted.is_not(None),
                    _TABLE.c.request_encrypted.is_not(None),
                    _TABLE.c.preview.is_not(None),
                ),
            )
            .values(result_encrypted=None, request_encrypted=None, preview=None)
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount
