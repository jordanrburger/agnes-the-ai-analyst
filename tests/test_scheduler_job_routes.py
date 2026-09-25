"""Every scheduler job must target a route the app actually serves.

The scheduler is a separate process that reaches the app only over HTTP, so a
row in ``build_jobs()`` that points at a path nothing serves is invisible to
every other test: ``_call_api`` logs a WARNING for a 4xx, ``_run_job`` advances
``last_run`` whatever happened, and the job "runs" on schedule without doing
anything. ``usage-prune`` was exactly that. It POSTed to
``/api/admin/usage/prune`` while its router is mounted at
``/api/admin/telemetry``, and it stayed green because the scheduler tests pinned
the literal string while the app tests used the real one: nothing connected the
two.

This module is the connection. ``TestJobTableTargetsServedRoutes`` resolves
every ``(method, path)`` in the job table against the real app;
``TestUsagePruneJobExecutes`` drives the ``usage-prune`` row end to end the way
the scheduler drives it (its own ``_call_api``, its own bearer, the real
handler), which is what proves the corrected job executes rather than merely
resolves.
"""

from __future__ import annotations

import ast
import inspect
import os
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
from starlette.routing import Match, Route

_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


def _default_scheduler_env(monkeypatch) -> None:
    """Build the job table from defaults, not from whatever the host shell exports."""
    for name in [n for n in os.environ if n.startswith("SCHEDULER_")]:
        monkeypatch.delenv(name)


