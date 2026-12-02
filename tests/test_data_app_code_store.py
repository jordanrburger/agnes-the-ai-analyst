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


def _blob(slug, spec):
    return subprocess.run(
        ["git", "-C", str(repo_path(slug)), "cat-file", "blob", spec], capture_output=True, check=True
    ).stdout


def _commit(slug, files, parent, author_email, tmp_index="index.tmp", message="msg", ref="main"):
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
    _git(slug, "update-ref", f"refs/heads/{ref}", sha)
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
    b = _commit(repo, {"a.js": b"2\n"}, a, "p@x", message=forged)
    log = code_store.commits_between(repo, a, b)
    assert len(log) == 1 and log[0].agent is False and log[0].files == ["a.js"]


@pytest.mark.parametrize(
    "bad,code",
    [
        ("../x", "invalid_path"),
        ("/etc/passwd", "invalid_path"),
        ("a/.git/config", "invalid_path"),
        ("a\x00b", "invalid_path"),
        ("a\nb", "invalid_path"),
        ("a\x7fb", "invalid_path"),
        (".env", "env_file_refused"),
        ("cfg/.env.local", "env_file_refused"),
    ],
)
def test_safe_path_refuses(bad, code):
    with pytest.raises(code_store.UnsafePath) as err:
        code_store.safe_path(bad)
    assert err.value.code == code


def _write(repo, base, ops, branch="main"):
    return code_store.write_commit(
        repo,
        branch,
        base=base,
        ops=ops,
        author_name="Eve",
        author_email="eve@x",
        message="edit",
    )


def test_put_keeps_crlf_and_missing_final_newline(repo):
    base = _commit(repo, {"app.js": b"a\r\nb\r\nc"}, None, "p@x")
    new = _write(repo, base, [code_store.Put("app.js", b"a\r\nB\r\nc")])
    assert _git(repo, "rev-parse", "refs/heads/main") == new
    assert _blob(repo, f"{new}:app.js") == b"a\r\nB\r\nc"
    assert _git(repo, "log", "-1", "--format=%an <%ae> %cn <%ce>", new) == "Eve <eve@x> Eve <eve@x>"


def test_commit_leaves_untouched_binary_blobs_identical(repo):
    base = _commit(repo, {"logo.png": b"\x89PNG\x00\x01", "app.js": b"1\n"}, None, "p@x")
    before = _git(repo, "rev-parse", f"{base}:logo.png")
    new = _write(repo, base, [code_store.Put("app.js", b"2\n")])
    assert _git(repo, "rev-parse", f"{new}:logo.png") == before


def test_commit_on_moved_head_applies_when_paths_differ(repo):
    base = _commit(repo, {"app.js": b"1\n", "README.md": b"r\n"}, None, "p@x")
    head = _commit(repo, {"app.js": b"1\n", "README.md": b"r2\n"}, base, "q@x")
    new = _write(repo, base, [code_store.Put("app.js", b"2\n")])
    assert _git(repo, "rev-parse", f"{new}^") == head
    assert _git(repo, "show", f"{new}:README.md") == "r2"
    assert _git(repo, "show", f"{new}:app.js") == "2"


def test_commit_on_moved_head_raises_stale_base_for_touched_path(repo):
    base = _commit(repo, {"app.js": b"1\n"}, None, "p@x")
    _commit(repo, {"app.js": b"other\n"}, base, "q@x")
    with pytest.raises(code_store.StaleBase) as exc:
        _write(repo, base, [code_store.Put("app.js", b"2\n")])
    assert exc.value.paths == ["app.js"]


def test_restore_brings_back_a_deleted_file_and_drops_an_added_one(repo):
    first = _commit(repo, {"app.js": b"1\n"}, None, "p@x")
    base = _write(repo, first, [code_store.Delete("app.js"), code_store.Put("new.js", b"n\n")])
    new = _write(repo, base, [code_store.Restore("app.js", first), code_store.Restore("new.js", first)])
    assert _git(repo, "ls-tree", "-r", "--name-only", new) == "app.js"


def test_move_and_delete_and_unsafe_paths(repo):
    base = _commit(repo, {"a.js": b"1\n", "b.js": b"2\n"}, None, "p@x")
    new = _write(repo, base, [code_store.Move("a.js", "src/a.js"), code_store.Delete("b.js")])
    assert _git(repo, "ls-tree", "-r", "--name-only", new) == "src/a.js"
    for bad in ("../x", "a/.git/config", ".env.local"):
        with pytest.raises(code_store.UnsafePath):
            _write(repo, new, [code_store.Put(bad, b"x")])
    with pytest.raises(code_store.UnsafePath):
        _write(repo, new, [code_store.Move("src/a.js", "../b")])
    assert _git(repo, "rev-parse", "refs/heads/main") == new


