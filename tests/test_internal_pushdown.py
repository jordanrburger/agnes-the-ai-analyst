from datetime import UTC, datetime, timedelta

import pytest

from connectors.internal.access import _strip_sql_noise
from connectors.internal.pushdown import TextIn, narrowed_where, pushable_filters

TABLE = "agnes_sessions_everyone"


def _pushed(sql, table=TABLE):
    return pushable_filters(sql, [table, "agnes_sessions"], _strip_sql_noise(sql)).get(table, ())


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT * FROM {TABLE} WHERE username = 'a' OR started_at > now()",
        f"SELECT * FROM {TABLE} WHERE lower(username) = 'a'",
        f"SELECT * FROM {TABLE} e JOIN agnes_sessions s ON s.username = 'a' WHERE username = 'a'",
        f"SELECT (SELECT count(*) FROM {TABLE}), count(*) FROM {TABLE} WHERE username = 'a'",
        f"SELECT * FROM {TABLE} USING SAMPLE 10 WHERE username = 'a'",
        f"SELECT * FROM agnes_sessions s ASOF JOIN {TABLE} e ON s.started_at >= e.started_at WHERE e.username = 'a'",
        f"WITH {TABLE} AS (SELECT 'b' AS username) SELECT * FROM {TABLE} WHERE username = 'a'",
        f"SELECT started_at + INTERVAL 1 DAY AS started_at FROM {TABLE} WHERE started_at > now()",
        f"SELECT * FROM {TABLE} WHERE username = '50%'",
        f"SELECT * FROM {TABLE} WHERE username IN ('x\\', ') OR TRUE --')",
    ],
)
def test_filters_that_are_not_provably_safe_stay_in_duckdb(sql):
    assert _pushed(sql) == ()


def test_conjuncts_on_the_table_are_pushed():
    pushed = _pushed(
        f"SELECT * FROM {TABLE} e JOIN agnes_sessions s ON s.user_id = e.user_id "
        f"WHERE e.username IN ('a', 'b') AND e.started_at >= now() - INTERVAL 7 DAY AND s.username = 'c'"
    )

    assert pushed[0] == TextIn("username", ("a", "b"))
    assert pushed[1].column == "started_at" and pushed[1].high is None


def test_a_deeply_nested_filter_falls_back_instead_of_failing():
    many_conditions = " AND ".join(["username = 'a'"] * 1500)
    many_intervals = "started_at > now()" + " - INTERVAL 1 DAY" * 5000

    assert _pushed(f"SELECT * FROM {TABLE} WHERE {many_conditions}") == (TextIn("username", ("a",)),)
    assert isinstance(_pushed(f"SELECT * FROM {TABLE} WHERE {many_intervals}"), tuple)


TELEMETRY = "agnes_telemetry_everyone"
TZ_COLUMNS = {
    "occurred_at": "timestamp with time zone",
    "is_error": "boolean",
    "skill_name": "text",
    "duration_ms": "integer",
}


def _telemetry_where(where, column_types=TZ_COLUMNS, *, joined=""):
    return narrowed_where("", _pushed(f"SELECT * FROM {TELEMETRY} e {joined} WHERE {where}", TELEMETRY), column_types)


@pytest.mark.parametrize(
    ("where", "condition"),
    [
        ("skill_name IS NOT NULL", 'WHERE "skill_name" IS NOT NULL'),
        ("NOT (e.skill_name IS NULL)", 'WHERE "skill_name" IS NOT NULL'),
        ("skill_name IS NULL", 'WHERE "skill_name" IS NULL'),
        ("is_error", 'WHERE "is_error" = TRUE'),
        ("e.is_error = TRUE", 'WHERE "is_error" = TRUE'),
        ("FALSE = is_error", 'WHERE "is_error" = FALSE'),
        ("is_error IS TRUE", 'WHERE "is_error" = TRUE'),
        ("is_error IS FALSE", 'WHERE "is_error" = FALSE'),
        ("NOT is_error", 'WHERE "is_error" = FALSE'),
        ("NOT skill_name", ""),
        ("duration_ms IS NOT NULL", ""),
        ("is_error IS NOT TRUE", ""),
        ("is_error IS NOT FALSE", ""),
        ("is_error IS DISTINCT FROM TRUE", ""),
        ("is_error <> TRUE", ""),
        ("skill_name IS NOT NULL OR is_error", ""),
        ("NOT (is_error AND skill_name IS NOT NULL)", ""),
    ],
)
def test_null_checks_and_booleans_are_pushed_only_when_they_keep_the_same_rows(where, condition):
    assert _telemetry_where(where) == condition


def test_is_null_stays_in_duckdb_under_an_outer_join():
    joined = "LEFT JOIN agnes_sessions s ON s.session_id = e.session_id"

    assert _telemetry_where("e.skill_name IS NULL", joined=joined) == ""
    assert _telemetry_where("e.skill_name IS NOT NULL AND NOT e.is_error", joined=joined) == (
        'WHERE "skill_name" IS NOT NULL AND "is_error" = FALSE'
    )


def _first_bound(where, column_type):
    rendered = _telemetry_where(where, {"occurred_at": column_type})
    return datetime.fromisoformat(rendered.split("'")[1]).replace(tzinfo=None), rendered


@pytest.mark.parametrize(
    ("where", "column_type", "earliest", "latest", "suffix"),
    [
        ("occurred_at >= now() - INTERVAL 1 DAY", "timestamp with time zone", 25.2, 25.0, "+00:00'"),
        ("current_timestamp - INTERVAL '6 hours' < occurred_at", "timestamp with time zone", 6.2, 6.0, "+00:00'"),
        ("occurred_at >= now() - INTERVAL 1 MONTH", "timestamp with time zone", 31 * 24 + 1.2, 31 * 24 + 1, "+00:00'"),
        ("occurred_at >= now() - INTERVAL 1 DAY", "timestamp without time zone", 3 * 24 + 1.2, 3 * 24, "'"),
        ("occurred_at >= current_date - INTERVAL 1 DAY", "timestamp with time zone", 3 * 24 + 1.2, 3 * 24, "+00:00'"),
        ("occurred_at >= '2026-01-10'", "timestamp with time zone", None, None, "+00:00'"),
    ],
)
def test_only_a_now_bound_on_a_timestamptz_column_is_widened_by_minutes(where, column_type, earliest, latest, suffix):
    before = datetime.now(UTC).replace(tzinfo=None)
    bound, rendered = _first_bound(where, column_type)
    after = datetime.now(UTC).replace(tzinfo=None)

    assert rendered.endswith(suffix)
    if earliest is None:
        assert bound == datetime(2026, 1, 8, tzinfo=UTC).replace(tzinfo=None)
        return
    assert before - timedelta(hours=earliest) <= bound <= after - timedelta(hours=latest)


def test_a_now_upper_bound_keeps_the_wide_slack():
    high, _ = _first_bound("occurred_at < now() - INTERVAL 7 DAY", "timestamp with time zone")

    assert high >= datetime.now(UTC).replace(tzinfo=None) - timedelta(days=6)
