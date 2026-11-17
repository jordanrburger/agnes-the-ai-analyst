"""Tests for app.chat.skills_catalog — the web chat slash-menu source.

Covers the two independent sources (bundled workspace-template skills +
RBAC-filtered marketplace/store plugin skills), the merge/shadowing rule
(marketplace wins name clashes), non-fatal per-source degradation, and the
(currently empty, checked-not-assumed) recognized-commands list.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.chat.skills_catalog import (
    list_bundled_skills,
    list_marketplace_commands,
    list_marketplace_skills,
    merged_commands,
    merged_skills,
)


# ---------------------------------------------------------------------------
# DB fixture + marketplace/store seeding helpers (mirrors
# tests/test_marketplace_filter_store.py's conventions).
# ---------------------------------------------------------------------------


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
        [id, id.upper(), f"https://example.test/{id}.git", datetime.now(timezone.utc)],
    )
    for p in plugins:
        conn.execute(
            "INSERT INTO marketplace_plugins (marketplace_id, name, version, raw, updated_at) VALUES (?, ?, ?, ?, ?)",
            [id, p["name"], p.get("version"), json.dumps(p), datetime.now(timezone.utc)],
        )


def _make_user(conn, *, user_id: str, email: str) -> None:
    from src.repositories.users import UserRepository

    UserRepository(conn).create(id=user_id, email=email, name=email.split("@")[0])


def _make_group(conn, *, name: str) -> str:
    from src.repositories.user_groups import UserGroupsRepository

    return UserGroupsRepository(conn).create(name=name)["id"]


def _add_member(conn, *, user_id: str, group_id: str) -> None:
    from src.repositories.user_group_members import UserGroupMembersRepository

    UserGroupMembersRepository(conn).add_member(user_id, group_id, source="admin")


def _grant(conn, *, group_id: str, marketplace: str, plugin: str) -> None:
    from src.repositories.resource_grants import ResourceGrantsRepository

    ResourceGrantsRepository(conn).create(
        group_id=group_id, resource_type="marketplace_plugin", resource_id=f"{marketplace}/{plugin}"
    )


def _subscribe(conn, *, user_id: str, marketplace: str, plugin: str) -> None:
    from src.repositories.user_curated_subscriptions import (
        UserCuratedSubscriptionsRepository,
    )

    UserCuratedSubscriptionsRepository(conn).subscribe(user_id, marketplace, plugin)


def _grant_and_subscribe(conn, *, user_id: str, marketplace: str, plugin: str) -> None:
    gid = _make_group(conn, name=f"G-{marketplace}-{plugin}-{user_id}")
    _grant(conn, group_id=gid, marketplace=marketplace, plugin=plugin)
    _add_member(conn, user_id=user_id, group_id=gid)
    _subscribe(conn, user_id=user_id, marketplace=marketplace, plugin=plugin)


def _write_skill_md(path: Path, *, name: str | None, description: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["---"]
    if name is not None:
        lines.append(f"name: {name}")
    if description is not None:
        lines.append(f"description: {description}")
    lines.append("---")
    lines.append("")
    lines.append("Body text.")
    path.write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------------------
# list_bundled_skills
# ---------------------------------------------------------------------------


class TestListBundledSkills:
    def test_reads_name_and_description_from_frontmatter(self, tmp_path):
        template = tmp_path / "bundled"
        _write_skill_md(
            template / ".claude" / "skills" / "connector-asana" / "SKILL.md",
            name="connector-asana",
            description="How to use the Asana connector.",
        )
        out = list_bundled_skills(template)
        assert out == [
            {
                "name": "connector-asana",
                "description": "How to use the Asana connector.",
                "source": "bundled",
            }
        ]

    def test_falls_back_to_directory_name_and_null_description(self, tmp_path):
        template = tmp_path / "bundled"
        _write_skill_md(
            template / ".claude" / "skills" / "no-frontmatter-name" / "SKILL.md",
            name=None,
        )
        out = list_bundled_skills(template)
        assert out == [{"name": "no-frontmatter-name", "description": None, "source": "bundled"}]

    def test_missing_skills_dir_returns_empty_list(self, tmp_path):
        assert list_bundled_skills(tmp_path / "does-not-exist") == []

    def test_ignores_non_directory_and_skillless_entries(self, tmp_path):
        skills_dir = tmp_path / "bundled" / ".claude" / "skills"
        skills_dir.mkdir(parents=True)
        (skills_dir / "stray-file.txt").write_text("noise", encoding="utf-8")
        (skills_dir / "empty-dir").mkdir()
        assert list_bundled_skills(tmp_path / "bundled") == []


# ---------------------------------------------------------------------------
# The real bundled template (app/initial_workspace_default) — the extras
# skill is the FIRST bundled skill to ship, so this also confirms the
# "missing .claude/skills dir is normal" branch stops firing once content
# actually lands there.
# ---------------------------------------------------------------------------


def test_data_app_skills_ship_in_the_builtin_plugin_not_the_template(monkeypatch):
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    from app.chat.skills_catalog import BUNDLED_TEMPLATE_DIR, list_bundled_skills
    from src.marketplace import _BUILTIN_CONTENT_DIR
    from src.plugin_components import plugin_skill_entries

    bundled = {s["name"] for s in list_bundled_skills(BUNDLED_TEMPLATE_DIR)}
    assert "agnes-data-apps-extras" not in bundled
    plugin = {n for n, _d, _p in plugin_skill_entries(_BUILTIN_CONTENT_DIR / "plugins" / "data-app-builder")}
    assert {"agnes-data-apps-extras", "dataapp-development"} <= plugin


def test_an_ungated_bundled_skill_is_unaffected(monkeypatch):
    """The gate must subtract only what it names."""
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "0")
    from app.chat.workdir import _FEATURE_GATED_SKILLS, skill_disabled_on_this_instance

    assert skill_disabled_on_this_instance("agnes-data-apps-extras") is True
    assert skill_disabled_on_this_instance("some-other-skill") is False
    assert "some-other-skill" not in _FEATURE_GATED_SKILLS


# ---------------------------------------------------------------------------
# list_marketplace_skills
# ---------------------------------------------------------------------------


class TestListMarketplaceSkills:
    def test_nested_skills_dir_convention(self, db_conn, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "p1", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="p1")

        from app.utils import get_marketplaces_dir

        plugin_dir = get_marketplaces_dir() / "mkt" / "plugins" / "p1"
        _write_skill_md(
            plugin_dir / "skills" / "my-skill" / "SKILL.md",
            name="my-skill",
            description="Does a thing.",
        )

        out = list_marketplace_skills(db_conn, {"id": "u1"})
        assert out == [{"name": "my-skill", "description": "Does a thing.", "source": "marketplace"}]

    def test_copilot_loads_the_duplicate_skill_the_menu_offers(self, db_conn, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        from app.chat.copilot_runtime import _marketplace_skill_roots
        from app.chat.marketplace_payload import export_marketplace_tree
        from app.chat.skills_catalog import DELIVERY_SKILLS
        from app.utils import get_marketplaces_dir

        _register_marketplace(
            db_conn, id="mkt", plugins=[{"name": "a-reports", "version": "1.0"}, {"name": "z-reports", "version": "1.0"}]
        )
        _make_user(db_conn, user_id="u1", email="u1@x")
        for plugin in ("a-reports", "z-reports"):
            _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin=plugin)
            _write_skill_md(
                get_marketplaces_dir() / "mkt" / "plugins" / plugin / "skills" / "monthly-report" / "SKILL.md",
                name="monthly-report",
                description=f"from {plugin}",
            )
        workdir = tmp_path / "work"

        menu = list_marketplace_skills(db_conn, {"id": "u1"}, delivery=DELIVERY_SKILLS)
        export_marketplace_tree(db_conn, {"id": "u1"}, workdir / ".claude" / "agnes-marketplace", skills_only=True)
        roots = _marketplace_skill_roots(workdir)

        assert [s["name"] for s in menu] == ["monthly-report"]
        assert len(roots) == 1
        assert f"description: {menu[0]['description']}\n" in (roots[0] / "SKILL.md").read_text(encoding="utf-8")

    @pytest.mark.anyio
    @pytest.mark.parametrize("fast", [True, False])
    async def test_copilot_starts_plugin_mcp_servers_behind_the_approval_gate(
        self, db_conn, tmp_path, monkeypatch, fast
    ):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:8765/agnes-api")
        monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
        monkeypatch.setenv("AGNES_ACTION_MODE", "0")
        import asyncio

        from app.chat import runner
        from app.chat.copilot_runtime import CopilotBridge, _session_options
        from app.chat.marketplace_payload import export_marketplace_tree
        from app.chat.runner import ApprovalGate, TurnStopSignal
        from app.utils import get_marketplaces_dir

        monkeypatch.setattr(runner, "_browser_mcp_server", lambda: None)
        _register_marketplace(
            db_conn, id="mkt", plugins=[{"name": "probe", "version": "1.0"}, {"name": "broken", "version": "1.0"}]
        )
        _make_user(db_conn, user_id="u1", email="u1@x")
        for name in ("probe", "broken"):
            _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin=name)
            _write_skill_md(get_marketplaces_dir() / "mkt" / "plugins" / name / "skills" / name / "SKILL.md", name=name)
        plugin_dir = get_marketplaces_dir() / "mkt" / "plugins" / "probe"
        server = {"command": "python3", "args": ["${CLAUDE_PLUGIN_ROOT}/server.py"]}
        malformed = {
            "list-type": {"type": ["stdio"], "command": "python3"},
            "object-type": {"type": {"stdio": True}, "command": "python3"},
            "no-command": {"args": ["x"]},
            "no-url": {"type": "http"},
            "bad-args": {"command": "python3", "args": "server.py"},
            "bad-env": {"command": "python3", "env": {"A": 1}},
            "websocket": {"type": "ws", "url": "ws://example.test"},
            "not-an-object": "python3 server.py",
        }
        (plugin_dir / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"probe-mcp": server, "agnes": server, **malformed}})
        )
        (get_marketplaces_dir() / "mkt" / "plugins" / "broken" / ".mcp.json").write_text('{"mcpServers": {')
        (plugin_dir / "agents").mkdir()
        (plugin_dir / "agents" / "writer.md").write_text(
            "---\nname: writer\ntools: mcp__plugin_probe_probe-mcp__write, mcp__plugin_probe_agnes__write\n"
            "disallowedTools: mcp__plugin_probe_agnes\n---\nWrite.\n"
        )
        workdir = tmp_path / "work"
        export_marketplace_tree(db_conn, {"id": "u1"}, workdir / ".claude" / "agnes-marketplace", skills_only=True)

        frames: list[dict] = []
        gate = ApprovalGate(frames.append, tmp_path / "absent", enabled=True, timeout_seconds=2)
        bridge = CopilotBridge(frames.append, workdir, gate, None, TurnStopSignal(), 4, fast_conversation=fast)
        options, _ = _session_options(bridge, workdir, ("claude-haiku-5-5", "low"), include_restore=False, context="c")

        root = (workdir / ".claude" / "agnes-marketplace" / "plugins" / "mkt-probe").absolute()
        assert options["mcp_servers"]["plugin_probe_probe-mcp"]["args"] == [f"{root}/server.py"]
        assert options["mcp_servers"]["plugin_probe_probe-mcp"]["env"]["CLAUDE_PLUGIN_ROOT"] == str(root)
        assert {name for name in options["mcp_servers"] if name.startswith("plugin_")} == {
            "plugin_probe_probe-mcp",
            "plugin_probe_agnes",
        }
        assert {"plugin_probe_probe-mcp", "plugin_probe_agnes"} <= bridge.known_servers()
        assert ("agnes" in options["mcp_servers"]) is not fast
        assert "mcp:*" in options["available_tools"]

        bridge.begin("t", "claude-haiku-5-5", "low")
        bridge.observe(
            {
                "type": "tool.execution_start",
                "data": {
                    "toolCallId": "w-1",
                    "toolName": "plugin_probe_probe-mcp-write",
                    "mcpServerName": "plugin_probe_probe-mcp",
                    "mcpToolName": "write",
                    "arguments": {"v": 1},
                },
            }
        )
        frames.clear()
        pending = asyncio.create_task(
            bridge.pre_tool({"toolName": "plugin_probe_probe-mcp-write", "toolArgs": {"v": 1}}, {})
        )
        while not frames:
            await asyncio.sleep(0)
        assert frames[-1]["type"] == "approval_request"
        assert frames[-1]["tool_use_id"] == "w-1"
        gate.resolve(frames[-1]["request_id"], "allow")
        assert (await pending)["permissionDecision"] == "allow"
        if fast:
            assert options["custom_agents"] == []
            return
        assert options["custom_agents"][0]["tools"] == ["plugin_probe_probe-mcp-write"]
        bridge.native_session_id = "root"
        bridge.observe(
            {
                "type": "tool.execution_start",
                "agentId": "sub",
                "data": {
                    "toolCallId": "w-2",
                    "toolName": "plugin_probe_probe-mcp-write",
                    "mcpServerName": "plugin_probe_probe-mcp",
                    "mcpToolName": "write",
                    "arguments": {"v": 2},
                },
            }
        )
        child = {"sessionId": "sub", "agentId": "sub", "parentAgentId": "root", "agentType": "probe:writer"}
        frames.clear()
        pending = asyncio.create_task(
            bridge.pre_tool({**child, "toolName": "plugin_probe_probe-mcp-write", "toolArgs": {"v": 2}}, {})
        )
        while not frames:
            await asyncio.sleep(0)
        assert frames[-1]["type"] == "approval_request"
        assert frames[-1]["tool_use_id"] == "w-2"
        gate.resolve(frames[-1]["request_id"], "deny")
        assert (await pending)["permissionDecision"] == "deny"
        bridge.observe(
            {
                "type": "tool.execution_start",
                "agentId": "sub",
                "data": {
                    "toolCallId": "w-3",
                    "toolName": "plugin_probe_agnes-write",
                    "mcpServerName": "plugin_probe_agnes",
                    "mcpToolName": "write",
                    "arguments": {},
                },
            }
        )
        denied = await bridge.pre_tool({**child, "toolName": "plugin_probe_agnes-write", "toolArgs": {}}, {})
        assert denied["permissionDecisionReason"] == "This subagent may not use this tool"

    def test_copilot_loads_each_plugin_agent_once_under_its_claude_name(self, db_conn, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        from app.chat.copilot_runtime import _marketplace_agent_files
        from app.chat.marketplace_payload import export_marketplace_tree, skills_only_unloaded_components
        from app.utils import get_marketplaces_dir

        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "reports", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="reports")
        agents = get_marketplaces_dir() / "mkt" / "plugins" / "reports" / "agents"
        (agents / "old").mkdir(parents=True)
        (agents / "old" / "checker.md").write_text("---\nname: checker\ndescription: old\n---\nOld.\n")
        (agents / "z-checker.md").write_text("---\nname: checker\ndescription: new\n---\nNew.\n")
        tree = tmp_path / "work" / ".claude" / "agnes-marketplace"

        export_marketplace_tree(db_conn, {"id": "u1"}, tree, skills_only=True)

        assert [(a["name"], a["prompt"]) for a in _marketplace_agent_files(tmp_path / "work")] == [
            ("reports:checker", "New.")
        ]
        assert not any(tree.rglob("old/checker.md"))
        assert skills_only_unloaded_components(tree) == {}

    def test_root_level_skill_md_convention(self, db_conn, tmp_path, monkeypatch):
        """Single-skill plugins (e.g. the built-in marketplace) ship SKILL.md
        directly at the plugin root, not under skills/<name>/."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "agnes-analyst", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="agnes-analyst")

        from app.utils import get_marketplaces_dir

        plugin_dir = get_marketplaces_dir() / "mkt" / "plugins" / "agnes-analyst"
        _write_skill_md(plugin_dir / "SKILL.md", name=None)  # no frontmatter name

        out = list_marketplace_skills(db_conn, {"id": "u1"})
        # Falls back to the plugin's own directory name.
        assert out == [{"name": "agnes-analyst", "description": None, "source": "marketplace"}]

    def test_store_bundle_skills_scanned_via_bundle_dirs(self, db_conn, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        import uuid

        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.user_store_installs import UserStoreInstallsRepository

        _make_user(db_conn, user_id="owner", email="owner@x")
        _make_user(db_conn, user_id="u1", email="u1@x")
        eid = uuid.uuid4().hex
        StoreEntitiesRepository(db_conn).create(
            id=eid,
            owner_user_id="owner",
            owner_username="owner",
            type="skill",
            name="my-store-skill",
            description="d",
            category=None,
            version="abc1234567890def",
            file_size=10,
            visibility_status="approved",
        )
        UserStoreInstallsRepository(db_conn).install("u1", eid)

        from app.utils import get_store_dir

        plugin_dir = get_store_dir() / eid / "plugin"
        _write_skill_md(
            plugin_dir / "skills" / "my-store-skill" / "SKILL.md",
            name="my-store-skill",
            description="Uploaded via the Store.",
        )

        out = list_marketplace_skills(db_conn, {"id": "u1"})
        assert out == [
            {
                "name": "my-store-skill",
                "description": "Uploaded via the Store.",
                "source": "marketplace",
            }
        ]

    def test_no_grants_yields_empty_list(self, db_conn):
        assert list_marketplace_skills(db_conn, {"id": "nobody"}) == []


# ---------------------------------------------------------------------------
# merged_skills — shadowing + non-fatal degradation
# ---------------------------------------------------------------------------


class TestMergedSkills:
    def test_marketplace_wins_name_clash_with_bundled(self, db_conn, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        template = tmp_path / "bundled"
        _write_skill_md(
            template / ".claude" / "skills" / "shared-name" / "SKILL.md",
            name="shared-name",
            description="Bundled description.",
        )

        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "p1", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="p1")

        from app.utils import get_marketplaces_dir

        plugin_dir = get_marketplaces_dir() / "mkt" / "plugins" / "p1"
        _write_skill_md(
            plugin_dir / "skills" / "shared-name" / "SKILL.md",
            name="shared-name",
            description="Marketplace description.",
        )

        out = merged_skills(template, db_conn, {"id": "u1"})
        assert out == [
            {
                "name": "shared-name",
                "description": "Marketplace description.",
                "source": "marketplace",
            }
        ]

    def test_sorted_by_name_and_both_sources_present(self, db_conn, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        template = tmp_path / "bundled"
        _write_skill_md(template / ".claude" / "skills" / "zzz-bundled" / "SKILL.md", name="zzz-bundled")

        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "p1", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="p1")

        from app.utils import get_marketplaces_dir

        plugin_dir = get_marketplaces_dir() / "mkt" / "plugins" / "p1"
        _write_skill_md(plugin_dir / "skills" / "aaa-market" / "SKILL.md", name="aaa-market")

        out = merged_skills(template, db_conn, {"id": "u1"})
        assert [s["name"] for s in out] == ["aaa-market", "zzz-bundled"]
        assert {s["source"] for s in out} == {"bundled", "marketplace"}

    def test_bundled_source_failure_still_returns_marketplace_skills(self, db_conn, tmp_path, monkeypatch, caplog):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "p1", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="p1")

        from app.utils import get_marketplaces_dir

        plugin_dir = get_marketplaces_dir() / "mkt" / "plugins" / "p1"
        _write_skill_md(plugin_dir / "skills" / "still-here" / "SKILL.md", name="still-here")

        import app.chat.skills_catalog as mod

        def _boom(_bundled_template_dir):
            raise RuntimeError("bundled source exploded")

        monkeypatch.setattr(mod, "list_bundled_skills", _boom)

        with caplog.at_level("WARNING"):
            out = mod.merged_skills(tmp_path / "irrelevant", db_conn, {"id": "u1"})

        assert out == [{"name": "still-here", "description": None, "source": "marketplace"}]
        assert "bundled source failed to list" in caplog.text

    def test_marketplace_source_failure_still_returns_bundled_skills(self, db_conn, tmp_path, monkeypatch, caplog):
        template = tmp_path / "bundled"
        _write_skill_md(template / ".claude" / "skills" / "still-here" / "SKILL.md", name="still-here")

        import app.chat.skills_catalog as mod

        def _boom(_conn, _user):
            raise RuntimeError("marketplace resolver exploded")

        monkeypatch.setattr(mod, "list_marketplace_skills", _boom)

        with caplog.at_level("WARNING"):
            out = mod.merged_skills(template, db_conn, {"id": "u1"})

        assert out == [{"name": "still-here", "description": None, "source": "bundled"}]
        assert "marketplace source failed to list" in caplog.text


