"""Shared helpers for the issue-report / support-mirror test files.

Four files in this directory drive the same two endpoints to set up their
fixtures — ``test_support_write_path_pg.py``, ``test_support_delivery_pg.py``,
``test_issue_outbound_queue_pg.py`` and ``test_issue_external_unlink_pg.py``.
Filing a report and adding a comment are the same two calls every time, and
they had forked three ways: ``_file`` with and without a ``title`` kwarg,
``_comment`` with the body required in one file and defaulted in another.

A module rather than fixtures because these are plain calls, not per-test
state; ``tests/db_pg/_parity_sweep_util.py`` is the precedent for a shared
non-test module here. ``_auth`` and ``_pg_only`` stay duplicated per file on
purpose — that is the established pattern across 20+ files in this directory,
and changing it is not this feature's business.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def repo() -> Any:
    from src.repositories import issue_reports_repo

    return issue_reports_repo()


def file_report(client, token: str, *, title: str = "Tables render raw", **body) -> dict:
    """POST one report and return it. Extra kwargs go on the request body."""
    r = client.post("/api/issues", json={"title": title, **body}, headers=auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def add_comment(client, issue_id: str, token: str, body: str = "more detail") -> dict:
    r = client.post(f"/api/issues/{issue_id}/comments", json={"body": body}, headers=auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def backdate(issue_id: str, when: datetime) -> None:
    """Move a report's ``created_at`` — what ``cutover_at`` compares against."""
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_reports SET created_at = :t WHERE id = :id"), {"t": when, "id": issue_id})


def ids(rows) -> list[str]:
    return [r["id"] for r in rows]
