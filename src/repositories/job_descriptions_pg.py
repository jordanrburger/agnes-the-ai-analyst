from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = "user_id, text, responsibilities, help_counts_hidden, updated_at"


def _row(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    value = row.get("responsibilities")
    if isinstance(value, str):
        value = json.loads(value)
    row["responsibilities"] = value if isinstance(value, list) else []
    return row


class JobDescriptionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM job_descriptions WHERE user_id = :u"), {"u": user_id})
                .mappings()
                .first()
            )
        return _row(row) if row is not None else None

    def get_many(self, user_ids: list[str]) -> dict[str, dict[str, Any]]:
        ids = sorted({u for u in user_ids if u})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM job_descriptions WHERE user_id = ANY(:ids)"), {"ids": ids}
                )
                .mappings()
                .all()
            )
        return {r["user_id"]: _row(r) for r in rows}

    def all_rows(self) -> dict[str, dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(f"SELECT {_COLUMNS} FROM job_descriptions")).mappings().all()
        return {r["user_id"]: _row(r) for r in rows}

    def upsert(
        self,
        user_id: str,
        *,
        text: str,
        responsibilities: list[dict[str, Any]],
        help_counts_hidden: bool,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"""INSERT INTO job_descriptions (user_id, text, responsibilities, help_counts_hidden, updated_at)
                           VALUES (:u, :text, CAST(:responsibilities AS jsonb), :hidden, now())
                           ON CONFLICT (user_id) DO UPDATE SET
                             text = EXCLUDED.text,
                             responsibilities = EXCLUDED.responsibilities,
                             help_counts_hidden = EXCLUDED.help_counts_hidden,
                             updated_at = now()
                           RETURNING {_COLUMNS}"""
                    ),
                    {
                        "u": user_id,
                        "text": text,
                        "responsibilities": json.dumps(list(responsibilities)),
                        "hidden": bool(help_counts_hidden),
                    },
                )
                .mappings()
                .one()
            )
        return _row(row)
