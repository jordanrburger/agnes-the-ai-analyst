from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

COLUMNS = "source, scim_id, person_id, external_id, user_name, active, meta_version, raw, created_at, updated_at"


class DuplicateUserName(Exception):
    pass


class StaleResource(Exception):
    pass


class ResourceGone(Exception):
    pass


def _row(found: Any) -> dict[str, Any]:
    row = dict(found)
    if isinstance(row.get("raw"), str):
        row["raw"] = json.loads(row["raw"])
    row["scim_id"] = str(row["scim_id"])
    return row


def insert_in(
    conn: sa.Connection,
    source: str,
    scim_id: str,
    person_id: str,
    *,
    external_id: str | None,
    user_name: str,
    active: bool,
    raw: dict[str, Any],
) -> dict[str, Any]:
    found = (
        conn.execute(
            sa.text(
                f"""INSERT INTO directory_scim_resources
                      (source, scim_id, person_id, external_id, user_name, active, raw)
                    VALUES (:s, CAST(:i AS uuid), :p, :e, :u, :a, CAST(:raw AS jsonb))
                    RETURNING {COLUMNS}"""
            ),
            {
                "s": source,
                "i": scim_id,
                "p": person_id,
                "e": external_id,
                "u": user_name,
                "a": active,
                "raw": json.dumps(raw),
            },
        )
        .mappings()
        .one()
    )
    return _row(found)


def update_in(
    conn: sa.Connection,
    source: str,
    scim_id: str,
    person_id: str,
    *,
    external_id: str | None,
    user_name: str,
    active: bool,
    raw: dict[str, Any],
) -> dict[str, Any]:
    found = (
        conn.execute(
            sa.text(
                f"""UPDATE directory_scim_resources SET
                      person_id = :p, external_id = :e, user_name = :u, active = :a,
                      raw = CAST(:raw AS jsonb), meta_version = meta_version + 1, updated_at = now()
                    WHERE source = :s AND scim_id = CAST(:i AS uuid)
                    RETURNING {COLUMNS}"""
            ),
            {
                "s": source,
                "i": scim_id,
                "p": person_id,
                "e": external_id,
                "u": user_name,
                "a": active,
                "raw": json.dumps(raw),
            },
        )
        .mappings()
        .one()
    )
    return _row(found)


def delete_in(conn: sa.Connection, source: str, scim_id: str) -> str | None:
    found = conn.execute(
        sa.text(
            "DELETE FROM directory_scim_resources WHERE source = :s AND scim_id = CAST(:i AS uuid) RETURNING person_id"
        ),
        {"s": source, "i": scim_id},
    ).first()
    return found[0] if found else None


class DirectoryScimPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, source: str, scim_id: str) -> dict[str, Any] | None:
        try:
            with self._engine.connect() as conn:
                found = (
                    conn.execute(
                        sa.text(
                            f"SELECT {COLUMNS} FROM directory_scim_resources WHERE source = :s AND scim_id = CAST(:i AS uuid)"
                        ),
                        {"s": source, "i": scim_id},
                    )
                    .mappings()
                    .first()
                )
        except sa.exc.DataError:
            return None
        return _row(found) if found else None

    def find(
        self,
        source: str,
        *,
        user_name: str | None = None,
        external_id: str | None = None,
        scim_id: str | None = None,
        start: int = 1,
        count: int = 100,
    ) -> tuple[int, list[dict[str, Any]]]:
        clauses = ["source = :s"]
        params: dict[str, Any] = {"s": source, "limit": count, "offset": max(start - 1, 0)}
        if user_name is not None:
            clauses.append("lower(user_name) = lower(:u)")
            params["u"] = user_name
        if external_id is not None:
            clauses.append("external_id = :e")
            params["e"] = external_id
        if scim_id is not None:
            clauses.append("scim_id::text = :i")
            params["i"] = scim_id.lower()
        where = " AND ".join(clauses)
        with self._engine.connect() as conn:
            total = conn.execute(
                sa.text(f"SELECT count(*) FROM directory_scim_resources WHERE {where}"), params
            ).scalar_one()
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {COLUMNS} FROM directory_scim_resources WHERE {where} "
                        "ORDER BY created_at, scim_id LIMIT :limit OFFSET :offset"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return int(total), [_row(r) for r in rows]

    def insert(
        self,
        source: str,
        scim_id: str,
        person_id: str,
        *,
        external_id: str | None,
        user_name: str,
        active: bool,
        raw: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            with self._engine.begin() as conn:
                return insert_in(
                    conn,
                    source,
                    scim_id,
                    person_id,
                    external_id=external_id,
                    user_name=user_name,
                    active=active,
                    raw=raw,
                )
        except IntegrityError as exc:
            raise DuplicateUserName(user_name) from exc

    def update(
        self,
        source: str,
        scim_id: str,
        person_id: str,
        *,
        external_id: str | None,
        user_name: str,
        active: bool,
        raw: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            with self._engine.begin() as conn:
                return update_in(
                    conn,
                    source,
                    scim_id,
                    person_id,
                    external_id=external_id,
                    user_name=user_name,
                    active=active,
                    raw=raw,
                )
        except IntegrityError as exc:
            raise DuplicateUserName(user_name) from exc

    def delete(self, source: str, scim_id: str) -> str | None:
        with self._engine.begin() as conn:
            return delete_in(conn, source, scim_id)

    def count(self, source: str) -> int:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT count(*) FROM directory_scim_resources WHERE source = :s"), {"s": source}
            ).scalar_one()
