"""Chat-upload delivery into an engine-backed sandbox (app/chat/sandbox_uploads.py).

The regression this guards is #2589: on an instance whose ``chat.provider`` is
the embedded kai-agent engine, a chat upload was inert. The upload succeeded,
the toast said the file was reachable as ``uploads/<name>``, the composer put
that path in the user's own message — and neither of the two channels that
fill that sandbox carried the directory, so the model truthfully reported that
the path did not exist and read as if it were lying about its own attachments.

The two channels are bounded by different things (the tarball by the engine's
100 MiB payload cap and by being fetched only on an SDK spawn; a turn's file
parts by the engine's 1 MiB API body limit), so what this module decides is
which file goes which way — and what to SAY about one that can go neither.
"""

from __future__ import annotations

import os

import pytest

from app.chat.sandbox_uploads import (
    MAX_TURN_UPLOAD_BYTES,
    file_part,
    list_uploads,
    turn_upload_budget,
    within_budget,
)
from app.coordination.factory import reset_coordination_for_tests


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


def _write(directory, name: str, payload: bytes, *, age_seconds: int = 0):
    path = directory / name
    path.write_bytes(payload)
    if age_seconds:
        stamp = path.stat().st_mtime - age_seconds
        os.utime(path, (stamp, stamp))
    return path


def _all(directory) -> frozenset[str]:
    """Every top-level filename in ``directory`` — the TEAG-212 scoping gate
    stands ASIDE for this file: these tests exercise listing/budget/packing
    mechanics, not which chat may see what (that is
    ``tests/test_sandbox_uploads_visibility.py``), so callers here simply pass
    "everything currently on disk is visible"."""
    if directory is None:
        return frozenset()
    try:
        return frozenset(p.name for p in directory.iterdir())
    except OSError:
        return frozenset()


# ---------------------------------------------------------------------------
# what is deliverable at all
# ---------------------------------------------------------------------------


def test_lists_top_level_files_newest_first(uploads):
    _write(uploads, "old.csv", b"a,b\n", age_seconds=600)
    _write(uploads, "new.txt", b"hello")

    assert [e.name for e in list_uploads(uploads, visible_names=_all(uploads))] == ["new.txt", "old.csv"]


def test_missing_or_unreadable_uploads_dir_is_not_an_error(tmp_path):
    """No uploads directory is the ordinary state of a workspace nobody has
    attached to — never a reason to fail a turn."""
    assert list_uploads(None, visible_names=frozenset()) == []
    assert list_uploads(tmp_path / "never-created", visible_names=_all(tmp_path)) == []


def test_skips_the_derived_table_registration(uploads):
    """``extract.duckdb`` is what ``POST /api/chat/uploads`` builds so
    ``agnes query`` can read an uploaded CSV — and the engine's sandbox has no
    ``agnes`` CLI at all, so shipping it would spend megabytes of every spawn
    on a file nothing there can open. The CSV it was built from still ships."""
    _write(uploads, "sales.csv", b"a,b\n")
    _write(uploads, "extract.duckdb", b"\x00" * 4096)
    _write(uploads, "extract.duckdb.wal", b"\x00" * 128)

    assert [e.name for e in list_uploads(uploads, visible_names=_all(uploads))] == ["sales.csv"]


def test_skips_symlinks_and_subdirectories(uploads, tmp_path):
    """The engine rejects a whole tarball on a non-file member, and its
    uploads namespace is flat — it sanitizes separators out of every name it
    writes."""
    _write(uploads, "real.txt", b"x")
    (uploads / "nested").mkdir()
    _write(uploads / "nested", "buried.txt", b"x")
    target = _write(tmp_path, "outside.txt", b"x")
    (uploads / "link.txt").symlink_to(target)

    assert [e.name for e in list_uploads(uploads, visible_names=_all(uploads))] == ["real.txt"]


