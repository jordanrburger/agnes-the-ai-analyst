from __future__ import annotations

DEFAULT_MAX_SQL_BYTES = 1_048_576


class SqlTooLongError(ValueError):
    def __init__(self, size: int, limit: int) -> None:
        self.size = size
        self.limit = limit
        super().__init__(
            f"the SQL text is {size} bytes, over this instance's limit of {limit} bytes (query.max_sql_bytes)"
        )


def max_sql_bytes() -> int:
    from app.instance_config import get_value

    raw = get_value("query", "max_sql_bytes", default=DEFAULT_MAX_SQL_BYTES)
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_SQL_BYTES
    return limit if limit > 0 else DEFAULT_MAX_SQL_BYTES


def check_sql_length(sql: str | None) -> None:
    if not sql:
        return
    limit = max_sql_bytes()
    if len(sql) * 4 <= limit:
        return
    size = len(sql.encode("utf-8", "surrogatepass"))
    if size > limit:
        raise SqlTooLongError(size, limit)


DEFAULT_MAX_INSPECTED_SQL_BYTES = 262_144


def max_inspected_sql_bytes() -> int:
    from app.instance_config import get_value

    raw = get_value("query", "max_inspected_sql_bytes", default=DEFAULT_MAX_INSPECTED_SQL_BYTES)
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_INSPECTED_SQL_BYTES
    return limit if limit > 0 else DEFAULT_MAX_INSPECTED_SQL_BYTES
