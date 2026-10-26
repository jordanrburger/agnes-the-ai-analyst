from __future__ import annotations

import threading
from datetime import timedelta

import pytest
import sqlalchemy as sa

SOURCE = "okta_sync"
ADDED_BY = "system:okta-sync"


@pytest.fixture
def pg_instance(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))

    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    yield pg_engine_with_schema
    db_pg.dispose()


@pytest.fixture
def repo(pg_instance):
    from src.repositories import group_sync_state_repo

    return group_sync_state_repo()


def _user(user_id: str, email: str) -> str:
    from src.repositories import users_repo

    users_repo().create(id=user_id, email=email, name=user_id)
    return user_id


def _group(name: str, created_by: str = ADDED_BY) -> str:
    from src.repositories import user_groups_repo

    return user_groups_repo().ensure(name, description=name, created_by=created_by)["id"]


def _memberships(user_id: str) -> set[tuple[str, str]]:
    from src.repositories import user_group_members_repo

    return {(r["name"], r["source"]) for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)}


def _age(engine, user_id: str, seconds: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE group_sync_state SET attempted_at = current_timestamp - make_interval(secs => :s) "
                "WHERE user_id = :u"
            ),
            {"u": user_id, "s": seconds},
        )


def test_claim_is_granted_once_per_window(pg_instance, repo):
    _user("u1", "u1@example.com")
    assert repo.claim("u1", SOURCE, 900) is True
    assert repo.claim("u1", SOURCE, 900) is False
    _age(pg_instance, "u1", 901)
    assert repo.claim("u1", SOURCE, 900) is True


def test_claims_of_two_sources_do_not_block_each_other(repo):
    _user("u1", "u1@example.com")
    assert repo.claim("u1", SOURCE, 900) is True
    assert repo.claim("u1", "other_sync", 900) is True


def test_only_one_of_two_concurrent_claims_wins(repo):
    _user("u1", "u1@example.com")
    barrier = threading.Barrier(2)
    results: list[bool] = []

    def run():
        barrier.wait()
        results.append(repo.claim("u1", SOURCE, 900))

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False, True]


def test_snapshot_replaces_only_its_own_source(repo):
    from src.repositories import user_group_members_repo

    _user("u1", "u1@example.com")
    okta_a, okta_b = _group("okta:a"), _group("okta:b")
    google = _group("team@example.com", created_by="system:google-sync")
    manual = _group("Finance", created_by="admin1")
    members = user_group_members_repo()
    members.add_member("u1", google, "google_sync", "system:google-sync")
    members.add_member("u1", manual, "admin", "admin1")

    assert repo.apply_snapshot("u1", SOURCE, [okta_a, okta_b], repo.db_now(), ADDED_BY) is True
    assert repo.apply_snapshot("u1", SOURCE, [okta_b], repo.db_now(), ADDED_BY) is True

    assert _memberships("u1") == {
        ("okta:b", "okta_sync"),
        ("team@example.com", "google_sync"),
        ("Finance", "admin"),
    }


def test_older_snapshot_never_overwrites_a_newer_one(repo):
    _user("u1", "u1@example.com")
    okta_a, okta_b = _group("okta:a"), _group("okta:b")
    older = repo.db_now()
    newer = older + timedelta(seconds=5)
    assert repo.apply_snapshot("u1", SOURCE, [okta_b], newer, ADDED_BY) is True
    assert repo.apply_snapshot("u1", SOURCE, [okta_a], older, ADDED_BY) is False
    assert _memberships("u1") == {("okta:b", "okta_sync")}


def test_group_held_through_another_source_is_left_alone(repo):
    from src.repositories import user_group_members_repo

    _user("u1", "u1@example.com")
    shared = _group("okta:a")
    user_group_members_repo().add_member("u1", shared, "admin", "admin1")
    repo.apply_snapshot("u1", SOURCE, [shared], repo.db_now(), ADDED_BY)
    repo.apply_snapshot("u1", SOURCE, [], repo.db_now(), ADDED_BY)
    assert _memberships("u1") == {("okta:a", "admin")}


def test_record_moves_the_clock_and_keeps_the_last_success(repo):
    _user("u1", "u1@example.com")
    repo.record("u1", SOURCE, "applied", applied=True)
    first = repo.get("u1", SOURCE)
    repo.record("u1", SOURCE, "unavailable:rate_limited", applied=False)
    second = repo.get("u1", SOURCE)
    assert second["last_outcome"] == "unavailable:rate_limited"
    assert second["synced_at"] == first["synced_at"]
    assert second["attempted_at"] >= first["attempted_at"]


