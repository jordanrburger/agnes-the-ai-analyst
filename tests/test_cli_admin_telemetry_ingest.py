import json
import re

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


def _plain(text):
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


class _Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {}
        self.text = str(self._body)

    def json(self):
        return self._body


def test_ingest_status_json(monkeypatch):
    import cli.commands.admin_usage as mod

    monkeypatch.setattr(
        mod,
        "api_get",
        lambda path, **kw: (
            _Resp(200, {"unassigned_sessions": 2}) if path == "/api/admin/telemetry/ingest" else _Resp(404)
        ),
    )
    r = runner.invoke(app, ["admin", "telemetry", "ingest-status", "--json"])
    assert r.exit_code == 0 and '"unassigned_sessions": 2' in r.output


def test_ingest_status_text(monkeypatch):
    import cli.commands.admin_usage as mod

    body = {
        "last_received_at": None,
        "sessions": {"total": 7, "last_24h": 3},
        "unassigned_sessions": 2,
        "claimed_sessions": 1,
        "identities": {"total": 4, "unassigned": 2},
        "store_first": True,
        "inbox": {
            "pending_rows": 5,
            "pending_bytes": 2048,
            "oldest_pending_at": "2026-10-27T08:00:00Z",
            "oldest_pending_age_seconds": 12.4,
            "failed": {"undecodable": 2},
        },
    }
    monkeypatch.setattr(mod, "api_get", lambda path, **kw: _Resp(200, body))
    r = runner.invoke(app, ["admin", "telemetry", "ingest-status"])
    out = _plain(r.output)
    assert r.exit_code == 0
    assert "last batch: never" in out
    assert "sessions: 7 (3 in 24 h), unassigned 2, claimed 1" in out
    assert "identities: 4 (2 unassigned)" in out
    assert "telemetry inbox: 5 pending (2048 bytes), oldest waiting 12 s" in out
    assert "telemetry inbox failed: undecodable 2" in out


def test_identities_passes_filters(monkeypatch):
    import cli.commands.admin_usage as mod

    seen = {}

    def fake(path, **kw):
        seen.update(path=path, params=kw.get("params"))
        return _Resp(200, {"identities": [], "total": 0, "next_cursor": None})

    monkeypatch.setattr(mod, "api_get", fake)
    r = runner.invoke(
        app,
        [
            "admin",
            "telemetry",
            "identities",
            "--unassigned",
            "--with-unassigned-sessions",
            "--limit",
            "5",
            "--cursor",
            "c1",
        ],
    )
    assert r.exit_code == 0 and seen == {
        "path": "/api/admin/telemetry/identities",
        "params": {"unassigned": True, "limit": 5, "with_unassigned_sessions": True, "cursor": "c1"},
    }


def test_identities_text(monkeypatch):
    import cli.commands.admin_usage as mod

    rows = [
        {"id": "i1", "kind": "email", "value": "a@b.c", "user_email": None, "sessions": 2, "unassigned_sessions": 1},
        {"id": "i2", "kind": "host", "value": "h", "user_email": "anna@example.com", "sessions": 0},
    ]
    body = {"identities": rows, "total": 7, "next_cursor": "c2"}
    monkeypatch.setattr(mod, "api_get", lambda path, **kw: _Resp(200, body))
    out = _plain(runner.invoke(app, ["admin", "telemetry", "identities"]).output)
    assert "unassigned" in out and "anna@example.com" in out and "(2 sessions, 1 unassigned)" in out
    assert "(0 sessions)" in out and "2 shown, 7 match; next page: --cursor c2" in out
    assert out.rstrip().endswith("source: server")
    monkeypatch.setattr(mod, "api_get", lambda path, **kw: _Resp(200, {"identities": rows}))
    r = runner.invoke(app, ["admin", "telemetry", "identities", "--all"])
    assert r.exit_code == 1 and "identity paging" in _plain(r.output)


