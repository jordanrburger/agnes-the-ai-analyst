import pytest

from app.api.access import google_group_display_name
from src.repositories import user_group_members_repo, user_groups_repo


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


class TestUsersSummary:
    def test_admin_gets_three_fields(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.instance_config.get_allowed_domains", lambda: ["example.com"])
        user_groups_repo().create(name="grp_legal@workspace.example.com", created_by="system:google-sync")
        user_groups_repo().create(name="custom-team", created_by="admin@test.com")

        resp = seeded_app["client"].get("/api/users/summary", headers=_auth(seeded_app["admin_token"]))

        assert resp.status_code == 200
        body = resp.json()
        assert set(body) == {"total", "allowed_domains", "google_synced_group_count"}
        assert body["total"] == 4
        assert body["allowed_domains"] == ["example.com"]
        assert body["google_synced_group_count"] == 1

    def test_non_admin_forbidden(self, seeded_app):
        resp = seeded_app["client"].get("/api/users/summary", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 403

    def test_not_captured_by_user_id_route(self, seeded_app):
        resp = seeded_app["client"].get("/api/users/summary", headers=_auth(seeded_app["admin_token"]))
        assert "email" not in resp.json()


class TestResetPasswordShape:
    def test_response_model_fields(self, seeded_app):
        resp = seeded_app["client"].post("/api/users/analyst1/reset-password", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        body = resp.json()
        assert set(body) == {"email", "reset_url", "email_sent"}
        assert body["email"] == "analyst@test.com"
        assert isinstance(body["reset_url"], str)
        assert isinstance(body["email_sent"], bool)

    def test_openapi_declares_response(self, shared_app):
        schema = shared_app.openapi()
        op = schema["paths"]["/api/users/{user_id}/reset-password"]["post"]
        ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        assert ref.endswith("/ResetPasswordResponse")


class TestGroupBriefDisplayName:
    def test_google_sync_custom_and_admin(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_GOOGLE_GROUP_PREFIX", "grp")
        google = user_groups_repo().create(name="grp_legal@workspace.example.com", created_by="system:google-sync")
        custom = user_groups_repo().create(name="data-team", created_by="admin@test.com")
        members = user_group_members_repo()
        members.add_member("admin1", google["id"], source="google_sync")
        members.add_member("admin1", custom["id"], source="admin")

        resp = seeded_app["client"].get("/api/users/admin1", headers=_auth(seeded_app["admin_token"]))

        assert resp.status_code == 200
        chips = {g["name"]: g for g in resp.json()["groups"]}
        assert chips["grp_legal@workspace.example.com"]["display_name"] == "Legal"
        assert chips["data-team"]["display_name"] == "data-team"
        assert chips["Admin"]["display_name"] == "Admin"


class TestGoogleGroupDisplayName:
    @pytest.mark.parametrize(
        ("name", "origin", "prefix", "expected"),
        [
            ("grp_legal@workspace.example.com", "google_sync", "grp", "Legal"),
            ("GRP-finance@workspace.example.com", "google_sync", "grp", "Finance"),
            ("grp@workspace.example.com", "google_sync", "grp", "Grp"),
            ("sales@workspace.example.com", "google_sync", "", "Sales"),
            ("data-team", "custom", "grp", "data-team"),
            ("Admin", "google_sync", "", "Admin"),
            ("Everyone", "google_sync", "", "Everyone"),
            ("Admin", "system", "", "Admin"),
        ],
    )
    def test_cases(self, monkeypatch, name, origin, prefix, expected):
        monkeypatch.setenv("AGNES_GOOGLE_GROUP_PREFIX", prefix)
        assert google_group_display_name(name, origin) == expected
