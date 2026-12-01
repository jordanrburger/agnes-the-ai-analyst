"""Tests for the control-plane REST API (`/api/data-apps/...`).

Follows the fixture idiom of ``tests/test_data_apps_git.py``'s
``data_apps_git_env`` — real user + PAT rows via the DuckDB repos, feature
flag flipped on in an ``instance.yaml`` overlay, a real ``TestClient(app)``.

``fake_runner``/``dead_runner`` monkeypatch the module-level
``app.api.data_apps._runner`` indirection (the documented seam) with a stub
recording ``up_calls``/``stop_calls``/``logs_calls`` or one that always
raises ``RunnerUnavailable``.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import uuid
from datetime import UTC

import pytest
import yaml
from cryptography.fernet import Fernet

from src.data_apps.runner_client import RunnerError, RunnerUnavailable


def _auth(pat: str) -> dict:
    return {"Authorization": f"Bearer {pat}"}


@pytest.fixture
def api_env(e2e_env, monkeypatch, shared_app):
    """Real user/token/group rows + TestClient(app), data_apps enabled."""
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.repositories.access_tokens import AccessTokenRepository
    from src.repositories.resource_grants import ResourceGrantsRepository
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

        ugm = UserGroupMembersRepository(conn)
        ugm.add_member("admin1", admin_gid, source="system_seed")
        # `owner1` is a plain (non-admin) account that HOLDS the authoring
        # capability, `other1` is a plain account that does not. That split is
        # what lets one file assert both halves of the gate: the authoring
        # tests read as "an authorised analyst can still do this", and
        # `TestAuthoringCapabilityGate` as "an ordinary account cannot".
        authors = ug.create(name="App authors", description="test")
        ugm.add_member("owner1", authors["id"], source="system_seed")
        ResourceGrantsRepository(conn).create(
            group_id=authors["id"],
            resource_type="data_app_authoring",
            resource_id="data_app_authoring",
        )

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


@pytest.fixture
def client_as_user(api_env):
    c = api_env["client"]
    headers = _auth(api_env["owner_pat"])

    class _Wrapped:
        def get(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.get(url, **kw)

        def post(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.post(url, **kw)

        def put(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.put(url, **kw)

        def patch(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.patch(url, **kw)

        def delete(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.delete(url, **kw)

    return _Wrapped()


@pytest.fixture
def client_as_other_user(api_env):
    c = api_env["client"]
    headers = _auth(api_env["other_pat"])

    class _Wrapped:
        def get(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.get(url, **kw)

        def post(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.post(url, **kw)

        def put(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.put(url, **kw)

        def delete(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.delete(url, **kw)

    return _Wrapped()


@pytest.fixture
def admin_client(api_env):
    c = api_env["client"]
    headers = _auth(api_env["admin_pat"])

    class _Wrapped:
        def get(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.get(url, **kw)

        def post(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.post(url, **kw)

        def put(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.put(url, **kw)

        def delete(self, url, **kw):
            kw.setdefault("headers", headers)
            return c.delete(url, **kw)

    return _Wrapped()


def _on_event_loop() -> bool:
    """True when the caller is executing on the asyncio event-loop thread.

    ``asyncio.get_running_loop()`` only succeeds inside a running loop's own
    thread; from an anyio worker thread (where ``run_in_threadpool`` puts a
    blocking callable) it raises ``RuntimeError``. That makes it a precise,
    non-flaky probe for "did this blocking runner call execute ON the single
    uvicorn event loop" — see ``TestRunnerCallsAreOffloaded``.
    """
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


class _FakeRunner:
    def __init__(self):
        self.up_calls = []
        self.stop_calls = []
        self.logs_calls = []
        # (method, ran_on_event_loop) for every call — see `_on_event_loop`.
        self.thread_checks = []
        self._status = {"container": "running", "ready": True}

    def up(self, slug, spec, config_json):
        self.thread_checks.append(("up", _on_event_loop()))
        self.up_calls.append((slug, spec, config_json))
        return {"container": "running", "ready": True}

    def stop(self, slug, mode="recreate"):
        self.thread_checks.append(("stop", _on_event_loop()))
        self.stop_calls.append((slug, mode))
        return {"container": "stopped", "ready": False}

    def resume(self, slug):
        self.thread_checks.append(("resume", _on_event_loop()))
        return {"container": "running", "ready": True}

    def status(self, slug, serving=False):
        self.thread_checks.append(("status", _on_event_loop()))
        return self._status

    def logs(self, slug, tail=200):
        self.thread_checks.append(("logs", _on_event_loop()))
        self.logs_calls.append((slug, tail))
        return "log line 1\nlog line 2\n"

    def on_loop(self) -> list[str]:
        return [name for name, on_loop in self.thread_checks if on_loop]


class _DeadRunner:
    def up(self, slug, spec, config_json):
        raise RunnerUnavailable("connection refused")

    def stop(self, slug, mode="recreate"):
        raise RunnerUnavailable("connection refused")

    def resume(self, slug):
        raise RunnerUnavailable("connection refused")

    def status(self, slug):
        raise RunnerUnavailable("connection refused")

    def logs(self, slug, tail=200):
        raise RunnerUnavailable("connection refused")


@pytest.fixture
def fake_runner(monkeypatch):
    import app.api.data_apps as data_apps_api

    runner = _FakeRunner()
    monkeypatch.setattr(data_apps_api, "_runner", lambda: runner)
    return runner


@pytest.fixture
def dead_runner(monkeypatch):
    import app.api.data_apps as data_apps_api

    runner = _DeadRunner()
    monkeypatch.setattr(data_apps_api, "_runner", lambda: runner)
    return runner


def _seed_app_with_commit(data_dir, slug="sapp", owner_id="owner1", extra_files: dict | None = None):
    """Register a `data_apps` row + materialize its bare repo with one
    commit on `main` — the shape `deploy` needs to succeed.

    `extra_files` (repo-relative path -> text content) lets a caller seed
    ``agnes-config/tables.json`` (task F's deploy-time apply hook) alongside
    the app's own source in the same commit.
    """
    from src.data_apps.git_repos import init_app_repo
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        DataAppsRepository(conn).create(slug=slug, name=slug.upper(), owner_user_id=owner_id)
    finally:
        conn.close()

    repo_dir = init_app_repo(slug)
    work = data_dir / f"work-{slug}"
    subprocess.run(["git", "clone", str(repo_dir), str(work)], check=True, capture_output=True)
    (work / "app.py").write_text("print('hi')")
    for rel_path, content in (extra_files or {}).items():
        target = work / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "c1"],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)


def _seed_empty_app(slug="empty1", owner_id="owner1"):
    from src.data_apps.git_repos import init_app_repo
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        DataAppsRepository(conn).create(slug=slug, name=slug.upper(), owner_user_id=owner_id)
    finally:
        conn.close()
    init_app_repo(slug)


def _seed_external_app(slug="eapp", owner_id="owner1", repo_url="https://example.com/org/app.git", repo_branch="main"):
    """Register a `repo_mode="external"` app row — no internal bare repo is
    ever created for these (`init_app_repo` is internal-only at create), so
    deploy must never touch `fast_forward_live`."""
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        DataAppsRepository(conn).create(
            slug=slug,
            name=slug.upper(),
            owner_user_id=owner_id,
            repo_mode="external",
            repo_url=repo_url,
            repo_branch=repo_branch,
        )
    finally:
        conn.close()


@pytest.fixture
def seeded_repo_with_commit(api_env):
    _seed_app_with_commit(api_env["data_dir"], slug="sapp", owner_id="owner1")
    return "sapp"


@pytest.fixture
def running_idle_app(api_env):
    """A `running` app whose `last_request_at` is far in the past — should
    be picked up by `list_idle`."""
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        repo = DataAppsRepository(conn)
        app_id = repo.create(slug="sapp", name="S", owner_user_id="owner1", idle_timeout_s=300)
        repo.set_state(app_id, "running")
        conn.execute(
            "UPDATE data_apps SET last_request_at = now() - INTERVAL 2 HOUR WHERE id = ?",
            [app_id],
        )
    finally:
        conn.close()
    return "sapp"


@pytest.fixture
def running_active_app(api_env):
    """A `running` app whose `last_request_at` is recent (now) — mirrors
    `running_idle_app` but must NOT be picked up by the reap-idle sweep."""
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        repo = DataAppsRepository(conn)
        app_id = repo.create(slug="active2", name="Active2", owner_user_id="owner1", idle_timeout_s=300)
        repo.set_state(app_id, "running")
        conn.execute("UPDATE data_apps SET last_request_at = now() WHERE id = ?", [app_id])
    finally:
        conn.close()
    return "active2"


@pytest.fixture
def running_idle_app_with_token(api_env):
    """Like `running_idle_app`, but with a real service token attached —
    proves reap-idle's SLEEP transition must NOT revoke it (unlike explicit
    stop/delete): a sleeping app needs its token to wake later."""
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.repositories.access_tokens import AccessTokenRepository
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        repo = DataAppsRepository(conn)
        app_id = repo.create(slug="idletok", name="IdleTok", owner_user_id="owner1", idle_timeout_s=300)
        repo.set_state(app_id, "running")
        conn.execute(
            "UPDATE data_apps SET last_request_at = now() - INTERVAL 2 HOUR WHERE id = ?",
            [app_id],
        )
        tid = str(uuid.uuid4())
        jwt_token = create_access_token("owner1", "owner@test.local", token_id=tid, typ="pat")
        AccessTokenRepository(conn).create(
            id=tid,
            user_id="owner1",
            name="data-app:idletok",
            token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
            prefix=tid.replace("-", "")[:8],
            expires_at=None,
        )
        repo.update(app_id, service_token_id=tid)
    finally:
        conn.close()
    return "idletok", tid


@pytest.fixture
def running_dead_container_app(api_env):
    """A `running` row whose container is actually dead. A first-deploy crash
    loop lands in `running` (not `deploying`), so the stale-deploying scan
    never sees it. `updated_at` far in the past (past the start grace);
    `last_request_at` recent so the idle sweep itself would skip it — only the
    reconcile scan should catch it."""
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        repo = DataAppsRepository(conn)
        app_id = repo.create(slug="crash1", name="Crash1", owner_user_id="owner1", idle_timeout_s=300)
        repo.set_state(app_id, "running")
        conn.execute(
            "UPDATE data_apps SET updated_at = now() - INTERVAL 20 MINUTE, last_request_at = now() WHERE id = ?",
            [app_id],
        )
    finally:
        conn.close()
    return "crash1"


@pytest.fixture
def stale_deploying_app(api_env):
    """A `deploying` app whose `updated_at` is far in the past — a wake or
    operator-deploy that never finished. Should be recovered (-> `error`)
    by the reap-idle sweep's stale-deploying scan."""
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        repo = DataAppsRepository(conn)
        app_id = repo.create(slug="stuck1", name="Stuck1", owner_user_id="owner1")
        repo.set_state(app_id, "deploying", "waking")
        conn.execute(
            "UPDATE data_apps SET updated_at = now() - INTERVAL 20 MINUTE WHERE id = ?",
            [app_id],
        )
    finally:
        conn.close()
    return "stuck1"


@pytest.fixture
def fresh_deploying_app(api_env):
    """A `deploying` app whose `updated_at` is recent — mirrors
    `stale_deploying_app` but must NOT be touched by the sweep (a wake that's
    genuinely still in flight)."""
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        repo = DataAppsRepository(conn)
        app_id = repo.create(slug="fresh1", name="Fresh1", owner_user_id="owner1")
        repo.set_state(app_id, "deploying", "waking")
    finally:
        conn.close()
    return "fresh1"


class TestCrud:
    def test_create_and_quota(self, client_as_user):
        for i in range(3):
            r = client_as_user.post("/api/data-apps", json={"slug": f"a{i}", "name": f"A{i}"})
            assert r.status_code == 201, r.text
        r = client_as_user.post("/api/data-apps", json={"slug": "a3", "name": "A3"})
        assert r.status_code == 403
        assert r.json()["detail"] == "app_quota_exceeded"

    def test_create_quota_race_lease_conflict(self, client_as_user, monkeypatch):
        """When the create-lease can't be acquired for a non-admin caller
        (already held by a concurrent request for the same user), create
        is rejected rather than racing the count-then-create quota check."""
        import app.coordination.factory as coord_factory

        class _AlwaysBusyBackend:
            def lease_acquire(self, name, holder_id, *, ttl_s):
                return False

            def lease_release(self, name, holder_id):
                pass

        monkeypatch.setattr(coord_factory, "coordination", lambda: _AlwaysBusyBackend())
        r = client_as_user.post("/api/data-apps", json={"slug": "racy1", "name": "R"})
        assert r.status_code == 409
        assert r.json()["detail"] == "create_in_progress"

    def test_create_returns_git_url(self, client_as_user):
        r = client_as_user.post("/api/data-apps", json={"slug": "gitcheck", "name": "G"})
        assert r.status_code == 201
        body = r.json()
        assert body["slug"] == "gitcheck"
        assert "data-apps.git/gitcheck" in body["git_url"]
        assert "id" in body

    def test_slug_validation(self, client_as_user):
        r = client_as_user.post("/api/data-apps", json={"slug": "Bad_Slug", "name": "x"})
        assert r.status_code == 400

    @pytest.mark.parametrize(
        ("payload", "error"),
        [
            ({"name": ""}, "invalid_name"),
            ({"name": "   "}, "invalid_name"),
            ({"name": "x" * 101}, "invalid_name"),
            ({"name": "ok", "description": "d" * 501}, "invalid_description"),
        ],
    )
    def test_create_refuses_bad_name_and_description(self, client_as_user, payload, error):
        r = client_as_user.post("/api/data-apps", json={"slug": "valid1", **payload})
        assert r.status_code == 422
        assert r.json()["detail"]["error"] == error
        r = client_as_user.post(
            "/api/data-apps",
            json={
                "slug": "valid2",
                "repo_mode": "linked",
                "external_url": "https://example.com/",
                **payload,
            },
        )
        assert r.status_code == 422
        assert r.json()["detail"]["error"] == error

    def test_create_accepts_name_and_description_at_the_limit(self, client_as_user):
        r = client_as_user.post(
            "/api/data-apps", json={"slug": "edge1", "name": f"  {'n' * 100}  ", "description": "d" * 500}
        )
        assert r.status_code == 201, r.text
        assert client_as_user.get("/api/data-apps/edge1").json()["name"] == "n" * 100
        assert client_as_user.patch("/api/data-apps/edge1", json={"description": "e" * 501}).status_code == 422
        assert client_as_user.patch("/api/data-apps/edge1", json={"description": "e" * 500}).status_code == 200

    def test_reserved_slug_rejected(self, client_as_user):
        """ "detail" is a literal path segment the web UI's
        `GET /apps/detail/{slug}` route owns (app/web/router.py's
        `apps_web_router`) — a data app named "detail" would have its own
        sub-paths swallowed by that route instead of reaching the proxy.
        Rejected at create time (`src.data_apps.spec.RESERVED_SLUGS`) so the
        collision can never happen, rather than relying on route-registration
        order alone."""
        r = client_as_user.post("/api/data-apps", json={"slug": "detail", "name": "x"})
        assert r.status_code == 400
        assert r.json()["detail"] == "reserved_slug"

    def test_git_slug_rejected(self, client_as_user):
        """A data app named "git" would make ``_rmtree_config_dir`` delete
        ``${DATA_DIR}/apps/git`` — which is not that app's config directory but
        the *shared* store every app's bare repo lives in
        (``src.data_apps.git_repos.repo_path`` → ``apps/git/<slug>.git``). One
        `DELETE /api/data-apps/git` would take every other hosted app's git
        history with it. `SLUG_RE` accepts "git", so the create-time guard is
        what has to stop it."""
        r = client_as_user.post("/api/data-apps", json={"slug": "git", "name": "x"})
        assert r.status_code == 400
        assert r.json()["detail"] == "reserved_slug"

    def test_rmtree_config_dir_refuses_the_shared_repo_root(self, tmp_path, monkeypatch):
        """Belt and braces for the check above: even if a "git"-slugged row
        reached the database some other way (a pre-existing row from before the
        guard, a direct insert), the delete path itself must refuse to remove
        the shared repo root."""
        from app.api.data_apps import _rmtree_config_dir

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        repo_root = tmp_path / "apps" / "git"
        (repo_root / "other-app.git").mkdir(parents=True)
        _rmtree_config_dir("git")
        assert (repo_root / "other-app.git").exists(), "the shared bare-repo store was deleted"

    def test_duplicate_slug_conflict(self, client_as_user):
        r1 = client_as_user.post("/api/data-apps", json={"slug": "dupe", "name": "One"})
        assert r1.status_code == 201
        r2 = client_as_user.post("/api/data-apps", json={"slug": "dupe", "name": "Two"})
        assert r2.status_code == 409

    def test_list_hides_secrets(self, client_as_user):
        client_as_user.post("/api/data-apps", json={"slug": "sh", "name": "SH"})
        rows = client_as_user.get("/api/data-apps").json()
        assert rows
        row = next(r for r in rows if r["slug"] == "sh")
        assert "secrets_enc" not in row
        assert "service_token_id" not in row
        assert row["url"] == "/apps/sh/"

    def test_feature_disabled_404s(self, api_env, monkeypatch):
        from app import instance_config

        original = instance_config._instance_config
        instance_config._instance_config = {**(original or {}), "data_apps": {"enabled": False}}
        try:
            c = api_env["client"]
            r = c.get("/api/data-apps", headers=_auth(api_env["owner_pat"]))
            assert r.status_code == 404
            assert r.json()["detail"] == "data_apps_disabled"
        finally:
            instance_config._instance_config = original


