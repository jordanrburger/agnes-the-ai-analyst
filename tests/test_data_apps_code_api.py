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


def _rev(data_dir, slug, ref):
    return subprocess.run(
        ["git", "-C", str(data_dir / "apps" / "git" / f"{slug}.git"), "rev-parse", ref],
        check=True,
        capture_output=True,
        text=True,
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
    first = _rev(data_dir, "wac", "main")
    _commit_on(data_dir, "wac", "main", {"app.py": "2"}, "second")

    from src.repositories import data_apps_repo

    app_id = data_apps_repo().get_by_slug("wac")["id"]

    class _Deployments:
        def get(self, for_app, deployment_id):
            if deployment_id == "dep1" and for_app == app_id:
                return {"id": "dep1", "app_id": for_app, "sha": first}
            return None

        def list_for_app(self, app_id, limit=20):
            return []

    monkeypatch.setattr(repos, "data_app_deployments_repo", lambda: _Deployments())
    client_as_user.post("/api/data-apps/wac/drafts", json={"branch": "zs"})
    for slug in ("wac", "wac--zs"):
        r = client_as_user.get(f"/api/data-apps/{slug}/code/tree", params={"ref": "deployment:dep1"})
        assert r.status_code == 200, (slug, r.text)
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


def _draft(api_env, client_as_user, slug="wc", branch="zs", files=None):  # noqa: F811
    _seed_app_with_commit(api_env["data_dir"], slug=slug, extra_files=files or {"README.md": "r\n"})
    assert client_as_user.post(f"/api/data-apps/{slug}/drafts", json={"branch": branch}).status_code == 201
    return f"{slug}--{branch}"


def _head(client_as_user, draft):  # noqa: F811
    return client_as_user.get(f"/api/data-apps/{draft}/code/tree").json()["sha"]


def _commit(client_as_user, draft, base, ops, files=None, message=None):  # noqa: F811
    import json

    manifest = {"base": base, "message": message, "ops": ops}
    parts = {"manifest": (None, json.dumps(manifest))}
    for name, data in (files or {}).items():
        parts[name] = (name, data)
    return client_as_user.post(f"/api/data-apps/{draft}/code/commit", files=parts)


@pytest.fixture
def reloads(monkeypatch):
    calls = []
    import app.api.data_apps_code as mod

    monkeypatch.setattr(mod, "reload_draft", lambda row, *, actor_id: calls.append(row["slug"]) or "restart")
    return calls


def test_commit_saves_to_draft_as_the_person(api_env, client_as_user, reloads):  # noqa: F811
    draft = _draft(api_env, client_as_user)
    r = _commit(
        client_as_user,
        draft,
        _head(client_as_user, draft),
        [{"op": "put", "path": "app.js", "part": "f0"}],
        {"f0": b"console.log(1)\n"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["reload"] == "restart" and len(r.json()["sha"]) == 40
    assert reloads == [draft]
    body = client_as_user.get(f"/api/data-apps/{draft}/code/changes").json()
    assert [f["path"] for f in body["files"]] == ["app.js"]
    assert body["files"][0]["authors"] == ["Owner"] and body["files"][0]["agent"] is False
    assert body["commits"][0]["message"] == "Added app.js"


def test_a_draft_opened_from_the_live_app_marks_its_changed_files(api_env, client_as_user, reloads):  # noqa: F811
    draft = _draft(api_env, client_as_user)
    ops = [{"op": "put", "path": "README.md", "part": "f0"}]
    assert _commit(client_as_user, draft, _head(client_as_user, draft), ops, {"f0": b"2\n"}).status_code == 200
    body = client_as_user.get("/api/data-apps/wc/code/tree", params={"ref": draft}).json()
    assert body["base_sha"]
    assert {e["path"]: e["status"] for e in body["entries"]}["README.md"] == "M"


def test_removed_files_count_toward_the_tree_limit(api_env, client_as_user, reloads):  # noqa: F811
    import yaml

    from app import instance_config

    draft = _draft(api_env, client_as_user)
    ops = [{"op": "delete", "path": "README.md"}]
    assert _commit(client_as_user, draft, _head(client_as_user, draft), ops).status_code == 200
    (api_env["data_dir"] / "state" / "instance.yaml").write_text(
        yaml.dump({"data_apps": {"enabled": True, "code_tree_max_entries": 1}})
    )
    instance_config._instance_config = None
    body = client_as_user.get("/api/data-apps/wc/code/tree", params={"ref": draft}).json()
    assert len(body["entries"]) == 1 and body["truncated"] is True


def test_commit_message_says_added_for_a_new_file_and_edited_for_an_existing_one(api_env, client_as_user, reloads):  # noqa: F811
    draft = _draft(api_env, client_as_user)
    base = _head(client_as_user, draft)
    ops = [{"op": "put", "path": "new.js", "part": "f0"}]
    assert _commit(client_as_user, draft, base, ops, {"f0": b"1\n"}).status_code == 200
    ops = [{"op": "put", "path": "README.md", "part": "f0"}]
    assert _commit(client_as_user, draft, _head(client_as_user, draft), ops, {"f0": b"2\n"}).status_code == 200
    messages = [c["message"] for c in client_as_user.get(f"/api/data-apps/{draft}/code/changes").json()["commits"]]
    assert "Added new.js" in messages and "Edited README.md" in messages


def test_commit_refuses_live_slug(api_env, client_as_user, reloads):  # noqa: F811
    draft = _draft(api_env, client_as_user)
    base = _head(client_as_user, draft)
    r = _commit(client_as_user, "wc", base, [{"op": "put", "path": "a.js", "part": "f0"}], {"f0": b"x"})
    assert r.status_code == 409 and r.json()["detail"] == "not_a_draft"


@pytest.mark.parametrize("path", ["../x", "/abs", "a/.git/HEAD", ".env.production"])
def test_commit_refuses_unsafe_paths(api_env, client_as_user, reloads, path):  # noqa: F811
    draft = _draft(api_env, client_as_user)
    r = _commit(
        client_as_user, draft, _head(client_as_user, draft), [{"op": "put", "path": path, "part": "f0"}], {"f0": b"x"}
    )
    assert r.status_code == 400, r.text
    assert r.json()["detail"] in ("invalid_path", "env_file_refused")
    assert reloads == []


def test_drafts_on_main_or_agnes_live_are_refused(api_env, client_as_user, reloads):  # noqa: F811
    from src.repositories import data_apps_repo

    data_dir = api_env["data_dir"]
    _seed_app_with_commit(data_dir, slug="wr")
    for branch in ("main", "agnes-live"):
        r = client_as_user.post("/api/data-apps/wr/drafts", json={"branch": branch})
        assert r.status_code == 400 and r.json()["detail"] == "invalid_branch", branch
    parent = data_apps_repo().get_by_slug("wr")
    for branch in ("main", "agnes-live"):
        data_apps_repo().create_draft(
            parent_app_id=parent["id"], slug=f"wr--{branch}", branch=branch, owner_user_id=parent["owner_user_id"]
        )
    base = _rev(data_dir, "wr", "main")
    for draft in ("wr--main", "wr--agnes-live"):
        r = _commit(client_as_user, draft, base, [{"op": "put", "path": "a.js", "part": "f0"}], {"f0": b"x"})
        assert r.status_code == 409 and r.json()["detail"] == "not_a_draft", draft
        r = client_as_user.post(f"/api/data-apps/{draft}/code/update", json={"base": base, "main": base})
        assert r.status_code == 409 and r.json()["detail"] == "not_a_draft", draft
        r = client_as_user.post(f"/api/data-apps/wr/drafts/{draft}/publish", json={})
        assert r.status_code == 400 and r.json()["detail"] == "not_a_draft", draft
    assert client_as_user.delete("/api/data-apps/wr/drafts/wr--main").status_code == 204
    assert _rev(data_dir, "wr", "main") == base and reloads == []


def test_commit_on_moved_head_conflicts_only_on_touched_paths(api_env, client_as_user, reloads):  # noqa: F811
    draft = _draft(api_env, client_as_user)
    base = _head(client_as_user, draft)
    first = _commit(client_as_user, draft, base, [{"op": "put", "path": "README.md", "part": "f0"}], {"f0": b"a\n"})
    second = _commit(client_as_user, draft, base, [{"op": "put", "path": "app.js", "part": "f0"}], {"f0": b"b\n"})
    third = _commit(client_as_user, draft, base, [{"op": "put", "path": "app.js", "part": "f0"}], {"f0": b"c\n"})
    assert first.status_code == 200 and second.status_code == 200, (first.text, second.text)
    assert third.status_code == 409
    assert third.json()["detail"] == "stale_base"
    assert third.json()["paths"] == ["app.js"]


def test_commit_over_file_limit_is_413(api_env, client_as_user, reloads, monkeypatch):  # noqa: F811
    import app.api.data_apps_code as mod

    real = mod._effective_config
    monkeypatch.setattr(mod, "_effective_config", lambda: {**real(), "code_upload_max_file_bytes": 10})
    draft = _draft(api_env, client_as_user)
    r = _commit(
        client_as_user,
        draft,
        _head(client_as_user, draft),
        [{"op": "put", "path": "big.txt", "part": "f0"}],
        {"f0": b"x" * 11},
    )
    assert r.status_code == 413
    assert r.json()["detail"] == "upload_too_large"
    assert r.json()["limit"] == 10 and r.json()["field"] == "file"


def test_commit_rejects_bad_manifest(api_env, client_as_user, reloads):  # noqa: F811
    draft = _draft(api_env, client_as_user)
    base = _head(client_as_user, draft)
    assert _commit(client_as_user, draft, base, [{"op": "put", "path": "a", "part": "nope"}]).status_code == 400
    assert _commit(client_as_user, draft, base, [{"op": "chmod", "path": "a"}]).status_code == 400
    assert _commit(client_as_user, draft, "zz", [{"op": "delete", "path": "README.md"}]).status_code == 400


def test_commit_move_delete_restore(api_env, client_as_user, reloads):  # noqa: F811
    draft = _draft(api_env, client_as_user, files={"README.md": "r\n", "old.txt": "o\n"})
    base = _head(client_as_user, draft)
    r = _commit(
        client_as_user,
        draft,
        base,
        [{"op": "move", "from": "old.txt", "to": "new.txt"}, {"op": "delete", "path": "README.md"}],
    )
    assert r.status_code == 200, r.text
    head = r.json()["sha"]
    r = _commit(client_as_user, draft, head, [{"op": "restore", "path": "README.md", "from": base}])
    assert r.status_code == 200, r.text
    entries = client_as_user.get(f"/api/data-apps/{draft}/code/tree").json()["entries"]
    paths = [e["path"] for e in entries if e["status"] != "D"]
    assert "new.txt" in paths and "README.md" in paths and "old.txt" not in paths


def test_viewer_cannot_commit(api_env, client_as_user, client_as_other_user, reloads):  # noqa: F811
    draft = _draft(api_env, client_as_user)
    _share("other1", "wc")
    base = _head(client_as_user, draft)
    r = _commit(client_as_other_user, draft, base, [{"op": "put", "path": "a.js", "part": "f0"}], {"f0": b"x"})
    assert r.status_code == 403


def test_commit_over_file_count_is_413(api_env, client_as_user, reloads, monkeypatch):  # noqa: F811
    import app.api.data_apps_code as mod

    real = mod._effective_config
    monkeypatch.setattr(mod, "_effective_config", lambda: {**real(), "code_upload_max_files": 2})
    draft = _draft(api_env, client_as_user)
    ops = [{"op": "put", "path": f"f{i}.txt", "part": f"f{i}"} for i in range(3)]
    r = _commit(client_as_user, draft, _head(client_as_user, draft), ops, {f"f{i}": b"x" for i in range(3)})
    assert r.status_code == 413, r.text
    assert r.json() == {"detail": "upload_too_large", "limit": 2, "field": "files"}


def test_commit_over_total_is_413_even_when_chunked(api_env, client_as_user, reloads, monkeypatch):  # noqa: F811
    import app.api.data_apps_code as mod

    real = mod._effective_config
    monkeypatch.setattr(mod, "_effective_config", lambda: {**real(), "code_upload_max_bytes": 100})
    monkeypatch.setattr(mod, "_MANIFEST_MAX_BYTES", 1000)
    draft = _draft(api_env, client_as_user)
    head = _head(client_as_user, draft)
    ops = [{"op": "put", "path": "a.txt", "part": "f0"}]
    r = _commit(client_as_user, draft, head, ops, {"f0": b"x" * 200_000})
    assert r.status_code == 413, r.text
    assert r.json()["field"] == "total" and r.json()["limit"] == 100


def test_commit_authorizes_before_reading_the_body(api_env, client_as_user, reloads, monkeypatch):  # noqa: F811
    import app.api.data_apps_code as mod

    _draft(api_env, client_as_user)
    reads = []
    real = mod.Request.form

    async def spy(self, **kw):
        reads.append(1)
        return await real(self, **kw)

    monkeypatch.setattr(mod.Request, "form", spy)
    for slug, status in (("wc", 409), ("nope", 404)):
        r = _commit(client_as_user, slug, "a" * 40, [{"op": "delete", "path": "x"}])
        assert r.status_code == status, r.text
    assert reads == []


def test_commit_chunked_body_stops_at_the_total_limit(api_env, client_as_user, reloads, monkeypatch):  # noqa: F811
    import json

    import app.api.data_apps_code as mod
    from tests.test_data_apps_api import _auth

    real = mod._effective_config
    monkeypatch.setattr(mod, "_effective_config", lambda: {**real(), "code_upload_max_bytes": 100})
    monkeypatch.setattr(mod, "_MANIFEST_MAX_BYTES", 1000)
    draft = _draft(api_env, client_as_user)
    manifest = json.dumps({"base": _head(client_as_user, draft), "ops": [{"op": "put", "path": "a.txt", "part": "f0"}]})

    def body():
        yield b'--B\r\nContent-Disposition: form-data; name="manifest"\r\n\r\n' + manifest.encode() + b"\r\n"
        yield b'--B\r\nContent-Disposition: form-data; name="f0"; filename="a"\r\n\r\n'
        for _ in range(200):
            yield b"x" * 1000
        yield b"\r\n--B--\r\n"

    headers = {**_auth(api_env["owner_pat"]), "Content-Type": "multipart/form-data; boundary=B"}
    r = api_env["client"].post(f"/api/data-apps/{draft}/code/commit", content=body(), headers=headers)
    assert r.status_code == 413, r.text
    assert r.json()["field"] == "total"


def _fork_main_and_draft(api_env, client_as_user, draft_text, main_text):  # noqa: F811
    draft = _draft(api_env, client_as_user, files={"a.txt": "1\n2\n3\n", "b.txt": "b\n"})
    _commit_on(api_env["data_dir"], "wc", "zs", {"a.txt": draft_text}, "draft edit")
    _commit_on(api_env["data_dir"], "wc", "main", {"a.txt": main_text}, "main edit", tag="m")
    return draft, _rev(api_env["data_dir"], "wc", "refs/heads/zs"), _rev(api_env["data_dir"], "wc", "refs/heads/main")


def test_update_route_409_lists_conflicts(api_env, client_as_user, reloads):  # noqa: F811
    draft, base, main = _fork_main_and_draft(api_env, client_as_user, "1\nD\n3\n", "1\nM\n3\n")
    r = client_as_user.post(f"/api/data-apps/{draft}/code/update", json={"base": base, "main": main})
    assert r.status_code == 409 and r.json()["detail"] == "update_conflicts"
    assert r.json()["conflicts"] == [
        {"path": "a.txt", "kind": "content", "base": "1\n2\n3\n", "mine": "1\nD\n3\n", "live": "1\nM\n3\n"}
    ]
    assert _rev(api_env["data_dir"], "wc", "refs/heads/zs") == base and reloads == []


def test_update_route_merges_with_a_decision_and_reloads(api_env, client_as_user, reloads):  # noqa: F811
    draft, base, main = _fork_main_and_draft(api_env, client_as_user, "1\nD\n3\n", "1\nM\n3\n")
    r = client_as_user.post(
        f"/api/data-apps/{draft}/code/update",
        json={"base": base, "main": main, "resolutions": {"a.txt": {"take": "live"}}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["reload"] == "restart" and reloads == [draft]
    assert _rev(api_env["data_dir"], "wc", "refs/heads/zs") == r.json()["sha"]
    shown = client_as_user.get(f"/api/data-apps/{draft}/code/file", params={"path": "a.txt"}).json()
    assert shown["text"] == "1\nM\n3\n"


def test_update_route_draft_moved_unsafe_paths_and_live_slug(api_env, client_as_user, reloads):  # noqa: F811
    draft, base, main = _fork_main_and_draft(api_env, client_as_user, "1\nD\n3\n", "1\nM\n3\n")
    url = f"/api/data-apps/{draft}/code/update"
    assert client_as_user.post(url, json={"base": main, "main": main}).json()["detail"] == "draft_moved"
    assert client_as_user.post(url, json={"base": base, "main": base}).json()["detail"] == "draft_moved"
    r = client_as_user.post(url, json={"base": base, "main": main, "resolutions": {"../x": {"take": "mine"}}})
    assert r.status_code == 400 and r.json()["detail"] == "invalid_path"
    r = client_as_user.post(url, json={"base": base, "main": main, "resolutions": {"b.txt": {"take": "mine"}}})
    assert r.status_code == 400 and r.json()["detail"] == "invalid_update"
    r = client_as_user.post("/api/data-apps/wc/code/update", json={"base": base, "main": main})
    assert r.status_code == 409 and r.json()["detail"] == "not_a_draft"
    assert reloads == []


def test_update_route_env_conflict_has_no_text_and_take_live_resolves(api_env, client_as_user, reloads):  # noqa: F811
    draft = _draft(api_env, client_as_user, files={".env.example": "K=1\n"})
    _commit_on(api_env["data_dir"], "wc", "zs", {".env.example": "K=D\n"}, "d")
    _commit_on(api_env["data_dir"], "wc", "main", {".env.example": "K=M\n"}, "m", tag="m")
    base, main = _rev(api_env["data_dir"], "wc", "refs/heads/zs"), _rev(api_env["data_dir"], "wc", "refs/heads/main")
    url = f"/api/data-apps/{draft}/code/update"
    r = client_as_user.post(url, json={"base": base, "main": main})
    assert r.status_code == 409 and r.json()["detail"] == "update_conflicts"
    assert r.json()["conflicts"] == [
        {"path": ".env.example", "kind": "content", "base": None, "mine": None, "live": None}
    ]
    r = client_as_user.post(
        url, json={"base": base, "main": main, "resolutions": {".env.example": {"content": "K=X\n"}}}
    )
    assert r.status_code == 400 and r.json()["detail"] == "env_file_refused"
    r = client_as_user.post(url, json={"base": base, "main": main, "resolutions": {".env.example": {"take": "live"}}})
    assert r.status_code == 200, r.text


def test_a_draft_never_runs_in_dev_mode(api_env, client_as_user):  # noqa: F811
    import json

    from src.data_apps.spec import build_container_spec
    from src.repositories import data_apps_repo

    data_dir = api_env["data_dir"]
    _seed_app_with_commit(data_dir, slug="wdev")
    d = client_as_user.post("/api/data-apps/wdev/drafts", json={"branch": "zs"}).json()
    _commit_on(data_dir, "wdev", "zs", {"keboola-config/supervisord-dev/app.conf": "[program:app]\n"}, "dev")
    row = {**data_apps_repo().get(d["id"]), "env": json.dumps({"KBC_APP_MODE": "dev"})}
    defaults = {"runtime_image": "img:1", "default_mem_limit": "1g", "default_cpus": 1.0}
    assert "KBC_APP_MODE" not in build_container_spec(row, defaults=defaults, data_dir=str(data_dir))["env"]


def test_save_restart_waits_for_a_busy_draft_and_deploy_waits_for_it(api_env, client_as_user, monkeypatch):  # noqa: F811
    from contextlib import nullcontext

    from fastapi import HTTPException

    import app.api.data_apps as apps_mod
    import app.services.data_app_code as svc
    from src.repositories import data_apps_repo

    draft = _draft(api_env, client_as_user, slug="wl")
    row = data_apps_repo().get_by_slug(draft)
    data_apps_repo().set_state(row["id"], "running")
    restarts, waiting = [], []
    monkeypatch.setattr(apps_mod, "redeploy_current", lambda r: restarts.append(r["slug"]))
    monkeypatch.setattr(apps_mod, "recorded_deployment", lambda *a, **k: nullcontext())
    monkeypatch.setattr(apps_mod, "_await_container_ready", lambda slug, budget: "ready")
    monkeypatch.setattr(svc, "_start", lambda target, *args: waiting.append((target, args)))

    acquired, deploy_holder = apps_mod.try_acquire_op_lease(draft)
    assert acquired
    assert svc.reload_draft(row, actor_id="u") == "restart"
    assert svc.reload_draft(row, actor_id="u") == "restart"
    apps_mod.release_op_lease(draft, deploy_holder)
    for target, args in waiting:
        target(*args)
    assert restarts == [draft]
    assert data_apps_repo().get(row["id"])["state"] == "running"

    svc.reload_draft(row, actor_id="u")
    svc.clear_pending_reload(draft)
    waiting[-1][0](*waiting[-1][1])
    assert restarts == [draft]

    acquired, reload_holder = apps_mod.try_acquire_op_lease(draft)
    with pytest.raises(HTTPException) as refused:
        apps_mod._deploy_lease(draft, row)
    assert refused.value.detail == "operation_in_progress"
    svc._mark(svc._running_key(draft))

    def reload_finishes():
        svc._clear(svc._running_key(draft))
        apps_mod.release_op_lease(draft, reload_holder)

    monkeypatch.setattr(svc, "pause_for_reload", reload_finishes)
    holder = apps_mod._deploy_lease(draft, row)
    apps_mod.release_op_lease(draft, holder)

    data_apps_repo().set_state(row["id"], "stopped")
    assert svc.reload_draft(row, actor_id="u") == "none"
