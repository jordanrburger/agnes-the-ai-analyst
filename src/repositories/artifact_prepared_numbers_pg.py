from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_CONSENT_COLUMNS = (
    "artifact_id, user_id, generation, computation_digest, data_mode, credential_identity, source_ids, state, "
    "failure_count, last_call_count, last_open_at, last_prepared_at, last_error_code, planned_on, created_at, "
    "updated_at"
)
_RESUMED_BY_OPEN = ("paused_failures", "paused_budget", "paused_inactive", "paused_capacity")


def _consent(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    found = dict(row._mapping)
    try:
        found["source_ids"] = json.loads(found.get("source_ids") or "[]")
    except ValueError:
        found["source_ids"] = []
    return found


class ArtifactPreparedNumbersPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get_consent(self, artifact_id: str, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"SELECT {_CONSENT_COLUMNS} FROM artifact_prepared_consents "
                    "WHERE artifact_id = :aid AND user_id = :uid"
                ),
                {"aid": artifact_id, "uid": user_id},
            ).first()
        return _consent(row)

    def give_consent(
        self,
        *,
        artifact_id: str,
        user_id: str,
        computation_digest: str,
        data_mode: str,
        credential_identity: str | None,
        source_ids: list[str],
        now: datetime,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM artifact_prepared_results WHERE artifact_id = :aid AND user_id = :uid"),
                {"aid": artifact_id, "uid": user_id},
            )
            row = conn.execute(
                sa.text(
                    f"""
                    INSERT INTO artifact_prepared_consents AS c
                           (artifact_id, user_id, generation, computation_digest, data_mode, credential_identity,
                            source_ids, state, failure_count, last_open_at, created_at, updated_at)
                    VALUES (:aid, :uid, nextval('artifact_prepared_consent_generation_seq'), :digest, :mode, :cred,
                            :sources, 'active', 0, :now, :now, :now)
                    ON CONFLICT (artifact_id, user_id) DO UPDATE SET
                           generation = EXCLUDED.generation,
                           computation_digest = EXCLUDED.computation_digest,
                           data_mode = EXCLUDED.data_mode,
                           credential_identity = EXCLUDED.credential_identity,
                           source_ids = EXCLUDED.source_ids,
                           state = 'active',
                           failure_count = 0,
                           last_error_code = NULL,
                           last_open_at = EXCLUDED.last_open_at,
                           updated_at = EXCLUDED.updated_at
                    RETURNING {_CONSENT_COLUMNS}
                    """
                ),
                {
                    "aid": artifact_id,
                    "uid": user_id,
                    "digest": computation_digest,
                    "mode": data_mode,
                    "cred": credential_identity,
                    "sources": json.dumps(sorted(set(source_ids))),
                    "now": now,
                },
            ).first()
        found = _consent(row)
        assert found is not None
        return found

    def withdraw(self, artifact_id: str, user_id: str) -> bool:
        with self._engine.begin() as conn:
            gone = conn.execute(
                sa.text("DELETE FROM artifact_prepared_consents WHERE artifact_id = :aid AND user_id = :uid"),
                {"aid": artifact_id, "uid": user_id},
            ).rowcount
        return bool(gone)

    def withdraw_all_for_user(self, user_id: str) -> int:
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text("DELETE FROM artifact_prepared_consents WHERE user_id = :uid"), {"uid": user_id}
                ).rowcount
                or 0
            )

    def withdraw_for_source(self, user_id: str, source_id: str) -> int:
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "DELETE FROM artifact_prepared_consents WHERE user_id = :uid "
                        "AND jsonb_exists(CAST(source_ids AS JSONB), CAST(:sid AS TEXT))"
                    ),
                    {"uid": user_id, "sid": source_id},
                ).rowcount
                or 0
            )

    def withdraw_everything(self) -> int:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM artifact_prepared_results"))
            return int(conn.execute(sa.text("DELETE FROM artifact_prepared_consents")).rowcount or 0)

    def withdraw_unservable(self) -> int:
        with self._engine.begin() as conn:
            gone = conn.execute(
                sa.text(
                    """
                    DELETE FROM artifact_prepared_consents c
                     USING artifacts a, users u
                     WHERE a.id = c.artifact_id AND u.id = c.user_id
                       AND (a.status = 'trashed' OR a.data_mode <> 'viewer'
                            OR NOT u.active OR u.deactivated_at IS NOT NULL)
                    """
                )
            ).rowcount
        return int(gone or 0)

    def consent_page(self, after: tuple[str, str] | None, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_CONSENT_COLUMNS} FROM artifact_prepared_consents "
                    "WHERE (CAST(:a AS TEXT) IS NULL OR (artifact_id, user_id) > (CAST(:a AS TEXT), CAST(:u AS TEXT))) "
                    "ORDER BY artifact_id, user_id LIMIT :limit"
                ),
                {"a": after[0] if after else None, "u": after[1] if after else None, "limit": limit},
            ).all()
        return [found for found in (_consent(row) for row in rows) if found is not None]

    def has_any(self) -> bool:
        with self._engine.connect() as conn:
            return conn.execute(sa.text("SELECT 1 FROM artifact_prepared_consents LIMIT 1")).first() is not None

    def set_state(
        self,
        artifact_id: str,
        user_id: str,
        generation: int,
        state: str,
        *,
        error_code: str | None = None,
        drop_result: bool = False,
    ) -> bool:
        with self._engine.begin() as conn:
            changed = conn.execute(
                sa.text(
                    "UPDATE artifact_prepared_consents SET state = :state, "
                    "last_error_code = COALESCE(:code, last_error_code), updated_at = now() "
                    "WHERE artifact_id = :aid AND user_id = :uid AND generation = :gen"
                ),
                {"aid": artifact_id, "uid": user_id, "gen": generation, "state": state, "code": error_code},
            ).rowcount
            if changed and drop_result:
                conn.execute(
                    sa.text("DELETE FROM artifact_prepared_results WHERE artifact_id = :aid AND user_id = :uid"),
                    {"aid": artifact_id, "uid": user_id},
                )
        return bool(changed)

    def record_open(self, artifact_id: str, user_id: str, now: datetime) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    f"""
                    UPDATE artifact_prepared_consents SET
                           last_open_at = :now,
                           state = CASE WHEN state IN :resumed THEN 'active' ELSE state END,
                           failure_count = CASE WHEN state IN :resumed THEN 0 ELSE failure_count END,
                           updated_at = now()
                     WHERE artifact_id = :aid AND user_id = :uid
                    RETURNING {_CONSENT_COLUMNS}
                    """
                ).bindparams(sa.bindparam("resumed", expanding=True)),
                {"aid": artifact_id, "uid": user_id, "now": now, "resumed": list(_RESUMED_BY_OPEN)},
            ).first()
        return _consent(row)

    def record_preparation(
        self,
        artifact_id: str,
        user_id: str,
        generation: int,
        *,
        ok: bool,
        state: str,
        error_code: str | None,
        call_count: int | None,
        now: datetime,
    ) -> bool:
        with self._engine.begin() as conn:
            changed = conn.execute(
                sa.text(
                    """
                    UPDATE artifact_prepared_consents SET
                           state = :state,
                           failure_count = CASE WHEN :ok THEN 0 ELSE failure_count + 1 END,
                           last_error_code = :code,
                           last_call_count = COALESCE(:calls, last_call_count),
                           last_prepared_at = CASE WHEN :ok THEN :now ELSE last_prepared_at END,
                           updated_at = now()
                     WHERE artifact_id = :aid AND user_id = :uid AND generation = :gen
                    """
                ),
                {
                    "aid": artifact_id,
                    "uid": user_id,
                    "gen": generation,
                    "ok": ok,
                    "state": state,
                    "code": error_code,
                    "calls": call_count,
                    "now": now,
                },
            ).rowcount
        return bool(changed)

    def mark_planned(self, artifact_id: str, user_id: str, generation: int, day: str) -> bool:
        with self._engine.begin() as conn:
            changed = conn.execute(
                sa.text(
                    "UPDATE artifact_prepared_consents SET planned_on = :day, updated_at = now() "
                    "WHERE artifact_id = :aid AND user_id = :uid AND generation = :gen "
                    "AND (planned_on IS NULL OR planned_on <> :day)"
                ),
                {"aid": artifact_id, "uid": user_id, "gen": generation, "day": day},
            ).rowcount
        return bool(changed)

    def release_planned(self, artifact_id: str, user_id: str, generation: int, day: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_prepared_consents SET planned_on = NULL, updated_at = now() "
                    "WHERE artifact_id = :aid AND user_id = :uid AND generation = :gen AND planned_on = :day"
                ),
                {"aid": artifact_id, "uid": user_id, "gen": generation, "day": day},
            )

    def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """
                    SELECT c.artifact_id, c.state, c.last_open_at, c.last_prepared_at, c.last_error_code,
                           c.created_at, a.title, a.share_id, r.computed_at, r.expires_at
                      FROM artifact_prepared_consents c
                      JOIN artifacts a ON a.id = c.artifact_id
                      LEFT JOIN artifact_prepared_results r
                        ON r.artifact_id = c.artifact_id AND r.user_id = c.user_id
                     WHERE c.user_id = :uid
                     ORDER BY a.title, c.artifact_id
                    """
                ),
                {"uid": user_id},
            ).all()
        return [dict(row._mapping) for row in rows]

    def list_consents(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT {_CONSENT_COLUMNS} FROM artifact_prepared_consents ORDER BY artifact_id, user_id")
            ).all()
        return [found for found in (_consent(row) for row in rows) if found is not None]

    def count_for_artifact(self, artifact_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT count(*) FROM artifact_prepared_consents WHERE artifact_id = :aid"),
                    {"aid": artifact_id},
                ).scalar()
                or 0
            )

    def state_counts(self) -> dict[str, Any]:
        with self._engine.connect() as conn:
            states = conn.execute(
                sa.text("SELECT state, count(*) FROM artifact_prepared_consents GROUP BY state")
            ).all()
            codes = conn.execute(
                sa.text(
                    "SELECT last_error_code, count(*) FROM artifact_prepared_consents "
                    "WHERE last_error_code IS NOT NULL GROUP BY last_error_code"
                )
            ).all()
            kept = conn.execute(sa.text("SELECT count(*) FROM artifact_prepared_results")).scalar()
        return {
            "states": {str(state): int(count) for state, count in states},
            "error_codes": {str(code): int(count) for code, count in codes},
            "kept_results": int(kept or 0),
        }

    def lock_consent(self, conn: Connection, artifact_id: str, user_id: str) -> dict[str, Any] | None:
        row = conn.execute(
            sa.text(
                f"SELECT {_CONSENT_COLUMNS} FROM artifact_prepared_consents "
                "WHERE artifact_id = :aid AND user_id = :uid FOR UPDATE"
            ),
            {"aid": artifact_id, "uid": user_id},
        ).first()
        return _consent(row)

    def write_result(
        self,
        conn: Connection,
        *,
        artifact_id: str,
        user_id: str,
        generation: int,
        binding_digest: str,
        wrapped_key: bytes,
        key_version: int,
        nonce: bytes,
        ciphertext: bytes,
        computed_at: datetime,
        expires_at: datetime,
    ) -> None:
        conn.execute(
            sa.text(
                """
                INSERT INTO artifact_prepared_results
                       (artifact_id, user_id, consent_generation, binding_digest, wrapped_key, key_version,
                        nonce, ciphertext, size_bytes, computed_at, expires_at)
                VALUES (:aid, :uid, :gen, :binding, :wrapped, :kv, :nonce, :ct, :size, :computed, :expires)
                ON CONFLICT (artifact_id, user_id) DO UPDATE SET
                       consent_generation = EXCLUDED.consent_generation,
                       binding_digest = EXCLUDED.binding_digest,
                       wrapped_key = EXCLUDED.wrapped_key,
                       key_version = EXCLUDED.key_version,
                       nonce = EXCLUDED.nonce,
                       ciphertext = EXCLUDED.ciphertext,
                       size_bytes = EXCLUDED.size_bytes,
                       computed_at = EXCLUDED.computed_at,
                       expires_at = EXCLUDED.expires_at
                 WHERE artifact_prepared_results.computed_at <= EXCLUDED.computed_at
                    OR artifact_prepared_results.consent_generation <> EXCLUDED.consent_generation
                """
            ),
            {
                "aid": artifact_id,
                "uid": user_id,
                "gen": generation,
                "binding": binding_digest,
                "wrapped": wrapped_key,
                "kv": key_version,
                "nonce": nonce,
                "ct": ciphertext,
                "size": len(ciphertext),
                "computed": computed_at,
                "expires": expires_at,
            },
        )

    def get_result(self, artifact_id: str, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT artifact_id, user_id, consent_generation, binding_digest, wrapped_key, key_version, "
                    "nonce, ciphertext, size_bytes, computed_at, expires_at FROM artifact_prepared_results "
                    "WHERE artifact_id = :aid AND user_id = :uid"
                ),
                {"aid": artifact_id, "uid": user_id},
            ).first()
        return dict(row._mapping) if row is not None else None

    def result_key(self, artifact_id: str, user_id: str, generation: int) -> tuple[bytes, int] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT wrapped_key, key_version FROM artifact_prepared_results "
                    "WHERE artifact_id = :aid AND user_id = :uid AND consent_generation = :gen"
                ),
                {"aid": artifact_id, "uid": user_id, "gen": generation},
            ).first()
        return (bytes(row[0]), int(row[1])) if row is not None else None

    def delete_result(self, artifact_id: str, user_id: str) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text("DELETE FROM artifact_prepared_results WHERE artifact_id = :aid AND user_id = :uid"),
                    {"aid": artifact_id, "uid": user_id},
                ).rowcount
            )

    def delete_expired(self, now: datetime) -> int:
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text("DELETE FROM artifact_prepared_results WHERE expires_at <= :now"), {"now": now}
                ).rowcount
                or 0
            )

    def result_bindings(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT artifact_id, user_id, consent_generation, binding_digest FROM artifact_prepared_results"
                )
            ).all()
        return [dict(row._mapping) for row in rows]
