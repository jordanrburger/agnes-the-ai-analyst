from __future__ import annotations

import os
import shutil
import stat

import pytest

from cli.lib.personal_rules import PersonalRulesRefused, run_git, write_personal_rules

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

from src.memory_rules import render_personal_notes

NOTES = render_personal_notes([{"id": "n1", "content": "Answer in Czech.", "observed_at": "2026-10-01"}])


def _repository(tmp_path):
    run_git(["init", "-q"], tmp_path)
    return tmp_path


def _staged(workspace) -> set[str]:
    run_git(["add", "-A"], workspace)
    return set(run_git(["ls-files"], workspace).stdout.split())


def test_outside_a_repository_the_notes_are_written_privately(tmp_path):
    assert write_personal_rules(tmp_path, NOTES) is True
    target = tmp_path / ".claude/rules/agnes_memory.md"
    assert target.read_text(encoding="utf-8") == NOTES
    assert target.stat().st_mode & 0o077 == 0
    assert "agnes_memory.md" in (tmp_path / ".claude/rules/.gitignore").read_text(encoding="utf-8").split()


def test_unchanged_notes_are_not_rewritten_and_a_wrong_mode_is_fixed(tmp_path):
    write_personal_rules(tmp_path, NOTES)
    target = tmp_path / ".claude/rules/agnes_memory.md"
    os.chmod(target, 0o644)
    os.utime(target, ns=(1_000_000_000, 1_000_000_000))
    inode = target.stat().st_ino

    assert write_personal_rules(tmp_path, NOTES) is True
    assert (target.stat().st_ino, target.stat().st_mtime_ns) == (inode, 1_000_000_000)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600

    write_personal_rules(tmp_path, NOTES + "More.\n")
    assert target.read_text(encoding="utf-8") == NOTES + "More.\n"
    assert target.stat().st_mtime_ns != 1_000_000_000


def test_in_a_repository_the_notes_are_never_staged(tmp_path):
    workspace = _repository(tmp_path)
    (workspace / "README.md").write_text("x", encoding="utf-8")

    assert write_personal_rules(workspace, NOTES) is True

    staged = _staged(workspace)
    assert ".claude/rules/agnes_memory.md" not in staged
    assert ".claude/rules/.gitignore" in staged


def test_a_rule_that_re_includes_the_file_is_refused_and_an_earlier_copy_removed(tmp_path):
    write_personal_rules(tmp_path, NOTES)
    workspace = _repository(tmp_path)
    rules = workspace / ".claude/rules"
    (rules / ".gitignore").write_text("agnes_memory.md\n!agnes_memory.md\n", encoding="utf-8")

    with pytest.raises(PersonalRulesRefused, match="re-includes"):
        write_personal_rules(workspace, NOTES)
    assert not (rules / "agnes_memory.md").exists()


def test_a_tracked_file_is_refused_and_never_overwritten(tmp_path):
    workspace = _repository(tmp_path)
    rules = workspace / ".claude/rules"
    rules.mkdir(parents=True)
    (rules / "agnes_memory.md").write_text("committed by hand\n", encoding="utf-8")
    run_git(["add", ".claude/rules/agnes_memory.md"], workspace)

    with pytest.raises(PersonalRulesRefused, match="tracked"):
        write_personal_rules(workspace, NOTES)
    assert (rules / "agnes_memory.md").read_text(encoding="utf-8") == "committed by hand\n"
    write_personal_rules(workspace, None)
    assert (rules / "agnes_memory.md").exists()


def test_a_notes_file_the_person_wrote_by_hand_is_never_touched(tmp_path):
    rules = tmp_path / ".claude/rules"
    rules.mkdir(parents=True)
    (rules / "agnes_memory.md").write_text("my own notes\n", encoding="utf-8")

    with pytest.raises(PersonalRulesRefused, match="not written by agnes pull"):
        write_personal_rules(tmp_path, NOTES)
    write_personal_rules(tmp_path, None)
    assert (rules / "agnes_memory.md").read_text(encoding="utf-8") == "my own notes\n"


def test_a_symlinked_notes_file_is_refused(tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("keep", encoding="utf-8")
    rules = tmp_path / "ws/.claude/rules"
    rules.mkdir(parents=True)
    (rules / "agnes_memory.md").symlink_to(outside)

    with pytest.raises(PersonalRulesRefused, match="symlink"):
        write_personal_rules(tmp_path / "ws", NOTES)
    assert outside.read_text(encoding="utf-8") == "keep"


def test_the_home_directory_is_never_a_notes_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(PersonalRulesRefused, match="home directory"):
        write_personal_rules(tmp_path, NOTES)
    assert not (tmp_path / ".claude").exists()


def test_no_notes_removes_an_untracked_copy(tmp_path):
    workspace = _repository(tmp_path)
    assert write_personal_rules(workspace, None) is False
    assert not (workspace / ".claude").exists()
    write_personal_rules(workspace, NOTES)
    assert write_personal_rules(workspace, None) is False
    assert not (workspace / ".claude/rules/agnes_memory.md").exists()
