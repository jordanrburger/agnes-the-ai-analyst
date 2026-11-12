from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.repositories import sharepoint_acl_repo, sharepoint_drive_sync_repo
from src.sharepoint_access.store_types import (
    AclPageEffects,
    AclSetRead,
    Exclusion,
    FileBinding,
    FileMove,
    FolderParent,
    LeaseLost,
    Principal,
    Stream,
    UnverifiedBinding,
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


def _result(
    *sets: AclSetRead, bindings: tuple[FileBinding, ...] = (), folders: tuple[FolderParent, ...] = ()
) -> WalkResult:
    return WalkResult(site_id=SITE, sets=sets, bindings=bindings, content_cursor="c", acl_cursor="a", folders=folders)


def _rows(engine, sql: str) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text(sql))]


def test_child_set_committed_with_parent_and_bindings(repo, pg_env):  # noqa: F811
    epoch = repo.acquire_walk_lease(CONN, DRIVE)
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
    repo.commit_walk(CONN, DRIVE, repo.acquire_walk_lease(CONN, DRIVE), _result(root))
    same = repo.commit_walk(CONN, DRIVE, repo.acquire_walk_lease(CONN, DRIVE), _result(root))
    assert same.changed == ()
    redeemed = Exclusion("perm1", "link", None, "redeemed_link", "organization", ("carol",))
    changed = repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_walk_lease(CONN, DRIVE),
        _result(AclSetRead("root", None, frozenset({ALICE}), (redeemed,))),
    )
    assert [c.version for c in changed.changed] == [2]
    assert _rows(pg_env, "SELECT version, principal_ref FROM sp_acl_set_principals") == [(2, "alice")]
    assert repo.exclusion_counts(CONN)["redeemed_link_redeemers"] == 1


def test_failed_read_keeps_complete_version(repo, pg_env):  # noqa: F811
    repo.commit_walk(
        CONN, DRIVE, repo.acquire_walk_lease(CONN, DRIVE), _result(AclSetRead("root", None, frozenset({ALICE})))
    )
    before = _rows(pg_env, "SELECT fetched_at FROM sp_acl_sets")
    repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_walk_lease(CONN, DRIVE),
        _result(AclSetRead("root", None, failed=True, error="429"), AclSetRead("new", "root", failed=True)),
    )
    assert _rows(pg_env, "SELECT fetched_at FROM sp_acl_sets WHERE root_item_id = 'root'") == before
    assert _rows(pg_env, "SELECT root_item_id, status, version, last_attempt_status FROM sp_acl_sets ORDER BY 1") == [
        ("new", "partial", 0, "failed"),
        ("root", "ok", 1, "failed"),
    ]
    assert _rows(pg_env, "SELECT principal_ref FROM sp_acl_set_principals") == [("alice",)]


def test_stale_epoch_writes_nothing(repo, pg_env):  # noqa: F811
    stale = repo.acquire_walk_lease(CONN, DRIVE)
    current = repo.acquire_walk_lease(CONN, DRIVE)
    with pytest.raises(LeaseLost):
        repo.commit_walk(CONN, DRIVE, stale, _result(AclSetRead("root", None, frozenset({ALICE}))))
    assert repo.fail_walk(CONN, DRIVE, stale, "late") is False
    assert _rows(pg_env, "SELECT count(*) FROM sp_acl_sets") == [(0,)]
    assert _rows(pg_env, "SELECT delta_status, walk_epoch FROM sp_drives") == [("never", current)]


def test_unlisted_binding_becomes_unverified(repo, pg_env):  # noqa: F811
    root = AclSetRead("root", None, frozenset({ALICE}))
    repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_walk_lease(CONN, DRIVE),
        _result(root, bindings=(FileBinding("f_root", "i1", "root"), FileBinding("f_unique", "i2", "root"))),
    )
    report = repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_walk_lease(CONN, DRIVE),
        _result(root, bindings=(FileBinding("f_root", "i1", "root"),)),
    )
    assert report.unverified == 1
    assert repo.binding_counts(CONN) == {DRIVE: {"verified": 1, "unverified": 1}}


