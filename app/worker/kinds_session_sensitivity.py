from __future__ import annotations

import contextvars
import logging
import time
from collections import deque
from collections.abc import Callable, Hashable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.worker.registry import Deferred
from src.repository_errors import RequiresPostgresBackend
from src.session_sensitivity.contract import CategoryResult, ChunkRecord, Provider, Rating, RatingPlan
from src.session_sensitivity.events import SessionEvent, chat_events, checked_prefix, content_origin, session_events
from src.session_sensitivity.builtin import thresholds_digest
from src.session_sensitivity.policy import (
    ERASE,
    NORMAL,
    RULE_CATEGORIES,
    SensitivityConfig,
    DecisionChange,
    actions_digest,
    category_entry,
    decide,
    erase_delay,
    floor_entry,
    missing_required,
    missing_rule,
    never_looser,
    provided_answers,
    provider_for,
    questions_version,
    rule_categories,
    stored_categories,
    with_provided,
)

logger = logging.getLogger(__name__)
BUILTIN_PROVIDER = "builtin"

KIND = "session-sensitivity-rate"
CHAT = "chat"
CANDIDATE_LIMIT = 500
REDECIDE_PAGE = 200
REDECIDE_SHARE = 0.5
LEASE_SECONDS = 600
BUDGET_SECONDS = LEASE_SECONDS * 0.8
CALL_SECONDS = LEASE_SECONDS * 0.9
BASIS_VERSIONS = ("model", "questions")
BACKFILL_RETRY = timedelta(minutes=5)
BACKFILL_NEXT = timedelta(seconds=30)
ONE_RETRY = timedelta(seconds=15)
ONE_WAITS = 20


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


def _active_at(snapshot: Mapping[str, Any], current: Mapping[str, Any]) -> datetime | None:
    times = [at for at in (snapshot.get("active_at"), current["last_event_at"]) if at is not None]
    return max(times) if times else None


def _source_events(row: Mapping[str, Any]) -> tuple[list[SessionEvent], list[str]]:
    if row["source"] == CHAT:
        return chat_events(row["thread_id"])
    return session_events(row["thread_id"], row["user_id"])


@dataclass(eq=False)
class _Job:
    row: Mapping[str, Any]
    events: list[SessionEvent]
    last_event_at: datetime
    running: bool
    checked: int
    plan: RatingPlan
    results: list[Any] = field(init=False)
    pending: deque[int] = field(init=False)
    in_flight: int = 0
    started: int = 0
    failed: bool = False
    cut: bool = False

    def __post_init__(self) -> None:
        self.results = [None] * len(self.plan.tasks)
        self.pending = deque(range(len(self.plan.tasks)))


