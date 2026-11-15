import json
from datetime import UTC, datetime, timedelta

import pytest

from src.monitoring.schemas import MonitoringRefused, validated_assessment
from src.monitoring.sources import shape_number


def test_observation_preserves_comparisons_and_reports_freshness():
    from app.api.monitoring_models import MonitoringObservationOut
    from app.services.home_metric_numbers import NOT_ONE_NUMBER, shape

    stamp = datetime.now(UTC)
    result = {
        "columns": ["period", "value", "unit", "target"],
        "rows": [["2026-09", 42, "%", 50], ["2026-10", 45, "%", 50]],
        "refreshed_at": stamp.isoformat(),
    }
    shaped = shape_number(result)
    assert shaped["value"] == 45
    assert shaped["target"] == 50
    assert shaped["previous"] == 42
    assert shaped["series"][-1] == {"period": "2026-10", "value": 45}
    assert shaped["status"] == "ready"
    stale = shape_number({**result, "refreshed_at": (stamp - timedelta(days=3)).isoformat()})
    assert stale["status"] == "stale"
    assert shape_number({**result, "rows": []})["status"] == "unavailable"
    assert shape_number({"columns": ["total"], "rows": [{"total": 3}], "refreshed_at": stamp.isoformat()})["value"] == 3
    from src.artifacts.live_data import _json_cell
    from decimal import Decimal

    artifact = {
        "columns": ["value", "target", "previous"],
        "rows": [[_json_cell(Decimal("38.4")), _json_cell(Decimal("40.0")), _json_cell(Decimal("39.0"))]],
        "refreshed_at": stamp.isoformat(),
    }
    wire = json.loads(json.dumps(artifact))
    assert shape_number(wire)["status"] == "unavailable"
    adapted = shape_number(wire, decimal_strings=True)
    assert adapted["value"] == 38.4
    assert adapted["target"] == 40.0
    assert adapted["previous"] == 39.0
    for invalid in ["NaN", "Infinity", "1e9999", "1,250", "38.4%", "1" * 129]:
        refused = shape_number({**wire, "rows": [[invalid, "40.0", "39.0"]]}, decimal_strings=True)
        assert refused["status"] == "unavailable"
        assert shape([[invalid]], 1, None) == NOT_ONE_NUMBER
    invalid_unit = shape_number({**result, "rows": [["2026-10", 45, {"label": "%"}, 50]]})
    assert invalid_unit == {"status": "unavailable", "error": "invalid_unit"}
    invalid_stamp = shape_number({**result, "refreshed_at": "not-a-timestamp"})
    assert invalid_stamp == {"status": "unavailable", "error": "invalid_timestamp"}
    for observation in [shaped, stale, adapted, invalid_unit, invalid_stamp]:
        dto = MonitoringObservationOut.model_validate(
            {
                "indicator_id": "margin",
                "name": "Margin",
                "source": {"kind": "metric", "metric_id": "gross-margin"},
                **observation,
            },
            strict=True,
        )
        assert dto.status == observation["status"]


def test_assessment_validates_evidence_changes_and_source_availability():
    observations = [{"indicator_id": "margin", "status": "ready"}]
    evidence = [{"id": "source"}]
    draft = {
        "summary": "Expected campaign effect",
        "assessments": [
            {
                "indicator_id": "margin",
                "status": "okay",
                "headline": "Campaign impact",
                "explanation": "The shared plan forecasts this margin.",
                "evidence": ["source"],
            }
        ],
    }
    accepted = validated_assessment(json.dumps(draft), observations, evidence)
    assert accepted["assessments"][0]["status"] == "okay"
    for change in [
        {"evidence": ["private-source"]},
        {"material_change": True},
        {"indicator_id": "other"},
    ]:
        invalid = {**draft, "assessments": [{**draft["assessments"][0], **change}]}
        with pytest.raises(MonitoringRefused):
            validated_assessment(json.dumps(invalid), observations, evidence)
    with pytest.raises(MonitoringRefused):
        validated_assessment(json.dumps(draft), [{"indicator_id": "margin", "status": "stale"}], evidence)


def test_monitoring_cadence_uses_real_schedule_slots_and_time_zone():
    from src.monitoring.runtime import next_monitoring_due

    after = datetime(2026, 11, 15, 5, 30, tzinfo=UTC)
    daily = next_monitoring_due({"schedule": "daily 07:00", "timezone": "Europe/Prague"}, after)
    cron = next_monitoring_due({"schedule": "cron 0 7 * * *", "timezone": "Europe/Prague"}, after)
    assert daily == cron == datetime(2026, 11, 15, 6, tzinfo=UTC)
    assert next_monitoring_due({"schedule": "every 2h"}, after) == after + timedelta(hours=2)
    with pytest.raises(MonitoringRefused):
        next_monitoring_due({"schedule": "invalid"}, after)
