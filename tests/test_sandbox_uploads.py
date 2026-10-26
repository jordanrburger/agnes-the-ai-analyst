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
import re

import pytest

from app.chat.sandbox_uploads import (
    MAX_ARCHIVE_UPLOAD_BYTES,
    MAX_TURN_UPLOAD_BYTES,
    archive_members,
    archive_uploads,
    file_part,
    list_uploads,
    pending_turn_uploads,
    record_archive_uploads,
    selected_archive_uploads,
    turn_upload_budget,
    undeliverable_note,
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


def test_the_two_budgets_are_set_by_different_systems():
    """The turn budget must stay under the engine's 1 MiB ``/api/*`` body
    limit AFTER base64 inflation; the archive budget must stay under its
    100 MiB workspace-payload cap with room left for the workspace tree."""
    assert MAX_TURN_UPLOAD_BYTES * 4 / 3 < 1024 * 1024
    assert MAX_ARCHIVE_UPLOAD_BYTES < 100 * 1024 * 1024


# ---------------------------------------------------------------------------
# the tarball channel
# ---------------------------------------------------------------------------


def test_archive_members_use_the_path_the_composer_promises(uploads):
    """``uploads/<name>`` — the same path ``app/chat/workdir.py`` symlinks for
    the docker provider and the composer names in the user's own message."""
    _write(uploads, "report.pptx", b"deck")

    assert archive_members(uploads, visible_names=_all(uploads)) == {"uploads/report.pptx": uploads / "report.pptx"}


def test_the_archive_selection_takes_the_budget_the_rest_of_the_tree_leaves(uploads):
    """The engine caps the SUMMED MEMBER SIZES before extraction as well as
    the wire bytes, so a compressible tree could slip past a compressed-only
    check and have the whole payload rejected — which fails every turn, not
    just the uploads."""
    _write(uploads, "newest.bin", b"n" * 40, age_seconds=0)
    _write(uploads, "older.bin", b"o" * 40, age_seconds=60)

    assert [e.name for e in selected_archive_uploads(uploads, budget_bytes=50, visible_names=_all(uploads))] == [
        "newest.bin"
    ]
    assert selected_archive_uploads(uploads, budget_bytes=0, visible_names=_all(uploads)) == []


def test_archive_members_are_empty_without_a_workspace():
    assert archive_members(None, visible_names=frozenset()) == {}


# ---------------------------------------------------------------------------
# the per-turn channel
# ---------------------------------------------------------------------------


def test_only_files_the_sandbox_lacks_ride_a_turn(uploads):
    _write(uploads, "already.txt", b"old", age_seconds=60)
    _write(uploads, "fresh.txt", b"new")
    delivered = {e.name: e.stamp for e in list_uploads(uploads, visible_names=_all(uploads)) if e.name == "already.txt"}

    ship, too_big = pending_turn_uploads(uploads, delivered, visible_names=_all(uploads))

    assert [e.name for e in ship] == ["fresh.txt"]
    assert too_big == []


def test_a_file_merely_deferred_by_this_turn_is_not_called_undeliverable(uploads):
    """It rides the next turn on its own. The note says a new conversation is
    needed, which would be a lie about a file arriving two turns from now."""
    _write(uploads, "newest.bin", b"n" * 40, age_seconds=0)
    _write(uploads, "older.bin", b"o" * 40, age_seconds=60)

    ship, too_big = pending_turn_uploads(uploads, {}, budget_bytes=50, visible_names=_all(uploads))

    assert [e.name for e in ship] == ["newest.bin"]
    assert too_big == [], "deferred by the aggregate budget, not over the channel ceiling"

    # And on the next turn, with the first one delivered, it goes.
    delivered = {e.name: e.stamp for e in list_uploads(uploads, visible_names=_all(uploads)) if e.name == "newest.bin"}
    ship, too_big = pending_turn_uploads(uploads, delivered, budget_bytes=50, visible_names=_all(uploads))
    assert [e.name for e in ship] == ["older.bin"]


def test_a_short_message_does_not_make_a_big_file_undeliverable_and_a_long_one_does_not_hide_it(uploads):
    """``too_big`` is measured against the CHANNEL ceiling, not this turn's
    remaining allowance, so the note does not come and go with the length of
    the question."""
    _write(uploads, "mid.bin", b"m" * (MAX_TURN_UPLOAD_BYTES - 1024))

    for budget in (MAX_TURN_UPLOAD_BYTES, 1024, 0):
        _, too_big = pending_turn_uploads(uploads, {}, budget_bytes=budget, visible_names=_all(uploads))
        assert too_big == []


def test_a_file_too_big_for_a_turn_is_named_rather_than_sent(uploads):
    _write(uploads, "big.bin", b"x" * (MAX_TURN_UPLOAD_BYTES + 1))

    ship, too_big = pending_turn_uploads(uploads, {}, visible_names=_all(uploads))

    assert ship == []
    assert [e.name for e in too_big] == ["big.bin"]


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


def test_the_archive_record_round_trips_what_the_payload_carried(uploads):
    """The turn path cannot infer this: the engine alone decides whether a
    turn materializes a payload or reconnects to a process that already read
    one. So the side that builds the payload records it."""
    _write(uploads, "deck.pptx", b"slides")
    (entry,) = selected_archive_uploads(uploads, visible_names=_all(uploads))

    record_archive_uploads("chat-1", [entry])

    assert archive_uploads("chat-1") == {"deck.pptx": entry.stamp}


def test_a_file_replaced_mid_pack_is_left_out_of_the_record(uploads):
    """The tarball took the OLD bytes. A record naming the new stamp would
    suppress the very re-send that fixes it, so an entry that no longer
    matches disk is omitted — one idempotent re-send instead of a file the
    sandbox never gets."""
    _write(uploads, "deck.pptx", b"slides")
    (entry,) = selected_archive_uploads(uploads, visible_names=_all(uploads))
    (uploads / "deck.pptx").unlink()
    _write(uploads, "deck.pptx", b"slides v2")

    record_archive_uploads("chat-2", [entry])

    assert archive_uploads("chat-2") == {}


def test_no_record_is_none_and_not_an_empty_delivery(uploads):
    """``None`` means "this deployment cannot answer", which is the cue to
    claim nothing; an empty dict would mean "the payload carried nothing",
    which would make every file look undeliverable."""
    assert archive_uploads("chat-never-served") is None
    record_archive_uploads("chat-empty", {})
    assert archive_uploads("chat-empty") == {}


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


def test_the_undeliverable_note_names_the_file_and_forbids_pretending(uploads):
    note = undeliverable_note(["huge.pptx"])

    assert "huge.pptx" in note
    assert "Do not claim to have read it" in note


def test_uploads_the_current_message_names_ship_before_newer_ones(tmp_path):
    import os

    from app.chat.sandbox_uploads import pending_turn_uploads

    (tmp_path / "old.png").write_bytes(b"o" * 60)
    (tmp_path / "new.png").write_bytes(b"n" * 60)
    os.utime(tmp_path / "old.png", ns=(1_000_000_000, 1_000_000_000))
    os.utime(tmp_path / "new.png", ns=(2_000_000_000, 2_000_000_000))
    visible = frozenset({"old.png", "new.png"})
    plain, _ = pending_turn_uploads(tmp_path, {}, budget_bytes=100, visible_names=visible)
    named, _ = pending_turn_uploads(
        tmp_path, {}, budget_bytes=100, visible_names=visible, priority_names=frozenset({"old.png"})
    )
    assert [e.name for e in plain] == ["new.png"]
    assert [e.name for e in named] == ["old.png"]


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


def _room(extra: int) -> int:
    from app.chat.sandbox_uploads import _NOTE_ALLOWANCE_BYTES

    return _NOTE_ALLOWANCE_BYTES + extra


def test_a_document_too_big_for_a_turn_is_offered_as_extracted_text(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import sidecar_part, text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "Revenue grew 12% year over year.")
    entry = _entry(uploads, "cim.pdf", 5000)

    (sidecar,) = text_sidecars([entry], _room(100_000)).sidecars

    assert sidecar.name == "cim.pdf.txt"
    assert sidecar.source is entry
    assert sidecar.truncated is False
    assert sidecar_part(sidecar)["filename"] == "cim.pdf.txt"


def test_a_sidecar_that_exceeds_the_room_arrives_as_the_first_of_several_parts(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import sidecar_note, text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "ž" * 5000)
    entry = _entry(uploads, "cim.pdf", 5000)

    (sidecar,) = text_sidecars([entry], _room(2048)).sidecars

    assert sidecar.truncated is True
    assert sidecar.has_more is True
    assert sidecar.name == "cim.pdf.part1.txt"
    assert len(sidecar.text.encode("utf-8")) <= 2048
    assert "more parts will follow" in sidecar_note([sidecar]).lower()


def test_a_document_too_large_even_in_parts_is_capped_not_endless(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import sidecar_note, text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 10_000)
    entry = _entry(uploads, "cim.pdf", 5000)

    progress: dict = {}
    last_plan = None
    for _ in range(5):
        last_plan = text_sidecars([entry], _room(2048), progress=progress, max_parts=2)
        if not last_plan.sidecars:
            break
        update = last_plan.progress_updates.get(entry.name)
        if update is None:
            progress.pop(entry.name, None)
            break
        progress[entry.name] = update

    assert last_plan is not None
    (sidecar,) = last_plan.sidecars
    assert sidecar.part == 2
    assert sidecar.capped is True
    assert sidecar.has_more is False
    assert entry.name not in progress
    assert "was not sent" in sidecar_note([sidecar])


def test_a_capped_part_is_announced_to_the_user_as_stopped_not_as_progress(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import sidecar_progress_message, text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 10_000)
    entry = _entry(uploads, "cim.pdf", 5000)

    first = text_sidecars([entry], _room(2048), max_parts=2)
    (part_one,) = first.sidecars
    second = text_sidecars([entry], _room(2048), progress={entry.name: first.progress_updates[entry.name]}, max_parts=2)
    (part_two,) = second.sidecars

    in_progress = sidecar_progress_message(part_one)
    stopped = sidecar_progress_message(part_two)
    assert in_progress is not None and "cim.pdf" in in_progress and re.search(r"\d+%", in_progress)
    assert stopped is not None and "cim.pdf" in stopped and "part 2" in stopped
    assert "%" not in stopped
    assert stopped != in_progress


def test_a_cut_extraction_never_reports_a_percentage_to_the_user_or_the_agent(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import sidecar_note, sidecar_progress_message, text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 4096)
    monkeypatch.setattr(sandbox_uploads, "_child_extract", lambda path, max_bytes: b"x" * (max_bytes + 1))
    entry = _entry(uploads, "big.pdf", 5000)

    (sidecar,) = text_sidecars([entry], _room(4096), max_parts=2).sidecars

    message = sidecar_progress_message(sidecar)
    assert sidecar.extraction_capped is True and sidecar.has_more is True
    assert message is not None and "big.pdf" in message and "part 1" in message
    assert "%" not in message
    assert "%" not in sidecar_note([sidecar])


def test_a_fully_extracted_document_keeps_its_percentage_in_the_agent_note(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import sidecar_note, text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 10_000)
    entry = _entry(uploads, "cim.pdf", 5000)

    (sidecar,) = text_sidecars([entry], _room(2048), max_parts=40).sidecars

    assert sidecar.extraction_capped is False
    assert re.search(r"\d+%", sidecar_note([sidecar]))


def test_a_single_whole_sidecar_needs_no_progress_message(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import sidecar_progress_message, text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 100)
    entry = _entry(uploads, "cim.pdf", 5000)

    (sidecar,) = text_sidecars([entry], _room(2048), max_parts=2).sidecars

    assert sidecar_progress_message(sidecar) is None


def test_capping_is_flagged_exactly_at_the_extractors_byte_ceiling(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import sidecar_note, text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 4096)

    over_entry = _docx_entry(uploads, "over.docx", "x" * 4097)
    (over,) = text_sidecars([over_entry], _room(100_000), max_parts=1).sidecars
    assert over.truncated is True
    assert over.capped is True
    assert over.has_more is False
    assert "rest was not sent" in sidecar_note([over])

    at_cap_entry = _docx_entry(uploads, "at_cap.docx", "x" * 4096)
    (at_cap,) = text_sidecars([at_cap_entry], _room(100_000), max_parts=1).sidecars
    assert at_cap.truncated is False
    assert at_cap.capped is False
    assert "rest was not sent" not in sidecar_note([at_cap])


def test_a_higher_live_part_cap_raises_the_extraction_ceiling_too(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 4096)
    entry = _docx_entry(uploads, "cim.docx", "x" * 20_000)

    (low,) = text_sidecars([entry], _room(100_000), max_parts=1).sidecars
    assert low.total_bytes == 4096

    sandbox_uploads._extractions.clear()
    (high,) = text_sidecars([entry], _room(100_000), max_parts=2).sidecars
    assert high.total_bytes == 8192


def test_a_lowered_part_cap_refuses_a_resumed_document_instead_of_sending_one_more_chunk(
    uploads, monkeypatch, fresh_extractions
):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 10_000)
    entry = _entry(uploads, "cim.pdf", 5000)
    progress = {entry.name: {"stamp": list(entry.stamp), "offset": 4096, "part": 2}}

    plan = text_sidecars([entry], _room(2048), progress=progress, max_parts=2)

    assert plan.sidecars == []
    assert plan.failed == [entry]
    assert plan.progress_updates[entry.name] is None


