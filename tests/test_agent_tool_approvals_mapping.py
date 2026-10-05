"""Unattended tool approvals — mapping a sandbox-facing tool name back to
the grant keys an owner could have approved (§B of
docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).

What is pinned here is the refusal side as much as the match: an approval
skips a card nobody can answer, so a name that could mean two different
tools must mean neither.
"""

from __future__ import annotations

import pytest

from app.chat import tool_approvals as ta
from src.repositories import RequiresPostgresBackend

_TOOLS = [
    {
        "tool_id": "t_gh_pr",
        "source_id": "src_gh",
        "source_name": "github",
        "exposed_name": "create_pr",
        "mutating": True,
    },
    {
        "tool_id": "t_gh_search",
        "source_id": "src_gh",
        "source_name": "github",
        "exposed_name": "search",
        "mutating": False,
    },
    {
        "tool_id": "t_lin_search",
        "source_id": "src_lin",
        "source_name": "linear",
        "exposed_name": "search",
        "mutating": False,
    },
    {
        "tool_id": "t_lin_comment",
        "source_id": "src_lin",
        "source_name": "linear",
        "exposed_name": "comment_create",
        "mutating": True,
    },
]


@pytest.fixture(autouse=True)
def _index(monkeypatch):
    monkeypatch.setattr(ta, "_passthrough_index", lambda: list(_TOOLS))


class TestNativeRunnerNames:
    def test_a_native_passthrough_name_maps_to_its_tool_and_source(self):
        assert ta.tool_approval_keys_for_frame("mcp__agnes__github.create_pr", "ag_1") == [
            "tool:t_gh_pr",
            "source:src_gh",
        ]

    def test_a_native_foundation_name_maps_to_its_agnes_key(self):
        assert ta.tool_approval_keys_for_frame("mcp__agnes__report_issue", "ag_1") == ["agnes:report_issue"]

    def test_a_read_only_foundation_tool_is_never_a_candidate(self):
        # It never raises a card in the first place; an approval for it would
        # be a key that means nothing.
        assert ta.tool_approval_keys_for_frame("mcp__agnes__catalog", "ag_1") == []

    def test_the_native_runner_never_matches_on_a_bare_segment(self):
        # Native passthrough names are always `<source>.<exposed>`; a bare
        # `search` under the agnes server is not a passthrough tool.
        assert ta.tool_approval_keys_for_frame("mcp__agnes__create_pr", "ag_1") == []

    def test_another_server_is_not_agnes_on_the_native_runner(self):
        # A plugin's MCP server exposing a same-named tool must not inherit
        # an approval meant for the Agnes tool.
        assert ta.tool_approval_keys_for_frame("mcp__otherserver__report_issue", "ag_1") == []
        assert ta.tool_approval_keys_for_frame("mcp__otherserver__github.create_pr", "ag_1") == []


class TestEngineNames:
    def test_the_host_server_matches_a_unique_exposed_name(self):
        assert ta.tool_approval_keys_for_frame("mcp__host__create_pr", "ag_1", engine=True) == [
            "tool:t_gh_pr",
            "source:src_gh",
        ]

    def test_an_ambiguous_exposed_name_is_refused(self):
        # github.search and linear.search both expose `search` raw.
        assert ta.tool_approval_keys_for_frame("mcp__host__search", "ag_1", engine=True) == []

    def test_a_foundation_tool_is_matched_on_the_host_server(self):
        assert ta.tool_approval_keys_for_frame("mcp__host__report_issue", "ag_1", engine=True) == ["agnes:report_issue"]

    def test_a_name_that_is_both_foundation_and_passthrough_is_refused(self, monkeypatch):
        clash = dict(_TOOLS[0], tool_id="t_clash", exposed_name="report_issue")
        monkeypatch.setattr(ta, "_passthrough_index", lambda: [*_TOOLS, clash])
        assert ta.tool_approval_keys_for_frame("mcp__host__report_issue", "ag_1", engine=True) == []

    @pytest.mark.parametrize(
        "name",
        ["mcp__plugin__create_pr", "mcp__keboola__create_pr", "mcp__cmcp__report_issue", "mcp__agnes__create_pr"],
    )
    def test_a_same_named_tool_on_another_server_inherits_nothing(self, name):
        # Only the engine's `host` server is Agnes; a plugin's or the
        # engine's own server exposing the same tool name gets no approval.
        assert ta.tool_approval_keys_for_frame(name, "ag_1", engine=True) == []


class TestNeverApprovable:
    @pytest.mark.parametrize("name", ["Bash", "ExitPlanMode", "AskUserQuestion", "", "mcp__", "mcp__agnes__"])
    def test_builtins_and_malformed_names_have_no_keys(self, name):
        assert ta.tool_approval_keys_for_frame(name, "ag_1") == []
        assert ta.tool_approval_keys_for_frame(name, "ag_1", engine=True) == []

    def test_no_agent_means_no_keys(self):
        assert ta.tool_approval_keys_for_frame("mcp__agnes__github.create_pr", None) == []


