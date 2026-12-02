from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy.engine import Connection

from src.artifacts.errors import ArtifactError, InvalidContent, InvalidState, NotFound, QuotaExceeded
from src.artifacts.lifecycle import visible_status
from src.repositories.artifact_decisions_pg import SupersedeConflict

DECISION_OUTCOMES = ("accepted", "rejected", "deferred")
MAX_DECISIONS_PER_ARTIFACT = 500
MAX_DECISION_TITLE_CHARS = 200
MAX_DECISION_TEXT_CHARS = 20_000
MAX_DECIDED_BY_CHARS = 200
MAX_SOURCE_THREADS = 20

_UNSET: Any = object()


def _text(name: str, value: Any, *, limit: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise InvalidContent(f"{name} must be text")
    value = value.strip()
    if required and not value:
        raise InvalidContent(f"{name} is required")
    if len(value) > limit:
        raise InvalidContent(f"{name} is over {limit} characters")
    return value


def _outcome(value: Any) -> str:
    if value not in DECISION_OUTCOMES:
        raise InvalidContent(f"outcome must be one of {', '.join(DECISION_OUTCOMES)}")
    return str(value)


def _decided_at(value: Any) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day, tzinfo=UTC)
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError as exc:
            raise InvalidContent("decided_at must be an ISO 8601 date or timestamp") from exc
    else:
        raise InvalidContent("decided_at must be an ISO 8601 date or timestamp")
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _already_superseded(replaced_by: str | None = None) -> InvalidState:
    return InvalidState(
        "that decision is already superseded",
        hint=f"it was replaced by {replaced_by}" if replaced_by else "reload and try again",
    )