class TestDetailRbac:
    def test_owner_can_view(self, client_as_user):
        client_as_user.post("/api/data-apps", json={"slug": "rbac1", "name": "R"})
        r = client_as_user.get("/api/data-apps/rbac1")
        assert r.status_code == 200

    def test_stranger_forbidden(self, client_as_user, client_as_other_user):
        client_as_user.post("/api/data-apps", json={"slug": "rbac2", "name": "R"})
        r = client_as_other_user.get("/api/data-apps/rbac2")
        assert r.status_code == 403

    def test_admin_can_view(self, client_as_user, admin_client):
        client_as_user.post("/api/data-apps", json={"slug": "rbac3", "name": "R"})
        r = admin_client.get("/api/data-apps/rbac3")
        assert r.status_code == 200

    def test_granted_group_can_view(self, client_as_user, client_as_other_user, api_env):
        client_as_user.post("/api/data-apps", json={"slug": "rbac4", "name": "R"})

        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository
        from src.repositories.user_group_members import UserGroupMembersRepository
        from src.repositories.user_groups import UserGroupsRepository

        conn = get_system_db()
        try:
            gid = UserGroupsRepository(conn).create(name="Viewers", description="d")["id"]
            UserGroupMembersRepository(conn).add_member("other1", gid, source="admin")
            ResourceGrantsRepository(conn).create(group_id=gid, resource_type="data_app", resource_id="rbac4")
        finally:
            conn.close()

        r = client_as_other_user.get("/api/data-apps/rbac4")
        assert r.status_code == 200

    def test_granted_group_does_not_see_drafts(self, client_as_user, client_as_other_user, seeded_repo_with_commit):
        """A read `resource_grants` row on the parent app lets a non-owner
        view the app itself, but must not expose in-progress draft
        branch/state/URL metadata (that's owner/Admin-only, same gate as
        the draft-mutating endpoints) — a grantee response must omit the
        `drafts` key entirely, not just return it empty."""
        client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"})

        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository
        from src.repositories.user_group_members import UserGroupMembersRepository
        from src.repositories.user_groups import UserGroupsRepository

        conn = get_system_db()
        try:
            gid = UserGroupsRepository(conn).create(name="Viewers", description="d")["id"]
            UserGroupMembersRepository(conn).add_member("other1", gid, source="admin")
            ResourceGrantsRepository(conn).create(group_id=gid, resource_type="data_app", resource_id="sapp")
        finally:
            conn.close()

        r_owner = client_as_user.get("/api/data-apps/sapp")
        assert r_owner.status_code == 200 and len(r_owner.json()["drafts"]) == 1

        r_grantee = client_as_other_user.get("/api/data-apps/sapp")
        assert r_grantee.status_code == 200
        assert "drafts" not in r_grantee.json()

    def test_list_marks_an_app_sent_to_a_group_you_are_in(
        self, client_as_user, client_as_other_user, admin_client, api_env
    ):
        client_as_user.post("/api/data-apps", json={"slug": "sent1", "name": "Sent"})

        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository
        from src.repositories.user_group_members import UserGroupMembersRepository
        from src.repositories.user_groups import UserGroupsRepository

        conn = get_system_db()
        try:
            gid = UserGroupsRepository(conn).create(name="Readers", description="d")["id"]
            UserGroupMembersRepository(conn).add_member("other1", gid, source="admin")
            ResourceGrantsRepository(conn).create(group_id=gid, resource_type="data_app", resource_id="sent1")
        finally:
            conn.close()

        def row(client):
            return next(a for a in client.get("/api/data-apps").json() if a["slug"] == "sent1")

        assert row(client_as_other_user)["sent_to_me"] is True
        assert row(client_as_other_user)["visibility"] == "shared"
        assert row(client_as_user)["sent_to_me"] is False
        assert row(admin_client)["sent_to_me"] is False

    def test_missing_app_404s(self, client_as_user):
        r = client_as_user.get("/api/data-apps/does-not-exist")
        assert r.status_code == 404


class TestDeploy:
    def test_deploy_happy_path(self, client_as_user, fake_runner, seeded_repo_with_commit):
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 200, r.text
        assert fake_runner.up_calls

        slug, spec, config_json = fake_runner.up_calls[0]
        assert slug == "sapp"
        assert "dataApp" in config_json
        # Internal host, now with the push token embedded (the runtime image
        # won't add creds to a plain-HTTP clone URL — src/data_apps/spec.py).
        assert config_json["dataApp"]["git"]["repository"].startswith("http://agnes:")
        assert "@app:8000/data-apps.git/" in config_json["dataApp"]["git"]["repository"]
        assert "secrets" in config_json["dataApp"]

        row = client_as_user.get("/api/data-apps/sapp").json()
        assert row["state"] == "running"
        assert row["deployed_sha"]

    def test_deploy_forbidden_for_stranger(
        self, client_as_user, client_as_other_user, fake_runner, seeded_repo_with_commit
    ):
        r = client_as_other_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 403

    def test_deploy_empty_repo_conflict(self, client_as_user, fake_runner, api_env):
        _seed_empty_app(slug="empty1", owner_id="owner1")
        r = client_as_user.post("/api/data-apps/empty1/deploy", json={})
        assert r.status_code == 409
        assert r.json()["detail"] == "deploy_empty_repo"

    def test_deploy_refuses_a_target_that_did_not_resolve_before_the_exposure_scan(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        import app.api.data_apps as data_apps_api
        from src.data_apps import git_repos

        real_resolve = git_repos.resolve_ref
        live_before = real_resolve("sapp", git_repos.LIVE_REF)
        short = real_resolve("sapp", "main")[:8]
        calls: list[str] = []

        def resolve_appearing_later(slug, ref):
            calls.append(ref)
            if ref == short and calls.count(short) == 1:
                return None
            return real_resolve(slug, ref)

        monkeypatch.setattr(data_apps_api, "resolve_ref", resolve_appearing_later)
        monkeypatch.setattr(git_repos, "resolve_ref", resolve_appearing_later)

        r = client_as_user.post("/api/data-apps/sapp/deploy", json={"sha": short})

        assert r.status_code == 400
        assert real_resolve("sapp", git_repos.LIVE_REF) == live_before
        assert calls.count(short) == 1

    def test_runner_down_sets_error(self, client_as_user, dead_runner, seeded_repo_with_commit):
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 502
        assert r.json()["detail"] == "runner_unavailable"

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("sapp")
        finally:
            conn.close()
        assert row["state"] == "error"

    def test_runner_error_sets_error(self, client_as_user, monkeypatch, seeded_repo_with_commit):
        import app.api.data_apps as data_apps_api

        class _ErrRunner:
            def up(self, slug, spec, config_json):
                raise RunnerError(500, "boom")

        monkeypatch.setattr(data_apps_api, "_runner", lambda: _ErrRunner())
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 502
        # The sidecar ANSWERED — saying "unavailable" sends the operator to
        # look at a process that is in fact healthy. Carry its own words.
        assert r.json()["detail"] == "runner_error: boom"

    def test_full_host_frees_a_paused_chat_sandbox_and_retries(
        self, client_as_user, monkeypatch, seeded_repo_with_commit
    ):
        import asyncio
        import threading
        import types

        import app.api.data_apps as data_apps_api
        import app.chat.manager as chat_manager

        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, daemon=True)
        thread.start()
        reclaims = []

        async def _reclaim_oldest():
            reclaims.append(1)
            return True

        stub = types.SimpleNamespace(_reclaim_oldest_paused_sandbox=_reclaim_oldest)
        stub.reclaim_paused_sandbox_before = types.MethodType(
            chat_manager.ChatManager.reclaim_paused_sandbox_before, stub
        )

        async def _install():
            stub._reclaim_lock = asyncio.Lock()
            chat_manager.set_current_chat_manager(stub)

        asyncio.run_coroutine_threadsafe(_install(), loop).result(5)
        try:
            calls = []

            class _FullOnceRunner:
                def up(self, slug, spec, config_json):
                    calls.append(slug)
                    if len(calls) == 1:
                        raise RunnerError(503, "host_memory_capacity_exceeded")
                    return {"status": "started"}

                def status(self, slug):
                    return {"container": "running", "ready": True}

            monkeypatch.setattr(data_apps_api, "_runner", lambda: _FullOnceRunner())
            r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
            assert r.status_code in (200, 202), r.text
            assert calls == ["sapp", "sapp"] and reclaims == [1]

            asyncio.run_coroutine_threadsafe(stub._reclaim_lock.acquire(), loop).result(5)
            assert chat_manager.reclaim_paused_sandbox_from_thread(timeout=0.2) is False
            loop.call_soon_threadsafe(stub._reclaim_lock.release)

            async def _after_queued_waiters():
                async with stub._reclaim_lock:
                    pass

            asyncio.run_coroutine_threadsafe(_after_queued_waiters(), loop).result(5)
            assert reclaims == [1]
        finally:
            chat_manager._current_manager = None
            chat_manager._current_loop = None
            loop.call_soon_threadsafe(loop.stop)
            thread.join(5)
            loop.close()

        calls.clear()
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 502
        assert r.json()["detail"] == "runner_error: host_memory_capacity_exceeded"
        assert calls == ["sapp"]

    def test_runner_error_surfaces_the_runner_detail_verbatim(
        self, client_as_user, monkeypatch, seeded_repo_with_commit
    ):
        """The real incident: a cold 1.3 GB image pull blew docker-py's
        timeout, the retried create raised ImageNotFound, and the runner
        answered 400 `image_not_found` — which the app reported as
        `runner_unavailable`, sending the investigation at a healthy sidecar.
        The runner's own code must reach the caller."""
        import app.api.data_apps as data_apps_api

        class _ImageMissingRunner:
            def up(self, slug, spec, config_json):
                raise RunnerError(400, "image_not_found")

        monkeypatch.setattr(data_apps_api, "_runner", lambda: _ImageMissingRunner())
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 502
        assert r.json()["detail"] == "runner_error: image_not_found"

        # ...and the same words must be readable afterwards off the detail
        # endpoint, which is where a returning operator actually looks.
        detail = client_as_user.get("/api/data-apps/sapp").json()
        assert detail["state"] == "error"
        assert detail["state_detail"] == "image_not_found"

    def test_logs_distinguishes_answered_runner_from_dead_one(
        self, client_as_user, monkeypatch, seeded_repo_with_commit
    ):
        """`GET /logs` collapsed both failure modes too, so the one button an
        operator presses next reported the sidecar as down whatever happened."""
        import app.api.data_apps as data_apps_api

        class _NoContainerRunner:
            def logs(self, slug, tail=200):
                raise RunnerError(404, "not_found")

        monkeypatch.setattr(data_apps_api, "_runner", lambda: _NoContainerRunner())
        r = client_as_user.get("/api/data-apps/sapp/logs")
        assert r.status_code == 502
        assert r.json()["detail"] == "runner_error: not_found"

    def test_deploy_runner_down_rolls_back_new_token(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        """A failed redeploy must not leave a dangling, unused service PAT
        live, and must not clobber the still-working previous token."""
        r1 = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r1.status_code == 200

        from src.db import get_system_db
        from src.repositories.access_tokens import AccessTokenRepository
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            old_token_id = DataAppsRepository(conn).get_by_slug("sapp")["service_token_id"]
            tokens_before = {t["id"] for t in AccessTokenRepository(conn).list_for_user("owner1")}
        finally:
            conn.close()
        assert old_token_id

        import app.api.data_apps as data_apps_api

        monkeypatch.setattr(data_apps_api, "_runner", lambda: _DeadRunner())
        r2 = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r2.status_code == 502
        assert r2.json()["detail"] == "runner_unavailable"

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("sapp")
            tokens_after = AccessTokenRepository(conn).list_for_user("owner1")
            old_token_row = AccessTokenRepository(conn).get_by_id(old_token_id)
        finally:
            conn.close()

        # Row's service_token_id is restored to the pre-attempt (old) value.
        assert row["service_token_id"] == old_token_id
        # The previously-working token must survive a failed redeploy —
        # a sleeping-but-deployed app must still be able to wake with it.
        assert old_token_row["revoked_at"] is None

        # A deploy mints TWO credentials — the app's `data-app:` service token
        # and the container's `data-app-git:` clone token (they differ in scope
        # and lifetime; see `_mint_container_git_token`). Neither reached a
        # container on a failed attempt, so BOTH must be revoked: a live git
        # credential for an app that never deployed is exactly the dangling
        # PAT this test exists to prevent.
        new_token_ids = {t["id"] for t in tokens_after} - tokens_before
        assert len(new_token_ids) == 2, sorted(new_token_ids)
        conn = get_system_db()
        try:
            new_rows = [AccessTokenRepository(conn).get_by_id(tid) for tid in new_token_ids]
        finally:
            conn.close()
        assert all(r["revoked_at"] is not None for r in new_rows), [(r["name"], r["revoked_at"]) for r in new_rows]
        assert any("data-app-git:" in r["name"] for r in new_rows), [r["name"] for r in new_rows]

    def test_deploy_redeploy_revokes_old_stores_new(self, client_as_user, fake_runner, seeded_repo_with_commit):
        r1 = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r1.status_code == 200

        from src.db import get_system_db
        from src.repositories.access_tokens import AccessTokenRepository
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            old_token_id = DataAppsRepository(conn).get_by_slug("sapp")["service_token_id"]
        finally:
            conn.close()

        r2 = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r2.status_code == 200

        conn = get_system_db()
        try:
            new_token_id = DataAppsRepository(conn).get_by_slug("sapp")["service_token_id"]
            old_token_row = AccessTokenRepository(conn).get_by_id(old_token_id)
        finally:
            conn.close()

        assert new_token_id != old_token_id
        assert old_token_row["revoked_at"] is not None

    def test_deploy_external_repo_happy_path(self, client_as_user, fake_runner, api_env):
        """External-repo apps never get an internal bare repo (`init_app_repo`
        is internal-only at create), so deploy must not go through
        `fast_forward_live` — the runtime clones HEAD of `repo_branch` at
        boot instead of a pinned internal sha."""
        _seed_external_app(
            slug="eapp", owner_id="owner1", repo_url="https://example.com/org/app.git", repo_branch="main"
        )
        r = client_as_user.post("/api/data-apps/eapp/deploy", json={})
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "running"
        assert r.json()["deployed_sha"] == ""

        assert fake_runner.up_calls
        slug, spec, config_json = fake_runner.up_calls[0]
        assert slug == "eapp"
        git = config_json["dataApp"]["git"]
        assert git["repository"] == "https://example.com/org/app.git"
        assert git["branch"] == "main"
        assert "username" not in git
        assert "#password" not in git

        # Service token is still minted for the platform API even though no
        # internal git credential is handed to the container.
        assert "AGNES_TOKEN" in config_json["dataApp"]["secrets"]

        row = client_as_user.get("/api/data-apps/eapp").json()
        assert row["state"] == "running"
        assert row["deployed_sha"] == ""

    def test_deploy_external_repo_with_sha_rejected(self, client_as_user, fake_runner, api_env):
        _seed_external_app(slug="eapp2", owner_id="owner1")
        r = client_as_user.post("/api/data-apps/eapp2/deploy", json={"sha": "abcdef0"})
        assert r.status_code == 400
        assert r.json()["detail"] == "external_repo_sha_unsupported"
        assert not fake_runner.up_calls

    def test_deploy_dev_mode_on_draft(self, client_as_user, fake_runner, seeded_repo_with_commit):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        r = client_as_user.post(f"/api/data-apps/{d['slug']}/deploy", json={"mode": "dev"})
        assert r.status_code == 200, r.text
        slug, spec, cfg = fake_runner.up_calls[-1]
        assert slug == d["slug"]
        assert cfg["dataApp"]["git"]["branch"] == "init"  # draft branch, not agnes-live
        assert cfg["dataApp"]["git"]["repository"].endswith("/data-apps.git/sapp")  # PARENT repo

    def test_deploy_dev_requires_draft(self, client_as_user, fake_runner, seeded_repo_with_commit):
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={"mode": "dev"})
        assert r.status_code == 400 and r.json()["detail"] == "dev_requires_draft"

    def test_deploy_prod_on_draft_rejected(self, client_as_user, fake_runner, seeded_repo_with_commit):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        r = client_as_user.post(f"/api/data-apps/{d['slug']}/deploy", json={})
        assert r.status_code == 400 and r.json()["detail"] == "prod_on_draft"


