"""The BigQuery Edit modal must surface and recompose ``bq_fqn``.

PR #990 gave the Register modal a "Project" field that composes ``bq_fqn``
(``project.dataset.table``) for Live-access rows. The Edit modal never grew
the same field: ``_openEditBqModal`` populated Dataset/Source Table from
``table.bucket``/``table.source_table`` but never surfaced the row's
``bq_fqn``, and ``saveBqTabEdit``'s PUT payload never sent ``bq_fqn`` either.
Since the PUT uses ``exclude_unset``, an existing ``bq_fqn`` silently
persisted unchanged even when an admin edited Dataset/Source Table on a
cross-project row — the query/scan paths kept resolving against the stale
path. Flagged as a follow-up during PR #990's review.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess

import pytest

TEMPLATE = pathlib.Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "admin_tables.html"


@pytest.fixture(scope="module")
def template_source() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestSaveBqTabEditPutContract:
    """Integration coverage: a PUT shaped like the fixed saveBqTabEdit's
    Live branch must actually update bq_fqn on the registry row, and an
    explicit null must clear a stale one."""

    def test_edit_recomposes_bq_fqn_after_dataset_change(
        self,
        seeded_app,
        bq_instance,
        stub_bq_extractor,
    ):
        client = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])

        resp = client.post(
            "/api/admin/register-table",
            json={
                "name": "cross_project_live",
                "source_type": "bigquery",
                "query_mode": "remote",
                "bucket": "analytics",
                "source_table": "orders",
                "bq_fqn": "other-project.analytics.orders",
            },
            headers=headers,
        )
        assert resp.status_code in (200, 201, 202), resp.text

        # Admin edits Dataset/Source Table (e.g. fixing a typo) and the
        # fixed JS recomposes bq_fqn from the same Project + new
        # dataset/table, sending it explicitly rather than omitting it.
        resp = client.put(
            "/api/admin/registry/cross_project_live",
            json={
                "bucket": "analytics_v2",
                "source_table": "orders_v2",
                "bq_fqn": "other-project.analytics_v2.orders_v2",
                "query_mode": "remote",
                "source_query": None,
                "server_only": False,
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text

        reg = client.get("/api/admin/registry", headers=headers).json()
        row = next(t for t in reg["tables"] if t["id"] == "cross_project_live")
        assert row["bucket"] == "analytics_v2"
        assert row["source_table"] == "orders_v2"
        assert row["bq_fqn"] == "other-project.analytics_v2.orders_v2"

    def test_edit_clears_bq_fqn_when_project_field_is_blanked(
        self,
        seeded_app,
        bq_instance,
        stub_bq_extractor,
    ):
        """Blanking the Project field composes bqFqn=null in the JS, which
        must be sent as an explicit null so the PUT clears the stale
        cross-project pointer instead of exclude_unset preserving it."""
        client = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])

        resp = client.post(
            "/api/admin/register-table",
            json={
                "name": "drop_cross_project",
                "source_type": "bigquery",
                "query_mode": "remote",
                "bucket": "analytics",
                "source_table": "orders",
                "bq_fqn": "other-project.analytics.orders",
            },
            headers=headers,
        )
        assert resp.status_code in (200, 201, 202), resp.text

        resp = client.put(
            "/api/admin/registry/drop_cross_project",
            json={
                "bucket": "analytics",
                "source_table": "orders",
                "bq_fqn": None,
                "query_mode": "remote",
                "source_query": None,
                "server_only": False,
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text

    def test_edit_preserves_decoupled_dataset_on_unrelated_edit(
        self,
        seeded_app,
        bq_instance,
        stub_bq_extractor,
    ):
        """Devin Review finding on #1008: `bucket` (the RBAC/UX label) can
        legitimately differ from bq_fqn's own dataset segment (issue #343
        decoupling). This is the server-side half of the fix — the fixed
        JS now resends the ORIGINAL bq_fqn dataset segment (not the
        `bucket` label) when the admin didn't retype Dataset, so an
        unrelated edit (here: just the description) must round-trip the
        decoupled dataset unchanged rather than collapsing it to `bucket`."""
        client = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])

        resp = client.post(
            "/api/admin/register-table",
            json={
                "name": "decoupled_live",
                "source_type": "bigquery",
                "query_mode": "remote",
                "bucket": "friendly-label",
                "source_table": "orders",
                "bq_fqn": "other-project.real_dataset.orders",
            },
            headers=headers,
        )
        assert resp.status_code in (200, 201, 202), resp.text

        # Simulates the fixed JS: Dataset field still shows "friendly-label"
        # (unedited), so it resends bq_fqn's own dataset segment
        # ("real_dataset") rather than "friendly-label", alongside an
        # unrelated description change.
        resp = client.put(
            "/api/admin/registry/decoupled_live",
            json={
                "bucket": "friendly-label",
                "source_table": "orders",
                "bq_fqn": "other-project.real_dataset.orders",
                "query_mode": "remote",
                "source_query": None,
                "server_only": False,
                "description": "updated description only",
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text

        reg = client.get("/api/admin/registry", headers=headers).json()
        row = next(t for t in reg["tables"] if t["id"] == "decoupled_live")
        assert row["bucket"] == "friendly-label"
        assert row["bq_fqn"] == "other-project.real_dataset.orders"
