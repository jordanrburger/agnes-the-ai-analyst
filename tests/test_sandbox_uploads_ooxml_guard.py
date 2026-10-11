from __future__ import annotations

import logging
import sys

import pytest

from app.chat import sandbox_uploads
from app.chat.sandbox_uploads import archive_members, pending_turn_uploads, selected_archive_uploads
from app.coordination.factory import reset_coordination_for_tests
from tests.test_sandbox_uploads import _MINIMAL_DOCX, _all, _docx_with, _write


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def uploads(tmp_path):
    d = tmp_path / "uploads"
    d.mkdir()
    return d


@pytest.fixture
def fresh_extractions():
    sandbox_uploads._extractions.clear()
    yield
    sandbox_uploads._extractions.clear()


def _patch_settings(monkeypatch, **overrides):
    from app.instance_config import get_value as real_get_value

    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: (
            overrides[keys[-1]] if keys[-1] in overrides else real_get_value(*keys, default=default)
        ),
    )


def _bomb_docx(path):
    _docx_with(path, {**_MINIMAL_DOCX, "word/media/image1.png": b"\0" * (3 * 1024 * 1024)})


def test_a_refused_office_file_is_not_shipped_in_the_workspace_archive(uploads, monkeypatch):
    _patch_settings(monkeypatch, ooxml_max_uncompressed_mb=1)
    _bomb_docx(uploads / "bomb.docx")
    _write(uploads, "notes.csv", b"a,b\n1,2\n")

    shipped = selected_archive_uploads(uploads, visible_names=_all(uploads))

    assert [e.name for e in shipped] == ["notes.csv"]
    assert set(archive_members(uploads, visible_names=_all(uploads))) == {"uploads/notes.csv"}


def test_a_failing_office_guard_does_not_block_the_archive(uploads, monkeypatch, caplog):
    def broken(path):
        raise RuntimeError("guard blew up")

    monkeypatch.setattr("src.ingest.convert.oversized_ooxml_reason", broken)
    _write(uploads, "deck.pptx", b"deck")

    with caplog.at_level(logging.WARNING, logger=sandbox_uploads.logger.name):
        shipped = selected_archive_uploads(uploads, visible_names=_all(uploads))

    assert [e.name for e in shipped] == ["deck.pptx"]
    assert any(r.levelno == logging.WARNING and "size guard failed" in r.getMessage() for r in caplog.records)


def test_a_small_refused_office_file_is_reported_not_attached_to_a_turn(uploads, monkeypatch):
    _patch_settings(monkeypatch, ooxml_max_uncompressed_mb=1)
    _bomb_docx(uploads / "bomb.docx")

    ship, too_big = pending_turn_uploads(uploads, {}, visible_names=_all(uploads))

    assert ship == []
    assert [e.name for e in too_big] == ["bomb.docx"]


def test_raising_the_memory_cap_retries_an_extraction_that_failed_under_the_low_one(
    uploads, monkeypatch, fresh_extractions
):
    launches = []

    def command(path, memory, max_bytes):
        launches.append(memory)
        script = "import sys; sys.exit(1)" if memory < 100 * 1024 * 1024 else "print('recovered text')"
        return [sys.executable, "-c", script]

    monkeypatch.setattr(sandbox_uploads, "_child_command", command)
    _patch_settings(monkeypatch, chat_extraction_memory_mb=10)
    path = _write(uploads, "big.pdf", b"x" * 5000)

    assert sandbox_uploads._document_text(path) == ""
    _patch_settings(monkeypatch, chat_extraction_memory_mb=4096)
    assert sandbox_uploads._document_text(path).strip() == "recovered text"
    assert len(launches) == 2
