"""Admin-triggered process restarts (spec 2026-09-29): the shared vocabulary,
the per-process watcher, the scheduler's poll and the admin API gate.

The table is Postgres-only; its repository and the routes' round trip on a
real database are in ``tests/db_pg/test_process_restart_requests_pg.py``.
"""

from __future__ import annotations

import asyncio
import threading
import typing

import pytest
from fastapi.testclient import TestClient

from src import process_restart as pr

# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

ALL_ROLES = ("api", "gateway", "worker")


@pytest.mark.parametrize(
    ("target", "lane", "roles", "lanes", "is_scheduler", "expected"),
    [
        # A single-process instance: api/gateway/worker all address it.
        ("worker", None, ALL_ROLES, ("heavy", "light"), False, True),
        ("api", None, ALL_ROLES, ("heavy", "light"), False, True),
        ("gateway", None, ALL_ROLES, ("heavy", "light"), False, True),
        ("scheduler", None, ALL_ROLES, ("heavy", "light"), False, False),
        # The scheduler answers only its own target.
        ("scheduler", None, (), (), True, True),
        ("worker", None, (), (), True, False),
        # Role split.
        ("worker", None, ("api",), (), False, False),
        ("api", None, ("api",), (), False, True),
        # A lane narrows a worker restart to the processes running it.
        ("worker", "extraction", ("worker",), ("extraction",), False, True),
        ("worker", "extraction", ALL_ROLES, ("heavy", "light"), False, False),
        ("worker", "heavy", ALL_ROLES, ("heavy", "light"), False, True),
        ("worker", "agent", ALL_ROLES, ("heavy", "light", "agent"), False, True),
        ("worker", "agent", ("worker",), ("extraction",), False, False),
    ],
)
def test_request_matches(target, lane, roles, lanes, is_scheduler, expected):
    assert pr.request_matches(target, lane, roles=roles, lanes=lanes, is_scheduler=is_scheduler) is expected


def test_supervisor_is_pid_1(monkeypatch):
    monkeypatch.setattr(pr.os, "getpid", lambda: 1)
    assert pr.supervisor_detected() is True
    monkeypatch.setattr(pr.os, "getpid", lambda: 4242)
    assert pr.supervisor_detected() is False


def test_api_literals_match_the_shared_vocabulary():
    from app.api import admin_processes

    assert typing.get_args(admin_processes.Target) == pr.TARGETS
    assert typing.get_args(admin_processes.Lane) == pr.WORKER_LANES
    from app.worker.registry import _VALID_LANES

    assert tuple(_VALID_LANES) == pr.WORKER_LANES
    from cli.commands.admin_process import _LANES

    assert _LANES == pr.WORKER_LANES


# ---------------------------------------------------------------------------
# The per-process watcher
# ---------------------------------------------------------------------------


class _FakeRepo:
    def __init__(self, latest: int, rows: list[dict]):
        self.latest = latest
        self.rows = rows
        self.acks: list[tuple[int, dict]] = []

    def latest_id(self) -> int:
        return self.latest

    def list_after(self, after: int) -> list[dict]:
        return [r for r in self.rows if r["id"] > after]

    def ack(self, request_id: int, entry: dict) -> bool:
        self.acks.append((request_id, entry))
        return True


def _row(request_id: int, target: str, lane: str | None = None) -> dict:
    return {"id": request_id, "target": target, "lane": lane, "requested_by": "admin1"}


@pytest.fixture
def watch(monkeypatch):
    from app import process_restart_watch as w

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr(w, "_identity", lambda: ("host:7", ["api", "gateway", "worker"], ["heavy", "light"]))

    def _run(repo: _FakeRepo, *, supervised: bool = True, max_polls: int = 3) -> list[str]:
        monkeypatch.setattr(w, "_repo", lambda: repo)
        restarted: list[str] = []
        polls = {"n": 0}

        async def _fast_sleep(_s):
            polls["n"] += 1
            if polls["n"] >= max_polls:
                raise asyncio.CancelledError

        monkeypatch.setattr(w.asyncio, "sleep", _fast_sleep)
        try:
            asyncio.run(
                w.restart_watch_loop(
                    poll_interval_s=0, restart=lambda: restarted.append("x"), supervised=lambda: supervised
                )
            )
        except asyncio.CancelledError:
            pass
        return restarted

    return _run


