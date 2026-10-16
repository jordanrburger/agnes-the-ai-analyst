from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.coordination.memory import MemoryCoordinationBackend
from tests._wait import wait_until


def _new_corpus(slug: str) -> str:
    from src.repositories import file_corpora_repo

    return file_corpora_repo().create(name=slug, slug=slug, description=None, created_by="u1")


def _add_csv(corpus_id: str, tmp_path: Path, name: str) -> str:
    from src.repositories import corpus_files_repo

    path = tmp_path / name
    path.write_text(f"id,label\n1,{name}\n2,{name}\n", encoding="utf-8")
    return corpus_files_repo().add(
        corpus_id=corpus_id,
        filename=name,
        sha256="sha_" + name,
        file_type="csv",
        size_bytes=path.stat().st_size,
        storage_path=str(path),
    )


@pytest.fixture
def memory_coordination(monkeypatch):
    backend = MemoryCoordinationBackend()
    monkeypatch.setattr("src.ingest.collection_lock.coordination", lambda: backend)
    monkeypatch.setattr("src.ingest.collection_lock.POLL_INTERVAL_S", 0.01)
    return backend


@pytest.fixture
def advance_lock_clock(monkeypatch):
    import src.ingest.collection_lock as lock_mod

    offset = [0.0]
    monkeypatch.setattr(
        lock_mod, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + offset[0], sleep=time.sleep)
    )

    def advance(seconds: float) -> None:
        offset[0] += seconds

    return advance


def _run_concurrently(file_ids: list[str]) -> dict[str, str]:
    from src.ingest.runner import ingest_file

    results: dict[str, str] = {}
    errors: list[BaseException] = []
    start = threading.Barrier(len(file_ids))

    def worker(file_id: str) -> None:
        try:
            start.wait()
            results[file_id] = ingest_file(file_id)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(fid,)) for fid in file_ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert not errors
    return results


def test_concurrent_ingests_of_one_collection_serialize(e2e_env, tmp_path, monkeypatch, memory_coordination):
    from src.ingest import runner, tabular
    from src.ingest.collection_lock import master_view_answers
    from src.repositories import corpus_files_repo

    corpus_id = _new_corpus("ser-one")
    file_ids = [_add_csv(corpus_id, tmp_path, f"t{i}.csv") for i in range(3)]

    real = tabular.ingest_tabular
    real_acquire = memory_coordination.lease_acquire
    gauge = {"inside": 0, "peak": 0, "refused": 0}
    gauge_lock = threading.Lock()

    def counting_acquire(name, holder_id, *, ttl_s):
        acquired = real_acquire(name, holder_id, ttl_s=ttl_s)
        if not acquired:
            with gauge_lock:
                gauge["refused"] += 1
        return acquired

    monkeypatch.setattr(memory_coordination, "lease_acquire", counting_acquire)

    def tracked(*args, **kwargs):
        with gauge_lock:
            gauge["inside"] += 1
            gauge["peak"] = max(gauge["peak"], gauge["inside"])
        try:
            wait_until(lambda: gauge["refused"] >= len(file_ids) - 1, timeout=30)
            return real(*args, **kwargs)
        finally:
            with gauge_lock:
                gauge["inside"] -= 1

    monkeypatch.setattr(tabular, "ingest_tabular", tracked)

    results = _run_concurrently(file_ids)

    assert results == {fid: "indexed" for fid in file_ids}
    assert gauge["peak"] == 1
    for fid in file_ids:
        row = corpus_files_repo().get(fid)
        assert row["processing_status"] == "indexed"
        assert master_view_answers(row["processing_detail"]["derived_table_id"])


def test_ingests_of_different_collections_do_not_block_each_other(memory_coordination):
    from src.ingest.collection_lock import collection_ingest_lock

    with collection_ingest_lock("alpha"):
        entered = threading.Event()

        def other() -> None:
            with collection_ingest_lock("beta"):
                entered.set()

        t = threading.Thread(target=other)
        t.start()
        assert entered.wait(timeout=5)
        t.join(timeout=5)


def test_lock_is_released_after_a_failing_ingest(memory_coordination):
    from src.ingest.collection_lock import collection_ingest_lock

    with pytest.raises(ValueError), collection_ingest_lock("c1"):
        raise ValueError("boom")

    with collection_ingest_lock("c1"):
        assert memory_coordination.lease_owner("ingest:collection:c1") is not None
    assert memory_coordination.lease_owner("ingest:collection:c1") is None


