from __future__ import annotations

import builtins
import hashlib
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import sqlalchemy as sa

from src.artifacts import asset_refs, original_dates, page_tree
from src.artifacts.embeds import built_embed_flags
from src.artifacts.errors import (
    ArtifactError,
    InvalidContent,
    KindMismatch,
    NotFound,
    QuotaExceeded,
    RetentionFull,
    StorageFailed,
)
from src.artifacts.import_context import ImportAborted, ImportMismatch
from src.artifacts.links import enqueue_page_index
from src.artifacts.properties import as_map
from src.artifacts.revision_links import page_links, prepare, record
from src.artifacts.section_edit import prepare_outline, record_outline
from src.repositories import artifact_pages_repo
from src.repositories.artifact_pages_pg import AliasCollision

HOME_ALIAS = "home"

MAX_RESERVED_PAGE_IDS = 100

DAILY_VERSION_HINT = (
    "try again after midnight UTC, or ask an admin to raise artifacts.limits.max_versions_per_day above "
    "today's usage in /admin/server-config"
)


@dataclass(frozen=True)
class PageRef:
    kind: str
    canonical_id: str
    storage_page_id: str | None

    @property
    def is_home(self) -> bool:
        return self.kind == "home"


def home_page_id(artifact_id: str) -> str:
    return "ap_" + hashlib.md5(f"home:{artifact_id}".encode()).hexdigest()


def resolve_page(artifact: dict | str, ref: str, *, repo: Any = None, verify: bool = True) -> PageRef:
    artifact_id = artifact if isinstance(artifact, str) else str(artifact["id"])
    canonical = home_page_id(artifact_id)
    if ref == HOME_ALIAS:
        return PageRef("home", canonical, None)
    if not isinstance(ref, str) or not ref:
        raise NotFound("Page not found")
    if ref == canonical:
        from app.artifacts.knowledge import enabled

        if not enabled():
            raise NotFound("Page not found")
        return PageRef("home", canonical, None)
    if verify:
        pages_repo = repo if repo is not None else artifact_pages_repo()
        if pages_repo.get(artifact_id, ref) is None:
            from app.artifacts.knowledge import enabled

            target = pages_repo.alias_target(artifact_id, ref) if enabled() else None
            if target is None:
                raise NotFound("Page not found")
            if target == canonical:
                return PageRef("home", canonical, None)
            return PageRef("page", target, target)
    return PageRef("page", ref, ref)