def test_only_documents_get_a_text_sidecar(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "text")
    sheet = _entry(uploads, "sales.csv", 5000)
    image = _entry(uploads, "chart.png", 5000)

    plan = text_sidecars([sheet, image], _room(100_000))

    assert plan.sidecars == []
    assert plan.failed == [sheet, image]


def test_a_document_with_no_room_left_is_deferred_not_failed(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "text")
    entry = _entry(uploads, "cim.pdf", 5000)

    plan = text_sidecars([entry], _room(512))

    assert plan.sidecars == [] and plan.failed == []
    assert plan.deferred == [entry]


def test_a_document_deferred_before_its_first_part_still_gets_a_cursor(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "text")
    entry = _entry(uploads, "cim.pdf", 5000)

    plan = text_sidecars([entry], _room(512))

    assert plan.deferred == [entry]
    assert plan.progress_updates[entry.name] == {"stamp": list(entry.stamp), "offset": 0, "part": 0}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda stamp: {"stamp": stamp},
        lambda stamp: {"stamp": 5, "offset": 2, "part": 1},
        lambda stamp: {"stamp": stamp, "offset": "abc", "part": 1},
        lambda stamp: {"stamp": stamp, "offset": -5, "part": 2},
        lambda stamp: {"stamp": stamp, "offset": 2, "part": -7},
        lambda stamp: {"stamp": stamp, "offset": 1.5, "part": 1},
    ],
)
def test_a_malformed_cursor_is_discarded_not_raised(uploads, monkeypatch, fresh_extractions, mutate):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "text")
    entry = _entry(uploads, "cim.pdf", 5000)
    progress = {entry.name: mutate(list(entry.stamp))}

    plan = text_sidecars([entry], _room(100_000), progress=progress)

    assert plan.failed == [] and plan.deferred == []
    (sidecar,) = plan.sidecars
    assert sidecar.part == 1 and sidecar.text == "text"


