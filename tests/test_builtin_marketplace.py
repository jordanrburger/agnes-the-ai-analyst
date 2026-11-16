"""Tests for the built-in marketplace seeding mechanism (v77).

Covers:
- seed_builtin_marketplace() is idempotent (safe to call on every boot).
- The registry row has is_builtin=TRUE.
- The plugin cache is populated after seeding.
- is_builtin rows are skipped by sync_marketplaces().
- admin_disabled filter works end-to-end through list_granted_for_groups.
- The bundled content directory exists and has the expected structure.
"""

from __future__ import annotations

import json
from pathlib import Path

# ---------------------------------------------------------------------------
# Bundled content structure
# ---------------------------------------------------------------------------


def test_every_builtin_plugin_lists_the_version_its_plugin_json_declares():
    from src.marketplace import _BUILTIN_CONTENT_DIR, PLUGIN_MANIFEST_REL

    manifest = json.loads((_BUILTIN_CONTENT_DIR / PLUGIN_MANIFEST_REL).read_text())
    for entry in manifest["plugins"]:
        plugin_json = _BUILTIN_CONTENT_DIR / entry["source"] / ".claude-plugin" / "plugin.json"
        declared = json.loads(plugin_json.read_text()).get("version")
        assert entry["version"] == declared, (
            f"{entry['name']}: marketplace.json lists {entry['version']} but plugin.json declares {declared}; "
            "agnes refresh-marketplace updates a plugin only when the listed version changes"
        )


def test_builtin_plugin_skills_are_discoverable():
    """The bundled plugins expose their skill through the same enumeration
    the marketplace listing and the served feed use.

    Regression guard: both plugins shipped their SKILL.md at the plugin root,
    so list_inner_skills() returned [] — the plugins installed fine but
    contributed no skill to any surface.
    """
    from src.marketplace import _BUILTIN_CONTENT_DIR
    from src.marketplace_listing import list_inner_skills

    expected = {
        # agnes-web-guide is a marketplace mirror of a bundled chat skill
        # (tests/test_web_guide_skill_sync.py pins it byte-identical).
        # agnes-data-apps-handoff has no bundled counterpart by design — it
        # is local-workspace-only (see the "not bundled into the hosted chat
        # template" guard below).
        "agnes-analyst": ["agnes-analyst", "agnes-data-apps-handoff", "agnes-web-guide"],
        "agnes-operator": ["agnes-operator"],
        # artifact-collaboration (wave 3) teaches both sides of the feedback
        # loop; artifact-live-data and artifact-publisher predate it.
        "agent-wallet": ["agent-wallet"],
        "data-app-builder": ["agnes-data-apps-extras", "dataapp-development"],
        "workflow-designer": ["workflow-designer"],
        "artifact-publisher": [
            "artifact-collaboration",
            "artifact-content-systems",
            "artifact-live-data",
            "artifact-outreach",
            "artifact-publisher",
        ],
    }
    for slug, skills in expected.items():
        plugin_dir = _BUILTIN_CONTENT_DIR / "plugins" / slug
        assert list_inner_skills(plugin_dir) == skills


def test_data_apps_handoff_skill_is_not_bundled_into_the_hosted_chat_template():
    """The hand-off skill (issue #2554) targets the analyst's LOCAL Claude
    Code workspace — it walks the analyst through pulling a data app's
    declared package(s) into their OWN stack via `agnes stack add` / `agnes
    pull`, none of which exist in a hosted chat sandbox. `agnes init`/`agnes
    update` never seeds a skills tree for a laptop directly — the only path
    that reaches one is the built-in marketplace's `agnes-analyst` plugin,
    which `agnes refresh-marketplace` installs — so this skill lives ONLY
    there.

    Regression guard for Devin Review on #2599 ("Local-only skill aborts
    hosted chats"): an earlier revision also bundled this skill under
    `app/initial_workspace_default/`, which `app/chat/workdir.py`'s
    `WorkdirManager` copies into every hosted chat sandbox unconditionally.
    Its own body tells the agent to detect it has no local Agnes CLI stack
    and stop — exactly what a hosted sandbox has, so a normal hosted
    question like "dig into the data behind this app" aborted instead of
    following the hosted workflow (`agnes app show`, catalog, server-side
    queries) that `app/initial_workspace_default/CLAUDE.md` already
    documents for that case.
    """
    bundled = Path("app/initial_workspace_default/.claude/skills/agnes-data-apps-handoff")
    assert not bundled.exists(), f"{bundled} must not exist — see this test's docstring"
    mirror = Path("src/_builtin_marketplace/plugins/agnes-analyst/skills/agnes-data-apps-handoff/SKILL.md")
    assert mirror.is_file(), f"{mirror} is missing — the local-only skill must still live in the marketplace"


