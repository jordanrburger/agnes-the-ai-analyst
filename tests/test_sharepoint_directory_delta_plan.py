from __future__ import annotations

from datetime import UTC, datetime, timedelta

from connectors.sharepoint.access.directory_delta import plan_directory_page
from src.sharepoint_access.membership_tracking import connection_state, tracking_state

USER = "#microsoft.graph.user"
GROUP = "#microsoft.graph.group"


def test_group_rows_split_into_users_nested_groups_deleted_and_changed_groups():
    plan = plan_directory_page(
        "groups",
        [
            {"id": "G1", "members@delta": [{"@odata.type": USER, "id": "U-ADD"}]},
            {
                "id": "g2",
                "members@delta": [
                    {"@odata.type": USER, "id": "u-gone", "@removed": {"reason": "deleted"}},
                    {"@odata.type": GROUP, "id": "CHILD"},
                    {"@odata.type": "#microsoft.graph.device", "id": "dev"},
                ],
                "owners@delta": [
                    {"@odata.type": USER, "id": "u-owner"},
                    {"@odata.type": "#microsoft.graph.servicePrincipal", "id": "sp"},
                ],
            },
            {"id": "g3", "@removed": {"reason": "changed"}},
            {"id": "g4", "displayName": "restored or renamed"},
            {"id": "g5", "members@delta": [{"id": "untyped"}]},
            {"members@delta": [{"@odata.type": USER, "id": "no-group-id"}]},
        ],
    )
    assert plan.users == {"u-add", "u-gone", "u-owner", "untyped"}
    assert plan.expand == {"child", "untyped"}
    assert plan.removed_groups == {"g3"}
    assert plan.changed_groups == {"g4"}


def test_every_user_row_is_a_changed_user_including_removed_ones():
    plan = plan_directory_page(
        "users",
        [{"id": "U1", "accountEnabled": False}, {"id": "u2", "@removed": {"reason": "changed"}}],
    )
    assert plan.users == {"u1", "u2"}
    assert not plan.expand and not plan.removed_groups and not plan.changed_groups


def test_tracking_is_off_only_while_consent_is_denied():
    now = datetime(2026, 10, 19, 12, tzinfo=UTC)
    assert tracking_state({}, now) == "live"
    assert tracking_state({"consent_denied_until": now + timedelta(minutes=30)}, now) == "off"
    assert tracking_state({"consent_denied_until": now - timedelta(seconds=1)}, now) == "live"
    rows = {"groups": {"consent_denied_until": now + timedelta(hours=1)}, "users": {}}
    assert connection_state(rows, now) == "off"
