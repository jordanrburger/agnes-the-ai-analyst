"""Tests for the internal per-app git hosting surface.

Two layers:

  - Bare-repo unit tests (`src/data_apps/git_repos.py`) — real `git`
    subprocess against a scratch repo, no FastAPI involved.
  - HTTP-layer authz tests for `/data-apps.git/{slug}/{path:path}` — mirrors
    the auth-matrix style of `tests/test_marketplace_server_git.py`, using
    FastAPI's `TestClient` (an `info/refs` GET is a plain HTTP request, so
    no real git client is needed to assert authz).
"""

from __future__ import annotations

import base64
import hashlib
import subprocess
import uuid
from datetime import UTC, datetime

import pytest

from src.data_apps.git_repos import blob_size, fast_forward_live, init_app_repo, read_blob, repo_path, resolve_ref


def _basic(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return f"Basic {token}"


class TestBareRepo:
    def test_init_and_fast_forward(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        p = init_app_repo("sales")
        assert (p / "HEAD").exists()
        # push a commit into the bare repo from a scratch clone
        work = tmp_path / "work"
        subprocess.run(["git", "clone", str(p), str(work)], check=True, capture_output=True)
        (work / "f.txt").write_text("hi")
        subprocess.run(["git", "-C", str(work), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "c1"],
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)
        sha = fast_forward_live("sales")
        assert resolve_ref("sales", "agnes-live") == sha

    def test_init_app_repo_idempotent(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        p1 = init_app_repo("idem")
        p2 = init_app_repo("idem")
        assert p1 == p2
        assert (p2 / "HEAD").exists()

    def test_fast_forward_live_empty_repo(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        init_app_repo("empty")
        # `resolve_ref` uses `rev-parse --verify <ref>^{commit}`, which fails
        # (non-zero exit) on an unborn HEAD — unlike plain `rev-parse HEAD`,
        # which lenient-echoes back the literal string "HEAD" with exit 0 on
        # a fresh bare repo. So `fast_forward_live` sees both `resolve_ref`
        # calls come back None and raises its documented ValueError, rather
        # than reaching `update-ref` with a bogus target.
        with pytest.raises(ValueError, match="no commits to deploy"):
            fast_forward_live("empty")

    def test_fast_forward_live_explicit_sha(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        p = init_app_repo("pinned")
        work = tmp_path / "work2"
        subprocess.run(["git", "clone", str(p), str(work)], check=True, capture_output=True)
        (work / "a.txt").write_text("a")
        subprocess.run(["git", "-C", str(work), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "c1"],
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)
        first_sha = resolve_ref("pinned", "main")

        (work / "a.txt").write_text("b")
        subprocess.run(["git", "-C", str(work), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "c2"],
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)

        # Pin agnes-live to the *older* commit explicitly.
        result = fast_forward_live("pinned", sha=first_sha)
        assert result == first_sha
        assert resolve_ref("pinned", "agnes-live") == first_sha

    def test_fast_forward_live_records_the_commit_a_branch_name_points_at(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        p = init_app_repo("moving")
        work = tmp_path / "work3"
        subprocess.run(["git", "clone", str(p), str(work)], check=True, capture_output=True)
        commits = []
        for text in ("one", "two"):
            (work / "a.txt").write_text(text)
            subprocess.run(["git", "-C", str(work), "add", "."], check=True)
            subprocess.run(
                ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", text],
                check=True,
                capture_output=True,
            )
            subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)
            commits.append(fast_forward_live("moving", sha="main"))

        assert commits[0] != commits[1]
        assert all(len(commit) == 40 and int(commit, 16) >= 0 for commit in commits)
        assert commits[1] == resolve_ref("moving", "main") == resolve_ref("moving", "agnes-live")
        assert fast_forward_live("moving", sha=commits[0][:8]) == commits[0]
        assert resolve_ref("moving", "agnes-live") == commits[0]
        with pytest.raises(ValueError, match="not found"):
            fast_forward_live("moving", sha="no-such-branch")


def test_ensure_and_delete_branch(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.data_apps.git_repos import delete_branch, ensure_branch

    # NOTE: brief used slug "g", but SLUG_RE requires >=2 chars; using "gg"
    # here to satisfy that pre-existing constraint while keeping the test intent.
    init_app_repo("gg")
    # seed main with one commit
    work = tmp_path / "w"
    subprocess.run(
        ["git", "clone", str(tmp_path / "apps" / "git" / "gg.git"), str(work)], check=True, capture_output=True
    )
    (work / "f").write_text("x")
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "c"],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)
    ensure_branch("gg", "init", base="main")
    assert resolve_ref("gg", "init") == resolve_ref("gg", "main")
    ensure_branch("gg", "init")  # idempotent, no raise
    delete_branch("gg", "init")
    assert resolve_ref("gg", "init") is None
    with pytest.raises(ValueError):
        delete_branch("gg", "main")


def _seed_commit(slug: str, tmp_path, files: dict[str, bytes]) -> None:
    """Push one commit containing `files` (repo-relative path -> raw bytes)
    onto `slug`'s `main` branch."""
    repo_dir = tmp_path / "apps" / "git" / f"{slug}.git"
    work = tmp_path / f"work-{slug}"
    subprocess.run(["git", "clone", str(repo_dir), str(work)], check=True, capture_output=True)
    for rel_path, content in files.items():
        target = work / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "c1"],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)


class TestBlobSize:
    """`blob_size` — the size-only probe `apply_tables_file` runs BEFORE
    `read_blob`, so an oversized `agnes-config/tables.json` is reported as
    `tables_file_too_large` instead of looking like a missing file (Devin
    review on #2397: `read_blob` returns `None` for both)."""

    def test_reports_the_declared_size(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        init_app_repo("bs1")
        _seed_commit("bs1", tmp_path, {"agnes-config/tables.json": b"x" * 100})
        assert blob_size("bs1", "main", "agnes-config/tables.json") == 100

    def test_missing_path_is_none(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        init_app_repo("bs2")
        _seed_commit("bs2", tmp_path, {"app.py": b"print(1)"})
        assert blob_size("bs2", "main", "agnes-config/tables.json") is None

    def test_bad_ref_is_none(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        init_app_repo("bs3")
        assert blob_size("bs3", "main", "agnes-config/tables.json") is None


class TestReadBlob:
    """`read_blob` — the deploy-time `agnes-config/tables.json` reader
    (`src.data_apps.tables_service.apply_tables_file`). Same defensive
    posture as `read_tree`: every non-happy path returns `None`, never
    raises."""

    def test_happy_path(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        init_app_repo("rb1")
        _seed_commit("rb1", tmp_path, {"agnes-config/tables.json": b'{"tables": {}}'})
        content = read_blob("rb1", "main", "agnes-config/tables.json", max_bytes=1024)
        assert content == '{"tables": {}}'

    def test_missing_path_returns_none(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        init_app_repo("rb2")
        _seed_commit("rb2", tmp_path, {"app.py": b"print('hi')"})
        assert read_blob("rb2", "main", "agnes-config/tables.json", max_bytes=1024) is None

    def test_oversize_blob_returns_none(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        init_app_repo("rb3")
        _seed_commit("rb3", tmp_path, {"agnes-config/tables.json": b"x" * 100})
        assert read_blob("rb3", "main", "agnes-config/tables.json", max_bytes=10) is None

    def test_non_utf8_blob_returns_none(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        init_app_repo("rb4")
        _seed_commit("rb4", tmp_path, {"agnes-config/tables.json": b"\xff\xfe\x00\x01"})
        assert read_blob("rb4", "main", "agnes-config/tables.json", max_bytes=1024) is None


class TestSlugValidation:
    """`repo_path` must reject any slug that doesn't match `SLUG_RE`
    (`src.data_apps.spec`) before it ever touches the filesystem — a
    path-traversal or multi-segment slug must never resolve to a path
    outside `${DATA_DIR}/apps/git/`."""

    def test_path_traversal_slug_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        with pytest.raises(ValueError, match="invalid data app slug"):
            repo_path("../evil")

    def test_multi_segment_slug_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        with pytest.raises(ValueError, match="invalid data app slug"):
            repo_path("a/b")


@pytest.fixture
def data_apps_git_env(e2e_env, monkeypatch, shared_app):
    """Same shape as `git_env` in tests/test_marketplace_server_git.py:
    real user + PAT rows so `resolve_token_to_user` passes, plus a
    `data_apps` row and its bare repo on disk, with the feature flag on."""
    import yaml

    from app.auth.jwt import create_access_token
    from src.data_apps.git_repos import init_app_repo
    from src.db import get_system_db
    from src.repositories.access_tokens import AccessTokenRepository
    from src.repositories.data_apps import DataAppsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.users import UserRepository

    data_dir = e2e_env["data_dir"]

    # Enable data_apps in instance.yaml (state/ dir already created by e2e_env).
    state = data_dir / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True}}))
    from app import instance_config

    instance_config._instance_config = None

    conn = get_system_db()
    try:
        t = datetime.now(UTC)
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

        # `owner1` owns the app AND holds the authoring capability — pushing
        # needs both (TEAG-138). `other1` holds neither.
        from src.repositories.resource_grants import ResourceGrantsRepository as _Grants

        authors = ug.create(name="App authors", description="test")
        ugm.add_member("owner1", authors["id"], source="system_seed")
        _Grants(conn).create(
            group_id=authors["id"],
            resource_type="data_app_authoring",
            resource_id="data_app_authoring",
        )

        apps = DataAppsRepository(conn)
        apps.create(slug="sales", name="Sales App", owner_user_id="owner1")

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
        _ = t

        # A `data-app-git:sales` scoped credential, minted the same way
        # `app.api.data_apps._mint_git_credential` does — used to assert
        # this router (and only this router) accepts it.
        git_tid = str(uuid.uuid4())
        git_jwt = create_access_token(
            "owner1",
            "owner@test.local",
            token_id=git_tid,
            typ="pat",
            extra_claims={"scope": "data-app-git:sales"},
        )
        token_repo.create(
            id=git_tid,
            user_id="owner1",
            name="data-app-git:sales",
            token_hash=hashlib.sha256(git_jwt.encode()).hexdigest(),
            prefix=git_tid.replace("-", "")[:8],
            expires_at=None,
        )
    finally:
        conn.close()

    init_app_repo("sales")

    app = shared_app
    from fastapi.testclient import TestClient

    client = TestClient(app)
    return {
        "app": app,
        "client": client,
        "owner_pat": pats["owner1"],
        "other_pat": pats["other1"],
        "admin_pat": pats["admin1"],
        "git_scoped_pat": git_jwt,
        "data_dir": data_dir,
    }


def _receive_pack_commands(*refs: str) -> bytes:
    zero, sha = "0" * 40, "1" * 40
    out = b""
    for i, ref in enumerate(refs):
        line = f"{zero} {sha} {ref}".encode()
        if i == 0:
            line += b"\x00report-status side-band-64k"
        out += f"{len(line) + 4:04x}".encode() + line
    return out + b"0000"


class TestDataAppsGitHttp:
    def test_push_to_agnes_live_is_refused(self, data_apps_git_env, monkeypatch):
        from app.api import data_apps_git

        called = []

        async def _backend(env, body):
            called.append(1)
            raise AssertionError("backend must not run")

        monkeypatch.setattr(data_apps_git, "_run_git_http_backend", _backend)
        c = data_apps_git_env["client"]
        r = c.post(
            "/data-apps.git/sales/git-receive-pack",
            headers={
                "Authorization": _basic("x", data_apps_git_env["owner_pat"]),
                "Content-Type": "application/x-git-receive-pack-request",
            },
            content=_receive_pack_commands("refs/heads/agnes-live"),
        )
        assert r.status_code == 200
        assert b"ng refs/heads/agnes-live live moves only through a deploy" in r.content
        assert not called

    def test_unreadable_and_signed_pushes_are_refused_without_the_backend(self, data_apps_git_env, monkeypatch):
        from app.api import data_apps_git

        called = []

        async def _backend(env, body):
            called.append(1)
            raise AssertionError("backend must not run")

        monkeypatch.setattr(data_apps_git, "_run_git_http_backend", _backend)
        cert = b"push-cert\x00report-status\n"
        cert = f"{len(cert) + 4:04x}".encode() + cert + b"0000"
        headers = {
            "Authorization": _basic("x", data_apps_git_env["owner_pat"]),
            "Content-Type": "application/x-git-receive-pack-request",
        }
        c = data_apps_git_env["client"]
        for body in (cert, b"zzzz-not-a-pkt-line", _receive_pack_commands("refs/heads/AGNES-LIVE")):
            r = c.post("/data-apps.git/sales/git-receive-pack", headers=headers, content=body)
            assert r.status_code in (200, 403)
            assert b"ok refs/" not in r.content
        assert not called

    def test_push_to_a_draft_branch_reloads_that_draft(self, data_apps_git_env, monkeypatch):
        from app.api import data_apps_git
        from app.chat import data_app_edit_notes
        from app.services import data_app_code
        from src.repositories import data_apps_repo

        repo = data_apps_repo()
        parent = repo.get_by_slug("sales")
        repo.create_draft(parent_app_id=parent["id"], slug="sales-d1", branch="d1", owner_user_id="owner1")
        repo.create_draft(parent_app_id=parent["id"], slug="sales-d2", branch="d2", owner_user_id="owner1")

        async def _backend(env, body):
            async def _stream():
                yield b"0000"

            return 200, [("Content-Type", "application/x-git-receive-pack-result")], _stream()

        reloaded = []
        monkeypatch.setattr(data_apps_git, "_run_git_http_backend", _backend)
        monkeypatch.setattr(
            data_app_edit_notes, "landed_branches", lambda slug, body: {"d1": "a" * 40, "main": "b" * 40}
        )
        monkeypatch.setattr(
            data_app_code, "reload_draft", lambda row, actor_id: reloaded.append((row["slug"], actor_id))
        )
        c = data_apps_git_env["client"]
        r = c.post(
            "/data-apps.git/sales/git-receive-pack",
            headers={
                "Authorization": _basic("x", data_apps_git_env["owner_pat"]),
                "Content-Type": "application/x-git-receive-pack-request",
            },
            content=_receive_pack_commands("refs/heads/d1", "refs/heads/main"),
        )
        assert r.status_code == 200
        assert reloaded == [("sales-d1", "owner1")]

    def test_requires_auth(self, data_apps_git_env):
        c = data_apps_git_env["client"]
        r = c.get("/data-apps.git/sales/info/refs?service=git-upload-pack")
        assert r.status_code == 401

    def test_push_denied_for_non_owner(self, data_apps_git_env):
        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/sales/info/refs?service=git-receive-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["other_pat"])},
        )
        assert r.status_code == 403

    def test_push_allowed_for_owner(self, data_apps_git_env):
        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/sales/info/refs?service=git-receive-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["owner_pat"])},
        )
        assert r.status_code == 200
        assert "git-receive-pack" in r.headers["content-type"]

    def test_an_already_issued_git_credential_stops_pushing_when_the_capability_goes(self, data_apps_git_env):
        """The claim this PR actually makes, tested with the credential it is
        about.

        `mint_git_token` hands out a 24-hour `data-app-git:<slug>` token.
        Before this change nothing could take it back inside that window — the
        push gate was ownership, and ownership cannot be withdrawn. So the
        property worth proving is not that some PAT is refused after a
        withdrawal; it is that THIS credential, minted while the capability
        was held and still well within its lifetime, stops working.
        """
        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository
        from src.repositories.resource_grants import ResourceGrantsRepository

        conn = get_system_db()
        try:
            row = DataAppsRepository(conn).get_by_slug("sales")
        finally:
            conn.close()

        from app.api.data_apps import mint_git_token

        _token_id, credential = mint_git_token(row)
        c = data_apps_git_env["client"]
        push = "/data-apps.git/sales/info/refs?service=git-receive-pack"
        headers = {"Authorization": _basic("x", credential)}

        assert c.get(push, headers=headers).status_code == 200

        conn = get_system_db()
        try:
            assert ResourceGrantsRepository(conn).delete_by_resource("data_app_authoring", "data_app_authoring") >= 1
        finally:
            conn.close()

        # Same credential, unexpired, now refused.
        assert c.get(push, headers=headers).status_code == 403

        # ...while it still reads, because reading is not authoring.
        fetch = "/data-apps.git/sales/info/refs?service=git-upload-pack"
        assert c.get(fetch, headers=headers).status_code == 200

    def test_push_denied_for_owner_without_the_authoring_capability(self, data_apps_git_env):
        """Owning the app is not enough to push code into it.

        The companion to the test above, with an ordinary PAT rather than a
        minted git credential: the gate applies to both.
        """
        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository

        conn = get_system_db()
        try:
            assert ResourceGrantsRepository(conn).delete_by_resource("data_app_authoring", "data_app_authoring") >= 1
        finally:
            conn.close()

        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/sales/info/refs?service=git-receive-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["owner_pat"])},
        )
        assert r.status_code == 403

    def test_the_low_level_mint_still_serves_reads_after_withdrawal(self, data_apps_git_env):
        """The broker mints this token for clone and fetch as well as push
        (`app.api.broker.data_apps_git_broker`), so refusing it when the owner
        may not author would take away brokered READS — which the direct
        endpoint deliberately keeps open. The owner check belongs on the
        write-credential wrapper, not here."""
        from app.api.data_apps import mint_git_token
        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository
        from src.repositories.resource_grants import ResourceGrantsRepository

        conn = get_system_db()
        try:
            assert ResourceGrantsRepository(conn).delete_by_resource("data_app_authoring", "data_app_authoring") >= 1
            row = DataAppsRepository(conn).get_by_slug("sales")
        finally:
            conn.close()

        token_id, token = mint_git_token(row)
        assert token_id and token

        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/sales/info/refs?service=git-upload-pack",
            headers={"Authorization": _basic("x", token)},
        )
        assert r.status_code == 200, r.text

    def test_the_write_credential_wrapper_refuses_when_the_owner_cannot_author(self, data_apps_git_env):
        """Its counterpart: the wrapper the two authoring routes call does
        refuse, so nobody is handed a push credential the git gate will reject."""
        from fastapi import HTTPException

        from app.api.data_apps import _mint_git_credential
        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository
        from src.repositories.resource_grants import ResourceGrantsRepository

        conn = get_system_db()
        try:
            assert ResourceGrantsRepository(conn).delete_by_resource("data_app_authoring", "data_app_authoring") >= 1
            row = DataAppsRepository(conn).get_by_slug("sales")
        finally:
            conn.close()

        with pytest.raises(HTTPException) as excinfo:
            _mint_git_credential(row)
        assert excinfo.value.status_code == 409
        assert excinfo.value.detail == "owner_cannot_author"

    def test_fetch_still_allowed_for_owner_without_the_authoring_capability(self, data_apps_git_env):
        """Reading the source is not authoring — withdrawing the capability
        must not take away the owner's clone."""
        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository

        conn = get_system_db()
        try:
            ResourceGrantsRepository(conn).delete_by_resource("data_app_authoring", "data_app_authoring")
        finally:
            conn.close()

        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/sales/info/refs?service=git-upload-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["owner_pat"])},
        )
        assert r.status_code == 200

    def test_push_allowed_for_admin(self, data_apps_git_env):
        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/sales/info/refs?service=git-receive-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["admin_pat"])},
        )
        assert r.status_code == 200

    def test_read_allowed_for_owner(self, data_apps_git_env):
        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/sales/info/refs?service=git-upload-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["owner_pat"])},
        )
        assert r.status_code == 200
        assert "git-upload-pack" in r.headers["content-type"]

    def test_read_denied_for_non_owner_without_grant(self, data_apps_git_env):
        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/sales/info/refs?service=git-upload-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["other_pat"])},
        )
        assert r.status_code == 403

    def test_restricted_principal_403s_not_500(self, data_apps_git_env, monkeypatch):
        """#1656 leftover: an agent-session (or co-session) token resolves to a
        frozen principal dataclass with no ``["id"]`` — the owner/admin checks
        used to raise on it and surface as a raw 500. The git surface is
        owner-authority; a restricted principal fails closed with a clean 403."""
        from app.auth.session_principal import AgentPrincipal

        principal = AgentPrincipal(
            session_id="s1",
            agent_id="a1",
            owner_user_id="owner1",
            owner_email="owner@test.local",
            intersection={},
            caller_user_id="owner1",
            caller_email="owner@test.local",
        )
        monkeypatch.setattr(
            "app.api.data_apps_git.resolve_token_to_user",
            lambda *a, **kw: (principal, None),
        )
        c = data_apps_git_env["client"]
        for service in ("git-upload-pack", "git-receive-pack"):
            r = c.get(
                f"/data-apps.git/sales/info/refs?service={service}",
                headers={"Authorization": _basic("x", data_apps_git_env["owner_pat"])},
            )
            assert r.status_code == 403, service

    def test_read_allowed_via_resource_grant(self, data_apps_git_env):
        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository
        from src.repositories.user_group_members import UserGroupMembersRepository
        from src.repositories.user_groups import UserGroupsRepository

        conn = get_system_db()
        try:
            ug = UserGroupsRepository(conn)
            grp = ug.create(name="SalesViewers", description="read access to sales app")
            gid = grp["id"]
            UserGroupMembersRepository(conn).add_member("other1", gid, source="admin")
            ResourceGrantsRepository(conn).create(group_id=gid, resource_type="data_app", resource_id="sales")
        finally:
            conn.close()

        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/sales/info/refs?service=git-upload-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["other_pat"])},
        )
        assert r.status_code == 200

        # A grant is read-only — push must still be denied.
        r2 = c.get(
            "/data-apps.git/sales/info/refs?service=git-receive-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["other_pat"])},
        )
        assert r2.status_code == 403

    def test_unknown_slug_404s(self, data_apps_git_env):
        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/does-not-exist/info/refs?service=git-upload-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["owner_pat"])},
        )
        assert r.status_code == 404

    @pytest.mark.parametrize("kind", ["linked", "external", "draft"])
    def test_a_leftover_repository_is_not_served_for_a_row_agnes_does_not_host(self, data_apps_git_env, kind):
        from src.data_apps.git_repos import init_app_repo
        from src.repositories import data_apps_repo

        apps = data_apps_repo()
        if kind == "linked":
            apps.create_linked(
                slug="leftover",
                name="Linked",
                external_url="https://apps.example.test/x",
                source_ref="kbc:conn:x",
                owner_user_id="owner1",
            )
        elif kind == "external":
            apps.create(
                slug="leftover",
                name="External",
                owner_user_id="owner1",
                repo_mode="external",
                repo_url="https://code.example.test/x",
            )
        else:
            parent = apps.get_by_slug("sales")
            apps.create_draft(parent_app_id=parent["id"], slug="leftover", branch="feature", owner_user_id="owner1")
        init_app_repo("leftover")
        _seed_commit("leftover", data_apps_git_env["data_dir"], {"app.py": b"deleted app code"})

        c = data_apps_git_env["client"]
        for pat in ("owner_pat", "admin_pat"):
            r = c.get(
                "/data-apps.git/leftover/info/refs?service=git-upload-pack",
                headers={"Authorization": _basic("x", data_apps_git_env[pat])},
            )
            assert r.status_code == 404, pat

    def test_syntactically_invalid_slug_404s_not_500(self, data_apps_git_env):
        """A URL-encoded path-traversal slug (`..%2Fevil`) must never reach
        `repo_path`'s SLUG_RE check as a 500 — `data_apps_repo().get_by_slug`
        looks it up first and finds no such registry row, so it 404s there
        (the `try/except ValueError` around `repo_path` is defense-in-depth
        for the theoretical case a malformed slug ever reaches that far)."""
        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/..%2Fevil/info/refs?service=git-upload-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["owner_pat"])},
        )
        assert r.status_code == 404

    def test_disabled_flag_404s(self, data_apps_git_env):
        from app import instance_config
        from app.instance_config import get_data_apps_config

        # Flip the cached config off without touching disk.
        original = instance_config._instance_config
        instance_config._instance_config = {**(original or {}), "data_apps": {"enabled": False}}
        try:
            assert get_data_apps_config().get("enabled") is False
            c = data_apps_git_env["client"]
            r = c.get(
                "/data-apps.git/sales/info/refs?service=git-upload-pack",
                headers={"Authorization": _basic("x", data_apps_git_env["owner_pat"])},
            )
            assert r.status_code == 404
            assert r.json()["detail"] == "data_apps_disabled"
        finally:
            instance_config._instance_config = original