def test_branch_moved_when_ref_update_loses_race(repo, monkeypatch):
    base = _commit(repo, {"app.js": b"1\n"}, None, "p@x")
    real = code_store._run

    def racing(slug, *args, **kw):
        if args[0] == "commit-tree":
            _commit(repo, {"x.js": b"x\n"}, base, "q@x")
        return real(slug, *args, **kw)

    monkeypatch.setattr(code_store, "_run", racing)
    with pytest.raises(code_store.BranchMoved):
        _write(repo, base, [code_store.Put("app.js", b"2\n")])


def test_option_like_revisions_are_refused_and_write_nothing(repo, tmp_path):
    sha = _commit(repo, {"a.js": b"1\n"}, None, "p@x")
    target = tmp_path / "pwned"
    bad = f"--output={target}"
    calls = [
        lambda: code_store.list_tree(repo, bad, max_entries=5),
        lambda: code_store.read_file(repo, bad, "a.js", max_bytes=10),
        lambda: code_store.changes(repo, bad, sha),
        lambda: code_store.commits_between(repo, bad, sha),
        lambda: code_store.merge_base(repo, bad, sha),
        lambda: code_store.is_ancestor(repo, sha, bad),
        lambda: _write(repo, bad, [code_store.Put("a.js", b"2\n")]),
        lambda: _write(repo, sha, [code_store.Restore("a.js", bad)]),
    ]
    for call in calls:
        with pytest.raises(code_store.CodeStoreError):
            call()
    assert not target.exists()


def test_update_ref_fault_is_not_reported_as_branch_moved(repo, monkeypatch):
    base = _commit(repo, {"app.js": b"1\n"}, None, "p@x")
    real = code_store.git

    def failing(path, *args, **kw):
        if args[0] == "update-ref":
            return subprocess.CompletedProcess(args, 1, b"", b"cannot lock ref")
        return real(path, *args, **kw)

    monkeypatch.setattr(code_store, "git", failing)
    with pytest.raises(code_store.CodeStoreError, match="cannot lock ref"):
        _write(repo, base, [code_store.Put("app.js", b"2\n")])


def _fork(repo, base_files, draft_files, main_files):
    base = _commit(repo, base_files, None, "p@x")
    draft = _commit(repo, draft_files, base, "d@x", ref="draft")
    main = _commit(repo, main_files, base, "m@x")
    return base, draft, main


def _merge(repo, draft, main, resolutions=None):
    return code_store.merge_main(
        repo, "draft", base=draft, main=main, resolutions=resolutions or {}, author_name="N", author_email="n@x"
    )


def test_merge_main_clean_writes_a_merge_commit(repo):
    _, draft, main = _fork(
        repo, {"a.txt": b"1\n2\n3\n", "b.txt": b"b\n"}, {"a.txt": b"1\n2\n3\n", "b.txt": b"d\n"}, {"a.txt": b"X\n2\n3\n", "b.txt": b"b\n"}
    )
    result = _merge(repo, draft, main)
    assert result.conflicts == [] and result.sha
    assert _git(repo, "rev-parse", "refs/heads/draft") == result.sha
    assert _git(repo, "rev-list", "--parents", "-n1", result.sha).split()[1:] == [draft, main]
    assert _blob(repo, f"{result.sha}:a.txt") == b"X\n2\n3\n" and _blob(repo, f"{result.sha}:b.txt") == b"d\n"
    assert result.merged == ["a.txt"]
    assert _git(repo, "log", "-1", "--format=%s", result.sha) == "Updated the draft from live"


def test_merge_main_same_lines_returns_conflict_and_writes_nothing(repo):
    _, draft, main = _fork(repo, {"a.txt": b"1\n2\n3\n"}, {"a.txt": b"1\nD\n3\n"}, {"a.txt": b"1\nM\n3\n"})
    result = _merge(repo, draft, main)
    assert result.sha is None
    assert [(c.path, c.kind, c.base, c.mine, c.theirs) for c in result.conflicts] == [
        ("a.txt", "content", "1\n2\n3\n", "1\nD\n3\n", "1\nM\n3\n")
    ]
    assert _git(repo, "rev-parse", "refs/heads/draft") == draft


