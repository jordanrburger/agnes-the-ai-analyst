from __future__ import annotations

import asyncio
import tempfile

import pytest


class _CancelledMidStream:
    filename = "x.bin"

    def __init__(self):
        self.reads = 0

    async def read(self, size: int = -1) -> bytes:
        self.reads += 1
        if self.reads == 1:
            return b"partial"
        raise asyncio.CancelledError()


@pytest.fixture
def temp_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def test_upload_stream_to_temp_removes_file_on_cancel(temp_dir):
    from app.api.upload import _stream_to_temp

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(_stream_to_temp(_CancelledMidStream()))

    assert not list(temp_dir.iterdir())


def test_chat_uploads_stream_to_temp_removes_file_on_cancel(temp_dir):
    from app.api.chat_uploads import _stream_to_temp

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(_stream_to_temp(_CancelledMidStream()))

    assert not list(temp_dir.iterdir())


def test_store_stream_to_temp_removes_file_on_cancel(temp_dir):
    from app.api.store import _stream_to_temp

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(_stream_to_temp(_CancelledMidStream(), 1024))

    assert not list(temp_dir.iterdir())
