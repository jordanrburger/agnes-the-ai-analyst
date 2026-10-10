"""Tests for where_filter parse + placeholder resolution."""
from datetime import datetime, timezone

import pytest

from connectors.keboola.where_filters import SUPPORTED_PLACEHOLDERS


NOW = datetime(2026, 5, 7, 12, 0, 0, tzinfo=timezone.utc)


# ───────────────────────────── resolve_placeholders ───────────────────────────


def test_resolve_today():
    from connectors.keboola.where_filters import resolve_placeholders
    filters = [{"column": "date", "operator": "ge", "values": ["{{today}}"]}]
    out = resolve_placeholders(filters, NOW)
    assert out == [{"column": "date", "operator": "ge", "values": ["2026-05-07"]}]


def test_literal_values_pass_through_unchanged():
    from connectors.keboola.where_filters import resolve_placeholders
    filters = [{"column": "country", "operator": "eq", "values": ["CZ", "SK"]}]
    out = resolve_placeholders(filters, NOW)
    assert out == filters


def test_mixed_literal_and_placeholder_values():
    from connectors.keboola.where_filters import resolve_placeholders
    out = resolve_placeholders(
        [{"column": "type", "operator": "eq", "values": ["paid", "{{today}}"]}], NOW
    )
    assert out[0]["values"] == ["paid", "2026-05-07"]


def test_unknown_placeholder_raises():
    from connectors.keboola.where_filters import resolve_placeholders, InvalidFilterError
    filters = [{"column": "date", "operator": "ge", "values": ["{{tomorrow}}"]}]
    with pytest.raises(InvalidFilterError, match="tomorrow"):
        resolve_placeholders(filters, NOW)


_RESOLVED_AT_NOW = {
    "{{today}}": "2026-05-07",
    "{{last_week}}": "2026-04-30",
    "{{last_month}}": "2026-04-07",
    "{{last_2_months}}": "2026-03-08",
    "{{last_3_months}}": "2026-02-06",
    "{{last_6_months}}": "2025-11-08",
    "{{last_year}}": "2025-05-07",
    "{{last_2_years}}": "2024-05-07",
    "{{start_of_3_months_ago}}": "2026-02-01",
}


@pytest.mark.parametrize("token", sorted(SUPPORTED_PLACEHOLDERS), ids=lambda t: t.strip("{}"))
def test_every_supported_placeholder_resolves_to_its_date(token):
    from connectors.keboola.where_filters import resolve_placeholders
    out = resolve_placeholders([{"column": "date", "operator": "ge", "values": [token]}], NOW)
    assert out[0]["values"] == [_RESOLVED_AT_NOW[token]]


def test_resolve_year_month_boundary():
    """start_of_3_months_ago must wrap year boundaries correctly."""
    from connectors.keboola.where_filters import resolve_placeholders
    feb = datetime(2026, 2, 15, tzinfo=timezone.utc)  # 3 months back = 2025-11
    out = resolve_placeholders(
        [{"column": "date", "operator": "ge", "values": ["{{start_of_3_months_ago}}"]}], feb
    )
    assert out[0]["values"] == ["2025-11-01"]


# ───────────────────────────── parse_filters ──────────────────────────────────


def test_parse_from_json_string():
    from connectors.keboola.where_filters import parse_filters
    out = parse_filters('[{"column": "date", "operator": "ge", "values": ["2026-01-01"]}]')
    assert out == [{"column": "date", "operator": "ge", "values": ["2026-01-01"]}]


def test_parse_from_list_passthrough():
    from connectors.keboola.where_filters import parse_filters
    val = [{"column": "x", "operator": "eq", "values": ["a"]}]
    assert parse_filters(val) == val


def test_parse_empty_returns_empty_list():
    from connectors.keboola.where_filters import parse_filters
    assert parse_filters("") == []
    assert parse_filters(None) == []
    assert parse_filters([]) == []


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        pytest.param("not-json", "JSON", id="invalid_json"),
        pytest.param('{"column": "x"}', "array", id="not_an_array"),
        pytest.param('[{"operator": "eq", "values": ["x"]}]', "column", id="missing_column"),
        pytest.param('[{"column": "x", "operator": "like", "values": ["%foo"]}]', "operator", id="invalid_operator"),
        pytest.param('[{"column": "x", "operator": "eq", "values": []}]', "values", id="empty_values"),
    ],
)
def test_parse_rejects_a_malformed_payload(raw, match):
    from connectors.keboola.where_filters import parse_filters, InvalidFilterError
    with pytest.raises(InvalidFilterError, match=match):
        parse_filters(raw)


def test_parse_non_string_value_coerced_to_string():
    """Keboola Storage API expects strings on the wire, even for numeric values."""
    from connectors.keboola.where_filters import parse_filters
    out = parse_filters('[{"column": "id", "operator": "gt", "values": [100]}]')
    assert out == [{"column": "id", "operator": "gt", "values": ["100"]}]


def test_parse_default_operator_is_eq():
    """When operator is omitted, default to 'eq' (Keboola Storage API default)."""
    from connectors.keboola.where_filters import parse_filters
    out = parse_filters('[{"column": "x", "values": ["a"]}]')
    assert out[0]["operator"] == "eq"
