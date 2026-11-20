from __future__ import annotations

import subprocess

import pytest

from tests.test_data_apps_api import (  # noqa: F401
    _seed_app_with_commit,
    api_env,
    client_as_other_user,
    client_as_user,
)


def _commit_on(data_dir, slug, branch, files, message, *, tag="w"):
    from src.data_apps.git_repos import repo_path

    work = data_dir / f"{tag}-{slug}-{branch}"
    subprocess.run(["git", "clone", "-q", "-b", branch, str(repo_path(slug)), str(work)], check=True)
    for rel, content in files.items():
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", message],
        check=True,
    )
    subprocess.run(["git", "-C", str(work), "push", "-q", "origin", f"HEAD:{branch}"], check=True)
    return subprocess.run(
        ["git", "-C", str(work), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def _share(user_id, slug):
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    try:
        gid = UserGroupsRepository(conn).create(name=f"v-{slug}", description="d")["id"]
        UserGroupMembersRepository(conn).add_member(user_id, gid, source="admin")
        ResourceGrantsRepository(conn).create(group_id=gid, resource_type="data_app", resource_id=slug)
    finally:
        conn.close()


def test_tree_for_viewer_and_403_for_stranger(api_env, client_as_user, client_as_other_user):  # noqa: F811
    _seed_app_with_commit(api_env["data_dir"], slug="wac", extra_files={"public/app.js": "x"})
    r = client_as_other_user.get("/api/data-apps/wac/code/tree")
    assert r.status_code == 403 and r.json()["detail"] == "forbidden"
    _share("other1", "wac")
    r = client_as_other_user.get("/api/data-apps/wac/code/tree")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "public/app.js" in [e["path"] for e in body["entries"]]
    assert body["limits"]["open_max_bytes"] == 524288
    assert body["truncated"] is False


def test_changes_on_draft_compare_with_where_it_started(api_env, client_as_user):  # noqa: F811
    from src.data_apps.git_repos import fast_forward_live

    data_dir = api_env["data_dir"]
    _seed_app_with_commit(data_dir, slug="wac")
    fast_forward_live("wac")
    d = client_as_user.post("/api/data-apps/wac/drafts", json={"branch": "zs"}).json()
    assert d["slug"] == "wac--zs"
    _commit_on(data_dir, "wac", "zs", {"app.py": "print('draft')"}, "draft edit")
    main2 = _commit_on(data_dir, "wac", "main", {"other.py": "1"}, "main moves")
    fast_forward_live("wac", main2)

    r = client_as_user.get("/api/data-apps/wac--zs/code/changes")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [f["path"] for f in body["files"]] == ["app.py"]
    assert body["files"][0]["status"] == "M"
    assert [c["message"] for c in body["commits"]] == ["draft edit"]
    assert body["behind"]["count"] == 1
    assert body["behind"]["live_sha"] == main2


@pytest.mark.parametrize("path", ["../x", "/etc/passwd", "a/.git/config", "cfg/.env"])
def test_file_refuses_unsafe_paths(api_env, client_as_user, path):  # noqa: F811
    _seed_app_with_commit(api_env["data_dir"], slug="wac")
    r = client_as_user.get("/api/data-apps/wac/code/file", params={"path": path})
    assert r.status_code == 400
    assert r.json()["detail"] in ("invalid_path", "env_file_refused")


def test_file_reads_text_and_404s_missing(api_env, client_as_user):  # noqa: F811
    _seed_app_with_commit(api_env["data_dir"], slug="wac")
    r = client_as_user.get("/api/data-apps/wac/code/file", params={"path": "app.py"})
    assert r.status_code == 200 and r.json()["text"] == "print('hi')"
    r = client_as_user.get("/api/data-apps/wac/code/file", params={"path": "nope.py"})
    assert r.status_code == 404 and r.json()["detail"] == "path_not_found"


def test_unknown_ref_is_404(api_env, client_as_user):  # noqa: F811
    _seed_app_with_commit(api_env["data_dir"], slug="wac")
    for ref in ("nope", "live", "deployment:abc", "0" * 40):
        r = client_as_user.get("/api/data-apps/wac/code/tree", params={"ref": ref})
        assert r.status_code == 404 and r.json()["detail"] == "ref_not_found", ref


def test_ref_deployment_resolves_to_its_sha(api_env, client_as_user, monkeypatch):  # noqa: F811
    import src.repositories as repos

    data_dir = api_env["data_dir"]
    _seed_app_with_commit(data_dir, slug="wac")
    first = subprocess.run(
        ["git", "-C", str(data_dir / "apps" / "git" / "wac.git"), "rev-parse", "main"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    _commit_on(data_dir, "wac", "main", {"app.py": "2"}, "second")

    class _Deployments:
        def get(self, app_id, deployment_id):
            if deployment_id == "dep1":
                return {"id": "dep1", "app_id": app_id, "sha": first}
            return None

        def list_for_app(self, app_id, limit=20):
            return []

    monkeypatch.setattr(repos, "data_app_deployments_repo", lambda: _Deployments())
    r = client_as_user.get("/api/data-apps/wac/code/tree", params={"ref": "deployment:dep1"})
    assert r.status_code == 200, r.text
    assert r.json()["sha"] == first
    r = client_as_user.get("/api/data-apps/wac/code/tree", params={"ref": "deployment:other"})
    assert r.status_code == 404


def test_sibling_draft_ref_needs_view_access_on_that_draft(api_env, client_as_user, client_as_other_user):  # noqa: F811
    _seed_app_with_commit(api_env["data_dir"], slug="wac")
    client_as_user.post("/api/data-apps/wac/drafts", json={"branch": "other"})
    _share("other1", "wac")
    assert client_as_other_user.get("/api/data-apps/wac/code/tree").status_code == 200
    assert client_as_other_user.get("/api/data-apps/wac--other/code/tree").status_code == 403
    for url, params in (
        ("/api/data-apps/wac/code/tree", {"ref": "wac--other"}),
        ("/api/data-apps/wac/code/file", {"ref": "wac--other", "path": "app.py"}),
    ):
        r = client_as_other_user.get(url, params=params)
        assert r.status_code == 404 and r.json()["detail"] == "ref_not_found", url
    r = client_as_user.get("/api/data-apps/wac/code/tree", params={"ref": "wac--other"})
    assert r.status_code == 200