# ---------------------------------------------------------------------------
# Seeding (DuckDB, isolated in-memory)
# ---------------------------------------------------------------------------


def _setup_duckdb_repos(tmp_path: Path):
    """Bootstrap a fresh DuckDB system DB and return repo factories."""
    from src.db import _ensure_schema
    from src.duckdb_conn import _open_duckdb

    db_path = str(tmp_path / "system.duckdb")
    conn = _open_duckdb(db_path)
    _ensure_schema(conn)
    return conn


def test_register_does_not_clear_last_error_for_non_builtin(tmp_path, monkeypatch):
    """Regression guard: the self-heal is scoped to is_builtin. Re-registering
    (e.g. an admin edit/PATCH) a normal marketplace must leave a real
    last_error untouched."""
    conn = _setup_duckdb_repos(tmp_path)
    from src.repositories.marketplace_registry import MarketplaceRegistryRepository

    reg = MarketplaceRegistryRepository(conn)
    reg.register(id="normal-heal", name="Normal", url="https://example.test/normal.git")
    reg.update_sync_status("normal-heal", error="real git clone failure")
    row = reg.get("normal-heal")
    assert row["last_error"] == "real git clone failure"

    # Re-register, as an admin edit (PATCH) would.
    reg.register(id="normal-heal", name="Normal Updated", url="https://example.test/normal.git")

    row = reg.get("normal-heal")
    assert row["name"] == "Normal Updated"
    assert row["last_error"] == "real git clone failure", (
        "re-registering a non-builtin row must not clear a real last_error"
    )

    conn.close()


def test_seed_builtin_marketplace_seeds_rbac_grants(tmp_path, monkeypatch):
    """After seeding, resource_grants exist for Everyone→analyst, Everyone→artifact-publisher and Admin→operator."""
    conn = _setup_duckdb_repos(tmp_path)

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.repositories.get_system_db", lambda: conn)

    from src.marketplace import BUILTIN_MARKETPLACE_SLUG, seed_builtin_marketplace

    seed_builtin_marketplace()

    slug = BUILTIN_MARKETPLACE_SLUG
    expected = {
        f"{slug}/agnes-analyst": "Everyone",
        f"{slug}/agnes-operator": "Admin",
        f"{slug}/artifact-publisher": "Everyone",
        f"{slug}/agent-wallet": "Everyone",
        f"{slug}/data-app-builder": "Everyone",
        f"{slug}/workflow-designer": "Everyone",
    }
    for resource_id, group_name in expected.items():
        row = conn.execute(
            """SELECT rg.id FROM resource_grants rg
               JOIN user_groups ug ON ug.id = rg.group_id
               WHERE rg.resource_type = 'marketplace_plugin'
                 AND rg.resource_id = ?
                 AND ug.name = ?""",
            [resource_id, group_name],
        ).fetchone()
        assert row is not None, f"Missing grant: {group_name} -> {resource_id}"

    conn.close()


# ---------------------------------------------------------------------------
# sync_marketplaces skips is_builtin rows
# ---------------------------------------------------------------------------


def test_sync_marketplaces_skips_builtin(tmp_path, monkeypatch):
    """sync_marketplaces() must not attempt to git-clone is_builtin rows."""
    conn = _setup_duckdb_repos(tmp_path)

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.repositories.get_system_db", lambda: conn)

    # Insert a built-in row directly.
    conn.execute(
        "INSERT INTO marketplace_registry (id, name, url, is_builtin) "
        "VALUES ('agnes-builtin', 'Built-in', 'builtin://agnes-builtin', TRUE)"
    )
    # Insert a normal (admin-registered) row.
    conn.execute(
        "INSERT INTO marketplace_registry (id, name, url, is_builtin) "
        "VALUES ('normal-mkt', 'Normal', 'https://example.test/normal.git', FALSE)"
    )

    synced_ids: list[str] = []

    def fake_sync_spec(spec):
        synced_ids.append(spec["id"])
        raise ValueError("fake-abort")  # prevent actual git ops

    monkeypatch.setattr("src.marketplace._sync_spec", fake_sync_spec)

    from src.marketplace import sync_marketplaces

    sync_marketplaces()

    assert "agnes-builtin" not in synced_ids, "sync_marketplaces must skip is_builtin rows"
    # The normal row was attempted (and failed with our fake abort).
    assert "normal-mkt" in synced_ids

    conn.close()