def test_watcher_ignores_requests_older_than_the_process(watch):
    repo = _FakeRepo(latest=5, rows=[_row(5, "worker")])
    assert watch(repo) == []
    assert repo.acks == []


def test_watcher_restarts_on_a_newer_matching_request(watch):
    repo = _FakeRepo(latest=5, rows=[])
    # The request lands after the baseline was read.
    repo.rows = [_row(6, "worker")]
    assert watch(repo) == ["x"]
    assert repo.acks == [
        (
            6,
            {
                "process_id": "host:7",
                "roles": ["api", "gateway", "worker"],
                "lanes": ["heavy", "light"],
                "outcome": "restarting",
            },
        )
    ]


def test_watcher_skips_requests_for_other_processes(watch):
    repo = _FakeRepo(latest=0, rows=[_row(1, "scheduler"), _row(2, "worker", "extraction")])
    assert watch(repo) == []
    assert repo.acks == []


def test_watcher_declines_when_nothing_would_start_it_again(watch):
    repo = _FakeRepo(latest=0, rows=[_row(1, "api")])
    assert watch(repo, supervised=False, max_polls=4) == []
    # Acked once, as declined — never re-acked on later polls.
    assert [(rid, e["outcome"]) for rid, e in repo.acks] == [(1, "skipped_unsupervised")]


def test_watcher_is_inert_on_duckdb(monkeypatch):
    from app import process_restart_watch as w

    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    monkeypatch.setattr(w, "_repo", lambda: pytest.fail("must not touch the repository on DuckDB"))
    asyncio.run(w.restart_watch_loop(poll_interval_s=0, restart=lambda: pytest.fail("no restart")))


def test_trigger_self_restart_sends_sigterm_and_arms_the_backstop(monkeypatch):
    from app import process_restart_watch as w

    sent: list[tuple[int, int]] = []
    armed: list[float] = []

    class _Timer:
        def __init__(self, interval, fn):
            armed.append(interval)
            self.daemon = False
            self.name = ""

        def start(self):
            assert self.daemon is True  # must never hold the interpreter open

    monkeypatch.setattr(w.os, "kill", lambda pid, sig: sent.append((pid, sig)))
    monkeypatch.setattr(w.threading, "Timer", _Timer)
    monkeypatch.setenv("AGNES_WORKER_DRAIN_TIMEOUT_S", "45")
    w.trigger_self_restart()
    assert sent == [(w.os.getpid(), w.signal.SIGTERM)]
    assert armed == [60.0]


# ---------------------------------------------------------------------------
# The scheduler's poll
# ---------------------------------------------------------------------------


@pytest.fixture
def sched(monkeypatch):
    import services.scheduler.__main__ as sched

    acks: list[tuple[int, str]] = []
    monkeypatch.setattr(sched, "_ack_restart", lambda rid, outcome: acks.append((rid, outcome)))
    monkeypatch.setattr(sched, "_test_acks", acks, raising=False)
    return sched


def test_scheduler_first_poll_only_sets_the_baseline(sched, monkeypatch):
    monkeypatch.setattr(sched, "_poll_restart_signal", lambda after: (9, {"id": 9}))
    assert sched._check_restart(None) == (9, False)
    assert sched._test_acks == []


def test_scheduler_restarts_on_a_pending_request(sched, monkeypatch):
    monkeypatch.setattr(sched, "_poll_restart_signal", lambda after: (12, {"id": 12, "requested_by": "admin1"}))
    monkeypatch.setattr(sched, "supervisor_detected", lambda: True)
    assert sched._check_restart(9) == (12, True)
    assert sched._test_acks == [(12, "restarting")]


