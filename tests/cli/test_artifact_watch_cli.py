"""`agnes artifact channel …` / `agnes artifact watch …` — CLI shaping only.

Same :class:`FakeAPI` harness as ``tests/cli/test_artifact_cli.py``; server
behaviour is covered by ``tests/db_pg/test_artifact_watches_api_pg.py``.
"""

from __future__ import annotations

import httpx
import pytest

import cli.commands.artifact_watch as watch_mod
from cli.main import app
from tests.cli.test_artifact_cli import FakeAPI, runner  # noqa: F401 — shared fixture

LINK = "https://hub.example.com/p/ShareTok_123"
_ME = "/api/me/artifact-watch-channels"


@pytest.fixture
def api(monkeypatch) -> FakeAPI:
    import cli.commands.artifact as artifact_mod

    fake = FakeAPI()
    for mod in (artifact_mod, watch_mod):
        for name in ("get", "post", "delete", "patch"):
            monkeypatch.setattr(mod, f"api_{name}", getattr(fake, name), raising=False)
    fake.route(
        "GET", "/api/artifacts/by-share/ShareTok_123", httpx.Response(200, json={"id": "PubId_456", "share_id": "x"})
    )
    return fake


def test_channel_add_agent_sends_the_instruction_file(api, runner, tmp_path):  # noqa: F811
    note = tmp_path / "instruction.md"
    note.write_text("When an artifact changes, assess it and send it to me.", encoding="utf-8")
    api.route(
        "POST",
        _ME,
        httpx.Response(
            201,
            json={
                "id": "awc_1",
                "name": "policy",
                "target_kind": "agent",
                "agent_slug": "policy-bot",
                "deliver_to": "telegram",
                "digest_minutes": 15,
                "active": True,
            },
        ),
    )

    result = runner.invoke(
        app,
        [
            "artifact",
            "channel",
            "add",
            "policy",
            "--agent",
            "policy-bot",
            "--instruction-file",
            str(note),
            "--deliver-to",
            "telegram",
        ],
    )

    assert result.exit_code == 0, result.output
    sent = api.calls[-1][2]["json"]
    assert sent == {
        "name": "policy",
        "digest_minutes": 15,
        "target_kind": "agent",
        "agent": "policy-bot",
        "instruction": "When an artifact changes, assess it and send it to me.",
        "deliver_to": "telegram",
    }
    assert "agent policy-bot → telegram" in result.output


def test_channel_add_url_prints_the_secret_once(api, runner):  # noqa: F811
    api.route(
        "POST",
        _ME,
        httpx.Response(
            201, json={"id": "awc_2", "name": "hook", "target_kind": "url", "url": "https://x", "secret": "s3"}
        ),
    )
    result = runner.invoke(app, ["artifact", "channel", "add", "hook", "--url", "https://example.com/hook"])
    assert result.exit_code == 0, result.output
    assert "secret: s3" in result.output and "shown once" in result.output


def test_channel_add_needs_exactly_one_target(api, runner):  # noqa: F811
    result = runner.invoke(app, ["artifact", "channel", "add", "x"])
    assert result.exit_code == 2 and api.calls == []


def test_channel_update_remove_and_test_quote_the_name(api, runner):  # noqa: F811
    api.route("PATCH", f"{_ME}/my%20hook", httpx.Response(200, json={"name": "my hook", "active": False}))
    api.route("DELETE", f"{_ME}/my%20hook", httpx.Response(204))
    api.route("POST", f"{_ME}/my%20hook/test", httpx.Response(200, json={"ok": True, "job_id": "job_1"}))

    assert runner.invoke(app, ["artifact", "channel", "update", "my hook", "--inactive"]).exit_code == 0
    assert api.calls[-1][2]["json"] == {"active": False}
    tested = runner.invoke(app, ["artifact", "channel", "test", "my hook"])
    assert tested.exit_code == 0 and "your agent is running" in tested.output
    assert runner.invoke(app, ["artifact", "channel", "remove", "my hook"]).exit_code == 0


def test_a_failed_test_exits_non_zero(api, runner):  # noqa: F811
    api.route("POST", f"{_ME}/hook/test", httpx.Response(200, json={"ok": False, "error": "HTTP 500"}))
    result = runner.invoke(app, ["artifact", "channel", "test", "hook"])
    assert result.exit_code == 1 and "HTTP 500" in result.output


def test_watch_add_resolves_the_link_and_sends_the_channel(api, runner):  # noqa: F811
    api.route(
        "POST",
        "/api/artifacts/PubId_456/watches",
        httpx.Response(201, json={"id": "awt_1", "channel_name": "policy", "events": ["version", "comment"]}),
    )
    result = runner.invoke(
        app, ["artifact", "watch", "add", LINK, "--channel", "policy", "--events", "version, comment"]
    )
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"channel": "policy", "events": ["version", "comment"]}


def test_watch_list_everything_or_one_artifact(api, runner):  # noqa: F811
    api.route(
        "GET",
        "/api/me/artifact-watches",
        httpx.Response(200, json={"data": [{"id": "awt_1", "artifact_title": "Travel policy", "channel_name": "p"}]}),
    )
    api.route("GET", "/api/artifacts/PubId_456/watches", httpx.Response(200, json={"data": []}))

    everything = runner.invoke(app, ["artifact", "watch", "list"])
    assert everything.exit_code == 0 and "Travel policy → p" in everything.output
    one = runner.invoke(app, ["artifact", "watch", "list", LINK])
    assert one.exit_code == 0 and api.calls[-1][1] == "/api/artifacts/PubId_456/watches"


def test_watch_remove(api, runner):  # noqa: F811
    api.route("DELETE", "/api/artifacts/PubId_456/watches/awt_1", httpx.Response(204))
    result = runner.invoke(app, ["artifact", "watch", "remove", LINK, "awt_1"])
    assert result.exit_code == 0 and "awt_1 removed" in result.output


def test_webhook_test_url_before_saving(api, runner):  # noqa: F811
    api.route(
        "POST",
        "/api/artifacts/PubId_456/webhooks/test-url",
        httpx.Response(200, json={"ok": True, "status_code": 204, "duration_ms": 12}),
    )
    result = runner.invoke(app, ["artifact", "webhook", "test-url", LINK, "https://receiver.example.com/hook"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"url": "https://receiver.example.com/hook"}
    assert "delivered — HTTP 204" in result.output
