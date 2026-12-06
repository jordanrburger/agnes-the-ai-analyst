from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from src.knowledge_import import database
from src.knowledge_import import plan as import_plan
from src.knowledge_import import source as import_source
from src.knowledge_import import verify_content as content
from src.knowledge_import import verify_source as vs
from src.knowledge_import.convert import parse_ts
from src.knowledge_import.run import RESUME_DELAY_SECONDS, RunJob, _Defer, _Stop

MAX_DIFFERENCES = 200
_CONTAINER_LINK = re.compile(r"^(?:/wiki)?/spaces/[^/]+/(database|whiteboard|embed)/([0-9]{1,20})(?:/[^/]*)?$")
CATEGORIES = (
    "pages",
    "versions",
    "content",
    "files",
    "comments",
    "links",
    "space_links",
    "containers",
    "blog_posts",
    "attachment_comments",
)
STATUSES = ("ok", "missing", "different", "unverified", "excluded")
COVERAGE = "content visible to the connected account"
NOTES = [
    "Only what the connected Confluence account can see is compared; content hidden from it is not covered.",
    "Folders, whiteboards, databases and embeds are found through Confluence's search of the Space as well as "
    "from the pages; when that search fails or misses one a page leads to, their list counts as incomplete.",
    "Imported files keep their name, version number and content; their Confluence attachment id, uploader and "
    "upload time are not kept, so files are matched by name, version number and content.",
]
STORE_PREFIX = "knowledge-imports"
LISTING_FORMAT = 1
EVIDENCE_FORMAT = 2
SKIP_REASONS = {
    "restricted": "Left out by the plan: restricted in Confluence.",
    "restriction_unknown": "Left out by the plan: its restrictions could not be read.",
    "ancestor_missing": "Left out by the plan: its parent could not be read.",
    "unreachable": "Left out by the plan: not reachable from the top of the Space.",
    "too_large": "Left out by the plan: too large for one artifact.",
    "empty_root": "Left out by the plan: it has no content of its own and only groups other pages.",
}
IMPORTER_COUNTERS = (
    "comments_clipped",
    "comment_dates_fallback",
    "comments_truncated",
    "revisions_missing",
    "attachments_skipped",
    "attachments_dropped",
    "pages_left_out",
    "artifacts_not_done",
)
REVISION_FIELDS = (
    "store",
    "artifact_id",
    "page_id",
    "number",
    "state",
    "title",
    "note",
    "html_key",
    "html_sha256",
    "source_key",
    "imported_original_id",
    "imported_author_name",
    "imported_created_at",
    "artifact_status",
    "page_trashed",
)
COMMENT_FIELDS = (
    "id",
    "page_id",
    "thread_id",
    "selector",
    "body",
    "status",
    "imported_author_name",
    "imported_created_at",
)
ASSET_FIELDS = ("artifact_id", "sha256", "size", "state", "object_key")
_VERSION = re.compile(r"v[0-9]{1,9}")
SHEET_FAILURES = {
    "sheets_disabled": "Sheets were turned off on this instance",
    "forbidden": "Confluence refused to list the database's rows",
    "not_found": "Confluence did not find the database's rows",
}


def store_key(import_id: str, run_id: str, name: str) -> str:
    return f"{STORE_PREFIX}/{import_id}/verifications/{run_id}/{name}"


def evidence_key(import_id: str, run_id: str, sha256: str) -> str:
    return store_key(import_id, run_id, f"evidence-{sha256}.jsonl")


def item(category: str, key: str, status: str, detail: str | None = None, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"category": category, "key": key, "status": status}
    if detail:
        out["detail"] = detail
    out.update({k: v for k, v in extra.items() if v is not None and v is not False})
    return out


