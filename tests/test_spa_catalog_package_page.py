import uuid

from src.db import get_system_db


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_pkg(status: str | None = None) -> tuple[str, str]:
    from src.repositories import data_packages_repo

    slug = f"spa-pkg-{uuid.uuid4().hex[:8]}"
    pkg_id = data_packages_repo().create(
        name=f"Package {slug}",
        slug=slug,
        description="desc",
        icon=None,
        color=None,
        created_by="admin1",
    )
    if status:
        data_packages_repo().update(pkg_id, status=status)
    return pkg_id, slug


def _grant_everyone(pkg_id: str) -> None:
    conn = get_system_db()
    try:
        everyone = conn.execute("SELECT id FROM user_groups WHERE name='Everyone'").fetchone()[0]
        conn.execute(
            "INSERT INTO user_group_members(user_id, group_id, source) "
            "VALUES ('analyst1', ?, 'test') ON CONFLICT DO NOTHING",
            [everyone],
        )
        conn.execute(
            "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
            "requirement, assigned_at, assigned_by) "
            "VALUES (?, ?, 'data_package', ?, 'available', CURRENT_TIMESTAMP, 'test')",
            [str(uuid.uuid4()), everyone, pkg_id],
        )
    finally:
        conn.close()


def _is_shell(resp) -> bool:
    return 'id="agnes-spa"' in resp.text and 'id="agnes-bootstrap"' in resp.text


def test_admin_gets_the_spa_shell_and_no_legacy_twin_exists(seeded_app):
    _, slug = _seed_pkg()
    client = seeded_app["client"]
    headers = _auth(seeded_app["admin_token"])
    resp = client.get(f"/catalog/p/{slug}", headers=headers)
    assert resp.status_code == 200
    assert _is_shell(resp)
    assert client.get(f"/_legacy/catalog/p/{slug}", headers=headers).status_code == 404


def test_granted_analyst_gets_the_spa_shell(seeded_app):
    pkg_id, slug = _seed_pkg()
    _grant_everyone(pkg_id)
    resp = seeded_app["client"].get(f"/catalog/p/{slug}", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    assert _is_shell(resp)


def test_ungranted_analyst_gets_the_not_shared_door(seeded_app):
    _, slug = _seed_pkg()
    resp = seeded_app["client"].get(f"/catalog/p/{slug}", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 403
    assert not _is_shell(resp)
    assert slug in resp.text
    assert f"Package {slug}" not in resp.text
    api = seeded_app["client"].get(f"/api/data-packages/{slug}/detail", headers=_auth(seeded_app["analyst_token"]))
    assert api.status_code == 403
    assert api.json()["detail"] == f"not_shared:data package:{slug}"


def test_draft_package_is_hidden_from_an_analyst_but_not_an_admin(seeded_app):
    pkg_id, slug = _seed_pkg(status="draft")
    _grant_everyone(pkg_id)
    client = seeded_app["client"]
    analyst = client.get(f"/catalog/p/{slug}", headers=_auth(seeded_app["analyst_token"]))
    admin = client.get(f"/catalog/p/{slug}", headers=_auth(seeded_app["admin_token"]))
    assert analyst.status_code == 404
    assert admin.status_code == 200
    assert _is_shell(admin)


def test_unknown_slug_is_404(seeded_app):
    resp = seeded_app["client"].get("/catalog/p/does-not-exist", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 404
    assert not _is_shell(resp)


def test_anonymous_visitor_is_sent_to_sign_in(seeded_app):
    _, slug = _seed_pkg()
    client = seeded_app["client"]
    client.cookies.clear()
    resp = client.get(f"/catalog/p/{slug}", follow_redirects=False)
    assert resp.status_code in (302, 303, 401)
    assert not _is_shell(resp)
