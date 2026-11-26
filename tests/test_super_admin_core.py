from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI, HTTPException

from app.auth import super_admin
from app.auth.access import is_user_admin, require_admin
from app.auth.super_admin import (
    SUPER_ADMIN_GATES,
    can_read_audit_log,
    can_read_transcripts,
    guard_listed_email,
    guard_protected_account,
    guard_protected_group,
    guard_right_grant,
    is_protected_account,
    is_protected_group,
    is_super_admin,
    require_audit_log_access,
    require_super_admin,
    require_transcript_access,
    super_admin_mode,
    super_admin_status,
)
from app.resource_types import ResourceType

ADMIN = {"id": "admin1", "email": "admin@test.com"}
ANALYST = {"id": "analyst1", "email": "analyst@test.com"}
ROOT = {"id": "root1", "email": "root@test.com"}

GATE_DETAILS = (
    (require_super_admin, "super_admin_required"),
    (require_transcript_access, "transcript_access_required"),
    (require_audit_log_access, "audit_log_access_required"),
)


def _new_group(name: str) -> dict:
    from src.repositories import user_groups_repo

    return user_groups_repo().create(name=name, description="test", created_by="test")


def _join(user_id: str, group: dict, source: str = "admin") -> None:
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source=source, added_by="test")


def _grant(group: dict, right: ResourceType) -> None:
    from src.repositories import resource_grants_repo

    resource_grants_repo().create(
        group_id=group["id"], resource_type=right.value, resource_id=right.value, assigned_by="test"
    )


def _create_user(user: dict) -> None:
    from src.repositories import users_repo

    users_repo().create(id=user["id"], email=user["email"], name=user["id"])


def _system_group(name: str) -> dict:
    from src.repositories import user_groups_repo

    return user_groups_repo().get_by_name(name)


def _detail(call, *args, **kwargs) -> str:
    with pytest.raises(HTTPException) as exc:
        call(*args, **kwargs)
    assert exc.value.status_code == 403
    return exc.value.detail


def test_mode_is_off_by_default(seeded_app):
    assert super_admin_mode() is False
    assert super_admin_status() == "off"
    assert is_super_admin("admin1") is True
    assert can_read_transcripts("admin1") is True
    assert is_super_admin("analyst1") is False


def test_switch_without_listed_super_admin_stays_off(seeded_app, super_admin_on):
    super_admin_on([])
    assert super_admin_status() == "misconfigured"
    assert super_admin_mode() is False
    assert can_read_audit_log("admin1") is True


def test_listed_email_is_super_admin(seeded_app, super_admin_on):
    super_admin_on(["Admin@Test.com"])
    assert super_admin_status() == "on"
    assert is_super_admin("admin1") is True
    assert is_super_admin("analyst1") is False


def test_admin_loses_rights_when_mode_on(seeded_app, super_admin_on):
    super_admin_on(["root@test.com"])
    assert is_super_admin("admin1") is False
    assert can_read_transcripts("admin1") is False
    assert can_read_audit_log("admin1") is False
    assert is_user_admin("admin1") is True


def test_explicit_grant_gives_right_to_a_non_admin(seeded_app, super_admin_on):
    super_admin_on(["root@test.com"])
    compliance = _new_group("Compliance")
    _join("analyst1", compliance)
    _grant(compliance, ResourceType.TRANSCRIPT_ACCESS)
    assert can_read_transcripts("analyst1") is True
    assert can_read_audit_log("analyst1") is False


def test_view_as_subject_is_never_super_admin(seeded_app, super_admin_on):
    from app.auth.view_as import ViewAsTicket, reset_for_request, set_active_for_request

    super_admin_on(["admin@test.com"])
    ticket = ViewAsTicket(
        viewer_user_id="root1", viewer_email="root@test.com", target_user_id="admin1", target_email="admin@test.com"
    )
    token = set_active_for_request(ticket)
    try:
        assert is_super_admin("admin1") is False
        assert can_read_transcripts("admin1") is False
    finally:
        reset_for_request(token)
    assert is_super_admin("admin1") is True


@pytest.mark.parametrize("gate", SUPER_ADMIN_GATES, ids=lambda gate: gate.__name__)
def test_dependencies_collapse_to_require_admin_when_off(seeded_app, gate):
    assert gate(user=ADMIN, conn=None) == ADMIN
    assert _detail(gate, user=ANALYST, conn=None) == "Admin access required"


