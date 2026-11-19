from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_FIELDS = (
    "evidence_key",
    "capability_id",
    "holder_kind",
    "holder_id",
    "kind",
    "ref",
    "receiver_user_id",
    "receiver_confirmed_at",
    "receiver_declined_at",
    "topic_id",
    "occurred_at",
)


class CapabilityEvidencePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_by_key(self, evidence_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM capability_evidence WHERE evidence_key = :k"), {"k": evidence_key})
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def answered_keys(self, keys: Iterable[str]) -> dict[str, dict[str, Any]]:
        wanted = sorted({k for k in keys if k})
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM capability_evidence WHERE evidence_key = ANY(:keys)"), {"keys": wanted}
                )
                .mappings()
                .all()
            )
        return {r["evidence_key"]: dict(r) for r in rows}

    def record(self, row: dict[str, Any]) -> dict[str, Any] | None:
        values = {field: row.get(field) for field in _FIELDS}
        values["id"] = row.get("id") or f"cev_{uuid.uuid4().hex[:16]}"
        columns = ("id", *_FIELDS)
        with self._engine.begin() as conn:
            inserted = (
                conn.execute(
                    sa.text(
                        f"INSERT INTO capability_evidence ({', '.join(columns)}) "
                        f"VALUES ({', '.join(':' + c for c in columns)}) "
                        "ON CONFLICT (evidence_key) DO NOTHING RETURNING *"
                    ),
                    values,
                )
                .mappings()
                .first()
            )
        return dict(inserted) if inserted is not None else None

    def record_ask(self, item: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO capability_evidence_asks "
                    "(id, evidence_key, receiver_user_id, holder_kind, holder_id, kind, ref, occurred_at, thread_id) "
                    "VALUES (:id, :evidence_key, :receiver_user_id, :holder_kind, :holder_id, :kind, :ref, "
                    ":occurred_at, :thread_id) ON CONFLICT (evidence_key) DO NOTHING"
                ),
                {
                    "id": f"cea_{uuid.uuid4().hex[:16]}",
                    "evidence_key": item["evidence_key"],
                    "receiver_user_id": item["receiver_user_id"],
                    "holder_kind": item["holder_kind"],
                    "holder_id": item["holder_id"],
                    "kind": item["kind"],
                    "ref": str(item["ref"])[:200],
                    "occurred_at": item["occurred_at"],
                    "thread_id": item.get("thread_id"),
                },
            )

    def asked(self, evidence_key: str, receiver_user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT evidence_key, kind, ref, holder_kind, holder_id, receiver_user_id, occurred_at, "
                        "thread_id FROM capability_evidence_asks WHERE evidence_key = :k AND receiver_user_id = :r"
                    ),
                    {"k": evidence_key, "r": receiver_user_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def confirmed_for_holder(self, holder_kind: str, holder_id: str, since: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM capability_evidence "
                        "WHERE holder_kind = :k AND holder_id = :h AND receiver_confirmed_at IS NOT NULL "
                        "AND occurred_at >= :since ORDER BY occurred_at, id"
                    ),
                    {"k": holder_kind, "h": holder_id, "since": since},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def link(self, evidence_ids: list[str], capability_id: str) -> int:
        ids = sorted({e for e in evidence_ids if e})
        if not ids:
            return 0
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE capability_evidence SET capability_id = :c WHERE id = ANY(:ids)"),
                {"c": capability_id, "ids": ids},
            )
        return int(result.rowcount or 0)

    def confirmations(self, capability_ids: list[str], since: datetime) -> dict[str, dict[str, Any]]:
        ids = sorted({c for c in capability_ids if c})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """WITH confirmed AS (
                         SELECT capability_id, receiver_user_id AS receiver, occurred_at, kind
                         FROM capability_evidence
                         WHERE capability_id = ANY(:ids) AND receiver_confirmed_at IS NOT NULL
                           AND occurred_at >= :since
                         UNION ALL
                         SELECT capability_id, helped_user_id, recorded_at, 'help_recorded'
                         FROM help_records
                         WHERE capability_id = ANY(:ids) AND state = 'confirmed' AND recorded_at >= :since
                       )
                       SELECT capability_id, count(DISTINCT receiver) AS confirmations,
                              max(occurred_at) AS last_evidence_at,
                              array_agg(DISTINCT kind ORDER BY kind) AS kinds
                       FROM confirmed GROUP BY capability_id"""
                ),
                {"ids": ids, "since": since},
            ).all()
        return {r[0]: {"confirmations": int(r[1]), "last_evidence_at": r[2], "kinds": list(r[3] or [])} for r in rows}

    def delegations_served(
        self, *, since: datetime, limit: int, agent_id: str | None = None, receiver_id: str | None = None
    ) -> list[dict[str, Any]]:
        clauses = [
            "cs.delegated_from IS NOT NULL",
            "cs.started_at >= :since",
            "ag.deleted_at IS NULL",
            "u.id <> ag.owner_user_id",
        ]
        params: dict[str, Any] = {"since": since, "limit": limit}
        if agent_id is not None:
            clauses.append("cs.agent_id = :agent")
            params["agent"] = agent_id
        if receiver_id is not None:
            clauses.append("u.id = :receiver")
            params["receiver"] = receiver_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT cs.id AS ref, cs.agent_id AS holder_id, u.id AS receiver_user_id, "
                        "cs.started_at AS occurred_at, cs.id AS thread_id "
                        "FROM chat_sessions cs JOIN agents ag ON ag.id = cs.agent_id "
                        "JOIN users u ON lower(u.email) = lower(cs.user_email) "
                        "AND u.deactivated_at IS NULL AND u.active AND u.kind = 'human' "
                        f"WHERE {' AND '.join(clauses)} ORDER BY cs.started_at DESC, cs.id LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def unlinked_confirmed_holders(self, since: datetime) -> list[tuple[str, str]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT holder_kind, holder_id FROM capability_evidence "
                    "WHERE receiver_confirmed_at IS NOT NULL AND capability_id IS NULL AND occurred_at >= :since "
                    "ORDER BY holder_kind, holder_id"
                ),
                {"since": since},
            ).all()
        return [(r[0], r[1]) for r in rows]


def live_person_sql(column: str) -> str:
    return (
        f"EXISTS (SELECT 1 FROM users lp WHERE lp.id = {column} "
        "AND lp.deactivated_at IS NULL AND lp.active AND lp.kind = 'human')"
    )
