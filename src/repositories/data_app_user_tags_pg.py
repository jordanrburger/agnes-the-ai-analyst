from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.repositories.artifact_user_tags_pg import (
    MAX_TAGS_PER_ARTIFACT,
    InvalidTag,
    normalize_tags,
)


class DataAppUserTagsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def tags_for(self, user_id: str, app_ids: list[str]) -> dict[str, list[str]]:
        if not app_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT app_id, tag FROM data_app_user_tags "
                    "WHERE user_id = :uid AND app_id = ANY(:ids) ORDER BY tag"
                ),
                {"uid": user_id, "ids": list(app_ids)},
            ).all()
        out: dict[str, list[str]] = {}
        for app_id, tag in rows:
            out.setdefault(app_id, []).append(tag)
        return out

    def app_ids_for_tag(self, user_id: str, tag: str) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT app_id FROM data_app_user_tags WHERE user_id = :uid AND tag = :tag"),
                {"uid": user_id, "tag": tag},
            ).all()
        return [r[0] for r in rows]

    def list_tags(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT tag, COUNT(*) AS n FROM data_app_user_tags WHERE user_id = :uid GROUP BY tag ORDER BY tag"
                ),
                {"uid": user_id},
            ).all()
        return [{"tag": tag, "count": int(n)} for tag, n in rows]

    def update_tags(
        self,
        user_id: str,
        app_id: str,
        *,
        replace: Iterable[Any] | None = None,
        add: Iterable[Any] = (),
        remove: Iterable[Any] = (),
    ) -> list[str]:
        new_replace = normalize_tags(replace) if replace is not None else None
        to_add = normalize_tags(add)
        to_remove = set(normalize_tags(remove))
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext('data-app-tags:' || :uid || ':' || :aid))"),
                {"uid": user_id, "aid": app_id},
            )
            current = [
                r[0]
                for r in conn.execute(
                    sa.text(
                        "SELECT tag FROM data_app_user_tags WHERE user_id = :uid AND app_id = :aid "
                        "ORDER BY tag FOR UPDATE"
                    ),
                    {"uid": user_id, "aid": app_id},
                ).all()
            ]
            result = list(new_replace) if new_replace is not None else list(current)
            for tag in to_add:
                if tag not in result:
                    result.append(tag)
            result = [t for t in result if t not in to_remove]
            if len(result) > MAX_TAGS_PER_ARTIFACT:
                raise InvalidTag(f"at most {MAX_TAGS_PER_ARTIFACT} labels per app")
            gone = [t for t in current if t not in result]
            fresh = [t for t in result if t not in current]
            if gone:
                conn.execute(
                    sa.text(
                        "DELETE FROM data_app_user_tags WHERE user_id = :uid AND app_id = :aid AND tag = ANY(:tags)"
                    ),
                    {"uid": user_id, "aid": app_id, "tags": gone},
                )
            for tag in fresh:
                conn.execute(
                    sa.text(
                        "INSERT INTO data_app_user_tags (user_id, app_id, tag, created_at) "
                        "VALUES (:uid, :aid, :tag, current_timestamp) ON CONFLICT DO NOTHING"
                    ),
                    {"uid": user_id, "aid": app_id, "tag": tag},
                )
        return sorted(result)
