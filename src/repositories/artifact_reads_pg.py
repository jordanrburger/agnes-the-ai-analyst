"""Artifact readership — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no DuckDB sibling; registered ``PG``-only in
:data:`src.repositories._REGISTRY`; resolving it on a DuckDB-backed instance
raises :class:`src.repositories.RequiresPostgresBackend` (a typed ``501`` at
the API). Schema: migration ``0154_artifacts_live_data``, model
``src.models.artifacts.ArtifactRead``. Spec:
``docs/superpowers/specs/2026-09-22-artifacts-wave2-design.md`` §3.

- **One row per reader per artifact per window** (15 minutes by default).
  :meth:`record` does it in ONE transaction with three guards: a
  per-(artifact, reader) advisory lock serializes the check-and-insert
  (so reads straddling a window-slot boundary cannot both pass). The sliding
  window is an ``INSERT … SELECT … WHERE NOT EXISTS``; that alone still
  races under READ COMMITTED (two concurrent serves both see no row), so
  every row also carries ``window_bucket`` — ``read_at`` floored to a fixed
  window slot — under the unique index ``ux_artifact_reads_window``, and
  ``ON CONFLICT DO NOTHING`` turns the loser of such a race into the
  ordinary "already counted". Migration ``0155_artifacts_snapshot_attempts``.
- **An anonymous reader is a count, never a person.** A public-link visitor
  with no Agnes identity is stored with both id columns NULL and
  ``anonymous = true``; every such read inside a window collapses into one
  row, so the table never becomes a visitor log by another name.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.artifacts.ids import prefixed


class ArtifactReadsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def record(
        self,
        *,
        artifact_id: str,
        version_number: int,
        user_id: str | None = None,
        anonymous: bool = False,
        source: str = "page",
        window_s: int = 900,
        named: bool = True,
        guest_id: str | None = None,
    ) -> bool:
        """Record one read; ``False`` when this reader is already counted.

        A duplicate is an ordinary answer, not an error: this runs on the
        document-serving path, where "already counted in this window" must
        cost one statement and change nothing, never raise something the
        serve path has to catch.

        Reader identity for the window check is ``(user_id, anonymous)``
        matched with ``IS NOT DISTINCT FROM`` so a NULL matches
        a NULL — which is exactly what collapses every anonymous read in the
        window onto the one anonymous row.
        """
        read_id = prefixed("ard")
        reader_key = f"g:{guest_id}" if guest_id else f"u:{user_id}" if user_id else "anon"
        with self._engine.begin() as conn:
            # Serialize this reader's reads of this artifact. The unique
            # ``window_bucket`` index only catches two concurrent inserts that
            # floor into the SAME slot; two reads straddling a slot boundary
            # (10:14:59.999 / 10:15:00.001) land in different slots and both
            # pass a NOT EXISTS that cannot see the other's uncommitted row.
            # Under this transaction-scoped lock the second waits, and its
            # INSERT — a new statement, so a new READ COMMITTED snapshot —
            # sees the first one's committed row. The index stays as the
            # second guard.
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(CAST(:pid AS TEXT) || ':' || CAST(:rk AS TEXT)))"),
                {"pid": artifact_id, "rk": reader_key},
            )
            inserted = conn.execute(
                sa.text(
                    """
                    INSERT INTO artifact_reads
                      (id, artifact_id, version_number, user_id, anonymous, source, read_at,
                       window_bucket, named, guest_id)
                    SELECT CAST(:id AS TEXT), CAST(:pid AS TEXT), CAST(:ver AS INTEGER),
                           CAST(:uid AS TEXT), CAST(:anon AS BOOLEAN),
                           CAST(:src AS TEXT), current_timestamp,
                           to_timestamp(
                             floor(extract(epoch FROM current_timestamp) / CAST(:win AS DOUBLE PRECISION))
                             * CAST(:win AS DOUBLE PRECISION)
                           ),
                           CAST(:named AS BOOLEAN), CAST(:gid AS TEXT)
                     WHERE NOT EXISTS (
                        SELECT 1 FROM artifact_reads
                         WHERE artifact_id = CAST(:pid AS TEXT)
                           AND user_id IS NOT DISTINCT FROM CAST(:uid AS TEXT)
                           AND guest_id IS NOT DISTINCT FROM CAST(:gid AS TEXT)
                           AND anonymous = CAST(:anon AS BOOLEAN)
                           AND read_at > current_timestamp - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                     )
                    ON CONFLICT DO NOTHING
                    """
                ),
                {
                    "id": read_id,
                    "pid": artifact_id,
                    "ver": version_number,
                    "uid": user_id,
                    "anon": anonymous,
                    "src": source,
                    "win": window_s,
                    "named": named,
                    "gid": guest_id,
                },
            ).rowcount
        return bool(inserted)

    def list(self, artifact_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        """Recent reads, newest first — what the Readers panel lists."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_reads WHERE artifact_id = :pid AND named "
                        "ORDER BY read_at DESC, id DESC LIMIT :lim"
                    ),
                    {"pid": artifact_id, "lim": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def summary(self, artifact_id: str, *, every_read: bool = True) -> dict[str, Any]:
        """``{readers, anonymous, last_read_at, by_version}`` for one artifact.

        ``readers`` counts DISTINCT signed-in readers,
        not rows: "12 people read this" is the question the panel answers,
        and a reader who came back next week must not count twice.
        ``anonymous`` is a separate row count, because those reads have no
        identity to deduplicate across windows and mixing them into
        ``readers`` would quietly inflate it.
        """
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """
                        SELECT
                          COUNT(DISTINCT COALESCE('u:' || user_id, 'g:' || guest_id)) FILTER (WHERE NOT anonymous)
                            AS readers,
                          COUNT(*) FILTER (WHERE anonymous) AS anonymous,
                          COUNT(*) AS total,
                          MAX(read_at) AS last_read_at
                        FROM artifact_reads WHERE artifact_id = :pid AND (:every OR named)
                        """
                    ),
                    {"pid": artifact_id, "every": bool(every_read)},
                )
                .mappings()
                .one()
            )
            per_version = (
                conn.execute(
                    sa.text(
                        "SELECT version_number, COUNT(*) AS reads FROM artifact_reads "
                        "WHERE artifact_id = :pid AND (:every OR named) GROUP BY version_number ORDER BY version_number"
                    ),
                    {"pid": artifact_id, "every": bool(every_read)},
                )
                .mappings()
                .all()
            )
        readers = int(row["readers"] or 0)
        return {
            "readers": readers,
            # The CLI's name for the same number (`agnes artifact reads`).
            "unique_readers": readers,
            "anonymous": int(row["anonymous"] or 0),
            # Every recorded open, anonymous ones included — one per reader
            # per window, so "opens" rather than raw page hits.
            "total": int(row["total"] or 0),
            "last_read_at": row["last_read_at"],
            "by_version": {int(r["version_number"]): int(r["reads"]) for r in per_version},
        }

    def readers(self, artifact_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        """One row per reader, most recent first — the Access analytics table.

        ``opens`` counts that reader's recorded windows; ``version_number``
        is the version of their LATEST open. Every anonymous read shares one
        identity (``user_id`` NULL), so they fold into a single "Anonymous" row
        rather than into as many rows as there were windows.
        """
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT user_id, guest_id, anonymous,
                               COUNT(*) AS opens,
                               MAX(read_at) AS last_read_at,
                               (ARRAY_AGG(version_number ORDER BY read_at DESC, id DESC))[1] AS version_number
                          FROM artifact_reads
                         WHERE artifact_id = :pid AND named
                         GROUP BY user_id, guest_id, anonymous
                         ORDER BY MAX(read_at) DESC
                         LIMIT :lim
                        """
                    ),
                    {"pid": artifact_id, "lim": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return [
            {
                "user_id": r["user_id"],
                "guest_id": r["guest_id"],
                "anonymous": bool(r["anonymous"]),
                "opens": int(r["opens"]),
                "last_read_at": r["last_read_at"],
                "version_number": int(r["version_number"]),
            }
            for r in rows
        ]

    def capability_evidence(
        self,
        *,
        since: Any,
        limit: int,
        owner_user_id: str | None = None,
        agent_id: str | None = None,
        receiver_id: str | None = None,
    ) -> list[dict[str, Any]]:
        from src.repositories.capability_evidence_pg import live_person_sql

        clauses = [
            "a.trashed_at IS NULL",
            "r.user_id IS NOT NULL",
            "r.named IS TRUE",
            "r.anonymous IS NOT TRUE",
            "r.read_at >= :since",
            "r.user_id <> a.owner_user_id",
            live_person_sql("r.user_id"),
        ]
        params: dict[str, Any] = {"since": since, "limit": max(1, int(limit))}
        if owner_user_id is not None:
            clauses.append("a.owner_user_id = :owner")
            params["owner"] = owner_user_id
        if agent_id is not None:
            clauses.append("a.created_by_agent_id = :agent")
            params["agent"] = agent_id
        if receiver_id is not None:
            clauses.append("r.user_id = :receiver")
            params["receiver"] = receiver_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT r.artifact_id AS ref, a.owner_user_id, a.created_by_agent_id, "
                        "r.user_id AS receiver_user_id, min(r.read_at) AS occurred_at "
                        "FROM artifact_reads r JOIN artifacts a ON a.id = r.artifact_id "
                        f"WHERE {' AND '.join(clauses)} "
                        "GROUP BY r.artifact_id, a.owner_user_id, a.created_by_agent_id, r.user_id "
                        "ORDER BY occurred_at DESC, r.artifact_id LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
