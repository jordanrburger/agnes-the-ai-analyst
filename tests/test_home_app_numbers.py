from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.services import home_app_numbers as apps
from src.data_apps.views import MetricDeclaration, ViewsError, parse_views_file


def _resolved(direction: str = "", unit: str = "currency") -> apps.Resolved:
    metric = MetricDeclaration(
        name="revenue_ytd", label="Revenue, year to date", description="d", unit=unit, direction=direction
    )
    return apps.Resolved({"slug": "finance", "name": "Finance"}, None, metric)  # type: ignore[arg-type]


def _manifest(**metric: object) -> str:
    return json.dumps(
        {
            "about": "x",
            "views": [],
            "tabs": [],
            "metrics": [{"name": "m", "label": "M", "description": "d", **metric}],
            "actions": [
                {"name": "read", "description": "d", "method": "POST", "path": "/r", "read_only": True},
                {"name": "write", "description": "d", "method": "POST", "path": "/w"},
            ],
            "identity_headers": {"x-user": "{email}"},
        }
    )


def test_one_row_with_a_value_is_the_number():
    answer = apps.parse_answer(
        ["value", "previous", "period", "target"], [["124162185.14", 116442080.9, "202611", None]]
    )
    assert answer == {
        "value": 124162185.14,
        "previous": 116442080.9,
        "target": None,
        "period": "202611",
        "unit": None,
    }


@pytest.mark.parametrize(
    ("columns", "rows"),
    [
        (["value"], []),
        (["value"], [[1], [2]]),
        (["cash"], [[1]]),
        (["value"], [[None]]),
        (["value"], [["not a number"]]),
        (["value"], [[float("inf")]]),
        (["value", "previous"], [[1, "abc"]]),
    ],
)
def test_anything_but_one_numeric_value_is_a_bad_answer(columns, rows):
    assert apps.parse_answer(columns, rows) is None


def test_refresh_window_is_configurable_and_falls_back(monkeypatch):
    import app.instance_config as config

    for raw, expected in [(None, 30), (45, 45), (4, 30), (1441, 30), ("x", 30), (True, 30)]:
        monkeypatch.setattr(config, "get_value", lambda *keys, default=None, raw=raw: default if raw is None else raw)
        assert apps.window() == timedelta(minutes=expected)


def test_a_fresh_reading_carries_its_value_direction_and_unit():
    moment = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    result = apps.result(
        _resolved("higher_is_worse", "percent"),
        apps.Reading(value=3.5, previous=3.0, period="202611", fetched_at=moment),
        now=moment,
    )
    assert result["columns"] == apps.COLUMNS
    assert result["rows"] == [[3.5, 3.0, None, "202611", "%", "down"]]
    assert result["error"] is None
    assert "stale" not in result


def test_a_failed_read_keeps_the_last_value_marked_stale():
    stored_at = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    result = apps.result(
        _resolved(),
        apps.Reading(value=10.0, fetched_at=stored_at, error="app_not_running"),
        now=stored_at + timedelta(hours=2),
    )
    assert result["rows"][0][0] == 10.0
    assert result["stale"] is True
    assert result["stale_seconds"] == 7200
    assert result["refusal"] == {"kind": "app_not_running", "source": "Finance"}
    assert result["error"] is None


def test_a_failed_read_with_nothing_stored_says_why_in_words():
    result = apps.result(_resolved(), apps.Reading(error="app_not_running"))
    assert result["rows"] == []
    assert result["error"] == apps.MESSAGES["app_not_running"]


def test_a_metric_may_name_a_read_only_action():
    declaration = parse_views_file(_manifest(action="read"))
    assert declaration.metrics[0].action == "read"
    assert declaration.metrics[0].public()["action"] == "read"


@pytest.mark.parametrize(
    ("metric", "code"),
    [
        ({"action": "read", "view": "v"}, "metric_source_ambiguous"),
        ({"action": "missing"}, "metric_action_unknown"),
        ({"action": "write"}, "metric_action_not_read_only"),
    ],
)
def test_a_metric_source_that_cannot_run_is_refused_at_sync(metric, code):
    with pytest.raises(ViewsError) as raised:
        parse_views_file(_manifest(**metric))
    assert raised.value.code == code


def test_the_result_is_a_number_the_monitoring_shaper_accepts():
    from src.monitoring.sources import shape_number

    moment = datetime.now(UTC)
    result = apps.result(
        _resolved("higher_is_worse"),
        apps.Reading(value=5.0, previous=4.0, target=3.0, period="202611", fetched_at=moment),
        now=moment,
    )
    shaped = shape_number(result)
    assert shaped["status"] == "ready"
    assert (shaped["value"], shaped["previous"], shaped["target"]) == (5.0, 4.0, 3.0)
    assert shaped["period"] == "202611"
    assert shaped["good"] == "down"


class _Repo:
    def __init__(self, stored=None, fail=False):
        self.stored = stored
        self.fail = fail
        self.attempts = []

    def get_value(self, pin_id):
        return self.stored

    def record_attempt(self, pin_id, **fields):
        if self.fail:
            import sqlalchemy as sa

            raise sa.exc.IntegrityError("insert", {}, Exception("fk"))
        self.attempts.append(fields)


def _stub(monkeypatch, repo, outcomes):
    calls = []
    monkeypatch.setattr(apps, "_values_repo", lambda: repo)

    def run(user, resolved):
        calls.append(1)
        return outcomes

    monkeypatch.setattr(apps, "_run", run)
    return calls


def test_a_waking_app_is_asked_again_at_once_and_the_attempt_is_not_recorded(monkeypatch):
    repo = _Repo()
    calls = _stub(monkeypatch, repo, (None, "app_waking", True))
    first = apps.current({}, {"id": "p"}, _resolved())
    apps.current({}, {"id": "p"}, _resolved())
    assert len(calls) == 2
    assert repo.attempts == []
    assert first.error == "app_waking"
    assert first.needs_wake is True


def test_a_stopped_app_is_not_asked_again_inside_the_window(monkeypatch):
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    repo = _Repo()
    calls = _stub(monkeypatch, repo, (None, "app_not_running", False))
    apps.current({}, {"id": "p"}, _resolved(), now=now)
    assert repo.attempts == [{"now": now, "error": "app_not_running"}]
    repo.stored = {
        "value": 7.0,
        "previous": None,
        "target": None,
        "period": None,
        "unit": None,
        "fetched_at": now - timedelta(hours=3),
        "attempted_at": now,
        "last_error": "app_not_running",
    }
    again = apps.current({}, {"id": "p"}, _resolved(), now=now + timedelta(minutes=10))
    assert len(calls) == 1
    assert again.value == 7.0
    assert again.error == "app_not_running"
    apps.current({}, {"id": "p"}, _resolved(), now=now + timedelta(minutes=31))
    assert len(calls) == 2


def test_a_pin_removed_during_its_read_does_not_fail_the_read(monkeypatch):
    repo = _Repo(fail=True)
    parsed = {"value": 1.0, "previous": None, "target": None, "period": None, "unit": None}
    _stub(monkeypatch, repo, (parsed, None, False))
    assert apps.current({}, {"id": "gone"}, _resolved()).value == 1.0


def test_a_metric_action_that_needs_input_is_refused_at_sync():
    manifest = json.loads(_manifest(action="read"))
    manifest["actions"][0]["parameters"] = [{"name": "period", "type": "string", "required": True}]
    with pytest.raises(ViewsError) as raised:
        parse_views_file(json.dumps(manifest))
    assert raised.value.code == "metric_parameter_required"
