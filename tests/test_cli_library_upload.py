"""agnes library upload — the Library's own upload, not the chat one (spec §5.10).

Library upload is NOT a new endpoint: it composes the same two calls the
web's "+ Add -> Upload a file" modal makes (`POST /api/collections` +
`POST /api/collections/{id}/files`, already exercised by `agnes collections
upload`) and then reads the new row back through `GET /api/library/{kind}/{id}`
(Task 3) so the CLI returns the exact wire shape the web Library renders.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import httpx
from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


def _json_response(status: int, body, url: str) -> httpx.Response:
    return httpx.Response(status, json=body, request=httpx.Request("POST", url))


def _library_row(*, add_available: bool = False, add_reason: str | None = "already_member") -> dict:
    return {
        "row": {
            "key": "files:col1",
            "kind": "files",
            "id": "col1",
            "name": "notes.md",
            "description": "",
            "backing": {"service": "stack_artefacts", "type": "files"},
            "owner": {"kind": "me", "label": "You", "name": None, "is_me": True},
            "sharing": {"kind": "private", "label": "Private"},
            "access": {
                "member": True,
                "requirement": "none",
                "label": "Your agents use this",
                "actions": {
                    "add": {"available": add_available, "reason": add_reason, "label": None},
                    "remove": {"available": True, "reason": None, "label": "Remove"},
                },
            },
            "detail_path": "/library/col1",
        }
    }


# ---------------------------------------------------------------------------
# Happy path — module-level mocks per the task brief, asserting call order
# and the exact request paths.
# ---------------------------------------------------------------------------


def test_upload_creates_a_collection_then_uploads_then_returns_the_row(monkeypatch, tmp_path):
    src = tmp_path / "notes.md"
    src.write_text("hello")
    calls = []

    monkeypatch.setattr(
        "cli.commands.library.api_post_json",
        lambda path, payload: calls.append((path, payload)) or {"id": "col1", "name": "notes.md"},
    )
    monkeypatch.setattr(
        "cli.commands.library.api_post_multipart",
        lambda path, files, data=None: (
            calls.append((path, "multipart"))
            or [{"filename": "notes.md", "file_id": "f1", "processing_status": "pending"}]
        ),
    )
    monkeypatch.setattr(
        "cli.commands.library.api_get_json",
        lambda path, **p: _library_row(),
    )

    result = runner.invoke(app, ["library", "upload", str(src), "--json"])
    assert result.exit_code == 0, result.stdout
    assert calls[0][0] == "/api/collections"
    assert calls[0][1] == {"name": "notes.md"}
    assert calls[1][0] == "/api/collections/col1/files"
    row = json.loads(result.stdout)
    assert row["kind"] == "files"
    assert row["id"] == "col1"


def test_upload_human_output_names_the_file_and_row(monkeypatch, tmp_path):
    src = tmp_path / "notes.md"
    src.write_text("hello")

    monkeypatch.setattr("cli.commands.library.api_post_json", lambda path, payload: {"id": "col1"})
    monkeypatch.setattr(
        "cli.commands.library.api_post_multipart",
        lambda path, files, data=None: [{"filename": "notes.md", "file_id": "f1", "processing_status": "pending"}],
    )
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **p: _library_row())

    result = runner.invoke(app, ["library", "upload", str(src)])
    assert result.exit_code == 0, result.stdout
    assert "notes.md" in result.stdout
    assert "files/col1" in result.stdout


def test_upload_as_names_the_collection_and_still_uses_the_real_filename(monkeypatch, tmp_path):
    src = tmp_path / "raw_export.md"
    src.write_text("hello")
    calls = []

    monkeypatch.setattr(
        "cli.commands.library.api_post_json",
        lambda path, payload: calls.append(("create", payload)) or {"id": "col2"},
    )

    def _fake_multipart(path, files, data=None):
        calls.append(("upload", path, files))
        return [{"filename": files["files"][0], "file_id": "f2", "processing_status": "pending"}]

    monkeypatch.setattr("cli.commands.library.api_post_multipart", _fake_multipart)
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **p: _library_row())

    result = runner.invoke(app, ["library", "upload", str(src), "--as", "Quarterly Notes"])
    assert result.exit_code == 0, result.stdout
    assert calls[0] == ("create", {"name": "Quarterly Notes"})
    # The collection is renamed, but the uploaded file keeps its own real
    # filename — the multipart body is the actual file on disk, not the
    # display name.
    assert calls[1][2]["files"][0] == "raw_export.md"


def test_a_missing_file_fails_before_any_request(monkeypatch, tmp_path):
    def _boom(*a, **k):
        raise AssertionError("no request may be made for a path that does not exist")

    monkeypatch.setattr("cli.commands.library.api_post_json", _boom)
    monkeypatch.setattr("cli.commands.library.api_post_multipart", _boom)
    result = runner.invoke(app, ["library", "upload", str(tmp_path / "nope.md")])
    assert result.exit_code != 0


def test_a_directory_is_refused_not_uploaded(tmp_path):
    result = runner.invoke(app, ["library", "upload", str(tmp_path)])
    assert result.exit_code != 0


# ---------------------------------------------------------------------------
# Real HTTP boundary (autospec) — proves the multipart body actually carries
# the file's bytes and filename, not just that some call happened.
# ---------------------------------------------------------------------------


def test_upload_multipart_body_carries_the_real_file_bytes(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("cli.v2_client.get_server_url", lambda: "http://example.test")
    monkeypatch.setattr("cli.v2_client.get_token", lambda: "tok")

    src = tmp_path / "hello.txt"
    src.write_bytes(b"hello world")

    with patch("cli.v2_client.httpx.post", autospec=True) as mock_post:
        mock_post.side_effect = [
            _json_response(201, {"id": "col9", "name": "hello.txt"}, "http://example.test/api/collections"),
            _json_response(
                201,
                [{"filename": "hello.txt", "file_id": "cf_1", "processing_status": "pending"}],
                "http://example.test/api/collections/col9/files",
            ),
        ]
        monkeypatch.setattr(
            "cli.commands.library.api_get_json",
            lambda path, **p: _library_row(),
        )
        result = runner.invoke(app, ["library", "upload", str(src), "--json"])

    assert result.exit_code == 0, result.stdout
    assert mock_post.call_count == 2

    create_call = mock_post.call_args_list[0]
    assert create_call.args[0] == "http://example.test/api/collections"
    assert create_call.kwargs["json"] == {"name": "hello.txt"}

    upload_call = mock_post.call_args_list[1]
    assert upload_call.args[0] == "http://example.test/api/collections/col9/files"
    sent_files = upload_call.kwargs["files"]
    assert "files" in sent_files
    fname, fbytes, ctype = sent_files["files"]
    assert fname == "hello.txt"
    assert fbytes == b"hello world"
    assert ctype == "application/octet-stream"


# ---------------------------------------------------------------------------
# Typed error surfacing — 413 (too large), 415 / rejected uploads, and a
# structured Library refusal all stop the command and report cleanly.
# ---------------------------------------------------------------------------


def test_upload_413_from_the_server_is_a_typed_error_not_a_traceback(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("cli.v2_client.get_server_url", lambda: "http://example.test")
    monkeypatch.setattr("cli.v2_client.get_token", lambda: "tok")

    src = tmp_path / "huge.bin"
    src.write_bytes(b"x" * 10)

    with patch("cli.v2_client.httpx.post", autospec=True) as mock_post:
        mock_post.side_effect = [
            _json_response(201, {"id": "col1"}, "http://example.test/api/collections"),
            _json_response(
                413, {"detail": "file_too_large:max_1_bytes"}, "http://example.test/api/collections/col1/files"
            ),
        ]
        result = runner.invoke(app, ["library", "upload", str(src), "--json"])

    assert result.exit_code == 1
    body = json.loads(result.stdout)
    assert body["error"]
    assert "message" in body


def test_upload_rejected_file_422_surfaces_the_rejection_reason(monkeypatch, tmp_path):
    src = tmp_path / "blob.dwg"
    src.write_bytes(b"binary")

    monkeypatch.setattr("cli.commands.library.api_post_json", lambda path, payload: {"id": "col1"})

    from cli.v2_client import V2ClientError

    def _boom(path, files, data=None):
        raise V2ClientError(
            status_code=422,
            body=[
                {
                    "filename": "blob.dwg",
                    "file_id": "f1",
                    "processing_status": "rejected",
                    "processing_detail": '{"reason": "unsupported_type", "filename": "blob.dwg"}',
                }
            ],
        )

    monkeypatch.setattr("cli.commands.library.api_post_multipart", _boom)

    result = runner.invoke(app, ["library", "upload", str(src), "--json"])
    assert result.exit_code == 1
    body = json.loads(result.stdout)
    assert body["reason"] == "unsupported_type"


def test_upload_refused_by_library_access_prints_the_typed_reason(monkeypatch, tmp_path):
    """`unsupported_action` (spec §5.2) reaches the CLI as a typed
    `V2ClientError` from `POST /api/collections` itself — e.g. an instance
    that has disabled personal uploads for this caller's group. The CLI
    must stop and print the server's reason, never fabricate its own."""
    src = tmp_path / "notes.md"
    src.write_text("hello")

    from cli.v2_client import V2ClientError

    def _refused(path, payload):
        raise V2ClientError(
            status_code=403,
            body={
                "detail": {
                    "error": "unsupported_action",
                    "message": "Uploads are disabled for your group.",
                    "reason": "admin_only",
                }
            },
        )

    monkeypatch.setattr("cli.commands.library.api_post_json", _refused)

    def _boom(*a, **k):
        raise AssertionError("must not upload after the collection create was refused")

    monkeypatch.setattr("cli.commands.library.api_post_multipart", _boom)

    result = runner.invoke(app, ["library", "upload", str(src), "--json"])
    assert result.exit_code == 1
    body = json.loads(result.stdout)
    assert body["error"] == "unsupported_action"
    assert body["reason"] == "admin_only"