def test_scheduler_declines_when_unsupervised(sched, monkeypatch):
    monkeypatch.setattr(sched, "_poll_restart_signal", lambda after: (12, {"id": 12}))
    monkeypatch.setattr(sched, "supervisor_detected", lambda: False)
    # The baseline moves past the request so it is acked only once.
    assert sched._check_restart(9) == (12, False)
    assert sched._test_acks == [(12, "skipped_unsupervised")]


def test_scheduler_nothing_pending(sched, monkeypatch):
    monkeypatch.setattr(sched, "_poll_restart_signal", lambda after: (12, None))
    assert sched._check_restart(12) == (12, False)


@pytest.mark.parametrize("status", [404, 501])
def test_scheduler_signal_unsupported(sched, monkeypatch, status):
    import httpx

    monkeypatch.setattr(sched.httpx, "get", lambda *a, **k: httpx.Response(status, json={}))
    with pytest.raises(sched._RestartSignalUnsupported):
        sched._poll_restart_signal(0)


def test_scheduler_signal_sends_target_and_baseline(sched, monkeypatch):
    import httpx

    seen: dict = {}

    def _get(url, params, headers, timeout):
        seen.update(url=url, params=params)
        return httpx.Response(200, json={"latest_id": 4, "pending": None}, request=httpx.Request("GET", url))

    monkeypatch.setattr(sched.httpx, "get", _get)
    assert sched._poll_restart_signal(3) == (4, None)
    assert seen["url"].endswith("/api/admin/processes/restart-signal")
    assert seen["params"] == {"target": "scheduler", "after": 3}


def test_scheduler_drain_records_calls_still_in_flight(sched, monkeypatch):
    persisted: list[dict] = []
    monkeypatch.setattr(sched, "_persist_last_run", lambda lr: persisted.append(dict(lr)))
    in_flight = {"verification"}
    last_run: dict = {"verification": "2026-09-28T00:00:00+00:00", "health-check": None}
    remaining = sched._drain_for_restart(
        in_flight,
        threading.Lock(),
        {"verification": "2026-09-29T10:00:00+00:00"},
        last_run,
        budget_s=0.05,
        poll_s=0.01,
    )
    assert remaining == ["verification"]
    assert last_run["verification"] == "2026-09-29T10:00:00+00:00"
    assert persisted and persisted[-1]["verification"] == "2026-09-29T10:00:00+00:00"


def test_scheduler_drain_returns_early_when_idle(sched, monkeypatch):
    monkeypatch.setattr(sched, "_persist_last_run", lambda lr: pytest.fail("nothing to persist"))
    assert sched._drain_for_restart(set(), threading.Lock(), {}, {}, budget_s=5, poll_s=0.01) == []


# ---------------------------------------------------------------------------
# Admin API — gate and behaviour (fake repository; the real one is PG-only)
# ---------------------------------------------------------------------------


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_non_admin_is_refused(seeded_app):
    client: TestClient = seeded_app["client"]
    r = client.post(
        "/api/admin/processes/restart", json={"target": "scheduler"}, headers=_auth(seeded_app["analyst_token"])
    )
    assert r.status_code == 403


def test_duckdb_backend_answers_typed_501(seeded_app):
    client: TestClient = seeded_app["client"]
    for method, path, body in (
        ("post", "/api/admin/processes/restart", {"target": "scheduler"}),
        ("get", "/api/admin/processes/restarts", None),
        ("get", "/api/admin/processes/restart-signal?target=scheduler", None),
    ):
        kwargs = {"headers": _auth(seeded_app["admin_token"])}
        if body is not None:
            kwargs["json"] = body
        r = getattr(client, method)(path, **kwargs)
        assert r.status_code == 501, (path, r.text)
        assert r.json()["error"] == "requires_postgres_backend"


