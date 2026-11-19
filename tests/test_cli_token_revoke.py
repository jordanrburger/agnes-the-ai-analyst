import httpx
import pytest

from cli import client as cli_client
from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

NAME = "Agnes CLI (example)"
OLD_ACTIVE = {
    "id": "aaaaaaaa-0000-0000-0000-000000000001",
    "name": NAME,
    "prefix": "aaaaaaaa",
    "created_at": "2026-11-01T10:00:00",
    "expires_at": None,
    "revoked_at": None,
}
NEW_REVOKED = {
    "id": "bbbbbbbb-0000-0000-0000-000000000002",
    "name": NAME,
    "prefix": "bbbbbbbb",
    "created_at": "2026-11-02T10:00:00",
    "expires_at": None,
    "revoked_at": "2026-11-03T10:00:00",
}
NEWER_ACTIVE = {**OLD_ACTIVE, "id": "cccccccc-0000-0000-0000-000000000003", "prefix": "cccccccc"}


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path / "local"))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    (tmp_path / "config").mkdir()
    (tmp_path / "local").mkdir()
    yield tmp_path


def _revoke(monkeypatch, rows, ident):
    deleted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/auth/tokens":
            return httpx.Response(200, json=rows)
        if request.method == "DELETE" and request.url.path.startswith("/auth/tokens/"):
            deleted.append(request.url.path.removeprefix("/auth/tokens/"))
            return httpx.Response(204)
        return httpx.Response(404, json={"detail": "unexpected request"})

    def fake_get_client(timeout: float = 30.0) -> httpx.Client:
        return httpx.Client(base_url="http://agnes.test", transport=httpx.MockTransport(handler), timeout=timeout)

    monkeypatch.setattr(cli_client, "get_client", fake_get_client)
    result = runner.invoke(app, ["auth", "token", "revoke", ident])
    return result, deleted


def test_name_skips_revoked_token_and_revokes_the_active_one(monkeypatch):
    result, deleted = _revoke(monkeypatch, [NEW_REVOKED, OLD_ACTIVE], NAME)
    assert result.exit_code == 0, result.output
    assert deleted == [OLD_ACTIVE["id"]]


def test_ambiguous_name_is_refused_without_revoking(monkeypatch):
    result, deleted = _revoke(monkeypatch, [NEWER_ACTIVE, NEW_REVOKED, OLD_ACTIVE], NAME)
    assert result.exit_code == 1
    assert deleted == []
    assert OLD_ACTIVE["id"] in result.output and NEWER_ACTIVE["id"] in result.output
    assert NEW_REVOKED["id"] not in result.output


def test_only_revoked_matches_is_not_reported_as_success(monkeypatch):
    result, deleted = _revoke(monkeypatch, [NEW_REVOKED], NAME)
    assert result.exit_code == 1
    assert deleted == []
    assert "Revoked token" not in result.output


def test_exact_id_wins_over_a_token_named_like_it(monkeypatch):
    decoy = {**NEWER_ACTIVE, "name": OLD_ACTIVE["id"]}
    result, deleted = _revoke(monkeypatch, [decoy, OLD_ACTIVE], OLD_ACTIVE["id"])
    assert result.exit_code == 0, result.output
    assert deleted == [OLD_ACTIVE["id"]]


def test_revoked_id_does_not_fall_through_to_a_token_named_like_it(monkeypatch):
    decoy = {**NEWER_ACTIVE, "name": NEW_REVOKED["id"]}
    result, deleted = _revoke(monkeypatch, [decoy, NEW_REVOKED], NEW_REVOKED["id"])
    assert result.exit_code == 1
    assert deleted == []
