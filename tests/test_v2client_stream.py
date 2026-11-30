"""`cli/v2_client.py::api_get_stream` — the one helper that writes a server
response straight to disk (`agnes chat sessions files download`, store
bundle downloads).

Both behaviors pinned here are Devin Review findings on #2529: a failed
download must not destroy the file it was replacing, and a 401 on this
helper must speak the same typed credential vocabulary as every other verb.
"""

from __future__ import annotations

import io
from unittest.mock import patch

import httpx
import pytest

import cli.v2_client as v2
from cli.auth_errors import CredentialExpired, NotSignedIn
from cli.v2_client import V2ClientError


class _FakeStream:
    """`httpx.stream(...)`'s context manager over a canned response."""

    def __init__(self, response):
        self._response = response

    def __enter__(self):
        return self._response

    def __exit__(self, *exc):
        return False


def _response(status: int, *, chunks=(), content: bytes = b"", content_type: str = "application/json"):
    r = httpx.Response(status, content=content, headers={"content-type": content_type})
    if chunks:
        r.iter_bytes = lambda: iter(chunks)  # type: ignore[method-assign]
    return r


def _stream(response):
    return patch("cli.v2_client.httpx.stream", return_value=_FakeStream(response))


@pytest.fixture(autouse=True)
def _server_url():
    with patch("cli.v2_client.get_server_url", return_value="https://agnes.example"):
        with patch("cli.v2_client.get_token", return_value="tok"):
            yield


def test_a_mid_stream_failure_leaves_the_existing_file_intact(tmp_path):
    """The `--force` overwrite case: the destination already holds a
    complete file, and the replacement download dies halfway. The original
    content must still be there afterwards, and no partial file left behind."""
    dest = tmp_path / "report.csv"
    dest.write_bytes(b"the complete original export")

    def _boom():
        yield b"partial bytes"
        raise httpx.ReadError("connection dropped")

    resp = _response(200, chunks=_boom(), content_type="text/csv")
    with _stream(resp), pytest.raises(httpx.ReadError):
        v2.api_get_stream("/api/chat/sessions/c1/files/download", str(dest), path="report.csv")

    assert dest.read_bytes() == b"the complete original export"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["report.csv"], "no partial file may be left behind"


def test_a_successful_stream_replaces_the_destination(tmp_path):
    dest = tmp_path / "report.csv"
    dest.write_bytes(b"old")
    resp = _response(200, chunks=[b"new ", b"content"], content_type="text/csv")
    with _stream(resp):
        written = v2.api_get_stream("/api/x", str(dest))
    assert written == 11
    assert dest.read_bytes() == b"new content"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["report.csv"]


def test_no_clobber_mode_refuses_a_destination_that_appeared_mid_stream(tmp_path):
    dest = tmp_path / "report.csv"

    def _chunks():
        yield b"new "
        dest.write_bytes(b"theirs")
        yield b"content"

    resp = _response(200, chunks=[], content_type="text/csv")
    resp.iter_bytes = _chunks  # type: ignore[method-assign]
    with _stream(resp), pytest.raises(FileExistsError):
        v2.api_get_stream("/api/x", str(dest), overwrite=False)
    assert dest.read_bytes() == b"theirs"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["report.csv"]


def test_no_clobber_mode_writes_a_destination_nobody_else_created(tmp_path):
    dest = tmp_path / "report.csv"
    resp = _response(200, chunks=[b"new ", b"content"], content_type="text/csv")
    with _stream(resp):
        written = v2.api_get_stream("/api/x", str(dest), overwrite=False)
    assert written == 11
    assert dest.read_bytes() == b"new content"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["report.csv"]


def test_a_file_like_destination_still_works(tmp_path):
    dest = tmp_path / "out.bin"
    with dest.open("wb") as fh:
        resp = _response(200, chunks=[b"ab", b"cd"])
        with _stream(resp):
            written = v2.api_get_stream("/api/x", fh)
    assert written == 4
    assert dest.read_bytes() == b"abcd"


def test_a_401_with_no_credential_is_the_shared_not_signed_in_error(tmp_path):
    from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL

    import json

    resp = _response(401, chunks=[json.dumps({"detail": MISSING_AUTH_HEADER_DETAIL}).encode()])
    with _stream(resp), pytest.raises(NotSignedIn):
        v2.api_get_stream("/api/x", str(tmp_path / "f"))


def test_a_401_that_re_login_fixes_is_the_shared_expired_error(tmp_path):
    import json

    from src.auth_error_literals import REAUTH_FIXES_IT_DETAILS

    detail = sorted(REAUTH_FIXES_IT_DETAILS)[0]
    resp = _response(401, chunks=[json.dumps({"detail": detail}).encode()])
    with _stream(resp), pytest.raises(CredentialExpired):
        v2.api_get_stream("/api/x", str(tmp_path / "f"))


