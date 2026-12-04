from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from src.brain_pages.audience import Audience
from src.artifacts.errors import ArtifactError, BaseNotHead, NotFound

logger = logging.getLogger(__name__)

SHARED_AUDIENCE = "shared"
NOBODY = Audience("nobody", False, ())
MAX_SPACE_MEMBERS = 1000
INDEX_MODE = "index"
INDEX_LAYOUT = "list"
CURATION_CONFLICT = "space_curation_conflict"
MAX_LABEL = 200


def _content(markdown: str) -> dict:
    return {"markdown": markdown}


class Publisher:
    def __init__(self, actor: dict, *, opened: datetime | None = None) -> None:
        from src.artifacts.service import service

        self.actor = actor
        self.opened = opened
        self.artifacts = service()
        self.published = 0
        self.failed = 0
        self.trashed = 0

    def artifact(self, artifact_id: str | None) -> dict | None:
        if not artifact_id:
            return None
        row = self.artifacts.repo.get(artifact_id)
        return None if row is None or row.get("status") == "trashed" else row

    def create(self, title: str, markdown: str) -> dict:
        from app.auth.system_users import BRAIN_ORIGIN

        created = self.artifacts.create(
            actor=self.actor,
            title=title,
            content=_content(markdown),
            visibility="instance",
            instance_audience=SHARED_AUDIENCE,
            reader_menu=True,
            password=None,
            design_system_ref=None,
            system_origin=BRAIN_ORIGIN,
        )
        self.published += 1
        return created

    def _retrying(self, label: str, base: int | None, head: Callable[[], int], write: Callable[[int], Any]) -> Any:
        for attempt in range(2):
            try:
                result = write(base if attempt == 0 and base else head())
            except BaseNotHead:
                if attempt == 0:
                    logger.info("brain pages: %s moved since the last publish; re-reading it once", label)
                    continue
                logger.warning("brain pages: %s moved twice while publishing; skipped until the next run", label)
            except NotFound:
                raise
            except ArtifactError:
                logger.exception("brain pages: could not publish %s", label)
            else:
                self.published += 1
                return result
            self.failed += 1
            return None
        return None

    def publish_version(self, artifact_id: str, markdown: str, *, title: str, base: int | None) -> int | None:
        def write(number: int) -> Any:
            return self.artifacts.submit_version(
                actor=self.actor,
                artifact_id=artifact_id,
                content=_content(markdown),
                note=None,
                base_version=number,
                title=title,
                design_system_ref=None,
            )

        try:
            written = self._retrying(f"artifact {artifact_id}", base, lambda: self.head(artifact_id), write)
        except NotFound:
            logger.exception("brain pages: artifact %s is gone", artifact_id)
            self.failed += 1
            return None
        return self.head(artifact_id) if written is not None else None

    def head(self, artifact_id: str) -> int:
        return int((self.artifacts.repo.get(artifact_id) or {}).get("head_version") or 0)

    def trash(self, artifact_id: str) -> bool:
        try:
            moved = self.artifacts.trash_result(actor=self.actor, artifact_id=artifact_id)
        except NotFound:
            return True
        except ArtifactError:
            logger.exception("brain pages: could not trash %s", artifact_id)
            self.failed += 1
            return False
        if moved.failure is not None:
            logger.warning("brain pages: %s was trashed but its follow-up failed", artifact_id, exc_info=moved.failure)
        if moved.moved:
            self.trashed += 1
        return True

    def share(self, artifact_id: str, audience: Audience) -> bool:
        try:
            self._share(artifact_id, audience)
        except (ArtifactError, ValueError):
            logger.exception("brain pages: could not set the sharing of %s; left unpublished this run", artifact_id)
            self.failed += 1
            return False
        return True

    def _share(self, artifact_id: str, audience: Audience) -> None:
        from app.services.library_sharing import current_share_group_ids, set_shares
        from src.repositories import brain_pages_repo

        repo = self.artifacts.repo
        if (repo.get(artifact_id) or {}).get("instance_audience") != SHARED_AUDIENCE:
            self.artifacts.update_settings(actor=self.actor, artifact_id=artifact_id, instance_audience=SHARED_AUDIENCE)
        changed = brain_pages_repo().set_closed(artifact_id, audience.key == NOBODY.key, closed_before=self.opened)
        with repo.engine.begin() as conn:
            if current_share_group_ids("artifact", artifact_id):
                result = set_shares(
                    resource_type="artifact",
                    resource_id=artifact_id,
                    group_ids=[],
                    actor_id=self.actor["id"],
                    is_admin=True,
                    conn=conn,
                )
                changed = changed or bool(result["removed"])
            for grant in repo.grants_for(artifact_id, conn=conn):
                repo.remove_grant(artifact_id, grant["group_id"], conn=conn)
                changed = True
            if repo.user_grants_for(artifact_id):
                repo.replace_user_grants(conn, artifact_id, {}, actor_id=self.actor["id"])
                changed = True
            if changed:
                repo.bump_share_generation(conn, artifact_id)

    def curate_space(
        self,
        artifact_id: str,
        members: list[tuple[str, str]],
        audience: Audience | None = None,
        audience_covered: frozenset[str] = frozenset(),
    ) -> bool:
        from src.artifacts import spaces
        from src.repositories import artifact_spaces_repo

        from app.artifacts.access import effective_level
        from app.auth.elevation import admin_reach

        rows = self.artifacts.repo.get_many([member_id for member_id, _ in members])
        reader = {**self.actor, "is_admin": admin_reach(self.actor)}
        ordered = sorted(
            (_label(label), str(rows[member_id].get("title") or ""), member_id)
            for member_id, label in members
            if member_id in rows
            and rows[member_id].get("status") != "trashed"
            and (effective_level(reader, rows[member_id]) is not None or member_id in audience_covered)
        )
        if len(ordered) > MAX_SPACE_MEMBERS:
            logger.warning(
                "brain pages: Space %s has %d pages; only the first %d are listed (the Space member limit)",
                artifact_id,
                len(ordered),
                MAX_SPACE_MEMBERS,
            )
            ordered = ordered[:MAX_SPACE_MEMBERS]
        wanted = [{"id": member_id, "group_label": label or None} for label, _, member_id in ordered]
        svc = spaces.service()
        repo = artifact_spaces_repo()
        try:
            if repo.get(artifact_id) is None:
                svc.enable(user=self.actor, artifact_id=artifact_id)
            keep = {row["id"] for row in wanted}
            for row in repo.list_members(artifact_id):
                if row["member_artifact_id"] not in keep:
                    svc.remove_member(
                        user=self.actor, artifact_id=artifact_id, member_artifact_id=row["member_artifact_id"]
                    )
            for attempt in range(2):
                current = svc.curation(
                    user=self.actor, artifact_id=artifact_id, audience=audience, audience_covered=audience_covered
                )
                if _curated(current, wanted):
                    return True
                try:
                    svc.curate(
                        user=self.actor,
                        artifact_id=artifact_id,
                        base_revision=int(current["revision"]),
                        base_incarnation=str(current["incarnation"]),
                        home_mode=INDEX_MODE,
                        index_layout=INDEX_LAYOUT,
                        members=wanted,
                        navigation_enabled=True,
                        audience=audience,
                        audience_covered=audience_covered,
                    )
                except ArtifactError as exc:
                    if exc.code == CURATION_CONFLICT and attempt == 0:
                        logger.info("brain pages: Space %s changed while curating; re-reading it once", artifact_id)
                        continue
                    raise
                return True
        except ArtifactError:
            logger.exception("brain pages: could not curate the Brain space %s", artifact_id)
            self.failed += 1
        return False


def _label(text: str | None) -> str:
    return " ".join(str(text or "").split())[:MAX_LABEL]


def _curated(current: dict, wanted: list[dict]) -> bool:
    return (
        current.get("home_mode") == INDEX_MODE
        and current.get("index_layout") == INDEX_LAYOUT
        and current.get("navigation_enabled") is True
        and not current.get("partial")
        and list(current.get("members") or []) == wanted
    )
