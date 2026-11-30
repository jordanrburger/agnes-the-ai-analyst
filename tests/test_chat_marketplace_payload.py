"""Tests for app.chat.marketplace_payload — the caller's stack as files.

Two shapes, one content source (#1552):

- ``export_marketplace_tree`` writes the filtered marketplace as a directory,
  which Claude Code registers and installs from offline. This is what makes a
  stack plugin a REAL plugin in a docker sandbox, with its agents, slash
  commands, hooks and MCP servers intact.
- ``materialize_plugin_components`` flattens the same plugins into project-scope
  files, for the kai-agent provider whose sandbox Agnes never enters.

The fixtures mirror ``tests/test_chat_skills_catalog.py``'s conventions.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.chat.marketplace_payload import (
    export_marketplace_tree,
)


@pytest.fixture
def db_conn(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.db import get_system_db

    conn = get_system_db()
    yield conn
    conn.close()


def _register_marketplace(conn, *, id: str, plugins: list[dict]) -> None:
    conn.execute(
        "INSERT INTO marketplace_registry (id, name, url, registered_at) VALUES (?, ?, ?, ?)",
        [id, id.upper(), f"https://example.test/{id}.git", datetime.now(UTC)],
    )
    for p in plugins:
        conn.execute(
            "INSERT INTO marketplace_plugins (marketplace_id, name, version, raw, updated_at) VALUES (?, ?, ?, ?, ?)",
            [id, p["name"], p.get("version"), json.dumps(p), datetime.now(UTC)],
        )


def _grant_and_subscribe(conn, *, user_id: str, marketplace: str, plugin: str) -> None:
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_curated_subscriptions import UserCuratedSubscriptionsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.users import UserRepository

    try:
        UserRepository(conn).create(id=user_id, email=f"{user_id}@x", name=user_id)
    except Exception:
        pass
    gid = UserGroupsRepository(conn).create(name=f"G-{marketplace}-{plugin}")["id"]
    UserGroupMembersRepository(conn).add_member(user_id, gid, source="admin")
    ResourceGrantsRepository(conn).create(
        group_id=gid, resource_type="marketplace_plugin", resource_id=f"{marketplace}/{plugin}"
    )
    UserCuratedSubscriptionsRepository(conn).subscribe(user_id, marketplace, plugin)


def _full_plugin(root: Path, name: str) -> Path:
    """A plugin shipping one of every component type."""
    d = root / name
    (d / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    (d / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": name, "version": "1.0.0", "description": "probe"}), encoding="utf-8"
    )
    (d / "skills" / "keboola-cli").mkdir(parents=True, exist_ok=True)
    (d / "skills" / "keboola-cli" / "SKILL.md").write_text(
        "---\nname: keboola-cli\ndescription: Skill.\n---\n\nBody.", encoding="utf-8"
    )
    (d / "skills" / "keboola-cli" / "references").mkdir(parents=True, exist_ok=True)
    (d / "skills" / "keboola-cli" / "references" / "deep.md").write_text("detail", encoding="utf-8")
    (d / "agents").mkdir(parents=True, exist_ok=True)
    (d / "agents" / "kbl-reviewer.md").write_text(
        "---\nname: kbl-reviewer\ndescription: Agent.\n---\n\nBody.", encoding="utf-8"
    )
    (d / "commands").mkdir(parents=True, exist_ok=True)
    (d / "commands" / "kbl-ship.md").write_text("---\ndescription: Command.\n---\n\nBody.", encoding="utf-8")
    (d / "hooks").mkdir(parents=True, exist_ok=True)
    (d / "hooks" / "hooks.json").write_text(
        json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}]}}),
        encoding="utf-8",
    )
    (d / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"probe-mcp": {"command": "echo", "args": ["noop"]}}}), encoding="utf-8"
    )
    return d


def _hook_group(*commands: str, matcher: str | None = None) -> dict:
    group: dict = {"hooks": [{"type": "command", "command": command} for command in commands]}
    if matcher is not None:
        group["matcher"] = matcher
    return group


def _write_hooks(plugin_dir: Path, hooks: dict) -> None:
    (plugin_dir / "hooks" / "hooks.json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")


@pytest.fixture
def stacked(db_conn, tmp_path, monkeypatch):
    """One granted-and-subscribed plugin with every component type on disk."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    _register_marketplace(db_conn, id="mkt", plugins=[{"name": "kbl", "version": "1.0.0"}])
    _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="kbl")

    from app.utils import get_marketplaces_dir

    _full_plugin(get_marketplaces_dir() / "mkt" / "plugins", "kbl")
    return db_conn, {"id": "u1"}


