from __future__ import annotations

import base64
import hashlib
import inspect
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from src.knowledge_repository.reader import RepositoryReader
from src.repositories.knowledge_repositories_pg import KnowledgeRepositoriesPgRepository

pytestmark = pytest.mark.pg

SECRET_FOLDER = "zz-private-folder-7f3a/"
WRITES = {"create", "delete", "record_push", "set_local_only_paths", "set_indexed_sha"}
ZERO = "0" * 40
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@t",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@t",
    "HOME": "/nonexistent",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def _git(work: Path, *args: str, stdin: bytes | None = None) -> bytes:
    import os

    return subprocess.run(
        ["git", "-C", str(work), *args], input=stdin, capture_output=True, check=True, env={**os.environ, **GIT_ENV}
    ).stdout


def _commit(work: Path, files: dict[str, str], message: str) -> str:
    if not (work / ".git").exists():
        work.mkdir(parents=True, exist_ok=True)
        _git(work, "init", "-q", "-b", "main")
    for name, text in files.items():
        target = work / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", message)
    return _git(work, "rev-parse", "HEAD").decode().strip()


def _pkt(payload: bytes) -> bytes:
    return f"{len(payload) + 4:04x}".encode() + payload


def _push_body(work: Path, old: str, new: str, ref: str = "refs/heads/main", extra: str = "") -> bytes:
    revs = [new] + ([f"^{old}"] if old != ZERO else [])
    listed = _git(work, "rev-list", "--objects", *revs).decode().splitlines()
    names = "".join(f"{line.split(' ', 1)[0]}\n" for line in listed) + (f"{extra}\n" if extra else "")
    pack = _git(work, "pack-objects", "--stdout", "-q", stdin=names.encode())
    command = _pkt(f"{old} {new} {ref}\x00report-status side-band-64k object-format=sha1\n".encode())
    return command + b"0000" + pack


def _basic(token: str) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"x:{token}".encode()).decode()}


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pat(user_id: str, email: str, *, agent_id: str | None = None) -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt = create_access_token(
        user_id,
        email,
        token_id=token_id,
        typ="agent_pat" if agent_id else "pat",
        extra_claims={"agent_id": agent_id} if agent_id else None,
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name=f"{user_id}-pat",
        token_hash=hashlib.sha256(jwt.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
    )
    return jwt


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine):
    from app import instance_config
    from app.auth.jwt import create_access_token
    from src.repositories import agents_repo, user_group_members_repo, user_groups_repo, users_repo
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_session = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump({"knowledge_repository": {"enabled": True, "include_groups": ["Scouts"]}})
    )
    instance_config._instance_config = None
    users_repo().create(id="other1", email="other@test.com", name="Other")
    scouts = user_groups_repo().create(name="Scouts", description="rollout")
    for user_id in ("analyst1", "other1", "admin1"):
        user_group_members_repo().add_member(user_id, scouts["id"], source="system_seed")
    agent = agents_repo().create(id="helper", owner_user_id="analyst1", name="Helper", slug="helper")
    tokens = SimpleNamespace(
        owner=_pat("analyst1", "analyst@test.com"),
        other=_pat("other1", "other@test.com"),
        admin=_pat("admin1", "admin@test.com"),
        agent=_pat("analyst1", "analyst@test.com", agent_id=agent["id"] if isinstance(agent, dict) else "helper"),
        owner_session=create_access_token("analyst1", "analyst@test.com"),
        admin_session=admin_session,
    )
    return SimpleNamespace(client=client, tokens=tokens, work=tmp_path / "vault")


def _create(world, token: str) -> None:
    response = world.client.post("/api/me/knowledge-repository", headers=_bearer(token))
    assert response.status_code == 201, response.text


def _push(world, token: str, old: str, new: str, ref: str = "refs/heads/main", extra: str = ""):
    return world.client.post(
        "/knowledge-repository.git/git-receive-pack",
        headers={**_basic(token), "Content-Type": "application/x-git-receive-pack-request"},
        content=_push_body(world.work, old, new, ref, extra),
    )


def _advertised(world, headers: dict, **kwargs):
    return world.client.get(
        "/knowledge-repository.git/info/refs", params={"service": "git-upload-pack"}, headers=headers, **kwargs
    )


def _want(world, headers: dict, sha: str):
    return world.client.post(
        "/knowledge-repository.git/git-upload-pack",
        headers={**headers, "Content-Type": "application/x-git-upload-pack-request"},
        content=_pkt(f"want {sha}\n".encode()) + b"0000" + _pkt(b"done\n"),
    )


