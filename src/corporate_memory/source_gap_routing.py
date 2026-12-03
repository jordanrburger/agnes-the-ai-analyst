from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from src.corporate_memory.curator_routing import (
    MATCH_SCORE,
    DomainProfile,
    GapRef,
    cluster_peers,
    domain_from_neighbours,
    domain_from_wording,
    domain_profiles,
    gap_wordings,
    match_score,
    strict_gap_merges_on,
)
from src.corporate_memory.item_vectors import GAP_KIND, neighbours
from src.corporate_memory.scope import MemoryReader
from src.repositories.improvement_proposals_pg import (
    OPEN_STATUSES,
    STATUS_APPLIED,
    STATUS_OPEN,
    STATUS_REJECTED,
    TARGET_KIND_SOURCE_GAP,
)

GapStatus = Literal["open", "resolved", "dismissed"]
GapKind = Literal["fix", "knowledge"]
GAP_STATUSES: dict[str, tuple[str, ...]] = {
    "open": (STATUS_OPEN,),
    "resolved": (STATUS_APPLIED, STATUS_REJECTED),
    "dismissed": (STATUS_REJECTED,),
}
PROMOTED = "promoted"
PERSON_SET_KEY = "domain_set_by_person"
SUGGESTED_NEIGHBOURS = 6


class SourceGapError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass
class RoutedGap:
    row: dict[str, Any]
    status: GapStatus
    domain_id: str | None
    domain_suggested: bool
    people: int
    conversations: int
    threads: frozenset[str]
    linked_questions: list[tuple[str, str]] = field(default_factory=list)
    suggested_merges: list[tuple[str, str]] = field(default_factory=list)

    @property
    def gap_id(self) -> str:
        return str(self.row["id"])

    @property
    def title(self) -> str:
        payload = self.row.get("payload") or {}
        return str(payload.get("title") or self.row.get("subject") or "")

    @property
    def statement(self) -> str:
        return str((self.row.get("payload") or {}).get("statement") or "")

    @property
    def gap_kind(self) -> GapKind | None:
        kind = (self.row.get("payload") or {}).get("gap_kind")
        if kind == "fix":
            return "fix"
        if kind == "knowledge":
            return "knowledge"
        return None

    @property
    def created_at(self) -> datetime | None:
        return self.row.get("created_at")

    def ref(self) -> GapRef:
        return GapRef(
            gap_id=self.gap_id,
            title=self.title,
            domain_ids=tuple(str(d) for d in (self.row.get("payload") or {}).get("domain_ids") or ())
            or ((self.domain_id,) if self.domain_id else ()),
            threads=self.threads,
            wordings=gap_wordings(self.title, self.statement),
            person_set=(self.row.get("payload") or {}).get(PERSON_SET_KEY) is True,
        )


def _status_of(row: dict[str, Any]) -> GapStatus:
    if row["status"] in OPEN_STATUSES:
        return "open"
    if row["status"] == STATUS_APPLIED or row.get("policy_decision") == PROMOTED:
        return "resolved"
    return "dismissed"


def _rows(statuses: tuple[str, ...]) -> list[dict[str, Any]]:
    from src.repositories import improvement_proposals_repo

    repo = improvement_proposals_repo()
    reader = MemoryReader.organisation()
    return [
        row
        for view in statuses
        for status in GAP_STATUSES[view]
        for row in repo.list(target_kind=TARGET_KIND_SOURCE_GAP, status=status, limit=None, reader=reader)
        if _status_of(row) == view
    ]


def _text(row: dict[str, Any]) -> str:
    payload = row.get("payload") or {}
    title = str(payload.get("title") or row.get("subject") or "")
    return f"{title}. {payload.get('statement') or ''}".strip()


def open_gap_texts(*, own_only: bool = False) -> dict[str, str]:
    return {str(row["id"]): _text(row) for row in _rows(("open",)) if not (own_only and row.get("mirrored_from"))}


