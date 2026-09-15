"""agnes library — the façade over the same server model (spec §5.1)."""

import json

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()

_SAMPLE_BODY = {
    "generated_for": {"account_id": "u1", "instance_id": "i1", "credential": "stack_pat"},
    "definitions": {"semantic_models": 0, "metrics": 0, "glossary_terms": 0, "browse_path": "/semantic-layer"},
    "counts": {"knowledge": 1, "capabilities": 0, "in_stack": 1},
    "tabs": [
        {
            "key": "knowledge",
            "label": "Knowledge",
            "sections": [
                {
                    "key": "data_package",
                    "label": "Data packages",
                    "lede": "",
                    "total": 1,
                    "rows": [
                        {
                            "key": "data_package:crm",
                            "kind": "data_package",
                            "id": "crm",
                            "name": "CRM",
                            "description": "",
                            "backing": {"service": "stack", "type": "data_package"},
                            "owner": {"kind": "workspace", "label": "Your workspace", "name": None, "is_me": False},
                            "sharing": {"kind": "everyone", "label": "Everyone"},
                            "access": {
                                "member": True,
                                "requirement": "required",
                                "label": "Your agents use this",
                                "actions": {
                                    "add": {"available": False, "reason": "already_member", "label": None},
                                    "remove": {
                                        "available": False,
                                        "reason": "required_by_admin",
                                        "label": "Required by your admin",
                                    },
                                },
                            },
                            "detail_path": "/library/crm",
                        }
                    ],
                }
            ],
        }
    ],
    "next_cursor": None,
}


def test_list_json_is_the_server_body_verbatim(monkeypatch):
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **params: _SAMPLE_BODY)
    result = runner.invoke(app, ["library", "list", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == _SAMPLE_BODY


def test_list_passes_every_filter_through(monkeypatch):
    seen = {}

    def _fake(path, **params):
        seen.update({"path": path, **params})
        return {
            "tabs": [],
            "counts": {},
            "definitions": {},
            "next_cursor": None,
            "generated_for": {"account_id": "", "instance_id": "", "credential": "session"},
        }

    monkeypatch.setattr("cli.commands.library.api_get_json", _fake)
    runner.invoke(
        app,
        [
            "library",
            "list",
            "--tab",
            "capabilities",
            "--section",
            "plugin",
            "--query",
            "sales",
            "--filter",
            "not_added",
            "--sort",
            "name_asc",
            "--in-stack",
            "--limit",
            "5",
            "--json",
        ],
    )
    assert seen["path"] == "/api/library"
    assert seen["tab"] == "capabilities" and seen["section"] == "plugin"
    assert seen["query"] == "sales" and seen["filter"] == ["not_added"]
    assert seen["sort"] == "name_asc" and seen["in_stack"] is True and seen["limit"] == 5


def test_human_output_names_the_sections_and_counts(monkeypatch):
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **params: _SAMPLE_BODY)
    result = runner.invoke(app, ["library", "list"])
    assert result.exit_code == 0
    assert "Data packages" in result.stdout
    assert "CRM" in result.stdout
    assert "Your agents use this" in result.stdout


def test_cursor_is_passed_through_when_given(monkeypatch):
    seen = {}

    def _fake(path, **params):
        seen.update(params)
        return {
            "tabs": [],
            "counts": {},
            "definitions": {},
            "next_cursor": None,
            "generated_for": {"account_id": "", "instance_id": "", "credential": "session"},
        }

    monkeypatch.setattr("cli.commands.library.api_get_json", _fake)
    runner.invoke(app, ["library", "list", "--cursor", "abc123", "--json"])
    assert seen["cursor"] == "abc123"


def test_typed_error_under_json_is_error_message_shape(monkeypatch):
    from cli.v2_client import V2ClientError

    def _boom(path, **params):
        raise V2ClientError(status_code=400, body={"error": "invalid_query", "message": "unsupported_tab:bogus"})

    monkeypatch.setattr("cli.commands.library.api_get_json", _boom)
    result = runner.invoke(app, ["library", "list", "--tab", "bogus", "--json"])
    assert result.exit_code == 1
    body = json.loads(result.stdout)
    assert body == {"error": "invalid_query", "message": "unsupported_tab:bogus"}


def test_next_cursor_hint_printed_on_stderr(monkeypatch):
    body = dict(_SAMPLE_BODY, next_cursor="o:2")
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **params: body)
    result = runner.invoke(app, ["library", "list"])
    assert "agnes library list --cursor o:2" in result.output
