from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC
from typing import Any

from sqlalchemy.engine import Connection

from src.artifacts import lifecycle
from src.artifacts.errors import ArtifactError, InsufficientLevel, InvalidContent, InvalidState, NotFound
from src.repositories.artifact_spaces_pg import SpaceNotEmpty, SpaceNotFound


def require_enabled() -> None:
    from app.artifacts.access import ensure_artifacts_enabled
    from app.switches import switch_value

    ensure_artifacts_enabled()
    if not switch_value("artifact_knowledge_spaces"):
        raise ArtifactError("artifact_knowledge_spaces_disabled", 404, "artifact knowledge spaces are disabled")


def reader_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_knowledge_spaces") and switch_value("artifact_space_reader"))


def require_reader_enabled() -> None:
    require_enabled()
    if not reader_enabled():
        raise ArtifactError("artifact_space_reader_disabled", 404, "Space reader is disabled")


def incarnation(space: dict) -> str:
    return space["created_at"].astimezone(UTC).isoformat(timespec="microseconds")


def curation_conflict() -> ArtifactError:
    return ArtifactError(
        "space_curation_conflict",
        409,
        "The space changed or cannot be completely curated with your current access",
        hint="Re-read the space and review access before applying changes.",
    )


def brain_admission(user: Any, space: dict, audience: Any, covered: Any) -> Callable[[dict], bool] | None:
    if audience is None or not covered or not isinstance(user, dict):
        return None
    from app.auth.system_users import brain_user_id, is_brain_artifact

    if not is_brain_artifact(space) or str(user.get("id")) != brain_user_id():
        return None
    from src.brain_pages.brain_artifacts import covers
    from src.repositories import brain_pages_repo

    if brain_pages_repo().audience_key_of(str(space["id"])) != audience.key:
        return None
    allowed = frozenset(str(key) for key in covered)

    def admit(member: dict) -> bool:
        return (
            str(member.get("id")) in allowed
            and member.get("brain_state") == "added"
            and member.get("status") == "final"
            and not member.get("import_state")
            and covers(member, audience)
        )

    return admit


