from __future__ import annotations

import asyncio
import functools
import os

import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

CAPABILITIES: dict[str, tuple[str, str, str]] = {
    "list": ("GET /api/data-apps", "app list", "data_apps_list"),
    "create": ("POST /api/data-apps", "app create", "data_app_create"),
    "link": ("POST /api/data-apps", "app link", "data_app_link"),
    "show": ("GET /api/data-apps/{slug}", "app show", "data_app_get"),
    "set_description": ("PATCH /api/data-apps/{slug}", "app set-description", "data_app_set_description"),
    "set_identity": ("PATCH /api/data-apps/{slug}", "app set-identity", "data_app_set_data_identity"),
    "set_data_packages": ("PATCH /api/data-apps/{slug}", "app set-data-packages", "data_app_set_data_package_ids"),
    "set_settings": ("PATCH /api/data-apps/{slug}", "app set", "data_app_set_settings"),
    "set_size": ("PATCH /api/data-apps/{slug}", "app set", "data_app_set_settings"),
    "transfer_offer": (
        "POST /api/data-apps/{slug}/ownership-offers",
        "app transfer offer",
        "data_app_transfer_offer",
    ),
    "transfer_offer_read": (
        "GET /api/data-apps/{slug}/ownership-offers",
        "app transfer list",
        "data_app_transfers",
    ),
    "label": ("PUT /api/data-apps/{slug}/labels", "app label", "data_app_label"),
    "labels_list": (
        "GET /api/data-apps/labels",
        "app labels",
        "exempt: agents read their labels as my_labels on data_apps_list, so a separate tool would repeat it",
    ),
    "alerts_read": ("GET /api/data-apps/{slug}/alerts", "app alerts show", "data_app_alerts"),
    "alerts_set": ("PUT /api/data-apps/{slug}/alerts", "app alerts set", "data_app_alerts_set"),
    "alert_slack_add": (
        "POST /api/data-apps/{slug}/alerts/slack-channels",
        "app alerts slack add",
        "data_app_alert_slack_channel_add",
    ),
    "alert_slack_remove": (
        "DELETE /api/data-apps/{slug}/alerts/slack-channels/{channel_id}",
        "app alerts slack remove",
        "data_app_alert_slack_channel_remove",
    ),
    "alert_webhook_add": (
        "POST /api/data-apps/{slug}/alerts/webhooks",
        "app alerts webhook add",
        "data_app_alert_webhook_add",
    ),
    "alert_webhook_remove": (
        "DELETE /api/data-apps/{slug}/alerts/webhooks/{webhook_id}",
        "app alerts webhook remove",
        "data_app_alert_webhook_remove",
    ),
    "alerts_test": ("POST /api/data-apps/{slug}/alerts/test", "app alerts test", "data_app_alerts_test"),
    "alerts_log": ("GET /api/data-apps/{slug}/alerts/deliveries", "app alerts log", "data_app_alerts_deliveries"),
    "delete": ("DELETE /api/data-apps/{slug}", "app delete", "data_app_delete"),
    "deploy": ("POST /api/data-apps/{slug}/deploy", "app deploy", "data_app_deploy"),
    "stop": ("POST /api/data-apps/{slug}/stop", "app stop", "data_app_stop"),
    "trash": ("POST /api/data-apps/{slug}/trash", "app trash", "data_app_trash"),
    "restore": ("POST /api/data-apps/{slug}/restore", "app restore", "data_app_restore"),
    "logs": ("GET /api/data-apps/{slug}/logs", "app logs", "data_app_logs"),
    "usage": ("GET /api/data-apps/{slug}/usage", "app usage", "data_app_usage"),
    "query_cost": ("GET /api/data-apps/{slug}/query-cost", "app query-cost", "data_app_query_cost"),
    "views_list": ("GET /api/data-apps/{slug}/views", "app views list", "data_app_views_list"),
    "views_read": ("POST /api/data-apps/{slug}/views/{view}/read", "app views read", "data_app_view_read"),
    "action_call": ("POST /api/data-apps/{slug}/actions/{action}/call", "app actions call", "data_app_action_call"),
    "ui_command": ("POST /api/data-apps/{slug}/ui-commands", "app ui run", "data_app_ui_command"),
    "action_read": ("POST /api/data-apps/{slug}/actions/{action}/call", "app actions call", "data_app_action_read"),
    "progress": (
        "GET /api/data-apps/{slug}/progress/{report}",
        "exempt: Home's close card reads it; in a terminal agnes app actions call runs the declared progress action",
        "exempt: Home's close card reads it; agents call the declared progress action with data_app_action_read",
    ),
    "trust": (
        "GET /api/data-apps/{slug}/trust",
        "exempt: the app page's data bar reads it; in a terminal agnes app actions call runs the declared check",
        "exempt: the app page's data bar reads it; agents call the declared check with data_app_action_read",
    ),
    "ui_step": ("POST /api/data-apps/{slug}/ui-commands", "app ui run", "data_app_ui_step"),
    "ui_commands_poll": (
        "GET /api/data-apps/{slug}/ui-commands",
        "exempt: the open viewer page long-polls its own queue, a browser-only channel with no terminal use",
        "exempt: the open viewer page long-polls its own queue, a browser-only channel with no tool use",
    ),
    "ui_command_result": (
        "POST /api/data-apps/{slug}/ui-commands/{command_id}/result",
        "exempt: the open viewer page reports what the app did, a browser-only channel with no terminal use",
        "exempt: the open viewer page reports what the app did, a browser-only channel with no tool use",
    ),
    "agent_info": ("GET /api/data-apps/{slug}/agent-access", "app agent-info", "data_app_agent_info"),
    "agent_access_set": ("PUT /api/data-apps/{slug}/agent-access", "app agent-access", "data_app_agent_access_set"),
    "notify": (
        "PUT /api/data-apps/{slug}/notifications/{key}",
        "app notifications send",
        "data_app_notify",
    ),
    "notification_close": (
        "DELETE /api/data-apps/{slug}/notifications/{key}",
        "app notifications close",
        "data_app_notification_close",
    ),
    "agent_access_sync": (
        "POST /api/data-apps/{slug}/agent-access/sync",
        "app agent-access",
        "data_app_agent_access_sync",
    ),
    "set_usage_tracking": ("PATCH /api/data-apps/{slug}", "app set", "data_app_set_settings"),
    "readiness": ("GET /api/data-apps/{slug}/readiness", "app readiness", "data_app_readiness"),
    "draft_create": ("POST /api/data-apps/{slug}/drafts", "app draft create", "data_app_create_draft"),
    "draft_delete": ("DELETE /api/data-apps/{slug}/drafts/{draft_slug}", "app draft delete", "data_app_delete_draft"),
    "draft_publish": (
        "POST /api/data-apps/{slug}/drafts/{draft_slug}/publish",
        "app draft publish",
        "data_app_publish_draft",
    ),
    "git_credential": ("POST /api/data-apps/{slug}/git-credential", "app git-credential", "data_app_git_credential"),
    "preview_grant": (
        "POST /api/data-apps/{slug}/preview-grant",
        "exempt: mints the in-chat preview iframe cookie, a browser-only artifact with no terminal use",
        "agnes_data_app_preview",
    ),
    "share_get": ("GET /api/sharing/groups", "app share", "data_app_share_get"),
    "share_set": ("PUT /api/sharing/{resource_type}/{resource_id}", "app share", "data_app_share"),
    "collaborators_list": ("GET /api/data-apps/{slug}/collaborators", "app collaborators ls", "data_app_collaborators"),
    "collaborators_set": (
        "PUT /api/data-apps/{slug}/collaborators",
        "app collaborators add",
        "data_app_collaborator_add",
    ),
    "tables_list": ("GET /api/data-apps/{slug}/tables", "app tables list", "data_app_tables_list"),
    "tables_show": (
        "GET /api/data-apps/{slug}/tables/{table}",
        "app tables show",
        "exempt: redundant with data_app_tables_list, which already carries the per-table stats",
    ),
    "tables_declare": ("PUT /api/data-apps/{slug}/tables/{table}", "app tables declare", "data_app_table_declare"),
    "tables_append": ("POST /api/data-apps/{slug}/tables/{table}/rows", "app tables append", "data_app_table_append"),
    "tables_delete": ("DELETE /api/data-apps/{slug}/tables/{table}", "app tables delete", "data_app_table_delete"),
    "files_list": ("GET /api/data-apps/{slug}/files", "app files ls", "data_app_files_list"),
    "code_tree": ("GET /api/data-apps/{slug}/code/tree", "app code ls", "data_app_code_tree"),
    "code_file": ("GET /api/data-apps/{slug}/code/file", "app code show", "data_app_code_read"),
    "code_changes": ("GET /api/data-apps/{slug}/code/changes", "app code diff", "data_app_code_diff"),
    "code_put": (
        "POST /api/data-apps/{slug}/code/commit",
        "app code put",
        "exempt: agents write an app's code through git, never through a tool",
    ),
    "code_update": (
        "POST /api/data-apps/{slug}/code/update",
        "app code update",
        "exempt: agents write an app's code through git, never through a tool",
    ),
    "files_put": ("PUT /api/data-apps/{slug}/files/{path}", "app files put", "data_app_file_put"),
    "files_delete": ("DELETE /api/data-apps/{slug}/files/{path}", "app files rm", "data_app_file_delete"),
    "secrets_list": ("GET /api/data-apps/{slug}/secrets", "app secrets ls", "data_app_secrets_list"),
    "secrets_set": (
        "PUT /api/data-apps/{slug}/secrets/{name}",
        "app secrets set",
        "exempt: a vault write is never MCP-exposed, an agent-invokable credential store is a privilege-escalation seam",
    ),
    "secrets_unset": ("DELETE /api/data-apps/{slug}/secrets/{name}", "app secrets unset", "data_app_secret_unset"),
    "secrets_copy_from_live": (
        "POST /api/data-apps/{slug}/secrets/copy-from-live",
        "app secrets copy-from-live",
        "exempt: a vault write is never MCP-exposed, an agent-invokable credential store is a privilege-escalation seam",
    ),
    "secrets_replace_all": (
        "PUT /api/data-apps/{slug}/secrets",
        "exempt: superseded by the per-key set, kept for API compatibility only",
        "exempt: a vault write is never MCP-exposed, an agent-invokable credential store is a privilege-escalation seam",
    ),
    "deployments_list": ("GET /api/data-apps/{slug}/deployments", "app deployments ls", "data_app_deployments_list"),
    "deployments_show": (
        "GET /api/data-apps/{slug}/deployments/{deployment_id}",
        "app deployments show",
        "data_app_deployment_get",
    ),
    "deployments_rollback": (
        "POST /api/data-apps/{slug}/deployments/{deployment_id}/rollback",
        "app deployments rollback",
        "data_app_deployment_rollback",
    ),
    "deployments_approve": (
        "POST /api/data-apps/{slug}/deployments/{deployment_id}/approve",
        "app deployments approve",
        "data_app_deployment_approve",
    ),
    "deployments_unapprove": (
        "POST /api/data-apps/{slug}/deployments/{deployment_id}/unapprove",
        "app deployments unapprove",
        "data_app_deployment_unapprove",
    ),
    "deployments_note": (
        "PATCH /api/data-apps/{slug}/deployments/{deployment_id}",
        "app deployments note",
        "data_app_deployment_note",
    ),
    "jobs_list": ("GET /api/data-apps/{slug}/jobs", "app jobs list", "data_app_jobs_list"),
    "jobs_run": ("POST /api/data-apps/{slug}/jobs/{name}/runs", "app jobs run", "data_app_job_run"),
    "jobs_runs": ("GET /api/data-apps/{slug}/jobs/{name}/runs", "app jobs runs", "data_app_job_runs"),
    "jobs_run_show": (
        "GET /api/data-apps/{slug}/jobs/{name}/runs/{run_id}",
        "app jobs show",
        "data_app_job_runs",
    ),
}

