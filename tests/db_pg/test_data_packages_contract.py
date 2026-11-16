"""Cross-engine contract tests for the data_packages repository.

Parametrises over [DuckDB impl, Postgres impl]. The same calls go to
both; the same return shapes must come back. Any divergence is a bug in
whichever side is wrong.

Follows the pattern established in ``test_users_contract.py`` /
``test_audit_contract.py``. Both backends are seeded with the same
``table_registry`` rows so the ``list_tables`` JOIN has real targets.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from tests._system_db import migrated_system_db

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# repo construction helpers — one per backend
# ---------------------------------------------------------------------------


# t1/t2 are pinned to a managed source connection; t3 deliberately is NOT.
# An unpinned row is the internal / BigQuery / webhook case — readable with no
# connection secret — and ``list_connection_ids_bulk`` must leave it out
# rather than report it as a source to health-check.
_SEED_TABLES = (("t1", "orders", "c1"), ("t2", "customers", "c1"), ("t3", "events", None))


def _seed_table_registry_duckdb(conn) -> None:
    for tid, name, conn_id in _SEED_TABLES:
        conn.execute(
            "INSERT INTO table_registry (id, name, connection_id) VALUES (?, ?, ?)",
            [tid, name, conn_id],
        )


def _seed_table_registry_pg(engine) -> None:
    with engine.begin() as conn:
        for tid, name, conn_id in _SEED_TABLES:
            conn.execute(
                sa.text("INSERT INTO table_registry (id, name, connection_id) VALUES (:id, :name, :connection_id)"),
                {"id": tid, "name": name, "connection_id": conn_id},
            )


def _make_duckdb_repo(tmp_path):
    from src.repositories.data_packages import DataPackagesRepository

    conn = migrated_system_db(str(tmp_path / "duck.duckdb"))
    _seed_table_registry_duckdb(conn)
    return DataPackagesRepository(conn), conn


def _make_pg_repo(pg_engine_at_head, monkeypatch):
    _seed_table_registry_pg(pg_engine_at_head)

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.data_packages_pg import DataPackagesPgRepository

    return DataPackagesPgRepository(db_pg.get_engine()), None


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path, monkeypatch):
    """Yields a data_packages repo bound to either DuckDB or PG."""
    backend = request.param
    if backend == "duckdb":
        repo, conn = _make_duckdb_repo(tmp_path)
        yield repo
        if conn is not None:
            conn.close()
    else:
        pg_engine_at_head = request.getfixturevalue("pg_engine_at_head")
        repo, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
        yield repo


# ---------------------------------------------------------------------------
# contract tests — same calls, same answers from both engines
# ---------------------------------------------------------------------------


def test_create_then_get_returns_same_shape(repo):
    pkg_id = repo.create(
        name="X",
        slug="x",
        description="d",
        icon=None,
        color=None,
        created_by="u",
    )
    row = repo.get(pkg_id)
    assert row is not None
    assert row["id"] == pkg_id
    assert row["slug"] == "x"
    assert row["name"] == "X"
    assert row["description"] == "d"
    assert row["created_by"] == "u"


def test_get_by_slug_resolves_and_returns_none_when_missing(repo):
    pkg_id = repo.create(
        name="A",
        slug="a",
        description=None,
        icon=None,
        color=None,
        created_by="u",
    )
    found = repo.get_by_slug("a")
    assert found is not None
    assert found["id"] == pkg_id
    assert repo.get_by_slug("missing") is None


def test_get_by_slug_filters_soft_deleted(repo):
    """Both engines must hide soft-deleted rows from get_by_slug."""
    pkg_id = repo.create(
        name="X",
        slug="ghost",
        description=None,
        icon=None,
        color=None,
        created_by="u",
    )
    repo.delete(pkg_id)
    assert repo.get_by_slug("ghost") is None


def test_get_by_slug_include_deleted_finds_soft_deleted(repo):
    """Both engines must expose the soft-deleted row on the explicit opt-in.

    The ``agnes-usage`` seeder depends on this: the slug is UNIQUE across live
    AND deleted rows, so it needs a lookup that spans both to tell "never
    created" (create it) from "an admin deleted it" (leave it deleted).
    """
    pkg_id = repo.create(
        name="X",
        slug="ghost",
        description=None,
        icon=None,
        color=None,
        created_by="u",
    )
    repo.delete(pkg_id)

    found = repo.get_by_slug("ghost", include_deleted=True)
    assert found is not None
    assert found["id"] == pkg_id
    assert found["slug"] == "ghost"
    # Still None for a slug that never existed, deleted-inclusive or not.
    assert repo.get_by_slug("never-existed", include_deleted=True) is None


def test_get_by_slug_include_deleted_still_finds_live_rows(repo):
    pkg_id = repo.create(
        name="X",
        slug="alive",
        description=None,
        icon=None,
        color=None,
        created_by="u",
    )
    assert repo.get_by_slug("alive", include_deleted=True)["id"] == pkg_id


def test_get_include_deleted_distinguishes_deleted_from_never_existed(repo):
    """A dangling `resource_grants` row cannot tell a soft-deleted package
    apart from an id that was never a real package without this: `get(id)`
    is None for both, but `get(id, include_deleted=True)` finds only the
    one that used to be real (TCRD-268 finding 2 — the "Points at nothing"
    signal on both `/admin` and the `/admin/access` group lens)."""
    pkg_id = repo.create(
        name="X",
        slug="ghost-by-id",
        description=None,
        icon=None,
        color=None,
        created_by="u",
    )
    repo.delete(pkg_id)

    assert repo.get(pkg_id) is None, "the default lookup must still hide the soft-deleted row"

    found = repo.get(pkg_id, include_deleted=True)
    assert found is not None
    assert found["id"] == pkg_id

    assert repo.get("id-that-was-never-created", include_deleted=True) is None


def test_delete_filters_out_of_default_list(repo):
    pkg_id = repo.create(
        name="X",
        slug="x",
        description=None,
        icon=None,
        color=None,
        created_by="u",
    )
    repo.delete(pkg_id)
    assert all(r["id"] != pkg_id for r in repo.list())


def test_add_table_is_idempotent(repo):
    pkg_id = repo.create(
        name="X",
        slug="x",
        description=None,
        icon=None,
        color=None,
        created_by="u",
    )
    assert repo.add_table(pkg_id, "t1", added_by="u") is True
    assert repo.add_table(pkg_id, "t1", added_by="u") is False


def test_list_member_ids_bulk_returns_per_package_lists(repo):
    a = repo.create(
        name="A",
        slug="a",
        description=None,
        icon=None,
        color=None,
        created_by="u",
    )
    repo.add_table(a, "t1", added_by="u")
    bulk = repo.list_member_ids_bulk()
    assert bulk[a] == ["t1"]


def test_list_tables_for_packages_keeps_requested_packages_and_name_order(repo):
    first = repo.create(name="First", slug="first", description=None, icon=None, color=None, created_by="u")
    second = repo.create(name="Second", slug="second", description=None, icon=None, color=None, created_by="u")
    other = repo.create(name="Other", slug="other", description=None, icon=None, color=None, created_by="u")
    repo.add_table(first, "t1", added_by="u")
    repo.add_table(first, "t2", added_by="u")
    repo.add_table(other, "t3", added_by="u")

    assert repo.list_tables_for_packages([first, second, first]) == {
        first: [{"id": "t2", "name": "customers"}, {"id": "t1", "name": "orders"}],
        second: [],
    }
    assert repo.list_tables_for_packages([]) == {}


def test_list_connection_ids_bulk_skips_unpinned_tables(repo):
    """Pinned tables report their connection; unpinned ones report nothing.

    ``t3`` has a NULL ``connection_id``, so a package holding only ``t3`` is
    absent from the mapping entirely. Callers read that as "no source to
    health-check", never as "unhealthy" — the distinction the suggestion
    readiness gate rests on.
    """
    pinned = repo.create(name="A", slug="a", description=None, icon=None, color=None, created_by="u")
    unpinned = repo.create(name="B", slug="b", description=None, icon=None, color=None, created_by="u")
    mixed = repo.create(name="C", slug="c", description=None, icon=None, color=None, created_by="u")
    repo.add_table(pinned, "t1", added_by="u")
    repo.add_table(pinned, "t2", added_by="u")  # same connection, deduped
    repo.add_table(unpinned, "t3", added_by="u")
    repo.add_table(mixed, "t1", added_by="u")
    repo.add_table(mixed, "t3", added_by="u")

    bulk = repo.list_connection_ids_bulk()
    assert bulk[pinned] == ["c1"]
    assert unpinned not in bulk
    assert bulk[mixed] == ["c1"]


def test_list_member_table_ids_targeted_query(repo):
    a = repo.create(name="A", slug="a", description=None, icon=None, color=None, created_by="u")
    b = repo.create(name="B", slug="b", description=None, icon=None, color=None, created_by="u")
    repo.add_table(a, "t1", added_by="u")
    repo.add_table(a, "t2", added_by="u")
    repo.add_table(b, "t3", added_by="u")
    # Only tables for package A are returned
    result = repo.list_member_table_ids({a})
    assert set(result) == {"t1", "t2"}
    # Empty package_ids → empty result
    assert repo.list_member_table_ids(set()) == []


def test_update_tags_jsonb_round_trip(repo):
    pkg_id = repo.create(
        name="X",
        slug="x",
        description=None,
        icon=None,
        color=None,
        created_by="u",
        tags=["a", "b"],
    )
    repo.update(pkg_id, tags=["c"])
    row = repo.get(pkg_id)
    assert row["tags"] == ["c"]


# ---------------------------------------------------------------------------
# v113 — publisher_kind, the stored trust axis
# ---------------------------------------------------------------------------


def test_publisher_kind_defaults_to_user_on_both_engines(repo):
    """A package is never silently promoted. The default matters: it is the
    difference between "nobody said" and "the organization stands behind this",
    and the derived badge this column replaces could not express the former."""
    pkg_id = repo.create(name="P", slug="p", description=None, icon=None, color=None, created_by="u")
    assert repo.get(pkg_id)["publisher_kind"] == "user"


def test_publisher_kind_round_trips_organization(repo):
    pkg_id = repo.create(
        name="Org Pkg",
        slug="org-pkg",
        description=None,
        icon=None,
        color=None,
        created_by="u",
        publisher_kind="organization",
    )
    assert repo.get(pkg_id)["publisher_kind"] == "organization"
    assert repo.get_by_slug("org-pkg")["publisher_kind"] == "organization"
    # …and through the list projection, which uses a different SELECT.
    listed = {r["id"]: r for r in repo.list()}
    assert listed[pkg_id]["publisher_kind"] == "organization"


def test_publisher_kind_is_updatable_in_both_directions(repo):
    pkg_id = repo.create(name="U", slug="u-pkg", description=None, icon=None, color=None, created_by="u")
    repo.update(pkg_id, publisher_kind="organization")
    assert repo.get(pkg_id)["publisher_kind"] == "organization"
    repo.update(pkg_id, publisher_kind="user")
    assert repo.get(pkg_id)["publisher_kind"] == "user"


def test_publisher_kind_rejects_values_outside_the_enum(repo):
    """A closed enum, clamped by BOTH repos rather than trusted from the caller —
    every read path (and every template comparing it to 'organization') depends
    on it being one of exactly two strings."""
    pkg_id = repo.create(
        name="Bad",
        slug="bad-pkg",
        description=None,
        icon=None,
        color=None,
        created_by="u",
        publisher_kind="wharrgarbl",
    )
    assert repo.get(pkg_id)["publisher_kind"] == "user"
    # An unrecognized update is dropped, not written — the prior value survives.
    repo.update(pkg_id, publisher_kind="organization")
    repo.update(pkg_id, publisher_kind="nonsense")
    assert repo.get(pkg_id)["publisher_kind"] == "organization"
    # …and Optional-is-no-op still means no-op.
    repo.update(pkg_id, publisher_kind=None)
    assert repo.get(pkg_id)["publisher_kind"] == "organization"