def test_one_okta_user_binds_to_one_account(repo):
    from src.repositories.group_sync_state_pg import BindingConflictError

    _user("u1", "u1@example.com")
    _user("u2", "u2@example.com")
    repo.link("u1", SOURCE, external_id="00u1", external_tenant="acme.okta.com", login_at_link="u1@example.com")
    with pytest.raises(BindingConflictError):
        repo.link("u2", SOURCE, external_id="00u1", external_tenant="acme.okta.com", login_at_link="u2@example.com")
    repo.link("u2", SOURCE, external_id="00u1", external_tenant="other.okta.com", login_at_link="u2@example.com")
    assert repo.get("u1", SOURCE)["external_id"] == "00u1"


def test_unlink_clears_binding_and_memberships(repo):
    _user("u1", "u1@example.com")
    repo.link("u1", SOURCE, external_id="00u1", external_tenant="acme.okta.com", login_at_link="u1@example.com")
    repo.apply_snapshot("u1", SOURCE, [_group("okta:a")], repo.db_now(), ADDED_BY)
    assert repo.unlink("u1", SOURCE) is True
    row = repo.get("u1", SOURCE)
    assert row["external_id"] is None and row["attempted_at"] is None
    assert _memberships("u1") == set()
    assert repo.unlink("u-missing", SOURCE) is False


def test_purge_removes_memberships_and_blocks_in_flight_writes(repo):
    _user("u1", "u1@example.com")
    group = _group("okta:a")
    in_flight = repo.db_now()
    repo.apply_snapshot("u1", SOURCE, [group], in_flight, ADDED_BY)
    assert repo.purge_source(SOURCE) == 1
    assert _memberships("u1") == set()
    assert repo.apply_snapshot("u1", SOURCE, [group], in_flight, ADDED_BY) is False


def test_stats_and_binding_list(repo):
    _user("u1", "u1@example.com")
    _user("u2", "u2@example.com")
    repo.link("u1", SOURCE, external_id="00u1", external_tenant="acme.okta.com", login_at_link="u1@example.com")
    repo.link("u2", SOURCE, external_id="00u2", external_tenant="acme.okta.com", login_at_link="u2@example.com")
    repo.record("u1", SOURCE, "applied", applied=True)
    repo.record("u2", SOURCE, "conflict", applied=True)
    stats = repo.stats(SOURCE)
    assert stats["bound_users"] == 2 and stats["conflicts"] == 1 and stats["last_success_at"] is not None
    conflicts = repo.list_bindings(SOURCE, only_conflicts=True, limit=50, offset=0)
    assert [c["email"] for c in conflicts] == ["u2@example.com"]
    assert len(repo.list_bindings(SOURCE, only_conflicts=False, limit=50, offset=0)) == 2


def test_deleting_a_user_removes_its_state(pg_instance, repo):
    _user("u1", "u1@example.com")
    repo.record("u1", SOURCE, "applied", applied=True)
    with pg_instance.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u1'"))
    assert repo.get("u1", SOURCE) is None


def test_membership_count_counts_only_its_source(repo):
    from src.repositories import user_group_members_repo

    _user("u1", "u1@example.com")
    _user("u2", "u2@example.com")
    okta_a, okta_b, google = _group("okta:a"), _group("okta:b"), _group("team@example.com", "system:google-sync")
    repo.apply_snapshot("u1", SOURCE, [okta_a, okta_b], repo.db_now(), ADDED_BY)
    repo.apply_snapshot("u2", SOURCE, [okta_a], repo.db_now(), ADDED_BY)
    user_group_members_repo().add_member("u1", google, "google_sync", "system:google-sync")
    assert repo.membership_count(SOURCE) == 3
    assert repo.membership_count("other_sync") == 0


def test_stats_separate_per_user_problems_from_source_failures(pg_instance, repo):
    for n in range(1, 6):
        _user(f"u{n}", f"u{n}@example.com")
    repo.record("u1", SOURCE, "unavailable:network", applied=False)
    _age(pg_instance, "u1", 600)
    repo.record("u2", SOURCE, "unavailable:ambiguous_login", applied=False)
    repo.record("u3", SOURCE, "unavailable:binding_conflict", applied=False)
    repo.record("u4", SOURCE, "not_eligible", applied=False)
    repo.record("u5", SOURCE, "unavailable:rate_limited", applied=False)
    with pg_instance.begin() as conn:
        conn.execute(sa.text("UPDATE group_sync_state SET attempted_at = NULL WHERE user_id = 'u5'"))
    stats = repo.stats(SOURCE)
    assert stats["last_failure_outcome"] == "unavailable:network"
    assert stats["last_failure_at"] is not None
    assert stats["per_user_problems"] == 2
    assert stats["not_eligible_users"] == 1