UI_SURFACE: dict[str, tuple[str, str]] = {
    "list": ("web/src/routes/apps/index.tsx", "data-apps-table"),
    "create": ("", "exempt: creating an app needs a git repository and is driven from the CLI, MCP or API"),
    "link": ("", "exempt: linked apps are published from the admin linked-apps page, not from an app's own page"),
    "show": ("web/src/routes/apps/detail.$slug.tsx", "dda-state-badge"),
    "set_description": ("web/src/routes/apps/detail.$slug.tsx", "dda-desc-form"),
    "set_identity": ("web/src/routes/apps/detail.$slug.tsx", "dda-identity-form"),
    "set_data_packages": ("", "exempt: a hosted app declares packages in its repo and the page shows them read-only"),
    "set_settings": ("web/src/routes/apps/detail.$slug.tsx", "dda-settings-form"),
    "set_size": ("web/src/routes/apps/detail.$slug.tsx", "dda-size-select"),
    "transfer_offer": ("web/src/features/ownership-transfer/AppTransferControl.tsx", "Hand over section"),
    "transfer_offer_read": ("web/src/features/ownership-transfer/AppOfferBanner.tsx", "Apps offer banner"),
    "label": ("web/src/features/data-app-detail/LabelsSection.tsx", "My labels section"),
    "labels_list": (
        "",
        "exempt: the web app builds its label list from my_labels on each listed app, not from this route",
    ),
    "alerts_read": ("web/src/features/data-app-detail/AlertsSection.tsx", "Alerts section"),
    "alerts_set": ("web/src/features/data-app-detail/AlertsSection.tsx", "Send to"),
    "alert_slack_add": ("web/src/features/data-app-detail/AlertsSection.tsx", "Slack channel"),
    "alert_slack_remove": ("web/src/features/data-app-detail/AlertsSection.tsx", "Slack channel"),
    "alert_webhook_add": ("web/src/features/data-app-detail/AlertsSection.tsx", "Webhook"),
    "alert_webhook_remove": ("web/src/features/data-app-detail/AlertsSection.tsx", "Webhook"),
    "alerts_test": ("web/src/features/data-app-detail/AlertsSection.tsx", "Send test"),
    "alerts_log": ("web/src/features/data-app-detail/AlertsSection.tsx", "Delivery log"),
    "delete": ("web/src/routes/apps/detail.$slug.tsx", "dda-delete-btn"),
    "deploy": ("web/src/routes/apps/detail.$slug.tsx", "dda-deploy-btn"),
    "stop": ("web/src/routes/apps/detail.$slug.tsx", "dda-stop-btn"),
    "trash": ("web/src/features/data-app-detail/DeleteAppChoiceDialog.tsx", "Move to trash"),
    "restore": ("web/src/features/data-app-detail/headerActions.tsx", "Restore from trash"),
    "logs": ("web/src/routes/apps/detail.$slug.tsx", "dda-logs"),
    "usage": ("", "exempt: usage is shown in the Usage section of the React app page"),
    "views_list": ("", "exempt: views are read by agents, the app page shows the same data to people"),
    "views_read": ("", "exempt: views are read by agents, the app page shows the same data to people"),
    "action_call": ("", "exempt: actions are called by agents, people use the app itself"),
    "ui_command": ("", "exempt: UI commands are sent by agents, the person watches them run in the viewer"),
    "action_read": ("", "exempt: an agent's read-only action call, the person sees nothing change"),
    "progress": ("web/src/features/dashboard/useAppProgress.ts", "app-progress"),
    "trust": ("web/src/features/data-app-view/useAppTrust.ts", "app-trust"),
    "ui_step": ("", "exempt: UI steps are sent by agents, the person watches them run in the viewer"),
    "ui_commands_poll": ("web/src/features/data-app-view/useAppUiCommands.ts", "ui-commands"),
    "ui_command_result": ("web/src/features/data-app-view/useAppUiCommands.ts", "ui-commands"),
    "agent_info": ("web/src/features/data-app-detail/AgentAccess.tsx", "AgentAccessBlock"),
    "agent_access_set": ("web/src/features/data-app-detail/AgentAccess.tsx", "AgentAccessBlock"),
    "notify": (
        "",
        "exempt: an app sends its own notifications with its token or a job; there is nothing to do on its page",
    ),
    "notification_close": (
        "",
        "exempt: an app closes its own notifications with its token or a job; there is nothing to do on its page",
    ),
    "agent_access_sync": ("web/src/features/data-app-detail/AgentAccess.tsx", "AgentAccessBlock"),
    "query_cost": ("", "exempt: query cost is shown in the Query cost section of the React app page"),
    "set_usage_tracking": ("", "exempt: the Usage tracking switch lives in the React app page settings"),
    "readiness": ("web/src/routes/apps/detail.$slug.tsx", "dda-readiness"),
    "draft_create": ("", "exempt: drafts are created from a coding session, never from the detail page"),
    "draft_delete": ("web/src/routes/apps/detail.$slug.tsx", "dda-delete-btn"),
    "draft_publish": ("web/src/features/data-app-code/PublishDialog.tsx", "Publish this draft?"),
    "git_credential": ("", "exempt: mints a git credential for a terminal clone, no browser use"),
    "preview_grant": ("", "exempt: mints the in-chat preview iframe cookie, a browser-only artifact"),
    "collaborators_list": ("", "exempt: collaborators are shown and edited in the React share dialog of the app page"),
    "collaborators_set": ("", "exempt: collaborators are shown and edited in the React share dialog of the app page"),
    "share_get": ("web/src/routes/apps/detail.$slug.tsx", "dda-vis"),
    "share_set": ("web/src/routes/apps/detail.$slug.tsx", "dda-vis"),
    "tables_list": ("web/src/routes/apps/detail.$slug.tsx", "dda-tables-panel"),
    "tables_show": ("web/src/routes/apps/detail.$slug.tsx", "dda-tables-panel"),
    "tables_declare": ("", "exempt: declaring tables is an app or CLI action, the Data card is read-only"),
    "tables_append": ("", "exempt: appending rows is an app or CLI action, the Data card is read-only"),
    "tables_delete": ("", "exempt: dropping a table is an admin CLI action, the Data card is read-only"),
    "code_tree": ("web/src/features/data-app-code/CodeSection.tsx", "Code or changes"),
    "code_file": ("web/src/features/data-app-code/CodeSection.tsx", "Code or changes"),
    "code_changes": ("web/src/features/data-app-code/CodeSection.tsx", "Code or changes"),
    "code_put": ("web/src/features/data-app-code/FileEditor.tsx", "Save"),
    "code_update": ("web/src/features/data-app-code/ConflictPanel.tsx", "Updating from live"),
    "files_list": ("web/src/routes/apps/detail.$slug.tsx", "dda-files-list"),
    "files_put": ("web/src/routes/apps/detail.$slug.tsx", "dda-file-input"),
    "files_delete": ("web/src/routes/apps/detail.$slug.tsx", "dda-files-list"),
    "secrets_list": ("web/src/routes/apps/detail.$slug.tsx", "dda-secrets-body"),
    "secrets_set": ("web/src/routes/apps/detail.$slug.tsx", "dda-secret-save"),
    "secrets_unset": ("web/src/routes/apps/detail.$slug.tsx", "dda-secrets-body"),
    "secrets_copy_from_live": ("web/src/features/data-app-code/CopyFromLiveDialog.tsx", "Copy from live"),
    "secrets_replace_all": ("", "exempt: superseded by the per-key set, kept for API compatibility only"),
    "deployments_list": ("web/src/routes/apps/detail.$slug.tsx", "dda-deployments-body"),
    "deployments_show": ("web/src/routes/apps/detail.$slug.tsx", "dda-deployment-detail"),
    "deployments_rollback": ("web/src/routes/apps/detail.$slug.tsx", "dda-deployments-panel"),
    "deployments_approve": ("web/src/routes/apps/detail.$slug.tsx", "dda-deployments-panel"),
    "deployments_note": ("web/src/routes/apps/detail.$slug.tsx", "dda-deployments-panel"),
    "deployments_unapprove": ("web/src/routes/apps/detail.$slug.tsx", "dda-deployments-panel"),
    "jobs_list": ("web/src/routes/apps/detail.$slug.tsx", "dda-jobs-panel"),
    "jobs_run": ("web/src/routes/apps/detail.$slug.tsx", "dda-jobs-panel"),
    "jobs_runs": ("web/src/routes/apps/detail.$slug.tsx", "dda-job-runs"),
    "jobs_run_show": ("web/src/routes/apps/detail.$slug.tsx", "dda-job-run-detail"),
}