class _Run:
    def __init__(
        self, repo: Any, provider: Provider, config: SensitivityConfig, now: tuple[str, str] | None = None
    ) -> None:
        self.now = now
        self.repo = repo
        self.provider = provider
        self.config = config
        self.digest = actions_digest(config.actions)
        self.thresholds = thresholds_digest(config.builtin_categories)
        self.held: list[tuple[str, str]] = []
        self.result: dict[str, Any] = _result()
        self.active: deque[_Job] = deque()
        self.open: set[_Job] = set()
        self.futures: dict[Future, list[tuple[_Job, int]]] = {}
        self.calls: dict[Hashable, Future] = {}
        self.answers: dict[Hashable, Any] = {}

    def redecide_on_actions(self, deadline: float) -> None:
        after = self.repo.redecide_cursor(self.digest)
        erase_after = erase_delay(self.config)
        cap = self.config.redecide_max_per_run
        pause = self.config.redecide_pause_ms / 1000
        seen = 0
        while time.monotonic() < deadline and (cap == 0 or seen < cap):
            page = REDECIDE_PAGE if cap == 0 else min(REDECIDE_PAGE, cap - seen)
            rows = self.repo.actions_stale_page(self.digest, page, after)
            seen += len(rows)
            now = datetime.now(UTC)
            for row in rows:
                try:
                    self.redecide_row(row, now, erase_after)
                except Exception as exc:
                    logger.warning(
                        "session sensitivity: re-deciding %s failed: %s", row["thread_id"], type(exc).__name__
                    )
            if len(rows) < page:
                self.repo.save_redecide_cursor(self.digest, None)
                return
            after = (rows[-1]["source"], rows[-1]["thread_id"])
            self.repo.save_redecide_cursor(self.digest, after)
            if cap and seen >= cap:
                return
            if pause:
                time.sleep(min(pause, max(0.0, deadline - time.monotonic())))

    def redecide_row(self, row: Mapping[str, Any], now: datetime, erase_after: timedelta) -> None:
        if missing_rule(stored_categories(row["categories"])[0], self.config.actions):
            self.rescan(row, now, erase_after)
            return

        def compute(current: Mapping[str, Any]) -> DecisionChange | None:
            if current["rated_at"] is None or (current["versions"] or {}).get("actions") == self.digest:
                return None
            categories, legacy = stored_categories(current["categories"])
            if missing_rule(categories, self.config.actions):
                return None
            active_at = _active_at(row, current)
            decision, fresh, partial = self.redecided(current, active_at, categories, legacy, now)
            if decision != fresh and not legacy and not partial and self.session_open(current, active_at, now):
                return None
            return DecisionChange(decision, versions={"actions": self.digest})

        self.write(row, compute, erase_after)

    def redecided(
        self,
        row: Mapping[str, Any],
        active_at: datetime | None,
        categories: Mapping[str, CategoryResult],
        legacy: bool,
        now: datetime,
    ) -> tuple[str, str, bool]:
        partial = missing_required(categories, self.config.actions)
        fresh = decide(categories, self.config.actions)
        decision = never_looser(
            row["decision"],
            fresh,
            running=self.session_open(row, active_at, now) or legacy or partial or self.awaits_thresholds(row),
        )
        return decision, fresh, partial

    def session_open(self, row: Mapping[str, Any], active_at: datetime | None, now: datetime) -> bool:
        return _running(active_at, self.config, now) or row["content_seen_at"] is None

    def awaits_thresholds(self, row: Mapping[str, Any]) -> bool:
        return (
            row.get("provider") == "builtin"
            and row.get("thresholds_version") != 0
            and bool(row.get("categories"))
            and (row.get("versions") or {}).get("thresholds", self.thresholds) != self.thresholds
        )

    def rescan(self, row: Mapping[str, Any], now: datetime, erase_after: timedelta) -> None:
        events, _raw = _source_events(row)
        checked = row["checked"] if isinstance(row["checked"], list) else []
        scanned = rule_categories(events[: checked_prefix(events, checked)], self.config.actions)

        def compute(current: Mapping[str, Any]) -> DecisionChange | None:
            if (
                current["rated_at"] is None
                or current["rated_at"] != row["rated_at"]
                or current["checked"] != row["checked"]
                or (current["versions"] or {}).get("actions") == self.digest
            ):
                return None
            categories, legacy = stored_categories(current["categories"])
            if not missing_rule(categories, self.config.actions):
                return None
            rules = with_provided(scanned, provided_answers(current["categories"]))
            merged = {**categories, **{name: value for name, (value, _by) in rules.items()}}
            active_at = _active_at(row, current)
            decision, fresh, _partial = self.redecided(current, active_at, merged, legacy, now)
            settled = decision == fresh or (
                self.awaits_thresholds(current) and not self.session_open(current, active_at, now)
            )
            return DecisionChange(
                decision,
                categories={name: category_entry(name, value, by, floor=legacy) for name, (value, by) in rules.items()},
                versions={"actions": self.digest} if settled else {},
                archive=True,
            )

        self.write(row, compute, erase_after)

    def write(
        self,
        row: Mapping[str, Any],
        compute: Callable[[Mapping[str, Any]], DecisionChange | None],
        erase_after: timedelta,
    ) -> None:
        written = self.repo.update_decision(row["source"], row["thread_id"], compute, erase_after=erase_after)
        if written is not None:
            previous, change = written
            self.counted(row, previous, change.decision)

    def counted(self, row: Mapping[str, Any], previous: str, decision: str) -> None:
        self.result["redecided"] += int(decision != previous)
        if decision not in (NORMAL, previous):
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

    def finalize(self, row: Mapping[str, Any]) -> None:
        def compute(current: Mapping[str, Any]) -> DecisionChange | None:
            if (
                current["rated_at"] != row["rated_at"]
                or (current["versions"] or {}).get("actions", self.digest) != self.digest
            ):
                return None
            categories, legacy = stored_categories(current["categories"])
            final = never_looser(current["decision"], decide(categories, self.config.actions), running=legacy)
            return None if final == current["decision"] else DecisionChange(final)

        self.repo.update_decision(row["source"], row["thread_id"], compute, erase_after=erase_delay(self.config))
        self.repo.mark_seen(row["source"], row["thread_id"], at=row["changed_at"], was_rated_at=row["rated_at"])

    def session(self, row: Mapping[str, Any]) -> _Job | None:
        if row["owners"] != 1:
            logger.warning("session sensitivity: %s has %d owners; skipped", row["thread_id"], row["owners"])
            self.repo.mark_empty_seen(row["source"], row["thread_id"], user_id=None, at=row["changed_at"])
            return None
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
            return None
        last_event_at = _last_event_at(events, row)
        running = _running(last_event_at, self.config, now) and (row["source"], row["thread_id"]) != self.now
        rated = row["rated_at"] is not None
        scored, legacy = stored_categories(row["categories"]) if rated else ({}, False)
        unrated = events[matched:]
        stale = rated and missing_required(scored, self.config.actions)
        if not (
            rewritten
            or stale
            or row.get("requestioned")
            or row["status"] == "error"
            or _due(unrated, last_event_at, self.config, now)
            or (bool(unrated) and (row["source"], row["thread_id"]) == self.now)
        ):
            if rated and not unrated and not running:
                self.finalize(row)
            return None
        source, thread_id = row["source"], row["thread_id"]
        previous = [
            ChunkRecord(
                index=chunk["idx"], sha256=chunk["sha256"], chars=chunk["chars"], details=chunk["details"] or {}
            )
            for chunk in self.repo.chunk_details(source, thread_id)
        ]
        plan = self.provider.plan(
            content_id=thread_id,
            source=source,
            events=events,
            raw_lines=raw_lines,
            previous=previous,
            origin=content_origin(source, thread_id, row["user_id"]),
        )
        return _Job(row=row, events=events, last_event_at=last_event_at, running=running, checked=matched, plan=plan)

    def save(self, job: _Job, rating: Rating) -> None:
        row, events, last_event_at = job.row, job.events, job.last_event_at
        source, thread_id = row["source"], row["thread_id"]
        if rating.status != "ok":
            self.error(row, rating.error or "provider reported an error")
            if rating.chunks and row["rated_at"] is None:
                self.repo.store_chunks(
                    source,
                    thread_id,
                    [
                        {"idx": chunk.index, "sha256": chunk.sha256, "chars": chunk.chars, "details": chunk.details}
                        for chunk in rating.chunks
                    ],
                )
            return
        keys = [event.key for event in events]
        if rating.covered_through_key not in keys:
            self.error(row, "covered key is not among the events sent")
            return
        if missing_required(rating.categories, self.config.actions):
            self.error(row, "rating lacks a required category")
            return
        covered = keys.index(rating.covered_through_key) + 1
        if covered < len(events) and covered <= self.stored_coverage(job, rating):
            self.error(row, _no_progress(job))
            return
        provided = {name: value for name, value in rating.categories.items() if name not in RULE_CATEGORIES}
        answered = {} if self.provider.name == BUILTIN_PROVIDER else rating.categories
        rules = with_provided(rule_categories(events[:covered], self.config.actions), answered)
        categories = {**provided, **{name: value for name, (value, _by) in rules.items()}}
        previous_decision = row["decision"] if row["rated_at"] is not None else None
        legacy = previous_decision is not None and stored_categories(row["categories"])[1]
        decision = never_looser(
            previous_decision,
            decide(categories, self.config.actions),
            running=job.running or covered < len(events) or legacy,
        )
        stored = {
            **{name: category_entry(name, value) for name, value in provided.items()},
            **{name: category_entry(name, value, by, floor=legacy) for name, (value, by) in rules.items()},
        }
        if legacy:
            stored |= {name: floor_entry() for name in RULE_CATEGORIES if name not in stored}
        saved = self.repo.save_rating(
            source,
            thread_id,
            user_id=row["user_id"],
            provider=self.provider.name,
            status="ok",
            error=None,
            categories=stored,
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
            content_seen_at=row["changed_at"] if covered == len(events) and not job.running else None,
            was_rated_at=row["rated_at"],
        )
        if not saved:
            return
        self.result["rated"] += 1
        self.result["partial"] += int(covered < len(events))
        if decision != NORMAL:
            self.held.append((source, thread_id))

    def stored_coverage(self, job: _Job, rating: Rating) -> int:
        stored = job.row["versions"] or {}
        if job.row["provider"] != self.provider.name:
            return 0
        if any(stored.get(key) != rating.versions.get(key) for key in BASIS_VERSIONS):
            return 0
        return job.checked

    def rate_all(self, candidates: Sequence[Mapping[str, Any]], deadline: float, call_deadline: float) -> None:
        rows = deque(candidates)
        concurrency = max(1, self.config.concurrency)
        pool = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="session-sensitivity")
        try:
            while True:
                self.fill(rows, concurrency, deadline, pool)
                if not self.futures:
                    break
                remaining = call_deadline - time.monotonic()
                if remaining <= 0:
                    break
                done, _ = wait(list(self.futures), timeout=remaining, return_when=FIRST_COMPLETED)
                if not done:
                    break
                for future in done:
                    self.collect(future)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        if rows or self.active or self.futures:
            self.result["budget_spent"] = True
        for waiting in self.futures.values():
            for job, _index in waiting:
                job.cut = True
        for future in list(self.futures):
            self.collect(future)
        self.active.clear()
        for job in list(self.open):
            job.cut = job.cut or bool(job.pending or job.in_flight)
            job.pending.clear()
            job.in_flight = 0
            if job.started:
                self.complete(job)
        self.open.clear()

    def fill(self, rows: deque[Mapping[str, Any]], concurrency: int, deadline: float, pool: ThreadPoolExecutor) -> None:
        while len(self.futures) < concurrency and time.monotonic() < deadline:
            if rows and len(self.active) < concurrency:
                self.admit(rows.popleft())
                continue
            if not self.active:
                return
            job = self.active.popleft()
            index = job.pending.popleft()
            job.started += 1
            if job.pending:
                self.active.append(job)
            self.dispatch(job, index, pool)

    def dispatch(self, job: _Job, index: int, pool: ThreadPoolExecutor) -> None:
        key = job.plan.key(index)
        if key is not None and key in self.answers:
            job.results[index] = self.answers[key]
            if not job.pending and not job.in_flight:
                self.complete(job)
            return
        job.in_flight += 1
        if key is not None and key in self.calls:
            self.futures[self.calls[key]].append((job, index))
            return
        future = pool.submit(contextvars.copy_context().run, job.plan.tasks[index])
        self.futures[future] = [(job, index)]
        if key is not None:
            self.calls[key] = future

    def admit(self, row: Mapping[str, Any]) -> None:
        try:
            job = self.session(row)
        except Exception as exc:
            logger.warning("session sensitivity: rating %s failed: %s", row["thread_id"], type(exc).__name__)
            self.error(row, "rating failed")
            return
        if job is None:
            return
        self.open.add(job)
        if job.pending:
            self.active.append(job)
        else:
            self.complete(job)

    def collect(self, future: Future) -> None:
        waiting = self.futures.pop(future)
        first, first_index = waiting[0]
        key = first.plan.key(first_index)
        if key is not None:
            self.calls.pop(key, None)
        try:
            value = future.result()
        except Exception as exc:
            logger.warning("session sensitivity: a call for %s failed: %s", first.row["thread_id"], type(exc).__name__)
            for job, _index in waiting:
                job.in_flight -= 1
                job.failed = True
                job.pending.clear()
                if job in self.active:
                    self.active.remove(job)
        else:
            if key is not None:
                self.answers[key] = value
            for job, index in waiting:
                job.in_flight -= 1
                job.results[index] = value
            self.remember(first, first_index)
        for job, _index in waiting:
            if job in self.open and not job.pending and not job.in_flight:
                self.complete(job)

    def remember(self, job: _Job, index: int) -> None:
        try:
            job.plan.answered(index, job.results[index])
        except Exception as exc:
            logger.warning(
                "session sensitivity: keeping an answer for %s failed: %s", job.row["thread_id"], type(exc).__name__
            )

    def complete(self, job: _Job) -> None:
        self.open.discard(job)
        try:
            self.save(job, job.plan.finish(job.results))
        except Exception as exc:
            logger.warning("session sensitivity: rating %s failed: %s", job.row["thread_id"], type(exc).__name__)
            self.error(job.row, "rating failed")


