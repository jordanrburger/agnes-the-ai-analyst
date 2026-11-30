from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from src.data_apps import views_service
from src.data_apps.views import parse_views_file

DECLARED = json.dumps(
    {
        "views": [{"name": "v", "table": "t"}],
        "tabs": [
            {"id": "income-statement", "label": "Income statement", "path": "/app/financials?lens=income"},
            {"id": "balance-sheet", "label": "Balance sheet", "path": "/app/financials?lens=balance"},
            {"id": "cash-flow", "label": "Cash flow", "path": "/app/cash"},
            {"id": "entities", "label": "Entities", "path": "/app/settings/entities"},
            {"id": "financials", "label": "Financials", "path": "/app/financials"},
            {"id": "home", "label": "Home", "path": "/app/"},
        ],
    }
)


class FakeMenu:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def list_all(self):
        return sorted(self.rows.values(), key=lambda r: (r["position"], r["label"], r["app_slug"]))

    def upsert(self, app_slug, *, label, tab_ids, position, updated_by):
        row = {"app_slug": app_slug, "label": label, "tab_ids": list(tab_ids), "position": position}
        self.rows[app_slug] = row
        return dict(row)

    def delete(self, app_slug):
        return self.rows.pop(app_slug, None) is not None


@pytest.fixture
def api(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    from src.db import get_system_db
    from src.repositories import data_apps_repo
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.users import UserRepository

    conn = get_system_db()
    users = UserRepository(conn)
    users.create(id="admin", email="admin@test.com", name="Admin")
    users.create(id="u1", email="owner@test.com", name="Owner")
    users.create(id="u2", email="stranger@test.com", name="Stranger")
    admin_group = UserGroupsRepository(conn).get_by_name("Admin")
    UserGroupMembersRepository(conn).add_member("admin", admin_group["id"], source="admin")
    conn.close()
    data_apps_repo().create(slug="finance", name="Finance app", owner_user_id="u1")
    store = FakeMenu()
    monkeypatch.setattr("app.api.app_menu.app_menu_sections_repo", lambda: store)
    monkeypatch.setattr(views_service, "load_declaration", lambda row: parse_views_file(DECLARED))
    monkeypatch.setattr("app.instance_config.get_agent_data_app_access_enabled", lambda: True)
    client = TestClient(shared_app)
    client.store = store
    return client


def _auth(uid: str, email: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(user_id=uid, email=email)}"}


ADMIN = ("admin", "admin@test.com")
OWNER = ("u1", "owner@test.com")
STRANGER = ("u2", "stranger@test.com")


def _save(api, who=ADMIN, **body):
    return api.put("/api/app-menu/finance", json=body, headers=_auth(*who))


class TestAppMenu:
    def test_admin_sets_a_section_everyone_who_opens_the_app_sees_it(self, api):
        r = _save(api, label=" Financial ", tab_ids=["cash-flow", "income-statement", "cash-flow"])
        assert r.status_code == 200, r.text
        assert r.json()["label"] == "Financial"
        assert [i["tab_id"] for i in r.json()["items"]] == ["cash-flow", "income-statement"]
        sections = api.get("/api/app-menu", headers=_auth(*OWNER)).json()["sections"]
        assert sections == [
            {
                "app_slug": "finance",
                "app_name": "Finance app",
                "label": "Financial",
                "items": [
                    {
                        "tab_id": "cash-flow",
                        "label": "Cash flow",
                        "path": "/app/cash",
                        "href": "/apps/view/finance?tab=cash-flow",
                    },
                    {
                        "tab_id": "income-statement",
                        "label": "Income statement",
                        "path": "/app/financials?lens=income",
                        "href": "/apps/view/finance?tab=income-statement",
                    },
                ],
                "covers": ["balance-sheet", "financials"],
                "more": [
                    {
                        "tab_id": "balance-sheet",
                        "label": "Balance sheet",
                        "path": "/app/financials?lens=balance",
                        "href": "/apps/view/finance?tab=balance-sheet",
                    },
                    {
                        "tab_id": "entities",
                        "label": "Entities",
                        "path": "/app/settings/entities",
                        "href": "/apps/view/finance?tab=entities",
                    },
                    {
                        "tab_id": "financials",
                        "label": "Financials",
                        "path": "/app/financials",
                        "href": "/apps/view/finance?tab=financials",
                    },
                    {
                        "tab_id": "home",
                        "label": "Home",
                        "path": "/app/",
                        "href": "/apps/view/finance?tab=home",
                    },
                ],
            }
        ]

    def test_covers_pages_at_an_item_path_but_not_others(self, api):
        _save(api, label="Financial", tab_ids=["cash-flow"])
        section = api.get("/api/app-menu", headers=_auth(*OWNER)).json()["sections"][0]
        assert section["covers"] == []
        _save(api, label="Financial", tab_ids=["financials"])
        section = api.get("/api/app-menu", headers=_auth(*OWNER)).json()["sections"][0]
        assert section["covers"] == ["income-statement", "balance-sheet"]

    def test_people_who_cannot_open_the_app_do_not_see_it(self, api):
        assert _save(api, label="Financial", tab_ids=["cash-flow"]).status_code == 200
        r = api.get("/api/app-menu", headers=_auth(*STRANGER))
        assert r.json() == {"sections": []}
        assert "Finance app" not in r.text

    def test_only_admins_change_the_menu(self, api):
        assert _save(api, who=OWNER, label="Financial", tab_ids=["cash-flow"]).status_code == 403
        assert api.delete("/api/app-menu/finance", headers=_auth(*OWNER)).status_code == 403
        assert api.store.rows == {}

    def test_pages_must_be_declared(self, api):
        r = _save(api, label="Financial", tab_ids=["cash-flow", "nope"])
        assert r.status_code == 422 and r.json()["detail"]["tab_ids"] == ["nope"]
        assert _save(api, label="   ", tab_ids=["cash-flow"]).status_code == 422
        assert _save(api, label="Financial", tab_ids=[]).status_code == 422
        assert api.store.rows == {}

    def test_pages_the_app_stopped_declaring_drop_out(self, api):
        api.store.upsert("finance", label="Financial", tab_ids=["gone"], position=0, updated_by="admin")
        assert api.get("/api/app-menu", headers=_auth(*OWNER)).json() == {"sections": []}

    def test_remove(self, api):
        _save(api, label="Financial", tab_ids=["cash-flow"])
        assert api.delete("/api/app-menu/finance", headers=_auth(*ADMIN)).status_code == 204
        assert api.delete("/api/app-menu/finance", headers=_auth(*ADMIN)).status_code == 404
        assert api.get("/api/app-menu", headers=_auth(*OWNER)).json() == {"sections": []}

    def test_switch_off_is_404(self, api, monkeypatch):
        monkeypatch.setattr("app.instance_config.get_agent_data_app_access_enabled", lambda: False)
        for r in (api.get("/api/app-menu", headers=_auth(*OWNER)), _save(api, label="F", tab_ids=["cash-flow"])):
            assert r.status_code == 404 and r.json()["detail"] == "agent_data_app_access_disabled"
