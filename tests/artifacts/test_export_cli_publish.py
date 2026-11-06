from __future__ import annotations

import errno
import os
import shutil

import pytest
import typer

from cli.commands.artifact import _publish


def _no_hard_links(monkeypatch) -> None:
    def refuse(*args, **kwargs):
        raise OSError(errno.EOPNOTSUPP, "hard links are not supported here")

    monkeypatch.setattr(os, "link", refuse)


def _failing_copy(error: BaseException):
    def copy(source, out, *args, **kwargs):
        out.write(b"12345")
        raise error

    return copy


@pytest.mark.parametrize("error", [OSError(errno.ENOSPC, "disk full"), KeyboardInterrupt()])
def test_a_failed_fallback_copy_removes_the_target_it_created(tmp_path, monkeypatch, error):
    partial, target = tmp_path / "out.zip.part", tmp_path / "out.zip"
    partial.write_bytes(b"archive")
    _no_hard_links(monkeypatch)
    monkeypatch.setattr(shutil, "copyfileobj", _failing_copy(error))
    with pytest.raises(type(error)):
        _publish(partial, target, False)
    assert not target.exists()


def test_the_fallback_copy_never_replaces_a_file_that_is_already_there(tmp_path, monkeypatch):
    partial, target = tmp_path / "out.zip.part", tmp_path / "out.zip"
    partial.write_bytes(b"archive")
    target.write_bytes(b"someone else's file")
    _no_hard_links(monkeypatch)
    with pytest.raises(typer.Exit):
        _publish(partial, target, False)
    assert target.read_bytes() == b"someone else's file"
