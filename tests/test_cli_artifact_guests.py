from __future__ import annotations

from typer.testing import CliRunner

from cli.commands import artifact_guest

_GUEST = {
    "id": "agu_1",
    "name": "Ada",
    "email": "ada@example.org",
    "role": "read",
    "status": "live",
    "invited_by": {"id": "u1", "name": "Olga"},
    "expires_at": "2026-12-13T10:00:00+00:00",
    "last_sign_in_at": None,
}


class _Response:
    def __init__(self, body: dict | None, status_code: int = 200):
        self._body = body
        self.status_code = status_code

    def json(self):
        return self._body


def _fake(monkeypatch):
    calls: list[tuple[str, str, dict]] = []

    def record(method: str, status: int, body: dict | None):
        def call(url, **kwargs):
            calls.append((method, url, kwargs))
            return _Response(body, status)

        return call

    monkeypatch.setattr("cli.commands.artifact._resolve_ref", lambda ctx, value: value)
    monkeypatch.setattr(
        artifact_guest,
        "api_get",
        record("GET", 200, {"data": [_GUEST], "has_more": False, "next_cursor": None, "invite_unavailable": None}),
    )
    monkeypatch.setattr(artifact_guest, "api_post", record("POST", 201, _GUEST))
    monkeypatch.setattr(artifact_guest, "api_patch", record("PATCH", 200, {**_GUEST, "role": "contribute"}))
    monkeypatch.setattr(artifact_guest, "api_delete", record("DELETE", 204, None))
    return calls


def test_invite_sends_the_route_body_with_a_commenter_role_and_an_end_date(monkeypatch):
    calls = _fake(monkeypatch)
    result = CliRunner().invoke(
        artifact_guest.guests_app,
        ["invite", "art1", "ada@example.org", "--name", "Ada", "--role", "commenter", "--days", "14"],
    )
    assert result.exit_code == 0, result.output
    method, url, kwargs = calls[-1]
    assert (method, url) == ("POST", "/api/artifacts/art1/guests")
    assert kwargs["json"]["role"] == "contribute"
    assert kwargs["json"] == {"email": "ada@example.org", "name": "Ada", "role": "contribute", "days": 14}
    assert "Invited" in result.output


def test_role_and_remove_find_the_guest_by_email_and_call_its_route(monkeypatch):
    calls = _fake(monkeypatch)
    role = CliRunner().invoke(artifact_guest.guests_app, ["role", "art1", "ADA@example.org", "commenter"])
    assert role.exit_code == 0, role.output
    assert ("PATCH", "/api/artifacts/art1/guests/agu_1") == calls[-1][:2]
    assert calls[-1][2]["json"] == {"role": "contribute"}
    removed = CliRunner().invoke(artifact_guest.guests_app, ["remove", "art1", "ada@example.org", "--yes"])
    assert removed.exit_code == 0, removed.output
    assert ("DELETE", "/api/artifacts/art1/guests/agu_1") == calls[-1][:2]


def test_extend_without_a_date_and_an_unknown_role_are_refused_before_any_call(monkeypatch):
    calls = _fake(monkeypatch)
    assert CliRunner().invoke(artifact_guest.guests_app, ["extend", "art1", "agu_1"]).exit_code == 2
    assert CliRunner().invoke(artifact_guest.guests_app, ["role", "art1", "agu_1", "editor"]).exit_code == 2
    assert calls == []


def test_list_says_its_rows_come_from_the_server(monkeypatch):
    _fake(monkeypatch)
    result = CliRunner().invoke(artifact_guest.guests_app, ["list", "art1"])
    assert result.exit_code == 0, result.output
    assert "agu_1" in result.output
    assert result.output.strip().splitlines()[-1] == "source: server"


def test_extend_asks_the_server_to_add_days(monkeypatch):
    calls = _fake(monkeypatch)
    result = CliRunner().invoke(artifact_guest.guests_app, ["extend", "art1", "agu_1", "--days", "30"])
    assert result.exit_code == 0, result.output
    assert calls[-1][:2] == ("PATCH", "/api/artifacts/art1/guests/agu_1")
    assert calls[-1][2]["json"] == {"extend_days": 30}


def test_reads_names_guest_and_member_readers_instead_of_anonymous(monkeypatch):
    from cli.commands import artifact as artifact_cmd

    body = {
        "summary": {"total": 3, "unique_readers": 2},
        "readers": [
            {
                "guest_id": "agu_1",
                "user_id": None,
                "anonymous": False,
                "opens": 1,
                "kind": "guest",
                "name": "Ada (guest)",
                "email": "ada@example.org",
            },
            {
                "guest_id": None,
                "user_id": "u1",
                "anonymous": False,
                "opens": 1,
                "kind": "member",
                "name": "Olga",
                "email": "olga@example.org",
            },
        ],
        "recent": [
            {
                "read_at": "2026-11-14T08:00:00+00:00",
                "version_number": 1,
                "guest_id": "agu_1",
                "user_id": None,
                "source": "reader",
            },
            {
                "read_at": "2026-11-14T08:01:00+00:00",
                "version_number": 1,
                "guest_id": None,
                "user_id": "u1",
                "source": "reader",
            },
            {
                "read_at": "2026-11-14T08:02:00+00:00",
                "version_number": 1,
                "guest_id": None,
                "user_id": None,
                "source": "reader",
            },
        ],
    }
    monkeypatch.setattr("cli.commands.artifact._resolve_ref", lambda ctx, value: value)
    monkeypatch.setattr(artifact_cmd, "api_get", lambda url, **kwargs: _Response(body))
    result = CliRunner().invoke(artifact_cmd.artifact_app, ["reads", "art1"])
    assert result.exit_code == 0, result.output
    lines = [line for line in result.output.splitlines() if line.startswith("  ")]
    assert lines[0].endswith("Ada (guest) (reader)")
    assert lines[1].endswith("Olga (reader)")
    assert lines[2].endswith("anonymous (reader)")
