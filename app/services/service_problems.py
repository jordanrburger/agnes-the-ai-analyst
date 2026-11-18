from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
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
WEBHOOK_ATTEMPTS = 3
WEBHOOK_RETRY_SECONDS = 2.0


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


def _post_outage(label: str, problems: list[Problem], url: str | None) -> None:
    from app.auth.public_url import shareable_origin
    from app.services.sync_notifier import _alert_webhook_url
    from services.telegram_bot.sender import post_webhook

    webhook = _alert_webhook_url()
    if not webhook:
        return
    lines = [f"Agnes: {_slack_safe(label)} reports a problem"]
    lines += [f"- {_slack_safe(p.title)}" + (f": {_slack_safe(p.body)}" if p.body else "") for p in problems]
    origin = shareable_origin()
    if origin and url:
        lines.append(f"{origin}{url}")
    for attempt in range(1, WEBHOOK_ATTEMPTS + 1):
        if post_webhook(webhook, {"text": "\n".join(lines)}) is not False:
            return
        if attempt < WEBHOOK_ATTEMPTS:
            time.sleep(WEBHOOK_RETRY_SECONDS * attempt)
    logger.warning(
        "service problems of %s: the alert webhook did not take them after %d tries", label, WEBHOOK_ATTEMPTS
    )


def report_problems(
    source: str, problems: Sequence[Problem], *, complete: bool, label: str, url: str | None = None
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
        new: list[Problem] = []
        for problem in clean:
            announced = announce_to_admins(_payload(source, problem, label, url), admin_ids)
            if announced and event_key(source, problem.key) not in before:
                new.append(problem)
        reported = {event_key(source, p.key) for p in clean}
        handled = before - reported if complete else set()
        for key in sorted(handled):
            inbox.resolve(key, NO_LONGER_REPORTED)
        for key in sorted(before - reported - handled):
            inbox.resolve_except(key, admin_ids, "You are no longer an admin")
    if new:
        _post_outage(label, new, url)
    return ProblemReport(
        open=sorted(k.removeprefix(prefix) for k in (reported | before) - handled),
        new=sorted(p.key for p in new),
        handled=sorted(k.removeprefix(prefix) for k in handled),
    )
