from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

KIND = "service_problem"
TARGET_TYPE = "service_problem_source"
EVENT_PREFIX = "service_problem:"
MAX_PROBLEMS = 100
TITLE_MAX = 200
BODY_MAX = 500
KEY_PATTERN = re.compile(r"[a-z0-9][a-z0-9._:-]{0,99}")
SOURCE_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{0,30}(?::[A-Za-z0-9._-]{1,64}){1,3}")
NO_LONGER_REPORTED = "No longer reported"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
POST_LEASE_SECONDS = 120


class InvalidProblems(ValueError):
    pass


@dataclass(frozen=True)
class Problem:
    key: str
    title: str
    body: str | None = None


@dataclass(frozen=True)
class ProblemReport:
    open: list[str]
    new: list[str]
    handled: list[str]


def _folded(value: str | None, limit: int, field: str, key: str) -> str | None:
    if value is None:
        return None
    if _CONTROL.search(value.replace("\n", " ").replace("\t", " ").replace("\r", " ")):
        raise InvalidProblems(f"{field} of {key!r} has a control character")
    text = " ".join(value.split())
    if len(text) > limit:
        raise InvalidProblems(f"{field} of {key!r} is longer than {limit} characters")
    return text or None


def validated(problems: Sequence[Problem]) -> list[Problem]:
    if len(problems) > MAX_PROBLEMS:
        raise InvalidProblems(f"at most {MAX_PROBLEMS} problems per report")
    seen: set[str] = set()
    clean: list[Problem] = []
    for problem in problems:
        if not KEY_PATTERN.fullmatch(problem.key):
            raise InvalidProblems(f"key {problem.key!r} must match {KEY_PATTERN.pattern}")
        if problem.key in seen:
            raise InvalidProblems(f"key {problem.key!r} is listed twice")
        seen.add(problem.key)
        title = _folded(problem.title, TITLE_MAX, "title", problem.key)
        if not title:
            raise InvalidProblems(f"title of {problem.key!r} is empty")
        clean.append(Problem(problem.key, title, _folded(problem.body, BODY_MAX, "body", problem.key)))
    return clean


def event_key(source: str, key: str) -> str:
    return f"{EVENT_PREFIX}{source}:{key}"


@contextmanager
def _source_lock(inbox: Any, source: str) -> Iterator[None]:
    import sqlalchemy as sa

    with inbox.engine.connect() as conn:
        conn.execute(sa.text("SELECT pg_advisory_lock(hashtextextended(:k, 0))"), {"k": EVENT_PREFIX + source})
        try:
            yield
        finally:
            conn.execute(sa.text("SELECT pg_advisory_unlock(hashtextextended(:k, 0))"), {"k": EVENT_PREFIX + source})


def _payload(source: str, problem: Problem, label: str, url: str | None) -> dict[str, Any]:
    return {
        "kind": KIND,
        "title": f"{label}: {problem.title}",
        "body": problem.body,
        "url": url,
        "event_key": event_key(source, problem.key),
        "target_type": TARGET_TYPE,
        "target_id": source,
    }