def test_owner_creates_and_pushes_and_admin_sees_only_counts(world):
    _create(world, world.tokens.owner)
    head = _commit(
        world.work,
        {
            "knowledge-base/people/jana.md": "# Jana\n",
            "knowledge-base/personal/vet.md": "---\nvisibility: private\n---\n",
            ".scout-inbox/item.md": "x",
            ".scout-state/schedule.yaml": "slots: []\n",
        },
        "first",
    )
    pushed = _push(world, world.tokens.owner, ZERO, head)
    assert pushed.status_code == 200 and b"ok refs/heads/main" in pushed.content, pushed.content

    status = world.client.get("/api/me/knowledge-repository", headers=_bearer(world.tokens.owner)).json()
    assert status["exists"] and status["head_sha"] == head and status["size_bytes"] > 0
    assert head in _advertised(world, _basic(world.tokens.owner)).text

    listing = world.client.get("/api/admin/knowledge-repositories", headers=_bearer(world.tokens.admin_session))
    assert listing.status_code == 200
    body = listing.json()
    assert body["count"] == 1 and body["repositories"][0]["user_id"] == "analyst1"
    assert head not in listing.text and "jana" not in listing.text and "knowledge-base" not in listing.text


@pytest.mark.parametrize(
    "files,ref,code",
    [
        ({".scout-cache/run.json": "x"}, "refs/heads/main", b"local_only_path_pushed .scout-cache/"),
        ({".scout-state/lease.json": "x"}, "refs/heads/main", b"local_only_path_pushed .scout-state/"),
        ({".Scout-Cache/run.json": "x"}, "refs/heads/main", b"local_only_path_pushed .Scout-Cache/"),
        ({"trading/positions.md": "x"}, "refs/heads/main", b"local_only_path_pushed trading/"),
        ({"notes/.env.local": "TOKEN=1"}, "refs/heads/main", b"secret_file_pushed"),
        ({"notes/a.md": "x"}, "refs/heads/other", b"repository_ref_refused"),
    ],
)
def test_a_push_breaking_a_repository_rule_is_refused_and_writes_nothing(world, files, ref, code):
    _create(world, world.tokens.owner)
    world.client.put(
        "/api/me/knowledge-repository/local-only-paths",
        json={"paths": ["trading/"]},
        headers=_bearer(world.tokens.owner),
    ).raise_for_status()
    base = _commit(world.work, {"notes/start.md": "start"}, "base")
    assert b"ok refs/heads/main" in _push(world, world.tokens.owner, ZERO, base).content
    refused = _commit(world.work, files, "refused")

    response = _push(world, world.tokens.owner, base, refused, ref)

    assert response.status_code == 200 and b"ng " + ref.encode() + b" " + code in response.content, response.content
    advertised = _advertised(world, _basic(world.tokens.owner)).text
    assert base in advertised and refused not in advertised


def test_a_protected_file_added_and_deleted_within_one_push_is_refused(world):
    _create(world, world.tokens.owner)
    base = _commit(world.work, {"notes/a.md": "a"}, "base")
    assert b"ok refs/heads/main" in _push(world, world.tokens.owner, ZERO, base).content
    _commit(world.work, {".scout-cache/run.json": "x"}, "add")
    _git(world.work, "rm", "-q", "-r", ".scout-cache")
    _git(world.work, "commit", "-q", "-m", "delete")
    deleted = _git(world.work, "rev-parse", "HEAD").decode().strip()

    response = _push(world, world.tokens.owner, base, deleted)

    assert b"local_only_path_pushed .scout-cache/" in response.content, response.content


def test_a_pack_carrying_an_unreferenced_object_is_refused(world):
    _create(world, world.tokens.owner)
    head = _commit(world.work, {"notes/a.md": "a"}, "a")
    hidden = (
        _git(world.work, "hash-object", "-w", "--stdin", stdin=b"a Local-Only file nothing points to").decode().strip()
    )

    response = _push(world, world.tokens.owner, ZERO, head, extra=hidden)

    assert b"repository_push_malformed unreferenced objects" in response.content, response.content
    assert head not in _advertised(world, _basic(world.tokens.owner)).text


def test_a_push_that_rewrites_main_is_refused(world):
    _create(world, world.tokens.owner)
    first = _commit(world.work, {"a.md": "a"}, "a")
    assert b"ok refs/heads/main" in _push(world, world.tokens.owner, ZERO, first).content
    _git(world.work, "checkout", "-q", "--orphan", "rewrite")
    rewritten = _commit(world.work, {"b.md": "b"}, "b")

    response = _push(world, world.tokens.owner, first, rewritten)

    assert b"repository_ref_refused" in response.content