def test_binding_conflicts_without_an_external_id_are_listed(repo):
    _user("u1", "u1@example.com")
    _user("u2", "u2@example.com")
    repo.record("u1", SOURCE, "unavailable:binding_conflict", applied=False)
    repo.record("u2", SOURCE, "unavailable:network", applied=False)
    conflicts = repo.list_bindings(SOURCE, only_conflicts=True, limit=50, offset=0)
    assert [(c["email"], c["external_id"], c["last_outcome"]) for c in conflicts] == [
        ("u1@example.com", None, "unavailable:binding_conflict")
    ]


ADMIN_SOURCES = [
    ("okta_sync", "system:okta-sync", "okta:00gADM"),
    ("microsoft_sync", "system:microsoft-sync", "entra:99999999-8888-7777-6666-555555555555"),
]


@pytest.fixture
def admin_id(pg_instance):
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_groups_repo

    return user_groups_repo().ensure_system(SYSTEM_ADMIN_GROUP, "System: full access to all data and admin actions")[
        "id"
    ]


def _apply_groups(repo, user_id, source, added_by, keys, admin_key):
    from app.auth.group_sources.apply import apply_fetch
    from app.auth.group_sources.types import ExternalGroup, Groups

    result = Groups(tuple(ExternalGroup(key=key, label=key) for key in keys))
    return apply_fetch(source, added_by, user_id, result, repo.db_now(), admin_key=admin_key)


@pytest.mark.parametrize("source, added_by, key", ADMIN_SOURCES)
def test_the_mapped_group_also_grants_admin_until_it_leaves_the_snapshot(repo, admin_id, source, added_by, key):
    from app.auth.group_sources.apply import apply_fetch
    from app.auth.group_sources.types import Unavailable

    _user("u1", "u1@example.com")
    assert _apply_groups(repo, "u1", source, added_by, [key, "other:1"], key) == "applied"
    assert _memberships("u1") == {(key, source), ("other:1", source), ("Admin", source)}

    assert apply_fetch(source, added_by, "u1", Unavailable("network"), repo.db_now(), admin_key=key) == "unavailable"
    assert ("Admin", source) in _memberships("u1")

    _apply_groups(repo, "u1", source, added_by, ["other:1"], key)
    assert _memberships("u1") == {("other:1", source)}

    _apply_groups(repo, "u1", source, added_by, [key], key)
    repo.purge_source(source)
    assert _memberships("u1") == set()


def test_only_the_exact_mapped_key_grants_admin(repo, admin_id):
    _user("u1", "u1@example.com")
    _apply_groups(repo, "u1", "okta_sync", ADDED_BY, ["okta:00gX", "Admin"], "okta:00gADM")
    assert _memberships("u1") == {("okta:00gX", "okta_sync")}
    _apply_groups(repo, "u1", "okta_sync", ADDED_BY, ["okta:00gADM"], None)
    assert _memberships("u1") == {("okta:00gADM", "okta_sync")}
    _apply_groups(repo, "u1", "okta_sync", ADDED_BY, ["okta:00gadm"], "okta:00gADM")
    assert ("Admin", "okta_sync") not in _memberships("u1")

    from src.repositories import user_groups_repo

    _user("u2", "u2@example.com")
    user_groups_repo().ensure("okta:00gHAND", description="hand made", created_by="admin")
    _apply_groups(repo, "u2", "okta_sync", ADDED_BY, ["okta:00gHAND"], "okta:00gHAND")
    assert _memberships("u2") == set()


@pytest.mark.parametrize("held_through", ["admin", "google_sync", "system_seed"])
def test_admin_held_through_another_source_is_never_touched(repo, admin_id, held_through):
    from src.repositories import user_group_members_repo

    _user("u1", "u1@example.com")
    user_group_members_repo().add_member("u1", admin_id, held_through, "root@example.com")
    _apply_groups(repo, "u1", "okta_sync", ADDED_BY, ["okta:00gADM"], "okta:00gADM")
    assert ("Admin", held_through) in _memberships("u1") and ("Admin", "okta_sync") not in _memberships("u1")
    _apply_groups(repo, "u1", "okta_sync", ADDED_BY, [], "okta:00gADM")
    repo.purge_source("okta_sync")
    assert _memberships("u1") == {("Admin", held_through)}


def test_a_service_account_never_gets_admin_from_a_source(repo, admin_id):
    from src.repositories import users_repo

    users_repo().create_service_account("u-svc", "svc@example.com", "Service")
    _apply_groups(repo, "u-svc", "okta_sync", ADDED_BY, ["okta:00gADM"], "okta:00gADM")
    assert _memberships("u-svc") == {("okta:00gADM", "okta_sync")}
