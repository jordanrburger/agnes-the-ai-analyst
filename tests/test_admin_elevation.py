"""Admin elevation consent gate (app/auth/elevation.py).

While an admin's elevation is paused (cookie or instance default), the
Admin short-circuit in ``can_access`` is skipped and ``require_admin``
refuses with the distinct ``admin_elevation_paused`` detail. The cookie
can only reduce privilege; non-request contexts always see the elevated
default so scheduler/CLI automation is untouched.
"""

import logging

import pytest

from app.auth import access, elevation
from src.db import get_system_db


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def system_conn(seeded_app):
    conn = get_system_db()
    try:
        yield conn
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Unit level: contextvar + can_access interplay
# ---------------------------------------------------------------------------


def test_default_is_elevated_outside_requests(system_conn):
    assert elevation.elevation_paused() is False
    assert access.can_access("admin1", "table", "keboola.anything", conn=system_conn)


def test_paused_skips_god_mode_short_circuit(system_conn):
    token = elevation.set_paused_for_request(True)
    try:
        assert not access.can_access("admin1", "table", "keboola.ungranted", conn=system_conn)
    finally:
        elevation.reset_for_request(token)
    # and back to normal after reset
    assert access.can_access("admin1", "table", "keboola.ungranted", conn=system_conn)


def test_paused_admin_keeps_explicit_grants(system_conn):
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    group = UserGroupsRepository(system_conn).ensure("elevation-grantees")
    UserGroupMembersRepository(system_conn).add_member("admin1", group["id"], source="admin")
    ResourceGrantsRepository(system_conn).ensure_grant(group["id"], "table", "keboola.mine")

    token = elevation.set_paused_for_request(True)
    try:
        assert access.can_access("admin1", "table", "keboola.mine", conn=system_conn)
        assert not access.can_access("admin1", "table", "keboola.other", conn=system_conn)
    finally:
        elevation.reset_for_request(token)


def test_paused_never_logs_god_mode_bypass(system_conn, caplog):
    access._god_mode_logged.clear()
    token = elevation.set_paused_for_request(True)
    try:
        with caplog.at_level(logging.INFO, logger="app.auth.access"):
            access.can_access("admin1", "table", "keboola.paused-check", conn=system_conn)
    finally:
        elevation.reset_for_request(token)
    assert not [r for r in caplog.records if "god_mode_bypass" in r.getMessage()]


def test_paused_admin_loses_the_full_surface_bypass_only_with_the_switch_on(system_conn, monkeypatch):
    from app import switches
    from app.api.query import _allowed_tables_for_gates, _caller_is_unrestricted_admin
    from src.repositories import table_registry_repo

    admin = {"id": "admin1", "email": "admin@test.com"}
    token = elevation.set_paused_for_request(True)
    try:
        assert access.is_unrestricted_admin(admin, system_conn) is True
        real = switches.switch_value
        monkeypatch.setattr(
            switches, "switch_value", lambda name: True if name == "admin_pause_covers_reads" else real(name)
        )
        assert access.is_unrestricted_admin(admin, system_conn) is False
        assert _caller_is_unrestricted_admin(admin, system_conn) is False
        gated = _allowed_tables_for_gates(admin, system_conn)
        assert gated is not None
        assert set(gated) == {row["id"] for row in table_registry_repo().list_all()}
    finally:
        elevation.reset_for_request(token)
    assert access.is_unrestricted_admin(admin, system_conn) is True
    assert _allowed_tables_for_gates(admin, system_conn) is None


def test_resolve_from_cookie_precedence(monkeypatch):
    assert elevation.resolve_from_cookie("paused") is True
    assert elevation.resolve_from_cookie("elevated") is False
    # absence/garbage → instance default
    assert elevation.resolve_from_cookie(None) is False
    assert elevation.resolve_from_cookie("junk") is False
    monkeypatch.setattr(elevation, "default_elevation", lambda: elevation.PAUSED)
    assert elevation.resolve_from_cookie(None) is True
    assert elevation.resolve_from_cookie("elevated") is False  # explicit cookie wins
    # Bearer callers (CLI/PAT) are exempt from the instance default —
    # they have no cookie jar to re-elevate with...
    assert elevation.resolve_from_cookie(None, bearer_auth=True) is False
    assert elevation.resolve_from_cookie("junk", bearer_auth=True) is False
    # ...but an explicit paused cookie still reduces, Bearer or not
    assert elevation.resolve_from_cookie("paused", bearer_auth=True) is True


