from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from decimal import Decimal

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
        "series": None,
    }


def test_rows_by_period_are_a_series_and_the_change_comes_from_it():
    answer = apps.parse_answer(
        ["period", "value", "unit"],
        [["202611", 30, "CZK"], ["2026-09", 10, "CZK"], ["2026-10", None, "CZK"]],
    )
    assert answer["series"] == [["2026-09", 10.0], ["202611", 30.0]]
    assert (answer["value"], answer["previous"], answer["period"], answer["unit"]) == (30.0, 10.0, "202611", "CZK")


def test_the_change_is_against_the_latest_earlier_period_that_has_a_value():
    answer = apps.parse_answer(["period", "value"], [["2026-09", 10], ["2026-10", 20], ["2026-11", 30]])
    assert answer["previous"] == 20.0
    gap = apps.parse_answer(["period", "value"], [["2026-09", 10], ["2026-10", None], ["2026-11", 30]])
    assert gap["previous"] == 10.0


def test_decimal_month_keys_serialised_as_text_still_order_by_month():
    answer = apps.parse_answer(["period", "value"], [["202611.00", 200], ["202610.00", 100]])
    assert (answer["value"], answer["period"], answer["previous"]) == (200.0, "202611", 100.0)


def test_text_years_are_ordered_by_year_whatever_order_the_app_returns():
    answer = apps.parse_answer(["period", "value"], [["2025", 200], ["2024", 100]])
    assert (answer["value"], answer["period"], answer["previous"]) == (200.0, "2025", 100.0)


def test_the_same_period_twice_is_not_a_series():
    assert apps.parse_answer(["entity", "period", "value"], [["A", "2026-11", 1], ["B", "2026-11", 2]]) is None


def test_a_whole_number_period_from_a_decimal_or_float_column_is_read():
    answer = apps.parse_answer(["period", "value"], [[202610.0, 1], [Decimal("202611"), 2]])
    assert answer["series"] == [["202610", 1.0], ["202611", 2.0]]


def test_a_series_keeps_the_latest_twelve_and_honours_the_apps_own_previous():
    rows = [[f"2026-{m:02d}", m, 5] for m in range(1, 13)] + [["2027-01", 13, 99]]
    answer = apps.parse_answer(["period", "value", "previous"], rows)
    assert len(answer["series"]) == 12 and answer["series"][0][0] == "2026-02"
    assert (answer["value"], answer["previous"]) == (13.0, 99.0)


def test_a_series_renders_as_period_rows_the_tile_charts():
    series = [["2026-10", 10.0], ["2026-11", 30.0]]
    result = apps.result(_resolved(), apps.Reading(value=30.0, previous=10.0, series=series))
    assert result["columns"] == apps.SERIES_COLUMNS
    assert [r[:2] for r in result["rows"]] == series
    assert result["rows"][-1][apps.SERIES_COLUMNS.index("previous")] == 10.0