class Spaces:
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
            raise InsufficientLevel("an Editor is required to change a Space")
        return artifact

    def _require_space(self, artifact_id: str) -> None:
        if self.repo.get(artifact_id) is None:
            raise NotFound("no such Space")

    @contextmanager
    def _mutation(
        self,
        user: Any,
        artifact_id: str,
        member_id: str | None = None,
        *,
        member_ids: list[str] | None = None,
        curation_base: tuple[int, str] | None = None,
        admit: Callable[[dict], bool] | None = None,
    ) -> Iterator[tuple[Connection, dict, Any]]:
        from app.artifacts.access import at_least, effective_level
        from app.auth.elevation import admin_reach
        from app.auth.session_principal import PRINCIPAL_TYPES

        require_enabled()
        with self.repo.engine.begin() as conn:
            artifacts = {
                key: self.artifacts.get_in(conn, key, for_update=True)
                for key in sorted({artifact_id, *(member_ids or []), *([member_id] if member_id is not None else [])})
            }
            fresh = user if isinstance(user, PRINCIPAL_TYPES) else {**user, "is_admin": admin_reach(user, conn)}
            parent = artifacts[artifact_id]
            parent_level = effective_level(fresh, parent) if parent is not None else None
            if parent is None or parent.get("status") == "trashed" or parent_level is None:
                raise NotFound("no such artifact")
            if not at_least(parent_level, "manage"):
                raise InsufficientLevel("an Editor is required to change a Space")
            existing_ids = set()
            if curation_base is not None:
                current = self.repo.get(artifact_id, conn=conn, for_update=True)
                if current is None:
                    raise NotFound("no such Space")
                if (current["revision"], incarnation(current)) != curation_base:
                    raise curation_conflict()
                existing = self.repo.list_index_members(artifact_id, conn=conn)
                if len(existing) > 1000:
                    raise curation_conflict()
                existing_ids = {row["member_artifact_id"] for row in existing}
            for key, artifact in artifacts.items():
                if key == artifact_id:
                    continue
                level = effective_level(fresh, artifact) if artifact is not None else None
                if level is None and artifact is not None and admit is not None and admit(artifact):
                    level = "read"
                if artifact is None or artifact.get("status") == "trashed" or level is None:
                    if key in existing_ids:
                        raise curation_conflict()
                    raise NotFound("no such artifact")
            yield conn, artifacts[member_id] if member_id is not None else artifacts[artifact_id], fresh

    def enable(self, *, user: Any, artifact_id: str) -> dict:
        from app.artifacts.access import human_id

        self._require(user, artifact_id, editor=True)
        with self._mutation(user, artifact_id) as (conn, _, _fresh):
            return self.repo.enable(artifact_id, human_id(user), conn=conn)

    def disable(self, *, user: Any, artifact_id: str) -> None:
        self._require(user, artifact_id, editor=True)
        try:
            with self._mutation(user, artifact_id) as (conn, _, _fresh):
                self.repo.disable(artifact_id, conn=conn)
        except SpaceNotEmpty as exc:
            raise InvalidState("remove the space's members before disabling it") from exc

    def _visible(
        self, user: Any, rows: list[dict], id_key: str, admit: Callable[[dict], bool] | None = None
    ) -> tuple[list[dict], bool, int]:
        from app.artifacts.access import at_least, effective_level
        from app.auth.session_principal import PRINCIPAL_TYPES
        from app.switches import switch_value

        editor_on = bool(switch_value("artifact_web_editor")) and not isinstance(user, PRINCIPAL_TYPES)
        status_on = lifecycle.status_enabled()
        visible = []
        partial = False
        locked = 0
        for row in rows:
            artifact = self.artifacts.get(row[id_key])
            level = effective_level(user, artifact) if artifact is not None else None
            if level is None and artifact is not None and admit is not None and admit(artifact):
                level = "read"
            if artifact is None or artifact.get("status") == "trashed" or level is None:
                partial = True
                locked += int(artifact is not None and artifact.get("status") != "trashed")
                continue
            visible.append(
                {
                    "id": artifact["id"],
                    "title": artifact["title"],
                    "share_id": artifact["share_id"],
                    "status": lifecycle.visible_status(artifact["status"], enabled=status_on),
                    "position": row["position"],
                    "can_edit": editor_on
                    and at_least(level, "manage")
                    and not lifecycle.content_frozen(artifact, enabled=status_on),
                }
            )
        if reader_enabled():
            from app.instance_config import artifacts_config
            from src.artifacts.service import reader_urls_for

            by_id = {row[id_key]: row for row in rows}
            for item in visible:
                item["group_label"] = by_id[item["id"]].get("group_label")
                item["url"] = reader_urls_for(item, artifacts_config()).get("url")
        return visible, partial, locked

    def list_members(self, *, user: Any, artifact_id: str) -> tuple[list[dict], bool, int]:
        self._require(user, artifact_id)
        self._require_space(artifact_id)
        return self._visible(user, self.repo.list_members(artifact_id), "member_artifact_id")

    def list_spaces(self, *, user: Any, artifact_id: str) -> tuple[list[dict], bool, int]:
        self._require(user, artifact_id)
        return self._visible(user, self.repo.list_spaces(artifact_id), "space_artifact_id")

    def put_member(
        self,
        *,
        user: Any,
        artifact_id: str,
        member_artifact_id: str,
        position: int | None = None,
        group_label: str | None = None,
    ) -> dict:
        from app.artifacts.access import human_id

        self._require(user, artifact_id, editor=True)
        self._require_space(artifact_id)
        member = self._require(user, member_artifact_id)
        if artifact_id == member_artifact_id:
            raise InvalidContent("a Space cannot contain itself")
        if position is not None and (isinstance(position, bool) or not isinstance(position, int) or position < 0):
            raise InvalidContent("position must be a non-negative integer")
        if group_label is not None and (not isinstance(group_label, str) or len(group_label) > 200):
            raise InvalidContent("Group labels must have at most 200 characters")
        try:
            with self._mutation(user, artifact_id, member_artifact_id) as (conn, member, _fresh):
                if not self.repo.has_member(artifact_id, member_artifact_id, conn=conn):
                    self._refuse_loop(artifact_id, [member_artifact_id], conn)
                row = self.repo.put_member(
                    artifact_id,
                    member_artifact_id,
                    position=position,
                    group_label=group_label.strip() or None if group_label is not None else None,
                    created_by=human_id(user),
                    conn=conn,
                )
        except SpaceNotFound as exc:
            raise NotFound("no such Space") from exc
        return {
            "id": member["id"],
            "title": member["title"],
            "share_id": member["share_id"],
            "status": lifecycle.visible_status(member["status"]),
            "position": row["position"],
        }

    def _refuse_loop(self, artifact_id: str, member_ids: list[str], conn: Connection) -> None:
        if not member_ids:
            return
        self.repo.lock_nesting(conn=conn)
        inside = self.repo.containing(artifact_id, member_ids, conn=conn)
        if not inside:
            return
        space = self.artifacts.get_in(conn, artifact_id)
        member = self.artifacts.get_in(conn, inside[0])
        space_title = (space or {}).get("title") or "This space"
        member_title = (member or {}).get("title") or "that space"
        raise ArtifactError(
            "space_loop",
            409,
            f"{space_title} is already inside {member_title}, so {member_title} can't go inside it",
            hint="Remove it from the other space first, or pick a different space.",
        )

    def remove_member(self, *, user: Any, artifact_id: str, member_artifact_id: str) -> None:
        self._require(user, artifact_id, editor=True)
        self._require_space(artifact_id)
        with self._mutation(user, artifact_id) as (conn, _, _fresh):
            self.repo.remove_member(artifact_id, member_artifact_id, conn=conn)

    def curation(
        self, *, user: Any, artifact_id: str, audience: Any = None, audience_covered: Any = frozenset()
    ) -> dict:
        from src.artifacts.space_map import map_enabled

        require_reader_enabled()
        space = self._require(user, artifact_id)
        admit = brain_admission(user, space, audience, audience_covered)
        with self.repo.engine.connect() as conn:
            current = self.repo.get(artifact_id, conn=conn)
            if current is None:
                raise NotFound("no such Space")
            rows = self.repo.list_index_members(artifact_id, conn=conn)
            if len(rows) > 1000:
                raise curation_conflict()
            visible, partial, _locked = self._visible(user, rows, "member_artifact_id", admit)
        labels = {row["member_artifact_id"]: row.get("group_label") for row in rows}
        return {
            "home_mode": current["home_mode"],
            "index_layout": current["index_layout"],
            "navigation_enabled": current["navigation_enabled"],
            "map_enabled": map_enabled(),
            "map_initially_open": current["map_initially_open"],
            "revision": current["revision"],
            "incarnation": incarnation(current),
            "partial": partial,
            "members": [{"id": row["id"], "group_label": labels[row["id"]]} for row in visible],
        }

    def curate(
        self,
        *,
        user: Any,
        artifact_id: str,
        base_revision: int,
        base_incarnation: str,
        home_mode: str,
        index_layout: str,
        members: list[dict],
        navigation_enabled: bool | None = None,
        map_initially_open: bool | None = None,
        audience: Any = None,
        audience_covered: Any = frozenset(),
    ) -> dict:
        from app.artifacts.access import effective_level, human_id

        require_reader_enabled()
        if home_mode not in {"authored", "index"} or index_layout not in {"cards", "compact", "list"}:
            raise InvalidContent("Choose authored or index mode and cards, compact or list layout")
        if navigation_enabled is not None and not isinstance(navigation_enabled, bool):
            raise InvalidContent("navigation_enabled must be a boolean")
        if map_initially_open is not None:
            from src.artifacts.space_map import require_map_enabled

            require_map_enabled()
            if not isinstance(map_initially_open, bool):
                raise InvalidContent("map_initially_open must be a boolean")
        if isinstance(base_revision, bool) or not isinstance(base_revision, int) or base_revision < 0:
            raise InvalidContent("base_revision must be a non-negative integer")
        if len(members) > 1000:
            raise InvalidContent("Curate at most 1000 members in one space")
        normalized = []
        for row in members:
            label = row.get("group_label")
            if label is not None and (not isinstance(label, str) or len(label) > 200):
                raise InvalidContent("Group labels must have at most 200 characters")
            normalized.append({"id": row["id"], "group_label": label.strip() or None if label is not None else None})
        ids = [row["id"] for row in normalized]
        if len(ids) != len(set(ids)) or artifact_id in ids:
            raise InvalidContent("Members must be unique artifacts other than the space itself")
        space = self._require(user, artifact_id, editor=True)
        admit = brain_admission(user, space, audience, audience_covered)
        with self._mutation(
            user, artifact_id, member_ids=ids, curation_base=(base_revision, base_incarnation), admit=admit
        ) as (
            conn,
            _,
            fresh,
        ):
            existing = self.repo.list_index_members(artifact_id, conn=conn)
            if len(existing) > 1000:
                raise curation_conflict()
            current_ids = {row["member_artifact_id"] for row in existing}
            self._refuse_loop(artifact_id, [key for key in ids if key not in current_ids], conn)
            for row in existing:
                member = self.artifacts.get_in(conn, row["member_artifact_id"])
                if member is None or member.get("status") == "trashed":
                    raise curation_conflict()
                if effective_level(fresh, member) is None and not (admit is not None and admit(member)):
                    raise curation_conflict()
            self.repo.replace_curation(
                artifact_id,
                home_mode=home_mode,
                index_layout=index_layout,
                navigation_enabled=navigation_enabled,
                map_initially_open=map_initially_open,
                members=normalized,
                created_by=human_id(user),
                conn=conn,
            )
        return self.curation(
            user=user, artifact_id=artifact_id, audience=audience, audience_covered=audience_covered
        )

    def _index_projection(
        self,
        *,
        user: Any,
        artifact: dict,
        space: dict,
        memberships: list[dict],
        limit: int,
        offset: int = 0,
        q: str = "",
        with_locked: bool = False,
    ) -> dict:
        from app.artifacts.access import effective_levels
        from app.instance_config import artifacts_config
        from src.artifacts.space_index import project_index, validate_memberships
        from src.artifacts import thumbs
        from src.artifacts.covers import cover_extension, cover_source_of
        from src.artifacts.previews import MEMBER, apply_rendered
        from src.artifacts.service import reader_urls_for

        validate_memberships(memberships)
        metadata = self.artifacts.get_many_with_heads([row["member_artifact_id"] for row in memberships])
        levels = effective_levels(user, metadata, repo=self.artifacts)
        config = artifacts_config()
        thumb_rows = [
            thumbs.index_cover_row(member)
            for member_id, member in metadata.items()
            if member.get("status") != "trashed" and levels.get(member_id) is not None
        ]
        thumbs.thumb_fields(user, thumb_rows, levels)
        thumb_of = {row["id"]: row.get("thumb") for row in thumb_rows}

        def resolve(member_id: str) -> dict | None:
            member = metadata.get(member_id)
            if member is None or member.get("status") == "trashed" or levels.get(member_id) is None:
                return None
            if member.get("index_head_state") != "live":
                return None
            url = reader_urls_for(member, config).get("url")
            cover = apply_rendered(
                {**member, "head_cover_key": member.get("index_head_cover_key")}, audience=MEMBER
            )
            return {
                **{k: v for k, v in member.items() if not k.startswith("preview_")},
                "summary": member.get("index_summary"),
                "thumb": thumb_of.get(member_id),
                "cover_source": cover_source_of(cover),
                "cover_url": f"{url}/cover.{cover_extension(cover)}" if url else None,
            }

        def resolve_locked(member_id: str) -> dict | None:
            from src.artifacts.space_map import access_request_url

            member = metadata.get(member_id)
            if member is None or member.get("status") == "trashed" or levels.get(member_id) is not None:
                return None
            if member.get("index_head_state") != "live":
                return None
            return {**member, "request_access_url": access_request_url(member, user)}

        return project_index(
            space,
            artifact,
            memberships,
            resolve,
            lambda member: reader_urls_for(member, config).get("url"),
            limit=limit,
            offset=offset,
            q=q,
            resolve_locked=resolve_locked if with_locked else None,
        )

    def index(
        self,
        *,
        user: Any,
        artifact_id: str,
        limit: int = 50,
        offset: int = 0,
        q: str = "",
        include_locked: bool = False,
    ) -> dict:
        from src.artifacts.space_map import map_enabled

        require_reader_enabled()
        artifact = self._require(user, artifact_id)
        space, memberships = self.repo.index_state(artifact_id)
        if space is None:
            raise NotFound("no such Space")
        return self._index_projection(
            user=user,
            artifact=artifact,
            space=space,
            memberships=memberships,
            limit=limit,
            offset=offset,
            q=q,
            with_locked=include_locked and map_enabled(),
        )

    def knowledge_index(self, *, user: Any, artifact_id: str) -> dict:
        require_reader_enabled()
        artifact = self._require(user, artifact_id)
        space, memberships = self.repo.index_state(artifact_id)
        if space is None:
            raise NotFound("no such Space")
        capped = len(memberships) > 1000
        projection = self._index_projection(
            user=user,
            artifact=artifact,
            space=space,
            memberships=memberships[:1000],
            limit=100,
        )
        if capped:
            projection.update(index_error="space_index_too_large", partial=True, next_offset=None)
        return projection

    def map(self, *, user: Any, artifact_id: str, **options: Any) -> dict:
        from src.artifacts.space_map import snapshot

        artifact = self._require(user, artifact_id)
        return snapshot(user=user, root=artifact, **options)


def service() -> Spaces:
    from src.repositories import artifact_spaces_repo, artifacts_repo

    return Spaces(artifact_spaces_repo(), artifacts_repo())


def readable_memberships(user: Any, artifact_ids: list[str]) -> dict[str, list[dict[str, str]]]:
    from app.artifacts.access import effective_levels
    from src.repositories import artifact_spaces_repo, artifacts_repo

    if not artifact_ids:
        return {}
    memberships = artifact_spaces_repo().list_summaries(artifact_ids)["memberships"]
    parent_ids = sorted({space for ids in memberships.values() for space in ids})
    if not parent_ids:
        return {}
    repo = artifacts_repo()
    live = {key: row for key, row in repo.get_many(parent_ids).items() if row.get("status") != "trashed"}
    levels = effective_levels(user, live, repo=repo) if live else {}
    return {
        member: [
            {"id": space, "title": str(live[space].get("title") or "Untitled space")}
            for space in ids
            if space in live and levels.get(space) is not None
        ]
        for member, ids in memberships.items()
    }
