from __future__ import annotations

import httpx
import pytest

import cli.commands.update as upd
from cli import client as cli_client
from cli import maintenance, v2_client

_HTML = b"<!doctype html><html><body><h1>Agnes is upgrading</h1></body></html>"
_UPGRADING_JSON = {
    "error": "server_upgrading",
    "detail": "Agnes is upgrading or restarting. Retry in about a minute.",
    "retry_after": 15,
}
_MAINT_HEADERS = {"Retry-After": "15", "X-Agnes-Maintenance": "upgrading"}


def _html_502() -> httpx.Response:
    return httpx.Response(502, content=_HTML, headers={"Content-Type": "text/html"})


def _json_503() -> httpx.Response:
    return httpx.Response(503, json=_UPGRADING_JSON, headers=_MAINT_HEADERS)


def _ok() -> httpx.Response:
    return httpx.Response(200, json={"ok": True})


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr(maintenance, "_clock", fake.time)
    monkeypatch.setattr(maintenance, "_sleep", fake.sleep)
    monkeypatch.setattr(maintenance, "_wait_enabled", True)
    return fake


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(cli_client, "get_server_url", lambda: "http://agnes.test")
    monkeypatch.setattr(cli_client, "get_token", lambda: "tok")
    monkeypatch.setattr(v2_client, "get_server_url", lambda: "http://agnes.test")
    monkeypatch.setattr(v2_client, "get_token", lambda: "tok")


def _scripted_get_client(monkeypatch, responses: list, *, clock: _Clock | None = None, latency: float = 0.0):
    calls: list[str] = []
    queue = list(responses)

    def fake_get_client(timeout: float = 30.0) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.method)
            if clock is not None:
                clock.now += min(latency, timeout)
            item = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(item, Exception):
                raise item
            return item

        return httpx.Client(base_url="http://agnes.test", transport=httpx.MockTransport(handler), timeout=timeout)

    monkeypatch.setattr(cli_client, "get_client", fake_get_client)
    return calls


class TestDetection:
    def test_html_502_is_maintenance(self):
        assert maintenance.is_maintenance_response(_html_502())

    def test_empty_502_is_maintenance(self):
        assert maintenance.is_maintenance_response(httpx.Response(502))

    def test_json_upgrading_503_is_maintenance(self):
        assert maintenance.is_maintenance_response(httpx.Response(503, json=_UPGRADING_JSON))

    def test_marker_header_is_maintenance(self):
        resp = httpx.Response(503, json={"detail": "x"}, headers={"X-Agnes-Maintenance": "upgrading"})
        assert maintenance.is_maintenance_response(resp)

    def test_app_json_503_is_not_maintenance(self):
        assert not maintenance.is_maintenance_response(httpx.Response(503, json={"detail": "chat_disabled"}))

    def test_html_500_is_not_maintenance(self):
        assert not maintenance.is_maintenance_response(httpx.Response(500, content=_HTML))

    def test_retry_after_is_clamped(self):
        assert maintenance.retry_after_seconds(httpx.Response(503, headers={"Retry-After": "1"})) == 5
        assert maintenance.retry_after_seconds(httpx.Response(503, headers={"Retry-After": "600"})) == 30
        assert maintenance.retry_after_seconds(httpx.Response(503, headers={"Retry-After": "soon"})) == 15


