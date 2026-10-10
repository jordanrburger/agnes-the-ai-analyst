from __future__ import annotations

import importlib.util
import os
import pathlib
import sys
import tomllib

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("sync_codex_kit", REPO_ROOT / "scripts" / "dev" / "sync_codex_kit.py")
assert _spec and _spec.loader
sync = importlib.util.module_from_spec(_spec)
sys.modules["sync_codex_kit"] = sync
_spec.loader.exec_module(sync)


def _write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def kit(tmp_path: pathlib.Path) -> pathlib.Path:
    claude = tmp_path / ".claude"
    _write(claude / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\ndescription: Alpha skill.\n---\nbody\n")
    _write(claude / "skills" / "alpha" / "references" / "deep.md", "deep\n")
    _write(
        claude / "skills" / "hidden" / "SKILL.md",
        "---\nname: hidden\ndescription: Hidden skill.\ndisable-model-invocation: true\n---\nbody\n",
    )
    _write(
        claude / "commands" / "review.md",
        '---\ndescription: "Review: scope-gated, ≤15 findings."\nallowed-tools: Task, Bash\n---\n\n# /review\n',
    )
    _write(claude / "rules" / "front.md", '---\npaths: ["web/src/**"]\n---\n\n# Front\n')
    _write(
        claude / "agents" / "rev.md",
        "---\nname: rev\ndescription: 'Says \"hi\" — a reviewer.'\ntools: Read, Bash\nmodel: sonnet\n---\n\nYou review.\n",
    )
    return tmp_path


def _apply(repo: pathlib.Path) -> None:
    assert sync.main(["--repo", str(repo)]) == 0


def test_apply_writes_every_output_and_check_is_clean(kit):
    _apply(kit)
    assert sorted(sync.build_outputs(kit)) == [
        ".agents/skills/alpha",
        ".agents/skills/front/SKILL.md",
        ".agents/skills/hidden",
        ".agents/skills/review/SKILL.md",
        ".agents/skills/review/agents/openai.yaml",
        ".claude/skills/hidden/agents/openai.yaml",
        ".codex/agents/rev.toml",
    ]
    assert sync.main(["--check", "--repo", str(kit)]) == 0


def test_skill_symlinks_resolve_to_the_claude_skill(kit):
    _apply(kit)
    link = kit / ".agents" / "skills" / "alpha"
    assert os.readlink(link) == "../../.claude/skills/alpha"
    assert (link / "references" / "deep.md").read_text() == "deep\n"


def test_hidden_skill_and_commands_are_explicit_only(kit):
    _apply(kit)
    for rel in (".claude/skills/hidden/agents/openai.yaml", ".agents/skills/review/agents/openai.yaml"):
        assert (kit / rel).read_text() == sync.OPENAI_YAML
        assert rel in sync.recorded(kit)
    assert not (kit / ".claude" / "skills" / "alpha" / "agents").exists()


def test_generated_files_carry_no_comments_and_are_recorded(kit):
    _apply(kit)
    files = [rel for rel, want in sync.build_outputs(kit).items() if want.kind == "file"]
    assert set(sync.recorded(kit)) == set(files)
    for rel in files:
        assert not [line for line in (kit / rel).read_text().splitlines() if line.lstrip().startswith("#")], rel


def test_a_generated_file_changed_by_hand_is_not_overwritten(kit, capsys):
    _apply(kit)
    _write(kit / ".codex" / "agents" / "rev.toml", "edited\n")
    assert sync.main(["--repo", str(kit)]) == 2
    assert "changed by hand" in capsys.readouterr().err
    assert (kit / ".codex" / "agents" / "rev.toml").read_text() == "edited\n"


def test_an_edited_output_of_a_removed_source_is_refused_and_stays_recorded(kit, capsys):
    _apply(kit)
    _write(kit / ".codex" / "agents" / "rev.toml", "edited\n")
    (kit / ".claude" / "agents" / "rev.md").unlink()
    assert sync.main(["--check", "--repo", str(kit)]) == 1
    assert sync.main(["--repo", str(kit)]) == 2
    assert "source in .claude/ is gone; remove it by hand" in capsys.readouterr().err
    assert (kit / ".codex" / "agents" / "rev.toml").read_text() == "edited\n"
    assert ".codex/agents/rev.toml" in sync.recorded(kit)


def test_a_lost_manifest_is_rebuilt_from_unchanged_outputs(kit):
    _apply(kit)
    (kit / sync.MANIFEST).unlink()
    _apply(kit)
    assert set(sync.recorded(kit)) == {rel for rel, want in sync.build_outputs(kit).items() if want.kind == "file"}
    assert sync.main(["--check", "--repo", str(kit)]) == 0


def test_a_file_generated_before_the_manifest_is_adopted(kit):
    _write(
        kit / ".codex" / "agents" / "rev.toml", f'# {sync.LEGACY_MARKER} from .claude/agents/rev.md.\nname = "rev"\n'
    )
    _apply(kit)
    assert not (kit / ".codex" / "agents" / "rev.toml").read_text().startswith("#")
    assert sync.main(["--check", "--repo", str(kit)]) == 0


def test_command_skill_points_to_the_command(kit):
    _apply(kit)
    text = (kit / ".agents" / "skills" / "review" / "SKILL.md").read_text()
    assert text.startswith("---\n")
    fm = sync.frontmatter(kit / ".agents" / "skills" / "review" / "SKILL.md")
    assert fm == {"name": "review", "description": "Review: scope-gated, ≤15 findings."}
    assert "`.claude/commands/review.md`" in text
    assert "$ARGUMENTS" in text
    assert "spawn" in text


def test_rule_skill_describes_its_paths(kit):
    _apply(kit)
    fm = sync.frontmatter(kit / ".agents" / "skills" / "front" / "SKILL.md")
    assert fm["name"] == "front"
    assert "web/src/**" in fm["description"]


def test_agent_toml_round_trips(kit):
    _apply(kit)
    data = tomllib.loads((kit / ".codex" / "agents" / "rev.toml").read_text())
    assert data["name"] == "rev"
    assert data["description"] == 'Says "hi" — a reviewer.'
    assert ".claude/agents/rev.md" in data["developer_instructions"]
    assert "model" not in data
    assert "sandbox_mode" not in data


def test_check_reports_a_changed_source(kit, capsys):
    _apply(kit)
    agent = kit / ".claude" / "agents" / "rev.md"
    agent.write_text(agent.read_text().replace("a reviewer", "a stricter reviewer"))
    assert sync.main(["--check", "--repo", str(kit)]) == 1
    err = capsys.readouterr().err
    assert ".codex/agents/rev.toml" in err
    assert "scripts/dev/sync_codex_kit.py" in err


def test_removed_sources_prune_their_outputs(kit):
    _apply(kit)
    (kit / ".claude" / "commands" / "review.md").unlink()
    (kit / ".claude" / "agents" / "rev.md").unlink()
    hidden = kit / ".claude" / "skills" / "hidden" / "SKILL.md"
    hidden.write_text(hidden.read_text().replace("disable-model-invocation: true\n", ""))
    assert sync.main(["--check", "--repo", str(kit)]) == 1
    _apply(kit)
    assert not (kit / ".agents" / "skills" / "review").exists()
    assert not (kit / ".codex" / "agents" / "rev.toml").exists()
    assert not (kit / ".claude" / "skills" / "hidden" / "agents").exists()
    assert sync.main(["--check", "--repo", str(kit)]) == 0


def test_foreign_entries_are_left_alone(kit):
    _write(kit / ".agents" / "skills" / "custom" / "SKILL.md", "---\nname: custom\ndescription: Mine.\n---\n")
    _write(kit / ".codex" / "agents" / "mine.toml", 'name = "mine"\n')
    os.symlink("/nonexistent/mine", kit / ".agents" / "skills" / "mine")
    _apply(kit)
    assert (kit / ".agents" / "skills" / "custom" / "SKILL.md").exists()
    assert (kit / ".codex" / "agents" / "mine.toml").exists()
    assert os.path.islink(kit / ".agents" / "skills" / "mine")
    assert sync.main(["--check", "--repo", str(kit)]) == 0


@pytest.mark.parametrize(
    "rel",
    [
        ".codex/agents/rev.toml",
        ".agents/skills/review/SKILL.md",
        ".agents/skills/review/agents/openai.yaml",
        ".agents/skills/front/SKILL.md",
        ".claude/skills/hidden/agents/openai.yaml",
        ".codex/generated-files.txt",
    ],
)
def test_hand_written_file_with_a_generated_name_is_never_overwritten(kit, capsys, rel):
    _write(kit / rel, "hand-written, keep me\n")
    assert sync.main(["--repo", str(kit)]) == 2
    assert "did not generate" in capsys.readouterr().err
    assert (kit / rel).read_text() == "hand-written, keep me\n"
    assert not (kit / ".agents" / "skills" / "alpha").is_symlink()
    assert sync.main(["--check", "--repo", str(kit)]) == 1
    assert "did not generate" in capsys.readouterr().err


def test_non_utf8_file_with_a_generated_name_is_refused_not_crashed(kit):
    target = kit / ".codex" / "agents" / "rev.toml"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"\xff\xfe custom")
    assert sync.main(["--repo", str(kit)]) == 2
    assert target.read_bytes() == b"\xff\xfe custom"


