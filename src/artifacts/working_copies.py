from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from src.artifacts import asset_refs, covers, ids
from src.artifacts.builder import derived_markdown_title, slides_mode
from src.artifacts.editor_editability import REASON_SIZE, editor_editability
from src.artifacts.embeds import carried_embed_flags, publish_notices
from src.artifacts.errors import (
    ArtifactError,
    BaseNotHead,
    DocumentPublishing,
    EditorDisabled,
    Finalized,
    InsufficientLevel,
    InvalidContent,
    InvalidState,
    NotFound,
    NotMarkdownSource,
    PublishInProgress,
    StaleRevision,
    StoreUnavailable,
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
HOME_PAGE = "home"
MAX_PAGE_ID_CHARS = 200
DEFAULT_PAGE_TITLE = "Untitled page"
PENDING_OUTCOMES: tuple[str, ...] = ("published", "reconciled")


def normalize_page_id(value: Any, artifact_id: str | None = None) -> str | None:
    if value is None or value == HOME_PAGE:
        return None
    if not isinstance(value, str) or not value or len(value) > MAX_PAGE_ID_CHARS:
        raise InvalidContent("page_id must be the id of a page, or home")
    if artifact_id is not None:
        from src.artifacts.pages import resolve_page

        ref = resolve_page(artifact_id, value, verify=False)
        if ref.is_home:
            return None
        try:
            return resolve_page(artifact_id, value).storage_page_id
        except NotFound:
            return value
    return value


def pages_switch_on() -> bool:
    from app.artifacts.knowledge import enabled

    return enabled()


def switch_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_web_editor"))


def publish_token(working_copy_id: str, revision: int) -> str:
    return f"wc:{working_copy_id}:{int(revision)}"


def encode_cursor(row: dict) -> str:
    raw = json.dumps({"u": row["updated_at"].isoformat(), "i": row["id"]})
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def encode_html_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"h": offset}).encode("utf-8")).decode("ascii")


def decode_list_cursor(cursor: str | None) -> tuple[int, tuple[datetime, str] | None]:
    if not cursor:
        return 0, None
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
        if "h" in data:
            offset = int(data["h"])
            if offset < 0:
                raise ValueError(offset)
            return offset, None
        return 0, (datetime.fromisoformat(data["u"]), str(data["i"]))
    except (ValueError, KeyError, TypeError):
        raise InvalidContent("the cursor is not valid", hint="use the next_cursor of the previous page") from None


def mode_of(markdown: str) -> str:
    return "slides" if slides_mode(markdown) else "document"


def page_seed(title: str) -> str:
    return f"# {' '.join(title.split())}\n"