def test_a_cursor_for_text_that_changed_between_parts_restarts_the_document(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_MIN_SIDECAR_BYTES", 1)
    entry = _entry(uploads, "cim.pdf", 5000)
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "a" * 3000)
    first = text_sidecars([entry], _room(1000))
    assert first.sidecars[0].has_more

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "b" * 3000)
    second = text_sidecars([entry], _room(1000), progress={entry.name: first.progress_updates[entry.name]})

    (sidecar,) = second.sidecars
    assert sidecar.part == 1 and sidecar.text.startswith("b")


def test_a_cursor_at_the_part_cap_for_changed_text_restarts_instead_of_being_refused(
    uploads, monkeypatch, fresh_extractions
):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_MIN_SIDECAR_BYTES", 1)
    entry = _entry(uploads, "cim.pdf", 5000)
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "a" * 3000)
    first = text_sidecars([entry], _room(1000), max_parts=2)
    at_cap = {entry.name: {**first.progress_updates[entry.name], "part": 2}}

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "b" * 3000)
    plan = text_sidecars([entry], _room(1000), progress=at_cap, max_parts=2)

    assert plan.failed == []
    (sidecar,) = plan.sidecars
    assert sidecar.part == 1 and sidecar.text.startswith("b")


def test_a_cursor_inside_a_multibyte_character_restarts_the_document(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "žluťoučký kůň")
    entry = _entry(uploads, "cim.pdf", 5000)
    progress = {entry.name: {"stamp": list(entry.stamp), "offset": 1, "part": 1}}

    plan = text_sidecars([entry], _room(100_000), progress=progress)

    (sidecar,) = plan.sidecars
    assert sidecar.part == 1 and sidecar.text == "žluťoučký kůň"