class TestApprovedGrantKey:
    def test_returns_the_most_specific_approved_key(self, monkeypatch):
        monkeypatch.setattr(ta, "_approved_keys", lambda agent_id: {"source:src_gh", "tool:t_gh_pr"})
        assert ta.approved_grant_key_for_frame("mcp__agnes__github.create_pr", "ag_1") == "tool:t_gh_pr"

    def test_a_source_approval_covers_its_tools(self, monkeypatch):
        monkeypatch.setattr(ta, "_approved_keys", lambda agent_id: {"source:src_lin"})
        assert ta.approved_grant_key_for_frame("mcp__agnes__linear.comment_create", "ag_1") == "source:src_lin"
        assert ta.approved_grant_key_for_frame("mcp__agnes__github.create_pr", "ag_1") is None

    def test_no_approvals_short_circuits_before_any_tool_lookup(self, monkeypatch):
        monkeypatch.setattr(ta, "_approved_keys", lambda agent_id: set())

        def _boom():
            raise AssertionError("tool registry read for an agent with no approvals")

        monkeypatch.setattr(ta, "_passthrough_index", _boom)
        assert ta.approved_grant_key_for_frame("mcp__agnes__github.create_pr", "ag_1") is None

    def test_duckdb_backend_is_silently_no_approval(self, monkeypatch):
        def _raise(agent_id):
            raise RequiresPostgresBackend("agent_tool_approvals")

        monkeypatch.setattr(ta, "_approved_keys", _raise)
        assert ta.approved_grant_key_for_frame("mcp__agnes__github.create_pr", "ag_1") is None

    def test_any_lookup_failure_is_no_approval_never_a_crash(self, monkeypatch):
        monkeypatch.setattr(ta, "_approved_keys", lambda agent_id: {"tool:t_gh_pr"})

        def _boom():
            raise RuntimeError("db down")

        monkeypatch.setattr(ta, "_passthrough_index", _boom)
        assert ta.approved_grant_key_for_frame("mcp__agnes__github.create_pr", "ag_1") is None


class TestGrantKeyGrammar:
    @pytest.mark.parametrize(
        "key,expected",
        [
            ("tool:abc", ("tool", "abc")),
            ("source:s1", ("source", "s1")),
            ("agnes:report_issue", ("agnes", "report_issue")),
        ],
    )
    def test_valid_keys_parse(self, key, expected):
        assert ta.parse_grant_key(key) == expected

    @pytest.mark.parametrize("key", ["", "tool:", "grant:x", "tool", "source: x", "x" * 300, 5, None])
    def test_invalid_keys_are_refused(self, key):
        assert ta.parse_grant_key(key) is None


class TestApprovableSetIsPerRuntime:
    """Each runtime exposes a different Agnes surface, so only a tool that can
    actually ask on that runtime is approvable there — anything else would be
    a stored approval that means nothing."""

    def test_native_is_exactly_the_stdio_servers_write_tools(self):
        from app.chat.runner import _READ_ONLY_AGNES_MCP_TOOLS
        from cli.mcp import server as stdio_server

        stdio = {t.name for t in stdio_server.mcp._tool_manager.list_tools()}
        assert ta.approvable_agnes_tool_names(False) == frozenset(stdio - _READ_ONLY_AGNES_MCP_TOOLS)

    def test_engine_is_exactly_the_foundation_tools_without_a_read_only_hint(self):
        from app.api import mcp_http

        tools = mcp_http.mcp._tool_manager.list_tools()
        write = {t.name for t in tools if not (t.annotations and t.annotations.read_only_hint)}
        assert ta.approvable_agnes_tool_names(True) <= write
        assert "whoami" not in ta.approvable_agnes_tool_names(True)  # read-only on that surface

    def test_a_tool_only_the_http_surface_has_is_not_approvable_on_the_native_runner(self):
        # `store_rate` is a write tool of the HTTP foundation surface; the
        # native sandbox's closed stdio server has no such tool.
        assert "store_rate" in ta.approvable_agnes_tool_names(True)
        assert "store_rate" not in ta.approvable_agnes_tool_names(False)
        assert ta.tool_approval_keys_for_frame("mcp__agnes__store_rate", "ag_1") == []
        assert ta.tool_approval_keys_for_frame("mcp__host__store_rate", "ag_1", engine=True) == ["agnes:store_rate"]

    def test_an_unenumerable_surface_approves_nothing(self, monkeypatch):
        ta.approvable_agnes_tool_names.cache_clear()
        monkeypatch.setattr(ta, "_write_tool_names", lambda server: (_ for _ in ()).throw(RuntimeError("boom")))
        try:
            assert ta.approvable_agnes_tool_names(True) == frozenset()
        finally:
            ta.approvable_agnes_tool_names.cache_clear()
