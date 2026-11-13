from __future__ import annotations

import json

from cli.commands.admin_directory import admin_directory_app
from cli.commands.admin_directory_sync import admin_directory_sync_app
from tests._cli import CliRunner


class Reply:
    def __init__(self, status: int, body: dict):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


def _source(name, kind="import", rows=1, at="2026-11-01T00:00:00Z"):
    return {
        "source": name,
        "kind": kind,
        "generated_at": at,
        "imported_at": at,
        "row_count": rows,
        "matched_count": rows,
        "unmatched_count": 0,
    }


def test_an_empty_file_prints_the_servers_message_and_fails(tmp_path, monkeypatch):
    sent = {}
    message = "No row names a person with an email. To remove the source on purpose, use: agnes admin directory remove-source hr"

    def put(path, **kwargs):
        sent.update(kwargs["json"])
        return Reply(409, {"detail": {"error": "directory_import_empty", "message": message}})

    monkeypatch.setattr("cli.commands.admin_directory.api_put", put)
    empty = tmp_path / "empty.csv"
    empty.write_text("email,unit\n")

    result = CliRunner().invoke(admin_directory_app, ["import", str(empty), "--source", "hr"])

    assert result.exit_code == 1
    assert sent["rows"] == []
    assert message in result.output
    assert "directory_import_empty'" not in result.output


def test_dry_run_sends_the_flag_and_prints_who_would_leave(tmp_path, monkeypatch):
    sent = {}

    def put(path, **kwargs):
        sent.update(kwargs["json"])
        return Reply(
            200,
            {
                "source": "hr",
                "dry_run": True,
                "would_add": 1,
                "would_remove": 1,
                "would_keep": 2,
                "unmatched_count": 0,
                "would_add_emails": ["new@x.com"],
                "would_add_truncated": False,
                "would_remove_emails": ["dan@x.com"],
                "would_remove_truncated": False,
            },
        )

    monkeypatch.setattr("cli.commands.admin_directory.api_put", put)
    file = tmp_path / "rows.json"
    file.write_text(json.dumps([{"email": "a@x.com"}]))

    result = CliRunner().invoke(admin_directory_app, ["import", str(file), "--source", "hr", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert sent["dry_run"] is True
    assert "remove 1 person" in result.output
    assert "dan@x.com" in result.output


def test_a_real_import_prints_added_removed_and_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "cli.commands.admin_directory.api_put",
        lambda path, **kw: Reply(
            200,
            {
                **_source("hr", rows=3),
                "unmatched_emails": [],
                "added_count": 1,
                "kept_count": 2,
                "removed_count": 1,
                "removed_emails": ["dan@x.com"],
            },
        ),
    )
    file = tmp_path / "rows.json"
    file.write_text(json.dumps([{"email": "a@x.com"}]))

    result = CliRunner().invoke(admin_directory_app, ["import", str(file), "--source", "hr"])

    assert result.exit_code == 0, result.output
    assert "1 person added, 1 person removed, 2 people kept" in result.output
    assert "removed: dan@x.com" in result.output


def test_sources_lists_every_row_in_precedence_with_the_webs_wording(monkeypatch):
    sources = {"sources": [_source("hr", rows=1), _source("admin", "admin", rows=2)]}
    providers = {
        "providers": [
            {
                "label": "Okta",
                "source": "sync:okta",
                "configured": True,
                "missing_scope": None,
                "last_run_at": None,
                "counts": {"people": 1},
            },
            {
                "label": "Google Workspace",
                "source": "sync:google",
                "configured": False,
                "missing_scope": None,
                "last_run_at": None,
                "counts": {"people": 0},
            },
        ]
    }
    monkeypatch.setattr(
        "cli.commands.admin_directory.api_get",
        lambda path, **kw: Reply(200, providers if path.endswith("/sync") else sources),
    )

    result = CliRunner().invoke(admin_directory_app, ["sources"])

    lines = result.output.splitlines()
    assert result.exit_code == 0, result.output
    assert lines[0].startswith("1. Admin edits")
    assert "2 people" in lines[0]
    assert lines[1].startswith("2. hr") and "1 person," in lines[1]
    assert lines[2].startswith("3. Okta sync")
    assert lines[3] == "-. Google Workspace sync (sync:google): Not connected"


def test_remove_source_asks_unless_yes(monkeypatch):
    calls = []

    def delete(path, **kw):
        calls.append(path)
        return Reply(
            200, {"source": "lms", "removed_count": 1, "removed_emails": ["a@x.com"], "removed_truncated": False}
        )

    monkeypatch.setattr("cli.commands.admin_directory.api_delete", delete)

    declined = CliRunner().invoke(admin_directory_app, ["remove-source", "lms"], input="n\n")
    assert declined.exit_code == 1 and calls == []

    done = CliRunner().invoke(admin_directory_app, ["remove-source", "lms", "--yes"])
    assert done.exit_code == 0, done.output
    assert calls == ["/api/admin/directory/sources/lms"]
    assert "1 person left the directory" in done.output


def test_sync_run_prints_the_next_step_and_sends_the_email(monkeypatch):
    sent = {}

    def post(path, **kwargs):
        sent.update(kwargs["json"])
        row = {
            "skipped": True,
            "read": 0,
            "updated": 0,
            "unchanged": 0,
            "gone": 0,
            "failed": 0,
            "not_eligible": 0,
            "remaining": 0,
            "blocked": 0,
            "recently_read": 0,
            "missing_scope": None,
        }
        return Reply(
            200,
            {
                "providers": [
                    {**row, "provider": "okta", "message": "Okta is not connected. Connect its group source."}
                ],
                "timed_out": False,
            },
        )

    monkeypatch.setattr("cli.commands.admin_directory_sync.api_post", post)

    result = CliRunner().invoke(admin_directory_sync_app, ["run", "--email", "a@x.com"])

    assert result.exit_code == 0, result.output
    assert sent["email"] == "a@x.com"
    assert "Connect its group source" in result.output


def _blocked_reply(remaining: int):
    row = {
        "provider": "okta",
        "skipped": False,
        "read": 1,
        "updated": 0,
        "unchanged": 0,
        "gone": 0,
        "failed": 1,
        "not_eligible": 0,
        "remaining": remaining,
        "blocked": 1,
        "recently_read": 0,
        "missing_scope": "okta.users.read",
        "message": "1 could not be read until okta.users.read is granted in the provider.",
    }
    return Reply(200, {"providers": [row], "timed_out": False})


def test_sync_run_with_only_blocked_people_says_what_to_grant_and_not_to_run_again(monkeypatch):
    for remaining in (0, 1):
        monkeypatch.setattr(
            "cli.commands.admin_directory_sync.api_post", lambda path, _r=remaining, **kwargs: _blocked_reply(_r)
        )
        result = CliRunner().invoke(admin_directory_sync_app, ["run"])
        assert result.exit_code == 0, result.output
        assert "okta.users.read" in result.output
        assert "Run it again" not in result.output


def test_sync_run_still_says_to_run_again_when_people_are_due(monkeypatch):
    reply = _blocked_reply(3)
    reply.json()["providers"][0].update(updated=2, failed=0, blocked=0, missing_scope=None, message=None)
    monkeypatch.setattr("cli.commands.admin_directory_sync.api_post", lambda path, **kwargs: reply)
    result = CliRunner().invoke(admin_directory_sync_app, ["run"])
    assert "Run it again to continue." in result.output