def test_a_sidecar_never_replaces_a_file_the_user_already_has(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "text")
    entry = _entry(uploads, "cim.pdf", 5000)
    _write(uploads, "cim.pdf.txt", b"the user's own notes")

    assert text_sidecars([entry], _room(100_000)).failed == [entry]


def test_a_document_with_no_readable_text_is_unreadable(uploads, fresh_extractions):
    from app.chat.sandbox_uploads import text_sidecars

    entry = _entry(uploads, "scan.pdf", 5000)

    plan = text_sidecars([entry], _room(100_000))
    assert plan.unreadable == [entry]
    assert plan.failed == []


def test_a_turn_carries_at_most_a_bounded_number_of_sidecars(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "text")
    entries = [_entry(uploads, f"doc{i}.pdf", 5000) for i in range(12)]

    plan = text_sidecars(entries, _room(500_000))

    assert len(plan.sidecars) == sandbox_uploads._MAX_SIDECARS_PER_TURN
    assert len(plan.deferred) == 12 - sandbox_uploads._MAX_SIDECARS_PER_TURN


def test_the_undeliverable_note_names_a_bounded_number_of_files():
    note = undeliverable_note([f"f{i}.pdf" for i in range(40)])

    assert "f0.pdf" in note and "and 35 more" in note
    assert "f39.pdf" not in note


