"""Tests for `agnes collections` CLI commands.

All network calls are monkeypatched — no running server required.
Covers: create, list, show, upload (multipart), rm.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from cli.commands.collections import collections_app
from tests._cli import CliRunner

runner = CliRunner()


# ---------------------------------------------------------------------------
# Help smoke test
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# create
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------


def test_list_names_the_mirrored_source(monkeypatch):
    """The SOURCE column: a collection a connector mirrors says which system
    and folder (the server's `source.label`), a hand-uploaded one says
    "uploaded" — so `agnes collections list` answers "is 00_Customers the
    SharePoint mirror?" without opening anything (TEAG-21)."""
    body = {
        "items": [
            {
                "id": "col_sp",
                "slug": "customers",
                "name": "00_Customers",
                "description": None,
                "source": {
                    "type": "sharepoint",
                    "type_label": "SharePoint",
                    "connection_id": "conn-1",
                    "connection_name": "Corp SharePoint",
                    "paths": ["Shared Documents/00_Customers"],
                    "label": "SharePoint · Corp SharePoint · Shared Documents/00_Customers",
                },
                "created_by": "u",
                "created_at": None,
                "updated_at": None,
            },
            {
                "id": "col_up",
                "slug": "notes",
                "name": "Notes",
                "description": None,
                "source": None,
                "created_by": "u",
                "created_at": None,
                "updated_at": None,
            },
        ]
    }
    with patch("cli.commands.collections.api_get_json", return_value=body):
        r = runner.invoke(collections_app, ["list"])
    assert r.exit_code == 0, r.output
    assert "SOURCE" in r.output
    sp_line = next(line for line in r.output.splitlines() if "col_sp" in line)
    assert "SharePoint · Corp SharePoint · Shared Documents/00_Customers" in sp_line
    up_line = next(line for line in r.output.splitlines() if "col_up" in line)
    assert "uploaded" in up_line


# ---------------------------------------------------------------------------
# show
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# show — pagination + search (files pagination/search, task D)
# ---------------------------------------------------------------------------


def _detail_body(**overrides) -> dict:
    body = {
        "id": "col_1",
        "slug": "s",
        "name": "N",
        "description": None,
        "created_by": "u",
        "created_at": None,
        "updated_at": None,
        "files": [],
    }
    body.update(overrides)
    return body


def test_show_blank_q_means_no_filter():
    """`--q ""` must be indistinguishable from omitting `--q` entirely — the
    `?corpus_id=` trap this file's neighbour already shipped once."""
    calls: list[tuple[str, dict]] = []

    def _fake_get(path, **params):
        calls.append((path, params))
        if path.endswith("/files"):
            return {"files": [], "total": 0, "limit": 25, "offset": 0}
        return _detail_body()

    with patch("cli.commands.collections.api_get_json", _fake_get):
        r = runner.invoke(collections_app, ["show", "col_1", "--q", ""])
    assert r.exit_code == 0, r.output

    files_calls = [c for c in calls if c[0].endswith("/files")]
    assert "q" not in files_calls[0][1]


# ---------------------------------------------------------------------------
# MCP `collection_get` — same pagination/search contract as `collections show`
# ---------------------------------------------------------------------------


class _FakeMcpResponse:
    def __init__(self, payload: dict, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)
        self.reason_phrase = "OK"
        self.request = None

    def json(self) -> dict:
        return self._payload


def _mcp_collection_get(**kwargs):
    """Invoke the registered `collection_get` foundation tool directly,
    with `httpx.AsyncClient.get` faked so no network/server is needed."""
    pytest.importorskip("mcp", reason="mcp package not installed")
    import app.api.mcp_http as mcp_mod

    calls: list[tuple[str, dict]] = []

    async def _fake_get(url, *, headers=None, params=None, timeout=None):
        calls.append((url, params or {}))
        if url.endswith("/files"):
            p = params or {}
            return _FakeMcpResponse(
                {"files": [], "total": 0, "limit": p.get("limit", 25), "offset": p.get("offset", 0)}
            )
        return {
            "id": "col_1",
            "slug": "s",
            "name": "N",
            "description": None,
            "created_by": "u",
            "created_at": None,
            "updated_at": None,
        }

    async def _fake_get_wrapped(url, *, headers=None, params=None, timeout=None):
        result = await _fake_get(url, headers=headers, params=params, timeout=timeout)
        return result if isinstance(result, _FakeMcpResponse) else _FakeMcpResponse(result)

    token = mcp_mod._current_token.set("tok")
    try:
        with patch("httpx.AsyncClient.get", AsyncMock(side_effect=_fake_get_wrapped)):
            result = asyncio.run(mcp_mod.collection_get(**kwargs))
    finally:
        mcp_mod._current_token.reset(token)
    return result, calls


def test_mcp_collection_get_blank_q_means_no_filter():
    _result, calls = _mcp_collection_get(collection_id="col_1", q="")

    files_calls = [c for c in calls if c[0].endswith("/files")]
    assert "q" not in files_calls[0][1]


# ---------------------------------------------------------------------------
# upload
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# rm
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# rm-file
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# reingest
# ---------------------------------------------------------------------------


def _fake_stream_writing(payload: bytes, calls: list):
    def _stream(path, dest, /, **params):
        calls.append((path, dest, params))
        Path(dest).write_bytes(payload)
        return len(payload)

    return _stream


def test_download_out_directory_receives_the_file_under_its_own_name(tmp_path):
    calls: list = []
    with (
        patch("cli.commands.collections.api_get_json", return_value={"filename": "../../sneaky.csv"}),
        patch("cli.commands.collections.api_get_stream", _fake_stream_writing(b"a,b", calls)),
    ):
        r = runner.invoke(collections_app, ["download", "col_1", "cf_1", "--out", str(tmp_path)])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "sneaky.csv").read_bytes() == b"a,b"