class TestDeployTablesFile:
    """Deploy-time `agnes-config/tables.json` (task F) — never blocks the
    deploy below, whatever the outcome. This suite runs on the DuckDB
    app-state backend (`api_env`), so a genuinely VALID file still can't be
    applied end-to-end here: `data_app_tables` is PG-only (A3), and that
    specific contract is covered separately in
    `tests/db_pg/test_data_app_tables_api_pg.py`."""

    def test_no_tables_file_is_reported_as_skipped(self, client_as_user, fake_runner, seeded_repo_with_commit):
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 200, r.text
        assert r.json()["tables"] == {"status": "skipped", "reason": "no_file"}

    def test_external_repo_is_reported_as_skipped(self, client_as_user, fake_runner, api_env):
        _seed_external_app(
            slug="eapp3", owner_id="owner1", repo_url="https://example.com/org/app.git", repo_branch="main"
        )
        r = client_as_user.post("/api/data-apps/eapp3/deploy", json={})
        assert r.status_code == 200, r.text
        assert r.json()["tables"] == {"status": "skipped", "reason": "external_repo"}

    def test_invalid_json_is_an_error_but_never_blocks_the_deploy(self, client_as_user, fake_runner, api_env):
        _seed_app_with_commit(
            api_env["data_dir"],
            slug="badtables",
            owner_id="owner1",
            extra_files={"agnes-config/tables.json": "not json at all"},
        )
        r = client_as_user.post("/api/data-apps/badtables/deploy", json={})
        assert r.status_code == 200, r.text
        tables = r.json()["tables"]
        assert tables["status"] == "error"
        assert tables["error"] == "tables_file_invalid_json"

    def test_valid_file_on_duckdb_backend_reports_requires_postgres_backend(self, client_as_user, fake_runner, api_env):
        """A well-formed file that CAN be parsed still can't be applied here
        — `data_app_tables` is Postgres-only (A3 PG-first ratchet) — but that
        must surface as a distinct, named error rather than an unhandled 500
        or a silent no-op indistinguishable from "no file present"."""
        tables_json = '{"tables": {"answers": {"columns": [{"name": "q1", "type": "VARCHAR"}]}}}'
        _seed_app_with_commit(
            api_env["data_dir"],
            slug="pgonlytables",
            owner_id="owner1",
            extra_files={"agnes-config/tables.json": tables_json},
        )
        r = client_as_user.post("/api/data-apps/pgonlytables/deploy", json={})
        assert r.status_code == 200, r.text
        tables = r.json()["tables"]
        assert tables["status"] == "error"
        assert tables["error"] == "requires_postgres_backend"

    def test_dev_mode_reads_the_file_from_the_parent_repo_and_draft_branch(self, client_as_user, fake_runner, api_env):
        """Mirrors `redeploy_current`'s own clone-slug resolution: a draft
        shares its parent's repo and reads `agnes-config/tables.json` off
        its OWN pinned branch, not `agnes-live`. Landing on
        `requires_postgres_backend` (rather than `skipped: no_file`) is the
        proof the file was actually found and parsed at the right ref."""
        tables_json = '{"tables": {"answers": {"columns": [{"name": "q1", "type": "VARCHAR"}]}}}'
        _seed_app_with_commit(
            api_env["data_dir"],
            slug="devtables",
            owner_id="owner1",
            extra_files={"agnes-config/tables.json": tables_json},
        )
        d = client_as_user.post("/api/data-apps/devtables/drafts", json={"branch": "init"}).json()
        r = client_as_user.post(f"/api/data-apps/{d['slug']}/deploy", json={"mode": "dev"})
        assert r.status_code == 200, r.text
        tables = r.json()["tables"]
        assert tables["status"] == "error"
        assert tables["error"] == "requires_postgres_backend"


class TestLifecycleTablesBestEffortOnDuckDB:
    """`purge_all_for_app`/`_tables_left_in_catalog` reach the PG-only
    `data_app_tables` repo — on the DuckDB app-state backend that raises
    `RequiresPostgresBackend`, which must never break the lifecycle
    operation it's attached to (see `CLAUDE.md` -> "Dual-backend
    discipline")."""

    def test_delete_records_empty_tables_left_in_catalog(self, client_as_user, fake_runner, seeded_repo_with_commit):
        r = client_as_user.delete("/api/data-apps/sapp")
        assert r.status_code == 204, r.text

        from src.repositories import audit_repo

        rows, _ = audit_repo().query(action="data_app.delete", resource="data_app:sapp")
        assert rows, "data_app.delete audit row missing"
        params = rows[0]["params"]
        if isinstance(params, str):
            params = json.loads(params)
        assert params["tables_left_in_catalog"] == []


def _seed_app_with_bad_file(data_dir, slug="badapp", owner_id="owner1"):
    """Like `_seed_app_with_commit`, but the commit's tree carries a DA001
    finding (an exposed `express.static(__dirname)` root) — the fixture the
    deploy-check `warn`/`block` tests deploy."""
    from src.data_apps.git_repos import init_app_repo
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        DataAppsRepository(conn).create(slug=slug, name=slug.upper(), owner_user_id=owner_id)
    finally:
        conn.close()

    repo_dir = init_app_repo(slug)
    work = data_dir / f"work-{slug}"
    subprocess.run(["git", "clone", str(repo_dir), str(work)], check=True, capture_output=True)
    (work / "server").mkdir(parents=True, exist_ok=True)
    (work / "server" / "index.ts").write_text("app.use(express.static(__dirname));\n")
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "c1"],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)


def _set_deploy_check_mode(mode):
    """Overrides `data_apps.deploy_checks` in-process the same way
    `test_feature_disabled_404s` overrides `enabled` — returns the ORIGINAL
    `_instance_config` for the caller to restore in a `finally`."""
    from app import instance_config

    original = instance_config._instance_config
    instance_config._instance_config = {**(original or {}), "data_apps": {"enabled": True, "deploy_checks": mode}}
    return original


class TestDeployCheck:
    """Deploy-time exposure scan (#1946) — `POST .../deploy` wiring only;
    the rules themselves are unit-tested in test_data_apps_deploy_check.py."""

    def test_warn_mode_surfaces_findings_and_deploy_still_runs(self, client_as_user, fake_runner, api_env):
        _seed_app_with_bad_file(api_env["data_dir"], slug="badapp1")
        r = client_as_user.post("/api/data-apps/badapp1/deploy", json={})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["deploy_check"]["status"] == "warn"
        assert body["deploy_check"]["findings"][0]["rule_id"] == "DA001"
        assert fake_runner.up_calls

    def test_block_mode_refuses_deploy_and_never_advances_agnes_live(self, client_as_user, fake_runner, api_env):
        _seed_app_with_bad_file(api_env["data_dir"], slug="badapp2")
        from src.data_apps.git_repos import resolve_ref

        original = _set_deploy_check_mode("block")
        try:
            before = resolve_ref("badapp2", "agnes-live")
            r = client_as_user.post("/api/data-apps/badapp2/deploy", json={})
            assert r.status_code == 422
            assert r.json()["detail"]["error"] == "deploy_check_failed"
            assert r.json()["detail"]["deploy_check"]["findings"]
            assert not fake_runner.up_calls
            assert resolve_ref("badapp2", "agnes-live") == before
        finally:
            from app import instance_config

            instance_config._instance_config = original

    def test_external_repo_warn_mode_reports_skipped(self, client_as_user, fake_runner, api_env):
        _seed_external_app(slug="eappwarn", owner_id="owner1")
        r = client_as_user.post("/api/data-apps/eappwarn/deploy", json={})
        assert r.status_code == 200, r.text
        assert r.json()["deploy_check"] == {
            "status": "skipped",
            "findings": [],
            "rules_run": [],
            "files_scanned": 0,
            "skipped": "external_repo",
        }

    def test_external_repo_block_mode_refuses(self, client_as_user, fake_runner, api_env):
        _seed_external_app(slug="eappblock", owner_id="owner1")
        original = _set_deploy_check_mode("block")
        try:
            r = client_as_user.post("/api/data-apps/eappblock/deploy", json={})
            assert r.status_code == 422
            assert r.json()["detail"]["error"] == "deploy_check_unavailable_external_repo"
            assert not fake_runner.up_calls
        finally:
            from app import instance_config

            instance_config._instance_config = original

    def test_off_mode_omits_deploy_check_key(self, client_as_user, fake_runner, api_env):
        _seed_app_with_commit(api_env["data_dir"], slug="offapp")
        original = _set_deploy_check_mode("off")
        try:
            r = client_as_user.post("/api/data-apps/offapp/deploy", json={})
            assert r.status_code == 200, r.text
            assert "deploy_check" not in r.json()
        finally:
            from app import instance_config

            instance_config._instance_config = original


class TestStop:
    def test_stop_happy_path(self, client_as_user, fake_runner, seeded_repo_with_commit):
        client_as_user.post("/api/data-apps/sapp/deploy", json={})
        r = client_as_user.post("/api/data-apps/sapp/stop")
        assert r.status_code == 200
        assert fake_runner.stop_calls
        row = client_as_user.get("/api/data-apps/sapp").json()
        assert row["state"] == "stopped"

    def test_stop_forbidden_for_stranger(
        self, client_as_user, client_as_other_user, fake_runner, seeded_repo_with_commit
    ):
        r = client_as_other_user.post("/api/data-apps/sapp/stop")
        assert r.status_code == 403

    def test_stop_revokes_service_token(self, client_as_user, fake_runner, seeded_repo_with_commit):
        """Spec §8/§10: stop must revoke the app's service token (only sleep
        via reap-idle keeps it live, for wake) — see TestReap's
        `test_reap_idle_sleep_does_not_revoke_token` for the contrast."""
        client_as_user.post("/api/data-apps/sapp/deploy", json={})

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            token_id = DataAppsRepository(conn).get_by_slug("sapp")["service_token_id"]
        finally:
            conn.close()
        assert token_id

        r = client_as_user.post("/api/data-apps/sapp/stop")
        assert r.status_code == 200

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("sapp")
            from src.repositories.access_tokens import AccessTokenRepository

            token_row = AccessTokenRepository(conn).get_by_id(token_id)
        finally:
            conn.close()
        assert row["service_token_id"] == ""
        assert token_row["revoked_at"] is not None


class TestOpLeaseSerialization:
    """`dataapp:op:{slug}` — the lease shared by `deploy_data_app`,
    `stop_data_app`, and the ingress proxy's `_trigger_wake`
    (`app/api/data_apps_proxy.py`) so at most one runner-mutating
    operation is ever in flight per app. Regression coverage for the race
    flagged in PR #1002's review: `deploy_data_app`/`stop_data_app` used
    to call the runner directly with no lease at all, so a manual deploy
    could race an in-flight auto-wake for the same slug and both call
    `runner.up()` concurrently.
    """

    def test_deploy_409s_when_op_lease_held_elsewhere(self, client_as_user, fake_runner, seeded_repo_with_commit):
        """Simulates another in-flight operation (e.g. the proxy's
        `_trigger_wake`, which only releases the lease once its own wake
        work completes — see that function's docstring) already holding
        the lease for this slug. `deploy_data_app` must not proceed to
        `redeploy_current`."""
        from app.api.data_apps import release_op_lease, try_acquire_op_lease

        acquired, holder = try_acquire_op_lease("sapp")
        assert acquired
        try:
            r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
            assert r.status_code == 409
            assert r.json()["detail"] == "operation_in_progress"
            assert not fake_runner.up_calls
        finally:
            release_op_lease("sapp", holder)

    def test_stop_409s_when_op_lease_held_elsewhere(self, client_as_user, fake_runner, seeded_repo_with_commit):
        from app.api.data_apps import release_op_lease, try_acquire_op_lease

        client_as_user.post("/api/data-apps/sapp/deploy", json={})
        fake_runner.up_calls.clear()

        acquired, holder = try_acquire_op_lease("sapp")
        assert acquired
        try:
            r = client_as_user.post("/api/data-apps/sapp/stop")
            assert r.status_code == 409
            assert r.json()["detail"] == "operation_in_progress"
            assert not fake_runner.stop_calls
        finally:
            release_op_lease("sapp", holder)

    def test_delete_409s_when_op_lease_held_elsewhere(self, client_as_user, fake_runner, seeded_repo_with_commit):
        """`DELETE /{slug}` also calls `runner.stop()` (best-effort) — it must
        take the same op lease as deploy/stop so a delete can't race an
        in-flight deploy/wake and hit the unlocked `runner.up()` window."""
        from app.api.data_apps import release_op_lease, try_acquire_op_lease

        acquired, holder = try_acquire_op_lease("sapp")
        assert acquired
        try:
            r = client_as_user.delete("/api/data-apps/sapp")
            assert r.status_code == 409
            assert r.json()["detail"] == "operation_in_progress"
            assert not fake_runner.stop_calls
        finally:
            release_op_lease("sapp", holder)

    def test_concurrent_deploy_calls_never_overlap_inside_runner_up(
        self, client_as_user, monkeypatch, seeded_repo_with_commit
    ):
        """The actual race this lease closes: two `up()` invocations for the
        same slug running at once (`services/apps_runner/api.py::up()` does
        an unlocked check-then-act — get old container, remove, run new).
        Runs two real concurrent `deploy` requests through a runner stub
        whose `up()` blocks on a latch the test only releases AFTER the
        second request has completed — the lease is provably held for the
        second request's entire lifetime, so it must exhaust
        `require_op_lease`'s retries and 409, however slowly a loaded CI
        box schedules it. (An earlier version held `up()` open with a
        fixed 0.5s sleep and relied on the second request's ~0.2s
        retry window elapsing inside it; CI stretch let the first deploy
        release the lease early and both returned 200.)"""
        import threading

        import app.api.data_apps as data_apps_api

        inside = {"current": 0, "peak": 0}
        lock = threading.Lock()
        first_call_entered = threading.Event()
        release_first_call = threading.Event()

        class _BlockingRunner:
            def up(self, slug, spec, config_json):
                with lock:
                    inside["current"] += 1
                    inside["peak"] = max(inside["peak"], inside["current"])
                first_call_entered.set()
                try:
                    assert release_first_call.wait(timeout=30), "test never released the first up() call"
                    return {"container": "running", "ready": True}
                finally:
                    with lock:
                        inside["current"] -= 1

            def status(self, slug):
                return {"container": "running", "ready": True}

        monkeypatch.setattr(data_apps_api, "_runner", lambda: _BlockingRunner())

        results = []

        def _deploy():
            results.append(client_as_user.post("/api/data-apps/sapp/deploy", json={}))

        t1 = threading.Thread(target=_deploy)
        t1.start()
        try:
            assert first_call_entered.wait(timeout=5), "first deploy never reached runner.up()"
            r2 = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        finally:
            release_first_call.set()
        t1.join(timeout=10)
        assert not t1.is_alive(), "first deploy request never finished"

        assert inside["peak"] == 1, (
            f"two deploys called runner.up() concurrently for the same slug (peak={inside['peak']})"
        )
        assert len(results) == 1
        r1 = results[0]
        # The first request is inside runner.up() (lease held) for the whole
        # of the second request, so the outcome is fully deterministic: the
        # holder succeeds, the latecomer is rejected — never both.
        assert r1.status_code == 200, (r1.status_code, r1.text)
        assert r2.status_code == 409, (r2.status_code, r2.text)
        assert r2.json()["detail"] == "operation_in_progress"


class TestDelete:
    def test_delete_happy_path(self, client_as_user, fake_runner, seeded_repo_with_commit):
        client_as_user.post("/api/data-apps/sapp/deploy", json={})

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            token_id = DataAppsRepository(conn).get_by_slug("sapp")["service_token_id"]
        finally:
            conn.close()
        assert token_id

        r = client_as_user.delete("/api/data-apps/sapp")
        assert r.status_code == 204, r.text
        assert not r.content
        assert fake_runner.stop_calls

        conn = get_system_db()
        try:
            assert DataAppsRepository(conn).get_by_slug("sapp") is None
            from src.repositories.access_tokens import AccessTokenRepository

            token_row = AccessTokenRepository(conn).get_by_id(token_id)
            assert token_row["revoked_at"] is not None
        finally:
            conn.close()

    def test_delete_forbidden_for_stranger(
        self, client_as_user, client_as_other_user, fake_runner, seeded_repo_with_commit
    ):
        r = client_as_other_user.delete("/api/data-apps/sapp")
        assert r.status_code == 403

    def test_delete_rejects_draft_slug(self, client_as_user, seeded_repo_with_commit):
        """A draft is a full `data_apps` row, so `DELETE /{slug}` would
        otherwise happily resolve and delete it — but this route's own
        teardown never deletes the draft's branch on the PARENT's repo
        (only `_teardown_draft`, used by the dedicated drafts route and the
        prod-delete cascade, does). Must reject rather than silently orphan
        the branch."""
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        r = client_as_user.delete(f"/api/data-apps/{d['slug']}")
        assert r.status_code == 400 and r.json()["detail"] == "use_draft_delete_route"

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            assert DataAppsRepository(conn).get_by_slug(d["slug"]) is not None
        finally:
            conn.close()

    def test_delete_removes_config_dir(self, client_as_user, fake_runner, seeded_repo_with_commit, api_env):
        """The leftover `config.json` under `${DATA_DIR}/apps/<slug>` holds a
        now-revoked JWT — best-effort hygiene cleanup on delete, distinct
        from the git repo directory (which is intentionally kept)."""
        config_dir = api_env["data_dir"] / "apps" / "sapp"
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "config.json").write_text("{}")

        r = client_as_user.delete("/api/data-apps/sapp")
        assert r.status_code == 204

        assert not config_dir.exists()


class TestSecrets:
    def test_put_secrets_owner(self, client_as_user):
        client_as_user.post("/api/data-apps", json={"slug": "sec1", "name": "S"})
        r = client_as_user.put("/api/data-apps/sec1/secrets", json={"secrets": {"API_KEY": "xyz"}})
        assert r.status_code == 200

        from app.secrets_vault import decrypt_secret
        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("sec1")
        finally:
            conn.close()
        assert row["secrets_enc"]
        decrypted = json.loads(decrypt_secret(row["secrets_enc"].encode("ascii")))
        decrypted.pop("@meta", None)
        assert decrypted == {"API_KEY": "xyz"}

    def test_put_secrets_forbidden_for_stranger(self, client_as_user, client_as_other_user):
        client_as_user.post("/api/data-apps", json={"slug": "sec2", "name": "S"})
        r = client_as_other_user.put("/api/data-apps/sec2/secrets", json={"secrets": {"K": "v"}})
        assert r.status_code == 403

    def test_deploy_includes_secrets_in_config_json(self, client_as_user, fake_runner, seeded_repo_with_commit):
        client_as_user.put("/api/data-apps/sapp/secrets", json={"secrets": {"MY_SECRET": "hunter2"}})
        client_as_user.post("/api/data-apps/sapp/deploy", json={})

        assert fake_runner.up_calls
        _, _, config_json = fake_runner.up_calls[0]
        assert config_json["dataApp"]["secrets"]["#MY_SECRET"] == "hunter2"


