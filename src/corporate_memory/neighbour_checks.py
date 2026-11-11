from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from src.corporate_memory.check_scoring import ARM_CANDIDATE, ROLE_PROPOSAL, ROLE_RECHECK, ROLE_REGRESSION
from src.corporate_memory.scope import MemoryReader
from src.repositories import memory_checks_repo, memory_items_repo
from src.repositories.memory_items_pg import ITEM_ACTIVE

OWN_ITEM_RUNS_READ = 20
SKIPPED_UNRELIABLE = "skipped_unreliable"
FAIR_SCORED = "fair_scored"
HOLD_RECHECK_PENDING = "recheck_pending"
HOLD_UNRELIABLE = "unreliable"
HOLD_RECHECK_MISSING = "recheck_missing"
RECHECK_WAIT = timedelta(days=3)


@dataclass(frozen=True)
class NeighbourHold:
    state: str
    check_ids: tuple[str, ...]


def _with_own_item(run: Mapping) -> bool:
    return run["role"] == ROLE_RECHECK or (run["role"] == ROLE_PROPOSAL and run["arm"] == ARM_CANDIDATE)


def passed_cleanly(runs: Sequence[Mapping], *, before: datetime) -> bool:
    closed = [r for r in runs if _with_own_item(r) and r.get("verdict") is not None and r["created_at"] < before]
    if not closed:
        return False
    return max(closed, key=lambda r: r["created_at"])["verdict"] == "pass"


def recheck_settled(runs: Sequence[Mapping], *, after: datetime) -> bool | None:
    closed = [r for r in runs if r["role"] == ROLE_RECHECK and r.get("verdict") is not None and r["created_at"] > after]
    if not closed:
        return None
    return max(closed, key=lambda r: r["created_at"])["verdict"] == "pass"


def _own_item_runs(check_id: str, roles: Sequence[str]) -> list[dict]:
    return memory_checks_repo().runs_for_check(
        check_id, limit=OWN_ITEM_RUNS_READ, roles=roles, reader=MemoryReader.organisation()
    )


def unstable_checks(check_ids: Collection[str], *, before: datetime) -> set[str]:
    return {
        check_id
        for check_id in check_ids
        if not passed_cleanly(_own_item_runs(check_id, (ROLE_PROPOSAL, ROLE_RECHECK)), before=before)
    }


def fairly_scored(runs: Sequence[Mapping]) -> bool:
    return any((r.get("detail") or {}).get(FAIR_SCORED) for r in runs)


def skipped_neighbours(runs: Sequence[Mapping]) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                str(r["check_id"])
                for r in runs
                if r.get("role") == ROLE_REGRESSION and (r.get("detail") or {}).get(SKIPPED_UNRELIABLE)
            }
        )
    )


def _neighbour_active(check_id: str) -> bool:
    reader = MemoryReader.organisation()
    item_id = (memory_checks_repo().get_check(check_id, reader=reader) or {}).get("item_id")
    item = memory_items_repo().get(item_id, reader=reader) if item_id else None
    return item is not None and item.get("status") == ITEM_ACTIVE


def neighbour_hold(evaluation: Mapping | None, *, now: datetime | None = None) -> NeighbourHold | None:
    if not evaluation or evaluation.get("status") != "verified":
        return None
    runs = memory_checks_repo().runs_for_evaluation(evaluation["id"], reader=MemoryReader.organisation())
    skipped = [check_id for check_id in skipped_neighbours(runs) if _neighbour_active(check_id)]
    if not skipped:
        return None
    after = evaluation.get("finished_at") or evaluation["started_at"]
    outcomes = {check_id: recheck_settled(_own_item_runs(check_id, (ROLE_RECHECK,)), after=after) for check_id in skipped}
    unreliable = tuple(c for c, passed in outcomes.items() if passed is False)
    if unreliable:
        return NeighbourHold(HOLD_UNRELIABLE, unreliable)
    pending = tuple(c for c, passed in outcomes.items() if passed is None)
    if not pending:
        return None
    overdue = (now or datetime.now(UTC)) - after >= RECHECK_WAIT
    return NeighbourHold(HOLD_RECHECK_MISSING if overdue else HOLD_RECHECK_PENDING, pending)
