from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlsplit

from src.audit_helpers import log_safe
from src.knowledge_import import service, settings
from src.knowledge_import.confluence_client import (
    ConfluenceClient,
    ConfluenceError,
    Page,
    api_base,
    basic_header,
)
from src.knowledge_import.report import LARGE_FILE_BYTES, build_report
from src.repositories import knowledge_imports_repo
from src.repositories.knowledge_imports_pg import INVENTORY_KIND, RunLost

logger = logging.getLogger(__name__)

SLICE_SECONDS = 240.0
RESUME_DELAY_SECONDS = 2
LIST_LIMIT = 250
PARENT_BATCH = 20
GROUP_BATCH = 25
NESTED_HARD_PAGES = 5000
MAX_CURSOR_RESTARTS = 3
RESTRICTION_LIMIT = 200
OUTAGE_WAIT_SECONDS = 60
MAX_OUTAGES = 10
OUTAGE_CODES = frozenset({"unreachable", "upstream_error"})
CONTAINER_BATCH = 20
SWITCH_RECHECK_SECONDS = 5.0
AUTH_CACHE_SECONDS = 30.0
STALE_RUN_MINUTES = 15
FAR_FUTURE = timedelta(days=3650)
CONTAINER_PATHS = {"folder": "folders", "whiteboard": "whiteboards", "database": "databases", "embed": "embeds"}
STAGE_ERROR_REASONS = {
    "forbidden": "forbidden",
    "unauthorized": "insufficient_scope",
    "not_found": "not_found",
    "bad_link": "unexpected_response",
    "bad_response": "unexpected_response",
    "rejected": "unexpected_response",
    "redirect_refused": "redirect_refused",
}
_SEGMENT = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass(frozen=True)
class Stage:
    name: str
    endpoint: str
    scopes: tuple[str, ...]


STAGES: tuple[Stage, ...] = (
    Stage("spaces_current", "/api/v2/spaces", ("read:space:confluence",)),
    Stage("spaces_archived", "/api/v2/spaces", ("read:space:confluence",)),
    Stage(
        "space_permissions",
        "/api/v2/spaces/{id}/permissions",
        ("read:space.permission:confluence", "read:space:confluence"),
    ),
    Stage("groups", "/rest/api/group/by-id", ("read:group:confluence",)),
    Stage("pages_current", "/api/v2/pages", ("read:page:confluence",)),
    Stage("pages_archived", "/api/v2/pages", ("read:page:confluence",)),
    Stage(
        "containers",
        "/api/v2/{folders|whiteboards|databases|embeds}/{id}",
        (
            "read:folder:confluence",
            "read:whiteboard:confluence",
            "read:database:confluence",
            "read:embed:confluence",
        ),
    ),
    Stage("attachments_current", "/api/v2/attachments", ("read:attachment:confluence",)),
    Stage("attachments_archived", "/api/v2/attachments", ("read:attachment:confluence",)),
    Stage("attachment_versions", "/api/v2/attachments/{id}/versions", ("read:attachment:confluence",)),
)
STAGE_NAMES = tuple(stage.name for stage in STAGES)


