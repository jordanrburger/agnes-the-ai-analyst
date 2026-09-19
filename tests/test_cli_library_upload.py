"""agnes library upload — the Library's own upload, not the chat one (spec §5.10).

Library upload is NOT a new endpoint: it composes the same two calls the
web's "+ Add -> Upload a file" modal makes (`POST /api/collections` +
`POST /api/collections/{id}/files`, already exercised by `agnes collections
upload`) and then reads the new row back through `GET /api/library/{kind}/{id}`
(Task 3) so `--json` prints the exact `{row, detail, access}` envelope
`agnes library show` does (task-11 review I-3).

Fix round 1 (task-11-review.md) changed three behaviors from the original
implementation:
- I-1: a 422 on the file POST (one or more files rejected) is now SUCCESS,
  like the web modal — the collection exists and its `detail.files` carries
  each file's own `processing_status`/`processing_detail`. Any OTHER file-
  POST failure (413, 415, network, 5xx) deletes the just-created collection
  best-effort and reports whether that cleanup worked.
- I-2: a 409 on the COLLECTION POST (name/slug conflict) gets a typed
  `collection_name_conflict` error with `reason: "slug_conflict"` and a
  `--as`/`agnes library list` hint, instead of a raw `request_failed`.
- I-4: the default collection name strips only the file's last extension
  (`notes.md` -> `notes`), matching the web modal's own single-file default.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import httpx
from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


def _json_response(status: int, body, url: str, *, method: str = "POST") -> httpx.Response:
    return httpx.Response(status, json=body, request=httpx.Request(method, url))


def _library_envelope(*, files: list[dict] | None = None) -> dict:
    """The `{row, detail, access}` envelope `GET /api/library/files/{id}`
    returns (spec §5.2) — the same shape `agnes library show` prints, which
    is what `agnes library upload --json` must print too (task-11 review
    I-3). `detail.files` is where a rejected file's status/reason lives."""
    return {
        "row": {
            "key": "files:col1",
            "kind": "files",
            "id": "col1",
            "name": "notes",
            "description": "",
            "backing": {"service": "stack_artefacts", "type": "files"},
            "owner": {"kind": "me", "label": "You", "name": None, "is_me": True},
            "sharing": {"kind": "private", "label": "Private"},
            "access": {
                "member": True,
                "requirement": "none",
                "label": "Your agents use this",
                "actions": {
                    "add": {"available": False, "reason": "already_member", "label": None},
                    "remove": {"available": True, "reason": None, "label": "Remove"},
                },
            },
            "detail_path": "/library/col1",
        },
        "detail": {
            "id": "col1",
            "name": "notes",
            "files": files
            if files is not None
            else [{"file_id": "f1", "filename": "notes.md", "processing_status": "pending"}],
            "files_total": 1,
            "files_truncated": False,
        },
        "access": {
            "member": True,
            "requirement": "none",
            "label": "Your agents use this",
            "actions": {
                "add": {"available": False, "reason": "already_member", "label": None},
                "remove": {"available": True, "reason": None, "label": "Remove"},
            },
        },
    }


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_upload_creates_a_collection_then_uploads_then_returns_the_envelope(monkeypatch, tmp_path):
    src = tmp_path / "notes.md"
    src.write_text("hello")
    calls = []

    monkeypatch.setattr(
        "cli.commands.library.api_post_json",
        lambda path, payload: calls.append((path, payload)) or {"id": "col1", "name": "notes"},
    )
    monkeypatch.setattr(
        "cli.commands.library.api_post_multipart",
        lambda path, files, data=None: (
            calls.append((path, "multipart"))
            or [{"filename": "notes.md", "file_id": "f1", "processing_status": "pending"}]
        ),
    )
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **p: _library_envelope())

    result = runner.invoke(app, ["library", "upload", str(src), "--json"])
    assert result.exit_code == 0, result.stdout
    assert calls[0][0] == "/api/collections"
    # I-4: the default name strips the file's last extension, matching the
    # web upload modal's own default ("notes.md" -> "notes"), NOT the raw
    # filename.
    assert calls[0][1] == {"name": "notes"}
    assert calls[1][0] == "/api/collections/col1/files"

    # I-3: the full {row, detail, access} envelope, byte-identical to what
    # `agnes library show files col1` would print — not a bare row.
    body = json.loads(result.stdout)
    assert body == _library_envelope()
    assert body["row"]["kind"] == "files"
    assert body["detail"]["files"][0]["processing_status"] == "pending"