def _slack_safe(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _post_text(label: str, problems: list[Problem], url: str | None) -> str:
    from app.auth.public_url import shareable_origin

    lines = [f"Agnes: {_slack_safe(label)} reports a problem"]
    lines += [f"- {_slack_safe(p.title)}" + (f": {_slack_safe(p.body)}" if p.body else "") for p in problems]
    origin = shareable_origin()
    if origin and url:
        lines.append(f"{origin}{url}")
    return "\n".join(lines)


def _queue_post(source: str, label: str, problems: list[Problem], url: str | None) -> tuple[dict, str] | None:
    from app.services.sync_notifier import _alert_webhook_url
    from src.repositories import service_problem_posts_repo

    if not _alert_webhook_url():
        return None
    token = uuid.uuid4().hex
    try:
        post = service_problem_posts_repo().enqueue_claimed(
            source=source,
            event_keys=[event_key(source, p.key) for p in problems],
            body=_post_text(label, problems, url),
            token=token,
            lease_seconds=POST_LEASE_SECONDS,
        )
    except Exception:
        logger.warning("service problems of %s: the alert post could not be queued", source, exc_info=True)
        return None
    return post, token


def _send(webhook: str, payload: dict[str, Any]) -> bool:
    from services.telegram_bot.sender import post_webhook

    return bool(post_webhook(webhook, payload))


def deliver_post(post: dict[str, Any], token: str, *, repo: Any = None, send: Any = None) -> str:
    from app.services.sync_notifier import _alert_webhook_url
    from app.worker.kinds_agent_job_deliveries import MAX_ATTEMPTS, backoff_seconds
    from src.repositories import notifications_inbox_repo, service_problem_posts_repo

    posts = repo or service_problem_posts_repo()
    attempts = int(post["attempts"])
    if attempts > MAX_ATTEMPTS:
        posts.finish(post["id"], token, "dead", "attempts_exhausted")
        return "dead"
    webhook = _alert_webhook_url()
    if not webhook:
        posts.finish(post["id"], token, "discarded", "webhook_unset")
        return "discarded"
    prefix = f"{EVENT_PREFIX}{post['source']}:"
    still_open = {str(row["event_key"]) for row in notifications_inbox_repo().open_by_event_prefix(KIND, prefix)}
    if not still_open & set(post["event_keys"] or []):
        posts.finish(post["id"], token, "discarded", "resolved")
        return "discarded"
    if (send or _send)(webhook, {"text": post["body"]}):
        posts.finish(post["id"], token, "delivered")
        return "delivered"
    if attempts >= MAX_ATTEMPTS:
        posts.finish(post["id"], token, "dead", "post_failed")
        logger.warning(
            "service problems of %s: the alert webhook did not take them after %d tries", post["source"], attempts
        )
        return "dead"
    posts.retry(post["id"], token, datetime.now(UTC) + timedelta(seconds=backoff_seconds(attempts)), "post_failed")
    return "retry"


def _owed_admins(
    inbox: Any, source: str, since: Mapping[str, datetime], admin_ids: Sequence[str]
) -> tuple[dict[str, list[str]], set[str]]:
    if not since or not admin_ids:
        return {}, set()
    keys = {event_key(source, key): key for key in since}
    reached: dict[str, set[str]] = {key: set() for key in since}
    opened: set[str] = set()
    for row in inbox.recipients_by_event_key(KIND, list(keys)):
        key = keys[str(row["event_key"])]
        if row["open"] or row["created_at"] >= since[key]:
            reached[key].add(str(row["user_id"]))
        if row["open"] and row["created_at"] < since[key]:
            opened.add(key)
    owed = {key: [user_id for user_id in admin_ids if user_id not in reached[key]] for key in since}
    return {key: user_ids for key, user_ids in owed.items() if user_ids}, opened


def _unposted(source: str, since: Mapping[str, datetime]) -> set[str]:
    from src.repositories import service_problem_posts_repo

    if not since:
        return set()
    queued = service_problem_posts_repo().last_queued_at(source, [event_key(source, key) for key in since])
    unposted = set()
    for key, at in since.items():
        last = queued.get(event_key(source, key))
        if last is None or last < at:
            unposted.add(key)
    return unposted


def owes_announcement(source: str, since: Mapping[str, datetime]) -> bool:
    from app.notifications import admin_recipients
    from src.repositories import notifications_inbox_repo

    if not since:
        return False
    owed, _ = _owed_admins(notifications_inbox_repo(), source, since, [r["id"] for r in admin_recipients()])
    return bool(owed)


def report_problems(
    source: str,
    problems: Sequence[Problem],
    *,
    complete: bool,
    label: str,
    url: str | None = None,
    announce: Collection[str] | None = None,
    retry: Mapping[str, datetime] | None = None,
    deliver: bool = True,
) -> ProblemReport:
    from app.notifications import INBOX_KEY_MAX, admin_recipients
    from app.services.rolling_notify import announce_to_admins
    from src.repositories import notifications_inbox_repo

    if not SOURCE_PATTERN.fullmatch(source):
        raise InvalidProblems(f"source {source!r} must match {SOURCE_PATTERN.pattern}")
    clean = validated(problems)
    too_long = [p.key for p in clean if len(event_key(source, p.key)) > INBOX_KEY_MAX]
    if too_long:
        raise InvalidProblems(f"key {too_long[0]!r} is too long for this source")
    inbox = notifications_inbox_repo()
    prefix = f"{EVENT_PREFIX}{source}:"
    admin_ids = [r["id"] for r in admin_recipients()]
    if not admin_ids:
        logger.warning("service problems of %s: no admin to tell", source)
    with _source_lock(inbox, source):
        before = {str(row["event_key"]) for row in inbox.open_by_event_prefix(KIND, prefix)}
        waiting = {k: at for k, at in (retry or {}).items() if announce is not None and k not in announce}
        owed, opened = _owed_admins(inbox, source, waiting, admin_ids)
        unposted = _unposted(source, {k: waiting[k] for k in owed if k not in opened})
        new: list[Problem] = []
        reported: set[str] = set()
        for problem in clean:
            key = event_key(source, problem.key)
            if announce is not None and problem.key not in announce:
                if problem.key in owed:
                    reported.add(key)
                    payload = _payload(source, problem, label, url)
                    if announce_to_admins(payload, admin_ids, only=owed[problem.key]) and problem.key in unposted:
                        new.append(problem)
                elif key in before:
                    reported.add(key)
                    inbox.resolve_except(key, admin_ids, "You are no longer an admin")
                continue
            reported.add(key)
            announced = announce_to_admins(_payload(source, problem, label, url), admin_ids)
            if announced and key not in before:
                new.append(problem)
        handled = before - reported if complete else set()
        for key in sorted(handled):
            inbox.resolve(key, NO_LONGER_REPORTED)
        for key in sorted(before - reported - handled):
            inbox.resolve_except(key, admin_ids, "You are no longer an admin")
        queued = _queue_post(source, label, new, url) if new else None
    if queued is not None and deliver:
        try:
            deliver_post(*queued)
        except Exception:
            logger.warning(
                "service problems of %s: the first post failed; the outbox retries it", source, exc_info=True
            )
    return ProblemReport(
        open=sorted(k.removeprefix(prefix) for k in (reported | before) - handled),
        new=sorted(p.key for p in new),
        handled=sorted(k.removeprefix(prefix) for k in handled),
    )