TREE = (
    FolderParent("root", None),
    FolderParent("a", "root"),
    FolderParent("b", "a"),
    FolderParent("c", "b"),
)


@pytest.fixture
def walked(repo, pg_env):  # noqa: F811
    _seed_corpus_file(corpus_id="col_a", file_id="f_deep")
    repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_walk_lease(CONN, DRIVE),
        _result(
            AclSetRead("root", None, frozenset({ALICE})),
            AclSetRead("a", "root", frozenset({BOB})),
            AclSetRead("c", "a", frozenset({GROUP})),
            bindings=(
                FileBinding("f_root", "i1", "root", "root"),
                FileBinding("f_unique", "i2", "a", "a"),
                FileBinding("f_deep", "i3", "c", "c"),
            ),
            folders=TREE,
        ),
    )
    return repo


def test_second_stream_acquire_fences_the_first(walked, pg_env):  # noqa: F811
    sync = sharepoint_drive_sync_repo()
    first = sync.acquire_stream(CONN, DRIVE, Stream.ACL)
    second = sync.acquire_stream(CONN, DRIVE, Stream.ACL)
    with pytest.raises(LeaseLost):
        walked.commit_acl_page(CONN, DRIVE, first, AclPageEffects(removed_roots=("a",)), "stale")
    assert _rows(pg_env, "SELECT count(*) FROM sp_acl_sets WHERE root_item_id = 'a'") == [(1,)]
    walked.commit_acl_page(CONN, DRIVE, second, AclPageEffects(), "fresh")
    assert _rows(pg_env, "SELECT acl_cursor FROM sp_drives") == [("fresh",)]
    content = sync.acquire_stream(CONN, DRIVE, Stream.CONTENT)
    assert content == 1 and sync.acquire_stream(CONN, DRIVE, Stream.ACL) == second + 1


def test_losing_a_root_rebinds_its_subtree_and_nested_sets(walked, pg_env):  # noqa: F811
    epoch = sharepoint_drive_sync_repo().acquire_stream(CONN, DRIVE, Stream.ACL)
    report = walked.commit_acl_page(
        CONN,
        DRIVE,
        epoch,
        AclPageEffects(removed_roots=("a",), folder_deletes=()),
        "next",
    )
    assert report.deleted_sets == 1
    assert _rows(
        pg_env,
        "SELECT b.corpus_file_id, s.root_item_id FROM sp_file_bindings b JOIN sp_acl_sets s ON s.id = b.acl_set_id ORDER BY 1",
    ) == [("f_deep", "c"), ("f_root", "root"), ("f_unique", "root")]
    assert _rows(
        pg_env,
        "SELECT c.root_item_id, p.root_item_id FROM sp_acl_sets c LEFT JOIN sp_acl_sets p ON p.id = c.parent_acl_set_id ORDER BY 1",
    ) == [("c", "root"), ("root", None)]


def test_moved_folder_rebinds_subtree_and_reparents_nested_sets(walked, pg_env):  # noqa: F811
    epoch = sharepoint_drive_sync_repo().acquire_stream(CONN, DRIVE, Stream.ACL)
    walked.commit_acl_page(
        CONN,
        DRIVE,
        epoch,
        AclPageEffects(folder_upserts=(FolderParent("b", "root"),), subtree_rebinds=("b",)),
        "next",
    )
    assert _rows(
        pg_env,
        "SELECT c.root_item_id, p.root_item_id FROM sp_acl_sets c LEFT JOIN sp_acl_sets p ON p.id = c.parent_acl_set_id ORDER BY 1",
    ) == [("a", "root"), ("c", "root"), ("root", None)]
    assert _rows(
        pg_env,
        "SELECT b.corpus_file_id, s.root_item_id FROM sp_file_bindings b JOIN sp_acl_sets s ON s.id = b.acl_set_id ORDER BY 1",
    ) == [("f_deep", "c"), ("f_root", "root"), ("f_unique", "a")]


