import pytest

from src.db import SYSTEM_ADMIN_GROUP


@pytest.fixture
def conn(e2e_env):
    # e2e_env (tests/conftest.py) points DATA_DIR at tmp + sets a 32-char
    # JWT_SECRET_KEY. get_system_db() migrates a fresh DB to SCHEMA_VERSION.
    from src.db import get_system_db
    from src.repositories.users import UserRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    c = get_system_db()
    users = UserRepository(c)
    users.create(id="ua", email="a@example.com", name="A")
    users.create(id="ub", email="b@example.com", name="B")
    users.create(id="uadm", email="adm@example.com", name="Adm")
    admin_gid = c.execute(
        "SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]
    ).fetchone()[0]
    UserGroupMembersRepository(c).add_member("uadm", admin_gid, source="system_seed")
    # Register tables in table_registry so data_package_tables FK constraint passes
    from src.repositories.table_registry import TableRegistryRepository
    reg = TableRegistryRepository(c)
    for tid in ("t1", "t2", "t3"):
        reg.register(id=tid, name=tid, source_type="keboola")
    # ua holds packages wrapping t1 + t2; ub holds packages wrapping t2 + t3.
    from tests.conftest import grant_table_via_package
    grant_table_via_package(c, "t1", "ua", group_name="g-a")
    grant_table_via_package(c, "t2", "ua", group_name="g-a")
    grant_table_via_package(c, "t2", "ub", group_name="g-b")
    grant_table_via_package(c, "t3", "ub", group_name="g-b")
    yield c
    c.close()


def _pkg_ids(conn, group_name):
    from src.repositories.user_groups import UserGroupsRepository
    gid = UserGroupsRepository(conn).get_by_name(group_name)["id"]
    rows = conn.execute(
        "SELECT resource_id FROM resource_grants WHERE group_id = ? AND resource_type = 'data_package'",
        [gid],
    ).fetchall()
    return frozenset(r[0] for r in rows)


def test_allowed_ids_excludes_admin_short_circuit(conn):
    from app.auth.access import _allowed_ids_for_user
    # admin user has NO data_package grants -> empty set, not "everything"
    assert _allowed_ids_for_user("uadm", "data_package", conn) == frozenset()
    assert _allowed_ids_for_user("ua", "data_package", conn) == _pkg_ids(conn, "g-a")

