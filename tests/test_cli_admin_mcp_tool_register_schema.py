from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
    "required": ["query"],
}
EMPTY_SCHEMA = {"type": "object", "properties": {}}


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = ""
    return r


def _register(extra):
    posted: list[dict] = []

    def fake_post(path, json=None, **kwargs):
        posted.append(json)
        return _resp(201, {"tool_id": json["tool_id"]})

    with patch("cli.commands.admin_mcp.api_post", side_effect=fake_post):
        result = runner.invoke(
            app,
            [
                "admin",
                "mcp",
                "tool",
                "register",
                "--source",
                "src_1",
                "--original-name",
                "search_docs",
                "--exposed-name",
                "docs_search",
                "--mode",
                "passthrough",
                *extra,
            ],
        )
    return result, posted


def _bridge(seeded_app):
    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['admin_token']}"}

    def post(path, json=None, **kwargs):
        return client.post(path, json=json, headers=headers)

    def get(path, params=None, **kwargs):
        return client.get(path, params=params, headers=headers)

    return post, get, client, headers


def test_input_schema_reaches_the_stored_tool(seeded_app):
    pytest.importorskip("mcp", reason="mcp SDK not installed")
    post, get, client, headers = _bridge(seeded_app)
    created = client.post(
        "/api/admin/mcp-sources",
        headers=headers,
        json={"name": "docs_upstream", "transport": "http", "url": "https://up.example.com/mcp"},
    )
    assert created.status_code == 201, created.text
    with (
        patch("cli.commands.admin_mcp.api_post", side_effect=post),
        patch("cli.commands.admin_mcp.api_get", side_effect=get),
    ):
        result = runner.invoke(
            app,
            [
                "admin",
                "mcp",
                "tool",
                "register",
                "--source",
                "docs_upstream",
                "--original-name",
                "search_docs",
                "--exposed-name",
                "docs_search",
                "--mode",
                "passthrough",
                "--input-schema",
                json.dumps(SCHEMA),
            ],
        )
    assert result.exit_code == 0, result.output
    source_id = created.json()["id"]
    stored = client.get(f"/api/admin/mcp-tools/{source_id}.docs_search", headers=headers)
    assert stored.status_code == 200, stored.text
    assert stored.json()["input_schema"] == SCHEMA


def test_input_schema_from_file(tmp_path):
    schema_file = tmp_path / "schema.json"
    schema_file.write_text(json.dumps(SCHEMA))
    result, posted = _register(["--input-schema", f"@{schema_file}"])
    assert result.exit_code == 0, result.output
    assert posted[0]["input_schema"] == SCHEMA


def test_zero_argument_schema_is_sent_and_missing_schema_is_not():
    result, posted = _register(["--input-schema", json.dumps(EMPTY_SCHEMA)])
    assert result.exit_code == 0, result.output
    assert posted[0]["input_schema"] == EMPTY_SCHEMA

    result, posted = _register([])
    assert result.exit_code == 0, result.output
    assert "input_schema" not in posted[0]


@pytest.mark.parametrize(
    "value",
    [
        "{not json",
        "[1, 2]",
        '"text"',
        "@/nonexistent/schema.json",
        '{"required": 5}',
        '{"properties": {"q": {}}, "required": ["missing"]}',
        '{"properties": {"__forward": {"type": "string"}}}',
    ],
)
def test_malformed_input_schema_is_refused_before_any_request(value):
    result, posted = _register(["--input-schema", value])
    assert result.exit_code == 2
    assert posted == []
    assert "--input-schema" in result.output
    assert "No such option" not in result.output


def test_input_schema_file_that_is_not_utf8_is_refused(tmp_path):
    schema_file = tmp_path / "schema.json"
    schema_file.write_bytes(b"\xff\xfe{")
    result, posted = _register(["--input-schema", f"@{schema_file}"])
    assert result.exit_code == 2
    assert posted == []
    assert "--input-schema" in result.output


def test_naming_and_mutating_are_unchanged_by_a_schema():
    result, posted = _register(["--input-schema", json.dumps(SCHEMA), "--mutating", "--pii-fields", "email"])
    assert result.exit_code == 0, result.output
    body = posted[0]
    assert body["tool_id"] == "src_1.docs_search"
    assert body["exposed_name"] == "docs_search"
    assert body["original_name"] == "search_docs"
    assert body["mutating"] is True
    assert body["pii_fields"] == ["email"]
    assert body["enabled"] is True


def _source_add(name):
    posted: list[dict] = []

    def fake_post(path, json=None, **kwargs):
        posted.append(json)
        return _resp(201, {"id": "src_new"})

    with patch("cli.commands.admin_mcp.api_post", side_effect=fake_post):
        result = runner.invoke(
            app, ["admin", "mcp", "source", "add", name, "--transport", "http", "--url", "https://up.example.com/mcp"]
        )
    return result, posted


@pytest.mark.parametrize("name", ["crm-internal", "1crm", "a" * 65, "crm internal"])
def test_source_add_refuses_a_name_the_server_refuses(name):
    result, posted = _source_add(name)
    assert result.exit_code == 2
    assert posted == []
    assert "safe SQL identifier" in result.output


@pytest.mark.parametrize("name", ["crm_internal", "_crm", "a" * 64, " crm_internal "])
def test_source_add_accepts_a_name_the_server_accepts(name):
    result, posted = _source_add(name)
    assert result.exit_code == 0, result.output
    assert posted[0]["name"] == name


def test_source_add_help_example_is_a_valid_name():
    result = runner.invoke(app, ["admin", "mcp", "source", "add", "--help"], env={"COLUMNS": "200"})
    assert result.exit_code == 0
    assert "crm-internal" not in result.output
    assert "crm_internal" in result.output
