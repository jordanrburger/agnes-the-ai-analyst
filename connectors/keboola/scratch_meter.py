from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_BLOCK_BYTES = 512


def tree_bytes(path: str | os.PathLike[str]) -> int:
    total = 0
    pending = [str(path)]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_blocks * _BLOCK_BYTES
                    except OSError:
                        continue
        except OSError:
            continue
    return total


class ScratchMeter:
    def __init__(self) -> None:
        self._dirs: list[str] = []
        self.peak: int | None = None

    def watch(self, path: str | os.PathLike[str]) -> None:
        self._dirs.append(str(path))

    def sample(self) -> None:
        self.peak = max(self.peak or 0, sum(tree_bytes(path) for path in self._dirs))


_active: ContextVar[ScratchMeter | None] = ContextVar("keboola_scratch_meter", default=None)


@contextmanager
def measure_scratch() -> Iterator[ScratchMeter]:
    meter = ScratchMeter()
    token = _active.set(meter)
    try:
        yield meter
    finally:
        _active.reset(token)


def watch_scratch(path: str | os.PathLike[str]) -> None:
    meter = _active.get()
    if meter is not None:
        meter.watch(path)


def sample_scratch() -> None:
    meter = _active.get()
    if meter is not None:
        meter.sample()
