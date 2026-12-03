from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from src.instance_mirror import settings as mirror_settings
from src.instance_mirror.client import SourceClient, SourceError
from src.instance_mirror.entities import LEDGER_HASH, ROOTS, Root
from src.instance_mirror.wire import Resolver, rewrite_ledger_hash

logger = logging.getLogger(__name__)

OVERLAP = timedelta(minutes=15)
DEPENDS_ON: dict[str, tuple[str, ...]] = {
    "memory_checks": ("memory_items", "improvement_proposals"),
    "memory_open_questions": ("company_decisions", "memory_open_question_groups"),
}
TIME_BUDGET_S = 50 * 60
ROOT_BATCH = 50
CHILD_PAGE = 2000
ELIGIBLE_PAGE = 2000
DELETE_BATCH = 500
BACKFILL_LIMIT = 5000
ID_CHARS = 6000
SYNC = "sync"
RECONCILE = "reconcile"
RESET = "reset"


class MirrorRefused(RuntimeError):
    pass


class LocalDirectory:
    def __init__(self) -> None:
        from src.repositories import memory_domains_repo, user_groups_repo, users_repo

        self._users = users_repo()
        self._groups = user_groups_repo()
        self._domains = memory_domains_repo()
        self._emails: dict[str, str] = {}

    def by_email(self, email: str) -> dict[str, Any] | None:
        return self._users.get_by_email_ci(email.strip())

    def email_of(self, user_id: str) -> str | None:
        if user_id not in self._emails:
            row = self._users.get_by_id(user_id)
            self._emails[user_id] = str(row["email"]) if row else ""
        return self._emails[user_id] or None

    def create(self, email: str, name: str) -> dict[str, Any] | None:
        from app.auth.provisioning import UserDeactivatedError, ensure_user

        try:
            return ensure_user(email, name, source="instance-mirror")
        except UserDeactivatedError:
            return self.by_email(email)

    def group(self, name: str, description: str | None) -> tuple[str, bool]:
        found = self._groups.get_by_name(name)
        if found:
            return str(found["id"]), False
        created = self._groups.create(name=name, description=description, created_by="instance-mirror")
        return str(created["id"]), True

    def domain(self, slug: str, info: Mapping[str, Any]) -> tuple[str, bool]:
        found = self._domains.get_by_slug(slug)
        if found:
            return str(found["id"]), False
        try:
            return (
                self._domains.create(
                    name=str(info.get("name") or slug),
                    slug=slug,
                    description=info.get("description"),
                    icon=info.get("icon"),
                    color=info.get("color"),
                    created_by="instance-mirror",
                    status=str(info.get("status") or "prod"),
                ),
                True,
            )
        except Exception:  # noqa: BLE001
            found = self._domains.get_by_slug(slug)
            if not found:
                raise
            return str(found["id"]), False


def _repo() -> Any:
    from src.repositories import instance_mirror_repo

    return instance_mirror_repo()


def _batches(values: Sequence[str], size: int, max_chars: int) -> list[list[str]]:
    batches: list[list[str]] = []
    current: list[str] = []
    used = 0
    for value in values:
        cost = len(json.dumps(value, ensure_ascii=False)) + 2
        if current and (len(current) >= size or used + cost > max_chars):
            batches.append(current)
            current, used = [], 0
        current.append(value)
        used += cost
    if current:
        batches.append(current)
    return batches


def _chunks(values: Sequence[str], size: int) -> list[list[str]]:
    return [list(values[i : i + size]) for i in range(0, len(values), size)]


def _overlapped(cursor_at: str | None) -> str | None:
    if cursor_at is None:
        return None
    return (datetime.fromisoformat(cursor_at) - OVERLAP).isoformat()


def _ensure_partitions(rows: Sequence[Mapping[str, Any]]) -> None:
    from src.repositories import client_sessions_repo

    parts = {str(row["part"]) for row in rows if row.get("part")}
    store = client_sessions_repo()
    for part in sorted(parts):
        store.ensure_month(datetime.combine(date.fromisoformat(part[:10]), datetime.min.time(), tzinfo=UTC))


def _project(session_ids: Sequence[str]) -> None:
    from app.worker.kinds_client_session_projection import enqueue_projections

    if session_ids:
        enqueue_projections(session_ids)


