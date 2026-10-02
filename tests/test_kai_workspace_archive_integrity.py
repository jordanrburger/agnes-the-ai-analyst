"""``GET /api/kai/workspace`` never serves an archive it cannot read back.

The engine rejects a payload that is not a valid gzipped tar with an opaque
"Workspace payload is not a valid gzipped tar archive" (#3092). The server now
reads the archive back before serving it, rebuilds once when that fails (a file
changing during the pack is the likeliest cause), and answers a typed 500 when
the second attempt fails too — so a defect on this side is named here rather
than surfacing as the engine's message.
"""

from __future__ import annotations

import gzip
import io
import tarfile

import pytest
from fastapi import HTTPException

from app.api import kai as kai_mod


def _archive(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w|") as tar:
        for name, payload in members.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


GOOD = _archive({"CLAUDE.md": b"hello", ".claude/settings.json": b"{}"})


def test_verify_accepts_a_valid_archive():
    assert kai_mod._verify_workspace_archive(GOOD, expected_members=2) is None


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(GOOD[: len(GOOD) // 2], id="truncated"),
        pytest.param(GOOD[:-4], id="missing-gzip-trailer"),
        pytest.param(b'{"detail":"boom"}', id="error-body"),
        pytest.param(b"", id="empty"),
    ],
)
def test_verify_rejects_a_damaged_archive(bad):
    with pytest.raises(ValueError):
        kai_mod._verify_workspace_archive(bad, expected_members=2)


def test_verify_rejects_a_member_count_mismatch():
    with pytest.raises(ValueError, match="members"):
        kai_mod._verify_workspace_archive(GOOD, expected_members=3)


def _script(monkeypatch, outcomes):
    """Make the single-shot builder yield ``outcomes`` in turn; count calls."""
    calls = []

    def fake(session=None, *, conn=None, owner=None):
        calls.append(1)
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(kai_mod, "_build_workspace_archive_once", fake)
    return calls


def test_a_valid_first_build_is_served_without_a_retry(monkeypatch):
    calls = _script(monkeypatch, [(GOOD, 2)])
    assert kai_mod._build_workspace_archive() == GOOD
    assert len(calls) == 1


def test_a_damaged_first_build_is_rebuilt_once(monkeypatch):
    calls = _script(monkeypatch, [(GOOD[: len(GOOD) // 2], 2), (GOOD, 2)])
    assert kai_mod._build_workspace_archive() == GOOD
    assert len(calls) == 2


def test_a_file_changing_during_the_pack_is_rebuilt_once(monkeypatch):
    calls = _script(monkeypatch, [OSError("unexpected end of data"), (GOOD, 2)])
    assert kai_mod._build_workspace_archive() == GOOD
    assert len(calls) == 2


def test_two_damaged_builds_answer_a_typed_500(monkeypatch):
    damaged = GOOD[: len(GOOD) // 2]
    calls = _script(monkeypatch, [(damaged, 2), (damaged, 2)])
    with pytest.raises(HTTPException) as exc:
        kai_mod._build_workspace_archive()
    assert exc.value.status_code == 500
    assert exc.value.detail == "kai_workspace_invalid"
    assert len(calls) == 2


def test_two_pack_errors_answer_a_typed_500(monkeypatch):
    _script(monkeypatch, [OSError("gone"), tarfile.TarError("bad")])
    with pytest.raises(HTTPException) as exc:
        kai_mod._build_workspace_archive()
    assert exc.value.detail == "kai_workspace_invalid"


def test_no_workspace_is_still_none_and_is_not_retried(monkeypatch):
    calls = _script(monkeypatch, [(None, 0)])
    assert kai_mod._build_workspace_archive() is None
    assert len(calls) == 1


def test_a_deliberate_refusal_is_never_retried(monkeypatch):
    calls = _script(monkeypatch, [HTTPException(status_code=500, detail="kai_workspace_too_large")])
    with pytest.raises(HTTPException) as exc:
        kai_mod._build_workspace_archive()
    assert exc.value.detail == "kai_workspace_too_large"
    assert len(calls) == 1


def test_a_discarded_archive_leaves_no_upload_record(monkeypatch):
    """The builder records its uploads before the archive is verified; a record
    for bytes that were never served would make the turn path skip a re-send
    (Devin review on #3118)."""
    cleared = []
    monkeypatch.setattr(kai_mod.sandbox_uploads, "clear_archive_uploads", lambda chat_id: cleared.append(chat_id))
    damaged = GOOD[: len(GOOD) // 2]
    _script(monkeypatch, [(damaged, 2), (damaged, 2)])

    class _Session:
        id = "chat-1"

    with pytest.raises(HTTPException):
        kai_mod._build_workspace_archive(_Session())
    assert cleared == ["chat-1", "chat-1"]


def test_a_served_archive_keeps_its_upload_record(monkeypatch):
    cleared = []
    monkeypatch.setattr(kai_mod.sandbox_uploads, "clear_archive_uploads", lambda chat_id: cleared.append(chat_id))
    _script(monkeypatch, [(GOOD, 2)])

    class _Session:
        id = "chat-1"

    assert kai_mod._build_workspace_archive(_Session()) == GOOD
    assert cleared == []


def test_a_pack_that_fails_before_recording_keeps_the_previous_record(monkeypatch):
    """A failed rebuild must not erase the record of an earlier, delivered archive:
    only an attempt that actually wrote a record may retract it (Devin review)."""
    cleared = []
    monkeypatch.setattr(kai_mod.sandbox_uploads, "clear_archive_uploads", lambda chat_id: cleared.append(chat_id))
    _script(monkeypatch, [OSError("gone"), OSError("gone again")])

    class _Session:
        id = "chat-1"

    with pytest.raises(HTTPException):
        kai_mod._build_workspace_archive(_Session())
    assert cleared == []
