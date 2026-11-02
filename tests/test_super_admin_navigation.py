from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.resource_types import ResourceType
from app.web.admin_nav import ADMIN_NAV_SECTIONS, holder_entries, visible_sections
from tests._page_refusal import page_bootstrap

pytestmark = pytest.mark.usefixtures("server_rail")

ROOT_ID = "root1"
ROOT_EMAIL = "root@test.com"

RESTRICTED = {
    "/admin/sessions": "can_read_transcripts",
    "/admin/session-analysis": "can_read_transcripts",
    "/admin/activity": "can_read_audit_log",
}
STILL_SHOWN = ("/admin/telemetry", "/admin/adoption", "/admin/prompts", "/admin/chat", "/admin/server-config")

REQUIRES_TO_FLAG = {
    "transcript_access": "can_read_transcripts",
    "audit_log_access": "can_read_audit_log",
}


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "text/html"}


def _hold_right(user_id: str, *rights: ResourceType) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"Holders {user_id}", description="test", created_by="test")
    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source="admin", added_by="test")
    for right in rights:
        resource_grants_repo().create(
            group_id=group["id"], resource_type=right.value, resource_id=right.value, assigned_by="test"
        )


def _nav(seeded_app, token: str, path: str) -> dict:
    return page_bootstrap(seeded_app["client"], path, headers=_bearer(token))["nav"]


def _links(hrefs: list[str]) -> str:
    return " ".join(f'href="{href}"' for href in hrefs)


def _admin_hrefs(admin: dict | None) -> list[str]:
    if admin is None:
        return []
    sections = admin["sections"]
    return [admin["home"]["href"], *(s["href"] for s in sections if s["href"])] + [
        entry["href"] for section in sections for entry in (*section["tabs"], *section["items"])
    ]


def _admin_menu(seeded_app, token: str) -> str:
    return _links(_admin_hrefs(_nav(seeded_app, token, "/admin/users")["admin"]))


def _rail(seeded_app, token: str, path: str = "/library") -> str:
    nav = _nav(seeded_app, token, path)
    return _links([holder["href"] for holder in nav["holders"]] + _admin_hrefs(nav["admin"]))


def _root_token(seeded_app) -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id=ROOT_ID, email=ROOT_EMAIL, name="Root")
    return create_access_token(ROOT_ID, ROOT_EMAIL)


def _shown(menu: str, *paths: str) -> dict[str, bool]:
    return {path: f'href="{path}"' in menu for path in paths}


def test_admin_without_the_rights_does_not_see_the_restricted_entries(seeded_app, super_admin_on):
    super_admin_on([ROOT_EMAIL])

    menu = _admin_menu(seeded_app, seeded_app["admin_token"])

    assert not any(_shown(menu, *RESTRICTED).values())
    assert all(_shown(menu, *STILL_SHOWN).values())


def test_admin_holding_transcript_access_sees_sessions_and_session_analysis(seeded_app, super_admin_on):
    super_admin_on([ROOT_EMAIL])
    _hold_right("admin1", ResourceType.TRANSCRIPT_ACCESS)

    shown = _shown(_admin_menu(seeded_app, seeded_app["admin_token"]), *RESTRICTED)

    assert shown == {
        "/admin/sessions": True,
        "/admin/session-analysis": True,
        "/admin/activity": False,
    }


def test_admin_holding_audit_log_access_sees_only_the_audit_log(seeded_app, super_admin_on):
    super_admin_on([ROOT_EMAIL])
    _hold_right("admin1", ResourceType.AUDIT_LOG_ACCESS)

    shown = _shown(_admin_menu(seeded_app, seeded_app["admin_token"]), *RESTRICTED)

    assert shown == {
        "/admin/sessions": False,
        "/admin/session-analysis": False,
        "/admin/activity": True,
    }


def test_super_admin_sees_every_entry(seeded_app, super_admin_on):
    super_admin_on([ROOT_EMAIL])

    menu = _admin_menu(seeded_app, _root_token(seeded_app))

    assert all(_shown(menu, *RESTRICTED, *STILL_SHOWN).values())


def test_the_navigation_is_unchanged_while_the_mode_is_off(seeded_app):
    menu = _admin_menu(seeded_app, seeded_app["admin_token"])

    assert all(_shown(menu, *RESTRICTED, *STILL_SHOWN).values())


def _palette_hrefs(seeded_app, token: str, path: str = "/admin/users") -> set[str]:
    response = seeded_app["client"].get(path, headers=_bearer(token))
    assert response.status_code == 200, response.text
    raw = response.text.split('id="agnes-search-pages">', 1)[1].split("</script>", 1)[0]
    return {page["href"] for page in json.loads(raw)}


def test_the_search_palette_leaves_out_the_restricted_entries(seeded_app, super_admin_on):
    assert set(RESTRICTED) <= _palette_hrefs(seeded_app, seeded_app["admin_token"])

    super_admin_on([ROOT_EMAIL])
    hrefs = _palette_hrefs(seeded_app, seeded_app["admin_token"])

    assert not set(RESTRICTED) & hrefs
    assert "/admin/server-config" in hrefs


