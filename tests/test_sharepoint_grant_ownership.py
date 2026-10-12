"""Who owns a SharePoint collection's grant, and whether a revoke can hold.

Reported from a dev instance: SharePoint-derived collections on
/admin/access offered **Revoke** and a link away to the collection's Library
page, and an admin could not manage them from the page whose job that is.

Reading the two writers showed the classification was inverted.

**The wizard** (`app/api/admin_sharepoint.py::confirm_scope`) rewrites a
scope's collection grants ONLY when an admin re-submits that scope's form
with a group list. There is no scheduled pass behind it, so an admin's
revoke stands until someone deliberately reopens the wizard — ordinary
last-writer-wins. It was nonetheless marked `revocable=False`.

**The ACL sync** (`connectors/sharepoint/acl_sync.py`) is the one that runs
on a schedule and recomputes grants from SharePoint's own permissions, so a
row removed on the page really does come back. It recorded no source at all,
which filed its rows under "change here" — the Revoke that undid itself.

So the fix is not "make SharePoint grants revocable": it is to tell the two
writers apart, which is what `resource_grants.source` exists for.
"""

from __future__ import annotations

import pytest

from src.grant_sources import describe, resolve_source, section_for


class TestTheWizardsGrantsCanBeManagedHere:
    def test_a_wizard_grant_is_revocable(self):
        d = describe("sharepoint_wizard")
        assert d is not None
        assert d["revocable"] is True

    def test_it_lands_in_the_actionable_section(self):
        assert section_for("sharepoint_wizard") == "change_here"

    def test_and_says_what_would_overwrite_it(self):
        """Revocable is not the same as unowned. The row still has to warn
        that re-submitting the scope in the wizard replaces what you set."""
        d = describe("sharepoint_wizard")
        assert "wizard" in d["reason"].lower()
        assert "overwrite" in d["reason"].lower()


class TestTheAclSyncsGrantsCannotBe:
    def test_a_mirrored_grant_is_not_revocable(self):
        d = describe("sharepoint_acl_sync")
        assert d is not None
        assert d["revocable"] is False

    def test_it_lands_in_set_elsewhere(self):
        assert section_for("sharepoint_acl_sync") == "set_elsewhere"

    def test_it_points_at_the_surface_that_owns_it(self):
        d = describe("sharepoint_acl_sync")
        assert d["surface"] == "Data sources"
        assert d["href"] == "/admin/data-sources"

    def test_and_names_the_real_way_to_change_it(self):
        """Stopping the mirroring is `access_mode` on the scope, not a
        revoke on one row (spec §2.3) — so the sentence has to send the
        admin at the scope rather than at this row."""
        reason = describe("sharepoint_acl_sync")["reason"].lower()
        assert "mirrored" in reason
        assert "data sources" in reason