def test_merge_main_with_resolutions_takes_mine_and_theirs(repo):
    files = {"a.txt": b"1\n2\n", "b.txt": b"1\n2\n", "c.txt": b"1\n2\n"}
    _, draft, main = _fork(
        repo,
        files,
        {"a.txt": b"D\n2\n", "b.txt": b"D\n2\n", "c.txt": b"D\n2\n"},
        {"a.txt": b"M\n2\n", "b.txt": b"M\n2\n", "c.txt": b"M\n2\n"},
    )
    result = _merge(repo, draft, main, {"a.txt": "mine", "b.txt": "theirs", "c.txt": b"custom\n"})
    assert result.sha and result.conflicts == []
    assert _blob(repo, f"{result.sha}:a.txt") == b"D\n2\n"
    assert _blob(repo, f"{result.sha}:b.txt") == b"M\n2\n"
    assert _blob(repo, f"{result.sha}:c.txt") == b"custom\n"
    assert _git(repo, "rev-list", "--parents", "-n1", result.sha).split()[1:] == [draft, main]


def test_binary_changed_on_both_sides_is_a_conflict(repo):
    _, draft, main = _fork(repo, {"i.bin": b"\x00a"}, {"i.bin": b"\x00b"}, {"i.bin": b"\x00c"})
    result = _merge(repo, draft, main)
    assert [(c.path, c.kind, c.mine, c.theirs) for c in result.conflicts] == [("i.bin", "binary", None, None)]
    assert _git(repo, "rev-parse", "refs/heads/draft") == draft


def test_delete_modify_is_a_conflict(repo):
    _, draft, main = _fork(repo, {"a.txt": b"1\n", "k.txt": b"k\n"}, {"k.txt": b"k\n"}, {"a.txt": b"2\n", "k.txt": b"k\n"})
    result = _merge(repo, draft, main)
    assert [(c.path, c.kind, c.mine, c.theirs) for c in result.conflicts] == [("a.txt", "delete_modify", None, "2\n")]


def test_merge_main_refuses_stale_heads_and_unknown_resolution_paths(repo):
    base, draft, main = _fork(repo, {"a.txt": b"1\n"}, {"a.txt": b"1\n", "d.txt": b"d\n"}, {"a.txt": b"2\n"})
    with pytest.raises(code_store.BranchMoved):
        _merge(repo, base, main)
    with pytest.raises(code_store.BranchMoved):
        _merge(repo, draft, base)
    with pytest.raises(code_store.CodeStoreError):
        _merge(repo, draft, main, {"a.txt": "mine"})
    with pytest.raises(code_store.UnsafePath):
        _merge(repo, draft, main, {"../x": "mine"})
    assert _git(repo, "rev-parse", "refs/heads/draft") == draft


def test_merge_main_fails_closed_when_conflict_output_cannot_be_parsed(repo, monkeypatch):
    _, draft, main = _fork(repo, {"a.txt": b"1\n2\n3\n"}, {"a.txt": b"1\nD\n3\n"}, {"a.txt": b"1\nM\n3\n"})
    real = code_store.git

    def garbled(path, *args, **kw):
        if args and args[0] == "merge-tree":
            tree = _git(repo, "rev-parse", f"{draft}^{{tree}}")
            return type("R", (), {"returncode": 1, "stdout": f"{tree}\0garbage\0".encode(), "stderr": b""})()
        return real(path, *args, **kw)

    monkeypatch.setattr(code_store, "git", garbled)
    with pytest.raises(code_store.CodeStoreError):
        _merge(repo, draft, main)
    assert _git(repo, "rev-parse", "refs/heads/draft") == draft


def test_env_named_conflict_is_listed_without_text_and_resolved_by_take_only(repo):
    _, draft, main = _fork(
        repo, {".env.example": b"K=1\n"}, {".env.example": b"K=D\n"}, {".env.example": b"K=M\n"}
    )
    listed = _merge(repo, draft, main).conflicts
    assert [(c.path, c.kind, c.base, c.mine, c.theirs) for c in listed] == [(".env.example", "content", None, None, None)]
    with pytest.raises(code_store.UnsafePath):
        _merge(repo, draft, main, {".env.example": b"K=X\n"})
    with pytest.raises(code_store.UnsafePath):
        _merge(repo, draft, main, {"a/../.env.example": "theirs"})
    result = _merge(repo, draft, main, {".env.example": "theirs"})
    assert result.sha and _blob(repo, f"{result.sha}:.env.example") == b"K=M\n"
