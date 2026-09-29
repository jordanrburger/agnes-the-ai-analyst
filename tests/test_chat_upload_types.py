"""Tests for src/chat_upload_types.py — the single source of truth for what
POST /api/chat/uploads accepts.

Guards the two things #2492 was about: the allowlist itself (pptx/rtf must
be present under kind="document") and that the friendly-label helper never
silently drops a content type (every allowed MIME string resolves to SOME
readable extension, never an empty/blank label).
"""

from __future__ import annotations

from src.chat_upload_types import (
    ALLOWED_CONTENT_TYPES,
    GENERIC_CONTENT_TYPES,
    SNIFFABLE_EXTENSIONS,
    accepted_extensions,
    content_signature_ok,
    describe_sniffed_mismatch,
    describe_unsupported,
    extension_of,
    is_accepted,
    sniff_signature,
)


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


# ---------------------------------------------------------------------------
# Content type OR extension (#2592)
# ---------------------------------------------------------------------------
#
# The type a browser attaches to a picked file is read out of the OS type
# registry, so an allowlist written only in content types is an OS-registry
# check: `.rtf` is registered on some machines and not others, and the same
# file uploaded for one user and 415'd for the next.


def test_extension_of_reads_the_suffix_a_person_would_name() -> None:
    assert extension_of("notes.rtf") == "rtf"
    assert extension_of("NOTES.RTF") == "rtf"
    assert extension_of("my.report.v2.pdf") == "pdf"
    assert extension_of("readme") == ""
    assert extension_of("trailing.") == ""
    # A dotfile has no extension — ".rtf" is a hidden file called "rtf", and
    # reading it as an RTF document would let a name shaped like a config file
    # pass the allowlist.
    assert extension_of(".rtf") == ""
    assert extension_of(None) == ""
    assert extension_of("") == ""


def test_generic_content_types_cover_what_a_browser_sends_for_an_unknown_type() -> None:
    """The values that mean "no idea", which must never be the sole ground
    for a refusal."""
    assert "application/octet-stream" in GENERIC_CONTENT_TYPES
    assert "" in GENERIC_CONTENT_TYPES


def test_rtf_is_accepted_whatever_the_machine_calls_it() -> None:
    """The acceptance criterion of #2592: same file, any machine, same answer."""
    for ct in (
        "text/rtf",  # a machine that registers it one way
        "application/rtf",  # …or the other
        "application/octet-stream",  # …or not at all
        "",  # …or a client that declares nothing
        "application/x-rtf",  # …or a legacy type on nobody's allowlist
    ):
        assert is_accepted("document", ct, "notes.rtf"), f"ct={ct!r} refused a .rtf"


def test_a_known_content_type_still_decides_on_its_own() -> None:
    """A file with no extension is still accepted on a listed type — this is
    additive, it takes nothing away."""
    assert is_accepted("document", "application/pdf", "scan")
    assert is_accepted("image", "image/png", "clipboard")
    # Parquet stays a legitimate `data` upload — but now on its EXTENSION,
    # not on the generic binary type it shares with every other typeless
    # file (see the next test).
    assert is_accepted("data", "application/octet-stream", "rows.parquet")


def test_a_generic_type_never_satisfies_the_allowlist_even_where_it_is_on_it() -> None:
    """`application/octet-stream` is on the `data` list so a binary parquet
    can be uploaded — but it means "the sender could not identify this", so
    honouring it there accepted ANY typeless file as data with its extension
    unread. A `prog.exe` refused as a document uploaded as data (Devin Review
    on #2604); the two kinds must answer the same way for the same reason."""
    assert not is_accepted("data", "application/octet-stream", "prog.exe")
    assert not is_accepted("document", "application/octet-stream", "prog.exe")
    # And the upload the allowlist entry exists for is untouched.
    assert is_accepted("data", "application/octet-stream", "rows.parquet")
    assert is_accepted("data", "application/octet-stream", "rows.csv")


def test_a_matching_extension_outranks_a_contradicting_content_type() -> None:
    """A specific-but-wrong content type does not veto a matching extension.

    Deliberate, and the reason the fallback is not narrowed to
    ``GENERIC_CONTENT_TYPES``: a machine reporting ``application/x-rtf`` for
    a ``.rtf`` has the same unrecognised registry entry as one reporting
    nothing, and the acceptance criterion is "every time". Nothing is given
    up — the declared type is caller-set, never a trust boundary, and
    nothing downstream reads it (the file is stored under its validated name
    and classified from that name, not from the type).
    """
    assert is_accepted("document", "text/csv", "resume.pdf")
    assert is_accepted("document", "text/html", "resume.pdf")
    assert is_accepted("image", "application/pdf", "chart.png")


def test_refusing_takes_both_witnesses_failing() -> None:
    """`prog.exe` is the case that must still be refused — it is the one an
    unidentified content type used to be blamed for."""
    assert not is_accepted("document", "application/octet-stream", "prog.exe")
    assert not is_accepted("document", "application/x-msdownload", "prog.exe")
    # No content type at all is no longer a way past the check: it used to
    # skip validation entirely, so any file declared nothing was accepted.
    assert not is_accepted("document", "", "prog.exe")
    assert not is_accepted("document", None, "prog.exe")
    # A .csv is a data file, not a document, whichever witness is read.
    assert not is_accepted("document", "text/csv", "rows.csv")


