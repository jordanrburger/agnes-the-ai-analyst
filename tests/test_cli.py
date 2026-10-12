"""Tests for CLI commands."""

import json
import re

import httpx
import pytest
from unittest.mock import patch, MagicMock

from tests._cli import CliRunner
from cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path / "local"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-for-cli-tests")
    (tmp_path / "config").mkdir()
    (tmp_path / "local").mkdir()
    (tmp_path / "data").mkdir()
    yield tmp_path


class TestCLIHelp:
    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            pytest.param([], "AI Harness CLI", id="main"),
            pytest.param(["auth"], "login", id="auth"),
            pytest.param(["pull"], "--dry-run", id="pull"),
            pytest.param(["push"], "--transcript", id="push"),
            pytest.param(["init"], "--server-url", id="init"),
            pytest.param(["query"], "--scope", id="query"),
            pytest.param(["admin"], "list-users", id="admin"),
            pytest.param(["admin", "metadata-show"], "TABLE_ID", id="admin_metadata"),
            pytest.param(["diagnose"], "--symptom", id="diagnose"),
            pytest.param(["skills"], "Display a skill's content", id="skills"),
        ],
    )
    def test_help_renders_through_the_main_app(self, argv, expected):
        result = runner.invoke(app, [*argv, "--help"], env={"COLUMNS": "200"})
        assert result.exit_code == 0
        assert expected in re.sub(r"\x1b\[[0-9;]*m", "", result.output)


class TestAuth:
    def test_login_with_mock_server(self, tmp_config, monkeypatch):
        """Test login against a real FastAPI test server."""
        from src.db import get_system_db
        from src.repositories.users import UserRepository

        from argon2 import PasswordHasher

        conn = get_system_db()
        repo = UserRepository(conn)
        repo.create(id="u1", email="test@acme.com", name="Test", password_hash=PasswordHasher().hash("testpass"))
        conn.close()

        from fastapi.testclient import TestClient
        from app.main import create_app

        test_app = create_app()

        client = TestClient(test_app)
        monkeypatch.setenv("AGNES_SERVER", str(client.base_url))
        monkeypatch.setattr(httpx, "get", client.get)

        resp = client.post("/auth/token", json={"email": "test@acme.com", "password": "testpass"})
        assert resp.status_code == 200
        token = resp.json()["access_token"]

        from cli.config import save_token

        save_token(token, "test@acme.com", "analyst")

        result = runner.invoke(app, ["auth", "whoami", "--json"])
        assert result.exit_code == 0
        body = json.loads(result.stdout)
        assert body["source"] == "server"
        assert body["email"] == "test@acme.com"


class TestCatalogMetrics:
    def test_show_metric_prints_notes(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "id": "sales_revenue/new_arr",
            "name": "new_arr",
            "notes": [
                "Includes only companies in their FIRST month of revenue",
                "Has pre-built sql_variant(s) `by_company` - retrieve via --json",
            ],
        }
        with patch("cli.commands.catalog.api_get", return_value=mock_resp):
            result = runner.invoke(app, ["catalog", "--metrics", "--show", "sales_revenue/new_arr"])
        assert result.exit_code == 0
        assert "Notes:" in result.output
        assert "Has pre-built sql_variant(s) `by_company` - retrieve via --json" in result.output

    def test_show_metric_omits_notes_when_absent(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"id": "finance/mrr", "name": "mrr"}
        with patch("cli.commands.catalog.api_get", return_value=mock_resp):
            result = runner.invoke(app, ["catalog", "--metrics", "--show", "finance/mrr"])
        assert result.exit_code == 0
        assert "Notes:" not in result.output

    def test_show_metric_human_output_never_prints_sql_variants(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "id": "sales_revenue/new_arr",
            "name": "new_arr",
            "sql_variants": '{"by_company": "SELECT 1"}',
        }
        with patch("cli.commands.catalog.api_get", return_value=mock_resp):
            result = runner.invoke(app, ["catalog", "--metrics", "--show", "sales_revenue/new_arr"])
        assert result.exit_code == 0
        assert "sql_variants" not in result.output.lower()
