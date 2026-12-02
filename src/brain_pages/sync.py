from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from src.observability.brain_step import Step, brain_step
from src.brain_pages import comments, load
from src.brain_pages.audience import EVERYONE_KEY, Audience, audience_tag, brains_of, key_tag
from src.brain_pages.build import PageBuilder
from src.brain_pages.conflicts import run as run_conflicts
from src.brain_pages.naming import HOME_SLUG, is_home
from src.brain_pages.place import Bucket
from src.brain_pages.restructure import revert_hook
from src.brain_pages.unsettled import PURPOSE as DEFINITIONS_PURPOSE

logger = logging.getLogger(__name__)

LOCK_KEY = 816_501_165
SYNC_KIND = "brain-pages-sync"
REQUIRED_SWITCHES = ("brain_pages", "artifact_space_reader", "artifact_viewer")
COUNTS = (
    "items",
    "off_pages",
    "too_few",
    "topics",
    "rewritten",
    "retitled",
    "deferred",
    "unchanged",
    "fallbacks",
    "repaired",
    "check_replaced",
    "check_errors",
    "trashed",
    "restructures",
    "refiled",
    "failed",
)
OPEN = "open"
PLACEMENT_KEY = "placement:format"
PLACEMENT_FORMAT = "one-subject-1"
SPEND_PURPOSES = ("brain_pages_assign", DEFINITIONS_PURPOSE, "brain_pages_write", "brain_pages_check")

__all__ = [
    "HOME_SLUG",
    "page_links_for_items",
    "page_url_for_item",
    "page_urls_for_items",
    "reading_order",
    "request_sync",
    "revert_restructure",
    "run_sync_job",
    "sync",
]


def _configured() -> bool:
    from app.instance_config import get_memory_config
    from app.switches import switch_value
    from src.repositories import use_pg

    switches = all(switch_value(name) for name in REQUIRED_SWITCHES)
    return bool(use_pg() and get_memory_config() is not None and switches)


def enabled() -> bool:
    return _configured() and _artifacts_ready()


def request_sync() -> None:
    from app.worker.registry import job_max_attempts
    from src.repositories import jobs_repo

    try:
        if not enabled():
            return
        jobs_repo().enqueue(SYNC_KIND, {}, max_attempts=job_max_attempts(SYNC_KIND), idempotency_key=SYNC_KIND)
    except Exception:
        logger.warning("brain pages: could not queue a sync run; the scheduled run picks it up", exc_info=True)


def _artifacts_ready() -> bool:
    from app.artifacts.access import artifacts_enabled
    from app.artifacts.knowledge import enabled as knowledge_enabled

    return artifacts_enabled() and knowledge_enabled()


