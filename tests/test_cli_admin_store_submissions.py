"""`agnes admin store submissions {list,retry,override}`.

Network calls are mocked: these assert the CLI sends the right path and
payload and renders the response. The server behaviour (admin-only access,
audit attribution, 409 review_in_flight) is covered in
test_admin_store_submissions.py.
"""

from __future__ import annotations

import json
import re

import cli.commands.admin_store as admin_store_mod
from cli.commands.admin_store import admin_store_app
from cli.v2_client import V2ClientError
from tests._cli import CliRunner

runner = CliRunner()
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _clean(s: str) -> str:
    return _ANSI_RE.sub("", s)


def _item(**over) -> dict:
    base = {
        "id": "sub1",
        "entity_id": "ent1",
        "submitter_email": "alice@example.com",
        "type": "skill",
        "name": "my-skill",
        "version": "1.0.0",
        "status": "blocked_llm",
        "created_at": "2026-01-01T00:00:00",
    }
    return {**base, **over}


def test_submissions_group_lists_commands():
    r = runner.invoke(admin_store_app, ["submissions", "--help"])
    assert r.exit_code == 0
    out = _clean(r.output)
    for cmd in ("list", "retry", "override"):
        assert cmd in out


def test_list_sends_filters_and_renders_rows(monkeypatch):
    captured = {}

    def _get(path, **params):
        captured["path"] = path
        captured["params"] = params
        return {"items": [_item()], "total": 1, "limit": 100, "skip": 0}

    monkeypatch.setattr(admin_store_mod, "api_get_json", _get)
    r = runner.invoke(
        admin_store_app,
        [
            "submissions",
            "list",
            "--status",
            "blocked_llm,review_error",
            "--type",
            "skill",
            "--name",
            "my",
            "--limit",
            "5",
        ],
    )
    assert r.exit_code == 0, r.output
    assert captured["path"] == "/api/admin/store/submissions"
    assert captured["params"] == {"status": "blocked_llm,review_error", "type": "skill", "name": "my", "limit": 5}
    out = _clean(r.output)
    assert "sub1" in out and "my-skill" in out and "blocked_llm" in out and "alice@example.com" in out


def test_list_json_emits_the_raw_document(monkeypatch):
    body = {"items": [_item()], "total": 1, "limit": 100, "skip": 0}
    monkeypatch.setattr(admin_store_mod, "api_get_json", lambda path, **params: body)
    r = runner.invoke(admin_store_app, ["submissions", "list", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output) == body


def test_list_empty(monkeypatch):
    monkeypatch.setattr(
        admin_store_mod, "api_get_json", lambda path, **params: {"items": [], "total": 0, "limit": 100, "skip": 0}
    )
    r = runner.invoke(admin_store_app, ["submissions", "list"])
    assert r.exit_code == 0
    assert "No submissions" in _clean(r.output)


def test_list_forbidden_for_non_admin_exits_1(monkeypatch):
    def _get(path, **params):
        raise V2ClientError(status_code=403, body={"detail": "Admin access required"})

    monkeypatch.setattr(admin_store_mod, "api_get_json", _get)
    r = runner.invoke(admin_store_app, ["submissions", "list"])
    assert r.exit_code == 1
    assert "403" in _clean(r.output)


def test_retry_posts_to_the_retry_route(monkeypatch):
    captured = {}

    def _post(path, payload):
        captured["path"] = path
        captured["payload"] = payload
        return {"ok": True, "submission_id": "sub1", "status": "pending_llm"}

    monkeypatch.setattr(admin_store_mod, "api_post_json", _post)
    r = runner.invoke(admin_store_app, ["submissions", "retry", "sub1"])
    assert r.exit_code == 0, r.output
    assert captured["path"] == "/api/admin/store/submissions/sub1/retry"
    assert captured["payload"] == {}
    assert "pending_llm" in _clean(r.output)


def test_retry_propagates_review_in_flight(monkeypatch):
    def _post(path, payload):
        raise V2ClientError(
            status_code=409,
            body={"detail": {"code": "review_in_flight", "hint": "A review is already running."}},
        )

    monkeypatch.setattr(admin_store_mod, "api_post_json", _post)
    r = runner.invoke(admin_store_app, ["submissions", "retry", "sub1"])
    assert r.exit_code == 1
    out = _clean(r.output)
    assert "review_in_flight" in out and "409" in out


def test_override_sends_the_exact_reason(monkeypatch):
    captured = {}

    def _post(path, payload):
        captured["path"] = path
        captured["payload"] = payload
        return {"ok": True, "submission_id": "sub1", "entity_id": "ent1"}

    monkeypatch.setattr(admin_store_mod, "api_post_json", _post)
    r = runner.invoke(
        admin_store_app,
        ["submissions", "override", "sub1", "--reason", "false positive: public constants"],
    )
    assert r.exit_code == 0, r.output
    assert captured["path"] == "/api/admin/store/submissions/sub1/override"
    assert captured["payload"] == {"reason": "false positive: public constants"}
    assert "published" in _clean(r.output)


def test_override_requires_a_reason(monkeypatch):
    called = []
    monkeypatch.setattr(admin_store_mod, "api_post_json", lambda path, payload: called.append(path))
    r = runner.invoke(admin_store_app, ["submissions", "override", "sub1"])
    assert r.exit_code != 0
    assert called == []


def test_override_rejects_out_of_range_reason_locally(monkeypatch):
    called = []
    monkeypatch.setattr(admin_store_mod, "api_post_json", lambda path, payload: called.append(path))
    short = runner.invoke(admin_store_app, ["submissions", "override", "sub1", "--reason", "abc"])
    long = runner.invoke(admin_store_app, ["submissions", "override", "sub1", "--reason", "x" * 2001])
    assert short.exit_code == 2 and long.exit_code == 2
    assert called == []


def test_override_accepts_the_boundary_lengths(monkeypatch):
    payloads = []
    monkeypatch.setattr(
        admin_store_mod,
        "api_post_json",
        lambda path, payload: payloads.append(payload) or {"ok": True, "submission_id": "sub1", "entity_id": "e"},
    )
    assert runner.invoke(admin_store_app, ["submissions", "override", "sub1", "--reason", "abcd"]).exit_code == 0
    assert runner.invoke(admin_store_app, ["submissions", "override", "sub1", "--reason", "x" * 2000]).exit_code == 0
    assert [len(p["reason"]) for p in payloads] == [4, 2000]


def test_override_has_no_publish_option():
    r = runner.invoke(admin_store_app, ["submissions", "override", "--help"])
    assert "--publish" not in _clean(r.output)


def test_override_server_refusal_exits_1(monkeypatch):
    def _post(path, payload):
        raise V2ClientError(status_code=409, body={"detail": "cannot_override_status:approved"})

    monkeypatch.setattr(admin_store_mod, "api_post_json", _post)
    r = runner.invoke(admin_store_app, ["submissions", "override", "sub1", "--reason", "valid reason"])
    assert r.exit_code == 1
    assert "cannot_override_status:approved" in _clean(r.output)
