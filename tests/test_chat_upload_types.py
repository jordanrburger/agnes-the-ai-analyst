"""Tests for src/chat_upload_types.py — the single source of truth for what
POST /api/chat/uploads accepts.

Guards the two things #2492 was about: the allowlist itself (pptx/rtf must
be present under kind="document") and that the friendly-label helper never
silently drops a content type (every allowed MIME string resolves to SOME
readable extension, never an empty/blank label).
"""

from __future__ import annotations

from src.chat_upload_types import ALLOWED_CONTENT_TYPES, accepted_extensions


def test_document_allowlist_includes_pptx_and_rtf() -> None:
    """.pptx and both RTF content types are accepted document uploads (#2492)."""
    doc_types = ALLOWED_CONTENT_TYPES["document"]
    assert "application/vnd.openxmlformats-officedocument.presentationml.presentation" in doc_types
    assert "application/rtf" in doc_types
    assert "text/rtf" in doc_types


def test_accepted_extensions_are_readable_for_every_kind() -> None:
    """Every allowed content type resolves to a non-empty, non-MIME label."""
    for kind in ALLOWED_CONTENT_TYPES:
        labels = accepted_extensions(kind)
        assert labels, f"kind={kind!r} produced no accepted extensions"
        for label in labels:
            assert label, f"kind={kind!r} produced a blank label"
            # A friendly label never round-trips as a raw ooxml/openxml MIME
            # string — that's exactly what made the old 415 detail unreadable.
            assert "openxmlformats" not in label


def test_accepted_extensions_document_kind_lists_pptx_and_rtf() -> None:
    labels = accepted_extensions("document")
    assert "pptx" in labels
    assert "rtf" in labels
    assert "docx" in labels
    assert "pdf" in labels
