from __future__ import annotations

import json

from cli.commands.admin_directory_source import admin_directory_source_app
from tests._cli import CliRunner


class Reply:
    def __init__(self, status: int, body: dict):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


CONFIG = {
    "name": "idp",
    "kind": "scim",
    "rank": 1,
    "row_count": 65,
    "unmatched": 0,
    "last_event_at": None,
    "scim_users": 65,
    "scim_endpoint": "https://a.example/scim/v2",
}


def test_add_sends_the_scim_kind_and_prints_the_endpoint(monkeypatch):
    seen = {}

    def post(path, **kwargs):
        seen["path"], seen["json"] = path, kwargs["json"]
        return Reply(201, CONFIG)

    monkeypatch.setattr("cli.commands.admin_directory_source.api_post", post)
    result = CliRunner().invoke(admin_directory_source_app, ["add", "idp", "--rank", "1"])
    assert result.exit_code == 0, result.output
    assert seen["path"] == "/api/admin/directory/sources"
    assert seen["json"] == {"name": "idp", "kind": "scim", "rank": 1}
    assert "SCIM endpoint: https://a.example/scim/v2" in result.output


def test_show_update_and_token_print_their_answers(monkeypatch):
    seen = []

    def patch(path, **kwargs):
        seen.append((path, kwargs["json"]))
        return Reply(200, {})

    monkeypatch.setattr("cli.commands.admin_directory_source.api_get", lambda path, **kw: Reply(200, CONFIG))
    monkeypatch.setattr("cli.commands.admin_directory_source.api_patch", patch)
    monkeypatch.setattr(
        "cli.commands.admin_directory_source.api_post",
        lambda path, **kw: Reply(
            201,
            {"scim_endpoint": "https://a.example/scim/v2", "expires_at": "2027-01-01T00:00:00Z", "token": "tok-123"},
        ),
    )
    shown = CliRunner().invoke(admin_directory_source_app, ["show", "idp"])
    assert shown.exit_code == 0 and "65 users" in shown.output and "last push: never" in shown.output
    moved = CliRunner().invoke(admin_directory_source_app, ["update", "idp", "--rank", "2"])
    assert moved.exit_code == 0 and seen == [("/api/admin/directory/sources/idp", {"rank": 2})]
    issued = CliRunner().invoke(admin_directory_source_app, ["token", "idp"])
    assert issued.exit_code == 0 and issued.output.strip().endswith("tok-123")


def test_update_sets_held_fields_and_none_clears_them(monkeypatch):
    seen = []
    monkeypatch.setattr(
        "cli.commands.admin_directory_source.api_patch",
        lambda path, **kw: seen.append((path, kw["json"])) or Reply(200, {}),
    )
    first = CliRunner().invoke(admin_directory_source_app, ["update", "sync:okta", "--held-empty", "title,unit"])
    second = CliRunner().invoke(admin_directory_source_app, ["update", "hr", "--held-empty", "none"])
    assert first.exit_code == 0 and second.exit_code == 0
    assert seen == [
        ("/api/admin/directory/sources/sync%3Aokta", {"held_empty": ["title", "unit"]}),
        ("/api/admin/directory/sources/hr", {"held_empty": []}),
    ]
    assert CliRunner().invoke(admin_directory_source_app, ["update", "hr"]).exit_code == 1
    assert CliRunner().invoke(admin_directory_source_app, ["update", "hr", "--held-empty", "salary"]).exit_code == 1