def test_a_text_extraction_that_runs_too_long_yields_no_sidecar(uploads, monkeypatch, fresh_extractions):
    import threading

    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    release = threading.Event()
    monkeypatch.setattr(sandbox_uploads, "EXTRACTION_TIMEOUT_S", 0.05)
    monkeypatch.setattr(sandbox_uploads, "_child_extract", lambda path, max_bytes: release.wait(5) and b"")
    entry = _entry(uploads, "cim.pdf", 5000)

    try:
        assert text_sidecars([entry], _room(100_000)).unreadable == [entry]
    finally:
        release.set()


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


def test_a_sidecar_never_replaces_a_visible_file_stored_elsewhere(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "text")
    entry = _entry(uploads, "cim.pdf", 5000)

    plan = text_sidecars([entry], _room(100_000), frozenset({"cim.pdf", "cim.pdf.txt"}))

    assert plan.failed == [entry] and plan.sidecars == []


def test_a_document_still_queued_for_extraction_is_deferred_not_failed(uploads, monkeypatch, fresh_extractions):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    release = threading.Event()
    pool = ThreadPoolExecutor(max_workers=1)
    pool.submit(release.wait, 5)
    monkeypatch.setattr(sandbox_uploads, "_extraction_pool", pool)
    monkeypatch.setattr(sandbox_uploads, "EXTRACTION_TIMEOUT_S", 0.05)
    entry = _entry(uploads, "cim.pdf", 5000)

    plan = text_sidecars([entry], _room(100_000))

    release.set()
    pool.shutdown(wait=True)
    assert plan.deferred == [entry] and plan.failed == [] and plan.sidecars == []


