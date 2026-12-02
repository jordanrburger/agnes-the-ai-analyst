from __future__ import annotations

import hashlib
from typing import Any

from src.artifacts import artifact_edit as editing
from src.artifacts import text_edit
from src.artifacts.errors import (
    ArtifactError,
    BaseNotHead,
    NotFound,
    WorkingCopyNotFound,
)
from src.artifacts.html_working_copies import (
    HtmlWorkingCopies,
    RevisionMismatch,
    WorkingCopyStale,
)
from src.artifacts.text_edit_companion import patch_companion
from src.artifacts.visual_diff import change_items, markdown_changes
from src.artifacts.working_copy_turns import MD_EDIT_CAP, turn_spans

KIND = "markdown"


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _repo() -> Any:
    from src.repositories import artifact_working_copies_repo

    return artifact_working_copies_repo()


def _unsupported(message: str) -> ArtifactError:
    return ArtifactError(
        "invalid_edit",
        422,
        message,
        hint="send replace_text with old, the exact text as the page shows it on one line, and new",
    )


def _conflict(exc: ArtifactError) -> ArtifactError:
    reason = (exc.extra or {}).get("reason")
    index = int((exc.extra or {}).get("replacement") or 0)
    if reason == "ambiguous":
        return ArtifactError(
            "text_ambiguous",
            409,
            f"Replacement {index + 1}: the text occurs more than once on the page",
            hint="include more of the surrounding text so it matches exactly once",
            extra={"replacement": index},
        )
    if reason == "missing":
        return ArtifactError(
            "text_not_found",
            409,
            f"Replacement {index + 1}: the text was not found on the page",
            hint="copy the text exactly as the page shows it, including spaces and punctuation",
            extra={"replacement": index, "reason": "missing"},
        )
    return ArtifactError(
        "text_not_found",
        409,
        f"Replacement {index + 1}: this text cannot be changed by a text edit here "
        "(it sits in code, a link, math or markup, or the change would alter the formatting)",
        hint="tell the person to open the editor for this change",
        extra={"replacement": index, "reason": "not_editable_here"},
    )