class TestTheClassificationWorksOnBothBackends:
    """The reason this is not keyed on `source` alone.

    `resource_grants.source` arrived in Alembic 0096, which is Postgres-only
    under the A3 ratchet — so on the frozen DuckDB app-state backend the
    column does not exist and no grant can record its writer. A fix that
    read only `source` would work on one of the two supported backends and
    silently leave every DuckDB instance with the original bug: a Revoke on
    a mirrored collection that the next sync undoes.

    `assigned_by` exists on both, and the ACL sync has always written its
    sentinel there. The writer was already recorded everywhere; it just was
    not being read.
    """

    def test_an_explicit_source_wins(self):
        """A sentinel is a fallback, never an override — what the writer
        declared about itself outranks what we infer from an id."""
        assert resolve_source("sharepoint_wizard", "system:sharepoint-acl-sync") == "sharepoint_wizard"

    def test_a_sentinel_owner_is_recognised_with_no_source_at_all(self):
        """The DuckDB case, and every Postgres row written before stamping."""
        assert resolve_source(None, "system:sharepoint-acl-sync") == "sharepoint_acl_sync"

    def test_and_that_is_enough_to_withhold_the_revoke(self):
        assert section_for(resolve_source(None, "system:sharepoint-acl-sync")) == "set_elsewhere"

    def test_an_ordinary_admin_grant_is_untouched(self):
        """The common case must not be dragged into the inert section by a
        fallback meant for one writer."""
        assert resolve_source(None, "admin@example.com") is None
        assert section_for(resolve_source(None, "admin@example.com")) == "change_here"

    def test_no_source_and_no_assigner_is_still_actionable(self):
        assert resolve_source(None, None) is None
        assert section_for(resolve_source(None, None)) == "change_here"

    @pytest.mark.parametrize(
        "source_column",
        [pytest.param({"source": None}, id="postgres_unstamped"), pytest.param({}, id="duckdb_no_column")],
    )
    def test_the_api_resolves_from_both_columns(self, monkeypatch, tmp_path, source_column):
        import asyncio
        import dataclasses

        import app.api.access as access_mod
        from app.resource_types import ResourceType, enabled_resource_types
        from src.sharepoint_access.scope import read_scope_for_user

        row = {
            "id": "g-acl",
            "group_id": "grp-1",
            "resource_type": ResourceType.COLLECTION.value,
            "resource_id": "col-1",
            "requirement": "available",
            "assigned_at": None,
            "assigned_by": "system:sharepoint-acl-sync",
            "scope": None,
            "group_name": "D",
            **source_column,
        }

        class _Grants:
            def list_all(self, *a, **k):
                return [row]

            def count_for_group(self, gid):
                return 1

        class _Groups:
            def list_all(self):
                return [{"id": "grp-1", "name": "D", "is_system": False, "created_by": "a"}]

            def get_by_name(self, name):
                return None

        class _Members:
            def count_members(self, gid):
                return 0

            def list_members_for_group(self, gid):
                return []

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setattr(access_mod, "resource_grants_repo", lambda: _Grants())
        monkeypatch.setattr(access_mod, "user_groups_repo", lambda: _Groups())
        monkeypatch.setattr(access_mod, "user_group_members_repo", lambda: _Members())
        quiet = [dataclasses.replace(s, list_blocks=list) for s in enabled_resource_types()]
        monkeypatch.setattr(access_mod, "enabled_resource_types", lambda: quiet, raising=False)
        monkeypatch.setattr("app.resource_types.enabled_resource_types", lambda: quiet, raising=False)

        payload = (
            asyncio.get_event_loop_policy()
            .new_event_loop()
            .run_until_complete(
                access_mod.access_overview(
                    user={"id": "admin1", "email": "admin@x"},
                    scope=read_scope_for_user({"id": "admin1", "email": "admin@x"}),
                )
            )
        )
        grant = next(g for g in payload["grants"] if g["id"] == "g-acl")
        assert grant["source"] == "sharepoint_acl_sync"
        assert grant["managed_by"] == describe("sharepoint_acl_sync")
        assert grant["managed_by"] is not None
        assert grant["section"] == "set_elsewhere"


class TestTheSyncStampsAndAdoptsItsOwnRows:
    """A classification the writer never records cannot be acted on."""

    def test_the_sync_has_a_source_of_its_own(self):
        from connectors.sharepoint.acl_sync import ACL_SYNC_GRANT_SOURCE

        assert ACL_SYNC_GRANT_SOURCE == "sharepoint_acl_sync"
        assert describe(ACL_SYNC_GRANT_SOURCE) is not None

    def test_the_source_is_distinct_from_the_sentinel(self):
        """The sentinel identifies rows to the sync itself; the source tells
        the Access page what it may offer. Collapsing them would make one
        rename break the other."""
        from connectors.sharepoint.acl_sync import ACL_SYNC_GRANT_SOURCE, ACL_SYNC_SENTINEL

        assert ACL_SYNC_SENTINEL != ACL_SYNC_GRANT_SOURCE

    # `test_new_grants_are_written_with_the_source` and
    # `test_existing_grants_are_adopted_rather_than_left_wrong` stood here as
    # string scans of `acl_sync.py`. They proved the lines were WRITTEN, not
    # that they run — the same weakness this effort spent its time removing
    # from /admin/access, reintroduced by their own author. They are replaced
    # by `tests/db_pg/test_sharepoint_acl_sync_stamps_source.py`, which runs
    # `_reconcile_grants` against a real Postgres and reads the rows back.
