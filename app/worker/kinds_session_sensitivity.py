from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from app.worker.registry import Deferred
from src.repository_errors import RequiresPostgresBackend
from src.session_sensitivity.contract import CategoryResult, ChunkRecord, Provider
from src.session_sensitivity.events import SessionEvent, chat_events, checked_prefix, content_origin, session_events
from src.session_sensitivity.policy import (
    ERASE,
    NORMAL,
    SensitivityConfig,
    decide,
    erase_delay,
    missing_required,
    never_looser,
    provider_for,
    questions_version,
)

logger = logging.getLogger(__name__)

KIND = "session-sensitivity-rate"
CHAT = "chat"
CANDIDATE_LIMIT = 500
REDECIDE_PAGE = 200
LEASE_SECONDS = 600
BUDGET_SECONDS = LEASE_SECONDS * 0.8
BACKFILL_RETRY = timedelta(minutes=5)
BACKFILL_NEXT = timedelta(seconds=30)


def actions_digest(actions: Mapping[str, str]) -> str:
    return hashlib.sha256(json.dumps(dict(actions), sort_keys=True).encode()).hexdigest()[:16]


def _stored_categories(raw: object) -> dict[str, CategoryResult]:
    parsed: dict[str, CategoryResult] = {}
    if not isinstance(raw, dict):
        return parsed
    for name, entry in raw.items():
        if not isinstance(entry, dict) or entry.get("decision") not in ("yes", "no"):
            continue
        score = entry.get("score")
        parsed[name] = CategoryResult(
            score=float(score) if isinstance(score, (int, float)) else 0.0, decision=entry["decision"]
        )
    return parsed


def _window(payload: Mapping[str, Any]) -> tuple[datetime, datetime] | None:
    start, end = payload.get("from"), payload.get("to")
    if not start and not end:
        return None
    if not isinstance(start, str) or not isinstance(end, str):
        raise ValueError("a backfill window needs both from and to")
    bounds = []
    for value in (start, end):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        bounds.append(parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC))
    if bounds[0] > bounds[1]:
        raise ValueError("a backfill window must not end before it starts")
    return bounds[0], bounds[1]


def _running(last_event_at: datetime | None, config: SensitivityConfig, now: datetime) -> bool:
    return last_event_at is not None and last_event_at > now - timedelta(minutes=config.quiet_minutes)


def _erase_due(decision: str, last_event_at: datetime, config: SensitivityConfig) -> datetime | None:
    if decision != ERASE:
        return None
    return last_event_at + erase_delay(config)


def _due(unrated: Sequence[SessionEvent], last_event_at: datetime, config: SensitivityConfig, now: datetime) -> bool:
    if not unrated:
        return False
    chars = sum(len(event.text) for event in unrated)
    if chars >= config.seal_chars:
        return True
    oldest = min((event.at for event in unrated if event.at is not None), default=last_event_at)
    if oldest <= now - timedelta(minutes=config.tail_after_minutes) and chars >= config.min_tail_chars:
        return True
    return last_event_at <= now - timedelta(minutes=config.quiet_minutes)


def _last_event_at(events: Sequence[SessionEvent], row: Mapping[str, Any]) -> datetime:
    times = [event.at for event in events if event.at is not None]
    if times:
        return max(times)
    return row.get("end_at") or row.get("changed_at") or datetime.now(UTC)


def _source_events(row: Mapping[str, Any]) -> tuple[list[SessionEvent], list[str]]:
    if row["source"] == CHAT:
        return chat_events(row["thread_id"])
    return session_events(row["thread_id"], row["user_id"])


