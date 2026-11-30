"""The reader menu's item vocabulary — which rows an author may hide.

The reader menu (``app/web/static/artifacts/reader-menu.js``) is the one
Agnes-owned surface inside a published document. An author can turn it off
entirely (``artifacts.reader_menu``) or hide individual shortcuts
(``artifacts.reader_menu_hidden``). The stored value is a DENY-list: an empty
list is the full menu, so a shortcut added in a later release appears on
existing artifacts without a data migration, and an author only ever records
what they do not want.

Hiding a shortcut is discoverability, never access control: ``/versions``,
``/export/markdown`` and ``/review`` stay reachable by URL for anyone the
artifact's own grants admit. Every surface that sets the list says so.

Deliberately NOT in this vocabulary — always shown when they apply, whatever
the author chose: the status block (version, draft/final, expiry, "Reads are
recorded", live-data freshness and its Refresh), the view-as notice,
"Manage document" for someone who may manage, and sign-out. Disclosures and a
reader's control over their own session are not the author's to remove.

Rows backed by their own feature switch (``comment`` ↔ ``comments_open``,
``present`` ↔ ``presentation``, ``chat`` ↔ ``chat_enabled``) are shown only
when BOTH allow it: this list decides placement, the feature switch decides
availability, and neither ever flips the other. ``xlsx`` is shown only on a
Sheet version, whatever the switch: a document never offers it. ``nearby``
is shown only to a signed-in reader with a grant, on the document's Home,
while ``better_search`` is on.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from src.artifacts.errors import ArtifactError

#: Every item an author may hide, in the order the menu renders them. The keys
#: are a stable public contract (REST, CLI, MCP, the stored column): rename one
#: only with a migration that rewrites stored rows.
READER_MENU_ITEMS: tuple[str, ...] = (
    "copy_link",
    "comment",
    "present",
    "versions",
    "markdown",
    "xlsx",
    "nearby",
    "chat",
    "copy_for_ai",
    "about",
)


def normalize_reader_menu_hidden(value: Any) -> list[str]:
    """Validate a deny-list and return it deduplicated, in canonical order.

    ``None`` is the empty list (show everything). A comma-separated string is
    accepted for the CLI's convenience; anything else must be an iterable of
    strings. An unknown key is refused with ``invalid_reader_menu_item``
    rather than silently dropped, so a typo never looks like a saved choice.
    """
    if value is None:
        return []
    if isinstance(value, str):
        raw: Iterable[Any] = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, Iterable):
        raw = value
    else:
        raise ArtifactError(
            "invalid_reader_menu_item",
            422,
            "reader_menu_hidden must be a list of item keys",
            hint=f"known items: {', '.join(READER_MENU_ITEMS)}",
        )
    keys: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or item not in READER_MENU_ITEMS:
            raise ArtifactError(
                "invalid_reader_menu_item",
                422,
                f"not a reader menu item: {item!r}",
                hint=f"known items: {', '.join(READER_MENU_ITEMS)}",
            )
        keys.add(item)
    return [key for key in READER_MENU_ITEMS if key in keys]
