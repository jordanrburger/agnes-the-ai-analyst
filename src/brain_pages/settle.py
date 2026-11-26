from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from src.artifacts.errors import ArtifactError
from src.artifacts.pages import home_page_id
from src.brain_pages import comments
from src.brain_pages.audience import brain_from_key, item_in_brain
from src.brain_pages.classify import Classification, classify_comment, likely_items, quote_sentence_ids
from src.brain_pages.load import org_reader

logger = logging.getLogger(__name__)

SYNC_KIND = "brain-pages-sync"
SETTLE_KIND = "brain-pages-settle"
GIVE_UP_AFTER = timedelta(hours=24)
GAVE_UP = "Thanks. Agnes could not confirm a change from this comment."
MAX_HOPS = 5
STATEMENT_CHARS = 400
CLASSIFY_LIMIT = 50
COUNTS = (
    "classified_correction",
    "classified_new_knowledge",
    "classified_structure",
    "classified_none",
    "unclassified",
    "limited",
    "closed_gone",
    "withdrawn",
    "replied_applied",
    "replied_rejected",
    "replied_no_change",
    "replied_structure",
    "still_open",
    "expired",
    "failed",
)
NO_CHANGE = "No change: Agnes looked at this and found nothing to change on the page."
STRUCTURE_REPLY = "Thanks, Agnes will use this when it next arranges the pages."
STRUCTURE_NOTE = "Agnes will use this when it next arranges the pages."
NOT_ON_PAGE = "Thanks, a reviewer applied this change. It is not on a page, because of who would see it in a session."
ELSEWHERE = "Thanks, a reviewer applied this change. It is not on this page, because of who would see it in a session."
APPLIED_GENERIC = "Thanks, a reviewer applied this change."
DECLINED = "Thanks. A reviewer declined this change."
DECLINED_NOTE = "A reviewer declined this change."
REMOVED = "Thanks, this is no longer on the page."
NOT_TAKEN = "Thanks. Agnes could not take this comment into its memory. Please tell Agnes in a conversation instead."
PAGE_GONE = "Thanks. This page was replaced before Agnes could read your comment. Please comment on the current page."
NOTHING_CHANGED = "Nothing on the page changed."
OUT_OF_PAGE_LINE = "- A reviewer applied a change that is not on this page, because of who would see it in a session."
OUT_OF_PAGE_REASON = "- Something not on this page: {reason}"
OUT_OF_PAGE_REMOVED = "- Something that is not on this page was removed."
RETRY_STATUSES = (429,)
DONE_VERBS = {"rename": "renamed", "move": "moved", "merge": "merged", "split": "split"}
INTO_KINDS = ("merge", "split")

HELD = "held"
APPLIED = "applied"
REMOVED_OUTCOME = "removed"
UNPLACED = "unplaced"
ELSEWHERE_OUTCOME = "elsewhere"
REJECTED = "rejected"
NO_CHANGE_OUTCOME = "no_change"
EXPIRED = "expired"
NOT_RECEIVED = "not_received"
LIMIT = "limit"
NOT_TAKEN_OUTCOME = "not_taken"
FIXED = (NOT_RECEIVED, LIMIT, NOT_TAKEN_OUTCOME)
CHANGED_OUTCOMES = (APPLIED, REMOVED_OUTCOME)
APPLIED_OUTCOMES = (APPLIED, REMOVED_OUTCOME, UNPLACED, ELSEWHERE_OUTCOME)
FIXED_TEXTS = {LIMIT: comments.LIMIT_REPLY, NOT_TAKEN_OUTCOME: NOT_TAKEN}
REASONS = {
    REJECTED: "a reviewer declined this change.",
    NO_CHANGE_OUTCOME: "Agnes found nothing to change.",
    EXPIRED: "Agnes could not confirm a change.",
    NOT_TAKEN_OUTCOME: "Agnes could not take this into its memory.",
    LIMIT: "you reached today's limit for corrections.",
}


@dataclass
class Outcome:
    name: str
    text: str = ""
    status: str = "dismissed"
    version: int | None = None
    note: str | None = None
    statement: str = ""


