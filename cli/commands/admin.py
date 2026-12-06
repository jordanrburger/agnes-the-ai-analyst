"""Admin commands — agnes admin."""

import json

import typer

from cli.client import api_delete, api_get, api_patch, api_post, api_put, error_detail, error_detail_object
from cli.commands.admin_activity import activity_app
from cli.commands.admin_agents import admin_agents_app
from cli.commands.admin_access_requests import admin_access_requests_app
from cli.commands.admin_ai_key import admin_ai_key_app
from cli.commands.admin_sensitivity_key import admin_sensitivity_key_app
from cli.commands.admin_decision_model_key import admin_decision_model_key_app
from cli.commands.session_ratings import sensitivity_backfill
from cli.commands.admin_analytics import analytics_app as admin_analytics_app
from cli.commands.admin_artifact_guests import admin_artifact_guests_app
from cli.commands.admin_brain_artifacts import admin_brain_artifacts_app
from cli.commands.admin_artifacts import admin_artifacts_app
from cli.commands.admin_ask import ask as admin_ask
from cli.commands.admin_autodoc import autodoc_tables
from cli.commands.admin_config import admin_config_app
from cli.commands.admin_connection import admin_connection_app
from cli.commands.admin_conversations import app as admin_conversations_app
from cli.commands.admin_data_app_files import admin_data_app_files_secret_app
from cli.commands.admin_data_apps import admin_data_apps_app
from cli.commands.admin_data_package import admin_data_package_app
from cli.commands.admin_data_request import admin_data_request_app
from cli.commands.admin_digest import admin_digest_app
from cli.commands.admin_directory import admin_directory_app
from cli.commands.admin_doctor import doctor_app as admin_doctor_app
from cli.commands.admin_google_chat import admin_google_chat_app
from cli.commands.admin_graph import admin_graph_app
from cli.commands.admin_group_source import admin_group_source_app
from cli.commands.admin_issue import admin_issue_app
from cli.commands.admin_jira import admin_jira_secret_app
from cli.commands.admin_jobs import admin_jobs_app
from cli.commands.admin_knowledge_packaging import packaging_app as admin_knowledge_packaging_app
from cli.commands.admin_knowledge_repo import admin_knowledge_repo_app
from cli.commands.admin_marketplace import admin_marketplace_app
from cli.commands.admin_mcp import mcp_app as admin_mcp_app
from cli.commands.admin_memory_domain import admin_memory_domain_app
from cli.commands.admin_metrics import admin_metrics_app
from cli.commands.admin_news import admin_news_app
from cli.commands.admin_ops_export import admin_ops_export_app
from cli.commands.admin_mirror import admin_mirror_app
from cli.commands.admin_process import admin_process_app
from cli.commands.admin_product_events import admin_product_events_app
from cli.commands.admin_cards import admin_cards_app
from cli.commands.admin_push import admin_push_secret_app
from cli.commands.admin_resources import resources as admin_resources
from cli.commands.admin_search import admin_search_key_app, admin_search_models_app
from cli.commands.admin_semantic import admin_semantic_app
from cli.commands.admin_service_account import service_account_app as admin_service_account_app
from cli.commands.admin_session_analysis import session_analysis_app
from cli.commands.admin_sessions import sessions_app as admin_sessions_app
from cli.commands.admin_sharepoint import admin_sharepoint_app
from cli.commands.admin_skills import admin_skills_app
from cli.commands.admin_sso import admin_sso_app
from cli.commands.admin_store import admin_store_app
from cli.commands.admin_super_admin import super_admin_app as admin_super_admin_app
from cli.commands.admin_support import admin_support_secret_app
from cli.commands.admin_teams import admin_teams_secret_app
from cli.commands.admin_ui_preview import admin_ui_preview_app
from cli.commands.admin_usage import app as admin_usage_app
from cli.commands.admin_user_memory import admin_user_app
from cli.commands.admin_daily_budget import admin_daily_budget_app
from cli.commands.admin_voice import admin_voice_secret_app
from cli.commands.admin_wallet import admin_wallet_app
from cli.commands.agent_connection import access_request_app
from cli.commands.channel import admin_channel_app
from cli.commands.db import db_app as admin_db_app
from cli.commands.memory_admin import memory_admin_app
from cli.lib.local_state import require_local_state
from cli.lib.user_input import not_utf8, read_user_file, read_user_text_or_stdin, unreadable
from src.group_refs import AmbiguousGroup, match_group
from src.group_refs import describe as describe_groups
from src.user_list import USER_LIST_MAX


def column_metadata_repo():
    from src.repositories import column_metadata_repo as _factory

    return _factory()


def user_group_members_repo():
    from src.repositories import user_group_members_repo as _factory

    return _factory()


def user_groups_repo():
    from src.repositories import user_groups_repo as _factory

    return _factory()


def users_repo():
    from src.repositories import users_repo as _factory

    return _factory()


