from __future__ import annotations

import contextlib
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from src.audit_helpers import log_safe
from src.knowledge_import import bundle, convert, database, inventory, plan, service, settings, source
from src.knowledge_import.confluence_client import ConfluenceClient, ConfluenceError, basic_header
from src.knowledge_import.source import Tree, TreeNode
from src.repositories import knowledge_imports_repo
from src.repositories.knowledge_imports_pg import RUN_KIND, RunLost

logger = logging.getLogger(__name__)

SLICE_SECONDS = 240.0
WAIT_SLICE_SECONDS = 540.0
POLL_SECONDS = 3.0
RESUME_DELAY_SECONDS = 2
BUSY_DELAY_SECONDS = 30
OUTAGE_WAIT_SECONDS = 60
MAX_OUTAGES = 10
SWITCH_RECHECK_SECONDS = 5.0
AUTH_CACHE_SECONDS = 30.0
REFRESH_SHARE_SECONDS = 5.0
FAR_FUTURE = timedelta(days=3650)
OWNER_ONLY_VISIBILITY = "instance"
OUTAGE_CODES = frozenset({"unreachable", "upstream_error"})
MAX_ERROR_CHARS = 500
DOWNLOAD_FAILURES = 3
MAX_SKIPPED_STORED = 500
MAX_TITLE_STORED = 300
PLAN_NOTES = [
    "Content that sits at the root of the Space with no pages under it is not discovered.",
    "Running a Space again continues with the plan of its first run.",
]
PERMISSIVE = plan.Limits(10**9, 10**9, 10**18, 10**9, 10**18, 10**6)
PHASES = ("build", "handover", "importer_wait")


@dataclass
class Computed:
    space: source.SpaceInfo
    tree: Tree
    result: plan.Plan
    stored: dict[str, Any]
    artifacts: list[dict[str, Any]]
    digest: str