class TestClientPath:
    def test_get_waits_then_succeeds(self, monkeypatch, clock, capsys):
        calls = _scripted_get_client(monkeypatch, [_json_503(), _json_503(), _ok()])
        resp = cli_client.api_get("/api/thing")
        assert resp.status_code == 200
        assert calls == ["GET", "GET", "GET"]
        assert clock.sleeps == [15.0, 15.0]
        out = capsys.readouterr()
        assert out.out == ""
        assert out.err.count("waiting for it to come back") == 1

    @pytest.mark.parametrize("error", [httpx.ConnectError("refused"), httpx.RemoteProtocolError("disconnected")])
    def test_connection_error_after_maintenance_keeps_waiting(self, monkeypatch, clock, error):
        calls = _scripted_get_client(monkeypatch, [_json_503(), error, _ok()])
        assert cli_client.api_get("/api/thing").status_code == 200
        assert len(calls) == 3

    def test_connect_error_without_maintenance_is_a_transport_error(self, monkeypatch, clock):
        calls = _scripted_get_client(monkeypatch, [httpx.ConnectError("refused"), _ok()])
        with pytest.raises(cli_client.AgnesTransportError) as exc:
            cli_client.api_get("/api/thing")
        assert not isinstance(exc.value, cli_client.AgnesMaintenanceError)
        assert calls == ["GET"]
        assert clock.sleeps == []

    def test_persistent_connect_error_is_the_same_transport_error_after_the_blip_retries(self, monkeypatch, clock):
        calls = _scripted_get_client(monkeypatch, [httpx.ConnectError("refused")])
        with maintenance.blip_retries(), pytest.raises(cli_client.AgnesTransportError) as exc:
            cli_client.api_get("/api/thing")
        assert exc.value.user_message == "Can't reach the agnes server for GET /api/thing."
        assert calls == ["GET"] * 4
        assert clock.sleeps == list(maintenance.BLIP_BACKOFFS_S)

    def test_no_retry_starts_after_the_window(self, monkeypatch, clock):
        calls = _scripted_get_client(monkeypatch, [httpx.RemoteProtocolError("disconnected")], clock=clock, latency=1.2)
        with maintenance.blip_retries(), pytest.raises(cli_client.AgnesTransportError):
            cli_client.api_get("/api/thing")
        assert calls == ["GET"] * 3
        assert clock.now - 3 * 1.2 <= maintenance.BLIP_WINDOW_S

    def test_a_read_timeout_is_not_retried(self, monkeypatch, clock):
        calls = _scripted_get_client(monkeypatch, [httpx.ReadTimeout("slow"), _ok()])
        with maintenance.blip_retries(), pytest.raises(cli_client.AgnesTransportError):
            cli_client.api_get("/api/thing")
        assert calls == ["GET"]

    def test_a_persistent_failure_stops_the_retries_for_the_rest_of_the_run(self, monkeypatch, clock):
        calls = _scripted_get_client(monkeypatch, [httpx.ConnectError("refused")])
        with maintenance.blip_retries():
            for _ in range(2):
                with pytest.raises(cli_client.AgnesTransportError):
                    cli_client.api_get("/api/thing")
        assert len(calls) == 5
        assert maintenance._blip_retries is False

    @pytest.mark.parametrize(
        "call",
        [
            lambda: cli_client.api_post("/api/upload/sessions", json={}),
            lambda: cli_client.api_get("/api/thing", on_client=lambda c: None),
        ],
        ids=["post", "own_deadline"],
    )
    def test_a_blip_is_not_retried_where_waiting_is_off(self, monkeypatch, clock, call):
        calls = _scripted_get_client(monkeypatch, [httpx.ConnectError("refused"), _ok()])
        with maintenance.blip_retries(), pytest.raises(cli_client.AgnesTransportError):
            call()
        assert len(calls) == 1
        assert clock.sleeps == []

    def test_a_blip_is_not_retried_with_the_wait_disabled(self, monkeypatch, clock):
        monkeypatch.setattr(maintenance, "_wait_enabled", False)
        calls = _scripted_get_client(monkeypatch, [httpx.ConnectError("refused"), _ok()])
        with maintenance.blip_retries(), pytest.raises(cli_client.AgnesTransportError):
            cli_client.api_get("/api/thing")
        assert len(calls) == 1

    def test_get_gives_up_after_budget(self, monkeypatch, clock, capsys):
        _scripted_get_client(monkeypatch, [_json_503()])
        with pytest.raises(cli_client.AgnesMaintenanceError) as exc:
            cli_client.api_get("/api/thing")
        assert clock.now == pytest.approx(maintenance.WAIT_BUDGET_S)
        assert exc.value.user_message == maintenance.UPGRADING_MESSAGE
        assert capsys.readouterr().out == ""

    def test_slow_attempts_stay_within_budget(self, monkeypatch, clock):
        calls = _scripted_get_client(monkeypatch, [_json_503()], clock=clock, latency=30.0)
        with pytest.raises(cli_client.AgnesMaintenanceError):
            cli_client.api_get("/api/thing")
        assert clock.now <= maintenance.WAIT_BUDGET_S
        assert len(calls) >= 2

    def test_unmarked_proxy_page_fails_fast_without_upgrade_wording(self, monkeypatch, clock, capsys):
        calls = _scripted_get_client(monkeypatch, [_html_502(), _ok()])
        with pytest.raises(cli_client.AgnesMaintenanceError) as exc:
            cli_client.api_get("/api/thing")
        assert calls == ["GET"]
        assert clock.sleeps == []
        assert capsys.readouterr().err == ""
        message = exc.value.user_message
        assert message.startswith("The Agnes server is temporarily unavailable (HTTP 502)")
        assert "upgrading" not in message
        assert "<html" not in message

    def test_caller_with_own_deadline_fails_fast(self, monkeypatch, clock, capsys):
        calls = _scripted_get_client(monkeypatch, [_json_503(), _ok()])
        adopted: list[httpx.Client] = []
        with pytest.raises(cli_client.AgnesMaintenanceError) as exc:
            cli_client.api_get("/api/thing", on_client=adopted.append)
        assert calls == ["GET"]
        assert len(adopted) == 1
        assert clock.sleeps == []
        assert exc.value.user_message == maintenance.UPGRADING_MESSAGE
        assert capsys.readouterr().err == ""

    def test_wait_disabled_fails_fast(self, monkeypatch, clock, capsys):
        monkeypatch.setattr(maintenance, "_wait_enabled", False)
        calls = _scripted_get_client(monkeypatch, [_json_503(), _ok()])
        with pytest.raises(cli_client.AgnesMaintenanceError) as exc:
            cli_client.api_get("/api/thing")
        assert calls == ["GET"]
        assert clock.sleeps == []
        assert exc.value.user_message == maintenance.UPGRADING_MESSAGE
        assert capsys.readouterr().err == ""

    def test_post_fails_immediately(self, monkeypatch, clock, capsys):
        calls = _scripted_get_client(monkeypatch, [_json_503(), _ok()])
        with pytest.raises(cli_client.AgnesMaintenanceError) as exc:
            cli_client.api_post("/api/v1/agents/a/responses", json={})
        assert calls == ["POST"]
        assert clock.sleeps == []
        assert maintenance.OUTCOME_UNKNOWN_NOTE in exc.value.user_message
        assert capsys.readouterr().err == ""

    @pytest.mark.parametrize("method", ["PATCH", "PUT", "DELETE"])
    def test_other_mutations_fail_immediately(self, monkeypatch, clock, method):
        calls = _scripted_get_client(monkeypatch, [_html_502(), _ok()])
        call = {"PATCH": cli_client.api_patch, "PUT": cli_client.api_put, "DELETE": cli_client.api_delete}[method]
        with pytest.raises(cli_client.AgnesMaintenanceError) as exc:
            call("/api/thing")
        assert calls == [method]
        assert clock.sleeps == []
        assert maintenance.OUTCOME_UNKNOWN_NOTE in exc.value.user_message

    def test_app_503_is_returned_untouched(self, monkeypatch, clock):
        _scripted_get_client(monkeypatch, [httpx.Response(503, json={"detail": "chat_disabled"})])
        resp = cli_client.api_get("/api/thing")
        assert resp.status_code == 503
        assert clock.sleeps == []

    def test_error_detail_hides_html(self):
        assert cli_client.error_detail(_json_503()) == maintenance.UPGRADING_MESSAGE
        detail = cli_client.error_detail(_html_502())
        assert detail.startswith("The Agnes server is temporarily unavailable (HTTP 502)")
        assert "<" not in detail


