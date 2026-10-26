from __future__ import annotations

from unittest.mock import MagicMock, patch

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()
_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


def _resp(status_code, body=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = body if body is not None else {}
    r.text = str(body)
    return r


def test_ls_prints_a_table_and_totals():
    body = {
        "files": [{"path": "img/a.png", "content_type": "image/png", "size_bytes": 12}],
        "count": 1,
        "total_bytes": 12,
    }
    with patch("cli.commands.data_apps.api_get", return_value=_resp(200, body)) as get:
        result = runner.invoke(app, ["app", "files", "ls", "demo", "img", "--limit", "5"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with("/api/data-apps/demo/files", params={"limit": 5, "prefix": "img"})
    assert "img/a.png" in result.stdout
    assert "1 file(s), 12 bytes" in result.stdout


def test_ls_json_and_empty_hint():
    with patch("cli.commands.data_apps.api_get", return_value=_resp(200, {"files": [], "count": 0, "total_bytes": 0})):
        empty = runner.invoke(app, ["app", "files", "ls", "demo"])
        as_json = runner.invoke(app, ["app", "files", "ls", "demo", "--json"])
    assert "agnes app files put demo" in empty.stdout
    assert '"count": 0' in as_json.stdout


def test_put_sends_the_raw_bytes_with_the_guessed_type(tmp_path):
    source = tmp_path / "logo.png"
    source.write_bytes(_PNG)
    body = {
        "path": "brand/logo.png",
        "content_type": "image/png",
        "size_bytes": len(_PNG),
        "created": True,
        "serve_path": "_files/brand/logo.png",
    }
    with patch("cli.commands.data_apps.api_put", return_value=_resp(200, body)) as put:
        result = runner.invoke(app, ["app", "files", "put", "demo", str(source), "--as", "brand/logo.png"])
    assert result.exit_code == 0, result.output
    args, kwargs = put.call_args
    assert args[0] == "/api/data-apps/demo/files/brand/logo.png"
    assert kwargs["content"] == _PNG
    assert kwargs["headers"] == {"Content-Type": "image/png"}
    assert "Uploaded brand/logo.png" in result.stdout
    assert "_files/brand/logo.png" in result.stdout


def test_put_defaults_the_remote_path_to_the_file_name(tmp_path):
    source = tmp_path / "pic.jpeg"
    source.write_bytes(b"\xff\xd8\xff\xe0")
    body = {
        "path": "pic.jpeg",
        "content_type": "image/jpeg",
        "size_bytes": 4,
        "created": False,
        "serve_path": "_files/pic.jpeg",
    }
    with patch("cli.commands.data_apps.api_put", return_value=_resp(200, body)) as put:
        result = runner.invoke(app, ["app", "files", "put", "demo", str(source)])
    assert put.call_args.args[0] == "/api/data-apps/demo/files/pic.jpeg"
    assert "Replaced pic.jpeg" in result.stdout


def test_put_percent_encodes_the_path(tmp_path):
    source = tmp_path / "a.png"
    source.write_bytes(_PNG)
    with patch("cli.commands.data_apps.api_put", return_value=_resp(422, {"detail": {"error": "invalid_path"}})) as put:
        result = runner.invoke(app, ["app", "files", "put", "demo", str(source), "--as", "a b/c.png"])
    assert put.call_args.args[0] == "/api/data-apps/demo/files/a%20b/c.png"
    assert result.exit_code == 1
    assert "Invalid file path" in result.output


def test_put_missing_local_file_fails_before_any_request(tmp_path):
    with patch("cli.commands.data_apps.api_put") as put:
        result = runner.invoke(app, ["app", "files", "put", "demo", str(tmp_path / "nope.png")])
    assert result.exit_code == 1
    put.assert_not_called()


def test_put_failures_explain_themselves(tmp_path):
    source = tmp_path / "a.png"
    source.write_bytes(_PNG)
    cases = [
        (413, {"detail": {"error": "file_too_large", "max_bytes": 64}}, "max bytes: 64"),
        (413, {"detail": {"error": "files_quota_exceeded", "quota": "files", "limit": 2}}, "files limit: 2"),
        (415, {"detail": {"error": "content_type_not_allowed", "allowed": ["image/png"]}}, "allowed: image/png"),
        (
            503,
            {"detail": {"error": "data_app_files_unavailable", "reason": "object_store_not_configured"}},
            "File storage is not set up on this instance",
        ),
        (501, {"error": "requires_postgres_backend", "detail": "x"}, "Postgres"),
        (404, {"detail": "data_app_not_found"}, "agnes app list"),
    ]
    for status, body, expected in cases:
        with patch("cli.commands.data_apps.api_put", return_value=_resp(status, body)):
            result = runner.invoke(app, ["app", "files", "put", "demo", str(source)])
        assert result.exit_code == 1, (status, result.output)
        assert expected in result.output, (status, result.output)


def test_rm_asks_for_confirmation_unless_yes():
    with patch("cli.commands.data_apps.api_delete", return_value=_resp(204)) as delete:
        aborted = runner.invoke(app, ["app", "files", "rm", "demo", "img/a.png"], input="n\n")
        assert aborted.exit_code != 0
        delete.assert_not_called()
        done = runner.invoke(app, ["app", "files", "rm", "demo", "img/a.png", "--yes"])
    assert done.exit_code == 0, done.output
    delete.assert_called_once_with("/api/data-apps/demo/files/img/a.png")
    assert "Deleted img/a.png" in done.stdout


def test_rm_service_token_refusal_is_shown():
    with patch("cli.commands.data_apps.api_delete", return_value=_resp(403, {"detail": "service_token_cannot_delete"})):
        result = runner.invoke(app, ["app", "files", "rm", "demo", "a.png", "--yes"])
    assert result.exit_code == 1
    assert "cannot delete its files" in result.output


def test_rm_json():
    with patch("cli.commands.data_apps.api_delete", return_value=_resp(204)):
        result = runner.invoke(app, ["app", "files", "rm", "demo", "a.png", "--yes", "--json"])
    assert '"status": "deleted"' in result.stdout