EXEMPT_ROUTES: dict[str, str] = {
    "POST /api/data-apps/reap-idle": "scheduler-triggered idle reaper, not an operator action",
    "POST /api/data-apps/purge-trash": "scheduler-triggered daily trash cleanup, not an operator action",
    "POST /api/data-apps/runner-events": "apps-runner sidecar report channel, authenticated by a shared runner token",
    "POST /api/data-apps/compact-tables": "scheduler-triggered app-owned-tables compaction sweep",
    "POST /api/data-apps/rotate-credentials": "scheduler-triggered credential renewal sweep",
    "GET /api/data-apps/{slug}/screenshot": "image bytes for the app card; reached through cover_url, which the "
    "REST list and detail, agnes app show and data_app_get already return",
}

HTTP_ONLY_TOOLS: frozenset[str] = frozenset(
    {"data_app_link", "agnes_data_app_preview", "data_app_transfer_offer", "data_app_transfers"}
)


def _is_exempt(value: str) -> bool:
    return value.startswith("exempt:")


def _routes() -> set[str]:
    os.environ.setdefault("TESTING", "1")
    from app.main import create_app

    spec = create_app().openapi()
    return {f"{method.upper()} {path}" for path, ops in spec["paths"].items() for method in ops}


@functools.cache
def _cli_tree():
    from typer.main import get_command

    from cli.main import app

    return get_command(app)


