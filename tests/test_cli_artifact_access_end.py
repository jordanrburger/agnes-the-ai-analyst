from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from cli.lib.access_end import resolve_end
from cli.main import app
from tests._cli import CliRunner


def _resp(status_code: int, body: dict | None = None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = lambda: body or {}
    return resp


STATE = {
    "visibility": "instance",
    "audience": None,
    "group_ids": ["g1"],
    "levels": {"g1": "contribute"},
    "users": [{"email": "bob@x.com", "level": "manage", "ends_at": "2026-12-31T00:00:00+01:00", "ended": False}],
    "group_ends": {"g1": {"ends_at": "2026-01-02T00:00:00+00:00", "ended": True}},
}


@pytest.fixture
def api(monkeypatch):
    sent: list[tuple[str, dict]] = []

    def fake_get(path, **kw):
        if path.startswith("/api/sharing/artifact/"):
            return _resp(200, STATE)
        return _resp(404)

    def fake_put(path, json=None, **kw):
        sent.append((path, json))
        return _resp(200, {**STATE, "public_link_ends_at": "2026-12-31T00:00:00+01:00"})

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    monkeypatch.setattr("cli.commands.artifact.api_put", fake_put)
    return sent


def test_date_only_is_next_local_midnight_across_a_dst_change():
    before = resolve_end("2026-10-24", "Europe/Prague")
    after = resolve_end("2026-10-25", "Europe/Prague")
    assert before.isoformat() == "2026-10-25T00:00:00+02:00"
    assert after.isoformat() == "2026-10-26T00:00:00+01:00"


def test_iso_with_offset_passes_through():
    assert resolve_end("2026-12-31T10:30:00+05:00", "Europe/Prague").isoformat() == "2026-12-31T10:30:00+05:00"


def test_share_user_with_a_date_sends_the_resolved_instant(api):
    result = CliRunner().invoke(
        app,
        [
            "artifact",
            "share",
            "art1",
            "--user",
            "ann@x.com",
            "--level",
            "reader",
            "--ends",
            "2026-12-31",
            "--tz",
            "Europe/Prague",
        ],
    )
    assert result.exit_code == 0, result.output
    body = api[0][1]
    ann = next(u for u in body["users"] if u["email"] == "ann@x.com")
    bob = next(u for u in body["users"] if u["email"] == "bob@x.com")
    assert ann["ends_at"] == "2027-01-01T00:00:00+01:00"
    assert "ends_at" not in bob
    assert "2027-01-01 00:00 CET" in result.output


def test_share_group_no_end_sends_explicit_null(api):
    result = CliRunner().invoke(app, ["artifact", "share", "art1", "--group", "g1", "--no-end"])
    assert result.exit_code == 0, result.output
    body = api[0][1]
    assert body["group_ends_at"] == {"g1": None}
    assert body["levels"] == {"g1": "contribute"}


def test_share_without_ends_sends_nothing_about_ends(api):
    result = CliRunner().invoke(app, ["artifact", "share", "art1", "--user", "ann@x.com"])
    assert result.exit_code == 0, result.output
    body = api[0][1]
    assert "group_ends_at" not in body
    assert all("ends_at" not in u for u in body["users"])


def test_share_confirms_the_role_names_and_keeps_the_stored_levels_in_json(api):
    result = CliRunner().invoke(app, ["artifact", "share", "art1", "--user", "bob@x.com", "--level", "editor"])
    assert result.exit_code == 0, result.output
    rows = result.output.splitlines()
    assert any("bob@x.com" in row and "Editor" in row for row in rows), result.output
    assert any("g1" in row and "Commenter" in row for row in rows), result.output
    assert "manage" not in result.output and "contribute" not in result.output
    as_json = CliRunner().invoke(
        app, ["artifact", "share", "art1", "--user", "bob@x.com", "--level", "editor", "--json"]
    )
    assert json.loads(as_json.output)["users"][0]["level"] == "manage"


def test_share_show_prints_the_dates(api):
    result = CliRunner().invoke(app, ["artifact", "share", "art1"])
    assert result.exit_code == 0, result.output
    assert "bob@x.com" in result.output and "ends " in result.output
    assert "ended on " in result.output


def test_visibility_public_ends_goes_in_the_body_and_prints_the_date(api):
    result = CliRunner().invoke(
        app, ["artifact", "visibility", "art1", "public", "--ends", "2026-12-30T23:00:00+00:00"]
    )
    assert result.exit_code == 0, result.output
    assert api[0][1] == {"visibility": "public", "ends_at": "2026-12-30T23:00:00+00:00"}
    assert "public link ends " in result.output


def test_visibility_no_end_sends_explicit_null(api):
    result = CliRunner().invoke(app, ["artifact", "visibility", "art1", "public", "--no-end", "--json"])
    assert result.exit_code == 0, result.output
    assert api[0][1] == {"visibility": "public", "ends_at": None}
    assert json.loads(result.output)["public_link_ends_at"]


def _everyone_api(monkeypatch, state: dict, row: dict):
    calls: list[tuple[str, str, dict | None]] = []

    def fake_get(path, **kw):
        if path.startswith("/api/sharing/artifact/"):
            return _resp(200, state)
        if path.startswith("/api/artifacts/"):
            return _resp(200, row)
        return _resp(404)

    def fake_put(path, json=None, **kw):
        calls.append(("put", path, json))
        return _resp(200, state)

    def fake_patch(path, json=None, **kw):
        calls.append(("patch", path, json))
        return _resp(200, row)

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    monkeypatch.setattr("cli.commands.artifact.api_put", fake_put)
    monkeypatch.setattr("cli.commands.artifact.api_patch", fake_patch)
    return calls


EVERYONE_COLUMN = {"visibility": "instance", "instance_audience": "everyone"}
NO_EVERYONE_COLUMN = {"visibility": "instance", "instance_audience": "shared"}
BARE_STATE = {"visibility": "instance", "audience": None, "group_ids": [], "levels": {}, "users": [], "group_ends": {}}


def test_share_everyone_end_on_the_audience_column_writes_only_the_end(monkeypatch):
    calls = _everyone_api(monkeypatch, {**BARE_STATE, "audience": "everyone"}, EVERYONE_COLUMN)
    result = CliRunner().invoke(
        app, ["artifact", "share", "art1", "--group", "everyone", "--ends", "2026-12-30T23:00:00+00:00"]
    )
    assert result.exit_code == 0, result.output
    assert calls == [
        ("put", "/api/sharing/artifact/art1", {"group_ends_at": {"everyone": "2026-12-30T23:00:00+00:00"}})
    ]


def test_share_everyone_and_a_person_end_in_one_sharing_write(monkeypatch):
    state = {**BARE_STATE, "audience": "everyone", "share_generation": 3}
    calls = _everyone_api(monkeypatch, state, EVERYONE_COLUMN)
    result = CliRunner().invoke(
        app,
        ["artifact", "share", "art1", "--group", "everyone", "--user", "ann@x.com", "--no-end"],
    )
    assert result.exit_code == 0, result.output
    assert calls == [
        (
            "put",
            "/api/sharing/artifact/art1",
            {
                "group_ends_at": {"everyone": None},
                "users": [{"email": "ann@x.com", "level": "read", "ends_at": None}],
                "expected_share_generation": 3,
            },
        )
    ]


def test_share_show_keeps_the_public_link_notice_beside_an_ended_everyone_share(monkeypatch):
    state = {
        **BARE_STATE,
        "visibility": "public",
        "audience": "public_link",
        "group_ends": {"everyone": {"ends_at": "2026-01-02T00:00:00+00:00", "ended": True}},
    }
    _everyone_api(monkeypatch, state, {"visibility": "public"})
    result = CliRunner().invoke(app, ["artifact", "share", "art1"])
    assert result.exit_code == 0, result.output
    assert "Anyone with the link can open this artifact" in result.output
    assert "The Everyone access ended on 2026-01-0" in result.output


def test_share_everyone_no_end_on_the_grant_keeps_the_grant_as_is(monkeypatch):
    calls = _everyone_api(monkeypatch, {**BARE_STATE, "group_ids": ["everyone"]}, NO_EVERYONE_COLUMN)
    result = CliRunner().invoke(app, ["artifact", "share", "art1", "--group", "everyone", "--no-end"])
    assert result.exit_code == 0, result.output
    assert calls == [("put", "/api/sharing/artifact/art1", {"group_ends_at": {"everyone": None}})]


def test_share_everyone_end_without_everyone_access_is_refused(monkeypatch):
    calls = _everyone_api(monkeypatch, BARE_STATE, NO_EVERYONE_COLUMN)
    result = CliRunner().invoke(app, ["artifact", "share", "art1", "--group", "everyone", "--no-end"])
    assert result.exit_code == 2
    assert "no Everyone access" in result.output
    assert calls == []


def test_share_show_says_when_the_everyone_access_ended(monkeypatch):
    state = {
        **BARE_STATE,
        "audience": "everyone",
        "group_ends": {"everyone": {"ends_at": "2026-01-02T00:00:00+00:00", "ended": True}},
    }
    _everyone_api(monkeypatch, state, EVERYONE_COLUMN)
    result = CliRunner().invoke(app, ["artifact", "share", "art1"])
    assert result.exit_code == 0, result.output
    assert "Every signed-in user can open this artifact." not in result.output
    assert "The Everyone access ended on 2026-01-0" in result.output


def test_share_end_only_sends_the_generation_and_reports_a_conflict(monkeypatch):
    state = {**BARE_STATE, "group_ids": ["g1"], "share_generation": 9}
    sent: list[dict] = []

    def fake_put(path, json=None, **kw):
        sent.append(json)
        return _resp(409, {"detail": "share_changed_since"})

    _everyone_api(monkeypatch, state, NO_EVERYONE_COLUMN)
    monkeypatch.setattr("cli.commands.artifact.api_put", fake_put)
    result = CliRunner().invoke(app, ["artifact", "share", "art1", "--group", "g1", "--no-end"])
    assert result.exit_code == 1
    assert "changed meanwhile" in result.output
    assert sent[0]["expected_share_generation"] == 9