class MarkdownAgnesEdits:
    def __init__(self, artifacts: Any):
        self.artifacts = artifacts
        self.html = HtmlWorkingCopies(artifacts)

    @property
    def wc(self) -> Any:
        from src.artifacts.working_copies import working_copies

        return working_copies()

    def _owner(self, actor: Any) -> str:
        return self.html._owner(actor)

    def _writable(self, actor: Any, artifact_id: str) -> dict:
        artifact = self.html._writable(actor, artifact_id)
        self.wc.require_enabled()
        return artifact

    def row(self, actor: Any, artifact_id: str) -> dict | None:
        return _repo().get_for_artifact(artifact_id, self._owner(actor), None)

    def pending(self, actor: Any, artifact_id: str) -> dict | None:
        row = self.row(actor, artifact_id)
        if row is None or self.wc._unpublished_at(row) is None:
            return None
        return row

    def _copy(self, actor: Any, artifact_id: str) -> dict:
        row = self.pending(actor, artifact_id)
        if row is None:
            raise WorkingCopyNotFound("You have no working copy of this artifact")
        return row

    def _view(self, copy: dict, head: int | None) -> dict:
        pinned, shown = self.html._readers(copy["artifact_id"], head)
        return {
            "id": copy["id"],
            "artifact_id": copy["artifact_id"],
            "kind": KIND,
            "base_version": copy["base_version"],
            "head_version": head,
            "head_pinned": pinned,
            "readers_see_version": shown,
            "stale": head is not None and head != copy["base_version"],
            "revision": copy["revision"],
            "created_at": copy["created_at"],
            "updated_at": copy["updated_at"],
        }

    @staticmethod
    def _edit_view(row: dict) -> dict:
        receipt = row.get("receipt") or {}
        return {
            "revision": row["revision"],
            "before_revision": row["before_revision"],
            "content_sha256": row["markdown_sha256"],
            "text_changes": receipt.get("text_changes"),
            "summary": receipt.get("summary"),
            "restored_from": row.get("restored_from"),
            "chat_session_id": row.get("chat_session_id"),
            "turn_id": row.get("turn_id"),
            "created_at": row["created_at"],
        }

    def get(self, *, actor: Any, artifact_id: str, revision: int | None = None, content: bool = False) -> dict:
        self.html._artifact(actor, artifact_id)
        self.wc.require_enabled()
        copy = self._copy(actor, artifact_id)
        view = self._view(copy, self.html._head(artifact_id))
        view["revisions"] = [self._edit_view(row) for row in _repo().list_edits(copy["id"])]
        view["turns"] = turn_spans(view["revisions"], cap=MD_EDIT_CAP)
        base = self.markdown_at(copy, 0)
        view["has_changes"] = base != str(copy["markdown"])
        counted = markdown_changes(base or "", str(copy["markdown"]))
        view["changes"] = {
            "text": len(counted["text"]),
            "formatting": counted["formatting"],
            "items": change_items(counted["text"]),
        }
        if content:
            text = self.markdown_at(copy, copy["revision"] if revision is None else revision)
            if text is None:
                raise ArtifactError("working_copy_revision_not_found", 404, f"revision {revision} is not kept")
            view["content"] = {"markdown": text}
        return view

    def markdown_at(self, copy: dict, revision: int) -> str | None:
        if int(revision) == 0:
            stored = self.artifacts.read_source(copy["artifact_id"], int(copy["base_version"]))
            return None if stored is None else str(stored[1])
        if int(revision) == int(copy["revision"]):
            return str(copy["markdown"])
        repo = _repo()
        row = repo.edit_at(copy["id"], int(revision))
        if row is not None:
            return str(row["markdown"])
        row = repo.edit_before(copy["id"], int(revision))
        return None if row is None else str(row["markdown_before"])

    def preview_source(
        self, actor: Any, working_copy_id: str, revision: int, vs_revision: int | None = None
    ) -> dict[str, Any]:
        owner = self._owner(actor)
        copy = _repo().get(working_copy_id)
        if (
            copy is None
            or copy["owner_user_id"] != owner
            or copy.get("artifact_id") is None
            or copy.get("page_id") is not None
            or copy.get("parent_working_copy_id") is not None
        ):
            raise WorkingCopyNotFound("You have no such working copy")
        self.html._artifact(actor, copy["artifact_id"])
        self.wc.require_enabled()
        wanted = [revision] if vs_revision is None else [revision, vs_revision]
        for number in wanted:
            if self.markdown_at(copy, number) is None:
                raise ArtifactError("working_copy_revision_not_found", 404, f"revision {number} is not kept")
        return copy

    def _seed(self, actor: Any, artifact: dict, base_version: int, live: int) -> dict:
        wc = self.wc
        if base_version > live:
            raise BaseNotHead(
                f"base_version v{base_version} is ahead of the newest version v{live}",
                hint="re-read the current version and edit against it",
                extra={"head_version": live, "base_version": base_version},
            )
        self.artifacts._refuse_stale_base(base_version, int(live))
        owner = self._owner(actor)
        from src.artifacts import ids
        from src.artifacts.working_copies import mode_of

        with _repo().owner_lock(owner):
            existing = _repo().get_for_artifact(artifact["id"], owner, None)
            if existing is not None:
                return existing
            wc._check_room(owner)
            version = self.artifacts.repo.get_version(artifact["id"], int(live)) or {}
            if version.get("source_type") != "markdown":
                raise editing._not_html()
            stored = self.artifacts.read_source(artifact["id"], int(live))
            if stored is None:
                raise NotFound("The Markdown source of this version is missing")
            wc._check_size(stored[1])
            row = _repo().create(
                working_copy_id=ids.new_id(),
                owner_user_id=owner,
                artifact_id=artifact["id"],
                title=artifact["title"],
                markdown=stored[1],
                mode=mode_of(stored[1]),
                base_version=int(live),
            )
            if row is None:
                row = _repo().get_for_artifact(artifact["id"], owner, None)
            if row is None:
                raise WorkingCopyNotFound("no such working copy")
            return row

    def _rebased_in_place(self, actor: Any, artifact: dict, existing: dict, live: int) -> dict:
        version = self.artifacts.repo.get_version(artifact["id"], live) or {}
        if version.get("source_type") != "markdown":
            raise editing._not_html()
        stored = self.artifacts.read_source(artifact["id"], live)
        if stored is None:
            raise NotFound("The Markdown source of this version is missing")
        owner = self._owner(actor)
        self.wc.rebase(
            self._person(actor),
            owner,
            existing["id"],
            to_version=live,
            expected_revision=int(existing["revision"]),
            markdown=stored[1],
        )
        return _repo().get(existing["id"]) or existing

    def _answer(self, copy: dict, row: dict, *, replayed: bool) -> dict:
        head = self.html._head(copy["artifact_id"])
        pinned, shown = self.html._readers(copy["artifact_id"], head)
        return {
            "artifact_id": copy["artifact_id"],
            "target": "working_copy",
            "working_copy_revision": int(row["revision"]),
            "base_version": copy["base_version"],
            "head_version": head,
            "head_pinned": pinned,
            "readers_see_version": shown,
            "replayed": replayed,
            "receipt": dict(row["receipt"]),
        }

    def _receipt(
        self,
        revision: int,
        base: int,
        shown: int | None,
        pinned: bool,
        before: str,
        after: str,
        pairs: list[tuple[str, str]],
    ) -> dict:
        changes = len(pairs)
        return {
            "kind": KIND,
            "working_copy_revision": revision,
            "from_version": base,
            "base_version": base,
            "head_pinned": pinned,
            "readers_see_version": shown,
            "parts": {"markdown": {"before_sha256": _sha(before), "after_sha256": _sha(after)}},
            "markup_unchanged": True,
            "text_changes": changes,
            "notice": f"{editing.NOTICE} Readers still see v{shown}; publish the unpublished changes to make them a new version.",
            "technical_summary": (
                f"Working copy revision {revision} from v{base}: {changes} text "
                f"change{'' if changes == 1 else 's'}; the look was not checked."
            ),
            "summary": HtmlWorkingCopies._sentence(pairs, changes, {}),
        }

    def apply(
        self,
        *,
        actor: Any,
        artifact_id: str,
        base_version: int,
        ops: list[dict[str, Any]],
        key_sha256: str,
        request_sha256: str,
        chat_session_id: str | None = None,
        turn_id: str | None = None,
    ) -> dict:
        from src import request_memo

        artifact = self._writable(actor, artifact_id)
        owner = self._owner(actor)
        repo = _repo()
        if any(op.get("op") != "replace_text" or op.get("old") is None for op in ops):
            raise _unsupported(
                "A Markdown page takes replace_text with old only; span ids and other operations do not apply"
            )
        existing = repo.get_for_artifact(artifact_id, owner, None)
        if existing is not None:
            replay = repo.edit_by_key(existing["id"], key_sha256)
            if replay is not None:
                if replay["request_sha256"] != request_sha256:
                    raise ArtifactError(
                        "idempotency_conflict",
                        409,
                        "This idempotency_key was already used for a different edit",
                        hint="use a fresh idempotency_key for a new edit",
                    )
                return self._answer(existing, replay, replayed=True)
        live, _ = self.html.editor._newest(artifact_id)
        if live is None:
            raise NotFound("The artifact has no published version")
        if existing is not None and self.wc._unpublished_at(existing) is None and int(existing["base_version"]) != live:
            existing = self._rebased_in_place(actor, artifact, existing, int(live))
        if existing is None:
            existing = self._seed(actor, artifact, base_version, int(live))
        else:
            base = int(existing["base_version"])
            if base_version != base:
                raise BaseNotHead(
                    f"base_version v{base_version} is not the version this working copy started from, v{base}",
                    hint="edit against the working copy's base_version",
                    extra={"head_version": base, "base_version": base_version},
                )
        pairs = [(str(op["old"]), str(op["new"])) for op in ops]
        before = str(existing["markdown"])
        try:
            after = patch_companion(before, pairs)
        except ArtifactError as exc:
            if exc.code != "companion_conflict":
                raise
            raise _conflict(exc) from exc
        if after == before:
            raise _unsupported("The replacements change nothing")
        self.wc._check_size(after)
        request_memo.clear()
        expected = int(existing["revision"])
        pinned, shown = self.html._readers(artifact_id, int(live))
        receipt = self._receipt(expected + 1, int(existing["base_version"]), shown, pinned, before, after, pairs)
        from src.artifacts.working_copies import mode_of

        updated = self.wc._in_document(
            owner,
            existing["id"],
            lambda: repo.update_with_edit(
                existing["id"],
                owner,
                expected_revision=expected,
                title=existing["title"],
                markdown=after,
                mode=mode_of(after),
                edit={
                    "ops": ops,
                    "receipt": receipt,
                    "chat_session_id": chat_session_id,
                    "turn_id": turn_id,
                    "key_sha256": key_sha256,
                    "request_sha256": request_sha256,
                },
            ),
        )
        if updated is None:
            latest = repo.get(existing["id"]) or existing
            raise RevisionMismatch(expected, int(latest["revision"]))
        return self._answer(existing, repo.edit_at(existing["id"], int(updated["revision"])) or {}, replayed=False)

    def restore(
        self, *, actor: Any, artifact_id: str, revision: int, expected_revision: int, working_copy_id: str | None = None
    ) -> dict:
        self._writable(actor, artifact_id)
        copy = self._copy(actor, artifact_id)
        if working_copy_id is not None and working_copy_id != copy["id"]:
            raise WorkingCopyNotFound("That working copy no longer exists")
        repo = _repo()
        owner = self._owner(actor)
        if int(copy["revision"]) != expected_revision:
            raise RevisionMismatch(expected_revision, int(copy["revision"]))
        text = self.markdown_at(copy, revision)
        if text is None:
            raise ArtifactError("working_copy_revision_not_found", 404, f"revision {revision} is not kept")
        kept = {int(row["revision"]) for row in repo.list_edits(copy["id"])}
        if any(number not in kept for number in range(int(revision) + 1, expected_revision + 1)):
            raise ArtifactError(
                "working_copy_changed_since",
                409,
                "The draft was edited by hand after that change, so putting the old text back would erase your typing",
                hint="undo the change by hand in the editor",
                extra={"current_revision": int(copy["revision"])},
            )
        if text == copy["markdown"]:
            raise _unsupported("The working copy already has this content")
        from src.artifacts.working_copies import mode_of

        receipt = {
            "kind": KIND,
            "working_copy_revision": expected_revision + 1,
            "restored_from": revision,
            "base_version": copy["base_version"],
            "summary": "Undid the change. The unpublished text is back to how it was before.",
        }
        updated = self.wc._in_document(
            owner,
            copy["id"],
            lambda: repo.update_with_edit(
                copy["id"],
                owner,
                expected_revision=expected_revision,
                title=copy["title"],
                markdown=text,
                mode=mode_of(text),
                edit={"ops": [], "receipt": receipt, "restored_from": revision},
            ),
        )
        if updated is None:
            latest = repo.get(copy["id"]) or copy
            raise RevisionMismatch(expected_revision, int(latest["revision"]))
        return self._answer(copy, repo.edit_at(copy["id"], int(updated["revision"])) or {}, replayed=False)

    def discard(self, *, actor: Any, artifact_id: str) -> dict:
        self.html._artifact(actor, artifact_id)
        self.wc.require_enabled()
        copy = self._copy(actor, artifact_id)
        self.wc.delete(self._owner(actor), copy["id"])
        return {"artifact_id": artifact_id, "discarded": True}

    def publish(
        self,
        *,
        actor: Any,
        artifact_id: str,
        expected_revision: int,
        user: Any = None,
        working_copy_id: str | None = None,
    ) -> dict:
        self._writable(actor, artifact_id)
        owner = self._owner(actor)
        copy = self.row(actor, artifact_id)
        if copy is None or (working_copy_id is not None and working_copy_id != copy["id"]):
            earlier = self._earlier(artifact_id, owner, working_copy_id, expected_revision)
            if earlier is None:
                raise WorkingCopyNotFound("You have no working copy of this artifact")
            return earlier
        if int(copy["revision"]) != expected_revision:
            raise RevisionMismatch(expected_revision, int(copy["revision"]))
        if self.wc._unpublished_at(copy) is None:
            earlier = self._earlier(artifact_id, owner, copy["id"], expected_revision)
            if earlier is None:
                raise WorkingCopyNotFound("You have no working copy of this artifact")
            return earlier
        head = self.html._head(artifact_id)
        if head is None:
            raise NotFound("The artifact has no published version")
        if head != copy["base_version"]:
            raise WorkingCopyStale(
                f"v{head} was published after this working copy started from v{copy['base_version']}",
                {"head_version": head, "base_version": copy["base_version"], "revision": copy["revision"]},
                hint="open the page in the editor to bring your changes onto the newest version, or discard them",
            )
        if _repo().count_children(copy["id"]) > 0:
            raise ArtifactError(
                "working_copy_has_pages",
                409,
                "This draft has unpublished pages, and publishing from here would publish them too",
                hint="open the page in the editor and publish from there",
                extra={"revision": copy["revision"]},
            )
        result = self.wc.publish(
            user if user is not None else self._person(actor), owner, copy["id"], revision=expected_revision
        )
        version = int(result["version"]["number"])
        _repo().clear_edits(copy["id"])
        return {
            "artifact_id": artifact_id,
            "published_version": version,
            "from_revision": expected_revision,
            "overwrote": False,
            "working_copy_discarded": True,
            "replayed": False,
        }

    @staticmethod
    def _person(actor: Any) -> Any:
        principal = actor.get("principal") if isinstance(actor, dict) else None
        return principal if principal is not None else {"id": actor["id"]}

    def _earlier(self, artifact_id: str, owner: str, working_copy_id: str | None, revision: int) -> dict | None:
        from src.artifacts.working_copies import publish_token

        if working_copy_id is None:
            return None
        row = self.artifacts.repo.find_version_by_publish_token(publish_token(working_copy_id, revision))
        if (
            row is None
            or row.get("state") != "live"
            or row.get("artifact_id") != artifact_id
            or str(row.get("author_user_id") or "") != owner
        ):
            return None
        return {
            "artifact_id": artifact_id,
            "published_version": int(row["number"]),
            "from_revision": revision,
            "overwrote": False,
            "working_copy_discarded": True,
            "replayed": True,
        }

    def _text(self, actor: Any, artifact_id: str) -> tuple[str, str, int, int, str]:
        wc = self.wc
        copy = self.pending(actor, artifact_id)
        if copy is not None:
            return copy["markdown"], copy["title"], int(copy["base_version"]), int(copy["revision"]), copy["id"]
        live = self.html._head(artifact_id)
        if live is None:
            raise WorkingCopyNotFound("This artifact has no published version to start a working copy from")
        stored = self.artifacts.read_source(artifact_id, int(live))
        if stored is None:
            raise NotFound("The Markdown source of this version is missing")
        artifact = self.artifacts.repo.get(artifact_id) or {}
        wc._check_size(stored[1])
        return stored[1], artifact.get("title") or "", int(live), 0, ""

    def outline(self, *, actor: Any, artifact_id: str, cursor: str | None = None, limit: int = 200) -> dict:
        from src.artifacts.page_design import render_page

        if not 1 <= limit <= editing.MAX_OUTLINE_LIMIT:
            raise editing._invalid(f"limit must be 1 to {editing.MAX_OUTLINE_LIMIT}")
        artifact = self.html._artifact(actor, artifact_id)
        self.artifacts._refuse_if_trashed(artifact)
        self.wc.require_enabled()
        markdown, title, base, revision, copy_id = self._text(actor, artifact_id)
        if copy_id:
            self.artifacts.charge_export(
                artifact_id, self.artifacts._actor_key(actor), once_per=f"wc:{copy_id}:{revision}:outline"
            )
        built = render_page(
            markdown,
            title or None,
            design_systems=self.artifacts.design_systems,
            store=self.artifacts.store,
            web_editor=True,
            media=None,
        )
        return {
            "artifact_id": artifact_id,
            "version": base,
            "kind": KIND,
            "working_copy_revision": revision,
            **text_edit.outline(built.html, cursor, limit, version=revision),
        }
