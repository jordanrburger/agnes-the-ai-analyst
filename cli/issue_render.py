"""How an issue report renders on the CLI — one definition, two groups.

`agnes issue show` (a caller's own reports) and `agnes admin issue show`
(the queue) print the SAME report, so what identifies it must not be
decided twice. The two command modules are deliberately independent —
`_fail` and `_ref` are duplicated in both on purpose, because `_fail`'s 501
wording genuinely differs per group — but this is not that: it is one rule
about which of a row's three names leads, and a second copy of it is just a
copy waiting to drift. Same reasoning, and the same place in the layout, as
`cli/error_render.py` and `cli/query_hints.py`.
"""

from __future__ import annotations

from typing import Any


def fit(value: Any, width: int) -> str:
    """A column value, truncated so one long cell cannot shear the table.

    `external_category` is the tracker's own label; `app/api/support.py`
    bounds it on ingest, but to a length far past any terminal column.

    Strictly `<`, not `<=`: the caller pads this into a fixed-width field, so
    a value of exactly `width` leaves NO space before the next column and the
    row reads `SUP-12345678Technical issues`. Truncating at `width` keeps one
    space, which is what makes the columns columns.
    """
    text = str(value or "")
    return text if len(text) < width else text[: width - 2] + "…"


def header_line(row: dict[str, Any]) -> str:
    """The one-line header `show` prints, carrying only what is true.

    The local `#42` always leads: it is the one identifier a report has from
    the moment it is filed and never loses, so it is the one a reader can
    always act on. (`IssueReportsPgRepository.get` resolves the tracker key
    too, so the key printed beside it is equally usable — but only once it
    exists.) The tracker's key and its triage category are appended only once
    they do — a report still in the outbound queue has neither, and naming
    one would promise a ticket nobody has filed.
    """
    parts = [f"#{row.get('number')}"]
    if row.get("external_key"):
        parts.append(str(row["external_key"]))
        history = row.get("external_key_history") or []
        if history:
            parts.append("follows " + ", ".join(reversed([str(key) for key in history])))
    if row.get("external_category"):
        parts.append(str(row["external_category"]))
    parts.append(str(row.get("status")))
    if row.get("replies_open") is False:
        parts.append("replies closed")
    elif row.get("external_replies_closed"):
        parts.append("ticket closed")
    reporter = (row.get("external_reporter") or {}).get("name")
    who = reporter or row.get("created_by_email") or row.get("created_by")
    return " · ".join(parts) + f" · filed {row.get('created_at')} by {who}{via_suffix(row)}"


def via_suffix(item: dict[str, Any]) -> str:
    name = (item.get("via") or {}).get("name")
    return f" via {name}" if name else ""


def comment_author(comment: dict[str, Any]) -> str:
    who = comment.get("author_display_name") or comment.get("author_email") or comment.get("author_id") or "—"
    if comment.get("automated"):
        return f"Automated answer via {who}"
    return f"{who}{via_suffix(comment)}"
