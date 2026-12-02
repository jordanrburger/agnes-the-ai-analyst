from __future__ import annotations

from typing import Any

from src.artifacts.errors import ArtifactError
from src.artifacts.lifecycle import visible_status

MAX_READ_CHARS = 20000
MAX_COMMENT_THREADS = 40
MAX_COMMENT_CHARS = 2000
MAX_VERSIONS = 30


class OwnerReadError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _live_owner(user_id: str) -> dict:
    from src.personal_agent.audience import personal_agent_eligible
    from src.personal_agent.settings import feature_enabled
    from src.repositories import agents_repo, personal_agents_repo, users_repo

    if not feature_enabled():
        raise OwnerReadError("feature_off")
    binding = personal_agents_repo().get(user_id)
    if binding is None or binding["state"] != "active":
        raise OwnerReadError("paused")
    agent = agents_repo().get_by_id(str(binding["agent_id"]))
    if agent is None or agent.get("deleted_at") is not None:
        personal_agents_repo().set_state(user_id, "paused", "agent_deleted")
        raise OwnerReadError("paused")
    row = users_repo().get_by_id(user_id)
    if row is None or row.get("active") is False:
        raise OwnerReadError("account_inactive")
    if not personal_agent_eligible(user_id):
        raise OwnerReadError("audience")
    return {**row, "is_admin": False}


def _readable(judged: dict, ref: str) -> tuple[dict, str]:
    from app.artifacts.access import at_least, effective_level, resolve_agent_artifact

    artifact = resolve_agent_artifact(ref)
    if artifact is None:
        raise OwnerReadError("not_found")
    level = effective_level(judged, artifact)
    if not at_least(level, "read"):
        raise OwnerReadError("not_found")
    return artifact, str(level)


def _thread_visible(judged: dict, artifact: dict, level: str, thread: dict) -> bool:
    from app.artifacts.access import may_see_all_comments

    if may_see_all_comments(level, artifact):
        return True
    author = thread.get("author_user_id")
    return author is not None and str(author) == str(judged["id"])


def _thread_still_readable(judged: dict, artifact: dict, level: str, thread: dict | None) -> bool:
    from src.artifacts.service import WITHDRAWN_NOTE, service

    if thread is None or str(thread["artifact_id"]) != str(artifact["id"]):
        return False
    if not service().comment_page_filter(artifact, level, [thread]):
        return False
    if thread.get("status") == "dismissed" and thread.get("status_note") == WITHDRAWN_NOTE:
        return False
    return _thread_visible(judged, artifact, level, thread)


def deps_still_valid(user_id: str, deps: list[dict[str, Any]]) -> bool:
    try:
        judged = _live_owner(user_id)
    except OwnerReadError:
        return False
    return deps_readable_by(judged, deps)


def deps_readable_by(judged: dict, deps: list[dict[str, Any]]) -> bool:
    from src.repositories import artifact_comments_repo

    for dep in deps:
        try:
            artifact, level = _readable(judged, str(dep["artifact_id"]))
        except OwnerReadError:
            return False
        comments = artifact_comments_repo()
        for thread_id in dep.get("thread_ids") or []:
            if not _thread_still_readable(judged, artifact, level, comments.get_thread(str(thread_id))):
                return False
        for reply_id in dep.get("reply_ids") or []:
            reply = comments.get_reply(str(reply_id))
            if reply is None:
                return False
            if not _thread_still_readable(judged, artifact, level, comments.get_thread(str(reply["thread_id"]))):
                return False
    return True