def _is_str(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _literal_job_rows() -> set[tuple[str, str, str]]:
    """``(name, method, path)`` of every job tuple literal in ``build_jobs()``.

    Read from the source rather than by calling ``build_jobs()``, because a
    number of rows only exist once a feature is switched on (extraction,
    SharePoint subscriptions, conversation export, ...). Those are the rows no
    default configuration ever runs, so the ones least likely to be noticed dead.
    A row is ``(name, schedule, endpoint, method, timeout[, json_body])``.
    """
    from services.scheduler import __main__ as sched

    rows = set()
    for node in ast.walk(ast.parse(inspect.getsource(sched.build_jobs))):
        if not isinstance(node, ast.Tuple) or len(node.elts) < 5:
            continue
        name, _schedule, path, method = node.elts[:4]
        if not (_is_str(name) and _is_str(path) and _is_str(method)):
            continue
        if method.value in _HTTP_METHODS and path.value.startswith("/"):
            rows.add((name.value, method.value, path.value))
    return rows


def _serves(app, method: str, path: str) -> bool:
    """True iff a real route FULLY matches ``method`` + ``path`` (query string ignored).

    Only leaf routes count. A ``Mount`` matches by prefix, so it would accept any
    typo beneath it; and the web router's ``GET /{full_path:path}`` catch-all
    FULLY matches every GET path (it is what turns a wrong-VERB POST into a 405,
    ``Match.PARTIAL``), so counting it would let a dead GET job pass.
    """
    scope = {"type": "http", "method": method, "path": urlsplit(path).path, "root_path": "", "headers": []}
    return any(
        isinstance(route, Route) and not route.path.startswith("/{") and route.matches(scope)[0] is Match.FULL
        for route in app.routes
    )


def _did_you_mean(app, method: str, path: str) -> str:
    """Routes with the same final segment and verb, to make the failure actionable."""
    tail = urlsplit(path).path.rsplit("/", 1)[-1]
    near = sorted(
        {
            route.path
            for route in app.routes
            if isinstance(route, Route)
            and not route.path.startswith("/{")
            and method in (route.methods or ())
            and route.path.rsplit("/", 1)[-1] == tail
        }
    )
    return f" (did you mean {', '.join(near)}?)" if near else ""


class TestJobTableTargetsServedRoutes:
    def test_every_scheduler_job_targets_a_route_the_app_serves(self, shared_app, monkeypatch):
        _default_scheduler_env(monkeypatch)
        from services.scheduler import __main__ as sched

        # The literal rows include the optional ones; the built rows cover a row
        # assembled some other way. Both are held to the same standard.
        rows = _literal_job_rows() | {(job[0], job[3], job[2]) for job in sched.build_jobs()}

        dead = [
            f"{name}: {method} {path}{_did_you_mean(shared_app, method, path)}"
            for name, method, path in sorted(rows)
            if not _serves(shared_app, method, path)
        ]
        assert not dead, (
            "scheduler jobs whose target no route serves. Each of these gets a 404/405 on every tick, which "
            "the scheduler logs as a WARNING and then moves on:\n  " + "\n  ".join(dead)
        )

    def test_matcher_tells_a_served_route_from_a_missing_one(self, shared_app):
        """Controls for ``_serves``: a guard that can never say no guards nothing."""
        assert _serves(shared_app, "GET", "/api/health")
        assert _serves(shared_app, "POST", "/api/admin/telemetry/prune")
        # The query string is not part of the route.
        assert _serves(shared_app, "POST", "/api/admin/run-session-processor?processor=usage")
        # Nothing serves this, and the GET catch-all must not rescue it.
        assert not _serves(shared_app, "POST", "/api/admin/no-such-scheduler-target")
        assert not _serves(shared_app, "GET", "/api/admin/no-such-scheduler-target")
        # The right path with the wrong verb is a 405, not a hit.
        assert not _serves(shared_app, "GET", "/api/admin/telemetry/prune")

    def test_literal_extraction_sees_every_row_build_jobs_returns(self, monkeypatch):
        """Control for ``_literal_job_rows``: if a refactor changes the shape of a
        job row so the extractor stops seeing it, the guard above would quietly
        stop covering it, so make that fail here instead."""
        _default_scheduler_env(monkeypatch)
        from services.scheduler import __main__ as sched

        literal = _literal_job_rows()
        built = {(job[0], job[3], job[2]) for job in sched.build_jobs()}
        assert built <= literal, f"job rows the extractor cannot see: {sorted(built - literal)}"
        # ...and it does reach the rows that build_jobs() only returns when a feature is on.
        assert "extraction-run-due" in {name for name, _, _ in literal}


def _seed_usage_events(**age_in_days_by_id: int) -> None:
    from src.repositories import usage_repo

    now = datetime.now(UTC)
    usage_repo().upsert_events(
        [
            {
                "id": event_id,
                "session_id": "s",
                "session_file": f"{event_id}.jsonl",
                "username": "alice",
                "event_type": "tool_use",
                "tool_name": "Bash",
                "is_error": False,
                "source": "builtin",
                "occurred_at": now - timedelta(days=age),
            }
            for event_id, age in age_in_days_by_id.items()
        ],
        processor_version=1,
    )


def _usage_event_ids() -> set[str]:
    from src.repositories import usage_repo

    columns, rows = usage_repo().export_events({})
    return {row[columns.index("id")] for row in rows}


class TestUsagePruneJobExecutes:
    TOKEN = "scheduler-shared-secret-token-min-len-32chars"

    @pytest.fixture
    def fire(self, seeded_app, monkeypatch):
        """Run the ``usage-prune`` row through the scheduler's own ``_call_api``.

        The only stand-in is the wire: ``httpx.post`` is pointed at the in-process
        app. The URL, verb, timeout and ``Authorization`` header are exactly what
        the scheduler builds. Returns ``(ok, response)``.
        """
        from services.scheduler import __main__ as sched

        _default_scheduler_env(monkeypatch)
        monkeypatch.setenv("SCHEDULER_API_TOKEN", self.TOKEN)  # what the app validates
        monkeypatch.setattr(sched, "SCHEDULER_API_TOKEN", self.TOKEN)  # what the scheduler sends
        client = seeded_app["client"]
        responses = []

        def _post(url, headers=None, timeout=None, json=None):
            responses.append(client.post(urlsplit(url).path, headers=headers, json=json))
            return responses[-1]

        monkeypatch.setattr(sched.httpx, "post", _post)

        def _fire():
            _, _, endpoint, method, timeout, *_ = next(job for job in sched.build_jobs() if job[0] == "usage-prune")
            return sched._call_api(endpoint, method, timeout), responses[-1]

        return _fire

    def test_deletes_events_past_the_window_and_keeps_the_rest(self, fire, monkeypatch):
        monkeypatch.setenv("USAGE_EVENTS_RETENTION_DAYS", "7")
        _seed_usage_events(old=10, recent=1)

        ok, response = fire()

        assert ok is True, f"{response.status_code} {response.text}"
        assert response.json() == {"status": "ok", "retention_days": 7, "deleted": 1, "remaining": 1}
        assert _usage_event_ids() == {"recent"}

    def test_the_run_is_attributed_to_the_scheduler_identity(self, fire, monkeypatch):
        monkeypatch.setenv("USAGE_EVENTS_RETENTION_DAYS", "7")
        _seed_usage_events(old=10)

        ok, response = fire()

        assert ok is True, f"{response.status_code} {response.text}"
        from app.auth.scheduler_token import SCHEDULER_USER_EMAIL
        from src.db import get_system_db
        from src.repositories import users_repo

        conn = get_system_db()
        try:
            actors = [
                r[0] for r in conn.execute("SELECT user_id FROM audit_log WHERE action = 'usage.prune'").fetchall()
            ]
        finally:
            conn.close()
        assert actors == [users_repo().get_by_email(SCHEDULER_USER_EMAIL)["id"]]

    @pytest.mark.parametrize("window", [None, "", "0"], ids=["unset", "empty", "zero"])
    def test_short_circuits_when_no_window_is_configured(self, fire, monkeypatch, window):
        if window is None:
            monkeypatch.delenv("USAGE_EVENTS_RETENTION_DAYS", raising=False)
        else:
            monkeypatch.setenv("USAGE_EVENTS_RETENTION_DAYS", window)
        _seed_usage_events(old=400, recent=1)

        ok, response = fire()

        assert ok is True, f"{response.status_code} {response.text}"
        assert response.json()["status"] == "skipped"
        assert _usage_event_ids() == {"old", "recent"}