def test_identities_all_follows_the_cursor(monkeypatch):
    import cli.commands.admin_usage as mod

    pages = {
        None: {"identities": [{"id": "i1"}], "total": 2, "next_cursor": "c1"},
        "c1": {"identities": [{"id": "i2"}], "total": 2, "next_cursor": None},
    }
    seen = []

    def fake(path, **kw):
        seen.append(kw["params"].get("cursor"))
        return _Resp(200, pages[kw["params"].get("cursor")])

    monkeypatch.setattr(mod, "api_get", fake)
    r = runner.invoke(app, ["admin", "telemetry", "identities", "--all", "--json"])
    assert r.exit_code == 0 and seen == [None, "c1"]
    assert [row["id"] for row in json.loads(r.stdout)] == ["i1", "i2"] and "2 shown, 2 match" in r.stderr


def test_assign_and_unassign(monkeypatch):
    import cli.commands.admin_usage as mod

    calls = []
    monkeypatch.setattr(
        mod,
        "api_put",
        lambda path, **kw: calls.append(("put", path, kw.get("json"))) or _Resp(200, {"reowned_sessions": 3}),
    )
    monkeypatch.setattr(mod, "api_delete", lambda path, **kw: calls.append(("delete", path, None)) or _Resp(204))
    assert runner.invoke(app, ["admin", "telemetry", "assign", "id-1", "anna@example.com"]).exit_code == 0
    assert runner.invoke(app, ["admin", "telemetry", "unassign", "id-1"]).exit_code == 0
    assert calls == [
        ("put", "/api/admin/telemetry/identities/id-1", {"user": "anna@example.com"}),
        ("delete", "/api/admin/telemetry/identities/id-1", None),
    ]


def test_identity_id_is_path_encoded(monkeypatch):
    import cli.commands.admin_usage as mod

    seen = []
    monkeypatch.setattr(mod, "api_delete", lambda path, **kw: seen.append(path) or _Resp(204))
    runner.invoke(app, ["admin", "telemetry", "unassign", "a/b c"])
    assert seen == ["/api/admin/telemetry/identities/a%2Fb%20c"]


def test_not_found_hints_next_step(monkeypatch):
    import cli.commands.admin_usage as mod

    monkeypatch.setattr(mod, "api_delete", lambda path, **kw: _Resp(404, {"detail": {"code": "identity_not_found"}}))
    r = runner.invoke(app, ["admin", "telemetry", "unassign", "nope"])
    assert r.exit_code == 1
    assert "agnes admin telemetry identities" in _plain(r.output)


def _put_returns(monkeypatch, resp):
    import cli.commands.admin_usage as mod

    monkeypatch.setattr(mod, "api_put", lambda path, **kw: resp)


def test_501_requires_postgres(monkeypatch):
    import cli.commands.admin_usage as mod

    monkeypatch.setattr(mod, "api_get", lambda path, **kw: _Resp(501, {"error": "requires_postgres_backend"}))
    r = runner.invoke(app, ["admin", "telemetry", "ingest-status"])
    assert r.exit_code == 1 and "Postgres" in _plain(r.output)


def test_assign_user_not_found(monkeypatch):
    _put_returns(monkeypatch, _Resp(404, {"detail": {"code": "user_not_found"}}))
    r = runner.invoke(app, ["admin", "telemetry", "assign", "id-1", "ghost@example.com"])
    assert r.exit_code == 1 and "user not found" in _plain(r.output)


def test_assign_user_not_assignable(monkeypatch):
    _put_returns(monkeypatch, _Resp(422, {"detail": {"code": "user_not_assignable"}}))
    r = runner.invoke(app, ["admin", "telemetry", "assign", "id-1", "bot@example.com"])
    assert r.exit_code == 1 and "cannot own telemetry sessions" in _plain(r.output)


def test_assign_generic_422_not_mapped(monkeypatch):
    _put_returns(monkeypatch, _Resp(422, {"detail": "bad body"}))
    r = runner.invoke(app, ["admin", "telemetry", "assign", "id-1", "x"])
    out = _plain(r.output)
    assert r.exit_code == 1 and "422" in out and "cannot own telemetry sessions" not in out


