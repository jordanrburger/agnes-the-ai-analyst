from __future__ import annotations

from typing import Any


class DecisionError(Exception):
    def __init__(self, code: str, status: int, *, refused: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.refused = refused