class _ApiRepo:
    def __init__(self):
        self.created: list[dict] = []
        self.refuse_for = 0
        self.acked: list[tuple[int, dict]] = []

    def create(self, *, target, lane, requested_by, cooldown_seconds):
        if self.refuse_for:
            return None, self.refuse_for
        row = {
            "id": len(self.created) + 1,
            "target": target,
            "lane": lane,
            "requested_by": requested_by,
            "requested_at": "2026-09-29T10:00:00+00:00",
            "acks": [],
        }
        self.created.append(row)
        return row, 0

    def list_recent(self, *, limit):
        return list(reversed(self.created))[:limit]

    def latest_id(self):
        return len(self.created)

    def latest_for_target(self, target, *, after_id=0):
        rows = [r for r in self.created if r["target"] == target and r["id"] > after_id]
        return rows[-1] if rows else None

    def ack(self, request_id, entry):
        if request_id > len(self.created):
            return False
        self.acked.append((request_id, entry))
        return True


@pytest.fixture
def api(seeded_app, monkeypatch):
    repo = _ApiRepo()
    monkeypatch.setattr("app.api.admin_processes.use_pg", lambda: True)
    monkeypatch.setattr("app.api.admin_processes.process_restart_requests_repo", lambda: repo)
    audit: list[dict] = []
    monkeypatch.setattr("app.api.admin_processes.log_safe", lambda **kw: audit.append(kw))
    return seeded_app["client"], _auth(seeded_app["admin_token"]), repo, audit


def test_request_is_recorded_and_audited(api):
    client, headers, repo, audit = api
    r = client.post("/api/admin/processes/restart", json={"target": "scheduler"}, headers=headers)
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["request"]["target"] == "scheduler"
    assert body["affects_serving_process"] is False
    assert repo.created[0]["requested_by"] == "admin1"
    assert audit[0]["action"] == "process.restart.request"
    assert audit[0]["params"] == {
        "target": "scheduler",
        "lane": None,
        "request_id": 1,
        "affects_serving_process": False,
    }


def test_worker_restart_on_single_process_says_it_affects_this_process(api):
    client, headers, _repo, _audit = api
    r = client.post("/api/admin/processes/restart", json={"target": "worker"}, headers=headers)
    assert r.status_code == 202
    assert r.json()["affects_serving_process"] is True


def test_lane_needs_worker_target(api):
    client, headers, repo, _audit = api
    r = client.post("/api/admin/processes/restart", json={"target": "api", "lane": "heavy"}, headers=headers)
    assert r.status_code == 400
    assert repo.created == []
    r = client.post("/api/admin/processes/restart", json={"target": "worker", "lane": "bogus"}, headers=headers)
    assert r.status_code == 422


def test_unknown_target_is_refused(api):
    client, headers, _repo, _audit = api
    r = client.post("/api/admin/processes/restart", json={"target": "postgres"}, headers=headers)
    assert r.status_code == 422


def test_cooldown_is_429_with_retry_after(api):
    client, headers, repo, audit = api
    repo.refuse_for = 77
    r = client.post("/api/admin/processes/restart", json={"target": "scheduler"}, headers=headers)
    assert r.status_code == 429
    assert r.headers["Retry-After"] == "77"
    assert r.json()["detail"]["error"] == "restart_cooldown"
    assert r.json()["detail"]["retry_after_seconds"] == 77
    assert audit == []


