from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_GUEST_COLUMNS = (
    "g.id, g.artifact_id, g.email_canonical, g.display_name, g.level, g.expires_at, g.revoked_at, "
    "g.invited_by, g.created_at, g.last_sign_in_at, g.generation, "
    "(g.revoked_at IS NULL AND g.expires_at > now()) AS live"
)

_CHALLENGE_COLUMNS = "c.id, c.guest_id, c.link_verifier, c.code_verifier, c.attempts, c.generation, c.epoch"

_LIVE_CHALLENGE = "c.consumed_at IS NULL AND c.expires_at > now() AND c.attempts < :max_attempts"


def _row(result: Any) -> dict | None:
    row = result.mappings().first()
    return dict(row) if row is not None else None


class ArtifactGuestsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, guest_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(f"SELECT {_GUEST_COLUMNS} FROM artifact_guests g WHERE g.id = :g"), {"g": guest_id}
                )
            )

    def get_by_email(self, artifact_id: str, email: str) -> dict | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        f"SELECT {_GUEST_COLUMNS} FROM artifact_guests g WHERE g.artifact_id = :a AND g.email_canonical = :e"
                    ),
                    {"a": artifact_id, "e": email},
                )
            )

    def list_for_artifact(self, artifact_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_GUEST_COLUMNS} FROM artifact_guests g WHERE g.artifact_id = :a ORDER BY g.created_at, g.id"
                ),
                {"a": artifact_id},
            ).mappings()
            return [dict(row) for row in rows]

    def current_epoch(self) -> int:
        with self._engine.connect() as conn:
            return self._epoch(conn)

    def bump_epoch(self) -> int:
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_guest_epoch (id, epoch) VALUES (1, 1) "
                        "ON CONFLICT (id) DO UPDATE SET epoch = artifact_guest_epoch.epoch + 1 RETURNING epoch"
                    )
                ).scalar_one()
            )

    def invite(
        self,
        *,
        guest_id: str,
        artifact_id: str,
        email: str,
        display_name: str,
        level: str,
        expires_at: datetime,
        invited_by: str,
    ) -> dict | None:
        with self._engine.begin() as conn:
            eligible = conn.execute(
                sa.text(
                    "SELECT 1 FROM artifacts WHERE id = :a AND status <> 'trashed' "
                    "AND COALESCE(data_mode, 'none') = 'none' FOR SHARE"
                ),
                {"a": artifact_id},
            ).first()
            if eligible is None:
                return None
            row = _row(
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_guests AS g "
                        "(id, artifact_id, email_canonical, display_name, level, expires_at, invited_by) "
                        "VALUES (:id, :a, :e, :n, :l, :x, :by) "
                        "ON CONFLICT (artifact_id, email_canonical) DO UPDATE SET "
                        "display_name = EXCLUDED.display_name, level = EXCLUDED.level, "
                        "expires_at = EXCLUDED.expires_at, invited_by = EXCLUDED.invited_by, revoked_at = NULL, "
                        f"generation = g.generation + 1 RETURNING {_GUEST_COLUMNS}"
                    ),
                    {
                        "id": guest_id,
                        "a": artifact_id,
                        "e": email,
                        "n": display_name,
                        "l": level,
                        "x": expires_at,
                        "by": invited_by,
                    },
                )
            )
            if row is not None:
                self._close_challenges(conn, str(row["id"]))
            return row

    def set_level(self, guest_id: str, level: str) -> dict | None:
        with self._engine.begin() as conn:
            row = _row(
                conn.execute(
                    sa.text(
                        "UPDATE artifact_guests AS g SET level = :l, generation = g.generation + 1 "
                        f"WHERE g.id = :g AND g.revoked_at IS NULL RETURNING {_GUEST_COLUMNS}"
                    ),
                    {"g": guest_id, "l": level},
                )
            )
            if row is not None:
                self._close_challenges(conn, guest_id)
            return row

    def extend(self, guest_id: str, expires_at: datetime) -> dict | None:
        with self._engine.begin() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        "UPDATE artifact_guests AS g SET expires_at = :x "
                        f"WHERE g.id = :g AND g.revoked_at IS NULL RETURNING {_GUEST_COLUMNS}"
                    ),
                    {"g": guest_id, "x": expires_at},
                )
            )

    def revoke(self, guest_id: str) -> dict | None:
        with self._engine.begin() as conn:
            row = _row(
                conn.execute(
                    sa.text(
                        "UPDATE artifact_guests AS g SET revoked_at = COALESCE(g.revoked_at, now()), "
                        f"generation = g.generation + 1 WHERE g.id = :g RETURNING {_GUEST_COLUMNS}"
                    ),
                    {"g": guest_id},
                )
            )
            if row is not None:
                self._close_challenges(conn, guest_id)
            return row

    def create_challenge(
        self,
        *,
        artifact_id: str,
        email: str,
        challenge_id: str,
        link_verifier: str,
        code_verifier: str,
        ttl_seconds: int,
    ) -> dict | None:
        with self._engine.begin() as conn:
            guest = _row(
                conn.execute(
                    sa.text(
                        f"SELECT {_GUEST_COLUMNS} FROM artifact_guests g WHERE g.artifact_id = :a "
                        "AND g.email_canonical = :e AND g.revoked_at IS NULL AND g.expires_at > now() FOR UPDATE"
                    ),
                    {"a": artifact_id, "e": email},
                )
            )
            if guest is None:
                return None
            carried = conn.execute(
                sa.text(
                    "SELECT COALESCE(MAX(attempts), 0) FROM artifact_guest_challenges "
                    "WHERE guest_id = :g AND created_at > now() - make_interval(secs => :ttl)"
                ),
                {"g": guest["id"], "ttl": ttl_seconds},
            ).scalar_one()
            self._close_challenges(conn, str(guest["id"]))
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_guest_challenges "
                    "(id, guest_id, link_verifier, code_verifier, attempts, expires_at, generation, epoch) "
                    "VALUES (:id, :g, :lv, :cv, :att, now() + make_interval(secs => :ttl), :gen, :ep)"
                ),
                {
                    "id": challenge_id,
                    "g": guest["id"],
                    "lv": link_verifier,
                    "cv": code_verifier,
                    "att": int(carried),
                    "ttl": ttl_seconds,
                    "gen": int(guest["generation"]),
                    "ep": self._epoch(conn),
                },
            )
            return guest

    def link_challenge(self, *, artifact_id: str, challenge_id: str, max_attempts: int) -> dict | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        f"SELECT {_CHALLENGE_COLUMNS}, g.email_canonical FROM artifact_guest_challenges c "
                        "JOIN artifact_guests g ON g.id = c.guest_id "
                        f"WHERE c.id = :c AND g.artifact_id = :a AND {_LIVE_CHALLENGE} "
                        "AND g.revoked_at IS NULL AND g.expires_at > now() AND c.generation = g.generation "
                        "AND c.epoch = (SELECT epoch FROM artifact_guest_epoch WHERE id = 1)"
                    ),
                    {"c": challenge_id, "a": artifact_id, "max_attempts": max_attempts},
                )
            )

    def spend_code(
        self, *, artifact_id: str, email: str, check: Callable[[str, str], bool], max_attempts: int
    ) -> dict | None:
        with self._engine.begin() as conn:
            guest = _row(
                conn.execute(
                    sa.text(
                        f"SELECT {_GUEST_COLUMNS} FROM artifact_guests g "
                        "WHERE g.artifact_id = :a AND g.email_canonical = :e FOR UPDATE"
                    ),
                    {"a": artifact_id, "e": email},
                )
            )
            if guest is None:
                return None
            challenge = _row(
                conn.execute(
                    sa.text(
                        f"SELECT {_CHALLENGE_COLUMNS} FROM artifact_guest_challenges c "
                        "WHERE c.guest_id = :g AND c.consumed_at IS NULL "
                        "ORDER BY c.created_at DESC, c.id DESC LIMIT 1 FOR UPDATE"
                    ),
                    {"g": guest["id"]},
                )
            )
            return self._settle(conn, guest, challenge, "code_verifier", check, max_attempts)

    def spend_link(
        self, *, artifact_id: str, challenge_id: str, check: Callable[[str, str], bool], max_attempts: int
    ) -> dict | None:
        with self._engine.begin() as conn:
            guest_id = conn.execute(
                sa.text(
                    "SELECT c.guest_id FROM artifact_guest_challenges c JOIN artifact_guests g ON g.id = c.guest_id "
                    "WHERE c.id = :c AND g.artifact_id = :a"
                ),
                {"c": challenge_id, "a": artifact_id},
            ).scalar()
            if guest_id is None:
                return None
            guest = _row(
                conn.execute(
                    sa.text(f"SELECT {_GUEST_COLUMNS} FROM artifact_guests g WHERE g.id = :g FOR UPDATE"),
                    {"g": guest_id},
                )
            )
            challenge = _row(
                conn.execute(
                    sa.text(
                        f"SELECT {_CHALLENGE_COLUMNS} FROM artifact_guest_challenges c "
                        "WHERE c.id = :c AND c.guest_id = :g AND c.consumed_at IS NULL FOR UPDATE"
                    ),
                    {"c": challenge_id, "g": guest_id},
                )
            )
            return self._settle(conn, guest, challenge, "link_verifier", check, max_attempts)

    def resolve_session(self, guest_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        f"SELECT {_GUEST_COLUMNS}, a.share_id, a.status AS artifact_status, "
                        "COALESCE(a.data_mode, 'none') AS data_mode, "
                        "(SELECT epoch FROM artifact_guest_epoch WHERE id = 1) AS epoch "
                        "FROM artifact_guests g JOIN artifacts a ON a.id = g.artifact_id WHERE g.id = :g"
                    ),
                    {"g": guest_id},
                )
            )

    def _settle(
        self,
        conn: Connection,
        guest: dict | None,
        challenge: dict | None,
        verifier_column: str,
        check: Callable[[str, str], bool],
        max_attempts: int,
    ) -> dict | None:
        if guest is None or challenge is None:
            return None
        counted = conn.execute(
            sa.text(
                "UPDATE artifact_guest_challenges c SET attempts = c.attempts + 1 "
                f"WHERE c.id = :c AND {_LIVE_CHALLENGE} RETURNING c.attempts"
            ),
            {"c": challenge["id"], "max_attempts": max_attempts},
        ).first()
        if counted is None:
            return None
        epoch = self._epoch(conn)
        if int(challenge["generation"]) != int(guest["generation"]) or int(challenge["epoch"]) != epoch:
            self._consume(conn, str(challenge["id"]))
            return None
        if not check(str(challenge["id"]), str(challenge[verifier_column])):
            return None
        self._consume(conn, str(challenge["id"]))
        if not guest["live"]:
            return None
        signed_in = _row(
            conn.execute(
                sa.text(
                    f"UPDATE artifact_guests AS g SET last_sign_in_at = now() WHERE g.id = :g RETURNING {_GUEST_COLUMNS}"
                ),
                {"g": guest["id"]},
            )
        )
        if signed_in is None:
            return None
        return {**signed_in, "epoch": epoch}

    @staticmethod
    def _consume(conn: Connection, challenge_id: str) -> None:
        conn.execute(
            sa.text("UPDATE artifact_guest_challenges SET consumed_at = now() WHERE id = :c AND consumed_at IS NULL"),
            {"c": challenge_id},
        )

    @staticmethod
    def _close_challenges(conn: Connection, guest_id: str) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifact_guest_challenges SET consumed_at = now() WHERE guest_id = :g AND consumed_at IS NULL"
            ),
            {"g": guest_id},
        )

    @staticmethod
    def _epoch(conn: Connection) -> int:
        value = conn.execute(sa.text("SELECT epoch FROM artifact_guest_epoch WHERE id = 1")).scalar()
        return int(value or 0)
