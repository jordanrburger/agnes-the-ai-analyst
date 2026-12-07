"""Both MCP transports must expose the same foundation tools.

Root cause of the drift this guards against: mcp_streamable.py hand-duplicated
6 of the 24 foundation tools defined in mcp_http.py, so a remote OAuth
connector (streamable transport) silently lost knowledge_search,
collections_*, skills, chat_skills, stack_*, store_*, and admin tools. Both
transports now register from the shared `app.api.mcp.foundation_tools` module.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest


def _tool_names(mcp) -> set[str]:
    return {t.name for t in asyncio.run(mcp.list_tools())}


def test_sse_exposes_all_foundation_tools():
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    assert set(FOUNDATION_TOOL_NAMES) <= _tool_names(mcp_http.mcp)


def test_streamable_exposes_all_foundation_tools():
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
    from app.api.mcp_streamable import _make_streamable_app

    mcp = _make_streamable_app().state.mcp_streamable_instance

    assert set(FOUNDATION_TOOL_NAMES) <= _tool_names(mcp)


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("glossary_search", id="glossary_search"),
        pytest.param("semantic_model_search", id="semantic_model_search"),
        pytest.param("semantic_model_get", id="semantic_model_get"),
        pytest.param("validate_semantic_query", id="validate_semantic_query"),
        pytest.param("get_semantic_context", id="get_semantic_context"),
        pytest.param("get_semantic_schema", id="get_semantic_schema"),
        pytest.param("flag_semantic_issue", id="flag_semantic_issue"),
        pytest.param("semantic_feedback_list", id="semantic_feedback_list"),
        pytest.param("semantic_feedback_resolve", id="semantic_feedback_resolve"),
        pytest.param("semantic_mutes_list", id="semantic_mutes_list"),
        pytest.param("mute_semantic_check", id="mute_semantic_check"),
        pytest.param("unmute_semantic_check", id="unmute_semantic_check"),
    ],
)
def test_the_semantic_and_glossary_tools_are_foundation_tools(name):
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    assert name in FOUNDATION_TOOL_NAMES


def test_metric_registry_tools_are_foundation_tools():
    """`metric_definitions` had no agent surface at all: 134 foundation tools
    and not one over the metric registry. The chat sandbox on the `kai-agent`
    provider ships no `agnes` binary, so `agnes catalog --metrics` was not a
    fallback either — it could not read a canonical definition before writing
    metric SQL.

    Foundation surface ONLY, deliberately: both are plain HTTP self-calls
    with nothing that needs a local process, which is exactly what
    `test_stdio_tool_set_is_exactly_the_documented_set` reserves the stdio
    surface for. Every stdio caller (an analyst's laptop, the `docker` chat
    provider) has the `agnes` binary and reads the same registry through
    `agnes catalog --metrics`.
    """
    import cli.mcp.server as stdio
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    for name in ("metrics_list", "metric_get"):
        assert name in FOUNDATION_TOOL_NAMES, f"{name} missing from the HTTP foundation surface"
        assert not hasattr(stdio, name), f"{name} must not join the closed stdio set"


def test_brain_score_tools_are_read_only_foundation_tools():
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES, FOUNDATION_TOOL_NAMES

    names = ("brain_score_sets_list", "brain_score_run_show", "brain_score_compare")
    tools = _tools_by_name(mcp_http.mcp)
    for name in names:
        assert name in FOUNDATION_TOOL_NAMES and name in ADMIN_TOOL_NAMES
        assert tools[name].annotations.read_only_hint is True
    assert not {"brain_score_run_start", "brain_score_run_cancel"} & set(FOUNDATION_TOOL_NAMES)


def test_metric_registry_tools_are_declared_read_only():
    """Both are GETs. The flag is load-bearing on the chat surface: a tool
    without `readOnlyHint` raises an approval card, and a card in front of
    "look up the definition before you write the SQL" is what makes an agent
    skip the lookup."""
    from app.api import mcp_http

    for name in ("metrics_list", "metric_get"):
        assert _tools_by_name(mcp_http.mcp)[name].annotations.read_only_hint is True


def test_mute_semantic_check_is_declared_a_write():
    """It silences a warning. A read-only hint would let a client auto-approve
    it — an agent quietly muting the check that names its own gap is precisely
    the failure this feature is designed against."""
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http

    for name in ("mute_semantic_check", "unmute_semantic_check"):
        assert _tools_by_name(mcp_http.mcp)[name].annotations.read_only_hint is False


def test_flag_semantic_issue_is_declared_a_write():
    """It stores a row. A read-only hint would let a client auto-approve it,
    which is how a "helpful" agent files reports nobody asked for."""
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http

    ann = _tools_by_name(mcp_http.mcp)["flag_semantic_issue"].annotations
    assert ann.read_only_hint is False


def test_semantic_admin_families_are_foundation_tools():
    """Sources, detach/reattach and package links (#1707).

    REST and CLI carried all three; MCP carried none, and no standing
    exemption covered them — CONTRIBUTING.md's are credential-provisioning
    writes and security-posture diagnostics. Configuring where documents come
    from is admin-gated, not MCP-exempt: the tools mirror the same endpoints,
    so the same admin PAT is what decides.
    """
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    for name in (
        "semantic_source_add",
        "semantic_source_list",
        "semantic_source_sync",
        "semantic_source_remove",
        "semantic_model_detach",
        "semantic_model_reattach",
        "semantic_model_link_package",
        "semantic_model_unlink_package",
    ):
        assert name in FOUNDATION_TOOL_NAMES


def test_the_irreversible_semantic_admin_tools_are_declared_destructive():
    """Removing a source and detaching a model are not "edits".

    A client that auto-approves anything not flagged destructive would let an
    agent drop a sync source, or take a model off the sync path, without the
    user being asked. Re-attaching is the same class of act from the other
    side: it hands the model back to the importer, which overwrites whatever
    was edited locally at the next run.
    """
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http

    tools = _tools_by_name(mcp_http.mcp)
    for name in ("semantic_source_remove", "semantic_model_detach", "semantic_model_reattach"):
        ann = tools[name].annotations
        assert ann.read_only_hint is False, f"{name} writes state"
        assert ann.destructive_hint is True, f"{name} must be flagged destructive"


def test_agent_job_files_tools_are_foundation_tools():
    """An agent run's generated output files (TEAG-234) — the job_id-scoped
    counterpart to `agent_job_get`, on the same two foundation transports."""
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    for name in (
        "agent_job_files",
        "agent_job_file_download",
        "agent_session_files",
        "agent_session_file_download",
    ):
        assert name in FOUNDATION_TOOL_NAMES


def test_activity_tool_is_a_foundation_tool():
    """Unified Activity Center timeline (E3 slice 2) — CLI/REST/web had no
    MCP counterpart before this."""
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    assert "activity" in FOUNDATION_TOOL_NAMES


def test_data_apps_tools_are_foundation_tools():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    for name in ("data_apps_list", "data_app_get", "data_app_deploy", "data_app_logs"):
        assert name in FOUNDATION_TOOL_NAMES


def test_data_apps_draft_tools_are_foundation_tools():
    """Wave 3B draft/credential MCP tools (Task 8)."""
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    for name in ("data_app_create_draft", "data_app_delete_draft", "data_app_git_credential"):
        assert name in FOUNDATION_TOOL_NAMES


def test_data_apps_preview_tools_are_foundation_tools():
    """Wave 3C in-chat preview loop MCP tools (Task 4) — chat-surface-only,
    no REST/CLI analogue."""
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    for name in (
        "agnes_data_app_preview",
        "agnes_data_app_refresh",
        "agnes_data_app_close",
        "agnes_data_app_credentials",
    ):
        assert name in FOUNDATION_TOOL_NAMES


def test_data_apps_sharing_tools_are_foundation_tools():
    """Owner-scoped sharing + data-identity for the `data_app` resource type
    (TCRD-291)."""
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    for name in (
        "data_app_share_get",
        "data_app_share",
        "data_app_collaborators",
        "data_app_collaborator_add",
        "data_app_collaborator_remove",
        "data_app_set_data_identity",
        "data_app_set_data_package_ids",
    ):
        assert name in FOUNDATION_TOOL_NAMES


def test_data_app_tool_names_is_subset_of_foundation():
    """The data-app family constant may not drift from the foundation list."""
    from app.api.mcp.foundation_tools import (
        DATA_APP_TOOL_NAMES,
        FOUNDATION_TOOL_NAMES,
    )

    assert set(DATA_APP_TOOL_NAMES) <= set(FOUNDATION_TOOL_NAMES)


def test_stdio_server_exposes_data_app_family():
    """The CLI stdio ``agnes mcp`` server (cli/mcp/server.py) — the surface the
    in-chat authoring agent connects through — must expose the whole data-app
    family, or the chat agent can neither author/deploy nor emit the
    ``data_app_preview`` render frame (the wave-3C in-chat preview pane).

    The two HTTP foundation transports are covered above; the stdio server is a
    separately hand-maintained curated subset, so it needs its own guard.
    """
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api.mcp.foundation_tools import DATA_APP_TOOL_NAMES
    from cli.mcp import server as stdio_server

    assert set(DATA_APP_TOOL_NAMES) <= _tool_names(stdio_server.mcp)


# --- The stdio surface is closed (#1707 Block 6, decision 8) ---------------
#
# The stdio server is INTERNAL: the hosted chat sandbox spawns it per session
# and `agnes global enable` wires it into Claude Code. It is not a supported
# end-user surface and its tool set does not grow — anything agent-facing that
# is not filesystem-bound belongs on the HTTP foundation surface, which every
# transport (SSE, streamable, chat) already shares.
#
# This constant is the whole set, written out. A `<=` subset assertion (which
# is all this file used to have for stdio) cannot notice a tool being ADDED,
# and an intersection-based comparison cannot notice one being added to a
# family that is absent from the other side — which is exactly how the
# semantic-tool question below went unguarded.

STDIO_TOOL_NAMES = frozenset(
    {
        # Catalog / data reads
        "artifact_create_from_file",
        "artifact_update_from_file",
        "catalog",
        "schema",
        "describe",
        "query",
        "query_local",
        "pull",
        "server_info",
        "tool_docs",
        "snapshot_create",
        "snapshot_list",
        "snapshot_drop",
        "disk_info",
        "skills_show",
        # Knowledge + collections
        "knowledge_search",
        "collections_list",
        "collections_search",
        "collections_document_counts",
        "collections_exhaustive_query",
        "collections_prepare_calculation",
        "collections_reingest",
        "collection_get",
        "collection_file_read",
        "chat_upload_file",
        # Issue reports (step 1) — same four any-caller tools as the HTTP
        # foundation surface; the admin trio (issue_queue_list/issue_reply/
        # issue_resolve) stays HTTP-only.
        "report_issue",
        "list_my_issues",
        "get_issue",
        "issue_comment",
        # Data apps: authoring, deploy, and the in-chat preview loop
        "data_apps_list",
        "data_app_get",
        "data_app_create",
        "data_app_create_draft",
        "data_app_delete_draft",
        "data_app_publish_draft",
        "data_app_deploy",
        "data_app_git_credential",
        "data_app_logs",
        "data_app_usage",
        "data_app_query_cost",
        "data_app_views_list",
        "data_app_view_read",
        "data_app_action_call",
        "data_app_ui_command",
        "data_app_action_read",
        "data_app_ui_step",
        "data_app_agent_info",
        "data_app_agent_access_set",
        "data_app_notify",
        "data_app_notification_close",
        "data_app_agent_access_sync",
        "data_app_set_description",
        "data_app_share_get",
        "data_app_share",
        "data_app_collaborators",
        "data_app_collaborator_add",
        "data_app_collaborator_remove",
        "data_app_label",
        "data_app_alerts",
        "data_app_alerts_set",
        "data_app_alert_slack_channel_add",
        "data_app_alert_slack_channel_remove",
        "data_app_alert_webhook_add",
        "data_app_alert_webhook_remove",
        "data_app_alerts_test",
        "data_app_alerts_deliveries",
        "data_app_set_data_identity",
        "data_app_set_data_package_ids",
        # App-owned tables (data-apps write-back path, task C).
        "data_app_tables_list",
        "data_app_table_declare",
        "data_app_table_append",
        "data_app_table_delete",
        "data_app_files_list",
        "data_app_code_tree",
        "data_app_code_read",
        "data_app_code_diff",
        "data_app_file_put",
        "data_app_file_delete",
        "data_app_set_settings",
        "data_app_secrets_list",
        "data_app_secret_unset",
        "data_app_readiness",
        "data_app_stop",
        "data_app_trash",
        "data_app_restore",
        "data_app_delete",
        "data_app_deployments_list",
        "data_app_deployment_get",
        "data_app_deployment_rollback",
        "data_app_deployment_approve",
        "data_app_deployment_note",
        "data_app_deployment_unapprove",
        "data_app_jobs_list",
        "data_app_job_run",
        "data_app_job_runs",
        "agnes_data_app_preview",
        "agnes_data_app_refresh",
        "agnes_data_app_close",
        "agnes_data_app_credentials",
    }
)


def test_stdio_tool_set_is_exactly_the_documented_set():
    """Adding or removing an ``agnes mcp`` tool must be a conscious edit.

    Passthrough tools registered dynamically at ``run()`` are deliberately not
    in scope — this pins the STATIC set the module declares at import time.
    """
    pytest.importorskip("mcp", reason="mcp package not installed")
    from cli.mcp import server as stdio_server

    actual = _tool_names(stdio_server.mcp)
    assert actual == set(STDIO_TOOL_NAMES), (
        "the stdio `agnes mcp` tool set changed. It is closed by design "
        "(#1707 Block 6): put agent-facing tools on the HTTP foundation "
        "surface (app/api/mcp/foundation_tools.py) instead. If a tool "
        "genuinely needs a local process, add it to STDIO_TOOL_NAMES here in "
        f"the same change. added={sorted(actual - set(STDIO_TOOL_NAMES))} "
        f"removed={sorted(set(STDIO_TOOL_NAMES) - actual)}"
    )


# Every semantic-layer tool, on the surface that is allowed to have them.
SEMANTIC_TOOL_NAMES = frozenset(
    {
        "semantic_model_search",
        "semantic_model_get",
        "apply_semantic_model",
        "validate_semantic_query",
        "get_semantic_context",
        "get_semantic_schema",
        "semantic_model_coverage",
        "semantic_model_coverage_tag",
        "semantic_model_coverage_untag",
        "admin_semantic_coverage",
        "admin_semantic_layer_coverage",
        "semantic_layer_health",
        "semantic_mutes_list",
        "mute_semantic_check",
        "unmute_semantic_check",
        "flag_semantic_issue",
        "semantic_feedback_list",
        "semantic_feedback_resolve",
        # The three admin families that had REST + CLI and no MCP (#1707):
        # where documents come from, detaching a model from its source, and
        # which Data Package carries it. Nothing anywhere justified the gap as
        # an exception, so it was one.
        "semantic_source_add",
        "semantic_source_list",
        "semantic_source_sync",
        "semantic_source_update",
        "semantic_source_preview",
        "semantic_source_remove",
        "semantic_model_detach",
        "semantic_model_reattach",
        "semantic_model_link_package",
        "semantic_model_unlink_package",
        "semantic_dataset_links_list",
        "semantic_dataset_links_unmapped",
        "semantic_dataset_link_set",
        "semantic_dataset_link_clear",
    }
)


def test_the_whole_semantic_family_is_on_the_remote_foundation_surface():
    """One definition, every HTTP transport — the point of foundation_tools."""
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    missing = sorted(SEMANTIC_TOOL_NAMES - set(FOUNDATION_TOOL_NAMES))
    assert not missing, f"semantic tools missing from the foundation surface: {missing}"


def test_semantic_tools_are_remote_only_by_design():
    """No semantic tool may appear on the stdio server. Ever.

    #1707 decision 8: the stdio server is the chat sandbox's internal tool
    channel, retired as an end-user surface; no semantic tools will be added
    to it. Every semantic read is RBAC-filtered server-side against the
    caller's grants, so it has nothing to gain from a local process and one
    thing to lose — a second, hand-maintained copy of a permission-sensitive
    tool that no `foundation_tools` change would keep in step.

    This replaces an intersection-based guard that looked like coverage and
    verified nothing: the stdio and HTTP registries share no semantic tool, so
    intersecting them produced an empty set to assert over.
    """
    pytest.importorskip("mcp", reason="mcp package not installed")
    from cli.mcp import server as stdio_server

    leaked = sorted(SEMANTIC_TOOL_NAMES & _tool_names(stdio_server.mcp))
    assert not leaked, (
        f"semantic tools were added to the stdio `agnes mcp` server: {leaked}. "
        "They belong on app/api/mcp/foundation_tools.py only (#1707 decision 8)."
    )


# --- Behaviour annotations (CON-1) ---------------------------------------
#
# Both the Anthropic and the OpenAI directory submissions check that every tool
# declares what it does to state. A client that auto-approves read-only calls
# also relies on the flag, so an unannotated tool is a safety gap and not just a
# submission blocker. `progressive_tool` makes `read_only` a required keyword;
# these lock the result in place from the outside.


def _tools_by_name(mcp) -> dict:
    return {t.name: t for t in asyncio.run(mcp.list_tools())}


def test_every_foundation_tool_declares_its_behaviour():
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    tools = _tools_by_name(mcp_http.mcp)
    for name in FOUNDATION_TOOL_NAMES:
        ann = getattr(tools[name], "annotations", None)
        assert ann is not None, f"{name} carries no annotations"
        assert ann.title, f"{name} has no human-readable title"
        assert ann.read_only_hint is not None, f"{name} does not declare readOnlyHint"
        assert ann.destructive_hint is not None, f"{name} does not declare destructiveHint"
        assert ann.open_world_hint is not None, f"{name} does not declare openWorldHint"


def test_a_read_only_tool_is_never_marked_destructive():
    """The invariant `progressive_tool` enforces — a reader destroys nothing."""
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    tools = _tools_by_name(mcp_http.mcp)
    for name in FOUNDATION_TOOL_NAMES:
        ann = tools[name].annotations
        if ann.read_only_hint:
            assert ann.destructive_hint is False, f"{name} is read-only but flagged destructive"


_REMOVAL_VERBS = ("delete", "remove", "revoke", "purge", "trash", "unshare", "unlink", "unsubscribe", "cancel", "stop")


def test_a_removal_tool_is_declared_destructive():
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    tools = _tools_by_name(mcp_http.mcp)
    offenders = [
        name
        for name in FOUNDATION_TOOL_NAMES
        if any(verb in name for verb in _REMOVAL_VERBS)
        and tools[name].annotations.read_only_hint is False
        and not tools[name].annotations.destructive_hint
    ]
    assert not offenders, "removal tools must declare destructive=True: " + ", ".join(sorted(offenders))


"""Verbs a tool title may open with — the action the caller is authorizing."""
_TITLE_VERBS = {
    "compare",
    "fill",
    "move",
    "start",
    "hibernate",
    "activate",
    "deactivate",
    "pause",
    "resume",
    "restore",
    "grant",
    "revoke",
    "name",
    "hand",
    "offer",
    "accept",
    "decline",
    "cancel",
    "apply",
    "list",
    "get",
    "search",
    "read",
    "create",
    "update",
    "reindex",
    "delete",
    "add",
    "remove",
    "browse",
    "subscribe",
    "unsubscribe",
    "rate",
    "publish",
    "deploy",
    "enqueue",
    "migrate",
    "ask",
    "upload",
    "dismiss",
    "reingest",
    "contribute",
    "describe",
    "query",
    "refresh",
    "close",
    "preview",
    "audit",
    "set",
    "test",
    "sync",
    "check",
    "run",
    "open",
    "show",
    "register",
    # Semantic-layer admin verbs (#1707) — a model leaves and rejoins its
    # source's sync path, and is linked to the Data Package that carries it.
    # Named actions, so the derived titles ("Semantic Model Detach") already
    # say what the call does and need no TITLE_OVERRIDES entry; this list is
    # the vocabulary, and it was simply missing the words.
    "detach",
    "reattach",
    "link",
    "unlink",
    # App-owned tables (data-apps write-back path, task C) — the vocabulary
    # was simply missing these two, same reasoning as detach/reattach above.
    "declare",
    "append",
    # External outcomes (autonomous-coding-agents §G) — `agent_run_report_outcome`.
    "report",
    # An agent run's generated output files (TEAG-234) — `agent_job_file_download`.
    "download",
    "stop",
    "buy",
    "approve",
    "decline",
    "find",
    "propose",
    "answer",
    "wait",
    "send",
    "withdraw",
    "record",
    "confirm",
}


def test_every_tool_title_says_what_calling_it_does():
    """A tool picker renders the title, so the title has to name an action.

    Agnes names tools `resource_action` (`collections_list` → "Collections
    List"): the verb is last rather than first, which is not OpenAI's
    `get_order_status` shape but does say what the call does. What genuinely
    told the reader nothing was the dozen bare nouns — `catalog`, `schema`,
    `skills`. Renaming the tools would break every configured client, so the
    action lives in the title instead (`TITLE_OVERRIDES` in src/mcp_tooling.py).

    So this enforces the invariant that actually matters — a title names an
    action SOMEWHERE — and deliberately does not require verb-first, which
    would be a cosmetic rewrite of 51 working titles.
    """
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    tools = _tools_by_name(mcp_http.mcp)
    offenders = []
    for name in FOUNDATION_TOOL_NAMES:
        title = tools[name].annotations.title or ""
        if not any(word.lower() in _TITLE_VERBS for word in title.split(" ")):
            offenders.append(f"{name} → {title!r}")
    assert not offenders, (
        "these titles name no action, so a tool picker shows a bare noun; add a "
        "TITLE_OVERRIDES entry in src/mcp_tooling.py: " + ", ".join(offenders)
    )


def test_stdio_and_http_agree_on_shared_tool_behaviour():
    """A tool of the same name must mean the same thing on both surfaces.

    The stdio server is hand-maintained, so nothing but a test stops
    `stack_unsubscribe` from being destructive over HTTP and read-only over
    stdio — exactly the drift the name-parity guards above already prevent for
    the tool *list*.

    Scope note: an intersection guard can only speak about tools that exist on
    BOTH surfaces, which for the semantic family is none of them (they are
    remote-only by design — see `test_semantic_tools_are_remote_only_by_design`
    and the exact-set pin `test_stdio_tool_set_is_exactly_the_documented_set`,
    which is what actually covers additions and removals).
    """
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http
    from cli.mcp import server as stdio_server

    http_tools = _tools_by_name(mcp_http.mcp)
    stdio_tools = _tools_by_name(stdio_server.mcp)

    shared = set(http_tools) & set(stdio_tools)
    assert shared, "expected the two surfaces to share tools"
    for name in sorted(shared):
        h, s = http_tools[name].annotations, stdio_tools[name].annotations
        assert s is not None, f"stdio {name} carries no annotations"
        assert (h.read_only_hint, h.destructive_hint) == (s.read_only_hint, s.destructive_hint), (
            f"{name} declares different behaviour on stdio vs HTTP"
        )
        assert h.title == s.title, f"{name} is titled differently on stdio vs HTTP"


class _FakeFilesResponse:
    status_code = 200
    reason_phrase = "OK"
    request = None
    text = ""

    def __init__(self, payload: dict):
        self._payload = payload

    def json(self) -> dict:
        return self._payload


def _collection_get(server: str, page: dict, **kwargs):
    pytest.importorskip("mcp", reason="mcp package not installed")
    calls: list[tuple[str, dict]] = []
    detail = {"id": "col_1", "name": "N"}

    if server == "stdio":
        import cli.mcp.server as stdio

        def _fake_api_get_json(path, **params):
            calls.append((path, params))
            return dict(page) if path.endswith("/files") else dict(detail)

        with patch.object(stdio, "api_get_json", side_effect=_fake_api_get_json):
            return stdio.collection_get(**kwargs), calls

    from app.api import mcp_http

    async def _fake_get(url, *, headers=None, params=None, timeout=None):
        calls.append((url, params or {}))
        return _FakeFilesResponse(dict(page) if url.endswith("/files") else dict(detail))

    token = mcp_http._current_token.set("tok")
    try:
        with patch("httpx.AsyncClient.get", AsyncMock(side_effect=_fake_get)):
            return asyncio.run(mcp_http.collection_get(**kwargs)), calls
    finally:
        mcp_http._current_token.reset(token)


def test_collection_get_derives_truncation_from_the_offset_the_server_used():
    """The server clamps a negative or out-of-range offset; the response
    echoes the one it actually used.

    Deriving `files_truncated` from the REQUESTED offset then miscounts what
    has been seen — a clamped `-5` leaves `-5 + len(files)` below the true
    position, so the tool reports more pages than exist and a paginating
    agent walks off the end (Devin Review on #2062)."""
    three_files = [{"id": "f1"}, {"id": "f2"}, {"id": "f3"}]
    cases = [
        (-5, {"files": three_files, "total": 3, "limit": 25, "offset": 0}),
        (50, {"files": [], "total": 3, "limit": 25, "offset": 3}),
    ]
    for server in ("http", "stdio"):
        for requested, page in cases:
            result, _calls = _collection_get(server, page, collection_id="col_1", offset=requested)
            assert result["files_truncated"] is False, (server, requested)
            assert result["files_offset"] == page["offset"], (server, requested)
            assert result["files_total"] == 3


def _tool_params(path: str) -> dict:
    """`{tool name: [parameter names]}` for every `@tool`-decorated function
    in a module, HTTP or stdio, nested or not."""
    import ast

    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    out: dict = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        decorated = any(
            (isinstance(d, ast.Name) and d.id == "tool")
            or (isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "tool")
            for d in node.decorator_list
        )
        if decorated:
            out[node.name] = [a.arg for a in node.args.args if a.arg not in ("self", "cls")]
    return out


def test_a_shared_tool_takes_the_same_arguments_on_both_servers():
    """Name parity is not contract parity.

    Every guard above compares tool NAMES, so `collection_get` gaining
    `limit`/`offset`/`q` on the HTTP foundation server while the stdio server
    kept the one-argument version passed all of them — an agent on the CLI
    server asked for a collection and got whatever the endpoint's own default
    page happened to be, with no way to reach the rest and nothing saying so
    (Devin Review on #2062). A tool present on both servers must accept the
    same arguments on both.
    """
    http = _tool_params("app/api/mcp/foundation_tools.py")
    stdio = _tool_params("cli/mcp/server.py")

    shared = sorted(set(http) & set(stdio))
    assert shared, "expected the two servers to share tools; the AST scan found none"

    stdio_only = {"query": {"scope"}}
    drift = {
        name: {"http": http[name], "stdio": stdio[name]}
        for name in shared
        if set(http[name]) != set(stdio[name]) - stdio_only.get(name, set())
    }
    assert not drift, (
        "these tools take different arguments on the HTTP and stdio MCP servers — "
        f"the contract an agent reads depends on which server it reached: {drift}"
    )


def test_fact_edges_is_a_registered_foundation_tool():
    """TCRD-295: the relationship-shaped read joins the five fact tools in
    the registry, so `tests/test_mcp_tool_parity.py`'s subset guard covers
    it on every transport."""
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    assert "graph_edges" in FOUNDATION_TOOL_NAMES


def test_collection_get_reads_the_files_endpoint_on_both_servers():
    """Same arguments is not the same behaviour.

    ``test_a_shared_tool_takes_the_same_arguments_on_both_servers`` above
    passed while the stdio server sent ``limit``/``offset``/``q`` to
    ``GET /api/collections/{id}`` — an endpoint that declares none of them,
    so FastAPI dropped all three without a word. ``q="Northwind"`` came back
    as that endpoint's own unfiltered 25-file preview, and an agent reading
    the result concluded the collection held no matching file. Observed
    live. Both servers must page through ``/files``, which is the endpoint
    that implements the filter.
    """
    for server in ("http", "stdio"):
        _result, calls = _collection_get(
            server,
            {"files": [], "total": 0, "limit": 10, "offset": 5},
            collection_id="col_1",
            limit=10,
            offset=5,
            q="invoice",
        )
        sent = [params for url, params in calls if url.endswith("/api/collections/col_1/files")]
        assert sent == [{"limit": 10, "offset": 5, "q": "invoice"}], (server, calls)


def test_collections_search_offers_folder_scoping_on_both_servers():
    """``path_prefix`` has to exist on whichever server an agent reached.

    A crawled bucket is routinely ONE collection holding every client's
    documents, so ``collection_id`` cannot express "only this engagement's
    folder" — and without that, one client's document has to out-rank
    thousands of chunks of everyone else's invoices to be seen.
    """
    http = _tool_params("app/api/mcp/foundation_tools.py")
    stdio = _tool_params("cli/mcp/server.py")

    assert "path_prefix" in http["collections_search"]
    assert "path_prefix" in stdio["collections_search"]
    assert "formats" in http["collections_search"]
    assert "formats" in stdio["collections_search"]


def test_server_module_docs_state_no_tool_count():
    import ast
    import re

    count = re.compile(r"\b\d+\s+(?:foundation\s+)?(?:server-side\s+)?tools\b|\bof\s+\d+\s+(?:foundation\s+)?tools\b")
    for path in (
        "app/api/mcp_http.py",
        "app/api/mcp_streamable.py",
        "app/api/mcp/foundation_tools.py",
    ):
        doc = ast.get_docstring(ast.parse(Path(path).read_text())) or ""
        assert not count.search(doc), f"{path} docstring states a tool count"
