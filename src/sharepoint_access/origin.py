from __future__ import annotations


def classification_pending() -> int:
    from src.repositories import sp_origin_repo

    return sp_origin_repo().pending_count()