def test_a_large_document_is_delivered_in_numbered_parts_across_calls(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    full_text = "revenue " * 2000
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: full_text)
    entry = _entry(uploads, "cim.pdf", 5000)
    full_bytes = full_text.encode("utf-8")

    progress: dict = {}
    delivered = b""
    names = []
    has_mores = []
    parts = []
    for _ in range(10):
        plan = text_sidecars([entry], _room(2048), progress=progress)
        if not plan.sidecars:
            break
        (sidecar,) = plan.sidecars
        names.append(sidecar.name)
        has_mores.append(sidecar.has_more)
        parts.append(sidecar.part)
        delivered += sidecar.text.encode("utf-8")
        update = plan.progress_updates.get(entry.name, "unset")
        if update is None:
            progress.pop(entry.name, None)
        elif update != "unset":
            progress[entry.name] = update
        if not sidecar.has_more:
            break

    assert delivered == full_bytes
    assert has_mores == [True] * (len(has_mores) - 1) + [False]
    assert parts == list(range(1, len(parts) + 1))
    assert names[0] == "cim.pdf.part1.txt"
    assert names[-1] == f"cim.pdf.part{len(names)}.txt"
    assert len(names) > 1
    assert entry.name not in progress


def test_utf8_safe_prefix_never_splits_a_character():
    from app.chat.sandbox_uploads import _utf8_safe_prefix

    text = "a" * 10 + "žž" + "b" * 10
    encoded = text.encode("utf-8")

    for cut in range(len(encoded) + 1):
        prefix = _utf8_safe_prefix(encoded[:cut])
        prefix.decode("utf-8")
        assert len(prefix) <= cut


def test_a_multibyte_character_straddling_a_chunk_boundary_is_not_corrupted(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    full_text = "a" * 2047 + "žž" + "b" * 2047
    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: full_text)
    entry = _entry(uploads, "cim.pdf", 5000)
    full_bytes = full_text.encode("utf-8")

    progress: dict = {}
    delivered = b""
    for _ in range(10):
        plan = text_sidecars([entry], _room(2048), progress=progress)
        (sidecar,) = plan.sidecars
        delivered += sidecar.text.encode("utf-8")
        update = plan.progress_updates.get(entry.name)
        if update is None:
            break
        progress[entry.name] = update

    assert delivered == full_bytes
    assert delivered.decode("utf-8") == full_text


def test_a_sidecar_that_would_collide_with_a_real_upload_fails_instead_of_overwriting_it(
    uploads, monkeypatch, fresh_extractions
):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 5000)
    entry = _entry(uploads, "cim.pdf", 5000)
    _write(uploads, "cim.pdf.part2.txt", b"someone else's real upload")

    plan = text_sidecars([entry], _room(2048))
    (first,) = plan.sidecars
    assert first.name == "cim.pdf.part1.txt" and first.has_more is True

    progress = {entry.name: plan.progress_updates[entry.name]}
    second_plan = text_sidecars([entry], _room(2048), progress=progress)

    assert second_plan.sidecars == []
    assert second_plan.failed == [entry]
    assert second_plan.progress_updates[entry.name] is None
    assert (uploads / "cim.pdf.part2.txt").read_bytes() == b"someone else's real upload"


