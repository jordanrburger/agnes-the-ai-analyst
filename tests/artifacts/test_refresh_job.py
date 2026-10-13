"""The ``artifacts-refresh`` worker kind (Task 4, spec §2.1/§2.3).

Generation fencing itself (a superseded run writes nothing) is
``LiveDataService.refresh_shared``'s job and already covered end-to-end by
``tests/artifacts/test_live_data.py``. What THIS file covers is the worker
wiring on top of it: the kind is registered on the LIGHT lane,
``enqueue_refresh`` dedupes a queued/running job, and the handler's
coordination lease + not-found/trashed skip.
"""

from __future__ import annotations

from app.coordination.memory import MemoryCoordinationBackend
from app.worker.kinds import _run_artifacts_refresh, register_all_kinds
from app.worker.registry import JOB_KINDS, LIGHT_LANE


def test_artifacts_refresh_is_registered_on_the_light_lane():
    JOB_KINDS.clear()
    register_all_kinds()
    kind = JOB_KINDS["artifacts-refresh"]
    assert kind.lane is LIGHT_LANE
    assert kind.handler is _run_artifacts_refresh


def test_handler_skips_when_lease_already_held(monkeypatch):
    backend = MemoryCoordinationBackend()
    backend.lease_acquire("artifacts-refresh:p1", "someone-else", ttl_s=300)
    monkeypatch.setattr("app.coordination.factory.coordination", lambda: backend)

    calls: list[str] = []
    monkeypatch.setattr(
        "src.repositories.artifacts_repo",
        lambda: (_ for _ in ()).throw(AssertionError("should not resolve repo when lease is held")),
    )

    out = _run_artifacts_refresh({"artifact_id": "p1", "requested_by": "u1", "generation": 1})
    assert out == {"skipped": "lock_held"}
    assert calls == []


def test_handler_runs_refresh_shared_and_releases_the_lease(monkeypatch):
    backend = MemoryCoordinationBackend()
    monkeypatch.setattr("app.coordination.factory.coordination", lambda: backend)

    artifact = {"id": "p1", "status": "draft", "data_mode": "shared"}

    class _Repo:
        def get(self, artifact_id):
            assert artifact_id == "p1"
            return artifact

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo())

    class _FakeLiveData:
        def __init__(self):
            self.calls = []

        def refresh_shared(self, pub, *, actor_user_id, by_principal=False, only=None, auto=False):
            self.calls.append((pub["id"], actor_user_id, by_principal))
            return {"generation": 2, "refreshed": True}

    fake = _FakeLiveData()
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: fake)

    out = _run_artifacts_refresh({"artifact_id": "p1", "requested_by": "u1", "generation": 2})
    assert out == {"generation": 2, "refreshed": True}
    assert fake.calls == [("p1", "u1", False)]
    # A principal-requested job says so, so the run exports no identity.
    _run_artifacts_refresh({"artifact_id": "p1", "requested_by": "u1", "requested_by_principal": True, "generation": 3})
    assert fake.calls[-1] == ("p1", "u1", True)
    # The lease was released — a second call can acquire it again.
    assert backend.lease_acquire("artifacts-refresh:p1", "someone-else", ttl_s=10) is True


def test_handler_queues_a_successor_when_the_head_moved_under_the_run(monkeypatch):
    backend = MemoryCoordinationBackend()
    monkeypatch.setattr("app.coordination.factory.coordination", lambda: backend)

    mode = {"value": "shared"}

    class _Repo:
        def get(self, artifact_id):
            return {"id": "p1", "status": "draft", "data_mode": mode["value"]}

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo())
    queued = []

    class _FakeLiveData:
        def refresh_shared(self, pub, **_kw):
            return {"refreshed": False, "superseded": True, "head_moved_to": 4}

        def enqueue_initial_run(self, artifact, actor, **kw):
            if artifact.get("data_mode") != "shared":
                return None
            queued.append((artifact["id"], actor, kw))

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: _FakeLiveData())
    _run_artifacts_refresh({"artifact_id": "p1", "requested_by": "u1", "requested_by_principal": True})
    assert queued == [("p1", "u1", {"by_principal": True, "for_head": 4})]
    mode["value"] = "viewer"
    _run_artifacts_refresh({"artifact_id": "p1", "requested_by": "u1"})
    assert len(queued) == 1


def test_the_lease_covers_the_whole_sequential_query_budget(monkeypatch):
    """PR #2744 review: a fixed 300 s lease lapsed long before a full
    manifest could legally finish (50 queries x the per-query timeout)."""
    from app.worker.kinds import _ARTIFACTS_REFRESH_LEASE_MARGIN_S, _artifacts_refresh_lease_ttl_s
    from src.artifacts.queries import MAX_QUERIES

    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: {"query_timeout_s": 90})
    assert _artifacts_refresh_lease_ttl_s() == MAX_QUERIES * 90 + _ARTIFACTS_REFRESH_LEASE_MARGIN_S
    assert _artifacts_refresh_lease_ttl_s() > MAX_QUERIES * 90


def test_the_handler_acquires_the_lease_with_the_computed_ttl(monkeypatch):
    backend = MemoryCoordinationBackend()
    seen: list[int] = []
    real_acquire = backend.lease_acquire

    def _acquire(name, holder, *, ttl_s):
        seen.append(ttl_s)
        return real_acquire(name, holder, ttl_s=ttl_s)

    monkeypatch.setattr(backend, "lease_acquire", _acquire)
    monkeypatch.setattr("app.coordination.factory.coordination", lambda: backend)
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: {"query_timeout_s": 60})
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: type("_R", (), {"get": lambda self, _id: None})())

    _run_artifacts_refresh({"artifact_id": "p1", "requested_by": "u1", "generation": 2})
    assert seen and seen[0] >= 50 * 60


# -- enqueue_refresh dedup (real Postgres jobs table) -----------------------


def _upgrade(pg_engine) -> None:
    from pathlib import Path

    from alembic.config import Config

    from tests.db_pg._schema_replay import migrate_to_head

    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)


def test_enqueue_refresh_dedupes_a_queued_job(pg_engine, monkeypatch):
    _upgrade(pg_engine)
    from src.repositories.artifact_data_pg import ArtifactDataPgRepository
    from src.repositories.jobs_pg import JobsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    jobs = JobsPgRepository(pg_engine)
    data_repo = ArtifactDataPgRepository(pg_engine)
    pub_repo = ArtifactsPgRepository(pg_engine)

    from src.artifacts.live_data import LiveDataService

    live = LiveDataService(
        repo=pub_repo,
        data_repo=data_repo,
        store=None,
        runner=None,
        cache=None,
        limits={},
        jobs_repo=jobs,
    )

    job_id_1 = live.enqueue_refresh("pub-1", "u1")
    job_id_2 = live.enqueue_refresh("pub-1", "u1")
    assert job_id_1 == job_id_2