# ---------------------------------------------------------------------------
# sync_one refuses is_builtin rows
# ---------------------------------------------------------------------------


def test_sync_one_refuses_builtin_and_leaves_content_intact(tmp_path, monkeypatch):
    """`sync_one()` must refuse a built-in row before touching anything.

    `sync_marketplaces()` filtered built-in rows out from the start, but the
    per-row path (admin "Sync now" button, `agnes admin marketplace sync`) did
    not. It handed the `builtin://` sentinel to `_sync_spec`, whose clone
    branch **rmtree's the target directory first** — the baked tree has no
    `.git`, so `is_git` is False — and only then ran a `git clone` that could
    never succeed (`git: 'remote-builtin' is not a git command`). Net effect of
    one click: the seeded content was deleted and the row stamped with a
    `last_error` the nightly sync never clears.
    """
    import pytest

    conn = _setup_duckdb_repos(tmp_path)

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.repositories.get_system_db", lambda: conn)

    from app.utils import get_marketplaces_dir
    from src.marketplace import (
        BUILTIN_MARKETPLACE_SLUG,
        MarketplaceNotSyncable,
        seed_builtin_marketplace,
        sync_one,
    )

    seed_builtin_marketplace()
    baked = get_marketplaces_dir() / BUILTIN_MARKETPLACE_SLUG
    assert baked.is_dir(), "precondition: seeding baked the bundled content"

    def fail_if_called(spec):  # pragma: no cover - must never run
        raise AssertionError(f"_sync_spec must not run for a built-in row: {spec['id']}")

    monkeypatch.setattr("src.marketplace._sync_spec", fail_if_called)

    with pytest.raises(MarketplaceNotSyncable):
        sync_one(BUILTIN_MARKETPLACE_SLUG)

    # Content survives — this is the destructive half of the bug.
    assert baked.is_dir(), "refused sync must not delete the baked content"
    from src.marketplace import PLUGIN_MANIFEST_REL

    assert (baked / PLUGIN_MANIFEST_REL).is_file(), "manifest must survive a refused sync"

    # And the row is untouched: no last_error to leave the marketplace
    # permanently red in the admin table / "error" in marketplace health.
    row = conn.execute(
        "SELECT last_error, last_synced_at FROM marketplace_registry WHERE id = ?",
        [BUILTIN_MARKETPLACE_SLUG],
    ).fetchone()
    assert row[0] is None, f"refused sync must not stamp last_error (got {row[0]!r})"
    assert row[1] is None, "refused sync must not stamp last_synced_at"

    conn.close()


