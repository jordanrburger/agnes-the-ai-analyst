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
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/svg+xml": "svg",
}


def accepted_extensions(kind: str) -> list[str]:
    """Sorted, human-readable extensions accepted for one upload ``kind``.

    Falls back to the raw Content-Type string for anything not in the label
    map (currently only ``application/octet-stream``, which stands for
    "binary — parquet" and has no single extension) rather than dropping it
    silently.
    """
    allowed = ALLOWED_CONTENT_TYPES[kind]
    return sorted({_CONTENT_TYPE_LABELS.get(ct, ct) for ct in allowed})