def test_stamp_changes_when_a_file_is_replaced(uploads):
    """Re-uploading under the same name is how a user corrects a file; a
    delivery path that remembered names alone would leave the sandbox holding
    the superseded one."""
    path = _write(uploads, "deck.txt", b"first")
    before = list_uploads(uploads, visible_names=_all(uploads))[0].stamp
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
    path.write_bytes(b"second draft")

    assert list_uploads(uploads, visible_names=_all(uploads))[0].stamp != before


# ---------------------------------------------------------------------------
# budgets
# ---------------------------------------------------------------------------


def test_budget_keeps_the_newest_and_reports_the_rest(uploads):
    _write(uploads, "newest.bin", b"n" * 40, age_seconds=0)
    _write(uploads, "middle.bin", b"m" * 40, age_seconds=60)
    _write(uploads, "oldest.bin", b"o" * 40, age_seconds=120)

    fits, dropped = within_budget(list_uploads(uploads, visible_names=_all(uploads)), 90)

    assert [e.name for e in fits] == ["newest.bin", "middle.bin"]
    assert [e.name for e in dropped] == ["oldest.bin"]


def test_one_oversized_file_does_not_shadow_the_small_ones_behind_it(uploads):
    """It is dropped, not truncated — half a spreadsheet is not a smaller
    answer, it is a wrong one — and the walk continues."""
    _write(uploads, "huge.bin", b"h" * 500, age_seconds=0)
    _write(uploads, "tiny.txt", b"t" * 10, age_seconds=60)

    fits, dropped = within_budget(list_uploads(uploads, visible_names=_all(uploads)), 100)

    assert [e.name for e in fits] == ["tiny.txt"]
    assert [e.name for e in dropped] == ["huge.bin"]


# ---------------------------------------------------------------------------
# the tarball channel
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# the per-turn channel
# ---------------------------------------------------------------------------


def test_file_part_is_the_shape_the_engine_writes_to_disk(uploads):
    """``application/octet-stream`` is a routing decision, not a description:
    the engine turns an ``image/*`` or PDF part into a native prompt block and
    never writes it, while everything else lands at ``uploads/<name>`` — and
    only the second makes the path in the user's own message true."""
    import base64

    _write(uploads, "shot.png", b"\x89PNG\r\n\x1a\nbody")
    (entry,) = list_uploads(uploads, visible_names=_all(uploads))

    part = file_part(entry)

    assert part["type"] == "file"
    assert part["filename"] == "shot.png"
    assert part["mediaType"] == "application/octet-stream"
    header, _, payload = part["url"].partition(",")
    assert header == "data:application/octet-stream;base64"
    assert base64.b64decode(payload) == b"\x89PNG\r\n\x1a\nbody"


# ---------------------------------------------------------------------------
# what the tarball already delivered
# ---------------------------------------------------------------------------


def test_a_user_file_named_after_the_derived_database_still_ships(uploads):
    """The upload endpoint's filename rule admits ``extract.duckdb.csv``. A
    prefix test would classify it as Agnes bookkeeping and drop it from BOTH
    channels — silently, since a file nothing considers deliverable also never
    reaches the undeliverable note."""
    _write(uploads, "extract.duckdb", b"\x00" * 16)
    _write(uploads, "extract.duckdb.wal", b"\x00" * 8)
    _write(uploads, "extract.duckdb.csv", b"a,b\n")

    assert [e.name for e in list_uploads(uploads, visible_names=_all(uploads))] == ["extract.duckdb.csv"]


def test_the_turn_budget_leaves_room_for_the_message_itself(uploads):
    """The engine refuses an oversize request WHOLE, so a long question plus a
    just-fitting attachment loses the question too — a strictly worse failure
    than one skipped attachment."""
    assert turn_upload_budget("") == MAX_TURN_UPLOAD_BYTES
    assert turn_upload_budget("x" * 600_000) < MAX_TURN_UPLOAD_BYTES
    assert turn_upload_budget("x" * 2_000_000) == 0
    # Whatever the text, base64 of what is allowed plus the text stays under
    # the engine's own 1 MiB request cap.
    for text in ("", "x" * 100_000, "x" * 500_000):
        assert turn_upload_budget(text) * 4 / 3 + len(text) < 1024 * 1024