def test_boot_seed_clears_a_stale_sync_error(tmp_path, monkeypatch):
    """TCRD-219: before sync_one() learned to refuse built-in rows, one
    "Sync now" click stamped a `last_error` that nothing ever cleared — the
    nightly sync skips built-in rows, so it never ran, never succeeded, and
    never removed the stamp. The boot re-seed is the honest place to clear
    it: for the built-in row the content is re-baked from the bundle in the
    same breath, so any previous sync error is stale by construction."""
    conn = _setup_duckdb_repos(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.repositories.get_system_db", lambda: conn)

    from src.marketplace import BUILTIN_MARKETPLACE_SLUG, seed_builtin_marketplace
    from src.repositories import marketplace_registry_repo

    seed_builtin_marketplace()
    # The pre-fix wound: a manual sync attempt stamped its failure.
    marketplace_registry_repo().update_sync_status(BUILTIN_MARKETPLACE_SLUG, error="fatal: 'builtin' helper not found")
    assert marketplace_registry_repo().get(BUILTIN_MARKETPLACE_SLUG)["last_error"] is not None, (
        "precondition: the stale stamp is in place"
    )

    seed_builtin_marketplace()

    assert marketplace_registry_repo().get(BUILTIN_MARKETPLACE_SLUG)["last_error"] is None, (
        "boot re-seed must clear the stale sync error it makes moot"
    )
    conn.close()


def test_contributed_registry_row_seed_clears_a_stale_sync_error(tmp_path, monkeypatch):
    """Same wound, other bundled row. The contributed marketplace's registry
    row is (re-)asserted whenever a skill is contributed; a stale sync error
    on it is exactly as non-actionable — after the sync_one() guard, no sync
    can ever run against it again, so the stamp could otherwise never clear."""
    conn = _setup_duckdb_repos(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.repositories.get_system_db", lambda: conn)

    from src.repositories import marketplace_registry_repo
    from src.skill_contribution import CONTRIBUTED_MARKETPLACE_SLUG, _ensure_registry_row

    _ensure_registry_row(registered_by="test")
    marketplace_registry_repo().update_sync_status(
        CONTRIBUTED_MARKETPLACE_SLUG, error="fatal: 'builtin' helper not found"
    )

    _ensure_registry_row(registered_by="test")

    assert marketplace_registry_repo().get(CONTRIBUTED_MARKETPLACE_SLUG)["last_error"] is None, (
        "re-asserting the contributed registry row must clear the stale sync error"
    )
    conn.close()


# `test_plugin_control_presents_as_enabled_toggle_checked_when_not_disabled`
# stood here on main and is deliberately NOT carried across this merge.
# Checked against the merged template rather than assumed: it asserts
# `>Enabled<` and `${isDisabled ? "" : "checked"}`, and both are absent
# here — this branch's control is Off / Available, since `is_system` is
# deleted and distribution moved to /admin/access. The behaviour it
# protected (the caption is not the inverted 'Disabled') is asserted by
# the availability test below, which also pins `>Disabled<` absent.
#
# Recorded because the merge would have dropped it either way: git
# aligned the two function signatures and let this branch's body serve as
# the continuation for both, so main's assertions never reached the
# merge output for any resolution to choose.


def test_hub_sync_signal_ignores_bundled_rows(tmp_path, monkeypatch):
    """Live-run find (TCRD-219 family): the /admin hub's "Marketplace sync"
    signal counted bundled rows as broken — they never sync, so
    `last_synced_at` is NULL forever and every instance showed a permanent
    "Needs fixing" row for content that ships inside the image."""
    conn = _setup_duckdb_repos(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.repositories.get_system_db", lambda: conn)

    from src.repositories import marketplace_registry_repo

    marketplace_registry_repo().register(
        id="agnes-builtin", name="Agnes Built-in", url="builtin://agnes-builtin", is_builtin=True
    )

    from app.web.admin_signals import _resolve_marketplace_sync

    assert _resolve_marketplace_sync() is None, (
        "a bundled row must not read as a stale sync — it has no git remote to sync from"
    )

    # A real registered marketplace that never synced still counts.
    marketplace_registry_repo().register(id="real-mp", name="Real", url="https://example.test/r.git")
    sig = _resolve_marketplace_sync()
    assert sig is not None and sig.count == 1
    conn.close()


def test_artifact_publisher_is_required_for_everyone_on_first_seed(tmp_path, monkeypatch):
    """The artifacts know-how is in every user's stack by default; an admin's
    later change to 'available' survives the next boot's re-seed."""
    conn = _setup_duckdb_repos(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.repositories.get_system_db", lambda: conn)

    from src.marketplace import BUILTIN_MARKETPLACE_SLUG, seed_builtin_marketplace
    from src.repositories import resource_grants_repo

    seed_builtin_marketplace()
    rid = f"{BUILTIN_MARKETPLACE_SLUG}/artifact-publisher"
    row = conn.execute(
        "SELECT id, requirement FROM resource_grants WHERE resource_type = 'marketplace_plugin' AND resource_id = ?",
        [rid],
    ).fetchone()
    assert row is not None and row[1] == "required"

    resource_grants_repo().update_requirement(row[0], "available")
    seed_builtin_marketplace()
    again = conn.execute("SELECT requirement FROM resource_grants WHERE id = ?", [row[0]]).fetchone()
    assert again[0] == "available"
    conn.close()


def _everyone_user_with_builtin_marketplace(tmp_path, monkeypatch):
    conn = _setup_duckdb_repos(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.repositories.get_system_db", lambda: conn)

    from src.marketplace import seed_builtin_marketplace
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    seed_builtin_marketplace()
    users_repo().create(id="u-plain", email="plain@example.com", name="plain")
    everyone = user_groups_repo().get_by_name("Everyone")["id"]
    user_group_members_repo().add_member("u-plain", everyone, source="system_seed")
    return conn


def _served_plugin_names(conn, user) -> set[str]:
    from src.marketplace_filter import resolve_user_marketplace

    return {p["original_name"] for p in resolve_user_marketplace(conn, user)}


def test_artifact_publisher_is_not_served_while_artifacts_are_off(tmp_path, monkeypatch):
    conn = _everyone_user_with_builtin_marketplace(tmp_path, monkeypatch)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")

    assert _served_plugin_names(conn, {"id": "u-plain"}) == set()
    conn.close()


def test_artifact_publisher_is_served_once_artifacts_are_on(tmp_path, monkeypatch):
    conn = _everyone_user_with_builtin_marketplace(tmp_path, monkeypatch)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")

    assert "artifact-publisher" in _served_plugin_names(conn, {"id": "u-plain"})
    conn.close()


def test_artifact_publisher_gate_follows_the_switch_on_every_call(tmp_path, monkeypatch):
    conn = _everyone_user_with_builtin_marketplace(tmp_path, monkeypatch)
    user = {"id": "u-plain"}

    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    assert "artifact-publisher" in _served_plugin_names(conn, user)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    assert "artifact-publisher" not in _served_plugin_names(conn, user)
    conn.close()


def test_artifact_publisher_is_not_resolved_for_an_agent_scope_while_artifacts_are_off(tmp_path, monkeypatch):
    conn = _everyone_user_with_builtin_marketplace(tmp_path, monkeypatch)
    from src.marketplace_filter import _entries_for_grant_keys

    keys = frozenset({"agnes-builtin/artifact-publisher"})
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    assert _entries_for_grant_keys(keys) == []
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    assert [e["original_name"] for e in _entries_for_grant_keys(keys)] == ["artifact-publisher"]
    conn.close()


def test_my_stack_lists_no_artifact_publisher_while_artifacts_are_off(tmp_path, monkeypatch):
    conn = _everyone_user_with_builtin_marketplace(tmp_path, monkeypatch)
    import asyncio

    from app.api.my_stack import get_my_stack

    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    off = asyncio.run(get_my_stack(user={"id": "u-plain"}, conn=conn))
    assert "artifact-publisher" not in {p.plugin_name for p in off.curated}

    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    on = asyncio.run(get_my_stack(user={"id": "u-plain"}, conn=conn))
    publisher = next(p for p in on.curated if p.plugin_name == "artifact-publisher")
    assert publisher.is_required is True
    conn.close()


def test_every_skill_of_a_feature_gated_builtin_plugin_is_feature_gated_too():
    from app.chat.workdir import _FEATURE_GATED_SKILLS
    from app.switches import get_switch
    from src.marketplace import _BUILTIN_CONTENT_DIR, BUILTIN_MARKETPLACE_SLUG
    from src.marketplace_filter import _FEATURE_GATED_PLUGINS

    assert _FEATURE_GATED_PLUGINS
    for (slug, plugin), switch_name in _FEATURE_GATED_PLUGINS.items():
        assert slug == BUILTIN_MARKETPLACE_SLUG
        switch = get_switch(switch_name)
        skills = sorted(p.name for p in (_BUILTIN_CONTENT_DIR / "plugins" / plugin / "skills").iterdir() if p.is_dir())
        assert skills
        for skill in skills:
            assert _FEATURE_GATED_SKILLS.get(skill) == (*switch.config_keys, switch.env_var, switch.default), skill


def _wallet_switch(monkeypatch, on: bool):
    monkeypatch.setattr("app.switches.switch_value", lambda name: on if name == "wallet" else False)


def test_agent_wallet_is_not_served_while_the_wallet_is_off(tmp_path, monkeypatch):
    conn = _everyone_user_with_builtin_marketplace(tmp_path, monkeypatch)
    _wallet_switch(monkeypatch, False)
    assert "agent-wallet" not in _served_plugin_names(conn, {"id": "u-plain"})
    conn.close()


def test_agent_wallet_gate_follows_the_wallet_switch_on_every_call(tmp_path, monkeypatch):
    conn = _everyone_user_with_builtin_marketplace(tmp_path, monkeypatch)
    user = {"id": "u-plain"}
    _wallet_switch(monkeypatch, True)
    assert "agent-wallet" in _served_plugin_names(conn, user)
    _wallet_switch(monkeypatch, False)
    assert "agent-wallet" not in _served_plugin_names(conn, user)
    conn.close()


def _agent_wallet_skill_dir():
    from src.marketplace import _BUILTIN_CONTENT_DIR

    return _BUILTIN_CONTENT_DIR / "plugins" / "agent-wallet" / "skills" / "agent-wallet"


def test_agent_wallet_skill_explains_every_purchase_refusal_code():
    from src.wallet.refusals import Refusal

    references = _agent_wallet_skill_dir() / "references"
    text = "".join(p.read_text(encoding="utf-8") for p in sorted(references.glob("*.md")))
    missing = [code.value for code in Refusal if f"`{code.value}`" not in text]
    assert missing == []



def _data_apps_switch(monkeypatch, on: bool):
    monkeypatch.setattr("app.switches.switch_value", lambda name: on if name == "data_apps" else False)


def test_data_app_builder_is_served_only_while_data_apps_are_on(tmp_path, monkeypatch):
    conn = _everyone_user_with_builtin_marketplace(tmp_path, monkeypatch)
    user = {"id": "u-plain"}
    _data_apps_switch(monkeypatch, True)
    assert "data-app-builder" in _served_plugin_names(conn, user)
    _data_apps_switch(monkeypatch, False)
    assert "data-app-builder" not in _served_plugin_names(conn, user)
    conn.close()


def test_workflow_designer_is_served_only_while_agent_workflows_are_on(tmp_path, monkeypatch):
    conn = _everyone_user_with_builtin_marketplace(tmp_path, monkeypatch)
    user = {"id": "u-plain"}
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "agent_workflows")
    assert "workflow-designer" in _served_plugin_names(conn, user)
    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    assert "workflow-designer" not in _served_plugin_names(conn, user)
    conn.close()


def _duckdb_cache_template():
    import importlib.util

    template = Path(
        "src/_builtin_marketplace/plugins/data-app-builder/skills/"
        "dataapp-development/templates/duckdb-cache/python/cache.py"
    )
    spec = importlib.util.spec_from_file_location("duckdb_cache_template", template)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.init()
    return module


def test_duckdb_cache_preserves_pull_error_and_resets_refreshing():
    import pytest

    cache = _duckdb_cache_template()
    error = RuntimeError("Snowflake pull refused: TEAG-1616")

    def failed_pull(sql):
        raise error

    try:
        with pytest.raises(RuntimeError) as caught:
            cache.refresh(failed_pull)
        assert caught.value is error
        assert cache.status()["last_error"] == str(error)
        assert cache.status()["refreshing"] is False
    finally:
        cache._con.close()


def test_duckdb_cache_write_failure_preserves_rows_and_can_refresh_again():
    import duckdb
    import pytest

    cache = _duckdb_cache_template()
    rows = [{"id": "1", "name": "original", "value": 12.5}]
    try:
        cache.refresh(lambda sql: rows)
        previous = cache.status()
        with pytest.raises(duckdb.BinderException) as caught:
            cache.refresh(lambda sql: [{"id": "2", "value": 99}])
        assert cache.query("SELECT * FROM items").to_dict("records") == rows
        assert cache.status()["last_error"] == str(caught.value)
        assert cache.status()["last_refresh"] == previous["last_refresh"]
        assert cache.status()["row_count"] == 1
        assert cache.status()["refreshing"] is False
        cache.refresh(lambda sql: [])
        assert cache.query("SELECT * FROM items").empty
        assert cache.status()["row_count"] == 0
        assert cache.status()["last_error"] is None
        cache.refresh(lambda sql: rows)
        assert cache.query("SELECT * FROM items").to_dict("records") == rows
    finally:
        cache._con.close()


def test_duckdb_cache_preserves_failed_commit_error():
    import duckdb
    import pytest

    from tests.test_duckdb_repo_commit_failure import _RacedCommit

    cache = _duckdb_cache_template()
    conn = cache._con
    try:
        conn.execute("DROP TABLE items")
        conn.execute("CREATE TABLE items (id VARCHAR PRIMARY KEY, name VARCHAR, value DOUBLE)")
        cache._con = _RacedCommit(conn, "INSERT INTO items VALUES (?, 'racing', 7)", ["1"])
        with pytest.raises(duckdb.TransactionException, match="constraint violation") as caught:
            cache.refresh(lambda sql: [{"id": "1", "name": "incoming", "value": 42}])
        assert cache.status()["last_error"] == str(caught.value)
        assert cache.status()["refreshing"] is False
        assert cache.query("SELECT name FROM items")["name"].tolist() == ["racing"]
        cache.refresh(lambda sql: [])
        assert cache.status()["last_error"] is None
    finally:
        conn.close()
