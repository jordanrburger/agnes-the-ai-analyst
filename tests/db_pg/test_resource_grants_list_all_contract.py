from __future__ import annotations

import pytest

from tests._system_db import migrated_system_db


@pytest.fixture(params=["duckdb", "pg"], ids=["duck", "pg"])
def repos(request, tmp_path, monkeypatch):
    if request.param == "duckdb":
        from src.repositories.resource_grants import ResourceGrantsRepository
        from src.repositories.user_groups import UserGroupsRepository

        conn = migrated_system_db(str(tmp_path / "duck.duckdb"))
        yield ResourceGrantsRepository(conn), UserGroupsRepository(conn)
        conn.close()
        return
    engine = request.getfixturevalue("pg_engine_at_head")
    monkeypatch.setenv("AGNES_DB_URL", str(engine.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    from src.repositories.resource_grants_pg import ResourceGrantsPgRepository
    from src.repositories.user_groups_pg import UserGroupsPgRepository

    eng = db_pg.get_engine()
    yield ResourceGrantsPgRepository(eng), UserGroupsPgRepository(eng)


def test_list_all_narrowed_to_one_resource_returns_only_that_resources_grants(repos):
    grants, groups = repos
    finance = groups.create(name="Finance")["id"]
    sales = groups.create(name="Sales")["id"]
    grants.create(group_id=finance, resource_type="artifact", resource_id="a1")
    grants.create(group_id=sales, resource_type="artifact", resource_id="a1")
    grants.create(group_id=finance, resource_type="artifact", resource_id="a2")

    narrowed = grants.list_all(resource_type="artifact", resource_id="a1")

    assert sorted((r["group_id"], r["resource_type"], r["resource_id"]) for r in narrowed) == sorted(
        [(finance, "artifact", "a1"), (sales, "artifact", "a1")]
    )
    assert len(grants.list_all(resource_type="artifact")) == 3
    assert grants.list_all(resource_type="artifact", resource_id="missing") == []
