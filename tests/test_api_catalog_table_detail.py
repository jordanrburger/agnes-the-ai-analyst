from __future__ import annotations

import uuid


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_table(table_id: str, name: str, **docs) -> None:
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    try:
        repo = TableRegistryRepository(conn)
        repo.register(
            id=table_id,
            name=name,
            source_type="keboola",
            bucket="in.c-test",
            source_table=table_id,
            query_mode="local",
        )
        if docs:
            repo.update_docs(table_id, **docs)
    finally:
        conn.close()


def _make_pkg(slug: str, name: str) -> str:
    from src.db import get_system_db
    from src.repositories.data_packages import DataPackagesRepository

    conn = get_system_db()
    try:
        return DataPackagesRepository(conn).create(
            name=name,
            slug=slug,
            description=f"{name} desc",
            icon="📦",
            color="#fce7f3",
            created_by="test",
        )
    finally:
        conn.close()


def _add_table_to_pkg(pkg_id: str, table_id: str) -> None:
    from src.db import get_system_db
    from src.repositories.data_packages import DataPackagesRepository

    conn = get_system_db()
    try:
        DataPackagesRepository(conn).add_table(pkg_id, table_id, added_by="test")
    finally:
        conn.close()


def _grant_pkg(group_name: str, resource_id: str, requirement: str = "available", users: list[str] | None = None):
    from src.db import get_system_db
    from src.repositories.user_group_members import UserGroupMembersRepository

    conn = get_system_db()
    try:
        gid_row = conn.execute("SELECT id FROM user_groups WHERE name = ?", [group_name]).fetchone()
        if not gid_row:
            return
        group_id = gid_row[0]
        if users:
            for u in users:
                try:
                    UserGroupMembersRepository(conn).add_member(u, group_id, source="test")
                except Exception:
                    pass
        conn.execute(
            "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
            "requirement, assigned_at, assigned_by) "
            "VALUES (?, ?, 'data_package', ?, ?, CURRENT_TIMESTAMP, 'test')",
            [str(uuid.uuid4()), group_id, resource_id, requirement],
        )
    finally:
        conn.close()


def _stack_surface_pat(user_id: str, email: str) -> str:
    import hashlib

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="stack-surface-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface="stack",
    )
    return jwt_token


class TestCatalogTableDetailApi:
    def test_unknown_table_returns_404(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get("/api/catalog/tables/does-not-exist", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 404
        assert resp.json()["detail"] == "table_not_found"

    def test_analyst_without_grant_blocked(self, seeded_app):
        table_id = f"t-{uuid.uuid4().hex[:8]}"
        _make_table(table_id, "Locked Table")
        pkg_id = _make_pkg(f"locked-pkg-{uuid.uuid4().hex[:8]}", "Locked Pkg")
        _add_table_to_pkg(pkg_id, table_id)
        c = seeded_app["client"]
        resp = c.get(f"/api/catalog/tables/{table_id}", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 403

    def test_analyst_with_grant_on_parent_package_sees_table(self, seeded_app):
        table_id = f"t-{uuid.uuid4().hex[:8]}"
        _make_table(table_id, "Granted Table", things_to_know="Read this first", sample_questions=["What is X?"])
        slug = f"granted-pkg-{uuid.uuid4().hex[:8]}"
        pkg_id = _make_pkg(slug, "Granted Pkg")
        _add_table_to_pkg(pkg_id, table_id)
        _grant_pkg("Everyone", pkg_id, requirement="available", users=["analyst1"])
        c = seeded_app["client"]
        resp = c.get(f"/api/catalog/tables/{table_id}", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["name"] == "Granted Table"
        assert body["things_to_know"] == "Read this first"
        assert body["sample_questions"] == ["What is X?"]
        assert body["parent_packages"] == [{"slug": slug, "name": "Granted Pkg"}]

    def test_admin_sees_table_even_without_parent_package(self, seeded_app):
        table_id = f"t-{uuid.uuid4().hex[:8]}"
        _make_table(table_id, "Orphan Table")
        c = seeded_app["client"]
        resp = c.get(f"/api/catalog/tables/{table_id}", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        body = resp.json()
        assert body["name"] == "Orphan Table"
        assert body["parent_packages"] == []
        assert body["columns"] == []

    def test_admin_sees_correct_parent_packages(self, seeded_app):
        table_id = f"t-{uuid.uuid4().hex[:8]}"
        _make_table(table_id, "Multi Pkg Table")
        pkg1 = _make_pkg(f"pkg-a-{uuid.uuid4().hex[:8]}", "Pkg Alpha")
        pkg2 = _make_pkg(f"pkg-b-{uuid.uuid4().hex[:8]}", "Pkg Beta")
        _add_table_to_pkg(pkg1, table_id)
        _add_table_to_pkg(pkg2, table_id)
        c = seeded_app["client"]
        resp = c.get(f"/api/catalog/tables/{table_id}", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        names = {p["name"] for p in resp.json()["parent_packages"]}
        assert names == {"Pkg Alpha", "Pkg Beta"}

    def test_pairs_well_with_resolved_to_id_and_name(self, seeded_app):
        table_id = f"t-{uuid.uuid4().hex[:8]}"
        related_id = f"t-{uuid.uuid4().hex[:8]}"
        _make_table(related_id, "Related Table")
        _make_table(table_id, "Main Table", pairs_well_with=[related_id])
        c = seeded_app["client"]
        resp = c.get(f"/api/catalog/tables/{table_id}", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        pairs = resp.json()["pairs_well_with"]
        assert pairs == [{"id": related_id, "name": "Related Table"}]

    def test_stack_scoped_admin_token_cannot_read_an_out_of_stack_table(self, seeded_app):
        table_id = f"t-{uuid.uuid4().hex[:8]}"
        _make_table(table_id, "Out Of Stack Table")
        pkg_id = _make_pkg(f"oos-pkg-{uuid.uuid4().hex[:8]}", "Out Of Stack Pkg")
        _add_table_to_pkg(pkg_id, table_id)
        token = _stack_surface_pat("admin1", "admin@test.com")
        resp = seeded_app["client"].get(f"/api/catalog/tables/{table_id}", headers=_auth(token))
        assert resp.status_code == 403

    def test_stack_scoped_admin_token_reads_a_table_in_its_stack(self, seeded_app):
        table_id = f"t-{uuid.uuid4().hex[:8]}"
        _make_table(table_id, "In Stack Table")
        pkg_id = _make_pkg(f"is-pkg-{uuid.uuid4().hex[:8]}", "In Stack Pkg")
        _add_table_to_pkg(pkg_id, table_id)
        _grant_pkg("Everyone", pkg_id, requirement="required", users=["admin1"])
        token = _stack_surface_pat("admin1", "admin@test.com")
        resp = seeded_app["client"].get(f"/api/catalog/tables/{table_id}", headers=_auth(token))
        assert resp.status_code == 200, resp.text
