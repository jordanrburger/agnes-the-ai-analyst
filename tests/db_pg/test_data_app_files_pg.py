from __future__ import annotations

import threading
from pathlib import Path

import pytest

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.data_app_files_pg import DataAppFilesPgRepository

    return DataAppFilesPgRepository(pg_engine)


def _put(repo, path="a.png", app_id="app_1", size=10, max_files=100, max_total=10_000, **kw):
    return repo.upsert(
        app_id=app_id,
        path=path,
        content_type=kw.get("content_type", "image/png"),
        size_bytes=size,
        sha256=kw.get("sha256", "ab" * 32),
        uploaded_by=kw.get("uploaded_by", "u1"),
        max_files=max_files,
        max_total_bytes=max_total,
    )


def test_first_upsert_creates_and_reports_no_previous(repo):
    row, previous = _put(repo)
    assert previous is None
    assert row["path"] == "a.png"
    assert row["size_bytes"] == 10
    assert row["uploaded_at"] is not None


def test_second_upsert_overwrites_and_returns_the_previous_row(repo):
    first, _ = _put(repo, size=10, sha256="11" * 32)
    row, previous = _put(repo, size=20, sha256="22" * 32, uploaded_by="u2")
    assert previous["sha256"] == "11" * 32
    assert row["size_bytes"] == 20
    assert row["uploaded_by"] == "u2"
    assert row["uploaded_at"] == first["uploaded_at"]
    assert row["updated_at"] >= first["updated_at"]
    assert repo.totals("app_1") == {"count": 1, "total_bytes": 20}


def test_apps_are_isolated(repo):
    _put(repo, app_id="app_1")
    _put(repo, app_id="app_2", size=99)
    assert repo.get("app_1", "a.png")["size_bytes"] == 10
    assert repo.get("app_2", "a.png")["size_bytes"] == 99
    assert repo.totals("app_1")["count"] == 1
    assert sorted(repo.list_app_ids()) == ["app_1", "app_2"]


def test_count_quota_refuses_a_new_path_but_allows_an_overwrite(repo):
    from src.repositories.data_app_files_pg import FilesQuotaExceeded

    _put(repo, "a.png", max_files=2)
    _put(repo, "b.png", max_files=2)
    with pytest.raises(FilesQuotaExceeded) as exc:
        _put(repo, "c.png", max_files=2)
    assert exc.value.code == "files_quota_exceeded"
    assert exc.value.detail["quota"] == "files"
    _put(repo, "a.png", max_files=2, size=11)
    assert repo.get("app_1", "c.png") is None


def test_byte_quota_is_net_of_the_row_being_replaced(repo):
    from src.repositories.data_app_files_pg import FilesQuotaExceeded

    _put(repo, "a.png", size=60, max_total=100)
    with pytest.raises(FilesQuotaExceeded) as exc:
        _put(repo, "b.png", size=50, max_total=100)
    assert exc.value.detail["quota"] == "bytes"
    _put(repo, "a.png", size=100, max_total=100)
    assert repo.totals("app_1")["total_bytes"] == 100


def test_concurrent_uploads_cannot_overshoot_the_count_quota(repo):
    from src.repositories.data_app_files_pg import FilesQuotaExceeded

    outcomes: list[str] = []
    lock = threading.Lock()

    def worker(i: int) -> None:
        try:
            _put(repo, f"f{i}.png", max_files=3)
            result = "ok"
        except FilesQuotaExceeded:
            result = "refused"
        with lock:
            outcomes.append(result)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes.count("ok") == 3
    assert repo.totals("app_1")["count"] == 3


def test_path_lock_blocks_a_second_acquirer_until_the_first_releases(repo):
    holder_acquired = threading.Event()
    release_holder = threading.Event()
    second_acquired = threading.Event()

    def holder() -> None:
        with repo.path_lock("app_1", "shared.png"):
            holder_acquired.set()
            release_holder.wait(timeout=5)

    def second() -> None:
        with repo.path_lock("app_1", "shared.png"):
            second_acquired.set()

    t1 = threading.Thread(target=holder)
    t1.start()
    assert holder_acquired.wait(timeout=5)

    t2 = threading.Thread(target=second)
    t2.start()
    t2.join(timeout=0.2)
    assert not second_acquired.is_set()

    release_holder.set()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert second_acquired.is_set()


def test_list_prefix_is_a_folder_match_and_escapes_like_wildcards(repo):
    for path in ("img/a.png", "img/sub/b.png", "imgx/c.png", "i_g/d.png", "iXg/e.png", "img.png"):
        _put(repo, path)
    assert [r["path"] for r in repo.list_for_app("app_1", prefix="img")] == ["img/a.png", "img/sub/b.png"]
    assert [r["path"] for r in repo.list_for_app("app_1", prefix="i_g")] == ["i_g/d.png"]
    assert len(repo.list_for_app("app_1")) == 6
    assert len(repo.list_for_app("app_1", limit=2)) == 2


def test_restore_puts_the_previous_values_back(repo):
    before, _ = _put(repo, size=10, sha256="11" * 32)
    _put(repo, size=30, sha256="33" * 32)
    repo.restore(before)
    assert repo.get("app_1", "a.png") == before


def test_delete_reports_whether_a_row_went(repo):
    _put(repo)
    assert repo.delete("app_1", "a.png") is True
    assert repo.delete("app_1", "a.png") is False
    assert repo.list_app_ids() == []