def test_default_elevation_reads_real_config(monkeypatch):
    """Regression for the #1146 review finding: default_elevation must walk
    the real nested config (get_value takes one positional per level +
    default= keyword) — a dotted-string key silently never matched and the
    knob was dead code. Drives the REAL get_value, only the config load is
    stubbed."""
    import app.instance_config as ic

    monkeypatch.setattr(ic, "load_instance_config", lambda: {"access": {"admin_default_elevation": "paused"}})
    assert elevation.default_elevation() == elevation.PAUSED
    monkeypatch.setattr(ic, "load_instance_config", lambda: {"access": {"admin_default_elevation": "elevated"}})
    assert elevation.default_elevation() == elevation.ELEVATED
    # absent / unknown values fall back to elevated
    monkeypatch.setattr(ic, "load_instance_config", lambda: {})
    assert elevation.default_elevation() == elevation.ELEVATED
    monkeypatch.setattr(ic, "load_instance_config", lambda: {"access": {"admin_default_elevation": "wat"}})
    assert elevation.default_elevation() == elevation.ELEVATED


# ---------------------------------------------------------------------------
# HTTP level: middleware + toggle endpoint + require_admin
# ---------------------------------------------------------------------------


def test_admin_api_refuses_while_paused_cookie(seeded_app):
    c = seeded_app["client"]
    admin = seeded_app["admin_token"]

    r = c.get("/api/admin/groups", headers=_auth(admin))
    assert r.status_code == 200

    c.cookies.set(elevation.ELEVATION_COOKIE, elevation.PAUSED)
    try:
        r = c.get("/api/admin/groups", headers=_auth(admin))
        assert r.status_code == 403
        assert r.json()["detail"] == "admin_elevation_paused"
    finally:
        c.cookies.delete(elevation.ELEVATION_COOKIE)

    r = c.get("/api/admin/groups", headers=_auth(admin))
    assert r.status_code == 200


def test_toggle_endpoint_sets_cookie_and_audits(seeded_app):
    c = seeded_app["client"]
    admin = seeded_app["admin_token"]

    r = c.post("/api/me/elevation", json={"paused": True}, headers=_auth(admin))
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "paused": True}
    assert c.cookies.get(elevation.ELEVATION_COOKIE) == elevation.PAUSED

    # paused admin can still re-elevate (endpoint gates on RAW membership,
    # not require_admin — otherwise they'd be locked out)
    r = c.post("/api/me/elevation", json={"paused": False}, headers=_auth(admin))
    assert r.status_code == 200
    assert c.cookies.get(elevation.ELEVATION_COOKIE) == elevation.ELEVATED
    c.cookies.delete(elevation.ELEVATION_COOKIE)