def _cli_resolves(command: str) -> bool:
    node = _cli_tree()
    for token in command.split(" "):
        children = getattr(node, "commands", None)
        if not children or token not in children:
            return False
        node = children[token]
    return True


def _http_tools() -> set[str]:
    from app.api.mcp_http import mcp

    return {t.name for t in asyncio.run(mcp.list_tools())}


def _stdio_tools() -> set[str]:
    from cli.mcp.server import mcp

    return {t.name for t in asyncio.run(mcp.list_tools())}


def test_every_capability_has_both_surfaces_or_a_stated_reason():
    for name, (_rest, cli, mcp) in CAPABILITIES.items():
        for surface in (cli, mcp):
            if _is_exempt(surface):
                assert len(surface) > len("exempt: ") + 20, f"{name}: exemption needs a real reason"


def test_every_capability_rest_route_is_live():
    live = _routes()
    missing = {name: rest for name, (rest, _c, _m) in CAPABILITIES.items() if rest not in live}
    assert not missing, f"capabilities naming routes that do not exist: {missing}"


def test_every_data_apps_route_is_in_the_matrix_or_exempt():
    live = {r for r in _routes() if r.split(" ", 1)[1].startswith("/api/data-apps")}
    covered = {rest for rest, _c, _m in CAPABILITIES.values()} | set(EXEMPT_ROUTES)
    unclassified = sorted(live - covered)
    assert not unclassified, (
        "new /api/data-apps routes must be added to CAPABILITIES (REST, CLI, MCP or an exempt reason) "
        f"or to EXEMPT_ROUTES with a reason: {unclassified}"
    )
    stale = sorted(set(EXEMPT_ROUTES) - live)
    assert not stale, f"EXEMPT_ROUTES lists routes that no longer exist: {stale}"


