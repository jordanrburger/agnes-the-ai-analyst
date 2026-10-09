from __future__ import annotations

from datetime import datetime, timezone

import pytest

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


def _skip_unless_pg(state_backend) -> None:
    import pytest

    if state_backend != "pg":
        pytest.skip("PG-only (sync_mode/detach columns do not exist on DuckDB)")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_detached_imported_model(*, id="keboola_metastore/proj1/orders", slug="orders") -> dict:
    """A model imported from a source, then detached — the only state that
    renders the "Detached" badge + Re-attach button branch of the toolbar."""
    from src.repositories import semantic_model_repo

    repo = semantic_model_repo()
    row = repo.upsert(
        id=id,
        slug=slug,
        name=slug,
        description=None,
        document="# fixture, not schema-authored",
        document_json={"semantic_model": [{"name": slug, "datasets": [], "metrics": []}]},
        spec_version="0.2.0.dev0",
        content_hash="h1",
        source="keboola_metastore",
        source_ref="proj1",
        status="valid",
        validation_errors=None,
        validated_at=datetime.now(timezone.utc),
    )
    return repo.detach(row["id"], by="admin@test.com", base_hash="h1")


class TestDetachToolbarState:
    def test_detached_imported_model_reports_its_state_and_a_working_export(self, state_backend, seeded_app_both):
        _skip_unless_pg(state_backend)
        _seed_detached_imported_model()

        s = seeded_app_both
        r = s["client"].get("/api/semantic-models/orders/overview", headers=_auth(s["admin_token"]))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["sync_mode"] == "detached"
        assert body["is_imported"] is True
        assert body["detach_available"] is True

        expected_href = s["client"].app.url_path_for("export_semantic_model", slug="orders")
        export = s["client"].get(expected_href, headers=_auth(s["admin_token"]))
        assert export.status_code == 200, export.text

    def test_a_still_attached_imported_model_offers_detach(self, state_backend, seeded_app_both):
        _skip_unless_pg(state_backend)
        from src.repositories import semantic_model_repo

        semantic_model_repo().upsert(
            id="keboola_metastore/proj1/customers",
            slug="customers",
            name="customers",
            description=None,
            document="# fixture, not schema-authored",
            document_json={"semantic_model": [{"name": "customers", "datasets": [], "metrics": []}]},
            spec_version="0.2.0.dev0",
            content_hash="h1",
            source="keboola_metastore",
            source_ref="proj1",
            status="valid",
            validation_errors=None,
            validated_at=datetime.now(timezone.utc),
        )

        s = seeded_app_both
        r = s["client"].get("/api/semantic-models/customers/overview", headers=_auth(s["admin_token"]))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["sync_mode"] == "synced"
        assert body["is_imported"] is True
        assert body["detach_available"] is True

    def test_non_admin_with_read_access_reads_the_state_and_the_export(self, state_backend, seeded_app_both):
        _skip_unless_pg(state_backend)
        row = _seed_detached_imported_model(id="keboola_metastore/proj1/invoices", slug="invoices")

        from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

        group = user_groups_repo().create(name="Semantic Model Readers", description="", created_by="admin1")
        group_id = group["id"] if isinstance(group, dict) else group
        user_group_members_repo().add_member("analyst1", group_id, source="test")
        resource_grants_repo().create(group_id, "semantic_model", row["id"], "admin1")

        s = seeded_app_both
        r = s["client"].get("/api/semantic-models/invoices/overview", headers=_auth(s["analyst_token"]))
        assert r.status_code == 200, r.text
        assert r.json()["sync_mode"] == "detached"
        export = s["client"].get("/api/semantic-models/invoices.yaml", headers=_auth(s["analyst_token"]))
        assert export.status_code == 200, export.text
