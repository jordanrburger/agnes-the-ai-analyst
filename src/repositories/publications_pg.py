"""Publications metadata — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no DuckDB sibling; registered ``PG``-only in
:data:`src.repositories._REGISTRY`; resolving it on a DuckDB-backed instance
raises :class:`src.repositories.RequiresPostgresBackend` (a typed ``501`` at
the API). Schema: migration ``0122_publications``, models
``src/models/publications.py``. Spec:
``docs/superpowers/specs/2026-09-15-publications-design.md`` §5.

**Transaction ownership.** Publishing a version is a two-phase dance across
the database and the object store (reserve a number and a row, upload the
blob, finalize), and promoting or deleting a version has to move the head in
the same breath. So the methods that take a ``conn`` run inside a
transaction the CALLER opened — the service does
``with repo.engine.begin() as conn:`` and passes it down — while the
self-contained reads and settings writes open their own. :attr:`engine` is
public for exactly that reason.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_PUB_COLS = (
    "id, share_id, owner_user_id, created_by_agent_id, created_by_context, title, visibility, instance_audience, "
    "password_hash, password_epoch, status, trashed_at, head_mode, head_version, next_version, accept_versions_mode, "
    "comments_mode, reader_menu, design_system_ref, data_mode, data_identity_user_id, refresh_min_interval_s, "
    "remote_allowed, readership_enabled, share_generation, public_snapshot_allowed, created_at, updated_at"
)

#: Wave 2 live-data/readership settings. Kept SEPARATE from
#: ``_SETTINGS_WHITELIST`` rather than folded into it: these are written by a
#: different route with a different authority check (and switching to
#: ``shared`` has an audience precondition), so letting the generic settings
#: patch reach them would route around that check.
_DATA_SETTINGS_WHITELIST = frozenset(
    {
        "data_mode",
        "data_identity_user_id",
        "refresh_min_interval_s",
        "remote_allowed",
        "readership_enabled",
        "public_snapshot_allowed",
    }
)

#: Everything a settings write is allowed to touch. ``next_version`` is
#: deliberately absent: it is the version allocator, and letting a settings
#: call rewind it would hand out a number that already has a blob.
_SETTINGS_WHITELIST = frozenset(
    {
        "title",
        "status",
        "head_mode",
        "head_version",
        "accept_versions_mode",
        "comments_mode",
        "reader_menu",
        "visibility",
        "instance_audience",
        "design_system_ref",
        "password_hash",
        "trashed_at",
        "owner_user_id",
        # Wave 2 Task 5: readership is toggled through the generic settings
        # PATCH (spec §3), unlike the other wave-2 columns in
        # ``_DATA_SETTINGS_WHITELIST`` above — it carries no extra
        # authority precondition (no audience check like `data_mode="shared"`
        # does), so there is no separate-route reason to keep it out of here.
        "readership_enabled",
    }
)

#: The publication columns, qualified for the list query's joins (``users``
#: also has ``id``/``created_at``, so the bare list would be ambiguous there).
_PUB_COLS_P = ", ".join(f"p.{c.strip()}" for c in _PUB_COLS.split(","))

#: Sort keys of :meth:`PublicationsPgRepository.list_view`. ``opens`` sorts on
#: the VISIBLE count, so an artifact whose readership the caller may not see
#: sorts last rather than leaking its rank.
_LIST_SORTS = {
    "updated": "p.updated_at DESC",
    "created": "p.created_at DESC",
    "title": "lower(p.title) ASC",
    "opens": "opens_total DESC NULLS LAST, p.updated_at DESC",
}

#: Who may see an artifact's open counts in the list: readership must be on,
#: and the caller must be the owner, hold ``manage`` through a group, or be an
#: admin — the audience of ``GET /api/artifacts/{id}/reads``.
_OPENS_VISIBLE = (
    "(p.readership_enabled AND (:is_admin OR p.owner_user_id = :uid OR EXISTS ("
    "SELECT 1 FROM publication_grants mg WHERE mg.publication_id = p.id "
    "AND mg.group_id = ANY(:groups) AND mg.level = 'manage')))"
)

#: The caller watches this artifact through any of their channels — the list
#: page's "Watching" filter and each row's Watch toggle.
_I_WATCH = "EXISTS (SELECT 1 FROM artifact_watches aw WHERE aw.publication_id = p.id AND aw.user_id = :uid)"


def _escape_like(value: str) -> str:
    """Make ``value`` a literal inside an ``ILIKE ... ESCAPE '\\'`` pattern."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


#: Ordering for "the strongest level these groups give me".
_LEVEL_RANK = {"contribute": 1, "manage": 2}