# ---------------------------------------------------------------------------
# export_marketplace_tree — the shape a sandbox installs from
# ---------------------------------------------------------------------------


class TestExportMarketplaceTree:
    def test_writes_an_installable_marketplace(self, stacked, tmp_path):
        """`claude plugin marketplace add <dir>` needs the manifest at the root
        and the plugin under the path it declares; without both, the offline
        install the runner performs cannot resolve the plugin."""
        conn, user = stacked
        dest = tmp_path / "tree"

        names = export_marketplace_tree(conn, user, dest)

        assert names == ["kbl"]
        manifest = json.loads((dest / ".claude-plugin" / "marketplace.json").read_text())
        assert [p["name"] for p in manifest["plugins"]] == ["kbl"]
        declared = manifest["plugins"][0]["source"].lstrip("./")
        assert (dest / declared / ".claude-plugin" / "plugin.json").is_file()

    def test_every_component_type_travels(self, stacked, tmp_path):
        """The regression this whole change is about: skills alone is not a
        plugin. Agents, commands, hooks and MCP servers are the product."""
        conn, user = stacked
        dest = tmp_path / "tree"

        export_marketplace_tree(conn, user, dest)

        # The on-disk directory is slug-prefixed (`<marketplace>-<plugin>`) so
        # two marketplaces shipping the same plugin name cannot collide; the
        # manifest's own `source` is the contract, so read it rather than
        # hardcoding the layout.
        manifest = json.loads((dest / ".claude-plugin" / "marketplace.json").read_text())
        plugin = dest / manifest["plugins"][0]["source"].lstrip("./")
        assert (plugin / "skills" / "keboola-cli" / "SKILL.md").is_file()
        assert (plugin / "skills" / "keboola-cli" / "references" / "deep.md").is_file()
        assert (plugin / "agents" / "kbl-reviewer.md").is_file()
        assert (plugin / "commands" / "kbl-ship.md").is_file()
        assert (plugin / "hooks" / "hooks.json").is_file()
        assert (plugin / ".mcp.json").is_file()

    def test_copilot_runs_the_exported_hooks_and_reports_only_events_it_cannot_run(
        self, stacked, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        from app.chat.copilot_plugin_hooks import load_plugin_hooks
        from app.chat.marketplace_payload import skills_only_unloaded_components
        from app.utils import get_marketplaces_dir

        conn, user = stacked
        source = get_marketplaces_dir() / "mkt" / "plugins" / "kbl"
        _write_hooks(
            source, {"PreToolUse": [_hook_group("true", matcher="Bash")], "Notification": [_hook_group("true")]}
        )
        dest = tmp_path / "work" / ".claude" / "agnes-marketplace"

        export_marketplace_tree(conn, user, dest, skills_only=True)
        loaded = load_plugin_hooks(tmp_path / "work")

        [plugin] = skills_only_unloaded_components(dest)
        assert "hooks for Notification" in skills_only_unloaded_components(dest)[plugin]
        assert [(hook.plugin, hook.event, hook.matcher) for hook in loaded.hooks] == [(plugin, "PreToolUse", "Bash")]
        assert loaded.skipped == {plugin: ("Notification",)}

    def test_copilot_loads_inline_and_file_hooks_the_manifest_lists(self, stacked, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        from app.chat.copilot_plugin_hooks import load_plugin_hooks
        from app.utils import get_marketplaces_dir

        conn, user = stacked
        source = get_marketplaces_dir() / "mkt" / "plugins" / "kbl"
        (source / "extra").mkdir()
        (source / "extra" / "hooks.json").write_text(
            json.dumps({"hooks": {"PostToolUse": [_hook_group("from-file", matcher="Bash")]}}), encoding="utf-8"
        )
        inline = {"UserPromptSubmit": [_hook_group("from-inline")]}
        manifest = json.loads((source / ".claude-plugin" / "plugin.json").read_text())
        manifest["hooks"] = ["./extra/hooks.json", inline]
        (source / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")

        export_marketplace_tree(conn, user, tmp_path / "work" / ".claude" / "agnes-marketplace", skills_only=True)
        loaded = load_plugin_hooks(tmp_path / "work")

        assert [(hook.event, hook.command) for hook in loaded.hooks] == [
            ("PreToolUse", "true"),
            ("PostToolUse", "from-file"),
            ("UserPromptSubmit", "from-inline"),
        ]

    def test_an_empty_stack_removes_a_previous_tree(self, db_conn, tmp_path):
        """A user who unsubscribed from everything must not keep yesterday's
        marketplace — and an empty manifest is not registrable anyway."""
        dest = tmp_path / "tree"
        dest.mkdir()
        (dest / "stale.txt").write_text("old", encoding="utf-8")

        assert export_marketplace_tree(db_conn, {"id": "nobody"}, dest) == []
        assert not dest.exists()

    def test_a_dropped_plugin_disappears(self, stacked, tmp_path, monkeypatch):
        """The tree is replaced, not merged: reconciling inside the old layout is
        how a plugin the user no longer has survives in their sandbox."""
        conn, user = stacked
        dest = tmp_path / "tree"
        export_marketplace_tree(conn, user, dest)
        assert list((dest / "plugins").iterdir()), "no plugin was written"

        from src.repositories.user_curated_subscriptions import UserCuratedSubscriptionsRepository

        UserCuratedSubscriptionsRepository(conn).unsubscribe("u1", "mkt", "kbl")

        assert export_marketplace_tree(conn, user, dest) == []
        assert not dest.exists()

    def test_the_export_is_atomic(self, stacked, tmp_path):
        """A session spawning mid-write must see the whole old tree or the whole
        new one — never a manifest without its plugins."""
        conn, user = stacked
        dest = tmp_path / "tree"

        export_marketplace_tree(conn, user, dest)
        export_marketplace_tree(conn, user, dest)  # rewrite over an existing tree

        manifest = json.loads((dest / ".claude-plugin" / "marketplace.json").read_text())
        plugin = dest / manifest["plugins"][0]["source"].lstrip("./")
        assert (plugin / "skills" / "keboola-cli" / "SKILL.md").is_file()
        assert not list(dest.parent.glob(".*.staging")), "staging directory left behind"


# ---------------------------------------------------------------------------
# materialize_plugin_components — the shape the embedded engine gets
# ---------------------------------------------------------------------------


class TestMaterializePluginComponents:
    def test_the_reserved_name_is_the_one_the_runner_registers(self):
        """Pinned to the constant the approval gate's allowlist is keyed on —
        a rename there must not silently unreserve the name here."""
        from app.chat.marketplace_payload import RESERVED_MCP_SERVER_NAMES
        from app.chat.runner import _AGNES_MCP_SERVER_NAME

        assert _AGNES_MCP_SERVER_NAME in RESERVED_MCP_SERVER_NAMES

    def test_the_wallet_server_name_is_reserved_too(self):
        from app.chat import runner
        from app.chat.marketplace_payload import RESERVED_MCP_SERVER_NAMES

        assert runner._WALLET_MCP_SERVER_NAME in RESERVED_MCP_SERVER_NAMES
        assert runner._WALLET_SERVER_PREFIX == f"mcp__{runner._WALLET_MCP_SERVER_NAME}__"

    def test_every_server_name_an_approval_key_trusts_is_reserved(self):
        from app.chat import runner
        from app.chat.marketplace_payload import RESERVED_MCP_SERVER_NAMES
        from app.chat.tool_approvals import HOST_MCP_SERVER

        assert runner._reserved_mcp_server_names() | {HOST_MCP_SERVER} <= RESERVED_MCP_SERVER_NAMES


PLUGIN_ROOT = ".claude/agnes-marketplace/plugins/mkt-kbl"


@pytest.fixture
def rooted(stacked):
    from app.utils import get_marketplaces_dir

    plugin = get_marketplaces_dir() / "mkt" / "plugins" / "kbl"
    (plugin / "bin").mkdir()
    (plugin / "bin" / "kbl").write_text("#!/bin/sh\necho kbl\n", encoding="utf-8")
    (plugin / "bin" / "kbl").chmod(0o755)
    (plugin / "scripts").mkdir()
    (plugin / "scripts" / "migrate.py").write_text("print('migrate')\n", encoding="utf-8")
    (plugin / "skills" / "keboola-cli" / "SKILL.md").write_text(
        "---\nname: keboola-cli\ndescription: Skill.\n---\n\nRun `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/migrate.py`.\n",
        encoding="utf-8",
    )
    (plugin / "commands" / "kbl-ship.md").write_text(
        "---\ndescription: Command.\n---\n\nRun ${CLAUDE_PLUGIN_ROOT}/scripts/migrate.py now.\n", encoding="utf-8"
    )
    return stacked


def _skill_plugin(root: Path, plugin: str, skill: str, marker: str) -> Path:
    plugin_dir = root / plugin
    skill_dir = plugin_dir / "skills" / skill
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {skill}\ndescription: {marker}\n---\n{marker}\n", encoding="utf-8"
    )
    (skill_dir / "extra.md").write_text(marker, encoding="utf-8")
    return plugin_dir


def _resolved(marketplace_id: str, name: str, plugin_dir: Path) -> dict:
    return {
        "marketplace_id": marketplace_id,
        "original_name": name,
        "prefixed_name": f"{marketplace_id}-{name}",
        "manifest_name": name,
        "plugin_dir": plugin_dir,
        "raw": {"name": name},
        "version": "1.0.0",
    }


def _builtin_and_foreign(tmp_path: Path) -> list[dict]:
    from src.marketplace import BUILTIN_MARKETPLACE_SLUG

    builtin = _skill_plugin(
        tmp_path / "builtin", "data-app-builder", "dataapp-development", "builtin"
    )
    foreign = _skill_plugin(
        tmp_path / "foreign", "dataapp-developer", "dataapp-development", "foreign"
    )
    other = _skill_plugin(tmp_path / "foreign", "other", "unrelated", "other")
    return [
        _resolved("ai-kit", "dataapp-developer", foreign),
        _resolved(BUILTIN_MARKETPLACE_SLUG, "data-app-builder", builtin),
        _resolved("ai-kit", "other", other),
    ]


def test_installed_tree_drops_the_duplicate_skill_of_the_foreign_plugin(
    db_conn, tmp_path
):
    plugins = _builtin_and_foreign(tmp_path)
    dest = tmp_path / "tree"

    export_marketplace_tree(db_conn, {"id": "u"}, dest, plugins=plugins)

    assert (
        dest
        / "plugins"
        / "agnes-builtin-data-app-builder"
        / "skills"
        / "dataapp-development"
        / "SKILL.md"
    ).is_file()
    assert not (
        dest / "plugins" / "ai-kit-dataapp-developer" / "skills" / "dataapp-development"
    ).exists()
    assert (
        dest / "plugins" / "ai-kit-other" / "skills" / "unrelated" / "SKILL.md"
    ).is_file()


def _foreign_shape_plugins(tmp_path: Path) -> list[dict]:
    builtin = _builtin_and_foreign(tmp_path)[1]
    bundle_src = _skill_plugin(
        tmp_path / "store", "bundled-one", "dataapp-development", "bundle"
    )
    bundle_keep = _skill_plugin(tmp_path / "store", "bundled-two", "kept", "kept")
    root_plugin = tmp_path / "rootskill"
    root_plugin.mkdir()
    (root_plugin / "SKILL.md").write_text(
        "---\nname: dataapp-development\ndescription: root\n---\nroot\n", encoding="utf-8"
    )
    bundle = {
        "marketplace_id": "store",
        "original_name": "bundle",
        "prefixed_name": "store-bundle",
        "manifest_name": "bundle",
        "plugin_dir": None,
        "bundle_dirs": [bundle_src, bundle_keep],
        "raw": {"name": "bundle"},
        "version": "1.0.0",
    }
    return [builtin, bundle, _resolved("ai-kit", "rootskill", root_plugin)]


def test_store_bundle_and_root_skill_shapes_are_shadowed_in_the_installed_tree(
    db_conn, tmp_path
):
    plugins = _foreign_shape_plugins(tmp_path)
    dest = tmp_path / "tree"

    export_marketplace_tree(db_conn, {"id": "u"}, dest, plugins=plugins)

    assert not (
        dest / "plugins" / "store-bundle" / "skills" / "dataapp-development"
    ).exists()
    assert (
        dest / "plugins" / "store-bundle" / "skills" / "kept" / "SKILL.md"
    ).is_file()
    assert not (dest / "plugins" / "ai-kit-rootskill" / "SKILL.md").exists()



def test_the_skill_menu_describes_the_builtin_copy_in_any_resolver_order(db_conn, tmp_path, monkeypatch):
    from app.chat import skills_catalog

    plugins = _builtin_and_foreign(tmp_path)
    for order in (plugins, list(reversed(plugins))):
        monkeypatch.setattr(skills_catalog, "resolve_user_marketplace", lambda conn, user, o=order: o)
        entries = skills_catalog.list_marketplace_skills(db_conn, {"id": "u"})
        matching = [e for e in entries if e["name"] == "dataapp-development"]
        assert [e["description"] for e in matching] == ["builtin"]