def _no_progress(job: _Job) -> str:
    if job.failed:
        return "a provider call failed"
    if job.cut:
        return "run budget spent"
    return "rating covers no more than the stored one"


def _result(skipped: str | None = None) -> dict[str, Any]:
    return {"rated": 0, "partial": 0, "errors": 0, "redecided": 0, "skipped": skipped}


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
    one = _one(payload or {})
    with repo.rating_lease() as acquired:
        if not acquired:
            if one is not None and int((payload or {}).get("waits") or 0) < ONE_WAITS:
                return Deferred(
                    run_after=datetime.now(UTC) + ONE_RETRY,
                    payload={**payload, "waits": int(payload.get("waits") or 0) + 1},
                )
            if window is not None:
                return Deferred(run_after=datetime.now(UTC) + BACKFILL_RETRY)
            return _result("already_running")
        result = _sweep(repo, config, window, one)
    if window is not None and _left_over(result):
        return Deferred(run_after=datetime.now(UTC) + BACKFILL_NEXT, payload=dict(payload))
    return result


def _left_over(result: Mapping[str, Any]) -> bool:
    cut_short = bool(result.get("budget_spent")) or result.get("candidates", 0) >= CANDIDATE_LIMIT
    return cut_short and result["rated"] + result["errors"] > 0


