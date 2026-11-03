from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from src.artifacts.errors import ArtifactError

log = logging.getLogger(__name__)

BACKFILL_BATCH = 50
BACKFILL_BUDGET_S = 120.0
HOME = "home"


@dataclass(frozen=True)
class RevisionLinks:
    targets: tuple[str, ...]
    truncated: bool


def max_links() -> int:
    from app.instance_config import artifacts_limits

    return max(1, int(artifacts_limits()["max_links_per_revision"]))


def prepare(source: bytes | str | None) -> RevisionLinks:
    if not source:
        return RevisionLinks((), False)
    from src.artifacts.page_links import extract_bounded

    text = source if isinstance(source, str) else source.decode("utf-8", errors="replace")
    cap = max_links()
    found, partial = extract_bounded(text, limit=cap + 1)
    return RevisionLinks(tuple(found[:cap]), partial or len(found) > cap)


def record(conn: Any, artifact_id: str, page_id: str, revision: int, links: RevisionLinks) -> None:
    from src.repositories import artifact_revision_links_repo
    from src.repository_errors import RequiresPostgresBackend

    try:
        repo = artifact_revision_links_repo()
    except RequiresPostgresBackend:
        return
    repo.record(conn, artifact_id, page_id, revision, list(links.targets), truncated=links.truncated)


def enqueue_backfill(*, continuation: bool = False) -> None:
    try:
        from src.artifacts.ids import prefixed
        from src.repositories import jobs_repo

        key = prefixed("artifacts-links-backfill") if continuation else "artifacts-links-backfill"
        jobs_repo().enqueue("artifacts-index", {"links_backfill": True}, idempotency_key=key)
    except Exception:
        log.exception("artifacts: could not enqueue the page link backfill")


def run_backfill(svc: Any) -> dict:
    from src.repositories import artifact_revision_links_repo

    repo = artifact_revision_links_repo()
    skip: set[tuple[str, int]] = set()
    done = errors = 0
    started = time.monotonic()
    exhausted = False
    while time.monotonic() - started < BACKFILL_BUDGET_S:
        batch = repo.unscanned(BACKFILL_BATCH, skip=skip)
        if not batch:
            exhausted = True
            break
        for row in batch:
            if time.monotonic() - started >= BACKFILL_BUDGET_S:
                break
            key = (str(row["page_id"]), int(row["revision"]))
            try:
                raw = svc.store.get_bytes(row["source_key"]) if row["source_key"] else b""
                unreadable = raw is None
                links = RevisionLinks((), False) if raw is None else prepare(raw)
                with repo.engine.begin() as conn:
                    recorded = repo.record(
                        conn,
                        str(row["artifact_id"]),
                        key[0],
                        key[1],
                        list(links.targets),
                        truncated=links.truncated,
                        unreadable=unreadable,
                    )
                if recorded:
                    done += 1
                else:
                    skip.add(key)
            except Exception:
                skip.add(key)
                errors += 1
                log.exception("artifacts: page link backfill failed for %s@%s", key[0], key[1])
    more = not exhausted and bool(repo.unscanned(1, skip=skip))
    if done and more:
        enqueue_backfill(continuation=True)
    if errors:
        raise RuntimeError(f"page link backfill could not scan {errors} revisions; the job will retry")
    return {"status": "links-backfill", "scanned": done, "continued": bool(done and more)}


def _url(base: str | None, kind: str, page_id: str) -> str | None:
    if not base:
        return None
    return base if kind == "home" else f"{base}/pages/{page_id}"


def page_links(pages: Any, *, actor: Any, artifact_id: str, page_id: str) -> dict:
    from src.artifacts.pages import resolve_page
    from src.artifacts.spaces import reader_enabled
    from src.repositories import artifact_revision_links_repo

    page = pages.get(actor=actor, artifact_id=artifact_id, page_id=page_id)
    parent = pages._parent(actor, artifact_id)
    try:
        pages._require_edit(actor, parent)
        manager = True
    except ArtifactError:
        manager = False
    ref = resolve_page(artifact_id, page_id, repo=pages.repo)
    canonical = ref.canonical_id
    repo = artifact_revision_links_repo()
    base = pages.artifacts.reader_urls(parent).get("url") if reader_enabled() else None
    revision = page["head_version"]

    scanned, truncated, targets = (False, False, [])
    if revision is not None:
        scanned, truncated, targets = repo.outgoing(artifact_id, canonical, int(revision))
    found = repo.resolve(artifact_id, list(dict.fromkeys(targets)))
    outgoing = []
    for target in targets:
        row = found.get(target)
        if row is None:
            outgoing.append({"target": target, "state": "unresolved"})
            continue
        is_home = row["kind"] == "home"
        trashed = not is_home and row["trashed_at"] is not None
        if (not is_home and row["head_version"] is None) or (trashed and not manager):
            outgoing.append({"target": target, "state": "unresolved"})
            continue
        outgoing.append(
            {
                "target": target,
                "state": "trashed" if trashed else "live",
                "page_id": HOME if is_home else row["id"],
                "canonical_id": row["id"],
                "kind": row["kind"],
                "title": parent["title"] if is_home else row["title"],
                "reader_url": None if trashed else _url(base, row["kind"], row["id"]),
            }
        )

    refs = {canonical, *repo.aliases_of(artifact_id, canonical)}
    if ref.is_home:
        refs.add(HOME)
    backlinks = [
        {
            "page_id": HOME if row["kind"] == "home" else row["page_id"],
            "canonical_id": row["page_id"],
            "kind": row["kind"],
            "title": row["artifact_title"] if row["kind"] == "home" else row["title"],
            "revision": int(row["revision"]),
            "reader_url": _url(base, row["kind"], row["page_id"]),
        }
        for row in repo.backlinks(artifact_id, sorted(refs), exclude_page_id=canonical)
    ]
    unscanned, cut = repo.displayed_gaps(artifact_id)
    if unscanned:
        enqueue_backfill()
    return {
        "artifact_id": artifact_id,
        "page_id": HOME if ref.is_home else canonical,
        "canonical_id": canonical,
        "kind": "home" if ref.is_home else "page",
        "revision": revision,
        "complete": unscanned == 0 and cut == 0,
        "truncated": truncated,
        "outgoing": outgoing,
        "backlinks": backlinks,
    }


def backlink_counts(artifact_id: str) -> tuple[dict[str, int], bool]:
    from src.repositories import artifact_revision_links_repo

    repo = artifact_revision_links_repo()
    unscanned, cut = repo.displayed_gaps(artifact_id)
    if unscanned:
        enqueue_backfill()
    return repo.backlink_counts(artifact_id), unscanned == 0 and cut == 0
