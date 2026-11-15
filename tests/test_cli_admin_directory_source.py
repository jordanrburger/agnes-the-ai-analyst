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
    "name": "workday",
    "kind": "hris:workday",
    "base_url": "https://wd5.workday.example",
    "tenant": "lumen",
    "username": "isu@lumen",
    "secret_set": True,
    "webhook_secret_set": False,
    "rank": 1,
    "row_count": 65,
    "unmatched": 0,
    "events_24h": {},
}


def test_add_sends_the_kind_in_full_and_reads_the_secret_from_standard_input(monkeypatch):
    seen = {}

    def post(path, **kwargs):
        seen["path"], seen["json"] = path, kwargs["json"]
        return Reply(201, CONFIG)

    monkeypatch.setattr("cli.commands.admin_directory_source.api_post", post)
    result = CliRunner().invoke(
        admin_directory_source_app,
        [
            "add",
            "workday",
            "--kind",
            "workday",
            "--base-url",
            "https://wd5.workday.example",
            "--tenant",
            "lumen",
            "--username",
            "isu@lumen",
            "--secret-stdin",
        ],
        input="isu-password\n",
    )
    assert result.exit_code == 0, result.output
    assert seen["path"] == "/api/admin/directory/sources"
    assert seen["json"]["kind"] == "hris:workday" and seen["json"]["secret"] == "isu-password"
    assert "isu-password" not in result.output and "secret set: yes" in result.output


def test_test_shows_the_vendors_words_and_the_permission_to_grant(monkeypatch):
    failed = {
        "name": "workday",
        "kind": "hris:workday",
        "ok": False,
        "people": [],
        "requests": 1,
        "error": {
            "code": "permission_missing",
            "message": "The task submitted is not authorized.",
            "missing_scope": "Worker Data",
        },
    }
    monkeypatch.setattr("cli.commands.admin_directory_source.api_post", lambda path, **kw: Reply(200, failed))
    result = CliRunner().invoke(admin_directory_source_app, ["test", "workday"])
    assert result.exit_code == 1
    assert "The task submitted is not authorized." in result.output and "Grant: Worker Data" in result.output


def test_sweep_and_token_print_their_answers(monkeypatch):
    def post(path, **kwargs):
        if path.endswith("/sweep"):
            return Reply(
                200,
                {
                    "read": 65,
                    "created": 65,
                    "updated": 65,
                    "unchanged": 0,
                    "gone": 0,
                    "unmatched": 2,
                    "failed": 0,
                    "message": None,
                    "missing_scope": None,
                },
            )
        return Reply(
            201,
            {"scim_endpoint": "https://a.example/scim/v2", "expires_at": "2027-01-01T00:00:00Z", "token": "tok-123"},
        )

    monkeypatch.setattr("cli.commands.admin_directory_source.api_post", post)
    swept = CliRunner().invoke(admin_directory_source_app, ["sweep", "workday"])
    assert swept.exit_code == 0 and "read 65" in swept.output and "unmatched 2" in swept.output
    issued = CliRunner().invoke(admin_directory_source_app, ["token", "idp"])
    assert issued.exit_code == 0 and issued.output.strip().endswith("tok-123")


def test_webhook_commands_print_their_answers(monkeypatch):
    seen = []

    def post(path, **kwargs):
        seen.append((path, kwargs.get("json")))
        if path.endswith("/ping"):
            return Reply(200, {"is_delivered": True, "status_code": 202})
        if path.endswith("/redeliver"):
            return Reply(200, {"total": 4})
        return Reply(200, {"rotated": True})

    monkeypatch.setattr("cli.commands.admin_directory_source.api_post", post)
    for args, expected in (
        (["webhook", "rotate", "p"], "rotated"),
        (["webhook", "ping", "p"], "delivered"),
        (["webhook", "redeliver", "p", "--since", "2026-11-01T00:00:00Z"], "4 events"),
    ):
        result = CliRunner().invoke(admin_directory_source_app, args)
        assert result.exit_code == 0 and expected in result.output
    assert seen[-1] == ("/api/admin/directory/sources/p/webhook/redeliver", {"since": "2026-11-01T00:00:00Z"})
