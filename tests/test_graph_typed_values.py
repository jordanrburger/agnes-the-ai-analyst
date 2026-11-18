from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from src.facts import typed_filters
from src.facts.typed_values import Declared, declared_attributes, parse_value


@pytest.mark.parametrize(
    ("raw", "num", "unit"),
    [
        ("1,200", Decimal("1200"), None),
        ("$1,200", Decimal("1200"), "$"),
        ("EUR 1 200.50", Decimal("1200.50"), "EUR"),
        (1200, Decimal("1200"), None),
        ("12%", Decimal("12"), "%"),
    ],
)
def test_a_declared_number_strips_separators_and_keeps_the_symbol_as_unit(raw, num, unit):
    [parsed] = parse_value(raw, Declared("number"))
    assert (parsed.num, parsed.unit) == (num, unit)


@pytest.mark.parametrize("raw", ["about a dozen", "$2M", "1e5", True, "1.5"])
def test_text_that_is_not_a_plain_number_stays_unparsed(raw):
    assert parse_value(raw, Declared("integer")) == []


def test_dates_keep_the_stated_day_and_datetimes_compare_in_utc():
    [day] = parse_value("2024-11-18T23:30:00-05:00", Declared("date"))
    [moment] = parse_value("2024-11-18T23:30:00-05:00", Declared("datetime"))
    assert day.day == date(2024, 11, 18)
    assert moment.at == datetime(2024, 11, 19, 4, 30, tzinfo=timezone.utc)
    assert parse_value("11/18/2024", Declared("date")) == []


def test_only_a_json_array_of_bounded_scalars_is_a_list():
    listed = Declared("text", True)
    assert [p.item for p in parse_value(["ASC 606", " asc  842 "], listed)] == ["asc 606", "asc 842"]
    assert parse_value("ASC 606, ASC 842", listed) == []
    assert parse_value(["ok", {"nested": 1}], listed) == []
    assert parse_value(["x" * 501], listed) == []
    assert parse_value(["a"] * 1001, listed) == []
    with pytest.raises(ValueError, match="500 characters"):
        typed_filters.condition("contains", "x" * 501)


def test_the_cli_combines_typed_ops_on_one_attribute_and_refuses_a_repeat():
    import typer

    from cli.commands.graph import _merge_filters, _parse_filter

    merged = _merge_filters([_parse_filter("d:after=2024-01-01"), _parse_filter("d:before=2025-01-01")])
    assert merged == {"d": {"after": "2024-01-01", "before": "2025-01-01"}}
    with pytest.raises(typer.BadParameter):
        _merge_filters([_parse_filter("status=a"), _parse_filter("status=b")])


def test_after_a_date_on_a_datetime_attribute_starts_the_next_utc_day():
    condition = typed_filters.condition("after", "2024-11-18")
    assert condition.param(Declared("datetime")) == datetime(2024, 11, 19, tzinfo=timezone.utc)
    assert condition.sql("cv", "b", Declared("date")) == "cv.day > CAST(:b AS date)"
    assert not typed_filters.condition("before", "2024-11-18T09:30Z").fits(Declared("date"))


def test_declarations_read_node_fields_and_edge_attributes_from_the_stored_ontology():
    model = {
        "datasets": [
            {
                "name": "engagement",
                "source": "ontology_node_type:engagement",
                "fields": [
                    {"name": "start_date", "datatype": "Date"},
                    {
                        "name": "standards",
                        "datatype": "String",
                        "custom_extensions": [{"vendor_name": "AGNES", "data": '{"list": true}'}],
                    },
                    {"name": "title", "datatype": "String"},
                ],
            }
        ],
        "relationships": [
            {
                "name": "uses",
                "custom_extensions": [
                    {"vendor_name": "AGNES", "data": '{"edge_attrs": {"annual_cost": {"type": "number"}}}'}
                ],
            }
        ],
    }
    nodes, edges = declared_attributes([{"model": model}])
    assert nodes == {"engagement": {"start_date": Declared("date"), "standards": Declared("text", True)}}
    assert edges == {"uses": {"annual_cost": Declared("number")}}
