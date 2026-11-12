from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

SWITCH = "improvement_review_counts"
MEMORY_KEY = "review_waiting:memory"
SEMANTIC_KEY = "review_waiting:semantic_model"


def one_count_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def _counted(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


@dataclass(frozen=True)
class ReviewWaiting:
    memory: int
    semantic_edits: int

    @property
    def total(self) -> int:
        return self.memory + self.semantic_edits

    def _parts(self) -> list[str]:
        parts = [
            _counted(self.memory, "memory proposal", "memory proposals") if self.memory else "",
            _counted(self.semantic_edits, "semantic-layer edit", "semantic-layer edits") if self.semantic_edits else "",
        ]
        return [part for part in parts if part]

    def phrase(self) -> str:
        lead = _counted(self.total, "proposal to review", "proposals to review")
        parts = self._parts()
        return f"{lead} ({', '.join(parts)})" if len(parts) > 1 else lead

    def decision_blurb(self) -> str:
        parts = self._parts()
        verb = "waits" if self.total == 1 else "wait"
        return f"{' and '.join(parts)} {verb} for your decision."


def _open_count(target_kind: str) -> int:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo().count_open(target_kind, reader=MemoryReader.organisation())


def _curated_count(domain_ids: Collection[str]) -> int:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    counts = improvement_proposals_repo().count_by_status(
        domain_ids=sorted(domain_ids),
        include_unassigned=False,
        include_admin_only=False,
        reader=MemoryReader.organisation(),
    )
    return sum(counts.get(status, 0) for status in OPEN_STATUSES)


def review_waiting(curated_domain_ids: Collection[str] | None = None) -> ReviewWaiting | None:
    from app.services.admin_queue_notify import memory_enabled
    from app.services.memory_queue_counts import cached_count

    if not memory_enabled():
        return None
    if curated_domain_ids is not None:
        return ReviewWaiting(_curated_count(curated_domain_ids), 0)
    memory = cached_count(MEMORY_KEY, lambda: _open_count("memory")) or 0
    semantic = cached_count(SEMANTIC_KEY, lambda: _open_count("semantic_model")) or 0
    return ReviewWaiting(memory, semantic)
