"""Personal artifact tags — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no DuckDB sibling; registered ``PG``-only in
:data:`src.repositories._REGISTRY`; resolving it on a DuckDB-backed instance
raises :class:`src.repositories.RequiresPostgresBackend` (a typed ``501`` at
the API). Schema: migration ``0125_artifact_user_tags``, model
``src.models.publications.ArtifactUserTag``.

A tag is a private label: every method takes the ``user_id`` whose labels
it reads or writes, and there is no method that reads across users. This
module is the only writer, so it is also where a tag's shape is decided —
see :func:`normalize_tag`. Access to the artifact itself is NOT checked
here; the caller (the REST route's ``require_publication_level("read")``)
has already proven the user can read it before a write reaches this layer.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

#: Longest accepted tag, in characters, after normalization.
MAX_TAG_CHARS = 40
#: Most tags one user may put on one artifact.
MAX_TAGS_PER_ARTIFACT = 20

_WS = re.compile(r"\s+")


class InvalidTag(ValueError):
    """A tag (or a tag set) that does not fit the rules; the message says why."""


def normalize_tag(raw: Any) -> str:
    """Trim, collapse inner whitespace, lower-case; 1-40 printable chars.

    Lower-casing is deliberate: a label is a folder, and ``Q3`` / ``q3``
    being two folders is never what anyone meant.
    """
    if not isinstance(raw, str):
        raise InvalidTag("a tag must be text")
    tag = _WS.sub(" ", raw).strip().lower()
    if not tag:
        raise InvalidTag("a tag must not be empty")
    if len(tag) > MAX_TAG_CHARS:
        raise InvalidTag(f"a tag is at most {MAX_TAG_CHARS} characters")
    if any(not ch.isprintable() for ch in tag):
        raise InvalidTag("a tag must not contain control characters")
    return tag


def normalize_tags(raws: Iterable[Any]) -> list[str]:
    """Normalize each tag and drop duplicates, keeping first-seen order."""
    out: list[str] = []
    for raw in raws:
        tag = normalize_tag(raw)
        if tag not in out:
            out.append(tag)
    return out


class ArtifactUserTagsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def tags_on(self, user_id: str, publication_id: str) -> list[str]:
        """This user's tags on one artifact, alphabetical."""
        return self.tags_for(user_id, [publication_id]).get(publication_id, [])

    def tags_for(self, user_id: str, publication_ids: list[str]) -> dict[str, list[str]]:
        """This user's tags on many artifacts in one query."""
        if not publication_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT publication_id, tag FROM artifact_user_tags "
                    "WHERE user_id = :uid AND publication_id = ANY(:ids) ORDER BY tag"
                ),
                {"uid": user_id, "ids": list(publication_ids)},
            ).all()
        out: dict[str, list[str]] = {}
        for pid, tag in rows:
            out.setdefault(pid, []).append(tag)
        return out

    def list_tags(self, user_id: str) -> list[dict[str, Any]]:
        """``[{"tag", "count"}]`` — every tag this user has used, alphabetical.

        ``count`` counts the artifacts carrying the tag. It is a count of the
        user's own labels, not of what they can still open: an artifact the
        user lost access to keeps its label (it comes back if access does),
        and the list query, which is access-checked, simply does not return it.
        """
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT tag, COUNT(*) AS n FROM artifact_user_tags WHERE user_id = :uid GROUP BY tag ORDER BY tag"
                ),
                {"uid": user_id},
            ).all()
        return [{"tag": tag, "count": int(n)} for tag, n in rows]

    def update_tags(
        self,
        user_id: str,
        publication_id: str,
        *,
        replace: Iterable[Any] | None = None,
        add: Iterable[Any] = (),
        remove: Iterable[Any] = (),
    ) -> list[str]:
        """Set this user's tags on one artifact; returns the resulting set.

        ``replace`` (when given) is the new set; ``add``/``remove`` are then
        applied on top of it (or on top of the current set when ``replace``
        is None). One transaction with the user's rows for this artifact
        locked first, so two concurrent edits cannot both pass the
        per-artifact cap. Raises :class:`InvalidTag` before writing anything.
        """
        new_replace = normalize_tags(replace) if replace is not None else None
        to_add = normalize_tags(add)
        to_remove = set(normalize_tags(remove))
        with self._engine.begin() as conn:
            # The row lock below locks nothing when the user has no tags on
            # this artifact yet, so two first edits would both read an empty
            # set and together pass the cap. A transaction-scoped advisory
            # lock on (user, artifact) is a key that always exists.
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact-tags:' || :uid || ':' || :pid))"),
                {"uid": user_id, "pid": publication_id},
            )
            current = [
                r[0]
                for r in conn.execute(
                    sa.text(
                        "SELECT tag FROM artifact_user_tags WHERE user_id = :uid AND publication_id = :pid "
                        "ORDER BY tag FOR UPDATE"
                    ),
                    {"uid": user_id, "pid": publication_id},
                ).all()
            ]
            result = list(new_replace) if new_replace is not None else list(current)
            for tag in to_add:
                if tag not in result:
                    result.append(tag)
            result = [t for t in result if t not in to_remove]
            if len(result) > MAX_TAGS_PER_ARTIFACT:
                raise InvalidTag(f"at most {MAX_TAGS_PER_ARTIFACT} tags per artifact")
            gone = [t for t in current if t not in result]
            fresh = [t for t in result if t not in current]
            if gone:
                conn.execute(
                    sa.text(
                        "DELETE FROM artifact_user_tags WHERE user_id = :uid AND publication_id = :pid "
                        "AND tag = ANY(:tags)"
                    ),
                    {"uid": user_id, "pid": publication_id, "tags": gone},
                )
            for tag in fresh:
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_user_tags (user_id, publication_id, tag, created_at) "
                        "VALUES (:uid, :pid, :tag, current_timestamp) ON CONFLICT DO NOTHING"
                    ),
                    {"uid": user_id, "pid": publication_id, "tag": tag},
                )
        return sorted(result)
