"""Pure-function tests for ``src/data_apps/packages.py::missing_package_grants``
(issue #2554) — correctness across several packages/groups, and the
performance fix (Devin Review on #2599): the grant audience for a package is
fetched ONCE per package, never once per ``(package, group)`` pair.
"""

from __future__ import annotations

from unittest.mock import patch

from src.data_apps.packages import missing_package_grants


def test_missing_package_grants_correctness_with_several_packages_and_groups():
    """3 packages x 3 groups, a different grant pattern per package —
    proves the single per-package fetch still produces the exact same
    per-group membership answer as the old per-pair lookup would."""
    grants = {
        "pkg_a": {"grp_1", "grp_2", "grp_3"},  # everyone has it
        "pkg_b": {"grp_1"},  # only grp_1 has it
        "pkg_c": set(),  # nobody has it
    }

    def fake_group_ids_for_resource(resource_type: str, resource_id: str) -> list[str]:
        assert resource_type == "data_package"
        return sorted(grants[resource_id])

    with patch("src.grant_scopes.group_ids_for_resource", side_effect=fake_group_ids_for_resource) as mock_fn:
        result = missing_package_grants(["pkg_a", "pkg_b", "pkg_c"], ["grp_1", "grp_2", "grp_3"])

    assert result == {
        "pkg_b": ["grp_2", "grp_3"],
        "pkg_c": ["grp_1", "grp_2", "grp_3"],
    }
    # ONE call per package, never one per (package, group) pair.
    assert mock_fn.call_count == 3


def test_missing_package_grants_empty_when_nothing_missing():
    with patch("src.grant_scopes.group_ids_for_resource", return_value=["grp_1", "grp_2"]):
        result = missing_package_grants(["pkg_a"], ["grp_1", "grp_2"])
    assert result == {}


def test_missing_package_grants_everyone_sentinel_satisfies_every_group():
    """A package granted to Everyone is represented by the EVERYONE_TARGET_ID
    sentinel, not by every concrete group id (Devin Review on #2599) — a
    named group being absent from that sentinel-only audience must not read
    as a missing grant."""
    from src.grant_scopes import EVERYONE_TARGET_ID

    with patch("src.grant_scopes.group_ids_for_resource", return_value=[EVERYONE_TARGET_ID]):
        result = missing_package_grants(["pkg_sales"], ["analysts", "engineering"])
    assert result == {}


def test_missing_package_grants_short_circuits_on_empty_inputs():
    with patch("src.grant_scopes.group_ids_for_resource") as mock_fn:
        assert missing_package_grants([], ["grp_1"]) == {}
        assert missing_package_grants(["pkg_a"], []) == {}
    mock_fn.assert_not_called()
