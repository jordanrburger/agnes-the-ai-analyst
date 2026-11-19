from unittest.mock import patch

import httpx
import pytest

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


def _revoke(rows, ident):
    deleted: list[str] = []

    def fake_delete(path, **_kwargs):
        deleted.append(path)
        return httpx.Response(204)

    with (
        patch("cli.commands.tokens.api_get", return_value=httpx.Response(200, json=rows)),
        patch("cli.commands.tokens.api_delete", side_effect=fake_delete),
    ):
        result = runner.invoke(app, ["auth", "token", "revoke", ident])
    return result, deleted


def test_name_skips_revoked_token_and_revokes_the_active_one():
    result, deleted = _revoke([NEW_REVOKED, OLD_ACTIVE], NAME)
    assert result.exit_code == 0, result.output
    assert deleted == [f"/auth/tokens/{OLD_ACTIVE['id']}"]


def test_ambiguous_name_is_refused_without_revoking():
    result, deleted = _revoke([NEWER_ACTIVE, NEW_REVOKED, OLD_ACTIVE], NAME)
    assert result.exit_code == 1
    assert deleted == []
    assert OLD_ACTIVE["id"] in result.output and NEWER_ACTIVE["id"] in result.output
    assert NEW_REVOKED["id"] not in result.output


def test_only_revoked_matches_is_not_reported_as_success():
    result, deleted = _revoke([NEW_REVOKED], NAME)
    assert result.exit_code == 1
    assert deleted == []
    assert "Revoked token" not in result.output


def test_exact_id_wins_over_name_collision():
    result, deleted = _revoke([NEWER_ACTIVE, OLD_ACTIVE], OLD_ACTIVE["id"])
    assert result.exit_code == 0, result.output
    assert deleted == [f"/auth/tokens/{OLD_ACTIVE['id']}"]