def test_upload_human_output_names_the_file_and_row(monkeypatch, tmp_path):
    src = tmp_path / "notes.md"
    src.write_text("hello")

    monkeypatch.setattr("cli.commands.library.api_post_json", lambda path, payload: {"id": "col1"})
    monkeypatch.setattr(
        "cli.commands.library.api_post_multipart",
        lambda path, files, data=None: [{"filename": "notes.md", "file_id": "f1", "processing_status": "pending"}],
    )
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **p: _library_envelope())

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
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **p: _library_envelope())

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


def test_a_directory_is_refused_not_uploaded(monkeypatch, tmp_path):
    """task-11 review M-2: boom fixtures, not just an exit-code check — this
    must fail on Typer's own `dir_okay=False` validation, never by falling
    through to a real (or merely absent) network call."""

    def _boom(*a, **k):
        raise AssertionError("a directory must never reach an HTTP call")

    monkeypatch.setattr("cli.commands.library.api_post_json", _boom)
    monkeypatch.setattr("cli.commands.library.api_post_multipart", _boom)
    result = runner.invoke(app, ["library", "upload", str(tmp_path)])
    assert result.exit_code != 0


def test_unreadable_file_fails_before_any_request(monkeypatch, tmp_path):
    """task-11 review M-3: the file is opened BEFORE the collection is
    created, so a file that cannot be read (a blocking special file, a
    permission error, …) never leaves an orphan collection behind. The
    command streams the handle rather than reading the bytes up front
    (Devin #2529 round 5), so OPENING is what this pins now — the property
    is the same one.

    Patches `Path.open` narrowly (only for THIS test's own path, delegating
    to the real implementation for everything else — the harness's own
    shell-config guard trips on an unscoped patch touching unrelated reads
    during teardown) rather than a real special file, which isn't portable
    across CI platforms."""
    src = tmp_path / "notes.md"
    src.write_text("hello")
    original_open = Path.open

    def _guarded_open(self, *args, **kwargs):
        if self == src:
            raise OSError("boom")
        return original_open(self, *args, **kwargs)

    def _boom(*a, **k):
        raise AssertionError("no request may be made when the file cannot be read")

    monkeypatch.setattr("cli.commands.library.api_post_json", _boom)
    monkeypatch.setattr("cli.commands.library.api_post_multipart", _boom)
    monkeypatch.setattr(Path, "open", _guarded_open)

    result = runner.invoke(app, ["library", "upload", str(src)])
    assert result.exit_code != 0


# ---------------------------------------------------------------------------
# I-4: default row name strips only the LAST extension, like the web modal.
# ---------------------------------------------------------------------------


def test_default_row_name_strips_only_the_last_extension():
    from cli.commands.library import _default_row_name

    assert _default_row_name("notes.md") == "notes"
    assert _default_row_name("report.tar.gz") == "report.tar"
    # A dotfile's "extension" is the whole name — the web's own regex
    # leaves it untouched via its `|| files[0].name` fallback; so does this.
    assert _default_row_name(".env") == ".env"
    assert _default_row_name("no_extension") == "no_extension"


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
            _json_response(201, {"id": "col9", "name": "hello"}, "http://example.test/api/collections"),
            _json_response(
                201,
                [{"filename": "hello.txt", "file_id": "cf_1", "processing_status": "pending"}],
                "http://example.test/api/collections/col9/files",
            ),
        ]
        monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **p: _library_envelope())
        result = runner.invoke(app, ["library", "upload", str(src), "--json"])

    assert result.exit_code == 0, result.stdout
    assert mock_post.call_count == 2

    create_call = mock_post.call_args_list[0]
    assert create_call.args[0] == "http://example.test/api/collections"
    # I-4: "hello.txt" -> "hello" (extension stripped), not the raw filename.
    assert create_call.kwargs["json"] == {"name": "hello"}

    upload_call = mock_post.call_args_list[1]
    assert upload_call.args[0] == "http://example.test/api/collections/col9/files"
    sent_files = upload_call.kwargs["files"]
    assert "files" in sent_files
    fname, payload, ctype = sent_files["files"]
    assert fname == "hello.txt"
    # A handle, not bytes (Devin #2529 round 5): the multipart client streams
    # it, so the command never holds the whole file in memory. It is closed
    # by now (the command owns its lifetime), so the content is checked at
    # the source — `test_upload_streams_the_file_instead_of_reading_it_into_
    # memory` below asserts the handle's state DURING the call.
    assert hasattr(payload, "read"), f"the file must be streamed, not buffered: {type(payload)!r}"
    assert Path(payload.name) == src
    assert src.read_bytes() == b"hello world"
    assert ctype == "application/octet-stream"


