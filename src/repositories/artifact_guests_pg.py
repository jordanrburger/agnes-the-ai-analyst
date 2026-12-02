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


class StaleGuestEpoch(Exception):
    pass


class ArtifactRefusesGuests(Exception):
    pass


class GuestInviteLimitReached(Exception):
    pass


PRUNE_BATCH = 500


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
                        "INSERT INTO artifact_guest_epoch (id, epoch, observed_on) VALUES (1, 1, false) "
                        "ON CONFLICT (id) DO UPDATE SET epoch = artifact_guest_epoch.epoch + 1, observed_on = false "
                        "RETURNING epoch"
                    )
                ).scalar_one()
            )

    def observe(self, enabled: bool) -> tuple[int, bool]:
        with self._engine.begin() as conn:
            changed = conn.execute(
                sa.text(
                    "UPDATE artifact_guest_epoch SET epoch = CASE WHEN :on THEN epoch ELSE epoch + 1 END, "
                    "observed_on = :on WHERE id = 1 AND observed_on <> :on RETURNING epoch"
                ),
                {"on": bool(enabled)},
            ).scalar()
            return (int(changed), True) if changed is not None else (self._epoch(conn), False)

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
        daily_limits: tuple[int, int, int] | None = None,
    ) -> dict | None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"artifact-guest-inviter:{invited_by}"}
            )
            if not self._artifact_accepts_guests(conn, artifact_id):
                return None
            if daily_limits is not None:
                self._within_daily_limits(conn, artifact_id, email, invited_by, daily_limits)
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
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_guest_invites (artifact_id, invited_by, email_canonical) "
                        "VALUES (:a, :by, :e)"
                    ),
                    {"a": artifact_id, "by": invited_by, "e": email},
                )
                conn.execute(
                    sa.text(
                        "DELETE FROM artifact_guest_invites WHERE id IN (SELECT id FROM artifact_guest_invites "
                        "WHERE created_at < now() - interval '2 days' ORDER BY created_at LIMIT :batch "
                        "FOR UPDATE SKIP LOCKED)"
                    ),
                    {"batch": PRUNE_BATCH},
                )
            return row

    @staticmethod
    def _within_daily_limits(
        conn: Connection, artifact_id: str, email: str, invited_by: str, limits: tuple[int, int, int]
    ) -> None:
        per_inviter, per_artifact, per_recipient = limits
        counts = (
            conn.execute(
                sa.text(
                    "SELECT count(*) FILTER (WHERE invited_by = :by) AS inviter, "
                    "count(*) FILTER (WHERE artifact_id = :a) AS artifact, "
                    "count(*) FILTER (WHERE artifact_id = :a AND email_canonical = :e) AS recipient "
                    "FROM artifact_guest_invites "
                    "WHERE created_at > now() - interval '1 day' AND (invited_by = :by OR artifact_id = :a)"
                ),
                {"a": artifact_id, "by": invited_by, "e": email},
            )
            .mappings()
            .one()
        )
        if (
            int(counts["inviter"]) >= per_inviter
            or int(counts["artifact"]) >= per_artifact
            or int(counts["recipient"]) >= per_recipient
        ):
            raise GuestInviteLimitReached()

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
            artifact_id = conn.execute(
                sa.text("SELECT artifact_id FROM artifact_guests WHERE id = :g"), {"g": guest_id}
            ).scalar()
            if artifact_id is None:
                return None
            if not self._artifact_accepts_guests(conn, str(artifact_id)):
                raise ArtifactRefusesGuests()
            current = _row(
                conn.execute(
                    sa.text(
                        "SELECT (g.expires_at > now() AND :x > g.expires_at) AS keeps FROM artifact_guests g "
                        "WHERE g.id = :g AND g.revoked_at IS NULL FOR UPDATE"
                    ),
                    {"g": guest_id, "x": expires_at},
                )
            )
            if current is None:
                return None
            keeps = bool(current["keeps"])
            row = _row(
                conn.execute(
                    sa.text(
                        "UPDATE artifact_guests AS g SET expires_at = :x, "
                        "generation = CASE WHEN :keeps THEN g.generation ELSE g.generation + 1 END "
                        f"WHERE g.id = :g RETURNING {_GUEST_COLUMNS}"
                    ),
                    {"g": guest_id, "x": expires_at, "keeps": keeps},
                )
            )
            if not keeps:
                self._close_challenges(conn, guest_id)
            return row

    def update(
        self,
        guest_id: str,
        *,
        level: str | None,
        expires_at: datetime | None,
        extend_days: int | None = None,
        max_days: int = 365,
    ) -> dict | None:
        with self._engine.begin() as conn:
            artifact_id = conn.execute(
                sa.text("SELECT artifact_id FROM artifact_guests WHERE id = :g"), {"g": guest_id}
            ).scalar()
            if artifact_id is None:
                return None
            changes_end = expires_at is not None or extend_days is not None
            if changes_end and not self._artifact_accepts_guests(conn, str(artifact_id)):
                raise ArtifactRefusesGuests()
            current = _row(
                conn.execute(
                    sa.text(
                        "SELECT g.level, g.expires_at > now() AS live, CASE WHEN CAST(:ed AS integer) IS NULL "
                        "THEN CAST(:x AS timestamptz) ELSE LEAST(GREATEST(g.expires_at, now()) "
                        "+ make_interval(days => CAST(:ed AS integer)), "
                        "now() + make_interval(days => CAST(:cap AS integer))) END AS new_end, "
                        "g.expires_at AS old_end "
                        "FROM artifact_guests g WHERE g.id = :g AND g.revoked_at IS NULL FOR UPDATE"
                    ),
                    {"g": guest_id, "x": expires_at, "ed": extend_days, "cap": max_days},
                )
            )
            if current is None:
                return None
            new_end = current["new_end"]
            if extend_days is not None and new_end is not None and new_end < current["old_end"]:
                new_end = current["old_end"]
            role_changes = level is not None and level != current["level"]
            if extend_days is not None:
                ends_sessions = role_changes or not current["live"]
            else:
                later = bool(current["live"]) and new_end is not None and new_end > current["old_end"]
                ends_sessions = role_changes or (new_end is not None and not later)
            expires_at = new_end
            row = _row(
                conn.execute(
                    sa.text(
                        "UPDATE artifact_guests AS g SET level = COALESCE(CAST(:l AS varchar), g.level), "
                        "expires_at = COALESCE(CAST(:x AS timestamptz), g.expires_at), "
                        "generation = CASE WHEN :bump THEN g.generation + 1 ELSE g.generation END "
                        f"WHERE g.id = :g RETURNING {_GUEST_COLUMNS}"
                    ),
                    {"g": guest_id, "l": level, "x": expires_at, "bump": ends_sessions},
                )
            )
            if ends_sessions:
                self._close_challenges(conn, guest_id)
            return row

    def end_session(self, guest_id: str, generation: int) -> None:
        with self._engine.begin() as conn:
            row = _row(
                conn.execute(
                    sa.text(
                        "UPDATE artifact_guests AS g SET generation = g.generation + 1 "
                        "WHERE g.id = :g AND g.generation = :gen RETURNING g.id"
                    ),
                    {"g": guest_id, "gen": int(generation)},
                )
            )
            if row is not None:
                self._close_challenges(conn, guest_id)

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
                from src.repositories.artifact_reader_drafts_pg import ArtifactReaderDraftsPgRepository

                ArtifactReaderDraftsPgRepository.delete_reader_in(conn, "g", guest_id)
                from src.repositories.artifact_response_receipts_pg import ArtifactResponseReceiptsPgRepository

                ArtifactResponseReceiptsPgRepository.delete_reader_in(conn, "g", guest_id)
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
        admission_epoch: int,
        max_per_hour: int,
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
            recent = conn.execute(
                sa.text(
                    "SELECT count(*) FROM artifact_guest_challenges "
                    "WHERE guest_id = :g AND created_at > now() - interval '1 hour'"
                ),
                {"g": guest["id"]},
            ).scalar_one()
            if int(recent) >= max_per_hour:
                return None
            self._close_challenges(conn, str(guest["id"]))
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO artifact_guest_challenges "
                    "(id, guest_id, link_verifier, code_verifier, attempts, expires_at, generation, epoch) "
                    "SELECT :id, :g, :lv, :cv, 0, now() + make_interval(secs => :ttl), :gen, e.epoch "
                    "FROM artifact_guest_epoch e WHERE e.id = 1 AND e.epoch = :ep AND e.observed_on "
                    "RETURNING id"
                ),
                {
                    "id": challenge_id,
                    "g": guest["id"],
                    "lv": link_verifier,
                    "cv": code_verifier,
                    "ttl": ttl_seconds,
                    "gen": int(guest["generation"]),
                    "ep": int(admission_epoch),
                },
            ).first()
            if inserted is None:
                raise StaleGuestEpoch()
            return guest

    def challenge_live(self, challenge_id: str, max_attempts: int) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM artifact_guest_challenges c JOIN artifact_guests g ON g.id = c.guest_id "
                    "JOIN artifact_guest_epoch e ON e.id = 1 "
                    "WHERE c.id = :c AND c.consumed_at IS NULL AND c.expires_at > now() AND c.attempts < :max_attempts "
                    "AND g.revoked_at IS NULL AND g.expires_at > now() AND c.generation = g.generation "
                    "AND c.epoch = e.epoch AND e.observed_on"
                ),
                {"c": challenge_id, "max_attempts": max_attempts},
            ).first()
        return row is not None

    def link_challenge(self, *, artifact_id: str, challenge_id: str, max_attempts: int) -> dict | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        f"SELECT {_CHALLENGE_COLUMNS}, g.email_canonical FROM artifact_guest_challenges c "
                        "JOIN artifact_guests g ON g.id = c.guest_id "
                        f"WHERE c.id = :c AND g.artifact_id = :a AND {_LIVE_CHALLENGE} "
                        "AND g.revoked_at IS NULL AND g.expires_at > now() AND c.generation = g.generation "
                        "AND c.epoch = (SELECT epoch FROM artifact_guest_epoch WHERE id = 1 AND observed_on)"
                    ),
                    {"c": challenge_id, "a": artifact_id, "max_attempts": max_attempts},
                )
            )

    def spend_code(
        self,
        *,
        artifact_id: str,
        email: str,
        check: Callable[[str, str], bool],
        max_attempts: int,
        admission_epoch: int,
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
            return self._settle(conn, guest, challenge, "code_verifier", check, max_attempts, admission_epoch)

    def spend_link(
        self,
        *,
        artifact_id: str,
        challenge_id: str,
        check: Callable[[str, str], bool],
        max_attempts: int,
        admission_epoch: int,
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
            return self._settle(conn, guest, challenge, "link_verifier", check, max_attempts, admission_epoch)

    def resolve_session(self, guest_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        f"SELECT {_GUEST_COLUMNS}, a.share_id, a.status AS artifact_status, "
                        "COALESCE(a.data_mode, 'none') AS data_mode, "
                        "(SELECT epoch FROM artifact_guest_epoch WHERE id = 1) AS epoch, "
                        "(SELECT observed_on FROM artifact_guest_epoch WHERE id = 1) AS observed_on "
                        "FROM artifact_guests g JOIN artifacts a ON a.id = g.artifact_id WHERE g.id = :g"
                    ),
                    {"g": guest_id},
                )
            )

    @staticmethod
    def lock_live(conn: Connection, *, guest_id: str, artifact_id: str, generation: int, epoch: int) -> str | None:
        eligible = conn.execute(
            sa.text(
                "SELECT 1 FROM artifacts WHERE id = :a AND status <> 'trashed' "
                "AND COALESCE(data_mode, 'none') = 'none' FOR SHARE"
            ),
            {"a": artifact_id},
        ).first()
        if eligible is None:
            return None
        level = conn.execute(
            sa.text(
                "SELECT g.level FROM artifact_guests g "
                "WHERE g.id = :g AND g.artifact_id = :a AND g.revoked_at IS NULL AND g.expires_at > now() "
                "AND g.generation = :gen FOR SHARE"
            ),
            {"g": guest_id, "a": artifact_id, "gen": int(generation)},
        ).scalar()
        if level is None:
            return None
        current = conn.execute(
            sa.text("SELECT 1 FROM artifact_guest_epoch WHERE id = 1 AND epoch = :ep AND observed_on FOR SHARE"),
            {"ep": int(epoch)},
        ).first()
        return str(level) if current is not None else None

    def display_names(self, guest_ids: list[str]) -> dict[str, str]:
        if not guest_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT id, display_name FROM artifact_guests WHERE id = ANY(:ids)"), {"ids": list(guest_ids)}
            ).all()
        return {str(row[0]): str(row[1]) for row in rows}

    def _settle(
        self,
        conn: Connection,
        guest: dict | None,
        challenge: dict | None,
        verifier_column: str,
        check: Callable[[str, str], bool],
        max_attempts: int,
        admission_epoch: int,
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
        epoch, observed = self._epoch_state(conn)
        if (
            not observed
            or epoch != int(admission_epoch)
            or int(challenge["epoch"]) != epoch
            or int(challenge["generation"]) != int(guest["generation"])
        ):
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
    def _artifact_accepts_guests(conn: Connection, artifact_id: str) -> bool:
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"artifact-reach:{artifact_id}"})
        eligible = conn.execute(
            sa.text(
                "SELECT 1 FROM artifacts WHERE id = :a AND status <> 'trashed' "
                "AND COALESCE(data_mode, 'none') = 'none' FOR SHARE"
            ),
            {"a": artifact_id},
        ).first()
        return eligible is not None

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
    def _epoch_state(conn: Connection) -> tuple[int, bool]:
        row = conn.execute(sa.text("SELECT epoch, observed_on FROM artifact_guest_epoch WHERE id = 1")).first()
        return (int(row[0]), bool(row[1])) if row is not None else (0, False)

    @staticmethod
    def _epoch(conn: Connection) -> int:
        value = conn.execute(sa.text("SELECT epoch FROM artifact_guest_epoch WHERE id = 1")).scalar()
        return int(value or 0)