class Mirror:
    def __init__(self, client: SourceClient, source_id: str, deadline: float, since: str | None = None) -> None:
        self.client = client
        self.source_id = source_id
        self.deadline = deadline
        self.since = since
        self.repo = _repo()
        self.resolver = Resolver(self.repo, LocalDirectory())

    def out_of_time(self) -> bool:
        return time.monotonic() >= self.deadline

    def sync_root(self, root: Root) -> dict[str, Any]:
        stats: dict[str, Any] = {"pages": 0, "rows": 0, "written": 0, "refused": 0, "unmapped": 0, "children": {}}
        cursor_at, cursor_key = self.repo.cursor(root.name)
        after_at, after_key = _overlapped(cursor_at), ("" if cursor_at else None)
        while not self.out_of_time():
            page = self.client.rows(root.name, after_at, after_key, root.page_size, self.since)
            rows = page.get("rows") or []
            if not rows:
                break
            self._land(root, page, stats)
            nxt = page.get("next")
            if not nxt:
                break
            self.repo.set_cursor(root.name, str(nxt["at"]), str(nxt["key"]))
            after_at, after_key = str(nxt["at"]), str(nxt["key"])
            if len(rows) < root.page_size:
                break
        stats["caught_up"] = not self.out_of_time()
        return stats

    def _land(self, root: Root, page: Mapping[str, Any], stats: dict[str, Any]) -> None:
        rows = page.get("rows") or []
        self.resolver.learn(page.get("refs") or {})
        decoded, unmapped = self.resolver.decode(rows, root.refs, root.required)
        children = self._children(root, decoded, stats)
        written = self.repo.write_page(root, decoded, children, self.source_id)
        if root.table == "client_sessions":
            _project([str(row[root.key]) for row in decoded])
        stats["pages"] += 1
        stats["rows"] += len(rows)
        stats["unmapped"] += unmapped
        stats["written"] += written["written"]
        stats["refused"] += written["refused"]
        for name, counts in written["children"].items():
            bucket = stats["children"].setdefault(name, {"written": 0, "refused": 0, "unmapped": 0})
            bucket["written"] += counts["written"]
            bucket["refused"] += counts["refused"]

    def refresh(self, root: Root, ids: Sequence[str]) -> int:
        stats: dict[str, Any] = {"pages": 0, "rows": 0, "written": 0, "refused": 0, "unmapped": 0, "children": {}}
        for chunk in _batches(list(ids), ROOT_BATCH, ID_CHARS):
            if self.out_of_time():
                break
            page = self.client.rows_by_ids(root.name, chunk, self.since)
            if page.get("rows"):
                self._land(root, page, stats)
        return int(stats["written"])

    def _children(
        self, root: Root, decoded: Sequence[Mapping[str, Any]], stats: dict[str, Any]
    ) -> dict[str, list[dict[str, Any]]]:
        ids = [str(row[root.key]) for row in decoded]
        owners = {str(row[root.key]): row.get("owner_user_id") for row in decoded}
        out: dict[str, list[dict[str, Any]]] = {}
        for child in root.children:
            fetched: list[dict[str, Any]] = []
            for chunk in _batches(ids, ROOT_BATCH, ID_CHARS):
                after: list[str] | None = None
                while True:
                    page = self.client.children(root.name, child.name, chunk, after, CHILD_PAGE, self.since)
                    self.resolver.learn(page.get("refs") or {})
                    fetched.extend(page.get("rows") or [])
                    after = page.get("next")
                    if not after:
                        break
            decoded_rows, unmapped = self.resolver.decode(fetched, child.refs, child.required)
            if LEDGER_HASH in child.refs.values():
                column = next(c for c, kind in child.refs.items() if kind == LEDGER_HASH)
                for row in decoded_rows:
                    row[column] = rewrite_ledger_hash(row.get(column), owners.get(str(row.get("_mirror_root"))))
            if child.table == "client_session_events":
                _ensure_partitions(decoded_rows)
            if unmapped:
                bucket = stats["children"].setdefault(child.name, {"written": 0, "refused": 0, "unmapped": 0})
                bucket["unmapped"] += unmapped
            out[child.name] = decoded_rows
        return out

    def _eligible(self, root: Root, since: str | None) -> set[str]:
        eligible: set[str] = set()
        after: str | None = None
        while True:
            page = self.client.eligible(root.name, after, ELIGIBLE_PAGE, since)
            eligible.update(str(value) for value in page.get("ids") or [])
            after = page.get("next")
            if not after:
                return eligible

    def reconcile_root(self, root: Root, *, backfill: bool = True) -> dict[str, int]:
        eligible = self._eligible(root, None)
        gone: list[str] = []
        marked: list[str] = []
        cursor: str | None = None
        while True:
            ids = self.repo.marked_ids(root, cursor, ELIGIBLE_PAGE)
            if not ids:
                break
            gone.extend(value for value in ids if value not in eligible)
            marked.extend(value for value in ids if value in eligible)
            cursor = ids[-1]
        deleted = sum(self.repo.delete_roots(root, chunk) for chunk in _chunks(gone, DELETE_BATCH))
        trimmed = 0
        stale: set[str] = set()
        for child in root.children:
            if not child.where or len(child.key) != 1:
                continue
            for chunk in _batches(marked, ROOT_BATCH, ID_CHARS):
                page = self.client.eligible_children(root.name, child.name, chunk)
                ids = [str(v) for v in page.get("ids") or []]
                owners = [str(v) for v in page.get("roots") or []]
                trimmed += self.repo.delete_children_except(root, child, chunk, sorted(set(ids)))
                present = self.repo.child_ids(root, child, chunk)
                stale.update(owner for owner, child_id in zip(owners, ids, strict=False) if child_id not in present)
        wanted = self._eligible(root, self.since) if backfill and self.since and root.window else eligible
        missing = sorted(wanted - set(marked))[:BACKFILL_LIMIT] if backfill else []
        backfilled = self.refresh(root, missing) if missing else 0
        refreshed = self.refresh(root, sorted(stale)) if stale and backfill else 0
        return {
            "eligible": len(eligible),
            "deleted": deleted,
            "children_deleted": trimmed,
            "backfilled": backfilled,
            "refreshed": refreshed,
        }


