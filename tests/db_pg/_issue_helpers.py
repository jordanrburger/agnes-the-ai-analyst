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


def store_attachment_bytes(issue_id: str, attachment_id: str, data: bytes) -> str:
    from app.api.issues import attachment_dir, attachment_rel_path, publish_bytes

    publish_bytes(attachment_dir(issue_id), attachment_id, data)
    return attachment_rel_path(issue_id, attachment_id)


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


def backdate_comment(comment_id: str, when: datetime) -> None:
    """Move a comment's ``created_at``: what the upload window is measured from."""
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_comments SET created_at = :t WHERE id = :id"), {"t": when, "id": comment_id})


def ids(rows) -> list[str]:
    return [r["id"] for r in rows]


def make_due(issue_id: str | None = None) -> None:
    """Pretend the backoff has elapsed — on one report and its thread, or on
    everything.

    A transient send failure schedules the row into the future
    (`record_failed_send` / `record_failed_comment_send`) so neither a report
    nor a thread that nobody can deliver occupies the head of an ordered,
    LIMITed window. Tests that stage a failed write-path send and then run the
    worker in the same millisecond have to say that time passed; this is how
    they say it.

    **Both tables**, because the two queues schedule independently: a helper
    that reset only the reports left every comment test staging a failed send
    silently exercising the backoff instead of the behaviour it named.
    """
    import sqlalchemy as sa

    from app.services.support_sender import _IMMEDIATE_SEND_GRACE_SECONDS
    from src.db_pg import get_engine

    reports = (
        "UPDATE issue_reports SET next_attempt_at = current_timestamp,"
        " created_at = LEAST(created_at, current_timestamp - make_interval(secs => :grace))"
    )
    comments = "UPDATE issue_comments SET next_attempt_at = current_timestamp"
    params: dict = {"grace": _IMMEDIATE_SEND_GRACE_SECONDS}
    if issue_id is not None:
        reports += " WHERE id = :id"
        comments += " WHERE issue_id = :id"
        params["id"] = issue_id
    with get_engine().begin() as conn:
        conn.execute(sa.text(reports), params)
        conn.execute(sa.text(comments), params)


def make_attachments_due(issue_id: str) -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_comment_attachments SET next_attempt_at = current_timestamp WHERE issue_id = :id"),
            {"id": issue_id},
        )


TRACKER = {"id": "support", "name": "Support", "description": "Agnes itself is broken.", "kind": "support_tracker"}


class Picks:
    model = "instance-model"
    responder_id = "data"

    def extract_json(self, *_a, **_kw):
        return {"responder_id": self.responder_id, "confidence": 0.9, "reason": "fits"}


def run_triage(issue_id: str) -> dict:
    from app.worker.kinds_issue_triage import run

    return run({"issue_id": issue_id})


def run_route(issue_id: str) -> None:
    from app.worker.kinds_issue_triage import route

    route({"issue_id": issue_id})


def answer_hold(issue_id: str) -> dict | None:
    from src.repositories import issue_triage_repo

    return issue_triage_repo().answer_hold(issue_id)


def backdate_hold(issue_id: str, column: str) -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    assert column in ("answer_by", "resolve_after"), column
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(f"UPDATE issue_answer_holds SET {column} = now() - interval '1 minute' WHERE issue_id = :i"),
            {"i": issue_id},
        )


def needs_you(issue_id: str) -> list[str]:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    sql = "SELECT user_id FROM notifications WHERE kind = 'issue_responder' AND target_id = :i"
    with get_engine().connect() as conn:
        return [r[0] for r in conn.execute(sa.text(sql), {"i": issue_id})]
