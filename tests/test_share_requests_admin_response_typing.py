"""Pins ``app/api/share_requests_admin.py``'s two routes' new ``response_model``s
to the exact untyped dict shape ``_serialize`` has always returned, so typing
the wire cannot silently drop or rename a field the ``/admin/store`` moderation
hub's "Pending agent shares" table reads."""

from __future__ import annotations

from app.api.share_requests_admin import ShareRequestItem, ShareRequestsListResponse

_REPRESENTATIVE_ROW = {
    "id": "req1",
    "resource_type": "agent",
    "resource_id": "agent1",
    "resource_name": "My Agent",
    "requested_group_id": "grp1",
    "requested_group_name": "Analysts",
    "requested_by": "owner1",
    "requested_by_email": "owner@test.com",
    "requested_by_name": "Owner Name",
    "status": "pending",
    "decided_by": None,
    "decided_by_email": None,
    "decided_at": None,
    "note": None,
    "created_at": "2026-09-30T00:00:00+00:00",
}

_REPRESENTATIVE_DECIDED_ROW = {
    **_REPRESENTATIVE_ROW,
    "status": "approved",
    "decided_by": "admin1",
    "decided_by_email": "admin@test.com",
    "decided_at": "2026-09-30T01:00:00+00:00",
}


def test_share_request_item_round_trips_the_untyped_dict_shape():
    for row in (_REPRESENTATIVE_ROW, _REPRESENTATIVE_DECIDED_ROW):
        assert ShareRequestItem(**row).model_dump() == row


def test_share_requests_list_response_round_trips_the_untyped_dict_shape():
    body = {
        "data": [_REPRESENTATIVE_ROW, _REPRESENTATIVE_DECIDED_ROW],
        "total": 2,
        "limit": 100,
        "skip": 0,
    }
    assert ShareRequestsListResponse(**body).model_dump() == body