class _Run:
    def __init__(self, repo: Any, provider: Provider, config: SensitivityConfig) -> None:
        self.repo = repo
        self.provider = provider
        self.config = config
        self.digest = actions_digest(config.actions)
        self.held: list[tuple[str, str]] = []
        self.result: dict[str, Any] = _result()

    def redecide_on_actions(self, deadline: float) -> None:
        after = None
        erase_after = erase_delay(self.config)
        while time.monotonic() < deadline:
            rows = self.repo.actions_stale_page(self.digest, REDECIDE_PAGE, after)
            now = datetime.now(UTC)
            for row in rows:
                try:
                    self.redecide_row(row, now, erase_after)
                except Exception as exc:
                    logger.warning(
                        "session sensitivity: re-deciding %s failed: %s", row["thread_id"], type(exc).__name__
                    )
            if len(rows) < REDECIDE_PAGE:
                return
            after = (rows[-1]["source"], rows[-1]["thread_id"])

    def redecide_row(self, row: Mapping[str, Any], now: datetime, erase_after: timedelta) -> None:
        categories = _stored_categories(row["categories"])
        if not categories or missing_required(categories, self.config.actions):
            return
        decision = never_looser(
            row["decision"],
            decide(categories, self.config.actions),
            running=_running(row["last_event_at"], self.config, now),
        )
        if self.repo.redecide(
            row["source"],
            row["thread_id"],
            decision=decision,
            was_decision=row["decision"],
            was_rated_at=row["rated_at"],
            erase_after=erase_after,
            versions={**(row["versions"] or {}), "actions": self.digest},
        ):
            self.result["redecided"] += int(decision != row["decision"])
            if decision not in (NORMAL, row["decision"]):
                self.held.append((row["source"], row["thread_id"]))

    def error(self, row: Mapping[str, Any], reason: str) -> None:
        self.repo.record_error(
            row["source"],
            row["thread_id"],
            user_id=row["user_id"],
            provider=self.provider.name,
            error=reason,
            error_after=self.config.error_after_attempts,
        )
        self.result["errors"] += 1

    def finalize(self, row: Mapping[str, Any], categories: dict[str, CategoryResult]) -> None:
        final = decide(categories, self.config.actions)
        if final != row["decision"]:
            self.repo.redecide(
                row["source"],
                row["thread_id"],
                decision=final,
                was_decision=row["decision"],
                was_rated_at=row["rated_at"],
                erase_after=erase_delay(self.config),
            )
        self.repo.mark_seen(row["source"], row["thread_id"], at=row["changed_at"], was_rated_at=row["rated_at"])

    def session(self, row: Mapping[str, Any]) -> None:
        if row["owners"] != 1:
            logger.warning("session sensitivity: %s has %d owners; skipped", row["thread_id"], row["owners"])
            self.repo.mark_empty_seen(row["source"], row["thread_id"], user_id=None, at=row["changed_at"])
            return
        events, raw_lines = _source_events(row)
        now = datetime.now(UTC)
        stored = row["checked"] if isinstance(row["checked"], list) else []
        matched = checked_prefix(events, stored)
        rewritten = matched < len(stored)
        if rewritten:
            self.repo.shrink_checked(
                row["source"],
                row["thread_id"],
                checked=[[event.key, event.sha256] for event in events[:matched]],
                checked_chars=sum(len(event.text) for event in events[:matched]),
                was_rated_at=row["rated_at"],
            )
        if not events:
            self.repo.mark_empty_seen(row["source"], row["thread_id"], user_id=row["user_id"], at=row["changed_at"])
            return
        last_event_at = _last_event_at(events, row)
        running = _running(last_event_at, self.config, now)
        rated = row["rated_at"] is not None
        stored_categories = _stored_categories(row["categories"]) if rated else {}
        unrated = events[matched:]
        stale = rated and missing_required(stored_categories, self.config.actions)
        if not (
            rewritten
            or stale
            or row.get("requestioned")
            or row["status"] == "error"
            or _due(unrated, last_event_at, self.config, now)
        ):
            if rated and not unrated and not running:
                self.finalize(row, stored_categories)
            return
        self.rate(row, events, raw_lines, last_event_at, running)

    def rate(
        self,
        row: Mapping[str, Any],
        events: list[SessionEvent],
        raw_lines: list[str],
        last_event_at: datetime,
        running: bool,
    ) -> None:
        source, thread_id = row["source"], row["thread_id"]
        previous = [
            ChunkRecord(
                index=chunk["idx"], sha256=chunk["sha256"], chars=chunk["chars"], details=chunk["details"] or {}
            )
            for chunk in self.repo.chunk_details(source, thread_id)
        ]
        rating = self.provider.rate(
            content_id=thread_id,
            source=source,
            events=events,
            raw_lines=raw_lines,
            previous=previous,
            origin=content_origin(source, thread_id, row["user_id"]),
        )
        if rating.status != "ok":
            self.error(row, rating.error or "provider reported an error")
            return
        keys = [event.key for event in events]
        if rating.covered_through_key not in keys:
            self.error(row, "covered key is not among the events sent")
            return
        if missing_required(rating.categories, self.config.actions):
            self.error(row, "rating lacks a required category")
            return
        covered = keys.index(rating.covered_through_key) + 1
        previous_decision = row["decision"] if row["rated_at"] is not None else None
        decision = never_looser(previous_decision, decide(rating.categories, self.config.actions), running=running)
        saved = self.repo.save_rating(
            source,
            thread_id,
            user_id=row["user_id"],
            provider=self.provider.name,
            status="ok",
            error=None,
            categories={
                name: {"score": value.score, "decision": value.decision} for name, value in rating.categories.items()
            },
            extras=rating.extras,
            versions={**rating.versions, "actions": self.digest},
            checked=[[event.key, event.sha256] for event in events[:covered]],
            checked_chars=sum(len(event.text) for event in events[:covered]),
            decision=decision,
            last_event_at=last_event_at,
            chunks=[
                {"idx": chunk.index, "sha256": chunk.sha256, "chars": chunk.chars, "details": chunk.details}
                for chunk in rating.chunks
            ],
            erase_due_at=_erase_due(decision, last_event_at, self.config),
            content_seen_at=row["changed_at"] if covered == len(events) and not running else None,
            was_rated_at=row["rated_at"],
        )
        if not saved:
            return
        self.result["rated"] += 1
        if decision != NORMAL:
            self.held.append((source, thread_id))