class TestLogs:
    def test_logs_owner_only(self, client_as_user, client_as_other_user, fake_runner, seeded_repo_with_commit):
        r = client_as_user.get("/api/data-apps/sapp/logs?tail=50")
        assert r.status_code == 200
        assert fake_runner.logs_calls == [("sapp", 50)]

        r2 = client_as_other_user.get("/api/data-apps/sapp/logs")
        assert r2.status_code == 403


class TestReadiness:
    def test_readiness_for_granted_viewer(
        self, client_as_user, client_as_other_user, fake_runner, seeded_repo_with_commit, api_env
    ):
        client_as_user.post("/api/data-apps/sapp/deploy", json={})

        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository
        from src.repositories.user_group_members import UserGroupMembersRepository
        from src.repositories.user_groups import UserGroupsRepository

        conn = get_system_db()
        try:
            gid = UserGroupsRepository(conn).create(name="ReadyViewers", description="d")["id"]
            UserGroupMembersRepository(conn).add_member("other1", gid, source="admin")
            ResourceGrantsRepository(conn).create(group_id=gid, resource_type="data_app", resource_id="sapp")
        finally:
            conn.close()

        r = client_as_other_user.get("/api/data-apps/sapp/readiness")
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "running"
        assert body["ready"] is True

    def test_readiness_forbidden_for_stranger(
        self, client_as_user, client_as_other_user, fake_runner, seeded_repo_with_commit
    ):
        r = client_as_other_user.get("/api/data-apps/sapp/readiness")
        assert r.status_code == 403

    def test_readiness_created_state_not_ready(self, client_as_user):
        client_as_user.post("/api/data-apps", json={"slug": "notready", "name": "N"})
        r = client_as_user.get("/api/data-apps/notready/readiness")
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "created"
        assert body["ready"] is False

    def test_readiness_says_when_the_runner_could_not_be_asked(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert client_as_user.get("/api/data-apps/sapp/readiness").json()["checked"] is True

        import app.api.data_apps as data_apps_api

        monkeypatch.setattr(data_apps_api, "_runner", lambda: _DeadRunner())
        body = client_as_user.get("/api/data-apps/sapp/readiness").json()
        assert body == {"state": "running", "ready": False, "checked": False}

    def test_serving_readiness_flags_an_open_port_that_never_answers(
        self, client_as_user, fake_runner, seeded_repo_with_commit
    ):
        client_as_user.post("/api/data-apps/sapp/deploy", json={})
        fake_runner._status = {"container": "running", "ready": True, "serving": False}
        assert client_as_user.get("/api/data-apps/sapp/readiness").json()["ready"] is True
        body = client_as_user.get("/api/data-apps/sapp/readiness?serving=true").json()
        assert body == {"state": "running", "ready": False, "checked": True}


class TestReap:
    def test_reap_idle_skips_app_with_op_lease_held_elsewhere(self, admin_client, fake_runner, running_idle_app):
        """The idle sweep must not race an in-flight deploy/stop/wake for the
        same slug — it should skip a leased app (leaving it running for the
        next tick) rather than blocking, erroring, or calling runner.stop()
        anyway."""
        from app.api.data_apps import release_op_lease, try_acquire_op_lease

        acquired, holder = try_acquire_op_lease("sapp")
        assert acquired
        try:
            r = admin_client.post("/api/data-apps/reap-idle")
            assert r.status_code == 200
            assert r.json()["reaped"] == []
            assert not fake_runner.stop_calls
        finally:
            release_op_lease("sapp", holder)

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("sapp")
        finally:
            conn.close()
        assert row["state"] == "running"

    def test_reap_idle(self, admin_client, fake_runner, running_idle_app):
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reaped"] == ["sapp"]
        assert fake_runner.stop_calls == [("sapp", "recreate")]

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("sapp")
        finally:
            conn.close()
        assert row["state"] == "sleeping"

    def test_reap_idle_sleep_does_not_revoke_token(self, admin_client, fake_runner, running_idle_app_with_token):
        """Contrast with `TestStop.test_stop_revokes_service_token`: only
        explicit stop/delete revoke — the idle sweep's sleep transition must
        leave a sleeping app's service token live so it can wake later."""
        slug, token_id = running_idle_app_with_token
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reaped"] == [slug]

        from src.db import get_system_db
        from src.repositories.access_tokens import AccessTokenRepository
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug(slug)
            token_row = AccessTokenRepository(conn).get_by_id(token_id)
        finally:
            conn.close()
        assert row["state"] == "sleeping"
        assert row["service_token_id"] == token_id
        assert token_row["revoked_at"] is None

    def test_reap_idle_requires_admin(self, client_as_user, fake_runner, running_idle_app):
        r = client_as_user.post("/api/data-apps/reap-idle")
        assert r.status_code == 403

    def test_reap_idle_skips_never_deployed_app(self, admin_client, fake_runner, client_as_user):
        """A freshly-created app (state='created', never deployed) is not
        even a reap candidate — `list(state='running')` filters it out
        before the idle-threshold check ever runs. (Previously misnamed
        `test_reap_idle_skips_recently_active` — it never actually
        exercised a 'running' app; see `test_reap_idle_skips_recently_active_running_app`
        below for that case.)"""
        client_as_user.post("/api/data-apps", json={"slug": "active1", "name": "A"})
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reaped"] == []

    def test_reap_idle_skips_recently_active_running_app(self, admin_client, fake_runner, running_active_app):
        """A `running` app whose `last_request_at` is recent must be left
        alone — reap-idle's per-app `idle_timeout_s` check must not fire
        just because the app happens to be in scanning scope."""
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reaped"] == []
        assert fake_runner.stop_calls == []

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("active2")
        finally:
            conn.close()
        assert row["state"] == "running"

    def test_reap_idle_counts_idle_time_from_the_newer_of_request_and_deploy(self, admin_client, fake_runner, api_env):
        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            repo = DataAppsRepository(conn)
            for slug, request_sql, deploy_sql in (
                ("unopened", "NULL", "now() - INTERVAL 2 HOUR"),
                ("redeployed", "now() - INTERVAL 2 HOUR", "now()"),
            ):
                app_id = repo.create(slug=slug, name=slug, owner_user_id="owner1", idle_timeout_s=300)
                repo.set_state(app_id, "running")
                conn.execute(
                    f"UPDATE data_apps SET last_request_at = {request_sql}, last_deploy_at = {deploy_sql} WHERE id = ?",
                    [app_id],
                )
        finally:
            conn.close()

        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reaped"] == ["unopened"]

    def test_reap_idle_frees_an_app_paused_longer_than_the_instance_allows(self, admin_client, fake_runner, api_env):
        from app.api.data_apps import PAUSE_RELEASED_DETAIL
        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            repo = DataAppsRepository(conn)
            for slug, mode, hours in (("old", "pause", 5), ("recent", "pause", 1), ("recreated", "recreate", 5)):
                app_id = repo.create(slug=slug, name=slug, owner_user_id="owner1", sleep_mode=mode)
                repo.set_state(app_id, "sleeping")
                conn.execute(
                    f"UPDATE data_apps SET updated_at = now() - INTERVAL {hours} HOUR WHERE id = ?",
                    [app_id],
                )
        finally:
            conn.close()
        fake_runner._status = {"container": "paused", "ready": False}

        body = admin_client.post("/api/data-apps/reap-idle").json()
        assert (body["released"], fake_runner.stop_calls) == (["old"], [("old", "recreate")])
        assert admin_client.post("/api/data-apps/reap-idle").json()["released"] == []

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("old")
        finally:
            conn.close()
        assert (row["state"], row["state_detail"]) == ("sleeping", PAUSE_RELEASED_DETAIL)

    def test_reap_idle_recovers_stale_deploying_app_when_runner_ready(
        self, admin_client, fake_runner, stale_deploying_app
    ):
        """A `deploying` row stuck past `_DEPLOY_STALE_TIMEOUT_S` is checked
        against the runner before being declared dead: if the runner reports
        the container is actually up and ready (a `readiness` poll that
        never happened to fire, say), the row is recovered to `running`
        rather than errored out from under a perfectly good deploy."""
        fake_runner._status = {"container": "running", "ready": True}
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        body = r.json()
        assert body["recovered"] == ["stuck1"]
        assert body["timed_out"] == []
        assert body["reaped"] == []

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("stuck1")
        finally:
            conn.close()
        assert row["state"] == "running"

    def test_reap_idle_recovers_stale_deploying_app_when_runner_not_ready(
        self, admin_client, fake_runner, stale_deploying_app
    ):
        """Same stale row, but the runner reports the container absent/not
        ready — genuinely dead, so it's flipped to `error` (not left wedged
        forever), reported separately from `reaped`/`recovered`."""
        fake_runner._status = {"container": "absent", "ready": False}
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        body = r.json()
        assert body["timed_out"] == ["stuck1"]
        assert body["recovered"] == []
        assert body["reaped"] == []

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("stuck1")
        finally:
            conn.close()
        assert row["state"] == "error"
        assert row["state_detail"] == "wake/deploy timed out"

    def test_reap_idle_recovers_two_minute_old_deploying_app_only_when_ready(
        self, admin_client, fake_runner, fresh_deploying_app
    ):
        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            conn.execute("UPDATE data_apps SET updated_at = now() - INTERVAL 2 MINUTE WHERE slug = 'fresh1'")
        finally:
            conn.close()

        fake_runner._status = {"container": "running", "ready": False}
        body = admin_client.post("/api/data-apps/reap-idle").json()
        assert body["recovered"] == [] and body["timed_out"] == []

        fake_runner._status = {"container": "running", "ready": True}
        body = admin_client.post("/api/data-apps/reap-idle").json()
        assert body["recovered"] == ["fresh1"]

        conn = get_system_db()
        try:
            assert DataAppsRepository(conn).get_by_slug("fresh1")["state"] == "running"
        finally:
            conn.close()

    def test_reap_idle_leaves_fresh_deploying_app_untouched(self, admin_client, fake_runner, fresh_deploying_app):
        """A `deploying` row that's genuinely still in flight (recent
        `updated_at`) must not be touched by the stale-deploying scan."""
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["timed_out"] == []

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("fresh1")
        finally:
            conn.close()
        assert row["state"] == "deploying"

    @staticmethod
    def _age_out(slug):
        """Push a row's `updated_at` back past the start grace, the way real time
        does between two scheduler ticks."""
        from src.db import get_system_db

        conn = get_system_db()
        try:
            conn.execute(
                "UPDATE data_apps SET updated_at = now() - INTERVAL 20 MINUTE WHERE slug = ?",
                [slug],
            )
        finally:
            conn.close()

    def test_reap_idle_reconciles_running_app_with_dead_container(
        self, admin_client, fake_runner, running_dead_container_app
    ):
        """A `running` row whose container the runner reports as dead
        (`stopped`/`absent`) is reconciled to `error` — but only once a SECOND
        sweep agrees. The first sighting leaves the row `running` with a pending
        note, because the runner folds Docker's `restarting` into "stopped" and a
        healthy app inside its restart backoff would otherwise be latched to
        `error` the ingress proxy never re-checks."""
        fake_runner._status = {"container": "stopped", "ready": False, "stopped_cleanly": False}

        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reconciled"] == [], "a single dead reading must not be enough"

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("crash1")
        finally:
            conn.close()
        assert row["state"] == "running"
        assert "reconcile-pending" in row["state_detail"]

        self._age_out("crash1")
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reconciled"] == ["crash1"]

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("crash1")
        finally:
            conn.close()
        assert row["state"] == "error"
        assert "running" in row["state_detail"]

    @pytest.mark.parametrize(
        ("status", "detail"),
        [
            ({"container": "absent", "ready": False}, "CONTAINER_GONE_DETAIL"),
            ({"container": "stopped", "ready": False, "stopped_cleanly": True}, "CONTAINER_STOPPED_DETAIL"),
        ],
    )
    def test_reap_idle_puts_an_app_whose_container_is_down_to_sleep(
        self, admin_client, fake_runner, running_dead_container_app, status, detail
    ):
        import app.api.data_apps as data_apps_api
        from src.repositories import data_apps_repo

        detail = getattr(data_apps_api, detail)
        fake_runner._status = status
        assert admin_client.post("/api/data-apps/reap-idle").json()["gone"] == []
        self._age_out("crash1")
        body = admin_client.post("/api/data-apps/reap-idle").json()
        assert body["gone"] == ["crash1"]
        assert body["reconciled"] == []
        row = data_apps_repo().get_by_slug("crash1")
        assert (row["state"], row["state_detail"]) == ("sleeping", detail)

    @pytest.mark.parametrize(
        ("status", "detail"),
        [
            ({"container": "absent", "ready": False}, "CONTAINER_GONE_DETAIL"),
            ({"container": "stopped", "ready": False, "stopped_cleanly": True}, "CONTAINER_STOPPED_DETAIL"),
            ({"container": "stopped", "ready": False, "stopped_cleanly": False}, None),
        ],
    )
    def test_reap_idle_wakes_apps_left_in_error_by_a_down_container(
        self, admin_client, fake_runner, running_dead_container_app, status, detail
    ):
        import app.api.data_apps as data_apps_api
        from src.repositories import data_apps_repo

        detail = getattr(data_apps_api, detail) if detail else None
        repo = data_apps_repo()
        crashed = repo.get_by_slug("crash1")["id"]
        repo.record_deploy(crashed, "abc")
        repo.set_state(crashed, "error", "container absent while state=running")
        paused = repo.create(slug="paused1", name="Paused1", owner_user_id="owner1", sleep_mode="pause")
        repo.record_deploy(paused, "")
        repo.set_state(paused, "error", "absent")
        stopped = repo.create(slug="stopped1", name="Stopped1", owner_user_id="owner1")
        repo.record_deploy(stopped, "abc")
        repo.set_state(stopped, "error", "container stopped while state=running")
        refused = repo.create(slug="refused1", name="Refused1", owner_user_id="owner1", sleep_mode="pause")
        repo.record_deploy(refused, "")
        docker_api = "docker_error: {} for http+docker://localhost/v1.51/containers/c1/{}"
        unpause_refused = docker_api.format(
            "500 Server Error", 'unpause: Internal Server Error ("Container c1 is not paused")'
        )
        pause_refused = docker_api.format("409 Client Error", 'pause: Conflict ("container c1 is not running")')
        repo.set_state(refused, "error", unpause_refused)
        idle = repo.create(slug="idle1", name="Idle1", owner_user_id="owner1", sleep_mode="pause")
        repo.record_deploy(idle, "")
        repo.set_state(idle, "error", f"reap-idle stop failed: {pause_refused}")
        recreated = repo.create(slug="recreated1", name="Recreated1", owner_user_id="owner1")
        repo.record_deploy(recreated, "abc")
        repo.set_state(recreated, "error", unpause_refused)
        failed = repo.create(slug="failed1", name="Failed1", owner_user_id="owner1", sleep_mode="pause")
        repo.record_deploy(failed, "")
        repo.set_state(failed, "error", "docker_error: 500 Server Error for .../networks/create: pool exhausted")
        broken = repo.create(slug="broke1", name="Broke1", owner_user_id="owner1")
        repo.record_deploy(broken, "abc")
        repo.set_state(broken, "error", "deploy failed")
        never = repo.create(slug="never1", name="Never1", owner_user_id="owner1")
        repo.set_state(never, "error", "container absent")

        woken = ["crash1", "idle1", "paused1", "refused1", "stopped1"] if detail else []
        fake_runner._status = status
        assert sorted(admin_client.post("/api/data-apps/reap-idle").json()["gone"]) == woken
        for slug in woken:
            row = repo.get_by_slug(slug)
            assert (row["state"], row["state_detail"]) == ("sleeping", detail)
        kept = {"crash1", "idle1", "paused1", "refused1", "stopped1", "recreated1", "failed1", "broke1", "never1"}
        for slug in kept - set(woken):
            assert repo.get_by_slug(slug)["state"] == "error"

    def test_reap_idle_reconcile_clears_a_pending_note_when_the_container_recovers(
        self, admin_client, fake_runner, running_dead_container_app
    ):
        """A transient restart must not accumulate towards `error`. Once the
        container reports `running` again, the pending note is dropped, so the
        next dead reading starts the two-sweep count over."""
        fake_runner._status = {"container": "stopped", "ready": False}
        assert admin_client.post("/api/data-apps/reap-idle").json()["reconciled"] == []

        fake_runner._status = {"container": "running", "ready": True}
        self._age_out("crash1")
        assert admin_client.post("/api/data-apps/reap-idle").json()["reconciled"] == []

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("crash1")
        finally:
            conn.close()
        assert row["state"] == "running"
        assert "reconcile-pending" not in (row["state_detail"] or "")

        # ...and a dead reading now needs two sweeps again, not one.
        fake_runner._status = {"container": "stopped", "ready": False}
        self._age_out("crash1")
        assert admin_client.post("/api/data-apps/reap-idle").json()["reconciled"] == []

    def test_reap_idle_leaves_healthy_running_app_alone(self, admin_client, fake_runner, running_dead_container_app):
        """Guard against false positives: a `running` row whose container the
        runner still reports as `running` must NOT be reconciled to error,
        even once it is past the start grace."""
        fake_runner._status = {"container": "running", "ready": True}
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reconciled"] == []

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("crash1")
        finally:
            conn.close()
        assert row["state"] == "running"

    def test_reap_idle_reconcile_does_not_resurrect_running_when_clearing_a_note(
        self, admin_client, fake_runner, running_dead_container_app
    ):
        """The note-clearing write is the one place a live container is written
        back to `running`, and `row` comes from a snapshot taken before the loop
        began. A stop that lands in between leaves the row `sleeping` while the
        container is not yet removed — so the probe still says "running" — and an
        unguarded write would put `running` back over it, leaving the registry
        claiming a container that is gone."""
        fake_runner._status = {"container": "stopped", "ready": False}
        assert admin_client.post("/api/data-apps/reap-idle").json()["reconciled"] == []

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        def status_with_concurrent_stop(slug):
            conn = get_system_db()
            try:
                repo = DataAppsRepository(conn)
                repo.set_state(repo.get_by_slug(slug)["id"], "sleeping")
            finally:
                conn.close()
            return {"container": "running", "ready": True}

        self._age_out("crash1")
        fake_runner.status = status_with_concurrent_stop
        assert admin_client.post("/api/data-apps/reap-idle").status_code == 200

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("crash1")
        finally:
            conn.close()
        assert row["state"] == "sleeping", "the concurrent stop was clobbered back to running"

    def test_reap_idle_reconcile_takes_no_lease_for_a_healthy_app(
        self, admin_client, fake_runner, monkeypatch, running_dead_container_app
    ):
        """`updated_at` is only bumped by `set_state`/`record_deploy`, never by
        `touch_last_request`, so "stale `updated_at` while running" describes
        essentially every healthy long-lived app. Acquiring the per-slug op
        lease for each of them would contend with a concurrent deploy/stop on a
        healthy app — `require_op_lease` gives up after a few 100 ms retries
        with 409 `operation_in_progress`. A live container must therefore be
        judged without the lease ever being taken."""
        import app.api.data_apps as data_apps_api

        real = data_apps_api.try_acquire_op_lease
        taken: list[str] = []

        def spy(slug):
            taken.append(slug)
            return real(slug)

        monkeypatch.setattr(data_apps_api, "try_acquire_op_lease", spy)
        fake_runner._status = {"container": "running", "ready": True}
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reconciled"] == []
        assert taken == [], f"lease acquired for a healthy app: {taken}"

    def test_reap_idle_reconcile_reprobes_under_the_lease(self, admin_client, fake_runner, running_dead_container_app):
        """A deploy that finishes between the lease-free probe and the lease
        acquisition released the lease, so the container is up again even
        though the row never left `running`. The second probe — paid only for
        an app that already looked dead — must catch that and leave it alone."""
        calls = {"n": 0}

        def status_recovering(slug):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"container": "absent", "ready": False}
            return {"container": "running", "ready": True}

        fake_runner.status = status_recovering
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reconciled"] == []
        assert calls["n"] == 2, "the lease-free probe and the under-lease re-probe must both run"

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("crash1")
        finally:
            conn.close()
        assert row["state"] == "running"

    def test_reap_idle_reconcile_skips_app_with_op_lease_held_elsewhere(
        self, admin_client, fake_runner, running_dead_container_app
    ):
        """The reconcile scan must respect the same per-slug op lease the idle
        loop above it does. `deploy_data_app` holds that lease for the whole
        deploy while leaving the row in `running` with a stale `updated_at`,
        and `apps_runner.up()` removes the old container BEFORE creating the
        new one — so a mid-deploy app legitimately reports `absent` and would
        otherwise be flipped to `error`, which the ingress proxy latches
        (only a manual redeploy clears it)."""
        from app.api.data_apps import release_op_lease, try_acquire_op_lease

        fake_runner._status = {"container": "absent", "ready": False}
        acquired, holder = try_acquire_op_lease("crash1")
        assert acquired
        try:
            r = admin_client.post("/api/data-apps/reap-idle")
            assert r.status_code == 200
            assert r.json()["reconciled"] == []
        finally:
            release_op_lease("crash1", holder)

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("crash1")
        finally:
            conn.close()
        assert row["state"] == "running"

    def test_reap_idle_reconcile_rereads_state_under_the_lease(
        self, admin_client, fake_runner, running_dead_container_app
    ):
        """The row is selected before the lease is taken, so its state can be
        stale by the time the lease is held. Here a concurrent stop lands
        between the scan and the lease acquisition (simulated by mutating the
        row from inside the runner's `status` call): the row is `sleeping`, an
        `absent` container is exactly right for it, and the reconcile must not
        write `error` over a legitimately sleeping app."""
        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        def status_with_concurrent_stop(slug):
            conn = get_system_db()
            try:
                repo = DataAppsRepository(conn)
                repo.set_state(repo.get_by_slug(slug)["id"], "sleeping")
            finally:
                conn.close()
            return {"container": "absent", "ready": False}

        fake_runner.status = status_with_concurrent_stop
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reconciled"] == []

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("crash1")
        finally:
            conn.close()
        assert row["state"] == "sleeping"

    def test_reap_idle_stop_failure_keeps_the_error_it_recorded(self, admin_client, fake_runner, running_idle_app):
        """A runner failure while stopping an idle app must leave the row in
        `error` with the runner's message, as the endpoint's docstring
        promises — and must NOT report the slug as reaped. The `finally` that
        writes `sleeping` runs even on the `except` path's `continue`, so
        without a guard it clobbers the error it had just recorded and the app
        is reported reaped while its container is still live."""

        def failing_stop(slug, mode="recreate"):
            raise RunnerError(500, "daemon busy")

        fake_runner.stop = failing_stop
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200
        assert r.json()["reaped"] == []

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("sapp")
        finally:
            conn.close()
        assert row["state"] == "error"
        assert "daemon busy" in row["state_detail"]


