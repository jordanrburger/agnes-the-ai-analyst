from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

from src.artifacts import covers, ids
from src.artifacts.builder import derived_markdown_title, slides_mode
from src.artifacts.editor_editability import REASON_SIZE, editor_editability
from src.artifacts.errors import (
    ArtifactError,
    BaseNotHead,
    EditorDisabled,
    Finalized,
    InsufficientLevel,
    InvalidContent,
    InvalidState,
    NotFound,
    NotMarkdownSource,
    PublishInProgress,
    StaleRevision,
    TooLarge,
    WorkingCopyLimit,
    WorkingCopyNotFound,
)
from src.artifacts.service import ArtifactsService

log = logging.getLogger(__name__)

MODES: tuple[str, ...] = ("document", "slides")
SLIDES_FRONT_MATTER = "---\nagnes:\n  mode: slides\n---\n\n"
MAX_TITLE_CHARS = 500
OMITTED: Any = object()


def switch_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_web_editor"))


def publish_token(working_copy_id: str, revision: int) -> str:
    return f"wc:{working_copy_id}:{int(revision)}"


def encode_cursor(row: dict) -> str:
    raw = json.dumps({"u": row["updated_at"].isoformat(), "i": row["id"]})
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor(cursor: str | None) -> tuple[datetime, str] | None:
    if not cursor:
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
        return datetime.fromisoformat(data["u"]), str(data["i"])
    except (ValueError, KeyError, TypeError):
        raise InvalidContent("the cursor is not valid", hint="use the next_cursor of the previous page") from None


def mode_of(markdown: str) -> str:
    return "slides" if slides_mode(markdown) else "document"