# ---------------------------------------------------------------------------
# I-1: 422 is success (mirrors the web modal); any other file-POST failure
# deletes the orphan collection best-effort and reports the outcome.
# ---------------------------------------------------------------------------


def test_upload_422_rejected_file_is_success_like_the_web(monkeypatch, tmp_path):
    src = tmp_path / "blob.dwg"
    src.write_bytes(b"binary")

    monkeypatch.setattr("cli.commands.library.api_post_json", lambda path, payload: {"id": "col1"})

    from cli.v2_client import V2ClientError

    def _rejected(path, files, data=None):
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

    monkeypatch.setattr("cli.commands.library.api_post_multipart", _rejected)
    monkeypatch.setattr(
        "cli.commands.library.api_get_json",
        lambda path, **p: _library_envelope(
            files=[
                {
                    "file_id": "f1",
                    "filename": "blob.dwg",
                    "processing_status": "rejected",
                    "processing_detail": '{"reason": "unsupported_type"}',
                }
            ]
        ),
    )

    result = runner.invoke(app, ["library", "upload", str(src), "--json"])
    # SUCCESS, not exit 1 — the collection exists, same as the web.
    assert result.exit_code == 0, result.stdout
    body = json.loads(result.stdout)
    assert body["row"]["id"] == "col1"
    assert body["detail"]["files"][0]["processing_status"] == "rejected"


def test_upload_422_rejected_file_human_output_flags_the_reason(monkeypatch, tmp_path):
    src = tmp_path / "blob.dwg"
    src.write_bytes(b"binary")

    monkeypatch.setattr("cli.commands.library.api_post_json", lambda path, payload: {"id": "col1"})

    from cli.v2_client import V2ClientError

    def _rejected(path, files, data=None):
        raise V2ClientError(status_code=422, body=[{"filename": "blob.dwg", "processing_status": "rejected"}])

    monkeypatch.setattr("cli.commands.library.api_post_multipart", _rejected)
    monkeypatch.setattr(
        "cli.commands.library.api_get_json",
        lambda path, **p: _library_envelope(
            files=[
                {
                    "file_id": "f1",
                    "filename": "blob.dwg",
                    "processing_status": "rejected",
                    "processing_detail": '{"reason": "unsupported_type"}',
                }
            ]
        ),
    )

    result = runner.invoke(app, ["library", "upload", str(src)])
    assert result.exit_code == 0, result.stdout
    assert "rejected" in result.output
    assert "unsupported_type" in result.output