def _blip_once_per_path(monkeypatch, routes: dict[str, httpx.Response]) -> list[str]:
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(request.url.path)
        if hits.count(request.url.path) == 1:
            raise httpx.ConnectError("blip", request=request)
        return routes.get(request.url.path, httpx.Response(404))

    def fake_get_client(timeout: float = 30.0) -> httpx.Client:
        return httpx.Client(base_url="http://agnes.test", transport=httpx.MockTransport(handler), timeout=timeout)

    def fake_get(url, **kwargs) -> httpx.Response:
        with httpx.Client(transport=httpx.MockTransport(handler)) as c:
            return c.get(url, **kwargs)

    monkeypatch.setattr(cli_client, "get_client", fake_get_client)
    monkeypatch.setattr(v2_client.httpx, "get", fake_get)
    return hits


def _server_features(tmp_path):
    from cli.lib.server_features import fetch_server_features

    return fetch_server_features()


def _workspace_probe(tmp_path):
    from cli.lib.initial_workspace import probe_status

    return probe_status("http://agnes.test", "tok").configured


def _pull_manifest_errors(tmp_path):
    from cli.lib.pull import run_pull

    return [e for e in run_pull("http://agnes.test", "tok", tmp_path).errors if e.get("stage") == "manifest"]


def _telemetry_policy(tmp_path):
    from cli.lib.telemetry_policy import required_by_server

    return required_by_server()


def _marketplace_subscriptions(tmp_path):
    from cli.commands.refresh_marketplace import _undelivered_subscriptions

    return _undelivered_subscriptions()


class TestUpdatePathBlips:
    @pytest.mark.parametrize(
        ("path", "resp", "step", "expected"),
        [
            (
                "/api/health",
                httpx.Response(200, headers={"X-Agnes-Accepts": "claude-http-mcp"}),
                _server_features,
                {"claude-http-mcp"},
            ),
            ("/api/initial-workspace", httpx.Response(200, json={"configured": True}), _workspace_probe, True),
            ("/api/sync/manifest", httpx.Response(200, json={"tables": {}}), _pull_manifest_errors, []),
            ("/api/me", httpx.Response(200, json={"telemetry": {"required": True}}), _telemetry_policy, True),
            ("/api/my-stack", httpx.Response(200, json={"undelivered": []}), _marketplace_subscriptions, []),
        ],
    )
    def test_one_blip_on_an_update_get_is_retried_and_the_step_succeeds(
        self, monkeypatch, clock, server, tmp_path, path, resp, step, expected
    ):
        monkeypatch.setattr("cli.config.get_token", lambda: "tok")
        hits = _blip_once_per_path(monkeypatch, {path: resp})
        results: list = []
        report: list[dict] = []
        with maintenance.blip_retries():
            upd._run_step("demo", lambda: results.append(step(tmp_path)), report)
        assert report == []
        assert results == [expected]
        assert hits.count(path) == 2
        assert clock.sleeps[0] == maintenance.BLIP_BACKOFFS_S[0]