def _flat(text: Any) -> str:
    return " ".join(str(text or "").split())


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _actor() -> dict:
    from app.auth.system_users import ensure_brain_user

    brain = ensure_brain_user()
    return {"id": brain["id"], "email": brain.get("email"), "name": brain.get("name"), "is_admin": False}


def reply_in_thread(thread_id: str, text: str) -> None:
    from src.artifacts.service import service
    from src.repositories import brain_pages_repo

    link = brain_pages_repo().comment_link(thread_id)
    if link is None:
        return
    service().reply(actor=_actor(), artifact_id=str(link["artifact_id"]), thread_id=thread_id, body=text)


def request_settle() -> None:
    from app.worker.registry import job_max_attempts
    from src.brain_pages.sync import enabled
    from src.repositories import jobs_repo

    try:
        if not enabled():
            return
        jobs_repo().enqueue(SETTLE_KIND, {}, max_attempts=job_max_attempts(SETTLE_KIND), idempotency_key=SETTLE_KIND)
    except Exception:
        logger.warning("brain pages: could not queue a settle run; the scheduled run picks it up", exc_info=True)


def _sync_ran_since(moment: datetime | None) -> bool:
    from src.repositories import jobs_repo

    if moment is None:
        return False
    for job in jobs_repo().list(status="done", kind=SYNC_KIND, limit=5):
        started = job.get("started_at")
        result = (job.get("payload_json") or {}).get("result") or {}
        if started is not None and started > moment and "skipped" not in result:
            return True
    return False


def _queue_sync() -> None:
    from src.brain_pages.sync import request_sync

    request_sync()


def _live_head(artifact_id: str) -> int | None:
    from src.repositories import artifacts_repo

    row = artifacts_repo().get(artifact_id)
    if row is None or row.get("status") == "trashed" or not row.get("head_version"):
        return None
    return int(row["head_version"])


def _head_items(repo: Any, artifact_id: str) -> tuple[dict[str, int], int] | None:
    head = _live_head(artifact_id)
    if head is None:
        return None
    record = repo.page_record(artifact_id, head) or {}
    return {str(k): int(v) for k, v in (record.get("items") or {}).items()}, head


def _topic_page(repo: Any, item_id: str, near: str) -> tuple[str, str] | None:
    places = [p for p in repo.item_pages([item_id]).get(item_id, []) if p.get("artifact_id")]
    if not places:
        return None
    topic = repo.topic_by_artifact(near)
    area = next((a for a in repo.areas() if topic and a["slug"] == topic["area_slug"]), None)
    brain = area["audience_key"] if area else None
    place = min(places, key=lambda p: (str(p["artifact_id"]) != near, p["audience_key"] != brain))
    artifact_id = str(place["artifact_id"])
    return artifact_id, home_page_id(artifact_id)


def _final(exc: ArtifactError) -> bool:
    return exc.status < 500 and exc.status not in RETRY_STATUSES


def _proposal(proposal_id: str) -> dict | None:
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import MERGED_INTO_KEY, STATUS_MERGED

    repo = improvement_proposals_repo()
    found = repo.get(proposal_id, reader=org_reader())
    for _ in range(MAX_HOPS):
        if found is None or found.get("status") != STATUS_MERGED:
            return found
        into = (found.get("payload") or {}).get(MERGED_INTO_KEY)
        found = repo.get(str(into), reader=org_reader()) if into else None
    return found


def _item(item_id: str) -> dict | None:
    from src.repositories import memory_items_repo

    found = memory_items_repo().get(item_id, reader=org_reader())
    return dict(found) if found else None


def _revision_text(artifact_id: str, version: int) -> str | None:
    from src.artifacts.selectors import anchorable_text_of_html
    from src.artifacts.service import service

    try:
        return anchorable_text_of_html(service().read_html_text(artifact_id, version))
    except ArtifactError:
        logger.info("brain pages: v%s of %s cannot be read to map a comment", version, artifact_id)
        return None


