"""Postgres-backed repository for ``session_annotations`` (0135).

PG-ONLY under the A3 PG-first ratchet — no DuckDB sibling, no DuckDB
``_REGISTRY`` backend. Resolving ``session_annotations_repo()`` on a DuckDB
instance raises ``RequiresPostgresBackend`` and the handler in
``app/main.py`` answers a typed ``501``.

Everything here is keyed on ``usage_session_summary.session_file`` — the
browser's own key for a session. Writes are partial by design: setting a
rating must not silently drop the tags somebody else put there, so a field
the caller did not mention is left exactly as it was.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.session_annotations import MAX_NOTE_LENGTH, MAX_TAG_LENGTH, MAX_TAGS, SessionAnnotation


class AnnotationVersionMismatch(Exception):
    """The row moved (or appeared, or vanished) since the caller read it.

    Raised by the WRITE itself, never by a separate check before it: a
    read-then-write leaves a window in which two callers both see the same
    version, both decide they are safe, and the second one silently
    overwrites the first — the exact loss the assertion exists to prevent.
    The conditions below live inside the statement, so the database decides.
    """


#: Sentinel for "the caller did not mention this field". ``None`` cannot do
#: the job: clearing a note IS ``None``, and a partial write that could not
#: express the difference would make "set the rating" quietly erase the note.
UNSET: Any = object()

#: How many distinct tags the filter dropdown may offer. A tag vocabulary
#: longer than this is not a dropdown any more, and the text filter still
#: reaches the rest.
MAX_TAG_FACETS = 50


def canonical_tags(tags: Sequence[str] | None) -> list[str]:
    """Trim, collapse whitespace, lowercase, de-duplicate. No bounds.

    Free text becomes forty spellings of one idea within a week otherwise,
    and `Billing`, `billing ` and `billing` would each need their own filter
    click. Canonicalizing on the way IN means every reader gets the same
    answer without knowing this rule exists.

    Deliberately separate from the length/count bounds below, because the
    caller has to be able to see what it is judging: `str.lower()` is not
    length-preserving in Unicode (`İ` lowercases to two code points), so a
    function that canonicalized AND truncated in one step handed back a
    value that had already lost characters — which is how a tag passed the
    API's length check and was stored short anyway.
    """
    out: list[str] = []
    for raw in tags or []:
        if not isinstance(raw, str):
            continue
        tag = " ".join(raw.split()).strip().lower()
        if tag and tag not in out:
            out.append(tag)
    return out


def normalize_tags(tags: Sequence[str] | None) -> list[str]:
    """`canonical_tags` plus the stored bounds — a backstop, not the gate.

    The API canonicalizes first and REFUSES anything still over the limit,
    so nothing reaching a normal write needs truncating here. This keeps a
    direct repository caller from writing an unbounded row.
    """
    return [t[:MAX_TAG_LENGTH] for t in canonical_tags(tags)][:MAX_TAGS]


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "session_file": row.session_file,
        "tags": list(row.tags or []),
        "note": row.note,
        "review_state": row.review_state,
        "rating": row.rating,
        "updated_by": row.updated_by,
        "updated_by_email": row.updated_by_email,
        "updated_at": row.updated_at,
        "created_at": row.created_at,
    }


class SessionAnnotationsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # -- reads ----------------------------------------------------------

    def get(self, session_file: str) -> dict[str, Any] | None:
        table = SessionAnnotation.__table__
        stmt = sa.select(table).where(table.c.session_file == session_file)
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return _row_to_dict(row) if row is not None else None

    def get_many(self, session_files: Sequence[str]) -> dict[str, dict[str, Any]]:
        """One read for a whole page of rows, never one query per row."""
        wanted = [s for s in dict.fromkeys(session_files) if s]
        if not wanted:
            return {}
        table = SessionAnnotation.__table__
        stmt = sa.select(table).where(table.c.session_file.in_(wanted))
        with self._engine.connect() as conn:
            rows = conn.execute(stmt).all()
        return {r.session_file: _row_to_dict(r) for r in rows}

    def known_tags(self, limit: int = MAX_TAG_FACETS) -> list[dict[str, Any]]:
        """Every tag in use, with how many sessions carry it.

        The filter control's options come from the data rather than a fixed
        vocabulary — a tag nobody uses should not be offered, and one
        somebody invented yesterday should be.
        """
        table = SessionAnnotation.__table__
        # `json_array_elements_text` over the JSON column: the tags live in
        # one array per row, and counting them in SQL keeps a page render to
        # one query instead of pulling every annotation into the process.
        tag = sa.func.json_array_elements_text(table.c.tags).table_valued("value").render_derived()
        stmt = (
            sa.select(tag.c.value.label("tag"), sa.func.count().label("count"))
            .select_from(table.join(tag, sa.true()))
            .where(table.c.tags.isnot(None))
            .group_by(tag.c.value)
            .order_by(sa.desc(sa.func.count()), tag.c.value)
            .limit(max(1, limit))
        )
        with self._engine.connect() as conn:
            return [{"tag": r.tag, "count": int(r.count)} for r in conn.execute(stmt)]

    # -- writes ---------------------------------------------------------

    def upsert(
        self,
        session_file: str,
        *,
        tags: Sequence[str] | None = UNSET,
        note: str | None = UNSET,
        review_state: str | None = UNSET,
        rating: str | None = UNSET,
        actor_id: str | None = None,
        actor_email: str | None = None,
        expected_updated_at: datetime | None = None,
        expect_absent: bool = False,
    ) -> dict[str, Any]:
        """Set the fields the caller named; leave the rest untouched.

        `expected_updated_at` / `expect_absent` make the write conditional,
        and the condition is evaluated BY the write — see
        `AnnotationVersionMismatch`. A caller that passes neither overwrites
        whatever is there, which is the right default for a one-shot CLI.

        The signature columns are rewritten on every write, including one
        that only clears a field: "who last touched this" is the question
        they answer, and a clear is a touch.
        """
        now = datetime.now(UTC)
        values: dict[str, Any] = {
            "session_file": session_file,
            "updated_by": actor_id,
            "updated_by_email": actor_email,
            "updated_at": now,
            "created_at": now,
        }
        if tags is not UNSET:
            values["tags"] = normalize_tags(tags)
        if note is not UNSET:
            values["note"] = (note or None) and note[:MAX_NOTE_LENGTH]
        if review_state is not UNSET:
            values["review_state"] = review_state or None
        if rating is not UNSET:
            values["rating"] = rating or None

        table = SessionAnnotation.__table__
        update_set = {k: v for k, v in values.items() if k not in ("session_file", "created_at")}

        if expect_absent:
            # "There was nothing here when I opened this." INSERT ... DO
            # NOTHING returns no row when somebody got there first, which is
            # the conflict — decided by the unique index, not by a read this
            # caller took a moment earlier.
            stmt = (
                pg_insert(table)
                .values(**values)
                .on_conflict_do_nothing(index_elements=[table.c.session_file])
                .returning(table)
            )
            with self._engine.begin() as conn:
                row = conn.execute(stmt).first()
            if row is None:
                raise AnnotationVersionMismatch(session_file)
            return _row_to_dict(row)

        if expected_updated_at is not None:
            # "This is the version I edited." The predicate is part of the
            # UPDATE, so two concurrent saves cannot both match it: the
            # second one updates zero rows and is told so.
            stmt = (
                sa.update(table)
                .where(table.c.session_file == session_file, table.c.updated_at == expected_updated_at)
                .values(**update_set)
                .returning(table)
            )
            with self._engine.begin() as conn:
                row = conn.execute(stmt).first()
            if row is None:
                raise AnnotationVersionMismatch(session_file)
            return _row_to_dict(row)

        stmt = (
            pg_insert(table)
            .values(**values)
            .on_conflict_do_update(index_elements=[table.c.session_file], set_=update_set)
            .returning(table)
        )
        with self._engine.begin() as conn:
            row = conn.execute(stmt).first()
        return _row_to_dict(row)

    def delete(self, session_file: str, *, expected_updated_at: datetime | None = None) -> bool:
        """Remove the annotation, optionally only if it is still this version.

        Same shape as `upsert`: the version predicate rides INSIDE the
        DELETE, so a stale dialog cannot remove work written between its
        read and its click.
        """
        table = SessionAnnotation.__table__
        where = [table.c.session_file == session_file]
        if expected_updated_at is not None:
            where.append(table.c.updated_at == expected_updated_at)
        with self._engine.begin() as conn:
            result = conn.execute(sa.delete(table).where(*where))
        removed = bool(result.rowcount)
        if expected_updated_at is not None and not removed:
            # Nothing matched the version the caller held: either somebody
            # rewrote it or somebody already removed it. Both are the same
            # answer — what you were looking at is not what is there.
            raise AnnotationVersionMismatch(session_file)
        return removed
