from __future__ import annotations

import asyncio
import contextvars
import importlib.metadata
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, TypedDict, TypeVar

from src.artifacts.sheets import runner, validation
from src.artifacts.sheets.errors import (
    INVALID_WORKBOOK,
    LIMIT,
    SheetEngineBusy,
    SheetEngineUnavailable,
    SheetInputError,
)

_T = TypeVar("_T")


def _engine_version() -> str:
    try:
        return importlib.metadata.version("ironcalc").replace("+", "-")
    except importlib.metadata.PackageNotFoundError:
        return ""


ENGINE_VERSION: str = _engine_version()


class Tab(TypedDict):
    name: str
    rows: int
    cols: int


class CellInput(TypedDict):
    sheet: str | int
    cell: str
    input: str


class ChangedCell(TypedDict):
    sheet: str
    cell: str
    value: Any
    formula: str | None


class RangeCell(TypedDict):
    value: Any
    formatted: str
    formula: str | None


class ErrorCell(TypedDict):
    sheet: str
    cell: str
    error: str


class _Mapping:
    def __getitem__(self, key: str) -> Any:
        if key not in getattr(self, "__dataclass_fields__", {}):
            raise KeyError(key)
        return getattr(self, key)


@dataclass(frozen=True)
class Snapshot(_Mapping):
    native: bytes
    xlsx: bytes
    tabs: list[Tab]
    cell_count: int


@dataclass(frozen=True)
class ApplyResult(Snapshot):
    diff: bytes = b""
    changed: list[ChangedCell] = field(default_factory=list)
    changed_truncated: bool = False


@dataclass(frozen=True)
class RangeResult(_Mapping):
    sheet: str
    range: str
    rows: list[list[RangeCell]]


@dataclass(frozen=True)
class ImportReport(_Mapping):
    dropped: list[str]
    error_cells: list[ErrorCell]
    error_cell_count: int


@dataclass(frozen=True)
class Rendered(_Mapping):
    html: str
    xlsx: bytes


_DIFF_BYTES_PER_CELL = 16
_DIFF_OVERHEAD_BYTES = 1024


class _Ticket:
    def __init__(self, admission: _Admission, wait_seconds: float) -> None:
        self.admission = admission
        self.wait_seconds = wait_seconds
        self.started = False
        self.done = False

    def run(self, work: Callable[[], _T]) -> _T:
        self.admission.start(self)
        try:
            return work()
        finally:
            self.admission.end(self)

    def finish(self) -> None:
        self.admission.end(self)


def _live_concurrency() -> int:
    from app.instance_config import artifacts_limits

    return max(1, int(artifacts_limits()["sheet_calc_concurrency"]))


class _Admission:
    def __init__(self, concurrency: Callable[[], int] = _live_concurrency) -> None:
        self._cond = threading.Condition()
        self._running = 0
        self._held = 0
        self._concurrency = concurrency

    def counts(self) -> tuple[int, int]:
        with self._cond:
            return self._running, self._held

    def reserve(self, limits: dict) -> _Ticket:
        seconds = max(1, int(limits["sheet_calc_seconds"]))
        concurrency = self._concurrency()
        with self._cond:
            if self._held >= concurrency * 3:
                raise SheetEngineBusy("The sheet engine is busy; try again in a moment.")
            self._held += 1
        return _Ticket(self, 2 * (seconds + runner.STARTUP_SECONDS) + 1)

    def start(self, ticket: _Ticket) -> None:
        deadline = time.monotonic() + ticket.wait_seconds
        with self._cond:
            if ticket.done or ticket.started:
                raise SheetEngineUnavailable("An engine admission was reused.")
            while self._running >= self._concurrency():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SheetEngineBusy("The sheet engine is busy; try again in a moment.")
                self._cond.wait(remaining)
            self._running += 1
            ticket.started = True

    def end(self, ticket: _Ticket) -> None:
        with self._cond:
            if ticket.done:
                return
            ticket.done = True
            if ticket.started:
                self._running -= 1
            self._held -= 1
            self._cond.notify_all()


_admission = _Admission()
_reserved: contextvars.ContextVar[_Ticket | None] = contextvars.ContextVar("sheet_engine_ticket", default=None)
_pool_lock = threading.Lock()
_pool: ThreadPoolExecutor | None = None


def _executor() -> ThreadPoolExecutor:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=48, thread_name_prefix="sheet-engine")
        return _pool


def _admitted(limits: dict, work: Callable[[], _T]) -> _T:
    ticket = _reserved.get()
    if ticket is None or ticket.done or ticket.started:
        ticket = _admission.reserve(limits)
    try:
        return ticket.run(work)
    finally:
        ticket.finish()


async def call_async(func: Callable[..., _T], *args: Any, limits: dict) -> _T:  # noqa: UP047
    ticket = _admission.reserve(limits)
    context = contextvars.copy_context()
    context.run(_reserved.set, ticket)

    def work() -> _T:
        try:
            return context.run(func, *args, limits)
        finally:
            ticket.finish()

    try:
        future: Future[_T] = _executor().submit(work)
    except RuntimeError as exc:
        ticket.finish()
        raise SheetEngineUnavailable("The sheet engine is shutting down.") from exc
    future.add_done_callback(lambda done: ticket.finish() if done.cancelled() else None)
    return await asyncio.wrap_future(future)


def _workbook_outputs(limits: dict) -> list[runner.OutputSpec]:
    cap = int(limits["max_sheet_workbook_bytes"])
    return [
        runner.OutputSpec("out.native", cap, "max_sheet_workbook_bytes"),
        runner.OutputSpec("out.xlsx", cap, "max_sheet_workbook_bytes"),
    ]


