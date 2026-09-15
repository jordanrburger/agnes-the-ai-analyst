"""Design systems + versions — repository contract, on Postgres.

PG-only tables (A3 ratchet), same bootstrap as
``tests/db_pg/test_publications_pg.py``.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_publications_pg import _upgrade


@pytest.fixture
def repo(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for uid, email in (("u1", "a@example.com"), ("u2", "b@example.com")):
            conn.execute(
                sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :email, now()) ON CONFLICT DO NOTHING"),
                {"id": uid, "email": email},
            )

    from src.repositories.design_systems_pg import DesignSystemsPgRepository

    return DesignSystemsPgRepository(pg_engine)


def test_create_allocates_a_prefixed_id(repo):
    ds = repo.create(slug="house", name="House style", description="ours", owner_user_id="u1")
    assert ds["id"].startswith("ds_") and len(ds["id"]) > 20
    assert ds["next_version"] == 1 and ds["head_version"] is None
    assert ds["slug"] == "house" and ds["forked_from"] is None


def test_get_accepts_an_id_or_a_slug(repo):
    ds = repo.create(slug="house", name="House", description=None, owner_user_id="u1")
    assert repo.get(ds["id"])["slug"] == "house"
    assert repo.get("house")["id"] == ds["id"]
    assert repo.get("nope") is None


def test_fork_provenance_round_trips(repo):
    repo.create(slug="base", name="Base", description=None, owner_user_id="u1")
    fork = repo.create(
        slug="fork", name="Fork", description=None, owner_user_id="u2", forked_from={"slug": "base", "version": 2}
    )
    assert repo.get(fork["id"])["forked_from"] == {"slug": "base", "version": 2}


def test_duplicate_slug_is_refused_by_the_database(repo):
    repo.create(slug="house", name="House", description=None, owner_user_id="u1")
    with pytest.raises(sa.exc.IntegrityError):
        repo.create(slug="house", name="Other", description=None, owner_user_id="u2")


def test_list_filters_by_owner(repo):
    mine = repo.create(slug="mine", name="Mine", description=None, owner_user_id="u1")
    theirs = repo.create(slug="theirs", name="Theirs", description=None, owner_user_id="u2")
    assert {d["id"] for d in repo.list()} == {mine["id"], theirs["id"]}
    assert [d["id"] for d in repo.list(owner_user_id="u1")] == [mine["id"]]
    assert repo.count_for_owner("u1") == 1 and repo.count_for_owner("u9") == 0


def test_update_meta_is_partial(repo):
    ds = repo.create(slug="house", name="House", description="old", owner_user_id="u1")
    assert repo.update_meta(ds["id"], name="Renamed")["description"] == "old"
    assert repo.update_meta(ds["id"], description="new")["name"] == "Renamed"


def test_versions_allocate_monotonically_and_move_the_head(repo):
    ds = repo.create(slug="house", name="House", description=None, owner_user_id="u1")
    with repo.engine.begin() as conn:
        n1 = repo.allocate_version_number(conn, ds["id"])
        v1 = repo.add_version(
            conn, ds["id"], n1, bundle_key="k/v1.json", bundle_sha256="a", bundle_bytes=10, author_user_id="u1"
        )
        n2 = repo.allocate_version_number(conn, ds["id"])
        repo.add_version(
            conn, ds["id"], n2, bundle_key="k/v2.json", bundle_sha256="b", bundle_bytes=20, author_user_id="u1"
        )
    assert (n1, n2) == (1, 2) and v1["number"] == 1
    assert repo.get(ds["id"])["head_version"] == 2
    assert [v["number"] for v in repo.list_versions(ds["id"])] == [2, 1]
    assert repo.get_version(ds["id"], 1)["bundle_key"] == "k/v1.json"
    assert repo.get_version(ds["id"], 9) is None


def test_delete_version_returns_its_key_and_reseats_the_head(repo):
    ds = repo.create(slug="house", name="House", description=None, owner_user_id="u1")
    with repo.engine.begin() as conn:
        for i, key in ((1, "k/v1.json"), (2, "k/v2.json")):
            n = repo.allocate_version_number(conn, ds["id"])
            assert n == i
            repo.add_version(conn, ds["id"], n, bundle_key=key, bundle_sha256="s", bundle_bytes=1, author_user_id="u1")
    gone = repo.delete_version(ds["id"], 2)
    assert gone["bundle_key"] == "k/v2.json"
    assert repo.get(ds["id"])["head_version"] == 1
    assert repo.get_version(ds["id"], 2) is None


def test_delete_returns_every_bundle_key(repo):
    ds = repo.create(slug="house", name="House", description=None, owner_user_id="u1")
    with repo.engine.begin() as conn:
        for key in ("k/v1.json", "k/v2.json"):
            n = repo.allocate_version_number(conn, ds["id"])
            repo.add_version(conn, ds["id"], n, bundle_key=key, bundle_sha256="s", bundle_bytes=1, author_user_id="u1")
    keys = repo.delete(ds["id"])
    assert sorted(keys) == ["k/v1.json", "k/v2.json"]
    assert repo.get(ds["id"]) is None
