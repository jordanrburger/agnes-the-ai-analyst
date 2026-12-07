"""Serve React (SPA) pages from a server-owned route list.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: app/web/spa.py
Deps:   fastapi, markupsafe, app.branding, app.instance_config, app.web.router
Tested: tests/test_spa_shell.py

Key responsibilities:
- Load the route records of ``web/pages/*.json`` and validate every entry (``SpaRoute``).
- Read Vite's ``.vite/manifest.json`` to emit hashed ``<script>``/``<link>`` tags,
  or the dev-server tags when ``AGNES_SPA_DEV_SERVER`` is set.

Design constraints:
- The route list is the single source of truth for "which paths are React".
  The bundle's file routes must match it (guarded by web/src/spa-routes.test.ts).
- The bootstrap JSON is the only server→client channel; ``<`` is escaped so a
  value can never close the ``<script>`` element.
- A missing, unreadable or malformed bundle manifest renders a visible
  ``role="alert"`` message, never a 500.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from html.parser import HTMLParser
from pathlib import Path
from time import perf_counter, thread_time
from typing import Any, Final, Literal
from urllib.parse import quote, urlencode, urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from markupsafe import Markup, escape
from starlette.routing import BaseRoute, Match, compile_path

from app.api_paths import API_PATH_PREFIXES
from app.artifacts.edit_entry import EDIT_PROMPT_TEMPLATE
from app.auth.access import is_admin_session, require_admin, wallet_page_visible, wallet_settings_visible
from app.auth.dependencies import (
    bearer_token,
    get_optional_user,
    is_local_dev_mode,
    require_session_token,
)
from app.auth.provider_registry import provider_allowed
from app.auth.super_admin import require_audit_log_access, require_super_admin, require_transcript_access
from app.branding import brand_spa_tokens_css, bundled_spa_theme, get_brand, is_operator_brand, spa_theme_tokens_css
from app.instance_config import (
    get_admin_apps_status_marks_enabled,
    get_agent_data_app_access_enabled,
    get_agent_profiles_enabled,
    get_agnes_features_enabled,
    get_artifact_viewer_enabled,
    get_artifacts_apps_merged_enabled,
    get_contribute_skill_enabled,
    get_instance_brand,
    get_instance_brand_short,
    get_instance_logo_svg,
    get_instance_name,
    get_instance_support,
    get_instance_theme,
    get_knowledge_digests_ui_enabled,
    get_knowledge_enabled,
    get_metric_governance_enabled,
    get_named_browse_destinations_enabled,
    get_news_enabled,
    get_plugins_destination_enabled,
    get_privacy_policy_url,
    get_simple_agents_list_enabled,
    get_store_moderation_enabled,
    get_studio_enabled,
    get_unsaved_changes_guard_enabled,
    get_watch_channel_edit_enabled,
    graph_enabled,
)
from app.library_page import data_apps_nav_enabled
from app.observability.metrics import PAGE_TEMPLATE_SCOPE_KEY
from app.version import APP_VERSION
from app.web.admin_nav import resolve_section_tabs
from app.web.chrome_state import agent_panel_nav_enabled, computers_nav_enabled
from app.web.csrf import get_or_mint_web_csrf, set_web_csrf_cookie
from app.web.feature_off import FEATURES, PATH_NAMES, feature_off, off_payload
from app.web.look import look_next
from app.web.nav_availability import (
    agent_topics_nav_enabled,
    artifacts_enabled,
    artifacts_nav_enabled,
    company_decisions_available,
    instance_workflow_authoring_available,
    issue_reporting_available,
    notifications_nav_enabled,
    personal_agent_conversation_agent_id,
    workflow_authoring_available,
    workflows_available,
)
from app.web.page_registry import PAGES_DIR, fragment_name, routes_document
from app.web.rail_model import rail_model
from app.web.route_helpers import access_view_target, detail_back, instance_initialized
from app.web.router import _build_context
from app.web.shell_templates import templates
from app.web.static_assets import static_url
from src.audit_context import auto_duration_ms
from src.corporate_memory.scope import MemoryReader
from src.request_memo import ensure_request_memo
from src.service_accounts import is_service_account, service_accounts_v2_enabled

log = logging.getLogger(__name__)

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
STATIC_DIR: Final = Path(__file__).resolve().parent / "static"
MANIFEST_PATH: Final = STATIC_DIR / "spa" / ".vite" / "manifest.json"
PAGE_SKELETON_PATH: Final = STATIC_DIR / "spa" / "page-skeleton.json"
_ROUTE_PARAM: Final = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
SPA_ENTRY: Final = "src/main.tsx"
SPA_PUBLIC_BASE: Final = "/static/spa/"
ROUTE_CHUNKS: Final = {
    "/artifacts/{artifact_id}": "src/routes/artifacts/$artifact_id/index.tsx?tsr-split=component",
}
# Deliberately an environment variable, not an ``instance.yaml`` key: this
# points the shell's script tags at a Vite dev server on the developer's own
# machine and is meaningless on a deployed instance. The live-config rule in
# CLAUDE.md exists so an OPERATOR can change a setting without a restart —
# making this one admin-editable would hand an admin a knob that redirects the
# page's module imports to another origin, which is a surface to close, not to
# open. It is read on every render all the same, so a developer who exports it
# needs no restart either.
DEV_SERVER_ENV: Final = "AGNES_SPA_DEV_SERVER"


def _user_memory_page_visible(user: dict[str, Any]) -> bool:
    from app.chat.user_memory import user_memory_page_visible

    return user_memory_page_visible(user)


def _chat_user_memory_available() -> bool:
    from app.chat.user_memory import chat_user_memory_available

    return chat_user_memory_available()


def _corporate_memory_available() -> bool:
    from src.corporate_memory.delivery import delivery_enabled

    return delivery_enabled()


def _cant_answer_reports_available() -> bool:
    from src.repositories import use_pg

    return bool(use_pg())


def _topic_findings_available() -> bool:
    from app.switches import switch_value

    return _corporate_memory_available() and bool(switch_value("session_analysis"))


def _brain_learned_available() -> bool:
    from src.brain_pages.learned import enabled

    return enabled()


def _memory_reviewer_visible(user: dict[str, Any]) -> bool:
    from src.corporate_memory.curation import memory_reviewer_visible

    return memory_reviewer_visible(user)


def _reads_transcripts_as_admin(user: dict[str, Any]) -> bool:
    from app.auth.access import is_admin_session
    from app.auth.super_admin import can_read_transcripts

    return bool(user.get("id")) and is_admin_session(user) and can_read_transcripts(user["id"])


def _memory_question_reader_visible(user: dict[str, Any]) -> bool:
    from src.corporate_memory.curation import explicit_curated_domain_ids

    if _reads_transcripts_as_admin(user):
        return True
    return bool(explicit_curated_domain_ids(user)) or _decision_owner_reads_questions(user)


def _decision_owner_reads_questions(user: dict[str, Any]) -> bool:
    from src.company_decisions.rights import owned_domain_ids
    from src.corporate_memory.question_routing import owners_on

    if not owners_on():
        return False
    owned = owned_domain_ids(user)
    return owned is not None and bool(owned)


def _memory_proposal_reviewer_visible(user: dict[str, Any]) -> bool:
    from src.corporate_memory.curation import metric_owner_scope

    return _memory_reviewer_visible(user) or bool(metric_owner_scope(user)) or _decision_owner_reads_questions(user)


def _artifacts_available() -> bool:
    from src.repositories import use_pg

    return artifacts_enabled() and use_pg()


def _ossie_0_3_available() -> bool:
    from app.switches import switch_value

    return bool(switch_value("semantic_ossie_0_3"))


def _sharepoint_available() -> bool:
    from app.switches import switch_value

    return bool(switch_value("sharepoint"))


def _artifact_web_editor_available() -> bool:
    from app.switches import switch_value

    return _artifacts_available() and bool(switch_value("artifact_web_editor"))


def _artifact_prepared_numbers_available() -> bool:
    from app.switches import switch_value

    return _artifacts_available() and bool(switch_value("artifact_prepared_numbers"))


def _artifact_sheets_available() -> bool:
    from app.switches import switch_value

    return _artifacts_available() and bool(switch_value("artifact_sheets"))


def _chat_channels_available() -> bool:
    from src.chat_channels.config import channels_enabled
    from src.repositories import use_pg

    return channels_enabled() and use_pg()


def _voice_calls_available() -> bool:
    from src.voice.config import voice_config

    return voice_config().enabled


def _agent_flags_available() -> bool:
    from src import agent_flags

    return agent_flags.enabled()


def _personal_agent_available(_request: Request, user: dict[str, Any] | None) -> bool:
    from src.personal_agent.audience import personal_agent_eligible

    if not isinstance(user, dict) or not _artifacts_available():
        return False
    return personal_agent_eligible(str(user["id"]))


def _knowledge_repository_available(_request: Request, user: dict[str, Any] | None) -> bool:
    from src.knowledge_repository import service, settings

    if not isinstance(user, dict) or not settings.feature_enabled():
        return False
    user_id = str(user["id"])
    return settings.in_rollout_audience(user_id) or service.own(user_id) is not None


def _chat_page_available(request: Request, user: dict[str, Any] | None) -> bool:
    from app.auth.access import can_access
    from app.resource_types import ResourceType

    chat_config = getattr(request.app.state, "chat_config", None)
    if chat_config is None or not chat_config.enabled or not isinstance(user, dict):
        return False
    return can_access(user["id"], ResourceType.CHAT.value, "chat")


def _password_provider_allowed() -> bool:
    from app.auth.provider_registry import provider_allowed

    return provider_allowed("password")


def _sso_forced(email: str) -> bool:
    from app.auth.providers.sso import sso_forced_for_email

    return sso_forced_for_email(email)


def _debug_enabled() -> bool:
    from app.web.shell_templates import _is_debug

    return _is_debug()


def _artifact_data_approvals_enabled() -> bool:
    from src.artifacts.audience import data_approvals_enabled

    return bool(artifacts_nav_enabled() and data_approvals_enabled())


def _open_counts_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("open_counts")) and data_apps_nav_enabled()


def _telemetry_health_enabled() -> bool:
    from src.session_telemetry.health import enabled

    return enabled()


def _issue_triage_enabled() -> bool:
    from src.issue_triage import triage_on

    return triage_on()


def _chat_admin_writes_available() -> bool:
    from app.auth.admin_gate import chat_admin_writes_on

    return chat_admin_writes_on()


def _collaborative_sessions_available() -> bool:
    from src.chat_channels.config import channels_enabled, collaborative_sessions_enabled

    return get_agent_profiles_enabled() and channels_enabled() and collaborative_sessions_enabled()


def _people_enabled() -> bool:
    from src.people.switch import people_enabled

    return people_enabled()


def _agent_chat_setup_available() -> bool:
    from src.agent_chat_setup.switch import available

    return available()


def _agent_chat_setup_switched_on() -> bool:
    from src.agent_chat_setup.switch import enabled

    return enabled()


def _agent_conversations_enabled() -> bool:
    from app.chat.agent_conversations import conversations_enabled

    return conversations_enabled()


def _agent_topics_enabled() -> bool:
    from app.chat.agent_conversations import topics_enabled

    return topics_enabled()


def _approval_levels_enabled() -> bool:
    from app.chat.approval_level import enabled

    return enabled()


def _directory_enabled() -> bool:
    from src.directory.resolve import directory_enabled

    return directory_enabled()


def _data_app_jobs_enabled() -> bool:
    from src.data_apps.jobs import jobs_enabled

    return jobs_enabled()


def _brain_score_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("brain_score"))


def _brain_home_enabled() -> bool:
    from app.switches import switch_value

    return get_knowledge_enabled() and bool(switch_value("brain_home"))


GUARDS: dict[str, Callable[[], bool]] = {
    "knowledge": lambda: get_knowledge_enabled(),
    "knowledge_decisions": lambda: get_knowledge_enabled() and company_decisions_available(),
    "knowledge_brain_score": lambda: get_knowledge_enabled() and _brain_score_enabled(),
    "knowledge_digests": get_knowledge_digests_ui_enabled,
    "studio": get_studio_enabled,
    "issue_reports": issue_reporting_available,
    "agent_profiles": get_agent_profiles_enabled,
    "agent_panel": agent_panel_nav_enabled,
    "computers": computers_nav_enabled,
    "artifacts": _artifacts_available,
    "artifact_web_editor": _artifact_web_editor_available,
    "artifact_sheets": _artifact_sheets_available,
    "artifact_prepared_numbers": _artifact_prepared_numbers_available,
    "store_moderation": get_store_moderation_enabled,
    "user_memory": _chat_user_memory_available,
    "contribute_skill": get_contribute_skill_enabled,
    "metric_governance": get_metric_governance_enabled,
    "company_decisions": company_decisions_available,
    "news": get_news_enabled,
    "agnes_features": get_agnes_features_enabled,
    "corporate_memory_v2": _corporate_memory_available,
    "cant_answer_reports": _cant_answer_reports_available,
    "topic_findings": _topic_findings_available,
    "brain_learned": _brain_learned_available,
    "brain_home": _brain_home_enabled,
    "password_login": lambda: provider_allowed("password"),
    "email_login": lambda: provider_allowed("email"),
    "password_provider": _password_provider_allowed,
    "password_change": _password_provider_allowed,
    "data_apps": data_apps_nav_enabled,
    "sharepoint": _sharepoint_available,
    "chat_channels": _chat_channels_available,
    "voice_calls": _voice_calls_available,
    "agent_flags": _agent_flags_available,
    "collaborative_sessions": _collaborative_sessions_available,
    "chat_admin_writes": _chat_admin_writes_available,
    "agent_workflows_authoring": workflow_authoring_available,
    "telemetry_health": _telemetry_health_enabled,
    "service_accounts_v2": service_accounts_v2_enabled,
    "data_app_jobs": _data_app_jobs_enabled,
    "open_counts": _open_counts_enabled,
    "artifact_data_approvals": _artifact_data_approvals_enabled,
    "issue_triage": _issue_triage_enabled,
    "debug": _debug_enabled,
    "people": _people_enabled,
    "agent_chat_setup": _agent_chat_setup_available,
    "agent_chat_setup_switch": _agent_chat_setup_switched_on,
    "agent_conversations": _agent_conversations_enabled,
    "agent_topics": _agent_topics_enabled,
    "approval_levels": _approval_levels_enabled,
    "directory": _directory_enabled,
}
REQUEST_GUARDS: dict[str, Callable[[Request, dict[str, Any] | None], bool]] = {
    "chat": _chat_page_available,
    "knowledge_repository": _knowledge_repository_available,
    "personal_artifact_agent": _personal_agent_available,
    "agent_workflows": lambda _request, user: workflows_available(user),
    "agent_workflows_instance_authoring": lambda _request, user: instance_workflow_authoring_available(user),
}
NOT_FOUND_GUARDS: Final = frozenset(
    {
        "knowledge",
        "brain_learned",
        "brain_home",
        "knowledge_decisions",
        "knowledge_brain_score",
        "agnes_features",
        "artifact_web_editor",
        "artifact_sheets",
        "artifact_prepared_numbers",
        "metric_governance",
        "company_decisions",
        "password_login",
        "email_login",
        "data_apps",
        "agent_workflows",
        "agent_workflows_authoring",
        "telemetry_health",
        "open_counts",
        "artifact_data_approvals",
        "debug",
        "password_provider",
        "password_change",
    }
)
ACCESS: dict[str, Callable[[dict[str, Any]], bool]] = {
    "wallet": wallet_page_visible,
    "wallet_settings": wallet_settings_visible,
    "user_memory": _user_memory_page_visible,
    "memory_reviewer": _memory_reviewer_visible,
    "memory_proposal_reviewer": _memory_proposal_reviewer_visible,
    "memory_question_reader": _memory_question_reader_visible,
}
CHROMES: Final = frozenset({"admin", "app", "bare"})
SpaRequires = Literal["admin", "transcript_access", "audit_log_access", "super_admin"]
REQUIRES: Final[dict[str, Callable[..., Any]]] = {
    "admin": require_admin,
    "transcript_access": require_transcript_access,
    "audit_log_access": require_audit_log_access,
    "super_admin": require_super_admin,
}


def _retired_builder_target(query: Any) -> str:
    if query.get("open"):
        kept = [("open", query.get("open"))]
        if query.get("schedule"):
            kept.append(("edit", query.get("schedule")))
            if query.get("focus") == "prompt":
                kept.append(("focus", "prompt"))
        if query.get("ask"):
            kept.append(("ask", query.get("ask")))
        return "/agents?" + urlencode(kept)
    return "/agents"


def _agents_builder_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    query = request.query_params
    if query.get("open") and query.get("section"):
        return _retired_builder_target(query)
    return "/agents" if query.get("new") or query.get("template") else None


def _skill_builder_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    return "/agents" if request.query_params.get("type") == "agent" else None


def _agent_builder_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    from app.web.page_flags import is_default_agent

    open_id = request.query_params.get("open")
    if open_id and is_default_agent(open_id):
        return "/chat"
    return _retired_builder_target(request.query_params)


def _chat_conversation_redirect(request: Request, user: dict[str, Any] | None) -> str | None:
    if user is None:
        return None
    from app.web.route_helpers import agent_conversation_redirect, upgrade_discuss_to_bound

    return upgrade_discuss_to_bound(request, user) or agent_conversation_redirect(request, user)


_CONNECT_RESULT_PARAMS: Final = ("connected", "connect_error", "retry")


def _connections_when_named(request: Request) -> str | None:
    query = request.query_params
    if query.get("view") != "connections":
        return None
    params: dict[str, str] = {}
    selected = query.get("sel") or ""
    if selected.startswith("mcp_source:"):
        params["source"] = selected.removeprefix("mcp_source:")
    params.update({key: query[key] for key in _CONNECT_RESULT_PARAMS if query.get(key)})
    return "/settings/connections" + (f"?{urlencode(params)}" if params else "")


_PLUGIN_TABS: Final = {"skill": "skills", "plugin": "plugins", "mcp_source": "connections"}
_CARRIED_PARAMS: Final = ("sel", "new", "q", *_CONNECT_RESULT_PARAMS)


def _store_entity_type(entity_id: str) -> str:
    try:
        from src.repositories import store_entities_repo

        entity = store_entities_repo().get(entity_id)
    except Exception:
        log.debug("could not resolve /library?new=%s to a store entity", entity_id, exc_info=True)
        return ""
    return str((entity or {}).get("type") or "")


def _moved_out_of_library(request: Request) -> str | None:
    query = request.query_params
    view = query.get("view") or ""
    section = query.get("section") or ""
    selected_kind = (query.get("sel") or "").split(":", 1)[0]
    if view == "apps" or section == "data_app" or selected_kind == "data_app":
        return "/apps"
    params: dict[str, str] = {}
    if view in _PLUGIN_TABS.values():
        params["view"] = view
    elif section in _PLUGIN_TABS:
        params["view"] = _PLUGIN_TABS[section]
    elif selected_kind in _PLUGIN_TABS:
        params["view"] = _PLUGIN_TABS[selected_kind]
    elif query.get("scope") == "available":
        params["view"], params["avail"] = "skills", "Not added"
    elif query.get("scope") == "mine" or query.get("stack") == "in_stack" or view in ("agents", "capabilities"):
        params["view"], params["avail"] = "skills", "Added,Always on"
    elif query.get("new") and (kind := _store_entity_type(query["new"])) in ("skill", "plugin"):
        params["view"] = _PLUGIN_TABS[kind]
    else:
        return None
    params.update({key: query[key] for key in _CARRIED_PARAMS if query.get(key)})
    return "/plugins?" + urlencode(params)


def _library_named_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    from app.instance_config import get_named_browse_destinations_enabled
    from app.web.route_helpers import agent_template_redirect, library_redirect_when_named

    template = agent_template_redirect(request)
    if template is not None:
        return template.headers["location"]
    if get_knowledge_enabled() and request.query_params.get("section") == "memory_domain":
        return knowledge_tab_target("memory", request.query_params)
    if not get_named_browse_destinations_enabled():
        return _moved_out_of_library(request) if get_plugins_destination_enabled() else None
    connections = _connections_when_named(request)
    if connections is not None:
        return connections
    redirect = library_redirect_when_named(request)
    return redirect.headers["location"] if redirect is not None else None


def _plugins_in_library(request: Request) -> str:
    query = request.query_params
    view = {"skills": "skills", "plugins": "skills", "connections": "connections"}.get(query.get("view") or "")
    params = {"view": view} if view else {}
    params.update({key: query[key] for key in ("sel", "q") if query.get(key)})
    return "/library" + (f"?{urlencode(params)}" if params else "")


def _plugins_named_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    from app.instance_config import get_named_browse_destinations_enabled

    if not get_named_browse_destinations_enabled():
        return None if get_plugins_destination_enabled() else _plugins_in_library(request)
    query = request.query_params
    selected = query.get("sel") or ""
    if selected.startswith("mcp_source:") or query.get("view") == "connections":
        params: dict[str, str] = {}
        if selected.startswith("mcp_source:"):
            params["source"] = selected.removeprefix("mcp_source:")
        params.update({key: query[key] for key in _CONNECT_RESULT_PARAMS if query.get(key)})
        return "/settings/connections" + (f"?{urlencode(params)}" if params else "")
    return "/marketplace" + (f"?{request.url.query}" if request.url.query else "")


def _marketplace_named_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    from app.instance_config import get_named_browse_destinations_enabled

    query = request.query_params
    mine = query.get("tab") == "my"
    if get_named_browse_destinations_enabled():
        if mine:
            return "/marketplace?stack=in_stack"
        view = _PLUGIN_TABS.get(query.get("section") or "")
        if view is None:
            return None
        params = {"view": view, **{key: value for key, value in query.items() if key not in ("section", "view")}}
        return "/marketplace?" + urlencode(params)
    if get_plugins_destination_enabled():
        return "/plugins?avail=Added%2CAlways+on" if mine else "/plugins"
    return "/library?scope=mine" if mine else "/library?scope=available"


def _named_destination_redirect(library_band: str) -> Callable[[Request, dict[str, Any] | None], str | None]:
    def resolve(_request: Request, _user: dict[str, Any] | None) -> str | None:
        from app.instance_config import get_named_browse_destinations_enabled

        return None if get_named_browse_destinations_enabled() else library_band

    return resolve


_METRIC_CATALOG_CARRIED: Final = ("q", "model", "no_model", "domain", "source", "from_chat")


def _semantic_layer_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    if request.query_params.get("tab") != "all_metrics" or not get_metric_governance_enabled():
        return None
    carried: list[tuple[str, str]] = []
    for key, value in request.query_params.multi_items():
        if not value or key not in _METRIC_CATALOG_CARRIED:
            continue
        carried.append(("no_model", "true") if key == "model" and value == "direct" else (key, value))
    return "/metric-catalog" + (f"?{urlencode(carried)}" if carried else "")


_KNOWLEDGE_CARRIED: Final = ("q", "sel", "entity", "from_chat")


KNOWLEDGE_SIDEBAR_PATHS = ("/semantic-layer/{slug}",)


def full_width_under_knowledge(path: str) -> bool:
    return get_knowledge_enabled() and path.startswith(KNOWLEDGE_SIDEBAR_PATHS)


def knowledge_tab_target(tab: str, query_params: Mapping[str, str]) -> str:
    params = {key: query_params[key] for key in _KNOWLEDGE_CARRIED if query_params.get(key)}
    return f"/knowledge/{tab}" + (f"?{urlencode(params)}" if params else "")


def _decisions_into_knowledge_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    if not get_knowledge_enabled() or not company_decisions_available():
        return None
    return knowledge_tab_target("decisions", request.query_params)


def _memory_into_knowledge_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    if get_knowledge_enabled():
        return knowledge_tab_target("memory", request.query_params)
    return _named_destination_redirect("/library?section=memory_domain")(request, _user)


def _improvement_into_knowledge_redirect(request: Request, user: dict[str, Any] | None) -> str | None:
    from app.auth.access import is_admin_session
    from app.web.router import _curator_work_in_knowledge

    if not user or is_admin_session(user) or not _curator_work_in_knowledge(user):
        return None
    return knowledge_tab_target("memory", {})


def _definitions_into_knowledge_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    if not get_knowledge_enabled():
        return _semantic_layer_redirect(request, _user)
    query = request.query_params
    if query.get("tab") or query.get("legacy"):
        return _semantic_layer_redirect(request, _user)
    return knowledge_tab_target("definitions", request.query_params)


def _local_dev_login_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    if not is_local_dev_mode():
        return None
    from app.auth._common import resolve_post_login_redirect, safe_next_path
    from app.auth.dependencies import _get_local_dev_user

    dev_user = _get_local_dev_user()
    if not dev_user:
        return None
    landing = resolve_post_login_redirect(dev_user["id"])
    return safe_next_path(request.query_params.get("next", ""), default=landing, user_id=dev_user["id"])


def _email_login_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    from app.auth._common import safe_next_path
    from app.auth.providers.email import is_available

    if provider_allowed("email") and not is_available():
        next_path = safe_next_path(request.query_params.get("next", ""), default="")
        next_suffix = f"&next={quote(next_path, safe='')}" if next_path else ""
        return f"/login?error=email_not_configured{next_suffix}"
    return None


def _email_verify_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    from app.auth._common import safe_next_path

    if not provider_allowed("email"):
        return None
    email = request.query_params.get("email", "").strip()
    next_path = safe_next_path(request.query_params.get("next", ""), default="")
    next_suffix = f"?next={quote(next_path, safe='')}" if next_path else ""
    if not email or not request.query_params.get("token", ""):
        return f"/login/email{next_suffix}"
    if _sso_forced(email):
        return f"/auth/sso/login{next_suffix}"
    return None


def _password_reset_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    email = request.query_params.get("email", "")
    if _password_provider_allowed() and email and _sso_forced(email):
        return "/auth/sso/login"
    return None


def _password_setup_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    if not _password_provider_allowed():
        return None
    email = request.query_params.get("email", "")
    if not email or not request.query_params.get("token", ""):
        return "/login/password"
    from app.auth.provider_registry import sign_in_door_for_email

    door = sign_in_door_for_email(email)
    return door.path if door else None


def _home_dashboard_redirect(request: Request, user: dict[str, Any] | None) -> str | None:
    from app.auth.access import has_explicit_grant
    from app.instance_config import get_home_dashboard_enabled
    from app.resource_types import ResourceType

    if get_home_dashboard_enabled(request) or not isinstance(user, dict):
        return None
    chat_cfg = getattr(request.app.state, "chat_config", None)
    can_chat = bool(chat_cfg and chat_cfg.enabled and has_explicit_grant(user["id"], ResourceType.CHAT.value, "chat"))
    return "/chat" if can_chat else "/library"


def _instance_initialized_redirect(_request: Request, _user: dict[str, Any] | None) -> str | None:
    """`/login` once the instance is initialized — the setup wizard serves only an empty instance."""
    try:
        return "/login" if instance_initialized() else None
    except Exception:
        log.exception("first-time setup: user count failed, serving the wizard")
        return None


_APP_STATE_STATUS: Final = {
    "running": "Running",
    "sleeping": "Sleeping",
    "deploying": "Publishing",
    "stopped": "Stopped",
    "error": "Failed",
    "failed": "Failed",
}
_APP_SORT: Final = {"name": "title", "created": "created"}


def _apps_into_artifacts_redirect(request: Request, _user: dict[str, Any] | None) -> str | None:
    if not get_artifacts_apps_merged_enabled() or not _artifacts_available() or not data_apps_nav_enabled():
        return None
    params = request.query_params
    if params.get("offers"):
        return None
    view = params.get("view")
    states = [s.strip().lower() for s in (params.get("state") or "").split(",") if s.strip()]
    chosen = [h.strip() for h in (params.get("hosting") or "").split(",")]
    hosting = ",".join(dict.fromkeys(h for h in chosen if h in ("Hosted", "Linked"))) or {
        "hosted": "Hosted",
        "linked": "Linked",
    }.get(view or params.get("kind") or ("linked" if states == ["linked"] else ""))
    status = [_APP_STATE_STATUS[s] for s in states if s in _APP_STATE_STATUS]
    sort = _APP_SORT.get(params.get("sort") or "")
    query = {
        "kind": "App",
        **({"view": view} if view in ("mine", "shared", "instance") else {}),
        **({"hosting": hosting} if hosting else {}),
        **({"state": ",".join(dict.fromkeys(status))} if status else {}),
        **({"q": params["q"]} if params.get("q") else {}),
        **({"sort": sort} if sort else {}),
    }
    target = "/artifacts?" + urlencode(query)
    sel = params.get("sel")
    if sel:
        return f"/apps/detail/{quote(sel, safe='')}?" + urlencode({"return": target})
    return target


def _service_workflows_admin_redirect(request: Request, user: dict[str, Any] | None) -> str | None:
    if request.query_params.get("view") != "service" or not user or not is_admin_session(user):
        return None
    return "/admin/service-workflows"


def _is_service_workflow(artifact_id: str) -> bool | None:
    from src.repositories import RequiresPostgresBackend, workflows_repo
    from src.workflows.exposure import is_instance_workflow

    try:
        workflow = workflows_repo().get(artifact_id)
    except RequiresPostgresBackend:
        return None
    return None if workflow is None else is_instance_workflow(workflow)


def _workflow_page_redirect(under_admin: bool) -> Callable[[Request, dict[str, Any] | None], str | None]:
    def redirect(request: Request, user: dict[str, Any] | None) -> str | None:
        artifact_id = request.path_params.get("artifact_id", "")
        if not artifact_id or not user or (not under_admin and not is_admin_session(user)):
            return None
        service = _is_service_workflow(artifact_id)
        if service is None or service == under_admin:
            return None
        home = "/admin/service-workflows" if service else "/workflows"
        query = request.url.query
        return f"{home}/{quote(artifact_id, safe='')}" + (f"?{query}" if query else "")

    return redirect


def _service_app_admin_redirect(request: Request, user: dict[str, Any] | None) -> str | None:
    from app.api.data_apps import opens_in_admin
    from src.repositories import data_apps_repo

    slug = request.path_params.get("slug", "")
    if not slug or not user:
        return None
    row = data_apps_repo().get_by_slug(slug)
    if row is None or not opens_in_admin(user, row):
        return None
    query = request.url.query
    return f"/admin/apps/{quote(slug, safe='')}" + (f"?{query}" if query else "")


def _artifact_ask_redirect(request: Request, user: dict[str, Any] | None) -> str | None:
    from app.instance_config import artifacts_config

    if user is None or not artifacts_config().get("enabled"):
        return None
    from app.web.artifact_page_state import artifact_ask_redirect, artifact_ask_target

    artifact_id = request.path_params.get("artifact_id", "")
    try:
        pub, number = artifact_ask_target(artifact_id, user, request.query_params.get("v"))
    except HTTPException:
        return None
    return artifact_ask_redirect(request, user, artifact_id, pub, number)


def _artifact_ask_readable(artifact_id: str, user: dict[str, Any], query: Mapping[str, str]) -> bool:
    from app.web.artifact_page_state import artifact_ask_target

    try:
        artifact_ask_target(artifact_id, user, query.get("v"))
    except HTTPException:
        return False
    return True


REDIRECTS: dict[str, Callable[[Request, dict[str, Any] | None], str | None]] = {
    "apps_into_artifacts": _apps_into_artifacts_redirect,
    "privacy_policy": lambda _request, _user: get_privacy_policy_url(),
    "access_view": access_view_target,
    "login_page": _local_dev_login_redirect,
    "email_login": _email_login_redirect,
    "email_verify": _email_verify_redirect,
    "signed_out_login": lambda _request, user: "/login" if user is None else None,
    "password_reset": _password_reset_redirect,
    "password_setup": _password_setup_redirect,
    "instance_initialized": _instance_initialized_redirect,
    "agents_builder": _agents_builder_redirect,
    "skill_builder": _skill_builder_redirect,
    "agent_builder": _agent_builder_redirect,
    "chat_conversation": _chat_conversation_redirect,
    "decisions_into_knowledge": _decisions_into_knowledge_redirect,
    "memory_named": _memory_into_knowledge_redirect,
    "improvement_into_knowledge": _improvement_into_knowledge_redirect,
    "semantic_layer_tabs": _definitions_into_knowledge_redirect,
    "library_named": _library_named_redirect,
    "plugins_named": _plugins_named_redirect,
    "marketplace_named": _marketplace_named_redirect,
    "home_dashboard": _home_dashboard_redirect,
    "data_packages_named": _named_destination_redirect("/library?section=data_package"),
    "artifact_ask": _artifact_ask_redirect,
    "service_workflows_admin": _service_workflows_admin_redirect,
    "service_workflow_page": _workflow_page_redirect(under_admin=False),
    "people_workflow_page": _workflow_page_redirect(under_admin=True),
    "service_app_admin_page": _service_app_admin_redirect,
}
PERMANENT_REDIRECTS: Final = frozenset({"access_view"})
_DOCUMENT_TEMPLATES: Final = {
    "admin": "spa_document.html",
    "app": "spa_document.html",
    "bare": "spa_document_bare.html",
}
_SHELL_EXCLUDED_PREFIXES: Final = (
    *API_PATH_PREFIXES,
    "/static/",
    "/apps/",
    "/data-apps.git/",
    "/_pub/",
)
_SUPPORT_LINK_SCHEMES: Final = frozenset({"http", "https", "mailto"})
_SUPPORT_BLOCK_TAGS: Final = frozenset({"br", "p", "div", "li", "ul", "ol", "tr", "td", "h1", "h2", "h3", "h4"})

# A dev-server value that is a plain http(s) origin (+ optional path), host
# either a name/IPv4 or a bracketed IPv6 literal (Vite on ``::1``). Nothing in
# this character set is special to HTML or to a JS string literal. Matched with
# ``fullmatch``: ``$`` alone would let a trailing newline through, and the value
# is interpolated into a one-line JS import. The bracket branch is captured
# rather than merely spelled, because its character set says nothing about
# whether the characters form an address — see ``_dev_server_base``.
_DEV_SERVER_RE: Final = re.compile(
    r"https?://(?:[A-Za-z0-9._~-]+|\[(?P<ipv6>[0-9A-Fa-f:.]+)\])(?::\d+)?(?:/[A-Za-z0-9._~/-]*)?"
)

_MISSING_BUILD: Final = (
    '<p class="spa-missing" role="alert">The web application bundle is not built. '
    "Run <code>pnpm --dir web build</code> (or set AGNES_SPA_DEV_SERVER for the Vite dev server).</p>"
)


@dataclass(frozen=True)
class SpaRoute:
    path: str
    spa: bool
    title: str = ""
    chrome: str = "admin"
    guard: str | None = None
    access: str | None = None
    admin: bool = True
    requires: SpaRequires = "admin"
    stylesheets: tuple[str, ...] = ()
    entity: str | None = None
    section_tabs: bool = False
    detail_back: str | None = None
    sheet: bool = False
    full_width: bool = False
    app_screen: bool = False
    private: bool = False
    public: bool = False
    session_only: bool = False
    redirect: str | None = None
    switch: str | None = None


_ROUTE_KEYS: Final = frozenset(
    {
        "path",
        "spa",
        "title",
        "chrome",
        "guard",
        "access",
        "admin",
        "requires",
        "stylesheets",
        "entity",
        "section_tabs",
        "detail_back",
        "sheet",
        "full_width",
        "app_screen",
        "private",
        "public",
        "session_only",
        "redirect",
        "switch",
    }
)

# A `{name}` path parameter: FastAPI's own spelling, so the template a route
# declares here is the exact string web/src/routePattern.ts translates to
# TanStack's `$name`.
_PARAM_RE: Final = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
_SPLAT: Final = "/$"
_SPLAT_PARAM: Final = "_splat"


def is_splat(path: str) -> bool:
    return path.endswith(_SPLAT)


def server_path(path: str) -> str:
    return f"{path[: -len(_SPLAT)]}/{{{_SPLAT_PARAM}:path}}" if is_splat(path) else path


_TOPIC_SLUG = re.compile(r"[\w]+(?:-[\w]+)*")


@dataclass(frozen=True)
class EntityLookup:
    """Server-side existence check for a parameterized SPA route: a missing id
    must answer the same 404 the Jinja twin gives, not a 200 shell that renders
    an error client-side."""

    exists: Callable[[str, dict[str, Any]], bool]
    not_found: str
    splat_exists: Callable[[str, str, dict[str, Any], Mapping[str, str]], bool] | None = None
    denied: Callable[[str, dict[str, Any]], str | None] | None = None
    exists_for_query: Callable[[str, dict[str, Any], Mapping[str, str]], bool] | None = None
    exists_params: Callable[[Mapping[str, str], dict[str, Any]], bool] | None = None


def _session_transcript_exists(params: Mapping[str, str], user: dict[str, Any]) -> bool:
    from app.api.admin_sessions import _chat_id_from_session_file, _resolve_session_target
    from src.session_telemetry.stored import find_stored_session

    username, session_file = params["username"], params["session_file"]
    try:
        _resolve_session_target(username, session_file)
    except HTTPException as exc:
        if exc.status_code != 404:
            return False
        if _chat_id_from_session_file(session_file) is not None:
            return True
        return find_stored_session(f"{username}/{session_file}") is not None
    return True


def _artifact_action_exists(params: Mapping[str, str], user: dict[str, Any]) -> bool:
    from app.artifacts.access import effective_level
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(params["artifact_id"])
    return artifact is not None and effective_level(user, artifact) is not None


def _artifact_access_request_exists(request_id: str, user: dict[str, Any]) -> bool:
    from src.artifacts import access_requests
    from src.artifacts.errors import ArtifactError

    try:
        access_requests.get_for_decider(request_id, user)
    except ArtifactError:
        return False
    return True


def _artifact_exists(artifact_id: str, user: dict[str, Any]) -> bool:
    from app.artifacts.access import effective_level
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(artifact_id)
    return artifact is not None and effective_level(user, artifact) is not None


def _working_copy_exists(working_copy_id: str, user: dict[str, Any]) -> bool:
    from app.artifacts.access import human_id
    from src.repositories import artifact_working_copies_repo

    row = artifact_working_copies_repo().get(working_copy_id)
    return row is not None and row["owner_user_id"] == human_id(user)


def _data_package_exists(package_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import data_packages_repo

    return data_packages_repo().get(package_id) is not None  # mirror the Jinja handler's lookup


def _collection_readable(slug: str, user: dict[str, Any]) -> bool:
    from contextlib import contextmanager

    from app.auth.dependencies import _get_db
    from app.auth.read_scope import read_scope_for_request
    from app.web.library_state import readable_collection_by_slug

    with contextmanager(_get_db)() as conn:
        try:
            readable_collection_by_slug(slug, user, conn, read_scope_for_request(user))
        except HTTPException as exc:
            if exc.status_code == 404:
                return False
            raise
    return True


def _collection_file_readable(params: Mapping[str, str], user: dict[str, Any]) -> bool:
    from contextlib import contextmanager

    from app.auth.dependencies import _get_db
    from app.web.library_state import resolve_library_file

    with contextmanager(_get_db)() as conn:
        try:
            resolve_library_file(params["slug"], params["file_id"], user, conn)
        except HTTPException as exc:
            if exc.status_code == 404:
                return False
            raise
    return True


def _memory_domain_slug_exists(slug: str, user: dict[str, Any]) -> bool:
    from src.repositories import memory_domains_repo

    return memory_domains_repo().get_by_slug(slug) is not None


def _memory_domain_denied(slug: str, user: dict[str, Any]) -> str | None:
    from contextlib import contextmanager

    from app.auth.access import can_access
    from app.auth.dependencies import _get_db
    from app.resource_types import ResourceType
    from src.repositories import memory_domains_repo

    domain = memory_domains_repo().get_by_slug(slug)
    if domain is None:
        return None
    with contextmanager(_get_db)() as conn:
        allowed = can_access(user["id"], ResourceType.MEMORY_DOMAIN.value, domain["id"], conn)
    return None if allowed else f"not_shared:memory domain:{slug}"


def _mcp_source_exists(source_id: str, user: dict[str, Any]) -> bool:
    from app.api.mcp_passthrough import source_detail_payload

    return source_detail_payload(source_id, user) is not None


def _admin_mcp_source_exists(source_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import mcp_sources_repo

    return mcp_sources_repo().get(source_id) is not None


def _purchased_mcp_source(source_id: str, user: dict[str, Any]) -> str | None:
    from src.wallet.access_classify import is_purchased_source

    return "purchased_access_managed" if is_purchased_source(source_id) else None


def _mcp_tool_exists(tool_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import tool_registry_repo

    return tool_registry_repo().get(tool_id) is not None


def _table_exists(table_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import table_registry_repo

    return table_registry_repo().get(table_id) is not None


def _table_denied(table_id: str, user: dict[str, Any]) -> str | None:
    from contextlib import contextmanager

    from app.api.catalog import table_not_shared_detail, table_parent_packages_and_access
    from app.auth.dependencies import _get_db
    from src.repositories import table_registry_repo

    table = table_registry_repo().get(table_id)
    if table is None:
        return None
    with contextmanager(_get_db)() as conn:
        _, allowed = table_parent_packages_and_access(table_id, user, conn)
        return None if allowed else table_not_shared_detail(table_id, user, conn)


def _store_entity_visible(entity_id: str, user: dict[str, Any]) -> bool:
    from contextlib import contextmanager

    from app.api.store import _enforce_visibility
    from app.auth.dependencies import _get_db
    from src.repositories import store_entities_repo

    entity = store_entities_repo().get(entity_id)
    if entity is None:
        return False
    with contextmanager(_get_db)() as conn:
        _enforce_visibility(entity, user, conn)
    return True


def _store_entity_inner_visible(params: Mapping[str, str], user: dict[str, Any]) -> bool:
    return _store_entity_visible(params["entity_id"], user)


def _store_entity_editable(entity_id: str, user: dict[str, Any]) -> bool:
    from contextlib import contextmanager

    from app.api.store import admin_reads_entity
    from app.auth.dependencies import _get_db
    from src.repositories import store_entities_repo

    entity = store_entities_repo().get(entity_id)
    if entity is None:
        return False
    if entity["owner_user_id"] == user["id"]:
        return True
    with contextmanager(_get_db)() as conn:
        return admin_reads_entity(entity, user, conn)


def _curated_plugin_exists(params: Mapping[str, str], user: dict[str, Any]) -> bool:
    from src.marketplace_filter import plugin_hidden_on_this_instance
    from src.repositories import marketplace_plugins_repo

    row = marketplace_plugins_repo().get(params["marketplace_id"], params["plugin_name"])
    return row is not None and not plugin_hidden_on_this_instance(row)


def _recipe_slug_exists(slug: str, user: dict[str, Any]) -> bool:
    from app.api.recipes import visible_recipe_by_slug

    return visible_recipe_by_slug(slug, user) is not None


def _recipe_exists(recipe_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import recipes_repo

    return recipes_repo().get(recipe_id) is not None


def _doc_page_exists(slug: str, user: dict[str, Any]) -> bool:
    from app import documentation

    return documentation.get_page(slug) is not None


def _agnes_features_page_exists(slug: str, user: dict[str, Any]) -> bool:
    from app.agnes_features import content

    return content.get_page(slug) is not None


def _data_package_slug_readable(slug: str, user: dict[str, Any]) -> bool:
    from contextlib import contextmanager

    from app.api.stack_views import require_readable_package
    from app.auth.dependencies import _get_db
    from src.repositories import data_packages_repo

    pkg = data_packages_repo().get_by_slug(slug)
    if pkg is None:
        return False
    with contextmanager(_get_db)() as conn:
        require_readable_package(user, pkg, conn)
    return True


def _store_submission_exists(submission_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import store_submissions_repo

    return store_submissions_repo().get(submission_id) is not None


def _user_exists(user_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import users_repo

    return users_repo().get_by_id(user_id) is not None


def _service_account_exists(service_account_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import users_repo

    return is_service_account(users_repo().get_by_id(service_account_id))


def _data_app_exists(slug: str, user: dict[str, Any]) -> bool:
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug(slug, include_trashed=True)
    if row is None or row.get("state") == "linked_hidden":
        return False
    if row.get("trashed_at") is not None:
        from app.api.data_apps import _trash_visible_to

        return _trash_visible_to(user, row)
    return True


def _data_app_denied(slug: str, user: dict[str, Any]) -> str | None:
    from app.auth.data_app_viewer import can_view_data_app
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug(slug, include_trashed=True)
    if row is None or row.get("trashed_at") is not None or can_view_data_app(user["id"], row):
        return None
    return f"not_shared:data app:{slug}"


def _workflow_readable(artifact_id: str, user: dict[str, Any]) -> bool:
    from datetime import UTC, datetime

    from app.artifacts.access import effective_level
    from src.repositories import artifacts_repo, workflow_authority_repo, workflows_repo
    from src.workflows import exposure

    artifact = artifacts_repo().get(artifact_id)
    if artifact is None or not exposure.can_see(user, workflows_repo().get(artifact_id)):
        return False
    if effective_level(user, artifact) is not None:
        return True
    if artifact.get("status") == "trashed":
        return False
    return workflow_authority_repo().is_active_deputy(artifact_id, str(user["id"]), datetime.now(UTC))


def _workflow_form_submittable(artifact_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import RequiresPostgresBackend
    from src.workflows import form_runs
    from src.workflows.engine.runs import RunRefused

    try:
        form_runs.show_form(caller_user_id=str(user["id"]), artifact_id=artifact_id)
    except RunRefused:
        return False
    except RequiresPostgresBackend:
        return False
    return True


def _workflow_task_visible(task_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import RequiresPostgresBackend, workflow_human_tasks_repo
    from src.repositories.workflow_human_tasks_pg import may_view

    try:
        task = workflow_human_tasks_repo().get(task_id)
    except RequiresPostgresBackend:
        return False
    return task is not None and may_view(task, str(user["id"]))


def _workflow_consent_asked(artifact_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import RequiresPostgresBackend
    from src.workflows import consents

    try:
        return consents.consent_request(artifact_id, str(user["id"])) is not None
    except RequiresPostgresBackend:
        return False


def _workflow_approval_visible(approval_id: str, user: dict[str, Any]) -> bool:
    from datetime import UTC, datetime

    from src.repositories import RequiresPostgresBackend, workflow_approvals_repo
    from src.workflows.approvals import visible_to

    try:
        repo = workflow_approvals_repo()
        row = repo.get(approval_id)
        if row is None:
            return False
        context = repo.context_for([approval_id]).get(approval_id)
    except RequiresPostgresBackend:
        return False
    return context is not None and visible_to(row, context, str(user["id"]), datetime.now(UTC))


def _workflow_run_settleable(run_id: str, user: dict[str, Any]) -> bool:
    from src.workflows.engine import runs as engine_runs

    try:
        run = engine_runs.run_for(run_id)
    except engine_runs.RunRefused:
        return False
    person = str(user["id"])
    try:
        engine_runs.authorize_run(user, run, person)
        return True
    except engine_runs.RunRefused:
        return engine_runs.can_settle_any(user, person, run)


def _chat_channel_member(channel_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import RequiresPostgresBackend, chat_channel_repo

    try:
        return chat_channel_repo().get_member(channel_id, str(user["id"])) is not None
    except RequiresPostgresBackend:
        return False


def _wallet_purchase_exists(purchase_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import RequiresPostgresBackend, wallet_repo

    try:
        return wallet_repo().get_purchase(purchase_id) is not None
    except RequiresPostgresBackend:
        return False


def _studio_domain_exists(slug: str, user: dict[str, Any]) -> bool:
    from app.web.studio import get_domain

    return get_domain(slug) is not None


def _server_config_area_exists(area_id: str, user: dict[str, Any]) -> bool:
    from app.api.server_config_layout import AREAS

    return any(area["id"] == area_id for area in AREAS)


def _wallet_person_exists(user_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import RequiresPostgresBackend, wallet_repo

    try:
        return wallet_repo().wallet_person(user_id) is not None
    except RequiresPostgresBackend:
        return False


def _wallet_merchant_exists(merchant_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import RequiresPostgresBackend, wallet_repo

    try:
        return any(row["id"] == merchant_id for row in wallet_repo().list_merchants())
    except RequiresPostgresBackend:
        return False


def _wallet_mandate_exists(mandate_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import RequiresPostgresBackend, wallet_repo

    try:
        return wallet_repo().get_mandate(mandate_id) is not None
    except RequiresPostgresBackend:
        return False


def _semantic_model_exists(slug: str, user: dict[str, Any]) -> bool:
    from src.repositories import semantic_model_repo

    return semantic_model_repo().get_by_slug(slug) is not None


def _semantic_model_readable(slug: str, user: dict[str, Any], query: Mapping[str, str]) -> bool:
    from contextlib import contextmanager

    from app.auth.dependencies import _get_db
    from app.web.route_helpers import readable_model_for_link

    with contextmanager(_get_db)() as conn:
        return readable_model_for_link(slug, query.get("model_id", ""), user, conn) is not None


def _metric_readable(_: str, metric_id: str, user: dict[str, Any], query: Mapping[str, str]) -> bool:
    from contextlib import contextmanager

    from app.api.metric_catalog import readable_metric
    from app.auth.dependencies import _get_db

    with contextmanager(_get_db)() as conn:
        return readable_metric(metric_id, user, conn) is not None


def _content_system_readable(_: str, ref: str, user: dict[str, Any], query: Mapping[str, str]) -> bool:
    from app.api.content_systems import resolve_page_ref
    from src.content_systems.resolve import ContentSystemError

    try:
        resolve_page_ref(ref, user)
    except ContentSystemError:
        return False
    return True


def _content_system_exists(ref: str, user: dict[str, Any]) -> bool:
    return False


def _metric_exists(metric_id: str, user: dict[str, Any]) -> bool:
    return False


def _certified_query_readable(_: str, ref: str, user: dict[str, Any], query: Mapping[str, str]) -> bool:
    from contextlib import contextmanager

    from app.api.certified_queries import _find, _Reach
    from app.auth.dependencies import _get_db
    from src.repositories import RequiresPostgresBackend

    try:
        with contextmanager(_get_db)() as conn:
            found = _find(ref)
            return found is not None and _Reach(user, conn).readable(found["sql"])
    except RequiresPostgresBackend:
        return False


def _certified_query_exists(ref: str, user: dict[str, Any]) -> bool:
    return False


def _definition_readable(path: str, ref: str, user: dict[str, Any], query: Mapping[str, str]) -> bool:
    kind, _, def_id = ref.partition("/")
    if not def_id:
        return False
    if kind == "metric":
        return _metric_readable(path, def_id, user, query)
    if kind == "query":
        return _certified_query_readable(path, def_id, user, query)
    if kind == "term":
        from app.api.glossary import glossary_term_filter
        from src.repositories import glossary_repo

        term = glossary_repo().get(def_id)
        if term is None:
            return False
        visible = glossary_term_filter(user)
        return visible is None or visible(term)
    return False


def _company_decision_readable(_: str, decision_id: str, user: dict[str, Any], query: Mapping[str, str]) -> bool:
    from src.company_decisions import service
    from src.company_decisions.errors import DecisionError
    from src.repositories import RequiresPostgresBackend

    try:
        service.get_decision(user, decision_id, person_credential=True)
    except (DecisionError, RequiresPostgresBackend):
        return False
    return True


def _decision_request_readable(request_id: str, user: dict[str, Any]) -> bool:
    from src.company_decisions import requests
    from src.company_decisions.errors import DecisionError
    from src.repositories import RequiresPostgresBackend

    try:
        requests.get_request(requests.caller_for(user, person_credential=True, via="web"), request_id)
    except (DecisionError, RequiresPostgresBackend):
        return False
    return True


def _decision_offer_readable(offer_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import RequiresPostgresBackend, decision_offers_repo

    try:
        row = decision_offers_repo().get(offer_id)
    except RequiresPostgresBackend:
        return False
    return row is not None and row["user_id"] == str(user.get("id"))


def _decision_item_shaped(item_id: str, _user: dict[str, Any]) -> bool:
    return re.fullmatch(r"oi_[0-9a-f]{16}", item_id) is not None


def _schedule_proposal_owned(proposal_id: str, user: dict[str, Any]) -> bool:
    from app.api.agent_schedule_proposals import owned_proposal
    from src.repositories import RequiresPostgresBackend

    try:
        return owned_proposal(proposal_id, str(user["id"])) is not None
    except RequiresPostgresBackend:
        return False


def _brain_score_set_exists(set_id: str, _user: dict[str, Any]) -> bool:
    from src.repositories import RequiresPostgresBackend, brain_score_repo

    try:
        return brain_score_repo().get_set(set_id) is not None
    except RequiresPostgresBackend:
        return False


def _semantic_object_exists(slug: str, object_id: str, user: dict[str, Any], query: Mapping[str, str]) -> bool:
    from contextlib import contextmanager

    from app.auth.dependencies import _get_db
    from app.services.semantic_object_detail import SemanticObjectNotFound, build_semantic_object_detail

    with contextmanager(_get_db)() as conn:
        try:
            build_semantic_object_detail(slug, object_id, model_id=query.get("model_id", ""), user=user, conn=conn)
        except SemanticObjectNotFound:
            return False
    return True


def _memory_proposal_exists(proposal_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation()) is not None


def _memory_proposal_denied(proposal_id: str, user: dict[str, Any]) -> str | None:
    from src.corporate_memory.curation import (
        curated_domain_ids,
        metric_owner_domains,
        metric_owner_scope,
        sees_proposal,
    )
    from src.repositories import improvement_proposals_repo
    from src.semantic.metric_owner_routes import owner_may_see

    row = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    if row is None:
        return "not_a_curator"
    if sees_proposal(curated_domain_ids(user), row):
        return None
    owned = metric_owner_scope(user)
    if owner_may_see(owned, row, readable_domains=metric_owner_domains(user, owned)):
        return None
    return "not_a_curator"


def _memory_item_exists(item_id: str, user: dict[str, Any]) -> bool:
    from src.repositories import memory_items_repo

    return memory_items_repo().get(item_id, reader=MemoryReader.organisation()) is not None


def _memory_item_denied(item_id: str, user: dict[str, Any]) -> str | None:
    from src.corporate_memory.curation import curated_domain_ids, sees_domains
    from src.repositories import memory_items_repo

    row = memory_items_repo().get(item_id, reader=MemoryReader.organisation())
    return None if row is not None and sees_domains(curated_domain_ids(user), row["domain_ids"]) else "not_a_curator"


def _directory_person_exists(email: str, user: dict[str, Any]) -> bool:
    from src.directory import resolve
    from src.repositories import RequiresPostgresBackend

    try:
        found = resolve.person(email)
        if found is None:
            return False
        from src.people.hidden import hidden_people, is_hidden
        from src.people.switch import people_enabled

        if people_enabled() and is_hidden(found, hidden_people()):
            from src.user_identity import normalize_email

            return normalize_email(user.get("email")) == normalize_email(found.get("email"))
        return True
    except RequiresPostgresBackend:
        return False


def _people_group_exists(group_id: str, user: dict[str, Any]) -> bool:
    from src.people import groups as people_groups
    from src.repositories import RequiresPostgresBackend

    try:
        return people_groups.group_rules(people_groups.viewer_of(user)).shown(group_id)
    except RequiresPostgresBackend:
        return False


ENTITIES: dict[str, EntityLookup] = {
    "server_config_area": EntityLookup(exists=_server_config_area_exists, not_found="area_not_found"),
    "studio_domain": EntityLookup(exists=_studio_domain_exists, not_found="unknown studio domain"),
    "data_package": EntityLookup(exists=_data_package_exists, not_found="data_package_not_found"),
    "mcp_source": EntityLookup(exists=_mcp_source_exists, not_found="connection_not_found"),
    "admin_mcp_source": EntityLookup(exists=_admin_mcp_source_exists, not_found="mcp_source_not_found"),
    "admin_mcp_source_editable": EntityLookup(
        exists=_admin_mcp_source_exists, not_found="mcp_source_not_found", denied=_purchased_mcp_source
    ),
    "mcp_tool": EntityLookup(exists=_mcp_tool_exists, not_found="mcp_tool_not_found"),
    "table": EntityLookup(exists=_table_exists, not_found="table_not_found", denied=_table_denied),
    "data_package_by_slug": EntityLookup(exists=_data_package_slug_readable, not_found="data_package_not_found"),
    "store_submission": EntityLookup(exists=_store_submission_exists, not_found="submission_not_found"),
    "store_entity": EntityLookup(exists=_store_entity_visible, not_found="entity_not_found"),
    "store_entity_edit": EntityLookup(exists=_store_entity_editable, not_found="entity_not_found"),
    "store_entity_inner": EntityLookup(
        exists=lambda value, user: False,
        not_found="entity_not_found",
        exists_params=_store_entity_inner_visible,
    ),
    "curated_plugin": EntityLookup(
        exists=lambda value, user: False,
        not_found="plugin_not_found",
        exists_params=_curated_plugin_exists,
    ),
    "wallet_purchase": EntityLookup(exists=_wallet_purchase_exists, not_found="purchase_not_found"),
    "user": EntityLookup(exists=_user_exists, not_found="User not found"),
    "service_account": EntityLookup(exists=_service_account_exists, not_found="Service account not found"),
    "wallet_person": EntityLookup(exists=_wallet_person_exists, not_found="user_not_found"),
    "wallet_merchant": EntityLookup(exists=_wallet_merchant_exists, not_found="merchant_not_found"),
    "wallet_mandate": EntityLookup(exists=_wallet_mandate_exists, not_found="mandate_not_found"),
    "semantic_model": EntityLookup(
        exists=_semantic_model_exists,
        not_found="semantic_model_not_found",
        splat_exists=_semantic_object_exists,
        exists_for_query=_semantic_model_readable,
    ),
    "content_system": EntityLookup(
        exists=_content_system_exists, not_found="Content system not found", splat_exists=_content_system_readable
    ),
    "metric": EntityLookup(exists=_metric_exists, not_found="metric_not_found", splat_exists=_metric_readable),
    "certified_query": EntityLookup(
        exists=_certified_query_exists,
        not_found="certified_query_not_found",
        splat_exists=_certified_query_readable,
    ),
    "definition": EntityLookup(
        exists=lambda value, user: False,
        not_found="definition_not_found",
        splat_exists=_definition_readable,
    ),
    "topic": EntityLookup(
        exists=lambda value, user: _TOPIC_SLUG.fullmatch(value) is not None,
        not_found="topic_not_found",
    ),
    "subject": EntityLookup(
        exists=lambda value, user: _TOPIC_SLUG.fullmatch(value) is not None,
        not_found="subject_not_found",
    ),
    "company_decision": EntityLookup(
        exists=lambda value, user: False,
        not_found="decision_not_found",
        splat_exists=_company_decision_readable,
    ),
    "brain_score_set": EntityLookup(exists=_brain_score_set_exists, not_found="set_not_found"),
    "decision_request": EntityLookup(exists=_decision_request_readable, not_found="request_not_found"),
    "decision_offer": EntityLookup(exists=_decision_offer_readable, not_found="offer_not_found"),
    "decision_item": EntityLookup(exists=_decision_item_shaped, not_found="item_not_found"),
    "schedule_proposal": EntityLookup(exists=_schedule_proposal_owned, not_found="proposal_not_found"),
    "workflow": EntityLookup(exists=_workflow_readable, not_found="workflow_not_found"),
    "workflow_form": EntityLookup(exists=_workflow_form_submittable, not_found="form_not_found"),
    "workflow_task": EntityLookup(exists=_workflow_task_visible, not_found="task_not_found"),
    "workflow_consent_request": EntityLookup(exists=_workflow_consent_asked, not_found="consent_request_not_found"),
    "workflow_approval": EntityLookup(exists=_workflow_approval_visible, not_found="approval_not_found"),
    "workflow_run": EntityLookup(exists=_workflow_run_settleable, not_found="workflow_run_not_found"),
    "data_app": EntityLookup(exists=_data_app_exists, not_found="data_app_not_found", denied=_data_app_denied),
    "chat_channel": EntityLookup(exists=_chat_channel_member, not_found="channel_not_found"),
    "doc_page": EntityLookup(exists=_doc_page_exists, not_found="Documentation page not found"),
    "agnes_features_page": EntityLookup(exists=_agnes_features_page_exists, not_found="Feature page not found"),
    "recipe": EntityLookup(exists=_recipe_exists, not_found="recipe_not_found"),
    "collection_by_slug": EntityLookup(exists=_collection_readable, not_found="collection_not_found"),
    "collection_file": EntityLookup(
        exists=lambda value, user: False,
        not_found="file_not_found",
        exists_params=_collection_file_readable,
    ),
    "memory_domain_by_slug": EntityLookup(
        exists=_memory_domain_slug_exists, not_found="memory_domain_not_found", denied=_memory_domain_denied
    ),
    "recipe_by_slug": EntityLookup(exists=_recipe_slug_exists, not_found="recipe_not_found"),
    "memory_proposal": EntityLookup(
        exists=_memory_proposal_exists, not_found="proposal_not_found", denied=_memory_proposal_denied
    ),
    "memory_item": EntityLookup(exists=_memory_item_exists, not_found="item_not_found", denied=_memory_item_denied),
    "working_copy": EntityLookup(exists=_working_copy_exists, not_found="working_copy_not_found"),
    "artifact": EntityLookup(exists=_artifact_exists, not_found="artifact_not_found"),
    "artifact_access_request": EntityLookup(
        exists=_artifact_access_request_exists, not_found="access_request_not_found"
    ),
    "artifact_ask": EntityLookup(
        exists=lambda value, user: False, not_found="artifact_not_found", exists_for_query=_artifact_ask_readable
    ),
    "artifact_action": EntityLookup(
        exists=lambda value, user: False, not_found="artifact_not_found", exists_params=_artifact_action_exists
    ),
    "session_transcript": EntityLookup(
        exists=lambda value, user: False, not_found="session_not_found", exists_params=_session_transcript_exists
    ),
    "directory_person": EntityLookup(exists=_directory_person_exists, not_found="directory_person_not_found"),
    "people_group": EntityLookup(exists=_people_group_exists, not_found="people_group_not_found"),
}


def _typed(raw: dict[str, Any], key: str, kind: type, default: Any, where: str) -> Any:
    """One route field, or the default — never a coercion.

    ``type(value) is kind`` rather than ``isinstance``: ``bool`` is a subclass of
    ``int``, so ``isinstance`` would accept ``"spa": 1`` and quietly mount a
    route the author did not ask for.
    """
    if key not in raw:
        return default
    value = raw[key]
    if type(value) is not kind:
        raise ValueError(f"web/pages: {where}: {key} must be {kind.__name__}, got {type(value).__name__}")
    return value


def load_spa_routes(pages_dir: Path = PAGES_DIR) -> list[SpaRoute]:
    return parse_spa_routes(routes_document(pages_dir))


def parse_spa_routes(data: dict[str, Any]) -> list[SpaRoute]:
    """Parse and validate the route list.

    Strict on purpose. These records decide which paths React owns, and they are read
    once at import: a typo that coerces into a plausible route (``"spa": "no"``
    is truthy, a repeated path silently shadows the first) would surface as a
    page serving the wrong renderer, not as an error anyone can trace back here.
    """
    routes: list[SpaRoute] = []
    seen: set[str] = set()
    for index, raw in enumerate(data.get("routes", [])):
        where = (
            f"{fragment_name(raw['path'])}.json"
            if isinstance(raw, dict) and type(raw.get("path")) is str
            else f"routes[{index}]"
        )
        if not isinstance(raw, dict):
            raise ValueError(f"web/pages: {where}: entry must be an object")  # noqa: TRY004
        if "path" not in raw:
            raise ValueError(f"web/pages: {where}: missing 'path'")
        unknown = sorted(set(raw) - _ROUTE_KEYS)
        if unknown:
            raise ValueError(f"web/pages: {where}: unknown field(s) {unknown}; a route may carry {sorted(_ROUTE_KEYS)}")
        guard = raw.get("guard")
        if guard is not None and type(guard) is not str:
            raise ValueError(f"web/pages: {where}: guard must be str or null")
        access = raw.get("access")
        if access is not None and type(access) is not str:
            raise ValueError(f"web/pages: {where}: access must be str or null")
        entity = raw.get("entity")
        if entity is not None and type(entity) is not str:
            raise ValueError(f"web/pages: {where}: entity must be str or null")
        redirect = raw.get("redirect")
        if redirect is not None and type(redirect) is not str:
            raise ValueError(f"web/pages: {where}: redirect must be str or null")
        switch = raw.get("switch")
        if switch is not None and type(switch) is not str:
            raise ValueError(f"web/pages: {where}: switch must be str or null")
        detail_back = raw.get("detail_back")
        if detail_back is not None and type(detail_back) is not str:
            raise ValueError(f"web/pages: {where}: detail_back must be str or null")
        stylesheets = _typed(raw, "stylesheets", list, [], where)
        if any(type(sheet) is not str for sheet in stylesheets):
            raise ValueError(f"web/pages: {where}: stylesheets must be a list of str")
        chrome = _typed(raw, "chrome", str, "admin", where)
        route = SpaRoute(
            path=_typed(raw, "path", str, "", where),
            spa=_typed(raw, "spa", bool, False, where),
            title=_typed(raw, "title", str, "", where),
            chrome=chrome,
            guard=guard,
            access=access,
            admin=_typed(raw, "admin", bool, True, where),
            requires=_typed(raw, "requires", str, "admin", where),
            stylesheets=tuple(stylesheets),
            entity=entity,
            section_tabs=_typed(raw, "section_tabs", bool, False, where),
            detail_back=detail_back,
            sheet=_typed(raw, "sheet", bool, chrome == "app", where),
            full_width=_typed(raw, "full_width", bool, False, where),
            app_screen=_typed(raw, "app_screen", bool, False, where),
            private=_typed(raw, "private", bool, False, where),
            public=_typed(raw, "public", bool, False, where),
            session_only=_typed(raw, "session_only", bool, False, where),
            redirect=redirect,
            switch=switch,
        )
        if not route.path.startswith("/"):
            raise ValueError(f"web/pages: path must start with '/': {route.path!r}")
        if route.chrome not in CHROMES:
            raise ValueError(f"web/pages: unknown chrome {route.chrome!r} for {route.path}")
        if route.guard is not None and route.guard not in GUARDS and route.guard not in REQUEST_GUARDS:
            raise ValueError(f"web/pages: unknown guard {route.guard!r} for {route.path}")
        if route.access is not None and route.access not in ACCESS:
            raise ValueError(f"web/pages: unknown access {route.access!r} for {route.path}")
        if route.redirect is not None and route.redirect not in REDIRECTS:
            raise ValueError(f"web/pages: unknown redirect {route.redirect!r} for {route.path}")
        if route.switch is not None and (_rollout_switch(route.switch) is None or (route.spa and not route.app_screen)):
            raise ValueError(
                f"web/pages: {where}: 'switch' names a rollout switch that turns a server page into this React "
                f"page, so the route keeps 'spa': false, or that makes a React app screen full-screen: {route.path!r}"
            )
        if route.requires not in REQUIRES:
            raise ValueError(f"web/pages: unknown requires {route.requires!r} for {route.path}")
        if route.requires != "admin" and not route.admin:
            raise ValueError(
                f"web/pages: {where}: 'requires' narrows an admin route, so a route without 'admin' takes none: "
                f"{route.path!r}"
            )
        if route.public and (route.admin or route.access is not None or route.entity is not None):
            raise ValueError(
                f"web/pages: {where}: a public route serves signed-out visitors, so it takes "
                f"no 'admin', 'access' or 'entity': {route.path!r}"
            )
        if route.session_only and (route.public or route.admin):
            raise ValueError(
                f"web/pages: {where}: 'session_only' gates a signed-in, non-admin page, so it takes "
                f"no 'public' or 'admin': {route.path!r}"
            )
        if route.public != (route.chrome == "bare"):
            raise ValueError(f"web/pages: {where}: 'public' and the 'bare' chrome go together: {route.path!r}")
        params = _PARAM_RE.findall(route.path)
        if len(params) > 1 and (route.entity not in ENTITIES or ENTITIES[route.entity].exists_params is None):
            raise ValueError(
                f"web/pages: {where}: a route with several path parameters needs an entity "
                f"that checks them all ('exists_params'): {route.path!r}"
            )
        if params:
            if route.entity is None or route.entity not in ENTITIES:
                raise ValueError(
                    f"web/pages: {where}: a parameterized route needs a registered "
                    f"'entity' (got {route.entity!r}) for {route.path!r}"
                )
        elif route.entity is not None and not is_splat(route.path):
            raise ValueError(f"web/pages: {where}: 'entity' is only for a parameterized path, got {route.path!r}")
        if is_splat(route.path) and (route.entity not in ENTITIES or ENTITIES[route.entity].splat_exists is None):
            raise ValueError(f"web/pages: {where}: a trailing '/$' needs an entity with a splat lookup: {route.path!r}")
        if route.path in seen:
            raise ValueError(f"web/pages: duplicate path {route.path!r}")
        seen.add(route.path)
        routes.append(route)
    return routes


def read_manifest(path: Path | None = None) -> dict[str, Any] | None:
    """The built bundle's manifest, or ``None`` when there is no usable one.

    Missing, half-written and malformed all mean the same thing — no finished
    build — and none of them is a server fault, so each one fails soft into the
    visible notice rather than a 500 on every SPA page.
    """
    path = path or MANIFEST_PATH
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        log.warning("SPA manifest unreadable at %s: %s", path, exc)
        return None
    if not isinstance(manifest, dict):
        log.warning("SPA manifest at %s is not an object", path)
        return None
    return manifest


def page_skeleton(path: str, user_id: str | None = None) -> Markup:
    try:
        skeletons = json.loads(PAGE_SKELETON_PATH.read_text(encoding="utf-8"))
        kind = skeletons["routes"].get(_ROUTE_PARAM.sub(r"$\1", path), "page")
        if kind == "home" and not _home_focus_enabled(user_id):
            kind = "home-classic"
        if kind == "artifact":
            kind = "viewer" if get_artifact_viewer_enabled() else "detail"
        return Markup(skeletons["kinds"].get(kind) or skeletons["kinds"]["page"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return Markup("")


def _dev_server_base(dev_server: str) -> str | None:
    """The dev server's asset base, or ``None`` when the value is not a plain URL.

    The base is interpolated into a single-quoted JS string literal in the
    refresh preamble below. HTML-escaping already neutralises the characters
    that could end that literal or the ``<script>`` element, but a value that is
    not an ordinary ``http(s)`` origin is a developer typo in every case — so
    refuse it outright and let the visible notice say the dev server was ignored,
    rather than resting the whole answer on one escape() call downstream.
    """
    url = dev_server.strip().rstrip("/")
    match = _DEV_SERVER_RE.fullmatch(url)
    if match is None:
        return None
    # A bracketed host has to BE an address, not merely be spelled out of the
    # characters one is made of: ``[:::1]`` matches the character set and no
    # browser can reach it, and an accepted value makes the shell skip the
    # manifest — so a typo here would hide a perfectly good built bundle behind
    # scripts that never load.
    literal = match.group("ipv6")
    if literal is not None:
        try:
            ipaddress.IPv6Address(literal)
        except ValueError:
            return None
    return str(escape(url)) + SPA_PUBLIC_BASE


def _collect_css(manifest: Mapping[str, Any], key: str) -> list[str] | None:
    collected: list[str] = []
    seen = {key}
    # (chunk key, index of the next import to visit)
    stack: list[tuple[str, int]] = [(key, 0)]
    while stack:
        current, index = stack[-1]
        entry = manifest.get(current)
        if not isinstance(entry, dict):
            return None
        css = entry.get("css", [])
        if not isinstance(css, list) or any(type(sheet) is not str for sheet in css):
            return None
        imports = entry.get("imports", [])
        if not isinstance(imports, list) or any(type(imported) is not str for imported in imports):
            return None
        if index < len(imports):
            stack[-1] = (current, index + 1)
            imported = imports[index]
            if imported not in seen:
                seen.add(imported)
                stack.append((imported, 0))
            continue
        stack.pop()
        for sheet in css:
            if sheet not in collected:
                collected.append(sheet)
    return collected


def _entry_tags(manifest: Mapping[str, Any], key: str) -> Markup | None:
    """Tags for one manifest entry, or ``None`` when its shape is not usable.

    Valid JSON is not a valid manifest: an interrupted or hand-edited file can
    hold an entry with no ``file``, or a ``css`` that is not a list of paths —
    anywhere in the ``imports`` chain ``_collect_css`` walks, not just the
    requested entry itself. Every SPA page builds its tags from this, so a
    bad shape takes the same fail-soft path as no build at all instead of
    raising on every request.
    """
    entry = manifest.get(key)
    if not isinstance(entry, dict):
        return None
    file = entry.get("file")
    if type(file) is not str or not file:
        return None
    css = _collect_css(manifest, key)
    if css is None:
        return None
    tags = [f'<link rel="stylesheet" href="{SPA_PUBLIC_BASE}{escape(sheet)}">' for sheet in css]
    tags.append(f'<script type="module" src="{SPA_PUBLIC_BASE}{escape(file)}"></script>')
    return Markup("".join(tags))


def _preload_tags(manifest: Mapping[str, Any], chunk: str) -> Markup:
    css = _collect_css(manifest, chunk)
    entry_css = _collect_css(manifest, SPA_ENTRY) or []
    if css is None:
        return Markup("")
    files: list[str] = []
    seen = {SPA_ENTRY}
    waiting = [chunk]
    while waiting:
        current = waiting.pop()
        if current in seen:
            continue
        seen.add(current)
        file = manifest[current].get("file")
        if type(file) is not str or not file:
            return Markup("")
        files.append(file)
        waiting.extend(manifest[current].get("imports", []))
    tags = [f'<link rel="preload" as="style" href="{SPA_PUBLIC_BASE}{escape(s)}">' for s in css if s not in entry_css]
    tags += [f'<link rel="modulepreload" href="{SPA_PUBLIC_BASE}{escape(file)}">' for file in files]
    return Markup("".join(tags))


def dev_server_from_env() -> str | None:
    """The Vite dev server to load the SPA from, or ``None`` — dev mode only.

    This value decides the origin every SPA page loads its scripts from, and it
    reaches the process through the environment, which is not an admin-editable
    surface but is one an operator can be talked into setting. A deployed
    instance has no Vite server to point at, so outside ``LOCAL_DEV_MODE`` the
    value has no legitimate meaning and is not read at all — validating it there
    would still leave a pointable script origin in production.
    """
    if not is_local_dev_mode():
        return None
    return os.environ.get(DEV_SERVER_ENV) or None


def asset_tags(
    manifest: dict[str, Any] | None, dev_server: str | None = None, route_chunk: str | None = None
) -> Markup:
    """``<link>``/``<script>`` tags for the bundle — dev server, built manifest, or a visible warning."""
    if dev_server:
        base = _dev_server_base(dev_server)
        if base is None:
            log.warning("%s is not a plain http(s) URL; ignoring it: %r", DEV_SERVER_ENV, dev_server)
        else:
            # The React refresh preamble must run before @vite/client (Vite's own rule).
            return Markup(
                '<script type="module">'
                f"import RefreshRuntime from '{base}@react-refresh';"
                "RefreshRuntime.injectIntoGlobalHook(window);"
                "window.$RefreshReg$ = () => {};"
                "window.$RefreshSig$ = () => (type) => type;"
                "window.__vite_plugin_react_preamble_installed__ = true;"
                "</script>"
                f'<script type="module" src="{base}@vite/client"></script>'
                f'<script type="module" src="{base}{SPA_ENTRY}"></script>'
            )
    tags = _entry_tags(manifest or {}, SPA_ENTRY)
    if tags is None:
        log.warning("SPA bundle missing: no usable %s in %s", SPA_ENTRY, MANIFEST_PATH)
        return Markup(_MISSING_BUILD)
    return tags + _preload_tags(manifest or {}, route_chunk) if route_chunk else tags


def literal_siblings(app_routes: Iterable[Any], template: str, listed: Iterable[str] = ()) -> list[str]:
    """Literal GET paths the server answers that `template` would also match.

    The server serves them ahead of the template, so
    `/admin/data-packages/new` is the builder, never package "new". The client
    router has no view of the server's other routes, so the bootstrap carries
    this list for it to honour the same precedence on a client-side transition.
    """
    regex = compile_path(server_path(template))[0]
    served = {
        path
        for r in app_routes
        if (path := getattr(r, "path", None)) and "{" not in path and "GET" in (getattr(r, "methods", None) or ())
    }
    return sorted(path for path in served.union(listed) if regex.fullmatch(path))


def _rollout_switch(name: str) -> str | None:
    from app.switches import get_switch

    try:
        return name if get_switch(name).purpose == "rollout" else None
    except KeyError:
        return None


def switched_on(route: SpaRoute) -> bool:
    if route.switch is None:
        return False
    from app.switches import switch_value

    return bool(switch_value(route.switch))


def app_screen(route: SpaRoute) -> bool:
    return route.app_screen and (route.switch is None or switched_on(route))


def literal_siblings_map(app: Any, routes: Iterable[SpaRoute]) -> dict[str, list[str]]:
    app_routes = app.router.routes
    param_paths = tuple(r.path for r in routes if "{" in r.path)
    key = (len(app_routes), param_paths)
    cached = getattr(app.state, "spa_literal_siblings", None)
    if cached is None or cached[0] != key:
        listed = [r.path for r in routes if r.spa and "{" not in r.path and not is_splat(r.path)]
        cached = (key, {path: literal_siblings(app_routes, path, listed) for path in param_paths})
        app.state.spa_literal_siblings = cached
    return cached[1]


def branded_route_title(title: str) -> str:
    return title.replace("{{ brand }}", get_instance_brand_short())


def _route_entry(route: SpaRoute, siblings: Mapping[str, list[str]]) -> dict[str, Any]:
    entry: dict[str, Any] = {"path": route.path, "spa": route.spa or switched_on(route), "chrome": route.chrome}
    if route.title:
        entry["title"] = branded_route_title(route.title)
    if route.sheet:
        entry["sheet"] = True
    if route.full_width:
        entry["full_width"] = True
    if "{" in route.path:
        entry["literal_siblings"] = list(siblings.get(route.path, []))
    if route.section_tabs:
        # The strip `_admin_tabs.html` renders on the Jinja twin, resolved for
        # this entry's own path. Opt-in, because a page below its section's
        # lenses (a package's detail) leaves the strip out on purpose.
        entry["section_tabs"] = resolve_section_tabs(route.path)
    if route.detail_back:
        entry["detail_back"] = detail_back(route.detail_back, "/library", "Library")
    if route.spa and route.stylesheets:
        entry["stylesheets"] = [static_url(sheet) for sheet in route.stylesheets]
    if app_screen(route):
        entry["app_screen"] = True
    for key in ("guard", "access", "entity", "redirect"):
        if getattr(route, key):
            entry[key] = getattr(route, key)
    if route.admin:
        entry["requires"] = route.requires
    return entry


def _flag(name: str, check: Callable[[], bool]) -> bool:
    try:
        return bool(check())
    except Exception:
        log.exception("bootstrap flag %s failed", name)
        return False


def _passes(dependency: Callable[..., Any], user: dict[str, Any]) -> bool:
    try:
        dependency(user, None)
    except HTTPException:
        return False
    except Exception:
        log.exception("bootstrap requires check %s failed", getattr(dependency, "__name__", dependency))
        return False
    return True


def client_flags(request: Request | None, user: dict[str, Any] | None) -> dict[str, Any]:
    guards = {name: _flag(name, check) for name, check in GUARDS.items()}
    guards.update(
        {
            name: request is not None and _flag(name, lambda check=check: check(request, user))
            for name, check in REQUEST_GUARDS.items()
        }
    )
    access = {
        name: isinstance(user, dict) and _flag(name, lambda check=check: check(user)) for name, check in ACCESS.items()
    }
    requires = {name: isinstance(user, dict) and _passes(dependency, user) for name, dependency in REQUIRES.items()}
    flags: dict[str, Any] = {
        "guards": guards,
        "not_found": sorted(NOT_FOUND_GUARDS),
        "access": access,
        "requires": requires,
    }
    if look_next(request):
        flags["off"] = {
            name: off_payload(off, user) for name in FEATURES if name != "wallet" and (off := feature_off(name))
        }
        flags["off_paths"] = {prefix: {"name": name, "what": what} for prefix, (name, what) in PATH_NAMES.items()}
    if (
        isinstance(user, dict)
        and access.get("wallet") is False
        and _flag("wallet_off", lambda: feature_off("wallet") is not None)
    ):
        flags.setdefault("off", {})["wallet"] = off_payload(FEATURES["wallet"], user)
    return flags


def _safe_support_link(href: str | None) -> str | None:
    value = (href or "").strip()
    if not value or any(ch <= " " or ch == "\\" for ch in value):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme.lower() not in _SUPPORT_LINK_SCHEMES:
        return None
    if parts.scheme.lower() != "mailto" and not parts.hostname:
        return None
    return value


class _SupportParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[dict[str, str | None]] = []
        self._href: str | None = None
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skipping += 1
        elif tag == "a":
            self._href = _safe_support_link(dict(attrs).get("href"))
        elif tag in _SUPPORT_BLOCK_TAGS:
            self.handle_data(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skipping = max(0, self._skipping - 1)
        elif tag == "a":
            self._href = None
        elif tag in _SUPPORT_BLOCK_TAGS:
            self.handle_data(" ")

    def handle_data(self, data: str) -> None:
        if self._skipping:
            return
        if self.parts and self.parts[-1]["href"] == self._href:
            self.parts[-1]["text"] = f"{self.parts[-1]['text']}{data}"
        else:
            self.parts.append({"text": data, "href": self._href})


def support_parts() -> list[dict[str, str | None]]:
    parser = _SupportParser()
    parser.feed(get_instance_support() or "")
    parser.close()
    parts = [{"text": re.sub(r"\s+", " ", part["text"] or ""), "href": part["href"]} for part in parser.parts]
    if parts:
        parts[0]["text"] = (parts[0]["text"] or "").lstrip()
        parts[-1]["text"] = (parts[-1]["text"] or "").rstrip()
    return [part for part in parts if part["text"]]


def _instance_logo() -> dict[str, Any]:
    return {"has_logo": True} if get_instance_logo_svg() else {}


def _listed_without_session(route: SpaRoute, request: Request | None) -> bool:
    if route.admin:
        return False
    if route.guard in GUARDS:
        return _flag(route.guard, GUARDS[route.guard])
    if route.guard in REQUEST_GUARDS and request is not None:
        return _flag(route.guard, lambda: REQUEST_GUARDS[route.guard](request, None))
    return True


def listed_routes(
    routes: list[SpaRoute], current: SpaRoute, user: dict[str, Any] | None, request: Request | None = None
) -> list[SpaRoute]:
    if isinstance(user, dict):
        return routes
    return [r for r in routes if r.path == current.path or _listed_without_session(r, request)]


def build_bootstrap(
    user: dict | None,
    csrf_token: str,
    route: SpaRoute,
    routes: list[SpaRoute],
    siblings: Mapping[str, list[str]] | None = None,
    can_chat: bool = False,
    request: Request | None = None,
    nav: Mapping[str, Any] | None = None,
    error_page: Mapping[str, Any] | None = None,
    not_found: bool = False,
) -> dict[str, Any]:
    raw_user = user
    user = user or {}
    uid = user.get("id")
    bootstrap: dict[str, Any] = {
        "user": {
            "id": str(uid) if uid is not None else None,
            "email": user.get("email"),
            "name": user.get("name") or user.get("email"),
            "is_admin": bool(user.get("is_admin", False)),
            "can_chat": can_chat,
            "can_read_transcripts": bool(user.get("is_admin")) and _reads_transcripts_as_admin(user),
        },
        "csrf_token": csrf_token,
        "instance": {
            "name": get_instance_name(),
            "brand": get_instance_brand(),
            "brand_short": get_instance_brand_short(),
            "support": support_parts(),
            **_instance_logo(),
        },
        "route": route.path,
        "routes": [_route_entry(r, siblings or {}) for r in listed_routes(routes, route, raw_user, request)],
        "flags": client_flags(request, raw_user),
        "version": APP_VERSION,
    }
    from app.chat.copilot_background_runs import enabled as background_runs_enabled
    from app.chat.copilot_policy import copilot_enabled
    from app.chat.early_admission import enabled as early_admission_enabled
    from app.switches import switch_value
    from src.agent_chat_setup.switch import available as agent_chat_setup_available
    from src.artifacts.spaces import reader_enabled
    from src.repositories import use_pg

    chat_config = getattr(request.app.state, "chat_config", None) if request is not None else None
    copilot = copilot_enabled(chat_config)
    switches = {
        "plugins_destination": get_plugins_destination_enabled(),
        "knowledge": get_knowledge_enabled(),
        "metric_governance": get_metric_governance_enabled(),
        "company_decisions": company_decisions_available(),
        "agent_data_app_access": get_agent_data_app_access_enabled(),
        "data_app_viewer": get_agent_data_app_access_enabled(),
        "semantic_ossie_0_3": _ossie_0_3_available(),
        "data_app_trash": use_pg(),
        "named_browse_destinations": get_named_browse_destinations_enabled(),
        "unsaved_changes_guard": get_unsaved_changes_guard_enabled(),
        "copilot_conversation_prewarm": copilot and early_admission_enabled(chat_config),
        "copilot_conversation_background_runs": copilot and background_runs_enabled(chat_config),
        "admin_apps_status_marks": get_admin_apps_status_marks_enabled(),
        "watch_channel_edit": get_watch_channel_edit_enabled(),
        "simple_agents_list": get_simple_agents_list_enabled(),
        "agent_topics": agent_topics_nav_enabled(raw_user),
        "agent_chat_setup": agent_chat_setup_available(),
        "mcp_display_names": bool(switch_value("mcp_display_names")),
        "sharepoint_parent_scope_proposal": bool(switch_value("sharepoint_parent_scope_proposal")),
        "quick_search": bool(switch_value("quick_search")),
        "person_initials_avatars": bool(switch_value("person_initials_avatars")),
        "artifact_embeds": bool(switch_value("artifact_embeds")),
        "artifact_viewer": bool(switch_value("artifact_viewer")),
        "artifact_recently_opened": bool(switch_value("artifact_recently_opened")),
        "artifact_prepared_numbers": bool(switch_value("artifact_prepared_numbers")),
        "artifact_agnes_panel": bool(switch_value("artifact_agnes_panel")),
        "artifact_space_reader": uid is not None and reader_enabled(),
        "data_app_service_identity": bool(switch_value("data_app_service_identity")),
        "owned_groups": bool(switch_value("owned_groups")),
        "unit_groups": bool(switch_value("unit_groups")),
        "synced_row_rules": bool(switch_value("synced_row_rules")),
        "sharepoint_site_registration": bool(switch_value("sharepoint_site_registration")),
        "connect_page": bool(switch_value("connect_page")),
        "diagram_full_screen": bool(switch_value("diagram_full_screen")),
        "better_search": bool(switch_value("better_search")),
        "brain_score": bool(switch_value("brain_score")),
        "brain_home": bool(switch_value("brain_home")),
        "wallet": bool(switch_value("wallet")),
    }
    if any(switches.values()) or (uid is not None and route.path == "/dashboard"):
        bootstrap["switches"] = switches
    if nav is not None:
        bootstrap["nav"] = dict(nav)
    if error_page:
        bootstrap["error"] = dict(error_page)
    if not_found:
        bootstrap["not_found"] = True
    if get_news_enabled():
        bootstrap["news"] = True
    if graph_enabled():
        bootstrap["graph"] = True
    if _quiet_telemetry_enabled():
        bootstrap["quiet_telemetry"] = True
    if _telemetry_health_enabled():
        bootstrap["telemetry_health"] = True
    if _issue_triage_enabled():
        bootstrap["issue_triage"] = True
    if request is not None and _framed(request):
        bootstrap["framed"] = True
    return bootstrap


def _framed(request: Request) -> bool:
    from app.middleware.frame_embedding import embedded_page

    return embedded_page(request.scope) is not None


def _home_features(user_id: str | None = None) -> dict[str, bool]:
    def safe(check: Callable[[], bool]) -> bool:
        try:
            return bool(check())
        except Exception:
            return False

    return {
        "artifacts": safe(_artifacts_available),
        "agents": safe(get_agent_profiles_enabled),
        "monitored_indicators": safe(_home_monitoring_enabled),
        "focus": safe(lambda: _home_focus_enabled(user_id)),
    }


def _home_focus_enabled(user_id: str | None = None) -> bool:
    from app.instance_config import get_value
    from app.switches import switch_value

    if not switch_value("home_focus_layout"):
        return False
    raw = get_value("features", "home_focus_layout_groups", default=None)
    items = [raw] if isinstance(raw, str) else raw if isinstance(raw, list | tuple) else []
    include = {item.strip().lower() for item in items if isinstance(item, str) and item.strip()}
    if not include:
        return True
    if not user_id:
        return False
    from src.repositories import user_group_members_repo

    groups = {str(name).lower() for name in user_group_members_repo().list_group_names_for_user(str(user_id))}
    return bool(include & groups)


def _home_monitoring_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("monitored_indicators"))


def _memory_review_roles(user: dict[str, Any]) -> dict[str, Any]:
    from app.switches import switch_value
    from src.corporate_memory.curation import (
        curated_domain_ids,
        memory_reviewer_visible,
        metric_owner_scope,
    )

    roles: dict[str, Any] = {
        "curator": memory_reviewer_visible(user),
        "metric_owner": bool(metric_owner_scope(user)),
        "questions": _memory_question_reader_visible(user),
        "curated_domain_ids": sorted(curated_domain_ids(user) or []),
    }
    if _cant_answer_reports_available():
        roles["data_requests"] = True
    if _corporate_memory_available():
        from src.semantic.effective import annotations_enabled

        roles["curator_routing"] = True
        roles["business_owner_routing"] = True
        if _decision_owner_reads_questions(user):
            roles["decision_owner"] = True
        roles["question_decide"] = True
        roles["metric_notes"] = bool(annotations_enabled())
    if not _topic_findings_available():
        return roles
    roles["topic_findings"] = True
    if switch_value("session_analysis_skill_proposals"):
        roles["skill_proposals"] = True
        if switch_value("session_analysis_skill_apply"):
            roles["skill_apply"] = True
    return roles


def _quiet_telemetry_enabled() -> bool:
    from src.session_telemetry.quiet import enabled

    return enabled()


def _chat_user_memory(user: dict) -> dict[str, Any]:
    from app.chat.user_memory import composer_state
    from src.source_access.principal import is_view_as

    return composer_state(str(user["id"]), user.get("email"), viewing_as=is_view_as(user))


def _is_view_as(user: dict) -> bool:
    from src.source_access.principal import is_view_as

    return is_view_as(user)


def _chat_media_upload() -> dict[str, str]:
    from src.chat_upload_types import picker_accept, picker_hint

    return {"accept": picker_accept("image", "document"), "hint": picker_hint("image", "document")}


def _standing_instructions_enabled() -> bool:
    from src.standing_instructions import settings

    return settings.enabled()


def _settings_flags(request: Request | None, user: dict[str, Any]) -> dict[str, Any]:
    def safe(check: Callable[[], bool]) -> bool:
        try:
            return bool(check())
        except Exception:
            return False

    return {
        "memory": safe(lambda: _chat_user_memory_available() and _user_memory_page_visible(user)),
        "watches": safe(artifacts_nav_enabled),
        "personal_agent": safe(lambda: request is not None and _personal_agent_available(request, user)),
        "personal_agent_href": _personal_agent_href(user),
        "inbox": safe(lambda: notifications_nav_enabled(user)),
    }


def _personal_agent_href(user: dict[str, Any]) -> str:
    try:
        agent_id = personal_agent_conversation_agent_id(user)
    except Exception:
        agent_id = None
    return f"/chat?agent={quote(agent_id)}" if agent_id else "/me/artifact-updates"


def _editor_assistant_settings() -> dict[str, bool]:
    from app.switches import switch_value

    if not bool(switch_value("artifact_web_editor")):
        return {"enabled": False, "configured": False}
    from connectors.llm.factory import llm_configured
    from src.artifacts.editor_assistant_summary import MAX_DOCUMENT_CHARS

    return {"enabled": True, "configured": llm_configured(), "max_document_chars": MAX_DOCUMENT_CHARS}


def _sheet_engine_version() -> str:
    from app.switches import switch_value

    if not bool(switch_value("artifact_sheets")):
        return ""
    from src.artifacts.sheets.engine import ENGINE_VERSION

    return ENGINE_VERSION


def _artifact_settings() -> dict[str, Any]:
    from app.instance_config import artifacts_config, artifacts_origin, get_artifact_viewer_enabled
    from app.switches import switch_value
    from src.artifacts.brain import available as brain_available
    from src.artifacts.lifecycle import status_enabled
    from src.artifacts.spaces import reader_enabled

    cfg = artifacts_config() or {}
    return {
        "space_reader_enabled": reader_enabled(),
        "confluence_import_enabled": bool(switch_value("confluence_import")),
        "web_editor": bool(switch_value("artifact_web_editor")),
        "editor_assistant": _editor_assistant_settings(),
        "sheets": bool(switch_value("artifact_sheets")),
        "sheet_engine_version": _sheet_engine_version(),
        "edit_prompt": EDIT_PROMPT_TEMPLATE,
        "static_previews": bool(switch_value("artifact_static_previews")),
        "public_links": cfg.get("external_access") != "deny",
        "default_visibility": "public" if cfg.get("default_visibility") == "public" else "instance",
        "host": cfg.get("host") or None,
        "origin": artifacts_origin(str(cfg.get("host") or "")) or None,
        "apps": get_artifacts_apps_merged_enabled() and data_apps_nav_enabled(),
        "viewer": get_artifact_viewer_enabled(),
        "metric_governance": get_metric_governance_enabled(),
        "status_enabled": status_enabled(),
        "brain_available": brain_available(),
    }


def bootstrap_json(data: dict[str, Any]) -> Markup:
    """JSON safe to inline in a ``<script type="application/json">`` element."""
    return Markup(json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"))


def brand_tokens_css() -> str:
    """The effective brand's whole SPA theme — colours, dark-mode colours,
    typography, radii and shadows — as scoped CSS custom properties.

    Always on, bundled default included: unlike the Jinja chrome's `--ds-*`
    overrides (`app/branding.py::brand_css_overrides`, which stay a no-op
    without an operator brand because `_theme.html`'s selector matches every
    `data-theme` value), the SPA has no palette of its own to protect — its
    only source of colour is whatever @keboola/design ships, and that default
    is the wrong one for Agnes. So the bundled default brand (paper) drives
    the SPA exactly as an operator's would, landing on `#agnes-spa`, the
    portals and every design-system component root under them
    (`branding.SPA_TOKEN_SELECTOR`), at a specificity that outranks the design
    system's own scoped `:root` / `[data-theme=dark]` palette. `paper` is
    also the default Jinja `instance.theme` (Wave 0), so the un-configured
    instance's SPA now matches its own Jinja chrome instead of the design
    system's stock Keboola-blue look.

    Without an operator brand the bundled brand follows `instance.theme`:
    `blue` and `navy` each have their own file, generated from the same
    stylesheet blocks that paint that theme's Jinja chrome
    (`scripts/brand_from_tokens.py`), so an instance on a legacy theme gets an
    SPA in that theme too (`branding.bundled_spa_theme`). An operator brand
    wins over the theme, as it does on the chrome.
    """
    brand = get_brand()
    if is_operator_brand(brand):
        return brand_spa_tokens_css(brand)
    return spa_theme_tokens_css(bundled_spa_theme(get_instance_theme()))


def _url_carries_link_token(request: Request, route: SpaRoute) -> bool:
    return route.private and bool(request.query_params.get("token"))


def _artifacts_first_page(request: Request, user: dict | None, route: SpaRoute) -> dict[str, str] | None:
    if (
        not user
        or route.path != "/artifacts"
        or request.url.path != route.path
        or request.url.query
        or request.headers.get("authorization")
        or _framed(request)
        or _is_view_as(user)
    ):
        return None

    from app.auth.identity_fingerprint import fingerprint
    from src.artifacts.spaces import reader_enabled

    identity = fingerprint(user)
    if identity is None:
        return None
    query = urlencode(
        {
            "view": "all",
            "include_trashed": "false",
            "limit": 50,
            "offset": 0,
            "sort": "spaces_first" if reader_enabled() else "updated",
        }
    )
    return {"path": f"/api/artifacts?{query}", "identity": identity}


def _artifact_open(request: Request, user: dict | None, route: SpaRoute) -> dict[str, Any] | None:
    from app.web import artifact_open

    if not user or route.path != artifact_open.ROUTE:
        return None
    return artifact_open.prepare_artifact_open(request, user, _framed(request))


def _show_admin_rail_attention(request: Request, ctx: Mapping[str, Any]) -> bool:
    if ctx.get("nav_style") == "topbar":
        return False
    path = request.url.path
    from_admin = next(iter(request.query_params.getlist("from")), None) == "admin"
    if path == "/inbox":
        return from_admin
    if path != "/admin" and not path.startswith("/admin/"):
        return False
    builder = (
        path.endswith("/new") and path.startswith(("/admin/mcp-sources", "/admin/data-packages"))
    ) or path.startswith("/admin/linked-apps")
    return from_admin or not builder


def render_shell(
    request: Request,
    user: dict | None,
    route: SpaRoute,
    routes: list[SpaRoute],
    error_page: Mapping[str, Any] | None = None,
    not_found: bool = False,
) -> Response:
    started = perf_counter()
    cpu_started = thread_time()
    pre_shell = auto_duration_ms()
    with ensure_request_memo():
        token = get_or_mint_web_csrf(request)
        ctx = _build_context(request, user=user)
        context_at = perf_counter()
        dev_server = dev_server_from_env()
        siblings = literal_siblings_map(request.app, routes)
        serving_from_dev = dev_server is not None and _dev_server_base(dev_server) is not None
        react_chrome = user is not None and route.chrome != "bare"
        chrome = "app" if react_chrome and route.chrome == "admin" else route.chrome
        nav = rail_model(ctx, admin_attention=_show_admin_rail_attention(request, ctx)) if react_chrome else None
        nav_at = perf_counter()
        renders_page = not not_found and not error_page
        first_page = _artifacts_first_page(request, user, route) if renders_page else None
        artifact_open = _artifact_open(request, user, route) if renders_page else None
        data_at = perf_counter()
        ctx.update(
            spa_react_chrome=react_chrome,
            spa_admin_styles=react_chrome,
            spa_title=branded_route_title(route.title) if route.title else route.path,
            spa_stylesheets=list(route.stylesheets),
            spa_sheet=route.sheet,
            spa_full_width=route.full_width or chrome != route.chrome or full_width_under_knowledge(route.path),
            spa_app_screen=app_screen(route),
            spa_bootstrap_json=bootstrap_json(
                build_bootstrap(
                    user,
                    token,
                    route,
                    routes,
                    siblings,
                    can_chat=bool(ctx.get("can_chat")),
                    request=request,
                    error_page=error_page,
                    nav=nav,
                    not_found=not_found,
                )
            ),
            spa_artifacts_first_page=bootstrap_json({**first_page, "csrf_token": token}) if first_page else None,
            spa_artifact_open=bootstrap_json({**artifact_open, "csrf_token": token}) if artifact_open else None,
            spa_artifact_frame=artifact_open["frame"] if artifact_open else None,
            spa_asset_tags=asset_tags(
                None if serving_from_dev else read_manifest(), dev_server, ROUTE_CHUNKS.get(route.path)
            ),
            spa_skeleton=Markup("")
            if serving_from_dev or not_found or error_page
            else page_skeleton(route.path, (user or {}).get("id")),
            spa_tokens_css=Markup(brand_tokens_css()),
            spa_page_error=error_page["code"] if error_page else None,
        )
        if _url_carries_link_token(request, route):
            ctx["custom_scripts"] = []
        status_code = error_page["code"] if error_page else 404 if not_found else 200
        bootstrap_at = perf_counter()
        response = templates.TemplateResponse(
            request,
            _DOCUMENT_TEMPLATES[chrome],
            ctx,
            status_code=status_code,
        )
        if nav and nav["user"]["admin"]:
            timings = [
                ("document_context", (context_at - started) * 1000),
                ("document_nav", (nav_at - context_at) * 1000),
                ("document_page_data", (data_at - nav_at) * 1000),
                ("document_bootstrap", (bootstrap_at - data_at) * 1000),
                ("document_template", (perf_counter() - bootstrap_at) * 1000),
                ("document_shell_cpu", (thread_time() - cpu_started) * 1000),
            ]
            if pre_shell is not None:
                timings.insert(0, ("document_before_shell", pre_shell))
            response.headers["Server-Timing"] = ", ".join(f"{name};dur={duration:.1f}" for name, duration in timings)
        set_web_csrf_cookie(response, request, token)
        if route.private:
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = "no-store"
        if artifact_open and artifact_open["frame"]:
            response.headers["Cache-Control"] = "no-store"
        return response


def render_state_shell(
    request: Request,
    user: dict | None,
    title: str,
    chrome: str = "app",
    error_page: Mapping[str, Any] | None = None,
) -> Response:
    route = SpaRoute(
        path=request.url.path,
        spa=True,
        title=title,
        chrome="bare" if user is None else chrome,
        admin=False,
        private=True,
    )
    return render_shell(request, user, route, SPA_ROUTES, error_page=error_page)


def entity_refusal(
    route: SpaRoute, path_params: Mapping[str, str], query: Mapping[str, str], user: dict[str, Any]
) -> HTTPException | None:
    params = _PARAM_RE.findall(route.path)
    param = params[0] if params else None
    splat = is_splat(route.path)
    if route.entity is None or (param is None and not splat):
        return None
    value = path_params[param] if param is not None else ""
    lookup = ENTITIES[route.entity]
    if len(params) > 1 and lookup.exists_params is not None:
        found = lookup.exists_params(path_params, user)
    elif splat and lookup.splat_exists is not None:
        found = lookup.splat_exists(value, path_params[_SPLAT_PARAM], user, query)
    elif lookup.exists_for_query is not None:
        found = lookup.exists_for_query(value, user, query)
    else:
        found = lookup.exists(value, user)
    if not found:
        return HTTPException(status_code=404, detail=lookup.not_found)
    denied = lookup.denied(value, user) if lookup.denied is not None else None
    return HTTPException(status_code=403, detail=denied) if denied is not None else None


def _requires_refusal(route: SpaRoute, user: dict[str, Any]) -> HTTPException | None:
    from contextlib import contextmanager

    from app.auth.dependencies import _get_db

    if not route.admin:
        return None
    try:
        with contextmanager(_get_db)() as conn:
            REQUIRES[route.requires](user, conn)
    except HTTPException as exc:
        return exc
    return None


@cache
def _compiled_path(path: str) -> tuple[re.Pattern[str], dict[str, Any]]:
    regex, _, convertors = compile_path(server_path(path))
    return regex, convertors


def match_spa_route(path: str) -> tuple[SpaRoute, dict[str, str]] | None:
    candidates = sorted((r for r in SPA_ROUTES if r.spa), key=lambda r: "{" in r.path or is_splat(r.path))
    for route in candidates:
        regex, convertors = _compiled_path(route.path)
        match = regex.match(path)
        if match:
            params = {k: convertors[k].convert(v) for k, v in match.groupdict().items()}
            if is_splat(route.path) and not params[_SPLAT_PARAM]:
                parent = route.path[: -len(_SPLAT)]
                index = next((r for r in candidates if r.path == parent), None)
                if index is None:
                    continue
                return index, {k: v for k, v in params.items() if k != _SPLAT_PARAM}
            return route, params
    return None


def _answered_before_refusal(route: SpaRoute, request: Request, user: dict[str, Any]) -> bool:
    if route.session_only:
        return True
    if route.redirect is not None and REDIRECTS[route.redirect](request, user):
        return True
    if route.guard in REQUEST_GUARDS:
        return not REQUEST_GUARDS[route.guard](request, user)
    return route.guard is not None and not GUARDS[route.guard]()


def path_refusal(request: Request, user: dict[str, Any]) -> HTTPException | None:
    matched = match_spa_route(request.url.path)
    if matched is None:
        return None
    route, path_params = matched
    refusal = _requires_refusal(route, user)
    if refusal is not None:
        return refusal
    if _answered_before_refusal(route, request, user):
        return None
    if route.access and not ACCESS[route.access](user):
        return HTTPException(status_code=403, detail="Access denied")
    try:
        return entity_refusal(route, path_params, request.query_params, user)
    except HTTPException as exc:
        return exc


def _login_redirect(request: Request) -> RedirectResponse:
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/login?next={quote(target, safe='')}", status_code=302)


async def serve_page(
    request: Request,
    user: dict[str, Any] | None,
    route: SpaRoute,
    routes: list[SpaRoute],
) -> Response:
    if route.session_only:
        if user is None:
            if bearer_token(request.headers.get("authorization", "")):
                raise HTTPException(status_code=401, detail="Not authenticated")
            return _login_redirect(request)
        await run_in_threadpool(require_session_token, request, user)
    if route.redirect is not None:
        target = await run_in_threadpool(REDIRECTS[route.redirect], request, user)
        if target:
            status = 308 if route.redirect in PERMANENT_REDIRECTS else 302
            return RedirectResponse(target, status_code=status)
    return await run_in_threadpool(lambda: render_shell(request, user, route, routes))


async def spa_catch_all(
    request: Request,
    user: dict | None = Depends(get_optional_user),
) -> Response:
    path = request.url.path
    if request.scope.get("agnes_artifacts_host"):
        raise HTTPException(status_code=404, detail="Page not found")
    matched = match_spa_route(path)
    if matched is not None:
        route, path_params = matched
        if path != "/" and path.endswith("/") and not is_splat(route.path):
            query = request.url.query
            return RedirectResponse(path.rstrip("/") + (f"?{query}" if query else ""), status_code=308)
        request.scope[PAGE_TEMPLATE_SCOPE_KEY] = route.path
        request.scope["path_params"] = path_params
        if user is None and not (route.public or route.session_only):
            return _login_redirect(request)
        if route.admin:
            refusal = await run_in_threadpool(_requires_refusal, route, user)
            if refusal is not None:
                raise refusal
        return await serve_page(request, user, route, SPA_ROUTES)
    if path.startswith(_SHELL_EXCLUDED_PREFIXES) or "text/html" not in request.headers.get("accept", ""):
        raise HTTPException(status_code=404, detail="Page not found")
    if user is None:
        return _login_redirect(request)
    route = SpaRoute(path=path, spa=False, title="Error 404", chrome="app", sheet=True)
    return await run_in_threadpool(lambda: render_shell(request, user, route, SPA_ROUTES, not_found=True))


def _add_shell_route(app: FastAPI, path: str) -> BaseRoute:
    app.add_api_route(
        path,
        spa_catch_all,
        methods=["GET"],
        response_class=HTMLResponse,
        include_in_schema=False,
        name="spa:*",
    )
    return app.router.routes.pop()


def _serves_its_own_shell(route: Any) -> bool:
    responses = getattr(route, "responses", None) or {}
    ok = responses.get(200) or responses.get("200") or {}
    return "text/html" in (ok.get("content") or {})


def _claimed_by(routes: list[Any], path: str) -> Any | None:
    scope = {"type": "http", "method": "GET", "path": re.sub(r"\{[^}]+\}", "x", path)}
    first = next((r for r in routes if hasattr(r, "matches") and r.matches(scope)[0] == Match.FULL), None)
    if first is None or getattr(first, "endpoint", None) is spa_catch_all or _serves_its_own_shell(first):
        return None
    return first


def install_shell_catch_all(app: FastAPI) -> None:
    routes = app.router.routes
    catch_all = _add_shell_route(app, "/{full_path:path}")
    at = next((i for i, r in enumerate(routes) if getattr(r, "name", None) == "_catch_all_404"), len(routes))
    routes.insert(at, catch_all)
    for spa_route in SPA_ROUTES:
        path = server_path(spa_route.path)
        claimed = _claimed_by(routes, path) if spa_route.spa else None
        if claimed is not None:
            routes.insert(routes.index(claimed), _add_shell_route(app, path))


SPA_ROUTES: Final = load_spa_routes()