def test_extension_aliases_count_as_much_as_their_canonical_spelling() -> None:
    """`accepted_extensions` carries the aliases, and this reads that list —
    so a `.jpeg` from a machine that does not register the type is accepted
    exactly as a `.jpg` is."""
    assert is_accepted("image", "application/octet-stream", "photo.jpeg")
    assert is_accepted("document", "application/octet-stream", "notes.markdown")


# ---------------------------------------------------------------------------
# Plain-language labels (TEAG-213)
# ---------------------------------------------------------------------------


def test_describe_unsupported_names_the_common_shapes() -> None:
    assert describe_unsupported("IMG_4821.heic") == "HEIC photos"
    assert describe_unsupported("photo.HEIF") == "HEIC photos"
    assert describe_unsupported("message.msg") == "Outlook .msg files"
    assert describe_unsupported("deck.key") == "Keynote files"
    assert describe_unsupported("archive.zip") == "zip archives"


def test_describe_unsupported_is_none_for_anything_else() -> None:
    assert describe_unsupported("prog.exe") is None
    assert describe_unsupported("readme") is None
    assert describe_unsupported(None) is None


# ---------------------------------------------------------------------------
# Content sniffing — images and PDF only (TEAG-213)
# ---------------------------------------------------------------------------


def test_sniffable_extensions_is_images_and_pdf_only() -> None:
    assert SNIFFABLE_EXTENSIONS == {"png", "jpg", "jpeg", "gif", "webp", "svg", "pdf"}


def test_sniff_signature_recognizes_every_accepted_image_format_and_pdf() -> None:
    assert sniff_signature(b"\x89PNG\r\n\x1a\n" + b"\x00" * 10) == "png"
    assert sniff_signature(b"\xff\xd8\xff" + b"\x00" * 10) == "jpg"
    assert sniff_signature(b"GIF89a" + b"\x00" * 10) == "gif"
    assert sniff_signature(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 10) == "webp"
    assert sniff_signature(b"%PDF-1.4\n") == "pdf"
    assert sniff_signature(b'<?xml version="1.0"?><svg xmlns="x"></svg>') == "svg"
    assert sniff_signature(b"<svg xmlns='x'></svg>") == "svg"


def test_sniff_signature_names_the_two_common_impostors() -> None:
    """A HEIC photo (ISO-BMFF `ftyp` box) and a Windows executable (`MZ`
    header) are the two TEAG-213 bypass cases worth naming specifically."""
    assert sniff_signature(b"\x00\x00\x00\x18ftypheic" + b"\x00" * 16) == "heic"
    assert sniff_signature(b"\x00\x00\x00\x18ftypmif1" + b"\x00" * 16) == "heic"
    assert sniff_signature(b"MZ" + b"\x00" * 30) == "exe"


def test_sniff_signature_is_none_for_unrecognized_bytes() -> None:
    assert sniff_signature(b"just some text, not any known format") is None
    assert sniff_signature(b"") is None


def test_content_signature_ok_is_true_for_unsniffed_extensions() -> None:
    """DOCX/PPTX/RTF/DOC are outside this module's scope (TEAG-213) — nothing
    to check, so any bytes pass."""
    assert content_signature_ok("brief.docx", b"anything at all")
    assert content_signature_ok("notes.rtf", b"")


def test_content_signature_ok_catches_a_renamed_heic():
    """The exact bypass TEAG-213 closes: a HEIC's real bytes don't match the
    JPEG signature its new `.jpg` extension claims."""
    heic_bytes = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 16
    assert not content_signature_ok("vacation.jpg", heic_bytes)
    # ".heic" itself is not a claimed/sniffable extension (SNIFFABLE_EXTENSIONS
    # is images-this-module-accepts + pdf, and HEIC isn't an accepted image
    # type at all) — nothing to check, so it passes trivially.
    assert content_signature_ok("photo.heic", heic_bytes)


def test_content_signature_ok_catches_a_renamed_executable():
    assert not content_signature_ok("invoice.pdf", b"MZ" + b"\x00" * 30)


def test_content_signature_ok_accepts_the_real_thing():
    assert content_signature_ok("chart.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 10)
    assert content_signature_ok("report.pdf", b"%PDF-1.4\n")
    assert content_signature_ok("photo.jpg", b"\xff\xd8\xff" + b"\x00" * 10)
    assert content_signature_ok("photo.jpeg", b"\xff\xd8\xff" + b"\x00" * 10)


def test_describe_sniffed_mismatch_names_the_impostor():
    heic_bytes = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 16
    assert describe_sniffed_mismatch(heic_bytes) == "HEIC photos"
    assert describe_sniffed_mismatch(b"MZ" + b"\x00" * 30) == "a Windows program"
    assert describe_sniffed_mismatch(b"unrecognized bytes here") is None