def revision_of_token(token: Any) -> int | None:
    try:
        return int(str(token).rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return None


class WorkingCopies:
    def __init__(
        self,
        repo: Any,
        artifacts_factory: Callable[[], ArtifactsService],
        artifact_repo: Any,
        config: dict,
        pages_repo: Any = None,
    ) -> None:
        self.repo = repo
        self._pages_repo = pages_repo
        self._artifacts_factory = artifacts_factory
        self._artifacts: ArtifactsService | None = None
        self.artifact_repo = artifact_repo
        self.config = config

    @property
    def artifacts(self) -> ArtifactsService:
        if self._artifacts is None:
            self._artifacts = self._artifacts_factory()
        return self._artifacts

    @property
    def pages_repo(self) -> Any:
        if self._pages_repo is None:
            from src.repositories import artifact_pages_repo

            self._pages_repo = artifact_pages_repo()
        return self._pages_repo

    @staticmethod
    def require_pages_enabled() -> None:
        if not pages_switch_on():
            raise ArtifactError(
                "artifact_knowledge_spaces_disabled",
                404,
                "pages are not enabled on this instance",
                hint="your draft is kept; ask an admin to turn on features.artifact_knowledge_spaces",
            )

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
            limits = self.artifacts.limits
            setting = (
                "max_working_copy_bytes"
                if int(limits["max_working_copy_bytes"]) < int(limits["max_html_bytes"])
                else "max_html_bytes"
            )
            raise TooLarge(
                f"the document is {size} bytes, over the {limit} byte limit",
                hint=f"split the document, or ask an admin to raise artifacts.limits.{setting} in /admin/server-config",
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
        if row.get("parent_working_copy_id") is not None:
            self._pending_root(user, row)
        return row

    def _pending_root(self, user: Any, row: dict) -> dict:
        from app.artifacts.access import at_least, effective_level

        root = self.repo.get_meta(row["parent_working_copy_id"])
        if (
            root is None
            or root["owner_user_id"] != row["owner_user_id"]
            or root.get("parent_working_copy_id") is not None
            or root.get("page_id") is not None
        ):
            raise WorkingCopyNotFound("no such working copy")
        if root["artifact_id"] is not None:
            artifact = self.artifact_repo.get(root["artifact_id"])
            level = effective_level(user, artifact) if artifact else None
            if level is None or not at_least(level, "manage"):
                raise WorkingCopyNotFound("no such working copy")
        return root

    def _page_row(self, artifact_id: str, page_id: str) -> dict:
        return self._check_page(self.pages_repo.get(artifact_id, page_id))

    @staticmethod
    def _check_page(page: dict | None) -> dict:
        if page is None or page["head_version"] is None:
            raise NotFound("no such page")
        if page["trashed_at"] is not None:
            raise InvalidState("this page is in the bin", hint="restore the page; your draft is kept")
        return page

    def operable(self, user: Any, row: dict) -> dict:
        if row.get("parent_working_copy_id") is not None:
            self.require_pages_enabled()
            root = self._pending_root(user, row)
            if root["artifact_id"] is not None:
                self._editable_artifact(user, root["artifact_id"])
            return row
        if row.get("page_id") is None:
            return row
        self.require_pages_enabled()
        if row.get("artifact_id") is None:
            raise NotFound("no such page")
        self._editable_artifact(user, row["artifact_id"])
        self._page_row(row["artifact_id"], row["page_id"])
        return row

    def blocked(self, user: Any, row: dict) -> dict | None:
        try:
            self.operable(user, row)
        except ArtifactError as exc:
            return {"code": exc.code, "message": exc.message}
        return None

    def list_mine(self, user: Any, user_id: str, *, limit: int, cursor: str | None) -> dict:
        from app.artifacts.access import effective_level

        html_from, after = decode_list_cursor(cursor)
        html: list[dict] = []
        if after is None:
            found = self._html_changes(user, user_id, html_from + limit + 1)
            html = found[html_from : html_from + limit]
            if len(found) > html_from + limit or (
                len(html) == limit and self.repo.list_page(user_id, limit=1, after=None)
            ):
                return {"data": html, "has_more": True, "next_cursor": encode_html_cursor(html_from + len(html))}
            limit -= len(html)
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
                        "page_id": None,
                        "parent_working_copy_id": None,
                        "position": None,
                        "planned_page_id": None,
                        "artifact_title": None,
                        "title": "",
                        "mode": "document",
                        "revision": row["revision"],
                        "base_version": None,
                        "published_revision": None,
                        "published_version": None,
                        "size_bytes": row["size_bytes"],
                        "pending_pages": 0,
                        "pending_pages_updated_at": None,
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                        "access_lost": True,
                    }
                else:
                    row = {**row, "artifact_title": artifact["title"]}
            else:
                row = {**row, "artifact_title": None}
            data.append(row)
        next_cursor = encode_cursor(data[-1]) if has_more and data else None
        return {"data": html + data, "has_more": has_more, "next_cursor": next_cursor}

    def _html_changes(self, user: Any, user_id: str, limit: int) -> list[dict]:
        from src.artifacts.html_working_copies import HtmlWorkingCopies
        from src.repositories import RequiresPostgresBackend

        if limit < 1:
            return []
        try:
            return HtmlWorkingCopies(self.artifacts).changed_for(user, user_id, limit)
        except RequiresPostgresBackend:
            return []
        except Exception:
            log.warning("listing HTML unpublished changes for %s failed", user_id, exc_info=True)
            return []

    def get(self, user: Any, user_id: str, working_copy_id: str) -> dict:
        return self.readable(user, user_id, working_copy_id, body=True)

    def draft_context(self, user_id: str, row: dict) -> dict:
        if row.get("parent_working_copy_id") is not None:
            root = self.repo.get_meta(row["parent_working_copy_id"])
            return {
                "parent_title": None if root is None else root["title"],
                "draft_pages": self.repo.draft_pages(row["parent_working_copy_id"], user_id),
            }
        if row.get("page_id") is None:
            return {"parent_title": None, "draft_pages": self.repo.draft_pages(row["id"], user_id)}
        return {"parent_title": None, "draft_pages": []}

    def delete(self, user_id: str, working_copy_id: str, expected_revision: int | None = None) -> dict:
        self.require_enabled()
        return self._in_document(
            user_id, working_copy_id, lambda: self._delete(user_id, working_copy_id, expected_revision)
        )

    def _lock_target(self, meta: dict) -> str | None:
        if meta.get("parent_working_copy_id") is not None:
            return str(meta["parent_working_copy_id"])
        if meta.get("page_id") is None and (meta["artifact_id"] is None or self.repo.count_children(meta["id"]) > 0):
            return str(meta["id"])
        return None

    def _in_document(self, user_id: str, working_copy_id: str, work: Callable[[], Any]) -> Any:
        for _attempt in range(2):
            target = self._lock_target(self.owned(user_id, working_copy_id))
            if target is None:
                return work()
            with self.repo.document_lock(target) as held:
                if not held:
                    raise self._busy()
                if self._lock_target(self.owned(user_id, working_copy_id)) == target:
                    return work()
        raise self._busy()

    @staticmethod
    def _busy() -> DocumentPublishing:
        return DocumentPublishing(
            "this document is being published right now",
            hint="your text is kept; retry in a few seconds",
        )

    def _delete(self, user_id: str, working_copy_id: str, expected_revision: int | None) -> dict:
        row = self.owned(user_id, working_copy_id)
        discarded = len(self.repo.draft_pages(working_copy_id, user_id)) if row.get("page_id") is None else 0
        if not self.repo.delete(working_copy_id, user_id, expected_revision):
            latest = self.repo.get(working_copy_id)
            if latest is None:
                raise WorkingCopyNotFound("no such working copy")
            raise StaleRevision(
                f"the working copy is at revision {latest['revision']}, not {expected_revision}, or was published",
                hint="it was kept",
                extra={"current_revision": latest["revision"]},
            )
        return {**row, "discarded_pages": discarded}

    def _editable_artifact(self, user: Any, artifact_id: str) -> tuple[dict, str]:
        return self._check_editable(user, self.artifact_repo.get(artifact_id))

    def page_guard(self, user: Any, row: dict) -> Callable[[Connection], None] | None:
        if row.get("parent_working_copy_id") is not None:

            def check_pending(conn: Connection) -> None:
                self.require_pages_enabled()
                root = self._pending_root(user, row)
                if root["artifact_id"] is not None:
                    self._check_editable(user, self.artifact_repo.get_in(conn, root["artifact_id"], for_share=True))

            return check_pending
        if row.get("page_id") is None:
            return None

        def check(conn: Connection) -> None:
            if row.get("artifact_id") is None:
                raise NotFound("no such page")
            artifact = self.artifact_repo.get_in(conn, row["artifact_id"], for_share=True)
            page = self.pages_repo.get(row["artifact_id"], row["page_id"], conn=conn, share=True)
            self.require_pages_enabled()
            self._check_editable(user, artifact)
            self._check_page(page)

        return check

    @staticmethod
    def _check_editable(user: Any, artifact: dict | None) -> tuple[dict, str]:
        from app.artifacts.access import at_least, effective_level
        from app.switches import switch_value

        level = effective_level(user, artifact) if artifact else None
        if artifact is None or level is None:
            raise NotFound("no such artifact")
        if artifact["status"] == "final" and not switch_value("artifact_settings_redesign"):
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

    def edit_route(self, user_id: str, artifact: dict, page_id: str | None = None) -> tuple[str, str | None, Any]:
        if artifact.get("content_kind") == "sheet":
            return "sheet", None, None
        page_id = normalize_page_id(page_id, artifact["id"])
        if page_id is not None:
            _page, closed = self._page_gate(artifact["id"], page_id)
            if closed is not None:
                return (*closed, None)
        existing = self.repo.get_for_artifact(artifact["id"], user_id, page_id)
        if existing is not None:
            route, reason = self._route_for(str(existing.get("markdown") or ""))
            at = self._unpublished_at(existing)
            if at is not None and page_id is None and self._matches_base(artifact["id"], existing):
                at = None
            return route, reason, at
        if page_id is not None:
            return (*self._page_edit_route(artifact["id"], page_id), None)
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

    def _matches_base(self, artifact_id: str, row: dict) -> bool:
        from src.artifacts import html_working_copies

        base = row.get("base_version")
        if base is None or not html_working_copies.enabled():
            return False
        try:
            newest = self._newest_live(artifact_id)
        except NotFound:
            return False
        if int(base) != int(newest["number"]):
            return False
        try:
            stored = self.artifacts.read_source(artifact_id, int(base))
        except (ArtifactError, OSError):
            return False
        return stored is not None and stored[1] == str(row.get("markdown") or "")

    @staticmethod
    def _unpublished_at(row: dict) -> Any:
        published = row.get("published_revision")
        if int(row["revision"]) <= int(published if published is not None else 1):
            return None
        return row.get("updated_at")

    def _page_gate(self, artifact_id: str, page_id: str) -> tuple[dict | None, tuple[str, str | None] | None]:
        if not pages_switch_on():
            return None, ("none", None)
        try:
            return self._page_row(artifact_id, page_id), None
        except ArtifactError:
            return None, ("none", None)

    def _page_edit_route(self, artifact_id: str, page_id: str) -> tuple[str, str | None]:
        page, closed = self._page_gate(artifact_id, page_id)
        if page is None:
            return closed or ("none", None)
        version = self.pages_repo.version(page_id, int(page["head_version"]))
        if version is None:
            return "none", None
        if version.get("source_type") != "markdown":
            return "agnes", None
        source = self._page_source(version)
        if source is None:
            return "agnes", None
        return self._route_for(source)

    def _page_source(self, version: dict) -> str | None:
        raw = self.artifacts.store.get_bytes(version["source_key"])
        return None if raw is None else raw.decode("utf-8")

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
            return self.repo.get_for_artifact(artifact_id, user_id, None)
        return None

    def create(
        self,
        user: Any,
        user_id: str,
        *,
        artifact_id: str | None,
        title: str | None,
        mode: str | None,
        page_id: str | None = None,
        parent_working_copy_id: str | None = None,
    ) -> tuple[dict, bool, bool]:
        self.require_enabled()
        if parent_working_copy_id is not None:
            if artifact_id is not None or page_id is not None or mode is not None:
                raise InvalidContent("a page of a new document takes only its document and a title")
            self.require_pages_enabled()
            with self.repo.owner_lock(user_id):
                return self._create_child_locked(user_id, parent_working_copy_id, title)
        target = normalize_page_id(page_id, artifact_id)
        if target is not None and artifact_id is None:
            raise InvalidContent("page_id needs an artifact_id")
        with self.repo.owner_lock(user_id):
            return self._create_locked(user, user_id, artifact_id=artifact_id, title=title, mode=mode, page_id=target)

    def _max_draft_pages(self) -> int:
        return int(self.artifacts.limits["max_pages_per_new_document"])

    def _create_child_locked(self, user_id: str, parent_id: str, title: str | None) -> tuple[dict, bool, bool]:
        with self.repo.document_lock(parent_id) as held:
            if not held:
                raise self._busy()
            self.require_enabled()
            self.require_pages_enabled()
            root = self.owned(user_id, parent_id)
            if (
                root.get("parent_working_copy_id") is not None
                or root.get("page_id") is not None
                or root["artifact_id"] is not None
            ):
                raise InvalidState(
                    "pages can be added only to a document that has not been published yet",
                    hint="publish the document, then add pages to it from its page",
                )
            clean = DEFAULT_PAGE_TITLE if title is None else self._check_title(title)
            if not clean:
                raise InvalidContent("the title of a page must not be empty", hint="leave it out for Untitled page")
            cap = self._max_draft_pages()
            if self.repo.count_children(parent_id) >= cap:
                raise WorkingCopyLimit(
                    f"this document already holds {cap} draft pages",
                    hint="publish the document or discard a page, or ask an admin to raise "
                    "artifacts.limits.max_pages_per_new_document",
                )
            self._check_room(user_id)
            markdown = page_seed(clean)
            self._check_size(markdown)
            try:
                row = self.repo.create_child(
                    working_copy_id=ids.new_id(),
                    owner_user_id=user_id,
                    parent_working_copy_id=parent_id,
                    planned_page_id="ap_" + uuid4().hex,
                    title=clean,
                    markdown=markdown,
                )
            except IntegrityError:
                raise WorkingCopyNotFound("no such working copy") from None
            if row is None:
                raise WorkingCopyNotFound("no such working copy")
            return row, True, False

    def _create_page_locked(self, user: Any, user_id: str, artifact_id: str, page_id: str) -> tuple[dict, bool, bool]:
        self.require_pages_enabled()
        self._editable_artifact(user, artifact_id)
        page = self._page_row(artifact_id, page_id)
        existing = self.repo.get_for_artifact(artifact_id, user_id, page_id)
        if existing is not None:
            return existing, False, False
        pending = self.repo.pending_child_for_page(user_id, page_id)
        if pending is not None:
            return self._attach_pending_for_open(user, user_id, pending, artifact_id, page_id), False, False
        self._check_room(user_id)
        version = self.pages_repo.version(page_id, int(page["head_version"]))
        if version is None:
            raise NotFound("this page has no live version")
        handoff = {"artifact_id": artifact_id, "page_id": page_id}
        if version.get("source_type") != "markdown":
            raise NotMarkdownSource(
                "this page is not written in Markdown, so it cannot be opened in the editor",
                hint="edit it with Agnes instead",
                extra=handoff,
            )
        source = self._page_source(version)
        if source is None:
            raise NotMarkdownSource("the Markdown source of this page is missing", extra=handoff)
        self._check_size(source)
        route, reason = self._route_for(source)
        if route != "editor":
            raise NotMarkdownSource(
                "this page uses something the editor cannot keep intact, so it cannot be opened in the editor",
                hint="edit it with Agnes instead",
                extra={**handoff, "reason": reason},
            )
        row = self.repo.create(
            working_copy_id=ids.new_id(),
            owner_user_id=user_id,
            artifact_id=artifact_id,
            page_id=page_id,
            title=page["title"],
            markdown=source,
            mode=mode_of(source),
            base_version=int(version["number"]),
        )
        if row is None:
            existing = self.repo.get_for_artifact(artifact_id, user_id, page_id)
            if existing is None:
                raise WorkingCopyNotFound("no such working copy")
            return existing, False, False
        return row, True, False

    def _attach_pending_for_open(self, user: Any, user_id: str, pending: dict, artifact_id: str, page_id: str) -> dict:
        root_id = str(pending["parent_working_copy_id"])
        with self.repo.document_lock(root_id) as held:
            if not held:
                raise self._busy()
            current = self.repo.get(pending["id"])
            if current is not None and current.get("parent_working_copy_id") == root_id:
                outcome = self._reconcile_child(user, user_id, root_id, current, artifact_id)
                if outcome is None or outcome["receipt"] is None:
                    raise ArtifactError(
                        "planned_page_conflict",
                        409,
                        "this page belongs to a draft page that is not published yet",
                        hint="publish the document, then open the page",
                    )
            existing = self.repo.get_for_artifact(artifact_id, user_id, page_id)
            if existing is None:
                raise WorkingCopyNotFound("no such working copy")
            return existing

    def _create_locked(
        self,
        user: Any,
        user_id: str,
        *,
        artifact_id: str | None,
        title: str | None,
        mode: str | None,
        page_id: str | None = None,
    ) -> tuple[dict, bool, bool]:
        if artifact_id is not None and page_id is not None:
            return self._create_page_locked(user, user_id, artifact_id, page_id)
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
        existing = self.repo.get_for_artifact(artifact_id, user_id, None)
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
                extra={"artifact_id": artifact_id, "page_id": None},
            )
        stored = self.artifacts.read_source(artifact_id, int(version["number"]))
        if stored is None:
            raise NotMarkdownSource(
                "the Markdown source of this version is missing", extra={"artifact_id": artifact_id, "page_id": None}
            )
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
            existing = self.repo.get_for_artifact(artifact_id, user_id, None)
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
        return self._in_document(
            user_id,
            working_copy_id,
            lambda: self._update(
                user, user_id, working_copy_id, markdown=markdown, title=title, expected_revision=expected_revision
            ),
        )

    def _update(
        self,
        user: Any,
        user_id: str,
        working_copy_id: str,
        *,
        markdown: str,
        title: str,
        expected_revision: int,
    ) -> dict:
        row = self.operable(user, self.readable(user, user_id, working_copy_id))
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
            guard=self.page_guard(user, row),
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
        page_id = row.get("page_id")
        page = self.pages_repo.get(version["artifact_id"], page_id) if page_id else None
        return {
            "working_copy": current,
            "artifact": artifact,
            "version": version,
            "page": page,
            "page_id": page_id,
            "pinned": False if page_id else artifact.get("head_mode") == "pinned",
        }

    def published_body(self, result: dict) -> dict:
        from src.artifacts.spaces import reader_enabled
        from src.artifacts.service import reader_urls_for

        artifact, version, page = result["artifact"], result["version"], result.get("page")
        base = (reader_urls_for(artifact, self.config) if artifact else {}).get("url")
        if page is None:
            url, head = base, artifact.get("head_version")
        else:
            url = f"{base}/pages/{page['id']}" if base and reader_enabled() else None
            head = page.get("head_version")
        return {
            "artifact_id": version["artifact_id"],
            "page_id": result.get("page_id"),
            "version": int(version["number"]),
            "url": url,
            "share_id": artifact.get("share_id"),
            "head_version": head,
            "pinned": result["pinned"],
        }

    def publish_body(self, result: dict) -> dict:
        home = self.published_body(result)
        pages = []
        written = [result["version"]]
        for page in result.get("pages") or []:
            receipt = page.get("receipt")
            if receipt is not None:
                written.append(receipt["version"])
            pages.append(
                {
                    "working_copy_id": page["working_copy_id"],
                    "outcome": page["outcome"],
                    "receipt": None if receipt is None else self.published_body(receipt),
                    "error": page.get("error"),
                    "unpublished_changes": bool(page.get("unpublished_changes")),
                }
            )
        notices = publish_notices(carried_embed_flags(*written), result["artifact"])
        return {**home, "status": result.get("status", "complete"), "home": home, "pages": pages, "notices": notices}

    def _page_pair(self, row: dict) -> dict:
        if row.get("artifact_id") is None:
            raise NotFound("no such page")
        page = self.pages_repo.get(row["artifact_id"], row["page_id"])
        if page is None:
            raise NotFound("no such page")
        return page

    def _prior_receipt(self, row: dict, token: str) -> dict | None:
        if row.get("page_id") is None:
            return self.artifact_repo.find_version_by_publish_token(token)
        self._page_pair(row)
        found = self.pages_repo.receipt(row["page_id"], token)
        return None if found is None else {**found, "artifact_id": row["artifact_id"]}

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
        initiating_page: dict | None = None,
    ) -> dict:
        self.require_enabled()
        row = self.readable(user, user_id, working_copy_id)
        if row.get("parent_working_copy_id") is not None:
            raise ArtifactError(
                "publish_the_document",
                409,
                "a page of a new document is published together with the document",
                hint="publish the document; its pages go with it",
                extra={"root_working_copy_id": row["parent_working_copy_id"]},
            )
        row = self.operable(user, row)
        if row.get("page_id") is not None:
            if initiating_page is not None:
                raise InvalidContent("only a document is published together with pages")
            with self.repo.publish_lock(working_copy_id) as held:
                if not held:
                    raise PublishInProgress("this working copy is being published", hint="retry in a few seconds")
                return {
                    **self._publish_locked(
                        user, user_id, working_copy_id, row, revision, summary, keywords, snapshot_cover
                    ),
                    "status": "complete",
                    "pages": [],
                }
        with self.repo.document_lock(working_copy_id) as held:
            if not held:
                raise self._busy()
            return self._publish_document(
                user, user_id, working_copy_id, row, revision, summary, keywords, snapshot_cover, initiating_page
            )

    def _publish_locked(
        self,
        user: Any,
        user_id: str,
        working_copy_id: str,
        row: dict,
        revision: int,
        summary: Any,
        keywords: Any,
        snapshot_cover: Any,
    ) -> dict:
        token = publish_token(working_copy_id, revision)
        prior = self._prior_receipt(row, token)
        if prior is not None:
            return self._receipt(user_id, row, revision, prior)
        self._reconcile(user, user_id, self.readable(user, user_id, working_copy_id))
        row = self.operable(user, self.readable(user, user_id, working_copy_id, body=True))
        self._check_publishable(row, revision)
        snapshot = self._snapshot(working_copy_id, revision, snapshot_cover)
        try:
            version = self._publish_row(user, user_id, row, token, summary, keywords, snapshot)
        except ArtifactError:
            prior = self._prior_receipt(row, token)
            if prior is not None:
                return self._receipt(user_id, row, revision, prior)
            raise
        return self._receipt(user_id, row, revision, version)

    def _check_publishable(self, row: dict, revision: int) -> None:
        if int(row["revision"]) != int(revision):
            raise StaleRevision(
                f"the working copy is at revision {row['revision']}, not {revision}",
                hint="save and publish the current revision",
                extra={"current_revision": row["revision"]},
            )
        if not row["markdown"].strip():
            raise InvalidContent("the document is empty", hint="write something before publishing")
        self._check_size(row["markdown"])

    @staticmethod
    def _snapshot(working_copy_id: str, revision: int, snapshot_cover: Any) -> covers.NormalizedCover | None:
        snapshot, rejected = covers.normalize_snapshot(snapshot_cover)
        if rejected:
            log.warning(
                "working copy %s revision %s: snapshot cover discarded (%s)", working_copy_id, revision, rejected
            )
        return snapshot

    def _check_initiating(self, user_id: str, root: dict, initiating: dict) -> None:
        child = self.repo.get_meta(str(initiating["working_copy_id"]))
        if child is None or child["owner_user_id"] != user_id:
            raise WorkingCopyNotFound("no such working copy")
        belongs = child.get("parent_working_copy_id") == root["id"] or (
            child.get("parent_working_copy_id") is None
            and root["artifact_id"] is not None
            and child["artifact_id"] == root["artifact_id"]
            and child.get("planned_page_id") is not None
            and child.get("page_id") == child["planned_page_id"]
        )
        if not belongs:
            raise WorkingCopyNotFound("no such working copy")
        if int(child["revision"]) != int(initiating["revision"]):
            raise StaleRevision(
                f"the page is at revision {child['revision']}, not {initiating['revision']}",
                hint="save the page and publish again",
                extra={"current_revision": child["revision"], "working_copy_id": child["id"]},
            )

    def _publish_document(
        self,
        user: Any,
        user_id: str,
        working_copy_id: str,
        row: dict,
        revision: int,
        summary: Any,
        keywords: Any,
        snapshot_cover: Any,
        initiating_page: dict | None,
    ) -> dict:
        if initiating_page is not None:
            self._check_initiating(user_id, row, initiating_page)
        if not self.repo.count_children(working_copy_id):
            plain = self._publish_locked(
                user, user_id, working_copy_id, row, revision, summary, keywords, snapshot_cover
            )
            return {**plain, "status": "complete", "pages": []}
        token = publish_token(working_copy_id, revision)
        prior = self._prior_receipt(row, token)
        home: dict | None = None
        if prior is not None:
            if prior.get("artifact_id") is not None:
                self._editable_artifact(user, prior["artifact_id"])
            home = self._receipt(user_id, row, revision, prior)
            row = self.operable(user, self.readable(user, user_id, working_copy_id, body=True))
        else:
            self._reconcile(user, user_id, self.readable(user, user_id, working_copy_id))
            row = self.operable(user, self.readable(user, user_id, working_copy_id, body=True))
            self._check_publishable(row, revision)
            snapshot = self._snapshot(working_copy_id, revision, snapshot_cover)
        pending = self.repo.pending_children(working_copy_id, user_id, body=True)
        artifact_id = home["version"]["artifact_id"] if home is not None else row["artifact_id"]
        if artifact_id is not None:
            self._editable_artifact(user, artifact_id)
        outcomes: dict[str, dict] = {}
        remaining: list[dict] = []
        for child in pending:
            found = self._reconcile_child(user, user_id, working_copy_id, child, artifact_id)
            if found is None:
                remaining.append(child)
            else:
                outcomes[child["id"]] = found
        problems = self._preflight(remaining, artifact_id)
        if problems:
            raise ArtifactError(
                "pages_invalid",
                422,
                "some pages cannot be published; nothing new was published by this request",
                hint="fill in or discard the listed pages, then publish again",
                extra={"pages": problems},
            )
        if home is None:
            try:
                version = self._publish_row(user, user_id, row, token, summary, keywords, snapshot)
            except ArtifactError:
                prior = self._prior_receipt(row, token)
                if prior is None:
                    raise
                version = prior
            home = self._receipt(user_id, row, revision, version)
        artifact_id = str(home["version"]["artifact_id"])
        for child in remaining:
            outcomes[child["id"]] = self._publish_child(user, user_id, working_copy_id, child, artifact_id)
        pages = [outcomes[child["id"]] for child in pending]
        complete = all(page["outcome"] in PENDING_OUTCOMES for page in pages)
        return {**home, "status": "complete" if complete else "partial", "pages": pages}

    def _preflight(self, children: list[dict], artifact_id: str | None = None) -> list[dict]:
        if not pages_switch_on():
            return []
        from src.artifacts.pages import ArtifactPagesService

        pages = ArtifactPagesService(self.artifacts, self.pages_repo)
        problems: list[dict] = []
        for child in children:
            try:
                self._check_size(child["markdown"])
                built = pages.validate_page(
                    str(artifact_id or ""),
                    subpage_title(child["markdown"], child["title"], DEFAULT_PAGE_TITLE),
                    child["markdown"],
                )
                asset_refs.prepare(str(artifact_id or ""), built[0].html)
            except StoreUnavailable:
                raise
            except ArtifactError as exc:
                problems.append(
                    {"working_copy_id": child["id"], "title": child["title"], "code": exc.code, "message": exc.message}
                )
        return problems

    def _planned_state(self, artifact_id: str, child: dict) -> tuple[str, dict | None]:
        planned = child["planned_page_id"]
        page = self.pages_repo.get_by_id(planned)
        if page is None:
            return "absent", None
        if page["artifact_id"] != artifact_id or page["trashed_at"] is not None:
            return "conflict", None
        prefix = f"wc:{child['id']}:"
        versions = self.pages_repo.version_tokens(planned)
        if any(not str(v["publish_token"] or "").startswith(prefix) for v in versions):
            return "conflict", None
        if any(v["state"] == "reserved" for v in versions):
            return "reserved", None
        live = [v for v in versions if v["state"] == "live" and revision_of_token(v["publish_token"]) is not None]
        if live:
            return "live", max(live, key=lambda v: int(v["number"]))
        return "empty", None

    def _reconcile_child(
        self, user: Any, user_id: str, root_id: str, child: dict, artifact_id: str | None
    ) -> dict | None:
        if artifact_id is None or not pages_switch_on():
            return None
        state, version = self._planned_state(artifact_id, child)
        if state != "live" or version is None:
            return None
        return self._attach(
            user,
            user_id,
            root_id,
            child,
            artifact_id,
            revision=int(revision_of_token(version["publish_token"]) or 0),
            number=int(version["number"]),
            outcome="reconciled",
        )

    def _attach_guard(
        self, user: Any, child: dict, artifact_id: str, revision: int, number: int
    ) -> Callable[[Connection], None]:
        planned = child["planned_page_id"]
        prefix = f"wc:{child['id']}:"

        def check(conn: Connection) -> None:
            artifact = self.artifact_repo.get_in(conn, artifact_id, for_update=True)
            page = self.pages_repo.get(artifact_id, planned, conn=conn, lock=True)
            self.require_enabled()
            self.require_pages_enabled()
            self._check_editable(user, artifact)
            conflict = ArtifactError("planned_page_conflict", 409, "the page id reserved for this page is in use")
            if page is None or page["trashed_at"] is not None:
                raise conflict
            versions = self.pages_repo.version_tokens(planned, conn=conn)
            if any(not str(v["publish_token"] or "").startswith(prefix) for v in versions):
                raise conflict
            if not any(
                int(v["number"]) == number
                and v["state"] == "live"
                and revision_of_token(v["publish_token"]) == revision
                for v in versions
            ):
                raise conflict

        return check

    def _attach(
        self,
        user: Any,
        user_id: str,
        root_id: str,
        child: dict,
        artifact_id: str,
        *,
        revision: int,
        number: int,
        outcome: str,
        flags: dict[str, bool] | None = None,
    ) -> dict:
        try:
            attached = self.repo.attach_child(
                child["id"],
                user_id,
                root_working_copy_id=root_id,
                artifact_id=artifact_id,
                revision=revision,
                version=number,
                guard=self._attach_guard(user, child, artifact_id, revision, number),
            )
        except ArtifactError as exc:
            blocked = exc.code != "planned_page_conflict"
            return self._failed(child, exc.code, exc.message, "blocked" if blocked else "failed")
        except IntegrityError:
            return self._failed(child, "attach_conflict", "this page already has a working copy of its own")
        if attached is None:
            attached = self.repo.get(child["id"])
            if attached is None or attached.get("page_id") != child["planned_page_id"]:
                return self._failed(child, "attach_conflict", "the page was changed while it was published")
        page_version = self.pages_repo.version(child["planned_page_id"], number)
        artifact = self.artifact_repo.get(artifact_id) or {}
        page = self.pages_repo.get(artifact_id, child["planned_page_id"])
        receipt = {
            "working_copy": attached,
            "artifact": artifact,
            "version": {**(page_version or {"number": number}), "artifact_id": artifact_id, **(flags or {})},
            "page": page,
            "page_id": child["planned_page_id"],
            "pinned": False,
        }
        return {
            "working_copy_id": child["id"],
            "outcome": outcome,
            "receipt": receipt,
            "error": None,
            "unpublished_changes": int(attached["revision"]) > int(attached["published_revision"] or 0),
        }

    @staticmethod
    def _failed(child: dict, code: str, message: str, outcome: str = "failed") -> dict:
        return {
            "working_copy_id": child["id"],
            "outcome": outcome,
            "receipt": None,
            "error": {"code": code, "message": message},
            "unpublished_changes": True,
        }

    def _publish_child(self, user: Any, user_id: str, root_id: str, child: dict, artifact_id: str) -> dict:
        try:
            self.require_enabled()
        except ArtifactError as exc:
            return self._failed(child, exc.code, exc.message, "blocked")
        if not pages_switch_on():
            return self._failed(child, "pages_off", "pages are not enabled on this instance", "blocked")
        try:
            _artifact, level = self._editable_artifact(user, artifact_id)
        except ArtifactError as exc:
            return self._failed(child, exc.code, exc.message, "blocked")
        state, version = self._planned_state(artifact_id, child)
        if state == "conflict":
            return self._failed(child, "planned_page_conflict", "the page id reserved for this page is in use")
        if state == "reserved":
            return self._failed(child, "publish_in_progress", "an earlier publish of this page has not finished")
        if state == "live" and version is not None:
            return self._attach(
                user,
                user_id,
                root_id,
                child,
                artifact_id,
                revision=int(revision_of_token(version["publish_token"]) or 0),
                number=int(version["number"]),
                outcome="reconciled",
            )
        from src.artifacts.pages import ArtifactPagesService

        revision = int(child["revision"])
        try:
            written = ArtifactPagesService(self.artifacts, self.pages_repo).publish_planned(
                actor={"id": user_id, "agent_id": None, "level": level},
                artifact_id=artifact_id,
                page_id=child["planned_page_id"],
                position=int(child["position"]),
                title=subpage_title(child["markdown"], child["title"], DEFAULT_PAGE_TITLE),
                markdown=child["markdown"],
                publish_token=publish_token(child["id"], revision),
                editor_gate=True,
            )
        except ArtifactError as exc:
            return self._failed(child, exc.code, exc.message)
        return self._attach(
            user,
            user_id,
            root_id,
            child,
            artifact_id,
            revision=revision,
            number=int(written["number"]),
            outcome="published",
            flags=carried_embed_flags(written),
        )

    def _reconcile(self, user: Any, user_id: str, row: dict) -> dict:
        published = row["published_revision"]
        newest: tuple[int, dict] | None = None
        prefix = f"wc:{row['id']}:"
        if row.get("page_id") is not None:
            self._page_pair(row)
            candidates = [
                {**v, "artifact_id": row["artifact_id"]}
                for v in self.pages_repo.list_live_versions_by_token_prefix(row["page_id"], prefix)
            ]
        else:
            candidates = self.artifact_repo.list_live_versions_by_token_prefix(prefix)
        for version in candidates:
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
        if row.get("page_id") is not None:
            return self._publish_page(user, user_id, row, token, summary, keywords)
        if row["artifact_id"] is None:
            cfg = self.config
            created = self.artifacts.create(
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
            return {**version, **carried_embed_flags(created)}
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
                note=self._version_note(row, stored_base[1] if stored_base else ""),
                base_version=int(base_number),
                title=page_title(markdown, title, artifact["title"]),
                design_system_ref=None,
                summary=use_summary,
                keywords=use_keywords,
                require_head=True,
                publish_token=token,
                snapshot_cover=snapshot,
                check_row_cap=False,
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

    def _version_note(self, row: dict, base_markdown: str) -> str | None:
        from src.artifacts.version_notes import authored_by_agnes, edit_note
        from src.artifacts.visual_diff import markdown_changes

        try:
            changed = markdown_changes(base_markdown, row["markdown"], merged=True)
            kept = {int(edit["revision"]): edit for edit in self.repo.list_edits(row["id"])}
            steps = [kept.get(number, {"revision": number}) for number in range(2, int(row["revision"]) + 1)]
            return edit_note(changed["text"], changed["formatting"], agnes=authored_by_agnes(steps))
        except Exception:
            log.warning("version note for working copy %s failed", row.get("id"), exc_info=True)
            return None

    def _publish_page(self, user: Any, user_id: str, row: dict, token: str, summary: Any, keywords: Any) -> dict:
        from src.artifacts.pages import ArtifactPagesService

        artifact, level = self._editable_artifact(user, row["artifact_id"])
        page_id = row["page_id"]
        page = self._page_row(artifact["id"], page_id)
        base_number = row["base_version"]
        base = self.pages_repo.version(page_id, int(base_number)) if base_number is not None else None
        if base is None:
            newest = self._newest_page_live(page_id)
            raise BaseNotHead(
                f"the version this draft was taken from (v{base_number}) no longer exists",
                hint="open the newest version and choose how to carry your changes over",
                extra={"head_version": newest["number"], "base_version": base_number, "base_deleted": True},
            )
        actor = {"id": user_id, "agent_id": None, "level": level}
        try:
            written = ArtifactPagesService(self.artifacts, self.pages_repo).publish(
                actor=actor,
                artifact_id=artifact["id"],
                page_id=page_id,
                markdown=row["markdown"],
                base_version=int(base_number),
                title=subpage_title(row["markdown"], row["title"], page["title"]),
                publish_token=token,
                editor_gate=True,
                summary=base.get("summary") if summary is OMITTED else summary,
                keywords=None if keywords is OMITTED else keywords,
                summary_source=base.get("summary_source") if summary is OMITTED else None,
            )
        except BaseNotHead:
            if self.pages_repo.has_reserved(page_id):
                raise self._in_flight() from None
            raise
        return {**written, "artifact_id": artifact["id"]}

    def _newest_page_live(self, page_id: str) -> dict:
        versions = self.pages_repo.versions(page_id)
        if not versions:
            raise NotFound("this page has no live version")
        return max(versions, key=lambda v: int(v["number"]))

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
        return self._in_document(
            user_id,
            working_copy_id,
            lambda: self._rebase(
                user,
                user_id,
                working_copy_id,
                to_version=to_version,
                expected_revision=expected_revision,
                markdown=markdown,
                title=title,
            ),
        )

    def _rebase(
        self,
        user: Any,
        user_id: str,
        working_copy_id: str,
        *,
        to_version: int,
        expected_revision: int,
        markdown: Any,
        title: Any,
    ) -> dict:
        row = self.operable(user, self.readable(user, user_id, working_copy_id))
        if row["artifact_id"] is None:
            raise InvalidState(
                "this working copy has not been published yet, so there is no newer version to move onto",
                hint="publish it first",
            )
        artifact, _level = self._editable_artifact(user, row["artifact_id"])
        if row.get("page_id") is not None:
            newest = self._newest_page_live(row["page_id"])
            if self.pages_repo.has_reserved(row["page_id"]):
                raise self._in_flight()
        else:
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
            guard=self.page_guard(user, row),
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
        row = self.operable(user, self.readable(user, user_id, working_copy_id))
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


def subpage_title(markdown: str, title: str, page_title: str) -> str:
    heading = derived_markdown_title(markdown)
    if heading and len(heading) <= MAX_TITLE_CHARS:
        return heading
    return (title or "").strip() or page_title


def working_copies() -> WorkingCopies:
    from app.instance_config import artifacts_config
    from src.artifacts.service import service
    from src.repositories import artifact_working_copies_repo, artifacts_repo

    return WorkingCopies(artifact_working_copies_repo(), service, artifacts_repo(), artifacts_config())


__all__ = [
    "OMITTED",
    "WorkingCopies",
    "mode_of",
    "normalize_page_id",
    "page_title",
    "publish_token",
    "subpage_title",
    "switch_on",
    "working_copies",
]
