"""Which groups on an agent its owner may not remove: those an admin added directly."""

from __future__ import annotations

import pytest

from app.services import library_sharing


class _Grants:
    def __init__(self, rows):
        self._rows = rows

    def list_all(self, resource_type=None, group_id=None, resource_id=None):
        return [
            r
            for r in self._rows
            if r["resource_type"] == resource_type and resource_id in (None, r["resource_id"])
        ]


def _row(group_id, source, assigned_by, resource_id="ag1"):
    return {
        "group_id": group_id,
        "resource_type": "agent",
        "resource_id": resource_id,
        "source": source,
        "assigned_by": assigned_by,
        "scope": None,
    }


@pytest.fixture
def grants(monkeypatch):
    def install(rows):
        monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: _Grants(rows))

    monkeypatch.setattr(library_sharing, "resolve_owner", lambda rt, rid: "dana")
    monkeypatch.setattr(library_sharing, "carrier_group_id", lambda: "carrier")
    monkeypatch.setattr("app.auth.access.is_user_admin", lambda uid: uid == "admin1")
    return install


def test_access_page_and_admin_share_dialog_grants_are_locked(grants):
    grants(
        [
            _row("finance", "access_page", "admin@example.com"),
            _row("sales", "library_share", "admin1"),
            _row("other", "library_share", "admin1", resource_id="ag2"),
        ]
    )
    assert library_sharing.admin_added_group_ids("agent", "ag1") == {"finance", "sales"}


def test_owner_added_and_owner_requested_grants_stay_removable(grants):
    grants(
        [
            _row("mine", "library_share", "dana"),
            _row("asked", "share_request", "admin1"),
            _row("unknown", "library_share", None),
            _row("old_owner", "library_share", "tom"),
        ]
    )
    assert library_sharing.admin_added_group_ids("agent", "ag1") == set()


def test_duckdb_rows_without_a_source_fall_back_to_the_writer(grants):
    grants([_row("sales", None, "admin1"), _row("mine", None, "dana")])
    assert library_sharing.admin_added_group_ids("agent", "ag1") == {"sales"}


def test_only_agents_lock(grants):
    grants([_row("finance", "access_page", "admin1")])
    assert library_sharing.admin_added_group_ids("artifact", "ag1") == set()
