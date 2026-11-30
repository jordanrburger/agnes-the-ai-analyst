from __future__ import annotations

import ast
import inspect
import json
import types
from pathlib import Path
from unittest.mock import patch

import pytest

from app.auth.admin_routes import route_depends_on as _route_depends_on
from app.auth.access import require_admin
from app.auth.super_admin import (
    INTERNAL_DATA_RIGHTS,
    require_audit_log_access,
    require_super_admin,
    require_transcript_access,
)
from cli.main import app as cli_app
from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_SUPER_ADMIN_GROUP
from tests._cli import CliRunner
from tests.test_super_admin_accounts import ACCOUNT_ROUTES, SUPER_ADMIN_ACCOUNT_ROUTES
from tests.test_super_admin_audit_gates import AUDIT_ROUTES
from tests.test_super_admin_code_paths import CODE_PATH_ROUTES
from tests.test_super_admin_config_and_secrets import (
    SUPER_ADMIN_CONFIG_ROUTES,
    SUPER_ADMIN_SECRET_ROUTES,
    SUPER_ADMIN_TOKEN_FIELD_ROUTES,
)
from tests.test_super_admin_membership import MEMBERSHIP_ROUTES, SUPER_ADMIN_MEMBERSHIP_ROUTES
from tests.test_super_admin_private_content import PRIVATE_CONTENT_SUPER_ADMIN_ROUTES, PRIVATE_CONTENT_TRANSCRIPT_ROUTES
from tests.test_super_admin_transcript_gates import TRANSCRIPT_ROUTES

GATED_ROUTES = [
    *((route, require_transcript_access) for route in (*TRANSCRIPT_ROUTES, *PRIVATE_CONTENT_TRANSCRIPT_ROUTES)),
    *((route, require_audit_log_access) for route in AUDIT_ROUTES),
    *(
        (route, require_super_admin)
        for route in (
            *SUPER_ADMIN_MEMBERSHIP_ROUTES,
            *SUPER_ADMIN_CONFIG_ROUTES,
            *SUPER_ADMIN_SECRET_ROUTES,
            *SUPER_ADMIN_ACCOUNT_ROUTES,
            *CODE_PATH_ROUTES,
            *PRIVATE_CONTENT_SUPER_ADMIN_ROUTES,
        )
    ),
    *((route, require_admin) for route in (*MEMBERSHIP_ROUTES, *ACCOUNT_ROUTES, *SUPER_ADMIN_TOKEN_FIELD_ROUTES)),
]

RIGHT_TYPES = {right.value for right in INTERNAL_DATA_RIGHTS}

TRANSCRIPT_READERS = frozenset(
    {
        "app.chat.session_export",
        "ConversationExportRepoBundle",
        "ensure_chat_transcript_current",
        "list_messages",
        "list_messages_for_turn",
        "list_messages_window",
        "list_turns",
        "_render_transcript",
        "scan_transcripts",
        "_stored_session_turns",
        "transcript_for_extraction",
        "_user_session_dirs",
    }
)

ADMIN_ROUTES_ALLOWED_TO_READ_TRANSCRIPTS: frozenset[tuple[str, str]] = frozenset()


@pytest.mark.parametrize(("route", "gate"), GATED_ROUTES, ids=[f"{m} {p} {g.__name__}" for (m, p), g in GATED_ROUTES])
def test_every_listed_route_keeps_its_gate(seeded_app, route, gate):
    from app.main import app

    method, path = route
    assert _route_depends_on(app, method, path, gate), f"{method} {path} lost {gate.__name__}"


def _referenced_names(code: types.CodeType) -> set[str]:
    names = set(code.co_names)
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            names |= _referenced_names(const)
    return names


def _routes_reading_transcripts(app) -> dict[tuple[str, str], list[str]]:
    from fastapi.routing import APIRoute

    found = {}
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        readers = TRANSCRIPT_READERS & _referenced_names(inspect.unwrap(route.endpoint).__code__)
        for method in route.methods or ():
            if readers:
                found[(method, route.path)] = sorted(readers)
    return found


def test_no_new_admin_route_reads_transcript_tables(seeded_app):
    from app.main import app

    readers = _routes_reading_transcripts(app)
    assert ("GET", "/api/admin/sessions/{username}/{session_file}/transcript") in readers, (
        "the transcript route no longer references any name in TRANSCRIPT_READERS; update the list so this guard "
        "still sees the helpers that read conversations"
    )
    ungated = {
        f"{method} {path} reads {', '.join(names)}"
        for (method, path), names in readers.items()
        if (method, path) not in ADMIN_ROUTES_ALLOWED_TO_READ_TRANSCRIPTS
        and _route_depends_on(app, method, path, require_admin)
        and not _route_depends_on(app, method, path, require_transcript_access)
        and not _route_depends_on(app, method, path, require_super_admin)
    }
    assert not ungated, "admin routes that read conversations without require_transcript_access: " + "; ".join(
        sorted(ungated)
    )


