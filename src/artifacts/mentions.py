from __future__ import annotations

from typing import Any

from src.artifacts.errors import InvalidContent, MentionNotAllowed

MAX_MENTIONS = 20
EXCERPT_CHARS = 160
CANDIDATE_POOLS = (50, 250, 1000)


def _user_row(ref: str) -> dict | None:
    from src.repositories import users_repo

    repo = users_repo()
    if "@" in ref:
        return repo.get_by_email_ci(ref.strip())
    return repo.get_by_id(ref.strip())


def _is_person(row: dict | None) -> bool:
    from src.service_accounts import HUMAN_KIND

    return bool(row) and row.get("active") is not False and (row.get("kind") or HUMAN_KIND) == HUMAN_KIND


def user_can_read_thread(
    user_id: str,
    artifact: dict,
    *,
    author_user_id: str | None,
    own_access_only: bool = False,
    thread: dict | None = None,
) -> bool:
    from app.artifacts.access import effective_level, may_see_all_comments
    from app.auth.access import is_user_admin
    from src.repositories import users_repo

    row = users_repo().get_by_id(user_id)
    if not _is_person(row):
        return False
    is_admin = is_user_admin(user_id)
    judged = {**artifact, "visibility": "private"} if own_access_only and is_admin else artifact
    level = effective_level({**row, "is_admin": False if own_access_only else is_admin}, judged)
    if level is None:
        return False
    if thread is not None:
        from src.artifacts.service import service

        if not service().comment_page_filter(artifact, level, [thread]):
            return False
    return may_see_all_comments(level, artifact) or (author_user_id is not None and author_user_id == user_id)


def validate_mentions(refs: Any, *, artifact: dict, sender_id: str, thread_author_id: str | None) -> list[str]:
    if refs is None:
        return []
    if not isinstance(refs, (list, tuple)) or not all(isinstance(r, str) for r in refs):
        raise InvalidContent("mentions must be a list of user ids or emails")
    if len(refs) > MAX_MENTIONS:
        raise InvalidContent(f"at most {MAX_MENTIONS} people can be mentioned in one comment")
    resolved: list[str] = []
    for ref in refs:
        row = _user_row(ref) if ref.strip() else None
        if not _is_person(row):
            raise MentionNotAllowed(
                f"{ref.strip() or 'an empty mention'} is not a person who can be mentioned",
                hint="mention an active account by email or user id",
                extra={"mention": ref.strip()},
            )
        user_id = str(row["id"])
        if user_id == sender_id or user_id in resolved:
            continue
        if not user_can_read_thread(user_id, artifact, author_user_id=thread_author_id):
            name = str(row.get("name") or row.get("email") or user_id)
            raise MentionNotAllowed(
                f"{name} cannot read this thread, so they cannot be mentioned",
                hint="share the artifact with them first, or leave the mention out",
                extra={"user_id": user_id, "name": name},
            )
        resolved.append(user_id)
    return resolved


def mentionable_people(
    artifact: dict, *, query: str, sender_id: str, thread_author_id: str | None, limit: int = 8
) -> list[dict]:
    from src.repositories import users_repo

    found: list[dict] = []
    seen: set[str] = set()
    for pool in CANDIDATE_POOLS:
        candidates = users_repo().search_people(query, exclude_user_id=sender_id, limit=pool)
        for candidate in candidates:
            if candidate["user_id"] in seen:
                continue
            seen.add(candidate["user_id"])
            if user_can_read_thread(
                candidate["user_id"], artifact, author_user_id=thread_author_id, own_access_only=True
            ):
                found.append(candidate)
                if len(found) >= limit:
                    return found
        if len(candidates) < pool:
            break
    return found


def excerpt(body: str) -> str:
    from src.artifacts.comment_images import plain

    text = " ".join(plain(body).split())
    return text if len(text) <= EXCERPT_CHARS else text[: EXCERPT_CHARS - 1].rstrip() + "…"
