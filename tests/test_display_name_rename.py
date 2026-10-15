from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from cli.main import app as cli_app
from src.repositories import users_repo
from tests._cli import CliRunner

runner = CliRunner()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


def _patch_self(seeded_app, name, token_key="analyst_token"):
    return seeded_app["client"].patch("/api/me/display-name", json={"name": name}, headers=_auth(seeded_app[token_key]))


def _patch_user(seeded_app, user_id, name, token_key="admin_token"):
    return seeded_app["client"].patch(
        f"/api/users/{user_id}", json={"name": name}, headers=_auth(seeded_app[token_key])
    )


class TestSelfServiceEndpoint:
    def test_surrounding_whitespace_is_trimmed(self, seeded_app):
        r = _patch_self(seeded_app, "  Alex Doe  ")
        assert r.status_code == 200, r.text
        assert r.json()["name"] == "Alex Doe"
        assert users_repo().get_by_id("analyst1")["name"] == "Alex Doe"

    @pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
    def test_blank_name_is_refused_and_leaves_the_name_alone(self, seeded_app, blank):
        r = _patch_self(seeded_app, blank)
        assert r.status_code == 422
        assert r.json()["detail"] == "Display name cannot be empty"
        assert users_repo().get_by_id("analyst1")["name"] == "Analyst"

    def test_padding_does_not_count_towards_the_limit(self, seeded_app):
        r = _patch_self(seeded_app, " " + "x" * 120 + " ")
        assert r.status_code == 200, r.text
        assert users_repo().get_by_id("analyst1")["name"] == "x" * 120

    def test_name_longer_than_the_limit_is_refused(self, seeded_app):
        r = _patch_self(seeded_app, "x" * 121)
        assert r.status_code == 422
        assert r.json()["detail"] == "Display name cannot be longer than 120 characters"
        assert users_repo().get_by_id("analyst1")["name"] == "Analyst"


class TestAdminEndpoint:
    def test_surrounding_whitespace_is_trimmed(self, seeded_app):
        r = _patch_user(seeded_app, "analyst1", "  Alex Doe  ")
        assert r.status_code == 200, r.text
        assert r.json()["name"] == "Alex Doe"
        assert users_repo().get_by_id("analyst1")["name"] == "Alex Doe"

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_blank_name_is_refused_and_leaves_the_name_alone(self, seeded_app, blank):
        r = _patch_user(seeded_app, "analyst1", blank)
        assert r.status_code == 422
        assert r.json()["detail"] == "Display name cannot be empty"
        assert users_repo().get_by_id("analyst1")["name"] == "Analyst"

    def test_name_longer_than_the_limit_is_refused(self, seeded_app):
        r = _patch_user(seeded_app, "analyst1", "x" * 121)
        assert r.status_code == 422
        assert r.json()["detail"] == "Display name cannot be longer than 120 characters"
        assert users_repo().get_by_id("analyst1")["name"] == "Analyst"

    def test_name_at_the_limit_is_accepted(self, seeded_app):
        r = _patch_user(seeded_app, "analyst1", "x" * 120)
        assert r.status_code == 200, r.text
        assert users_repo().get_by_id("analyst1")["name"] == "x" * 120

    def test_omitting_the_name_leaves_it_alone(self, seeded_app):
        r = seeded_app["client"].patch(
            "/api/users/analyst1", json={"active": True}, headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 200, r.text
        assert users_repo().get_by_id("analyst1")["name"] == "Analyst"

    def test_non_admin_cannot_rename_another_account(self, seeded_app):
        r = _patch_user(seeded_app, "viewer1", "Renamed", token_key="analyst_token")
        assert r.status_code == 403
        assert users_repo().get_by_id("viewer1")["name"] == "Viewer"


class TestAdminSetNameCommand:
    @pytest.fixture(autouse=True)
    def _config(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
        monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
        (tmp_path / "config").mkdir()

    def test_resolves_an_email_to_the_user_id(self):
        users = [{"id": "u-1", "email": "alex@example.com"}, {"id": "u-2", "email": "sam@example.com"}]
        saved = {"id": "u-2", "email": "sam@example.com", "name": "Sam Roe"}
        with (
            patch("cli.commands.admin.api_get", return_value=_resp(200, users)) as lookup,
            patch("cli.commands.admin.api_patch", return_value=_resp(200, saved)) as api,
        ):
            result = runner.invoke(cli_app, ["admin", "set-name", "sam@example.com", "Sam Roe"])
        assert result.exit_code == 0, result.output
        lookup.assert_called_once_with("/api/users", params={"search": "sam@example.com"})
        api.assert_called_once_with("/api/users/u-2", json={"name": "Sam Roe"})


class TestAdminUserDetailPage:
    def _page(self, seeded_app, user_id: str) -> str:
        r = seeded_app["client"].get(f"/_legacy/admin/users/{user_id}", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200, r.status_code
        return r.text

    def test_editor_saves_through_the_admin_user_endpoint(self, seeded_app):
        html = self._page(seeded_app, "analyst1")
        assert 'method: "PATCH"' in html
        assert "JSON.stringify({ name })" in html

    def test_editor_reports_a_network_failure_and_ignores_a_second_save_in_flight(self, seeded_app):
        html = self._page(seeded_app, "analyst1")
        assert "Rename failed: network error" in html
        assert "if (nameSaveBtn.disabled) return;" in html