class TestGitCredential:
    def test_mint_git_credential(self, client_as_user, seeded_repo_with_commit):
        r = client_as_user.post("/api/data-apps/sapp/git-credential")
        assert r.status_code == 200, r.text
        url = r.json()["git_clone_url"]
        assert "/data-apps.git/sapp" in url
        assert "@" in url and url.startswith("http")

    def test_git_credential_stranger_403(self, client_as_other_user, seeded_repo_with_commit):
        assert client_as_other_user.post("/api/data-apps/sapp/git-credential").status_code == 403

    def test_git_credential_feature_disabled_404s(self, api_env):
        from app import instance_config

        original = instance_config._instance_config
        instance_config._instance_config = {**(original or {}), "data_apps": {"enabled": False}}
        try:
            c = api_env["client"]
            r = c.post("/api/data-apps/sapp/git-credential", headers=_auth(api_env["owner_pat"]))
            assert r.status_code == 404
            assert r.json()["detail"] == "data_apps_disabled"
        finally:
            instance_config._instance_config = original

    def test_git_credential_has_24h_ttl(self, client_as_user, seeded_repo_with_commit):
        """The minted PAT is for an authoring session, not a standing
        credential — both the JWT `exp` and the DB row's `expires_at` must
        be set to roughly 24h out (unlike the container's own service
        token, which is deliberately unbounded)."""
        r = client_as_user.post("/api/data-apps/sapp/git-credential")
        assert r.status_code == 200, r.text

        from datetime import datetime, timedelta

        from src.db import get_system_db
        from src.repositories.access_tokens import AccessTokenRepository

        conn = get_system_db()
        try:
            tokens = AccessTokenRepository(conn).list_for_user("owner1")
        finally:
            conn.close()
        row = next(t for t in tokens if t["name"] == "data-app-git:sapp")

        expires_at = row["expires_at"]
        assert expires_at is not None
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)

        now = datetime.now(UTC)
        assert now < expires_at <= now + timedelta(hours=24, minutes=1)

    def test_git_credential_uses_public_url_when_configured(self, client_as_user, seeded_repo_with_commit, monkeypatch):
        """The credential must be usable from an analyst laptop, the MCP
        tool, or a remote sandbox -- none of which can resolve
        AGNES_INTERNAL_URL (http://app:8000, the in-cluster hostname).
        Mirrors create_data_app's use of get_public_url() for its own
        git_url, keeping the embedded agnes:<jwt>@ basic-auth."""
        monkeypatch.setenv("PUBLIC_URL", "https://analyst.example.com")
        r = client_as_user.post("/api/data-apps/sapp/git-credential")
        assert r.status_code == 200, r.text
        url = r.json()["git_clone_url"]
        assert url.startswith("https://agnes:"), url
        assert "@analyst.example.com/data-apps.git/sapp" in url

    def test_git_credential_falls_back_to_internal_url_when_public_unset(self, client_as_user, seeded_repo_with_commit):
        r = client_as_user.post("/api/data-apps/sapp/git-credential")
        assert r.status_code == 200, r.text
        url = r.json()["git_clone_url"]
        assert url.startswith("http://agnes:"), url
        assert "@app:8000/data-apps.git/sapp" in url

    def test_deploy_config_json_still_uses_internal_url(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        """The container-facing clone_url built by redeploy_current must
        stay on AGNES_INTERNAL_URL regardless of PUBLIC_URL -- only the
        credential handed back to a human/agent caller should change."""
        monkeypatch.setenv("PUBLIC_URL", "https://analyst.example.com")
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 200, r.text
        _, _, config_json = fake_runner.up_calls[0]
        # Internal host, now with the push token embedded (the runtime image
        # won't add creds to a plain-HTTP clone URL — src/data_apps/spec.py).
        assert config_json["dataApp"]["git"]["repository"].startswith("http://agnes:")
        assert "@app:8000/data-apps.git/" in config_json["dataApp"]["git"]["repository"]


def _extract_jwt_from_clone_url(url: str) -> str:
    """Pull the JWT out of a `.../agnes:<jwt>@host/...` git clone URL."""
    return url.split("agnes:", 1)[1].split("@", 1)[0]


class TestGitScopeRejectedOnJsonApi:
    """A `data-app-git:<slug>` credential is scoped to the git-over-HTTP
    surface only (`app/api/data_apps_git.py`) — it must never authenticate
    the JSON REST API. Without this, the credential is effectively a
    full-privilege user PAT usable against the whole non-admin API surface,
    escaping the sandboxed-authoring confinement it was minted for."""

    def test_git_scoped_pat_rejected_on_list_data_apps(self, client_as_user, seeded_repo_with_commit):
        mint = client_as_user.post("/api/data-apps/sapp/git-credential")
        jwt = _extract_jwt_from_clone_url(mint.json()["git_clone_url"])

        r = client_as_user.get("/api/data-apps", headers=_auth(jwt))
        assert r.status_code == 401

    def test_git_scoped_pat_rejected_on_catalog(self, client_as_user, seeded_repo_with_commit):
        mint = client_as_user.post("/api/data-apps/sapp/git-credential")
        jwt = _extract_jwt_from_clone_url(mint.json()["git_clone_url"])

        r = client_as_user.get("/api/catalog/tables", headers=_auth(jwt))
        assert r.status_code == 401

    def test_normal_pat_still_works_on_json_api(self, client_as_user, seeded_repo_with_commit):
        """Control: an ordinary (unscoped) PAT is unaffected by the new check."""
        r = client_as_user.get("/api/data-apps")
        assert r.status_code == 200


class TestDrafts:
    def test_create_draft(self, client_as_user, seeded_repo_with_commit):
        r = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"})
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["branch"] == "init"
        assert body["slug"].startswith("sapp--")
        assert "/data-apps.git/sapp" in body["git_clone_url"]

    def test_draft_of_draft_rejected(self, client_as_user, seeded_repo_with_commit):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "a"}).json()
        r = client_as_user.post(f"/api/data-apps/{d['slug']}/drafts", json={"branch": "b"})
        assert r.status_code == 400 and r.json()["detail"] == "parent_is_draft"

    def test_create_draft_near_max_slug_rejected(self, client_as_user, api_env):
        """A parent slug close to the 40-char SLUG_RE cap leaves no room for
        `--<branch>` before truncation — `_draft_slug` must reject that as
        400 `invalid_slug` rather than silently collapsing to the parent's
        own slug (which would surface as a misleading, branch-independent
        409 `slug_exists`)."""
        long_slug = "p" + "a" * 37 + "9"  # 39 chars, SLUG_RE-valid
        assert len(long_slug) == 39
        _seed_app_with_commit(api_env["data_dir"], slug=long_slug, owner_id="owner1")
        r = client_as_user.post(f"/api/data-apps/{long_slug}/drafts", json={"branch": "init"})
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == "invalid_slug"

    def test_create_draft_invalid_branch_rejected(self, client_as_user, seeded_repo_with_commit):
        r = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "Bad Branch"})
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == "invalid_branch"

    @pytest.mark.parametrize(
        "branch",
        [
            "a..b",  # double-dot: git rejects as a revision-range-like ref
            "a//b",  # double slash
            "a/",  # trailing slash
            "a.",  # trailing dot
            "x.lock",  # .lock suffix: reserved for git's own lockfiles
        ],
    )
    def test_create_draft_git_invalid_branch_rejected(self, client_as_user, seeded_repo_with_commit, branch):
        """These all pass `_BRANCH_RE`'s charset check but are refused by
        `git update-ref` itself (`ensure_branch` -> `CalledProcessError`).
        Must surface as 400 `invalid_branch`, not an unhandled 500 -- and
        must not leave the just-inserted draft row behind (a retry would
        otherwise hit a misleading 409 `slug_exists`)."""
        r = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": branch})
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == "invalid_branch"

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            rows = DataAppsRepository(conn).list_drafts(DataAppsRepository(conn).get_by_slug("sapp")["id"])
        finally:
            conn.close()
        assert rows == []

    def test_create_draft_owner_not_found_500(self, admin_client, seeded_repo_with_commit):
        """If the parent app's owner row is gone by the time the git
        credential is minted, `_mint_git_credential` raises
        `OwnerNotFoundError` — the handler must map that to 500
        `owner_not_found`, same as the sibling `mint_git_credential`
        endpoint, rather than letting it bubble up as an unhandled 500."""
        from src.db import get_system_db
        from src.repositories.users import UserRepository

        conn = get_system_db()
        try:
            UserRepository(conn).delete("owner1")
        finally:
            conn.close()

        r = admin_client.post("/api/data-apps/sapp/drafts", json={"branch": "orphan"})
        assert r.status_code == 500, r.text
        assert r.json()["detail"] == "owner_not_found"

    def test_get_names_the_owner(self, client_as_user, seeded_repo_with_commit):
        detail = client_as_user.get("/api/data-apps/sapp").json()
        assert detail["owner_name"] == "Owner"

    def test_get_inlines_drafts(self, client_as_user, seeded_repo_with_commit):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        detail = client_as_user.get("/api/data-apps/sapp").json()
        assert any(x["slug"] == d["slug"] and x["branch"] == "init" for x in detail["drafts"])

    def test_get_draft_detail_omits_drafts_key(self, client_as_user, seeded_repo_with_commit):
        """A draft's own detail response has no `drafts` key at all — that
        field is only inlined for prod apps (drafts don't have drafts;
        `create_draft` rejects `parent_is_draft`)."""
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        detail = client_as_user.get(f"/api/data-apps/{d['slug']}").json()
        assert "drafts" not in detail
        assert detail["parent_slug"] == "sapp"

    def test_list_hides_drafts(self, client_as_user, seeded_repo_with_commit):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        slugs = {a["slug"] for a in client_as_user.get("/api/data-apps").json()}
        assert "sapp" in slugs and d["slug"] not in slugs

    def test_delete_draft(self, client_as_user, fake_runner, seeded_repo_with_commit):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        r = client_as_user.delete(f"/api/data-apps/sapp/drafts/{d['slug']}")
        assert r.status_code == 204, r.text
        assert client_as_user.get(f"/api/data-apps/{d['slug']}").status_code == 404
        detail = client_as_user.get("/api/data-apps/sapp").json()
        assert detail["drafts"] == []

    def test_delete_draft_stops_container_and_revokes_token(self, client_as_user, fake_runner, seeded_repo_with_commit):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        r = client_as_user.post(f"/api/data-apps/{d['slug']}/deploy", json={"mode": "dev"})
        assert r.status_code == 200, r.text

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            token_id = DataAppsRepository(conn).get_by_slug(d["slug"])["service_token_id"]
        finally:
            conn.close()
        assert token_id

        r = client_as_user.delete(f"/api/data-apps/sapp/drafts/{d['slug']}")
        assert r.status_code == 204, r.text
        assert (d["slug"], "purge") in fake_runner.stop_calls

        conn = get_system_db()
        try:
            from src.repositories.access_tokens import AccessTokenRepository

            token_row = AccessTokenRepository(conn).get_by_id(token_id)
        finally:
            conn.close()
        assert token_row["revoked_at"] is not None

    def test_delete_draft_409s_when_draft_op_lease_held_elsewhere(
        self, client_as_user, fake_runner, seeded_repo_with_commit
    ):
        """A deployed draft has its own `dataapp:op:{draft_slug}` lease,
        distinct from the parent's — the same lease `deploy_data_app`/
        `stop_data_app` take on the draft's own slug when it's addressed
        directly. Teardown must take it too, or a concurrent wake-on-request
        for the draft can race `runner.up()` against this delete's
        `runner.stop()`."""
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()

        from app.api.data_apps import release_op_lease, try_acquire_op_lease

        acquired, holder = try_acquire_op_lease(d["slug"])
        assert acquired
        try:
            r = client_as_user.delete(f"/api/data-apps/sapp/drafts/{d['slug']}")
            assert r.status_code == 409
            assert r.json()["detail"] == "operation_in_progress"
            assert not fake_runner.stop_calls
        finally:
            release_op_lease(d["slug"], holder)

    def test_delete_draft_removes_branch(self, client_as_user, seeded_repo_with_commit):
        from src.data_apps.git_repos import resolve_ref

        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        assert resolve_ref("sapp", "init") is not None

        r = client_as_user.delete(f"/api/data-apps/sapp/drafts/{d['slug']}")
        assert r.status_code == 204, r.text
        assert resolve_ref("sapp", "init") is None

    def test_delete_draft_rejects_non_draft(self, client_as_user, seeded_repo_with_commit):
        # deleting the prod slug through the draft route is a 400
        r = client_as_user.delete("/api/data-apps/sapp/drafts/sapp")
        assert r.status_code == 400 and r.json()["detail"] == "not_a_draft"

    def test_delete_draft_unknown_404s(self, client_as_user, seeded_repo_with_commit):
        r = client_as_user.delete("/api/data-apps/sapp/drafts/does-not-exist")
        assert r.status_code == 404
        assert r.json()["detail"] == "data_app_not_found"

    def test_delete_draft_forbidden_for_stranger(self, client_as_user, client_as_other_user, seeded_repo_with_commit):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        r = client_as_other_user.delete(f"/api/data-apps/sapp/drafts/{d['slug']}")
        assert r.status_code == 403

    def test_delete_draft_wrong_parent_rejected(self, client_as_user, seeded_repo_with_commit, api_env):
        """A draft belonging to a DIFFERENT parent can't be deleted through
        this parent's `/drafts/{draft_slug}` route — same 400 `not_a_draft`
        as a non-draft slug, since it isn't a draft *of this parent*."""
        _seed_app_with_commit(api_env["data_dir"], slug="otherapp", owner_id="owner1")
        d = client_as_user.post("/api/data-apps/otherapp/drafts", json={"branch": "init"}).json()
        r = client_as_user.delete(f"/api/data-apps/sapp/drafts/{d['slug']}")
        assert r.status_code == 400 and r.json()["detail"] == "not_a_draft"

    def test_deploy_dev_mode_orphaned_draft_parent_not_found(
        self, client_as_user, fake_runner, seeded_repo_with_commit
    ):
        """Carried-over fix: if the draft's parent app has been deleted out
        from under it (bypassing the normal cascade — e.g. a direct repo
        delete), `redeploy_current` must raise loudly rather than silently
        falling back to cloning the draft's own (nonexistent) repo."""
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()

        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            parent = DataAppsRepository(conn).get_by_slug("sapp")
            DataAppsRepository(conn).delete(parent["id"])
        finally:
            conn.close()

        r = client_as_user.post(f"/api/data-apps/{d['slug']}/deploy", json={"mode": "dev"})
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "parent_not_found"
        assert not fake_runner.up_calls

    def test_delete_parent_cascades_drafts(self, client_as_user, fake_runner, seeded_repo_with_commit):
        """Deleting a prod app with live drafts must delete the drafts too
        (rows + branches + containers) — not leave them orphaned."""
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()

        from src.data_apps.git_repos import resolve_ref
        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        assert resolve_ref("sapp", "init") is not None

        r = client_as_user.delete("/api/data-apps/sapp")
        assert r.status_code == 204, r.text

        conn = get_system_db()
        try:
            assert DataAppsRepository(conn).get_by_slug("sapp") is None
            assert DataAppsRepository(conn).get_by_slug(d["slug"]) is None
        finally:
            conn.close()
        assert (d["slug"], "purge") in fake_runner.stop_calls


