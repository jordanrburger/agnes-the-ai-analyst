from __future__ import annotations

import duckdb
from fastapi import HTTPException

BIND_ERROR = "bind_error"
CONVERSION_ERROR = "conversion_error"
TIMEOUT = "timeout"
OTHER = "other"

_BIND = (duckdb.BinderException, duckdb.CatalogException, duckdb.ParserException)
_CONVERSION = (duckdb.ConversionException, duckdb.InvalidInputException, duckdb.OutOfRangeException)


def execution_failure_category(exc: BaseException) -> str:
    if isinstance(exc, duckdb.InterruptException):
        return TIMEOUT
    if isinstance(exc, _BIND):
        return BIND_ERROR
    if isinstance(exc, _CONVERSION):
        return CONVERSION_ERROR
    return OTHER


class CategorizedHTTPException(HTTPException):
    def __init__(self, status_code: int, detail: object, failure_category: str | None = None):
        super().__init__(status_code=status_code, detail=detail)
        self.failure_category = failure_category
