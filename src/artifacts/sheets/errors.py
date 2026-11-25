from __future__ import annotations

INVALID_WORKBOOK = "sheet_invalid_workbook"
INVALID_INPUT = "sheet_invalid_input"
LIMIT = "sheet_limit"
FORMULA_TOO_DEEP = "sheet_formula_too_deep"
ENGINE_REJECTED = "sheet_engine_rejected"
TOO_EXPENSIVE = "sheet_too_expensive"
ENGINE_BUSY = "sheet_engine_busy"
ENGINE_UNAVAILABLE = "sheet_engine_unavailable"
ENGINE_BEHIND = "sheet_engine_behind"

INPUT_CODES = frozenset({INVALID_WORKBOOK, INVALID_INPUT, LIMIT, FORMULA_TOO_DEEP, ENGINE_REJECTED})


class SheetEngineError(Exception):
    code = ENGINE_UNAVAILABLE
    status = 503

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class SheetInputError(SheetEngineError):
    status = 422

    def __init__(self, code: str, message: str, *, limit: str | None = None) -> None:
        super().__init__(message)
        self.code = code if code in INPUT_CODES else ENGINE_REJECTED
        self.limit = limit


class SheetEngineKilled(SheetEngineError):
    code = TOO_EXPENSIVE
    status = 422


class SheetEngineBusy(SheetEngineError):
    code = ENGINE_BUSY
    status = 503
    retry_after = 2


class SheetEngineUnavailable(SheetEngineError):
    code = ENGINE_UNAVAILABLE
    status = 503


class SheetEngineBehind(SheetEngineError):
    code = ENGINE_BEHIND
    status = 503
