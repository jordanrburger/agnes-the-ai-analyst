from __future__ import annotations

import json

import httpx
import pytest

from cli import client as cli_client
from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()


@pytest.fixture
def requests(monkeypatch):
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"environment": "production", "has_value": True})

    def fake_get_client(timeout: float = 30.0) -> httpx.Client:
        return httpx.Client(base_url="http://agnes.test", transport=httpx.MockTransport(handler), timeout=timeout)

    monkeypatch.setattr(cli_client, "get_server_url", lambda: "http://agnes.test")
    monkeypatch.setattr(cli_client, "get_token", lambda: "tok")
    monkeypatch.setattr(cli_client, "get_client", fake_get_client)
    return sent


def test_set_sends_the_key_only_when_read_from_stdin(requests):
    pem = "-----BEGIN PRIVATE KEY-----\nfirst\nsecond\n-----END PRIVATE KEY-----\n"
    refused = runner.invoke(app, ["admin", "push-secret", "set", "production"], input=pem)
    assert refused.exit_code != 0
    assert "--value-stdin" in refused.output
    assert requests == []
    stored = runner.invoke(app, ["admin", "push-secret", "set", "production", "--value-stdin"], input=pem)
    assert stored.exit_code == 0, stored.output
    assert [r.method for r in requests] == ["PUT"]
    assert json.loads(requests[0].content)["value"] == pem.strip()
