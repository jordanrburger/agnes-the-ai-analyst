from __future__ import annotations

import json
import os

import pytest

from cli.commands.update import _step_grok_bot_skills
from cli.lib.grok_bot_skills import MANIFEST, sync_skills
from cli.lib.server_features import GROK_BOT_SKILLS, store_server_features


def _marketplace(root, plugins: dict[str, dict[str, str]]):
    for plugin, skills in plugins.items():
        for skill, body in skills.items():
            folder = root / "plugins" / plugin / "skills" / skill
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text(body, encoding="utf-8")
    return root


def test_skills_are_copied_refreshed_and_removed_with_the_marketplace(tmp_path):
    market, library = tmp_path / "market", tmp_path / "workflows"
    _marketplace(market, {"data": {"query": "v1", "export": "v1"}})
    helper = market / "plugins" / "data" / "skills" / "query" / "run.sh"
    helper.write_text("echo hi", encoding="utf-8")
    helper.chmod(0o755)
    first = sync_skills(market, library)
    assert sorted(first.written) == ["export", "query"]
    assert (library / "query" / "SKILL.md").read_text(encoding="utf-8") == "v1"
    assert not (library / "query").is_symlink()
    assert os.access(library / "query" / "run.sh", os.X_OK)

    assert sync_skills(market, library).written == []

    (market / "plugins" / "data" / "skills" / "query" / "SKILL.md").write_text("v2", encoding="utf-8")
    (market / "plugins" / "data" / "skills" / "export" / "SKILL.md").unlink()
    (market / "plugins" / "data" / "skills" / "export").rmdir()
    third = sync_skills(market, library)
    assert third.written == ["query"] and third.removed == ["export"]
    assert (library / "query" / "SKILL.md").read_text(encoding="utf-8") == "v2"
    assert not (library / "export").exists()
    assert json.loads((library / MANIFEST).read_text(encoding="utf-8")).keys() == {"query"}


def test_a_skill_folder_agnes_did_not_write_is_left_alone(tmp_path):
    market, library = tmp_path / "market", tmp_path / "workflows"
    _marketplace(market, {"data": {"query": "from agnes"}})
    (library / "query").mkdir(parents=True)
    (library / "query" / "SKILL.md").write_text("mine", encoding="utf-8")
    result = sync_skills(market, library)
    assert result.skipped == ["query"] and result.written == []
    assert (library / "query" / "SKILL.md").read_text(encoding="utf-8") == "mine"


def test_two_plugins_with_one_skill_name_both_arrive(tmp_path):
    market, library = tmp_path / "market", tmp_path / "workflows"
    _marketplace(
        market,
        {
            "alpha": {"report": "a", "report-beta": "taken"},
            "beta": {"report": "b"},
            "gamma": {"shared": "same"},
            "delta": {"shared": "same"},
        },
    )
    result = sync_skills(market, library)
    assert (library / "shared" / "SKILL.md").read_text(encoding="utf-8") == "same"
    assert not (library / "shared-gamma").exists() and not (library / "shared-delta").exists()
    assert (library / "report-alpha" / "SKILL.md").read_text(encoding="utf-8") == "a"
    assert (library / "report-beta" / "SKILL.md").read_text(encoding="utf-8") == "taken"
    assert (library / "report-beta-2" / "SKILL.md").read_text(encoding="utf-8") == "b"
    assert result.skipped == []


def test_nothing_outside_the_clone_or_the_bot_folder_is_read_or_deleted(tmp_path):
    market, library = tmp_path / "market", tmp_path / "workflows"
    _marketplace(market, {"data": {"query": "ok"}})
    secret = tmp_path / "secret.txt"
    secret.write_text("private", encoding="utf-8")
    (market / "plugins" / "data" / "skills" / "query" / "leak.txt").symlink_to(secret)
    outside = tmp_path / "outside"
    (outside / "elsewhere").mkdir(parents=True)
    (outside / "elsewhere" / "SKILL.md").write_text("outside", encoding="utf-8")
    (market / "plugins" / "data" / "skills" / "elsewhere").symlink_to(outside / "elsewhere")
    victim = tmp_path / "victim"
    victim.mkdir()
    library.mkdir()
    (library / MANIFEST).write_text(json.dumps({"../victim": "x"}), encoding="utf-8")
    sync_skills(market, library)
    assert victim.is_dir()
    assert not (library / "elsewhere").exists()
    assert (library / "query" / "SKILL.md").exists()
    assert not (library / "query" / "leak.txt").exists()


