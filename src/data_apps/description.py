"""The one rule for "the description a reader sees" on a ``data_apps`` row.

A row carries two columns. ``description`` is the app's own text — seeded at
create time for a hosted app, refreshed by the ingest sync for a linked one.
``description_override`` is what a human wrote through
``PATCH /api/data-apps/{slug}`` (``agnes app set-description``,
``data_app_set_description``), and it wins so a sync cannot clobber an
admin's edit.

Set-ness is ``IS NOT NULL``, not truthiness. An empty override is a
deliberate "this app has no description" — the one thing a PATCH with
``description: ""`` can mean, and the one all three surfaces document as the
way to clear the text. An ``or`` chain read that as unset and fell through to
the original ``description``, so the write reported success and every reader
kept showing the old text (Devin Review on #2549). ``None`` still means *no
override*, which for a linked app hands the column back to the sync.

It lives here rather than on the repositories because every reader of a row
needs it — the API serializer, the Library projection, the web templates —
and resolving it through the repo factory would open a database connection
per row just to answer a question about a dict already in hand. Both
repository classes expose it as a staticmethod that delegates here, so the
rule has exactly one definition whichever way a caller reaches it.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

MAX_DESCRIPTION_CHARS = 500
MAX_NAME_CHARS = 100


def effective_description(row: Optional[Mapping[str, Any]]) -> str:
    """The admin override when one is SET, otherwise the row's own description."""
    if not row:
        return ""
    override = row.get("description_override")
    if override is not None:
        return str(override)
    return str(row.get("description") or "")