def test_missing_view_after_rebuild_is_not_indexed(e2e_env, tmp_path, monkeypatch, memory_coordination):
    from src.ingest.runner import ingest_file, mark_reingest_requested
    from src.orchestrator import SyncOrchestrator
    from src.repositories import corpus_files_repo

    monkeypatch.setattr(SyncOrchestrator, "rebuild_source", lambda self, name: [])
    corpus_id = _new_corpus("ser-noview")
    file_id = _add_csv(corpus_id, tmp_path, "lost.csv")

    assert ingest_file(file_id) == "needs_review"
    row = corpus_files_repo().get(file_id)
    assert row["processing_status"] == "needs_review"
    assert row["processing_detail"]["reason"].startswith("table_view_unavailable")
    assert row["processing_detail"]["derived_table_id"]
    assert row["processing_detail"]["view_errors"]
    assert not row["processing_detail"].get("reingest_will_not_help")

    mark_reingest_requested(file_id, row["processing_detail"])
    assert ingest_file(file_id) == "needs_review"
    again = corpus_files_repo().get(file_id)["processing_detail"]
    assert again["reason"].startswith("table_view_unavailable")
    assert again["reingest_will_not_help"] is True


def test_failed_first_rebuild_is_retried_and_file_is_indexed(e2e_env, tmp_path, monkeypatch, memory_coordination):
    from src.ingest.collection_lock import master_view_answers
    from src.ingest.runner import ingest_file
    from src.orchestrator import SyncOrchestrator
    from src.repositories import corpus_files_repo

    real = SyncOrchestrator.rebuild_source
    calls: list[str] = []

    def flaky(self, name):
        calls.append(name)
        if len(calls) == 1:
            raise RuntimeError("Could not set lock on file")
        return real(self, name)

    monkeypatch.setattr(SyncOrchestrator, "rebuild_source", flaky)
    corpus_id = _new_corpus("ser-retry")
    file_id = _add_csv(corpus_id, tmp_path, "again.csv")

    assert ingest_file(file_id) == "indexed"
    assert len(calls) == 2
    row = corpus_files_repo().get(file_id)
    assert master_view_answers(row["processing_detail"]["derived_table_id"])


def test_a_lock_timeout_leaves_the_file_for_review_not_rejected(monkeypatch, tmp_path, memory_coordination):
    import src.ingest.collection_lock as lock_mod
    import src.ingest.runner as runner_mod
    from src.ingest import tabular as tabular_mod

    monkeypatch.setattr(lock_mod, "MAX_WAIT_S", 0.0)
    memory_coordination.lease_acquire(lock_mod._lock_name("c-busy"), "someone-else", ttl_s=60)
    statuses: list[tuple[str, dict]] = []

    class Repo:
        def get(self, file_id):
            return {
                "id": file_id,
                "corpus_id": "c-busy",
                "storage_path": str(tmp_path / "a.csv"),
                "file_type": "csv",
                "filename": "a.csv",
            }

        def set_status(self, file_id, *, status, detail=None):
            statuses.append((status, detail or {}))

    (tmp_path / "a.csv").write_text("x\n1\n")
    monkeypatch.setattr(runner_mod, "corpus_files_repo", lambda: Repo())
    monkeypatch.setattr(runner_mod, "file_corpora_repo", lambda: type("C", (), {"get": lambda self, cid: {}})())
    monkeypatch.setattr(
        tabular_mod, "ingest_tabular", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run"))
    )

    assert runner_mod.ingest_file("f-busy") == "needs_review"
    assert statuses[-1][0] == "needs_review"
    assert statuses[-1][1]["reason"].startswith("collection_ingest_busy")