def test_a_folder_left_half_written_is_repaired_and_a_layout_change_is_noticed(tmp_path):
    market, library = tmp_path / "market", tmp_path / "workflows"
    _marketplace(market, {"data": {"query": "v1"}})
    (library / "query").mkdir(parents=True)
    (library / MANIFEST).write_text(json.dumps({"query": ""}), encoding="utf-8")
    sync_skills(market, library)
    assert (library / "query" / "SKILL.md").read_text(encoding="utf-8") == "v1"

    skill = market / "plugins" / "data" / "skills" / "query"
    (skill / "a").write_text("x", encoding="utf-8")
    (skill / "b").write_text("y", encoding="utf-8")
    sync_skills(market, library)
    (skill / "a").write_text("xby", encoding="utf-8")
    (skill / "b").unlink()
    assert sync_skills(market, library).written == ["query"]
    assert not (library / "query" / "b").exists()

    (library / "query" / "SKILL.md").unlink()
    (library / "query" / "stray").write_text("left behind", encoding="utf-8")
    assert sync_skills(market, library).written == ["query"]
    assert (library / "query" / "SKILL.md").is_file() and not (library / "query" / "stray").exists()


def test_a_corrupt_manifest_stops_the_run_and_changes_nothing(tmp_path):
    market, library = tmp_path / "market", tmp_path / "workflows"
    _marketplace(market, {"data": {"query": "v1"}})
    sync_skills(market, library)
    (library / MANIFEST).write_text("{broken", encoding="utf-8")
    (market / "plugins" / "data" / "skills" / "query" / "SKILL.md").write_text("v2", encoding="utf-8")
    with pytest.raises(ValueError):
        sync_skills(market, library)
    assert (library / "query" / "SKILL.md").read_text(encoding="utf-8") == "v1"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can delete a read-only folder")
def test_a_skill_that_cannot_be_removed_stays_in_the_manifest(tmp_path):
    market, library = tmp_path / "market", tmp_path / "workflows"
    _marketplace(market, {"data": {"query": "v1", "export": "v1"}})
    sync_skills(market, library)
    (market / "plugins" / "data" / "skills" / "export" / "SKILL.md").unlink()
    (market / "plugins" / "data" / "skills" / "export").rmdir()
    (library / "export").chmod(0o500)
    try:
        result = sync_skills(market, library)
    finally:
        (library / "export").chmod(0o700)
    assert result.failed == ["export"] and result.removed == []
    assert "export" in json.loads((library / MANIFEST).read_text(encoding="utf-8"))
    assert sync_skills(market, library).removed == ["export"]


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example")
    (tmp_path / ".agnes" / "marketplace" / ".git").mkdir(parents=True)
    _marketplace(tmp_path / ".agnes" / "marketplace", {"data": {"query": "v1"}})
    return tmp_path


def _opt_in(box):
    (box / ".agnes" / "grok-bot-skills").touch()


def test_the_update_step_needs_the_bot_folder_the_opt_in_and_the_server_switch(box):
    report: list[dict] = []
    _opt_in(box)
    store_server_features({GROK_BOT_SKILLS})
    _step_grok_bot_skills(report=report)
    assert report == []

    (box / "agent-data").mkdir()
    (box / ".agnes" / "grok-bot-skills").unlink()
    _step_grok_bot_skills(report=report)
    assert report == [] and not (box / "agent-data" / "workflows").exists()

    _opt_in(box)
    store_server_features(set())
    _step_grok_bot_skills(report=report)
    assert report == [] and not (box / "agent-data" / "workflows").exists()

    store_server_features({GROK_BOT_SKILLS})
    _step_grok_bot_skills(report=[{"stage": "marketplace", "status": "error", "detail": "refresh failed"}])
    assert not (box / "agent-data" / "workflows").exists()

    _step_grok_bot_skills(report=report)
    assert report[0]["stage"] == "grok-bot-skills" and report[0]["status"] == "updated"
    assert (box / "agent-data" / "workflows" / "query" / "SKILL.md").read_text(encoding="utf-8") == "v1"


def test_a_named_profile_says_why_nothing_was_written(box, monkeypatch):
    _opt_in(box)
    (box / "agent-data").mkdir()
    monkeypatch.setenv("AGNES_PROFILE", "other")
    store_server_features({GROK_BOT_SKILLS})
    report: list[dict] = []
    _step_grok_bot_skills(report=report)
    assert report == [
        {"stage": "grok-bot-skills", "status": "skipped", "detail": "profile other is not the default profile"}
    ]
    assert not (box / "agent-data" / "workflows").exists()


def test_a_person_with_no_plugin_turned_on_is_told_where_to_turn_one_on(box):
    import shutil

    shutil.rmtree(box / ".agnes" / "marketplace" / "plugins")
    _opt_in(box)
    (box / "agent-data").mkdir()
    store_server_features({GROK_BOT_SKILLS})
    report: list[dict] = []
    _step_grok_bot_skills(report=report)
    assert report == [
        {
            "stage": "grok-bot-skills",
            "status": "ok",
            "detail": "no skills: turn a plugin on for your agents in the Library",
        }
    ]