def _load(statuses: tuple[str, ...], profiles: list[DomainProfile] | None) -> list[RoutedGap]:
    from src.repositories import improvement_proposals_repo

    repo = improvement_proposals_repo()
    reader = MemoryReader.organisation()
    rows = _rows(statuses)
    ids = [str(row["id"]) for row in rows]
    summary = repo.evidence_summary(ids, reader=reader)
    threads = repo.evidence_threads(ids, reader=reader)
    if profiles is None and any(not (row.get("payload") or {}).get("domain_ids") for row in rows):
        profiles = domain_profiles()
    gaps = []
    for row in rows:
        payload = row.get("payload") or {}
        named = [str(d) for d in payload.get("domain_ids") or []]
        suggested = None
        if not named and profiles:
            suggested = domain_from_wording(
                [str(payload.get("title") or row.get("subject") or ""), str(payload.get("statement") or "")], profiles
            )
        counts = summary.get(str(row["id"])) or {}
        gaps.append(
            RoutedGap(
                row=row,
                status=_status_of(row),
                domain_id=named[0] if named else suggested,
                domain_suggested=not named and suggested is not None,
                people=int(row.get("support_distinct_users") or counts.get("people") or 0),
                conversations=int(counts.get("conversations") or 0),
                threads=frozenset(threads.get(str(row["id"])) or ()),
            )
        )
    return gaps


def _ordered(gaps: list[RoutedGap]) -> list[RoutedGap]:
    return sorted(
        gaps,
        key=lambda g: (-g.people, -g.conversations, g.created_at.timestamp() if g.created_at else 0.0, g.gap_id),
    )


def open_gap_refs(profiles: list[DomainProfile] | None = None) -> list[GapRef]:
    return [gap.ref() for gap in _load(("open",), profiles)]


def list_source_gaps(status: str) -> list[RoutedGap]:
    from src.corporate_memory.open_questions import routed_groups
    from src.repositories import instance_mirror_repo

    if status not in GAP_STATUSES:
        raise SourceGapError("unknown_status", 422)
    profiles = domain_profiles()
    open_gaps = _load(("open",), profiles)
    gaps = open_gaps if status == "open" else _load((status,), profiles)
    refs = [gap.ref() for gap in open_gaps]
    by_gap: dict[str, list[tuple[str, str]]] = {}
    for question in routed_groups(refs, profiles):
        for gap_id, _ in question.linked_gaps:
            by_gap.setdefault(gap_id, []).append((question.question_id, question.subject))
    for gap in gaps:
        gap.linked_questions = by_gap.get(gap.gap_id, [])
    if status == "open":
        titles = {gap.gap_id: gap.title for gap in gaps}
        wordings = {gap.gap_id: gap.ref().wordings for gap in gaps}
        copied = instance_mirror_repo().copied_ids("improvement_proposals", list(titles))
        own = {gap_id: words for gap_id, words in wordings.items() if gap_id not in copied}
        complete = strict_gap_merges_on()
        peers = cluster_peers(own, complete=complete)
        named = {gap.gap_id: gap.domain_id for gap in gaps if gap.domain_id and not gap.domain_suggested}
        ranked = neighbours(GAP_KIND, list(own))
        near = {gap_id: set(others) for gap_id, others in ranked.items()}

        def alike_pair(left: str, right: str) -> bool:
            return right in near.get(left, ()) or match_score(wordings[left], wordings[right]) >= MATCH_SCORE

        for gap in gaps:
            words = peers.get(gap.gap_id, [])
            alike = list(words)
            for other in ranked.get(gap.gap_id, []):
                if len(alike) - len(words) >= SUGGESTED_NEIGHBOURS:
                    break
                if other in alike or (complete and not all(alike_pair(other, member) for member in alike)):
                    continue
                alike.append(other)
            gap.suggested_merges = [(other, titles[other]) for other in alike if other in own]
            if gap.domain_id is None:
                found = domain_from_neighbours([[named[o]] for o in peers.get(gap.gap_id, []) if o in named])
                if found is not None:
                    gap.domain_id, gap.domain_suggested = found, True
    return _ordered(gaps)


def gap_status_counts() -> dict[str, int]:
    from src.repositories import improvement_proposals_repo

    repo = improvement_proposals_repo()
    reader = MemoryReader.organisation()
    raw = repo.count_by_status(target_kind=TARGET_KIND_SOURCE_GAP, reader=reader)
    promoted = sum(
        1
        for row in repo.list(target_kind=TARGET_KIND_SOURCE_GAP, status=STATUS_REJECTED, limit=None, reader=reader)
        if row.get("policy_decision") == PROMOTED
    )
    return {
        "open": sum(raw.get(status, 0) for status in OPEN_STATUSES),
        "resolved": raw.get(STATUS_APPLIED, 0) + promoted,
        "dismissed": raw.get(STATUS_REJECTED, 0) - promoted,
    }


