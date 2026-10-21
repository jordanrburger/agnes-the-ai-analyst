"""Scans, multipart uploads and stream downloads in `cli/v2_client.py` wait as
long as `AGNES_QUERY_TIMEOUT` says, and 600 seconds when it is unset.

Replays TEAG-470: `agnes snapshot create` failed after a hardcoded 600 s on
`/api/v2/scan` whatever `AGNES_QUERY_TIMEOUT` was set to, and the timeout hint
told the user to set it to 600.
"""

from __future__ import annotations

import re
from unittest.mock import patch

import httpx
import pytest

import cli.v2_client as v2
from cli.client import translate_unhandled_transport_error


class _FakeStream:
    def __init__(self, response):
        self._response = response

    def __enter__(self):
        return self._response

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _server_url():
    with (
        patch("cli.v2_client.get_server_url", return_value="https://agnes.example"),
        patch("cli.client.get_server_url", return_value="https://agnes.example"),
        patch("cli.v2_client.get_token", return_value="tok"),
    ):
        yield


def _arrow_body() -> bytes:
    import pyarrow as pa

    sink = pa.BufferOutputStream()
    table = pa.table({"n": [1]})
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return sink.getvalue().to_pybytes()


def _call(helper: str, seen: list[float], tmp_path) -> None:
    def record(*args, **kwargs):
        seen.append(kwargs["timeout"])
        if helper == "api_get_stream":
            return _FakeStream(httpx.Response(200, content=b""))
        if helper == "api_post_arrow":
            return httpx.Response(200, content=_arrow_body())
        return httpx.Response(200, json={})

    target = {
        "api_post_multipart": "post",
        "api_put_multipart": "put",
        "api_get_stream": "stream",
        "api_post_arrow": "post",
    }[helper]
    with patch(f"cli.v2_client.httpx.{target}", side_effect=record):
        if helper == "api_post_multipart":
            v2.api_post_multipart("/api/x", data={"a": "b"})
        elif helper == "api_put_multipart":
            v2.api_put_multipart("/api/x", data={"a": "b"})
        elif helper == "api_get_stream":
            v2.api_get_stream("/api/x", str(tmp_path / "out.bin"))
        else:
            v2.api_post_arrow("/api/v2/scan", {})


HELPERS = ["api_post_multipart", "api_put_multipart", "api_get_stream", "api_post_arrow"]


@pytest.mark.parametrize("helper", HELPERS)
@pytest.mark.parametrize(("env", "expected"), [("1800", 1800.0), (None, 600.0)])
def test_long_calls_follow_agnes_query_timeout(helper, env, expected, monkeypatch, tmp_path):
    if env is None:
        monkeypatch.delenv("AGNES_QUERY_TIMEOUT", raising=False)
    else:
        monkeypatch.setenv("AGNES_QUERY_TIMEOUT", env)
    seen: list[float] = []
    _call(helper, seen, tmp_path)
    assert seen == [expected]


@pytest.mark.parametrize(("env", "wait"), [("900", 900), (None, 600)])
def test_scan_read_timeout_hint_suggests_a_longer_wait(env, wait, monkeypatch):
    if env is None:
        monkeypatch.delenv("AGNES_QUERY_TIMEOUT", raising=False)
    else:
        monkeypatch.setenv("AGNES_QUERY_TIMEOUT", env)

    def slow(url, **kwargs):
        request = httpx.Client(timeout=kwargs["timeout"]).build_request("POST", url)
        raise httpx.ReadTimeout("timed out", request=request)

    with patch("cli.v2_client.httpx.post", side_effect=slow), pytest.raises(httpx.ReadTimeout) as info:
        v2.api_post_arrow("/api/v2/scan", {})
    error = translate_unhandled_transport_error(info.value)
    assert f"({wait}s) for POST /api/v2/scan" in error.user_message
    suggested = re.search(r"AGNES_QUERY_TIMEOUT=(\d+)", error.hint or "")
    assert suggested and int(suggested.group(1)) > wait
    assert "query_timeout_ms" in (error.hint or "")