def test_upload_413_with_cleanup_ok_deletes_the_orphan_and_says_so(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("cli.v2_client.get_server_url", lambda: "http://example.test")
    monkeypatch.setattr("cli.v2_client.get_token", lambda: "tok")

    src = tmp_path / "huge.bin"
    src.write_bytes(b"x" * 10)

    with (
        patch("cli.v2_client.httpx.post", autospec=True) as mock_post,
        patch("cli.v2_client.httpx.delete", autospec=True) as mock_delete,
    ):
        mock_post.side_effect = [
            _json_response(201, {"id": "col1"}, "http://example.test/api/collections"),
            _json_response(
                413, {"detail": "file_too_large:max_1_bytes"}, "http://example.test/api/collections/col1/files"
            ),
        ]
        mock_delete.return_value = httpx.Response(
            204, request=httpx.Request("DELETE", "http://example.test/api/collections/col1")
        )
        result = runner.invoke(app, ["library", "upload", str(src), "--json"])

    assert result.exit_code == 1
    mock_delete.assert_called_once()
    assert mock_delete.call_args.args[0] == "http://example.test/api/collections/col1"

    body = json.loads(result.stdout)
    assert body["error"]
    assert "message" in body
    assert body["collection_id"] == "col1"
    assert body["collection_deleted"] is True


def test_upload_413_with_cleanup_failed_says_so_and_names_the_manual_fix(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("cli.v2_client.get_server_url", lambda: "http://example.test")
    monkeypatch.setattr("cli.v2_client.get_token", lambda: "tok")

    src = tmp_path / "huge.bin"
    src.write_bytes(b"x" * 10)

    with (
        patch("cli.v2_client.httpx.post", autospec=True) as mock_post,
        patch("cli.v2_client.httpx.delete", autospec=True) as mock_delete,
    ):
        mock_post.side_effect = [
            _json_response(201, {"id": "col1"}, "http://example.test/api/collections"),
            _json_response(
                413, {"detail": "file_too_large:max_1_bytes"}, "http://example.test/api/collections/col1/files"
            ),
        ]
        mock_delete.return_value = httpx.Response(
            500, json={"detail": "boom"}, request=httpx.Request("DELETE", "http://example.test/api/collections/col1")
        )
        result = runner.invoke(app, ["library", "upload", str(src), "--json"])

    assert result.exit_code == 1
    mock_delete.assert_called_once()

    body = json.loads(result.stdout)
    assert body["collection_id"] == "col1"
    assert body["collection_deleted"] is False
    assert "agnes collections rm col1" in body["message"]


# ---------------------------------------------------------------------------
# I-2: a 409 name/slug conflict on the FIRST call gets a typed reason and a
# next step, never a raw `request_failed`.
# ---------------------------------------------------------------------------


def test_upload_409_slug_conflict_gets_a_typed_reason_and_hint(monkeypatch, tmp_path):
    src = tmp_path / "notes.md"
    src.write_text("hello")

    from cli.v2_client import V2ClientError

    def _conflict(path, payload):
        raise V2ClientError(status_code=409, body={"detail": "collection_slug_conflict:notes"})

    monkeypatch.setattr("cli.commands.library.api_post_json", _conflict)

    def _boom(*a, **k):
        raise AssertionError("must not upload after the collection create 409'd")

    monkeypatch.setattr("cli.commands.library.api_post_multipart", _boom)

    result = runner.invoke(app, ["library", "upload", str(src), "--json"])
    assert result.exit_code == 1
    body = json.loads(result.stdout)
    assert body["error"] == "collection_name_conflict"
    assert body["reason"] == "slug_conflict"
    assert "--as" in body["message"]


def test_upload_409_slug_conflict_human_output_names_the_next_step(monkeypatch, tmp_path):
    src = tmp_path / "notes.md"
    src.write_text("hello")

    from cli.v2_client import V2ClientError

    def _conflict(path, payload):
        raise V2ClientError(status_code=409, body={"detail": "collection_slug_conflict:notes"})

    monkeypatch.setattr("cli.commands.library.api_post_json", _conflict)
    monkeypatch.setattr(
        "cli.commands.library.api_post_multipart",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not upload after a 409")),
    )

    result = runner.invoke(app, ["library", "upload", str(src)])
    assert result.exit_code == 1
    assert "--as" in result.output
    assert "slug_conflict" in result.output


# ---------------------------------------------------------------------------
# A structured Library refusal on the collection-create call itself.
# ---------------------------------------------------------------------------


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


def test_upload_streams_the_file_instead_of_reading_it_into_memory(monkeypatch, tmp_path):
    """Devin #2529 round 5: `library upload` used `path.read_bytes()`, so a
    large upload cost its own size in memory before the first byte left. The
    handle must reach the multipart client unread — and the command must
    still fail BEFORE creating a collection when the path cannot be opened
    (task-11 review M-3), which opening it up front preserves."""
    import io

    src = tmp_path / "big.bin"
    src.write_bytes(b"x" * (4 * 1024 * 1024))

    seen: dict = {}

    def _fake_multipart(path, *, files=None, data=None):
        payload = files["files"][1]
        seen["type"] = type(payload)
        seen["is_file"] = isinstance(payload, io.IOBase)
        # Nothing has consumed it yet: the client streams from position 0.
        seen["pos"] = payload.tell()
        return [{"filename": "big.bin", "file_id": "cf_1", "processing_status": "pending"}]

    monkeypatch.setattr("cli.commands.library.api_post_json", lambda path, payload: {"id": "col1"})
    monkeypatch.setattr("cli.commands.library.api_post_multipart", _fake_multipart)
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **p: _library_envelope())

    result = runner.invoke(app, ["library", "upload", str(src), "--json"])
    assert result.exit_code == 0, result.stdout
    assert seen["is_file"], f"expected a file object, got {seen['type']!r}"
    assert seen["pos"] == 0


def test_upload_of_an_unreadable_path_never_creates_a_collection(monkeypatch, tmp_path):
    """The property `path.read_bytes()` used to provide, kept by opening the
    file before the first request."""
    created: list = []
    monkeypatch.setattr(
        "cli.commands.library.api_post_json", lambda path, payload: created.append(payload) or {"id": "col1"}
    )
    result = runner.invoke(app, ["library", "upload", str(tmp_path / "missing.txt"), "--json"])
    assert result.exit_code != 0
    assert created == [], "an unopenable file must fail before a collection exists"