class Settle:
    def __init__(self) -> None:
        from src.repositories import artifact_comments_repo, brain_pages_repo, memory_signals_repo

        self.repo = brain_pages_repo()
        self.signals = memory_signals_repo()
        self.threads = artifact_comments_repo()
        self.actor = _actor()
        self.counts: Counter[str] = Counter()
        self.queued = False
        self._sharing: Any = None

    def _in_brain(self, item: dict, audience_key: str) -> bool:
        from src.corporate_memory.sharing import DomainSharing

        brain = brain_from_key(audience_key)
        if brain is None:
            return False
        if self._sharing is None:
            self._sharing = DomainSharing.load()
        return item_in_brain(item, brain, self._sharing)

    def _reaches_thread(self, link: dict, item: dict) -> bool:
        topic = self.repo.topic_by_artifact(str(link["artifact_id"]))
        area = next((a for a in self.repo.areas() if topic and a["slug"] == topic["area_slug"]), None)
        return area is not None and self._in_brain(item, str(area["audience_key"]))

    def _on_space(self, link: dict) -> bool:
        artifact_id = str(link["artifact_id"])
        return self.repo.topic_by_artifact(artifact_id) is None and self.repo.area_by_artifact(artifact_id) is not None

    def _say(self, link: dict, text: str) -> None:
        thread_id = str(link["thread_id"])
        try:
            reply_in_thread(thread_id, text)
        except ArtifactError as exc:
            if not _final(exc):
                raise
            logger.info("brain pages: comment %s cannot be answered (%s)", thread_id, exc.code)

    def _finish(
        self, link: dict, *, text: str, status: str, version: int | None = None, note: str | None = None
    ) -> None:
        from src.artifacts.service import service

        thread_id = str(link["thread_id"])
        thread = self.threads.get_thread(thread_id)
        if thread is None:
            logger.info("brain pages: comment %s is gone; nothing to answer", thread_id)
        else:
            try:
                if thread.get("status") == "open":
                    service().set_comment_status(
                        actor=self.actor,
                        artifact_id=str(link["artifact_id"]),
                        thread_id=thread_id,
                        status=status,
                        addressed_in_version=version,
                        note=note,
                    )
                reply_in_thread(thread_id, text)
            except ArtifactError as exc:
                if not _final(exc):
                    raise
                logger.info("brain pages: comment %s cannot be answered (%s); closed it", thread_id, exc.code)
        self.repo.mark_link(thread_id, state="replied")

    def _drop_withdrawn(self, link: dict) -> None:
        from src.repositories import memory_signals_repo

        thread_id = str(link["thread_id"])
        signal_ids = [str(row["signal_id"]) for row in self.repo.link_items(thread_id) if row.get("signal_id")]
        if link.get("signal_id"):
            signal_ids.append(str(link["signal_id"]))
        memory_signals_repo().withdraw_unconsumed(signal_ids)
        self.repo.mark_link(thread_id, state="replied")
        self.counts["withdrawn"] += 1

    def classify(self, link: dict, *, extractor: Any = None) -> None:
        thread_id = str(link["thread_id"])
        artifact_id = str(link["artifact_id"])
        thread = self.threads.get_thread(thread_id)
        if thread is None:
            self.repo.set_link_kind(thread_id, comments.NONE, state="replied")
            self.counts["classified_none"] += 1
            return
        if comments.withdrawn(thread):
            self._drop_withdrawn(link)
            return
        resumed = [str(row["item_id"]) for row in self.repo.link_items(thread_id)]
        if resumed:
            self._route_correction(link, thread, resumed)
            return
        topic = self.repo.topic_by_artifact(artifact_id)
        if _live_head(artifact_id) is None or (topic is None and self.repo.area_by_artifact(artifact_id) is None):
            self._finish(link, text=PAGE_GONE, status="dismissed", note=PAGE_GONE)
            self.repo.set_link_kind(thread_id, comments.NONE)
            self.counts["closed_gone"] += 1
            return
        likely = self._likely(link, thread)
        items = comments.page_items(self.repo, str(topic["id"])) if topic else []
        known = {str(i["id"]) for i in items}
        for item_id in likely:
            found = _item(item_id) if item_id not in known else None
            if found and found.get("status") == comments.ITEM_ACTIVE:
                items.append(found)
                known.add(item_id)
        quote = str((thread.get("selector") or {}).get("exact") or "") or None
        result = classify_comment(comments.note_of(thread), quote, items, likely, extractor=extractor)
        if result is None:
            if not _overdue(link):
                self.counts["unclassified"] += 1
                self.repo.touch_link(thread_id)
                return
            result = Classification(comments.NEW_KNOWLEDGE, ())
        self._route(link, thread, topic, result)

    def _likely(self, link: dict, thread: dict) -> list[str]:
        selector = thread.get("selector") or {}
        version = thread.get("version_number")
        if not selector.get("exact") or not version:
            return []
        artifact_id = str(link["artifact_id"])
        record = self.repo.page_record(artifact_id, int(version))
        if not record:
            return []
        text = _revision_text(artifact_id, int(version))
        if text is None:
            return []
        return likely_items(record, quote_sentence_ids(record, text, selector))

    def _route(self, link: dict, thread: dict, topic: dict | None, result: Classification) -> None:
        thread_id = str(link["thread_id"])
        if result.kind == comments.CORRECTION:
            self._route_correction(link, thread, list(result.item_ids))
        elif result.kind == comments.NEW_KNOWLEDGE:
            self._route_new_knowledge(link, thread, topic)
        elif result.kind == comments.STRUCTURE:
            self.repo.set_link_kind(thread_id, comments.STRUCTURE)
            self.counts["classified_structure"] += 1
        else:
            self.repo.set_link_kind(thread_id, comments.NONE, state="replied")
            self.counts["classified_none"] += 1

    def _limited(self, link: dict, kind: str) -> None:
        thread_id = str(link["thread_id"])
        logger.info("brain pages: comment %s not recorded, its author reached the daily limit", thread_id)
        self.repo.set_link_kind(thread_id, kind, state="replied")
        self._say(link, comments.LIMIT_REPLY)
        self.counts["limited"] += 1

    def _route_new_knowledge(self, link: dict, thread: dict, topic: dict | None) -> None:
        thread_id = str(link["thread_id"])
        signal = self.signals.get_by_capture_id(comments.capture_id(thread_id), reader=org_reader())
        if signal is None:
            try:
                signal = comments.record_new_knowledge(
                    str((topic or {}).get("title") or ""),
                    user_id=str(thread["author_user_id"]),
                    note=comments.note_of(thread),
                    thread_id=thread_id,
                )
            except comments.DailyLimit:
                self._limited(link, comments.NEW_KNOWLEDGE)
                return
        if signal is not None:
            self.repo.mark_link(thread_id, signal_id=str(signal["id"]))
        self.repo.set_link_kind(thread_id, comments.NEW_KNOWLEDGE)
        self.counts["classified_new_knowledge"] += 1

    def _record_item(self, thread: dict, item_id: str, limited: bool) -> tuple[str | None, str | None, bool]:
        thread_id = str(thread["id"])
        user_id = str(thread["author_user_id"])
        existing = self.signals.get_by_capture_id(comments.capture_id(thread_id, item_id), reader=org_reader())
        if existing is not None:
            return str(existing["id"]), None, limited
        item = _item(item_id)
        if item is None or item.get("status") != comments.ITEM_ACTIVE:
            return None, NOT_TAKEN_OUTCOME, limited
        if not comments.receives(user_id, item):
            logger.info("brain pages: comment %s names an item its author no longer receives", thread_id)
            return None, NOT_RECEIVED, limited
        if limited:
            return None, LIMIT, limited
        try:
            signal = comments.record_correction(
                item, user_id=user_id, note=comments.note_of(thread), thread_id=thread_id
            )
        except comments.DailyLimit:
            return None, LIMIT, True
        if signal is None:
            return None, NOT_TAKEN_OUTCOME, limited
        return str(signal["id"]), None, limited

    def _route_correction(self, link: dict, thread: dict, item_ids: list[str]) -> None:
        thread_id = str(link["thread_id"])
        self.repo.add_link_items(thread_id, item_ids)
        limited = False
        for row in self.repo.link_items(thread_id):
            if row.get("signal_id") or row.get("outcome"):
                continue
            signal_id, outcome, limited = self._record_item(thread, str(row["item_id"]), limited)
            self.repo.set_link_item(thread_id, str(row["item_id"]), signal_id=signal_id, outcome=outcome)
        rows = self.repo.link_items(thread_id)
        if any(row.get("signal_id") for row in rows):
            self.repo.set_link_kind(thread_id, comments.CORRECTION)
            self.counts["classified_correction"] += 1
        elif any(row.get("outcome") == LIMIT for row in rows):
            self._limited(link, comments.CORRECTION)
        elif any(row.get("outcome") == NOT_TAKEN_OUTCOME for row in rows):
            self.repo.set_link_kind(thread_id, comments.CORRECTION)
            self._finish(link, text=NOT_TAKEN, status="dismissed", note=NOT_TAKEN)
            self.counts["classified_correction"] += 1
        else:
            self.repo.set_link_kind(thread_id, comments.CORRECTION, state="replied")
            self.counts["classified_correction"] += 1

    def _structure(self, link: dict) -> None:
        if link.get("arranged_at") is None:
            self._conclude(link, self._wait(link, since=None))
            return
        done = self.repo.restructure_requested_by(str(link["thread_id"]))
        if done is None:
            self._finish(link, text=STRUCTURE_REPLY, status="dismissed", note=STRUCTURE_NOTE)
        else:
            text = self._done(done)
            head = _live_head(str(link["artifact_id"]))
            if head is None:
                self._finish(link, text=text, status="dismissed", note=text)
            else:
                self._finish(link, text=text, status="addressed", version=head)
        self.counts["replied_structure"] += 1

    def _done(self, row: dict) -> str:
        topics = {str(t["id"]): t for t in self.repo.topics()}
        areas = {str(a["slug"]): str(a["title"]) for a in self.repo.areas()}
        sources = [topics[i] for i in row["from_ids"] if i in topics]
        source_titles = {str(t["title"]) for t in sources}
        targets = [
            str(t["title"]) if str(t["title"]) not in source_titles else areas.get(str(t["area_slug"]), str(t["title"]))
            for t in (topics[i] for i in row["to_ids"] if i in topics)
        ]
        kind = str(row["kind"])
        joiner = "into" if kind in INTO_KINDS else "to"
        froms = ", ".join(str(t["title"]) for t in sources) or "a topic"
        return f"Done: Agnes {DONE_VERBS.get(kind, kind)} {froms} {joiner} {', '.join(targets) or 'a topic'}."

    def _wait(self, link: dict, *, since: datetime | None, queue: bool = False) -> Outcome:
        if queue and not self.queued:
            self.queued = True
            _queue_sync()
        started = since or link.get("created_at")
        if started is not None and datetime.now(UTC) - started > GIVE_UP_AFTER:
            return Outcome(EXPIRED, GAVE_UP, "dismissed", note=GAVE_UP)
        return Outcome(HELD)

    def _applied(self, link: dict, proposal: dict) -> Outcome:
        from src.repositories import memory_items_repo

        proposal_id = str(proposal["id"])
        found = memory_items_repo().revisions_from_proposals([proposal_id], reader=org_reader()).get(proposal_id)
        item_id = str((found or {}).get("item_id") or proposal.get("target_id") or "")
        item = _item(item_id) if item_id else None
        if item is None:
            return self._wait(link, since=proposal.get("decided_at"))
        statement = _flat(item.get("statement"))
        if item.get("status") != comments.ITEM_ACTIVE:
            return self._removed(link, proposal, item_id)
        where = _topic_page(self.repo, item_id, str(link["artifact_id"]))
        if where is None:
            if not _sync_ran_since(proposal.get("decided_at")):
                return self._wait(link, queue=True, since=proposal.get("decided_at"))
            return Outcome(UNPLACED, NOT_ON_PAGE, "dismissed", note=NOT_ON_PAGE)
        if not self._reaches_thread(link, item):
            text = APPLIED_GENERIC if self._on_space(link) else ELSEWHERE
            return Outcome(ELSEWHERE_OUTCOME, text, "dismissed", note=text)
        shown = _head_items(self.repo, where[0])
        if shown is None or shown[0].get(item_id) != int(item.get("revision") or 0):
            return self._wait(link, queue=True, since=proposal.get("decided_at"))
        version = shown[1] if where[0] == str(link["artifact_id"]) else _live_head(str(link["artifact_id"]))
        reply = f"Thanks, this is now on the page: {_clip(statement, STATEMENT_CHARS)}"
        return Outcome(APPLIED, reply, "addressed", version=version, statement=statement)

    def _removed(self, link: dict, proposal: dict, item_id: str) -> Outcome:
        shown = _head_items(self.repo, str(link["artifact_id"]))
        if shown is not None and item_id in shown[0]:
            return self._wait(link, queue=True, since=proposal.get("decided_at"))
        version = shown[1] if shown is not None else None
        return Outcome(REMOVED_OUTCOME, REMOVED, "addressed", version=version)

    def _outcome(self, link: dict, capture: str) -> Outcome:
        from src.repositories.improvement_proposals_pg import OPEN_STATUSES, STATUS_APPLIED, STATUS_REJECTED

        signal = self.signals.get_by_capture_id(capture, reader=org_reader())
        if signal is None or signal.get("consumed_at") is None:
            return self._wait(link, since=(signal or {}).get("created_at"))
        proposal_id = signal.get("consumed_by_proposal_id")
        if not proposal_id:
            return Outcome(NO_CHANGE_OUTCOME, NO_CHANGE, "dismissed", note=NO_CHANGE)
        proposal = _proposal(str(proposal_id))
        status = (proposal or {}).get("status")
        if status in OPEN_STATUSES:
            return Outcome(HELD)
        if proposal is None:
            return self._wait(link, since=None)
        if status == STATUS_REJECTED:
            return Outcome(REJECTED, DECLINED, "dismissed", note=DECLINED_NOTE)
        if status == STATUS_APPLIED:
            return self._applied(link, proposal)
        return self._wait(link, since=proposal.get("decided_at"))

    def _count(self, names: list[str]) -> None:
        if any(name in APPLIED_OUTCOMES for name in names):
            self.counts["replied_applied"] += 1
        elif REJECTED in names:
            self.counts["replied_rejected"] += 1
        elif EXPIRED in names:
            self.counts["expired"] += 1
        else:
            self.counts["replied_no_change"] += 1

    def _conclude(self, link: dict, outcome: Outcome) -> None:
        if outcome.name == HELD:
            self.counts["still_open"] += 1
            return
        self._finish(link, text=outcome.text, status=outcome.status, version=outcome.version, note=outcome.note)
        self._count([outcome.name])

    def _title_for(self, link: dict, author: str, item_id: str) -> tuple[bool, str | None]:
        item = _item(item_id)
        if item is None or not comments.receives(author, item):
            return False, None
        if not self._reaches_thread(link, item):
            return True, None
        return True, _flat(item.get("title")) or None

    def _reply_text(self, link: dict, author: str, outcomes: list[tuple[str, Outcome]]) -> str:
        changed: list[str] = []
        unchanged: list[str] = []
        for item_id, outcome in outcomes:
            reason = REASONS.get(outcome.name, REASONS[NO_CHANGE_OUTCOME])
            if outcome.name == APPLIED:
                changed.append(f"- {_clip(outcome.statement, STATEMENT_CHARS)}")
                continue
            if outcome.name in (UNPLACED, ELSEWHERE_OUTCOME):
                unchanged.append(OUT_OF_PAGE_LINE)
                continue
            shown, title = self._title_for(link, author, item_id)
            if not shown:
                continue
            if outcome.name == REMOVED_OUTCOME:
                changed.append(f"- {title}: no longer on the page." if title else OUT_OF_PAGE_REMOVED)
            else:
                unchanged.append(f"- {title}: {reason}" if title else OUT_OF_PAGE_REASON.format(reason=reason))
        parts = []
        if changed:
            parts.append("\n".join(["Changed:", *dict.fromkeys(changed)]))
        if unchanged:
            parts.append("\n".join(["Not changed:", *dict.fromkeys(unchanged)]))
        return "\n\n".join(parts) or NO_CHANGE

    def _items(self, link: dict, rows: list[dict]) -> None:
        thread_id = str(link["thread_id"])
        outcomes: list[tuple[str, Outcome]] = []
        for row in rows:
            item_id = str(row["item_id"])
            stored = row.get("outcome")
            if stored == NOT_RECEIVED:
                continue
            if stored in FIXED:
                text = FIXED_TEXTS[str(stored)]
                outcomes.append((item_id, Outcome(str(stored), text, "dismissed", note=text)))
                continue
            outcomes.append((item_id, self._outcome(link, comments.capture_id(thread_id, item_id))))
        if not outcomes:
            self.repo.mark_link(thread_id, state="replied")
            return
        if any(outcome.name == HELD for _, outcome in outcomes):
            self.counts["still_open"] += 1
            return
        for item_id, outcome in outcomes:
            if outcome.name not in FIXED:
                self.repo.set_link_item(thread_id, item_id, outcome=outcome.name)
        if len(outcomes) == 1:
            self._conclude(link, outcomes[0][1])
            return
        thread = self.threads.get_thread(thread_id) or {}
        text = self._reply_text(link, str(thread.get("author_user_id") or ""), outcomes)
        versions = [o.version for _, o in outcomes if o.name in CHANGED_OUTCOMES and o.version is not None]
        if versions:
            self._finish(link, text=text, status="addressed", version=max(versions))
        else:
            self._finish(link, text=text, status="dismissed", note=NOTHING_CHANGED)
        self._count([o.name for _, o in outcomes])

    def one(self, link: dict) -> None:
        if comments.withdrawn(self.threads.get_thread(str(link["thread_id"])) or {}):
            self._drop_withdrawn(link)
            return
        kind = link.get("kind")
        if kind == comments.STRUCTURE:
            self._structure(link)
            return
        if kind == comments.PENDING:
            self.counts["still_open"] += 1
            return
        thread_id = str(link["thread_id"])
        if kind == comments.CORRECTION:
            rows = self.repo.link_items(thread_id)
            if rows:
                self._items(link, rows)
                return
        self._conclude(link, self._outcome(link, comments.capture_id(thread_id)))


