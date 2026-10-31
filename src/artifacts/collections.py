from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy.engine import Connection

from src.artifacts.errors import ArtifactError, InsufficientLevel, InvalidContent, InvalidState, NotFound
from src.repositories.artifact_collections_pg import CollectionNotEmpty, CollectionNotFound


def require_enabled() -> None:
    from app.artifacts.access import ensure_artifacts_enabled
    from app.switches import switch_value

    ensure_artifacts_enabled()
    if not switch_value("artifact_knowledge_spaces"):
        raise ArtifactError("artifact_knowledge_spaces_disabled", 404, "artifact knowledge spaces are disabled")


class Collections:
    def __init__(self, repo: Any, artifacts: Any):
        self.repo = repo
        self.artifacts = artifacts

    def _require(self, user: Any, artifact_id: str, *, editor: bool = False) -> dict:
        from app.artifacts.access import at_least, effective_level

        require_enabled()
        artifact = self.artifacts.get(artifact_id)
        level = effective_level(user, artifact) if artifact is not None else None
        if level is None or artifact is None or artifact.get("status") == "trashed":
            raise NotFound("no such artifact")
        if editor and not at_least(level, "manage"):
            raise InsufficientLevel("an Editor is required to change an Artifact Collection")
        return artifact

    def _require_collection(self, artifact_id: str) -> None:
        if self.repo.get(artifact_id) is None:
            raise NotFound("no such Artifact Collection")

    @contextmanager
    def _mutation(self, user: Any, artifact_id: str, member_id: str | None = None) -> Iterator[tuple[Connection, dict]]:
        from app.artifacts.access import at_least, effective_level, human_id
        from app.auth.access import is_user_admin
        from app.auth.session_principal import PRINCIPAL_TYPES

        require_enabled()
        with self.repo.engine.begin() as conn:
            artifacts = {
                key: self.artifacts.get_in(conn, key, for_update=True)
                for key in sorted({artifact_id, *([member_id] if member_id is not None else [])})
            }
            fresh = user if isinstance(user, PRINCIPAL_TYPES) else {**user, "is_admin": is_user_admin(human_id(user))}
            for key, artifact in artifacts.items():
                level = effective_level(fresh, artifact) if artifact is not None else None
                if artifact is None or artifact.get("status") == "trashed" or level is None:
                    raise NotFound("no such artifact")
                if key == artifact_id and not at_least(level, "manage"):
                    raise InsufficientLevel("an Editor is required to change an Artifact Collection")
            yield conn, artifacts[member_id] if member_id is not None else artifacts[artifact_id]

    def enable(self, *, user: Any, artifact_id: str) -> dict:
        from app.artifacts.access import human_id

        self._require(user, artifact_id, editor=True)
        with self._mutation(user, artifact_id) as (conn, _):
            return self.repo.enable(artifact_id, human_id(user), conn=conn)

    def disable(self, *, user: Any, artifact_id: str) -> None:
        self._require(user, artifact_id, editor=True)
        try:
            with self._mutation(user, artifact_id) as (conn, _):
                self.repo.disable(artifact_id, conn=conn)
        except CollectionNotEmpty as exc:
            raise InvalidState("remove the collection's members before disabling it") from exc

    def _visible(self, user: Any, rows: list[dict], id_key: str) -> tuple[list[dict], bool]:
        from app.artifacts.access import effective_level

        visible = []
        partial = False
        for row in rows:
            artifact = self.artifacts.get(row[id_key])
            if artifact is None or artifact.get("status") == "trashed" or effective_level(user, artifact) is None:
                partial = True
                continue
            visible.append(
                {
                    "id": artifact["id"],
                    "title": artifact["title"],
                    "share_id": artifact["share_id"],
                    "status": artifact["status"],
                    "position": row["position"],
                }
            )
        return visible, partial

    def list_members(self, *, user: Any, artifact_id: str) -> tuple[list[dict], bool]:
        self._require(user, artifact_id)
        self._require_collection(artifact_id)
        return self._visible(user, self.repo.list_members(artifact_id), "member_artifact_id")

    def list_collections(self, *, user: Any, artifact_id: str) -> tuple[list[dict], bool]:
        self._require(user, artifact_id)
        return self._visible(user, self.repo.list_collections(artifact_id), "collection_artifact_id")

    def put_member(
        self,
        *,
        user: Any,
        artifact_id: str,
        member_artifact_id: str,
        position: int | None = None,
    ) -> dict:
        from app.artifacts.access import human_id

        self._require(user, artifact_id, editor=True)
        self._require_collection(artifact_id)
        member = self._require(user, member_artifact_id)
        if artifact_id == member_artifact_id:
            raise InvalidContent("an Artifact Collection cannot contain itself")
        if position is not None and (isinstance(position, bool) or not isinstance(position, int) or position < 0):
            raise InvalidContent("position must be a non-negative integer")
        try:
            with self._mutation(user, artifact_id, member_artifact_id) as (conn, member):
                row = self.repo.put_member(
                    artifact_id, member_artifact_id, position=position, created_by=human_id(user), conn=conn
                )
        except CollectionNotFound as exc:
            raise NotFound("no such Artifact Collection") from exc
        return {
            "id": member["id"],
            "title": member["title"],
            "share_id": member["share_id"],
            "status": member["status"],
            "position": row["position"],
        }

    def remove_member(self, *, user: Any, artifact_id: str, member_artifact_id: str) -> None:
        self._require(user, artifact_id, editor=True)
        self._require_collection(artifact_id)
        with self._mutation(user, artifact_id) as (conn, _):
            self.repo.remove_member(artifact_id, member_artifact_id, conn=conn)


def service() -> Collections:
    from src.repositories import artifact_collections_repo, artifacts_repo

    return Collections(artifact_collections_repo(), artifacts_repo())