def test_every_capability_cli_command_is_registered():
    missing = {
        name: cli for name, (_r, cli, _m) in CAPABILITIES.items() if not _is_exempt(cli) and not _cli_resolves(cli)
    }
    assert not missing, f"CLI commands missing: {missing}"


def test_every_capability_mcp_tool_is_registered_on_both_transports():
    http = _http_tools()
    stdio = _stdio_tools()
    missing_http = {n: t for n, (_r, _c, t) in CAPABILITIES.items() if not _is_exempt(t) and t not in http}
    assert not missing_http, f"HTTP MCP tools missing: {missing_http}"
    missing_stdio = {
        n: t
        for n, (_r, _c, t) in CAPABILITIES.items()
        if not _is_exempt(t) and t not in HTTP_ONLY_TOOLS and t not in stdio
    }
    assert not missing_stdio, f"stdio MCP tools missing: {missing_stdio}"


def test_no_error_state_is_written_outside_the_alert_helper():
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent

    def writes_error_state(tree: ast.AST) -> bool:
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "set_state"):
                continue
            values = [*node.args[1:2], *(kw.value for kw in node.keywords if kw.arg in {"state", "new_state"})]
            if any(isinstance(v, ast.Constant) and v.value == "error" for v in values):
                return True
        return False

    offenders = [
        str(path.relative_to(root))
        for folder in ("app", "src", "services")
        for path in (root / folder).rglob("*.py")
        if path.name != "alerts.py" and writes_error_state(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert not offenders, f"write the error state through src.data_apps.alerts.mark_error: {offenders}"


def test_no_mcp_tool_sets_a_secret():
    tools = _http_tools() | _stdio_tools()
    allowed = {"data_app_secret_unset", "data_app_secrets_list"}
    setters = {t for t in tools if "data_app" in t and "secret" in t and t not in allowed}
    assert setters == set(), f"vault writes are never MCP-exposed: {sorted(setters)}"


def test_every_capability_declares_its_ui_element_or_a_reason():
    assert set(UI_SURFACE) == set(CAPABILITIES)
    for name, (_template, element) in UI_SURFACE.items():
        if _is_exempt(element):
            assert len(element) > len("exempt: ") + 20, f"{name}: exemption needs a real reason"
