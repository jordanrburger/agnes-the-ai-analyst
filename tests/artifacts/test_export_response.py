from __future__ import annotations

import asyncio

import pytest
from starlette.requests import ClientDisconnect

from app.artifacts.export_response import TempFileResponse

SCOPE = {"type": "http", "method": "GET", "path": "/export", "headers": [], "asgi": {"spec_version": "2.4"}}


def _file(tmp_path, size=3 << 20):
    path = tmp_path / "agnes-export-x.zip"
    path.write_bytes(b"z" * size)
    return str(path)


async def _drive(
    response,
    *,
    fail_on: int | None = None,
    disconnect: bool = False,
    block_after: int | None = None,
    blocked: asyncio.Event | None = None,
):
    sent: list[dict] = []
    gone = asyncio.Event()

    async def receive():
        if disconnect:
            await gone.wait()
            return {"type": "http.disconnect"}
        await asyncio.Event().wait()

    async def send(message):
        sent.append(message)
        if fail_on is not None and len(sent) >= fail_on:
            raise OSError("client went away")
        if disconnect and len(sent) >= 3:
            gone.set()
        if block_after is not None and len(sent) >= block_after:
            if blocked is not None:
                blocked.set()
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    await response(SCOPE, receive, send)
    return sent


def test_the_file_is_removed_after_a_complete_download(tmp_path):
    path = _file(tmp_path)
    sent = asyncio.run(_drive(TempFileResponse(path, filename="a.zip", size=3 << 20)))
    assert sum(len(m.get("body", b"")) for m in sent) == 3 << 20
    assert not (tmp_path / "agnes-export-x.zip").exists()


@pytest.mark.parametrize("fail_on", [1, 2, 3])
def test_the_file_is_removed_and_closed_when_sending_fails_at_any_point(tmp_path, fail_on):
    path = _file(tmp_path)
    response = TempFileResponse(path, filename="a.zip", size=3 << 20)
    with pytest.raises((OSError, ClientDisconnect)):
        asyncio.run(_drive(response, fail_on=fail_on))
    assert not (tmp_path / "agnes-export-x.zip").exists()
    assert response._handle.closed


def test_the_file_is_removed_when_the_client_disconnects(tmp_path):
    path = _file(tmp_path)
    asyncio.run(_drive(TempFileResponse(path, filename="a.zip", size=3 << 20), disconnect=True))
    assert not (tmp_path / "agnes-export-x.zip").exists()


def test_the_file_is_removed_when_the_request_is_cancelled(tmp_path):
    path = _file(tmp_path)

    async def scenario():
        blocked = asyncio.Event()
        response = TempFileResponse(path, filename="a.zip", size=3 << 20)
        task = asyncio.ensure_future(_drive(response, block_after=2, blocked=blocked))
        await asyncio.wait_for(blocked.wait(), 30)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert not (tmp_path / "agnes-export-x.zip").exists()


def test_a_response_that_cannot_open_its_file_releases_the_lock_it_was_given(tmp_path):
    class Lock:
        closed = False

        def close(self):
            self.closed = True

    lock = Lock()
    with pytest.raises(OSError):
        TempFileResponse(str(tmp_path / "missing.zip"), filename="a.zip", size=1, lock=lock)
    assert lock.closed


def test_a_construction_failure_after_opening_closes_the_handle_and_cleans_up(tmp_path, monkeypatch):
    from starlette.responses import StreamingResponse

    class Lock:
        closed = False

        def close(self):
            self.closed = True

    opened = []
    real_open = open

    def tracking(*args, **kwargs):
        handle = real_open(*args, **kwargs)
        opened.append(handle)
        return handle

    def boom(self, *args, **kwargs):
        raise RuntimeError("injected")

    path = _file(tmp_path)
    lock = Lock()
    monkeypatch.setattr("app.artifacts.export_response.open", tracking, raising=False)
    monkeypatch.setattr(StreamingResponse, "__init__", boom)
    with pytest.raises(RuntimeError):
        TempFileResponse(path, filename="a.zip", size=1, lock=lock)
    assert opened and opened[0].closed and lock.closed and not (tmp_path / "agnes-export-x.zip").exists()