def test_download_refuses_to_overwrite_without_force(tmp_path):
    target = tmp_path / "keep.docx"
    target.write_bytes(b"mine")
    with patch("cli.commands.collections.api_get_stream") as stream:
        r = runner.invoke(collections_app, ["download", "col_1", "cf_1", "--out", str(target)])
    assert r.exit_code != 0
    assert "--force" in r.output
    assert target.read_bytes() == b"mine"
    stream.assert_not_called()


def test_download_force_overwrites(tmp_path):
    target = tmp_path / "keep.docx"
    target.write_bytes(b"mine")
    calls: list = []
    with patch("cli.commands.collections.api_get_stream", _fake_stream_writing(b"theirs", calls)):
        r = runner.invoke(collections_app, ["download", "col_1", "cf_1", "--out", str(target), "--force"])
    assert r.exit_code == 0, r.output
    assert calls[0][2]["overwrite"] is True
    assert target.read_bytes() == b"theirs"


def test_download_without_force_streams_in_no_clobber_mode(tmp_path):
    target = tmp_path / "fresh.docx"
    calls: list = []
    with patch("cli.commands.collections.api_get_stream", _fake_stream_writing(b"bytes", calls)):
        r = runner.invoke(collections_app, ["download", "col_1", "cf_1", "--out", str(target)])
    assert r.exit_code == 0, r.output
    assert calls[0][2]["overwrite"] is False


def test_download_refuses_a_file_that_appeared_while_streaming(tmp_path):
    target = tmp_path / "fresh.docx"
    with patch("cli.commands.collections.api_get_stream", side_effect=FileExistsError(str(target))):
        r = runner.invoke(collections_app, ["download", "col_1", "cf_1", "--out", str(target)])
    assert r.exit_code == 1
    assert "--force" in r.output


# ---------------------------------------------------------------------------
# Registration check — `agnes collections` must exist in the top-level app
# ---------------------------------------------------------------------------


def _reindex_status(state: str, **extra) -> dict:
    return {
        "job_id": "job_1",
        "state": state,
        "path": "Projects/Aurora",
        "started_at": None,
        "finished_at": None,
        "counts": None,
        "error": None,
        "up_to_date_as_of": None,
        **extra,
    }


def test_create_refusal_with_json_prints_error_and_message():
    from cli.v2_client import V2ClientError

    refusal = V2ClientError(
        status_code=422, body={"detail": [{"loc": ["body", "name"], "msg": "String should have at most 255 characters"}]}
    )
    with patch("cli.commands.collections.api_post_json", side_effect=refusal):
        r = runner.invoke(collections_app, ["create", "--name", "x" * 300, "--json"])

    assert r.exit_code == 1
    payload = json.loads(r.stdout)
    assert payload["error"] and "name" in payload["message"]


def test_reindex_folder_large_folder_answer_stays_json_with_json():
    from cli.v2_client import V2ClientError

    large = {"error": "folder_is_large", "path": "Projects", "files_in_folder": 12_000, "size_level": "notice"}

    with patch("cli.commands.collections.api_post_json", side_effect=V2ClientError(status_code=409, body=large)):
        r = runner.invoke(collections_app, ["reindex-folder", "col_1", "Projects", "--json"])

    assert r.exit_code == 1
    assert json.loads(r.stdout) == large


def test_reindex_folder_wait_that_runs_out_of_time_exits_nonzero(monkeypatch):
    monkeypatch.setattr("cli.commands.collections._REINDEX_POLL_S", 0)
    monkeypatch.setattr("cli.commands.collections._REINDEX_WAIT_S", 0)

    with (
        patch("cli.commands.collections.api_post_json", side_effect=AssertionError("must not post")),
        patch("cli.commands.collections.api_get_json", lambda path: _reindex_status("running")),
    ):
        r = runner.invoke(collections_app, ["reindex-folder", "col_1", "--job", "job_1", "--wait"])

    assert r.exit_code == 1
    assert "--job job_1 --wait" in r.output