class _Stop(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _SliceEnd(Exception):
    pass


class _Capped(Exception):
    pass


class _ListIncomplete(Exception):
    pass


def _ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _sid(value: Any) -> str | None:
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    return value if isinstance(value, str) and _SEGMENT.fullmatch(value) else None


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _space_item(row: dict[str, Any]) -> dict[str, Any] | None:
    sid = _sid(row.get("id"))
    if sid is None:
        return None
    return {
        "kind": "space",
        "source_id": sid,
        "title": row.get("name"),
        "status": row.get("status"),
        "created_at_source": _ts(row.get("createdAt")),
        "author": row.get("authorId"),
        "payload": {"key": row.get("key"), "type": row.get("type"), "homepage_id": row.get("homepageId")},
    }


def _page_item(row: dict[str, Any]) -> dict[str, Any] | None:
    sid = _sid(row.get("id"))
    if sid is None:
        return None
    version = _obj(row.get("version"))
    return {
        "kind": "page",
        "source_id": sid,
        "parent_source_id": _sid(row.get("parentId")),
        "space_id": _sid(row.get("spaceId")),
        "title": row.get("title"),
        "version": _int(version.get("number")),
        "status": row.get("status"),
        "created_at_source": _ts(row.get("createdAt")),
        "updated_at_source": _ts(version.get("createdAt")),
        "author": row.get("authorId"),
        "payload": {"subtype": row.get("subtype"), "parent_type": row.get("parentType")},
    }


def _attachment_item(row: dict[str, Any]) -> dict[str, Any] | None:
    sid = _sid(row.get("id"))
    if sid is None:
        return None
    version = _obj(row.get("version"))
    parent = row.get("pageId") or row.get("blogPostId") or row.get("customContentId")
    return {
        "kind": "attachment",
        "source_id": sid,
        "parent_source_id": _sid(parent),
        "title": row.get("title"),
        "version": _int(version.get("number")),
        "status": row.get("status"),
        "created_at_source": _ts(row.get("createdAt")),
        "updated_at_source": _ts(version.get("createdAt")),
        "author": version.get("authorId"),
        "size_bytes": _int(row.get("fileSize")),
        "payload": {"media_type": row.get("mediaType")},
    }


def _results(data: Any) -> list[dict[str, Any]]:
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise ConfluenceError("bad_response")
    return [r for r in results if isinstance(r, dict)]


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _identity(entry: Any, keys: tuple[str, ...]) -> str | None:
    if not isinstance(entry, dict):
        return None
    for key in keys:
        value = entry.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _restriction_members(client: ConfluenceClient, page: str, who: str) -> tuple[set[str], bool]:
    keys = ("accountId", "userKey", "username", "publicName") if who == "user" else ("id", "name")
    members: set[str] = set()
    start = 0
    for _ in range(NESTED_HARD_PAGES):
        data = client.get(
            client.target(
                f"/rest/api/content/{page}/restriction/byOperation/read",
                {"expand": f"restrictions.{who}", "start": start, "limit": RESTRICTION_LIMIT},
            )
        ).data
        part = _obj(_obj(_obj(data).get("restrictions")).get(who))
        found = _list(part.get("results"))
        for entry in found:
            identity = _identity(entry, keys)
            if identity:
                members.add(identity)
        limit = _int(part.get("limit")) or RESTRICTION_LIMIT
        if not found or len(found) < limit:
            return members, False
        start += len(found)
    return members, True


def read_restrictions(client: ConfluenceClient, page_ids: list[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for page_id in page_ids:
        page = quote(page_id, safe="")
        users, users_cut = _restriction_members(client, page, "user")
        groups, groups_cut = _restriction_members(client, page, "group")
        out[page_id] = {"users": len(users), "groups": len(groups), "truncated": users_cut or groups_cut}
    return out


class Run:
    def __init__(
        self,
        *,
        import_id: str,
        generation: int,
        job_id: str,
        lease_token: str,
        row: dict[str, Any],
        client_factory: Callable[[Callable[[], None], Callable[[], str], Callable[[], str]], ConfluenceClient],
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.repo = knowledge_imports_repo()
        self.import_id = import_id
        self.generation = generation
        self.job_id = job_id
        self.lease_token = lease_token
        self.row = row
        self.monotonic = monotonic
        self.deadline = monotonic() + SLICE_SECONDS
        self.p = self._load(row.get("progress"))
        self.base_requests = int(self.p.get("requests") or 0)
        self.granted = set(row["scopes"].split()) if row.get("scopes") else None
        self.max_items = settings.max_items()
        self._switch_at = float("-inf")
        self._auth_value: str | None = None
        self._auth_at = 0.0
        self._trunc = 0
        self.client = client_factory(self.guard, self.authorization, self.refresh)

    @staticmethod
    def _load(progress: Any) -> dict[str, Any]:
        p = dict(progress) if isinstance(progress, dict) else {}
        p.setdefault("v", 1)
        p.setdefault("done", [])
        p.setdefault("not_covered", {})
        p.setdefault("forbidden", {})
        p.setdefault("truncated", {})
        p.setdefault("partial", {})
        p.setdefault("started_at", datetime.now(UTC).isoformat())
        p["wait_until"] = None
        return p

    def authorization(self) -> str:
        now = self.monotonic()
        if self._auth_value is None or now - self._auth_at > AUTH_CACHE_SECONDS:
            self._auth_value = self._build_auth(force=False)
            self._auth_at = now
        return self._auth_value

    def refresh(self) -> str:
        self._auth_value = self._build_auth(force=True)
        self._auth_at = self.monotonic()
        return self._auth_value

    def _build_auth(self, *, force: bool) -> str:
        self.guard()
        token = service.ensure_access_token(
            self.import_id,
            self.generation,
            now=datetime.now(UTC) + FAR_FUTURE if force else None,
            fence=(self.job_id, self.lease_token),
        )
        if self.row["auth_kind"] == "token":
            return basic_header(self.row.get("connected_account") or "", token)
        return f"Bearer {token}"

    def guard(self) -> None:
        status = self.repo.run_status(self.import_id, self.generation, self.job_id, self.lease_token)
        if status is None:
            raise _Stop("lost")
        if status["cancel"]:
            raise _Stop("cancel")
        now = self.monotonic()
        if now - self._switch_at >= SWITCH_RECHECK_SECONDS:
            self._switch_at = now
            from src.artifacts.page_tree import enabled

            if not enabled():
                raise _Stop("disabled")
        started = _ts(self.p.get("started_at"))
        if started and datetime.now(UTC) - started > timedelta(hours=settings.inventory_budget_hours()):
            raise _Stop("budget")

    def write(
        self,
        items: list[dict[str, Any]] | None = None,
        patches: list[dict[str, Any]] | None = None,
        *,
        report: bool = False,
        reset_outages: bool = True,
    ) -> None:
        if reset_outages:
            self.p["outages"] = 0
        self.p["requests"] = self.base_requests + self.client.requests
        self.p["rate_limit"] = dict(self.client.rate_limit)
        built = self.build_report(None) if report else None
        result = self.repo.write_batch(
            self.import_id,
            self.generation,
            self.job_id,
            self.lease_token,
            items=items or [],
            patches=patches or [],
            progress=self.p,
            report=built,
            max_items=self.max_items,
        )
        if result["capped"]:
            self.p["capped"] = True
            raise _Capped()

    def build_report(self, outcome: str | None) -> dict[str, Any]:
        agg = self.repo.aggregates(self.import_id, large_bytes=LARGE_FILE_BYTES)
        return build_report(agg, self.p, stages=STAGE_NAMES, patterns=settings.review_group_patterns(), outcome=outcome)

    def budget_deadline(self) -> datetime:
        started = _ts(self.p.get("started_at")) or datetime.now(UTC)
        return started + timedelta(hours=settings.inventory_budget_hours())

    def tick(self) -> None:
        if self.monotonic() >= self.deadline:
            raise _SliceEnd()

    def covered(self, stage: Stage) -> bool:
        return self.granted is None or any(scope in self.granted for scope in stage.scopes)

    def mark_not_covered(self, stage: Stage, reason: str) -> None:
        self.p["not_covered"][stage.name] = reason
        self.reset_cursor()
        self.write(report=True)

    def reset_cursor(self) -> None:
        self.p["cursor"] = None
        self.p["after"] = None
        self.p["round"] = 0

    def execute(self) -> None:
        self.guard()
        if self.p.get("capped"):
            raise _Capped()
        for stage in STAGES:
            if stage.name in self.p["done"] or stage.name in self.p["not_covered"]:
                continue
            if self.p.get("stage") != stage.name:
                self.reset_cursor()
            self.p["stage"] = stage.name
            if not self.covered(stage):
                self.mark_not_covered(stage, "insufficient_scope")
                continue
            try:
                self.runner(stage)
            except ConfluenceError as exc:
                reason = STAGE_ERROR_REASONS.get(exc.code)
                if reason is None or (exc.code == "unauthorized" and self.row["auth_kind"] != "oauth"):
                    raise
                self.mark_not_covered(stage, reason)
                continue
            self.p["done"].append(stage.name)
            self.reset_cursor()
            self.write(report=True)
        self.p["stage"] = None

    def runner(self, stage: Stage) -> None:
        name = stage.name
        if name == "spaces_current":
            self.list_stage(stage, {"status": "current", "limit": LIST_LIMIT}, _space_item)
        elif name == "spaces_archived":
            self.list_stage(stage, {"status": "archived", "limit": LIST_LIMIT}, _space_item)
        elif name == "space_permissions":
            self.parent_stage(
                stage,
                ("space",),
                "d_permissions",
                self.permissions_work,
                exclude_type="personal",
            )
        elif name == "groups":
            self.groups_stage(stage)
        elif name == "pages_current":
            self.list_stage(stage, {"status": "current", "limit": LIST_LIMIT, "sort": "id"}, _page_item)
        elif name == "pages_archived":
            self.list_stage(stage, {"status": "archived", "limit": LIST_LIMIT, "sort": "id"}, _page_item)
        elif name == "containers":
            self.containers_stage(stage)
        elif name == "attachments_current":
            self.list_stage(stage, {"status": "current", "limit": LIST_LIMIT}, _attachment_item)
        elif name == "attachments_archived":
            self.list_stage(stage, {"status": "archived", "limit": LIST_LIMIT}, _attachment_item)
        elif name == "attachment_versions":
            self.parent_stage(stage, ("attachment",), "d_versions", self.versions_work, min_version=2)

    def list_stage(
        self, stage: Stage, params: dict[str, Any], convert: Callable[[dict[str, Any]], dict[str, Any] | None]
    ) -> None:
        first = self.client.target(stage.endpoint, params)
        stored = self.p.get("cursor")
        target = str(stored) if isinstance(stored, str) and stored else first
        restarts = 0
        while True:
            try:
                page = self.client.get(target)
            except ConfluenceError as exc:
                expired = exc.status in (400, 404, 410) or exc.code == "bad_link"
                if target != first and expired and restarts < MAX_CURSOR_RESTARTS:
                    restarts += 1
                    self.p["cursor"] = None
                    self.p["restarts"] = int(self.p.get("restarts") or 0) + 1
                    target = first
                    continue
                raise
            items = [item for item in (convert(r) for r in _results(page.data)) if item is not None]
            self.p["cursor"] = page.next
            self.write(items)
            if page.next_rejected:
                raise ConfluenceError("bad_link")
            if page.next is None:
                return
            target = page.next
            self.tick()

    def parent_stage(
        self,
        stage: Stage,
        kinds: tuple[str, ...],
        flag: str,
        work: Callable[[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]], None],
        *,
        status: str | None = None,
        exclude_type: str | None = None,
        min_version: int | None = None,
    ) -> None:
        total, done = self.repo.count_parents(
            self.import_id,
            kinds,
            flag=flag,
            status=status,
            exclude_type=exclude_type,
            min_version=min_version,
        )
        counts = self.p.setdefault("stage_counts", {})
        counts[stage.name] = {"done": done, "total": total}
        while True:
            parents = self.repo.next_parents(
                self.import_id,
                kinds,
                after=self.p.get("after"),
                flag=flag,
                limit=PARENT_BATCH,
                status=status,
                exclude_type=exclude_type,
                min_version=min_version,
            )
            if not parents:
                self.p["after"] = None
                return
            for parent in parents:
                items: list[dict[str, Any]] = []
                patches: list[dict[str, Any]] = []
                denied = 0
                self._trunc = 0
                try:
                    work(parent, items, patches)
                except _ListIncomplete:
                    items, patches = [], []
                    self._trunc = max(self._trunc, 1)
                except ConfluenceError as exc:
                    items, patches = [], []
                    if exc.code == "forbidden":
                        denied = 1
                        patch = {"denied": True, flag: True}
                    elif exc.code == "not_found":
                        patch = {flag: True}
                    else:
                        raise
                    patches.append({"kind": parent["kind"], "source_id": parent["source_id"], "payload": patch})
                if denied:
                    forbidden = self.p["forbidden"]
                    forbidden[stage.name] = int(forbidden.get(stage.name) or 0) + denied
                if self._trunc:
                    truncated = self.p["truncated"]
                    truncated[stage.name] = int(truncated.get(stage.name) or 0) + self._trunc
                self.p["after"] = parent["source_id"]
                if any(flag in _obj(patch.get("payload")) for patch in patches):
                    counts[stage.name] = {"done": min(counts[stage.name]["done"] + 1, total), "total": total}
                self.write(items, patches)
                self.tick()

    def nested(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        first = self.client.target(path, params)
        target = first
        collected: list[dict[str, Any]] = []
        restarts = 0
        pages = 0
        while pages < NESTED_HARD_PAGES:
            try:
                page: Page = self.client.get(target)
            except ConfluenceError as exc:
                expired = exc.status in (400, 404, 410) or exc.code == "bad_link"
                if target == first or not expired:
                    raise
                if restarts >= MAX_CURSOR_RESTARTS:
                    raise _ListIncomplete() from None
                restarts += 1
                collected.clear()
                target = first
                pages = 0
                continue
            pages += 1
            collected.extend(_results(page.data))
            if page.next_rejected:
                self._trunc += 1
            if page.next is None:
                return collected
            target = page.next
        self._trunc += 1
        return collected

    def permissions_work(
        self, parent: dict[str, Any], items: list[dict[str, Any]], patches: list[dict[str, Any]]
    ) -> None:
        space = parent["source_id"]
        rows = self.nested(f"/api/v2/spaces/{quote(space, safe='')}/permissions", {"limit": LIST_LIMIT})
        for row in rows:
            principal = _obj(row.get("principal"))
            operation = _obj(row.get("operation"))
            perm_id = _sid(row.get("id"))
            if perm_id is None or operation.get("key") != "read" or operation.get("targetType") != "space":
                continue
            items.append(
                {
                    "kind": "space_permission",
                    "source_id": f"{space}:{perm_id}",
                    "parent_source_id": space,
                    "space_id": space,
                    "payload": {
                        "principal_type": principal.get("type"),
                        "principal_id": principal.get("id"),
                        "operation": operation.get("key"),
                        "target": operation.get("targetType"),
                    },
                }
            )
        patches.append(
            {
                "kind": "space",
                "source_id": space,
                "payload": {"d_permissions": True, "permissions_truncated": self._trunc > 0},
            }
        )

    def groups_stage(self, stage: Stage) -> None:
        while True:
            ids = [gid for gid in self.repo.pending_group_ids(self.import_id, GROUP_BATCH) if _sid(gid)]
            if not ids:
                return
            items: list[dict[str, Any]] = []
            denied = 0
            for gid in ids:
                try:
                    page = self.client.get(self.client.target(stage.endpoint, {"id": gid}))
                    name = page.data.get("name") if isinstance(page.data, dict) else None
                    items.append({"kind": "group", "source_id": gid, "title": name if isinstance(name, str) else None})
                except ConfluenceError as exc:
                    if exc.code not in ("forbidden", "not_found"):
                        raise
                    denied += exc.code == "forbidden"
                    items.append({"kind": "group", "source_id": gid, "payload": {"unresolved": True}})
            if denied:
                forbidden = self.p["forbidden"]
                forbidden[stage.name] = int(forbidden.get(stage.name) or 0) + denied
            self.write(items)
            self.tick()

    def containers_stage(self, stage: Stage) -> None:
        counts = self.p.setdefault("stage_counts", {})
        done = int(counts.get(stage.name, {}).get("done", 0))
        while True:
            pending = self.repo.pending_containers(self.import_id, CONTAINER_BATCH)
            if not pending:
                return
            for kind, sid in pending:
                denied = 0
                try:
                    page = self.client.get(self.client.target(f"/api/v2/{CONTAINER_PATHS[kind]}/{quote(sid, safe='')}"))
                    row = _obj(page.data)
                    item = {
                        "kind": kind,
                        "source_id": sid,
                        "parent_source_id": _sid(row.get("parentId")),
                        "space_id": _sid(row.get("spaceId")),
                        "title": row.get("title"),
                        "status": row.get("status"),
                        "author": row.get("authorId"),
                        "created_at_source": _ts(row.get("createdAt")),
                        "payload": {"parent_type": row.get("parentType")},
                    }
                except ConfluenceError as exc:
                    if exc.code not in ("forbidden", "not_found"):
                        raise
                    denied = int(exc.code == "forbidden")
                    item = {"kind": kind, "source_id": sid, "payload": {"unresolved": True}}
                if denied:
                    forbidden = self.p["forbidden"]
                    forbidden[stage.name] = int(forbidden.get(stage.name) or 0) + denied
                done += 1
                counts[stage.name] = {"done": done, "total": done, "open": True}
                self.write([item])
                self.tick()

    def versions_work(self, parent: dict[str, Any], items: list[dict[str, Any]], patches: list[dict[str, Any]]) -> None:
        versions = self.nested(
            f"/api/v2/attachments/{quote(parent['source_id'], safe='')}/versions", {"limit": LIST_LIMIT}
        )
        patches.append(
            {
                "kind": "attachment",
                "source_id": parent["source_id"],
                "payload": {"versions": len(versions), "d_versions": True},
            }
        )

    def finish(self, state: str, error: str | None, outcome: str) -> bool:
        if state == "inventory_done":
            self.p["stage"] = None
        self.p["requests"] = self.base_requests + self.client.requests
        self.p["rate_limit"] = dict(self.client.rate_limit)
        return self.repo.finish_run(
            self.import_id,
            self.generation,
            self.job_id,
            self.lease_token,
            state=state,
            error=error,
            progress=self.p,
            report=self.build_report(outcome),
        )

    def pause(self, wait_until: datetime) -> None:
        self.p["wait_until"] = wait_until.isoformat()
        try:
            self.write(reset_outages=False)
        except (RunLost, _Capped):
            return


def _site_allowed(row: dict[str, Any]) -> bool:
    allowed = settings.allowed_site()
    host = (urlsplit(row.get("site_url") or "").hostname or "").lower()
    return bool(allowed) and host == allowed


def _client_factory(row: dict[str, Any]) -> Callable[..., ConfluenceClient]:
    base = api_base(auth_kind=row["auth_kind"], cloud_id=row["cloud_id"], site_url=row["site_url"])

    def build(
        guard: Callable[[], None], authorization: Callable[[], str], refresh: Callable[[], str]
    ) -> ConfluenceClient:
        return ConfluenceClient(
            base=base,
            authorization=authorization,
            refresh=refresh if row["auth_kind"] == "oauth" else None,
            guard=guard,
        )

    return build


def run_inventory(payload: dict[str, Any], claim: Any) -> Any:
    from app.worker.registry import Deferred

    import_id = payload.get("import_id")
    generation = payload.get("generation")
    if not isinstance(import_id, str) or not isinstance(generation, int) or isinstance(generation, bool):
        raise TypeError(f"{INVENTORY_KIND}: payload needs an import_id and a generation")
    repo = knowledge_imports_repo()
    row = repo.begin_run(import_id, generation, claim.job_id, claim.lease_token)
    if row is None:
        return {"abandoned": "not_runnable"}
    try:
        run = Run(
            import_id=import_id,
            generation=generation,
            job_id=claim.job_id,
            lease_token=claim.lease_token,
            row=row,
            client_factory=_client_factory(row),
        )
    except ConfluenceError as exc:
        _fail_unstarted(repo, import_id, generation, claim, exc.code)
        return {"error": exc.code}
    try:
        return _drive(run, Deferred)
    finally:
        run.client.close()


def _fail_unstarted(repo: Any, import_id: str, generation: int, claim: Any, code: str) -> None:
    repo.finish_run(
        import_id,
        generation,
        claim.job_id,
        claim.lease_token,
        state="inventory_failed",
        error=code,
        progress={"v": 1, "done": [], "not_covered": {}, "forbidden": {}},
        report=None,
    )


def _drive(run: Run, deferred: type) -> Any:
    if row_cancelled(run):
        return _end(run, "inventory_failed", "cancelled", "cancelled")
    if not _site_allowed(run.row):
        return _end(run, "inventory_failed", "site_not_allowed", "failed")
    try:
        run.execute()
        return _end(run, "inventory_done", None, "done")
    except _SliceEnd:
        return deferred(run_after=datetime.now(UTC) + timedelta(seconds=RESUME_DELAY_SECONDS))
    except _Capped:
        return _end(run, "inventory_done", None, "done")
    except (RunLost, _Stop) as stop:
        reason = stop.reason if isinstance(stop, _Stop) else "lost"
        if reason == "lost":
            return {"abandoned": "lost"}
        mapped = {
            "cancel": ("cancelled", "cancelled"),
            "disabled": ("disabled", "failed"),
            "budget": ("budget_exhausted", "failed"),
        }
        error, outcome = mapped[reason]
        return _end(run, "inventory_failed", error, outcome)
    except service.ConnectError as exc:
        if exc.code == "reconnect_required":
            return {"state": "needs_reconnect"}
        if exc.code == "import_unavailable":
            return {"abandoned": "unavailable"}
        return _end(run, "inventory_failed", exc.code, "failed")
    except ConfluenceError as exc:
        if exc.code == "rate_limited":
            wait = datetime.now(UTC) + timedelta(seconds=exc.retry_after or 60)
            if wait > run.budget_deadline():
                return _end(run, "inventory_failed", "budget_exhausted", "failed")
            run.pause(wait)
            return deferred(run_after=wait)
        if exc.code in OUTAGE_CODES:
            outages = int(run.p.get("outages") or 0) + 1
            wait = datetime.now(UTC) + timedelta(seconds=OUTAGE_WAIT_SECONDS)
            if outages >= MAX_OUTAGES or wait > run.budget_deadline():
                run.p["outages"] = outages
                return _end(run, "inventory_failed", exc.code, "failed")
            run.p["outages"] = outages
            run.pause(wait)
            return deferred(run_after=wait)
        return _end(run, "inventory_failed", exc.code, "failed")
    except Exception as exc:
        from src.db_transient import is_transient_db_error

        if is_transient_db_error(exc):
            raise
        logger.error("knowledge import inventory failed: %s", type(exc).__name__)
        return _end(run, "inventory_failed", "internal_error", "failed")


def row_cancelled(run: Run) -> bool:
    return bool(run.row.get("cancel"))


def _end(run: Run, state: str, error: str | None, outcome: str) -> dict[str, Any]:
    try:
        stored = run.finish(state, error, outcome)
    except RunLost:
        stored = False
    if not stored:
        return {"abandoned": "lost"}
    log_safe(
        user_id=None,
        action="knowledge_import.inventory_finish",
        resource=f"knowledge_import:{run.import_id}",
        params={"state": state, "error": error},
    )
    return {"import_id": run.import_id, "state": state, "error": error}
