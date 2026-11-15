from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime

logger = logging.getLogger(__name__)


def home_pin_set_id(user_id: str) -> str:
    return "iset_home_" + hashlib.sha256(user_id.encode()).hexdigest()[:32]


def is_home_pin_set(row: dict) -> bool:
    return row.get("id") == home_pin_set_id(str(row.get("owner_user_id") or ""))


def source_home_pin_id(source: dict) -> str | None:
    pin_id = source.get("_home_pin_id")
    return pin_id if isinstance(pin_id, str) and pin_id else None


def owned_home_pin(user_id: str, pin_id: str) -> dict | None:
    from src.repositories import home_pins_repo

    return next((row for row in home_pins_repo().list_for_user(user_id) if row["id"] == pin_id), None)


def remove_home_pin(user_id: str, pin_id: str, *, expected_revision: int | None = None) -> bool:
    from src.repositories import monitoring_repo

    if owned_home_pin(user_id, pin_id) is None:
        return False
    return monitoring_repo().remove_owned_home_pins(user_id, pin_id=pin_id, expected_revision=expected_revision) > 0


def remove_home_pins(user_id: str, *, expected_revision: int | None = None) -> int:
    from src.repositories import monitoring_repo

    return monitoring_repo().remove_owned_home_pins(user_id, expected_revision=expected_revision)


def sync_existing_home_pins(user_id: str | None = None) -> dict[str, int]:
    from app.switches import switch_value
    from src.monitoring.authority import provision_default_evaluator
    from src.repositories import home_pins_repo, monitoring_repo, use_pg, users_repo

    totals = {"users": 0, "pins": 0, "added": 0, "updated": 0, "removed": 0, "failed": 0}
    if not use_pg() or not switch_value("monitored_indicators"):
        return totals
    repo = monitoring_repo()

    def sync_owner(uid: str) -> None:
        user = users_repo().get_by_id(uid)
        if not user or not user.get("active", True) or (user.get("kind") or "human") != "human":
            return
        try:
            if home_pins_repo().list_for_user(uid):
                provision_default_evaluator(uid)
            result = repo.sync_home_pins(uid, now=datetime.now(UTC))
            totals["users"] += 1
            for key in ("pins", "added", "updated", "removed"):
                totals[key] += result[key]
        except Exception:
            totals["failed"] += 1
            logger.exception("Could not synchronize Home pins with indicator monitoring")

    if user_id is not None:
        sync_owner(user_id)
        return totals
    cursor = None
    while batch := repo.home_pin_users(after_user_id=cursor):
        for uid in batch:
            sync_owner(uid)
        cursor = batch[-1]
    return totals