@contextmanager
def _locked(wait: bool) -> Iterator[bool]:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        if wait:
            conn.execute(sa.text("SELECT pg_advisory_lock(:k)"), {"k": LOCK_KEY})
            got = True
        else:
            got = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar())
        conn.commit()
        try:
            yield got
        finally:
            if got:
                conn.execute(sa.text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
                conn.commit()


def _brain_actor() -> dict:
    from app.auth.system_users import ensure_brain_user

    brain = ensure_brain_user()
    return {"id": brain["id"], "email": brain.get("email"), "name": brain.get("name"), "is_admin": False}


class Run:
    def __init__(self, *, extractor: Any, full: bool, now: datetime) -> None:
        from src.corporate_memory.sharing import DomainSharing
        from src.repositories import brain_pages_repo

        self.repo = brain_pages_repo()
        self.actor = _brain_actor()
        self.extractor = extractor
        self.full = full
        self.now = now
        self.opened = self.repo.clock()
        self.sharing = DomainSharing.load()
        self.counts: Counter[str] = Counter()
        self.started = datetime.now(UTC)

    @brain_step("page_placement", lambda result, run: Step(decision="placed", counts=dict(run.counts)))
    def place(self) -> None:
        items = load.active_org_items()
        self.active = {str(i["id"]) for i in items}
        self.brains: dict[str, list[Audience]] = {}
        self.unchecked: set[str] = set()
        for item in items:
            found = brains_of(item, self.sharing, unchecked=self.unchecked)
            if found:
                self.brains[item["id"]] = found
        self.items = {i["id"]: i for i in items if i["id"] in self.brains}
        self.counts["items"] = len(items)
        self.counts["off_pages"] = len(items) - len(self.items)
        before: dict[str, dict[str, str]] = {}
        sections: dict[str, dict[str, str]] = {}
        for row in self.repo.assignments():
            before.setdefault(str(row["audience_key"]), {})[row["item_id"]] = row["topic_id"]
            sections.setdefault(str(row["audience_key"]), {})[row["item_id"]] = str(row["section_key"])
        for key, rows in before.items():
            for item_id in rows:
                kept = {b.key for b in self.brains.get(item_id, [])}
                if item_id in self.active and item_id not in self.unchecked and key not in kept:
                    self.repo.unassign(item_id, key)
        buckets: dict[str, tuple[Audience, list[str]]] = {}
        for item_id, brains in self.brains.items():
            for brain in brains:
                buckets.setdefault(brain.key, (brain, []))[1].append(item_id)
        requests = self._requests()
        placed = self.repo.page_state(PLACEMENT_KEY)
        regroup = self.full or placed is None or str(placed["statements_hash"]) != PLACEMENT_FORMAT
        failed = False
        for key, (brain, ids) in sorted(buckets.items()):
            tag = audience_tag(brain)
            threads = [thread_id for thread_id, _ in requests.get(tag, [])]
            bucket = Bucket(
                repo=self.repo,
                audience=brain,
                item_ids=ids,
                items=self.items,
                before=before.get(key, {}),
                sections=sections.get(key, {}),
                requests=[text for _, text in requests.get(tag, [])],
                extractor=self.extractor,
                requested_by=threads[0] if len(threads) == 1 else None,
                regroup=regroup,
            )
            self.counts["restructures"] += bucket.place()
            self.counts["refiled"] += bucket.refiled
            failed = failed or bucket.failed
            if bucket.asked:
                self.repo.mark_arranged(threads)
        if regroup and buckets and not failed:
            self.repo.save_page_state(PLACEMENT_KEY, statements_hash=PLACEMENT_FORMAT, published_revision=0)

    def _reach_tags(self) -> dict[str, str]:
        areas = {str(a["slug"]): a for a in self.repo.areas()}
        tags = {slug: key_tag(str(a["audience_key"])) for slug, a in areas.items()}
        found = {
            str(a["artifact_id"]): tags[slug] for slug, a in areas.items() if is_home(slug) and a.get("artifact_id")
        }
        for topic in self.repo.topics():
            slug = str(topic["area_slug"])
            if topic.get("artifact_id") and slug in tags and not is_home(slug):
                found[str(topic["artifact_id"])] = tags[slug]
        return found

    def _requests(self) -> dict[str, list[tuple[str, str]]]:
        from src.repositories import artifact_comments_repo

        tags = self._reach_tags()
        out: dict[str, list[tuple[str, str]]] = {}
        for link in self.repo.structure_links():
            tag = tags.get(str(link["artifact_id"]))
            if link.get("state") != OPEN or tag is None or len(out.get(tag, [])) >= load.MAX_REQUESTS:
                continue
            thread = artifact_comments_repo().get_thread(str(link["thread_id"])) or {}
            if comments.withdrawn(thread):
                continue
            text = " ".join(str(thread.get("body") or "").split())[: load.MAX_REQUEST_CHARS]
            if text:
                out.setdefault(tag, []).append((str(link["thread_id"]), text))
        return out

    def publish(self) -> None:
        PageBuilder(
            repo=self.repo,
            actor=self.actor,
            items=self.items,
            active=self.active,
            unchecked=self.unchecked,
            brains=self.brains,
            sharing=self.sharing,
            full=self.full,
            now=self.now,
            counts=self.counts,
            opened=self.opened,
            assigner=self.extractor,
        ).publish()

    def spend(self) -> dict[str, float]:
        return spend_since(self.started, SPEND_PURPOSES)


def spend_since(started: datetime, purposes: Iterable[str]) -> dict[str, float]:
    from src.repositories import llm_calls_repo

    found = {purpose: 0.0 for purpose in purposes}
    try:
        rows = llm_calls_repo().cost_summary(since=started, by="purpose", workload="corporate_memory")
    except Exception:
        logger.warning("brain pages: could not read this run's model spend", exc_info=True)
        return found
    for row in rows:
        key = str(row.get("key") or "")
        if key in found:
            found[key] = round(float(row.get("cost_usd") or 0.0), 6)
    return found


def _run(
    *,
    now: datetime | None,
    full: bool,
    extractor: Any,
    before: Callable[[Any], dict | None] | None = None,
    wait: bool = False,
) -> dict:
    if not _configured():
        return {"skipped": "disabled"}
    if not _artifacts_ready():
        return {"skipped": "artifacts_disabled"}
    with _locked(wait) as got:
        if not got:
            return {"skipped": "already_running"}
        run = Run(extractor=extractor, full=full, now=now or datetime.now(UTC))
        if before is not None:
            refused = before(run.repo)
            if refused is not None:
                return refused
        run.place()
        run.publish()
        result: dict[str, Any] = {key: int(run.counts[key]) for key in COUNTS}
        result.update(run_conflicts(run.actor))
        result["spend_usd"] = run.spend()
        logger.info("brain pages: sync %s, model spend by purpose %s", result, result["spend_usd"])
        return result


def sync(
    *,
    now: datetime | None = None,
    full: bool = False,
    extractor: Any = None,
    wait: bool = False,
) -> dict:
    return _run(now=now, full=full, extractor=extractor, wait=wait)


def revert_restructure(restructure_id: str, *, extractor: Any = None) -> dict:
    result = _run(
        now=None,
        full=False,
        extractor=extractor,
        before=revert_hook(restructure_id),
        wait=True,
    )
    return result if "skipped" in result else {**result, "reverted": restructure_id}


def reset() -> dict:
    from src.brain_pages.publish import Publisher
    from src.repositories import artifacts_repo, brain_pages_repo

    if not _configured():
        return {"skipped": "disabled"}
    if not _artifacts_ready():
        return {"skipped": "artifacts_disabled"}
    with _locked(True) as got:
        if not got:
            return {"skipped": "already_running"}
        out = Publisher(_brain_actor())
        for row in artifacts_repo().owned_by([str(out.actor["id"])]):
            out.trash(str(row["id"]))
        if out.failed:
            logger.error(
                "brain pages: reset could not trash %d Brain artifacts; Brain state kept so the next reset retries",
                out.failed,
            )
            return {"reset": False, "trashed": out.trashed, "failed": out.failed, "forgotten": {}}
        forgotten = brain_pages_repo().forget_all()
    logger.warning("brain pages: reset trashed %d Brain artifacts and forgot %s", out.trashed, forgotten)
    request_sync()
    return {"reset": True, "trashed": out.trashed, "failed": 0, "forgotten": forgotten}


def is_reset_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and payload.get("reset") is True


def run_sync_job(payload: dict) -> dict:
    payload = payload or {}
    if is_reset_payload(payload):
        return reset()
    if payload.get("revert_restructure"):
        return revert_restructure(str(payload["revert_restructure"]))
    full = bool(payload.get("full"))
    return sync(full=full, wait=full)


def reading_order(places: Iterable[dict]) -> list[dict]:
    return sorted(places, key=lambda p: (str(p["audience_key"]) == EVERYONE_KEY, str(p["audience_key"])))


def page_links_for_items(item_ids: Iterable[str], subject: Any) -> dict[str, dict[str, str]]:
    from app.instance_config import artifacts_config
    from src.artifacts.service import reader_urls_for
    from src.brain_pages.access import reader_for
    from src.corporate_memory.sharing import DomainSharing
    from src.repositories import artifacts_repo, brain_pages_repo, memory_items_repo

    wanted = list(dict.fromkeys(item_ids))
    pages = {
        item_id: [p for p in places if p.get("artifact_id")]
        for item_id, places in brain_pages_repo().item_pages(wanted).items()
    }
    pages = {item_id: places for item_id, places in pages.items() if places}
    if not pages:
        return {}
    items = memory_items_repo().current_many(list(pages), reader=load.org_reader())
    sharing = DomainSharing.load()
    config = artifacts_config()
    may_read = reader_for(subject)
    readers: dict[str, dict[str, str] | None] = {}
    found: dict[str, dict[str, str]] = {}
    for item_id, places in pages.items():
        item = items.get(item_id)
        keys = {b.key for b in brains_of(item, sharing)} if item else set()
        readable = (p for p in places if str(p["audience_key"]) in keys and may_read(str(p["audience_key"])))
        for place in reading_order(readable):
            artifact_id = str(place["artifact_id"])
            if artifact_id not in readers:
                artifact = artifacts_repo().get(artifact_id)
                open_page = brain_pages_repo().audience_key_of(artifact_id) is not None
                live = artifact if open_page and artifact is not None and artifact.get("status") != "trashed" else None
                url = reader_urls_for(live, config).get("url") if live else None
                readers[artifact_id] = {"url": url, "title": str(live.get("title") or "")} if live and url else None
            link = readers[artifact_id]
            if link:
                found[item_id] = link
                break
    return found


def page_urls_for_items(item_ids: Iterable[str], subject: Any) -> dict[str, str]:
    return {item_id: link["url"] for item_id, link in page_links_for_items(item_ids, subject).items()}


def page_url_for_item(item_id: str, subject: Any) -> str | None:
    return page_urls_for_items([item_id], subject).get(item_id)
