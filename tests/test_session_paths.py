"""Tests for cli/lib/session_paths.py — the Claude Code session-folder encoder.

The encoding is the load-bearing fix: every non-alphanumeric char becomes ``-``
with NO run-collapsing. The ground-truth case is a Windows path, where ``C:\\``
must encode to ``C--`` (drive-letter colon + backslash, two dashes) — an older
collapse-runs variant produced ``C-`` and pointed at a non-existent folder.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from cli.lib.session_paths import (
    encode_workspace,
    git_worktree_paths,
    list_session_files,
    projects_root,
    session_dir,
)
from tests._git_worktree import make_repo_with_worktrees


def test_encode_windows_path_no_collapse():
    # Ground truth: this is how Claude Code names the folder on Windows — the
    # drive-letter `:` and the first `\` each become a `-`, so `C:\` yields
    # `C--`. An older collapse-runs variant produced `C-` and pointed at a
    # non-existent folder. (Generic placeholder paths; vendor-agnostic repo.)
    assert encode_workspace(r"C:\Users\analyst\Workspace") == "C--Users-analyst-Workspace"
    assert encode_workspace(r"C:\Work\ExampleOrg\Data") == "C--Work-ExampleOrg-Data"


def test_encode_posix_path():
    assert encode_workspace("/Users/me/Workspace") == "-Users-me-Workspace"
    assert encode_workspace("/home/me/work space") == "-home-me-work-space"


def test_encode_does_not_collapse_consecutive_dashes():
    # Two adjacent non-alnum chars → two dashes, never one.
    assert encode_workspace("a..b") == "a--b"
    assert encode_workspace("a__b") == "a--b"


def test_encode_strips_single_trailing_separator():
    assert encode_workspace("/a/b/") == encode_workspace("/a/b")
    assert encode_workspace("C:\\a\\b\\") == encode_workspace("C:\\a\\b")


def test_encode_accepts_path_object():
    assert encode_workspace(Path("/a/b")) == "-a-b"


def test_projects_root_honors_claude_config_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    assert projects_root() == tmp_path / "cc" / "projects"


def test_projects_root_defaults_to_home(monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert projects_root() == Path.home() / ".claude" / "projects"


def test_list_session_files_reads_encoded_folder(monkeypatch, tmp_path):
    cc = tmp_path / "cc"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cc))
    workspace = tmp_path / "ws"
    folder = session_dir(workspace)
    folder.mkdir(parents=True)
    (folder / "b.jsonl").write_text("{}\n")
    (folder / "a.jsonl").write_text("{}\n")
    (folder / "ignore.txt").write_text("nope")

    files = list_session_files(workspace)
    # Sorted by filename, only *.jsonl.
    assert [p.name for p in files] == ["a.jsonl", "b.jsonl"]


def test_list_session_files_missing_folder_returns_empty(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    assert list_session_files(tmp_path / "ws") == []


def _write_session(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("{}\n")
    return path


def test_list_session_files_includes_git_worktree_folders(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    workspace = tmp_path / "ws"
    sibling = tmp_path / "ws-side"
    nested = workspace / ".claude" / "worktrees" / "nested"
    make_repo_with_worktrees(workspace, sibling, nested)
    own = _write_session(session_dir(workspace), "a.jsonl")
    in_sibling = _write_session(session_dir(sibling), "b.jsonl")
    in_nested = _write_session(session_dir(nested), "c.jsonl")
    older_copy = _write_session(session_dir(sibling), "a.jsonl")
    os.utime(older_copy, (1_000_000, 1_000_000))
    _write_session(session_dir(tmp_path / "unrelated"), "d.jsonl")

    assert list_session_files(workspace) == [own, in_sibling, in_nested]


def test_list_session_files_of_a_subfolder_workspace_skips_worktree_roots(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    repo = tmp_path / "repo"
    side = tmp_path / "repo-side"
    make_repo_with_worktrees(repo, side)
    workspace = repo / "analysis"
    workspace.mkdir()
    own = _write_session(session_dir(workspace), "a.jsonl")
    in_side_workspace = _write_session(session_dir(side / "analysis"), "b.jsonl")
    _write_session(session_dir(repo), "c.jsonl")
    _write_session(session_dir(side), "d.jsonl")

    assert list_session_files(workspace) == [own, in_side_workspace]


def _manifest(folder, workspace_id):
    (folder / ".agnes").mkdir(parents=True, exist_ok=True)
    (folder / ".agnes" / "workspace.json").write_text(
        json.dumps({"schema_version": 1, "workspace_id": workspace_id, "server": "", "clients": []})
    )


def test_list_session_files_skips_a_worktree_that_is_another_workspace(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    workspace = tmp_path / "ws"
    same = tmp_path / "ws-same"
    other = tmp_path / "ws-other"
    make_repo_with_worktrees(workspace, same, other)
    _manifest(workspace, "w-1")
    _manifest(same, "w-1")
    _manifest(other, "w-2")
    own = _write_session(session_dir(workspace), "a.jsonl")
    in_same = _write_session(session_dir(same), "b.jsonl")
    _write_session(session_dir(other), "c.jsonl")

    assert list_session_files(workspace) == [own, in_same]


def test_list_session_files_prefers_the_copy_of_a_session_that_holds_a_conversation(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    workspace = tmp_path / "ws"
    side = tmp_path / "ws-side"
    make_repo_with_worktrees(workspace, side)
    metadata_only = session_dir(workspace) / "a.jsonl"
    metadata_only.parent.mkdir(parents=True, exist_ok=True)
    metadata_only.write_text('{"type":"last-prompt","prompt":"' + "x" * 200 + '"}\n')
    conversation = session_dir(side) / "a.jsonl"
    conversation.parent.mkdir(parents=True, exist_ok=True)
    conversation.write_text('{"type":"user"}\n')

    assert list_session_files(workspace) == [conversation]


def test_list_session_files_ignores_worktrees_when_git_is_unusable(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    workspace = tmp_path / "ws"
    sibling = tmp_path / "ws-side"
    make_repo_with_worktrees(workspace, sibling)
    own = _write_session(session_dir(workspace), "a.jsonl")
    _write_session(session_dir(sibling), "b.jsonl")

    for failure in (subprocess.TimeoutExpired("git", 5), FileNotFoundError("git")):

        def _fail(*args, _failure=failure, **kwargs):
            raise _failure

        monkeypatch.setattr("cli.lib.session_paths.subprocess.run", _fail)
        assert list_session_files(workspace) == [own]


def test_git_worktree_paths_parses_porcelain_output(monkeypatch, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    porcelain = (
        f"worktree {workspace}\nHEAD 1111\nbranch refs/heads/main\n\n"
        f"worktree {tmp_path / 'side'}\nHEAD 2222\ndetached\n\n"
        f"worktree {tmp_path / 'repo.git'}\nbare\n\n"
        'worktree "/odd/\\nname"\nHEAD 3333\ndetached\n'
    )
    monkeypatch.setattr(
        "cli.lib.session_paths.subprocess.run",
        lambda *a, **kw: subprocess.CompletedProcess(a, 0, stdout=porcelain.encode(), stderr=b""),
    )
    assert git_worktree_paths(workspace) == [tmp_path / "side"]
