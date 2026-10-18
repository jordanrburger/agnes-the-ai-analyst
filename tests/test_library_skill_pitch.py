from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from src import skill_pitch

ANALYST_ID = "analyst1"


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return seeded_app


def _skill_md(extra: str = "") -> str:
    return f"---\nname: notes\ndescription: Use when summarising\n{extra}---\n\nBody\n"


def _entity(user_id: str, entity_id: str, type_: str) -> None:
    from src.repositories import store_entities_repo

    store_entities_repo().create(
        id=entity_id,
        owner_user_id=user_id,
        owner_username="analyst",
        type=type_,
        name=entity_id,
        description="technical description",
        category=None,
        version="v1",
        visibility_status="approved",
    )


def _page_rows(seeded) -> dict:
    r = seeded["client"].get("/api/library/page", headers={"Authorization": f"Bearer {seeded['analyst_token']}"})
    assert r.status_code == 200, r.text
    return {row["id"]: row["page"] for s in r.json()["sections"] for row in s["rows"]}


def test_set_pitch_replaces_and_clears_frontmatter_keys():
    text = _skill_md("what_it_does: old\ntry_asking: >\n  folded\n  question\n")
    out = skill_pitch.set_pitch_in_frontmatter(text, {"what_it_does": "New: outcome", "try_asking": ""})
    assert skill_pitch.pitch_from_text(out) == {"what_it_does": "New: outcome", "try_asking": ""}
    assert "folded" not in out
    assert out.endswith("Body\n")


def test_store_skill_row_exposes_pitch_from_frontmatter(client, tmp_path):
    _entity(ANALYST_ID, "pitch-skill", "skill")
    skill_dir = tmp_path / "store" / "pitch-skill" / "plugin" / "skills" / "notes"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        _skill_md("what_it_does: Turns notes into themes.\ntry_asking: Summarise the interviews.\n"),
        encoding="utf-8",
    )
    row = _page_rows(client)["pitch-skill"]
    assert row["what_it_does"] == "Turns notes into themes."
    assert row["try_asking"] == "Summarise the interviews."
    assert row["skill_count"] is None

    (skill_dir / "SKILL.md").write_text(_skill_md("what_it_does: Classifies notes.\n"), encoding="utf-8")
    assert _page_rows(client)["pitch-skill"]["what_it_does"] == "Classifies notes."


def test_store_plugin_row_counts_skills(client, tmp_path):
    _entity(ANALYST_ID, "pitch-bundle", "plugin")
    plugin_dir = tmp_path / "store" / "pitch-bundle" / "plugin"
    for name in ("a", "b", "c"):
        (plugin_dir / "skills" / name).mkdir(parents=True)
        (plugin_dir / "skills" / name / "SKILL.md").write_text(_skill_md(), encoding="utf-8")
    (plugin_dir / ".claude-plugin").mkdir()
    (plugin_dir / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "bundle", "what_it_does": "Three helpers."}), encoding="utf-8"
    )
    row = _page_rows(client)["pitch-bundle"]
    assert row["skill_count"] == 3
    assert row["what_it_does"] == "Three helpers."


def test_curated_plugin_row_reads_marketplace_metadata(client, tmp_path):
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    user_id = ANALYST_ID
    root = tmp_path / "marketplaces" / "mk"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "marketplace-metadata.json").write_text(
        json.dumps({"version": 1, "plugins": {"pl": {"what_it_does": "Pitch.", "try_asking": "Ask?"}}}),
        encoding="utf-8",
    )
    for name in ("a", "b"):
        (root / "plugins" / "pl" / "skills" / name).mkdir(parents=True)
        (root / "plugins" / "pl" / "skills" / name / "SKILL.md").write_text(_skill_md(), encoding="utf-8")
    conn = get_system_db()
    try:
        conn.execute(
            "INSERT INTO marketplace_registry (id, name, url, registered_at) VALUES (?, ?, ?, ?)",
            ["mk", "MK", "https://example.test/mk.git", datetime.now(UTC)],
        )
        conn.execute(
            "INSERT INTO marketplace_plugins (marketplace_id, name, description, version, category, raw, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ["mk", "pl", "d", "1.0.0", None, json.dumps({"name": "pl"}), datetime.now(UTC)],
        )
        gid = UserGroupsRepository(conn).create(name="pitch-group")["id"]
        UserGroupMembersRepository(conn).add_member(user_id, gid, source="admin")
        ResourceGrantsRepository(conn).create(group_id=gid, resource_type="marketplace_plugin", resource_id="mk/pl")
    finally:
        conn.close()
    row = _page_rows(client)["mk/pl"]
    assert row["what_it_does"] == "Pitch."
    assert row["try_asking"] == "Ask?"
    assert row["skill_count"] == 2
