from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from src.corporate_memory.open_questions import closed_groups
from src.corporate_memory.scope import MemoryReader
from src.corporate_memory.open_questions import QUESTION_OPEN
from src.repositories.memory_open_questions_pg import QUESTION_DECIDED

DEFAULT_PERIOD = timedelta(days=7)
MAX_PERIOD = timedelta(days=92)
LIMIT = 100


class PeriodError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class ImprovedQuestion:
    question_id: str
    subject: str
    status: str
    people: int
    conversations: int
    closed_at: datetime
    decision_title: str | None = None
    reopened: bool = False


@dataclass
class Improvements:
    since: datetime
    until: datetime
    decisions: list[dict[str, Any]] = field(default_factory=list)
    items: list[dict[str, Any]] = field(default_factory=list)
    questions: list[ImprovedQuestion] = field(default_factory=list)
    questions_not_listed: int = 0


def period(since: datetime | None, until: datetime | None, *, now: datetime | None = None) -> tuple[datetime, datetime]:
    end = _aware(until) if until is not None else (now or datetime.now(UTC))
    start = _aware(since) if since is not None else end - DEFAULT_PERIOD
    if start >= end:
        raise PeriodError("empty_period")
    if end - start > MAX_PERIOD:
        raise PeriodError("period_too_long")
    return start, end


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _domain_names(ids: set[str]) -> dict[str, str]:
    from src.repositories import memory_domains_repo

    names: dict[str, str] = {}
    for domain_id in sorted(ids):
        row = memory_domains_repo().get(domain_id)
        if row is not None:
            names[domain_id] = str(row["name"])
    return names


def improvements(since: datetime, until: datetime) -> Improvements:
    from src.corporate_memory.question_screen import blocked_by, load_people
    from src.repositories import company_decisions_repo, improvement_proposals_repo

    decisions = company_decisions_repo().confirmed_between(since=since, until=until, limit=LIMIT)
    names = _domain_names({row["domain_id"] for row in decisions if row.get("domain_id")})
    for row in decisions:
        row["domain_name"] = names.get(row.get("domain_id") or "")
    titles = {row["id"]: row["title"] for row in decisions}
    items = improvement_proposals_repo().applied_between(
        since=since, until=until, limit=LIMIT, reader=MemoryReader.organisation()
    )
    people = load_people()
    listed: list[ImprovedQuestion] = []
    hidden = 0
    for group in closed_groups():
        if group.decided_at is None or not since <= _aware(group.decided_at) < until:
            continue
        if blocked_by([wording.subject for wording in group.wordings] or [group.subject], people) is not None:
            hidden += 1
            continue
        listed.append(
            ImprovedQuestion(
                question_id=group.question_id,
                subject=group.subject,
                status=group.closed_status or group.status,
                people=group.distinct_users,
                conversations=group.conversations,
                closed_at=group.decided_at,
                decision_title=titles.get(group.decision_id or ""),
                reopened=group.status == QUESTION_OPEN,
            )
        )
    listed.sort(key=lambda q: (-q.people, -q.conversations, q.question_id))
    return Improvements(
        since=since,
        until=until,
        decisions=decisions,
        items=items,
        questions=listed[:LIMIT],
        questions_not_listed=hidden + max(0, len(listed) - LIMIT),
    )


def _day(value: datetime) -> str:
    return f"{value.day} {value:%b %Y}"


def _line(text: Any) -> str:
    return " ".join(str(text or "").split())


def to_markdown(found: Improvements) -> str:
    lines = [f"# What we improved, {_day(found.since)} to {_day(found.until)}", ""]
    if found.questions or found.questions_not_listed:
        lines += ["## Questions we closed", ""]
        for q in found.questions:
            how = "decided" if q.status == QUESTION_DECIDED else "answered"
            asked = f"asked by {q.people} {'person' if q.people == 1 else 'people'}"
            decision = f": {_line(q.decision_title)}" if q.decision_title else ""
            again = ", reopened since" if q.reopened else ""
            lines.append(f"- {_line(q.subject)} ({asked}, {how}{decision}{again})")
        if found.questions_not_listed:
            lines.append(f"- and {found.questions_not_listed} more not listed here")
        lines.append("")
    if found.decisions:
        lines += ["## Decisions made", ""]
        for row in found.decisions:
            area = f" ({_line(row['domain_name'])})" if row.get("domain_name") else ""
            area += " (retired since)" if row.get("status") == "retired" else ""
            lines.append(f"- **{_line(row['title'])}**{area}: {_line(row['statement'])}")
        lines.append("")
    if found.items:
        lines += ["## What Agnes now knows", ""]
        for row in found.items:
            lines.append(f"- {_line(row.get('statement') or row.get('subject'))}")
        lines.append("")
    if len(lines) == 2:
        lines += ["Nothing was decided, approved or answered in this period.", ""]
    return "\n".join(lines)