def _settings_update(fields: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    """Compile a settings patch into ``(statement, params)``.

    Shared by ``update_settings`` and ``update_settings_in`` so the whitelist
    and the password-epoch coupling below live in exactly one place.

    An unknown key is a ``ValueError``, not a silent drop: the caller is a
    route handler translating user input, and a settings write that quietly
    does nothing is worse than a 400.
    """
    unknown = set(fields) - _SETTINGS_WHITELIST
    if unknown:
        raise ValueError(f"not a settings field: {sorted(unknown)}")
    assignments = [f"{name} = :{name}" for name in fields]
    # Setting AND clearing a password must invalidate every unlock cookie
    # already issued, so the epoch moves on both.
    if "password_hash" in fields:
        assignments.append("password_epoch = password_epoch + 1")
    statement = sa.text(
        f"UPDATE publications SET {', '.join(assignments)}, updated_at = current_timestamp WHERE id = :__id"
    )
    return statement, dict(fields)


#: The head version of ``p`` — where the list reads the summary it shows and
#: searches. ``head_version`` is NULL on an artifact with no live version, and
#: the LEFT JOIN then yields NULLs rather than dropping the row.
_HEAD_VERSION_JOIN = "LEFT JOIN publication_versions hv ON hv.publication_id = p.id AND hv.number = p.head_version"


def _keywords(value: Any) -> list[str]:
    """A ``keywords`` jsonb value as a list (the driver may hand back text)."""
    if isinstance(value, str):
        value = json.loads(value)
    return [str(k) for k in value] if isinstance(value, list) else []


def _json(value: Any) -> str | None:
    return json.dumps(value) if value is not None else None


def _row(mapping: Any) -> dict[str, Any] | None:
    if mapping is None:
        return None
    row = dict(mapping)
    ctx = row.get("created_by_context")
    if isinstance(ctx, str):
        row["created_by_context"] = json.loads(ctx)
    return row


class PublicationsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        """The SQLAlchemy engine, so a caller can own a multi-step transaction."""
        return self._engine

    @contextmanager
    def reach_lock(self, publication_id: str) -> Iterator[None]:
        """Serialize every change to WHO an artifact's data reaches.

        The sharing route (grant rows) and the data-settings / visibility
        writes (backing account, ``data_mode``, public or instance-wide
        reach) each validate the audience rule against the OTHER side's
        stored state. Run concurrently, both can pass against the old state
        and commit a combination neither would accept. Each takes this lock,
        re-reads under it, validates, writes, and releases it only after its
        writes committed — so the second always validates against the first.

        A transaction-scoped advisory lock rather than ``SELECT … FOR
        UPDATE`` on the publication row: the writes it guards commit through
        their own connections (the generic grants repository, the
        share-generation bump), and a row lock held here would make those
        UPDATEs wait on the very request that holds it.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                {"key": f"artifact-reach:{publication_id}"},
            )
            yield

    # -- the publication row ------------------------------------------
    def create(
        self,
        *,
        owner_user_id: str,
        title: str,
        visibility: str,
        instance_audience: str,
        accept_versions_mode: str,
        comments_mode: str,
        reader_menu: bool,
        created_by_agent_id: str | None = None,
        created_by_context: dict[str, Any] | None = None,
        design_system_ref: str | None = None,
    ) -> dict[str, Any]:
        """Create one publication. ``share_id`` starts life equal to ``id``.

        They are separate columns because ``rotate_share_id`` moves one and
        not the other: the id is the stable handle every internal reference
        uses, the share id is the part of the public URL a rotation burns.
        """
        pub_id = secrets.token_urlsafe(18)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO publications
                      (id, share_id, owner_user_id, created_by_agent_id, created_by_context, title,
                       visibility, instance_audience, accept_versions_mode, comments_mode, reader_menu,
                       design_system_ref)
                    VALUES
                      (:id, :id, :owner, :agent, CAST(:ctx AS jsonb), :title, :vis, :aud, :avm, :cm, :rm, :ds)
                    """
                ),
                {
                    "id": pub_id,
                    "owner": owner_user_id,
                    "agent": created_by_agent_id,
                    "ctx": _json(created_by_context),
                    "title": title,
                    "vis": visibility,
                    "aud": instance_audience,
                    "avm": accept_versions_mode,
                    "cm": comments_mode,
                    "rm": reader_menu,
                    "ds": design_system_ref,
                },
            )
        return self.get(pub_id)  # type: ignore[return-value]

    def get(self, publication_id: str) -> dict[str, Any] | None:
        return self._one("id = :v", publication_id)

    def get_in(self, conn: Connection, publication_id: str) -> dict[str, Any] | None:
        """:meth:`get`, in the caller's transaction.

        The live-data refresh needs it: its fencing check ("is this still the
        head version, and is my generation still the newest?") has to read the
        publication inside the same transaction that writes the snapshots, or
        the answer is already stale by the time it is acted on.
        """
        row = (
            conn.execute(sa.text(f"SELECT {_PUB_COLS} FROM publications WHERE id = :v"), {"v": publication_id})
            .mappings()
            .first()
        )
        return _row(row)

    def lock_in(self, conn: Connection, publication_id: str) -> dict[str, Any] | None:
        """:meth:`get_in` with a row lock held until the caller's transaction ends.

        Promotion validates a proposal's queries against the publication's
        ``remote_allowed`` and then moves the head; the lock keeps a concurrent
        settings write from changing the answer between the two.
        """
        row = (
            conn.execute(
                sa.text(f"SELECT {_PUB_COLS} FROM publications WHERE id = :v FOR UPDATE"), {"v": publication_id}
            )
            .mappings()
            .first()
        )
        return _row(row)

    def get_by_share_id(self, share_id: str) -> dict[str, Any] | None:
        return self._one("share_id = :v", share_id)

    def list_for_user(
        self,
        user_id: str,
        *,
        group_ids: list[str],
        status: str | None = None,
        q: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Every artifact this user can read — :meth:`list_view` with ``view="all"``."""
        rows, _total = self.list_view(user_id, group_ids=group_ids, view="all", status=status, q=q, limit=limit)
        return rows

    def list_view(
        self,
        user_id: str,
        *,
        group_ids: list[str],
        view: str = "all",
        is_admin: bool = False,
        q: str | None = None,
        tag: str | None = None,
        keyword: str | None = None,
        status: str | None = None,
        include_trashed: bool = True,
        has_live_data: bool | None = None,
        watching: bool = False,
        sort: str = "updated",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """One page of the artifacts list, fully decorated, in ONE query.

        ``view`` picks the rows:

        - ``mine`` — the user owns it.
        - ``shared`` — the user does not own it but can read it: a
          ``resource_grants`` read grant to one of their groups (or an
          everyone-scoped one), a ``publication_grants`` contribute/manage
          level on one of their groups, or instance-wide visibility
          (``instance`` + ``everyone``). The same four ways
          ``app.artifacts.access.effective_level`` answers "read", so the
          list never shows a row the detail page would 404, nor hides one it
          would open.
        - ``all`` — ``mine`` plus ``shared``.
        - ``instance`` — every artifact, no access filter. The CALLER gates
          this to admins; the repository only runs it.

        Each row carries, beside the publication columns: ``owner_name`` /
        ``owner_email``; ``via_group_ids`` (the caller's groups the row is
        reachable through — ``"everyone"`` for an everyone-scoped grant or
        instance-wide visibility — which is what "Shared with me, by group"
        groups on); ``open_comments`` / ``open_proposals``; ``opens_total`` /
        ``opens_unique`` (NULL unless readership is on for the artifact AND
        the caller may see its readership: owner, manage level, or admin —
        the same audience as ``GET /api/artifacts/{id}/reads``); ``my_tags``
        (the caller's private labels); and ``total_count``, the size of the
        whole filtered set for pagination.

        Wave 3 adds ``head_summary`` / ``head_keywords`` /
        ``head_summary_source`` — the HEAD version's summary (a summary
        belongs to its version; the list shows the one readers get).

        ``q`` matches title, owner name/email, the caller's own tags and the
        head version's summary and keywords, case-insensitively, as a literal
        substring (``%``/``_`` escaped). ``tag`` must already be normalized;
        ``keyword`` (normalized too) keeps rows whose head version carries
        exactly that keyword. ``watching`` keeps only rows the caller watches
        (``artifact_watches``), and every row carries ``i_watch``. Returns
        ``(rows, total)``.
        """
        if view not in ("mine", "shared", "all", "instance"):
            raise ValueError(f"unknown view: {view!r}")
        if sort not in _LIST_SORTS:
            raise ValueError(f"unknown sort: {sort!r}")
        params: dict[str, Any] = {
            "uid": user_id,
            "groups": list(group_ids),
            "is_admin": bool(is_admin),
            "limit": max(1, min(int(limit), 1000)),
            "offset": max(0, int(offset)),
        }
        own = "p.owner_user_id = :uid"
        reachable = (
            "(EXISTS (SELECT 1 FROM resource_grants g WHERE g.resource_type = 'publication' "
            "AND g.resource_id = p.id AND (g.group_id = ANY(:groups) OR g.scope = 'everyone')) "
            "OR EXISTS (SELECT 1 FROM publication_grants pg WHERE pg.publication_id = p.id "
            "AND pg.group_id = ANY(:groups)) "
            "OR (p.visibility = 'instance' AND p.instance_audience = 'everyone'))"
        )
        where = {
            "mine": own,
            "shared": f"(NOT ({own}) AND {reachable})",
            "all": f"({own} OR {reachable})",
            "instance": "TRUE",
        }[view]
        if status:
            where += " AND p.status = :status"
            params["status"] = status
        elif not include_trashed:
            where += " AND p.status <> 'trashed'"
        if has_live_data is not None:
            where += " AND p.data_mode <> 'none'" if has_live_data else " AND p.data_mode = 'none'"
        if tag:
            where += (
                " AND EXISTS (SELECT 1 FROM artifact_user_tags ut WHERE ut.user_id = :uid "
                "AND ut.publication_id = p.id AND ut.tag = :tag)"
            )
            params["tag"] = tag
        if watching:
            where += f" AND {_I_WATCH}"
        if keyword:
            where += " AND COALESCE(hv.keywords, '[]'::jsonb) @> CAST(:keyword AS jsonb)"
            params["keyword"] = json.dumps([keyword])
        if q and q.strip():
            where += (
                " AND (p.title ILIKE :q ESCAPE '\\' OR u.name ILIKE :q ESCAPE '\\' "
                "OR u.email ILIKE :q ESCAPE '\\' OR EXISTS (SELECT 1 FROM artifact_user_tags ut "
                "WHERE ut.user_id = :uid AND ut.publication_id = p.id AND ut.tag ILIKE :q ESCAPE '\\') "
                "OR hv.summary ILIKE :q ESCAPE '\\' OR EXISTS (SELECT 1 FROM "
                "jsonb_array_elements_text(COALESCE(hv.keywords, '[]'::jsonb)) AS kw(k) "
                "WHERE kw.k ILIKE :q ESCAPE '\\'))"
            )
            params["q"] = f"%{_escape_like(q.strip())}%"
        sql = f"""
            SELECT {_PUB_COLS_P},
                   u.name AS owner_name, u.email AS owner_email,
                   ARRAY(
                     SELECT DISTINCT x FROM (
                       SELECT CASE WHEN g.scope = 'everyone' THEN 'everyone' ELSE g.group_id END AS x
                         FROM resource_grants g
                        WHERE g.resource_type = 'publication' AND g.resource_id = p.id
                          AND (g.group_id = ANY(:groups) OR g.scope = 'everyone')
                       UNION
                       SELECT pg.group_id FROM publication_grants pg
                        WHERE pg.publication_id = p.id AND pg.group_id = ANY(:groups)
                       UNION
                       SELECT 'everyone' WHERE p.visibility = 'instance' AND p.instance_audience = 'everyone'
                     ) via ORDER BY x
                   ) AS via_group_ids,
                   (SELECT COUNT(*) FROM publication_comment_threads t
                     WHERE t.publication_id = p.id AND NOT t.resolved) AS open_comments,
                   (SELECT COUNT(*) FROM publication_versions v
                     WHERE v.publication_id = p.id AND v.state = 'proposed') AS open_proposals,
                   CASE WHEN {_OPENS_VISIBLE} THEN rd.opens_total END AS opens_total,
                   CASE WHEN {_OPENS_VISIBLE} THEN rd.opens_unique END AS opens_unique,
                   ARRAY(
                     SELECT ut.tag FROM artifact_user_tags ut
                      WHERE ut.user_id = :uid AND ut.publication_id = p.id ORDER BY ut.tag
                   ) AS my_tags,
                   hv.summary AS head_summary,
                   hv.keywords AS head_keywords,
                   hv.summary_source AS head_summary_source,
                   {_I_WATCH} AS i_watch,
                   COUNT(*) OVER () AS total_count
              FROM publications p
              LEFT JOIN users u ON u.id = p.owner_user_id
              {_HEAD_VERSION_JOIN}
              LEFT JOIN LATERAL (
                SELECT COUNT(*) AS opens_total,
                       COUNT(DISTINCT COALESCE(r.user_id, r.guest_id)) FILTER (WHERE NOT r.anonymous) AS opens_unique
                  FROM artifact_reads r WHERE r.publication_id = p.id
              ) rd ON TRUE
             WHERE {where}
             ORDER BY {_LIST_SORTS[sort]}, p.id
             LIMIT :limit OFFSET :offset
        """
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        out: list[dict[str, Any]] = []
        total = 0
        for r in rows:
            row = _row(r) or {}
            total = int(row.pop("total_count") or 0)
            for key in ("open_comments", "open_proposals"):
                row[key] = int(row[key] or 0)
            for key in ("opens_total", "opens_unique"):
                if row[key] is not None:
                    row[key] = int(row[key])
            row["via_group_ids"] = list(row["via_group_ids"] or [])
            row["my_tags"] = list(row["my_tags"] or [])
            row["head_keywords"] = _keywords(row["head_keywords"])
            out.append(row)
        if not out and params["offset"]:
            # Past the end of the set: the window function had no row to ride
            # on, so ask for the size directly rather than reporting 0.
            with self._engine.connect() as conn:
                total = int(
                    conn.execute(
                        sa.text(
                            "SELECT COUNT(*) FROM publications p LEFT JOIN users u ON u.id = p.owner_user_id "
                            f"{_HEAD_VERSION_JOIN} WHERE {where}"
                        ),
                        {k: v for k, v in params.items() if k not in ("limit", "offset")},
                    ).scalar_one()
                )
        return out, total

    def list_all(self, *, status: str | None = None, limit: int = 200, q: str | None = None) -> list[dict[str, Any]]:
        return self._list("TRUE", {}, status=status, q=q, limit=limit)

    def update_settings(self, publication_id: str, **fields: Any) -> dict[str, Any]:
        """Apply a whitelisted settings patch.

        An unknown key is a ``ValueError``, not a silent drop: the caller is
        a route handler translating user input, and a settings write that
        quietly does nothing is worse than a 400.
        """
        if not fields:
            return self.get(publication_id)  # type: ignore[return-value]
        statement, params = _settings_update(fields)
        with self._engine.begin() as conn:
            conn.execute(statement, {**params, "__id": publication_id})
        return self.get(publication_id)  # type: ignore[return-value]

    def update_settings_in(self, conn: Connection, publication_id: str, **fields: Any) -> None:
        """:meth:`update_settings`, in the caller's transaction.

        Returns nothing, unlike its sibling: the fresh row could only be read
        back on another connection, which cannot see this transaction's
        uncommitted write — a "current" row that is one step stale is worse
        than no row at all. The two share ``_settings_update`` so the
        whitelist and the password-epoch coupling cannot drift apart.
        """
        if not fields:
            return
        statement, params = _settings_update(fields)
        conn.execute(statement, {**params, "__id": publication_id})

    def rotate_share_id(self, publication_id: str) -> str:
        """Burn the public URL and mint a new one. Returns the new share id."""
        share_id = secrets.token_urlsafe(18)
        with self._engine.begin() as conn:
            # The generation moves in the SAME statement: rotation exists to
            # cut off everyone holding the old URL, and a data token minted
            # under it would otherwise keep answering for up to 15 minutes.
            conn.execute(
                sa.text(
                    "UPDATE publications SET share_id = :s, share_generation = share_generation + 1, "
                    "updated_at = current_timestamp WHERE id = :id"
                ),
                {"s": share_id, "id": publication_id},
            )
        return share_id

    def set_data_settings(self, publication_id: str, **fields: Any) -> dict[str, Any]:
        """Apply a whitelisted live-data/readership settings patch.

        An unknown key is a ``ValueError``, not a silent drop — same contract
        as :meth:`update_settings`, and for the same reason: the caller is a
        route handler translating user input, and a settings write that
        quietly does nothing is worse than a 400.

        Every one of these fields changes what the artifact will serve, so
        the write also bumps ``share_generation``: data tokens already in
        readers' browsers were minted against the old settings and must stop
        working the moment the settings move, not 15 minutes later.
        """
        unknown = set(fields) - _DATA_SETTINGS_WHITELIST
        if unknown:
            raise ValueError(f"not a data settings field: {sorted(unknown)}")
        if not fields:
            return self.get(publication_id)  # type: ignore[return-value]
        assignments = ", ".join(f"{name} = :{name}" for name in fields)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    f"UPDATE publications SET {assignments}, share_generation = share_generation + 1, "
                    "updated_at = current_timestamp WHERE id = :__id"
                ),
                {**fields, "__id": publication_id},
            )
        return self.get(publication_id)  # type: ignore[return-value]

    def bump_share_generation(self, conn: Connection, publication_id: str) -> int:
        """Invalidate every data token already minted; returns the new value.

        Called by link rotation, trashing and any sharing change — in the
        caller's transaction, so the generation moves atomically with the act
        that justified it and no window exists where the old token is still
        honoured against the new state.
        """
        return int(
            conn.execute(
                sa.text(
                    "UPDATE publications SET share_generation = share_generation + 1, "
                    "updated_at = current_timestamp WHERE id = :id RETURNING share_generation"
                ),
                {"id": publication_id},
            ).scalar_one()
        )

    def set_version_queries(
        self, conn: Connection, publication_id: str, number: int, *, queries_key: str | None, queries_hash: str | None
    ) -> None:
        """Attach the published ``queries.json`` to one version.

        In the caller's transaction because it is part of finalizing a
        version: the content blob, its queries and the row flipping to
        ``live`` have to commit together, or a reader could reach a version
        whose queries are not yet recorded.
        """
        conn.execute(
            sa.text(
                "UPDATE publication_versions SET queries_key = :key, queries_hash = :hash "
                "WHERE publication_id = :pid AND number = :n"
            ),
            {"key": queries_key, "hash": queries_hash, "pid": publication_id, "n": number},
        )

    def delete(self, publication_id: str) -> list[str]:
        """Delete a publication and return every object key it referenced.

        The keys come back so the caller can enqueue them on the deletion
        outbox in the same transaction — the row is gone either way, and an
        orphaned blob is recoverable where a live row pointing at a deleted
        blob is not.
        """
        with self._engine.begin() as conn:
            return self.delete_in(conn, publication_id)

    def delete_in(self, conn: Connection, publication_id: str) -> list[str]:
        """:meth:`delete`, in the caller's transaction.

        This is the form a purge actually needs: the row delete and the
        matching ``publication_blob_deletions`` rows have to commit together
        (spec §6), so the service opens ONE transaction and calls this plus
        ``enqueue_blob_deletions`` inside it. A crash in between can then
        only orphan a blob — which the reconcile pass finds — never leave a
        live row pointing at content that is already gone.
        """
        keys = self._version_keys(conn, publication_id)
        # The live-data snapshot rows go with the publication (ON DELETE
        # CASCADE); their objects must go through the outbox with the rest.
        keys += [
            k
            for k in conn.execute(
                sa.text("SELECT object_key FROM artifact_data_snapshots WHERE publication_id = :id"),
                {"id": publication_id},
            ).scalars()
            if k
        ]
        conn.execute(sa.text("DELETE FROM publications WHERE id = :id"), {"id": publication_id})
        return keys

    # -- versions ------------------------------------------------------
    def allocate_version_number(self, conn: Connection, publication_id: str) -> int:
        """Hand out the next version number inside the caller's transaction.

        A single guarded ``UPDATE … RETURNING`` is the whole allocator: two
        concurrent publishes serialize on the row, and a number is consumed
        even if the upload that follows never lands. Gaps are normal; reuse
        would be a correctness bug (a stale reader could hit a recycled key).
        """
        n = conn.execute(
            sa.text(
                "UPDATE publications SET next_version = next_version + 1, updated_at = current_timestamp "
                "WHERE id = :id RETURNING next_version - 1"
            ),
            {"id": publication_id},
        ).scalar_one()
        return int(n)

    def reserve_version(
        self,
        conn: Connection,
        publication_id: str,
        number: int,
        *,
        author_user_id: str | None,
        author_agent_id: str | None,
        title: str,
        note: str | None,
        base_version: int | None,
        source_type: str,
        html_key: str,
        source_key: str | None,
        design_system_ref: str | None,
        author_guest_id: str | None = None,
        summary: str | None = None,
        keywords: list[str] | None = None,
    ) -> None:
        """Write the ``reserved`` row that claims the object keys.

        ``summary``/``keywords`` arrive already normalized
        (``src/artifacts/summaries.py``); a summary given here is the
        author's, so it is stamped ``summary_source='author'``.
        """
        conn.execute(
            sa.text(
                """
                INSERT INTO publication_versions
                  (publication_id, number, state, author_user_id, author_guest_id, author_agent_id, title, note,
                   base_version, source_type, html_key, source_key, design_system_ref,
                   summary, keywords, summary_source)
                VALUES
                  (:pid, :n, 'reserved', :author, :guest, :agent, :title, :note, :base, :stype, :hkey, :skey, :ds,
                   :summary, CAST(:keywords AS jsonb), :ssource)
                """
            ),
            {
                "summary": summary,
                "keywords": _json(keywords),
                "ssource": "author" if summary else None,
                "pid": publication_id,
                "n": number,
                "author": author_user_id,
                "guest": author_guest_id,
                "agent": author_agent_id,
                "title": title,
                "note": note,
                "base": base_version,
                "stype": source_type,
                "hkey": html_key,
                "skey": source_key,
                "ds": design_system_ref,
            },
        )

    def finalize_version(
        self,
        conn: Connection,
        publication_id: str,
        number: int,
        *,
        state: str,
        html_bytes: int,
        source_bytes: int,
        html_sha256: str | None,
    ) -> None:
        """Flip a ``reserved`` row to ``live``/``proposed`` once the blob is up."""
        conn.execute(
            sa.text(
                """
                UPDATE publication_versions
                   SET state = :state, html_bytes = :hb, source_bytes = :sb, html_sha256 = :sha,
                       finalized_at = current_timestamp
                 WHERE publication_id = :pid AND number = :n
                """
            ),
            {
                "state": state,
                "hb": html_bytes,
                "sb": source_bytes,
                "sha": html_sha256,
                "pid": publication_id,
                "n": number,
            },
        )

    def set_version_summary(self, publication_id: str, number: int, **fields: Any) -> dict[str, Any] | None:
        """Edit a version's ``summary`` and/or ``keywords`` after publishing.

        Only the keys passed are touched (already normalized by the caller).
        Setting a summary marks it the author's unless the caller says it is
        an unedited model suggestion (``summary_source='llm'``, verified by
        the service); clearing it clears its source too, so a later LLM job
        may fill it again. Returns the updated row, or ``None`` when the
        version does not exist.
        """
        unknown = set(fields) - {"summary", "keywords", "summary_source"}
        if unknown:
            raise ValueError(f"not a summary field: {sorted(unknown)}")
        source = fields.get("summary_source") or "author"
        if source not in ("author", "llm"):
            raise ValueError(f"not a summary source: {source!r}")
        assignments: list[str] = []
        params: dict[str, Any] = {"pid": publication_id, "n": number}
        if "summary" in fields:
            assignments.append("summary = :summary")
            assignments.append("summary_source = :ssource")
            params["summary"] = fields["summary"]
            params["ssource"] = source if fields["summary"] else None
        if "keywords" in fields:
            assignments.append("keywords = CAST(:keywords AS jsonb)")
            params["keywords"] = _json(fields["keywords"])
        if not assignments:
            return self.get_version(publication_id, number)
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"UPDATE publication_versions SET {', '.join(assignments)} "
                        "WHERE publication_id = :pid AND number = :n RETURNING *"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def set_llm_summary(self, publication_id: str, number: int, *, summary: str, keywords: list[str]) -> bool:
        """Store a model-written summary — ONLY while the version has none.

        The ``summary IS NULL`` guard is in the UPDATE itself, so an author
        summary that lands between the job's read and this write always
        wins. Keywords the author already gave are kept; the model's fill an
        empty list only. Returns whether the row was written.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    """
                    UPDATE publication_versions
                       SET summary = :summary, summary_source = 'llm',
                           keywords = CASE WHEN keywords IS NULL OR jsonb_array_length(keywords) = 0
                                           THEN CAST(:keywords AS jsonb) ELSE keywords END
                     WHERE publication_id = :pid AND number = :n AND summary IS NULL
                       AND state IN ('live', 'proposed')
                    """
                ),
                {"pid": publication_id, "n": number, "summary": summary, "keywords": _json(list(keywords))},
            )
        return bool(result.rowcount)

    def get_version(self, publication_id: str, number: int) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM publication_versions WHERE publication_id = :pid AND number = :n"),
                    {"pid": publication_id, "n": number},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_versions(
        self, publication_id: str, *, states: tuple[str, ...] = ("live", "proposed")
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM publication_versions WHERE publication_id = :pid AND state = ANY(:states) "
                        "ORDER BY number DESC"
                    ),
                    {"pid": publication_id, "states": list(states)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def set_version_state(
        self, conn: Connection, publication_id: str, number: int, state: str, *, from_state: str | None = None
    ) -> bool:
        """Set a version's state; with ``from_state``, only if it still has it.

        The conditional form is a compare-and-set: promotion passes
        ``from_state="proposed"`` so a proposal a concurrent request already
        promoted (or withdrew) is reported as changed rather than moved again.
        Returns whether a row was updated.
        """
        sql = "UPDATE publication_versions SET state = :state WHERE publication_id = :pid AND number = :n"
        params: dict[str, Any] = {"state": state, "pid": publication_id, "n": number}
        if from_state is not None:
            sql += " AND state = :from_state"
            params["from_state"] = from_state
        return bool(conn.execute(sa.text(sql), params).rowcount)

    def delete_version(self, conn: Connection, publication_id: str, number: int) -> dict[str, Any]:
        """Delete one version, RETURNING the row so the caller keeps its keys."""
        row = (
            conn.execute(
                sa.text("DELETE FROM publication_versions WHERE publication_id = :pid AND number = :n RETURNING *"),
                {"pid": publication_id, "n": number},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise KeyError(f"{publication_id}@v{number}")
        return dict(row)

    def recompute_head(self, conn: Connection, publication_id: str) -> int | None:
        """Re-seat ``head_version`` after a promote, delete or pin change.

        A pin wins while the version it names is still live; otherwise the
        head falls back to the highest live version, and a publication with
        no live version at all drops back to ``latest`` so the next publish
        is served without a manual un-pin.
        """
        pub = (
            conn.execute(
                sa.text("SELECT head_mode, head_version FROM publications WHERE id = :id FOR UPDATE"),
                {"id": publication_id},
            )
            .mappings()
            .one()
        )
        if pub["head_mode"] == "pinned" and pub["head_version"] is not None:
            live = conn.execute(
                sa.text(
                    "SELECT 1 FROM publication_versions WHERE publication_id = :id AND number = :n AND state = 'live'"
                ),
                {"id": publication_id, "n": pub["head_version"]},
            ).first()
            if live:
                return int(pub["head_version"])
        latest = conn.execute(
            sa.text("SELECT max(number) FROM publication_versions WHERE publication_id = :id AND state = 'live'"),
            {"id": publication_id},
        ).scalar()
        # The mode is decided here rather than in a SQL CASE over ``:h``:
        # with no live version left the bind is NULL, and Postgres cannot
        # infer a type for a parameter that appears only as ``$1 IS NULL``
        # (psycopg AmbiguousParameter). We already hold the locked row, so
        # the same decision is one Python expression.
        head_mode = "latest" if latest is None else pub["head_mode"]
        conn.execute(
            sa.text(
                "UPDATE publications SET head_version = :h, head_mode = :mode, "
                "updated_at = current_timestamp WHERE id = :id"
            ),
            {"h": latest, "mode": head_mode, "id": publication_id},
        )
        return int(latest) if latest is not None else None

    def expired_reserved(self, older_than: datetime) -> list[dict[str, Any]]:
        """``reserved`` rows whose upload never landed — the worker's input."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM publication_versions WHERE state = 'reserved' AND reserved_at < :cutoff "
                        "ORDER BY reserved_at"
                    ),
                    {"cutoff": older_than},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def prune_stale_snapshots(self) -> int:
        """Delete live-data snapshot rows the head version no longer serves.

        A row is only ever served while its ``queries_hash`` matches the head
        version's; once the head publishes a different query set (or none at
        all, which a refresh can never run against), the row is dead weight
        that keeps its object referenced. Dropping it here, in the reconcile
        pass, covers every way the head can move — refresh-time pruning alone
        misses a head that removed its last query.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM artifact_data_snapshots s USING publications p "
                    "LEFT JOIN publication_versions v "
                    "  ON v.publication_id = p.id AND v.number = p.head_version "
                    "WHERE s.publication_id = p.id "
                    "  AND (v.queries_hash IS NULL OR s.queries_hash IS DISTINCT FROM v.queries_hash)"
                )
            )
        return int(result.rowcount or 0)

    def all_referenced_keys(self) -> set[str]:
        """Every object key a live row still points at — the reconcile pass's
        "keep" set, against which an orphan in the bucket is anything else."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    # The keep set has to be GLOBAL, not per-table: anything
                    # the reconcile pass does not see here it treats as an
                    # orphan and deletes. So the wave-2 blobs — each version's
                    # queries.json and each stored live-data snapshot — are
                    # unioned in even though another repository owns the last
                    # table, because leaving them out would have the GC delete
                    # live data.
                    "SELECT html_key AS k FROM publication_versions "
                    "UNION SELECT source_key AS k FROM publication_versions WHERE source_key IS NOT NULL "
                    "UNION SELECT queries_key AS k FROM publication_versions WHERE queries_key IS NOT NULL "
                    "UNION SELECT object_key AS k FROM artifact_data_snapshots"
                )
            ).scalars()
            return {k for k in rows if k}

    def data_generations(self) -> dict[str, int]:
        """``{artifact id: latest committed live-data generation}`` for every
        existing artifact (0 when never refreshed) -- what the reconcile pass
        needs to tell a superseded snapshot object from one a refresh is
        still writing (:func:`src.artifacts.gc.data_key_sweepable`)."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT p.id, COALESCE(MAX(d.generation), 0) FROM publications p "
                    "LEFT JOIN artifact_data_snapshots d ON d.publication_id = p.id GROUP BY p.id"
                )
            ).all()
        return {str(pid): int(gen) for pid, gen in rows}

    def usage(self) -> dict[str, Any]:
        """Per-owner and instance-wide publication/version/byte totals."""
        with self._engine.connect() as conn:
            owners = (
                conn.execute(
                    sa.text(
                        """
                        SELECT p.owner_user_id,
                               COUNT(DISTINCT p.id) AS publications,
                               COUNT(v.number) AS versions,
                               COALESCE(SUM(v.html_bytes + v.source_bytes), 0) AS bytes
                          FROM publications p
                          LEFT JOIN publication_versions v ON v.publication_id = p.id
                         GROUP BY p.owner_user_id
                         ORDER BY p.owner_user_id
                        """
                    )
                )
                .mappings()
                .all()
            )
            totals = (
                conn.execute(
                    sa.text(
                        """
                        SELECT (SELECT COUNT(*) FROM publications) AS publications,
                               (SELECT COUNT(*) FROM publication_versions) AS versions,
                               (SELECT COALESCE(SUM(html_bytes + source_bytes), 0) FROM publication_versions) AS bytes
                        """
                    )
                )
                .mappings()
                .one()
            )
        return {
            "owners": [
                {
                    "owner_user_id": o["owner_user_id"],
                    "publications": int(o["publications"]),
                    "versions": int(o["versions"]),
                    "bytes": int(o["bytes"]),
                }
                for o in owners
            ],
            "instance": {
                "publications": int(totals["publications"]),
                "versions": int(totals["versions"]),
                "bytes": int(totals["bytes"]),
            },
        }

    # -- above-read grants ---------------------------------------------
    def grants_for(self, publication_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM publication_grants WHERE publication_id = :pid ORDER BY group_id"),
                    {"pid": publication_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def set_grant(self, publication_id: str, group_id: str, level: str, *, assigned_by: str | None = None) -> None:
        """Upsert one above-read level.

        This writes ``publication_grants`` only. The matching plain-read
        ``resource_grants`` row that makes the publication visible at all is
        the access layer's job, so that ``/admin/access`` stays the single
        place a read grant is created and revoked.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO publication_grants (publication_id, group_id, level, assigned_by)
                    VALUES (:pid, :gid, :level, :by)
                    ON CONFLICT (publication_id, group_id)
                    DO UPDATE SET level = EXCLUDED.level, assigned_by = EXCLUDED.assigned_by,
                                  assigned_at = current_timestamp
                    """
                ),
                {"pid": publication_id, "gid": group_id, "level": level, "by": assigned_by},
            )

    def remove_grant(self, publication_id: str, group_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM publication_grants WHERE publication_id = :pid AND group_id = :gid"),
                {"pid": publication_id, "gid": group_id},
            )

    def level_for_groups(self, publication_id: str, group_ids: list[str]) -> str | None:
        """The STRONGEST level these groups give, or ``None``.

        Strongest, not first: a user in two groups must get the union of what
        they were granted, and picking an arbitrary row would make the answer
        depend on row order.
        """
        if not group_ids:
            return None
        with self._engine.connect() as conn:
            levels = conn.execute(
                sa.text("SELECT level FROM publication_grants WHERE publication_id = :pid AND group_id = ANY(:groups)"),
                {"pid": publication_id, "groups": list(group_ids)},
            ).scalars()
            best = max((lv for lv in levels), key=lambda lv: _LEVEL_RANK.get(lv, 0), default=None)
        return best

    # -- guest invitations ---------------------------------------------
    def invitations_for(self, publication_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM publication_invitations WHERE publication_id = :pid ORDER BY created_at, id"
                    ),
                    {"pid": publication_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def create_invitation(
        self,
        publication_id: str,
        *,
        name: str,
        secret_hash: str,
        created_by: str,
        expires_at: datetime,
        may_propose: bool = True,
    ) -> dict[str, Any]:
        invitation_id = f"pin_{uuid4().hex[:16]}"
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO publication_invitations
                          (id, publication_id, name, secret_hash, created_by, expires_at, may_propose)
                        VALUES (:id, :pid, :name, :hash, :by, :exp, :may_propose)
                        RETURNING *
                        """
                    ),
                    {
                        "id": invitation_id,
                        "pid": publication_id,
                        "name": name,
                        "hash": secret_hash,
                        "by": created_by,
                        "exp": expires_at,
                        "may_propose": may_propose,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def update_invitation(self, publication_id: str, invitation_id: str, *, may_propose: bool) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE publication_invitations SET may_propose = :may_propose "
                        "WHERE publication_id = :pid AND id = :id RETURNING *"
                    ),
                    {"may_propose": may_propose, "pid": publication_id, "id": invitation_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_invitation(self, publication_id: str, invitation_id: str) -> dict[str, Any] | None:
        """Scoped to its publication on purpose: a guest link is only ever
        valid for the publication it was minted for."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM publication_invitations WHERE publication_id = :pid AND id = :id"),
                    {"pid": publication_id, "id": invitation_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def revoke_invitation(self, publication_id: str, invitation_id: str) -> bool:
        """Revoke once; a second call returns ``False`` rather than moving the
        timestamp, so the audit record keeps the first revocation's time."""
        with self._engine.begin() as conn:
            updated = conn.execute(
                sa.text(
                    "UPDATE publication_invitations SET revoked_at = current_timestamp "
                    "WHERE publication_id = :pid AND id = :id AND revoked_at IS NULL"
                ),
                {"pid": publication_id, "id": invitation_id},
            ).rowcount
        return bool(updated)

    def touch_invitation(self, invitation_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE publication_invitations SET last_used_at = current_timestamp WHERE id = :id"),
                {"id": invitation_id},
            )

    # -- quota counters ------------------------------------------------
    def bump_counter(self, conn: Connection, scope: str, key: str, bucket: str) -> int:
        """Increment and read one counter atomically, in the caller's
        transaction — so a quota check and the write it guards commit or roll
        back together."""
        return int(
            conn.execute(
                sa.text(
                    "INSERT INTO publication_counters (scope, key, bucket, value) VALUES (:s, :k, :b, 1) "
                    "ON CONFLICT (scope, key, bucket) DO UPDATE SET value = publication_counters.value + 1 "
                    "RETURNING value"
                ),
                {"s": scope, "k": key, "b": bucket},
            ).scalar_one()
        )

    def read_counter(self, scope: str, key: str, bucket: str) -> int:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT value FROM publication_counters WHERE scope = :s AND key = :k AND bucket = :b"),
                {"s": scope, "k": key, "b": bucket},
            ).scalar()
        return int(value or 0)

    # -- blob-deletion outbox ------------------------------------------
    def enqueue_blob_deletions(self, conn: Connection, publication_id: str | None, keys: list[str]) -> None:
        """Queue object keys for deletion in the caller's transaction.

        Enqueuing in the SAME transaction that removes the metadata is the
        whole point: a crash in between can only orphan a blob (which the
        reconcile pass finds), never leave a live row pointing at a blob that
        is already gone.
        """
        rows = [{"id": f"pbd_{uuid4().hex[:16]}", "key": key, "pid": publication_id} for key in keys if key]
        if not rows:
            return
        conn.execute(
            sa.text("INSERT INTO publication_blob_deletions (id, object_key, publication_id) VALUES (:id, :key, :pid)"),
            rows,
        )

    def pending_blob_deletions(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM publication_blob_deletions WHERE done_at IS NULL "
                        "ORDER BY requested_at, id LIMIT :limit"
                    ),
                    {"limit": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def mark_blob_deletion(self, deletion_id: str, *, done: bool, error: str | None) -> None:
        """Record one attempt. ``attempts`` moves either way — a row that keeps
        failing is visible as a rising count, not as an unchanged row."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE publication_blob_deletions "
                    "SET attempts = attempts + 1, last_error = :err, "
                    "    done_at = CASE WHEN :done THEN current_timestamp ELSE done_at END "
                    "WHERE id = :id"
                ),
                {"err": error, "done": done, "id": deletion_id},
            )

    # -- helpers --------------------------------------------------------
    def _one(self, where: str, value: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text(f"SELECT {_PUB_COLS} FROM publications WHERE {where}"), {"v": value})
                .mappings()
                .first()
            )
        return _row(row)

    def _list(
        self,
        where: str,
        params: dict[str, Any],
        *,
        status: str | None,
        q: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        if status:
            where += " AND p.status = :status"
            params = {**params, "status": status}
        if q:
            where += " AND p.title ILIKE :q"
            params = {**params, "q": f"%{q}%"}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_PUB_COLS} FROM publications p WHERE {where} "
                        "ORDER BY p.updated_at DESC, p.id LIMIT :limit"
                    ),
                    {**params, "limit": max(1, min(int(limit), 1000))},
                )
                .mappings()
                .all()
            )
        return [_row(r) for r in rows]  # type: ignore[misc]

    def _version_keys(self, conn: Connection, publication_id: str) -> list[str]:
        rows = conn.execute(
            sa.text("SELECT html_key, source_key, queries_key FROM publication_versions WHERE publication_id = :id"),
            {"id": publication_id},
        ).all()
        keys: list[str] = []
        for html_key, source_key, queries_key in rows:
            for key in (html_key, source_key, queries_key):
                if key:
                    keys.append(key)
        return keys
