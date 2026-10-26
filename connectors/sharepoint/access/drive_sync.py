from __future__ import annotations


def next_round(requested: int, completed: int) -> int | None:
    return requested if requested > completed else None


def renews_synced_at(end_of_feed: bool, gap: bool, unverified_left: int) -> bool:
    return end_of_feed and not gap and unverified_left == 0
