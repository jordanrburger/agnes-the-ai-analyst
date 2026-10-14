from __future__ import annotations

import base64
from urllib.parse import quote

from connectors.sharepoint.access.changelog import ChangeScan, classify, start_token


def _cursor(raw: str) -> str:
    token = base64.urlsafe_b64encode(quote(raw).encode()).decode().rstrip("=")
    return f"https://graph.microsoft.com/v1.0/drives/b!d/root/delta?token={token}"


def test_start_token_takes_the_ticks_of_the_delta_cursor():
    cursor = _cursor("4;#4;#1;3;list-guid;638960000000000000;12345;#;#")

    assert start_token(cursor, "site-guid") == "1;1;site-guid;638960000000000000;-1"
    assert start_token("https://graph/delta-link", "site-guid") is None


def test_classify_keeps_this_librarys_item_changes_and_flags_library_and_web_ones():
    rows = [
        {"__metadata": {"type": "SP.ChangeItem"}, "ChangeType": 17, "ListId": "L", "ItemId": 7},
        {"__metadata": {"type": "SP.ChangeItem"}, "ChangeType": 4, "ListId": "L", "ItemId": 8},
        {"__metadata": {"type": "SP.ChangeItem"}, "ChangeType": 11, "ListId": "OTHER", "ItemId": 9},
        {"__metadata": {"type": "SP.ChangeItem"}, "ChangeType": 2, "ListId": "L", "ItemId": 10},
    ]
    scan = ChangeScan()
    classify(rows, "l", "w", scan)
    assert (scan.status, scan.assigned, scan.renamed) == ("ok", {7}, {8})

    classify([{"__metadata": {"type": "SP.ChangeWeb"}, "ChangeType": 11, "WebId": "W"}], "l", "w", scan)
    classify([{"__metadata": {"type": "SP.ChangeItem"}, "ChangeType": 17, "ListId": "L", "ItemId": 11}], "l", "w", scan)
    assert (scan.status, scan.known_refresh, scan.assigned) == ("ok", "web_level", {7, 11})


def test_classify_falls_back_on_an_assignment_row_it_cannot_place():
    scan = ChangeScan()
    classify([{"__metadata": {"type": "SP.ChangeFolder"}, "ChangeType": 17, "ListId": "L"}], "l", "w", scan)
    assert (scan.status, scan.reason) == ("fallback", "unrecognized_row")

    scan = ChangeScan()
    classify([{"__metadata": {"type": "SP.ChangeItem"}, "ChangeType": 12, "ListId": "L"}], "l", "w", scan)
    assert (scan.status, scan.reason) == ("fallback", "item_without_id")
