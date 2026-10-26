from pathlib import Path

import pytest


def _mgr(tmp_path):
    from app.chat.workdir import WorkdirManager

    class _StubRepo:
        def get_workdir_row(self, *a, **k):
            return None

        def upsert_workdir(self, *a, **k):
            return None

        def get_workdir(self, *a, **k):
            return None

        def get_session(self, *a, **k):
            return None

    bundled = tmp_path / "bundled"
    (bundled / ".claude" / "skills").mkdir(parents=True, exist_ok=True)
    return WorkdirManager(
        data_dir=tmp_path / "data",
        repo=_StubRepo(),
        bundled_template_dir=bundled,
        server_url="https://example.com",
        agnes_version="0.0.0-test",
        get_marketplace_sha=lambda: "sha",
        get_template_status=lambda: None,
        render_workspace_prompt=lambda email: "# CLAUDE\n",
    )


def test_ephemeral_dir_has_no_claude_local_and_only_intersection_plugins(tmp_path):
    mgr = _mgr(tmp_path)
    # seed one allowed + one disallowed plugin in the bundled template
    skills = tmp_path / "bundled" / ".claude" / "skills"
    (skills / "fixture" / "pluginX").mkdir(parents=True, exist_ok=True)
    (skills / "fixture" / "pluginX" / "SKILL.md").write_text("x", encoding="utf-8")
    (skills / "fixture" / "pluginY").mkdir(parents=True, exist_ok=True)
    (skills / "fixture" / "pluginY" / "skills" / "nested").mkdir(parents=True)
    (skills / "fixture" / "pluginY" / "skills" / "nested" / "SKILL.md").write_text("y", encoding="utf-8")
    sdir = Path(
        mgr.prepare_ephemeral_session_dir(
            chat_id="chat_co1",
            participant_emails=["a@example.com", "b@example.com"],
            intersection={"marketplace_plugin": frozenset({"fixture/pluginX"})},
        )
    )
    assert not (sdir / "CLAUDE.local.md").exists()
    for p in sdir.rglob("*"):
        if p.is_symlink():
            assert "users" not in str(p.resolve())
    assert (sdir / "CLAUDE.md").exists()
    assert (sdir / "memory").is_dir() and not any((sdir / "memory").iterdir())
    assert (sdir / "work").is_dir()
    present = {p.name for p in (sdir / ".claude" / "skills").iterdir()}
    assert present == {"fixture"}

    original_inode = sdir.stat().st_ino
    (sdir / "work" / "result.csv").write_text("retained")
    (sdir / "memory" / "note.md").write_text("shared note")
    (sdir / ".claude" / "rules").mkdir()
    (sdir / ".claude" / "rules" / "custom.md").write_text("session rule")
    local = sdir / ".claude" / "skills" / "fixture" / "local"
    local.mkdir()
    (local / "SKILL.md").write_text("session skill")
    external = tmp_path / "external"
    external.mkdir()
    (external / "sentinel").write_text("outside")
    bad_source = skills / "fixture" / "pluginY" / "escape"
    bad_source.symlink_to(external, target_is_directory=True)
    with pytest.raises(OSError):
        mgr.prepare_ephemeral_session_dir(
            "chat_co1",
            ["a@example.com", "b@example.com"],
            {"marketplace_plugin": frozenset({"fixture/pluginY"})},
            reuse=True,
        )
    assert (sdir / ".claude" / "skills" / "fixture" / "pluginX" / "SKILL.md").read_text() == "x"
    assert not (sdir / ".claude" / "skills" / "fixture" / "pluginY").exists()
    assert not list(sdir.glob(".context-*"))
    bad_source.unlink()
    assert (
        mgr.prepare_ephemeral_session_dir(
            "chat_co1",
            ["a@example.com", "b@example.com"],
            {"marketplace_plugin": frozenset({"fixture/pluginY"})},
            reuse=True,
        )
        == sdir
    )
    assert sdir.stat().st_ino == original_inode
    assert (sdir / "work" / "result.csv").read_text() == "retained"
    assert (sdir / "memory" / "note.md").read_text() == "shared note"
    assert (sdir / ".claude" / "rules" / "custom.md").read_text() == "session rule"
    assert (local / "SKILL.md").read_text() == "session skill"
    assert (sdir / ".claude" / "skills" / "fixture" / "pluginY" / "skills" / "nested" / "SKILL.md").read_text() == "y"
    assert not (sdir / ".claude" / "skills" / "fixture" / "pluginX").exists()
    target = sdir / ".claude" / "skills"
    target.rename(sdir / ".claude" / "saved-skills")
    target.symlink_to(external, target_is_directory=True)
    with pytest.raises(OSError):
        mgr.prepare_ephemeral_session_dir("chat_co1", ["a@example.com", "b@example.com"], {}, reuse=True)
    assert (external / "sentinel").read_text() == "outside"
    assert sorted(p.name for p in external.iterdir()) == ["sentinel"]


def test_prepare_session_dir_includes_claude_local_md_by_default(tmp_path):
    """A regular per-user session symlinks the personal CLAUDE.local.md by
    default (include_personal_override=True). Co-drive sessions exclude it by
    using prepare_ephemeral_session_dir (asserted in the ephemeral test above),
    NOT by gating prepare_session_dir — gating it broke regular sessions."""
    mgr = _mgr(tmp_path)
    # Create the workspace dir structure needed
    ws = mgr.user_workspace("a@example.com")
    (ws / ".claude").mkdir(parents=True, exist_ok=True)
    (ws / "CLAUDE.md").write_text("# hi", encoding="utf-8")
    # CLAUDE.local.md must be linked into a regular session (it's a documented
    # user override that `agnes push` syncs and CLAUDE.md references).
    (ws / "CLAUDE.local.md").write_text("personal override", encoding="utf-8")
    sdir = Path(mgr.prepare_session_dir("a@example.com", "chat_personal"))
    assert (sdir / "CLAUDE.local.md").exists()