class WorkingCopies:
    def __init__(
        self, repo: Any, artifacts_factory: Callable[[], ArtifactsService], artifact_repo: Any, config: dict
    ) -> None:
        self.repo = repo
        self._artifacts_factory = artifacts_factory
        self._artifacts: ArtifactsService | None = None
        self.artifact_repo = artifact_repo
        self.config = config

    @property
    def artifacts(self) -> ArtifactsService:
        if self._artifacts is None:
            self._artifacts = self._artifacts_factory()
        return self._artifacts

    @staticmethod
    def require_enabled() -> None:
        if not switch_on():
            raise EditorDisabled(
                "the web editor is not enabled on this instance",
                hint="ask an admin to turn on features.artifact_web_editor",
            )

    def _copy_limit(self) -> int:
        limits = self.artifacts.limits
        return min(int(limits["max_html_bytes"]), int(limits["max_working_copy_bytes"]))

    def _check_size(self, markdown: str) -> None:
        limit = self._copy_limit()
        size = len(markdown.encode("utf-8"))
        if size > limit:
            raise TooLarge(
                f"the document is {size} bytes, over the {limit} byte limit",
                hint="split the document, or raise artifacts.limits.max_working_copy_bytes in /admin/server-config",
            )

    def _check_room(self, user_id: str) -> None:
        cap = int(self.artifacts.limits["max_working_copies_per_user"])
        if self.repo.count_for_owner(user_id) >= cap:
            raise WorkingCopyLimit(
                f"you already hold {cap} working copies",
                hint="delete one you no longer need, or ask an admin to raise artifacts.limits.max_working_copies_per_user",
            )

    @staticmethod
    def _check_title(title: str) -> str:
        if not isinstance(title, str):
            raise InvalidContent("the title must be text")
        title = title.strip()
        if len(title) > MAX_TITLE_CHARS:
            raise InvalidContent(f"the title is over {MAX_TITLE_CHARS} characters")
        return title

    @staticmethod
    def _check_mode(mode: Any) -> str:
        if mode not in MODES:
            raise InvalidContent(f"mode must be one of {', '.join(MODES)}")
        return str(mode)

    def owned(self, user_id: str, working_copy_id: str, *, body: bool = False) -> dict:
        row = self.repo.get(working_copy_id) if body else self.repo.get_meta(working_copy_id)
        if row is None or row["owner_user_id"] != user_id:
            raise WorkingCopyNotFound("no such working copy")
        return row

    def readable(self, user: Any, user_id: str, working_copy_id: str, *, body: bool = False) -> dict:
        from app.artifacts.access import effective_level

        row = self.owned(user_id, working_copy_id, body=body)
        if row["artifact_id"] is not None:
            artifact = self.artifact_repo.get(row["artifact_id"])
            if artifact is None or effective_level(user, artifact) is None:
                raise WorkingCopyNotFound("no such working copy")
        return row

    def list_mine(self, user: Any, user_id: str, *, limit: int, cursor: str | None) -> dict:
        from app.artifacts.access import effective_level

        after = decode_cursor(cursor)
        page = limit + 1

        def rows() -> Iterator[dict]:
            position = after
            while True:
                batch = self.repo.list_page(user_id, limit=page, after=position)
                yield from batch
                if len(batch) < page:
                    return
                position = (batch[-1]["updated_at"], batch[-1]["id"])

        data: list[dict] = []
        has_more = False
        for row in rows():
            if len(data) == limit:
                has_more = True
                break
            if row["artifact_id"] is not None:
                artifact = self.artifact_repo.get(row["artifact_id"])
                if artifact is None or effective_level(user, artifact) is None:
                    row = {
                        "id": row["id"],
                        "artifact_id": None,
                        "title": "",
                        "mode": "document",
                        "revision": row["revision"],
                        "base_version": None,
                        "published_revision": None,
                        "published_version": None,
                        "size_bytes": row["size_bytes"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                        "access_lost": True,
                    }
            data.append(row)
        next_cursor = encode_cursor(data[-1]) if has_more and data else None
        return {"data": data, "has_more": has_more, "next_cursor": next_cursor}

    def get(self, user: Any, user_id: str, working_copy_id: str) -> dict:
        return self.readable(user, user_id, working_copy_id, body=True)

    def delete(self, user_id: str, working_copy_id: str, expected_revision: int | None = None) -> dict:
        self.require_enabled()
        row = self.owned(user_id, working_copy_id)
        if not self.repo.delete(working_copy_id, user_id, expected_revision):
            latest = self.repo.get(working_copy_id)
            if latest is None:
                raise WorkingCopyNotFound("no such working copy")
            raise StaleRevision(
                f"the working copy is at revision {latest['revision']}, not {expected_revision}, or was published",
                hint="it was kept",
                extra={"current_revision": latest["revision"]},
            )
        return row

    def _editable_artifact(self, user: Any, artifact_id: str) -> tuple[dict, str]:
        from app.artifacts.access import at_least, effective_level

        artifact = self.artifact_repo.get(artifact_id)
        level = effective_level(user, artifact) if artifact else None
        if artifact is None or level is None:
            raise NotFound("no such artifact")
        if artifact["status"] == "final":
            raise Finalized(
                "this artifact is final: versions and content are frozen",
                hint="reopen it as a draft to edit it",
            )
        if artifact["status"] == "trashed":
            raise InvalidState("this artifact is in the bin", hint="restore it first")
        if not at_least(level, "manage"):
            raise InsufficientLevel(
                "only an Editor publishes versions of this artifact",
                hint="send a document comment instead",
            )
        return artifact, level

    def _seed_version(self, artifact: dict) -> tuple[dict, bool]:
        versions = self.artifact_repo.list_versions(artifact["id"], states=("live",))
        if not versions:
            raise NotFound("this artifact has no live version")
        newest = max(versions, key=lambda v: int(v["number"]))
        pinned = artifact.get("head_mode") == "pinned"
        if pinned or artifact.get("head_version") is None:
            return newest, pinned
        head = next((v for v in versions if int(v["number"]) == int(artifact["head_version"])), newest)
        return head, False

    def edit_route(self, user_id: str, artifact: dict) -> tuple[str, str | None, Any]:
        existing = self.repo.get_for_artifact(artifact["id"], user_id)
        if existing is not None:
            route, reason = self._route_for(str(existing.get("markdown") or ""))
            return route, reason, self._unpublished_at(existing)
        try:
            version, _ = self._seed_version(artifact)
        except NotFound:
            return "none", None, None
        if version.get("source_type") != "markdown":
            return "agnes", None, None
        stored = self.artifacts.read_source(artifact["id"], int(version["number"]))
        if stored is None:
            return "agnes", None, None
        return (*self._route_for(stored[1]), None)

    @staticmethod
    def _unpublished_at(row: dict) -> Any:
        published = row.get("published_revision")
        if int(row["revision"]) <= int(published if published is not None else 1):
            return None
        return row.get("updated_at")

    def _route_for(self, markdown: str) -> tuple[str, str | None]:
        try:
            self._check_size(markdown)
        except TooLarge:
            return "agnes", REASON_SIZE
        editable, reason = editor_editability(markdown)
        return ("editor" if editable else "agnes"), reason

    def _adopt_lost_receipt(self, user_id: str, artifact_id: str) -> dict | None:
        unlinked = {row["id"] for row in self.repo.list_unlinked(user_id)}
        if not unlinked:
            return None
        for version in self.artifact_repo.list_versions(artifact_id, states=("live",)):
            parts = str(version.get("publish_token") or "").split(":")
            if len(parts) != 3 or parts[0] != "wc" or parts[1] not in unlinked:
                continue
            try:
                revision = int(parts[2])
            except ValueError:
                continue
            self.repo.record_publish(
                parts[1], user_id, revision=revision, version=int(version["number"]), artifact_id=artifact_id
            )
            return self.repo.get_for_artifact(artifact_id, user_id)
        return None

    def create(
        self, user: Any, user_id: str, *, artifact_id: str | None, title: str | None, mode: str | None
    ) -> tuple[dict, bool, bool]:
        self.require_enabled()
        with self.repo.owner_lock(user_id):
            return self._create_locked(user, user_id, artifact_id=artifact_id, title=title, mode=mode)

    def _create_locked(
        self, user: Any, user_id: str, *, artifact_id: str | None, title: str | None, mode: str | None
    ) -> tuple[dict, bool, bool]:
        if artifact_id is None:
            self._check_room(user_id)
            chosen = self._check_mode(mode or "document")
            clean = self._check_title(title or "")
            markdown = SLIDES_FRONT_MATTER if chosen == "slides" else ""
            row = self.repo.create(
                working_copy_id=ids.new_id(),
                owner_user_id=user_id,
                artifact_id=None,
                title=clean,
                markdown=markdown,
                mode=chosen,
                base_version=None,
            )
            return row, True, False
        artifact, _level = self._editable_artifact(user, artifact_id)
        existing = self.repo.get_for_artifact(artifact_id, user_id)
        if existing is not None:
            return existing, False, artifact.get("head_mode") == "pinned"
        adopted = self._adopt_lost_receipt(user_id, artifact_id)
        if adopted is not None:
            return adopted, False, artifact.get("head_mode") == "pinned"
        self._check_room(user_id)
        version, pinned = self._seed_version(artifact)
        if version.get("source_type") != "markdown":
            raise NotMarkdownSource(
                "this artifact is not written in Markdown, so it cannot be opened in the editor",
                hint="edit it with Agnes instead",
            )
        stored = self.artifacts.read_source(artifact_id, int(version["number"]))
        if stored is None:
            raise NotMarkdownSource("the Markdown source of this version is missing")
        source = stored[1]
        self._check_size(source)
        row = self.repo.create(
            working_copy_id=ids.new_id(),
            owner_user_id=user_id,
            artifact_id=artifact_id,
            title=artifact["title"],
            markdown=source,
            mode=mode_of(source),
            base_version=int(version["number"]),
        )
        if row is None:
            existing = self.repo.get_for_artifact(artifact_id, user_id)
            if existing is None:
                raise WorkingCopyNotFound("no such working copy")
            return existing, False, pinned
        return row, True, pinned

    def update(
        self,
        user: Any,
        user_id: str,
        working_copy_id: str,
        *,
        markdown: str,
        title: str,
        expected_revision: int,
    ) -> dict:
        self.require_enabled()
        self.readable(user, user_id, working_copy_id)
        if not isinstance(markdown, str):
            raise InvalidContent("markdown must be text")
        self._check_size(markdown)
        clean = self._check_title(title)
        updated = self.repo.update_if_revision(
            working_copy_id,
            user_id,
            expected_revision=int(expected_revision),
            title=clean,
            markdown=markdown,
            mode=mode_of(markdown),
        )
        if updated is None:
            latest = self.readable(user, user_id, working_copy_id)
            raise StaleRevision(
                f"the working copy is at revision {latest['revision']}, not {expected_revision}",
                hint="reload the working copy and re-apply your change",
                extra={"current_revision": latest["revision"]},
            )
        return updated

    def _receipt(self, user_id: str, row: dict, revision: int, version: dict) -> dict:
        if version["state"] != "live":
            raise PublishInProgress(
                "an earlier publish of this revision has not finished",
                hint="retry in a few seconds, or edit the document, which lets you publish it again",
            )
        recorded = self.repo.record_publish(
            row["id"], user_id, revision=revision, version=int(version["number"]), artifact_id=version["artifact_id"]
        )
        current = recorded or self.repo.get(row["id"]) or row
        artifact = self.artifact_repo.get(version["artifact_id"]) or {}
        return {
            "working_copy": current,
            "artifact": artifact,
            "version": version,
            "pinned": artifact.get("head_mode") == "pinned",
        }

    def publish(
        self,
        user: Any,
        user_id: str,
        working_copy_id: str,
        *,
        revision: int,
        summary: Any = OMITTED,
        keywords: Any = OMITTED,
        snapshot_cover: Any = None,
    ) -> dict:
        self.require_enabled()
        row = self.readable(user, user_id, working_copy_id)
        token = publish_token(working_copy_id, revision)
        with self.repo.publish_lock(working_copy_id) as held:
            if not held:
                raise PublishInProgress("this working copy is being published", hint="retry in a few seconds")
            prior = self.artifact_repo.find_version_by_publish_token(token)
            if prior is not None:
                return self._receipt(user_id, row, revision, prior)
            self._reconcile(user, user_id, self.readable(user, user_id, working_copy_id))
            row = self.readable(user, user_id, working_copy_id, body=True)
            if int(row["revision"]) != int(revision):
                raise StaleRevision(
                    f"the working copy is at revision {row['revision']}, not {revision}",
                    hint="save and publish the current revision",
                    extra={"current_revision": row["revision"]},
                )
            if not row["markdown"].strip():
                raise InvalidContent("the document is empty", hint="write something before publishing")
            self._check_size(row["markdown"])
            snapshot, rejected = covers.normalize_snapshot(snapshot_cover)
            if rejected:
                log.warning(
                    "working copy %s revision %s: snapshot cover discarded (%s)", working_copy_id, revision, rejected
                )
            try:
                version = self._publish_row(user, user_id, row, token, summary, keywords, snapshot)
            except ArtifactError:
                prior = self.artifact_repo.find_version_by_publish_token(token)
                if prior is not None:
                    return self._receipt(user_id, row, revision, prior)
                raise
            return self._receipt(user_id, row, revision, version)

    def _reconcile(self, user: Any, user_id: str, row: dict) -> dict:
        published = row["published_revision"]
        newest: tuple[int, dict] | None = None
        for version in self.artifact_repo.list_live_versions_by_token_prefix(f"wc:{row['id']}:"):
            try:
                number = int(str(version["publish_token"]).rsplit(":", 1)[1])
            except (IndexError, ValueError):
                continue
            if published is not None and number <= int(published):
                continue
            if newest is None or number > newest[0]:
                newest = (number, version)
        if newest is None:
            return row
        number, version = newest
        self.repo.record_publish(
            row["id"], user_id, revision=number, version=int(version["number"]), artifact_id=version["artifact_id"]
        )
        return self.readable(user, user_id, row["id"])

    def _publish_row(
        self,
        user: Any,
        user_id: str,
        row: dict,
        token: str,
        summary: Any,
        keywords: Any,
        snapshot: covers.NormalizedCover | None = None,
    ) -> dict:
        markdown = row["markdown"]
        actor = {"id": user_id, "agent_id": None}
        if row["artifact_id"] is None:
            cfg = self.config
            self.artifacts.create(
                actor=actor,
                title=row["title"] or None,
                content={"markdown": markdown},
                visibility=cfg["default_visibility"],
                instance_audience="shared",
                reader_menu=cfg["reader_menu_default"],
                password=None,
                design_system_ref=None,
                summary=None if summary is OMITTED else summary,
                keywords=None if keywords is OMITTED else keywords,
                publish_token=token,
                snapshot_cover=snapshot,
            )
            version = self.artifact_repo.find_version_by_publish_token(token)
            if version is None:
                raise NotFound("the published version is missing")
            return version
        artifact, level = self._editable_artifact(user, row["artifact_id"])
        base_number = row["base_version"]
        base = self.artifact_repo.get_version(artifact["id"], int(base_number)) if base_number is not None else None
        if base is None:
            newest = self._newest_live(artifact["id"])
            raise BaseNotHead(
                f"the version this working copy was taken from (v{base_number}) no longer exists",
                hint="open the newest version and choose how to carry your changes over",
                extra={"head_version": newest["number"], "base_version": base_number, "base_deleted": True},
            )
        stored_base = self.artifacts.read_source(artifact["id"], int(base_number))
        was_slides = slides_mode(stored_base[1] if stored_base else "")
        use_summary = base.get("summary") if summary is OMITTED else summary
        use_keywords = None if keywords is OMITTED else keywords
        title = row["title"].strip()
        try:
            written = self.artifacts.submit_version(
                actor={**actor, "level": level},
                artifact_id=artifact["id"],
                content={"markdown": markdown},
                note=None,
                base_version=int(base_number),
                title=page_title(markdown, title, artifact["title"]),
                design_system_ref=None,
                summary=use_summary,
                keywords=use_keywords,
                require_head=True,
                publish_token=token,
                snapshot_cover=snapshot,
            )
        except BaseNotHead:
            if self._reserved_ahead(artifact["id"]):
                raise self._in_flight() from None
            raise
        now_slides = slides_mode(markdown)
        served = self.artifact_repo.get(artifact["id"]) or {}
        if now_slides != was_slides and served.get("head_version") == written.get("number"):
            try:
                self.artifacts.update_settings(
                    actor={**actor, "level": level},
                    artifact_id=artifact["id"],
                    presentation="start" if now_slides else "available",
                )
            except ArtifactError:
                log.exception("working copy %s: presentation setting not updated after publish", row["id"])
        return written

    def _reserved_ahead(self, artifact_id: str) -> bool:
        listed = self.artifact_repo.list_versions(artifact_id, states=("live", "reserved"))
        live = [int(v["number"]) for v in listed if v["state"] == "live"]
        numbers = [int(v["number"]) for v in listed]
        return bool(numbers) and max(numbers) > (max(live) if live else 0)

    @staticmethod
    def _in_flight() -> PublishInProgress:
        return PublishInProgress("someone is publishing this artifact right now", hint="try again in a moment")

    def _newest_live(self, artifact_id: str) -> dict:
        versions = self.artifact_repo.list_versions(artifact_id, states=("live",))
        if not versions:
            raise NotFound("this artifact has no live version")
        return max(versions, key=lambda v: int(v["number"]))

    def rebase(
        self,
        user: Any,
        user_id: str,
        working_copy_id: str,
        *,
        to_version: int,
        expected_revision: int,
        markdown: Any = OMITTED,
        title: Any = OMITTED,
    ) -> dict:
        self.require_enabled()
        row = self.readable(user, user_id, working_copy_id)
        if row["artifact_id"] is None:
            raise InvalidState(
                "this working copy has not been published yet, so there is no newer version to move onto",
                hint="publish it first",
            )
        artifact, _level = self._editable_artifact(user, row["artifact_id"])
        newest = self._newest_live(artifact["id"])
        if self._reserved_ahead(artifact["id"]):
            raise self._in_flight()
        if int(to_version) != int(newest["number"]):
            raise BaseNotHead(
                f"v{newest['number']} is the newest version, not v{to_version}",
                hint="load the newest version again and choose how to carry your changes over",
                extra={"head_version": int(newest["number"]), "base_version": row["base_version"]},
            )
        new_markdown: str | None = None
        new_mode: str | None = None
        if markdown is not OMITTED:
            if not isinstance(markdown, str):
                raise InvalidContent("markdown must be text")
            self._check_size(markdown)
            new_markdown = markdown
            new_mode = mode_of(markdown)
        new_title: str | None = None
        if title is not OMITTED:
            new_title = self._check_title(title)
        updated = self.repo.rebase_if_revision(
            working_copy_id,
            user_id,
            expected_revision=int(expected_revision),
            base_version=int(newest["number"]),
            title=new_title,
            markdown=new_markdown,
            mode=new_mode,
        )
        if updated is None:
            latest = self.readable(user, user_id, working_copy_id)
            raise StaleRevision(
                f"the working copy is at revision {latest['revision']}, not {expected_revision}",
                hint="reload the working copy and choose again",
                extra={"current_revision": latest["revision"]},
            )
        return updated

    def preview_source(self, user: Any, user_id: str, working_copy_id: str, revision: int) -> dict:
        self.require_enabled()
        row = self.readable(user, user_id, working_copy_id)
        if int(row["revision"]) != int(revision):
            raise StaleRevision(
                f"the working copy is at revision {row['revision']}, not {revision}",
                hint="save, then preview the current revision",
                extra={"current_revision": row["revision"]},
            )
        return row


def page_title(markdown: str, title: str, artifact_title: str | None) -> str | None:
    title = (title or "").strip()
    if not title:
        return None
    if title != artifact_title or derived_markdown_title(markdown) is None:
        return title
    return None


def working_copies() -> WorkingCopies:
    from app.instance_config import artifacts_config
    from src.artifacts.service import service
    from src.repositories import artifact_working_copies_repo, artifacts_repo

    return WorkingCopies(artifact_working_copies_repo(), service, artifacts_repo(), artifacts_config())


__all__ = ["OMITTED", "page_title", "WorkingCopies", "mode_of", "publish_token", "switch_on", "working_copies"]