ROOT_DIR = Path(__file__).resolve().parents[1]

OWNER_SCOPED_MODULES = (
    "app/api/agent_*.py",
    "app/api/agents_*.py",
    "app/api/artifact*.py",
    "app/api/chat*.py",
    "app/api/collections.py",
    "app/api/data_apps*.py",
    "app/api/jobs.py",
    "app/api/memory_open_questions.py",
    "app/api/sharing.py",
    "app/api/store.py",
    "app/artifacts/*.py",
    "app/auth/data_app_viewer.py",
    "app/chat/*.py",
)

ADMIN_PREDICATES = frozenset(
    {"is_user_admin", "_is_admin", "is_admin_session", "is_unrestricted_admin", "caller_admin", "admin_reach"}
)

PRIVATE_REACH_HELPERS = frozenset(
    {
        "admin_reaches_item",
        "admin_reaches_data_app",
        "admin_reaches_private_content",
        "admin_reads_entity",
        "admin_sees_every_artifact",
        "_admin_shares_for_others",
        "caller_reaches",
        "is_super_admin",
        "reads_transcript_derived",
        "user_reaches_private_content",
    }
)

ADMIN_CHECKS_WITHOUT_PRIVATE_CONTENT: dict[str, str] = {
    "app/api/agent_builder_page.py:_page_context": "viewer flag on the caller's own builder page",
    "app/api/agent_runtime.py:require_agent_usage_principal": "loads the agent for usage totals; the run transcript "
    "behind it is gated by Transcript access",
    "app/api/agent_runtime.py:get_agent_usage": "per-caller token counts, Agnes usage that content admins keep",
    "app/api/agent_runtime.py:list_agent_runs": "the admin flag only decides whether a cancel button shows",
    "app/api/agent_runtime.py:get_agent_run": "the admin flag only decides whether a cancel button shows",
    "app/api/agent_settings_changes.py:change_agent_settings": "the admin flag only widens where the caller may place the agent in the org structure",
    "app/api/agent_settings_changes.py:confirm_settings_change": "the admin flag only widens where the caller may place their own agent in the org structure",
    "app/api/agent_settings_changes.py:undo_settings_change": "the admin flag only widens where the caller may place their own agent in the org structure",
    "app/api/agent_settings_changes.py:undo_settings_change_in_chat": "the admin flag only widens where the owner may place their agent in the org structure",
    "app/api/agent_settings_fields.py:_artifact_plan": "goes through effective_level, which applies the reach rule",
    "app/api/agent_settings_fields.py:_share_targets": "group names the agent's owner may share into",
    "app/api/agent_templates.py:list_agent_templates": "whether the caller's own share needs approval",
    "app/api/agent_templates.py:_data_matches": "whether the caller reaches a suggested data package",
    "app/api/agents_admin.py:_instructions_artifact": "goes through effective_level, which applies the reach rule",
    "app/api/agents_admin.py:_validated_place_values": "the admin flag only widens where the caller may place an agent in the org structure",
    "app/api/agents_admin.py:_refuse_beyond_creator": "write gate on the caller's own agent, no content returned",
    "app/api/agents_admin.py:_agent_picker_rows": "manage flag on system agents",
    "app/api/agents_admin.py:agents_index": "phase timing for admins",
    "app/api/agents_admin.py:save_agent_as_template": "share targets for the caller's own template",
    "app/api/agents_admin.py:duplicate_agent": "keeps attachments after _load_agent applied the reach rule",
    "app/api/agents_admin.py:set_agent_scope": "owner-only write",
    "app/api/agents_admin.py:caller_admin": "the cached flag; disclosure uses caller_reaches",
    "app/api/artifact_watches.py:list_watches": "watch rows of an artifact the read gate admitted, no content returned",
    "app/api/artifacts.py:rerun_code_review": "re-runs a review on an artifact the caller manages",
    "app/api/artifacts.py:_viewer_context": "the caller's admin flag for the viewer's menu on an artifact the read "
    "gate admitted; it grants nothing and every admin action re-checks on the server",
    "app/api/artifacts_admin.py:transfer_ownership": "re-check under the lock; guard_ownership_transfer limits a "
    "content admin to a deactivated owner's artifacts",
    "app/api/artifacts_admin.py:precheck": "the same re-check under the lock, moved into the shared transfer helper",
    "app/api/artifacts_handover.py:_transfer_one": "moves through guard_ownership_transfer and returns an outcome, an error and warning codes, never a title; titles come from the read-aware title view",
    "app/api/artifacts_handover.py:precheck": "the same re-check under the lock for each artifact of a bulk reassign",
    "app/api/data_apps.py:_require_owner_or_admin": "delete, no content returned",
    "app/api/data_apps.py:_require_admin_for_size": "runtime size of the caller's app",
    "app/api/data_apps.py:_require_admin_for_sleep_setting": "idle timeout and sleep mode of an app the caller already edits, no content returned",
    "app/api/data_apps.py:_collaborator_subject": "data identity of an app the caller already edits",
    "app/api/data_apps.py:list_data_apps": "rows are filtered by can_view_data_app",
    "app/api/data_apps.py:opens_in_admin": "only says whether an app the caller may open has its page under Admin; "
    "grants nothing and returns no content",
    "app/api/data_apps.py:create_data_app": "quota for the caller's own app",
    "app/api/data_apps.py:_refuse_taken_slug": "answers only that a slug is taken, no content returned",
    "app/api/data_apps.py:_trash_visible_to": "decides who sees a trashed app's row; admin_reach is the elevation-aware check",
    "app/api/data_apps.py:restore_data_app": "owner or admin write, no content returned",
    "app/api/data_apps_identity.py:plan_identity_change": "only an admin binds an app the caller already edits to a service account; no content returned",
    "app/api/data_apps_notifications.py:_sender": "an admin sends or closes a notification of an app; it only writes to the owner's Inbox and returns no content",
    "app/api/data_apps_tables.py:delete_data_app_table": "purge of an orphaned table, no content returned",
    "app/api/data_apps_tables.py:_packages_visible_to": "package names in an error",
    "app/artifacts/access.py:admin_level_narrowed": "only picks the wording of a refusal, grants nothing",
    "app/artifacts/page_context.py:page_context": "page flags on an artifact the read gate admitted",
    "app/artifacts/page_context.py:_data_panel": "page flags on an artifact the read gate admitted",
    "app/artifacts/watch_delivery.py:_subscriber_level": "goes through effective_level, which applies the reach rule",
    "app/chat/approval_actions.py:_group_target": "labels for the caller's own approval card",
    "app/chat/approval_actions.py:_user_label": "labels for the caller's own approval card",
    "app/chat/workspace_prompt.py:resolve_prompt_user": "the caller's own workspace prompt",
    "app/chat/workflow_designer.py:_session_owner": "only sets the designer session owner's admin flag; "
    "require_designer_access reads the workflow through effective_level, which applies the reach rule",
    "app/api/sharing.py:list_share_targets": "group names the caller may share into",
    "app/api/sharing.py:_refuse_if_trashed_data_app": "refuses a share change on a trashed app, no content returned",
    "app/api/sharing.py:_locked_groups": "group names on an item _require_owned admitted",
    "app/api/sharing.py:put_share_state": "share targets after _require_owned applied the reach rule",
    "app/api/sharing.py:_guard_service_app_share": "only refuses a non-admin who adds a group to a Service app "
    "_require_owned already admitted; returns no content",
    "app/api/store.py:list_owners": "admin_listing_scope applies the reach rule",
    "app/api/store.py:list_entities": "store_audience leaves out private items",
    "app/api/store.py:entity_detail_payload": "after _enforce_visibility applied the reach rule",
    "app/api/store.py:update_entity_from_markdown": "write, no content returned",
    "app/api/store.py:update_content_system": "write, no content returned",
    "app/api/store.py:create_entity": "the caller's own entity",
    "app/api/store.py:_share_template_by_access": "share targets for the caller's own entity",
    "app/api/store.py:_update_entity_locked": "write, no content returned",
    "app/api/store.py:_restore_version_locked": "write, no content returned",
    "app/api/store.py:request_entity_verification": "write, no content returned",
    "app/api/store.py:_delete_entity_locked": "delete, no content returned",
}


