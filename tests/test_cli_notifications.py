from __future__ import annotations

import http.server
import json
import threading

import httpx
import pytest

import cli.commands.notifications as mod
from cli.main import app
from tests._cli import CliRunner, run_agnes_main

runner = CliRunner()

_ITEM = {
    "id": "n1",
    "kind": "artifact_mention",
    "title": "Jana mentioned you in “Q3 plan”",
    "body": None,
    "url": "/artifacts/a1",
    "reason": "You were mentioned",
    "target_type": "artifact",
    "target_id": "a1",
    "created_at": "2026-10-06T10:00:00+00:00",
    "read_at": None,
}


def _resp(status: int, body: dict) -> httpx.Response:
    return httpx.Response(status, json=body, request=httpx.Request("GET", "http://x"))


@pytest.fixture
def calls(monkeypatch):
    seen: list[tuple[str, str, dict]] = []

    def fake_get(path, **kw):
        seen.append(("GET", path, kw.get("params") or {}))
        return _resp(200, {"items": [_ITEM], "next_cursor": None})

    def fake_post(path, **kw):
        seen.append(("POST", path, kw.get("params") or {}))
        if path.endswith("/missing/read"):
            return _resp(404, {"detail": "notification_not_found"})
        if path.endswith("read-all"):
            return _resp(200, {"marked": 3})
        if path.endswith("/unread"):
            return _resp(200, {"id": "n1", "read": False})
        return _resp(200, {"id": "n1", "read": True})

    def fake_delete(path, **kw):
        seen.append(("DELETE", path, kw.get("params") or {}))
        if path.endswith("/needs"):
            return _resp(409, {"detail": "This still needs you, so it cannot be deleted until it is handled."})
        if path == "/api/notifications":
            return _resp(200, {"deleted": 4})
        return httpx.Response(204, request=httpx.Request("DELETE", "http://x"))

    monkeypatch.setattr(mod, "api_delete", fake_delete)
    monkeypatch.setattr(mod, "api_get", fake_get)
    monkeypatch.setattr(mod, "api_post", fake_post)
    return seen


def test_list_prints_title_reason_link_and_origin(calls):
    result = runner.invoke(app, ["notifications", "list", "--unread", "--limit", "5"])
    assert result.exit_code == 0, result.output
    assert calls == [("GET", "/api/notifications", {"limit": 5, "unread": "true"})]
    assert "Jana mentioned you" in result.output
    assert "You were mentioned" in result.output
    assert "/artifacts/a1" in result.output
    assert result.output.rstrip().endswith("source: server")


