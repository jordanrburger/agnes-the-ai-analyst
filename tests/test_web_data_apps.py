"""Route tests for the `/apps` web pages (Task 12): the data-apps list page
(`GET /apps`) and detail page (`GET /apps/detail/{slug}`).

Follows the `api_env`-fixture idiom of `tests/test_data_apps_api.py` — real
user/token rows via the DuckDB repos, `data_apps.enabled` flipped on in an
`instance.yaml` overlay, a real `TestClient(app)`.

Includes the route-collision regression test: the proxy's ingress catch-all
(`app/api/data_apps_proxy.py`, `GET /apps/{slug}/{path:path}`) would swallow
`/apps/detail/<slug>` as slug="detail" if it were registered before this
page's route — see `app/main.py`'s `include_router` ordering comment and
`app/web/router.py`'s `apps_web_router`.
"""

from __future__ import annotations

import hashlib
import uuid

import pytest
import yaml
from cryptography.fernet import Fernet


def _auth(pat: str) -> dict:
    return {"Authorization": f"Bearer {pat}"}


@pytest.fixture
def web_env(e2e_env, monkeypatch, shared_app):
    """Real user/token/group rows + TestClient(app), data_apps enabled."""
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.repositories.access_tokens import AccessTokenRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.users import UserRepository

    data_dir = e2e_env["data_dir"]
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())

    state = data_dir / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True}}))
    from app import instance_config

    instance_config._instance_config = None

    conn = get_system_db()
    try:
        users = UserRepository(conn)
        users.create(id="owner1", email="owner@test.local", name="Owner")
        users.create(id="other1", email="other@test.local", name="Other")
        users.create(id="admin1", email="admin@test.local", name="Admin")

        ug = UserGroupsRepository(conn)
        ug.ensure_system("Admin", "system")
        ug.ensure_system("Everyone", "system")
        admin_gid = conn.execute("SELECT id FROM user_groups WHERE name='Admin'").fetchone()[0]
        UserGroupMembersRepository(conn).add_member("admin1", admin_gid, source="system_seed")

        token_repo = AccessTokenRepository(conn)
        pats: dict[str, str] = {}
        for uid, email in [
            ("owner1", "owner@test.local"),
            ("other1", "other@test.local"),
            ("admin1", "admin@test.local"),
        ]:
            tid = str(uuid.uuid4())
            jwt = create_access_token(uid, email, token_id=tid, typ="pat")
            token_repo.create(
                id=tid,
                user_id=uid,
                name=f"{uid}-pat",
                token_hash=hashlib.sha256(jwt.encode()).hexdigest(),
                prefix=tid.replace("-", "")[:8],
                expires_at=None,
            )
            pats[uid] = jwt
    finally:
        conn.close()

    app = shared_app
    from fastapi.testclient import TestClient

    client = TestClient(app)
    return {
        "client": client,
        "owner_pat": pats["owner1"],
        "other_pat": pats["other1"],
        "admin_pat": pats["admin1"],
        "data_dir": data_dir,
    }


def _create_app_row(slug="myapp", owner_id="owner1", name="My App", state="stopped"):
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        repo = DataAppsRepository(conn)
        app_id = repo.create(slug=slug, name=name, owner_user_id=owner_id)
        if state != "created":
            repo.set_state(app_id, state)
    finally:
        conn.close()
    return app_id


# ---------------------------------------------------------------------------
# List page
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Detail page
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# Sharing + data identity (TCRD-291) — the Library's reusable Share dialog,
# wired onto the data-app detail page, plus the owner/viewer data-identity
# toggle. `data_identity` is a sibling change to `_serialize()`; these tests
# also pin that the page renders correctly while that field is still absent
# from the serialized row.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Route-collision regression: /apps/detail/{slug} must hit the web detail
# page, NOT the ingress proxy's `/apps/{slug}/{path:path}` catch-all.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Linked apps (v108)
# ---------------------------------------------------------------------------


def _create_linked_row(slug="kbc-sales", name="Sales", url="https://example.com/apps/sales", desc="synced"):
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        DataAppsRepository(conn).upsert_linked(
            slug=slug, source_ref=f"conn1:{slug}", name=name, description=desc, external_url=url
        )
    finally:
        conn.close()


def test_the_old_new_linked_app_path_lands_on_that_page(web_env):
    """There is no separate create step any more — publishing apps IS picking a
    connected server and reading its list."""
    c = web_env["client"]
    resp = c.get("/admin/linked-apps/new", headers=_auth(web_env["admin_pat"]), follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == "/admin/linked-apps"


def test_admin_linked_apps_wizard_forbidden_for_non_admin(web_env):
    c = web_env["client"]
    resp = c.get("/admin/linked-apps", headers=_auth(web_env["owner_pat"]), follow_redirects=False)
    assert resp.status_code in (302, 307, 401, 403)


def _hide_linked_row(slug: str) -> None:
    """Flip an existing linked row to the soft-deleted state the reconciler
    uses when the app disappears upstream."""
    from src.db import get_system_db

    conn = get_system_db()
    try:
        conn.execute("UPDATE data_apps SET state = 'linked_hidden' WHERE slug = ?", [slug])
    finally:
        conn.close()




def test_app_publishing_calls_real_access_endpoints():
    """Group/grant calls must hit the mounted /api/admin router — /api/access/*
    does not exist and 404s silently in the UI (Devin Review on #1116).

    Follows the code: both surfaces that publish apps — the MCP builder's
    section and /admin/linked-apps — drive one panel, and the panel is where
    the calls live.
    """
    src = open("app/web/static/js/components/linked_apps_panel.js").read()
    assert "/api/admin/grants" in src
    assert "/api/access/" not in src
    # It is the ONE caller that designates its tool as the data-app lister —
    # without the flag the server never projects a targeted run.
    assert "lister: true" in src


# ---------------------------------------------------------------------------
# URL clickability on the detail page — must follow what the proxy would serve
# ---------------------------------------------------------------------------
#
# Only the DETAIL page is exercised here, deliberately. The Library's
# Artifacts band is the live inventory surface (`/apps` 302s into it whenever
# the feature is on and the caller has a visible app row), and its rows link to
# `/apps/detail/<slug>` (`app/web/router.py::library_page`) — so the detail
# page's URL field is the only place a viewer is offered the app itself.
# `data_apps.html` keeps the same corrected condition for consistency, but it
# renders its table only on the fallback path the redirect leaves behind (the
# caller has nothing visible), where there is no row to assert on.
#
# `reachable` answers TWO gates the proxy applies in order, so both are pinned:
# whether the deployment can serve hosted apps at all, and whether this app's
# state is one the proxy serves from.


def _set_app_columns(slug: str, **columns) -> None:
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        repo = DataAppsRepository(conn)
        repo.update(repo.get_by_slug(slug)["id"], **columns)
    finally:
        conn.close()