def _md5(data: bytes) -> str:
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _stamp(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _comment_id(original: Any) -> str | None:
    parts = str(original or "").split(":")
    return parts[3] if len(parts) == 4 and parts[2] == "comment" and parts[3] else None


class Destination:
    def __init__(self, raw: dict[str, list[dict[str, Any]]], baseline: dict[str, Any]) -> None:
        rows = [r for r in baseline.get("artifacts") or [] if isinstance(r, dict)]
        synthetic = {str(r["artifact_id"]) for r in rows if r.get("synthetic") and r.get("artifact_id")}
        known_pages = {str(p) for ids in (baseline.get("pages") or {}).values() for p in ids}
        self.by_source: dict[str, list[dict[str, Any]]] = {}
        for row in raw["revisions"]:
            if row["store"] == "home" and str(row["artifact_id"]) in synthetic:
                continue
            if row["store"] == "page" and str(row["page_id"]) not in known_pages:
                continue
            parts = str(row["imported_original_id"] or "").split(":")
            if len(parts) != 4 or not _VERSION.fullmatch(parts[3]):
                continue
            self.by_source.setdefault(parts[2], []).append({**row, "source_number": int(parts[3][1:])})
        self.threads: dict[str, dict[str, Any]] = {}
        for row in raw["threads"]:
            comment_id = _comment_id(row["imported_original_id"])
            if comment_id is not None:
                self.threads[comment_id] = row
        self.replies: dict[str, dict[str, Any]] = {}
        for row in raw["replies"]:
            comment_id = _comment_id(row["imported_original_id"])
            if comment_id is not None:
                self.replies[comment_id] = row
        self.assets: dict[tuple[str, str], dict[str, Any]] = {
            (str(r["artifact_id"]), str(r["sha256"])): r for r in raw["assets"]
        }
        self.left_out: dict[str, str] = {}
        for row in rows:
            report = _dict(row.get("report"))
            for entry in report.get("excluded") or []:
                if isinstance(entry, dict) and entry.get("id"):
                    self.left_out[str(entry["id"])] = f"Left out by the import: {entry.get('reason') or 'unknown'}."

    def comments_on(self, page_ids: set[str]) -> list[tuple[str, dict[str, Any]]]:
        threads = {cid: row for cid, row in self.threads.items() if str(row["page_id"]) in page_ids}
        thread_ids = {row["id"] for row in threads.values()}
        replies = [(cid, row) for cid, row in self.replies.items() if row["thread_id"] in thread_ids]
        return sorted(threads.items()) + sorted(replies)

    def fingerprint(self, source_id: str) -> str:
        revisions = self.by_source.get(source_id, [])
        page_ids = {str(r["page_id"]) for r in revisions}
        artifacts = {str(r["artifact_id"]) for r in revisions}
        return digest(
            {
                "revisions": sorted(
                    [[r[k] for k in REVISION_FIELDS] for r in revisions], key=lambda v: json.dumps(v, default=str)
                ),
                "comments": [[cid, *[row.get(k) for k in COMMENT_FIELDS]] for cid, row in self.comments_on(page_ids)],
                "assets": [
                    [r[k] for k in ASSET_FIELDS]
                    for (artifact_id, _), r in sorted(self.assets.items())
                    if artifact_id in artifacts
                ],
            }
        )


class Aggregate:
    def __init__(self) -> None:
        self.totals = {category: dict.fromkeys(STATUSES, 0) for category in CATEGORIES}
        self.differences: dict[str, list[dict[str, Any]]] = {category: [] for category in CATEGORIES}
        self.truncated = dict.fromkeys(CATEGORIES, 0)
        self.changed = 0
        self.blocking = 0
        self.count = 0

    def add(self, entry: dict[str, Any]) -> None:
        category = entry["category"]
        self.count += 1
        self.totals[category][entry["status"]] += 1
        flagged = bool(entry.get("changed_since_import"))
        if flagged:
            self.changed += 1
        if entry["status"] == "ok" and not flagged:
            return
        self.blocking += 1
        if len(self.differences[category]) < MAX_DIFFERENCES:
            self.differences[category].append(entry)
        else:
            self.truncated[category] += 1


class EvidenceFile:
    def __init__(self) -> None:
        handle, self.path = tempfile.mkstemp(prefix="agnes-verify-", suffix=".jsonl")
        self.out = os.fdopen(handle, "wb")
        self.sha = hashlib.sha256()
        self.md5 = hashlib.md5(usedforsecurity=False)
        self.size = 0

    def line(self, value: dict[str, Any]) -> None:
        data = json.dumps(value, sort_keys=True, default=str).encode() + b"\n"
        self.out.write(data)
        self.sha.update(data)
        self.md5.update(data)
        self.size += len(data)

    def close(self) -> None:
        self.out.close()

    def discard(self) -> None:
        self.out.close()
        if os.path.exists(self.path):
            os.unlink(self.path)


class Verifier:
    def __init__(self, job: RunJob) -> None:
        self.job = job
        self.repo = job.repo
        self.store = job.svc.store
        self.client = job.client
        baseline = (job.run.get("plan") or {}).get("baseline")
        if not isinstance(baseline, dict):
            raise _Stop("plan_invalid")
        self.baseline: dict[str, Any] = baseline
        self.cloud_id = str(baseline.get("cloud_id") or "")
        self.started = parse_ts(baseline.get("import_started_at")) or job.run["created_at"]
        plan = baseline.get("plan") or {}
        self.plan: dict[str, Any] = plan
        self.nodes: dict[str, list[Any]] = {str(n[0]): n for n in plan.get("nodes") or []}
        self.coverage = vs.Coverage()
        self.resolved: dict[str, tuple[str, str, str | None]] = {}
        self.remote_pages: dict[str, dict[str, Any] | None] = {}
        self.remote_blogs: dict[str, dict[str, Any] | None] = {}
        self.titles = vs.TitleLookup(self.client)
        self.space_keys: dict[str, str] = {}
        self.assets_checked: dict[tuple[str, str], tuple[str, str | None]] = {}
        self.space_pages: set[str] = {node_id for node_id, node in self.nodes.items() if node[1] == "page"}
        self.container_kinds: dict[str, str] = {
            node_id: str(node[1]) for node_id, node in self.nodes.items() if len(node) > 1 and node[1] != "page"
        }
        self.checked_heads: dict[str, tuple[str, int]] = {}
        self.sheets: dict[str, dict[str, Any]] = {
            str(r["root_page_id"]): r
            for r in baseline.get("artifacts") or []
            if isinstance(r, dict) and import_plan.is_sheet(r)
        }

    def learn_listing(self, listing: vs.SpaceListing) -> None:
        self.space_pages |= set(listing.pages)
        self.container_kinds.update({c.id: c.kind for c in listing.containers.values()})

    def page_of(self, content_id: str) -> str:
        if content_id in self.space_pages or not content_id.isdigit():
            return content_id
        if content_id not in self.remote_pages:
            self.remote_pages[content_id] = vs.single(self.client, f"/api/v2/pages/{quote(content_id, safe='')}")
        page = self.remote_pages[content_id] or {}
        found = str(page.get("id") or "")
        if page.get("status") == "historical" and found.isdigit() and found != content_id:
            return found
        return content_id

    def container_link(self, href: str) -> tuple[str, str, dict[str, Any]] | None:
        found = _CONTAINER_LINK.match(urlsplit(href).path)
        if found is None or self.container_kinds.get(found.group(2)) != found.group(1):
            return None
        kind = found.group(1)
        return "excluded", f"Links to a {kind} of this Space, which is not copied.", {"container": found.group(2)}

    def converted(self, database_id: str) -> bool:
        row = self.sheets.get(database_id)
        return row is not None and row.get("state") == "done" and bool(row.get("artifact_id"))

    def check_sheet(self, database_id: str, visible: bool) -> tuple[str, str, list[dict[str, Any]]]:
        from app.instance_config import artifacts_limits, artifacts_origin
        from src.artifacts.errors import ArtifactError
        from src.artifacts.sheets.errors import SheetEngineError

        row = self.sheets.get(database_id)
        if row is None:
            return (
                "excluded",
                "This database was not converted into a Sheet; only a note pointing to Confluence is.",
                [],
            )
        if not self.converted(database_id):
            reason = str(row.get("error") or row.get("state") or "unknown")
            return "missing", f"This database was not converted into a Sheet: {SHEET_FAILURES.get(reason, reason)}.", []
        if not visible:
            return "unverified", "This database is no longer visible in Confluence.", []
        limits = artifacts_limits()
        site = self.site
        planned = replace(site, databases=frozenset(self.sheets))
        context = database.Context(
            users=self.job.users,
            titles={node_id: str(node[2]) for node_id, node in self.nodes.items() if len(node) > 2},
            cloud_id=self.cloud_id,
            origin=artifacts_origin(),
            rewrite=lambda url: content.page_target(url, planned),
            site_base=site.base,
        )
        try:
            table = database.read_table(
                self.client,
                database_id,
                context,
                max_cells=int(limits["max_sheet_cells"]),
                max_bytes=int(limits["max_sheet_workbook_bytes"]),
            )
        except database.DatabaseUnreadable as exc:
            return "unverified", f"The database could not be read from Confluence: {exc.reason}.", []
        links: list[dict[str, Any]] = []
        self.link_items(f"database:{database_id}", database_id, sorted(set(table.hrefs)), links)
        artifact_id = str(row["artifact_id"])
        number, gone = database.reader_version(self.job.svc, artifact_id)
        if number is None:
            return "missing", str(gone), links
        try:
            difference = database.sheet_difference(self.job.svc, artifact_id, number, table.rows, limits)
        except (ArtifactError, SheetEngineError) as exc:
            return "unverified", f"The Sheet could not be read: {exc.message}", links
        self.checked_heads[database_id] = (artifact_id, number)
        if database.reader_version(self.job.svc, artifact_id)[0] != number:
            return "unverified", "The Sheet changed while it was checked; verify again.", links
        if difference is not None:
            return "different", difference, links
        if table.lossy:
            r, c, what = table.lossy[0]
            more = f" ({len(table.lossy)} such cells)" if len(table.lossy) > 1 else ""
            return "different", f"Row {r}, column {c} holds {what}{more}.", links
        page = self.sheet_page(database_id, artifact_id)
        if page is not None:
            return "different", page, links
        return "ok", "Converted into a Sheet with the same cells as in Confluence.", links

    def recheck_sheets(self, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        moved = {
            f"container:{database_id}"
            for database_id, (artifact_id, number) in self.checked_heads.items()
            if database.reader_version(self.job.svc, artifact_id)[0] != number
        }
        return [
            {**entry, "status": "unverified", "detail": "The Sheet changed while it was checked; verify again."}
            if entry["key"] in moved
            else entry
            for entry in entries
        ]

    def sheet_page(self, database_id: str, artifact_id: str) -> str | None:
        live = [
            r
            for r in self.dest.by_source.get(database_id, [])
            if r["artifact_status"] != "trashed" and not r["page_trashed"]
        ]
        if not live:
            return "The database's page is not in the imported artifacts."
        latest = max(live, key=lambda r: int(r["source_number"]))
        stored = self.store.get_bytes(str(latest["html_key"])) if latest.get("html_key") else None
        sheet = self.job.svc.repo.get(artifact_id) or {}
        wanted = f'href="/p/{sheet.get("share_id")}"'
        if stored is None or wanted not in stored.decode("utf-8", "replace"):
            return "The database's page does not link to its Sheet; import the Space again to repair it."
        return None

    def key(self, name: str) -> str:
        return store_key(self.job.import_id, self.job.run_id, name)

    def read_json(self, name: str) -> Any:
        data = self.store.get_bytes(self.key(name))
        if data is None:
            return None
        try:
            return json.loads(data)
        except ValueError:
            return None

    def write_json(self, name: str, value: Any) -> None:
        data = json.dumps(value, sort_keys=True, default=str).encode()
        self.store.put_bytes(self.key(name), data, _md5(data))

    def after(self, moment: datetime | None) -> bool:
        return moment is not None and moment > self.started

    def load_destination(self) -> None:
        self.dest = Destination(self.repo.verification_destination(self.cloud_id, self.artifact_ids()), self.baseline)
        self.assets_checked = {}
        self.resolved = {}

    def execute(self) -> str:
        self.job.guard()
        listing = self.listing()
        self.learn_listing(listing)
        self.coverage.merge(listing.coverage.reasons)
        self.load_destination()
        union = self.page_ids(listing)
        total = len(union)
        for index, page_id in enumerate(union, start=1):
            self.job.guard()
            found = listing.pages.get(page_id)
            stored = self.read_json(f"pages/{page_id}.json")
            version = found.version if found else None
            fingerprint = self.dest.fingerprint(page_id)
            if isinstance(stored, dict) and stored.get("dest") == fingerprint and stored.get("version") == version:
                continue
            self.job.save(
                phase="verifying", detail=f"Checking pages: {index} of {total}", total=total, completed=index - 1
            )
            marker = vs.page_marker(self.client, page_id, self.job.guard) if found else None
            checked = self.check_page(page_id, listing)
            self.write_json(
                f"pages/{page_id}.json", {"version": version, "dest": fingerprint, "marker": marker, **checked}
            )
            if not isinstance(stored, dict):
                self.job.note_progress()
            self.defer_if_late(index < total)
        live, pages = self.revalidate(listing, union)
        self.job.save(phase="verifying", detail="Writing the check results", total=len(pages), completed=len(pages))
        self.job.progress.update({"detail": None})
        self.job.final_result = self.finish_result(listing, live, pages)
        for name in ["listing.json", *(f"pages/{page_id}.json" for page_id in pages)]:
            self.store.delete_object(self.key(name))
        return "done"

    def revalidate(self, listing: vs.SpaceListing, union: list[str]) -> tuple[vs.SpaceListing, list[str]]:
        self.job.save(phase="verifying", detail="Reading the Space again", total=0, completed=0)
        now, gaps = vs.read_page_list(self.client, self.job.run["space_id"])
        live = vs.SpaceListing(pages=now, containers=listing.containers, blog_posts=listing.blog_posts)
        for reason in gaps:
            live.coverage.gap("pages", f"final reading: {reason}")
        self.load_destination()
        known = set(union)
        pages = sorted(known | (set(now) - set(listing.containers)), key=lambda v: (len(v), v))
        total = len(pages)
        for index, page_id in enumerate(pages, start=1):
            self.job.guard()
            self.job.save(
                phase="verifying",
                detail=f"Checking again for changes: {index} of {total}",
                total=total,
                completed=index - 1,
            )
            stored = _dict(self.read_json(f"pages/{page_id}.json"))
            found = now.get(page_id)
            version = found.version if found else None
            marker = vs.page_marker(self.client, page_id, self.job.guard) if found else None
            fingerprint = self.dest.fingerprint(page_id)
            appeared = page_id not in known
            moved = appeared or version != stored.get("version") or marker != stored.get("marker")
            if not moved and fingerprint == stored.get("dest") and "items" in stored:
                continue
            checked = self.check_page(page_id, live)
            if moved and checked["items"]:
                note = (
                    "Appeared in Confluence while the check ran."
                    if appeared
                    else "Changed in Confluence while the check ran."
                )
                page_item = checked["items"][0]
                page_item["changed_since_import"] = True
                page_item["detail"] = " ".join(part for part in (page_item.get("detail"), note) if part)
            self.write_json(
                f"pages/{page_id}.json", {"version": version, "dest": fingerprint, "marker": marker, **checked}
            )
            if not stored:
                self.job.note_progress()
        return live, pages

    def artifact_ids(self) -> list[str]:
        return [str(a) for a in self.baseline.get("artifact_ids") or []]

    @property
    def site(self) -> content.Site:
        return content.site_of(
            str(self.job.begun.get("site_url") or ""),
            self.cloud_id,
            self.titles.page_id,
            self.page_of,
            str((self.plan.get("space") or {}).get("key") or ""),
            frozenset(d for d in self.sheets if self.converted(d)),
        )

    def page_ids(self, listing: vs.SpaceListing) -> list[str]:
        containers = {node_id for node_id, node in self.nodes.items() if node[1] != "page"} | set(listing.containers)
        known = {node_id for node_id, node in self.nodes.items() if node[1] == "page"}
        found = {source_id for source_id in self.dest.by_source if source_id.isdigit()}
        return sorted((known | set(listing.pages) | found) - containers, key=lambda v: (len(v), v))

    def skip_reason(self, page_id: str, listing: vs.SpaceListing) -> str | None:
        skipped = {str(s.get("id")): s for s in self.plan.get("skipped") or [] if isinstance(s, dict)}
        cursor: str | None = page_id
        seen: set[str] = set()
        while cursor is not None and cursor not in seen:
            if cursor in skipped:
                reason = str(skipped[cursor].get("reason") or "")
                text = SKIP_REASONS.get(reason, reason or "left out by the plan")
                return text if cursor == page_id else f"{text} (an ancestor was left out)"
            seen.add(cursor)
            node = self.nodes.get(cursor)
            if node is not None:
                cursor = node[3]
            else:
                found = listing.pages.get(cursor)
                cursor = found.parent_id if found else None
        if page_id in set(self.plan.get("empty_roots") or []):
            return SKIP_REASONS["empty_root"]
        return None

    def check_page(self, page_id: str, listing: vs.SpaceListing) -> dict[str, Any]:
        coverage = vs.Coverage()
        items: list[dict[str, Any]] = []
        found = listing.pages.get(page_id)
        node = self.nodes.get(page_id)
        revisions = self.dest.by_source.get(page_id, [])
        changed = (found is None and (node is not None or bool(revisions))) or (
            found is not None
            and (
                (node is None and self.after(found.created_at))
                or (node is not None and found.version > int(node[9] or 1))
                or self.after(found.version_at)
            )
        )
        reason = self.skip_reason(page_id, listing)
        live = [r for r in revisions if r["artifact_status"] != "trashed" and not r["page_trashed"]]
        title = found.title if found else (str(node[2]) if node else None)
        if reason is not None:
            status, detail = "excluded", reason
        elif not revisions:
            status, detail = "missing", self.dest.left_out.get(page_id) or "Not in the imported artifacts."
        elif not live:
            status, detail = "missing", "Only in the trash."
        elif found is None:
            status, detail = "unverified", "No longer visible in Confluence."
        else:
            status, detail = "ok", None
        items.append(
            item("pages", f"page:{page_id}", status, detail, page=page_id, title=title, changed_since_import=changed)
        )
        if status != "ok":
            return {"items": items, "coverage": coverage.reasons}
        versions = vs.read_versions(self.client, page_id, coverage)
        by_number: dict[int, dict[str, Any]] = {}
        for revision in live:
            by_number.setdefault(int(revision["source_number"]), revision)
        self.check_versions(page_id, versions, by_number, items)
        loaded: dict[int, tuple[dict[str, Any], content.Features | None]] = {}
        for version in versions:
            self.job.guard()
            row = by_number.get(version.number)
            if row is not None:
                loaded[version.number] = (row, self.load_revision(page_id, version.number, row, items))
        attachments, shas = self.check_files(page_id, versions, loaded, coverage, items)
        for version in versions:
            self.job.guard()
            entry = loaded.get(version.number)
            if entry is not None and entry[1] is not None:
                self.check_content(page_id, version, entry[0], entry[1], attachments, shas, items)
        self.check_comments(
            page_id,
            {str(r["page_id"]) for r in live},
            str(live[0]["artifact_id"]),
            attachments,
            shas,
            coverage,
            items,
        )
        return {"items": items, "coverage": coverage.reasons}

    def check_versions(
        self,
        page_id: str,
        versions: list[vs.SourceVersion],
        by_number: dict[int, dict[str, Any]],
        items: list[dict[str, Any]],
    ) -> None:
        source = {v.number: v for v in versions}
        for number in sorted(set(source) | set(by_number)):
            key = f"version:{page_id}:v{number}"
            found = source.get(number)
            stored = by_number.get(number)
            changed = found is not None and self.after(found.created_at)
            if stored is None:
                items.append(
                    item(
                        "versions",
                        key,
                        "missing",
                        "Not in the imported page.",
                        page=page_id,
                        version=number,
                        changed_since_import=changed,
                    )
                )
                continue
            if found is None:
                items.append(
                    item(
                        "versions",
                        key,
                        "unverified",
                        "Confluence does not list this version.",
                        page=page_id,
                        version=number,
                    )
                )
                continue
            fields = []
            if stored["title"] != found.title:
                fields.append("title")
            if found.created_at is None or stored["imported_created_at"] != found.created_at:
                fields.append("created_at")
            if stored["imported_author_name"] != self.job.users.name(found.author_id):
                fields.append("author")
            if (stored["note"] or None) != found.message:
                fields.append("version message")
            items.append(
                item(
                    "versions",
                    key,
                    "different" if fields else "ok",
                    f"Differs in: {', '.join(fields)}." if fields else None,
                    page=page_id,
                    version=number,
                    changed_since_import=changed,
                )
            )

    def load_revision(
        self, page_id: str, number: int, revision: dict[str, Any], items: list[dict[str, Any]]
    ) -> content.Features | None:
        key = f"content:{page_id}:v{number}"
        stored = self.store.get_bytes(str(revision["html_key"]))
        problem: tuple[str, str] | None = None
        if stored is None:
            problem = ("missing", "The stored page body is missing.")
        elif revision["html_sha256"] and hashlib.sha256(stored).hexdigest() != revision["html_sha256"]:
            problem = ("different", "The stored page body does not match its recorded hash.")
        elif not revision["source_key"] or self.store.get_bytes(str(revision["source_key"])) is None:
            problem = ("missing", "The stored page source is missing.")
        if problem is not None or stored is None:
            status, detail = problem or ("missing", "The stored page body is missing.")
            items.append(item("content", key, status, detail, page=page_id, version=number))
            return None
        destination = content.destination_features(stored.decode("utf-8", "replace"), self.site)
        self.link_items(f"{page_id}:v{number}", page_id, destination.hrefs, items)
        return destination

    def check_content(
        self,
        page_id: str,
        version: vs.SourceVersion,
        revision: dict[str, Any],
        destination: content.Features,
        attachments: list[vs.SourceAttachment],
        shas: dict[tuple[str, int], str | None],
        items: list[dict[str, Any]],
    ) -> None:
        number = version.number
        key = f"content:{page_id}:v{number}"
        exported = vs.read_export_view(self.client, page_id, number)
        if exported is None:
            items.append(
                item(
                    "content",
                    key,
                    "unverified",
                    "Confluence did not return this version's body.",
                    page=page_id,
                    version=number,
                )
            )
            return
        source = content.source_features(exported, self.site, frozenset(destination.macros), page_id)
        findings = content.compare(source, destination)
        unknown = False
        for check, source_refs, destination_refs in (
            ("images", source.image_refs, destination.image_refs),
            ("file_links", source.attachment_refs, destination.attachment_refs),
        ):
            found, unsure = self.ref_findings(check, source_refs, destination_refs, version, attachments, shas)
            findings.extend(found)
            unknown = unknown or unsure
        stored_problems = self.ref_assets(str(revision["artifact_id"]), destination)
        if stored_problems:
            findings.append({"check": "stored_files", "problems": stored_problems})
        status = (
            "missing"
            if any(p.startswith("missing") for p in stored_problems)
            else "different"
            if findings
            else "unverified"
            if unknown
            else "ok"
        )
        detail = (
            f"Differs in: {', '.join(f['check'] for f in findings)}."
            if findings
            else "A file it shows could not be downloaded from Confluence."
            if unknown
            else None
        )
        items.append(item("content", key, status, detail, page=page_id, version=number, findings=findings or None))
        for position, name in enumerate(source.icon_names):
            items.append(
                item(
                    "content",
                    f"icon:{page_id}:v{number}:{position}:{name}",
                    "different",
                    "Icon without text replaced by its file name",
                    page=page_id,
                    version=number,
                    icon=name,
                )
            )
        for name in sorted(set(source.macros) | set(destination.macros)):
            items.append(
                item(
                    "content",
                    f"macro:{page_id}:v{number}:{name}",
                    "different",
                    "macro not preserved",
                    page=page_id,
                    version=number,
                    macro=name,
                    source_count=source.macros[name],
                    note_count=destination.macros[name],
                )
            )

    def ref_findings(
        self,
        check: str,
        source_refs: list[tuple[Any, ...]],
        destination_refs: list[tuple[Any, ...]],
        version: vs.SourceVersion,
        attachments: list[vs.SourceAttachment],
        shas: dict[tuple[str, int], str | None],
    ) -> tuple[list[dict[str, Any]], bool]:
        targets = [str(ref[1]) for ref in destination_refs if ref[0] == "asset"]
        if len(source_refs) != len(targets):
            return [{"check": check, "source": len(source_refs), "destination": len(targets)}], False
        wrong: list[dict[str, Any]] = []
        unknown = False
        for position, (ref, target) in enumerate(zip(source_refs, targets, strict=True)):
            expected = self.expected_sha(ref, version.created_at, attachments, shas)
            if expected == "unknown":
                unknown = True
            elif expected is None or expected != target:
                wrong.append({"position": position, "reference": [str(v) for v in ref], "destination": target})
        if wrong:
            return [{"check": check, "wrong": wrong[:10]}], unknown
        return [], unknown

    def expected_sha(
        self,
        ref: tuple[Any, ...],
        when: datetime | None,
        attachments: list[vs.SourceAttachment],
        shas: dict[tuple[str, int], str | None],
    ) -> str | None:
        if ref[0] != "file":
            return None
        _, attachment_id, filename, number = ref
        chosen: vs.SourceAttachment | None = None
        if attachment_id:
            wanted = str(attachment_id).removeprefix("att")
            chosen = next((a for a in attachments if a.id.removeprefix("att") == wanted), None)
        elif filename:
            named = [a for a in attachments if filename in {a.title, *(v.title for v in a.versions)}]
            chosen = named[0] if len(named) == 1 else None
        if chosen is None or not chosen.versions:
            return None
        if number is not None:
            picked = next((v for v in chosen.versions if v.number == number), None)
        else:
            ordered = sorted(chosen.versions, key=lambda v: (v.created_at or self.started, v.number))
            picked = ordered[0]
            for candidate in ordered:
                if candidate.created_at is not None and when is not None:
                    if candidate.created_at <= when:
                        picked = candidate
        if picked is None:
            return None
        key = (chosen.id, picked.number)
        if key not in shas or shas[key] is None:
            return "unknown"
        return shas[key]

    def ref_assets(self, artifact_id: str, destination: content.Features) -> list[str]:
        problems: list[str] = []
        for ref in [*destination.image_refs, *destination.attachment_refs]:
            if ref[0] != "asset":
                continue
            sha = str(ref[1])
            row = self.dest.assets.get((artifact_id, sha))
            if row is None:
                problems.append(f"missing: no stored file {sha[:12]}")
                continue
            status, detail = self.check_asset(artifact_id, sha, int(row["size"]))
            if status != "ok":
                problems.append(f"{status}: {detail} ({sha[:12]})")
        return problems

    def link_items(self, where: str, page_id: str, hrefs: list[str], items: list[dict[str, Any]]) -> None:
        site = self.site
        for href in hrefs:
            if href.startswith(content.ASSET_PREFIX):
                continue
            category = "links"
            extra: dict[str, Any] = {}
            if href.startswith(content.PAGE_LINK_PREFIX):
                category, status, detail = self.resolve(href)
            elif content.is_site_link(href, site):
                status, detail = "different", "Link to Confluence"
                container = self.container_link(href)
                if container is not None:
                    status, detail, extra = container
            else:
                continue
            items.append(
                item(category, f"link:{where}:{href[:300]}", status, detail, page=page_id, href=href[:300], **extra)
            )

    def resolve(self, href: str) -> tuple[str, str, str | None]:
        if href in self.resolved:
            return self.resolved[href]
        rest = href[len(content.PAGE_LINK_PREFIX) :].split("#", 1)[0].split("?", 1)[0]
        cloud, _, source_id = rest.partition("/")
        cloud = unquote(cloud)
        found = None
        if cloud and source_id.isdigit():
            found = self.repo.imported_page(cloud, source_id)
        outcome: tuple[str, str, str | None]
        if (
            found
            and found["artifact_status"] != "trashed"
            and (found["is_home"] or (found["page_exists"] and found["page_trashed_at"] is None))
        ):
            outcome = ("links", "ok", None)
        elif found is not None or cloud != self.cloud_id or not source_id.isdigit():
            outcome = ("links", "missing", "missing target")
        else:
            outcome = self.remote_target(source_id)
        self.resolved[href] = outcome
        return outcome

    def remote_target(self, source_id: str) -> tuple[str, str, str | None]:
        if source_id not in self.remote_pages:
            self.remote_pages[source_id] = vs.single(self.client, f"/api/v2/pages/{source_id}")
        page = self.remote_pages[source_id]
        gone = ("trashed", "deleted", "purged", "draft")
        blog = False
        if page is None or page.get("status") in gone:
            if source_id not in self.remote_blogs:
                self.remote_blogs[source_id] = vs.single(self.client, f"/api/v2/blogposts/{source_id}")
            page = self.remote_blogs[source_id]
            blog = True
        if page is None or page.get("status") in gone:
            return ("links", "missing", "Target page does not exist in Confluence")
        if page.get("status") == "historical":
            return ("links", "missing", "Links to an old version of a page instead of the page")
        space_id = str(page.get("spaceId") or "")
        if blog and space_id == str(self.job.run["space_id"]):
            return ("links", "excluded", "A blog post of this Space; blog posts are not imported")
        if not space_id or space_id == str(self.job.run["space_id"]):
            return ("links", "missing", "missing target")
        if space_id not in self.space_keys:
            space = vs.single(self.client, f"/api/v2/spaces/{space_id}")
            self.space_keys[space_id] = str((space or {}).get("key") or space_id)
        return ("space_links", "excluded", f"In Space {self.space_keys[space_id]}, not imported yet")

    def check_comments(
        self,
        page_id: str,
        page_ids: set[str],
        artifact_id: str,
        attachments: list[vs.SourceAttachment],
        shas: dict[tuple[str, int], str | None],
        coverage: vs.Coverage,
        items: list[dict[str, Any]],
    ) -> None:
        comments = vs.read_comments(self.client, page_id, coverage, self.job.guard)
        seen: set[str] = set()
        for comment in comments:
            seen.add(comment.id)
            problems: list[tuple[str, str]] = []
            stored = self.dest.threads.get(comment.id) if comment.depth == 0 else self.dest.replies.get(comment.id)
            if stored is None:
                problems.append(("missing", "Not in the imported comments."))
            else:
                self.comment_problems(comment, stored, page_id, page_ids, artifact_id, attachments, shas, problems)
                self.link_items(
                    f"comment:{comment.id}", page_id, content.markdown_links(str(stored["body"] or "")), items
                )
            status = next((s for s in ("missing", "different", "unverified") if any(p[0] == s for p in problems)), "ok")
            items.append(
                item(
                    "comments",
                    f"comment:{comment.id}",
                    status,
                    "; ".join(p[1] for p in problems) or None,
                    page=page_id,
                    kind=comment.kind,
                    reply=comment.depth > 0,
                    changed_since_import=self.after(comment.edited_at),
                )
            )
        for comment_id, _stored in self.dest.comments_on(page_ids):
            if comment_id not in seen:
                items.append(
                    item(
                        "comments",
                        f"comment:{comment_id}",
                        "unverified",
                        "No longer visible in Confluence.",
                        page=page_id,
                        changed_since_import=True,
                    )
                )

    def comment_problems(
        self,
        comment: vs.SourceComment,
        stored: dict[str, Any],
        page_id: str,
        page_ids: set[str],
        artifact_id: str,
        attachments: list[vs.SourceAttachment],
        shas: dict[tuple[str, int], str | None],
        problems: list[tuple[str, str]],
    ) -> None:
        body = str(stored["body"] or "")
        if comment.depth == 0:
            if str(stored["page_id"]) not in page_ids:
                problems.append(("different", "On another page."))
            selection = (comment.selection or "").strip() if comment.kind == "inline" else ""
            if selection:
                selector = stored["selector"] if isinstance(stored["selector"], dict) else None
                if selector is not None and selector.get("exact") is not None:
                    if selector["exact"] != selection:
                        problems.append(("different", "The selected text differs."))
                else:
                    quote, rest = content.split_quote(body)
                    if quote is None or content.normalize(quote) != content.normalize(selection):
                        problems.append(("different", "The selected text is lost."))
                    else:
                        body = rest
            if (comment.resolution == "resolved") != (stored["status"] != "open"):
                problems.append(("different", "The resolution differs."))
        else:
            root = self.dest.threads.get(comment.root_id)
            if root is None or stored["thread_id"] != root["id"]:
                problems.append(("different", "In another thread."))
            if comment.depth > 1:
                problems.append(("different", "reply depth not preserved"))
        source_words, unresolved = content.storage_words(comment.body, self.site, self.mention_names(comment))
        if not content.same_comment_body(source_words, body):
            problems.append(("different", "The body differs."))
        if content.storage_code(comment.body, self.site) != content.markdown_code(body):
            problems.append(("different", "The code differs."))
        if unresolved:
            problems.append(("unverified", "A mention could not be resolved to a name."))
        unknown: list[bool] = []

        def file_target(ref: tuple[Any, ...]) -> str:
            expected = self.expected_sha(ref, comment.created_at, attachments, shas)
            if expected == "unknown":
                unknown.append(True)
                return "(a file that could not be downloaded)"
            if expected is None:
                return "(a file link that matches no file of this page): " + " ".join(str(v) for v in ref[1:])
            return content.ASSET_PREFIX + expected

        if content.storage_link_targets(comment.body, self.site, page_id, file_target) != (
            content.comment_link_targets(body)
        ):
            problems.append(
                ("unverified", "A file it links could not be downloaded.")
                if unknown
                else ("different", "The links differ.")
            )
        for target in content.comment_link_targets(body):
            if target.startswith(content.ASSET_PREFIX):
                sha = target[len(content.ASSET_PREFIX) :]
                row = self.dest.assets.get((artifact_id, sha))
                status, detail = (
                    self.check_asset(artifact_id, sha, int(row["size"]))
                    if row is not None
                    else ("missing", "The stored file record is missing.")
                )
                if status != "ok":
                    problems.append((status, f"A linked file: {detail}"))
        if not comment.creation_known:
            problems.append(("unverified", "Confluence did not return who wrote it and when."))
        else:
            if stored["imported_created_at"] != comment.created_at:
                problems.append(("different", "The creation date differs."))
            if stored["imported_author_name"] != self.job.users.name(comment.author_id):
                problems.append(("different", "The author differs."))

    def mention_names(self, comment: vs.SourceComment) -> Callable[[str | None], str | None]:
        users = self.job.users
        accounts = content.storage_accounts(comment.body)
        shown = (
            import_source.mention_names(self.client, comment.kind, comment.id, comment.body, comment.version)
            if any(users.known(account) is None for account in accounts)
            else {}
        )
        return lambda account: users.known(account) or shown.get(account or "")

    def cap(self) -> int:
        from src.artifacts.transfer import TransferLimits

        return int(TransferLimits.from_config().max_asset_bytes)

    def listing_slot(self, versions: list[vs.SourceVersion], following: datetime | None) -> int | None:
        if not versions:
            return None
        times = sorted(((v.created_at or self.started, v.number) for v in versions))
        eligible = [number for moment, number in times if following is None or moment < following]
        return eligible[-1] if eligible else times[0][1]

    def check_files(
        self,
        page_id: str,
        versions: list[vs.SourceVersion],
        loaded: dict[int, tuple[dict[str, Any], content.Features | None]],
        coverage: vs.Coverage,
        items: list[dict[str, Any]],
    ) -> tuple[list[vs.SourceAttachment], dict[tuple[str, int], str | None]]:
        attachments = vs.read_attachments(self.client, page_id, coverage)
        cap = self.cap()
        shas: dict[tuple[str, int], str | None] = {}
        known: set[tuple[str, int]] = set()
        for attachment in attachments:
            for comment_id in vs.count_attachment_comments(self.client, attachment.id, coverage):
                items.append(
                    item(
                        "attachment_comments",
                        f"attachment_comment:{comment_id}",
                        "excluded",
                        "Comments on files are not imported.",
                        page=page_id,
                        file=attachment.title,
                    )
                )
            latest = attachment.versions[-1].number if attachment.versions else None
            for index, version in enumerate(attachment.versions):
                self.job.guard()
                name = content.normalize(version.title)
                known.add((name, version.number))
                following = attachment.versions[index + 1].created_at if index + 1 < len(attachment.versions) else None
                slot = self.listing_slot(versions, following)
                extra: dict[str, Any] = {
                    "page": page_id,
                    "title": version.title,
                    "version": version.number,
                    "page_version": slot,
                    "changed_since_import": self.after(version.created_at),
                }
                key = f"file:{attachment.id}:v{version.number}"
                shas[(attachment.id, version.number)] = None
                if attachment.size is not None and attachment.size > cap and version.number == latest:
                    items.append(item("files", key, "excluded", "Over the file size limit of the import.", **extra))
                    continue
                got = vs.hash_attachment(self.client, page_id, attachment, version.number, max_bytes=cap)
                shas[(attachment.id, version.number)] = got.sha256
                detail: str | None
                if got.problem == "over_cap":
                    status, detail = "excluded", "Over the file size limit of the import."
                elif got.problem == "empty":
                    status, detail = "excluded", "An empty file is not imported."
                elif got.problem is not None or got.sha256 is None:
                    status, detail = "unverified", "Could not be downloaded from Confluence."
                else:
                    status, detail = self.match_file(name, version.number, got, slot, loaded)
                items.append(item("files", key, status, detail, **extra))
        for number, (_, features) in sorted(loaded.items()):
            for name, entry_number, _sha, _note in features.attachment_entries if features else []:
                if entry_number is None:
                    items.append(
                        item(
                            "files",
                            f"file:{page_id}:v{number}:{name[:200]}",
                            "unverified",
                            "An imported file entry could not be read.",
                            page=page_id,
                            title=name,
                            page_version=number,
                        )
                    )
                elif (name, entry_number) not in known:
                    known.add((name, entry_number))
                    items.append(
                        item(
                            "files",
                            f"file:{page_id}:{name[:200]}:v{entry_number}",
                            "unverified",
                            "Listed on the imported page but not in Confluence.",
                            page=page_id,
                            title=name,
                            version=entry_number,
                            changed_since_import=True,
                        )
                    )
        return attachments, shas

    def match_file(
        self,
        name: str,
        number: int,
        got: vs.Download,
        slot: int | None,
        loaded: dict[int, tuple[dict[str, Any], content.Features | None]],
    ) -> tuple[str, str | None]:
        if slot is None or slot not in loaded:
            return "missing", "The page version that lists this file is not imported."
        row, features = loaded[slot]
        if features is None:
            return "unverified", "The page version that lists this file could not be read."
        same = [e for e in features.attachment_entries if e[0] == name and e[1] == number]
        if any(e[2] == got.sha256 for e in same):
            return self.check_asset(str(row["artifact_id"]), str(got.sha256), got.size)
        if any(e[2] is None for e in same):
            note = next((e[3] for e in same if e[2] is None and e[3]), None)
            return "missing", f"Not imported: {note or 'no reason given'}."
        if same:
            return "different", "The imported file under this name and version has other content."
        elsewhere = sorted(
            other
            for other, (_, feats) in loaded.items()
            if feats is not None
            and other != slot
            and any(e[0] == name and e[1] == number and e[2] == got.sha256 for e in feats.attachment_entries)
        )
        if elsewhere:
            return "different", f"Listed on page version {elsewhere[0]} instead of version {slot}."
        return "missing", f"Not listed on imported page version {slot}."

    def check_asset(self, artifact_id: str, sha: str, size: int) -> tuple[str, str | None]:
        cached = self.assets_checked.get((artifact_id, sha))
        if cached is not None:
            return cached
        row = self.dest.assets.get((artifact_id, sha))
        if row is None:
            outcome: tuple[str, str | None] = ("missing", "The stored file record is missing.")
        elif row["state"] != "ready":
            outcome = ("missing", "The stored file is not ready.")
        else:
            digest_of = hashlib.sha256()
            stored = 0
            try:
                for block in self.store.iter_bytes(str(row["object_key"])):
                    self.job.guard()
                    digest_of.update(block)
                    stored += len(block)
            except KeyError:
                outcome = ("missing", "The stored file bytes are missing.")
            else:
                if digest_of.hexdigest() != sha:
                    outcome = ("different", "The stored file bytes do not match.")
                elif stored != int(row["size"]) or stored != size:
                    outcome = ("different", "The stored file size does not match.")
                else:
                    outcome = ("ok", None)
        self.assets_checked[(artifact_id, sha)] = outcome
        return outcome

    def importer_counters(self) -> dict[str, Any]:
        counters = dict.fromkeys(IMPORTER_COUNTERS, 0)
        partial: set[str] = set()
        for row in self.baseline.get("artifacts") or []:
            report = _dict(row.get("report"))
            inner = _dict(report.get("counters"))
            for name in ("comments_clipped", "comment_dates_fallback", "comments_truncated"):
                counters[name] += int(inner.get(name) or 0)
            counters["revisions_missing"] += int(report.get("revisions_missing") or 0)
            counters["attachments_skipped"] += len(report.get("attachments_skipped") or [])
            counters["attachments_dropped"] += int(report.get("attachments_dropped") or 0)
            counters["pages_left_out"] += int(report.get("excluded_total") or 0)
            if row.get("state") != "done":
                counters["artifacts_not_done"] += 1
            partial.update(str(r) for r in report.get("partial") or [])
        counters["plan_skipped"] = int(self.plan.get("skipped_total") or 0)
        counters["plan_incomplete"] = len(self.plan.get("incomplete") or {})
        return {**counters, "partial_reasons": sorted(partial)}

    def summary(self, aggregate: Aggregate) -> dict[str, Any]:
        complete = self.coverage.complete()
        verdict = "ready" if all(complete.values()) and aggregate.blocking == 0 else "not_ready"
        return {
            "verdict": verdict,
            "coverage": COVERAGE,
            "complete": complete,
            "incomplete_reasons": {k: v for k, v in self.coverage.reasons.items() if v},
            "totals": aggregate.totals,
            "blocking": aggregate.blocking,
            "changed_since_import": aggregate.changed,
            "differences": aggregate.differences,
            "truncated": aggregate.truncated,
            "notes": list(NOTES),
            "baseline": {
                "import_run_id": self.baseline.get("import_run_id"),
                "import_state": self.baseline.get("import_state"),
                "import_started_at": self.baseline.get("import_started_at"),
                "plan_digest": self.baseline.get("plan_digest"),
                "artifacts": len(self.baseline.get("artifact_ids") or []),
            },
            "importer_counters": self.importer_counters(),
            "allowed_transformations": [t["name"] for t in content.ALLOWED_TRANSFORMATIONS],
            "checked_at": datetime.now(UTC).isoformat(),
        }

    def finish_result(self, listing: vs.SpaceListing, final: vs.SpaceListing, union: list[str]) -> dict[str, Any]:
        self.coverage.merge(final.coverage.reasons)
        aggregate = Aggregate()
        out = EvidenceFile()
        try:
            out.line(
                {
                    "type": "header",
                    "format": EVIDENCE_FORMAT,
                    "import_id": self.job.import_id,
                    "run_id": self.job.run_id,
                    "space_id": self.job.run["space_id"],
                    "coverage": COVERAGE,
                    "allowed_transformations": list(content.ALLOWED_TRANSFORMATIONS),
                }
            )

            def emit(entry: dict[str, Any]) -> None:
                aggregate.add(entry)
                out.line({"type": "item", **entry})

            space = self.space_items(listing)
            for page_id in union:
                self.job.guard()
                stored = _dict(self.read_json(f"pages/{page_id}.json"))
                self.coverage.merge(stored.get("coverage") or {})
                for entry in stored.get("items") or []:
                    emit(entry)
            for entry in self.recheck_sheets(space):
                emit(entry)
            result = self.summary(aggregate)
            out.line({"type": "summary", **{k: v for k, v in result.items() if k != "differences"}})
            out.close()
            sha = out.sha.hexdigest()
            key = evidence_key(self.job.import_id, self.job.run_id, sha)
            if self.store.last_modified(key) is None:
                self.store.put_file(out.path, key, out.md5.hexdigest())
        finally:
            out.discard()
        result["evidence"] = {"sha256": sha, "bytes": out.size, "items": aggregate.count}
        return result

    def listing(self) -> vs.SpaceListing:
        stored = self.read_json("listing.json")
        if isinstance(stored, dict) and stored.get("format") == LISTING_FORMAT:
            return self.load_listing(stored)
        self.job.save(phase="verifying", detail="Reading the Space in Confluence", total=0, completed=0)
        space_key = str((self.plan.get("space") or {}).get("key") or "")
        found = vs.read_space_listing(self.client, self.job.run["space_id"], space_key, self.job.guard)
        self.write_json(
            "listing.json",
            {
                "format": LISTING_FORMAT,
                "pages": [asdict(p) for p in found.pages.values()],
                "containers": [asdict(c) for c in found.containers.values()],
                "blog_posts": found.blog_posts,
                "coverage": found.coverage.reasons,
            },
        )
        return found

    def load_listing(self, stored: dict[str, Any]) -> vs.SpaceListing:
        out = vs.SpaceListing()
        for row in stored.get("pages") or []:
            page = vs.SourcePage(
                id=row["id"],
                title=row["title"],
                status=row["status"],
                version=int(row["version"]),
                version_at=parse_ts(row.get("version_at")),
                created_at=parse_ts(row.get("created_at")),
                parent_id=row.get("parent_id"),
                parent_type=row.get("parent_type"),
            )
            out.pages[page.id] = page
        for row in stored.get("containers") or []:
            out.containers[row["id"]] = vs.SourceContainer(row["id"], row["kind"], row["title"])
        out.blog_posts = list(stored.get("blog_posts") or [])
        out.coverage.merge(stored.get("coverage") or {})
        return out

    def space_items(self, listing: vs.SpaceListing) -> list[dict[str, Any]]:
        out = [
            item("blog_posts", f"blog:{blog['id']}", "excluded", "Blog posts are not imported.", title=blog["title"])
            for blog in listing.blog_posts
        ]
        known = {node_id: str(node[1]) for node_id, node in self.nodes.items() if len(node) > 1 and node[1] != "page"}
        for container_id in sorted(set(known) | set(listing.containers)):
            found = listing.containers.get(container_id)
            kind = found.kind if found else known[container_id]
            changed = found is None or container_id not in known
            links: list[dict[str, Any]] = []
            if kind == "folder":
                status, detail = (
                    ("unverified", "This folder is no longer visible in Confluence.")
                    if found is None
                    else ("ok", "A folder holds no content of its own; its pages are checked one by one.")
                )
            elif kind == "database":
                status, detail, links = self.check_sheet(container_id, found is not None)
            else:
                status, detail = "excluded", f"This {kind} is not copied; only a note pointing to Confluence is."
            out.append(
                item(
                    "containers",
                    f"container:{container_id}",
                    status,
                    detail,
                    kind=kind,
                    title=found.title if found else None,
                    changed_since_import=changed,
                )
            )
            out.extend(links)
        return out

    def defer_if_late(self, remaining: bool) -> None:
        if remaining and self.job.monotonic() >= self.job.deadline:
            raise _Defer(datetime.now(UTC) + timedelta(seconds=RESUME_DELAY_SECONDS))