def test_list_json_labels_the_origin(calls):
    result = runner.invoke(app, ["notifications", "list", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["source"] == "server" and data["items"][0]["id"] == "n1"


def test_read_one_and_all(calls):
    assert runner.invoke(app, ["notifications", "read", "n1"]).exit_code == 0
    result = runner.invoke(app, ["notifications", "read", "--all"])
    assert result.exit_code == 0 and "Marked 3" in result.output
    assert [c[1] for c in calls] == ["/api/notifications/n1/read", "/api/notifications/read-all"]


def test_read_needs_exactly_one_target(calls):
    assert runner.invoke(app, ["notifications", "read"]).exit_code == 2
    assert runner.invoke(app, ["notifications", "read", "n1", "--all"]).exit_code == 2
    assert calls == []


def test_read_unknown_id_hints_the_next_step(calls):
    result = runner.invoke(app, ["notifications", "read", "missing"])
    assert result.exit_code == 1
    assert "agnes notifications list" in result.output


def test_a_duckdb_server_is_explained(monkeypatch):
    monkeypatch.setattr(mod, "api_get", lambda path, **kw: _resp(501, {"error": "requires_postgres_backend"}))
    result = runner.invoke(app, ["notifications", "list"])
    assert result.exit_code == 1
    assert "Postgres" in result.output
    assert runner.invoke(app, ["notifications", "count"]).exit_code == 1


def test_count_reports_the_four_counters_and_its_origin(monkeypatch):
    counters = {"count": 4, "needs_you": 2, "needs_you_new": 1, "updates_unread": 3}
    seen: list[str] = []

    def fake_get(path, **kw):
        seen.append(path)
        return _resp(200, counters)

    monkeypatch.setattr(mod, "api_get", fake_get)
    as_json = runner.invoke(app, ["notifications", "count", "--json"])
    human = runner.invoke(app, ["notifications", "count"])
    assert as_json.exit_code == 0 and human.exit_code == 0, as_json.output + human.output
    assert json.loads(as_json.output) == {**counters, "source": "server"}
    assert human.output.rstrip().endswith("source: server")
    assert seen == ["/api/notifications/unread-count"] * 2


def test_seen_posts_once_and_marks_nothing_read(calls):
    result = runner.invoke(app, ["notifications", "seen", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"seen": True}
    assert calls == [("POST", "/api/notifications/seen", {})]


def test_list_pages_with_before_and_prints_the_next_cursor(monkeypatch):
    seen: list[dict] = []

    def fake_get(path, **kw):
        seen.append(kw.get("params") or {})
        return _resp(200, {"items": [_ITEM], "next_cursor": "CUR2"})

    monkeypatch.setattr(mod, "api_get", fake_get)
    result = runner.invoke(app, ["notifications", "list", "--before", "CUR1"])
    assert result.exit_code == 0, result.output
    assert seen == [{"limit": 50, "before": "CUR1"}]
    assert "agnes notifications list --before CUR2" in result.output
    as_json = runner.invoke(app, ["notifications", "list", "--json"])
    assert json.loads(as_json.output)["next_cursor"] == "CUR2"


def test_the_next_page_hint_keeps_the_section(monkeypatch):
    monkeypatch.setattr(mod, "api_get", lambda path, **kw: _resp(200, {"items": [_ITEM], "next_cursor": "CUR2"}))
    result = runner.invoke(app, ["notifications", "list", "--updates"])
    assert result.exit_code == 0, result.output
    assert "agnes notifications list --updates --before CUR2" in result.output


def test_list_marks_a_handled_item_and_never_as_unread(monkeypatch):
    handled = {**_ITEM, "resolved_at": "2026-10-07T09:00:00+00:00"}
    monkeypatch.setattr(mod, "api_get", lambda path, **kw: _resp(200, {"items": [handled], "next_cursor": None}))
    result = runner.invoke(app, ["notifications", "list"])
    assert result.exit_code == 0, result.output
    line = next(ln for ln in result.output.splitlines() if "n1" in ln)
    assert line.startswith("  n1") and line.endswith("(handled)")


def test_list_marks_work_that_needs_you_and_can_show_only_that(calls, monkeypatch):
    waiting = {**_ITEM, "id": "n2", "needs_you": True, "read_at": "2026-10-07T09:00:00+00:00"}
    seen: list[dict] = []

    def fake_get(path, **kw):
        seen.append(kw.get("params") or {})
        return _resp(200, {"items": [waiting], "next_cursor": None})

    monkeypatch.setattr(mod, "api_get", fake_get)
    result = runner.invoke(app, ["notifications", "list", "--needs-you"])
    assert result.exit_code == 0, result.output
    assert seen[-1]["section"] == "needs_you"
    assert any(line.startswith("! n2") for line in result.output.splitlines())
    runner.invoke(app, ["notifications", "list", "--updates"])
    assert seen[-1]["section"] == "updates"


def test_list_refuses_both_sections_at_once(calls):
    result = runner.invoke(app, ["notifications", "list", "--needs-you", "--updates"])
    assert result.exit_code == 2


def test_read_all_can_be_limited_to_one_section(calls):
    result = runner.invoke(app, ["notifications", "read", "--all", "--updates"])
    assert result.exit_code == 0, result.output
    assert calls == [("POST", "/api/notifications/read-all", {"section": "updates"})]


def test_a_section_without_all_is_refused(calls):
    assert runner.invoke(app, ["notifications", "read", "n1", "--needs-you"]).exit_code == 2
    assert runner.invoke(app, ["notifications", "read", "--all", "--needs-you", "--updates"]).exit_code == 2
    assert calls == []


def test_unread_marks_one_item(calls):
    result = runner.invoke(app, ["notifications", "unread", "n1"])
    assert result.exit_code == 0 and "unread" in result.output
    assert calls == [("POST", "/api/notifications/n1/unread", {})]


def test_delete_one_and_all_read_updates(calls):
    assert runner.invoke(app, ["notifications", "delete", "n1"]).exit_code == 0
    result = runner.invoke(app, ["notifications", "delete", "--read", "--updates"])
    assert result.exit_code == 0 and "Deleted 4" in result.output
    assert calls == [
        ("DELETE", "/api/notifications/n1", {}),
        ("DELETE", "/api/notifications", {"section": "updates", "read": "true"}),
    ]


def test_delete_needs_exactly_one_target(calls):
    assert runner.invoke(app, ["notifications", "delete"]).exit_code == 2
    assert runner.invoke(app, ["notifications", "delete", "n1", "--read", "--updates"]).exit_code == 2
    assert runner.invoke(app, ["notifications", "delete", "--read"]).exit_code == 2
    assert calls == []


def test_delete_says_why_work_that_needs_you_stays(calls):
    result = runner.invoke(app, ["notifications", "delete", "needs"])
    assert result.exit_code == 1
    assert "still needs you" in result.output


def test_show_prints_one_item_and_its_origin(monkeypatch):
    monkeypatch.setattr(
        mod,
        "api_get",
        lambda path, **kw: (
            _resp(200, {**_ITEM, "deadline": "2026-10-06T10:10:00+00:00"})
            if path == "/api/notifications/n1"
            else _resp(404, {"detail": "notification_not_found"})
        ),
    )
    shown = runner.invoke(app, ["notifications", "show", "n1"])
    assert shown.exit_code == 0 and "Jana mentioned you" in shown.output and "2026-10-06T10:10" in shown.output
    assert shown.output.rstrip().endswith("source: server")
    assert json.loads(runner.invoke(app, ["notifications", "show", "n1", "--json"]).output)["source"] == "server"
    assert runner.invoke(app, ["notifications", "show", "gone"]).exit_code == 1


def test_a_revoked_token_gets_the_classified_credential_error(monkeypatch, capsys, tmp_path):
    class _Revoked(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"detail": "Token revoked"}).encode()
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), _Revoked)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("AGNES_SERVER", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("AGNES_TOKEN", "revoked-token")
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    try:
        code, out, _ = run_agnes_main(monkeypatch, capsys, "notifications", "list", "--json")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert code == 1
    assert json.loads(out)["error"] == "credential_expired"