def _entry(uploads, name: str, size: int):
    from app.chat.sandbox_uploads import list_uploads as _list

    _write(uploads, name, b"x" * size)
    return next(e for e in _list(uploads, visible_names=_all(uploads)) if e.name == name)


def _docx_entry(uploads, name: str, text: str):
    from app.chat.sandbox_uploads import list_uploads as _list

    _docx_with(
        uploads / name,
        {
            **_MINIMAL_DOCX,
            "word/document.xml": (
                '<?xml version="1.0"?><w:document '
                'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
            ),
        },
    )
    return next(e for e in _list(uploads, visible_names=_all(uploads)) if e.name == name)


@pytest.fixture
def fresh_extractions():
    from app.chat import sandbox_uploads

    sandbox_uploads._extractions.clear()
    yield
    sandbox_uploads._extractions.clear()


def test_a_slow_extraction_is_shared_by_later_turns_not_restarted(uploads, monkeypatch, fresh_extractions):
    import threading

    from app.chat import sandbox_uploads

    started = []
    release = threading.Event()

    def slow(path, max_bytes):
        started.append(path)
        release.wait(5)
        return b"finally"

    monkeypatch.setattr(sandbox_uploads, "EXTRACTION_TIMEOUT_S", 0.05)
    monkeypatch.setattr(sandbox_uploads, "_child_extract", slow)
    entry = _entry(uploads, "cim.pdf", 5000)

    assert sandbox_uploads._document_text(entry.path) == ""
    assert sandbox_uploads._document_text(entry.path) == ""
    assert len(started) == 1

    release.set()
    monkeypatch.setattr(sandbox_uploads, "EXTRACTION_TIMEOUT_S", 5)
    assert sandbox_uploads._document_text(entry.path) == "finally"
    assert len(started) == 1


def test_a_stalled_extraction_does_not_stop_finished_ones_being_evicted(uploads, monkeypatch, fresh_extractions):
    import threading
    from concurrent.futures import Future

    from app.chat import sandbox_uploads

    stalled = Future()
    stalled.set_running_or_notify_cancel()
    sandbox_uploads._extractions[("stalled", 0, 0)] = stalled
    release = threading.Event()
    monkeypatch.setattr(
        sandbox_uploads._extraction_pool, "submit", lambda fn, path, max_bytes: _finished_future(path), raising=False
    )
    for i in range(30):
        sandbox_uploads._extraction_future(uploads / f"doc{i}.pdf")

    finished = [f for f in sandbox_uploads._extractions.values() if f.done()]
    release.set()
    stalled.cancel()
    assert len(finished) <= sandbox_uploads._FINISHED_EXTRACTIONS_KEPT


def _finished_future(path):
    from concurrent.futures import Future

    future = Future()
    future.set_result(path)
    return future


def test_extraction_is_not_capped_so_the_whole_document_can_be_chunked(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 4096)
    monkeypatch.setattr(sandbox_uploads, "_child_extract", lambda path, max_bytes: ("é" * 10_000).encode("utf-8"))
    entry = _entry(uploads, "huge.pdf", 5000)

    text = sandbox_uploads._document_text(entry.path)
    assert len(text.encode("utf-8")) == 20_000


def _docx_with(path, parts):
    import zipfile

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return path


_MINIMAL_DOCX = {
    "[Content_Types].xml": (
        '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
    ),
    "_rels/.rels": (
        '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
        'officeDocument" Target="word/document.xml"/></Relationships>'
    ),
    "word/document.xml": (
        '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>quarterly revenue</w:t></w:r></w:p></w:body></w:document>"
    ),
}


