from __future__ import annotations

import inspect
import json
import types
from unittest.mock import patch

import pytest

from app.api.broker import _route_depends_on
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
from tests.test_super_admin_transcript_gates import TRANSCRIPT_ROUTES

GATED_ROUTES = [
    *((route, require_transcript_access) for route in TRANSCRIPT_ROUTES),
    *((route, require_audit_log_access) for route in AUDIT_ROUTES),
    *(
        (route, require_super_admin)
        for route in (
            *SUPER_ADMIN_MEMBERSHIP_ROUTES,
            *SUPER_ADMIN_CONFIG_ROUTES,
            *SUPER_ADMIN_SECRET_ROUTES,
            *SUPER_ADMIN_ACCOUNT_ROUTES,
            *CODE_PATH_ROUTES,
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