def test_toggle_endpoint_refuses_non_admin(seeded_app):
    c = seeded_app["client"]
    r = c.post("/api/me/elevation", json={"paused": True}, headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 403


def test_instance_default_paused_is_browser_only(seeded_app, monkeypatch):
    """default=paused gates cookie-session browsers, never Bearer callers.

    Bearer-authenticated automation (CLI, PATs, service tokens) has no
    cookie jar to re-elevate with — a paused instance default must not
    403 every `agnes admin …` call (#1146 review finding)."""
    c = seeded_app["client"]
    admin = seeded_app["admin_token"]
    monkeypatch.setattr(elevation, "default_elevation", lambda: elevation.PAUSED)

    # Bearer caller (CLI-shaped): exempt from the instance default
    r = c.get("/api/admin/groups", headers=_auth(admin))
    assert r.status_code == 200

    # ...but an explicit paused cookie still reduces even with Bearer auth
    c.cookies.set(elevation.ELEVATION_COOKIE, elevation.PAUSED)
    try:
        r = c.get("/api/admin/groups", headers=_auth(admin))
        assert r.status_code == 403
    finally:
        c.cookies.delete(elevation.ELEVATION_COOKIE)

    # Browser-shaped caller (session cookie, no Authorization header):
    # the paused default applies...
    c.cookies.set("access_token", admin)
    try:
        r = c.get("/api/admin/groups")
        assert r.status_code == 403
        assert r.json()["detail"] == "admin_elevation_paused"

        # ...and an explicit elevated cookie wins over it
        c.cookies.set(elevation.ELEVATION_COOKIE, elevation.ELEVATED)
        r = c.get("/api/admin/groups")
        assert r.status_code == 200
    finally:
        c.cookies.delete(elevation.ELEVATION_COOKIE)
        c.cookies.delete("access_token")


def test_a_pause_only_applies_to_the_person_who_paused(monkeypatch):
    """The pause is an admin pausing THEIR OWN god-mode, so it must not answer
    authorization questions asked about somebody else.

    `can_access` is called about other users — the co-drive invite checks the
    INVITEE's access, not the caller's — and consulting the caller's pause
    there told an admin their admin colleague "lacks chat access" while the
    colleague's own permissions were untouched (Devin Review on #1146).
    """
    from app.auth.elevation import (
        elevation_paused,
        reset_caller_for_request,
        reset_for_request,
        set_caller_for_request,
        set_paused_for_request,
    )

    ptok = set_paused_for_request(True)
    ctok = set_caller_for_request("admin-a")
    try:
        assert elevation_paused("admin-a") is True, "the pauser's own checks stay paused"
        assert elevation_paused("admin-b") is False, "…but a colleague's do not"
        assert elevation_paused() is True, "no subject keeps the request-scoped meaning"
    finally:
        reset_caller_for_request(ctok)
        reset_for_request(ptok)


def test_an_unknown_caller_still_honours_the_pause():
    """Fail toward less privilege: if nothing stamped the caller, the pause
    stands rather than being silently discarded."""
    from app.auth.elevation import elevation_paused, reset_for_request, set_paused_for_request

    tok = set_paused_for_request(True)
    try:
        assert elevation_paused("anyone") is True
    finally:
        reset_for_request(tok)


def test_can_access_ignores_the_pause_when_asked_about_another_admin(system_conn):
    """End-to-end counterpart: the co-drive invite calls `can_access` about the
    INVITEE. With the caller stamped, one admin's pause must not answer a
    question about a different admin (Devin Review on #1146)."""
    from src.repositories.user_group_members import UserGroupMembersRepository

    admin_gid = system_conn.execute("SELECT id FROM user_groups WHERE name='Admin'").fetchone()[0]
    UserGroupMembersRepository(system_conn).add_member("admin2", admin_gid, source="admin")

    ptok = elevation.set_paused_for_request(True)
    ctok = elevation.set_caller_for_request("admin1")
    try:
        assert not access.can_access("admin1", "table", "keboola.ungranted", conn=system_conn), (
            "the pauser still short-circuits"
        )
        assert access.can_access("admin2", "table", "keboola.ungranted", conn=system_conn), (
            "one admin's pause blocked a check about a different admin"
        )
    finally:
        elevation.reset_caller_for_request(ctok)
        elevation.reset_for_request(ptok)


class TestRequestIsNoninteractive:
    """The elevation middleware treats a request as non-interactive (exempt
    from the instance-wide paused default) via request_is_noninteractive.
    An X-StorageApi-Token header counts ONLY when it is the actual credential;
    a session-cookie request merely carrying it must stay interactive, or an
    admin could slip past a paused default by adding the header (Devin #1288)."""

    def test_bearer_is_noninteractive(self):
        from app.auth.elevation import request_is_noninteractive

        assert request_is_noninteractive(authorization="Bearer x", has_session_cookie=False, has_sapi_header=False)
        # Bearer wins even alongside a cookie (bearer has get_current_user precedence).
        assert request_is_noninteractive(authorization="Bearer x", has_session_cookie=True, has_sapi_header=False)

    def test_sole_sapi_header_is_noninteractive(self):
        from app.auth.elevation import request_is_noninteractive

        assert request_is_noninteractive(authorization="", has_session_cookie=False, has_sapi_header=True)

    def test_sapi_header_with_session_cookie_stays_interactive(self):
        from app.auth.elevation import request_is_noninteractive

        # The fix: a cookie-authenticated request carrying the header must NOT
        # be exempted from the paused default.
        assert not request_is_noninteractive(authorization="", has_session_cookie=True, has_sapi_header=True)

    def test_plain_session_is_interactive(self):
        from app.auth.elevation import request_is_noninteractive

        assert not request_is_noninteractive(authorization="", has_session_cookie=True, has_sapi_header=False)
        assert not request_is_noninteractive(authorization="", has_session_cookie=False, has_sapi_header=False)


# ---------------------------------------------------------------------------
# Chrome: the rendered UI must match the authority the request actually has
# ---------------------------------------------------------------------------
#
# `session.user.is_admin` was raw Admin-group membership, so a paused admin
# kept every admin affordance — the rail's Admin row above all — and each one
# led to a 403 `admin_elevation_paused`. The flag is EFFECTIVE authority now,
# with `is_admin_paused` carrying the difference so the chrome can say why
# instead of going quiet.


@pytest.mark.usefixtures("server_rail")
def test_the_admin_flag_is_effective_authority_not_raw_membership(seeded_app):
    """A paused admin renders as a non-admin, and says so."""
    c = seeded_app["client"]
    admin = seeded_app["admin_token"]
    html = {"Accept": "text/html"}

    body = c.get("/library", headers={**_auth(admin), **html}).text
    assert 'href="/admin"' in body, "an elevated admin has the rail's Admin row"
    assert "Admin paused" not in body

    c.cookies.set(elevation.ELEVATION_COOKIE, elevation.PAUSED)
    try:
        body = c.get("/library", headers={**_auth(admin), **html}).text
        # Not one link into the subtree that would 403 — asserted on the
        # RENDERED page, so a chrome consumer that gates on raw membership
        # somewhere else on this page fails here too.
        assert 'href="/admin"' not in body
        # …replaced by an honest one pointing at the switch, which is NOT
        # admin-gated — so pausing is always reversible from the UI.
        assert "Admin paused" in body
        assert 'href="/settings/access#admin-mode"' in body
    finally:
        c.cookies.delete(elevation.ELEVATION_COOKIE)


def test_a_paused_admin_is_never_stranded(seeded_app):
    """The re-elevate switch renders for a paused admin on a page that does
    not require elevation — the property that makes hiding admin chrome safe
    rather than a lockout."""
    c = seeded_app["client"]
    admin = seeded_app["admin_token"]
    c.cookies.set(elevation.ELEVATION_COOKIE, elevation.PAUSED)
    try:
        r = c.get("/settings/access", headers={**_auth(admin), "Accept": "text/html"})
        assert r.status_code == 200, r.text
        assert 'id="agnes-spa"' in r.text
    finally:
        c.cookies.delete(elevation.ELEVATION_COOKIE)


def test_a_non_admin_is_neither_admin_nor_paused(seeded_app):
    """`is_admin_paused` must not fire for someone who was never an admin —
    otherwise every analyst gets a rail row about a mode they cannot have."""
    c = seeded_app["client"]
    body = c.get("/library", headers={**_auth(seeded_app["analyst_token"]), "Accept": "text/html"}).text
    assert "Admin paused" not in body
    assert 'href="/admin"' not in body


def test_admin_reach_is_the_one_read_path_decision(system_conn, monkeypatch):
    from app import switches
    from app.auth.session_principal import AgentPrincipal
    from src.company_decisions.rights import user_holds_rights

    admin = {"id": "admin1", "email": "admin@test.com"}
    assert elevation.admin_reach("admin1", system_conn) is True
    assert elevation.admin_reach(admin, system_conn) is True
    assert elevation.admin_reach({**admin, "credential_surface": "stack"}, system_conn) is False
    assert elevation.admin_reach("analyst1", system_conn) is False
    agent = AgentPrincipal(
        session_id="s1", agent_id="a1", owner_user_id="admin1", owner_email="admin@test.com", intersection={}
    )
    assert elevation.admin_reach(agent) is False

    paused = elevation.set_paused_for_request(True)
    caller = elevation.set_caller_for_request("admin1")
    try:
        assert elevation.admin_reach("admin1", system_conn) is False
        assert elevation.admin_reach(admin, system_conn, rolling_out=True) is True
        assert user_holds_rights("admin1", None) is True
        real = switches.switch_value
        monkeypatch.setattr(
            switches, "switch_value", lambda name: True if name == "admin_pause_covers_reads" else real(name)
        )
        assert elevation.admin_reach(admin, system_conn, rolling_out=True) is False
        assert user_holds_rights("admin1", None) is False
        assert elevation.admin_reach("km_admin1", system_conn, rolling_out=True) is access.is_user_admin(
            "km_admin1", system_conn
        )
    finally:
        elevation.reset_caller_for_request(caller)
        elevation.reset_for_request(paused)


DIRECT_ADMIN_CHECKS = ("is_user_admin", "is_admin_bypass")

DIRECT_ADMIN_CHECK_CALLS: dict[str, int] = {
    "app/api/access.py": 4,
    "app/api/admin.py": 1,
    "app/api/agent_instructions.py": 1,
    "app/api/agent_panel.py": 1,
    "app/api/agent_runtime.py": 4,
    "app/api/agent_templates.py": 2,
    "app/api/agent_voice.py": 1,
    "app/api/agents_admin.py": 11,
    "app/api/artifact_watches.py": 1,
    "app/api/artifacts_admin.py": 1,
    "app/api/collections.py": 1,
    "app/api/data_apps.py": 5,
    "app/api/data_apps_git.py": 1,
    "app/api/data_apps_tables.py": 3,
    "app/api/design_systems.py": 1,
    "app/api/home.py": 1,
    "app/api/issues.py": 1,
    "app/api/marketplace.py": 6,
    "app/api/mcp/tools_generator.py": 1,
    "app/api/mcp_policy.py": 1,
    "app/api/me.py": 3,
    "app/api/memory_review.py": 2,
    "app/api/recipes.py": 2,
    "app/api/semantic_model_builder.py": 1,
    "app/api/semantic_models.py": 3,
    "app/api/sharing.py": 5,
    "app/api/stack.py": 1,
    "app/api/store.py": 15,
    "app/api/users.py": 3,
    "app/api/v2_marketplace.py": 1,
    "app/artifacts/watch_delivery.py": 1,
    "app/auth/access.py": 3,
    "app/auth/data_app_viewer.py": 3,
    "app/auth/dependencies.py": 2,
    "app/auth/elevation.py": 1,
    "app/auth/providers/email.py": 1,
    "app/auth/providers/password.py": 1,
    "app/auth/router.py": 1,
    "app/auth/super_admin.py": 2,
    "app/auth_context.py": 1,
    "app/chat/approval_actions.py": 2,
    "app/chat/workspace_prompt.py": 1,
    "app/services/library_sharing.py": 1,
    "app/services/semantic_layer_list.py": 1,
    "app/web/chrome_state.py": 2,
    "app/web/server_routes.py": 1,
    "src/access_policy.py": 3,
    "src/agent_scope_intersection.py": 1,
    "src/agent_tool_preflight.py": 1,
    "src/artifacts/access_requests.py": 1,
    "src/artifacts/editor_assistant.py": 1,
    "src/artifacts/mentions.py": 1,
    "src/artifacts/service.py": 1,
    "src/artifacts/watches.py": 1,
    "src/audience_classes.py": 1,
    "src/content_systems/resolve.py": 1,
    "src/sharepoint_access/scope.py": 1,
    "src/voice/instructions.py": 1,
}


def _direct_admin_check_calls(repo_root) -> dict[str, int]:
    import ast
    from collections import Counter

    found: Counter[str] = Counter()
    for root in ("app", "src"):
        for path in sorted((repo_root / root).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
                if name in DIRECT_ADMIN_CHECKS:
                    found[path.relative_to(repo_root).as_posix()] += 1
    return dict(found)


def test_no_new_read_path_asks_is_user_admin_instead_of_admin_reach():
    from pathlib import Path

    found = _direct_admin_check_calls(Path(__file__).resolve().parents[1])
    added = {path: n for path, n in found.items() if n > DIRECT_ADMIN_CHECK_CALLS.get(path, 0)}
    assert not added, (
        "new direct is_user_admin / is_admin_bypass call(s) under app/ or src/: "
        f"{added}. A read path asks app.auth.elevation.admin_reach(subject, conn) instead; "
        "only a gate that must keep refusing a paused admin is added to DIRECT_ADMIN_CHECK_CALLS."
    )
    stale = {path: n for path, n in DIRECT_ADMIN_CHECK_CALLS.items() if found.get(path, 0) < n}
    assert not stale, f"DIRECT_ADMIN_CHECK_CALLS lists more calls than exist, lower these: {stale}"
