from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from src.artifacts.sections import NO_SOURCE, OK, PARSER_VERSION, TOO_MANY

NO_MARKDOWN = "no_markdown"
TOO_MANY_SECTIONS = "too_many_sections"
NOT_A_SECTION = "not_a_section"
NO_SOURCE_ACCESS = "no_source_access"
STALE = "stale"
UNAVAILABLE = "unavailable"
REASONS = (NO_MARKDOWN, TOO_MANY_SECTIONS, NOT_A_SECTION, NO_SOURCE_ACCESS, STALE, UNAVAILABLE)
SECTION_ORIGIN = "section"
FALLBACK_ORIGIN = "fallback"
TARGETED_REINDEX_LIMIT = 5
log = logging.getLogger(__name__)
METADATA_ORIGINS = frozenset({"decisions", "page_description"})


@dataclass(frozen=True)
class Hit:
    artifact_id: str
    window: dict[str, Any]
    best: dict[str, Any]
    revision: int = 0
    hydrated_head: int | None = None


@dataclass
class Projection:
    dropped: set[str] = field(default_factory=set)
    partial: bool = False


def _blank(best: dict[str, Any], reason: str) -> None:
    best.update(section_id=None, revision=None, section_sha256=None, address_unavailable=reason)


def unverified(hits: list[Hit]) -> set[str]:
    dropped = set()
    for hit in hits:
        if hit.window.get("page_id") or hit.hydrated_head is None or hit.revision != int(hit.hydrated_head):
            dropped.add(hit.artifact_id)
        else:
            _blank(hit.best, UNAVAILABLE)
    return dropped


def _queue(stale: list[str]) -> bool:
    from src.artifacts.links import enqueue_index

    targets = list(dict.fromkeys(stale))
    try:
        for artifact_id in targets[:TARGETED_REINDEX_LIMIT]:
            enqueue_index(artifact_id, strict=True)
        if len(targets) > TARGETED_REINDEX_LIMIT:
            enqueue_index(strict=True)
    except Exception:
        log.info("artifacts: reindex requests from search stopped: enqueueing failed")
        return False
    return True


def _map_reason(stored: dict | None) -> str:
    if stored is None:
        return STALE
    if stored["status"] == NO_SOURCE:
        return NO_MARKDOWN
    if stored["status"] == TOO_MANY:
        return TOO_MANY_SECTIONS
    return STALE


def _address(window: dict[str, Any], stored: dict | None) -> tuple[str | None, dict | None]:
    if window.get("origin") != SECTION_ORIGIN:
        if window.get("origin") == FALLBACK_ORIGIN and stored is not None and stored["status"] == OK:
            return UNAVAILABLE, None
        return _map_reason(stored), None
    if window.get("parser_version") != PARSER_VERSION or stored is None or stored["status"] != OK:
        return _map_reason(stored), None
    for entry in stored["sections"]:
        if entry["id"] == window.get("section_id"):
            if entry["sha256"] == window.get("section_sha256"):
                return None, entry
            break
    return STALE, None


def attach(artifacts: Any, actor: Any, hits: list[Hit], out: Projection | None = None) -> Projection:
    from app.artifacts.knowledge import enabled
    from src.artifacts.pages import PageRef, home_page_id
    from src.artifacts.section_access import may_address_many
    from src.artifacts.section_edit import lookup_maps
    from src.repositories import artifact_pages_repo

    out = out if out is not None else Projection()
    if not hits:
        return out
    knowledge = enabled()
    current = artifacts.repo.get_many(list(dict.fromkeys(hit.artifact_id for hit in hits)))
    page_ids = [hit.window["page_id"] for hit in hits if hit.window.get("page_id")]
    pages = artifact_pages_repo().get_many(page_ids) if page_ids and knowledge else {}
    stale: list[str] = []
    checks: list[tuple[Hit, dict, PageRef, dict | None]] = []
    for hit in hits:
        artifact = current.get(hit.artifact_id)
        page_id = hit.window.get("page_id") or ""
        page = pages.get(page_id) if page_id else None
        if artifact is None or artifact.get("status") == "trashed":
            out.dropped.add(hit.artifact_id)
            continue
        if page_id and (
            not knowledge
            or page is None
            or page.get("artifact_id") != artifact["id"]
            or page.get("trashed_at") is not None
            or page.get("head_version") is None
        ):
            out.dropped.add(hit.artifact_id)
            continue
        head = page["head_version"] if page is not None else artifact.get("head_version")
        heads = {head} if page is not None else {head, hit.hydrated_head}
        if any(value is None or hit.revision != int(value) for value in heads):
            out.dropped.add(hit.artifact_id)
            if knowledge:
                stale.append(hit.artifact_id)
            continue
        if not knowledge:
            _blank(hit.best, UNAVAILABLE)
            continue
        if hit.window.get("origin") in METADATA_ORIGINS:
            _blank(hit.best, NOT_A_SECTION)
            continue
        ref = PageRef("page", page_id, page_id) if page_id else PageRef("home", home_page_id(hit.artifact_id), None)
        checks.append((hit, artifact, ref, page))
    allowed = may_address_many(artifacts, actor, [(artifact, ref, page) for _, artifact, ref, page in checks])
    addressable = []
    for (hit, _, ref, _), ok in zip(checks, allowed, strict=True):
        if ok:
            addressable.append((hit, (ref.canonical_id, hit.revision)))
        else:
            _blank(hit.best, NO_SOURCE_ACCESS)
    maps = lookup_maps(list(dict.fromkeys(key for _, key in addressable)))
    for hit, key in addressable:
        reason, entry = _address(hit.window, maps.get(key))
        if entry is None:
            _blank(hit.best, reason or STALE)
            if reason == STALE:
                stale.append(hit.artifact_id)
            continue
        hit.best.update(
            section_id=entry["id"], revision=key[1], section_sha256=entry["sha256"], address_unavailable=None
        )
    out.partial = not _queue(stale)
    return out