admin_app = typer.Typer(help="Administer the instance (requires membership in the Admin group).")
_SECTION_USERS = "Users & access"
_SECTION_DATA = "Data & sources"
_SECTION_AI = "Agents & AI"
_SECTION_KNOWLEDGE = "Memory & knowledge"
_SECTION_CONTENT = "Content & community"
_SECTION_MONITORING = "Monitoring & telemetry"
_SECTION_INSTANCE = "Instance & operations"
admin_app.add_typer(
    activity_app,
    name="activity",
    help="Show the activity timeline, health pulse and sync history.",
    rich_help_panel=_SECTION_MONITORING,
)
admin_app.command(
    "ask",
    help="Ask a natural-language question about telemetry.",
    rich_help_panel=_SECTION_MONITORING,
)(admin_ask)
admin_app.command(
    "resources",
    help="Show the data disk, synced extracts size, memory and CPU of the server.",
    rich_help_panel=_SECTION_MONITORING,
)(admin_resources)
admin_app.add_typer(admin_metrics_app, name="metrics", rich_help_panel=_SECTION_DATA)
admin_app.add_typer(
    admin_sessions_app,
    name="sessions",
    help="Browse Claude Code sessions across all users.",
    rich_help_panel=_SECTION_MONITORING,
)
admin_app.add_typer(
    session_analysis_app,
    name="session-analysis",
    help="Check session analysis and curate the Conversation Taxonomy.",
    rich_help_panel=_SECTION_MONITORING,
)
admin_app.add_typer(admin_store_app, name="store", rich_help_panel=_SECTION_CONTENT)
admin_app.add_typer(admin_news_app, name="news", rich_help_panel=_SECTION_CONTENT)
admin_app.add_typer(memory_admin_app, name="memory", rich_help_panel=_SECTION_KNOWLEDGE)
admin_app.add_typer(admin_data_request_app, name="data-request", rich_help_panel=_SECTION_KNOWLEDGE)
# The module is still called `admin_usage`; the group is `telemetry`.
admin_app.add_typer(
    admin_usage_app,
    name="telemetry",
    help="Export telemetry and run admin queries on it.",
    rich_help_panel=_SECTION_MONITORING,
)
admin_app.add_typer(
    admin_data_package_app,
    name="data-package",
    help="Create, list, change and delete data packages.",
    rich_help_panel=_SECTION_DATA,
)
admin_app.add_typer(
    admin_memory_domain_app,
    name="memory-domain",
    help="Create, list, change and delete memory domains.",
    rich_help_panel=_SECTION_KNOWLEDGE,
)
admin_app.add_typer(
    admin_digest_app,
    name="digest",
    help="Create, list, change and delete maintained digests.",
    rich_help_panel=_SECTION_KNOWLEDGE,
)
admin_app.add_typer(
    admin_channel_app,
    name="channel",
    help="List, archive and delete team channels on the instance.",
    rich_help_panel=_SECTION_CONTENT,
)
admin_app.add_typer(
    admin_artifacts_app,
    name="artifacts",
    help="Manage artifacts across the instance: usage, ownership and cleanup.",
    rich_help_panel=_SECTION_CONTENT,
)
admin_app.add_typer(
    admin_artifact_guests_app,
    name="artifact-guests",
    help="End artifact guest sessions and replace the guest sign-in key.",
    rich_help_panel=_SECTION_CONTENT,
)
admin_app.add_typer(
    admin_brain_artifacts_app,
    name="brain-artifacts",
    help="Add the Final artifacts that were never decided to the Brain, in batches.",
    rich_help_panel=_SECTION_CONTENT,
)
admin_app.add_typer(
    admin_ops_export_app,
    name="ops-export",
    help="Configure and monitor the ops export to Keboola Storage.",
    rich_help_panel=_SECTION_MONITORING,
)
admin_app.add_typer(
    admin_mirror_app,
    name="mirror",
    help="Copy sessions and Brain knowledge from a source instance (instance mirror).",
    rich_help_panel=_SECTION_MONITORING,
)
admin_app.add_typer(
    admin_product_events_app,
    name="product-events",
    help="Configure and test product-event reporting.",
    rich_help_panel=_SECTION_MONITORING,
)
admin_user_app.add_typer(admin_daily_budget_app, name="daily-budget")
admin_app.add_typer(
    admin_user_app,
    name="user",
    help="One person's memory, Personal Knowledge Repository or daily AI budget.",
    rich_help_panel=_SECTION_USERS,
)
admin_app.add_typer(
    admin_knowledge_repo_app,
    name="knowledge-repo",
    help="Counts and sizes of Personal Knowledge Repositories, never their content.",
    rich_help_panel=_SECTION_USERS,
)
admin_app.add_typer(
    admin_agents_app,
    name="agents",
    help="Act on any person's agent, such as transferring its ownership.",
    rich_help_panel=_SECTION_AI,
)
knowledge_app = typer.Typer(help="Manage knowledge packaging for collections.")
knowledge_app.add_typer(
    admin_knowledge_packaging_app,
    name="packaging",
    help="Package each collection's knowledge into a downloadable file.",
)
admin_app.add_typer(knowledge_app, name="knowledge", rich_help_panel=_SECTION_KNOWLEDGE)
admin_app.add_typer(
    admin_db_app,
    name="db",
    help="Manage the database that holds the instance's own state.",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(
    admin_sso_app,
    name="sso",
    help="Configure external single sign-on (Entra ID, Okta or generic OIDC).",
    rich_help_panel=_SECTION_USERS,
)
admin_app.add_typer(
    admin_group_source_app,
    name="group-source",
    help="Manage group sources that mirror a directory's groups.",
    rich_help_panel=_SECTION_USERS,
)
admin_app.add_typer(
    admin_directory_app,
    name="directory",
    help="Import where people sit in the company and who they report to.",
    rich_help_panel=_SECTION_USERS,
)
admin_app.add_typer(
    admin_jira_secret_app,
    name="jira-secret",
    help="Set the Jira connector's API token and webhook secret.\n\nWrite-only; the values are kept in the server's vault.",
    rich_help_panel=_SECTION_DATA,
)
admin_app.add_typer(
    admin_access_requests_app,
    name="access-requests",
    help="Set up the access request webhook's signing secret.",
    rich_help_panel=_SECTION_USERS,
)
admin_app.add_typer(
    admin_ai_key_app,
    name="ai-key",
    help="Manage the AI features' key, kept in the server's vault.",
    rich_help_panel=_SECTION_AI,
)
admin_app.add_typer(
    admin_sensitivity_key_app,
    name="sensitivity-key",
    help="Manage the session sensitivity provider's token, kept in the server's vault.",
    rich_help_panel=_SECTION_AI,
)
admin_app.add_typer(
    admin_decision_model_key_app,
    name="decision-model-key",
    help="Manage the decision model's token, kept in the server's vault.",
    rich_help_panel=_SECTION_AI,
)
admin_app.command(
    "sensitivity-backfill",
    help="Rate the sessions that ended in a date range, after showing the estimated cost.",
    rich_help_panel=_SECTION_AI,
)(sensitivity_backfill)
admin_app.add_typer(
    admin_support_secret_app,
    name="support-secret",
    help="Set the shared secrets for mirroring issue reports to a support tracker.\n\nWrite-only; the values are kept in the server's vault.",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(
    admin_data_apps_app,
    name="apps",
    help="See every app, hand one to another owner, remove unused ones.",
    rich_help_panel=_SECTION_CONTENT,
)
admin_app.add_typer(
    admin_data_app_files_secret_app,
    name="data-app-files-secret",
    help="Set the object-store credentials for hosted app files.\n\nWrite-only; the values are kept in the server's vault.",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(
    admin_search_key_app,
    name="search-key",
    help="Set the API key for the artifact search models.\n\nWrite-only; the value is kept in the server's vault.",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(
    admin_search_models_app,
    name="search-models",
    help="Check that the artifact search models answer.\n\nCalls the saved settings once with a sample text.",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(
    admin_teams_secret_app,
    name="teams-secret",
    help="Set the Microsoft Teams bot's app password.\n\nWrite-only; the value is kept in the server's vault.",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(
    admin_google_chat_app,
    name="google-chat",
    help="Set up Google Chat notifications: the key and a test message.\n\nThe key is write-only and kept in the server's vault.",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(
    admin_voice_secret_app,
    name="voice-secret",
    help="Set the voice-call secrets: Gemini API key and Twilio credentials.\n\nWrite-only; the values are kept in the server's vault.",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(
    admin_cards_app,
    name="cards",
    rich_help_panel=_SECTION_MONITORING,
)
admin_app.add_typer(
    admin_push_secret_app,
    name="push-secret",
    help="Set the Apple push signing keys for iPhone alerts.\n\nWrite-only; the values are kept in the server's vault.",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(
    admin_service_account_app,
    name="service-account",
    help="Manage service accounts: sign-in-free identities with their own grants.",
    rich_help_panel=_SECTION_USERS,
)
admin_app.add_typer(
    admin_super_admin_app,
    name="super-admin",
    help="Manage super admins, who decide who is a Content admin.",
    rich_help_panel=_SECTION_USERS,
)
admin_app.add_typer(
    admin_sharepoint_app,
    name="sharepoint",
    help="Run SharePoint connector maintenance tasks.",
    rich_help_panel=_SECTION_DATA,
)
admin_app.add_typer(
    admin_process_app,
    name="process",
    help="Restart Agnes's own processes (scheduler, worker, api, gateway).",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(
    admin_doctor_app,
    name="doctor",
    help="Check whether a deployment is ready.\n\nFor a new instance: `agnes admin doctor --new-instance`.",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(
    admin_marketplace_app,
    name="marketplace",
    help="List and sync curated marketplaces, and disable their plugins.",
    rich_help_panel=_SECTION_CONTENT,
)
admin_app.add_typer(
    admin_mcp_app, name="mcp", help="Manage universal MCP sources and their tools.", rich_help_panel=_SECTION_DATA
)
# One semantic-layer admin group (#1707 Block 6). The three groups it replaced
# were split by which endpoint family they called, which is not something a
# reader can guess.
admin_app.add_typer(
    admin_semantic_app,
    name="semantic",
    help="Manage the semantic layer: documents, their sources, and its health.",
    rich_help_panel=_SECTION_DATA,
)
admin_app.add_typer(
    admin_connection_app,
    name="connection",
    help="Manage named source connections, such as several Keboola projects.",
    rich_help_panel=_SECTION_DATA,
)
admin_app.add_typer(
    access_request_app,
    name="connection-access",
    help="Decide people's requests for access to a connection.",
    rich_help_panel=_SECTION_DATA,
)
admin_app.add_typer(
    admin_config_app,
    name="config",
    help="Export or apply the server configuration as reviewable YAML.",
    rich_help_panel=_SECTION_INSTANCE,
)
admin_app.add_typer(admin_skills_app, name="skill", help="Manage contributed skills.", rich_help_panel=_SECTION_CONTENT)
admin_app.add_typer(
    admin_wallet_app,
    name="wallet",
    help="Manage the Agent Wallet: keys, allowances, purchases and reports.",
    rich_help_panel=_SECTION_AI,
)
admin_app.add_typer(
    admin_jobs_app, name="jobs", help="Inspect and manage the background job queue.", rich_help_panel=_SECTION_INSTANCE
)
admin_app.add_typer(
    admin_analytics_app,
    name="analytics",
    help="Migrate the analytics backend to DuckLake.",
    rich_help_panel=_SECTION_DATA,
)
admin_app.add_typer(
    admin_graph_app, name="graph", help="Maintain the knowledge graph.", rich_help_panel=_SECTION_KNOWLEDGE
)
# Retired `agnes admin facts …` verb — see cli/main.py for the rationale.
admin_app.add_typer(admin_graph_app, name="facts", hidden=True)
admin_app.add_typer(
    admin_issue_app,
    name="issue",
    help="Work through issue reports from users: replies and resolution.",
    rich_help_panel=_SECTION_CONTENT,
)
admin_app.add_typer(
    admin_ui_preview_app,
    name="ui-preview",
    help="Review opt-in UI previews: visits, votes and comments.",
    rich_help_panel=_SECTION_MONITORING,
)
admin_app.add_typer(
    admin_conversations_app,
    name="conversations",
    help="Export the conversation corpus for evaluation.",
    rich_help_panel=_SECTION_MONITORING,
)
# Single direct command (mirrors `register-table` / `discover-and-register`):
# LLM-generate descriptions for undescribed tables (#399).
admin_app.command("autodoc-tables", rich_help_panel=_SECTION_DATA)(autodoc_tables)

# Table access policies (design doc §13.2, plan Task 16) — a narrow,
# purpose-specific nested group, mirroring `data-package` / `memory-domain` /
# `connection` / `mcp` / `semantic` above. NOT the generic `agnes admin
# table` catch-all the design doc explicitly rejects hanging noun-verb
# commands off of. Attach/replace/clear stays flat on `update-table --policy`
# (mirrors `--query`); this group is read-only inspection — the stored policy
# (`show`) and a single-persona dry-run (`preview`, §13.1). `preview` is the
# CLI surface Task 14's `POST /policy/preview` EXEMPT classification names.
table_policy_app = typer.Typer(help="Inspect table access policies.")
admin_app.add_typer(table_policy_app, name="table-policy", rich_help_panel=_SECTION_DATA)


@admin_app.command("add-user", rich_help_panel=_SECTION_USERS)
def add_user(
    email: str = typer.Argument(..., help="User email"),
    name: str = typer.Option("", help="User display name"),
    invite: bool = typer.Option(
        False,
        "--invite",
        help=(
            "Also issue an invitation link, to sign-in or to set a password, and email it (needs SMTP_HOST). "
            "The link is printed too, unless the server sends it only by email."
        ),
    ),
):
    """Add a new user, optionally inviting them.

    Without --invite nothing is sent. The person can still sign in with Google,
    Microsoft or SSO if their email domain is allowed there; for password
    sign-in, issue the setup link later with `agnes admin reset-password <email>`.
    An email outside the instance's sign-in domains is refused here: an admin
    confirms that account on the People page of the web UI.
    New users join the Everyone group — to make them admin, add them to the
    Admin group separately:

        agnes admin group add-member <admin-group-id> <email>
    """
    resp = api_post(
        "/api/users",
        json={"email": email, "name": name or email.split("@")[0], "send_invite": invite},
    )
    _exit_on_web_only_refusal(resp)
    if resp.status_code != 201:
        _fail_account(resp)

    data = resp.json()
    typer.echo(f"Created user: {data['email']} (id: {data['id']})")

    if not invite:
        typer.echo(
            "  No invitation sent — the account has no way in yet.\n"
            "  Re-run with --invite next time, or send the setup link now:\n"
            f"    agnes admin reset-password {data['email']}"
        )
        return

    # An invite the server never issued must not read as one that went out —
    # the person would sit waiting for mail that is not coming.
    setup_url = data.get("invite_url")
    if not setup_url and data.get("invite_email_sent"):
        typer.echo(f"  Invitation emailed to {data['email']}.")
        return
    if not setup_url:
        typer.echo(
            "  Invitation requested but the server returned no setup link.\n"
            "  The account exists — do NOT re-run add-user; send the link with:\n"
            f"    agnes admin reset-password {data['email']}",
            err=True,
        )
        raise typer.Exit(1)

    if data.get("invite_email_sent"):
        typer.echo(f"  Invitation emailed to {data['email']}.")
    else:
        typer.echo(
            "  Warning: email transport not configured — send this link to the user yourself.",
            err=True,
        )
    typer.echo(f"  Invitation link: {setup_url}")


@admin_app.command("list-users", rich_help_panel=_SECTION_USERS)
def list_users(as_json: bool = typer.Option(False, "--json")):
    """List all users."""
    resp = api_get("/api/users", params={"limit": USER_LIST_MAX})
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)

    users = resp.json()
    n = len(users)
    if as_json:
        typer.echo(json.dumps(users, indent=2))
    else:
        for u in users:
            status_str = "active" if u.get("active", True) else "DEACTIVATED"
            admin_flag = "admin" if u.get("is_admin") else "user"
            typer.echo(f"  {u['email']:30s} {admin_flag:6s} {status_str:12s} id={u['id'][:8]}")
        typer.echo(f"{n} user{'' if n == 1 else 's'}")
    if n >= USER_LIST_MAX:
        typer.echo(
            f"Warning: the server returns at most {USER_LIST_MAX} users, newest first. "
            "Any older accounts are not listed.",
            err=True,
        )


@admin_app.command("remove-user", rich_help_panel=_SECTION_USERS)
def remove_user(
    user_ref: str = typer.Argument(..., help="User id or email"),
    force: bool = typer.Option(
        False,
        "--force",
        help="For an account that owns owned groups: also delete those groups, "
        "with their members and the table grants on them.",
    ),
):
    """Remove a user."""
    path = f"/api/users/{_resolve_user_id(user_ref)}"
    resp = api_delete(path, params={"delete_owned_groups": "true"}) if force else api_delete(path)
    if resp.status_code == 204:
        typer.echo("User removed.")
        return
    detail = error_detail_object(resp)
    if isinstance(detail, dict) and detail.get("code") == "owns_groups":
        typer.echo(f"Not removed: {detail.get('message')}", err=True)
        typer.echo("Run again with --force to delete the account and its groups.", err=True)
        raise typer.Exit(1)
    typer.echo(f"Failed: {resp.text}", err=True)
    raise typer.Exit(1)


_TABLE_ENFORCEMENT_MODES = ("inherit", "service", "passthrough")


def _checked_enforcement_mode(value: str) -> str:
    mode = value.strip().lower()
    if mode not in _TABLE_ENFORCEMENT_MODES:
        typer.echo(f"Error: --enforcement-mode must be one of {', '.join(_TABLE_ENFORCEMENT_MODES)}", err=True)
        raise typer.Exit(2)
    return mode


@admin_app.command("register-table", rich_help_panel=_SECTION_DATA)
def register_table(
    name: str = typer.Argument(..., help="Table display name (DuckDB view name for BQ)"),
    source_type: str = typer.Option(
        "keboola",
        help="Source type: keboola | bigquery | jira | local | databricks | snowflake | claude_enterprise",
    ),
    bucket: str = typer.Option(
        "",
        help="Source bucket (Keboola), dataset (BigQuery), or schema (Databricks; 'catalog.schema' overrides the default catalog)",
    ),
    source_table: str = typer.Option("", help="Source table name in the bucket/dataset/schema"),
    query_mode: str | None = typer.Option(
        None,
        help=(
            "Query mode: local | remote | materialized (default: decided by the server for keboola, "
            "materialized for databricks/snowflake, remote for bigquery, local otherwise)"
        ),
    ),
    query: str = typer.Option(
        "",
        "--query",
        help=(
            "SQL body for query_mode='materialized' (BigQuery only). Inline SQL or `@path/to.sql` to read from disk."
        ),
    ),
    description: str = typer.Option("", help="Table description"),
    sync_schedule: str = typer.Option(
        "",
        help=(
            "Refresh behaviour: 'on_change' (Keboola only — check Storage every sync "
            "cycle, download only when it changed), 'manual' (never on the automatic "
            "sweep), or a schedule expression ('every 6h' / 'daily 03:00' / "
            "'cron 0 */4 * * *') — downloaded whenever due"
        ),
    ),
    # v26 Keboola sync-strategy support
    sync_strategy: str = typer.Option(
        "full_refresh",
        "--sync-strategy",
        help="Keboola: full_refresh (default) | incremental | partitioned",
    ),
    primary_key: str = typer.Option(
        "",
        "--primary-key",
        help="Primary key column(s), comma-separated. Required for incremental dedup.",
    ),
    incremental_window_days: int = typer.Option(
        None,
        "--incremental-window-days",
        help="Backtrack window applied to last_sync (default 7 at sync time)",
    ),
    max_history_days: int = typer.Option(
        None,
        "--max-history-days",
        help="Cap on first-sync history depth (None = unbounded)",
    ),
    where_filters_json: str = typer.Option(
        "",
        "--where-filters-json",
        help=(
            "JSON array of {column, operator, values}. Inline JSON or "
            "@path/to/filters.json. Date placeholders supported: "
            "{{today}}, {{last_week}}, {{last_3_months}}, etc. "
            "(see connectors.keboola.where_filters for the full list). "
            "Filters force the SDK extraction path (slower than the "
            "DuckDB extension); use only when needed."
        ),
    ),
    partition_by: str = typer.Option(
        "",
        "--partition-by",
        help="Date column driving partition keys (required for partitioned strategy)",
    ),
    partition_granularity: str = typer.Option(
        "",
        "--partition-granularity",
        help="day | month (default) | year — for partitioned strategy",
    ),
    initial_load_chunk_days: int = typer.Option(
        None,
        "--initial-load-chunk-days",
        help="Chunk size for partitioned first-sync chunked initial load (default 30)",
    ),
    server_only: bool = typer.Option(
        False,
        "--server-only",
        help=(
            "Keep the table server-side: queryable via `agnes query --remote`, "
            "listed in the catalog, but its parquet is never downloaded by "
            "`agnes pull`. Only valid with --query-mode local|materialized."
        ),
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Run validation + (BQ) source-side check without writing to the registry",
    ),
    connection_id: str = typer.Option(
        None,
        "--connection-id",
        help=(
            "Pin this table to a named source connection (source_connections.id). "
            "NULL uses the default connection for the row's source_type."
        ),
    ),
    enforcement_mode: str = typer.Option(
        None,
        "--enforcement-mode",
        help=(
            "BigQuery only: inherit (follow the table's connection), service (read as the "
            "connection's service identity) or passthrough (read as each user's own Google credential)."
        ),
    ),
):
    """Register a single table.

    Modes:
    - **local** (Keboola): batch pull, parquet on disk. Requires
      `--bucket`; `--source-table` defaults to the registered `name`.
    - **materialized** (Keboola): Storage API export to parquet. Requires
      `--bucket`; `--source-table` defaults to the registered `name`. Without
      `--query-mode` the server picks the Keboola mode.
    - **remote** (BigQuery): view only, queries go to BQ. Requires
      `--bucket`; `--source-table` defaults to the registered `name`.
    - **materialized** (BigQuery): server-side scheduled SQL → parquet.
      Requires `--query` (inline or `@file.sql`) AND `--bucket` (BQ
      dataset of the destination identifier). `--source-table` defaults
      to the registered `name` when omitted; explicit override is rare.
      Note: `agnes schema <name>` builds the BQ identifier as
      `bq.<bucket>.<source_table>` even for materialized rows, so an
      empty `--bucket` here registers the row but breaks subsequent
      schema/describe calls.

    `--dry-run` goes through /precheck and registers nothing: BigQuery remote
    rows are looked up in BigQuery, Keboola rows are checked against Storage,
    other materialized rows are only validated.
    """
    from pathlib import Path

    if query_mode is None:
        if source_type == "bigquery":
            query_mode = "remote"
        elif source_type in ("databricks", "snowflake", "claude_enterprise"):
            query_mode = "materialized"
        elif source_type != "keboola":
            query_mode = "local"

    # Resolve --query @file.sql shorthand.
    source_query = ""
    if query:
        if query.startswith("@"):
            sql_path = Path(query[1:])
            if not sql_path.exists():
                typer.echo(f"Error: SQL file not found: {sql_path}", err=True)
                raise typer.Exit(2)
            source_query = read_user_file(sql_path).strip()
        else:
            source_query = query.strip()

    # Keboola materialized rows can omit --query: a NULL source_query means
    # "full-table export via Storage API export-async" (see v25→v26
    # migration notes). Databricks materialized rows can omit it too — the
    # server generates the full-table dump SQL from --bucket/--source-table
    # (+ data_source.databricks.catalog). For BigQuery materialized rows,
    # --query is still required — BQ has no analogous "full table" semantic
    # at the registry layer (the path is a SELECT against
    # `<project>.<dataset>.<table>`, which the admin must spell out).
    if (
        query_mode == "materialized"
        and not source_query
        and source_type not in ("keboola", "databricks", "snowflake", "claude_enterprise")
    ):
        typer.echo(
            "Error: --query-mode materialized requires --query (literal SQL or @path.sql) for source_type="
            + source_type,
            err=True,
        )
        raise typer.Exit(2)

    # Bucket is load-bearing on materialized rows. For BQ it backs the
    # destination identifier (`agnes schema <name>` builds `bq."<bucket>"."
    # <src>"` from it; an empty bucket trips "unsafe BQ identifier in
    # registry" at query time). For Keboola it's the bucket id passed to
    # `/v2/storage/tables/<bucket>.<source_table>/export-async` — without
    # it the export call would 404. Same requirement, different rationale.
    if query_mode == "materialized" and not bucket and source_type != "claude_enterprise":
        typer.echo(
            "Error: --query-mode materialized requires --bucket (the "
            "BQ dataset / Keboola bucket id for the source identifier).",
            err=True,
        )
        raise typer.Exit(2)

    # --server-only suppresses *distribution* of a server-stored parquet. A
    # remote row has none (every query goes live upstream), so the pairing is
    # incoherent — the same check the server-side validator makes
    # (RegisterTableRequest._check_server_only_query_mode). Fail before the
    # round-trip so the operator sees the conflict immediately.
    if server_only and query_mode == "remote":
        typer.echo(
            "Error: --server-only is only valid with --query-mode local or "
            "materialized (a 'remote' table has no server-stored parquet to "
            "suppress from agnes pull).",
            err=True,
        )
        raise typer.Exit(2)

    payload = {
        "name": name,
        "source_type": source_type,
        "bucket": bucket,
        "source_table": source_table or name,
        "description": description,
    }
    if query_mode is not None:
        payload["query_mode"] = query_mode
    # Omit empty optional fields so the server-side validator doesn't see
    # `source_query=""` on a remote/local row (which would trigger the
    # "source_query forbidden" branch).
    if source_query:
        payload["source_query"] = source_query
    if sync_schedule:
        payload["sync_schedule"] = sync_schedule
    if connection_id is not None:
        payload["connection_id"] = connection_id
    if enforcement_mode is not None:
        payload["enforcement_mode"] = _checked_enforcement_mode(enforcement_mode)

    # v26 sync-strategy support fields. Always send sync_strategy (it has a
    # default). Send the rest only when the operator set them — empty/None
    # → omit so the server stores NULL.
    payload["sync_strategy"] = sync_strategy
    if primary_key:
        payload["primary_key"] = [c.strip() for c in primary_key.split(",") if c.strip()]
    if incremental_window_days is not None:
        payload["incremental_window_days"] = incremental_window_days
    if max_history_days is not None:
        payload["max_history_days"] = max_history_days
    if partition_by:
        payload["partition_by"] = partition_by
    if partition_granularity:
        payload["partition_granularity"] = partition_granularity
    if initial_load_chunk_days is not None:
        payload["initial_load_chunk_days"] = initial_load_chunk_days
    # Omit when false — the server defaults to false, so an unflagged
    # registration sends the same body it sent before this flag existed.
    if server_only:
        payload["server_only"] = True
    if where_filters_json:
        # Inline JSON or @path/to.json
        if where_filters_json.startswith("@"):
            wf_path = Path(where_filters_json[1:])
            if not wf_path.exists():
                typer.echo(f"Error: where_filters file not found: {wf_path}", err=True)
                raise typer.Exit(2)
            wf_text = read_user_file(wf_path)
        else:
            wf_text = where_filters_json
        try:
            import json as _json

            payload["where_filters"] = _json.loads(wf_text)
        except _json.JSONDecodeError as e:
            typer.echo(f"Error: --where-filters-json is not valid JSON: {e}", err=True)
            raise typer.Exit(2) from e

    if dry_run:
        # Hits /precheck — no DB write, but for BQ does a real
        # bigquery.Client(project).get_table() round-trip so the operator
        # gets the same NotFound / Forbidden error they'd see at
        # registration time, before committing.
        resp = api_post("/api/admin/register-table/precheck", json=payload)
        if resp.status_code == 200:
            data = resp.json()
            t = data.get("table") or {}
            typer.echo("[DRY RUN] precheck OK")
            for warning in data.get("warnings") or []:
                typer.echo(f"  Warning: {warning}")
            typer.echo(f"  name:         {t.get('name')}")
            typer.echo(f"  source_type:  {t.get('source_type')}")
            typer.echo(f"  bucket:       {t.get('bucket')}")
            typer.echo(f"  source_table: {t.get('source_table')}")
            if t.get("project_id"):
                typer.echo(f"  project_id:   {t.get('project_id')}")
            if t.get("rows") is not None:
                typer.echo(f"  rows:         {t.get('rows'):,}")
            if t.get("size_bytes") is not None:
                typer.echo(f"  size_bytes:   {t.get('size_bytes'):,}")
            cols = t.get("columns") or []
            if cols:
                typer.echo(f"  columns ({len(cols)}):")
                for c in cols:
                    typer.echo(f"    - {c.get('name'):<32s} {c.get('type', '')}")
            return
        typer.echo(f"Precheck failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)

    resp = api_post("/api/admin/register-table", json=payload)
    # 200 (BQ sync materialize OK), 201 (legacy non-BQ), and 202 (BQ
    # background materialize) are all success.
    if resp.status_code in (200, 201, 202):
        if resp.status_code == 202:
            typer.echo(f"Registered (materializing in background): {name}")
        else:
            typer.echo(f"Registered: {name}")

        # TCRD-277 item 2: a row registered with no `source_connections` row
        # of its source_type at all (a fresh instance's bootstrap-permissive
        # validator lets this through) answers `status: "registered_
        # unverified"` instead of `"registered"` — surface it here or the
        # operator has no way to tell the two apart from this command's
        # output.
        try:
            body = resp.json()
        except Exception:
            body = {}
        for warning in body.get("warnings") or []:
            typer.echo(f"  Warning: {warning}")
        if body.get("status") == "registered_unverified":
            typer.echo(
                f"  Note: no {source_type} connection is configured on this instance — "
                "this table may never sync. Add one via /admin/data-sources."
            )

        # Post-success hints. Two operator gotchas this catches:
        #
        # 1. `agnes pull` does not auto-materialize newly-registered
        #    rows — registration adds a registry row, but the parquet
        #    is built only when the scheduler tick runs (or first-sync
        #    is triggered manually). Without this hint operators see
        #    "Updated 0 tables" on `agnes pull` and assume something
        #    is broken.
        # 2. `register-table` does NOT auto-grant. `agnes catalog`
        #    filters per-user via `resource_grants`, so operators
        #    other than the registering admin won't see the new row
        #    until a grant is created.
        #
        # Hint #1 only fires for `local` and `materialized` (the modes
        # that actually produce a parquet); 202-async path covers a
        # different signal, so don't double-message there.
        if query_mode in (None, "local", "materialized") and resp.status_code != 202:
            typer.echo(
                "  Next: run `agnes setup first-sync` to materialize the parquet (or wait for the scheduler tick)."
            )
        typer.echo(
            f"  Note: register-table does not auto-grant. Run "
            f"`agnes admin grant create <group> table {name}` to "
            f"make this visible in `agnes catalog` for non-admin users."
        )
        # Third hint: BQ-remote rows can fail at first analyst query if the
        # SA lacks dataViewer/jobUser. Pointing at the smoke command
        # surfaces the failure at registration time, not 30 minutes later.
        if query_mode == "remote":
            typer.echo(
                f"  Note: this is a remote-query table. Verify the SA can read it:\n"
                f'    agnes query --remote "SELECT COUNT(*) FROM {name}"\n'
                f'  If it 403s, see docs/admin/query-modes.md → "BigQuery → IAM".'
            )
    elif resp.status_code == 409:
        typer.echo(f"Already exists: {name}")
    else:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)


@admin_app.command("discover-and-register", rich_help_panel=_SECTION_DATA)
def discover_and_register(
    source_type: str = typer.Option("keboola", help="Source type: keboola"),
    token: str = typer.Option(None, help="Keboola Storage API token"),
    url: str = typer.Option(None, help="Keboola stack URL"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be registered"),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Discover all tables from a Keboola source and register them."""
    import os

    import httpx

    if source_type != "keboola":
        typer.echo(
            f"Discovery is not implemented for source_type='{source_type}'. "
            "Only Keboola Storage API discovery is supported; "
            "register individual tables with `agnes admin register-table`.",
            err=True,
        )
        raise typer.Exit(2)

    kbc_token = token or os.environ.get("KEBOOLA_STORAGE_TOKEN", "")
    kbc_url = url or os.environ.get("KEBOOLA_STACK_URL", "")

    if not kbc_token or not kbc_url:
        typer.echo("Need KEBOOLA_STORAGE_TOKEN and KEBOOLA_STACK_URL (env or --token/--url)", err=True)
        raise typer.Exit(1)

    typer.echo(f"Discovering tables from {kbc_url}...")
    resp = httpx.get(f"{kbc_url.rstrip('/')}/v2/storage/tables", headers={"X-StorageApi-Token": kbc_token}, timeout=30)
    resp.raise_for_status()
    tables = resp.json()
    typer.echo(f"Found {len(tables)} tables")

    if as_json and dry_run:
        typer.echo(
            json.dumps(
                [
                    {
                        "id": t["id"],
                        "name": t["name"],
                        "bucket": t.get("bucket", {}).get("id", ""),
                        "rows": t.get("rowsCount", 0),
                    }
                    for t in tables
                ],
                indent=2,
            )
        )
        return

    registered = 0
    skipped = 0
    errors = 0

    for t in tables:
        name = t["name"]
        bucket_id = t.get("bucket", {}).get("id", "")

        if dry_run:
            typer.echo(f"  [DRY RUN] {name:30s} bucket={bucket_id:20s} rows={t.get('rowsCount', 0):>10,}")
            continue

        # Keboola tables always go through the Storage API export-async
        # path (`materialize_query`), which is `query_mode='materialized'`
        # in the registry. A NULL source_query means "full table export"
        # — same effective semantics the old 'local' mode gave, but via
        # the Storage API instead of the DuckDB extension. See
        # connectors/keboola/storage_api.py + the v25→v26 migration.
        resp = api_post(
            "/api/admin/register-table",
            json={
                "name": name,
                "source_type": source_type,
                "bucket": bucket_id,
                "source_table": name,
                "query_mode": "materialized",
                "description": f"Auto-discovered from {source_type}",
            },
        )

        # 200 (synchronous materialize), 201 (legacy non-BQ insert),
        # and 202 (background materialize) are all success — mirrors
        # the matrix in the single-table register-table command. Pre-fix
        # this only accepted 201, so every successful BQ row counted as
        # an error (review NIT 6 in #119).
        if resp.status_code in (200, 201, 202):
            registered += 1
            suffix = " (materializing in background)" if resp.status_code == 202 else ""
            typer.echo(f"  ✓ {name}{suffix}")
        elif resp.status_code == 409:
            skipped += 1
        else:
            errors += 1
            typer.echo(f"  ✗ {name}: {error_detail(resp)}")

    if not dry_run:
        typer.echo(f"\nDone: {registered} registered, {skipped} already existed, {errors} errors")


@admin_app.command("sync", rich_help_panel=_SECTION_DATA)
def sync(
    source: str = typer.Option(
        None,
        "--source",
        help=(
            "Restrict the rebuild to one source_type (keboola | bigquery | "
            "jira | local | databricks). Omit for a full sweep of every registered table."
        ),
    ),
    tables: list[str] = typer.Argument(
        None,
        help="Optional table ids to rebuild (default: all due tables).",
    ),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Trigger a data sync.

    `--source` scopes a partial rebuild to one source.

    Posts to `/api/sync/trigger`, which enqueues a `data-refresh` job
    (worker runtime, wave-2B) instead of running the sync inline;
    `--source` is passed through as the `?source=` query param so only
    that source's local + materialized rows are rebuilt, leaving the
    other source's extract untouched. Returns 409 (with the in-flight
    job's `job_id`) if a `data-refresh` job is already queued or running —
    poll it with `agnes admin jobs show <job_id>`.
    """
    params = {"source": source} if source else None
    json_body = {"tables": list(tables)} if tables else None
    resp = api_post("/api/sync/trigger", params=params, json=json_body)

    if resp.status_code == 409:
        detail = error_detail_object(resp)
        job_id = detail.get("job_id") if isinstance(detail, dict) else None
        msg = "A sync is already in progress — try again shortly."
        if job_id:
            msg += f" (job_id={job_id}, check `agnes admin jobs show {job_id}`)"
        typer.echo(msg, err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)

    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
    else:
        scope = data.get("source", "all")
        which = data.get("tables", "all")
        job_id = data.get("job_id")
        suffix = f" (job_id={job_id})" if job_id else ""
        typer.echo(f"Sync triggered (source={scope}, tables={which}).{suffix}")


@admin_app.command("sync-cancel", rich_help_panel=_SECTION_DATA)
def sync_cancel(
    job_id: str = typer.Argument(
        None,
        help="The data-refresh job to cancel (default: every queued or running data sync).",
    ),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Cancel a queued or running data sync.

    Posts to `/api/sync/cancel`. A running Keboola extractor is stopped at the
    worker's next heartbeat; see the Admin guide for what data and temporary
    files a cancelled run leaves. The scheduler
    starts a new sync on every tick (every 15 minutes by default), so set a
    table's schedule to manual to keep it from syncing again.
    """
    resp = api_post("/api/sync/cancel", json={"job_id": job_id} if job_id is not None else None)
    if resp.status_code == 409:
        detail = error_detail_object(resp)
        if isinstance(detail, dict) and detail.get("error") == "sync_not_active":
            typer.echo(f"Sync job {job_id} has already finished ({detail.get('status')}).", err=True)
        else:
            typer.echo("No data sync is queued or running.", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    for job in data.get("cancelled") or []:
        typer.echo(f"Cancelled {job.get('was')} sync job {job.get('job_id')}.")
    typer.echo(data.get("message", ""))


@admin_app.command("list-tables", rich_help_panel=_SECTION_DATA)
def list_tables(as_json: bool = typer.Option(False, "--json")):
    """List registered tables."""
    resp = api_get("/api/admin/registry")
    if resp.status_code != 200:
        typer.echo(f"Failed: {resp.text}", err=True)
        raise typer.Exit(1)

    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
    else:
        typer.echo(f"Registered tables: {data['count']}")
        for t in data["tables"]:
            # `or` rather than `.get(key, default)`: `bucket` is nullable in
            # table_registry (every non-Keboola row has none) and the key IS
            # present carrying null, so a default never fired and `None` hit a
            # `:20s` format spec — TypeError, listing dead after the header.
            typer.echo(
                f"  {t.get('name') or '?':30s} src={t.get('source_type') or '?':10s} "
                f"mode={t.get('query_mode') or '?':6s} bucket={t.get('bucket') or '':20s}"
            )
            # #754 — surface WHY a table shows 0 rows synced (sync_state's
            # status + persisted skip-reason/error), so "N total, 0 synced"
            # is explained right here instead of requiring a separate
            # `GET /api/admin/registry` inspection.
            sync_status = t.get("last_sync_status")
            if sync_status:
                line = f"    sync={sync_status}"
                reason = t.get("last_sync_error")
                if reason:
                    line += f" ({reason})"
                typer.echo(line)
            if t.get("last_sync_wait_until"):
                typer.echo(f"    waiting for disk until {t['last_sync_wait_until']}")


@admin_app.command("unregister-table", rich_help_panel=_SECTION_DATA)
def unregister_table(
    table_id: str = typer.Argument(..., help="Table id to unregister"),
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help="Skip the confirmation prompt (for scripts).",
    ),
    confirm_widen: bool = typer.Option(
        False,
        "--confirm-widen",
        help="Apply even when BigQuery tables would stop reading as each person and read as the service identity",
    ),
):
    """Unregister a table from the registry.

    Calls `DELETE /api/admin/registry/{table_id}`. The server unhooks the
    master view, removes the canonical parquet for materialized rows, and
    clears the matching `sync_state` row. Issue #177.
    """
    if not yes:
        typer.echo(f"About to unregister table: {table_id}")
        if not typer.confirm("Continue?"):
            typer.echo("Aborted.")
            raise typer.Exit(0)
    resp = api_delete(
        f"/api/admin/registry/{table_id}", **({"params": {"confirm_widen": "true"}} if confirm_widen else {})
    )
    if resp.status_code == 204:
        typer.echo(f"Unregistered: {table_id}")
        return
    if resp.status_code == 404:
        typer.echo(f"Not registered: {table_id}", err=True)
        raise typer.Exit(1)
    detail = _response_detail(resp)
    _echo_refusal_fix(detail, resp.status_code)
    typer.echo(f"Failed: {detail}", err=True)
    raise typer.Exit(1)


def _response_detail(resp):
    try:
        return resp.json().get("detail", resp.text)
    except Exception:
        return resp.text


def _echo_refusal_fix(detail, status_code: int) -> None:
    if isinstance(detail, dict) and detail.get("fix"):
        typer.echo(f"Refused ({detail.get('reason', status_code)}): {detail['fix']}.", err=True)
        raise typer.Exit(1)
    if isinstance(detail, dict) and detail.get("reason") == "enforcement_mode_would_widen":
        from cli.error_render import render_error

        typer.echo(render_error(status_code, {"detail": detail}), err=True)
        typer.echo("  Next: re-run with --confirm-widen to apply it.", err=True)
        raise typer.Exit(1)


@admin_app.command("update-table", rich_help_panel=_SECTION_DATA)
def update_table(
    table_id: str = typer.Argument(..., help="Table id to update"),
    name: str = typer.Option(None, "--name", help="New display name"),
    bucket: str = typer.Option(None, "--bucket", help="New bucket / dataset"),
    source_table: str = typer.Option(None, "--source-table", help="New source table name"),
    query_mode: str = typer.Option(
        None,
        "--query-mode",
        help="New query mode: local | remote | materialized",
    ),
    query: str = typer.Option(
        None,
        "--query",
        help=(
            "New SQL body for query_mode='materialized' (BigQuery). "
            "Inline SQL or `@path/to.sql` to read from disk. Use "
            "`--query=` (empty value) to clear."
        ),
    ),
    description: str = typer.Option(None, "--description", help="New description"),
    sync_schedule: str = typer.Option(
        None,
        "--sync-schedule",
        help=(
            "New refresh behaviour: 'on_change' (Keboola only — check Storage every "
            "sync cycle, download only when it changed), 'manual' (never on the "
            "automatic sweep), or a schedule expression ('every 6h' / 'daily 03:00' / "
            "'cron 0 */4 * * *') — downloaded whenever due"
        ),
    ),
    source_type: str = typer.Option(
        None,
        "--source-type",
        help="Change source type. Rare — most edits keep this fixed.",
    ),
    server_only: bool | None = typer.Option(
        None,
        "--server-only/--no-server-only",
        help=(
            "Toggle server-side-only distribution (#607): keep the table "
            "queryable via `agnes query --remote` without `agnes pull` ever "
            "downloading it. A table must be --server-only (or "
            "--query-mode remote) before an access policy can be attached "
            "(design doc §3.1)."
        ),
    ),
    policy: str = typer.Option(
        None,
        "--policy",
        help=(
            "New SQL access-policy body (table access policies design doc "
            "§13.2). Must be `@path/to.sql` — unlike --query, inline SQL is "
            "not accepted (policies are typically multi-line). Use "
            "`--policy=` (empty value) to clear the policy. Requires "
            "--policy-note when setting a non-empty body."
        ),
    ),
    policy_note: str = typer.Option(
        None,
        "--policy-note",
        help="Why this access policy exists. Required whenever --policy sets a non-empty body.",
    ),
    policy_mapping: bool | None = typer.Option(
        None,
        "--policy-mapping/--no-policy-mapping",
        help=(
            "Mark/unmark this table as referenceable from another table's "
            "access-policy body (design doc §15) — e.g. a person-to-cost-centre "
            "mapping table a policy joins against. Marking does NOT itself "
            "grant analysts access to the table."
        ),
    ),
    connection_id: str = typer.Option(
        None,
        "--connection-id",
        help=(
            "Pin this table to a named source connection (source_connections.id). "
            "`--connection-id=` (empty value) returns it to the default connection for the row's source_type."
        ),
    ),
    enforcement_mode: str = typer.Option(
        None,
        "--enforcement-mode",
        help=(
            "BigQuery only: inherit (follow the table's connection), service (read as the "
            "connection's service identity) or passthrough (read as each user's own Google credential)."
        ),
    ),
    retire: bool | None = typer.Option(
        None,
        "--retire/--unretire",
        help=(
            "Mark the table retired: every read of it answers that it was retired, naming --replaced-by to "
            "anyone who can read that table, plus --retired-note. --unretire clears the mark. Needs the "
            "table_retirement switch."
        ),
    ),
    replaced_by: str = typer.Option(
        None,
        "--replaced-by",
        help="Id of the registered table that replaces a retired one. `--replaced-by=` (empty value) clears it.",
    ),
    retired_note: str = typer.Option(
        None,
        "--retired-note",
        help="Short note shown with the retired refusal to everyone who reads the table (at most 500 characters).",
    ),
    confirm_widen: bool = typer.Option(
        False,
        "--confirm-widen",
        help="Apply even when BigQuery tables would stop reading as each person and read as the service identity",
    ),
):
    """Update a registered table.

    Calls `PUT /api/admin/registry/{table_id}` with only the supplied
    fields. Field omitted → unchanged. Issue #177.

    For BQ rows, the server schedules a background rebuild so the master
    view picks up the change without waiting for the next scheduled sync.
    Switching `query_mode` away from `materialized` clears the stale
    `source_query` automatically.

    `--policy` / `--policy-note` / `--policy-mapping` attach, replace, or
    clear the table's access policy (design doc §13.2); inspect the result
    with `agnes admin table-policy show|preview`.

    `--retire --replaced-by <id> --retired-note "..."` retires a table that
    another one replaces; `--unretire` restores it.
    """
    from pathlib import Path

    payload: dict = {}
    if name is not None:
        payload["name"] = name
    if bucket is not None:
        payload["bucket"] = bucket
    if source_table is not None:
        payload["source_table"] = source_table
    if query_mode is not None:
        payload["query_mode"] = query_mode
    if description is not None:
        payload["description"] = description
    if sync_schedule is not None:
        payload["sync_schedule"] = sync_schedule
    if source_type is not None:
        payload["source_type"] = source_type
    if server_only is not None:
        payload["server_only"] = server_only
    if query is not None:
        if query.startswith("@"):
            sql_path = Path(query[1:])
            if not sql_path.exists():
                typer.echo(f"Error: SQL file not found: {sql_path}", err=True)
                raise typer.Exit(2)
            payload["source_query"] = read_user_file(sql_path).strip()
        else:
            payload["source_query"] = query.strip()
    if policy is not None:
        if policy == "":
            payload["access_policy_sql"] = None
        elif policy.startswith("@"):
            policy_path = Path(policy[1:])
            if not policy_path.exists():
                typer.echo(f"Error: policy SQL file not found: {policy_path}", err=True)
                raise typer.Exit(2)
            payload["access_policy_sql"] = read_user_file(policy_path).strip()
        else:
            typer.echo(
                "Error: --policy requires `@path/to.sql` (inline SQL is not "
                "accepted — access policies are typically multi-line). Use "
                "`--policy=` (empty value) to clear the policy.",
                err=True,
            )
            raise typer.Exit(2)
    if policy_note is not None:
        payload["access_policy_note"] = policy_note
    if policy_mapping is not None:
        payload["policy_mapping"] = policy_mapping
    if connection_id is not None:
        payload["connection_id"] = connection_id or None
    if enforcement_mode is not None:
        payload["enforcement_mode"] = _checked_enforcement_mode(enforcement_mode)
    if retire is not None:
        payload["retired"] = retire
    if replaced_by is not None:
        payload["replaced_by"] = replaced_by or None
    if retired_note is not None:
        payload["retired_note"] = retired_note or None

    if not payload:
        typer.echo(
            "No fields supplied. Pass at least one of --name, --bucket, "
            "--source-table, --query-mode, --query, --description, "
            "--sync-schedule, --source-type, --server-only, --policy, "
            "--policy-note, --policy-mapping, --connection-id, --enforcement-mode, "
            "--retire/--unretire, --replaced-by, --retired-note.",
            err=True,
        )
        raise typer.Exit(2)

    if confirm_widen:
        payload["confirm_widen"] = True
    resp = api_put(f"/api/admin/registry/{table_id}", json=payload)
    if resp.status_code == 200:
        data = resp.json()
        updated = data.get("updated") or sorted(payload.keys())
        typer.echo(f"Updated {table_id}: {', '.join(updated)}")
        warnings = data.get("data_app_share_warnings") or []
        for warning in warnings:
            if warning.get("kind") == "linked":
                typer.echo(
                    f"Warning: linked app {warning['slug']} is shared and declares an affected package", err=True
                )
            else:
                typer.echo(f"Warning: data app {warning['slug']} is shared in owner identity", err=True)
        if warnings and data.get("hint"):
            typer.echo(data["hint"], err=True)
        if data.get("data_app_share_check") == "failed":
            typer.echo("Warning: could not check which shared data apps this policy affects", err=True)
        return
    detail = _response_detail(resp)
    if resp.status_code == 404 and detail == "table_retirement_disabled":
        typer.echo(
            "Failed: retiring tables is off on this server. An admin turns on the `table_retirement` switch "
            "in /admin/server-config first.",
            err=True,
        )
        raise typer.Exit(1)
    if resp.status_code == 404:
        typer.echo(f"Not registered: {table_id}", err=True)
        raise typer.Exit(1)
    _echo_refusal_fix(detail, resp.status_code)
    typer.echo(f"Failed: {detail}", err=True)
    # design doc §3.1 — a policy write rejected because the table is
    # neither query_mode='remote' nor server_only. Name the exact next
    # command instead of leaving the operator to re-derive it from the
    # (already actionable, but generic) server message.
    if "access_policy_requires_undistributed" in str(detail):
        typer.echo(
            f"  Next: agnes admin update-table {table_id} --server-only "
            "(or --query-mode remote) to make the table eligible for a policy.",
            err=True,
        )
    raise typer.Exit(1)


@table_policy_app.command("show")
def table_policy_show(
    table_id: str = typer.Argument(..., help="Table id"),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Show the access policy attached to a table.

    No single-row registry GET exists (only the collection), so this reads
    `GET /api/admin/registry` and picks out the matching row — the same
    approach `list-tables` / `_resolve_user_id` already use.
    """
    resp = api_get("/api/admin/registry")
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)

    row = next((t for t in resp.json().get("tables", []) if t.get("id") == table_id), None)
    if row is None:
        typer.echo(f"Not registered: {table_id}", err=True)
        raise typer.Exit(1)

    sql = row.get("access_policy_sql")
    # #2147: read-only, per-mapping-table health -- present only on a
    # policied row (`GET /api/admin/registry`'s own presence rule; see
    # `app/api/admin.py::list_registry`'s docstring).
    mapping_status = row.get("policy_mapping_status")
    if as_json:
        typer.echo(
            json.dumps(
                {
                    "id": table_id,
                    "access_policy_sql": sql,
                    "access_policy_note": row.get("access_policy_note"),
                    "access_policy_updated_at": row.get("access_policy_updated_at"),
                    "access_policy_updated_by": row.get("access_policy_updated_by"),
                    "policy_mapping": bool(row.get("policy_mapping")),
                    "policy_mapping_status": mapping_status,
                },
                indent=2,
            )
        )
        return

    if not sql:
        typer.echo(f"{table_id}: no access policy attached.")
        if row.get("policy_mapping"):
            typer.echo("  (marked policy_mapping=true — referenceable from other tables' policies)")
        return

    typer.echo(f"Access policy for {table_id}:")
    typer.echo(f"  note:           {row.get('access_policy_note') or ''}")
    typer.echo(f"  updated_by:     {row.get('access_policy_updated_by') or ''}")
    typer.echo(f"  updated_at:     {row.get('access_policy_updated_at') or ''}")
    typer.echo(f"  policy_mapping: {bool(row.get('policy_mapping'))}")
    if mapping_status:
        typer.echo("  mapping status:")
        for entry in mapping_status:
            state = entry.get("state")
            flag = "  <-- broken, see docs/table-access-policies.md" if state in ("empty", "never_synced") else ""
            typer.echo(
                f"    {entry.get('mapping_table')}: {state} (last_sync: {entry.get('last_sync') or 'never'}){flag}"
            )
    typer.echo("  sql:")
    for line in sql.splitlines():
        typer.echo(f"    {line}")


@table_policy_app.command("preview")
def table_policy_preview(
    table_id: str = typer.Argument(..., help="Table id"),
    sql: str = typer.Option(
        None,
        "--sql",
        help=(
            "Preview a CANDIDATE policy body instead of the stored one — "
            "`@path/to.sql` (same rule as `update-table --policy`; never "
            "saved by this command). Omit to preview the stored policy."
        ),
    ),
    as_user: str = typer.Option(
        None, "--as", help="Preview as this real user (id or email), using their LIVE group membership."
    ),
    as_groups: str = typer.Option(
        None,
        "--as-groups",
        help="Preview as an ad-hoc, comma-separated group set — no real user needs to exist.",
    ),
    matrix: bool = typer.Option(
        False,
        "--matrix",
        help=(
            "Run the persona MATRIX (design doc §13.1, issue #2147) instead of a single "
            "chosen persona: every distinct group-set of real users who can reach this "
            "table, plus every group literal the policy body names, each run through the "
            "same single-persona primitive. Mutually exclusive with --as / --as-groups."
        ),
    ),
    personas: str = typer.Option(
        "both",
        "--personas",
        help="With --matrix: which persona families to enumerate — group_sets | policy_groups | both.",
    ),
    limit: int = typer.Option(
        None,
        "--limit",
        help="With --matrix: bound how many distinct group_sets personas are enumerated.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Preview what an access policy shows a chosen persona.

    Runs a stored or candidate access policy as a chosen persona and shows
    what it does (design doc §13.1) — calls
    `POST /api/admin/registry/{id}/policy/preview`, the single-persona
    primitive the admin UI's persona matrix is built from. Exactly one of
    --as / --as-groups selects the persona. Every call is audited
    server-side.

    `--matrix` switches to the persona MATRIX instead
    (`POST .../policy/preview-matrix`, issue #2147) — no persona to choose,
    since it enumerates every one itself.
    """
    from pathlib import Path

    if matrix:
        if as_user is not None or as_groups is not None:
            typer.echo(
                "Error: --matrix enumerates its own personas — it is mutually exclusive with --as / --as-groups.",
                err=True,
            )
            raise typer.Exit(2)
        if personas not in ("group_sets", "policy_groups", "both"):
            typer.echo(
                "Error: --personas must be one of group_sets, policy_groups, both.",
                err=True,
            )
            raise typer.Exit(2)
    elif (as_user is None) == (as_groups is None):
        typer.echo(
            "Error: choose exactly one of --as <user> or --as-groups a,b to select the preview persona.",
            err=True,
        )
        raise typer.Exit(2)

    payload: dict = {}
    if sql is not None:
        if not sql.startswith("@"):
            typer.echo(
                "Error: --sql requires `@path/to.sql` (inline SQL is not accepted — see `update-table --policy`).",
                err=True,
            )
            raise typer.Exit(2)
        sql_path = Path(sql[1:])
        if not sql_path.exists():
            typer.echo(f"Error: SQL file not found: {sql_path}", err=True)
            raise typer.Exit(2)
        payload["sql"] = read_user_file(sql_path).strip()

    if matrix:
        payload["personas"] = personas
        if limit is not None:
            payload["limit"] = limit
        resp = api_post(f"/api/admin/registry/{table_id}/policy/preview-matrix", json=payload)
    else:
        if as_user is not None:
            payload["as_user"] = as_user
        if as_groups is not None:
            payload["as_groups"] = [g.strip() for g in as_groups.split(",") if g.strip()]
        resp = api_post(f"/api/admin/registry/{table_id}/policy/preview", json=payload)

    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail", resp.text)
        except Exception:
            detail = resp.text
        typer.echo(f"Failed: {detail}", err=True)
        raise typer.Exit(1)

    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return

    if matrix:
        _render_policy_preview_matrix(table_id, body)
        return

    rows_visible = body.get("rows_visible", 0)
    rows_total = body.get("rows_total", 0)
    typer.echo(f"Preview for {table_id}: {rows_visible} of {rows_total} row(s) visible")
    verdict = _POLICY_ROW_VERDICTS.get(body.get("row_verdict") or "")
    if verdict:
        typer.echo(f"  verdict: this persona {verdict}")
    _echo_policy_preview_native_execution(body)

    columns = body.get("columns") or []
    if columns:
        typer.echo("  columns:")
        for col in columns:
            marker = " (hidden)" if col.get("hidden") else ""
            typer.echo(f"    {col['name']}{marker}")

    sample = body.get("sample_rows") or []
    if sample:
        typer.echo(f"  sample ({len(sample)} row(s)):")
        for sample_row in sample:
            typer.echo("    " + ", ".join(f"{k}={v}" for k, v in sample_row.items()))

    # design doc §13.2's closing sentence + plan Task 16 deliverable 4: a
    # bare "0" reads identically whether this persona legitimately has no
    # rows or an upstream policy_mapping table (§15) is empty/stale — don't
    # print an unqualified 0. An unresolvable persona (co-drive-style)
    # never reaches this line: it fails the command above, non-zero exit,
    # before any row count is printed.
    if rows_visible == 0 and rows_total > 0:
        typer.echo(
            "  Note: 0 rows visible to this persona — this can be a "
            "legitimate empty slice (the persona genuinely has no matching "
            "rows), or — if the policy joins a mapping table "
            "(policy_mapping=true) — an empty/stale mapping. Run "
            f"`agnes admin table-policy show {table_id}` for the policy body "
            "and `agnes admin list-tables` for the mapping table's sync "
            "status. (An unresolvable persona would have failed this "
            "command outright, above, rather than showing 0 rows.)"
        )


_POLICY_ROW_VERDICTS = {
    "all_rows": "sees every row (the policy decides by identity only)",
    "no_rows": "sees no rows (the policy decides by identity only)",
    "some_rows": "sees some rows although the policy decides by identity only; the table changed between counts",
}

_POLICY_SAMPLE_SKIPPED = {
    "identity_only_policy": "the policy decides by identity only, so each persona sees all rows or none",
    "sampling_unsupported": "this object cannot be sampled and has no DATE, DATETIME or TIMESTAMP column to window by",
    "no_partitioned_window": "no date column prunes partitions, or no day with data was found",
    "window_too_expensive": "a sample window does not fit access_policies.native_preview_max_bytes after the counts",
    "window_price_unknown": "dry runs cannot price reads of this object, so no sample is read",
    "window_failed": "the sample window job failed on the warehouse",
}


def _echo_policy_preview_native_execution(body: dict) -> None:
    native = body.get("native_execution")
    if not native:
        return
    jobs = native.get("job_ids") or []
    method = native.get("sample_method")
    sample = f", sample: {method}" if method else ""
    if method == "tablesample" and native.get("sample_percent") is not None:
        sample += f" {native['sample_percent']:g}%"
    if method == "partition_days":
        sample += f" of {native.get('sample_column')} ({', '.join(native.get('sample_days') or [])})"
    estimated = native.get("estimated_bytes")
    if estimated is None:
        price = "price not visible to dry runs (the cap is split across the jobs)"
    else:
        price = f"~{estimated:,} bytes estimated"
    typer.echo(
        f"  ran on {native.get('dialect')}: {price}, "
        f"{native.get('bytes_billed', 0):,} bytes billed, {len(jobs)} job(s){sample}"
    )
    if native.get("count_filter_column"):
        typer.echo(
            f"  counts exclude rows where {native['count_filter_column']} is null "
            "(the table requires a partition filter)"
        )
    skipped = native.get("sample_skipped_reason")
    if skipped:
        typer.echo(f"  no sample rows: {_POLICY_SAMPLE_SKIPPED.get(skipped, skipped)}")
    if jobs:
        typer.echo(f"  jobs: {', '.join(jobs)}")


def _render_policy_preview_matrix(table_id: str, body: dict) -> None:
    """Human-readable render for `POST .../policy/preview-matrix` (design
    doc §13.1, issue #2147) — a compact table of persona -> rows visible /
    total / hidden / masked, plus the two derived numbers (union coverage,
    pairwise overlap) that catch the two bugs a single-persona preview
    cannot: a policy that is a no-op, and a partition that isn't.
    """
    if body.get("mapping_warning"):
        typer.echo(f"Matrix preview for {table_id}: {body['mapping_warning']}")
        return

    personas = body.get("personas") or []
    rows_total = body.get("rows_total", 0)
    typer.echo(f"Persona matrix for {table_id} ({len(personas)} persona(s), {rows_total} row(s) total):")
    _echo_policy_preview_native_execution(body)
    for persona in personas:
        hidden = persona.get("hidden_columns") or []
        masked = persona.get("masked_columns") or []
        typer.echo(
            f"  {persona['label']:<24s} {persona['rows_visible']:>6} / {persona['rows_total']:<6} row(s) visible"
            f"  (hidden: {len(hidden)}, masked: {len(masked)})"
        )
        verdict = _POLICY_ROW_VERDICTS.get(persona.get("row_verdict") or "")
        if verdict:
            typer.echo(f"    verdict: {verdict}")

    if body.get("truncated"):
        typer.echo("  Note: group-set enumeration was truncated at the configured cap — not every persona is shown.")

    union_coverage = body.get("union_coverage")
    if union_coverage is not None:
        typer.echo(f"  union coverage: {union_coverage:.0%}")
    if body.get("no_op"):
        typer.echo("  WARNING: every persona sees the whole table and the union is 100% — this policy is a NO-OP.")

    overlap = body.get("pairwise_overlap") or []
    if overlap:
        typer.echo("  pairwise overlap:")
        for pair in overlap:
            typer.echo(
                f"    {pair['persona_a']} <-> {pair['persona_b']}: "
                f"{pair['overlap_rows']} row(s) ({pair['overlap_fraction']:.0%})"
            )


@admin_app.command("metadata-show", rich_help_panel=_SECTION_DATA)
def metadata_show(
    table_id: str = typer.Argument(..., help="Table ID to show metadata for"),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Show column metadata for a table."""
    resp = api_get(f"/api/admin/metadata/{table_id}")
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)

    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
    else:
        columns = data.get("columns", [])
        if not columns:
            typer.echo(f"No column metadata for table: {table_id}")
            return
        typer.echo(f"Column metadata for table: {table_id} ({len(columns)} columns)")
        typer.echo(f"  {'COLUMN':<30s} {'BASETYPE':<12s} {'CONFIDENCE':<12s} DESCRIPTION")
        typer.echo("  " + "-" * 80)
        for col in columns:
            typer.echo(
                f"  {col['column_name']:<30s} {col.get('basetype') or '':^12s} "
                f"{col.get('confidence') or '':^12s} {col.get('description') or ''}"
            )


@admin_app.command("metadata-apply", rich_help_panel=_SECTION_DATA)
def metadata_apply(
    proposal_path: str = typer.Argument(..., help="Path to proposal JSON file"),
    push_to_source: bool = typer.Option(False, "--push-to-source", help="Push metadata to Keboola after import"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would change without applying"),
):
    """Apply a metadata proposal JSON to DuckDB."""
    import os
    from pathlib import Path

    if not os.path.exists(proposal_path):
        typer.echo(f"Proposal file not found: {proposal_path}", err=True)
        raise typer.Exit(1)

    try:
        proposal = json.loads(Path(proposal_path).read_text(encoding="utf-8"))
    except OSError as exc:
        unreadable(proposal_path, exc)
    except UnicodeDecodeError as exc:
        not_utf8(proposal_path, exc)
    except json.JSONDecodeError as exc:
        typer.echo(f"Error: {proposal_path} is not valid JSON: {exc}", err=True)
        raise typer.Exit(1) from None
    tables = proposal.get("tables", {}) if isinstance(proposal, dict) else None
    if not isinstance(tables, dict):
        typer.echo(f"Error: {proposal_path} must hold a JSON object with a `tables` mapping", err=True)
        raise typer.Exit(1)
    total = sum(len(t.get("columns", {})) for t in tables.values())

    if dry_run:
        typer.echo(f"[DRY RUN] Would import {total} column(s) from {len(tables)} table(s):")
        for table_id, table_data in tables.items():
            columns = table_data.get("columns", {})
            for col_name, col_data in columns.items():
                typer.echo(
                    f"  {table_id}.{col_name}: basetype={col_data.get('basetype')} "
                    f"description={col_data.get('description')}"
                )
        return

    require_local_state()
    count = column_metadata_repo().import_proposal(proposal_path)
    typer.echo(f"Imported {count} column(s) from proposal.")

    if push_to_source:
        for table_id in tables:
            resp = api_post(f"/api/admin/metadata/{table_id}/push")
            if resp.status_code == 200:
                typer.echo(f"Pushed metadata for {table_id} to source.")
            else:
                typer.echo(f"Failed to push {table_id}: {error_detail(resp)}", err=True)


# ---- User management (#11) ----


def _resolve_user_id(ref: str) -> str:
    """Accept either a UUID or an email; look up email → id via list."""
    if "@" not in ref:
        return ref
    resp = api_get("/api/users", params={"search": ref})
    if resp.status_code != 200:
        typer.echo(f"Could not list users: {resp.text}", err=True)
        raise typer.Exit(1)
    for u in resp.json():
        if u.get("email") == ref:
            return u["id"]
    typer.echo(f"User not found: {ref}", err=True)
    raise typer.Exit(1)


def _exit_on_web_only_refusal(resp) -> None:
    if resp.status_code != 403:
        return
    from cli.error_render import credential_refusal_text

    refusal = credential_refusal_text(error_detail_object(resp), "/admin/users")
    if refusal:
        typer.echo(f"Failed: {refusal}", err=True)
        raise typer.Exit(1)


def _print_user_result(resp, ok_msg: str) -> None:
    if resp.status_code in (200, 204):
        typer.echo(ok_msg)
    else:
        try:
            detail = resp.json().get("detail", resp.text)
        except Exception:
            detail = resp.text
        typer.echo(f"Failed: {detail}", err=True)
        raise typer.Exit(1)


@admin_app.command("set-role", rich_help_panel=_SECTION_USERS)
def set_role(
    user_ref: str = typer.Argument(..., help="User id or email"),
    role: str = typer.Argument(..., help="(removed — see message)"),
):
    """Removed: make a user an admin through group membership instead.

    Roles were replaced by group memberships in v0.25.
    """
    typer.echo(
        "Error: 'agnes admin set-role' was removed in v0.25.\n"
        "  Roles were replaced by group memberships.\n"
        f"  Make {user_ref!r} admin:\n"
        "    agnes admin group list                        # find Admin group id\n"
        f"    agnes admin group add-member <admin-id> {user_ref}\n",
        err=True,
    )
    raise typer.Exit(2)


@admin_app.command("deactivate", rich_help_panel=_SECTION_USERS)
def deactivate(
    user_ref: str = typer.Argument(..., help="User id or email"),
    reassign_artifacts_to: str | None = typer.Option(
        None,
        "--reassign-artifacts-to",
        help="After deactivating, move the Artifacts this person owns to this active user (id or email).",
    ),
):
    """Deactivate a user (blocks login, existing tokens also rejected).

    Prints how many Artifacts the person still owns. With --reassign-artifacts-to
    the new owner is checked first (nobody is deactivated when it is unknown or
    inactive) and the Artifacts are then moved; exits 1 when the move is incomplete.
    """
    from cli.commands.admin_artifacts import print_reassign_summary, reassign_artifacts, resolve_user_id

    uid = _resolve_user_id(user_ref)
    target_id: str | None = None
    if reassign_artifacts_to:
        target_id = resolve_user_id(reassign_artifacts_to)
        if target_id == uid:
            typer.echo("Error: the new owner is the person being deactivated.", err=True)
            raise typer.Exit(1)
        check = api_get(f"/api/users/{target_id}")
        if check.status_code != 200:
            typer.echo(f"Error: cannot use {reassign_artifacts_to} as the new owner: {error_detail(check)}", err=True)
            raise typer.Exit(1)
        target = check.json()
        if not target.get("active", True) or target.get("deactivated_at"):
            typer.echo(f"Error: {reassign_artifacts_to} is not an active account; nobody was deactivated.", err=True)
            raise typer.Exit(1)
    resp = api_post(f"/api/users/{uid}/deactivate")
    _print_user_result(resp, f"Deactivated {user_ref}")
    count_resp = api_get(f"/api/admin/artifacts/owned-by/{uid}", params={"limit": 1})
    if count_resp.status_code != 200:
        typer.echo("Could not check which Artifacts this person owns.", err=True)
        raise typer.Exit(1 if target_id else 0)
    owned = int(count_resp.json().get("artifact_count", 0))
    if owned == 0:
        return
    if target_id is None:
        typer.echo(
            f"{user_ref} still owns {owned} Artifact(s). Move them with: "
            f"agnes admin artifacts reassign --from {user_ref} --to <new owner>"
        )
        return
    typer.echo(f"Reassigning {owned} Artifact(s) to {reassign_artifacts_to} ...")
    summary = reassign_artifacts(uid, target_id, None)
    if not print_reassign_summary(summary):
        typer.echo(
            f"The reassignment is incomplete; {user_ref} is deactivated. Retry with: "
            f"agnes admin artifacts reassign --from {user_ref} --to {reassign_artifacts_to}",
            err=True,
        )
        raise typer.Exit(1)


@admin_app.command("activate", rich_help_panel=_SECTION_USERS)
def activate(user_ref: str = typer.Argument(..., help="User id or email")):
    """Re-activate a deactivated user.

    An account whose email is outside the instance's sign-in domains is
    refused here: an admin activates it on the People page of the web UI."""
    uid = _resolve_user_id(user_ref)
    resp = api_post(f"/api/users/{uid}/activate")
    _exit_on_web_only_refusal(resp)
    _print_user_result(resp, f"Activated {user_ref}")


@admin_app.command("relink-identity", rich_help_panel=_SECTION_USERS)
def relink_identity(user_ref: str = typer.Argument(..., help="User id or email")):
    """Unlink a user's SSO identity so their next sign-in links it again.

    Also removes the user's SharePoint membership snapshot.
    """
    uid = _resolve_user_id(user_ref)
    resp = api_post(f"/api/users/{uid}/identity-relink")
    if resp.status_code != 200:
        typer.echo(f"Error {resp.status_code}: {resp.text}", err=True)
        raise typer.Exit(1)
    body = resp.json()
    typer.echo(
        f"Relinked {user_ref}: identity removed={body['identity_removed']}, "
        f"membership snapshot dropped={body['snapshot_dropped']}"
    )


@admin_app.command("change-email", rich_help_panel=_SECTION_USERS)
def change_email(
    user_ref: str = typer.Argument(..., help="User id or current email"),
    new_email: str = typer.Argument(..., help="The account's new email address"),
    relink: bool = typer.Option(
        False,
        "--relink",
        help="The identity provider created a new user for this person: also remove the account's linked SSO "
        "identity, group-sync links and SharePoint membership snapshot, so the next sign-in links the new one.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would change and change nothing."),
):
    """Change an account's email and move everything keyed by the old address.

    Chats, uploads, the chat workspace and the other records stored under the
    email follow the account. Stops the person's running conversations first.
    """
    uid = _resolve_user_id(user_ref)
    resp = api_post(
        f"/api/users/{uid}/email",
        json={"email": new_email, "relink": relink, "dry_run": dry_run},
        timeout=300.0,
    )
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    body = resp.json()
    if body.get("replay"):
        verb = "Would finish" if body["dry_run"] else "Finished"
        typer.echo(
            f"{verb} the file move of the earlier change {body['old_email']} -> {body['new_email']}; "
            "the account already has the new address and no rows were rewritten"
        )
    else:
        verb = "Would change" if body["dry_run"] else "Changed"
        suffix = " (preview, nothing was changed)" if body["dry_run"] else ""
        typer.echo(f"{verb} {body['old_email']} -> {body['new_email']}{suffix}")
    for column, counts in sorted(body["rewritten"].items()):
        if counts["before"] or counts["moved"] or counts["kept_conflict"] or counts.get("kept_invalid", 0):
            typer.echo(
                f"  {column}: moved {counts['moved']} of {counts['before']}, kept {counts['kept_conflict']}, "
                f"invalid {counts.get('kept_invalid', 0)}"
            )
    if body["orphans_replaced"]:
        typer.echo(f"  replaced {body['orphans_replaced']} orphaned row(s) already under the new address")
    for column, count in sorted(body["orphans_adopted"].items()):
        typer.echo(f"  {column}: adopted {count} row(s) already under the new address")
    for path, outcome in sorted(body["files"].items()):
        typer.echo(f"  file {path}: {outcome}")
    if body["relinked"]:
        typer.echo("  sign-in links removed; the next sign-in links the identity it asserts")
    if body["linked_identity_warning"]:
        typer.echo(
            "Warning: this account has a linked SSO identity; its next SSO sign-in sets the email the "
            "identity provider asserts.",
            err=True,
        )


def _echo_merge_report(body: dict) -> None:
    replay = bool(body.get("replay"))
    if replay:
        typer.echo(
            f"{body['merged_id']} was already merged into {body['survivor_id']}; "
            f"the account has {body['final_email']}. Counts below are from the original merge."
        )
    else:
        verb = "Would merge" if body["dry_run"] else "Merged"
        typer.echo(
            f"{verb} {body['merged_id']} into {body['survivor_id']}; the account ends with {body['final_email']}"
        )
    origin = " (original merge)" if replay else ""
    for column, counts in sorted(body["moved"].items()):
        typer.echo(
            f"  {column}{origin}: moved {counts['moved']} of {counts['before']}, kept {counts['kept_conflict']}, "
            f"invalid {counts.get('kept_invalid', 0)}"
        )
    for table, outcome in sorted(body["identity_swaps"].items()):
        typer.echo(f"  identity {table}: {outcome}")
    for field, outcome in sorted(body["user_fields"].items()):
        typer.echo(f"  field {field}: {outcome}")
    for column, count in sorted(body["unhandled_json"].items()):
        typer.echo(f"  unhandled mention in {column}: {'not scanned, took too long' if count < 0 else count}")
    preview = body["dry_run"] and not replay
    groups = {
        key: value if isinstance(value, dict) else {"name": key, "privileged": bool(value)}
        for key, value in (body.get("groups_brought") or {}).items()
    }
    for group_id, group in sorted(groups.items(), key=lambda item: item[1]["name"]):
        typer.echo(
            f"  group the duplicate {'would bring' if preview else 'brought'}{origin}: {group['name']} ({group_id})"
            f"{' (privileged)' if group['privileged'] else ''}"
        )
    for group_id, name in sorted((body.get("owned_groups_brought") or {}).items(), key=lambda item: item[1]):
        typer.echo(
            f"  owned group the original {'would take over' if preview else 'took over'}{origin}: {name} ({group_id})"
        )
    for access in body.get("access_kept") or []:
        typer.echo(
            f"  access of the already deactivated duplicate, {'would stay' if preview else 'kept'} on it{origin}: "
            f"{access}"
        )
    if body.get("oauth_tokens_revoked"):
        typer.echo(
            f"  MCP access tokens issued before the duplicate's sessions were last revoked: "
            f"{'would revoke' if preview else 'revoked'}{origin} {body['oauth_tokens_revoked']}"
        )
    for table, count in sorted((body.get("deactivated_credentials_revoked") or {}).items()):
        typer.echo(
            f"  {table} of the already deactivated duplicate: {'would end' if preview else 'ended'}{origin} {count}"
        )
    if body.get("phone_numbers_released"):
        typer.echo(
            f"  {'would release' if preview else 'released'}{origin} {body['phone_numbers_released']} phone "
            "number(s) of the already deactivated duplicate; the person can verify them again on the original"
        )
    if body.get("brain_score_people_archived"):
        typer.echo(
            f"  {'would take' if preview else 'took'}{origin} {body['brain_score_people_archived']} Brain Score "
            "person(s) of the duplicate out of their sets; add the original to those sets again"
        )
    assistant_automation = dict(body.get("default_agent_disabled") or {})
    secrets_revoked = assistant_automation.pop("agent_trigger_secrets_revoked", 0)
    for table, count in sorted(assistant_automation.items()):
        typer.echo(
            f"  {table} of the duplicate's assistants: {'would switch off' if preview else 'switched off'}{origin} "
            f"{count}"
        )
    if secrets_revoked:
        typer.echo(
            f"  inbound trigger signing secrets of the duplicate's assistants: "
            f"{'would revoke' if preview else 'revoked'}{origin} {secrets_revoked}; the owner rotates them to turn "
            "the triggers on again"
        )
    retired = body.get("assistants_retired") or []
    if retired:
        typer.echo(
            f"  personal assistant: {'would fold' if preview else 'folded'}{origin} {', '.join(retired)} into "
            f"{body.get('assistant_kept')} and {'retire' if preview else 'retired'} them; their links follow"
        )
    for kind, count in sorted((body.get("assistant_merged") or {}).items()):
        typer.echo(f"  personal assistant {kind}{origin}: {count}")
    for kind in ("agents", "workflows"):
        if body.get(f"{kind}_paused"):
            typer.echo(
                f"  {kind} of the already deactivated duplicate: {'would pause' if preview else 'paused'}{origin} "
                f"{body[f'{kind}_paused']}"
            )
    if replay and body["files"]:
        typer.echo("Moved by this run:")
    for path, outcome in sorted(body["files"].items()):
        typer.echo(f"  {path if path in ('files', 'merge_record') else f'file {path}'}: {outcome}")
    if replay and not body["files"] and not body["dry_run"]:
        typer.echo("  this run moved no files")
    if not body["dry_run"] and body["files_status"] != "done":
        typer.echo(
            f"Files step {body['files_status']}: finish it with "
            f"`agnes admin merge-accounts {body['merged_id']} --into {body['survivor_id']}`.",
            err=True,
        )


@admin_app.command("merge-accounts", rich_help_panel=_SECTION_USERS)
def merge_accounts(
    duplicate_ref: str = typer.Argument(..., help="The duplicate account to merge away (id or email)"),
    into: str = typer.Option(..., "--into", help="The original account that survives (id or email)"),
    keep_email: str = typer.Option(
        "merged",
        "--keep-email",
        help="Which address the surviving account ends up with: 'merged' (the duplicate's, default) or 'survivor'.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would change and change nothing."),
    yes: bool = typer.Option(False, "--yes", help="Merge without asking for confirmation."),
):
    """Merge a duplicate account into the original.

    Everything the duplicate owns moves to the original and the duplicate is
    deactivated for good. Stops running conversations first. Without --yes the
    command shows a dry run and asks before merging.
    """
    if keep_email not in ("merged", "survivor"):
        typer.echo("--keep-email must be 'merged' or 'survivor'", err=True)
        raise typer.Exit(2)
    survivor_id = _resolve_user_id(into)
    merged_id = _resolve_user_id(duplicate_ref)

    def call(preview: bool) -> dict:
        resp = api_post(
            f"/api/users/{survivor_id}/merge",
            json={"merged_user_id": merged_id, "keep_email": keep_email, "dry_run": preview},
            timeout=600.0,
        )
        if resp.status_code != 200:
            typer.echo(f"Failed: {error_detail(resp)}", err=True)
            raise typer.Exit(1)
        return resp.json()

    if dry_run or not yes:
        _echo_merge_report(call(True))
        if dry_run:
            return
        if not typer.confirm("Merge now?"):
            raise typer.Exit(1)
    _echo_merge_report(call(False))


@admin_app.command("set-name", rich_help_panel=_SECTION_USERS)
def set_name(
    user_ref: str = typer.Argument(..., help="User id or email"),
    name: str = typer.Argument(..., help="New display name (up to 120 characters)."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Change another account's display name.

    The email address does not change. To change your own name without admin
    rights, use `agnes auth set-name`.
    """
    uid = _resolve_user_id(user_ref)
    resp = api_patch(f"/api/users/{uid}", json={"name": name})
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    saved = resp.json()
    if as_json:
        typer.echo(json.dumps({"id": saved.get("id"), "email": saved.get("email"), "name": saved.get("name")}))
    else:
        typer.echo(f"Display name of {saved.get('email') or user_ref} set to: {saved.get('name')}")


@admin_app.command("reset-password", rich_help_panel=_SECTION_USERS)
def reset_password(user_ref: str = typer.Argument(..., help="User id or email")):
    """Generate a reset token (emailed if SMTP/SendGrid configured)."""
    uid = _resolve_user_id(user_ref)
    resp = api_post(f"/api/users/{uid}/reset-password")
    if resp.status_code != 200:
        _fail_account(resp)
    data = resp.json()
    if data.get("reset_url"):
        typer.echo(f"Reset URL: {data['reset_url']}")
    elif data.get("email_sent"):
        typer.echo(f"Reset link emailed to {data.get('email') or user_ref}.")
        return
    else:
        typer.echo(
            f"The reset link could not be emailed to {data.get('email') or user_ref}; "
            "it is shown only to a super admin.",
            err=True,
        )
        raise typer.Exit(1)
    typer.echo(f"Email sent: {data['email_sent']}")


@admin_app.command("set-password", rich_help_panel=_SECTION_USERS)
def set_password(
    user_ref: str = typer.Argument(..., help="User id or email"),
    password: str = typer.Option(
        ...,
        prompt=True,
        hide_input=True,
        confirmation_prompt=True,
        help="New password (hidden input)",
    ),
):
    """Set a user's password directly (force-reset flow)."""
    uid = _resolve_user_id(user_ref)
    resp = api_post(f"/api/users/{uid}/set-password", json={"password": password})
    if resp.status_code == 204:
        typer.echo(f"Password set for {user_ref}")
    else:
        _fail_account(resp)


# ---- Access management (v12 — user_groups + members + resource_grants) ----
#
# Calls the unified access REST API under /api/admin (see app/api/access.py).
# Every endpoint requires Admin user_group membership.

group_app = typer.Typer(help="Manage user groups and their members.")
grant_app = typer.Typer(help="Create, list and delete resource grants.")
admin_app.add_typer(group_app, name="group", rich_help_panel=_SECTION_USERS)
admin_app.add_typer(grant_app, name="grant", rich_help_panel=_SECTION_USERS)


def _fail(resp, prefix: str = "Failed") -> None:
    typer.echo(f"{prefix}: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _owned_params(force: bool) -> dict:
    return {"params": {"confirm_owned": "true"}} if force else {}


def _fail_owned(resp) -> None:
    detail = error_detail_object(resp)
    if resp.status_code == 409 and isinstance(detail, dict) and detail.get("code") == "group_owned":
        typer.echo(f"Not changed: {detail.get('message')}", err=True)
        typer.echo("Run again with --force to change it anyway.", err=True)
        raise typer.Exit(1)


def _fail_membership(resp) -> None:
    _fail_owned(resp)
    if resp.status_code == 403 and error_detail_object(resp) == "super_admin_required":
        typer.echo(
            "Refused: only a super admin changes the members of Content admin, Super admin and the groups that "
            "hold transcript access, audit log access or full data access.",
            err=True,
        )
        raise typer.Exit(1)
    _fail(resp)


_ACCOUNT_REFUSALS = {
    (403, "super_admin_required"): (
        "Refused: only a super admin changes a super admin's account or the account of someone who holds "
        "transcript access, audit log access or full data access, sets another person's password, or prepares an account for an "
        "address listed in access.super_admins."
    ),
    (409, "link_needs_super_admin"): (
        "Refused: email is not configured on this server, so the link could only be shown here, and only a super "
        "admin may see it. Ask a super admin, or configure email (SMTP_HOST)."
    ),
}


def _fail_account(resp) -> None:
    detail = error_detail_object(resp)
    message = _ACCOUNT_REFUSALS.get((resp.status_code, detail)) if isinstance(detail, str) else None
    if message:
        typer.echo(message, err=True)
        raise typer.Exit(1)
    _fail(resp)


def _print_rows(rows: list, columns: list[tuple[str, str, int]]) -> None:
    header = "  " + "  ".join(f"{h:<{w}s}" for _, h, w in columns)
    typer.echo(header)
    typer.echo("  " + "-" * (len(header) - 2))
    for row in rows:
        cells = []
        for key, _, width in columns:
            val = row.get(key)
            cells.append(f"{(str(val) if val is not None else ''):<{width}s}")
        typer.echo("  " + "  ".join(cells))


def _resolve_group_id(ref: str) -> str:
    """Accept group id (UUID-ish) or name; look up via /api/admin/groups."""
    groups = [{"id": g["id"], "key": g["name"], "name": g.get("display_name") or g["name"]} for g in _admin_groups()]
    try:
        match = match_group(ref, groups)
    except AmbiguousGroup as exc:
        typer.echo(f"Group name {ref} matches more than one group; use an id: {describe_groups(exc.matches)}", err=True)
        raise typer.Exit(1) from None
    if match is None:
        typer.echo(f"Group not found: {ref}", err=True)
        raise typer.Exit(1)
    return match


def _admin_groups() -> list[dict]:
    resp = api_get("/api/admin/groups")
    if resp.status_code != 200:
        _fail(resp, prefix="Could not list groups")
    return resp.json()


def _group_id_by_key(key: str) -> str:
    for g in _admin_groups():
        if g["name"] == key:
            return g["id"]
    typer.echo(f"Group not found: {key}", err=True)
    raise typer.Exit(1)


def _resolve_grant_id(ref: str) -> str:
    """Accept full grant UUID or 8-char prefix (as printed by ``grant list``).

    Grants have no human-readable name — the only identifier is the UUID
    that gets generated at create time. The default tabular output of
    ``agnes admin grant list`` shows the first 8 chars under the ``short_id``
    column so an operator can eyeball-copy it into ``grant delete``; this
    helper bridges that workflow by listing all grants and matching the ref
    against either the full id or the 8-char prefix. Ambiguous prefix
    matches abort with a clear error rather than picking one silently.
    """
    resp = api_get("/api/admin/grants")
    if resp.status_code != 200:
        _fail(resp, prefix="Could not list grants")
    matches = [g for g in resp.json() if g.get("id") == ref or (g.get("id") or "").startswith(ref)]
    if not matches:
        typer.echo(f"Grant not found: {ref}", err=True)
        raise typer.Exit(1)
    if len(matches) > 1:
        typer.echo(
            f"Ambiguous grant prefix {ref!r} matches {len(matches)} grants: " + ", ".join(m["id"][:8] for m in matches),
            err=True,
        )
        raise typer.Exit(1)
    return matches[0]["id"]


@group_app.command("list")
def group_list(as_json: bool = typer.Option(False, "--json")):
    """List all user groups."""
    resp = api_get("/api/admin/groups")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    typer.echo(f"User groups: {len(rows)}")
    _print_rows(
        rows,
        [
            ("display_name", "NAME", 24),
            ("name", "KEY", 24),
            ("description", "DESCRIPTION", 40),
            ("is_system", "SYSTEM", 7),
            ("member_count", "MEMBERS", 8),
            ("grant_count", "GRANTS", 7),
        ],
    )


def _unit_path(text: str) -> list[str]:
    path = [part.strip() for part in text.split("/") if part.strip()]
    if not path:
        typer.echo("Name the unit as a path from the top, for example Company/Sales/Prague.", err=True)
        raise typer.Exit(1)
    return path


def _print_unit_preview(preview: dict) -> None:
    where = " / ".join(preview["unit_path"]) + (" and below" if preview["include_below"] else " only")
    typer.echo(f"Unit: {where}")
    typer.echo(f"People there: {preview['people']}")
    typer.echo(f"Accounts that would be members: {preview['would_join']}")
    typer.echo(f"People without an account yet (they join when their account pairs): {preview['without_account']}")
    if preview.get("bare_unit_only"):
        typer.echo(
            f"People whose record names only {preview['unit_path'][-1]!r}, without its path "
            f"(they join once the directory gives the full path): {preview['bare_unit_only']}"
        )
    if preview["sample"]:
        typer.echo("Sample: " + ", ".join(preview["sample"]))


@group_app.command("create")
def group_create(
    name: str = typer.Argument(..., help="Group name"),
    description: str = typer.Option("", help="Description"),
    owned: bool = typer.Option(False, "--owned", help="You own the group: other admins must confirm a change."),
    from_unit: str = typer.Option(
        "",
        "--from-unit",
        help="Make a unit group: its members are the people in this unit of the directory, as a path from the top "
        'such as "Company/Sales/Prague", and follow the directory.',
    ),
    only_this_unit: bool = typer.Option(
        False, "--only-this-unit", help="With --from-unit: only that unit, not the units below it."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="With --from-unit: show who would join and create nothing."),
    as_json: bool = typer.Option(False, "--json", help="Print the answer as JSON."),
):
    """Create a user group, or a unit group with --from-unit.

    With --from-unit the group follows a unit of the directory: its members are the people there.
    """
    if not from_unit:
        if only_this_unit or dry_run:
            typer.echo("--only-this-unit and --dry-run need --from-unit.", err=True)
            raise typer.Exit(1)
        body = {"name": name, "description": description or None, "owned": owned}
        resp = api_post("/api/admin/groups", json=body)
        if resp.status_code != 201:
            _fail(resp)
        typer.echo(f"Created group: {name} (id={resp.json()['id']})")
        return
    if owned:
        typer.echo("A unit group cannot be owned: its members come from the directory.", err=True)
        raise typer.Exit(1)
    unit = {"unit_path": _unit_path(from_unit), "include_below": not only_this_unit}
    if dry_run:
        resp = api_post("/api/admin/unit-groups/preview", json=unit)
        if resp.status_code != 200:
            _fail(resp)
        if as_json:
            typer.echo(json.dumps(resp.json(), indent=2))
            return
        _print_unit_preview(resp.json())
        typer.echo("Nothing was created (dry run).")
        return
    resp = api_post("/api/admin/unit-groups", json={"name": name, "description": description or None, **unit})
    if resp.status_code != 201:
        _fail(resp)
    created = resp.json()
    if as_json:
        typer.echo(json.dumps(created, indent=2))
        return
    typer.echo(f"Created unit group: {name} (id={created['id']}), {created['joined']} accounts joined.")
    if created["without_account"]:
        typer.echo(f"{created['without_account']} people have no account yet and join when their account pairs.")
    if created.get("bare_unit_only"):
        typer.echo(
            f"{created['bare_unit_only']} people name only {created['unit_path'][-1]!r} without its path "
            "and join once the directory gives the full path."
        )


@group_app.command("repoint")
def group_repoint(
    group_ref: str = typer.Argument(..., help="Unit group id or name"),
    to_unit: str = typer.Option("", "--to-unit", help='The new unit as a path from the top, "Company/Sales/Prague".'),
    only_this_unit: bool | None = typer.Option(
        None,
        "--only-this-unit/--and-below",
        help="Whether units below the unit count; keeps the current setting when left out.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show who would be in the group and change nothing."),
    as_json: bool = typer.Option(False, "--json", help="Print the answer as JSON."),
):
    """Point a unit group at another unit of the directory.

    Use it after the directory renamed the unit the group follows.
    """
    if not to_unit and only_this_unit is None:
        typer.echo("Give --to-unit, --only-this-unit or --and-below.", err=True)
        raise typer.Exit(1)
    gid = _resolve_group_id(group_ref)
    body: dict = {"dry_run": dry_run}
    if to_unit:
        body["unit_path"] = _unit_path(to_unit)
    if only_this_unit is not None:
        body["include_below"] = not only_this_unit
    resp = api_patch(f"/api/admin/unit-groups/{gid}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    answer = resp.json()
    if as_json:
        typer.echo(json.dumps(answer, indent=2))
        return
    if dry_run:
        _print_unit_preview(answer["preview"])
        typer.echo(f"The group has {answer['member_count']} members now. Nothing was changed (dry run).")
        return
    typer.echo(
        f"Pointed {group_ref} at {' / '.join(answer['unit_path'])}: {answer['joined']} joined, {answer['left']} left."
    )


@group_app.command("delete")
def group_delete(
    group_ref: str = typer.Argument(..., help="Group id or name"),
    force: bool = typer.Option(False, "--force", help="Also change an owned group another account owns."),
):
    """Delete a user group (and its members + grants)."""
    gid = _resolve_group_id(group_ref)
    resp = api_delete(f"/api/admin/groups/{gid}", **_owned_params(force))
    if resp.status_code in (200, 204):
        typer.echo(f"Deleted group {group_ref}")
        return
    _fail_owned(resp)
    _fail(resp)


@group_app.command("members")
def group_members(group_ref: str = typer.Argument(..., help="Group id or name")):
    """List members of a group."""
    gid = _resolve_group_id(group_ref)
    resp = api_get(f"/api/admin/groups/{gid}/members")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    typer.echo(f"Members: {len(rows)}")
    _print_rows(
        rows,
        [
            ("email", "EMAIL", 30),
            ("name", "NAME", 20),
            ("source", "SOURCE", 14),
            ("active", "ACTIVE", 7),
        ],
    )


@group_app.command("add-member")
def group_add_member(
    group_ref: str = typer.Argument(..., help="Group id or name"),
    email: str = typer.Argument(..., help="User email"),
    force: bool = typer.Option(False, "--force", help="Also change an owned group another account owns."),
):
    """Add a user to a group (source='admin' — survives Google sync).

    With super admin mode on, only a super admin changes the members of Content admin (the Admin group), Super
    admin and any group that holds transcript access, audit log access or full data access."""
    gid = _resolve_group_id(group_ref)
    resp = api_post(f"/api/admin/groups/{gid}/members", json={"email": email}, **_owned_params(force))
    if resp.status_code != 201:
        _fail_membership(resp)
    typer.echo(f"Added {email} to {group_ref}")


@group_app.command("remove-member")
def group_remove_member(
    group_ref: str = typer.Argument(..., help="Group id or name"),
    email: str = typer.Argument(..., help="User email"),
    force: bool = typer.Option(False, "--force", help="Also change an owned group another account owns."),
):
    """Remove a user from a group (only admin-source rows can be removed this way).

    With super admin mode on, only a super admin changes the members of Content admin (the Admin group), Super
    admin and any group that holds transcript access, audit log access or full data access."""
    gid = _resolve_group_id(group_ref)
    user_id = _resolve_user_id(email)
    resp = api_delete(f"/api/admin/groups/{gid}/members/{user_id}", **_owned_params(force))
    if resp.status_code in (200, 204):
        typer.echo(f"Removed {email} from {group_ref}")
        return
    _fail_membership(resp)


@grant_app.command("list")
def grant_list(
    resource_type: str = typer.Option("", "--type", help="Filter by resource type"),
    group_ref: str = typer.Option("", "--group", help="Filter by group id or name"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List resource grants."""
    params = {}
    if resource_type:
        params["resource_type"] = resource_type
    if group_ref:
        params["group_id"] = _resolve_group_id(group_ref)
    resp = api_get("/api/admin/grants", params=params)
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    typer.echo(f"Resource grants: {len(rows)}")
    # Surface a short id so the default tabular output is usable as
    # input to `agnes admin grant delete <id>` without first re-running
    # with --json. First 8 chars of the UUID are unambiguous in practice
    # (grant ids are random UUIDs; collisions on the 8-char prefix
    # within a single instance's resource_grants table are astronomically
    # unlikely). The matching bridge lives in `_resolve_grant_id` so
    # `grant delete` accepts either the full UUID or the 8-char short_id
    # printed here — and aborts loudly on the rare ambiguous prefix.
    for r in rows:
        r["short_id"] = (r.get("id") or "")[:8]
    _print_rows(
        rows,
        [
            ("short_id", "ID", 9),
            ("group_name", "GROUP", 20),
            ("resource_type", "RESOURCE TYPE", 22),
            ("resource_id", "RESOURCE ID", 40),
            ("requirement", "REQUIREMENT", 12),
            ("access_level", "LEVEL", 6),
            ("assigned_by", "ASSIGNED BY", 24),
        ],
    )


@grant_app.command("everyone")
def grant_everyone(
    resource_type: str = typer.Argument(..., help="Resource type (e.g. marketplace_plugin)"),
    resource_id: str = typer.Argument(
        ..., help="Resource id (e.g. foundry-ai/metrics-plugin, or a data package's id such as pkg_1a2b3c4d5e6f)"
    ),
    requirement: str = typer.Option(
        "available",
        "--requirement",
        help="'available' (each person opts in) or 'required' (in every stack, not removable)",
    ),
):
    """Give a resource to EVERY account on the instance.

    A separate verb from ``create`` because the audience is not a group and
    never was one. It used to be spelled as a grant on the seeded
    ``Everyone`` group, which normally held every account but was mirrored
    from a Workspace group on any instance that set
    ``AGNES_GROUP_EVERYONE_EMAIL`` — so the same command reached a subset
    there. A scope always means every account, including one that belongs to
    no group at all.

    \b
        agnes admin grant everyone chat chat
        agnes admin grant everyone marketplace_plugin agnes-builtin/agnes-analyst --requirement required

    Not offered for the four types where "everyone" is not a coherent
    audience (``slack_channel``, ``table``, ``memory_domain``,
    ``memory_item``); the server answers 422 and says which.

    Postgres only, like the column behind it. A DuckDB instance stores it as
    an ordinary grant on the seeded group — which reaches the same people,
    since every account is auto-joined to it at creation.
    """
    if requirement not in ("available", "required"):
        typer.echo(
            f"--requirement must be 'available' or 'required', got {requirement!r}",
            err=True,
        )
        raise typer.Exit(2)
    # `group_id` is required by the endpoint (the column is NOT NULL) and
    # then OVERRIDDEN by it: every everyone-scoped row shares one carrier, so
    # whatever is sent here is discarded. Send the seeded group's id anyway
    # rather than a placeholder, so a server that has not yet been upgraded
    # writes a grant on the group — the same reach, one release earlier.
    gid = _group_id_by_key("Everyone")
    resp = api_post(
        "/api/admin/grants",
        json={
            "group_id": gid,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "requirement": requirement,
            "scope": "everyone",
        },
    )
    if resp.status_code == 409:
        typer.echo(f"Everyone already has {resource_type}/{resource_id}")
        return
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if body.get("scope") != "everyone":
        # The frozen DuckDB ladder has no `scope` column, so say what
        # actually landed instead of implying a scope was stored.
        typer.echo(
            f"Granted {resource_type}/{resource_id} to everyone via the "
            f"Everyone group (requirement={requirement}) — this instance's "
            f"app-state backend does not store grant scopes."
        )
        return
    typer.echo(f"Granted {resource_type}/{resource_id} to everyone (requirement={requirement})")


@grant_app.command("reconcile-everyone")
def grant_reconcile_everyone(
    dry_run: bool = typer.Option(False, "--dry-run", help="Report what would convert, write nothing"),
    json_out: bool = typer.Option(False, "--json", help="Machine-readable report"),
):
    """Finish converting grants to everyone where the upgrade stopped.

    Finishes the ``scope='everyone'`` conversion migration 0098 declined.

    0098 refuses to convert rather than change who can see what: it stops when
    a PERSON sits outside the seeded ``Everyone`` group (converting would hand
    them everything it holds) or when a non-person sits INSIDE it (the scope
    reaches people only, so converting would take grants away). Both refusals
    log "a later release converts the rows once …" — this is that release, as
    something you can re-run once the membership is tidy. Until then the
    instance is half-converted: new grants use the scope, the pre-0098 rows
    stay group-shaped.

    Safe to run at any time. The same two guards apply here, and a blocked run
    writes nothing and just reports which arm fired.

    \b
        agnes admin grant reconcile-everyone --dry-run
        agnes admin grant reconcile-everyone

    Postgres only: the frozen DuckDB app-state ladder has no ``scope`` column,
    so there is no half-converted state to close and the server answers 501.
    """
    resp = api_post(f"/api/admin/grants/reconcile-everyone-scope?dry_run={str(dry_run).lower()}", json={})
    if resp.status_code == 501:
        typer.echo(
            "This instance's app-state backend does not store grant scopes, so "
            "there is nothing to reconcile (Postgres-only feature).",
            err=True,
        )
        raise typer.Exit(0)
    if resp.status_code != 200:
        _fail(resp)
    r = resp.json()
    if json_out:
        typer.echo(json.dumps(r, indent=2))
        return

    status = r["status"]
    if status == "nothing_to_do":
        typer.echo("Nothing to reconcile — no pre-0098 grants left on the Everyone group.")
        return
    if status == "blocked":
        typer.echo("Blocked — nothing was written. Who can see what is unchanged.\n")
        if r["people_outside_group"]:
            typer.echo(
                f"  {r['people_outside_group']} person(s) are not members of the Everyone group. "
                "Converting would GIVE them everything it holds.\n"
                "  Fix: add them to the group (or deactivate the accounts), then re-run."
            )
        if r["non_people_inside_group"]:
            typer.echo(
                f"  {r['non_people_inside_group']} non-person account(s) — service accounts or "
                "seeded system identities — are members and hold its grants today.\n"
                "  The scope reaches people only, so converting would TAKE that access away.\n"
                "  Fix: move them to a named group of their own, then re-run."
            )
        raise typer.Exit(1)

    if r["dry_run"]:
        typer.echo(f"Would convert {r['would_convert']} grant(s) to scope='everyone'. Nothing written.")
        return
    typer.echo(f"Converted {r['converted']} grant(s) to scope='everyone'.")


@grant_app.command("create")
def grant_create(
    group_ref: str = typer.Argument(..., help="Group id or name"),
    resource_type: str = typer.Argument(..., help="Resource type (e.g. marketplace_plugin)"),
    resource_id: str = typer.Argument(
        ..., help="Resource id (e.g. foundry-ai/metrics-plugin, or a data package's id such as pkg_1a2b3c4d5e6f)"
    ),
    requirement: str | None = typer.Option(
        None,
        "--requirement",
        help="'available' (user opts in via stack; the default for a new grant) or 'required' "
        "(auto-in-stack for all group members). Left out, an existing grant keeps its tier.",
    ),
    level: str | None = typer.Option(
        None,
        "--level",
        help="Collections only: 'read' (list, open, search, download; the default) or 'edit' "
        "(also upload, replace, move, delete and re-ingest files). Sets the level of an existing grant too.",
    ),
):
    """Grant a group access to a specific resource.

    Arguments are positional, not flags — adjust shell completions /
    scripts accordingly:

    \b
        agnes admin grant create <group> <resource_type> <resource_id>

    Example:

    \b
        agnes admin grant create analysts table order_economics
        agnes admin grant create analysts marketplace_plugin foundry-ai/metrics
        agnes admin grant create critical-ops data_package pkg_1a2b3c4d5e6f --requirement required
        agnes admin grant create finance collection col_1a2b3c4d --level edit

    v49: the optional ``--requirement`` flag controls whether the grant
    is opt-in (``available``, default) or always-in-stack (``required``).
    When passed on a NEW (group, resource_type, resource_id) tuple the
    server creates an ``available`` grant and the CLI then PUTs the
    requirement update — this two-step is needed because POST doesn't
    accept the field directly. When the tuple already exists, the 409
    is followed by a list+match to find the existing grant id and a
    PUT to flip the requirement (idempotent if it's already at the
    desired level).
    """
    if requirement is not None and requirement not in ("available", "required"):
        typer.echo(
            f"--requirement must be 'available' or 'required', got {requirement!r}",
            err=True,
        )
        raise typer.Exit(2)
    if level is not None:
        normalized = {"read": "read", "reader": "read", "edit": "edit", "editor": "edit"}.get(level.strip().lower())
        if normalized is None:
            typer.echo(f"--level must be 'read' or 'edit', got {level!r}", err=True)
            raise typer.Exit(2)
        level = normalized
    gid = _resolve_group_id(group_ref)
    body = {"group_id": gid, "resource_type": resource_type, "resource_id": resource_id}
    if level is not None:
        body["access_level"] = level
    resp = api_post("/api/admin/grants", json=body)
    if resp.status_code == 409 and not isinstance(error_detail_object(resp), dict):
        # Existing grant — find its id so we can PUT a requirement update.
        # Re-list with both filters to scope the lookup tightly.
        ls = api_get(
            "/api/admin/grants",
            params={"group_id": gid, "resource_type": resource_type},
        )
        if ls.status_code != 200:
            _fail(ls)
        existing = next(
            (r for r in ls.json() if r.get("resource_id") == resource_id),
            None,
        )
        if not existing:
            typer.echo(
                "Server reported grant exists but list lookup couldn't find it.",
                err=True,
            )
            raise typer.Exit(1)
        grant_id = existing["id"]
        changes: dict[str, str] = {}
        if requirement is not None and (existing.get("requirement") or "available") != requirement:
            changes["requirement"] = requirement
        if level is not None and existing.get("access_level") != level:
            changes["access_level"] = level
        if not changes:
            typer.echo(
                f"Grant {group_ref}: {resource_type}/{resource_id} already exists with "
                f"requirement={existing.get('requirement') or 'available'}"
            )
            return
        upd = api_put(f"/api/admin/grants/{grant_id}", json=changes)
        if upd.status_code != 200:
            _fail(upd)
        updated = " ".join(f"{k}={v}" for k, v in upd.json().items() if k in changes)
        typer.echo(f"Updated existing grant {group_ref}: {resource_type}/{resource_id} {updated}")
        return
    if resp.status_code != 201:
        _fail(resp)
    new_grant = resp.json()
    grant_id = new_grant["id"]
    # If the caller wanted 'required', flip with a PUT — server POST
    # always creates 'available'.
    if requirement == "required":
        upd = api_put(
            f"/api/admin/grants/{grant_id}",
            json={"requirement": "required"},
        )
        if upd.status_code != 200:
            _fail(upd)
        typer.echo(f"Granted {group_ref}: {resource_type}/{resource_id} requirement=required")
        return
    typer.echo(f"Granted {group_ref}: {resource_type}/{resource_id}")


@grant_app.command("delete")
def grant_delete(
    grant_ref: str = typer.Argument(..., help="Grant id (full UUID or 8-char short_id from `grant list`)"),
):
    """Delete a grant by id.

    Accepts either the full UUID or the 8-char short_id printed by
    ``agnes admin grant list``. See :func:`_resolve_grant_id` for the
    matching rules (exact match preferred; otherwise unique prefix match).
    """
    grant_id = _resolve_grant_id(grant_ref)
    resp = api_delete(f"/api/admin/grants/{grant_id}")
    if resp.status_code in (200, 204):
        typer.echo(f"Deleted grant {grant_id}")
        return
    _fail(resp)


@grant_app.command("batch")
def grant_batch(
    path: str = typer.Argument(..., help="JSON file with the items, or - for stdin"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Create and revoke several grants in one all-or-nothing request.

    The file holds a list of items (or ``{"items": [...]}``):

    \b
        [
          {"op": "create", "group_id": "<id>", "resource_type": "data_package", "resource_id": "pkg_1a2b3c4d5e6f"},
          {"op": "delete", "grant_id": "<grant id>"}
        ]

    A create item also takes ``requirement`` and ``scope``. When any item is
    refused nothing changes, and every refused item is listed with its error.
    """
    try:
        raw = read_user_text_or_stdin(path)
    except OSError as exc:
        unreadable(path, exc)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        typer.echo(f"{path} is not valid JSON: {exc}", err=True)
        raise typer.Exit(2) from exc
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        typer.echo("Expected a non-empty list of items, or an object with an 'items' list.", err=True)
        raise typer.Exit(2)
    resp = api_post("/api/admin/grants:batch", json={"items": items})
    if resp.status_code == 422:
        detail = error_detail_object(resp) or {}
        refused = detail.get("items") if isinstance(detail, dict) else None
        if refused:
            if as_json:
                typer.echo(json.dumps(detail, indent=2))
            else:
                typer.echo(f"Nothing changed: {len(refused)} item(s) refused.", err=True)
                for item in refused:
                    typer.echo(f"  item {item['index']}: {item['error']} ({item['message']})", err=True)
            raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Created {len(body['created'])} grant(s), deleted {len(body['deleted'])}.")


@grant_app.command("resource-types")
def grant_resource_types(as_json: bool = typer.Option(False, "--json")):
    """List the resource types modules have registered."""
    resp = api_get("/api/admin/resource-types")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    _print_rows(
        rows,
        [
            ("key", "KEY", 28),
            ("display_name", "DISPLAY NAME", 28),
            ("id_format", "ID FORMAT", 36),
        ],
    )


# ---------------------------------------------------------------------------
# Config-surface introspection
# ---------------------------------------------------------------------------


@admin_app.command("config-surface", rich_help_panel=_SECTION_INSTANCE)
def config_surface(
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Show the complete per-instance configuration surface.

    Prints every instance.yaml/env-var knob with its current value, which
    tier supplied it (env/yaml/default), the registered Initial Workspace
    Template (if any), and every registered marketplace. Corresponds to
    GET /api/admin/config-surface.
    """
    resp = api_get("/api/admin/config-surface")
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)

    data = resp.json()

    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return

    # Knobs table
    knobs = data.get("knobs", [])
    typer.echo(f"Config knobs ({len(knobs)}):")
    typer.echo(f"  {'RESOLVER':<38s} {'SOURCE':<8s} {'CURRENT VALUE'}")
    typer.echo("  " + "-" * 76)
    for k in knobs:
        val = k.get("current_value")
        val_str = str(val) if val is not None else ""
        if len(val_str) > 40:
            val_str = val_str[:37] + "..."
        typer.echo(f"  {k['resolver']:<38s} {k['source']:<8s} {val_str}")

    # Initial workspace
    iw = data.get("initial_workspace")
    typer.echo("")
    if iw:
        typer.echo(f"Initial Workspace Template: {iw.get('url')}")
        typer.echo(f"  branch:       {iw.get('branch') or '(default)'}")
        typer.echo(f"  last_sync:    {iw.get('last_sync_sha') or '(never synced)'}")
    else:
        typer.echo("Initial Workspace Template: (not registered)")

    # Marketplaces
    mps = data.get("marketplaces", [])
    typer.echo("")
    typer.echo(f"Marketplaces ({len(mps)}):")
    for m in mps:
        typer.echo(f"  {m['name']}: {m['url']}")
    if not mps:
        typer.echo("  (none registered)")

    # Infra repo
    infra = data.get("infra_repo_url", "")
    typer.echo("")
    typer.echo(f"Infra repo URL: {infra or '(not set)'}")


# ---------------------------------------------------------------------------
# Break-glass: out-of-band admin grant.
#
# Talks directly to system.duckdb — no HTTP, no auth dependency. The whole
# point is recovery for the case where the running server's authorization
# layer is broken or there is no admin left to authenticate as. Requires
# filesystem access to ${DATA_DIR}/state/system.duckdb and is therefore
# restricted to operators with shell access on the host.
# ---------------------------------------------------------------------------


breakglass_app = typer.Typer(
    help="Recover admin access without going through the API.\n\nTalks directly to system.duckdb.",
)
admin_app.add_typer(breakglass_app, name="break-glass", rich_help_panel=_SECTION_USERS)


@breakglass_app.command("grant-admin")
def break_glass_grant_admin(
    email: str = typer.Argument(..., help="Email of the user to promote"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt"),
) -> None:
    """Grant Admin-group membership to a user without going through the API.

    Operates directly on system.duckdb. Use when the server is up but the
    Admin group has no live members (race, mistake, accidental DELETE) or
    when bootstrapping a brand-new install before any admin exists. Membership
    is recorded with source='cli_break_glass' so it's distinguishable from
    google_sync / admin / system_seed in audits.

    The DuckDB file must not be locked by a running app process — stop the
    app or use a separate replica before running this.
    """
    from src.db import SYSTEM_ADMIN_GROUP

    require_local_state()
    if not yes:
        confirm = typer.confirm(
            f"Grant Admin-group membership to {email!r} (break-glass)?",
            default=False,
        )
        if not confirm:
            typer.echo("Aborted.")
            raise typer.Exit(1)

    users = users_repo()
    groups = user_groups_repo()
    members = user_group_members_repo()

    admin_group = groups.get_by_name(SYSTEM_ADMIN_GROUP)
    if admin_group is None:
        typer.echo(
            f"FATAL: '{SYSTEM_ADMIN_GROUP}' group missing. Start the app "
            "once so _seed_system_groups can recreate it, then retry.",
            err=True,
        )
        raise typer.Exit(2)

    user_id = _break_glass_account(users, email)

    if members.has_membership(user_id, admin_group["id"]):
        typer.echo(f"{email} is already a member of '{SYSTEM_ADMIN_GROUP}'.")
        return

    members.add_member(
        user_id=user_id,
        group_id=admin_group["id"],
        source="cli_break_glass",
        added_by="cli:break-glass",
    )
    typer.echo(f"Granted Admin to {email}. Audit source='cli_break_glass'.")


def _break_glass_account(users, email: str) -> str:
    import uuid as _uuid

    from src.user_identity import normalize_email

    normalized = normalize_email(email)
    existing = users.get_by_email_ci(normalized)
    if existing is not None:
        return existing["id"]
    user_id = _uuid.uuid4().hex
    users.create(id=user_id, email=normalized, name=normalized.split("@", 1)[0])
    typer.echo(f"Created user {email} (id={user_id[:8]}…)")
    return user_id


@breakglass_app.command("grant-super-admin")
def break_glass_grant_super_admin(
    email: str = typer.Argument(..., help="Email of the user to make a super admin"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt"),
) -> None:
    """Make a user a super admin without going through the API.

    Shell access on the server is the operator, the same trust as editing access.super_admins in
    instance.yaml. The membership is recorded with source='cli_break_glass' and takes effect while super
    admin mode is on (access.super_admin_enabled with at least one address in access.super_admins).
    """
    require_local_state()
    from app.auth.super_admin import SuperAdminGroupUnavailable, add_super_admin_member
    from src.db import SYSTEM_SUPER_ADMIN_GROUP

    if not yes and not typer.confirm(f"Make {email!r} a super admin (break-glass)?", default=False):
        typer.echo("Aborted.")
        raise typer.Exit(1)
    user_id = _break_glass_account(users_repo(), email)
    try:
        added = add_super_admin_member(user_id, "cli_break_glass", "cli:break-glass")
    except SuperAdminGroupUnavailable as exc:
        typer.echo(
            f"FATAL: a group that is not the system group holds the name '{SYSTEM_SUPER_ADMIN_GROUP}'. "
            "Rename it, then retry.",
            err=True,
        )
        raise typer.Exit(2) from exc
    if not added:
        typer.echo(f"{email} is already a super admin.")
        return
    typer.echo(f"Made {email} a super admin. Audit source='cli_break_glass'.")


@admin_app.command("duplicate-accounts", rich_help_panel=_SECTION_USERS)
def duplicate_accounts(
    limit: int = typer.Option(0, "--limit", help="Show at most N colliding addresses (0 = all)"),
    as_json: bool = typer.Option(False, "--json", help="Emit the full report as JSON"),
) -> None:
    """Report accounts whose emails differ only in case.

    `users` is UNIQUE on `email`, so `Ann@corp.com` and `ann@corp.com` are two
    perfectly legal rows that no constraint objects to and no address-sorted
    list view puts side by side. Sign-in resolves such a collision through
    `get_by_email_ci`, which picks the OLDEST row — deterministic, but it means
    a person can own an account nothing will ever sign them in to, and an
    operator who deactivates the row they happened to find may not have
    disabled the identity at all. This names every collision and marks which
    row sign-in actually reaches.

    Two classes of collision are reported, because both are the same address
    to a person: rows differing only in case, and rows differing only by
    surrounding whitespace. The second is worse — `get_by_email_ci` folds case
    but does NOT trim the column, so a stored ` ann@corp.com` is reached by no
    address anyone can type, and such a row is marked unreachable rather than
    ever named as the resolved one. A LONE padded row is equally unreachable but
    is not a duplicate, so it is out of this report's scope.

    Read-only. Which row to keep is a judgement call — group memberships,
    PATs, sessions and audit history hang off the id — so this reports and the
    operator merges. `--json` carries an explicit column projection, never the
    whole row: `users` also holds `password_hash` and live one-time-link
    tokens, and this output is meant to be pasted into a ticket.

    Reads the active state backend directly through the repository factory
    rather than an API endpoint, like `break-glass`: it is an operator
    diagnostic for whoever is about to run the reconciliation, and that person
    already has database access.
    """
    require_local_state()
    groups = users_repo().list_case_variant_duplicates()

    shown = groups[:limit] if limit > 0 else groups

    if as_json:
        typer.echo(
            json.dumps(
                {"total_addresses": len(groups), "shown": len(shown), "duplicates": shown},
                indent=2,
                default=str,
            )
        )
        return

    if not groups:
        typer.echo("No case-variant duplicate accounts found.")
        return

    typer.echo(f"{len(groups)} address(es) held by more than one account:\n")
    for g in shown:
        typer.echo(f"  {g['email']}  ({g['count']} accounts)")
        if g["resolved_id"] is None:
            typer.echo("      !! no row here is reachable by sign-in — every variant is padded")
        for u in g["users"]:
            if u["id"] == g["resolved_id"]:
                resolves = "← sign-in resolves here"
            elif u.get("unreachable_by_sign_in"):
                # Stored with surrounding whitespace. The doors normalize their
                # INPUT but the lookup does not trim the column, so no address
                # anyone can type reaches this row at all.
                resolves = "← unreachable: address stored with whitespace"
            else:
                resolves = ""
            state = "active" if u.get("active", True) else "DEACTIVATED"
            # Full id, not the 8-char prefix `list-users` shows: this report
            # exists to be acted on, and the reconciliation below addresses
            # rows BY ID precisely because the address is ambiguous here.
            typer.echo(f"      {u['email']:34s} {state:12s} {u['id']}  {resolves}")
        typer.echo("")

    if limit > 0 and len(groups) > len(shown):
        typer.echo(f"… {len(groups) - len(shown)} more (raise --limit or use --json for all).\n")

    typer.echo(
        "To reconcile: KEEP the row marked 'sign-in resolves here', re-grant its\n"
        "groups with `agnes admin group add-member`, then deactivate the other\n"
        "with `agnes admin deactivate <id>` — by id, because `deactivate <email>`\n"
        "matches one exact spelling, which is the ambiguity this report is about.\n"
        "Deactivating the row sign-in does NOT resolve to leaves the identity\n"
        "reachable.\n"
        "\n"
        "Keeping the OTHER row is not supported by these commands: `group\n"
        "add-member` takes an address and the server resolves it the same way\n"
        "sign-in does, so the grant lands on the marked row no matter which one\n"
        "you meant. Deactivating the marked row first does not redirect it — the\n"
        "lookup ignores active state deliberately, so a disabled row still wins.\n"
        "If you must keep the other row, move the data at the database level."
    )
