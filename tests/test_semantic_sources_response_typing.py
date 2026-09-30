"""Pins the ``response_model`` added to the ``/api/admin/semantic-sources*``
routes the ``/admin/semantic-sources`` page consumes (list, create, update,
sync) to the exact wire shape the untyped routes used to emit.

Each test builds a representative row/report the way the route's own
``_annotated`` / ``ImportReport``/``ProjectionReport`` dataclasses would, runs
it through ``fastapi.encoders.jsonable_encoder`` with the app's own datetime
encoder (``app.serialization.encode_datetime`` — what ``AgnesJSONResponse``
actually emits for an untyped return value, in production and not just in a
test process that happens to not have imported ``app.serialization`` yet) and
through the new Pydantic model, and asserts the two dumps are identical — so
adding the model could not have changed a field.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime

from fastapi.encoders import jsonable_encoder

from app.api.semantic_models import (
    SemanticSourceProjectionReport,
    SemanticSourceSummary,
    SemanticSourceSyncReport,
)
from app.serialization import encode_datetime
from src.semantic.importer import ImportReport
from src.semantic.projection import ProjectionReport


def _old_untyped(value: object) -> object:
    return jsonable_encoder(value, custom_encoder={datetime: encode_datetime})


class TestSemanticSourceSummaryTyping:
    def test_a_fully_populated_row_round_trips_unchanged(self):
        now = datetime(2026, 1, 1, 12, 30, 0)
        row = {
            "id": "ss_abc123456789",
            "kind": "connection",
            "name": "Finance models",
            "adapter": "snowflake_semantic",
            "config": {"schema": "PUBLIC"},
            "enabled": True,
            "last_sync_at": now,
            "last_sync_status": "ok",
            "last_sync_error": None,
            "created_at": now,
            "updated_at": now,
            "owned_model_count": 3,
            "owned_model_source_ref": "ss_abc123456789",
            "scan_scope": "PUBLIC as ANALYST_ROLE",
        }
        old_untyped = _old_untyped(row)
        typed = SemanticSourceSummary.model_validate(row).model_dump(mode="json")
        assert typed == old_untyped

    def test_a_never_synced_row_with_unresolved_ownership_round_trips_unchanged(self):
        """``owned_model_count``/``owned_model_source_ref``/``scan_scope`` are
        ``None`` when a provenance or scope could not be resolved (#1707,
        #1821) — the null case, not just the happy path."""
        row = {
            "id": "ss_def987654321",
            "kind": "git",
            "name": "Broken provenance",
            "adapter": "native",
            "config": {"repo_url": "https://example.com/x.git", "glob": "semantic/**/*.yaml"},
            "enabled": False,
            "last_sync_at": None,
            "last_sync_status": None,
            "last_sync_error": None,
            "created_at": datetime(2026, 1, 1),
            "updated_at": datetime(2026, 1, 1),
            "owned_model_count": None,
            "owned_model_source_ref": None,
            "scan_scope": None,
        }
        old_untyped = _old_untyped(row)
        typed = SemanticSourceSummary.model_validate(row).model_dump(mode="json")
        assert typed == old_untyped


class TestSemanticSourceSyncReportTyping:
    def test_a_fully_populated_report_round_trips_unchanged(self):
        report = ImportReport(
            models_written=2,
            models_unchanged=1,
            models_pruned=["retail"],
            invalid=[{"reason": "bad yaml"}],
            projection=ProjectionReport(
                metrics_written=3,
                glossary_written=1,
                columns_written=5,
                metrics_pruned=1,
                glossary_pruned=0,
                name_collisions=1,
                skipped=[{"metric": "mrr"}],
                warehouse_only=[{"metric": "arr"}],
            ),
            detached_excluded=True,
        )
        old_untyped = _old_untyped(asdict(report))
        typed = SemanticSourceSyncReport.model_validate(asdict(report)).model_dump(mode="json")
        assert typed == old_untyped

    def test_the_default_report_with_no_projection_round_trips_unchanged(self):
        report = ImportReport()
        old_untyped = _old_untyped(asdict(report))
        typed = SemanticSourceSyncReport.model_validate(asdict(report)).model_dump(mode="json")
        assert typed == old_untyped


def test_projection_report_model_is_used_as_the_nested_type():
    assert SemanticSourceSyncReport.model_fields["projection"].annotation == (
        SemanticSourceProjectionReport | None
    )