class TestDataAppsGitScopedCredential:
    """A `data-app-git:<slug>` credential (as minted by
    `_mint_git_credential`) must work here — this is the one surface it's
    meant for — but nowhere else (see `TestGitScopeRejectedOnJsonApi` in
    tests/test_data_apps_api.py)."""

    def test_git_scoped_pat_allowed_for_read(self, data_apps_git_env):
        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/sales/info/refs?service=git-upload-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["git_scoped_pat"])},
        )
        assert r.status_code == 200
        assert "git-upload-pack" in r.headers["content-type"]

    def test_git_scoped_pat_allowed_for_push(self, data_apps_git_env):
        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/sales/info/refs?service=git-receive-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["git_scoped_pat"])},
        )
        assert r.status_code == 200

    def test_git_scoped_pat_pinned_to_its_own_slug(self, data_apps_git_env):
        """A `data-app-git:sales` token must not authenticate against a
        differently-named repo, even one the same user owns."""
        from src.data_apps.git_repos import init_app_repo
        from src.db import get_system_db
        from src.repositories.data_apps import DataAppsRepository

        conn = get_system_db()
        try:
            DataAppsRepository(conn).create(slug="other", name="Other App", owner_user_id="owner1")
        finally:
            conn.close()
        init_app_repo("other")

        c = data_apps_git_env["client"]
        r = c.get(
            "/data-apps.git/other/info/refs?service=git-upload-pack",
            headers={"Authorization": _basic("x", data_apps_git_env["git_scoped_pat"])},
        )
        assert r.status_code == 403