def test_a_lease_lost_mid_ingest_leaves_the_file_for_review_not_indexed(monkeypatch, tmp_path, memory_coordination):
    import src.ingest.collection_lock as lock_mod
    import src.ingest.runner as runner_mod
    from src.ingest import tabular as tabular_mod

    monkeypatch.setattr(lock_mod, "RENEW_INTERVAL_S", 0.01)
    renewers: list[threading.Thread] = []

    def refused_renew(*a, **k):
        renewers.append(threading.current_thread())
        return False

    monkeypatch.setattr(memory_coordination, "lease_renew", refused_renew)
    statuses: list[tuple[str, dict]] = []

    class Repo:
        def get(self, file_id):
            return {
                "id": file_id,
                "corpus_id": "c-lost",
                "storage_path": str(tmp_path / "a.csv"),
                "file_type": "csv",
                "filename": "a.csv",
            }

        def set_status(self, file_id, *, status, detail=None):
            statuses.append((status, detail or {}))

    (tmp_path / "a.csv").write_text("x\n1\n")
    monkeypatch.setattr(runner_mod, "corpus_files_repo", lambda: Repo())
    monkeypatch.setattr(runner_mod, "file_corpora_repo", lambda: type("C", (), {"get": lambda self, cid: {}})())

    def slow_ingest(*args, **kwargs):
        wait_until(lambda: renewers and not renewers[0].is_alive())
        return "collection_c-lost_a_fid"

    monkeypatch.setattr(tabular_mod, "ingest_tabular", slow_ingest)
    monkeypatch.setattr(
        runner_mod,
        "ensure_master_views",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no rebuild after a lost lease")),
    )

    assert runner_mod.ingest_file("f-lost") == "needs_review"
    assert statuses[-1][0] == "needs_review"
    assert statuses[-1][1]["reason"].startswith("collection_lock_lost")


def test_a_view_probe_that_cannot_open_the_analytics_db_is_a_missing_view_not_an_error(monkeypatch):
    import src.db as db_mod
    from src.ingest.collection_lock import master_view_answers

    def boom():
        raise RuntimeError("analytics file is locked")

    monkeypatch.setattr(db_mod, "get_analytics_db_readonly", boom)
    assert master_view_answers("collection_x_t_abc") is False


def test_an_outage_longer_than_the_ttl_counts_as_a_lost_lease(
    monkeypatch, tmp_path, memory_coordination, advance_lock_clock
):
    import src.ingest.collection_lock as lock_mod
    import src.ingest.runner as runner_mod
    from src.ingest import tabular as tabular_mod
    from app.coordination.base import CoordinationUnavailable

    monkeypatch.setattr(lock_mod, "RENEW_INTERVAL_S", 0.01)
    failed_renews: list[int] = []

    def unavailable(*a, **k):
        failed_renews.append(1)
        raise CoordinationUnavailable("redis is down")

    monkeypatch.setattr(memory_coordination, "lease_renew", unavailable)
    statuses: list[tuple[str, dict]] = []

    class Repo:
        def get(self, file_id):
            return {
                "id": file_id,
                "corpus_id": "c-outage",
                "storage_path": str(tmp_path / "a.csv"),
                "file_type": "csv",
                "filename": "a.csv",
            }

        def set_status(self, file_id, *, status, detail=None):
            statuses.append((status, detail or {}))

    (tmp_path / "a.csv").write_text("x\n1\n")
    monkeypatch.setattr(runner_mod, "corpus_files_repo", lambda: Repo())
    monkeypatch.setattr(runner_mod, "file_corpora_repo", lambda: type("C", (), {"get": lambda self, cid: {}})())

    def slow_ingest(*args, **kwargs):
        wait_until(lambda: len(failed_renews) >= 2)
        advance_lock_clock(lock_mod.LOCK_TTL_S + 1)
        return "collection_c-outage_a_fid"

    monkeypatch.setattr(tabular_mod, "ingest_tabular", slow_ingest)
    monkeypatch.setattr(
        runner_mod,
        "ensure_master_views",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no rebuild after an expired lease")),
    )

    assert runner_mod.ingest_file("f-outage") == "needs_review"
    assert statuses[-1][1]["reason"].startswith("collection_lock_lost")


def test_a_renewed_lease_stays_held_past_the_original_ttl(monkeypatch, memory_coordination, advance_lock_clock):
    import src.ingest.collection_lock as lock_mod

    monkeypatch.setattr(lock_mod, "RENEW_INTERVAL_S", 0.01)
    real_renew = memory_coordination.lease_renew
    renewals: list[bool] = []

    def counting_renew(*a, **k):
        renewed = real_renew(*a, **k)
        renewals.append(renewed)
        return renewed

    monkeypatch.setattr(memory_coordination, "lease_renew", counting_renew)
    with lock_mod.collection_ingest_lock("c-renewed") as lock:
        for _ in range(2):
            advance_lock_clock(lock_mod.LOCK_TTL_S * 0.75)
            seen = len(renewals)
            wait_until(lambda seen=seen: len(renewals) >= seen + 2)
        assert all(renewals)
        lock.ensure_held()
