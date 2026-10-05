from __future__ import annotations

import pytest

from src.chat_upload_types import ALLOWED_CONTENT_TYPES, accepted_extensions
from src.corpus_allowlist import (
    BUNDLE_EXTENSIONS,
    LIBRARY_REFUSAL_REASONS,
    TIER1_EXTENSIONS,
    TIER2_EXTENSIONS,
    classify,
    library_refusal,
)
from src.ingest.runner import IMAGE_EXTS
from src.ingest.text_extract import _HTML_EXTS, _OFFICE_EXTS, _PLAIN_EXTS


def _chat_extensions() -> set[str]:
    out: set[str] = set()
    for kind in ALLOWED_CONTENT_TYPES:
        out.update(e for e in accepted_extensions(kind) if "/" not in e)
    return out


def _library_extensions() -> set[str]:
    return set(TIER1_EXTENSIONS) | set(TIER2_EXTENSIONS) | set(BUNDLE_EXTENSIONS)


def test_every_chat_extension_is_stored_by_the_library_or_declared_refused():
    undecided = {e for e in _chat_extensions() if classify(f"x.{e}") is None} - set(LIBRARY_REFUSAL_REASONS)
    assert undecided == set(), (
        f"chat accepts {sorted(undecided)} but the Library refuses them and nothing says so: add the "
        "extension to src/corpus_allowlist.py (with a reader) or to LIBRARY_REFUSAL_REASONS (with a reason)"
    )


def test_declared_refusals_are_real():
    chat = _chat_extensions()
    for ext, reason in LIBRARY_REFUSAL_REASONS.items():
        assert classify(f"x.{ext}") is None, f".{ext} is declared refused but the Library accepts it"
        assert ext in chat, f".{ext} is declared refused but chat does not accept it, so the entry is dead"
        assert reason.strip()


def test_every_extension_a_reader_handles_is_on_the_library_list():
    readable = set(_PLAIN_EXTS) | set(_HTML_EXTS) | set(_OFFICE_EXTS) | set(IMAGE_EXTS)
    missing = readable - _library_extensions()
    assert missing == set(), f"readers exist for {sorted(missing)} but the Library refuses them at upload"


@pytest.mark.parametrize("ext", ["htm", "markdown", "log", "text"])
def test_extensions_with_a_text_reader_are_tier1(ext):
    assert classify(f"notes.{ext}") == "tier1"


@pytest.mark.parametrize("ext", ["doc", "svg", "xls", "tiff", "tif", "yaml", "yml", "msg"])
def test_extensions_without_an_ingest_reader_stay_refused(ext):
    assert classify(f"file.{ext}") is None


def test_library_refusal_is_none_for_a_stored_type():
    assert library_refusal("report.pdf") is None
    assert library_refusal("page.HTM") is None


@pytest.mark.parametrize("ext", ["doc", "svg", "xls"])
def test_library_refusal_names_the_extension_and_the_way_out(ext):
    message = library_refusal(f"file.{ext}")
    assert message is not None
    assert ext in message.lower()


def test_library_refusal_has_a_generic_message_for_an_unlisted_extension():
    assert library_refusal("archive.dwg")
    assert library_refusal("noextension")
