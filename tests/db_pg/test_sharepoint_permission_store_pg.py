from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.repositories import sharepoint_acl_repo
from src.sharepoint_access.store_types import (
    AclSetRead,
    Exclusion,
    FileBinding,
    LeaseLost,
    Principal,
    WalkResult,
)
from tests.db_pg.test_graph_audience import (  # noqa: F401
    _seed_collection,
    _seed_corpus_file,
    _seed_uploader,
    pg_env,
)

CONN, DRIVE, SITE = "conn1", "b!drive", "host,site,web"
ALICE = Principal("entra_user", "alice")
BOB = Principal("entra_user", "bob")
GROUP = Principal("sp_site_group", f"{SITE}|5")


@pytest.fixture
def repo(pg_env):  # noqa: F811
    _seed_uploader("uploader1")
    _seed_collection(collection_id="col_a", created_by="uploader1")
    _seed_corpus_file(corpus_id="col_a", file_id="f_root")
    _seed_corpus_file(corpus_id="col_a", file_id="f_unique")
    r = sharepoint_acl_repo()
    r.ensure_drive(CONN, DRIVE, SITE, "https://tenant.sharepoint.com/sites/x")
    return r


def _result(*sets: AclSetRead, bindings: tuple[FileBinding, ...] = ()) -> WalkResult:
    return WalkResult(site_id=SITE, sets=sets, bindings=bindings, content_cursor="c", acl_cursor="a")


def _rows(engine, sql: str) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text(sql))]


def test_child_set_committed_with_parent_and_bindings(repo, pg_env):  # noqa: F811
    epoch = repo.acquire_drive_lease(CONN, DRIVE)
    report = repo.commit_walk(
        CONN,
        DRIVE,
        epoch,
        _result(
            AclSetRead("unique", "root", frozenset({BOB})),
            AclSetRead("root", None, frozenset({ALICE, GROUP})),
            bindings=(FileBinding("f_root", "i1", "root"), FileBinding("f_unique", "i2", "unique")),
        ),
    )
    assert report.sets_total == 2 and report.bound == 2 and len(report.changed) == 2
    assert _rows(
        pg_env,
        "SELECT c.root_item_id, p.root_item_id FROM sp_acl_sets c LEFT JOIN sp_acl_sets p "
        "ON p.id = c.parent_acl_set_id ORDER BY c.root_item_id",
    ) == [("root", None), ("unique", "root")]
    assert _rows(
        pg_env,
        "SELECT b.corpus_file_id, s.root_item_id, b.binding_state FROM sp_file_bindings b "
        "JOIN sp_acl_sets s ON s.id = b.acl_set_id ORDER BY 1",
    ) == [("f_root", "root", "verified"), ("f_unique", "unique", "verified")]
    assert _rows(pg_env, "SELECT delta_status, acl_cursor, binding_version FROM sp_drives") == [("ok", "a", 1)]


def test_version_bumps_only_when_content_changes(repo, pg_env):  # noqa: F811
    root = AclSetRead("root", None, frozenset({ALICE, BOB}))
    repo.commit_walk(CONN, DRIVE, repo.acquire_drive_lease(CONN, DRIVE), _result(root))
    same = repo.commit_walk(CONN, DRIVE, repo.acquire_drive_lease(CONN, DRIVE), _result(root))
    assert same.changed == ()
    redeemed = Exclusion("perm1", "link", None, "redeemed_link", "organization", ("carol",))
    changed = repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_drive_lease(CONN, DRIVE),
        _result(AclSetRead("root", None, frozenset({ALICE}), (redeemed,))),
    )
    assert [c.version for c in changed.changed] == [2]
    assert _rows(pg_env, "SELECT version, principal_ref FROM sp_acl_set_principals") == [(2, "alice")]
    assert repo.exclusion_counts(CONN)["redeemed_link_redeemers"] == 1


def test_failed_read_keeps_complete_version(repo, pg_env):  # noqa: F811
    repo.commit_walk(
        CONN, DRIVE, repo.acquire_drive_lease(CONN, DRIVE), _result(AclSetRead("root", None, frozenset({ALICE})))
    )
    before = _rows(pg_env, "SELECT fetched_at FROM sp_acl_sets")
    repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_drive_lease(CONN, DRIVE),
        _result(AclSetRead("root", None, failed=True, error="429"), AclSetRead("new", "root", failed=True)),
    )
    assert _rows(pg_env, "SELECT fetched_at FROM sp_acl_sets WHERE root_item_id = 'root'") == before
    assert _rows(pg_env, "SELECT root_item_id, status, version, last_attempt_status FROM sp_acl_sets ORDER BY 1") == [
        ("new", "partial", 0, "failed"),
        ("root", "ok", 1, "failed"),
    ]
    assert _rows(pg_env, "SELECT principal_ref FROM sp_acl_set_principals") == [("alice",)]


def test_stale_epoch_writes_nothing(repo, pg_env):  # noqa: F811
    stale = repo.acquire_drive_lease(CONN, DRIVE)
    current = repo.acquire_drive_lease(CONN, DRIVE)
    with pytest.raises(LeaseLost):
        repo.commit_walk(CONN, DRIVE, stale, _result(AclSetRead("root", None, frozenset({ALICE}))))
    assert repo.fail_walk(CONN, DRIVE, stale, "late") is False
    assert _rows(pg_env, "SELECT count(*) FROM sp_acl_sets") == [(0,)]
    assert _rows(pg_env, "SELECT delta_status, lease_epoch FROM sp_drives") == [("running", current)]


def test_unlisted_binding_becomes_unverified(repo, pg_env):  # noqa: F811
    root = AclSetRead("root", None, frozenset({ALICE}))
    repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_drive_lease(CONN, DRIVE),
        _result(root, bindings=(FileBinding("f_root", "i1", "root"), FileBinding("f_unique", "i2", "root"))),
    )
    report = repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_drive_lease(CONN, DRIVE),
        _result(root, bindings=(FileBinding("f_root", "i1", "root"),)),
    )
    assert report.unverified == 1
    assert repo.binding_counts(CONN) == {DRIVE: {"verified": 1, "unverified": 1}}