def test_a_single_chunk_delivery_reports_no_pending_progress(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "short text")
    entry = _entry(uploads, "cim.pdf", 5000)

    plan = text_sidecars([entry], _room(100_000))

    assert plan.progress_updates == {entry.name: None}
    assert plan.sidecars[0].has_more is False
    assert plan.sidecars[0].part == 1


def test_a_replaced_file_restarts_its_chunk_delivery(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_document_text", lambda path, *_: "x" * 5000)
    entry = _entry(uploads, "cim.pdf", 5000)

    stale_progress = {entry.name: {"stamp": [999999, 999999, 999999], "offset": 4000, "part": 7}}

    plan = text_sidecars([entry], _room(2048), progress=stale_progress)

    (sidecar,) = plan.sidecars
    assert sidecar.part == 1
    assert sidecar.name == "cim.pdf.part1.txt"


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


def test_unreadable_and_deferred_notes_name_the_files_and_forbid_claiming_to_have_read_them():
    from app.chat.sandbox_uploads import deferred_note, unreadable_note

    unreadable = unreadable_note(["scan.pdf"])
    assert "scan.pdf" in unreadable and "scan" in unreadable and "Do not claim to have read it" in unreadable
    deferred = deferred_note(["second.pdf"])
    assert "second.pdf" in deferred and "later message" in deferred and "Do not claim to have read it yet" in deferred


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


def test_the_unreadable_note_does_not_blame_only_the_document():
    from app.chat.sandbox_uploads import unreadable_note

    assert "the text extractor failed" in unreadable_note(["a.docx"])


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


def test_a_zip_bomb_document_is_refused_not_extracted(uploads, monkeypatch, fresh_extractions):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import refused_note, text_sidecars

    def must_not_run(path):
        raise AssertionError("a refused document must never reach the extractor")

    monkeypatch.setattr(sandbox_uploads, "_child_extract", must_not_run)
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: 1 if keys[-1] == "ooxml_max_uncompressed_mb" else default,
    )
    _docx_with(uploads / "bomb.docx", {**_MINIMAL_DOCX, "word/media/image1.png": b"\0" * (3 * 1024 * 1024)})
    entry = next(e for e in sandbox_uploads.list_uploads(uploads, visible_names=_all(uploads)) if e.name == "bomb.docx")

    plan = text_sidecars([entry], _room(100_000))

    assert plan.refused == [entry]
    assert plan.unreadable == []
    note = refused_note(["bomb.docx"])
    assert "password" not in note and "text layer" not in note


def test_a_capped_extraction_stays_flagged_when_its_cache_entry_is_evicted_meanwhile(
    uploads, monkeypatch, fresh_extractions
):
    from app.chat import sandbox_uploads
    from app.chat.sandbox_uploads import text_sidecars

    monkeypatch.setattr(sandbox_uploads, "_NOTE_ALLOWANCE_BYTES", 0)
    monkeypatch.setattr(sandbox_uploads, "MAX_TURN_UPLOAD_BYTES", 4096)
    monkeypatch.setattr(sandbox_uploads, "_child_extract", lambda path, max_bytes: b"x" * 4097)
    real_document_text = sandbox_uploads._document_text

    def document_text_then_evict(path, max_bytes):
        text = real_document_text(path, max_bytes)
        sandbox_uploads._extractions.clear()
        return text

    monkeypatch.setattr(sandbox_uploads, "_document_text", document_text_then_evict)
    entry = _entry(uploads, "cim.pdf", 5000)

    (sidecar,) = text_sidecars([entry], _room(100_000), max_parts=1).sidecars

    assert sidecar.truncated is True
    assert sidecar.capped is True