def test_walk_commit_fences_out_a_live_delta_page(walked, pg_env):  # noqa: F811
    sync = sharepoint_drive_sync_repo()
    epoch = sync.acquire_stream(CONN, DRIVE, Stream.ACL)
    gen_before = _rows(pg_env, "SELECT requested_gen FROM sp_drives")[0][0]
    walked.commit_walk(
        CONN, DRIVE, walked.acquire_walk_lease(CONN, DRIVE), _result(AclSetRead("root", None, frozenset({ALICE})))
    )
    with pytest.raises(LeaseLost):
        walked.commit_acl_page(CONN, DRIVE, epoch, AclPageEffects(), "late")
    assert _rows(pg_env, "SELECT requested_gen FROM sp_drives")[0][0] == gen_before + 1


def test_first_walk_seeds_content_cursor_and_a_rewalk_keeps_it(walked, pg_env):  # noqa: F811
    assert _rows(pg_env, "SELECT content_cursor, delta_status FROM sp_drives") == [("c", "ok")]
    walked.commit_walk(
        CONN,
        DRIVE,
        walked.acquire_walk_lease(CONN, DRIVE),
        WalkResult(
            site_id=SITE,
            sets=(AclSetRead("root", None, frozenset({ALICE})),),
            bindings=(),
            content_cursor="newer",
            acl_cursor="a2",
        ),
    )
    assert _rows(pg_env, "SELECT content_cursor, acl_cursor FROM sp_drives") == [("c", "a2")]


def test_failed_rewalk_keeps_status_and_sync_time(walked, pg_env):  # noqa: F811
    before = _rows(pg_env, "SELECT delta_status, delta_synced_at FROM sp_drives")
    epoch = walked.acquire_walk_lease(CONN, DRIVE)
    assert walked.fail_walk(CONN, DRIVE, epoch, "boom")
    assert _rows(pg_env, "SELECT delta_status, delta_synced_at FROM sp_drives") == before
    assert walked.drive_status(CONN)[0]["walk_state"] == "failed"


def test_request_delta_only_on_managed_drive(repo, pg_env):  # noqa: F811
    sync = sharepoint_drive_sync_repo()
    assert sync.request_delta(CONN, DRIVE) is None and not sync.any_managed_drive()
    repo.commit_walk(
        CONN, DRIVE, repo.acquire_walk_lease(CONN, DRIVE), _result(AclSetRead("root", None, frozenset({ALICE})))
    )
    assert sync.any_managed_drive() and sync.request_delta(CONN, DRIVE) == 2
    epoch = sync.acquire_stream(CONN, DRIVE, Stream.ACL)
    sync.commit_stream_round(CONN, DRIVE, Stream.ACL, epoch, 2, renew_synced=True)
    assert _rows(pg_env, "SELECT completed_gen, acl_read_at IS NOT NULL FROM sp_drives") == [(2, True)]