def test_nobody_but_the_owner_reaches_a_repository(world):
    from app.auth.elevation import ELEVATION_COOKIE, PAUSED
    from app.auth.view_as import VIEW_AS_COOKIE, sign_ticket

    _create(world, world.tokens.owner)
    head = _commit(world.work, {"knowledge-base/people/jana.md": "# Jana\n"}, "first")
    assert b"ok refs/heads/main" in _push(world, world.tokens.owner, ZERO, head).content
    world.client.put(
        "/api/me/knowledge-repository/local-only-paths",
        json={"paths": ["knowledge-base/personal/", SECRET_FOLDER]},
        headers=_bearer(world.tokens.owner),
    ).raise_for_status()
    _create(world, world.tokens.admin)

    view_as = {
        "access_token": world.tokens.admin_session,
        VIEW_AS_COOKIE: sign_ticket(
            viewer_user_id="admin1",
            viewer_email="admin@test.com",
            target_user_id="analyst1",
            target_email="analyst@test.com",
        ),
    }
    paused = {"access_token": world.tokens.admin_session, ELEVATION_COOKIE: PAUSED}
    callers = {
        "second person": (_bearer(world.tokens.other), {}, _basic(world.tokens.other)),
        "admin": (_bearer(world.tokens.admin_session), {}, _basic(world.tokens.admin)),
        "paused admin": ({}, paused, _basic(world.tokens.admin)),
        "view-as": ({}, view_as, None),
        "agent token": (_bearer(world.tokens.agent), {}, _basic(world.tokens.agent)),
    }
    for name, (rest, cookies, git_headers) in callers.items():
        world.client.cookies.clear()
        world.client.cookies.update(cookies)
        status = world.client.get("/api/me/knowledge-repository", headers=rest)
        assert head not in status.text and SECRET_FOLDER not in status.text, name
        world.client.put("/api/me/knowledge-repository/local-only-paths", json={"paths": []}, headers=rest)
        world.client.cookies.clear()
        if git_headers is not None:
            fetched = _advertised(world, git_headers)
            assert head not in fetched.text, name
            if name in ("second person", "agent token"):
                assert fetched.status_code == 404, name
            assert b"PACK" not in _want(world, git_headers, head).content, name
    world.client.cookies.clear()
    listing = world.client.get("/api/admin/knowledge-repositories", headers=_bearer(world.tokens.admin_session))
    assert listing.json()["count"] == 2 and head not in listing.text and SECRET_FOLDER not in listing.text
    own = world.client.get("/api/me/knowledge-repository", headers=_bearer(world.tokens.owner)).json()
    assert own["head_sha"] == head and SECRET_FOLDER in own["local_only_paths"]
    assert b"PACK" in _want(world, _basic(world.tokens.owner), head).content
    world.client.cookies.update({"access_token": world.tokens.owner_session})
    assert world.client.get("/api/me/knowledge-repository").json()["head_sha"] == head


def test_a_new_local_only_path_removes_its_files_from_main_in_a_server_commit(world):
    _create(world, world.tokens.owner)
    head = _commit(world.work, {"notes/keep.md": "keep", "trading/positions.md": "secret"}, "first")
    assert b"ok refs/heads/main" in _push(world, world.tokens.owner, ZERO, head).content

    response = world.client.put(
        "/api/me/knowledge-repository/local-only-paths",
        json={"paths": ["trading/"]},
        headers=_bearer(world.tokens.owner),
    )

    assert response.status_code == 200 and response.json()["removed_from_head"] == ["trading/positions.md"]
    status = world.client.get("/api/me/knowledge-repository", headers=_bearer(world.tokens.owner)).json()
    assert status["head_sha"] != head
    _git(world.work, "fetch", "-q", str(Path(world.work.parent / "knowledge-repositories" / "analyst1.git")), "main")
    assert _git(world.work, "ls-tree", "-r", "--name-only", "FETCH_HEAD").decode().split() == ["notes/keep.md"]


def test_every_repository_read_takes_a_repository_reader():
    missing = []
    for name, method in inspect.getmembers(KnowledgeRepositoriesPgRepository, predicate=inspect.isfunction):
        if name.startswith("_") or name in WRITES:
            continue
        parameter = inspect.signature(method).parameters.get("reader")
        if (
            parameter is None
            or parameter.kind is not inspect.Parameter.KEYWORD_ONLY
            or parameter.annotation not in (RepositoryReader, "RepositoryReader")
        ):
            missing.append(name)
    assert not missing, f"a repository read without a keyword-only RepositoryReader: {missing}"
