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


def _fake_repos(package_tables: dict[str, list[str]], policies: dict[str, str | None]):
    packages = type("P", (), {})()
    packages.list_tables = lambda pkg_id: [{"id": t, "name": t} for t in package_tables.get(pkg_id, [])]
    registry = type("R", (), {})()
    registry.get = lambda table_id: {"id": table_id, "access_policy_sql": policies.get(table_id)}
    return packages, registry


def test_packages_with_row_policy_lists_only_packages_with_a_policied_table():
    from src.data_apps.packages import packages_with_row_policy

    packages, registry = _fake_repos(
        {"pkg_detail": ["t1", "t2"], "pkg_kpi": ["t3"], "pkg_mixed": ["t4", "t5"]},
        {"t1": None, "t2": "SELECT * FROM t2 WHERE owner = $user_email", "t3": None, "t4": None, "t5": "  "},
    )
    with (
        patch("src.repositories.data_packages_repo", return_value=packages),
        patch("src.repositories.table_registry_repo", return_value=registry),
    ):
        result = packages_with_row_policy(["pkg_detail", "pkg_kpi", "pkg_mixed", "pkg_unknown"])
    assert result == ["pkg_detail"]


def test_packages_with_row_policy_keeps_declaration_order_and_dedupes():
    from src.data_apps.packages import packages_with_row_policy

    packages, registry = _fake_repos(
        {"b": ["t1"], "a": ["t2"]},
        {"t1": "SELECT 1", "t2": "SELECT 2"},
    )
    with (
        patch("src.repositories.data_packages_repo", return_value=packages),
        patch("src.repositories.table_registry_repo", return_value=registry),
    ):
        assert packages_with_row_policy(["b", "a", "b"]) == ["b", "a"]


def test_packages_with_row_policy_short_circuits_on_no_packages():
    from src.data_apps.packages import packages_with_row_policy

    with patch("src.repositories.data_packages_repo") as mock_repo:
        assert packages_with_row_policy([]) == []
    mock_repo.assert_not_called()


def test_row_policy_hint_names_the_packages_and_is_empty_without_any():
    from src.data_apps.packages import row_policy_hint

    assert row_policy_hint([]) == ""
    text = row_policy_hint(["pkg_detail", "pkg_orders"])
    assert "pkg_detail" in text
    assert "pkg_orders" in text
    assert "viewer" in text


def test_row_policy_hint_for_a_linked_app_does_not_offer_viewer_identity():
    from src.data_apps.packages import row_policy_hint

    text = row_policy_hint(["pkg_detail"], linked=True)
    assert "pkg_detail" in text
    assert "data_identity='viewer'" not in text
    assert "Agnes does not run this app" in text


def test_broad_share_confirmation_detail_leads_with_the_policy_packages():
    import json

    from src.data_apps.packages import broad_share_confirmation_detail

    package_ids = [f"pkg_{i:032d}" for i in range(30)]
    flagged = package_ids[-2:]
    packages, registry = _fake_repos(
        {p: [f"t_{p}"] for p in package_ids},
        {f"t_{p}": ("SELECT 1" if p in flagged else None) for p in package_ids},
    )
    with (
        patch("src.repositories.data_packages_repo", return_value=packages),
        patch("src.repositories.table_registry_repo", return_value=registry),
    ):
        detail = broad_share_confirmation_detail(package_ids, "Lead.", " Tail.")

    assert detail["error"] == "broad_share_needs_confirmation"
    assert detail["rls_package_ids"] == flagged
    assert detail["data_package_ids"] == package_ids
    assert list(detail).index("rls_package_ids") < list(detail).index("hint") < list(detail).index("data_package_ids")
    visible = json.dumps(detail, ensure_ascii=False)[:500]
    assert all(p in visible for p in flagged)