def merge_deps(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    threads: dict[str, set[str]] = {}
    replies: dict[str, set[str]] = {}
    for group in groups:
        for dep in group:
            artifact_id = str(dep["artifact_id"])
            threads.setdefault(artifact_id, set()).update(str(t) for t in dep.get("thread_ids") or [])
            replies.setdefault(artifact_id, set()).update(str(r) for r in dep.get("reply_ids") or [])
    return [
        {"artifact_id": aid, "thread_ids": sorted(threads[aid]), "reply_ids": sorted(replies[aid])}
        for aid in sorted(threads)
    ]


class OwnerReads:
    def __init__(self, user_id: str, batch_id: str) -> None:
        self.user_id = str(user_id)
        self.batch_id = batch_id
        self._seen: dict[str, set[str]] = {}
        self._seen_replies: dict[str, set[str]] = {}

    @property
    def deps(self) -> list[dict[str, Any]]:
        return [
            {
                "artifact_id": aid,
                "thread_ids": sorted(tids),
                "reply_ids": sorted(self._seen_replies.get(aid, set())),
            }
            for aid, tids in sorted(self._seen.items())
        ]

    def deps_for(self, artifact_id: str) -> list[dict[str, Any]]:
        return [dep for dep in self.deps if dep["artifact_id"] == str(artifact_id)]

    def _record(
        self, artifact_id: str, thread_ids: list[str] | None = None, reply_ids: list[str] | None = None
    ) -> None:
        known = self._seen.get(artifact_id)
        known_replies = self._seen_replies.get(artifact_id, set())
        fresh = set(thread_ids or [])
        fresh_replies = set(reply_ids or [])
        if known is not None and fresh <= known and fresh_replies <= known_replies:
            return
        added = sorted(fresh - (known or set()))
        added_replies = sorted(fresh_replies - known_replies)
        self._seen.setdefault(artifact_id, set()).update(fresh)
        self._seen_replies.setdefault(artifact_id, set()).update(fresh_replies)
        from src.repositories import personal_agent_batches_repo

        personal_agent_batches_repo().append_read_deps(
            self.batch_id, {"artifact_id": artifact_id, "thread_ids": added, "reply_ids": added_replies}
        )

    def _open(self, ref: str) -> tuple[dict, str, dict, Any]:
        from src.artifacts.service import service

        judged = _live_owner(self.user_id)
        artifact, level = _readable(judged, str(ref))
        return artifact, level, judged, service()

    def get(self, ref: str) -> dict[str, Any]:
        from src.artifacts.agent_access import UNTRUSTED_CONTENT_NOTICE, artifact_identity

        artifact, _level, _judged, svc = self._open(ref)
        self._record(str(artifact["id"]))
        return {
            "artifact_id": artifact["id"],
            **artifact_identity(artifact),
            "status": visible_status(artifact.get("status")),
            "head_version": artifact.get("head_version"),
            "updated_at": artifact.get("updated_at"),
            **svc.head_summary(artifact),
            "notice": UNTRUSTED_CONTENT_NOTICE,
        }

    def read(self, ref: str, *, offset: int = 0, limit: int = MAX_READ_CHARS, version: int | None = None) -> dict:
        from src.artifacts.agent_access import UNTRUSTED_CONTENT_NOTICE, fence_untrusted, read_content

        artifact, level, _judged, svc = self._open(ref)
        try:
            page = read_content(
                svc,
                artifact,
                level,
                version=version,
                representation="agent",
                offset=max(0, int(offset)),
                limit=min(max(1, int(limit)), MAX_READ_CHARS),
                client_key=None,
            )
        except ArtifactError as exc:
            raise OwnerReadError(exc.code) from exc
        self._record(str(artifact["id"]))
        page["content"] = fence_untrusted(page["content"])
        page["notice"] = UNTRUSTED_CONTENT_NOTICE
        return page

    def versions(self, ref: str) -> list[dict[str, Any]]:
        artifact, _level, _judged, svc = self._open(ref)
        rows = svc.repo.list_versions(artifact["id"])[:MAX_VERSIONS]
        self._record(str(artifact["id"]))
        return [
            {
                "number": row["number"],
                "title": row.get("title"),
                "note": row.get("note"),
                "summary": row.get("summary"),
                "created_at": row.get("created_at"),
            }
            for row in rows
        ]

    def diff(self, ref: str, older: int, newer: int) -> dict[str, Any]:
        from src.artifacts.agent_access import UNTRUSTED_CONTENT_NOTICE, fence_untrusted

        artifact, _level, _judged, svc = self._open(ref)
        live = {int(row["number"]) for row in svc.repo.list_versions(artifact["id"])}
        if int(older) not in live or int(newer) not in live:
            raise OwnerReadError("not_found")
        try:
            _content_type, body = svc.diff(artifact["id"], int(older), int(newer), "unified")
        except ArtifactError as exc:
            raise OwnerReadError(exc.code) from exc
        self._record(str(artifact["id"]))
        return {
            "artifact_id": artifact["id"],
            "older": int(older),
            "newer": int(newer),
            "diff": fence_untrusted(body[:MAX_READ_CHARS]),
            "notice": UNTRUSTED_CONTENT_NOTICE,
        }

    def comments(self, ref: str) -> list[dict[str, Any]]:
        from src.artifacts.agent_access import fence_untrusted
        from src.repositories import artifact_comments_repo

        artifact, level, judged, svc = self._open(ref)
        threads = svc.comment_page_filter(
            artifact,
            level,
            [
                thread
                for thread in artifact_comments_repo().list_threads(artifact["id"])
                if _thread_visible(judged, artifact, level, thread)
            ],
        )[:MAX_COMMENT_THREADS]
        named = svc._with_author_names(threads)
        self._record(
            str(artifact["id"]),
            [str(thread["id"]) for thread in named],
            [str(reply["id"]) for thread in named for reply in thread.get("replies") or []],
        )
        return [
            {
                "thread_id": thread["id"],
                "kind": thread.get("kind"),
                "page_id": thread.get("page_id"),
                "version": thread.get("version_number"),
                "status": thread.get("status"),
                "author": thread.get("author_name"),
                "body": fence_untrusted(str(thread.get("body") or "")[:MAX_COMMENT_CHARS]),
                "replies": [
                    {
                        "author": reply.get("author_name"),
                        "body": fence_untrusted(str(reply.get("body") or "")[:MAX_COMMENT_CHARS]),
                    }
                    for reply in thread.get("replies") or []
                ],
            }
            for thread in named
        ]