@pytest.mark.parametrize(
    ("columns", "rows"),
    [
        (["period", "value"], [["2026-10", 1], ["2026-11", None]]),
        (["period", "value"], [["2026-10", 1], [None, 2]]),
        (["value"], [[1], [2]]),
        (["value"], []),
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


def _resolved_with_id(app_id="app_1", **kw):
    resolved = _resolved(**kw)
    return apps.Resolved({**resolved.row, "id": app_id}, resolved.declaration, resolved.metric)


def _stored(now, **kw):
    base = {
        "value": 7.0,
        "previous": None,
        "target": None,
        "period": None,
        "unit": None,
        "app_id": "app_1",
        "source": apps.source_key(_resolved_with_id()),
        "fetched_at": now - timedelta(hours=3),
        "attempted_at": now,
        "last_error": None,
    }
    return {**base, **kw}


def test_an_app_that_is_asleep_is_asked_again_at_once_and_the_attempt_is_not_recorded(monkeypatch):
    repo = _Repo()
    calls = _stub(monkeypatch, repo, (None, "app_asleep"))
    first = apps.current({}, {"id": "p"}, _resolved_with_id())
    apps.current({}, {"id": "p"}, _resolved_with_id())
    assert len(calls) == 2
    assert repo.attempts == []
    assert first.error == "app_asleep"


def test_a_stopped_app_is_not_asked_again_inside_the_window(monkeypatch):
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    repo = _Repo()
    calls = _stub(monkeypatch, repo, (None, "app_not_running"))
    apps.current({}, {"id": "p"}, _resolved_with_id(), now=now)
    assert repo.attempts[0]["error"] == "app_not_running"
    repo.stored = _stored(now, last_error="app_not_running")
    again = apps.current({}, {"id": "p"}, _resolved_with_id(), now=now + timedelta(minutes=10))
    assert len(calls) == 1
    assert again.value == 7.0
    assert again.error == "app_not_running"
    apps.current({}, {"id": "p"}, _resolved_with_id(), now=now + timedelta(minutes=31))
    assert len(calls) == 2


def test_a_pin_removed_during_its_read_does_not_fail_the_read(monkeypatch):
    repo = _Repo(fail=True)
    parsed = {"value": 1.0, "previous": None, "target": None, "period": None, "unit": None}
    _stub(monkeypatch, repo, (parsed, None))
    assert apps.current({}, {"id": "gone"}, _resolved_with_id()).value == 1.0


def test_a_reading_from_another_source_is_not_shown_and_is_read_again_at_once(monkeypatch):
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    repo = _Repo(_stored(now, source="app_1|old-view|"))
    parsed = {"value": 2.0, "previous": None, "target": None, "period": None, "unit": None}
    calls = _stub(monkeypatch, repo, (parsed, None))
    reading = apps.current({}, {"id": "p"}, _resolved_with_id(), now=now + timedelta(minutes=1))
    assert len(calls) == 1
    assert reading.value == 2.0
    assert repo.attempts[0]["source"] == apps.source_key(_resolved_with_id())


def test_a_failed_read_after_a_source_change_is_recorded_against_the_new_source(monkeypatch):
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    repo = _Repo(_stored(now - timedelta(hours=2), source="app_1|old-view|"))
    _stub(monkeypatch, repo, (None, "bad_answer"))
    reading = apps.current({}, {"id": "p"}, _resolved_with_id(), now=now)
    assert reading.value is None
    assert repo.attempts[0]["clear"] is True
    assert repo.attempts[0]["source"] == apps.source_key(_resolved_with_id())


def test_a_waking_app_after_a_source_change_is_not_recorded(monkeypatch):
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    repo = _Repo(_stored(now - timedelta(hours=2), source="app_1|old-view|"))
    _stub(monkeypatch, repo, (None, "app_starting"))
    reading = apps.current({}, {"id": "p"}, _resolved_with_id(), now=now)
    assert reading.value is None
    assert reading.error == "app_starting"
    assert repo.attempts == []


def test_a_denied_read_removes_the_stored_number(monkeypatch):
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    repo = _Repo(_stored(now - timedelta(hours=2)))
    _stub(monkeypatch, repo, (None, "no_access"))
    reading = apps.current({}, {"id": "p"}, _resolved_with_id(), now=now)
    assert reading.value is None
    assert reading.error == "no_access"
    assert repo.attempts[0]["clear"] is True


def test_a_metric_action_that_needs_input_is_refused_at_sync():
    manifest = json.loads(_manifest(action="read"))
    manifest["actions"][0]["parameters"] = [{"name": "period", "type": "string", "required": True}]
    with pytest.raises(ViewsError) as raised:
        parse_views_file(json.dumps(manifest))
    assert raised.value.code == "metric_parameter_required"


def test_a_metric_declares_whether_it_has_history():
    for shape in ("series", "number"):
        parsed = parse_views_file(_manifest(shape=shape, action="read"))
        assert parsed.metrics[0].public()["shape"] == shape
    with pytest.raises(ViewsError) as raised:
        parse_views_file(_manifest(shape="chart", action="read"))
    assert raised.value.code == "metric_invalid"


def test_an_app_number_already_on_home_carries_its_last_value_without_asking_the_app(monkeypatch):
    from app.api import home_pins

    def metric(name: str) -> MetricDeclaration:
        return MetricDeclaration(name=name, label=name, description="d")

    monkeypatch.setattr(
        apps,
        "offered",
        lambda user: [
            apps.Candidate("finance", "Finance", metric("on_home")),
            apps.Candidate("finance", "Finance", metric("off_home")),
        ],
    )
    asked: list[bool] = []

    def last(user, row, *, run, force=False):
        asked.append(run)
        return None

    monkeypatch.setattr(home_pins, "_app_row_value", last)
    pins = [{"id": "p1", "kind": "app", "artifact_id": "finance", "query_name": "on_home"}]
    offered = home_pins._app_candidates(object(), pins)
    assert [(c.metric, c.pinned, c.last_value) for c in offered] == [
        ("on_home", True, None),
        ("off_home", False, None),
    ]
    assert asked == [False]