def _overdue(link: dict) -> bool:
    created = link.get("created_at")
    return created is not None and datetime.now(UTC) - created > GIVE_UP_AFTER


def _give_up_classifying(run: Settle, link: dict) -> None:
    thread_id = str(link["thread_id"])
    run.repo.set_link_kind(thread_id, comments.NONE, state="replied")
    try:
        run._say(link, GAVE_UP)
    except Exception:
        logger.warning("brain pages: comment %s could not be answered after giving up", thread_id, exc_info=True)


def _classify_with(run: Settle, limit: int, extractor: Any) -> None:
    for link in run.repo.pending_links(limit):
        thread_id = str(link.get("thread_id"))
        try:
            run.classify(link, extractor=extractor)
        except Exception:
            logger.exception("brain pages: could not classify comment %s", thread_id)
            run.counts["failed"] += 1
            try:
                if _overdue(link):
                    _give_up_classifying(run, link)
                else:
                    run.repo.touch_link(thread_id)
            except Exception:
                logger.warning("brain pages: could not record the failed attempt on %s", thread_id, exc_info=True)


def classify_pending(limit: int = CLASSIFY_LIMIT, *, extractor: Any = None) -> Counter:
    run = Settle()
    _classify_with(run, limit, extractor)
    return run.counts


def settle(limit: int = 100, *, extractor: Any = None) -> dict:
    from src.brain_pages.sync import enabled

    if not enabled():
        return {"skipped": "disabled"}
    run = Settle()
    _classify_with(run, CLASSIFY_LIMIT, extractor)
    for link in run.repo.links_to_settle(limit):
        try:
            run.one(link)
        except Exception:
            logger.exception("brain pages: could not answer comment %s", link.get("thread_id"))
            run.counts["failed"] += 1
        finally:
            run.repo.touch_link(str(link["thread_id"]))
    return {key: int(run.counts[key]) for key in COUNTS}


def run_settle_job(payload: dict) -> dict:
    return settle()