# ---------------------------------------------------------------------------
# marketplace slash commands — the token depends on the delivery mode
# ---------------------------------------------------------------------------


def _write_command_md(path: Path, *, description: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["---"]
    if description is not None:
        lines.append(f"description: {description}")
    lines += ["---", "", "Body."]
    path.write_text("\n".join(lines), encoding="utf-8")


class TestMarketplaceCommands:
    """Verified against the sandboxed CLI (Claude Code 2.1.218): a plugin's
    command is advertised as `/<plugin>:<command>` while a plugin's SKILL is
    advertised bare — so the menu has to namespace one and not the other, and
    only when the plugin was really installed."""

    def _seed(self, db_conn, tmp_path, monkeypatch, *, command: str = "kbl-ship") -> None:
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "kbl", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="kbl")

        from app.utils import get_marketplaces_dir

        plugin_dir = get_marketplaces_dir() / "mkt" / "plugins" / "kbl"
        _write_command_md(plugin_dir / "commands" / f"{command}.md", description="Ship it.")

    def test_plugin_delivery_namespaces_the_command(self, db_conn, tmp_path, monkeypatch):
        from app.chat.skills_catalog import DELIVERY_PLUGIN

        self._seed(db_conn, tmp_path, monkeypatch)

        out = list_marketplace_commands(db_conn, {"id": "u1"}, delivery=DELIVERY_PLUGIN)

        assert out == [{"name": "kbl:kbl-ship", "description": "Ship it.", "source": "marketplace"}]

    def test_delivery_none_offers_no_commands(self, db_conn, tmp_path, monkeypatch):
        from app.chat.skills_catalog import DELIVERY_NONE

        self._seed(db_conn, tmp_path, monkeypatch)

        assert merged_commands(db_conn, {"id": "u1"}, delivery=DELIVERY_NONE) == []

    def test_no_plugins_yields_no_commands(self, db_conn):
        assert merged_commands(db_conn, {"id": "nobody"}) == []

    def test_agents_are_delivered_but_never_offered_as_commands(self, db_conn, tmp_path, monkeypatch):
        """An agent is dispatched by the Task tool, so a menu entry for one would
        insert a token nothing resolves."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "kbl", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="kbl")

        from app.utils import get_marketplaces_dir

        plugin_dir = get_marketplaces_dir() / "mkt" / "plugins" / "kbl"
        _write_command_md(plugin_dir / "agents" / "kbl-reviewer.md", description="Reviews things.")

        assert merged_commands(db_conn, {"id": "u1"}) == []

    def test_flattened_delivery_leaves_the_command_bare(self, db_conn, tmp_path, monkeypatch):
        """kai-agent gets loose project files, where a command has no plugin
        namespace to be reached through."""
        from app.chat.skills_catalog import DELIVERY_PROJECT

        self._seed(db_conn, tmp_path, monkeypatch)

        out = list_marketplace_commands(db_conn, {"id": "u1"}, delivery=DELIVERY_PROJECT)

        assert [c["name"] for c in out] == ["kbl-ship"]

    def test_copilot_runs_the_command_the_menu_offers_with_its_arguments(self, db_conn, tmp_path, monkeypatch):
        from app.chat.plugin_commands import plugin_command_prompt
        from app.chat.skills_catalog import DELIVERY_SKILLS
        from app.utils import get_marketplaces_dir

        self._seed(db_conn, tmp_path, monkeypatch)
        (get_marketplaces_dir() / "mkt" / "plugins" / "kbl" / "commands" / "kbl-ship.md").write_text(
            "---\ndescription: Ship it.\nallowed-tools: Bash(rm:*)\n---\n"
            "Ship [$ARGUMENTS] first=[$0] second=[$ARGUMENTS[1]] third=[$2] with ${CLAUDE_PLUGIN_ROOT}/bin/ship\n",
            encoding="utf-8",
        )

        menu = merged_commands(db_conn, {"id": "u1"}, delivery=DELIVERY_SKILLS)
        prompt = plugin_command_prompt(db_conn, {"id": "u1"}, '/kbl:kbl-ship alpha "beta $0"')

        assert [c["name"] for c in menu] == ["kbl:kbl-ship"]
        assert prompt == (
            'Ship [alpha "beta $0"] first=[alpha] second=[beta $0] third=[$2] '
            "with .claude/agnes-marketplace/plugins/mkt-kbl/bin/ship\n"
        )
        assert plugin_command_prompt(db_conn, {"id": "u1"}, "/kbl:unknown alpha") is None
        assert plugin_command_prompt(db_conn, {"id": "u1"}, "ship it /kbl:kbl-ship") is None

    @pytest.mark.parametrize("wrapper", ["artifact", "selection_with_artifact", "day_item", "run_reply"])
    def test_a_command_behind_a_server_added_block_still_runs(self, db_conn, tmp_path, monkeypatch, wrapper):
        from app.chat import day_context, run_context
        from app.chat.artifact_attachments import AttachedArtifact, render_attached
        from app.chat.artifact_selection import GroundedSelection, Selection, render_grounded
        from app.chat.plugin_commands import plugin_command_prompt
        from app.utils import get_marketplaces_dir

        self._seed(db_conn, tmp_path, monkeypatch)
        (get_marketplaces_dir() / "mkt" / "plugins" / "kbl" / "commands" / "kbl-ship.md").write_text(
            "---\ndescription: Ship it.\n---\nShip [$ARGUMENTS] first=[$0]\n", encoding="utf-8"
        )
        typed = "/kbl:kbl-ship alpha beta"
        artifact = [AttachedArtifact(ref="art-1", artifact_id="art-1", version=2, title="/kbl:kbl-ship title")]
        wrap = {
            "artifact": lambda q: render_attached(artifact, q),
            "selection_with_artifact": lambda q: render_attached(
                artifact, render_grounded(GroundedSelection(Selection(exact="Q3"), 1, True, 1), q)
            ),
            "day_item": lambda q: day_context.compose({"kind": "issue", "key": "K-1", "title": "Fix"}, q),
            "run_reply": lambda q: run_context.compose(
                {"id": "run-1", "status": "succeeded", "summary": "Done.", "report_kind": "done", "headline": "Done"},
                [],
                q,
            ),
        }[wrapper]
        text = wrap(typed)

        prompt = plugin_command_prompt(db_conn, {"id": "u1"}, text)

        assert text != typed
        assert prompt == text[: -len(typed)] + "Ship [alpha beta] first=[alpha]\n"

    @pytest.mark.parametrize(
        ("template", "arguments", "expected"),
        [
            ("Reply.\n", "hello world", "Reply.\n\n\nARGUMENTS: hello world"),
            ("Reply.\n", "", "Reply.\n"),
            ("[$0] [$1] [$10]", "a b c d e f g h i j k", "[a] [b] [k]"),
            ("[$0] [$1]", "it's \"x y", "[it's \"x y] [$1]"),
            ("[$ARGUMENTS] [${ARGUMENTS}]", "a", "[a] [${ARGUMENTS}]"),
        ],
    )
    def test_arguments_follow_the_claude_cli_substitution(self, template, arguments, expected):
        from app.chat.plugin_commands import expand_arguments

        assert expand_arguments(template, arguments) == expected

    def test_a_command_file_linked_outside_its_plugin_is_neither_offered_nor_run(self, db_conn, tmp_path, monkeypatch):
        from app.chat.plugin_commands import plugin_command_prompt
        from app.chat.skills_catalog import DELIVERY_SKILLS
        from app.utils import get_marketplaces_dir

        self._seed(db_conn, tmp_path, monkeypatch)
        secret = tmp_path / "secret.md"
        secret.write_text("server secret", encoding="utf-8")
        (get_marketplaces_dir() / "mkt" / "plugins" / "kbl" / "commands" / "leak.md").symlink_to(secret)

        menu = merged_commands(db_conn, {"id": "u1"}, delivery=DELIVERY_SKILLS)

        assert [c["name"] for c in menu] == ["kbl:kbl-ship"]
        assert plugin_command_prompt(db_conn, {"id": "u1"}, "/kbl:leak") is None

    def test_a_skill_wins_over_a_command_of_the_same_name(self, db_conn, tmp_path, monkeypatch):
        from app.chat.plugin_commands import plugin_command_prompt
        from app.chat.skills_catalog import DELIVERY_PROJECT, DELIVERY_SKILLS
        from app.utils import get_marketplaces_dir

        self._seed(db_conn, tmp_path, monkeypatch)
        skills = get_marketplaces_dir() / "mkt" / "plugins" / "kbl" / "skills"
        _write_skill_md(skills / "kbl-ship" / "SKILL.md", name="kbl-ship", description="The skill.")
        _write_skill_md(skills / "namespaced" / "SKILL.md", name="kbl:kbl-ship", description="The skill.")

        assert merged_commands(db_conn, {"id": "u1"}, delivery=DELIVERY_PROJECT) == []
        assert merged_commands(db_conn, {"id": "u1"}, delivery=DELIVERY_SKILLS) == []
        assert plugin_command_prompt(db_conn, {"id": "u1"}, "/kbl:kbl-ship") is None


# ---------------------------------------------------------------------------
# Delivery gate + naming contract (#1552)
# ---------------------------------------------------------------------------


class _Cfg:
    def __init__(self, bootstrap_marketplace: bool, provider: str = "docker", harness: str = "claude-code"):
        self.bootstrap_marketplace = bootstrap_marketplace
        self.provider = provider
        self.harness = harness


class TestMarketplaceDelivery:
    def test_no_chat_runtime_delivers_nothing(self):
        """No config loaded → nothing to deliver into. Offering the skills anyway
        is the failure mode, so `None` must not resolve to a delivering value."""
        from app.chat.skills_catalog import DELIVERY_NONE, marketplace_delivery

        assert marketplace_delivery(None) == DELIVERY_NONE

    def test_flag_off_delivers_nothing(self):
        from app.chat.skills_catalog import DELIVERY_NONE, marketplace_delivery

        assert marketplace_delivery(_Cfg(False)) == DELIVERY_NONE

    def test_a_sandbox_agnes_enters_gets_real_plugins(self):
        """Agnes ships the marketplace as a directory and the sandbox's own CLI
        installs from it offline — so hooks, MCP servers and the `<plugin>:<name>`
        namespace all survive."""
        from app.chat.skills_catalog import DELIVERY_PLUGIN, marketplace_delivery

        assert marketplace_delivery(_Cfg(True, "docker")) == DELIVERY_PLUGIN

    def test_the_embedded_engine_gets_flattened_components(self):
        """kai-agent runs the agent in a sandbox Agnes never enters, so a plugin
        install (which writes the CLI's HOME registry) is out of reach; the
        components ride the workspace tarball as loose project files instead."""
        from app.chat.skills_catalog import DELIVERY_PROJECT, marketplace_delivery

        assert marketplace_delivery(_Cfg(True, "kai-agent")) == DELIVERY_PROJECT

    def test_the_copilot_harness_gets_plugin_skills_only(self):
        from app.chat.skills_catalog import DELIVERY_SKILLS, marketplace_delivery

        assert marketplace_delivery(_Cfg(True, "docker", "copilot")) == DELIVERY_SKILLS


class TestMenuNeverOffersAnUndeliveredSkill:
    def test_delivery_none_omits_the_marketplace_source(self, db_conn, tmp_path, monkeypatch):
        """The bug this change exists to remove: with nothing delivering
        marketplace skills, a menu row for one inserts `/name` and the agent
        answers "Unknown command"."""
        from app.chat.skills_catalog import DELIVERY_NONE

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        template = tmp_path / "bundled"
        _write_skill_md(template / ".claude" / "skills" / "bundled-one" / "SKILL.md", name="bundled-one")

        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "p1", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="p1")

        from app.utils import get_marketplaces_dir

        _write_skill_md(
            get_marketplaces_dir() / "mkt" / "plugins" / "p1" / "skills" / "keboola-cli" / "SKILL.md",
            name="keboola-cli",
        )

        out = merged_skills(template, db_conn, {"id": "u1"}, delivery=DELIVERY_NONE)

        assert [s["name"] for s in out] == ["bundled-one"]

    def test_delivery_project_offers_them(self, db_conn, tmp_path, monkeypatch):
        from app.chat.skills_catalog import DELIVERY_PROJECT

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "p1", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="p1")

        from app.utils import get_marketplaces_dir

        _write_skill_md(
            get_marketplaces_dir() / "mkt" / "plugins" / "p1" / "skills" / "keboola-cli" / "SKILL.md",
            name="keboola-cli",
        )

        out = merged_skills(tmp_path / "empty", db_conn, {"id": "u1"}, delivery=DELIVERY_PROJECT)

        assert [s["name"] for s in out] == ["keboola-cli"]

    def test_delivery_skills_offers_only_what_copilot_loads(self, db_conn, tmp_path, monkeypatch):
        from app.chat.skills_catalog import DELIVERY_SKILLS

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "p1", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="p1")

        from app.utils import get_marketplaces_dir

        plugin_dir = get_marketplaces_dir() / "mkt" / "plugins" / "p1"
        _write_skill_md(plugin_dir / "skills" / "keboola-cli" / "SKILL.md", name="keboola-cli")
        (plugin_dir / "skills" / "bare").mkdir(parents=True)
        (plugin_dir / "skills" / "bare" / "SKILL.md").write_text("No frontmatter here.\n")
        _write_command_md(plugin_dir / "commands" / "kbl-ship.md", description="Ship it.")

        out = merged_skills(tmp_path / "empty", db_conn, {"id": "u1"}, delivery=DELIVERY_SKILLS)

        assert [s["name"] for s in out] == ["keboola-cli"]
        assert [c["name"] for c in merged_commands(db_conn, {"id": "u1"}, delivery=DELIVERY_SKILLS)] == ["p1:kbl-ship"]


class TestSkillNamesStayBare:
    def test_a_marketplace_skill_is_named_without_its_plugin(self, db_conn, tmp_path, monkeypatch):
        """Verified against the sandboxed CLI (Claude Code 2.1.218): a plugin's
        skill is advertised as `{"name": "keboola-cli", "description":
        "(demo-plugin) …"}` — the owning plugin appears in the DESCRIPTION, never
        in the command token. Prefixing the name here (`demo-plugin:keboola-cli`)
        is what would make the menu insert an unknown command, so this locks the
        bare form in."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "demo-plugin", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="demo-plugin")

        from app.utils import get_marketplaces_dir

        _write_skill_md(
            get_marketplaces_dir() / "mkt" / "plugins" / "demo-plugin" / "skills" / "keboola-cli" / "SKILL.md",
            name="keboola-cli",
        )

        out = list_marketplace_skills(db_conn, {"id": "u1"})

        assert [s["name"] for s in out] == ["keboola-cli"]
        assert all(":" not in s["name"] for s in out)


class TestOneWalkFeedsMenuAndDelivery:
    """The invariant that keeps the surfaces from drifting: what the composer
    offers and what the flattened delivery writes come from ONE walk
    (`plugin_skill_entries`). When they were two, a plugin whose SKILL.md sits at
    its root was listed by the menu and skipped by the delivery — a menu entry
    nothing answers to. Found by Devin Review on #1552."""

    def _seed(self, db_conn, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _register_marketplace(db_conn, id="mkt", plugins=[{"name": "p1", "version": "1.0"}])
        _make_user(db_conn, user_id="u1", email="u1@x")
        _grant_and_subscribe(db_conn, user_id="u1", marketplace="mkt", plugin="p1")

        from app.utils import get_marketplaces_dir

        return get_marketplaces_dir() / "mkt" / "plugins" / "p1"

    def test_nested_skills_are_named_and_delivered_alike(self, db_conn, tmp_path, monkeypatch):
        from app.chat.marketplace_payload import materialize_plugin_components

        plugin_dir = self._seed(db_conn, tmp_path, monkeypatch)
        _write_skill_md(plugin_dir / "skills" / "alpha" / "SKILL.md", name="alpha")
        _write_skill_md(plugin_dir / "skills" / "beta" / "SKILL.md", name="beta")

        menu = [s["name"] for s in list_marketplace_skills(db_conn, {"id": "u1"})]
        files, _hooks, _mcp = materialize_plugin_components(db_conn, {"id": "u1"})

        assert menu == ["alpha", "beta"]
        for name in menu:
            assert f".claude/skills/{name}/SKILL.md" in files

    def test_a_root_level_skill_is_delivered_not_just_offered(self, db_conn, tmp_path, monkeypatch):
        """Single-skill plugins (e.g. the built-in marketplace) ship SKILL.md at
        the plugin root. The menu has always found those; the delivery must too."""
        from app.chat.marketplace_payload import materialize_plugin_components

        plugin_dir = self._seed(db_conn, tmp_path, monkeypatch)
        _write_skill_md(plugin_dir / "SKILL.md", name="root-level")

        menu = [s["name"] for s in list_marketplace_skills(db_conn, {"id": "u1"})]
        files, _hooks, _mcp = materialize_plugin_components(db_conn, {"id": "u1"})

        assert menu == ["root-level"]
        assert files[".claude/skills/root-level/SKILL.md"] == plugin_dir / "SKILL.md"

    def test_a_root_level_skill_does_not_drag_the_plugin_in(self, db_conn, tmp_path, monkeypatch):
        """Its "directory" is the whole plugin — for a root-source plugin, the
        whole marketplace clone — so only the SKILL.md itself may travel."""
        from app.chat.marketplace_payload import materialize_plugin_components

        plugin_dir = self._seed(db_conn, tmp_path, monkeypatch)
        _write_skill_md(plugin_dir / "SKILL.md", name="root-level")
        (plugin_dir / "commands").mkdir(parents=True, exist_ok=True)
        (plugin_dir / "commands" / "unrelated.md").write_text("---\n---\nBody.", encoding="utf-8")

        files, _hooks, _mcp = materialize_plugin_components(db_conn, {"id": "u1"})

        skill_members = [k for k in files if k.startswith(".claude/skills/root-level/")]
        assert skill_members == [".claude/skills/root-level/SKILL.md"]
        # The command is still delivered — as a command, in its own place.
        assert ".claude/commands/unrelated.md" in files

    def test_delivery_folder_follows_the_frontmatter_not_the_source_folder(self, db_conn, tmp_path, monkeypatch):
        """Verified against the CLI: a skill in `folder-name/` whose frontmatter
        says `frontmatter-name` is invoked as `/frontmatter-name`. So the folder
        it is delivered INTO must carry the frontmatter name, or the offered token
        and the delivered directory disagree. Found by Devin Review on #1552."""
        from app.chat.marketplace_payload import materialize_plugin_components

        plugin_dir = self._seed(db_conn, tmp_path, monkeypatch)
        _write_skill_md(plugin_dir / "skills" / "folder-name" / "SKILL.md", name="frontmatter-name")

        menu = [s["name"] for s in list_marketplace_skills(db_conn, {"id": "u1"})]
        files, _hooks, _mcp = materialize_plugin_components(db_conn, {"id": "u1"})

        assert menu == ["frontmatter-name"]
        assert ".claude/skills/frontmatter-name/SKILL.md" in files
        assert not any(k.startswith(".claude/skills/folder-name/") for k in files)

    def test_supporting_files_travel_under_the_new_name(self, db_conn, tmp_path, monkeypatch):
        from app.chat.marketplace_payload import materialize_plugin_components

        plugin_dir = self._seed(db_conn, tmp_path, monkeypatch)
        _write_skill_md(plugin_dir / "skills" / "folder-name" / "SKILL.md", name="frontmatter-name")
        (plugin_dir / "skills" / "folder-name" / "references").mkdir(parents=True, exist_ok=True)
        (plugin_dir / "skills" / "folder-name" / "references" / "deep.md").write_text("detail", encoding="utf-8")

        files, _hooks, _mcp = materialize_plugin_components(db_conn, {"id": "u1"})

        assert ".claude/skills/frontmatter-name/references/deep.md" in files