class Decisions:
    def __init__(self, svc: Any, repo: Any) -> None:
        self.svc = svc
        self.repo = repo

    def list_decisions(self, *, actor: Any, artifact_id: str) -> dict:
        from src.artifacts.content_access import ArtifactContentAccess

        artifact = self.svc._require(artifact_id)
        rows = self.repo.list(artifact_id)
        threads = self._decision_threads(actor, artifact, rows)
        names = self._decision_names(rows)
        return {
            "data": [self._public_decision(artifact, row, threads, names) for row in rows],
            "may_manage": artifact.get("status") != "trashed"
            and bool(self.svc._user_id(actor, required=False))
            and ArtifactContentAccess(self.svc).may_edit(actor, artifact),
            "artifact_status": visible_status(artifact.get("status")),
        }

    def get_decision(self, *, actor: Any, artifact_id: str, decision_id: str) -> dict:
        artifact = self.svc._require(artifact_id)
        row = self._require_decision(artifact_id, decision_id)
        return self._public_decision(
            artifact, row, self._decision_threads(actor, artifact, [row]), self._decision_names([row])
        )

    def create_decision(
        self,
        *,
        actor: Any,
        artifact_id: str,
        title: Any,
        statement: Any = "",
        rationale: Any = "",
        outcome: Any = "accepted",
        decided_by_user_id: Any = None,
        decided_by_name: Any = None,
        decided_at: Any = None,
        version_number: Any = None,
        source_thread_ids: Any = None,
        supersedes_id: Any = None,
        page_id: Any = None,
    ) -> dict:
        artifact = self.require_editor(actor, artifact_id)
        if self.repo.count(artifact_id) >= MAX_DECISIONS_PER_ARTIFACT:
            raise QuotaExceeded(f"this artifact already has {MAX_DECISIONS_PER_ARTIFACT} decisions")
        by_user, by_name = self._decided_by(decided_by_user_id, decided_by_name)
        fields = {
            "title": _text("title", title, limit=MAX_DECISION_TITLE_CHARS, required=True),
            "statement": _text("statement", statement, limit=MAX_DECISION_TEXT_CHARS),
            "rationale": _text("rationale", rationale, limit=MAX_DECISION_TEXT_CHARS),
            "outcome": _outcome(outcome),
            "decided_by_user_id": by_user,
            "decided_by_name": by_name,
            "decided_at": _decided_at(decided_at),
            "source_thread_ids": self._decision_source_ids(artifact_id, source_thread_ids),
            "supersedes_id": self._decision_supersedes(artifact_id, None, supersedes_id),
        }
        fields["page_id"], fields["version_number"] = self._decision_target(
            artifact,
            page_given=page_id is not None,
            page_value=page_id,
            version_given=True,
            version_value=version_number,
            current_page=None,
            current_version=None,
        )
        try:
            created = self.repo.create(
                artifact_id,
                recorded_by=self.svc._user_id(actor, required=False),
                before_write=self._authorize_mutation(actor, artifact_id, fields["page_id"], fields["version_number"]),
                **fields,
            )
        except SupersedeConflict as exc:
            raise _already_superseded() from exc
        self._reindex(artifact_id)
        return self._public_decision(
            artifact, created, self._decision_threads(actor, artifact, [created]), self._decision_names([created])
        )

    def update_decision(self, *, actor: Any, artifact_id: str, decision_id: str, **given: Any) -> dict:
        artifact = self.require_editor(actor, artifact_id)
        current = self._require_decision(artifact_id, decision_id)
        if ("version_number" in given or "page_id" in given) and self._off_page(artifact_id, current):
            raise ArtifactError("artifact_knowledge_spaces_disabled", 404, "Artifact knowledge spaces are disabled")
        fields: dict[str, Any] = {}
        if "title" in given:
            fields["title"] = _text("title", given["title"], limit=MAX_DECISION_TITLE_CHARS, required=True)
        if "statement" in given:
            fields["statement"] = _text("statement", given["statement"], limit=MAX_DECISION_TEXT_CHARS)
        if "rationale" in given:
            fields["rationale"] = _text("rationale", given["rationale"], limit=MAX_DECISION_TEXT_CHARS)
        if "outcome" in given:
            fields["outcome"] = _outcome(given["outcome"])
            if fields["outcome"] != "accepted" and current.get("superseded_by_id"):
                successor = self.repo.get(artifact_id, current["superseded_by_id"])
                replacement = f"“{successor['title']}”" if successor else "the decision that replaces it"
                refusal = InvalidState(
                    "a superseded decision must stay accepted", hint=f"delete or edit {replacement} first"
                )
                refusal.extra = {"superseded_by_id": current["superseded_by_id"]}
                raise refusal
        if "decided_by_user_id" in given or "decided_by_name" in given:
            by_user, by_name = self._decided_by(
                given.get("decided_by_user_id", current.get("decided_by_user_id")),
                given.get(
                    "decided_by_name", _UNSET if "decided_by_user_id" in given else current.get("decided_by_name")
                ),
            )
            fields["decided_by_user_id"], fields["decided_by_name"] = by_user, by_name
        if "decided_at" in given:
            fields["decided_at"] = _decided_at(given["decided_at"])
        if "version_number" in given or "page_id" in given:
            fields["page_id"], fields["version_number"] = self._decision_target(
                artifact,
                page_given="page_id" in given,
                page_value=given.get("page_id"),
                version_given="version_number" in given,
                version_value=given.get("version_number"),
                current_page=current.get("page_id"),
                current_version=current.get("version_number"),
            )
        if "source_thread_ids" in given:
            fields["source_thread_ids"] = self._decision_source_ids(artifact_id, given["source_thread_ids"])
        if "supersedes_id" in given:
            fields["supersedes_id"] = self._decision_supersedes(artifact_id, decision_id, given["supersedes_id"])
        try:
            updated = self.repo.update(
                artifact_id,
                decision_id,
                before_write=self._authorize_mutation(
                    actor, artifact_id, fields.get("page_id"), fields.get("version_number")
                ),
                **fields,
            )
        except SupersedeConflict as exc:
            raise _already_superseded() from exc
        if updated is None:
            raise NotFound("no such decision")
        self._reindex(artifact_id)
        return self._public_decision(
            artifact, updated, self._decision_threads(actor, artifact, [updated]), self._decision_names([updated])
        )

    def delete_decision(self, *, actor: Any, artifact_id: str, decision_id: str) -> None:
        self.require_editor(actor, artifact_id)
        if not self.repo.delete(artifact_id, decision_id, before_write=self._authorize_mutation(actor, artifact_id)):
            raise NotFound("no such decision")
        self._reindex(artifact_id)

    @staticmethod
    def _reindex(artifact_id: str) -> None:
        from src.artifacts.links import enqueue_index

        enqueue_index(artifact_id)

    def require_editor(self, actor: Any, artifact_id: str) -> dict:
        from src.artifacts.content_access import ArtifactContentAccess

        artifact = self.svc._require(artifact_id)
        ArtifactContentAccess(self.svc).require_edit(actor, artifact)
        self.svc._refuse_if_trashed(artifact)
        return artifact

    def _authorize_mutation(
        self, actor: Any, artifact_id: str, page_id: str | None = None, version_number: int | None = None
    ) -> Callable[[Connection], None]:
        from src.artifacts import page_targets
        from src.artifacts.content_access import ArtifactContentAccess

        def authorize(conn: Connection) -> None:
            artifact = self.svc.repo.get_in(conn, artifact_id, for_update=True)
            if artifact is None:
                raise NotFound("no such artifact")
            self.svc._refuse_if_trashed(artifact)
            ArtifactContentAccess(self.svc).require_edit(actor, artifact)
            if version_number is not None and not page_targets.revision_available(
                conn,
                artifact_id,
                page_targets.stored_ref(artifact_id, page_id),
                version_number,
                allow_trashed_page=True,
            ):
                raise InvalidContent(f"no such version: v{version_number}")

        return authorize

    def _require_decision(self, artifact_id: str, decision_id: str) -> dict:
        row = self.repo.get(artifact_id, decision_id)
        if row is None:
            raise NotFound("no such decision")
        return row

    @staticmethod
    def _decided_by(user_id: Any, name: Any) -> tuple[str | None, str | None]:
        if user_id is not None and not isinstance(user_id, str):
            raise InvalidContent("decided_by_user_id must be a user id")
        cleaned_name = None if name is _UNSET else _text("decided_by_name", name, limit=MAX_DECIDED_BY_CHARS) or None
        user_id = (user_id or "").strip() or None
        if user_id is None:
            return None, cleaned_name
        from src.repositories import users_repo

        user = users_repo().get_by_id(user_id)
        if user is None:
            raise InvalidContent("no such user for decided_by_user_id")
        return user_id, cleaned_name or str(user.get("name") or user.get("email") or user_id)[:200]

    def _decision_target(
        self,
        artifact: dict,
        *,
        page_given: bool,
        page_value: Any,
        version_given: bool,
        version_value: Any,
        current_page: str | None,
        current_version: int | None,
    ) -> tuple[str | None, int | None]:
        from src.artifacts import page_targets

        artifact_id = str(artifact["id"])
        page = current_page
        version = current_version
        if page_given:
            if page_value is None:
                page = None
                if not version_given:
                    version = None
            else:
                page = page_targets.target_ref(artifact, page_value).canonical_id
        if version_given:
            version = version_value
            if version is not None and (isinstance(version, bool) or not isinstance(version, int) or version < 1):
                raise InvalidContent("version_number must be a positive integer")
        if version is None:
            return page, None
        if page is None:
            page = page_targets.home_ref(artifact_id).canonical_id
        with self.svc.repo.engine.connect() as conn:
            found = page_targets.revision_available(
                conn, artifact_id, page_targets.stored_ref(artifact_id, page), version, allow_trashed_page=True
            )
        if not found:
            raise InvalidContent(f"no such version: v{version}")
        return page, version

    def _decision_source_ids(self, artifact_id: str, ids: Any) -> list[str]:
        if ids is None:
            return []
        if not isinstance(ids, list | tuple) or not all(isinstance(i, str) for i in ids):
            raise InvalidContent("source_thread_ids must be a list of comment thread ids")
        unique = list(dict.fromkeys(i.strip() for i in ids if i.strip()))
        if len(unique) > MAX_SOURCE_THREADS:
            raise InvalidContent(f"at most {MAX_SOURCE_THREADS} source threads per decision")
        known = {t["id"] for t in self.svc.comments.list_threads(artifact_id)}
        missing = [i for i in unique if i not in known]
        if missing:
            raise InvalidContent(f"no such comment thread on this artifact: {missing[0]}")
        return unique

    def _decision_supersedes(self, artifact_id: str, own_id: str | None, target_id: Any) -> str | None:
        if target_id is None or target_id == "":
            return None
        if not isinstance(target_id, str):
            raise InvalidContent("supersedes_id must be a decision id")
        if target_id == own_id:
            raise InvalidContent("a decision cannot supersede itself")
        target = self.repo.get(artifact_id, target_id)
        if target is None:
            raise InvalidContent("no such decision to supersede on this artifact")
        if target["outcome"] != "accepted":
            raise InvalidContent("only an accepted decision can be superseded")
        replaced_by = target.get("superseded_by_id")
        if replaced_by and replaced_by != own_id:
            raise _already_superseded(replaced_by)
        seen: set[str] = set()
        cursor: dict | None = target
        while cursor is not None and cursor["id"] not in seen:
            if own_id is not None and cursor["id"] == own_id:
                raise InvalidContent("supersession cannot form a cycle")
            seen.add(cursor["id"])
            parent = cursor.get("supersedes_id")
            cursor = self.repo.get(artifact_id, parent) if parent else None
        return target_id

    def _decision_threads(self, actor: Any, artifact: dict, rows: list[dict]) -> dict[str, dict]:
        from app.artifacts.access import may_see_all_comments

        wanted = {tid for row in rows for tid in row.get("source_thread_ids") or []}
        if not wanted:
            return {}
        see_all = may_see_all_comments(self.svc._level(actor, artifact), artifact)
        own_id = self.svc._comment_author_id(actor)
        out: dict[str, dict] = {}
        level = self.svc._level(actor, artifact)
        for thread in self.svc.comment_page_filter(artifact, level, self.svc.comments.list_threads(artifact["id"])):
            if thread["id"] not in wanted:
                continue
            if see_all or (own_id and thread.get("author_user_id") == own_id):
                out[thread["id"]] = thread
        return out

    def _decision_names(self, rows: list[dict]) -> dict[str, str]:
        ids = {r["recorded_by"] for r in rows if r.get("recorded_by")}
        if not ids:
            return {}
        from src.repositories import users_repo

        names: dict[str, str] = {}
        for user_id in ids:
            try:
                user = users_repo().get_by_id(user_id) or {}
            except Exception:  # noqa: BLE001
                user = {}
            names[user_id] = str(user.get("name") or user.get("email") or "a colleague")[:200]
        return names

    @staticmethod
    def _off_page(artifact_id: str, row: dict) -> bool:
        from app.artifacts.knowledge import enabled
        from src.artifacts import page_targets

        stored = row.get("page_id")
        return bool(stored) and stored != page_targets.home_ref(artifact_id).canonical_id and not enabled()

    def _public_decision(self, artifact: dict, row: dict, threads: dict[str, dict], names: dict[str, str]) -> dict:
        if self._off_page(str(artifact["id"]), row):
            row = {**row, "page_id": None, "version_number": None}
        sources: list[dict] = []
        for thread_id in row.get("source_thread_ids") or []:
            thread = threads.get(thread_id)
            if thread is None:
                sources.append({"available": False})
                continue
            label = (thread.get("title") or "").strip()
            if not label:
                selector = thread.get("selector") or {}
                label = str(selector.get("exact") or "")[:80]
            sources.append(
                {
                    "available": True,
                    "id": thread_id,
                    "kind": thread.get("kind"),
                    "label": label or f"{thread.get('kind') or 'comment'} comment",
                    "version_number": thread.get("version_number"),
                    "url": self.svc.comment_url(artifact, thread_id, page_id=thread.get("page_id")),
                }
            )
        public = {k: v for k, v in row.items() if k != "source_thread_ids"}
        stored = row.get("page_id")
        if stored:
            from src.artifacts import page_targets

            public["page_canonical_id"] = stored
            public["page_id"] = page_targets.public_page_id(str(artifact["id"]), stored)
        public["source_threads"] = sources
        public["superseded"] = bool(row.get("superseded_by_id"))
        public["recorded_by_name"] = names.get(row.get("recorded_by") or "")
        return public


__all__ = ["DECISION_OUTCOMES", "Decisions"]