@pytest.mark.parametrize(("gate", "detail"), GATE_DETAILS, ids=lambda value: getattr(value, "__name__", value))
def test_dependencies_refuse_with_typed_detail_when_on(seeded_app, super_admin_on, gate, detail):
    super_admin_on(["root@test.com"])
    _create_user(ROOT)
    assert _detail(gate, user=ADMIN, conn=None) == detail
    assert _detail(gate, user={**ROOT, "admin_gate_closed": True}, conn=None) == detail
    assert gate(user=ROOT, conn=None) == ROOT


@pytest.mark.parametrize("gate", SUPER_ADMIN_GATES, ids=lambda gate: gate.__name__)
def test_broker_treats_new_gates_as_admin_routes(gate):
    from app.api import broker

    probe = FastAPI()

    @probe.get("/probe/{item_id}")
    def _probe(item_id: str, user=Depends(gate)):
        return {"item_id": item_id}

    assert broker._route_requires_admin(probe, "GET", "/probe/one") is True
    assert broker._route_requires_admin(probe, "POST", "/probe/one") is False


def test_access_section_is_never_server_config_editable():
    from app.api import admin

    assert "access" not in admin._EDITABLE_SECTIONS


def test_health_reports_the_mode(seeded_app, super_admin_on):
    client = seeded_app["client"]
    assert client.get("/api/health").json()["super_admin"] == "off"
    super_admin_on([])
    assert client.get("/api/health").json()["super_admin"] == "misconfigured"


def test_duckdb_backend_reports_unsupported(seeded_app, super_admin_on, monkeypatch):
    super_admin_on(["admin@test.com"])
    monkeypatch.setattr(super_admin, "use_pg", lambda: False)
    assert super_admin_status() == "unsupported_backend"
    assert super_admin_mode() is False


def test_scheduler_is_super_admin_in_mode(seeded_app, super_admin_on):
    from app.auth.scheduler_token import ensure_scheduler_user

    super_admin_on(["root@test.com"])
    scheduler = ensure_scheduler_user()
    assert is_super_admin(scheduler["id"]) is True
    assert can_read_audit_log(scheduler["id"]) is True


def test_guard_protected_group(seeded_app, super_admin_on):
    from src.db import SYSTEM_ADMIN_GROUP

    super_admin_on(["root@test.com"])
    _create_user(ROOT)
    admin_group = _system_group(SYSTEM_ADMIN_GROUP)
    auditors = _new_group("Auditors")
    _grant(auditors, ResourceType.AUDIT_LOG_ACCESS)
    plain = _new_group("Data team")
    for protected in (admin_group, auditors):
        assert _detail(guard_protected_group, protected, ADMIN) == "super_admin_required"
        guard_protected_group(protected, ROOT)
    guard_protected_group(plain, ADMIN)


def test_guard_protected_account(seeded_app, super_admin_on):
    super_admin_on(["root@test.com"])
    _create_user(ROOT)
    auditors = _new_group("Auditors")
    _grant(auditors, ResourceType.AUDIT_LOG_ACCESS)
    _join("viewer1", auditors)
    for target in ("root1", "viewer1"):
        assert _detail(guard_protected_account, target, ADMIN) == "super_admin_required"
        guard_protected_account(target, ROOT)
    guard_protected_account("analyst1", ADMIN)


def test_nothing_is_protected_when_off(seeded_app):
    from src.db import SYSTEM_ADMIN_GROUP

    admin_group = _system_group(SYSTEM_ADMIN_GROUP)
    assert is_protected_group(admin_group) is False
    assert is_protected_account("admin1") is False
    assert guard_protected_group(admin_group, ANALYST) is None
    assert guard_protected_account("admin1", ANALYST) is None


def test_guard_listed_email_with_the_mode_off(seeded_app, monkeypatch):
    monkeypatch.setattr(super_admin, "access_settings", lambda: {"super_admins": ["root@test.com"]})
    assert super_admin_mode() is False
    assert _detail(guard_listed_email, " ROOT@test.com", ADMIN) == "super_admin_required"
    assert guard_listed_email("root@test.com", {**ROOT, "email": "Root@Test.com"}) is None
    assert guard_listed_email("new@test.com", ADMIN) is None


def test_guard_listed_email_with_the_mode_on(seeded_app, super_admin_on):
    from src.db import SYSTEM_SUPER_ADMIN_GROUP
    from src.repositories import user_groups_repo

    super_admin_on(["root@test.com"])
    group = user_groups_repo().ensure_system_strict(SYSTEM_SUPER_ADMIN_GROUP, "System: super admins")
    _join("km_admin1", group, source="super_admin")
    assert guard_listed_email("root@test.com", {"id": "km_admin1", "email": "km@test.com"}) is None
    assert _detail(guard_listed_email, "root@test.com", ADMIN) == "super_admin_required"