def test_reindexed_file_stays_hidden_until_a_verifier_newer_than_its_write(repo, request):
    engine = request.getfixturevalue("pg_env")
    repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_walk_lease(CONN, DRIVE),
        _result(AclSetRead("root", None, frozenset({ALICE})), bindings=(FileBinding("f_root", "i1", "root"),)),
    )
    from src.sharepoint_access.predicate import ReadableSets, bound_file_ids_sql

    text, params = bound_file_ids_sql(ReadableSets(tuple(repo.acl_roots(CONN, DRIVE).values()), None))

    def visible() -> list[str]:
        with engine.connect() as conn:
            return list(conn.execute(sa.text(f"SELECT id FROM corpus_files WHERE id IN ({text})"), params).scalars())

    assert visible() == ["f_root"]
    epoch = sharepoint_drive_sync_repo().acquire_stream(CONN, DRIVE, Stream.ACL)
    earlier_verifier = repo.binding_version(CONN, DRIVE)
    generation = _rows(engine, "SELECT requested_gen FROM sp_drives")[0][0]

    repo.drop_binding("f_root")
    assert visible() == []
    assert repo.verify_unverified(CONN, DRIVE, epoch, {"i1": "root"}, read_version=earlier_verifier) == 0

    assert repo.insert_reindexed_bindings(CONN, DRIVE, [UnverifiedBinding("f_root", "i1")]) == 1
    assert _rows(engine, "SELECT binding_state, acl_set_id FROM sp_file_bindings") == [("unverified", None)]
    assert _rows(engine, "SELECT requested_gen, binding_version FROM sp_drives") == [
        (generation + 1, earlier_verifier + 1)
    ]
    assert repo.verify_unverified(CONN, DRIVE, epoch, {"i1": "root"}, read_version=earlier_verifier) == 0
    assert visible() == []
    later_verifier = repo.binding_version(CONN, DRIVE)
    assert repo.verify_unverified(CONN, DRIVE, epoch, {"i1": "root"}, read_version=later_verifier) == 1
    assert visible() == ["f_root"]
    assert repo.insert_reindexed_bindings(CONN, "drive-never-walked", [UnverifiedBinding("f_root", "i1")]) == 0


def test_overlapping_connection_rebind_keeps_the_file_on_its_set_owner(repo, pg_env):  # noqa: F811
    owner = "conn2"
    repo.ensure_drive(owner, DRIVE, SITE, "https://tenant.sharepoint.com/sites/x")
    repo.commit_walk(
        owner,
        DRIVE,
        repo.acquire_walk_lease(owner, DRIVE),
        _result(
            AclSetRead("root", None, frozenset({ALICE, BOB})),
            AclSetRead("a", "root", frozenset({BOB})),
            bindings=(FileBinding("f_unique", "i2", "root", "root"),),
            folders=TREE,
        ),
    )

    assert repo.upsert_unverified_bindings(CONN, DRIVE, [UnverifiedBinding("f_unique", "i2", "root")]) == 0
    assert _rows(pg_env, "SELECT connection_id, binding_state FROM sp_file_bindings") == [(owner, "verified")]

    epoch = sharepoint_drive_sync_repo().acquire_stream(owner, DRIVE, Stream.ACL)
    repo.commit_acl_page(
        owner,
        DRIVE,
        epoch,
        AclPageEffects(
            file_moves=(FileMove("i2", "a", "a"),), bindings_read_version=repo.binding_version(owner, DRIVE)
        ),
        "next",
    )
    assert _rows(
        pg_env,
        "SELECT s.connection_id, s.root_item_id, b.parent_item_id FROM sp_file_bindings b"
        " JOIN sp_acl_sets s ON s.id = b.acl_set_id",
    ) == [(owner, "a", "a")]

    assert repo.upsert_unverified_bindings(owner, DRIVE, [UnverifiedBinding("f_unique", "i2", "b")]) == 1
    assert _rows(pg_env, "SELECT connection_id, parent_item_id FROM sp_file_bindings") == [(owner, "b")]


def test_walk_seeing_more_files_than_the_bind_parameter_limit_commits(repo, pg_env):  # noqa: F811
    root = AclSetRead("root", None, frozenset({ALICE}))
    repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_walk_lease(CONN, DRIVE),
        _result(root, bindings=(FileBinding("f_root", "i0", "root"),)),
    )
    unread = tuple(FileBinding(f"f_{n}", f"i{n}", "unread") for n in range(65_536))
    report = repo.commit_walk(
        CONN,
        DRIVE,
        repo.acquire_walk_lease(CONN, DRIVE),
        _result(root, bindings=(FileBinding("f_unique", "i1", "root"), *unread)),
    )
    assert (report.bound, report.unverified) == (1, 1)
    assert repo.binding_counts(CONN) == {DRIVE: {"verified": 1, "unverified": 1}}
