"""Pins ``GET /api/admin/registry``'s response shape once it carries a
``response_model`` (``app.api.admin_registry_models.RegistryListResponse``).

``_read_registry`` itself is unchanged — it still returns a plain dict. This
validates a representative row (docs fields, a `policy_mapping` dependency,
a synced `sync_state` counterpart) through the new model and diffs the
dump against the exact dict the route used to return untyped, so a future
change to the model cannot silently drop or rename a field.
"""

from __future__ import annotations

import json

from fastapi.encoders import jsonable_encoder

from app.api.admin import _read_registry
from app.api.admin_registry_models import RegistryListResponse

_POLICY_SQL = "SELECT * FROM typing_pin_table WHERE unit IN (SELECT unit FROM cost_centres)"


def test_registry_response_model_matches_untyped_dict(seeded_app):
    from src.repositories import sync_state_repo, table_registry_repo

    registry = table_registry_repo()
    registry.register(
        id="typing-pin-table",
        name="typing_pin_table",
        source_type="keboola",
        query_mode="local",
        sync_schedule="on_change",
        primary_key=["id", "event_date"],
        where_filters=[{"column": "unit", "op": "=", "value": "TeamA"}],
        description="typing pin fixture",
        registered_by="admin",
    )
    registry.update_docs(
        "typing-pin-table",
        sample_questions=["how many rows?"],
        things_to_know="handle with care",
        pairs_well_with=["orders"],
        grain="1 row per event",
        platforms=["web"],
        partition_col="event_date",
        history="Full",
        gotchas=[{"key": True, "body": "watch the timezone"}],
    )
    registry.register(id="typing-pin-mapping", name="cost_centres", source_type="keboola", query_mode="local")
    registry.set_policy_mapping("typing-pin-mapping", True)
    registry.set_access_policy("typing-pin-table", sql=_POLICY_SQL, note="unit filter", updated_by="admin")

    sync_state_repo().update_sync(table_id="typing-pin-table", rows=42, file_size_bytes=4096, hash="deadbeef")

    raw = _read_registry()
    policied = next(t for t in raw["tables"] if t["id"] == "typing-pin-table")
    assert policied["policy_mapping_status"], "fixture must exercise the policy_mapping branch"
    unpolicied = next(t for t in raw["tables"] if t["id"] == "typing-pin-mapping")
    assert "policy_mapping_status" not in unpolicied

    typed = RegistryListResponse.model_validate(raw)
    dumped = json.loads(typed.model_dump_json(exclude_unset=True))

    assert dumped == jsonable_encoder(raw)

    dumped_unpolicied = next(t for t in dumped["tables"] if t["id"] == "typing-pin-mapping")
    assert "policy_mapping_status" not in dumped_unpolicied

    client = seeded_app["client"]
    response = client.get(
        "/api/admin/registry", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body == dumped
    http_policied = next(t for t in body["tables"] if t["id"] == "typing-pin-table")
    assert http_policied["access_policy_updated_at"].endswith("+00:00")
    http_unpolicied = next(t for t in body["tables"] if t["id"] == "typing-pin-mapping")
    assert "policy_mapping_status" not in http_unpolicied