def test_foreign_symlink_with_a_skill_name_is_refused(kit, capsys):
    link = kit / ".agents" / "skills" / "alpha"
    link.parent.mkdir(parents=True)
    os.symlink("/nonexistent/elsewhere", link)
    assert sync.main(["--repo", str(kit)]) == 2
    assert "did not create" in capsys.readouterr().err
    assert os.readlink(link) == "/nonexistent/elsewhere"


def test_apply_is_idempotent(kit):
    _apply(kit)
    outputs = sync.build_outputs(kit)
    assert sync.apply(kit, outputs) == []


def test_real_directory_in_the_way_is_refused(kit):
    _write(kit / ".agents" / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\ndescription: x\n---\n")
    with pytest.raises(ValueError, match="real directory"):
        sync.apply(kit, sync.build_outputs(kit))


@pytest.mark.parametrize(
    ("rel", "text", "message"),
    [
        ("commands/alpha.md", "---\ndescription: clash\n---\n", "collides"),
        ("agents/other.md", "---\nname: wrong\ndescription: x\n---\n", "must equal"),
        ("rules/global.md", "---\ndescription: no paths\n---\n", "paths"),
        ("commands/bare.md", "no frontmatter\n", "frontmatter"),
    ],
)
def test_invalid_kit_is_refused(kit, capsys, rel, text, message):
    _write(kit / ".claude" / rel, text)
    assert sync.main(["--check", "--repo", str(kit)]) == 2
    assert message in capsys.readouterr().err
