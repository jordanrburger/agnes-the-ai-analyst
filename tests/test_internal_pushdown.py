import pytest

from connectors.internal.access import _strip_sql_noise
from connectors.internal.pushdown import TextIn, pushable_filters

TABLE = "agnes_sessions_everyone"


def _pushed(sql):
    return pushable_filters(sql, [TABLE, "agnes_sessions"], _strip_sql_noise(sql)).get(TABLE, ())


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT * FROM {TABLE} WHERE username = 'a' OR started_at > now()",
        f"SELECT * FROM {TABLE} WHERE lower(username) = 'a'",
        f"SELECT * FROM {TABLE} WHERE username NOT IN ('a')",
        f"SELECT * FROM {TABLE} WHERE username IN (SELECT username FROM agnes_sessions)",
        f"SELECT * FROM {TABLE} e JOIN agnes_sessions s ON s.username = 'a' WHERE username = 'a'",
        f"SELECT (SELECT count(*) FROM {TABLE}), count(*) FROM {TABLE} WHERE username = 'a'",
        f"SELECT * FROM {TABLE} USING SAMPLE 10 WHERE username = 'a'",
        f"SELECT * FROM agnes_sessions s ASOF JOIN {TABLE} e ON s.started_at >= e.started_at WHERE e.username = 'a'",
        f"SELECT * FROM agnes_sessions s POSITIONAL JOIN {TABLE} e WHERE e.username = 'a'",
        f"WITH {TABLE} AS (SELECT 'b' AS username) SELECT * FROM {TABLE} WHERE username = 'a'",
        f"SELECT * FROM (SELECT * FROM {TABLE}) x WHERE x.username = 'a'",
        f"SELECT * FROM {TABLE} AS e(u) WHERE u = 'a'",
        f"SELECT started_at + INTERVAL 1 DAY AS started_at FROM {TABLE} WHERE started_at > now()",
        f"SELECT * FROM {TABLE} WHERE username = '50%'",
        f"SELECT * FROM {TABLE} WHERE started_at > now() - INTERVAL 999999999999 YEAR",
        f"SELECT * FROM {TABLE} WHERE",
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