def test_a_non_401_error_is_still_a_plain_client_error(tmp_path):
    import json

    resp = _response(404, chunks=[json.dumps({"detail": {"error": "not_found"}}).encode()])
    with _stream(resp), pytest.raises(V2ClientError) as exc:
        v2.api_get_stream("/api/x", str(tmp_path / "f"))
    assert exc.value.status_code == 404
    assert not isinstance(exc.value, (NotSignedIn, CredentialExpired))
    assert not (tmp_path / "f").exists(), "an error response must not create the destination"


def test_an_overwritten_file_keeps_its_own_mode(tmp_path):
    """Devin #2529 round 3: `os.replace` swaps in the temp file's inode, so
    an existing destination's permissions are NOT carried over by itself —
    a 0600 secret came back 0644 and a 0755 script lost its execute bits
    after `--force`."""
    import os
    import stat

    for mode in (0o600, 0o755):
        dest = tmp_path / f"f{mode:o}"
        dest.write_bytes(b"old")
        os.chmod(dest, mode)
        resp = _response(200, chunks=[b"new"])
        with _stream(resp):
            v2.api_get_stream("/api/x", str(dest))
        assert dest.read_bytes() == b"new"
        assert stat.S_IMODE(dest.stat().st_mode) == mode


def test_a_new_file_gets_the_umask_derived_mode(tmp_path):
    """No destination to inherit from — the download must land with the mode
    `open(dest, "wb")` would have created, not `mkstemp`'s private 0600."""
    import os
    import stat

    dest = tmp_path / "fresh.bin"
    umask = os.umask(0)
    os.umask(umask)
    resp = _response(200, chunks=[b"data"])
    with _stream(resp):
        v2.api_get_stream("/api/x", str(dest))
    assert stat.S_IMODE(dest.stat().st_mode) == 0o666 & ~umask


def _arrow_response() -> httpx.Response:
    import pyarrow as pa

    sink = pa.BufferOutputStream()
    table = pa.table({"n": [1]})
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return httpx.Response(200, content=sink.getvalue().to_pybytes())


@pytest.mark.parametrize(
    ("target", "invoke", "response"),
    [
        ("post", lambda tmp: v2.api_post_arrow("/api/v2/scan", {}), _arrow_response()),
        ("post", lambda tmp: v2.api_post_multipart("/api/x", data={"a": "b"}), httpx.Response(200, json={})),
        ("put", lambda tmp: v2.api_put_multipart("/api/x", data={"a": "b"}), httpx.Response(200, json={})),
        ("stream", lambda tmp: v2.api_get_stream("/api/x", str(tmp / "out.bin")), _FakeStream(_response(200))),
    ],
)
@pytest.mark.parametrize(("env", "expected"), [("1800", 1800.0), (None, 600)])
def test_long_calls_follow_agnes_query_timeout(target, invoke, response, env, expected, monkeypatch, tmp_path):
    monkeypatch.delenv("AGNES_QUERY_TIMEOUT", raising=False)
    if env:
        monkeypatch.setenv("AGNES_QUERY_TIMEOUT", env)
    with patch(f"cli.v2_client.httpx.{target}", return_value=response) as sent:
        invoke(tmp_path)
    assert sent.call_args.kwargs["timeout"] == expected


def test_a_gzip_encoded_error_body_is_not_decoded_twice():
    import gzip
    import json

    payload = json.dumps({"detail": {"error": "file_not_found", "hint": "x" * 2000}}).encode()
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            404,
            content=gzip.compress(payload),
            headers={"content-type": "application/json", "content-encoding": "gzip"},
        )
    )
    client = httpx.Client(transport=transport)
    with patch("cli.v2_client.httpx.stream", side_effect=lambda *a, **k: client.stream(*a, **k)):
        with pytest.raises(V2ClientError) as exc:
            v2.api_get_stream("/x", io.BytesIO())
    assert exc.value.status_code == 404
    assert "file_not_found" in str(exc.value.body)


@pytest.mark.parametrize("overwrite", [True, False])
def test_a_download_lands_where_os_has_no_fchmod(tmp_path, monkeypatch, overwrite):
    dest = tmp_path / "report.csv"
    if overwrite:
        dest.write_bytes(b"old")
    monkeypatch.delattr("os.fchmod")
    resp = _response(200, chunks=[b"new ", b"content"], content_type="text/csv")
    with _stream(resp):
        written = v2.api_get_stream("/api/x", str(dest), overwrite=overwrite)
    assert written == 11
    assert dest.read_bytes() == b"new content"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["report.csv"]