class TestRunnerCallsAreOffloaded:
    """Every runner-sidecar call reached from an ``async def`` handler must run
    in the thread pool, never inline on the event loop.

    Agnes serves everything from one uvicorn process with one event loop. The
    runner client is synchronous ``httpx`` — and since the cold-image-pull fix
    its ``up`` budget is 600 s (``_UP_TIMEOUT_DEFAULT``, tunable via
    ``APPS_RUNNER_UP_TIMEOUT``). Called inline from ``async def
    deploy_data_app``, one first-deploy-on-a-cold-host would freeze the whole
    process for up to ten minutes: no ``/api/health``, no sign-in, every other
    user's request queued behind an image download. The cheap calls
    (stop/status/logs, 60 s) are the same bug class an order of magnitude
    smaller — and ``/readiness`` is polled on a cadence by every holding page.

    ``app/api/data_apps_proxy.py`` already got this right for the wake path
    (``_run_wake_fn``/``_trigger_wake`` both go through ``run_in_threadpool``);
    these pin the control-plane half. Same convention as
    ``tests/test_event_loop_offload_guard.py``.
    """

    def test_deploy_does_not_run_runner_up_on_the_event_loop(
        self, client_as_user, fake_runner, seeded_repo_with_commit
    ):
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 200, r.text
        assert fake_runner.up_calls
        assert fake_runner.on_loop() == []

    def test_stop_does_not_run_runner_stop_on_the_event_loop(
        self, client_as_user, fake_runner, seeded_repo_with_commit
    ):
        client_as_user.post("/api/data-apps/sapp/deploy", json={})
        fake_runner.thread_checks.clear()
        r = client_as_user.post("/api/data-apps/sapp/stop")
        assert r.status_code == 200, r.text
        assert fake_runner.stop_calls
        assert fake_runner.on_loop() == []

    def test_logs_does_not_run_runner_logs_on_the_event_loop(
        self, client_as_user, fake_runner, seeded_repo_with_commit
    ):
        r = client_as_user.get("/api/data-apps/sapp/logs")
        assert r.status_code == 200, r.text
        assert fake_runner.logs_calls
        assert fake_runner.on_loop() == []

    def test_readiness_does_not_run_runner_status_on_the_event_loop(
        self, client_as_user, fake_runner, seeded_repo_with_commit
    ):
        client_as_user.post("/api/data-apps/sapp/deploy", json={})
        fake_runner.thread_checks.clear()
        r = client_as_user.get("/api/data-apps/sapp/readiness")
        assert r.status_code == 200, r.text
        assert [name for name, _ in fake_runner.thread_checks] == ["status"]
        assert fake_runner.on_loop() == []

    def test_delete_does_not_run_runner_stop_on_the_event_loop(
        self, client_as_user, fake_runner, seeded_repo_with_commit
    ):
        """Covers the draft cascade too — ``_teardown_draft`` is shared with
        ``DELETE /{slug}/drafts/{draft_slug}`` and calls ``runner.stop``."""
        client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"})
        fake_runner.thread_checks.clear()
        r = client_as_user.delete("/api/data-apps/sapp")
        assert r.status_code == 204, r.text
        assert fake_runner.stop_calls
        assert fake_runner.on_loop() == []

    def test_draft_delete_does_not_run_runner_stop_on_the_event_loop(
        self, client_as_user, fake_runner, seeded_repo_with_commit
    ):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        fake_runner.thread_checks.clear()
        r = client_as_user.delete(f"/api/data-apps/sapp/drafts/{d['slug']}")
        assert r.status_code == 204, r.text
        assert fake_runner.stop_calls
        assert fake_runner.on_loop() == []

    def test_reap_idle_does_not_run_runner_calls_on_the_event_loop(
        self, admin_client, fake_runner, running_idle_app, stale_deploying_app
    ):
        r = admin_client.post("/api/data-apps/reap-idle")
        assert r.status_code == 200, r.text
        assert fake_runner.stop_calls
        assert fake_runner.on_loop() == []


class TestOpLeaseCoversTheUpTimeout:
    """The per-slug ``dataapp:op:{slug}`` lease must outlive the longest
    operation it serializes.

    The lease is what stops two concurrent deploy/stop/delete/wake calls from
    racing ``services/apps_runner/api.py::up()``'s unlocked check-then-act
    (get old container -> remove -> run new) and landing two containers on the
    same name. A flat 120 s TTL was fine when every runner call was capped at
    60 s; with ``up`` now budgeted at 600 s for a cold image pull, the lease
    would expire mid-deploy and let exactly the concurrent operation it exists
    to prevent through — and the wake path (``_trigger_wake``) only releases
    it explicitly once its own work completes, so for the duration of the
    wake itself the TTL is still the only thing holding it.
    """

    def test_ttl_exceeds_the_up_timeout(self):
        from app.api.data_apps import op_lease_ttl_s
        from src.data_apps.runner_client import up_timeout

        assert op_lease_ttl_s() > up_timeout()

    def test_ttl_follows_a_tuned_up_timeout(self, monkeypatch):
        """An operator on a slow link raises ``APPS_RUNNER_UP_TIMEOUT``; the
        lease has to move with it or the guarantee silently lapses again."""
        from app.api.data_apps import op_lease_ttl_s
        from src.data_apps.runner_client import up_timeout

        monkeypatch.setenv("APPS_RUNNER_UP_TIMEOUT", "1800")
        assert up_timeout() == 1800.0
        assert op_lease_ttl_s() > 1800.0

    def test_acquired_lease_uses_the_derived_ttl(self, api_env, monkeypatch):
        """Not just computed — actually handed to ``lease_acquire``."""
        import app.api.data_apps as data_apps_api

        seen: list[float] = []

        class _Coord:
            def lease_acquire(self, name, holder, ttl_s):
                seen.append(ttl_s)
                return True

        monkeypatch.setattr("app.coordination.factory.coordination", lambda: _Coord())
        acquired, _holder = data_apps_api.try_acquire_op_lease("sapp")
        assert acquired
        assert seen == [data_apps_api.op_lease_ttl_s()]


def _withdraw_authoring_grant() -> None:
    """Revoke `(App authors, data_app_authoring)` — what an operator does on
    /admin/access when someone should stop authoring apps."""
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository

    conn = get_system_db()
    try:
        removed = ResourceGrantsRepository(conn).delete_by_resource("data_app_authoring", "data_app_authoring")
        assert removed >= 1
    finally:
        conn.close()


class TestAuthoringCapabilityGate:
    """Authoring a data app is a grantable capability, not something every
    authenticated account carries (AGN-001, TEAG-138).

    `client_as_other_user` is an ordinary signed-in analyst: a real account
    with a valid PAT and no `data_app_authoring` grant. Before this gate
    existed every one of these calls succeeded for it, which is what turned a
    plain account into code execution in a container holding the app's own
    credentials. `client_as_user` holds the grant and `admin_client` is an
    admin, so each refusal below is paired with the same call succeeding for
    someone entitled to make it — the gate has to close the hole without
    taking the feature away.
    """

    def test_create_is_refused_without_the_capability(self, client_as_other_user):
        r = client_as_other_user.post("/api/data-apps", json={"slug": "nogrant", "name": "N"})
        assert r.status_code == 403, r.text

    def test_create_is_allowed_with_the_capability(self, client_as_user):
        r = client_as_user.post("/api/data-apps", json={"slug": "granted", "name": "G"})
        assert r.status_code == 201, r.text

    def test_create_is_allowed_for_an_admin(self, admin_client):
        r = admin_client.post("/api/data-apps", json={"slug": "adminapp", "name": "A"})
        assert r.status_code == 201, r.text

    def test_owner_loses_deploy_when_the_capability_is_withdrawn(self, client_as_user, seeded_repo_with_commit):
        """Ownership on its own is not authority to run code.

        A non-owner was already refused these routes before this change, so
        the case that actually moved is this one: the app's own owner, after
        an operator withdraws the capability. Deploy, the git credential and
        a draft all re-check it, so withdrawing it stops further code from
        reaching a container instead of only stopping the next new app.
        """
        _withdraw_authoring_grant()
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 403, r.text

    def test_owner_loses_the_git_credential_when_the_capability_is_withdrawn(
        self, client_as_user, seeded_repo_with_commit
    ):
        _withdraw_authoring_grant()
        r = client_as_user.post("/api/data-apps/sapp/git-credential", json={})
        assert r.status_code == 403, r.text

    def test_owner_loses_drafts_when_the_capability_is_withdrawn(self, client_as_user, seeded_repo_with_commit):
        _withdraw_authoring_grant()
        r = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"})
        assert r.status_code == 403, r.text

    def test_a_non_owner_without_the_capability_is_still_refused(self, client_as_other_user, seeded_repo_with_commit):
        """Unchanged behaviour, pinned so the new gate cannot be mistaken for
        the only thing keeping a stranger out of someone else's app."""
        for url, body in (
            ("/api/data-apps/sapp/deploy", {}),
            ("/api/data-apps/sapp/git-credential", {}),
            ("/api/data-apps/sapp/drafts", {"branch": "init"}),
        ):
            assert client_as_other_user.post(url, json=body).status_code == 403, url

    def test_linking_an_app_does_not_need_the_capability(self, client_as_other_user):
        """A `repo_mode='linked'` row catalogues an app that runs somewhere
        else — no repository, no container, no credentials, nothing of ours
        executes. It is governance, not authoring, so the gate deliberately
        stops short of it: narrowing the finding must not quietly take away a
        feature the finding was not about.
        """
        r = client_as_other_user.post(
            "/api/data-apps",
            json={
                "slug": "linked1",
                "name": "Linked",
                "repo_mode": "linked",
                "external_url": "https://example.com/app",
            },
        )
        assert r.status_code == 201, r.text

    def test_reading_an_app_does_not_need_the_capability(self, client_as_other_user, api_env):
        """The gate is on authoring only. Listing stays open to every account
        — an analyst who may not write an app can still be granted a view of
        one, which is the `(data_app, <slug>)` grant's whole job."""
        r = client_as_other_user.get("/api/data-apps")
        assert r.status_code == 200, r.text

    def test_changing_data_identity_is_refused_when_the_capability_is_withdrawn(self, api_env, seeded_repo_with_commit):
        """Changing `data_identity` redeploys, and a redeploy re-clones the
        app's branch — for an external repo that can start code that never went
        through the gated deploy. Found by an adversarial review of the first
        version of this change, which let the route through because it reads as
        a metadata edit.
        """
        _withdraw_authoring_grant()
        r = api_env["client"].patch(
            "/api/data-apps/sapp",
            json={"data_identity": "viewer"},
            headers=_auth(api_env["owner_pat"]),
        )
        assert r.status_code == 403, r.text

    def test_editing_a_description_still_works_without_the_capability(self, api_env, seeded_repo_with_commit):
        """The same route, the branch that writes a column and starts nothing.
        Gating the whole handler would have taken this away."""
        _withdraw_authoring_grant()
        r = api_env["client"].patch(
            "/api/data-apps/sapp",
            json={"description": "still editable"},
            headers=_auth(api_env["owner_pat"]),
        )
        assert r.status_code == 200, r.text

    def test_minting_a_credential_fails_when_the_owner_cannot_author(self, admin_client, seeded_repo_with_commit):
        """The credential carries the OWNER's identity, so an admin minting one
        for an owner without the capability would get a token the git gate
        refuses. Fail here instead of handing back a dead credential."""
        _withdraw_authoring_grant()
        r = admin_client.post("/api/data-apps/sapp/git-credential", json={})
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "owner_cannot_author"

    def test_a_refused_draft_leaves_no_row_behind(self, admin_client, seeded_repo_with_commit):
        """The draft's credential is minted for the PARENT's owner, so an owner
        without the capability refuses the call. Refusing after the row and
        branch were written would leave an orphan whose retry then reads as
        `slug_exists`."""
        _withdraw_authoring_grant()
        r = admin_client.post("/api/data-apps/sapp/drafts", json={"branch": "init"})
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "owner_cannot_author"

        listed = admin_client.get("/api/data-apps/sapp")
        assert listed.status_code == 200, listed.text
        assert listed.json().get("drafts") in (None, []), listed.text

    def test_capability_is_revocable_between_requests(self, client_as_user, api_env):
        """Withdrawing the grant takes effect on the next request — the check
        is live, not baked into the caller's token at sign-in."""
        r = client_as_user.post("/api/data-apps", json={"slug": "before", "name": "B"})
        assert r.status_code == 201, r.text

        _withdraw_authoring_grant()

        r = client_as_user.post("/api/data-apps", json={"slug": "after", "name": "A"})
        assert r.status_code == 403, r.text


def _params(row):
    params = row["params"]
    return json.loads(params) if isinstance(params, str) else params


