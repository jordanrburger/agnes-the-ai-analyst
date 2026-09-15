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