def _open_gap(gap_id: str) -> dict[str, Any]:
    from src.repositories import improvement_proposals_repo

    row = improvement_proposals_repo().get(gap_id, reader=MemoryReader.organisation())
    if row is None or row.get("target_kind") != TARGET_KIND_SOURCE_GAP:
        raise SourceGapError("gap_not_found", 404)
    if row["status"] not in OPEN_STATUSES:
        raise SourceGapError("gap_not_open", 409)
    return row


def find_source_gap(gap_id: str) -> RoutedGap:
    from src.repositories import improvement_proposals_repo

    row = improvement_proposals_repo().get(gap_id, reader=MemoryReader.organisation())
    if row is None or row.get("target_kind") != TARGET_KIND_SOURCE_GAP:
        raise SourceGapError("gap_not_found", 404)
    status = _status_of(row) if row["status"] in (*OPEN_STATUSES, STATUS_APPLIED, STATUS_REJECTED) else None
    for gap in list_source_gaps(status) if status else []:
        if gap.gap_id == gap_id:
            return gap
    raise SourceGapError("gap_not_found", 404)


def set_source_gap_domain(gap_id: str, *, domain_id: str | None) -> RoutedGap:
    from src.repositories import improvement_proposals_repo, memory_domains_repo

    if domain_id is not None and memory_domains_repo().get(domain_id) is None:
        raise SourceGapError("unknown_domain", 422)
    _open_gap(gap_id)
    repo = improvement_proposals_repo()
    repo.set_payload_value(gap_id, "domain_ids", [domain_id] if domain_id else [])
    repo.set_payload_value(gap_id, PERSON_SET_KEY, domain_id is not None)
    return find_source_gap(gap_id)


def confirm_suggested_gap_domains(gap_ids: list[str]) -> int:
    from src.repositories import improvement_proposals_repo

    wanted = set(gap_ids)
    gaps = [gap for gap in list_source_gaps("open") if gap.gap_id in wanted]
    if not gaps:
        raise SourceGapError("gap_not_found", 404)
    repo = improvement_proposals_repo()
    confirmed = 0
    for gap in gaps:
        if gap.domain_suggested and gap.domain_id and repo.set_payload_value(gap.gap_id, "domain_ids", [gap.domain_id]):
            repo.set_payload_value(gap.gap_id, PERSON_SET_KEY, True)
            confirmed += 1
    return confirmed


def merge_source_gaps(gap_ids: list[str], *, actor_id: str) -> RoutedGap:
    return find_source_gap(merge_gaps(gap_ids, actor_id=actor_id))


def merge_gaps(gap_ids: list[str], *, actor_id: str, mark_target: dict[str, Any] | None = None) -> str:
    from src.repositories import improvement_proposals_repo, memory_items_repo

    rows = {row["id"]: row for row in (_open_gap(gap_id) for gap_id in dict.fromkeys(gap_ids))}
    if len(rows) < 2:
        raise SourceGapError("nothing_to_merge", 422)
    if any(row.get("mirrored_from") for row in rows.values()):
        raise SourceGapError("copied_gap", 409)
    ordered = sorted(
        rows.values(), key=lambda r: (-int(r.get("support_distinct_users") or 0), r.get("created_at"), r["id"])
    )
    target, others = ordered[0], ordered[1:]
    source = next((r for r in ordered if (r.get("payload") or {}).get("domain_ids")), None)
    domains = (source.get("payload") or {}).get("domain_ids") if source else None
    person_set = bool(source and (source.get("payload") or {}).get(PERSON_SET_KEY) is True)
    repo = improvement_proposals_repo()
    with memory_items_repo().transaction() as conn:
        for row in ordered:
            locked = repo.lock(row["id"], conn=conn)
            if locked is None or locked["status"] not in OPEN_STATUSES:
                raise SourceGapError("gap_not_open", 409)
        for other in others:
            repo.move_evidence(other["id"], target["id"], conn=conn)
            repo.mark_merged(other["id"], into=target["id"], decided_by=actor_id, conn=conn)
        if domains and not (target.get("payload") or {}).get("domain_ids"):
            repo.set_payload_value(target["id"], "domain_ids", list(domains), conn=conn)
            repo.set_payload_value(target["id"], PERSON_SET_KEY, person_set, conn=conn)
        for key, value in (mark_target or {}).items():
            repo.set_payload_value(target["id"], key, value, conn=conn)
    return str(target["id"])
