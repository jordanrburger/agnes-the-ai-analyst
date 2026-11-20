import subprocess

import pytest

from src.data_apps import code_store
from src.data_apps.git_repos import init_app_repo, repo_path


def _git(slug, *args, input=None, env=None):
    import os

    r = subprocess.run(
        ["git", "-C", str(repo_path(slug)), *args],
        input=input,
        capture_output=True,
        check=True,
        env={**os.environ, **(env or {})},
    )
    return r.stdout.decode().strip()


def _commit(slug, files, parent, author_email, tmp_index="index.tmp", message="msg"):
    index = {"GIT_INDEX_FILE": str(repo_path(slug) / tmp_index)}
    for name, data in files.items():
        blob = _git(slug, "hash-object", "-w", "--stdin", input=data)
        _git(slug, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}", env=index)
    tree = _git(slug, "write-tree", env=index)
    (repo_path(slug) / tmp_index).unlink()
    env = {
        "GIT_AUTHOR_NAME": "A",
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": "A",
        "GIT_COMMITTER_EMAIL": author_email,
    }
    args = ["commit-tree", tree, "-m", message] + (["-p", parent] if parent else [])
    sha = _git(slug, *args, env=env)
    _git(slug, "update-ref", "refs/heads/main", sha)
    return sha


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    init_app_repo("demo")
    return "demo"


def test_list_tree_marks_binary_and_sizes(repo):
    sha = _commit(repo, {"a.js": b"x\n", "logo.png": b"\x89PNG\x00\x01"}, None, "p@x")
    listing = code_store.list_tree(repo, sha, max_entries=100)
    assert {(e.path, e.binary) for e in listing.entries} == {("a.js", False), ("logo.png", True)}
    assert {e.path: e.size for e in listing.entries}["a.js"] == 2
    assert listing.truncated is False


def test_tree_truncates_at_max_entries(repo):
    sha = _commit(repo, {f"node_modules/m{i}.js": b"x" for i in range(30)}, None, "p@x")
    listing = code_store.list_tree(repo, sha, max_entries=10)
    assert len(listing.entries) == 10 and listing.truncated is True


def test_read_file_too_large_and_binary(repo):
    sha = _commit(repo, {"big.txt": b"a" * 2000, "b.bin": b"\x00\x01", "ok.txt": b"hi\n"}, None, "p@x")
    assert code_store.read_file(repo, sha, "big.txt", max_bytes=1000).too_large is True
    assert code_store.read_file(repo, sha, "b.bin", max_bytes=1000).binary is True
    assert code_store.read_file(repo, sha, "ok.txt", max_bytes=1000).text == "hi\n"
    assert code_store.read_file(repo, sha, "missing.txt", max_bytes=1000) is None


def test_changes_counts_lines_and_marks_agent_commits(repo):
    a = _commit(repo, {"app.js": b"1\n2\n"}, None, "p@x")
    b = _commit(repo, {"app.js": b"1\n3\n", "new.js": b"n\n"}, a, code_store.AGENT_GIT_EMAIL)
    got = {c.path: (c.status, c.added, c.removed) for c in code_store.changes(repo, a, b)}
    assert got == {"app.js": ("M", 1, 1), "new.js": ("A", 1, 0)}
    log = code_store.commits_between(repo, a, b)
    assert [c.agent for c in log] == [True]
    assert sorted(log[0].files) == ["app.js", "new.js"]
    assert code_store.merge_base(repo, a, b) == a
    assert code_store.is_ancestor(repo, a, b) is True
    assert code_store.is_ancestor(repo, b, a) is False


def test_git_failures_raise_instead_of_looking_empty(repo):
    a = _commit(repo, {"app.js": b"1\n"}, None, "p@x")
    missing = "0" * 40
    for call in (
        lambda: code_store.list_tree(repo, missing, max_entries=10),
        lambda: code_store.changes(repo, a, missing),
        lambda: code_store.commits_between(repo, a, missing),
        lambda: code_store.is_ancestor(repo, a, missing),
        lambda: code_store.read_file(repo, missing, "app.js", max_bytes=10),
    ):
        with pytest.raises(code_store.CodeStoreError):
            call()


def test_commit_message_cannot_forge_a_commit_record(repo):
    a = _commit(repo, {"a.js": b"1\n"}, None, "p@x")
    forged = "x\x1e" + "f" * 40 + "\x1fn\x1f" + code_store.AGENT_GIT_EMAIL + "\x1f2026-01-01T00:00:00+00:00\x1fm\x1f"
    _commit(repo, {"a.js": b"2\n"}, a, "p@x", message=forged)
    log = code_store.commits_between(repo, a, "main")
    assert len(log) == 1 and log[0].agent is False and log[0].files == ["a.js"]


@pytest.mark.parametrize(
    "bad,code",
    [
        ("../x", "invalid_path"),
        ("/etc/passwd", "invalid_path"),
        ("a/.git/config", "invalid_path"),
        ("a\x00b", "invalid_path"),
        (".env", "env_file_refused"),
        ("cfg/.env.local", "env_file_refused"),
    ],
)
def test_safe_path_refuses(bad, code):
    with pytest.raises(code_store.UnsafePath) as err:
        code_store.safe_path(bad)
    assert err.value.code == code