def _result(skipped: str | None = None) -> dict[str, Any]:
    return {"rated": 0, "errors": 0, "redecided": 0, "skipped": skipped}


def run_session_sensitivity(payload: dict) -> dict | Deferred:
    from app.instance_config import get_session_sensitivity_config
    from src.repositories import session_classification_repo

    config = get_session_sensitivity_config()
    if config is None:
        return _result("switch_off")
    try:
        repo = session_classification_repo()
    except RequiresPostgresBackend:
        return _result("requires_postgres")
    window = _window(payload or {})
    with repo.rating_lease() as acquired:
        if not acquired:
            if window is not None:
                return Deferred(run_after=datetime.now(UTC) + BACKFILL_RETRY)
            return _result("already_running")
        result = _sweep(repo, config, window)
    if window is not None and _left_over(result):
        return Deferred(run_after=datetime.now(UTC) + BACKFILL_NEXT, payload=dict(payload))
    return result


def _left_over(result: Mapping[str, Any]) -> bool:
    cut_short = bool(result.get("budget_spent")) or result.get("candidates", 0) >= CANDIDATE_LIMIT
    return cut_short and result["rated"] + result["errors"] > 0


def _sweep(repo: Any, config: SensitivityConfig, window: tuple[datetime, datetime] | None) -> dict[str, Any]:
    deadline = time.monotonic() + BUDGET_SECONDS
    run = _Run(repo, provider_for(config, deadline), config)
    try:
        run.redecide_on_actions(deadline)
        candidates = repo.due_candidates(
            CANDIDATE_LIMIT, since=repo.enabled_since(), window=window, questions=questions_version(config)
        )
        run.result["candidates"] = len(candidates)
        for row in candidates:
            if time.monotonic() >= deadline:
                run.result["budget_spent"] = True
                break
            try:
                run.session(row)
            except Exception as exc:
                logger.warning("session sensitivity: rating %s failed: %s", row["thread_id"], type(exc).__name__)
                run.error(row, "rating failed")
    finally:
        if run.held:
            from src.session_purge import withdraw_held_signals

            for source in dict.fromkeys(key[0] for key in run.held):
                withdraw_held_signals([key[1] for key in run.held if key[0] == source], source)
    return run.result
