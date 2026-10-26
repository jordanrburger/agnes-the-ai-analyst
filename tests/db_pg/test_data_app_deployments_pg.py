from __future__ import annotations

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

    from src.repositories.data_app_deployments_pg import DataAppDeploymentsPgRepository

    return DataAppDeploymentsPgRepository(pg_engine)


def _begin(repo, app_id="app_1", sha="a" * 40, keep=50, **kw):
    return repo.begin(
        app_id=app_id,
        sha=sha,
        mode=kw.get("mode", "prod"),
        ref=kw.get("ref", "main"),
        trigger=kw.get("trigger", "manual"),
        triggered_by=kw.get("triggered_by", "u@x"),
        rollback_of=kw.get("rollback_of"),
        keep=keep,
    )


def test_begin_inserts_a_deploying_row(repo):
    row = _begin(repo)
    assert row["state"] == "deploying"
    assert row["finished_at"] is None
    assert row["started_at"] is not None
    assert row["trigger"] == "manual"


def test_finish_records_outcome_log_and_deploy_check(repo):
    row = _begin(repo)
    done = repo.finish(row["id"], state="succeeded", sha="b" * 40, deploy_check={"status": "pass"}, log_tail="line\n")
    assert done["state"] == "succeeded"
    assert done["sha"] == "b" * 40
    assert done["finished_at"] is not None
    full = repo.get("app_1", row["id"])
    assert full["log_tail"] == "line\n"
    assert full["deploy_check"] == {"status": "pass"}


def test_finish_keeps_the_sha_when_none_is_given(repo):
    row = _begin(repo, sha="c" * 40)
    repo.finish(row["id"], state="failed", error="boom")
    full = repo.get("app_1", row["id"])
    assert full["sha"] == "c" * 40
    assert full["error"] == "boom"
    assert full["deploy_check"] is None


def test_a_new_success_supersedes_the_previous_one_of_the_same_mode_only(repo):
    first = _begin(repo, sha="1" * 40)
    repo.finish(first["id"], state="succeeded")
    dev = _begin(repo, mode="dev")
    repo.finish(dev["id"], state="succeeded")
    other_app = _begin(repo, app_id="app_2")
    repo.finish(other_app["id"], state="succeeded")
    second = _begin(repo, sha="2" * 40)
    repo.finish(second["id"], state="succeeded")
    states = {r["id"]: r["state"] for r in repo.list_for_app("app_1")}
    assert states[first["id"]] == "superseded"
    assert states[second["id"]] == "succeeded"
    assert states[dev["id"]] == "succeeded"
    assert repo.get("app_2", other_app["id"])["state"] == "succeeded"


def test_a_failure_does_not_supersede(repo):
    ok = _begin(repo)
    repo.finish(ok["id"], state="succeeded")
    bad = _begin(repo)
    repo.finish(bad["id"], state="failed", error="x")
    assert repo.get("app_1", ok["id"])["state"] == "succeeded"


def test_list_is_newest_first_limited_and_carries_no_log(repo):
    ids = [_begin(repo)["id"] for _ in range(4)]
    rows = repo.list_for_app("app_1", limit=3)
    assert [r["id"] for r in rows] == list(reversed(ids))[:3]
    assert "log_tail" not in rows[0]
    assert repo.latest("app_1")["id"] == ids[-1]


def test_begin_prunes_to_the_keep_limit_per_app(repo):
    for _ in range(5):
        _begin(repo, keep=3)
    _begin(repo, app_id="app_2", keep=3)
    assert len(repo.list_for_app("app_1", limit=100)) == 3
    assert len(repo.list_for_app("app_2", limit=100)) == 1


def test_get_is_scoped_to_the_app(repo):
    row = _begin(repo)
    assert repo.get("app_2", row["id"]) is None
    assert repo.get("app_1", "missing") is None


def test_delete_for_app_removes_only_that_apps_rows(repo):
    _begin(repo)
    _begin(repo)
    _begin(repo, app_id="app_2")
    assert repo.delete_for_app("app_1") == 2
    assert repo.list_for_app("app_1") == []
    assert len(repo.list_for_app("app_2")) == 1


def test_rollback_of_is_stored(repo):
    target = _begin(repo)
    row = _begin(repo, trigger="rollback", rollback_of=target["id"])
    assert row["rollback_of"] == target["id"]