def _admin_checks_without_private_reach() -> set[str]:
    found = set()
    for pattern in OWNER_SCOPED_MODULES:
        for path in sorted(ROOT_DIR.glob(pattern)):
            relative = path.relative_to(ROOT_DIR).as_posix()
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
                names |= {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
                if names & ADMIN_PREDICATES and not names & PRIVATE_REACH_HELPERS:
                    found.add(f"{relative}:{node.name}")
    return found


def test_no_new_admin_pass_through_to_owner_scoped_content():
    found = _admin_checks_without_private_reach()
    new = sorted(found - set(ADMIN_CHECKS_WITHOUT_PRIVATE_CONTENT))
    gone = sorted(set(ADMIN_CHECKS_WITHOUT_PRIVATE_CONTENT) - found)
    assert not new, (
        "an admin check reaches owner-scoped content without the super admin reach rule; gate it with "
        "admin_reaches_item / admin_reaches_private_content, or list it here with why it reads no private content: "
        + "; ".join(new)
    )
    assert not gone, "listed admin checks no longer exist, drop them: " + "; ".join(gone)


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _ok(response) -> object:
    assert response.status_code == 200, response.text
    return response.json()


def _group_id(name: str) -> str:
    from src.repositories import user_groups_repo

    return user_groups_repo().get_by_name(name)["id"]


def _prepared_but_off() -> str:
    from app.auth.super_admin import add_super_admin_member
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    add_super_admin_member("admin1", "super_admin", "test")
    holders = user_groups_repo().create(name="Compliance", description="test", created_by="test")
    user_group_members_repo().add_member(user_id="analyst1", group_id=holders["id"], source="admin", added_by="test")
    for right in INTERNAL_DATA_RIGHTS:
        resource_grants_repo().create(
            group_id=holders["id"], resource_type=right.value, resource_id=right.value, assigned_by="test"
        )
    return _group_id(SYSTEM_SUPER_ADMIN_GROUP)


def _names_shown(rows) -> list[str]:
    return [str(row.get("name") or row.get("group_name") or "") for row in rows]


def _cli_group_list(client, headers: dict) -> list[dict]:
    def api_get(path, **kwargs):
        return client.get(path, headers=headers, params=kwargs.get("params"))

    with patch("cli.commands.admin.api_get", side_effect=api_get):
        result = CliRunner().invoke(cli_app, ["admin", "group", "list", "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_switch_off_changes_nothing_visible(seeded_app):
    client = seeded_app["client"]
    admin = _bearer(seeded_app["admin_token"])
    analyst = _bearer(seeded_app["analyst_token"])
    hidden_id = _prepared_but_off()
    admin_group_id = _group_id(SYSTEM_ADMIN_GROUP)

    assert _ok(client.get("/api/health"))["super_admin"] == "off"
    for headers in (admin, analyst):
        me = _ok(client.get("/api/me", headers=headers))
        assert me["is_super_admin"] == me["is_admin"]

    groups = _ok(client.get("/api/admin/groups", headers=admin))
    assert all(group["display_name"] == group["name"] for group in groups)
    assert hidden_id not in {group["id"] for group in groups}
    assert SYSTEM_ADMIN_GROUP in _names_shown(groups)
    assert SYSTEM_SUPER_ADMIN_GROUP not in _names_shown(_cli_group_list(client, admin))

    _ok(client.get(f"/api/admin/groups/{admin_group_id}/members", headers=admin))
    memberships = _ok(client.get("/api/admin/users/admin1/memberships", headers=admin))
    assert SYSTEM_SUPER_ADMIN_GROUP not in _names_shown(memberships)

    overview = _ok(client.get("/api/admin/access-overview", headers=admin))
    assert all(group["display_name"] == group["name"] for group in overview["groups"])
    assert hidden_id not in {group["id"] for group in overview["groups"]}
    assert not {grant["resource_type"] for grant in overview["grants"]} & RIGHT_TYPES

    assert not {resource["type_key"] for resource in overview["resources"]} & RIGHT_TYPES
    resource_types = _ok(client.get("/api/admin/resource-types", headers=admin))
    assert not {item["key"] for item in resource_types} & RIGHT_TYPES

    sharing = _ok(client.get("/api/sharing/groups", headers=admin))
    assert hidden_id not in {group["id"] for group in sharing}

    chips = [group for user in _ok(client.get("/api/users", headers=admin)) for group in user["groups"]]
    assert SYSTEM_ADMIN_GROUP in _names_shown(chips)
    assert SYSTEM_SUPER_ADMIN_GROUP not in _names_shown(chips)
    assert all(group["display_name"] == group["name"] for group in chips if group["is_system"])


def test_guard_listed_email_is_inert_with_an_empty_list(seeded_app):
    client = seeded_app["client"]
    admin = _bearer(seeded_app["admin_token"])

    reset = client.post("/api/users/analyst1/reset-password", headers=admin)
    assert reset.status_code == 200, reset.text
    invite = client.post("/api/users", json={"email": "new@test.com", "name": "New"}, headers=admin)
    assert invite.status_code == 201, invite.text