class TestPublishDraft:
    @staticmethod
    def _commit(branch, name, data=b"x"):
        from src.data_apps import code_store
        from src.data_apps.git_repos import resolve_ref

        return code_store.write_commit(
            "sapp",
            branch,
            base=resolve_ref("sapp", branch),
            ops=[code_store.Put(name, data)],
            author_name="t",
            author_email="t@t.invalid",
            message=f"add {name}",
        )

    def test_publish_fast_forwards_main_deploys_and_removes_the_draft(
        self, client_as_user, fake_runner, seeded_repo_with_commit
    ):
        from src.data_apps.git_repos import resolve_ref

        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        head = self._commit("init", "new.txt")
        r = client_as_user.post(f"/api/data-apps/sapp/drafts/{d['slug']}/publish", json={"expected_head": head})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["sha"] == head
        assert body["draft_removed"] is True
        from src.repositories import audit_repo, data_app_deployments_repo

        rows, _ = audit_repo().query(action="data_app.draft_publish", resource="data_app:sapp")
        assert rows, "data_app.draft_publish audit row missing"
        params = rows[0]["params"]
        if isinstance(params, str):
            params = json.loads(params)
        assert params["draft"] == d["slug"] and params["sha"] == head and params["draft_removed"] is True
        assert params["deployment_id"] == body["deployment_id"]
        try:
            latest = data_app_deployments_repo().latest(client_as_user.get("/api/data-apps/sapp").json()["id"])
        except Exception:
            latest = None
        if latest is not None:
            assert body["deployment_id"] == latest["id"]
        assert resolve_ref("sapp", "main") == head
        assert resolve_ref("sapp", "init") is None
        assert client_as_user.get(f"/api/data-apps/{d['slug']}").status_code == 404
        assert client_as_user.get("/api/data-apps/sapp").json()["deployed_sha"] == head

    def test_publish_returns_the_deployment_id_it_recorded(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        import app.api.data_apps as data_apps_api

        started = []
        monkeypatch.setattr(
            data_apps_api, "_begin_deployment", lambda row, **kw: started.append(kw["trigger"]) or "dep-publish-1"
        )
        monkeypatch.setattr(data_apps_api, "_finish_deployment", lambda *a, **kw: True)
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        head = self._commit("init", "new.txt")
        r = client_as_user.post(f"/api/data-apps/sapp/drafts/{d['slug']}/publish", json={"expected_head": head})
        assert r.status_code == 200, r.text
        assert r.json()["deployment_id"] == "dep-publish-1"
        assert started == ["publish"]

    def test_publish_refuses_a_draft_behind_main(self, client_as_user, fake_runner, seeded_repo_with_commit):
        from src.data_apps.git_repos import resolve_ref

        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        head = self._commit("init", "new.txt")
        main_head = self._commit("main", "other.txt")
        r = client_as_user.post(f"/api/data-apps/sapp/drafts/{d['slug']}/publish", json={"expected_head": head})
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "draft_behind"
        assert resolve_ref("sapp", "main") == main_head
        assert resolve_ref("sapp", "init") == head

    def test_publish_refuses_a_moved_draft(self, client_as_user, fake_runner, seeded_repo_with_commit):
        from src.data_apps.git_repos import resolve_ref

        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        seen = self._commit("init", "a.txt")
        self._commit("init", "b.txt")
        before = resolve_ref("sapp", "main")
        r = client_as_user.post(f"/api/data-apps/sapp/drafts/{d['slug']}/publish", json={"expected_head": seen})
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "draft_moved"
        assert resolve_ref("sapp", "main") == before

    def test_publish_keeps_the_draft_when_the_deploy_fails(self, client_as_user, dead_runner, seeded_repo_with_commit):
        from src.data_apps.git_repos import resolve_ref

        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        head = self._commit("init", "new.txt")
        r = client_as_user.post(f"/api/data-apps/sapp/drafts/{d['slug']}/publish", json={"expected_head": head})
        assert r.status_code == 502, r.text
        assert r.json()["draft_removed"] is False
        assert resolve_ref("sapp", "init") == head
        assert client_as_user.get(f"/api/data-apps/{d['slug']}").status_code == 200

    def test_publish_keeps_the_draft_when_the_app_is_not_ready_yet(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        import app.api.data_apps as data_apps_api
        from src.data_apps.git_repos import resolve_ref
        from src.repositories import audit_repo

        monkeypatch.setattr(data_apps_api, "_DEPLOY_POLL_INTERVAL_S", 0.001)
        monkeypatch.setattr(data_apps_api, "_deploy_wait_seconds", lambda: 0.05)
        monkeypatch.setattr(data_apps_api, "_DEPLOY_DEAD_GRACE_S", 0.01)
        fake_runner._status = {"container": "running", "ready": False}
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        head = self._commit("init", "new.txt")
        r = client_as_user.post(f"/api/data-apps/sapp/drafts/{d['slug']}/publish", json={"expected_head": head})
        assert r.status_code == 202, r.text
        body = r.json()
        assert body["deploying"] is True and body["draft_removed"] is False and body["sha"] == head
        assert resolve_ref("sapp", "init") == head
        assert client_as_user.get(f"/api/data-apps/{d['slug']}").status_code == 200
        rows, _ = audit_repo().query(action="data_app.draft_publish", resource="data_app:sapp")
        assert rows and _params(rows[0])["draft_removed"] is False

    def test_publish_keeps_a_draft_that_got_a_newer_commit_while_it_went_live(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        import app.api.data_apps as data_apps_api
        from src.data_apps.git_repos import resolve_ref

        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        head = self._commit("init", "new.txt")
        newer = []

        def ready_after_a_save(slug, budget):
            newer.append(self._commit("init", "later.txt"))
            return "ready"

        monkeypatch.setattr(data_apps_api, "_await_container_ready", ready_after_a_save)
        r = client_as_user.post(f"/api/data-apps/sapp/drafts/{d['slug']}/publish", json={"expected_head": head})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["sha"] == head and body["draft_removed"] is False and body["draft_has_newer"] is True
        assert resolve_ref("sapp", "main") == head
        assert resolve_ref("sapp", "init") == newer[0]
        assert client_as_user.get(f"/api/data-apps/{d['slug']}").status_code == 200

    def test_publish_records_an_audit_row_when_the_deploy_fails(
        self, client_as_user, dead_runner, seeded_repo_with_commit
    ):
        from src.repositories import audit_repo

        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        head = self._commit("init", "new.txt")
        client_as_user.post(f"/api/data-apps/sapp/drafts/{d['slug']}/publish", json={"expected_head": head})
        rows, _ = audit_repo().query(action="data_app.draft_publish", resource="data_app:sapp")
        assert rows and _params(rows[0])["draft_removed"] is False

    def test_publish_rejects_a_non_draft_and_a_stranger(
        self, client_as_user, client_as_other_user, fake_runner, seeded_repo_with_commit
    ):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        r = client_as_user.post("/api/data-apps/sapp/drafts/sapp/publish", json={"expected_head": ""})
        assert r.status_code == 400 and r.json()["detail"] == "not_a_draft"
        r = client_as_other_user.post(f"/api/data-apps/sapp/drafts/{d['slug']}/publish", json={})
        assert r.status_code == 403

    def test_publish_without_expected_head_uses_the_current_head(
        self, client_as_user, fake_runner, seeded_repo_with_commit
    ):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"}).json()
        head = self._commit("init", "new.txt")
        r = client_as_user.post(f"/api/data-apps/sapp/drafts/{d['slug']}/publish", json={})
        assert r.status_code == 200, r.text
        assert r.json()["sha"] == head


class TestDeployWaitsForReadiness:
    @pytest.fixture
    def fast_wait(self, monkeypatch):
        import app.api.data_apps as data_apps_api

        monkeypatch.setattr(data_apps_api, "_DEPLOY_POLL_INTERVAL_S", 0.001)
        monkeypatch.setattr(data_apps_api, "_deploy_wait_seconds", lambda: 0.05)
        monkeypatch.setattr(data_apps_api, "_DEPLOY_DEAD_GRACE_S", 0.01)

    def test_healthy_container_is_running_and_ready(
        self, client_as_user, fake_runner, seeded_repo_with_commit, fast_wait
    ):
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["state"] == "running"
        assert body["ready"] is True
        assert client_as_user.get("/api/data-apps/sapp").json()["state"] == "running"

    def test_becomes_ready_partway_through_the_wait(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        import app.api.data_apps as data_apps_api

        monkeypatch.setattr(data_apps_api, "_DEPLOY_POLL_INTERVAL_S", 0.001)
        monkeypatch.setattr(data_apps_api, "_deploy_wait_seconds", lambda: 5.0)
        answers = iter([{"container": "running", "ready": False}] * 3)
        fake_runner.status = lambda slug: next(answers, {"container": "running", "ready": True})

        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "running"

    def test_still_starting_when_the_wait_runs_out_is_202_deploying(
        self, client_as_user, fake_runner, seeded_repo_with_commit, fast_wait
    ):
        fake_runner._status = {"container": "running", "ready": False}
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 202, r.text
        body = r.json()
        assert body["state"] == "deploying"
        assert body["ready"] is False
        assert body["deployed_sha"]
        row = client_as_user.get("/api/data-apps/sapp").json()
        assert row["state"] == "deploying"
        assert row["deployed_sha"] == body["deployed_sha"]

    def test_readiness_endpoint_flips_a_202_deploy_to_running(
        self, client_as_user, fake_runner, seeded_repo_with_commit, fast_wait
    ):
        fake_runner._status = {"container": "running", "ready": False}
        assert client_as_user.post("/api/data-apps/sapp/deploy", json={}).status_code == 202
        fake_runner._status = {"container": "running", "ready": True}
        r = client_as_user.get("/api/data-apps/sapp/readiness")
        assert r.json() == {"state": "running", "ready": True, "checked": True}

    @pytest.mark.parametrize("container", ["stopped", "absent"])
    def test_dead_container_is_502_and_error_state(
        self, client_as_user, fake_runner, seeded_repo_with_commit, fast_wait, container
    ):
        fake_runner._status = {"container": container, "ready": False}
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 502, r.text
        assert r.json()["detail"]["error"] == "app_failed_to_start"
        row = client_as_user.get("/api/data-apps/sapp").json()
        assert row["state"] == "error"
        assert "exited" in (row.get("state_detail") or "")

    def test_wait_of_zero_does_not_poll_and_reports_deploying(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        import app.api.data_apps as data_apps_api

        monkeypatch.setattr(data_apps_api, "_deploy_wait_seconds", lambda: 0.0)
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 202, r.text
        assert r.json()["state"] == "deploying"
        assert ("status", False) not in fake_runner.thread_checks

    def test_status_probe_failing_reads_as_still_starting_not_dead(
        self, client_as_user, fake_runner, seeded_repo_with_commit, fast_wait
    ):
        def boom(slug):
            raise RunnerUnavailable("connection refused")

        fake_runner.status = boom
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 202, r.text
        assert client_as_user.get("/api/data-apps/sapp").json()["state"] == "deploying"

    def test_a_restart_blip_is_not_a_dead_container(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        import app.api.data_apps as data_apps_api

        monkeypatch.setattr(data_apps_api, "_DEPLOY_POLL_INTERVAL_S", 0.001)
        monkeypatch.setattr(data_apps_api, "_deploy_wait_seconds", lambda: 5.0)
        answers = iter([{"container": "stopped", "ready": False}] * 3)
        fake_runner.status = lambda slug: next(answers, {"container": "running", "ready": True})

        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "running"
        assert r.json()["ready"] is True

    def test_dead_for_longer_than_the_grace_fails_the_deploy(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        import app.api.data_apps as data_apps_api

        monkeypatch.setattr(data_apps_api, "_DEPLOY_POLL_INTERVAL_S", 0.005)
        monkeypatch.setattr(data_apps_api, "_deploy_wait_seconds", lambda: 5.0)
        monkeypatch.setattr(data_apps_api, "_DEPLOY_DEAD_GRACE_S", 0.05)
        fake_runner._status = {"container": "stopped", "ready": False}

        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 502, r.text

    def test_a_wait_shorter_than_the_grace_still_catches_a_dead_container(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        import app.api.data_apps as data_apps_api

        monkeypatch.setattr(data_apps_api, "_DEPLOY_POLL_INTERVAL_S", 0.001)
        monkeypatch.setattr(data_apps_api, "_deploy_wait_seconds", lambda: 0.2)
        fake_runner._status = {"container": "stopped", "ready": False}

        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 502, r.text

    def test_row_is_deploying_while_the_wait_runs(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        import app.api.data_apps as data_apps_api

        monkeypatch.setattr(data_apps_api, "_DEPLOY_POLL_INTERVAL_S", 0.001)
        monkeypatch.setattr(data_apps_api, "_deploy_wait_seconds", lambda: 5.0)
        seen: list[str] = []

        def status(slug):
            seen.append(data_apps_api.data_apps_repo().get_by_slug(slug)["state"])
            return {"container": "running", "ready": True}

        fake_runner.status = status
        assert client_as_user.post("/api/data-apps/sapp/deploy", json={}).status_code == 200
        assert seen[0] == "deploying"

    def test_op_lease_outlives_the_longest_wait(self):
        import app.api.data_apps as data_apps_api
        from src.data_apps.runner_client import up_timeout

        assert data_apps_api.op_lease_ttl_s() >= up_timeout() + data_apps_api._DEPLOY_WAIT_MAX_S

    def test_wait_never_runs_on_the_event_loop(self, client_as_user, fake_runner, seeded_repo_with_commit, fast_wait):
        client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert "status" not in fake_runner.on_loop()

    def test_configured_wait_is_clamped(self, monkeypatch):
        import app.api.data_apps as data_apps_api

        for raw, want in [
            (None, 30.0),
            ("junk", 30.0),
            (float("nan"), 30.0),
            (float("inf"), 30.0),
            (-5, 0.0),
            (0, 0.0),
            (12, 12.0),
            (99999, 120.0),
        ]:
            cfg = {} if raw is None else {"deploy_wait_seconds": raw}
            monkeypatch.setattr(data_apps_api, "_effective_config", lambda cfg=cfg: cfg)
            assert data_apps_api._deploy_wait_seconds() == want, raw


class TestStateLabel:
    def test_never_deployed_app_reads_not_deployed(self, client_as_user, fake_runner, seeded_repo_with_commit):
        body = client_as_user.get("/api/data-apps/sapp").json()
        assert body["state"] == "created"
        assert body["state_label"] == "not deployed"

    def test_slow_deploy_reads_deploying_then_running(
        self, client_as_user, fake_runner, seeded_repo_with_commit, monkeypatch
    ):
        import app.api.data_apps as data_apps_api

        monkeypatch.setattr(data_apps_api, "_DEPLOY_POLL_INTERVAL_S", 0.001)
        monkeypatch.setattr(data_apps_api, "_deploy_wait_seconds", lambda: 0.05)
        fake_runner._status = {"container": "running", "ready": False}
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 202
        assert r.json()["state_label"] == "deploying"
        assert client_as_user.get("/api/data-apps/sapp").json()["state_label"] == "deploying"
        fake_runner._status = {"container": "running", "ready": True}
        assert client_as_user.get("/api/data-apps/sapp/readiness").json()["state"] == "running"
        assert client_as_user.get("/api/data-apps/sapp").json()["state_label"] == "running"

    def test_finished_deploy_carries_running_label(self, client_as_user, fake_runner, seeded_repo_with_commit):
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 200
        assert r.json()["state_label"] == "running"


def _chat_headers(extra_claims: dict, typ: str = "session") -> dict:
    from app.auth.jwt import create_access_token
    from tests.helpers.auth import mint_mcp_oauth_token

    if typ == "session" and extra_claims.get("scope") == "mcp-oauth":
        claims = {k: v for k, v in extra_claims.items() if k != "scope"}
        token = mint_mcp_oauth_token("owner1", "owner@test.local", **claims)
    else:
        token = create_access_token("owner1", "owner@test.local", typ=typ, extra_claims=extra_claims)
    return {"Authorization": f"Bearer {token}"}


CHAT_CLAIMS = [pytest.param({"scope": "chat", "chat_session_id": "s1"}, id="native-sandbox")]


class TestChatSessionGetsRelayUrlNotCredential:
    @pytest.fixture(autouse=True)
    def _chat_session(self, api_env):
        from app.chat.types import Surface
        from src.repositories import chat_session_repo

        chat_session_repo().create_session(user_email="owner@test.local", surface=Surface.WEB, session_id="s1")

    @pytest.mark.parametrize("claims", CHAT_CLAIMS)
    def test_create_draft_mints_nothing_and_returns_relay_url(
        self, api_env, seeded_repo_with_commit, monkeypatch, claims
    ):
        from app.api import data_apps

        def _forbidden(*a, **kw):
            raise AssertionError("a chat-session caller must not mint a git credential")

        monkeypatch.setattr(data_apps, "mint_git_token", _forbidden)
        r = api_env["client"].post("/api/data-apps/sapp/drafts", json={"branch": "init"}, headers=_chat_headers(claims))
        assert r.status_code == 201, r.text
        assert r.json()["git_clone_url"] == "$AGNES_SERVER_BASE/data-apps.git/sapp"
        assert "agnes:" not in r.text and "@" not in r.json()["git_clone_url"]

    @pytest.mark.parametrize("claims", CHAT_CLAIMS)
    def test_git_credential_mints_nothing_and_returns_relay_url(
        self, api_env, seeded_repo_with_commit, monkeypatch, claims
    ):
        from app.api import data_apps

        def _forbidden(*a, **kw):
            raise AssertionError("a chat-session caller must not mint a git credential")

        monkeypatch.setattr(data_apps, "mint_git_token", _forbidden)
        r = api_env["client"].post("/api/data-apps/sapp/git-credential", headers=_chat_headers(claims))
        assert r.status_code == 200, r.text
        assert r.json()["git_clone_url"] == "$AGNES_SERVER_BASE/data-apps.git/sapp"

    def test_create_draft_with_access_token_cookie_returns_relay_url(
        self, api_env, seeded_repo_with_commit, monkeypatch
    ):
        from app.api import data_apps
        from app.auth.jwt import create_access_token

        def _forbidden(*a, **kw):
            raise AssertionError("a chat-session caller must not mint a git credential")

        monkeypatch.setattr(data_apps, "mint_git_token", _forbidden)
        token = create_access_token(
            "owner1", "owner@test.local", typ="session", extra_claims={"scope": "chat", "chat_session_id": "s1"}
        )
        client = api_env["client"]
        client.cookies.set("access_token", token)
        try:
            r = client.post("/api/data-apps/sapp/drafts", json={"branch": "init"})
        finally:
            client.cookies.clear()
        assert r.status_code == 201, r.text
        assert r.json()["git_clone_url"] == "$AGNES_SERVER_BASE/data-apps.git/sapp"

    def test_chat_caller_still_needs_ownership(self, api_env, seeded_repo_with_commit):
        from app.auth.jwt import create_access_token

        token = create_access_token(
            "other1", "other@test.local", typ="session", extra_claims={"scope": "chat", "chat_session_id": "s1"}
        )
        r = api_env["client"].post("/api/data-apps/sapp/git-credential", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 403

    def test_kai_engine_token_still_gets_the_credential_url(self, api_env, seeded_repo_with_commit):
        headers = _chat_headers({"scope": "mcp-oauth", "chat_session_id": "s1"})
        d = api_env["client"].post("/api/data-apps/sapp/drafts", json={"branch": "init"}, headers=headers)
        assert d.status_code == 201, d.text
        assert d.json()["git_clone_url"].startswith("http://agnes:")

    def test_pat_caller_still_gets_the_credential_url(self, client_as_user, seeded_repo_with_commit):
        d = client_as_user.post("/api/data-apps/sapp/drafts", json={"branch": "init"})
        assert d.status_code == 201, d.text
        assert d.json()["git_clone_url"].startswith("http://agnes:")
        g = client_as_user.post("/api/data-apps/sapp/git-credential")
        assert g.json()["git_clone_url"].startswith("http://agnes:")


class TestMcpConnectorGetsPlainGitUrl:
    @pytest.mark.parametrize(
        ("endpoint", "payload", "expected_status"),
        [("git-credential", None, 200), ("drafts", {"branch": "init"}, 201)],
    )
    def test_connector_mints_nothing(self, api_env, seeded_repo_with_commit, endpoint, payload, expected_status):
        from src.repositories import access_token_repo

        tokens = access_token_repo()
        before = tokens.list_for_user("owner1")
        response = api_env["client"].post(
            f"/api/data-apps/sapp/{endpoint}",
            json=payload,
            headers=_chat_headers({"scope": "mcp-oauth"}, typ="session"),
        )
        assert response.status_code == expected_status, response.text
        url = response.json()["git_clone_url"]
        assert "@" not in url
        assert url.endswith("/data-apps.git/sapp")
        assert url.startswith(("http://", "https://"))
        assert tokens.list_for_user("owner1") == before
        assert not any(token["name"] == "data-app-git:sapp" for token in tokens.list_for_user("owner1"))

    def test_connector_admin_still_requires_owner_authoring(self, api_env, seeded_repo_with_commit):
        from tests.helpers.auth import mint_mcp_oauth_token

        _withdraw_authoring_grant()
        token = mint_mcp_oauth_token("admin1", "admin@test.local")
        response = api_env["client"].post(
            "/api/data-apps/sapp/drafts", json={"branch": "init"}, headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == "owner_cannot_author"


def _request_with(headers=None, cookies=None):
    from starlette.requests import Request

    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    if cookies:
        raw.append((b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode()))
    return Request({"type": "http", "method": "POST", "path": "/", "headers": raw, "query_string": b""})


class TestIsChatSessionCredential:
    def test_native_sandbox_session_token(self, e2e_env):
        from app.auth.dependencies import is_chat_session_credential
        from app.auth.jwt import create_access_token

        token = create_access_token("owner1", "owner@test.local", typ="session", extra_claims={"scope": "chat"})
        assert is_chat_session_credential(_request_with({"Authorization": f"Bearer {token}"})) is True

    def test_agent_session_token(self, e2e_env):
        from app.auth.access import mint_agent_session_jwt
        from app.auth.dependencies import is_chat_session_credential

        token = mint_agent_session_jwt("chat_abc")
        assert is_chat_session_credential(_request_with({"Authorization": f"Bearer {token}"})) is True

    def test_access_token_cookie(self, e2e_env):
        from app.auth.access import mint_agent_session_jwt
        from app.auth.dependencies import is_chat_session_credential

        token = mint_agent_session_jwt("chat_abc")
        assert is_chat_session_credential(_request_with(cookies={"access_token": token})) is True

    def test_bad_signature_is_not_a_chat_credential(self, e2e_env):
        from app.auth.access import mint_agent_session_jwt
        from app.auth.dependencies import is_chat_session_credential

        head, body, sig = mint_agent_session_jwt("chat_abc").split(".")
        forged = f"{head}.{body}.{'A' * len(sig)}"
        assert is_chat_session_credential(_request_with({"Authorization": f"Bearer {forged}"})) is False

    def test_plain_session_and_no_credential(self, e2e_env):
        from app.auth.dependencies import is_chat_session_credential
        from app.auth.jwt import create_access_token

        token = create_access_token("owner1", "owner@test.local", typ="session")
        assert is_chat_session_credential(_request_with({"Authorization": f"Bearer {token}"})) is False
        assert is_chat_session_credential(_request_with()) is False


def _clock_at(instant):
    from datetime import datetime

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant if tz is None else instant.astimezone(tz)

    return _Clock


def test_credential_rotation_isolates_failures_honors_leases_and_audits(
    api_env, admin_client, fake_runner, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    from app.api.data_apps import _mint_container_git_token, _mint_service_token, release_op_lease, try_acquire_op_lease
    from src.repositories import access_token_repo, audit_repo, data_apps_repo

    repo = data_apps_repo()
    owner = {"id": "owner1", "email": "owner@test.local"}
    ids = {}
    credentials = {}
    for slug, mode in (
        ("renew", "internal"),
        ("bad", "internal"),
        ("busy", "internal"),
        ("moved", "internal"),
        ("external", "external"),
        ("linked", "linked"),
    ):
        ids[slug] = repo.create(slug=slug, name=slug, owner_user_id="owner1", repo_mode=mode)
    ids["draft"] = repo.create_draft(parent_app_id=ids["renew"], slug="draft", branch="draft", owner_user_id="owner1")
    for slug, app_id in ids.items():
        repo.set_state(app_id, "linked" if slug == "linked" else "running")
        if slug == "linked":
            continue
        service_id, _ = _mint_service_token(slug, owner)
        git_id, _ = _mint_container_git_token("renew" if slug == "draft" else slug, slug, owner)
        repo.update(app_id, service_token_id=service_id)
        credentials[slug] = (service_id, git_id)
    for slug in ("renew", "bad", "busy"):
        repo.record_deploy(ids[slug], "pinned-sha")
    repo.record_deploy(ids["moved"], "pushed-but-undeployed")
    monkeypatch.setattr("app.api.data_apps.resolve_ref", lambda slug, ref="HEAD": "pinned-sha")
    monkeypatch.setattr("app.api.data_apps.datetime", _clock_at(datetime.now(UTC) + timedelta(days=362)))
    up = fake_runner.up

    def fail_one(slug, spec, config_json):
        if slug == "bad":
            raise RunnerUnavailable("unavailable")
        return up(slug, spec, config_json)

    monkeypatch.setattr(fake_runner, "up", fail_one)
    status = fake_runner.status

    def status_unknown_for_bad(slug):
        if slug == "bad":
            raise RunnerUnavailable("unavailable")
        return status(slug)

    monkeypatch.setattr(fake_runner, "status", status_unknown_for_bad)
    acquired, holder = try_acquire_op_lease("busy")
    assert acquired
    try:
        response = admin_client.post("/api/data-apps/rotate-credentials")
        assert response.status_code == 200, response.text
        assert response.json() == {"rotated": 1, "skipped_ineligible": 3, "skipped_busy": 1, "failed": 1, "warned": 10}
    finally:
        release_op_lease("busy", holder)
    renewed = repo.get(ids["renew"])
    assert renewed["state"] == "running"
    assert renewed["deployed_sha"] == "pinned-sha"
    assert [call[0] for call in fake_runner.up_calls] == ["renew"]
    for token_id in credentials["renew"]:
        assert access_token_repo().get_by_id(token_id)["revoked_at"] is not None
    assert repo.get(ids["bad"])["state"] == "running"
    assert repo.get(ids["moved"])["deployed_sha"] == "pushed-but-undeployed"
    for slug in ("bad", "draft", "external", "busy", "moved"):
        for token_id in credentials[slug]:
            assert access_token_repo().get_by_id(token_id)["revoked_at"] is None
    events, _ = audit_repo().query(action="data_app.credential_expiring")
    params = [json.loads(event["params"]) if isinstance(event["params"], str) else event["params"] for event in events]
    assert {(p["slug"], p["kind"], p["reason"]) for p in params} == {
        (slug, kind, reason)
        for slug, reason in (
            ("draft", "ineligible"),
            ("external", "ineligible"),
            ("moved", "ineligible"),
            ("busy", "busy"),
            ("bad", "rotation_failed"),
        )
        for kind in ("service", "container_git")
    }
    events, _ = audit_repo().query(action="data_app.credentials_rotate")
    assert [event["resource"] for event in events] == ["data_app:renew"]
    acquired, holder = try_acquire_op_lease("bad")
    assert acquired
    release_op_lease("bad", holder)


def test_credential_rotation_requires_admin(client_as_user):
    response = client_as_user.post("/api/data-apps/rotate-credentials")
    assert response.status_code == 403


@pytest.mark.parametrize(
    ("wait_seconds", "status", "expected_state", "rotated", "failed"),
    [
        (5, {"container": "running", "ready": True}, "running", 1, 0),
        (0, {"container": "running", "ready": False}, "deploying", 1, 0),
        (0.2, {"container": "stopped", "ready": False}, "error", 0, 1),
    ],
)
def test_credential_rotation_follows_deploy_readiness(
    api_env, admin_client, fake_runner, monkeypatch, wait_seconds, status, expected_state, rotated, failed
):
    from app import instance_config
    from src.repositories import data_apps_repo

    (api_env["data_dir"] / "state" / "instance.yaml").write_text(
        yaml.dump({"data_apps": {"enabled": True, "deploy_wait_seconds": wait_seconds}})
    )
    instance_config._instance_config = None
    repo = data_apps_repo()
    app_id = repo.create(slug="readiness", name="Readiness", owner_user_id="owner1")
    repo.set_state(app_id, "running")
    repo.record_deploy(app_id, "live-sha")
    monkeypatch.setattr("app.api.data_apps.resolve_ref", lambda slug, ref="HEAD": "live-sha")
    fake_runner._status = status
    response = admin_client.post("/api/data-apps/rotate-credentials")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rotated": rotated,
        "failed": failed,
        "skipped_ineligible": 0,
        "skipped_busy": 0,
        "warned": 0,
    }
    assert repo.get(app_id)["state"] == expected_state


class TestIsMcpConnectorCredential:
    @pytest.mark.parametrize("transport", ["bearer", "cookie"])
    @pytest.mark.parametrize(
        ("typ", "claims", "expected"),
        [
            ("session", {"scope": "mcp-oauth"}, True),
            ("session", {"scope": "mcp-oauth", "chat_session_id": "s1"}, False),
            ("session", {"scope": "mcp-oauth", "chat_session_id": None}, False),
            ("session", {"scope": "chat"}, False),
            ("session", {}, False),
            ("pat", {"scope": "mcp-oauth"}, False),
            ("agent_session", {"scope": "mcp-oauth"}, False),
        ],
    )
    def test_classification(self, e2e_env, transport, typ, claims, expected):
        from app.auth.dependencies import is_mcp_connector_credential
        from app.auth.jwt import create_access_token

        token = create_access_token("owner1", "owner@test.local", typ=typ, extra_claims=claims)
        request = (
            _request_with({"Authorization": f"Bearer {token}"})
            if transport == "bearer"
            else _request_with(cookies={"access_token": token})
        )
        assert is_mcp_connector_credential(request) is expected

    def test_missing_or_invalid_token(self, e2e_env):
        from app.auth.dependencies import is_mcp_connector_credential

        assert is_mcp_connector_credential(_request_with()) is False
        assert is_mcp_connector_credential(_request_with({"Authorization": "Bearer invalid"})) is False

    def test_token_expiring_after_authentication_keeps_its_connector_identity(self, e2e_env):
        from datetime import timedelta

        from app.auth.dependencies import is_mcp_connector_credential
        from app.auth.jwt import create_access_token

        claims = {"scope": "mcp-oauth"}
        expired = create_access_token(
            "owner1", "owner@test.local", typ="session", extra_claims=claims, expires_delta=timedelta(seconds=-1)
        )
        assert is_mcp_connector_credential(_request_with({"Authorization": f"Bearer {expired}"})) is True

    def test_a_synthetic_authenticated_payload_does_not_override_the_presented_token(self, e2e_env):
        from app.auth.dependencies import is_mcp_connector_credential
        from app.auth.jwt import create_access_token

        token = create_access_token("owner1", "owner@test.local", typ="session", extra_claims={"scope": "mcp-oauth"})
        request = _request_with({"Authorization": f"Bearer {token}"})
        request.state.token_payload = {"typ": "session"}
        assert is_mcp_connector_credential(request) is True

    def test_invalid_bearer_does_not_fall_back_to_connector_cookie(self, e2e_env):
        from app.auth.dependencies import is_mcp_connector_credential
        from app.auth.jwt import create_access_token

        token = create_access_token("owner1", "owner@test.local", typ="session", extra_claims={"scope": "mcp-oauth"})
        request = _request_with({"Authorization": "Bearer invalid"}, cookies={"access_token": token})
        assert is_mcp_connector_credential(request) is False


class TestBlackBoxHardening:
    """Replays of the failures found by black-box testing the data apps API (bug replays)."""

    @pytest.mark.parametrize("method", ["create", "patch"])
    def test_unknown_sleep_mode_is_a_typed_422(self, client_as_user, seeded_repo_with_commit, method):
        if method == "create":
            r = client_as_user.post("/api/data-apps", json={"slug": "sleepy", "name": "Sleepy", "sleep_mode": "nap"})
        else:
            r = client_as_user.patch("/api/data-apps/sapp", json={"sleep_mode": "nap"})
        assert r.status_code == 422
        assert r.json()["detail"] == {"error": "invalid_sleep_mode", "valid": ["recreate", "pause"]}

    @pytest.mark.parametrize(
        "body,status,error",
        [
            ({"mode": "staging"}, 422, "invalid_deploy_mode"),
            ({"sha": "zzzz"}, 400, "invalid_sha"),
            ({"sha": "ab"}, 400, "invalid_sha"),
            ({"sha": "a" * 65}, 400, "invalid_sha"),
            ({"sha": "<html>" + "x" * 5000}, 400, "invalid_sha"),
        ],
    )
    def test_deploy_rejects_bad_mode_and_sha_before_doing_anything(
        self, client_as_user, fake_runner, seeded_repo_with_commit, body, status, error
    ):
        r = client_as_user.post("/api/data-apps/sapp/deploy", json=body)
        assert r.status_code == status
        assert r.json()["detail"]["error"] == error
        assert fake_runner.up_calls == []

    def test_runner_html_error_is_one_short_plain_line(self, client_as_user, monkeypatch, seeded_repo_with_commit):
        import app.api.data_apps as data_apps_api

        page = "<html><head><style>p{color:red}</style></head><body><h1>502 Bad Gateway</h1>" + "<p>x</p>" * 500
        page += "</body></html>"

        class _HtmlRunner:
            def up(self, slug, spec, config_json):
                raise RunnerError(502, page)

        monkeypatch.setattr(data_apps_api, "_runner", lambda: _HtmlRunner())
        r = client_as_user.post("/api/data-apps/sapp/deploy", json={})
        assert r.status_code == 502
        detail = r.json()["detail"]
        assert detail.startswith("runner_error: 502 Bad Gateway")
        assert "<" not in detail and "\n" not in detail
        assert len(detail) <= len("runner_error: ") + 300
        state_detail = client_as_user.get("/api/data-apps/sapp").json()["state_detail"]
        assert "<" not in state_detail and len(state_detail) <= 300

    def test_stop_of_a_never_deployed_app_does_not_touch_the_runner(self, client_as_user, fake_runner):
        assert client_as_user.post("/api/data-apps", json={"slug": "fresh", "name": "Fresh"}).status_code == 201
        r = client_as_user.post("/api/data-apps/fresh/stop")
        assert r.status_code == 200 and r.json() == {"state": "created"}
        assert fake_runner.stop_calls == []
        assert client_as_user.get("/api/data-apps/fresh").json()["state"] == "created"

    def test_env_set_and_unset_of_the_same_name_conflict(self, client_as_user, seeded_repo_with_commit):
        r = client_as_user.patch("/api/data-apps/sapp", json={"env": {"A": "1", "B": "2"}, "unset_env": ["B", "A"]})
        assert r.status_code == 422
        assert r.json()["detail"] == {"error": "env_unset_conflict", "names": ["A", "B"]}

    @pytest.mark.parametrize("name", ["HTTP_PROXY", "no_proxy"])
    def test_proxy_env_names_are_reserved(self, client_as_user, seeded_repo_with_commit, name):
        r = client_as_user.patch("/api/data-apps/sapp", json={"env": {name: "x"}})
        assert r.status_code == 422 and r.json()["detail"] == "reserved_env_name"

    @pytest.mark.parametrize(
        "url", ["https://user:pw@bi.example.com/", "https://user@bi.example.com/", "https://bi.example.com/a b"]
    )
    def test_linked_url_with_credentials_or_whitespace_is_refused(self, client_as_user, url):
        r = client_as_user.post(
            "/api/data-apps", json={"slug": "lnk", "name": "Lnk", "repo_mode": "linked", "external_url": url}
        )
        assert r.status_code == 400 and r.json()["detail"] == "invalid_external_url"

    def test_whole_set_secrets_put_stamps_updated_at(self, client_as_user, seeded_repo_with_commit):
        assert client_as_user.put("/api/data-apps/sapp/secrets", json={"secrets": {"K1": "a"}}).status_code == 200
        first = client_as_user.get("/api/data-apps/sapp/secrets").json()["secrets"]
        assert first[0]["name"] == "K1" and first[0]["updated_at"]
        client_as_user.put("/api/data-apps/sapp/secrets", json={"secrets": {"K1": "a", "K2": "b"}})
        second = {
            s["name"]: s["updated_at"] for s in client_as_user.get("/api/data-apps/sapp/secrets").json()["secrets"]
        }
        assert second["K1"] == first[0]["updated_at"] and second["K2"]