class TestV2Path:
    def test_get_waits_then_succeeds(self, monkeypatch, clock, server, capsys):
        responses = [_json_503(), _ok()]
        monkeypatch.setattr(v2_client.httpx, "get", lambda *a, **k: responses.pop(0))
        assert v2_client.api_get_json("/api/v2/x") == {"ok": True}
        out = capsys.readouterr()
        assert out.out == ""
        assert "waiting for it to come back" in out.err

    def test_get_gives_up_with_friendly_error(self, monkeypatch, clock, server):
        monkeypatch.setattr(v2_client.httpx, "get", lambda *a, **k: _json_503())
        with pytest.raises(v2_client.V2MaintenanceError) as exc:
            v2_client.api_get_json("/api/v2/x")
        assert isinstance(exc.value, v2_client.V2ClientError)
        assert str(exc.value) == maintenance.UPGRADING_MESSAGE

    def test_post_fails_immediately(self, monkeypatch, clock, server):
        calls: list[int] = []

        def fake_post(*a, **k):
            calls.append(1)
            return _json_503()

        monkeypatch.setattr(v2_client.httpx, "post", fake_post)
        with pytest.raises(v2_client.V2MaintenanceError) as exc:
            v2_client.api_post_json("/api/v2/x", {})
        assert calls == [1]
        assert clock.sleeps == []
        assert "<" not in str(exc.value)
        assert maintenance.OUTCOME_UNKNOWN_NOTE in str(exc.value)

    def test_delete_fails_immediately(self, monkeypatch, clock, server):
        calls: list[int] = []

        def fake_delete(*a, **k):
            calls.append(1)
            return _json_503()

        monkeypatch.setattr(v2_client.httpx, "delete", fake_delete)
        with pytest.raises(v2_client.V2MaintenanceError):
            v2_client.api_delete("/api/v2/x")
        assert calls == [1]
        assert clock.sleeps == []

    def test_slow_attempts_stay_within_budget(self, monkeypatch, clock, server):
        timeouts: list[float] = []

        def fake_get(*a, timeout, **k):
            timeouts.append(timeout)
            clock.now += min(30.0, timeout)
            return _json_503()

        monkeypatch.setattr(v2_client.httpx, "get", fake_get)
        with pytest.raises(v2_client.V2MaintenanceError):
            v2_client.api_get_json("/api/v2/x")
        assert clock.now <= maintenance.WAIT_BUDGET_S
        assert len(timeouts) >= 2

    def test_app_503_keeps_the_rendered_error(self, monkeypatch, clock, server):
        monkeypatch.setattr(
            v2_client.httpx,
            "get",
            lambda *a, **k: httpx.Response(503, json={"detail": "chat_disabled"}),
        )
        with pytest.raises(v2_client.V2ClientError) as exc:
            v2_client.api_get_json("/api/v2/x")
        assert not isinstance(exc.value, v2_client.V2MaintenanceError)
        assert clock.sleeps == []


class TestMcpServer:
    def test_run_disables_the_wait(self, monkeypatch):
        from cli.mcp import _dynamic_passthrough
        from cli.mcp import server as mcp_server

        monkeypatch.setattr(maintenance, "_wait_enabled", True)
        monkeypatch.setattr(_dynamic_passthrough, "register_passthrough_tools", lambda mcp: [])
        monkeypatch.setattr(mcp_server.mcp, "run", lambda *a, **k: None)
        mcp_server.run()
        assert maintenance._wait_enabled is False

    def test_tool_call_fails_fast_inside_the_server(self, monkeypatch, clock, server):
        calls: list[int] = []

        def fake_get(*a, **k):
            calls.append(1)
            return _json_503()

        monkeypatch.setattr(maintenance, "_wait_enabled", False)
        monkeypatch.setattr(v2_client.httpx, "get", fake_get)
        with pytest.raises(v2_client.V2MaintenanceError) as exc:
            v2_client.api_get_json("/api/v2/x")
        assert calls == [1]
        assert clock.sleeps == []
        assert str(exc.value) == maintenance.UPGRADING_MESSAGE