@pytest.mark.parametrize("right", ["transcript_access", "audit_log_access", "full_data_access"])
def test_right_grants_need_the_mode_and_a_super_admin(seeded_app, super_admin_on, monkeypatch, right):
    _create_user(ROOT)
    monkeypatch.setattr(super_admin, "access_settings", lambda: {"super_admins": ["root@test.com"]})
    assert super_admin_mode() is False
    for actor in (ADMIN, ROOT):
        assert _detail(guard_right_grant, right, actor) == "super_admin_required"
    assert guard_right_grant("chat", ADMIN) is None
    super_admin_on(["root@test.com"])
    assert _detail(guard_right_grant, right, ADMIN) == "super_admin_required"
    assert guard_right_grant(right, ROOT) is None


def _no_lookup(user_id):
    raise AssertionError("the super admin lookup ran while the mode is off")


def test_super_admin_counts_as_admin_only_in_mode(seeded_app, super_admin_on, monkeypatch):
    from app.auth.admin_gate import close_for_request
    from app.auth.admin_gate import reset_for_request as reopen_gate
    from app.auth.view_as import ViewAsTicket, reset_for_request, set_active_for_request

    _create_user(ROOT)

    with monkeypatch.context() as patch:
        patch.setattr(super_admin, "_holds_super_admin", _no_lookup)
        assert is_user_admin("root1") is False

    super_admin_on(["root@test.com"])
    assert is_user_admin("root1") is True
    assert is_user_admin("analyst1") is False
    assert require_admin(user=ROOT, conn=None) == ROOT

    gate = close_for_request("root1")
    try:
        assert is_user_admin("root1") is False
    finally:
        reopen_gate(gate)
    ticket = ViewAsTicket(
        viewer_user_id="admin1", viewer_email="admin@test.com", target_user_id="root1", target_email="root@test.com"
    )
    token = set_active_for_request(ticket)
    try:
        assert is_user_admin("root1") is False
    finally:
        reset_for_request(token)


def test_super_admin_passes_the_admin_pass_throughs_only_in_mode(seeded_app, super_admin_on, monkeypatch):
    from app.auth.access import can_access
    from app.auth.elevation import reset_for_request as resume_elevation
    from app.auth.elevation import set_paused_for_request
    from app.auth.view_as import ViewAsTicket, reset_for_request, set_active_for_request
    from src.artifacts.audience import owner_covered
    from src.artifacts.viewer_authors import is_approved_author

    _create_user(ROOT)
    owned_by_root = {"owner_user_id": "root1"}

    with monkeypatch.context() as patch:
        patch.setattr(super_admin, "_holds_super_admin", _no_lookup)
        assert can_access("root1", "chat", "chat") is False
        assert is_approved_author("root1") is False
        assert owner_covered(owned_by_root, ["no-such-group"]) is False

    super_admin_on(["root@test.com"])
    assert can_access("root1", "chat", "chat") is True
    assert can_access("analyst1", "chat", "chat") is False
    assert is_approved_author("root1") is True
    assert owner_covered(owned_by_root, ["no-such-group"]) is True

    paused = set_paused_for_request(True)
    try:
        assert can_access("admin1", "chat", "chat") is False
        assert can_access("root1", "chat", "chat") is False
    finally:
        resume_elevation(paused)
    ticket = ViewAsTicket(
        viewer_user_id="admin1", viewer_email="admin@test.com", target_user_id="root1", target_email="root@test.com"
    )
    token = set_active_for_request(ticket)
    try:
        assert can_access("root1", "chat", "chat") is False
    finally:
        reset_for_request(token)


def test_open_questions_page_follows_the_transcript_right(seeded_app, super_admin_on):
    from app.web.spa import ACCESS, _memory_review_roles

    reader = ACCESS["memory_question_reader"]
    assert reader(ADMIN) is True
    super_admin_on(["root@test.com"])
    assert reader(ADMIN) is False
    assert _memory_review_roles(ADMIN)["questions"] is False
    compliance = _new_group("Compliance")
    _join("admin1", compliance)
    _grant(compliance, ResourceType.TRANSCRIPT_ACCESS)
    assert reader(ADMIN) is True