def test_required_lists_stale_members_first(monkeypatch):
    import cli.commands.admin_usage as mod

    seen = {}
    payload = {
        "stale_after_days": 7,
        "groups": [{"name": "Contractors", "found": True, "members": 2}],
        "members": [
            {
                "user_id": "u2",
                "email": "late@example.com",
                "name": None,
                "groups": ["Contractors"],
                "last_telemetry_at": None,
                "telemetry_token": False,
                "stale": True,
            },
            {
                "user_id": "u1",
                "email": "ok@example.com",
                "name": "Ok",
                "groups": ["Contractors"],
                "last_telemetry_at": "2026-10-13T10:00:00Z",
                "telemetry_token": True,
                "stale": False,
            },
        ],
        "stale_members": 1,
    }

    def fake_get(path, **kw):
        seen["params"] = kw.get("params")
        return _Resp(200, payload) if path == "/api/admin/telemetry/required" else _Resp(404)

    monkeypatch.setattr(mod, "api_get", fake_get)
    r = runner.invoke(app, ["admin", "telemetry", "required", "--stale-after-days", "3"])
    assert r.exit_code == 0, r.output
    lines = _plain(r.output).splitlines()
    assert seen["params"] == {"stale_after_days": 3}
    assert lines[0].startswith("group Contractors") and "stale" in lines[1]
    assert lines[2].startswith("!") and "late@example.com" in lines[2]
    assert lines[3].startswith(" ") and "ok@example.com" in lines[3]


def test_quiet_lists_people_and_says_when_switched_off(monkeypatch):
    import cli.commands.admin_usage as mod

    body = {
        "quiet_after_hours": 24,
        "token_holders": 3,
        "members": [
            {
                "user_id": "u1",
                "email": "a@example.com",
                "name": None,
                "token_minted_at": "2026-10-01T00:00:00Z",
                "last_received_at": None,
                "last_upload_at": "2026-10-22T08:00:00Z",
            }
        ],
    }
    monkeypatch.setattr(mod, "api_get", lambda path, **kw: _Resp(200, body))
    out = _plain(runner.invoke(app, ["admin", "telemetry", "quiet"]).output)
    assert "a@example.com" in out and "2026-10-22T08:00:00Z" in out
    monkeypatch.setattr(mod, "api_get", lambda path, **kw: _Resp(404, {"detail": {"code": "quiet_telemetry_disabled"}}))
    r = runner.invoke(app, ["admin", "telemetry", "quiet"])
    assert r.exit_code == 1 and "not switched on" in _plain(r.output)


def test_identities_print_the_hint_and_claims_print_each_batch(monkeypatch):
    import cli.commands.admin_usage as mod

    identity = {
        "id": "i1",
        "kind": "account",
        "value": "acct-1",
        "user_email": None,
        "sessions": 3,
        "hint_user_email": "someone@personal.example",
        "hint_agnes_user": None,
    }
    claims = {
        "id": "i1",
        "kind": "account",
        "value": "acct-1",
        "last_seen_at": "2026-11-16T08:00:00Z",
        "retention_days": 7,
        "past_retention": False,
        "batches": [
            {
                "received_at": "2026-11-16T08:00:00Z",
                "signal": "logs",
                "records": 2,
                "agnes_users": [],
                "user_emails": [],
                "service_names": ["claude-code"],
                "os_types": ["darwin"],
                "no_email": True,
            },
            {
                "received_at": "2026-11-16T07:00:00Z",
                "signal": "logs",
                "records": 1,
                "agnes_users": ["ghost@test.com"],
                "user_emails": ["someone@personal.example"],
                "service_names": ["claude-code"],
                "os_types": ["darwin"],
                "no_email": False,
            },
        ],
    }
    seen = []

    def fake(path, **kw):
        seen.append((path, kw.get("params")))
        return _Resp(200, claims if path.endswith("/claims") else {"identities": [identity]})

    monkeypatch.setattr(mod, "api_get", fake)
    out = _plain(runner.invoke(app, ["admin", "telemetry", "identities"]).output)
    assert "hint: user.email someone@personal.example" in out
    r = runner.invoke(app, ["admin", "telemetry", "claims", "i1", "--limit", "5"])
    out = _plain(r.output)
    assert r.exit_code == 0 and seen[-1] == ("/api/admin/telemetry/identities/i1/claims", {"limit": 5})
    first, second = out.splitlines()[:2]
    assert "no e-mail sent" in first and "claude-code" in first and "darwin" in first
    assert "ghost@test.com" in second and "someone@personal.example" in second
    assert out.rstrip().endswith("source: server")
    claims.update(batches=[], past_retention=True)
    out = _plain(runner.invoke(app, ["admin", "telemetry", "claims", "i1"]).output)
    assert "past retention" in out and "2026-11-16T08:00:00Z" in out