def test_the_child_process_extracts_a_real_document(tmp_path):
    from app.chat import sandbox_uploads

    path = _docx_with(tmp_path / "report.docx", _MINIMAL_DOCX)

    assert b"quarterly revenue" in sandbox_uploads._child_extract(str(path))


def _with_memory_setting(monkeypatch, value):
    from app.instance_config import get_value as real_get_value

    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: (
            value if keys[-1] == "chat_extraction_memory_mb" else real_get_value(*keys, default=default)
        ),
    )


def test_the_child_process_is_held_to_its_memory_cap(tmp_path, monkeypatch):
    from app.chat import sandbox_uploads

    path = _docx_with(tmp_path / "report.docx", _MINIMAL_DOCX)

    _with_memory_setting(monkeypatch, 0)
    assert b"quarterly revenue" in sandbox_uploads._child_extract(str(path))

    _with_memory_setting(monkeypatch, 64)
    with pytest.raises(RuntimeError):
        sandbox_uploads._child_extract(str(path))


@pytest.mark.parametrize("value", [-1, -4096, "lots", None])
def test_a_negative_or_non_numeric_memory_setting_means_the_default(monkeypatch, value):
    from app.chat import sandbox_uploads

    _with_memory_setting(monkeypatch, value)
    assert sandbox_uploads._child_memory_mb() == 4096


def test_zero_still_disables_the_memory_cap(monkeypatch):
    from app.chat import sandbox_uploads

    _with_memory_setting(monkeypatch, 0)
    assert sandbox_uploads._child_memory_mb() == 0


def test_a_failing_child_is_logged_as_a_warning(tmp_path, monkeypatch, caplog):
    import logging
    import sys

    from app.chat import sandbox_uploads

    monkeypatch.setattr(
        sandbox_uploads,
        "_child_command",
        lambda path, memory, max_bytes: [
            sys.executable,
            "-c",
            "import sys; sys.stderr.write('ModuleNotFoundError: x'); sys.exit(1)",
        ],
    )
    with (
        caplog.at_level(logging.INFO, logger=sandbox_uploads.logger.name),
        pytest.raises(RuntimeError, match="ModuleNotFoundError"),
    ):
        sandbox_uploads._child_extract(str(tmp_path / "x.docx"))

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings and "ModuleNotFoundError" in warnings[0].getMessage()


def test_a_timed_out_child_is_logged_as_a_warning(tmp_path, monkeypatch, caplog):
    import logging
    import subprocess
    import sys

    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "EXTRACTION_TIMEOUT_S", 0.2)
    monkeypatch.setattr(sandbox_uploads, "_CHILD_KILL_GRACE_S", 0)
    monkeypatch.setattr(
        sandbox_uploads,
        "_child_command",
        lambda path, memory, max_bytes: [sys.executable, "-c", "import time; time.sleep(60)"],
    )
    with caplog.at_level(logging.INFO, logger=sandbox_uploads.logger.name), pytest.raises(subprocess.TimeoutExpired):
        sandbox_uploads._child_extract(str(tmp_path / "x.docx"))

    assert any(r.levelno == logging.WARNING and "timed out" in r.getMessage() for r in caplog.records)


def test_a_child_that_outlives_the_timeout_is_killed(tmp_path, monkeypatch):
    import subprocess
    import sys
    import time

    from app.chat import sandbox_uploads

    monkeypatch.setattr(sandbox_uploads, "EXTRACTION_TIMEOUT_S", 0.2)
    monkeypatch.setattr(sandbox_uploads, "_CHILD_KILL_GRACE_S", 0)
    monkeypatch.setattr(
        sandbox_uploads,
        "_child_command",
        lambda path, memory, max_bytes: [sys.executable, "-c", "import time; time.sleep(60)"],
    )
    started = time.monotonic()

    with pytest.raises(subprocess.TimeoutExpired):
        sandbox_uploads._child_extract(str(tmp_path / "x.docx"))

    assert time.monotonic() - started < 10

