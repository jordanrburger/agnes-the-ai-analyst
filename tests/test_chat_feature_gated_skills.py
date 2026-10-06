"""A skill for a feature this instance does not have is worse than no skill.

Observed on a live instance with data apps switched off: asked for a chart,
the agent loaded ``agnes-data-apps-extras``, called ``data_apps_list``, and got
back ``404 data_apps_disabled``. Two costs, and the second is the one that
matters — a wasted round trip, and a skill that had already pointed the agent
at *building a hosted dashboard* for what was a one-off plot. The workspace
tree shipped every skill it had and consulted nothing about the instance it was
being built for.

Pruning happens after the template copy rather than by filtering the copy,
because the workspace is converged repeatedly: an operator who turns the
feature off later has to see the skill leave, and one who turns it back on has
to see it return.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.chat.workdir import _FEATURE_GATED_SKILLS, _prune_disabled_feature_skills


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    skills = tmp_path / ".claude" / "skills"
    (skills / "agnes-data-apps-extras").mkdir(parents=True)
    (skills / "agnes-data-apps-extras" / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    # An ungated skill, to prove the prune is surgical rather than a wipe.
    (skills / "some-other-skill").mkdir(parents=True)
    (skills / "some-other-skill" / "SKILL.md").write_text("---\nname: y\n---\n", encoding="utf-8")
    return tmp_path


def test_the_data_apps_skill_goes_when_the_feature_is_off(workspace, monkeypatch):
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "false")
    _prune_disabled_feature_skills(workspace)
    skills = workspace / ".claude" / "skills"
    assert not (skills / "agnes-data-apps-extras").exists()
    assert (skills / "some-other-skill").exists(), "only the gated skill may be pruned"


def test_the_skill_stays_when_the_feature_is_on(workspace, monkeypatch):
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "true")
    _prune_disabled_feature_skills(workspace)
    assert (workspace / ".claude" / "skills" / "agnes-data-apps-extras").exists()


def test_pruning_is_idempotent_and_reversible(workspace, monkeypatch):
    """Convergence runs repeatedly. Off twice must not error; back on must
    restore — the bundled tree is the source, this only ever subtracts."""
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "false")
    _prune_disabled_feature_skills(workspace)
    _prune_disabled_feature_skills(workspace)  # no raise on an already-pruned tree
    skills = workspace / ".claude" / "skills"
    assert not (skills / "agnes-data-apps-extras").exists()
    # The next template copy puts it back; flipping the flag must then keep it.
    (skills / "agnes-data-apps-extras").mkdir()
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "true")
    _prune_disabled_feature_skills(workspace)
    assert (skills / "agnes-data-apps-extras").exists()


def test_a_workspace_without_skills_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "false")
    _prune_disabled_feature_skills(tmp_path)  # must not raise


def test_every_gated_skill_is_actually_bundled():
    """A typo in the registry key would silently gate nothing at all — the
    prune would look like it ran and the skill would ship anyway."""
    bundled_roots = [Path("app/initial_workspace_default/.claude/skills")]
    bundled_roots.extend(sorted(Path("src/_builtin_marketplace/plugins").glob("*/skills")))
    for skill_name in _FEATURE_GATED_SKILLS:
        assert any((root / skill_name).is_dir() for root in bundled_roots), (
            f"{skill_name} is registered as feature-gated but is not a bundled skill — the gate would be a no-op"
        )


def test_the_artifact_skills_are_gated_on_the_artifacts_switch(monkeypatch):
    from app.chat.workdir import skill_disabled_on_this_instance

    artifact_skills = ("artifact-collaboration", "artifact-live-data", "artifact-publisher")
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    assert all(skill_disabled_on_this_instance(name) for name in artifact_skills)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    assert not any(skill_disabled_on_this_instance(name) for name in artifact_skills)


def test_the_agent_wallet_skill_is_gated_on_the_wallet_switch(monkeypatch):
    from app.chat.workdir import skill_disabled_on_this_instance

    monkeypatch.setattr("app.instance_config.get_value", lambda *a, **k: False)
    assert skill_disabled_on_this_instance("agent-wallet")
    monkeypatch.setattr("app.instance_config.get_value", lambda *a, **k: True)
    assert not skill_disabled_on_this_instance("agent-wallet")


def test_the_scaffold_path_is_absolute_and_says_where_it_is_not():
    """Watched live: "sibling of this skill's session workspace" was read as a
    path relative to the skill directory. The agent ran `ls` against
    `.claude/skills/agnes-data-apps-extras/scaffolds/` three times, then `find`
    (refused by the egress/enumeration hook) and `Read` (EISDIR), and never
    tried `/work/scaffolds/` — where the scaffolds actually are, symlinked in
    by WORKSPACE_LINK_ENTRIES. The run stalled there.

    A relative path in a skill is read relative to whatever the reader thinks
    "here" is. This one is absolute, and says out loud where it is NOT.
    """
    skill = Path("app/initial_workspace_default/.claude/skills/agnes-data-apps-extras/SKILL.md")
    body = skill.read_text(encoding="utf-8")
    assert "/work/scaffolds/nodejs-dashboard/" in body, "the scaffold path must be absolute"
    assert "not** inside this skill" in body, "say where it is not — that is the misread that happened"
    # And the thing it points at has to exist, or the absolute path is just a
    # more confident way to be wrong.
    assert Path("app/initial_workspace_default/scaffolds/nodejs-dashboard").is_dir()


def test_scaffolds_are_linked_into_the_session_workspace():
    """The absolute path above is only correct because `scaffolds` is one of
    the workspace entries symlinked into each session dir."""
    from app.chat.workdir import WORKSPACE_LINK_ENTRIES

    assert "scaffolds" in WORKSPACE_LINK_ENTRIES