def _roots(entities: Sequence[str]) -> list[Root]:
    wanted = set(entities)
    for name in list(wanted):
        wanted.update(DEPENDS_ON.get(name, ()))
    return [root for root in ROOTS if root.name in wanted]


def reconcile_due(repo: Any, now: datetime) -> bool:
    last = repo.last_finished(RECONCILE)
    if last is None:
        return True
    return datetime.fromisoformat(last) <= now - timedelta(hours=mirror_settings.RECONCILE_EVERY_HOURS)


def _guard_source(manifest: Mapping[str, Any]) -> str:
    from app.instance_config import get_instance_id

    source_id = str(manifest.get("instance_id") or "")
    if not source_id:
        raise MirrorRefused("the source did not name its instance id")
    if source_id == get_instance_id():
        raise MirrorRefused("the source is this instance")
    return source_id


def tick(*, trigger: str = "scheduler", reconcile: bool | None = None, reset: bool = False) -> dict[str, Any]:
    cfg = mirror_settings.settings()
    token = mirror_settings.token() if cfg["source_url"] else None
    if not cfg["source_url"] or not token:
        return {"status": "not_configured", "source_url_error": cfg.get("source_url_error")}
    if cfg.get("since_error"):
        return {"status": "not_configured", "since_error": cfg["since_error"]}
    repo = _repo()
    with repo.run_lock(mirror_settings.LOCK_KEY) as held:
        if not held:
            return {"status": "busy"}
        return _run(repo, cfg, token, trigger=trigger, reconcile=reconcile, reset=reset)


def _run(
    repo: Any, cfg: Mapping[str, Any], token: str, *, trigger: str, reconcile: bool | None, reset: bool
) -> dict[str, Any]:
    kind = RESET if reset else SYNC
    run_id = repo.start_run(kind, trigger)
    report: dict[str, Any] = {"entities": {}}
    reconcile_run: str | None = None
    try:
        with SourceClient(cfg["source_url"], token) as client:
            manifest = client.manifest()
            source_id = _guard_source(manifest)
            since = cfg.get("since")
            if since and "since" not in (manifest.get("filters") or []):
                raise MirrorRefused("the source cannot limit by instance_mirror.since; upgrade it first")
            if reset:
                report["reset"] = repo.reset()
            report["source"] = {
                "instance_id": source_id,
                "facets_prompt_version": manifest.get("facets_prompt_version"),
                "switches": manifest.get("switches"),
            }
            report["since"] = since
            mirror = Mirror(client, source_id, time.monotonic() + TIME_BUDGET_S, since)
            roots = _roots(cfg["entities"])
            for root in roots:
                if mirror.out_of_time():
                    report["partial"] = True
                    break
                report["entities"][root.name] = mirror.sync_root(root)
            report["resolved"] = mirror.resolver.stats
            due = reconcile if reconcile is not None else reconcile_due(repo, datetime.now(UTC))
            if due and not reset and not report.get("partial"):
                reconcile_run = repo.start_run(RECONCILE, trigger)
                outcome = {root.name: mirror.reconcile_root(root, backfill=root in roots) for root in ROOTS}
                repo.finish_run(reconcile_run, "succeeded", {"entities": outcome}, None)
                report["reconcile"] = outcome
        repo.finish_run(run_id, "succeeded", report, None)
        return {"status": "succeeded", "run_id": run_id, **report}
    except (SourceError, MirrorRefused) as exc:
        message = str(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("instance mirror run failed")
        message = f"internal error ({type(exc).__name__}); see the worker log"
    if reconcile_run:
        repo.finish_run(reconcile_run, "failed", {}, message)
    repo.finish_run(run_id, "failed", report, message)
    return {"status": "failed", "run_id": run_id, "error": message, **report}


def status() -> dict[str, Any]:
    cfg = mirror_settings.settings()
    repo = _repo()
    return {
        "configured": bool(cfg["source_url"]) and mirror_settings.has_token(),
        "source_url": cfg["source_url"] or None,
        "source_url_error": cfg.get("source_url_error"),
        "has_token": mirror_settings.has_token(),
        "interval_minutes": cfg["interval_minutes"],
        "entities": cfg["entities"],
        "since": cfg.get("since"),
        "since_error": cfg.get("since_error"),
        "copies": repo.marked_counts(),
        "people": repo.people_counts(),
        "cursors": repo.cursors(),
        "sample": repo.sample_size(),
        "last_sync_at": repo.last_finished(SYNC),
        "last_reconcile_at": repo.last_finished(RECONCILE),
        "runs": repo.runs(10),
    }
