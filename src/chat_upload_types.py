"""Single source of truth for what ``POST /api/chat/uploads`` accepts.

Split out of ``app/api/chat_uploads.py`` (#2492): ``.pptx`` was a first-class
artifact everywhere else in the product — ``src/office_preview.py`` renders
decks slide by slide, ``app/api/chat_session_files.py`` previews them, the
ingest pipeline already converts them (``src/ingest/convert.py``) — except
here, where the content-type allowlist silently omitted it. Worse, the
agent-facing prompt (``app/chat/agent_profile.py``) told users a document
was something it could hand back to them without ever checking this list, so
the two had drifted apart with nothing to catch it.

A single module both sides import closes that gap structurally: the upload
endpoint's validation *and* rejection message, and the agent prompt's
description of what a user can attach, all read the same dict. Change what's
accepted here and both follow — there is no second list to remember to edit.

Deliberately dependency-free (no FastAPI/pydantic): ``app.chat.agent_profile``
is on the path of every chat session spawn and must not pull in the upload
router's dependency surface just to read a python dict.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Allowlist
# ---------------------------------------------------------------------------

#: kind -> allowed ``Content-Type`` values for a chat upload.
ALLOWED_CONTENT_TYPES: dict[str, frozenset[str]] = {
    "data": frozenset(
        {
            "text/csv",
            "text/plain",
            "application/vnd.ms-excel",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/octet-stream",  # parquet is binary
            "application/parquet",
        }
    ),
    "image": frozenset(
        {
            "image/png",
            "image/jpeg",
            "image/gif",
            "image/webp",
            "image/svg+xml",
        }
    ),
    "document": frozenset(
        {
            "application/pdf",
            "text/plain",
            "text/markdown",
            "application/msword",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            # RTF: browsers disagree on the Content-Type they send for it, so
            # both known values are accepted. The ingest pipeline already
            # treats ``.rtf`` as a supported (tier1) extension
            # (``src/corpus_allowlist.py``), so accepting the upload does not
            # just move the failure one step later.
            "application/rtf",
            "text/rtf",
        }
    ),
}

#: Content types that carry no information about the file.
#:
#: The type a browser attaches to a picked file is read from the OPERATING
#: SYSTEM's type registry, not from the bytes — so an extension the machine
#: has no entry for arrives as ``application/octet-stream``, and some upload
#: clients omit the field entirely. ``.rtf`` is exactly that kind of
#: extension: registered on some machines and not others, which is how the
#: same file uploaded for one user and 415'd for the next with no difference
#: either of them could see (#2592). Neither value is evidence against a
#: file, so neither may be the sole ground for refusing one.
GENERIC_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "",
        "application/octet-stream",
        "binary/octet-stream",
    }
)


#: ``Content-Type`` -> short, human-readable label for the rejection message
#: and the agent prompt. A raw MIME string like
#: ``application/vnd.openxmlformats-officedocument.presentationml.presentation``
#: is unreadable in an error toast or a system prompt; nobody types a
#: Content-Type by hand, they think in file extensions.
_CONTENT_TYPE_LABELS: dict[str, str] = {
    "text/csv": "csv",
    "text/plain": "txt",
    "text/markdown": "md",
    "application/rtf": "rtf",
    "text/rtf": "rtf",
    "application/pdf": "pdf",
    "application/msword": "doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.ms-excel": "xls",
    "application/parquet": "parquet",
    # Not a general label for octet-stream — inside THIS allowlist it is the
    # binary parquet upload and nothing else (see the "data" set above). The
    # helper used to fall through and hand a raw MIME string to a picker and a
    # prompt that had both been promised extensions (Devin Review on #2505);
    # the set dedups it against `application/parquet`.
    "application/octet-stream": "parquet",
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/svg+xml": "svg",
}


#: Suffixes a file can carry for a label whose canonical spelling differs.
#: `image/jpeg` is accepted, and a file named `.jpeg` is exactly as accepted as
#: one named `.jpg` — but the label map has one canonical label per type, so
#: without this the alias looked unsupported everywhere the labels are shown
#: (Devin Review on #2505: the prompt told the agent to refuse anything not
#: listed, which would have refused a `.jpeg` the endpoint takes).
_EXTRA_SUFFIXES: dict[str, tuple[str, ...]] = {
    "jpg": ("jpeg",),
    "md": ("markdown",),
}


def accepted_extensions(kind: str) -> list[str]:
    """Sorted, human-readable extensions accepted for one upload ``kind``.

    Every accepted type carries a label, so the result is extensions and only
    extensions — the contract its callers depend on: the picker's hint, the
    agent prompt, and the message the upload endpoint returns when it REFUSES
    a file. That last one is why aliases belong here rather than in a
    picker-only helper: all three tell a person what they may attach, and a
    list that omits `.jpeg` is wrong in every one of them.

    An unlabelled type still falls back to its raw Content-Type rather than
    vanishing: a visible oddity is easier to notice than a silently shorter
    list.
    """
    out: set[str] = set()
    for ct in ALLOWED_CONTENT_TYPES[kind]:
        label = _CONTENT_TYPE_LABELS.get(ct, ct)
        out.add(label)
        out.update(_EXTRA_SUFFIXES.get(label, ()))
    return sorted(out)


def extension_of(filename: str | None) -> str:
    """The lowercase extension of ``filename``, without the dot ("" if none).

    Deliberately not ``Path(...).suffix``: this reads a name a BROWSER
    supplied, and the answer feeds an allowlist test, so a hidden dotfile
    (``.rtf``) must not read as an ``rtf`` document and a trailing dot must
    not read as an empty extension that matches nothing by accident.
    """
    name = (filename or "").strip()
    dot = name.rfind(".")
    if dot <= 0 or dot == len(name) - 1:
        return ""
    return name[dot + 1 :].lower()


def is_accepted(kind: str, content_type: str | None, filename: str | None) -> bool:
    """Does this upload qualify for ``kind`` — by content type OR extension?

    The allowlist is written in content types, but the product's promise, the
    picker's hint, the agent prompt and the endpoint's own rejection message
    are all written in EXTENSIONS. That gap is not cosmetic: the content type
    a browser attaches comes from the machine's type registry rather than from
    the file, so ``.rtf`` uploaded for one user and 415'd for the next — same
    file, same build, no difference either could see (#2592).

    So either witness suffices. A content type on the allowlist is accepted as
    before; otherwise the extension decides, which is the vocabulary the
    refusal already speaks. Refusing needs BOTH to fail, and ``prog.exe`` sent
    as ``application/octet-stream`` still fails both.

    One exception, and it is the whole point: a GENERIC content type never
    satisfies the type branch, even where it sits on a kind's allowlist.
    ``application/octet-stream`` is on the ``data`` list so that a binary
    parquet can be uploaded — but it means "the sender could not identify
    this", so honouring it there accepted ANY typeless file as data,
    extension unread. A ``prog.exe`` that 415'd as a document uploaded as
    data (Devin Review on #2604). Parquet is unaffected: ``parquet`` is one
    of ``accepted_extensions("data")``, so a ``.parquet`` passes on the
    witness that was actually meant.

    The fallback is deliberately NOT narrowed to ``GENERIC_CONTENT_TYPES``,
    even though the rejection message branches on that set to decide which
    reason to name. A machine that reports ``application/x-rtf`` for a
    ``.rtf`` is the same defect as one that reports nothing — a registry
    entry Agnes does not recognise — and narrowing here would leave that user
    broken while the acceptance criterion says "every time". Nor is anything
    given up by it: ``Content-Type`` on a multipart part is set by the caller
    and has never been a trust boundary (a raw POST can claim any value), and
    nothing downstream reads it — the file is stored under its validated
    name, and ``app.corpus_ingest`` classifies the artifact from that name,
    never from the declared type. The extension is the witness that actually
    governs what happens to the bytes, so it is the one that should decide.
    """
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct not in GENERIC_CONTENT_TYPES and ct in ALLOWED_CONTENT_TYPES[kind]:
        return True
    return extension_of(filename) in set(accepted_extensions(kind))


def picker_accept(*kinds: str) -> str:
    """The `accept` attribute for a file input offering these upload kinds.

    Derived from the SAME allowlist the endpoint validates against, because a
    hand-written copy is what drifted: the server began accepting `.pptx` and
    `.rtf` while the browse dialog still listed only PDF, images, TXT and MD,
    so the format the agent said it could take was one a user could not pick
    (Devin Review on #2505). Drag-and-drop bypassed the hint and worked, which
    made it look like the file itself was the problem.

    Carries both extensions and Content-Types: the extension is what a picker
    matches on for a file whose type the OS reports oddly, and the MIME entry
    is what it matches on when the extension is missing entirely.
    """
    exts: set[str] = set()
    mimes: set[str] = set()
    for kind in kinds:
        mimes.update(ALLOWED_CONTENT_TYPES[kind])
        # Aliases included: `accepted_extensions` is the one place that knows
        # a label can be spelled more than one way.
        exts.update(e for e in accepted_extensions(kind) if "/" not in e)
    return ",".join([*(f".{e}" for e in sorted(exts)), *sorted(mimes)])


def picker_hint(*kinds: str) -> str:
    """The visible "PDF · PNG · …" line under the drop zone.

    CANONICAL labels only — no aliases. A person skimming a drop zone does not
    need "JPG · JPEG" and "MD · MARKDOWN"; the pairs double the line's length
    and say nothing the reader did not already assume. Completeness belongs to
    the two surfaces where being wrong costs something: the agent prompt
    (which is told to refuse what is not listed) and the endpoint's refusal
    message. Both use `accepted_extensions`, which carries the aliases.
    """
    labels: set[str] = set()
    for kind in kinds:
        for ct in ALLOWED_CONTENT_TYPES[kind]:
            labels.add(_CONTENT_TYPE_LABELS.get(ct, ct))
    return " · ".join(sorted(x.upper() for x in labels))


# ---------------------------------------------------------------------------
# Plain-language labels for a rejection (TEAG-213)
# ---------------------------------------------------------------------------

#: Extension -> a plain-English name for the rejection message, replacing a
#: raw extension or the internal ``kind=`` wording. Only the shapes actually
#: seen in the wild (TEAG-213: an iPhone HEIC photo, Outlook's ``.msg``,
#: Keynote, a zip) get a specific name; anything else falls back to a
#: generic "this file type" phrase — this is a readability aid, not an
#: attempt to name every format that has ever existed.
UNSUPPORTED_LABELS: dict[str, str] = {
    "heic": "HEIC photos",
    "heif": "HEIC photos",
    "msg": "Outlook .msg files",
    "key": "Keynote files",
    "zip": "zip archives",
}


def describe_unsupported(filename: str | None) -> str | None:
    """A plain-English name for ``filename``'s extension, or ``None`` if it
    isn't one of the common shapes ``UNSUPPORTED_LABELS`` names."""
    return UNSUPPORTED_LABELS.get(extension_of(filename))


# ---------------------------------------------------------------------------
# Content sniffing — images and PDF only (TEAG-213)
# ---------------------------------------------------------------------------

#: Extensions this module can verify from the file's own bytes rather than
#: trusting the name. Deliberately narrow: PNG/JPEG/GIF/WEBP/SVG and PDF each
#: have one cheap, reliable leading-bytes signature. Office formats (DOCX,
#: PPTX, RTF, DOC) do not — DOCX and PPTX are both plain ZIP containers, so a
#: magic-byte check alone cannot tell one from a renamed ``.zip`` without
#: unzipping and inspecting ``[Content_Types].xml``, which is real but
#: heavier work than this ticket's scope.
SNIFFABLE_EXTENSIONS: frozenset[str] = frozenset({"png", "jpg", "jpeg", "gif", "webp", "svg", "pdf"})

#: A signature detected in the file's leading bytes -> a plain-English name,
#: for the two impostors worth calling out specifically (TEAG-213: a HEIC
#: photo renamed to ``.jpg``, a Windows executable renamed to ``.pdf``).
#: Anything else unrecognized falls back to a generic mismatch message.
_SNIFF_LABELS: dict[str, str] = {
    "heic": "HEIC photos",
    "exe": "a Windows program",
}

#: ISO-BMFF ``ftyp`` brand codes that identify a HEIC/HEIF photo (the
#: container format the iPhone camera writes).
_HEIC_BRANDS: frozenset[bytes] = frozenset(
    {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevm", b"hevs", b"mif1", b"msf1"}
)


def sniff_signature(head: bytes) -> str | None:
    """Identify a file's real format from its leading bytes, or ``None`` when
    nothing recognized matches.

    Returns one of ``png``, ``jpg``, ``gif``, ``webp``, ``pdf``, ``svg`` (the
    formats this module accepts), or ``heic`` / ``exe`` (the two impostors
    worth naming specifically in a rejection) — never raises, and never reads
    more than ``head`` gives it.
    """
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head[4:8] == b"ftyp" and head[8:12] in _HEIC_BRANDS:
        return "heic"
    if head.startswith(b"MZ"):
        return "exe"
    # SVG is XML text, not a binary signature — a UTF-8 BOM or leading
    # whitespace may precede either an ``<?xml …?>`` prolog or the ``<svg``
    # tag itself, so this looks for either within the sniffed window rather
    # than requiring one at byte 0.
    stripped = head.lstrip(b"\xef\xbb\xbf").lstrip()
    if stripped[:5].lower() == b"<?xml" or stripped[:4].lower() == b"<svg":
        return "svg" if b"<svg" in head.lower() else None
    return None


#: Which sniffed signature(s) satisfy a claimed extension. ``jpg`` and
#: ``jpeg`` are the same format under two spellings; every other sniffable
#: extension maps to exactly one signature.
_SIGNATURE_FOR_EXTENSION: dict[str, str] = {
    "png": "png",
    "jpg": "jpg",
    "jpeg": "jpg",
    "gif": "gif",
    "webp": "webp",
    "svg": "svg",
    "pdf": "pdf",
}


def content_signature_ok(filename: str | None, head: bytes) -> bool:
    """Do ``head``'s magic bytes back up what ``filename``'s extension claims?

    ``True`` when the extension isn't one this module sniffs (nothing to
    check — an Office format is validated by extension/content-type alone, as
    before) or when the sniffed signature matches the claim. ``False`` is the
    "rename the file" bypass this closes: a HEIC renamed to ``.jpg``, or an
    executable renamed to ``.pdf``, sniffs to a signature that does not match
    the extension it was given.
    """
    ext = extension_of(filename)
    wanted = _SIGNATURE_FOR_EXTENSION.get(ext)
    if wanted is None:
        return True
    return sniff_signature(head) == wanted


def describe_sniffed_mismatch(head: bytes) -> str | None:
    """A plain-English name for what ``head`` actually looks like, for a
    rejection message — ``None`` when the real format isn't one of the named
    impostors (the caller then uses a generic "doesn't match" message)."""
    signature = sniff_signature(head)
    if signature is None:
        return None
    return _SNIFF_LABELS.get(signature)