def test_a_holder_who_is_not_an_admin_sees_only_the_entries_for_the_right(seeded_app, super_admin_on):
    super_admin_on([ROOT_EMAIL])
    _hold_right("analyst1", ResourceType.TRANSCRIPT_ACCESS)

    rail = _rail(seeded_app, seeded_app["analyst_token"])
    hrefs = _palette_hrefs(seeded_app, seeded_app["analyst_token"], "/library")

    assert _shown(rail, "/admin/sessions", "/admin/session-analysis") == {
        "/admin/sessions": True,
        "/admin/session-analysis": True,
    }
    assert not any(_shown(rail, "/admin", "/admin/activity", "/admin/server-config", "/admin/users").values())
    assert {"/admin/sessions", "/admin/session-analysis"} <= hrefs
    assert not hrefs & {"/admin/activity", "/admin/server-config", "/admin/users", "/admin"}


def test_a_holder_of_both_rights_sees_the_entries_of_both(seeded_app, super_admin_on):
    super_admin_on([ROOT_EMAIL])
    _hold_right("analyst1", ResourceType.TRANSCRIPT_ACCESS, ResourceType.AUDIT_LOG_ACCESS)

    shown = _shown(_rail(seeded_app, seeded_app["analyst_token"]), *RESTRICTED)

    assert shown == {
        "/admin/sessions": True,
        "/admin/session-analysis": True,
        "/admin/activity": True,
    }


def test_the_holders_entry_is_lit_on_its_own_page(seeded_app, super_admin_on):
    super_admin_on([ROOT_EMAIL])
    _hold_right("analyst1", ResourceType.TRANSCRIPT_ACCESS)

    holders = {
        h["href"]: h["match"] for h in _nav(seeded_app, seeded_app["analyst_token"], "/admin/sessions")["holders"]
    }

    assert "/admin/sessions" in holders["/admin/sessions"]
    assert "/admin/sessions" not in holders["/admin/session-analysis"]


def test_a_user_without_a_right_gets_no_entries(seeded_app, super_admin_on):
    super_admin_on([ROOT_EMAIL])

    rail = _rail(seeded_app, seeded_app["analyst_token"])

    assert not any(_shown(rail, *RESTRICTED).values())


def test_a_holder_gets_no_entries_while_the_mode_is_off(seeded_app):
    _hold_right("analyst1", ResourceType.TRANSCRIPT_ACCESS, ResourceType.AUDIT_LOG_ACCESS)

    rail = _rail(seeded_app, seeded_app["analyst_token"])

    assert not any(_shown(rail, *RESTRICTED).values())


def _hrefs(sections: list[dict]) -> set[str]:
    return {entry["href"] for section in sections for entry in (section.get("tabs") or section.get("items") or [])}


def test_the_inventory_hides_each_restricted_entry_behind_its_flag():
    assert set(RESTRICTED) <= _hrefs(visible_sections(lambda flag: True))

    for flag in set(RESTRICTED.values()):
        hidden = {path for path, gate in RESTRICTED.items() if gate == flag}
        hrefs = _hrefs(visible_sections(lambda name, off=flag: name != off))
        assert not hidden & hrefs
        assert (set(RESTRICTED) - hidden) <= hrefs


def _react_admin_hrefs(seeded_app, token: str) -> set[str]:
    response = seeded_app["client"].get("/admin/users", headers=_bearer(token))
    assert response.status_code == 200, response.text
    raw = response.text.split('id="agnes-bootstrap" type="application/json">', 1)[1].split("</script>", 1)[0]
    return _hrefs(json.loads(raw)["nav"]["admin"]["sections"])


def test_the_react_navigation_follows_the_rights(seeded_app, super_admin_on, monkeypatch):
    monkeypatch.setattr("app.web.spa.client_navigation_enabled", lambda: True)
    token = seeded_app["admin_token"]

    assert set(RESTRICTED) <= _react_admin_hrefs(seeded_app, token)

    super_admin_on([ROOT_EMAIL])
    assert not set(RESTRICTED) & _react_admin_hrefs(seeded_app, token)

    _hold_right("admin1", ResourceType.TRANSCRIPT_ACCESS)
    assert set(RESTRICTED) & _react_admin_hrefs(seeded_app, token) == {"/admin/sessions", "/admin/session-analysis"}


def test_the_holder_entries_follow_the_rights_in_inventory_order():
    both = holder_entries(lambda flag: True)
    assert [(entry["label"], entry["href"]) for entry in both] == [
        ("Audit log", "/admin/activity"),
        ("Analyst sessions", "/admin/sessions"),
        ("Session analysis", "/admin/session-analysis"),
    ]
    assert all(entry["icon"] for entry in both)
    assert [e["href"] for e in holder_entries(lambda flag: flag == "can_read_audit_log")] == ["/admin/activity"]
    assert [e["href"] for e in holder_entries(lambda flag: flag == "can_read_transcripts")] == [
        "/admin/sessions",
        "/admin/session-analysis",
    ]
    assert holder_entries(lambda flag: False) == []


def test_every_page_that_needs_a_right_is_hidden_behind_that_right_in_the_navigation():
    flagged = {
        entry["href"]: entry.get("when")
        for section in ADMIN_NAV_SECTIONS
        for entry in (section.get("tabs") or section.get("items") or [])
    }
    checked = 0
    for record in sorted(Path("web/pages").glob("admin.*.json")):
        data = json.loads(record.read_text(encoding="utf-8"))
        flag = REQUIRES_TO_FLAG.get((data.get("route") or {}).get("requires"))
        if flag is None or data["path"] not in flagged:
            continue
        checked += 1
        assert flagged[data["path"]] == flag, data["path"]
    assert checked >= 2
