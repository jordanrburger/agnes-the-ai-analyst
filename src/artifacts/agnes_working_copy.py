from __future__ import annotations

from typing import Any

from src.artifacts import html_working_copies as html_copies
from src.artifacts.errors import WorkingCopyNotFound
from src.artifacts.markdown_agnes_edits import MarkdownAgnesEdits


def _head_is_markdown(artifact_id: str) -> bool:
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    live = [v for v in repo.list_versions(artifact_id, states=("live",))]
    if not live:
        return False
    newest = max(live, key=lambda v: int(v["number"]))
    return newest.get("source_type") == "markdown"


def enabled(artifact: dict | None = None) -> bool:
    if not html_copies.enabled():
        return False
    if artifact is None or artifact.get("content_kind") == "sheet":
        return True
    from src.artifacts.working_copies import switch_on

    return switch_on() if _head_is_markdown(str(artifact["id"])) else True


class AgnesWorkingCopies:
    def __init__(self, artifacts: Any):
        self.artifacts = artifacts
        self.html = html_copies.HtmlWorkingCopies(artifacts)
        self.markdown = MarkdownAgnesEdits(artifacts)

    def backend(self, actor: Any, artifact_id: str) -> Any:
        from src.repositories import artifact_html_working_copies_repo

        self.html._artifact(actor, artifact_id)
        if artifact_html_working_copies_repo().get(artifact_id, self.html._owner(actor)) is not None:
            return self.html
        if self.markdown.pending(actor, artifact_id) is not None:
            return self.markdown
        return self.markdown if _head_is_markdown(artifact_id) else self.html

    def get(self, *, actor: Any, artifact_id: str, revision: int | None = None, content: bool = False) -> dict:
        return self.backend(actor, artifact_id).get(
            actor=actor, artifact_id=artifact_id, revision=revision, content=content
        )

    def has_changes(self, *, actor: Any, artifact_id: str) -> bool:
        from src.repositories import artifact_html_working_copies_repo

        copies = artifact_html_working_copies_repo()
        html = copies.get(artifact_id, self.html._owner(actor))
        if html is not None:
            return html_copies.differs_from_start(html, copies.list_revisions(html["id"]))
        markdown = self.markdown.pending(actor, artifact_id)
        return markdown is not None and self.markdown.markdown_at(markdown, 0) != str(markdown["markdown"])

    def apply(self, *, actor: Any, artifact_id: str, **kwargs: Any) -> dict:
        return self.backend(actor, artifact_id).apply(actor=actor, artifact_id=artifact_id, **kwargs)

    def restore(
        self,
        *,
        actor: Any,
        artifact_id: str,
        revision: int,
        expected_revision: int,
        only: int | None = None,
        working_copy_id: str | None = None,
    ) -> dict:
        backend = self.backend(actor, artifact_id)
        if only is not None and only != expected_revision:
            if backend is not self.html:
                if working_copy_id is not None and working_copy_id != (backend.row(actor, artifact_id) or {}).get("id"):
                    raise WorkingCopyNotFound("That working copy no longer exists")
                raise html_copies.UndoOverlaps()
            return backend.restore(
                actor=actor,
                artifact_id=artifact_id,
                revision=revision,
                expected_revision=expected_revision,
                only=only,
                working_copy_id=working_copy_id,
            )
        return backend.restore(
            actor=actor,
            artifact_id=artifact_id,
            revision=revision,
            expected_revision=expected_revision,
            working_copy_id=working_copy_id,
        )

    def discard(self, *, actor: Any, artifact_id: str) -> dict:
        return self.backend(actor, artifact_id).discard(actor=actor, artifact_id=artifact_id)

    def publish(
        self,
        *,
        actor: Any,
        artifact_id: str,
        expected_revision: int,
        overwrite: bool = False,
        note: str | None = None,
        working_copy_id: str | None = None,
        user: Any = None,
    ) -> dict:
        backend = self.backend(actor, artifact_id)
        if backend is self.markdown:
            return backend.publish(
                actor=actor,
                artifact_id=artifact_id,
                expected_revision=expected_revision,
                user=user,
                working_copy_id=working_copy_id,
            )
        return backend.publish(
            actor=actor,
            artifact_id=artifact_id,
            expected_revision=expected_revision,
            overwrite=overwrite,
            note=note,
            working_copy_id=working_copy_id,
        )

    def outline(self, *, actor: Any, artifact_id: str, cursor: str | None = None, limit: int = 200) -> dict:
        return self.backend(actor, artifact_id).outline(
            actor=actor, artifact_id=artifact_id, cursor=cursor, limit=limit
        )

    def part(self, *, actor: Any, artifact_id: str, part: str, name: str | None, offset: int, limit: int) -> dict:
        return self.html.part(actor=actor, artifact_id=artifact_id, part=part, name=name, offset=offset, limit=limit)