class ArtifactPagesService:
    def __init__(self, artifacts_service: Any, repo: Any = None):
        self.artifacts = artifacts_service
        self.repo = repo if repo is not None else artifact_pages_repo()

    def _parent(self, actor: Any, artifact_id: str, *, write: bool = False) -> dict:
        from app.artifacts.access import at_least
        from app.artifacts.knowledge import enabled

        if not enabled():
            raise ArtifactError("artifact_knowledge_spaces_disabled", 404, "Artifact knowledge spaces are disabled")
        artifact = self.artifacts.repo.get(artifact_id)
        if artifact is None or not at_least(self.artifacts._level(actor, artifact), "read"):
            raise NotFound("Artifact not found")
        if write:
            from src.artifacts.content_access import ArtifactContentAccess

            ArtifactContentAccess(self.artifacts).require_edit(actor, artifact)
        if write and artifact.get("status") == "trashed":
            raise ArtifactError("artifact_trashed", 409, "Restore the artifact before editing its pages")
        if write:
            self.artifacts._refuse_if_finalized(artifact)
        if write and artifact.get("content_kind") == "sheet":
            raise KindMismatch("a Sheet has no pages or sections to edit", hint="edit the Sheet in the Sheet editor")
        return artifact

    def _require_edit(self, actor: Any, parent: dict) -> None:
        from src.artifacts.content_access import ArtifactContentAccess

        ArtifactContentAccess(self.artifacts).require_edit(actor, parent)

    def _require_manage(self, actor: Any, parent: dict) -> None:
        from src.artifacts.errors import InsufficientLevel
        from src.artifacts.errors import NotFound as _NotFound

        try:
            self.artifacts._reauthorize(actor, parent, "manage")
        except (InsufficientLevel, _NotFound):
            raise InsufficientLevel("Changing properties requires Editor access") from None

    @staticmethod
    def _home(artifact: dict) -> dict:
        return {
            "id": "home",
            "page_id": "home",
            "canonical_id": home_page_id(str(artifact["id"])),
            "artifact_id": artifact["id"],
            "title": artifact["title"],
            "kind": "home",
            "head_version": artifact.get("head_version"),
            "head_pinned": artifact.get("head_mode") == "pinned",
            "latest_version": artifact.get("head_version"),
            "position": -1,
            "parent_page_id": None,
            "trashed_at": None,
            "created_at": artifact.get("created_at"),
            "updated_at": artifact.get("updated_at"),
            "original_created_at": artifact.get("original_created_at"),
            "original_updated_at": artifact.get("original_updated_at"),
            "last_edited_at": artifact.get("last_edited_at"),
        }

    def _metadata(self, parent: dict, page: dict, version: int | None = None) -> dict:
        from src.artifacts.spaces import reader_enabled

        base = self.artifacts.reader_urls(parent).get("url") if reader_enabled() else None
        page_id = page.get("id", page.get("page_id"))
        if page_id == "home":
            identity = {"canonical_id": home_page_id(str(parent["id"])), "kind": "home"}
        else:
            identity = {"canonical_id": page_id, "kind": "page"}
        url = base if page_id == "home" else f"{base}/pages/{page_id}" if base else None
        if url and version is not None:
            url = f"{url}/v/{version}"
        number = version or page.get("head_version")
        row = None
        if number is not None:
            row = (
                self.artifacts.repo.get_version(parent["id"], number)
                if page_id == "home"
                else self.repo.version(page_id, number)
            )
        source = row if row is not None else page
        dates = original_dates.with_effective(dict(page)) if "original_updated_at" in page else {}
        return {
            **page,
            **identity,
            **{k: dates[k] for k in ("effective_created_at", "effective_updated_at") if k in dates},
            "reader_url": url,
            "source_type": (row or {}).get("source_type", "markdown"),
            "summary": source.get("summary"),
            "keywords": list(source.get("keywords") or []),
            "summary_source": source.get("summary_source"),
            "properties": as_map(source.get("properties")),
        }

    @staticmethod
    def _content(markdown: str | None, html: str | None, markdown_source: str | None) -> dict:
        if (markdown is None) == (html is None):
            raise InvalidContent("Supply exactly one of markdown or html")
        if html is not None:
            from src.artifacts.spaces import require_reader_enabled

            require_reader_enabled()
            if not isinstance(markdown_source, str) or not markdown_source.strip():
                raise InvalidContent("HTML pages require a meaningful markdown_source companion")
            return {"html": html, "markdown_source": markdown_source}
        if markdown_source is not None:
            raise InvalidContent("markdown_source is only valid with html")
        return {"markdown": markdown}

    def _checked(
        self,
        artifact_id: str,
        title: str,
        note: str | None,
        content: dict,
        summary: Any = None,
        keywords: Any = None,
        properties: Any = None,
    ) -> dict:
        from src.artifacts.service import RefChange

        return self.artifacts.validate_version_input(
            title=title,
            note=note,
            summary=summary,
            keywords=keywords,
            properties=properties,
            content=content,
            design_systems=self.artifacts._design_repo(content, RefChange.of(None)),
            design_store=self.artifacts.store,
            media=asset_refs.media_lookup(artifact_id),
        )

    def _validated(self, artifact_id: str, title: str, note: str | None, content: dict) -> Any:
        return self._checked(artifact_id, title, note, content)["built"]

    def list(self, *, actor: Any, artifact_id: str, include_trashed: bool = False) -> builtins.list[dict]:
        parent = self._parent(actor, artifact_id)
        if include_trashed:
            self._require_edit(actor, parent)
        rows = self.repo.list(artifact_id, include_trashed=include_trashed)
        if page_tree.enabled():
            rows = [dict(row) for row in page_tree.depth_first(rows)]
        pages = [self._home(parent), *rows]
        return [self._metadata(parent, page) for page in pages]

    def get(self, *, actor: Any, artifact_id: str, page_id: str) -> dict:
        parent = self._parent(actor, artifact_id)
        ref = resolve_page(parent, page_id, repo=self.repo)
        if ref.is_home:
            return self._metadata(parent, self._home(parent))
        page = self.repo.get(artifact_id, ref.storage_page_id)
        if page is None or page["trashed_at"] is not None or page["head_version"] is None:
            raise NotFound("Page not found")
        return self._metadata(parent, page)

    def versions(self, *, actor: Any, artifact_id: str, page_id: str) -> builtins.list[dict]:
        self.get(actor=actor, artifact_id=artifact_id, page_id=page_id)
        parent = self._parent(actor, artifact_id)
        ref = resolve_page(parent, page_id, repo=self.repo)
        rows = (
            self.artifacts.repo.list_versions(artifact_id) if ref.is_home else self.repo.versions(ref.storage_page_id)
        )
        label = HOME_ALIAS if ref.is_home else ref.canonical_id
        return [self._metadata(parent, {**row, "page_id": label}, row["number"]) for row in rows]

    def read(
        self,
        *,
        actor: Any,
        artifact_id: str,
        page_id: str,
        version: int | None = None,
        offset: int = 0,
        limit: int = 40000,
        representation: str = "source_markdown",
    ) -> dict:
        if representation not in {"source_markdown", "source_html"}:
            raise InvalidContent("Choose source_markdown or source_html representation")
        if representation == "source_html":
            from src.artifacts.spaces import require_reader_enabled

            require_reader_enabled()
        page = self.get(actor=actor, artifact_id=artifact_id, page_id=page_id)
        ref = resolve_page(artifact_id, page_id, repo=self.repo)
        page_id = HOME_ALIAS if ref.is_home else ref.canonical_id
        if ref.is_home and representation == "source_markdown":
            from src.artifacts.agent_access import read_content

            parent = self._parent(actor, artifact_id)
            home_meta = self._metadata(parent, page, version or page["head_version"])
            return {
                **read_content(
                    self.artifacts,
                    parent,
                    self.artifacts._level(actor, parent),
                    version=version,
                    offset=offset,
                    limit=limit,
                    client_key=self.artifacts._actor_key(actor),
                ),
                "page_id": "home",
                "canonical_id": page["canonical_id"],
                "kind": "home",
                "source_type": home_meta.get("source_type", "markdown"),
                "reader_url": home_meta.get("reader_url"),
                "properties": home_meta["properties"],
            }
        number = version if version is not None else page["head_version"]
        row = (
            self.artifacts.repo.get_version(artifact_id, number)
            if page_id == "home"
            else self.repo.version(page_id, number)
        )
        if row is None or row["state"] != "live":
            raise NotFound("Page version not found")
        key = row["html_key"] if representation == "source_html" else row.get("source_key") or row["html_key"]
        raw = self.artifacts.store.get_bytes(key)
        if raw is None:
            raise StorageFailed("Page source is unavailable")
        self.artifacts.charge_export(
            artifact_id, self.artifacts._actor_key(actor), once_per=f"page:{page_id}:{number}:agent"
        )
        content = raw.decode("utf-8")
        if offset < 0 or not 1 <= limit <= 200000:
            raise InvalidContent("Invalid page read offset or limit")
        end = min(len(content), offset + limit)
        from src.artifacts.agent_access import asset_fields, page_link_fields

        parent = self._parent(actor, artifact_id)
        page_meta = self._metadata(parent, page, number)
        link_fields = {
            **page_link_fields(
                self.artifacts, parent, content, representation, self.artifacts._level(actor, parent), self.repo
            ),
            **asset_fields(parent, content),
        }
        if representation == "source_markdown" and row.get("source_type") == "html" and row.get("source_key"):
            from src.artifacts.spaces import reader_enabled

            if reader_enabled():
                link_fields["html_available"] = True
        return {
            **link_fields,
            "artifact_id": artifact_id,
            "page_id": page_id,
            "canonical_id": page["canonical_id"],
            "kind": page["kind"],
            "title": row["title"],
            "version": number,
            "representation": representation,
            "source_type": row.get("source_type", "markdown"),
            "reader_url": page_meta.get("reader_url"),
            "properties": page_meta["properties"],
            "sha256": hashlib.sha256(raw).hexdigest(),
            "total_chars": len(content),
            "offset": offset,
            "truncated": end < len(content),
            "next_offset": end if end < len(content) else None,
            "content": content[offset:end],
        }

    def create(
        self,
        *,
        actor: Any,
        artifact_id: str,
        title: str,
        markdown: str | None = None,
        html: str | None = None,
        markdown_source: str | None = None,
        summary: str | None = None,
        keywords: builtins.list[str] | None = None,
        properties: Any = None,
        parent_page_id: str | None = None,
        page_id: str | None = None,
    ) -> dict:
        parent = self._parent(actor, artifact_id, write=True)
        if properties is not None:
            self._require_manage(actor, parent)
        if not title.strip() or len(title) > 500:
            raise InvalidContent("A page title must contain 1 to 500 characters")
        if page_id is not None:
            self._require_unused_reserved_id(artifact_id, page_id)
        tree_parent = self._tree_parent_ref(artifact_id, parent_page_id)
        checked = self._checked(
            artifact_id, title, None, self._content(markdown, html, markdown_source), summary, keywords, properties
        )
        built = checked["built"]
        page_id = page_id or "ap_" + uuid4().hex
        try:
            self.artifacts._write_version(
                artifact_id=artifact_id,
                actor=actor,
                built=built,
                note=None,
                base_version=0,
                design_system_ref=None,
                state="live",
                require_head=True,
                page_id=page_id,
                create_page=True,
                parent_page_id=tree_parent,
                summary=checked["summary"],
                keywords=checked["keywords"],
                properties=checked["properties"],
            )
        except Exception:
            self.repo.delete_empty(artifact_id, page_id)
            raise
        return {**self.get(actor=actor, artifact_id=artifact_id, page_id=page_id), **built_embed_flags(built[0].html)}

    def reserve_ids(self, *, actor: Any, artifact_id: str, count: int) -> builtins.list[str]:
        self._parent(actor, artifact_id, write=True)
        if not 1 <= count <= MAX_RESERVED_PAGE_IDS:
            raise InvalidContent(f"Reserve 1 to {MAX_RESERVED_PAGE_IDS} page ids per call")
        from src.artifacts.secrets import reserved_page_id

        return [reserved_page_id(artifact_id) for _ in range(count)]

    def _require_unused_reserved_id(self, artifact_id: str, page_id: str) -> None:
        from src.artifacts.secrets import is_reserved_page_id

        if not is_reserved_page_id(artifact_id, page_id):
            raise InvalidContent(
                "page_id is not an id reserved for this artifact",
                hint="reserve page ids with POST /api/artifacts/{id}/pages/reserved-ids, or leave page_id out",
            )
        if self.repo.get_by_id(page_id) is not None or self.repo.alias_target(artifact_id, page_id) is not None:
            raise ArtifactError(
                "page_id_in_use",
                409,
                "A page with this id already exists",
                hint="publish a new version of that page instead of creating it again",
            )

    def _tree_parent_ref(self, artifact_id: str, parent_ref: str | None) -> str | None:
        if parent_ref is None:
            return None
        page_tree.require_enabled()
        if parent_ref == HOME_ALIAS:
            return None
        ref = resolve_page(artifact_id, parent_ref, repo=self.repo)
        return None if ref.is_home else ref.storage_page_id

    def move(
        self,
        *,
        actor: Any,
        artifact_id: str,
        page_id: str,
        parent_page_id: str | None,
        position: int | None = None,
    ) -> dict:
        page_tree.require_enabled()
        self._parent(actor, artifact_id, write=True)
        ref = resolve_page(artifact_id, page_id, repo=self.repo)
        if ref.is_home:
            raise InvalidContent("The homepage cannot be moved")
        new_parent = self._tree_parent_ref(artifact_id, parent_page_id)
        if position is not None and position < 0:
            raise InvalidContent("A page position must not be negative")
        with self.repo.engine.begin() as conn:
            artifact = self.artifacts.repo.get_in(conn, artifact_id, for_update=True)
            if artifact is None or artifact["status"] == "trashed":
                raise NotFound("Artifact not found")
            self._require_edit(actor, artifact)
            self.artifacts._refuse_if_finalized(artifact)
            rows = self.repo.tree_rows(conn, artifact_id)
            by_id = {row["id"]: row for row in rows}
            page = by_id.get(ref.storage_page_id)
            if page is None or page["head_version"] is None:
                raise NotFound("Page not found")
            if page["trashed_at"] is not None:
                raise InvalidContent("Restore the page before moving it")
            if new_parent is not None:
                target = by_id.get(new_parent)
                if target is None:
                    raise NotFound("Parent page not found")
                if target["trashed_at"] is not None or target["head_version"] is None:
                    raise InvalidContent("A page can only sit under a live, published page")
            parents = {row["id"]: row["parent_page_id"] for row in rows if row["trashed_at"] is None}
            children = page_tree.ordered_children(rows)
            page_tree.check_placement(parents, children, page["id"], new_parent)
            source_parent = page["parent_page_id"]
            target_ids = [i for i in children.get(new_parent, []) if i != page["id"]]
            index = len(target_ids) if position is None else min(position, len(target_ids))
            target_ids.insert(index, page["id"])
            self.repo.set_parent(conn, artifact_id, page["id"], new_parent)
            self.repo.set_tree_positions(conn, artifact_id, target_ids)
            if source_parent != new_parent:
                self.repo.set_tree_positions(
                    conn, artifact_id, [i for i in children.get(source_parent, []) if i != page["id"]]
                )
        return self.get(actor=actor, artifact_id=artifact_id, page_id=ref.canonical_id)

    def _promote_children(self, conn: Any, artifact_id: str, page: dict) -> None:
        rows = self.repo.tree_rows(conn, artifact_id)
        children = page_tree.ordered_children(rows)
        lifted = children.get(page["id"], [])
        if not lifted:
            return
        by_id = {row["id"]: row for row in rows}
        new_parent = page["parent_page_id"]
        anchor = by_id.get(new_parent) if new_parent is not None else None
        if anchor is not None and anchor["trashed_at"] is not None:
            new_parent = None
        self.repo.promote_children(conn, artifact_id, page["id"], new_parent)
        siblings = [i for i in children.get(new_parent, []) if i != page["id"] and i not in lifted]
        self.repo.set_tree_positions(conn, artifact_id, siblings + lifted)

    def _reattach(self, conn: Any, artifact_id: str, page: dict) -> None:
        rows = self.repo.tree_rows(conn, artifact_id)
        by_id = {row["id"]: row for row in rows}
        children = page_tree.ordered_children(rows)
        kept = page["parent_page_id"]
        target = None
        anchor = by_id.get(kept) if kept is not None else None
        if anchor is not None and anchor["trashed_at"] is None and anchor["head_version"] is not None:
            parents = {row["id"]: row["parent_page_id"] for row in rows if row["trashed_at"] is None}
            try:
                page_tree.check_placement(parents, children, page["id"], kept)
                target = kept
            except page_tree.PageTreeError:
                target = None
        self.repo.set_parent(conn, artifact_id, page["id"], target)
        siblings = [i for i in children.get(target, []) if i != page["id"]]
        self.repo.set_tree_positions(conn, artifact_id, siblings + [page["id"]])

    def publish(
        self,
        *,
        actor: Any,
        artifact_id: str,
        page_id: str,
        markdown: str | None = None,
        html: str | None = None,
        markdown_source: str | None = None,
        base_version: int,
        title: str | None = None,
        note: str | None = None,
        publish_token: str | None = None,
        editor_gate: bool = False,
        summary: str | None = None,
        keywords: builtins.list[str] | None = None,
        summary_source: str | None = None,
        section_hint: Any = None,
        properties: Any = None,
        in_version_txn: Any = None,
    ) -> dict:
        parent = self._parent(actor, artifact_id, write=True)
        page = self.get(actor=actor, artifact_id=artifact_id, page_id=page_id)
        ref = resolve_page(artifact_id, page_id, repo=self.repo)
        if properties is not None and not ref.is_home:
            self._require_manage(actor, parent)
        if ref.is_home:
            return self.artifacts.submit_version(
                actor=actor,
                artifact_id=artifact_id,
                content=self._content(markdown, html, markdown_source),
                title=title,
                note=note,
                base_version=base_version,
                design_system_ref=None,
                publish_token=publish_token,
                summary=summary,
                keywords=keywords,
                properties=properties,
            )
        selected_title = title if title is not None else page["title"]
        if not selected_title.strip() or len(selected_title) > 500:
            raise InvalidContent("A page title must contain 1 to 500 characters")
        checked = self._checked(
            artifact_id,
            selected_title,
            note,
            self._content(markdown, html, markdown_source),
            summary,
            keywords,
            properties,
        )
        built = checked["built"]
        written = self.artifacts._write_version(
            artifact_id=artifact_id,
            actor=actor,
            built=built,
            note=note,
            base_version=base_version,
            design_system_ref=None,
            state="live",
            require_head=True,
            publish_token=publish_token,
            page_id=ref.storage_page_id,
            editor_gate=editor_gate,
            summary=checked["summary"],
            keywords=checked["keywords"],
            inherit_keywords=checked["keywords"] is None,
            summary_source=summary_source if checked["summary"] else None,
            section_hint=section_hint,
            properties=checked["properties"],
            in_version_txn=in_version_txn,
        )
        return {**written, **built_embed_flags(built[0].html)}

    def validate_page(self, artifact_id: str, title: str, markdown: str) -> Any:
        if not title.strip() or len(title) > 500:
            raise InvalidContent("A page title must contain 1 to 500 characters")
        if not markdown.strip():
            raise InvalidContent("A page must not be empty")
        built = self._validated(artifact_id, title, None, self._content(markdown, None, None))
        document, source_bytes, _ = built
        self.artifacts.check_built_sizes(document, source_bytes)
        return built

    def publish_planned(
        self,
        *,
        actor: Any,
        artifact_id: str,
        page_id: str,
        position: int,
        title: str,
        markdown: str,
        publish_token: str,
        editor_gate: bool = False,
    ) -> dict:
        self._parent(actor, artifact_id, write=True)
        built = self.validate_page(artifact_id, title, markdown)
        try:
            written = self.write_version(
                artifact_id=artifact_id,
                page_id=page_id,
                actor=actor,
                built=built,
                note=None,
                base_version=0,
                publish_token=publish_token,
                create_page=True,
                position=position,
                editor_gate=editor_gate,
            )
        except Exception:
            self.repo.delete_empty(artifact_id, page_id)
            raise
        return {**written, **built_embed_flags(built[0].html)}

    def _check_new_parent(self, conn: Any, artifact_id: str, page_id: str, parent_page_id: str | None) -> None:
        if parent_page_id is None:
            return
        rows = self.repo.tree_rows(conn, artifact_id)
        target = next((row for row in rows if row["id"] == parent_page_id), None)
        if target is None:
            raise NotFound("Parent page not found")
        if target["trashed_at"] is not None or target["head_version"] is None:
            raise InvalidContent("A page can only sit under a live, published page")
        parents = {row["id"]: row["parent_page_id"] for row in rows if row["trashed_at"] is None}
        page_tree.check_placement(parents, {}, page_id, parent_page_id)

    @staticmethod
    def _require_own_planned_page(conn: Any, page: dict, artifact_id: str, publish_token: str | None) -> None:
        conflict = ArtifactError("planned_page_conflict", 409, "The planned page id is already in use by another page")
        if page["artifact_id"] != artifact_id or page["trashed_at"] is not None or not publish_token:
            raise conflict
        prefix = publish_token.rsplit(":", 1)[0] + ":"
        tokens = conn.execute(
            sa.text("SELECT publish_token FROM artifact_page_versions WHERE page_id = :page"),
            {"page": page["id"]},
        ).scalars()
        if any(token is None or not token.startswith(prefix) for token in tokens):
            raise conflict

    def trash(self, *, actor: Any, artifact_id: str, page_id: str) -> dict:
        return self._trash(actor, artifact_id, page_id, True)

    def restore(self, *, actor: Any, artifact_id: str, page_id: str) -> dict:
        return self._trash(actor, artifact_id, page_id, False)

    def _trash(self, actor: Any, artifact_id: str, page_id: str, trashed: bool) -> dict:
        self._parent(actor, artifact_id, write=True)
        ref = resolve_page(artifact_id, page_id, repo=self.repo)
        if ref.is_home:
            raise InvalidContent("Manage the homepage through the artifact lifecycle")
        with self.repo.engine.begin() as conn:
            parent = self.artifacts.repo.get_in(conn, artifact_id, for_update=True)
            if parent is None or parent["status"] == "trashed":
                raise NotFound("Artifact not found")
            self._require_edit(actor, parent)
            self.artifacts._refuse_if_finalized(parent)
            before = self.repo.get(artifact_id, ref.storage_page_id, conn=conn, lock=True)
            page = self.repo.trash(artifact_id, ref.storage_page_id, trashed=trashed, conn=conn)
            if page is None or before is None:
                raise NotFound("Page not found")
            if trashed and before["trashed_at"] is None:
                self._promote_children(conn, artifact_id, page)
            elif not trashed and before["trashed_at"] is not None:
                self._reattach(conn, artifact_id, page)
        enqueue_page_index(artifact_id)
        return page

    def links(self, *, actor: Any, artifact_id: str, page_id: str) -> dict:
        return page_links(self, actor=actor, artifact_id=artifact_id, page_id=page_id)

    def write_version(
        self,
        *,
        artifact_id: str,
        page_id: str,
        actor: Any,
        built: Any,
        note: str | None,
        base_version: int | None,
        publish_token: str | None,
        create_page: bool = False,
        import_ctx: Any = None,
        imported: Any = None,
        position: int = 0,
        parent_page_id: str | None = None,
        editor_gate: bool = False,
        summary: str | None = None,
        keywords: builtins.list[str] | None = None,
        inherit_keywords: bool = False,
        summary_source: str | None = None,
        section_hint: Any = None,
        properties: dict[str, Any] | None = None,
        in_version_txn: Any = None,
    ) -> dict:
        from src.artifacts.service import _utc_day

        if import_ctx is not None:
            return self._write_imported(
                ctx=import_ctx,
                imported=imported,
                artifact_id=artifact_id,
                page_id=page_id,
                built=built,
                note=note,
                base_version=base_version,
                create_page=create_page,
                summary=summary,
                keywords=keywords,
                properties=properties,
            )
        document, source_bytes, _ = built
        html_bytes = self.artifacts.check_built_sizes(document, source_bytes)
        if source_bytes is None:
            raise InvalidContent("Artifact pages require Markdown source")
        if document.source_type == "html" and not source_bytes.strip():
            raise InvalidContent("HTML pages require a meaningful Markdown companion")
        if document.source_type == "html":
            from src.artifacts.spaces import require_reader_enabled

            require_reader_enabled()
        revision_links = prepare(source_bytes)
        revision_assets = asset_refs.prepare(artifact_id, document.html)
        revision_outline = prepare_outline(
            source_bytes,
            document.source_type,
            section_hint,
            base_version=base_version,
            page_id=page_id,
            version_row=lambda number: self.repo.version(page_id, number),
            store=self.artifacts.store,
        )
        with self.repo.engine.begin() as conn:
            used = self.artifacts.repo.bump_counter(
                conn, "versions", f"{artifact_id}:{self.artifacts._actor_key(actor)}", _utc_day()
            )
            parent = self.artifacts.repo.get_in(conn, artifact_id, for_update=True)
            if parent is None or parent["status"] == "trashed":
                raise NotFound("Artifact not found")
            self._require_edit(actor, parent)
            self.artifacts._refuse_if_finalized(parent)
            if create_page:
                existing = self.repo.get_by_id(page_id, conn=conn, lock=True)
                if existing is None:
                    self._check_new_parent(conn, artifact_id, page_id, parent_page_id)
                    self.repo.create(
                        artifact_id,
                        document.title,
                        page_id=page_id,
                        position=position,
                        parent_page_id=parent_page_id,
                        conn=conn,
                    )
                else:
                    self._require_own_planned_page(conn, existing, artifact_id, publish_token)
                    if existing["head_version"] is None:
                        self.repo.set_position(conn, page_id, position)
            page = self.repo.get(artifact_id, page_id, conn=conn, lock=True)
            if page is None or page["trashed_at"] is not None:
                raise NotFound("Page not found")
            if publish_token:
                row = (
                    conn.execute(
                        sa.text(
                            "SELECT * FROM artifact_page_versions WHERE page_id = :page AND publish_token = :token"
                        ),
                        {"page": page_id, "token": publish_token},
                    )
                    .mappings()
                    .first()
                )
                if row:
                    self.artifacts.repo.bump_counter(
                        conn, "versions", f"{artifact_id}:{self.artifacts._actor_key(actor)}", _utc_day(), -1
                    )
                    if row["state"] == "live":
                        return {**dict(row), "artifact_id": artifact_id}
                    raise ArtifactError("publish_in_progress", 409, "This page publication is still in progress")
            if used > self.artifacts.limits["max_versions_per_day"]:
                raise QuotaExceeded("Daily artifact publication limit reached", hint=DAILY_VERSION_HINT)
            newest = conn.execute(
                sa.text("SELECT coalesce(max(number), 0) FROM artifact_page_versions WHERE page_id = :page"),
                {"page": page_id},
            ).scalar_one()
            if base_version is None or base_version < 0 or base_version > newest:
                raise InvalidContent("The base page version does not exist")
            self.artifacts._refuse_stale_base(int(base_version or 0), newest)
            count = conn.execute(
                sa.text("SELECT count(*) FROM artifact_page_versions WHERE page_id = :page"), {"page": page_id}
            ).scalar_one()
            if count >= self.artifacts.limits["max_live_versions"]:
                raise RetentionFull(
                    f"this page has reached its version limit ({self.artifacts.limits['max_live_versions']})",
                    hint="ask an admin to raise artifacts.limits.max_live_versions in /admin/server-config",
                )
            number = page["latest_version"] + 1
            prefix = f"artifacts/{artifact_id}/pages/{page_id}/v{number}"
            html_key, source_key = f"{prefix}/index.html", f"{prefix}/source.md"
            self.repo.reserve(
                conn,
                page_id=page_id,
                number=number,
                title=document.title,
                note=note,
                base_version=int(base_version or 0),
                author_user_id=self.artifacts._user_id(actor, required=False),
                author_agent_id=self.artifacts._agent_id(actor),
                html_key=html_key,
                source_key=source_key,
                source_type=document.source_type,
                publish_token=publish_token,
                summary=summary,
                keywords=keywords,
                summary_source=(summary_source or "author") if summary else None,
                inherit_keywords=inherit_keywords,
                properties=properties,
            )
        try:
            self.artifacts._upload_version_blobs(
                html_key=html_key, html_bytes=html_bytes, source_key=source_key, source_bytes=source_bytes
            )
            with self.repo.engine.begin() as conn:
                from app.artifacts.knowledge import enabled

                parent = self.artifacts.repo.get_in(conn, artifact_id, for_update=True)
                page = self.repo.get(artifact_id, page_id, conn=conn, lock=True)
                if not enabled():
                    raise ArtifactError(
                        "artifact_knowledge_spaces_disabled", 404, "Artifact knowledge spaces are disabled"
                    )
                if editor_gate:
                    from src.artifacts.working_copies import WorkingCopies

                    WorkingCopies.require_enabled()
                if parent is None or parent["status"] == "trashed" or page is None or page["trashed_at"] is not None:
                    raise NotFound("Page was removed during publication")
                self._require_edit(actor, parent)
                if properties is not None:
                    self._require_manage(actor, parent)
                self.artifacts._refuse_if_finalized(parent)
                if not self.repo.finalize(
                    conn,
                    page_id,
                    number,
                    html_bytes=len(html_bytes),
                    source_bytes=len(source_bytes),
                    html_sha256=hashlib.sha256(html_bytes).hexdigest(),
                    title=document.title,
                    stamp_edit=True,
                ):
                    raise StorageFailed("Page reservation expired during publication")
                self.artifacts.repo.stamp_edited(conn, artifact_id)
                record(conn, artifact_id, page_id, number, revision_links)
                record_outline(conn, artifact_id, page_id, number, base_version, revision_outline)
                asset_refs.record(conn, artifact_id, page_id, number, revision_assets)
                if in_version_txn is not None:
                    in_version_txn(conn, artifact_id, number)
        except Exception as exc:
            with self.repo.engine.begin() as conn:
                self.repo.abort(conn, page_id, number)
                self.artifacts.repo.enqueue_blob_deletions(conn, artifact_id, [html_key, source_key])
            if isinstance(exc, ArtifactError):
                raise
            raise StorageFailed("Could not publish the page; no new version is visible") from exc
        enqueue_page_index(artifact_id)
        return {**self.repo.version(page_id, number), "artifact_id": artifact_id}

    def _write_imported(
        self,
        *,
        ctx: Any,
        imported: Any,
        artifact_id: str,
        page_id: str,
        built: Any,
        note: str | None,
        base_version: int | None,
        create_page: bool,
        summary: str | None = None,
        keywords: builtins.list[str] | None = None,
        properties: dict[str, Any] | None = None,
    ) -> dict:
        document, source_bytes, _ = built
        html_bytes = self.artifacts.check_built_sizes(document, source_bytes)
        if source_bytes is None:
            raise InvalidContent("Artifact pages require Markdown source")
        if hashlib.sha256(html_bytes).hexdigest() != imported.html_sha256:
            raise ImportMismatch(f"page version {imported.original_number} no longer matches the archive checksum")
        revision_links = prepare(source_bytes)
        revision_assets = asset_refs.prepare(artifact_id, document.html)
        with self.repo.engine.begin() as conn:
            ctx.fence(conn)
            if create_page:
                try:
                    self.repo.create(artifact_id, document.title, page_id=page_id, conn=conn)
                    self.repo.add_aliases(conn, artifact_id, page_id, list(imported.aliases))
                except AliasCollision as exc:
                    from src.artifacts.transfer import ArchiveInvalid

                    raise ArchiveInvalid(
                        "a page alias collides with a page id or another alias",
                        reason="inconsistent_manifest",
                        member=f"pages[{imported.original_page_id}].aliases",
                    ) from exc
                ctx.record(conn, ["pages", imported.original_page_id], page_id)
            page = self.repo.get(artifact_id, page_id, conn=conn, lock=True)
            if page is None:
                raise NotFound("Page not found")
            ctx.take_version()
            number = page["latest_version"] + 1
            prefix = f"artifacts/{artifact_id}/pages/{page_id}/v{number}"
            html_key, source_key = f"{prefix}/index.html", f"{prefix}/source.md"
            self.repo.reserve(
                conn,
                page_id=page_id,
                number=number,
                title=document.title,
                note=note,
                base_version=base_version,  # type: ignore[arg-type]
                author_user_id=ctx.owner_user_id,
                author_agent_id=None,
                html_key=html_key,
                source_key=source_key,
                source_type=document.source_type,
                publish_token=None,
                summary=summary,
                keywords=keywords,
                summary_source=imported.summary_source,
                properties=properties,
            )
            self.repo.set_import_meta(
                conn,
                page_id,
                number,
                author_name=imported.author_name,
                created_at=imported.created_at,
                original_id=imported.original_id,
            )
        try:
            self.artifacts._upload_version_blobs(
                html_key=html_key, html_bytes=html_bytes, source_key=source_key, source_bytes=source_bytes
            )
            with self.repo.engine.begin() as conn:
                ctx.fence(conn)
                self.artifacts.repo.get_in(conn, artifact_id, for_update=True, include_import=True)
                if not self.repo.finalize(
                    conn,
                    page_id,
                    number,
                    html_bytes=len(html_bytes),
                    source_bytes=len(source_bytes),
                    html_sha256=imported.html_sha256,
                    title=document.title,
                ):
                    raise StorageFailed("Page reservation was lost during the import")
                record(conn, artifact_id, page_id, number, revision_links)
                asset_refs.record(conn, artifact_id, page_id, number, revision_assets)
                ctx.record(conn, ["page_versions", f"{imported.original_page_id}:{imported.original_number}"], number)
        except ImportAborted:
            raise
        except Exception as exc:
            try:
                with self.repo.engine.begin() as conn:
                    ctx.fence(conn)
                    self.repo.abort(conn, page_id, number)
                    self.artifacts.repo.enqueue_blob_deletions(conn, artifact_id, [html_key, source_key])
            except ImportAborted:
                raise
            if isinstance(exc, ArtifactError):
                raise
            raise StorageFailed("Could not store the imported page version") from exc
        return {**self.repo.version(page_id, number), "artifact_id": artifact_id}