def _one(payload: Mapping[str, Any]) -> tuple[str, str] | None:
    source, thread_id = payload.get("source"), payload.get("thread_id")
    if not source and not thread_id:
        return None
    if not isinstance(source, str) or not isinstance(thread_id, str) or not source or not thread_id:
        raise ValueError("rating one conversation needs both source and thread_id")
    return source, thread_id


def enqueue_rating_now(source: str, thread_id: str) -> bool:
    from app.worker.registry import job_max_attempts
    from src.repositories import jobs_repo

    try:
        row = jobs_repo().enqueue(
            KIND,
            {"source": source, "thread_id": thread_id},
            max_attempts=job_max_attempts(KIND),
            idempotency_key=f"{KIND}:{source}:{thread_id}:{datetime.now(UTC):%Y%m%d%H%M}",
        )
    except Exception:
        logger.warning("session sensitivity: could not queue a rating of %s/%s", source, thread_id, exc_info=True)
        return False
    return row is not None


def _sweep(
    repo: Any,
    config: SensitivityConfig,
    window: tuple[datetime, datetime] | None,
    one: tuple[str, str] | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    deadline = started + BUDGET_SECONDS
    call_deadline = started + CALL_SECONDS
    run = _Run(repo, provider_for(config, call_deadline), config, now=one)
    try:
        if one is None:
            run.redecide_on_actions(started + BUDGET_SECONDS * REDECIDE_SHARE)
        candidates = repo.due_candidates(
            CANDIDATE_LIMIT,
            since=repo.enabled_since(),
            window=window,
            questions=questions_version(config),
            only=one,
        )
        run.result["candidates"] = len(candidates)
        run.rate_all(candidates, deadline, call_deadline)
    finally:
        if run.held:
            from src.session_purge import withdraw_held_signals

            for source in dict.fromkeys(key[0] for key in run.held):
                withdraw_held_signals([key[1] for key in run.held if key[0] == source], source)
    return run.result