def test_list_signal_and_ack(api):
    client, headers, repo, _audit = api
    client.post("/api/admin/processes/restart", json={"target": "scheduler"}, headers=headers)

    r = client.get("/api/admin/processes/restarts", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert [x["id"] for x in body["requests"]] == [1]
    assert body["this_process"]["all_in_one"] is True
    assert body["targets"] == list(pr.TARGETS)

    r = client.get("/api/admin/processes/restart-signal", params={"target": "scheduler", "after": 0}, headers=headers)
    assert r.json()["pending"]["id"] == 1
    r = client.get("/api/admin/processes/restart-signal", params={"target": "scheduler", "after": 1}, headers=headers)
    assert r.json() == {"latest_id": 1, "pending": None}

    r = client.post(
        "/api/admin/processes/restarts/1/ack",
        json={"process_id": "sched\x00:1", "roles": ["scheduler"], "outcome": "restarting"},
        headers=headers,
    )
    assert r.status_code == 200
    assert repo.acked == [(1, {"process_id": "sched:1", "roles": ["scheduler"], "lanes": [], "outcome": "restarting"})]

    r = client.post(
        "/api/admin/processes/restarts/99/ack",
        json={"process_id": "sched:1", "outcome": "restarting"},
        headers=headers,
    )
    assert r.status_code == 404
    r = client.post(
        "/api/admin/processes/restarts/1/ack",
        json={"process_id": "sched:1", "outcome": "exploded"},
        headers=headers,
    )
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# /admin/server-config: which processes a restart-effect save needs bounced
# ---------------------------------------------------------------------------


def test_every_restart_section_names_its_processes():
    from app.api import admin

    from app.switches import SWITCHES

    restart_sections = {s for s, effect in admin._SECTION_BASELINE_EFFECT.items() if effect == "restart"}
    # A live section can still report `restart` through a switch under it.
    restart_sections |= {
        sw.config_keys[0] for sw in SWITCHES if sw.editable and sw.config_keys and sw.effect == "restart"
    }
    restart_sections |= {path[0] for path, effect in admin._KEY_EFFECT.items() if effect == "restart"}
    missing = restart_sections - set(admin._SECTION_RESTART_TARGETS)
    assert not missing, f"classify which processes {sorted(missing)} need restarted in _SECTION_RESTART_TARGETS"
    for targets in admin._SECTION_RESTART_TARGETS.values():
        assert set(targets) <= set(pr.TARGETS)


def test_restart_targets_only_for_restart_effect():
    from app.api.admin import _restart_targets

    assert _restart_targets({"data_source": "restart", "theme": "live"}) == ["scheduler", "worker"]
    assert _restart_targets({"data_source": "live"}) == []
    assert _restart_targets({"chat": "restart", "data_source": "restart"}) == ["scheduler", "worker", "api", "gateway"]
    assert _restart_targets({"telegram": "restart"}) == []
    # Rows the scheduler re-derives every minute (#2855) offer no restart.
    assert _restart_targets({"acl_sync": "restart", "session_analysis": "restart"}) == []


def test_backstop_exits_non_zero(monkeypatch):
    """Non-zero so an `on-failure` restart policy restarts it too."""
    from app import process_restart_watch as w

    codes: list[int] = []
    monkeypatch.setattr(w.os, "_exit", lambda code: codes.append(code))
    w._hard_exit()
    assert codes == [pr.RESTART_EXIT_CODE] and pr.RESTART_EXIT_CODE != 0


# ---------------------------------------------------------------------------
# Scheduler: a request made while the app was unreachable at start
# ---------------------------------------------------------------------------


def test_scheduler_outage_honours_a_request_made_since_start(sched, monkeypatch):
    from datetime import UTC, datetime, timedelta

    started = datetime(2026, 9, 29, 10, 0, tzinfo=UTC)
    monkeypatch.setattr(sched, "_process_started_at", started)
    monkeypatch.setattr(sched, "supervisor_detected", lambda: True)
    fresh = {"id": 12, "acks": [], "requested_at": (started + timedelta(minutes=3)).isoformat()}
    monkeypatch.setattr(sched, "_poll_restart_signal", lambda after: (12, fresh))
    assert sched._check_restart(None) == (12, True)
    assert sched._test_acks == [(12, "restarting")]


@pytest.mark.parametrize(
    "pending",
    [
        # Already answered by some scheduler.
        {"id": 12, "acks": [{"process_id": "s:1"}], "requested_at": "2026-09-29T10:03:00+00:00"},
        # Older than this process (beyond the skew tolerance).
        {"id": 12, "acks": [], "requested_at": "2026-09-29T09:30:00+00:00"},
        None,
    ],
)
def test_scheduler_outage_ignores_satisfied_requests(sched, monkeypatch, pending):
    from datetime import UTC, datetime

    monkeypatch.setattr(sched, "_process_started_at", datetime(2026, 9, 29, 10, 0, tzinfo=UTC))
    monkeypatch.setattr(sched, "_poll_restart_signal", lambda after: (12, pending))
    assert sched._check_restart(None) == (12, False)
    assert sched._test_acks == []