class _Stop(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _Defer(Exception):
    def __init__(self, when: datetime) -> None:
        super().__init__("defer")
        self.when = when


class _Rebuild(Exception):
    pass


class _Skip(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def switch_problem() -> str | None:
    from src.artifacts import page_tree, transfer_import
    from src.artifacts.spaces import reader_enabled

    if not page_tree.enabled():
        return "confluence_import_disabled"
    if not transfer_import.switch_on():
        return "artifact_knowledge_spaces_disabled"
    if not reader_enabled():
        return "artifact_space_reader_disabled"
    return None


def sheets_on() -> bool:
    from src.artifacts.sheets.drafts import switch_on

    return switch_on()


def plan_limits() -> plan.Limits:
    from app.instance_config import artifacts_limits
    from src.artifacts import page_tree, transfer, transfer_import

    configured = artifacts_limits()
    return plan.Limits(
        max_revisions=transfer_import.HISTORY_CEILING,
        max_entries=transfer.MAX_ENTRIES,
        max_bytes=int(configured["max_transfer_bytes"]),
        max_assets=int(configured["max_assets_per_artifact"]),
        max_asset_bytes=int(configured["max_asset_bytes_per_artifact"]),
        max_depth=page_tree.MAX_DEPTH,
    )


def dump_nodes(tree: Tree) -> list[list[Any]]:
    return [
        [
            n.id,
            n.kind,
            n.title[:MAX_TITLE_STORED],
            n.parent_id,
            n.parent_type,
            n.status,
            n.position,
            n.author_id,
            n.created_at.isoformat() if n.created_at else None,
            n.version,
        ]
        for n in sorted(tree.nodes.values(), key=lambda n: n.id)
    ]


def load_nodes(stored: list[list[Any]]) -> dict[str, TreeNode]:
    out: dict[str, TreeNode] = {}
    for entry in stored:
        node_id, kind, title, parent_id, parent_type, status, position, author_id, created, version = entry
        out[node_id] = TreeNode(
            id=node_id,
            kind=kind,
            title=title,
            parent_id=parent_id,
            parent_type=parent_type,
            status=status,
            position=position,
            author_id=author_id,
            created_at=convert.parse_ts(created),
            version=version,
        )
    return out


def sized_nodes(tree: Tree, sizes: dict[str, tuple[int, int]]) -> dict[str, plan.Node]:
    return {
        n.id: plan.Node(
            n.id,
            n.kind,
            n.title,
            n.parent_id,
            n.status,
            n.position,
            revisions=n.version if n.kind == "page" else 1,
            asset_versions=sizes.get(n.id, (0, 0))[0],
            asset_bytes=sizes.get(n.id, (0, 0))[1],
        )
        for n in tree.nodes.values()
    }


def is_document_hub(row: dict[str, Any], document_hubs: frozenset[str] | set[str]) -> bool:
    return (
        row["role"] == plan.ROLE_SPACE
        and bool(row["synthetic"])
        and not row.get("fallback")
        and row["part"] == 0
        and row["root_page_id"] in document_hubs
    )


def recheck_members(row: dict[str, Any], members: list[str], document_hubs: frozenset[str] | set[str]) -> list[str]:
    if is_document_hub(row, document_hubs):
        return [*members, str(row["root_page_id"])]
    return members


def empty_roots_gained_content(ids: list[str], nodes: Any, has_content: Callable[[str, int], bool]) -> bool:
    for page_id in ids:
        node = nodes.get(page_id)
        if node is None or has_content(page_id, node.version):
            return True
    return False


def plan_digest(stored: dict[str, Any]) -> str:
    return plan.digest_of(
        {
            "source": stored.get("source_digest"),
            "artifacts": stored.get("artifacts"),
            "skipped": stored.get("skipped"),
            "strip": stored.get("strip_macros"),
            "empty_roots": stored.get("empty_roots"),
        }
    )


def stored_number(value: Any) -> int | float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value != value or value < 0:
        return 0
    return value


def merged_timings(base: Any, current: dict[str, float]) -> dict[str, Any]:
    stored = base if isinstance(base, dict) else {}
    merged: dict[str, Any] = {}
    for name, value in current.items():
        merged[name] = stored_number(stored.get(name)) + value
    return merged


def ancestors(nodes: dict[str, TreeNode], node_id: str) -> list[str]:
    out: list[str] = []
    cursor = nodes[node_id].parent_id if node_id in nodes else None
    while cursor is not None and cursor not in out and len(out) < 10_000:
        out.append(cursor)
        cursor = nodes[cursor].parent_id if cursor in nodes else None
    return out


class RunJob:
    def __init__(
        self,
        *,
        begun: dict[str, Any],
        job_id: str,
        lease_token: str,
        client_factory: Callable[..., ConfluenceClient] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        svc: Any = None,
    ) -> None:
        self.repo = knowledge_imports_repo()
        self.begun = begun
        self.run = begun["run"]
        self.run_id: str = self.run["id"]
        self.import_id: str = begun["import_id"]
        self.generation: int = self.run["generation"]
        self.job_id = job_id
        self.lease_token = lease_token
        self.monotonic = monotonic
        self.sleep = sleep
        self.progress: dict[str, Any] = dict(self.run.get("progress") or {})
        self.deadline = monotonic() + SLICE_SECONDS
        self._lock = threading.RLock()
        self._auth_lock = threading.Lock()
        self._in_flight: dict[str, dict[str, Any]] = {}
        self._switch_at = float("-inf")
        self._auth_value: str | None = None
        self._auth_at = 0.0
        self._refreshed_at = float("-inf")
        self.concurrency = 1
        self.force_strip = False
        self.mode: str = self.run.get("mode") or "import"
        self.final_plan: dict[str, Any] | None = None
        self.final_digest: str | None = None
        self.final_result: dict[str, Any] | None = None
        self.stats = bundle.Counts()
        self._timings_base = self.progress.get("timings")
        self._requests_base = int(stored_number(self.progress.get("request_total")))
        self._phase_seconds = dict.fromkeys(PHASES, 0.0)
        self._built = 0
        self._done_at_start: int | None = None
        self._progressed = False
        if svc is None:
            from src.artifacts.service import service as artifacts_service

            svc = artifacts_service()
        self.svc = svc
        factory = client_factory or inventory._client_factory(begun)
        self.client: ConfluenceClient = factory(self.guard, self.authorization, self.refresh)
        self.users = source.UserNames(self.client)
        self.titles = source.TitleIndex(self.client)
        self.pages = source.PageIds(self.client)

    def authorization(self) -> str:
        with self._auth_lock:
            now = self.monotonic()
            if self._auth_value is None or now - self._auth_at > AUTH_CACHE_SECONDS:
                self._auth_value = self._build_auth(force=False)
                self._auth_at = now
            return self._auth_value

    def refresh(self) -> str:
        with self._auth_lock:
            now = self.monotonic()
            if self._auth_value is not None and now - self._refreshed_at < REFRESH_SHARE_SECONDS:
                return self._auth_value
            self._auth_value = self._build_auth(force=True)
            self._auth_at = self._refreshed_at = self.monotonic()
            return self._auth_value

    def _build_auth(self, *, force: bool) -> str:
        self.guard()
        token = service.ensure_access_token(
            self.import_id, self.generation, now=datetime.now(UTC) + FAR_FUTURE if force else None
        )
        if self.begun["auth_kind"] == "token":
            return basic_header(self.begun.get("connected_account") or "", token)
        return f"Bearer {token}"

    def guard(self) -> None:
        status = self.repo.run_guard(self.run_id, self.job_id, self.lease_token)
        if status is None or status["run_state"] != "running":
            raise _Stop("lost")
        if status["cancel"]:
            raise _Stop("cancel")
        if not status["same_generation"] or status["import_state"] != "inventory_done" or not status["has_tokens"]:
            raise _Stop("closed")
        now = self.monotonic()
        with self._lock:
            due = now - self._switch_at >= SWITCH_RECHECK_SECONDS
            if due:
                self._switch_at = now
        if due:
            problem = switch_problem()
            if problem is not None:
                raise _Stop(problem)
        started = self.run["created_at"]
        if datetime.now(UTC) - started > timedelta(hours=settings.run_budget_hours()):
            raise _Stop("budget_exhausted")

    @contextlib.contextmanager
    def timed(self, phase: str) -> Iterator[None]:
        started = self.monotonic()
        try:
            yield
        finally:
            spent = max(0.0, self.monotonic() - started)
            with self._lock:
                self._phase_seconds[phase] += spent

    def stamp(self) -> None:
        with self._lock:
            current: dict[str, float] = {f"{name}_seconds": value for name, value in self._phase_seconds.items()}
            client = self.client.timings()
            current.update(
                request_seconds=client["request_seconds"],
                download_seconds=client["download_seconds"],
                retry_wait_seconds=client["wait_seconds"],
                download_bytes=client["download_bytes"],
                artifacts_built=self._built,
            )
            self.progress["timings"] = merged_timings(self._timings_base, current)
            self.progress["requests"] = self.client.requests
            self.progress["request_total"] = self._requests_base + self.client.requests

    def save(self, **fields: Any) -> None:
        with self._lock:
            self.progress.update(fields)
            self.stamp()
            self.repo.write_run(self.run_id, self.job_id, self.lease_token, progress=self.progress)

    def configured_concurrency(self) -> int:
        from app.instance_config import artifacts_limits

        return max(1, min(settings.import_concurrency(), int(artifacts_limits()["max_concurrent_imports"])))

    def slice_concurrency(self) -> int:
        configured = self.configured_concurrency()
        stored = self.progress.get("concurrency")
        if isinstance(stored, bool) or not isinstance(stored, int) or stored < 1:
            return configured
        return min(stored, configured)

    def next_concurrency(self, *, rate_limited: bool) -> int:
        if rate_limited:
            return max(1, self.concurrency // 2)
        if self.client.throttled == 0:
            return min(self.configured_concurrency(), self.concurrency + 1)
        return min(self.concurrency, self.configured_concurrency())

    def mark_slice_start(self) -> None:
        if self.mode != "verify":
            self._done_at_start = self.done_count()

    def note_progress(self) -> None:
        self._progressed = True

    def done_count(self) -> int:
        return sum(1 for r in self.repo.run_artifacts(self.run_id) if r["state"] == "done")

    def count_outage(self, outage: bool) -> int:
        start = self._done_at_start
        if self._progressed or (start is not None and self.done_count() > start):
            self.progress.pop("outages", None)
        outages = int(self.progress.get("outages") or 0) + (1 if outage else 0)
        if outages:
            self.progress["outages"] = outages
        return outages

    def end_slice(self, *, rate_limited: bool, outage: bool = False) -> None:
        if self.mode not in ("import", "preview") or "concurrency" not in self.progress:
            self.save()
            return
        if outage:
            self.save(in_flight=0)
            return
        self.save(concurrency=self.next_concurrency(rate_limited=rate_limited), in_flight=0)

    def execute(self) -> str:
        self.guard()
        if self.mode == "preview":
            self.concurrency = self.slice_concurrency()
            self.progress["concurrency"] = self.concurrency
            return self.preview_phase()
        if self.mode == "verify":
            from src.knowledge_import.verify import Verifier

            return Verifier(self).execute()
        self.concurrency = self.slice_concurrency()
        self.progress["concurrency"] = self.concurrency
        if self.run["phase"] == "planning":
            self.plan_phase()
        stored = self.repo.run_artifacts(self.run_id)
        self.progress["total"] = len(stored)
        nodes = load_nodes((self.run.get("plan") or {}).get("nodes") or [])
        self.pages.known = frozenset(node_id for node_id, node in nodes.items() if node.kind == "page")
        if any(not self.settled(r) and (self.find_existing(r) or {}).get("status") == "trashed" for r in stored):
            raise _Stop("artifacts_trashed")
        for row in [r for r in stored if plan.is_sheet(r)]:
            self.guard()
            if self.settled(row):
                continue
            self.step(row)
            if self.monotonic() >= self.deadline and self.unsettled():
                raise _Defer(datetime.now(UTC) + timedelta(seconds=RESUME_DELAY_SECONDS))
        self.import_rows(submission_order([r for r in stored if not plan.is_sheet(r)], self.pages.known))
        self.reconcile_phase()
        final = self.repo.run_artifacts(self.run_id)
        self.progress["completed"] = sum(1 for r in final if r["state"] == "done")
        self.progress["failed"] = sum(1 for r in final if r["state"] == "failed")
        stored_plan = self.run.get("plan") or {}
        gaps = []
        if stored_plan.get("skipped_total"):
            gaps.append("some pages or folders were left out")
        if stored_plan.get("incomplete"):
            gaps.append("Confluence did not return everything it was asked for")
        if any((r.get("report") or {}).get("partial") for r in final if r["state"] == "done"):
            gaps.append("some artifacts were imported partly")
        if self.progress.get("policy_changed"):
            gaps.append("restrictions changed during the import; run it again")
        gaps.extend(self.progress.get("reconcile_gaps") or [])
        self.progress["gaps"] = gaps
        return "failed" if self.progress["failed"] else "done"

    def unsettled(self) -> bool:
        return any(not self.settled(r) for r in self.repo.run_artifacts(self.run_id))

    def may_submit(self, anchors: list[Future[None]]) -> bool:
        if not anchors or self.monotonic() < self.deadline:
            return True
        return any(not anchor.done() for anchor in anchors)

    def import_rows(self, rows: list[dict[str, Any]]) -> None:
        pending = deque(rows)
        failures: list[BaseException] = []
        running: set[Future[None]] = set()
        anchors: list[Future[None]] = []
        with ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix="knowledge-import") as pool:
            while True:
                if pending and not failures and len(running) < self.concurrency:
                    latest: dict[Any, dict[str, Any]] = {}
                    try:
                        self.guard()
                        latest = {r["id"]: r for r in self.repo.run_artifacts(self.run_id)}
                    except Exception as exc:
                        failures.append(exc)
                    while pending and not failures and len(running) < self.concurrency and self.may_submit(anchors):
                        queued = pending.popleft()
                        row = latest.get(queued["id"], queued)
                        if self.settled(row):
                            continue
                        collect_done(running, failures)
                        if failures or not self.may_submit(anchors):
                            pending.appendleft(queued)
                            break
                        anchor = not anchors or self.monotonic() < self.deadline
                        future = pool.submit(self.carry, row)
                        running.add(future)
                        if anchor:
                            anchors.append(future)
                if not running:
                    break
                finished, running = wait_futures(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    error = future.exception()
                    if error is not None:
                        failures.append(error)
        if failures:
            raise first_failure(failures)
        if self.monotonic() >= self.deadline and self.unsettled():
            raise _Defer(datetime.now(UTC) + timedelta(seconds=RESUME_DELAY_SECONDS))

    def carry(self, row: dict[str, Any]) -> None:
        key = str(row["id"])
        with self._lock:
            self._in_flight[key] = {"ordinal": row["ordinal"], "title": row["title"]}
            self.progress["in_flight"] = len(self._in_flight)
        try:
            self.step(row)
        finally:
            with self._lock:
                self._in_flight.pop(key, None)
                self.progress["in_flight"] = len(self._in_flight)
                if self._in_flight:
                    self.progress["current"] = list(self._in_flight.values())[-1]

    def read_source(self) -> tuple[source.SpaceInfo, Tree]:
        space = source.read_space(self.client, self.run["space_id"])
        if space.type == "personal":
            raise _Stop("space_personal")
        return space, source.read_tree(self.client, self.run["space_id"], tick=self.guard, workers=self.concurrency)

    def source_digest(self, space: source.SpaceInfo, tree: Tree) -> str:
        return plan.digest_of({"home": space.homepage_id, "nodes": dump_nodes(tree)})

    def document_roots(self, first: plan.Plan, tree: Tree) -> tuple[set[str], set[str]]:
        roots: set[str] = set()
        empty: set[str] = set()
        for artifact in first.artifacts:
            if artifact.role != plan.ROLE_SPACE or artifact.synthetic or len(artifact.members) != 1:
                continue
            page_id = artifact.members[0]
            if tree.nodes[page_id].kind != "page":
                continue
            self.guard()
            if self.has_content(page_id, tree.nodes[page_id].version):
                roots.add(page_id)
            else:
                empty.add(page_id)
        return roots, empty

    def has_content(self, page_id: str, number: int) -> bool:
        try:
            storage = source.read_storage(self.client, page_id, number)
            if storage is None or convert.has_text(storage):
                return True
            if source.read_sizes(self.client, page_id)[0] > 0:
                return True
            return bool(source.read_comments(self.client, page_id).rows)
        except source.Incomplete:
            return True
        except ConfluenceError as exc:
            if exc.code not in source.SOFT_CODES:
                raise
            return True

    def measure(self, tree: Tree, node_id: str) -> tuple[int, int] | str | None:
        if tree.nodes[node_id].kind != "page":
            return None
        try:
            return source.read_sizes(self.client, node_id)
        except source.Incomplete:
            return "attachments incomplete"
        except ConfluenceError as exc:
            if exc.code not in source.SOFT_CODES:
                raise
            return exc.code

    def read_each(self, items: list[str], read: Callable[[str], Any], detail: str) -> list[Any]:
        workers = self.slice_concurrency()
        results: list[Any] = [None] * len(items)
        pending = deque(range(len(items)))
        running: dict[Future[Any], int] = {}
        failures: list[BaseException] = []
        completed = 0
        stopped = False

        def collect(finished: Any) -> None:
            nonlocal completed
            for future in sorted(finished, key=running.__getitem__):
                index = running.pop(future)
                error = future.exception()
                if error is not None:
                    failures.append(error)
                    continue
                results[index] = future.result()
                completed += 1
                if completed % 25 == 0 and not failures:
                    try:
                        self.save(detail=f"{detail}: {completed} of {len(items)}")
                    except Exception as exc:
                        failures.append(exc)

        def check() -> None:
            nonlocal stopped
            if stopped:
                return
            try:
                self.guard()
            except Exception as exc:
                stopped = True
                failures.append(exc)

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="knowledge-plan") as pool:
            while True:
                while pending and not failures and len(running) < workers:
                    collect([future for future in running if future.done()])
                    check()
                    if failures:
                        break
                    index = pending.popleft()
                    running[pool.submit(read, items[index])] = index
                if not running:
                    break
                finished, _ = wait_futures(running, timeout=1.0, return_when=FIRST_COMPLETED)
                collect(finished)
                check()
        if failures:
            raise first_failure(failures)
        return results

    def compute_plan(self, space: source.SpaceInfo, tree: Tree) -> Computed:
        ordered = sorted(tree.nodes)
        found = self.read_each(
            ordered, lambda node_id: source.read_restriction(self.client, node_id), "Checking restrictions"
        )
        restricted: dict[str, bool | None] = dict(zip(ordered, found, strict=True))
        max_pages = settings.artifact_max_pages()
        max_depth = settings.space_max_depth()
        first = plan.build_plan(
            sized_nodes(tree, {}),
            restricted,
            home_id=space.homepage_id,
            cloud_id=self.begun["cloud_id"],
            limits=PERMISSIVE,
            space_id=space.id,
            space_name=space.name,
            artifact_max_pages=max_pages,
            space_max_depth=max_depth,
        )
        live = sorted({member for artifact in first.artifacts for member in artifact.members})
        sizes: dict[str, tuple[int, int]] = {}
        measured = self.read_each(live, lambda node_id: self.measure(tree, node_id), "Measuring pages")
        for node_id, outcome in zip(live, measured, strict=True):
            if isinstance(outcome, str):
                tree.incomplete[node_id] = outcome
            elif outcome is not None:
                sizes[node_id] = outcome
        document_roots, empty_roots = self.document_roots(first, tree)
        salt = f"{self.begun['cloud_id']}:{self.run_id}" if self.progress.get("fresh") else self.begun["cloud_id"]
        final = plan.build_plan(
            sized_nodes(tree, sizes),
            restricted,
            home_id=space.homepage_id,
            cloud_id=salt,
            limits=plan_limits(),
            space_id=space.id,
            space_name=space.name,
            artifact_max_pages=max_pages,
            space_max_depth=max_depth,
            document_roots=document_roots,
        )
        if final.refused is None and sheets_on():
            final.artifacts = plan.add_sheets(final.artifacts, sized_nodes(tree, sizes), salt)
        digest_source = self.source_digest(space, tree)
        artifacts = [plan.artifact_dict(a) for a in final.artifacts]
        stored_plan: dict[str, Any] = {
            "space": {"id": space.id, "key": space.key, "name": space.name},
            "strip_macros": final.strip_macros,
            "skipped": [s.as_dict() for s in final.skipped[:MAX_SKIPPED_STORED]],
            "skipped_total": len(final.skipped),
            "incomplete": dict(list(tree.incomplete.items())[:MAX_SKIPPED_STORED]),
            "notes": PLAN_NOTES,
            "nodes": dump_nodes(tree),
            "empty_roots": sorted(empty_roots),
            "artifacts": artifacts,
            "summary": plan.summarize(final.artifacts, len(final.skipped)),
            "source_digest": digest_source,
        }
        digest = plan_digest(stored_plan)
        return Computed(space, tree, final, stored_plan, artifacts, digest)

    def preview_phase(self) -> str:
        self.save(detail="Reading the Space", total=0, completed=0)
        space, tree = self.read_source()
        computed = self.compute_plan(space, tree)
        self.progress.update({"detail": None})
        refused = computed.result.refused
        if refused is not None:
            self.final_plan = {
                "space": computed.stored["space"],
                "refused": refused,
                "skipped": computed.stored["skipped"],
                "skipped_total": computed.stored["skipped_total"],
                "summary": computed.stored["summary"],
            }
            raise _Stop(str(refused["code"]))
        self.check_plan(computed.artifacts)
        self.final_plan = computed.stored
        self.final_digest = computed.digest
        return "done"

    def plan_phase(self) -> None:
        self.save(detail="Reading the Space", total=0, completed=0)
        stored_plan = self.run.get("plan")
        if not isinstance(stored_plan, dict):
            self.stamp()
            adopted = self.repo.adopt_plan(
                self.run_id,
                self.job_id,
                self.lease_token,
                import_id=self.import_id,
                space_id=self.run["space_id"],
                progress={**self.progress, "phase": "importing", "detail": None},
            )
            if adopted is None:
                raise _Stop("plan_required")
            self.progress.update({"phase": "importing", "detail": None})
            stored = self.repo.get_run(self.import_id, self.run_id)
            self.run = {**self.run, "plan": (stored or {}).get("plan"), "phase": "importing"}
            artifacts = (self.run["plan"] or {}).get("artifacts")
            if artifacts:
                self.check_plan(artifacts)
            return
        space, tree = self.read_source()
        if self.source_digest(space, tree) != stored_plan.get("source_digest"):
            raise _Stop("source_changed")
        if empty_roots_gained_content(list(stored_plan.get("empty_roots") or []), tree.nodes, self.has_content):
            raise _Stop("source_changed")
        artifacts = stored_plan.get("artifacts") or []
        if plan_digest(stored_plan) != self.run.get("plan_digest"):
            raise _Stop("plan_invalid")
        self.check_plan(artifacts)
        self.progress.update({"phase": "importing", "total": len(artifacts), "completed": 0, "detail": None})
        self.stamp()
        self.repo.freeze_plan(
            self.run_id,
            self.job_id,
            self.lease_token,
            cloud_id=self.begun["cloud_id"],
            space_id=self.run["space_id"],
            plan=stored_plan,
            artifacts=artifacts,
            progress=self.progress,
        )
        self.run = {**self.run, "phase": "importing"}

    def check_plan(self, artifacts: list[dict[str, Any]]) -> None:
        try:
            plan.validate([plan.artifact_from_dict(a) for a in artifacts], max_depth=settings.space_max_depth())
        except (plan.PlanInvalid, KeyError, TypeError, ValueError) as exc:
            raise _Stop("plan_invalid") from exc

    def step(self, row: dict[str, Any]) -> None:
        completed = sum(1 for r in self.repo.run_artifacts(self.run_id) if r["state"] == "done")
        self.save(detail=None, current={"ordinal": row["ordinal"], "title": row["title"]}, completed=completed)
        if row["state"] == "failed":
            self.fall_back(row)
            return
        try:
            adopted = self.reconciled(row)
            if adopted is None and plan.is_sheet(row):
                artifact_id = self.build_sheet(row)
            elif adopted is None:
                self.wait_free()
                artifact_id = self.build_and_accept(row)
            else:
                artifact_id = adopted
                self.mark(row, ("planned", "accepting", "accepted"), "accepted", artifact_id=artifact_id)
            with self.timed("importer_wait"):
                self.wait_done(artifact_id)
            self.mark(row, ("accepted",), "done")
        except _Skip as skipped:
            self.mark(row, ("planned", "accepting", "accepted"), "failed", error=skipped.reason[:MAX_ERROR_CHARS])
            self.fall_back(row)

    def awaits_fallback(self, row: dict[str, Any]) -> bool:
        return row["role"] == "space" and not row["fallback"] and (not row["synthetic"] or self.hub_of_document(row))

    def fall_back(self, row: dict[str, Any]) -> None:
        if not self.awaits_fallback(row):
            return
        fallback_id = str(uuid.uuid5(plan.NAMESPACE, f"{row['export_id']}:fallback"))
        space_name = str((self.run.get("plan") or {}).get("space", {}).get("name") or "Confluence Space")
        title = space_name if row["parent_key"] is None else f"Section {row['position'] + 1}"
        if self.repo.fallback_row(
            self.run_id, self.job_id, self.lease_token, row["id"], export_id=fallback_id, title=title
        ):
            again = next((r for r in self.repo.run_artifacts(self.run_id) if r["id"] == row["id"]), None)
            if again is not None:
                self.step(again)

    def settled(self, row: dict[str, Any]) -> bool:
        if row["state"] == "done":
            return True
        return row["state"] == "failed" and not self.awaits_fallback(row)

    def hub_of_document(self, row: dict[str, Any]) -> bool:
        return is_document_hub(row, self.document_hub_ids())

    def document_hub_ids(self) -> frozenset[str]:
        return frozenset(r["root_page_id"] for r in self.repo.run_artifacts(self.run_id) if r["part"] == 1)

    def mark(self, row: dict[str, Any], expect: tuple[str, ...], state: str, **fields: Any) -> None:
        self.repo.set_artifact(
            self.run_id, self.job_id, self.lease_token, row["id"], expect=expect, state=state, **fields
        )

    def find_existing(self, row: dict[str, Any]) -> dict[str, Any] | None:
        with self.svc.repo.engine.connect() as conn:
            return self.svc.repo.find_import(conn, owner_user_id=self.run["user_id"], export_id=row["export_id"])

    def reconciled(self, row: dict[str, Any]) -> str | None:
        from src.artifacts import transfer_import

        found = self.find_existing(row)
        if found is None:
            return None
        if found.get("status") == "trashed":
            raise _Stop("artifacts_trashed")
        artifact_id = str(found["id"])
        if found.get("import_state") != "importing" or (found.get("import_progress") or {}).get("lease"):
            return artifact_id
        with self.svc.repo.engine.connect() as conn:
            queued = transfer_import._job_pending(conn, artifact_id)
        if queued:
            return artifact_id
        if self.svc.store.last_modified(transfer_import.upload_key(artifact_id)) is not None:
            transfer_import.enqueue_job(artifact_id)
            return artifact_id
        transfer_import._fail_unrepaired(self.svc, artifact_id, "the upload was never stored", upload_missing=True)
        return None

    def wait_free(self) -> None:
        with self.svc.repo.engine.connect() as conn:
            busy = self.svc.repo.count_importing(conn, owner_user_id=self.run["user_id"]) >= self.concurrency
        if busy:
            raise _Defer(datetime.now(UTC) + timedelta(seconds=BUSY_DELAY_SECONDS))

    def recheck(self, nodes: dict[str, TreeNode], members: list[str]) -> None:
        wanted = set(members)
        for member in members:
            wanted.update(ancestors(nodes, member))
        for node_id in sorted(wanted):
            self.guard()
            node = nodes.get(node_id)
            if node is not None and node.kind in source.CHILD_PATHS:
                try:
                    moved = source.read_parent(self.client, node.kind, node_id)[0] != node.parent_id
                except ConfluenceError as exc:
                    if exc.code not in source.SOFT_CODES:
                        raise
                    raise _Skip("ancestry_unreadable") from None
                if moved:
                    raise _Skip("ancestry_changed")
            if source.read_restriction(self.client, node_id) is not False:
                with self._lock:
                    self.force_strip = True
                    self.run = {**self.run, "plan": {**(self.run.get("plan") or {}), "strip_macros": True}}
                    self.progress["policy_changed"] = True
                self.repo.require_strip(self.run_id, self.job_id, self.lease_token)
                raise _Skip("restriction_changed")

    def sheets_of_run(self) -> dict[str, tuple[str, str]]:
        out: dict[str, tuple[str, str]] = {}
        for row in self.repo.run_artifacts(self.run_id):
            if not plan.is_sheet(row) or row["state"] != "done" or not row["artifact_id"] or row["artifact_trashed"]:
                continue
            found = self.svc.repo.get(str(row["artifact_id"]))
            if found is not None and found.get("share_id"):
                out[str(row["root_page_id"])] = (str(found["share_id"]), str(found.get("title") or row["title"]))
        return out

    def build_sheet(self, row: dict[str, Any]) -> str:
        from app.instance_config import artifacts_limits, artifacts_origin
        from src.artifacts.errors import ArtifactError
        from src.artifacts.sheets.drafts import SheetDrafts
        from src.artifacts.sheets.errors import SheetEngineBusy, SheetEngineError
        from src.repositories import artifact_sheet_drafts_repo

        if not sheets_on():
            raise _Skip("sheets_disabled")
        nodes = load_nodes((self.run["plan"] or {}).get("nodes") or [])
        database_id = str(row["root_page_id"])
        node = nodes.get(database_id)
        if node is None or node.kind != "database":
            raise _Skip("database_unknown")
        limits = artifacts_limits()
        self.save(detail="Reading a database")
        rewrite = convert.comment_link_rewriter(
            site_base=self.begun["site_url"],
            index=convert.AttachmentIndex([]),
            shas={},
            when=self.run["created_at"],
            page_id=database_id,
            cloud_id=self.begun["cloud_id"],
            titles=self.titles.page_id,
            pages=self.pages.page_of,
            databases=frozenset(
                str(r["root_page_id"]) for r in self.repo.run_artifacts(self.run_id) if plan.is_sheet(r)
            ),
        )
        context = database.Context(
            users=self.users,
            titles={node_id: n.title for node_id, n in nodes.items()},
            cloud_id=self.begun["cloud_id"],
            origin=artifacts_origin(),
            rewrite=rewrite,
            site_base=str(self.begun["site_url"]),
        )
        try:
            with self.timed("build"):
                table = database.read_table(
                    self.client,
                    database_id,
                    context,
                    max_cells=int(limits["max_sheet_cells"]),
                    max_bytes=int(limits["max_sheet_workbook_bytes"]),
                )
        except database.DatabaseUnreadable as exc:
            raise _Skip(exc.reason) from None
        self.recheck(nodes, [database_id])
        self.save(detail="Writing a Sheet")
        try:
            with self.timed("build"):
                xlsx = database.build_workbook(table.rows, limits)
            with self._lock:
                self._built += 1
            with self.timed("handover"):
                created = SheetDrafts(self.svc, artifact_sheet_drafts_repo()).create(
                    {"id": self.run["user_id"]},
                    title=node.title[: database.MAX_TITLE_CHARS] or "Untitled",
                    xlsx=xlsx,
                    on_create=self.sheet_marker(row, node),
                )
        except SheetEngineBusy:
            raise _Defer(datetime.now(UTC) + timedelta(seconds=BUSY_DELAY_SECONDS)) from None
        except (SheetEngineError, ArtifactError) as exc:
            raise _Skip(f"{exc.code}: {exc.message}") from None
        artifact_id = str(created["artifact"]["id"])
        self.mark(row, ("planned", "accepting", "accepted"), "accepted", artifact_id=artifact_id)
        return artifact_id

    def sheet_marker(self, row: dict[str, Any], node: TreeNode) -> Callable[[Any, str, int], None]:
        original = f"{bundle.SOURCE_KIND}:{self.begun['cloud_id']}:{node.id}"
        author = self.users.name(node.author_id)

        def marker(conn: Any, artifact_id: str, number: int) -> None:
            self.svc.repo.set_version_import_meta(
                conn,
                artifact_id,
                number,
                author_name=author,
                created_at=node.created_at,
                original_id=original,
                queries_key=None,
                summary_source=None,
            )
            self.svc.repo.mark_imported(
                conn,
                artifact_id,
                origin=bundle.SOURCE_KIND,
                imported_from={
                    "export_id": row["export_id"],
                    "base_url": str(self.begun["site_url"]).rstrip("/"),
                    "artifact_id": original,
                    "exported_at": self.run["created_at"].isoformat(),
                },
                progress={
                    "phase": "done",
                    "export_id": row["export_id"],
                    "origin": {"import": self.import_id, "export_id": row["export_id"], "generation": self.generation},
                },
            )

        return marker

    def strip_required(self) -> bool:
        with self._lock:
            return bool((self.run.get("plan") or {}).get("strip_macros")) or self.force_strip

    def build_and_accept(self, row: dict[str, Any]) -> str:
        while True:
            try:
                return self.build_once(row)
            except _Rebuild:
                continue

    def build_once(self, row: dict[str, Any]) -> str:
        from src.artifacts import transfer, transfer_import
        from src.artifacts.errors import ArtifactError

        stored_plan = self.run["plan"] or {}
        nodes = load_nodes(stored_plan.get("nodes") or [])
        members = [str(m) for m in row["members"]]
        space = stored_plan.get("space") or {}
        limits = transfer.TransferLimits.from_config()
        from app.instance_config import artifacts_limits

        configured = artifacts_limits()
        env = bundle.BuildEnv(
            client=self.client,
            users=self.users,
            cloud_id=self.begun["cloud_id"],
            site_url=self.begun["site_url"],
            space_key=str(space.get("key") or ""),
            space_name=str(space.get("name") or ""),
            strip_macros=self.strip_required(),
            limits=limits,
            max_assets=int(configured["max_assets_per_artifact"]),
            max_asset_bytes_total=int(configured["max_asset_bytes_per_artifact"]),
            exported_at=self.run["created_at"],
            tick=self.guard,
            stats=self.stats,
            document_hubs=self.document_hub_ids(),
            titles=self.titles,
            pages=self.pages,
            sheets=self.sheets_of_run(),
        )
        planned = plan.PlannedArtifact(
            root_id=row["root_page_id"],
            part=row["part"],
            ordinal=row["ordinal"],
            title=row["title"],
            members=tuple(members),
            export_id=row["export_id"],
            role=row["role"],
            parent_key=row["parent_key"],
            position=row["position"],
            synthetic=bool(row["synthetic"]),
            clean=bool(row["fallback"]),
        )
        workdir = tempfile.mkdtemp(prefix="agnes-confluence-")
        spool = None
        try:
            self.save(detail="Reading pages and files")
            try:
                with self.timed("build"):
                    built = bundle.build_bundle(env, planned, nodes, os.path.join(workdir, "bundle.zip"), workdir)
            except (bundle.PageUnreadable, source.Incomplete) as exc:
                raise _Skip(getattr(exc, "reason", None) or "incomplete") from None
            except ConfluenceError as exc:
                if exc.code in source.PAGE_UNREADABLE_CODES:
                    raise _Skip(exc.code) from None
                raise
            except ArtifactError as exc:
                raise _Skip(f"{exc.code}: {exc.message}") from None
            with self._lock:
                self._built += 1
            if self.stats.get("download_ok", 0) == 0 and self.stats.get("download_failed", 0) >= DOWNLOAD_FAILURES:
                raise _Stop("downloads_failing")
            self.recheck(nodes, recheck_members(row, members, env.document_hubs))
            with self._lock:
                if self.strip_required() and not env.strip_macros:
                    raise _Rebuild()
                self.mark(
                    row,
                    ("planned", "accepting", "accepted"),
                    "accepting",
                    bundle_sha256=built.sha256,
                    report=built.report,
                )
            self.save(detail="Handing over to the importer")
            with self.timed("handover"):
                spool = transfer_import.UploadSpool(limits.max_transfer_bytes)
                with open(built.path, "rb") as fh:
                    while block := fh.read(transfer_import.UPLOAD_CHUNK):
                        spool.write(block)
            try:
                with self.timed("handover"):
                    accepted = transfer_import.accept(
                        svc=self.svc,
                        owner_user_id=self.run["user_id"],
                        spool=spool,
                        as_copy=False,
                        idempotency_key=None,
                        visibility=OWNER_ONLY_VISIBILITY,
                        origin={
                            "import": self.import_id,
                            "export_id": row["export_id"],
                            "generation": self.generation,
                        },
                        owner_limit=self.concurrency,
                    )
                    transfer_import.finish_accept(self.svc, accepted, spool)
            except transfer_import.ImportBusy:
                raise _Defer(datetime.now(UTC) + timedelta(seconds=BUSY_DELAY_SECONDS)) from None
            except transfer_import.ImportConflict:
                existing = self.reconciled(row)
                if existing is None:
                    raise _Skip("import_conflict") from None
                self.mark(row, ("accepting",), "accepted", artifact_id=existing)
                return existing
            except ArtifactError as exc:
                raise _Skip(f"{exc.code}: {exc.message}") from None
            artifact_id = str(accepted.row["id"])
            self.mark(row, ("accepting",), "accepted", artifact_id=artifact_id)
            return artifact_id
        finally:
            if spool is not None:
                spool.discard()
            shutil.rmtree(workdir, ignore_errors=True)

    def reconcile_phase(self) -> None:
        rows = self.repo.run_artifacts(self.run_id)
        pending = [r for r in rows if r["role"] == "space" and r["reconciled_at"] is None]
        if not pending:
            return
        from src.artifacts.spaces import service as spaces_service
        from src.repositories import users_repo

        if self.run["phase"] != "reconcile":
            self.stamp()
            self.repo.write_run(self.run_id, self.job_id, self.lease_token, progress=self.progress, phase="reconcile")
            self.run = {**self.run, "phase": "reconcile"}
        user = users_repo().get_by_id(self.run["user_id"])
        if user is None:
            raise _Stop("closed")
        spaces = spaces_service()
        kids: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            if row["parent_key"] is not None:
                kids.setdefault(row["parent_key"], []).append(row)
        for row in pending:
            self.guard()
            self.progress["current"] = {"ordinal": row["ordinal"], "title": row["title"]}
            self.save(detail="Building the Spaces")
            key = plan.artifact_key(row["root_page_id"], row["part"])
            members = sorted(kids.get(key, []), key=lambda r: r["position"])
            self.reconcile_one(spaces, user, row, members)

    def conflict(self, row: dict[str, Any], record: dict[str, Any]) -> None:
        self.gap("a Space was edited by a person and was left as they set it")
        kept = {k: v for k, v in record.items() if k != "pending"}
        self.repo.mark_reconciled(
            self.run_id, self.job_id, self.lease_token, row["id"], curation={**kept, "conflict": True}
        )

    def gap(self, text: str) -> None:
        gaps = list(self.progress.get("reconcile_gaps") or [])
        if text not in gaps:
            gaps.append(text)
        self.progress["reconcile_gaps"] = gaps

    def reconcile_one(
        self, spaces: Any, user: dict[str, Any], row: dict[str, Any], members: list[dict[str, Any]]
    ) -> None:
        from src.artifacts.errors import ArtifactError

        container = row["artifact_id"]
        if row["state"] != "done" or not container:
            self.gap("some Spaces could not be built because their own page failed")
            self.repo.mark_reconciled(self.run_id, self.job_id, self.lease_token, row["id"], curation=None)
            return
        desired = [
            m["artifact_id"] for m in members if m["state"] == "done" and m["artifact_id"] and not m["artifact_trashed"]
        ]
        if len(desired) != len(members):
            self.gap("some items could not be placed in their Space")
        try:
            if spaces.repo.get(container) is None:
                spaces.enable(user=user, artifact_id=container)
            current = spaces.curation(user=user, artifact_id=container)
            present = [m["id"] for m in current["members"]]
            record = dict(row.get("curation") or {})
            same = {"incarnation": current["incarnation"]}
            if record.get("conflict"):
                self.conflict(row, record)
                return
            pending = record.get("pending")
            if isinstance(pending, dict):
                if current["incarnation"] != pending.get("incarnation"):
                    ours = False
                elif current["revision"] == pending.get("revision"):
                    ours = True
                elif (
                    current["revision"] == pending.get("revision", -2) + 1
                    and current["home_mode"] == "index"
                    and not current["partial"]
                    and present == pending.get("desired")
                ):
                    ours = True
                    record = {"revision": current["revision"], **same}
                else:
                    ours = False
            elif record.get("revision") is not None:
                ours = record["revision"] == current["revision"] and record.get("incarnation") == current["incarnation"]
            else:
                ours = current["home_mode"] == "authored" and not present and not current["partial"]
            if not ours:
                self.conflict(row, record)
                return
            if (
                current["home_mode"] == "index"
                and present == desired
                and not current["partial"]
                and "pending" not in record
            ):
                self.repo.mark_reconciled(
                    self.run_id,
                    self.job_id,
                    self.lease_token,
                    row["id"],
                    curation={"revision": current["revision"], **same},
                )
                return
            base = current
            self.repo.set_curation(
                self.run_id,
                self.job_id,
                self.lease_token,
                row["id"],
                curation={
                    **same,
                    "pending": {"revision": base["revision"], "incarnation": base["incarnation"], "desired": desired},
                },
            )
            written = spaces.curate(
                user=user,
                artifact_id=container,
                base_revision=base["revision"],
                base_incarnation=base["incarnation"],
                home_mode="index",
                index_layout=current["index_layout"],
                members=[{"id": member} for member in desired],
            )
            self.repo.mark_reconciled(
                self.run_id,
                self.job_id,
                self.lease_token,
                row["id"],
                curation={"revision": written["revision"], "incarnation": written["incarnation"]},
            )
        except ArtifactError as exc:
            self.gap("some Spaces could not be completed")
            self.repo.mark_reconciled(
                self.run_id,
                self.job_id,
                self.lease_token,
                row["id"],
                curation={**(row.get("curation") or {}), "error": exc.code},
            )

    def wait_done(self, artifact_id: str) -> None:
        limit = self.monotonic() + WAIT_SLICE_SECONDS
        self.save(detail="Waiting for the importer")
        while True:
            self.guard()
            pending = self.svc.repo.get_import_row(artifact_id)
            if pending is None:
                if self.svc.repo.get(artifact_id) is not None:
                    return
                raise _Skip("import_vanished")
            if pending["import_state"] == "failed":
                raise _Skip(str(pending.get("import_error") or "import_failed"))
            if self.monotonic() >= limit:
                raise _Defer(datetime.now(UTC) + timedelta(seconds=RESUME_DELAY_SECONDS))
            self.sleep(POLL_SECONDS)

    def budget_deadline(self) -> datetime:
        return self.run["created_at"] + timedelta(hours=settings.run_budget_hours())

    def finish(self, state: str, error: str | None) -> bool:
        self.stamp()
        try:
            stored = self.repo.finish_run_job(
                self.run_id,
                self.job_id,
                self.lease_token,
                state=state,
                error=error,
                progress=self.progress,
                plan=self.final_plan,
                plan_digest=self.final_digest,
                result=self.final_result,
            )
        except RunLost:
            stored = False
        if stored and self.mode == "verify":
            log_safe(
                user_id=None,
                action="knowledge_import.verify_finish",
                resource=f"knowledge_import:{self.import_id}",
                params={
                    "run_id": self.run_id,
                    "state": state,
                    "error": error,
                    "verdict": (self.final_result or {}).get("verdict"),
                },
            )
        elif stored:
            stats = self.progress
            log_safe(
                user_id=None,
                action="knowledge_import.run_finish",
                resource=f"knowledge_import:{self.import_id}",
                params={
                    "run_id": self.run_id,
                    "state": state,
                    "error": error,
                    "artifacts": stats.get("total"),
                    "completed": stats.get("completed"),
                    "failed": stats.get("failed"),
                },
            )
        return stored


def rate_limit(failure: BaseException) -> bool:
    return isinstance(failure, ConfluenceError) and failure.code == "rate_limited"


def outage(failure: BaseException) -> bool:
    return isinstance(failure, ConfluenceError) and failure.code in OUTAGE_CODES


def collect_done(running: set[Future[None]], failures: list[BaseException]) -> None:
    for future in [f for f in running if f.done()]:
        running.discard(future)
        error = future.exception()
        if error is not None:
            failures.append(error)


def submission_order(rows: list[dict[str, Any]], page_ids: frozenset[str]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (-sum(1 for m in r["members"] if str(m) in page_ids), r["ordinal"]))


def first_failure(failures: list[BaseException]) -> BaseException:
    stops = [f for f in failures if isinstance(f, _Stop)]
    if stops:
        return stops[0]
    others = [f for f in failures if not isinstance(f, _Defer) and not rate_limit(f) and not outage(f)]
    if others:
        return others[0]
    limited = [f for f in failures if isinstance(f, ConfluenceError) and rate_limit(f)]
    if limited:
        return max(limited, key=lambda f: f.raised_at + (f.retry_after or 60))
    outages = [f for f in failures if outage(f)]
    if outages:
        return outages[0]
    defers = [f for f in failures if isinstance(f, _Defer)]
    return max(defers, key=lambda f: f.when)


def _end(job: RunJob, state: str, error: str | None) -> dict[str, Any]:
    if not job.finish(state, error):
        return {"abandoned": "lost"}
    return {"run_id": job.run_id, "state": state, "error": error}


STOP_STATES = {
    "cancel": ("cancelled", None),
    "closed": ("cancelled", "closed"),
    "budget_exhausted": ("failed", "budget_exhausted"),
}


def run_import(payload: dict[str, Any], claim: Any) -> Any:
    from app.worker.registry import Deferred

    run_id = payload.get("run_id")
    if not isinstance(run_id, str):
        raise TypeError(f"{RUN_KIND}: payload needs a run_id")
    try:
        uuid.UUID(run_id)
    except ValueError:
        raise TypeError(f"{RUN_KIND}: payload needs a run_id") from None
    repo = knowledge_imports_repo()
    begun = repo.begin_run_job(run_id, claim.job_id, claim.lease_token)
    if begun is None:
        return {"abandoned": "not_runnable"}
    try:
        job = RunJob(begun=begun, job_id=claim.job_id, lease_token=claim.lease_token)
    except ConfluenceError as exc:
        repo.finish_run_job(
            run_id,
            claim.job_id,
            claim.lease_token,
            state="failed",
            error=exc.code,
            progress=begun["run"]["progress"] or {},
        )
        return {"error": exc.code}
    try:
        return drive(job, Deferred)
    finally:
        job.client.close()


def drive(job: RunJob, deferred: type) -> Any:
    if not inventory._site_allowed(job.begun):
        return _end(job, "failed", "site_not_allowed")
    try:
        job.guard()
        job.mark_slice_start()
        state = job.execute()
        error = "artifacts_failed" if state == "failed" else None
        return _end(job, state, error)
    except _Defer as later:
        job.count_outage(False)
        try:
            job.end_slice(rate_limited=False)
        except RunLost:
            return {"abandoned": "lost"}
        return deferred(run_after=later.when)
    except _Stop as stop:
        if stop.reason == "lost":
            return {"abandoned": "lost"}
        state, error = STOP_STATES.get(stop.reason, ("failed", stop.reason))
        return _end(job, state, error)
    except RunLost:
        return {"abandoned": "lost"}
    except service.ConnectError as exc:
        if exc.code == "import_unavailable":
            return _end(job, "cancelled", "closed")
        return _end(job, "failed", exc.code)
    except ConfluenceError as exc:
        if exc.code == "rate_limited":
            delay = max(exc.retry_after or 60, job.client.pause_remaining())
            wait = datetime.now(UTC) + timedelta(seconds=delay)
            if wait > job.budget_deadline():
                return _end(job, "failed", "budget_exhausted")
            job.count_outage(False)
            try:
                job.end_slice(rate_limited=True)
            except RunLost:
                return {"abandoned": "lost"}
            return deferred(run_after=wait)
        if exc.code in OUTAGE_CODES:
            outages = job.count_outage(True)
            wait = datetime.now(UTC) + timedelta(seconds=OUTAGE_WAIT_SECONDS)
            if outages >= MAX_OUTAGES or wait > job.budget_deadline():
                return _end(job, "failed", exc.code)
            try:
                job.end_slice(rate_limited=False, outage=True)
            except RunLost:
                return {"abandoned": "lost"}
            return deferred(run_after=wait)
        return _end(job, "failed", exc.code)
    except source.Incomplete:
        return _end(job, "failed", "listing_incomplete")
    except Exception as exc:
        from src.db_transient import is_transient_db_error

        if is_transient_db_error(exc):
            raise
        logger.error("knowledge import run failed: %s", type(exc).__name__)
        return _end(job, "failed", "internal_error")