def _run(
    op: str, request: dict, inputs: dict[str, bytes], outputs: list[runner.OutputSpec], limits: dict
) -> runner.WorkerOutput:
    return _admitted(limits, lambda: runner.run_worker(op, request, inputs, outputs, limits))


def _tabs(result: dict) -> list[Tab]:
    return [Tab(name=str(t["name"]), rows=int(t["rows"]), cols=int(t["cols"])) for t in result.get("tabs", [])]


def _snapshot(out: runner.WorkerOutput) -> Snapshot:
    return Snapshot(
        native=out.files["out.native"],
        xlsx=out.files["out.xlsx"],
        tabs=_tabs(out.result),
        cell_count=int(out.result["cell_count"]),
    )


def _apply_result(out: runner.WorkerOutput, diff: bytes) -> ApplyResult:
    return ApplyResult(
        native=out.files["out.native"],
        xlsx=out.files["out.xlsx"],
        tabs=_tabs(out.result),
        cell_count=int(out.result["cell_count"]),
        diff=diff,
        changed=list(out.result.get("changed", [])),
        changed_truncated=bool(out.result.get("changed_truncated")),
    )


def _native(native: bytes) -> bytes:
    if not isinstance(native, (bytes, bytearray)) or not native:
        raise SheetInputError(INVALID_WORKBOOK, "The saved workbook is empty.")
    return bytes(native)


def new_workbook(limits: dict) -> Snapshot:
    return _snapshot(_run("new", {}, {}, _workbook_outputs(limits), limits))


def import_xlsx(xlsx: bytes, limits: dict) -> tuple[Snapshot, ImportReport]:
    validation.precheck_xlsx(xlsx, limits, size_limit_key="max_sheet_import_bytes")

    def work() -> tuple[set[str], runner.WorkerOutput]:
        found = set(validation.inspect_xlsx(xlsx, limits, size_limit_key="max_sheet_import_bytes"))
        return found, runner.run_worker("import", {}, {"in.xlsx": bytes(xlsx)}, _workbook_outputs(limits), limits)

    dropped, out = _admitted(limits, work)
    if out.result.get("data_validation"):
        dropped.add("data_validation")
    report = ImportReport(
        dropped=validation.ordered_features(dropped),
        error_cells=list(out.result.get("error_cells", []))[:200],
        error_cell_count=int(out.result.get("error_cell_count", 0)),
    )
    return _snapshot(out), report


def apply_cells(native: bytes, cells: list[CellInput], limits: dict) -> ApplyResult:
    checked = validation.check_cells(cells)
    diff_cap = int(limits["max_sheet_diff_bytes"])
    if sum(len(cell["input"].encode("utf-8")) for cell in checked) > diff_cap:
        raise SheetInputError(
            LIMIT, f"One write carries at most {diff_cap} bytes of input.", limit="max_sheet_diff_bytes"
        )
    produced_cap = diff_cap + _DIFF_BYTES_PER_CELL * len(checked) + _DIFF_OVERHEAD_BYTES
    outputs = [*_workbook_outputs(limits), runner.OutputSpec("out.diff", produced_cap, "max_sheet_diff_bytes")]
    out = _run("apply_cells", {"cells": checked}, {"in.native": _native(native)}, outputs, limits)
    return _apply_result(out, out.files["out.diff"])


def apply_diffs(native: bytes, diffs: bytes, limits: dict) -> ApplyResult:
    diff = validation.check_diffs(diffs, limits)
    outputs = [*_workbook_outputs(limits), runner.OutputSpec("out.diff", len(diff), "max_sheet_diff_bytes")]
    out = _run("apply_diffs", {}, {"in.native": _native(native), "in.diff": diff}, outputs, limits)
    return _apply_result(out, diff)


def read_range(native: bytes, sheet: str | int, range_a1: str, limits: dict) -> RangeResult:
    selector = validation.check_sheet_selector(sheet)
    bounds = validation.parse_range(range_a1)
    out = _run("read_range", {"sheet": selector, "bounds": list(bounds)}, {"in.native": _native(native)}, [], limits)
    return RangeResult(sheet=str(out.result["sheet"]), range=str(out.result["range"]), rows=out.result["rows"])


def render(native: bytes, title: str, limits: dict) -> Rendered:
    outputs = [
        runner.OutputSpec("out.html", int(limits["max_html_bytes"]), "max_html_bytes"),
        runner.OutputSpec("out.xlsx", int(limits["max_sheet_workbook_bytes"]), "max_sheet_workbook_bytes"),
    ]
    out = _run("render", {"title": str(title or "")}, {"in.native": _native(native)}, outputs, limits)
    return Rendered(html=out.files["out.html"].decode("utf-8"), xlsx=out.files["out.xlsx"])


def rebuild_native(xlsx: bytes, limits: dict) -> Snapshot:
    size_key = (
        "max_sheet_import_bytes"
        if int(limits["max_sheet_import_bytes"]) >= int(limits["max_sheet_workbook_bytes"])
        else "max_sheet_workbook_bytes"
    )
    validation.precheck_xlsx(xlsx, limits, size_limit_key=size_key)

    def work() -> runner.WorkerOutput:
        validation.inspect_xlsx(xlsx, limits, size_limit_key=size_key)
        return runner.run_worker("rebuild", {}, {"in.xlsx": bytes(xlsx)}, _workbook_outputs(limits), limits)

    return _snapshot(_admitted(limits, work))
