from __future__ import annotations

import gc
import time
from collections.abc import Callable

from src.googlesql_reading import googlesql_reading_agrees

CASES = tuple((unit, 20000, 400000) for unit in ["'\\'", "\\", "#\n", "/*", "'''", "`\\`", "r'", "'a' ", "$$", "''"])


def check_case(
    unit: str, small_size: int, large_size: int, reading_agrees: Callable[[str], bool] = googlesql_reading_agrees
) -> None:
    def _elapsed(sql: str) -> float:
        gc.collect()
        gc.disable()
        try:
            start = time.perf_counter()
            reading_agrees(sql)
            return time.perf_counter() - start
        finally:
            gc.enable()

    small = min(_elapsed("SELECT " + unit * small_size) for _ in range(5))
    big = min(_elapsed("SELECT " + unit * large_size) for _ in range(5))
    assert big < max(small, 0.001) * 100, (unit, small, big)


if __name__ == "__main__":
    for case in CASES:
        check_case(*case)
