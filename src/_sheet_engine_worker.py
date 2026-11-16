from __future__ import annotations

import io
import json
import math
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

from src.artifacts.sheets.errors import (
    ENGINE_REJECTED,
    ENGINE_UNAVAILABLE,
    INVALID_INPUT,
    INVALID_WORKBOOK,
    LIMIT,
    SheetInputError,
)
from src.artifacts.sheets.render import render_html
from src.artifacts.sheets.validation import cell_name

EXIT_OK = 0
EXIT_INPUT = 3
EXIT_LIMITS = 4
EXIT_NO_ENGINE = 5
EXIT_MEMORY = 6

MAX_CHANGED = 2000
MAX_ERROR_CELLS = 200
LOCALE = "en"
TIMEZONE = "UTC"
LANGUAGE = "en"

_CREATOR = re.compile(rb"<dc:creator>.*?</dc:creator>", re.S)
_DATA_VALIDATION = b"dataValidation"


def _write_result(payload: dict) -> None:
    Path("result.json").write_text(json.dumps(payload, allow_nan=False, default=str), encoding="utf-8")


class LimitNotInstalled(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(f"{name} could not be installed")
        self.name = name


def install_limits(rlimits: dict) -> bool:
    if not sys.platform.startswith("linux"):
        return False
    import resource

    wanted = [
        ("RLIMIT_CORE", resource.RLIMIT_CORE, 0, 0),
        ("RLIMIT_AS", resource.RLIMIT_AS, int(rlimits["as"]), int(rlimits["as"])),
        ("RLIMIT_CPU", resource.RLIMIT_CPU, int(rlimits["cpu"]), int(rlimits["cpu"]) + 1),
        ("RLIMIT_FSIZE", resource.RLIMIT_FSIZE, int(rlimits["fsize"]), int(rlimits["fsize"])),
        ("RLIMIT_NOFILE", resource.RLIMIT_NOFILE, int(rlimits["nofile"]), int(rlimits["nofile"])),
    ]
    for name, kind, soft, hard in wanted:
        try:
            resource.setrlimit(kind, (soft, hard))
            installed = resource.getrlimit(kind) == (soft, hard)
        except (OSError, ValueError, OverflowError) as exc:
            raise LimitNotInstalled(name) from exc
        if not installed:
            raise LimitNotInstalled(name)
    return True


def _finite(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _strip_author(xlsx: bytes) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(xlsx))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "docProps/core.xml":
                data = _CREATOR.sub(b"<dc:creator></dc:creator>", data)
            target.writestr(info, data, compress_type=info.compress_type)
    return out.getvalue()


def _sheet_names(model: Any) -> list[str]:
    return [str(sheet.get("name", "")) for sheet in model.get_worksheets_properties()]


def _resolve_sheet(names: list[str], selector: Any) -> int:
    if isinstance(selector, int) and not isinstance(selector, bool):
        if 0 <= selector < len(names):
            return selector
        raise SheetInputError(INVALID_INPUT, f"There is no sheet at position {selector}.")
    if isinstance(selector, str):
        if selector in names:
            return names.index(selector)
        lowered = [name.lower() for name in names]
        if selector.lower() in lowered:
            return lowered.index(selector.lower())
    raise SheetInputError(INVALID_INPUT, "There is no sheet with that name.")


def _check_shape(model: Any, limits: dict) -> tuple[list[dict], int]:
    names = _sheet_names(model)
    if len(names) > int(limits["max_sheet_tabs"]):
        raise SheetInputError(
            LIMIT, f"A workbook holds at most {limits['max_sheet_tabs']} sheets.", limit="max_sheet_tabs"
        )
    extents = [[0, 0] for _ in names]
    count = 0
    for sheet, row, column in model.get_all_cells():
        count += 1
        if 0 <= sheet < len(extents):
            extents[sheet][0] = max(extents[sheet][0], row)
            extents[sheet][1] = max(extents[sheet][1], column)
    if count > int(limits["max_sheet_cells"]):
        raise SheetInputError(
            LIMIT, f"A workbook holds at most {limits['max_sheet_cells']} cells.", limit="max_sheet_cells"
        )
    tabs = [{"name": name, "rows": extents[i][0], "cols": extents[i][1]} for i, name in enumerate(names)]
    return tabs, count


def _check_bytes(data: bytes, limits: dict, what: str) -> bytes:
    cap = int(limits["max_sheet_workbook_bytes"])
    if len(data) > cap:
        raise SheetInputError(
            LIMIT, f"The {what} of the workbook would be larger than {cap} bytes.", limit="max_sheet_workbook_bytes"
        )
    return data


def _finish(ic: Any, native: bytes, limits: dict) -> dict:
    model = ic.load_from_bytes(native, LANGUAGE)
    tabs, count = _check_shape(model, limits)
    _check_bytes(native, limits, "saved form")
    xlsx = _check_bytes(_strip_author(model.to_xlsx()), limits, "xlsx file")
    Path("out.native").write_bytes(native)
    Path("out.xlsx").write_bytes(xlsx)
    return {"tabs": tabs, "cell_count": count, "model": model}


def _snapshot_values(model: Any) -> dict[tuple[str, int, int], tuple[Any, Any]]:
    names = _sheet_names(model)
    out = {}
    for sheet, row, column in model.get_all_cells():
        if 0 <= sheet < len(names):
            out[(names[sheet], row, column)] = (
                _finite(model.get_cell_value(sheet, row, column)),
                model.get_cell_formula(sheet, row, column),
            )
    return out


def _changed(before: dict, after_model: Any, budget: int) -> tuple[list[dict], bool]:
    after = _snapshot_values(after_model)
    keys = sorted(
        (key for key in before.keys() | after.keys() if before.get(key, (None, None)) != after.get(key, (None, None))),
        key=lambda key: (key[0], key[1], key[2]),
    )
    out: list[dict] = []
    used = 0
    for key in keys:
        value, formula = after.get(key, (None, None))
        entry = {"sheet": key[0], "cell": cell_name(key[1], key[2]), "value": value, "formula": formula}
        used += len(json.dumps(entry, allow_nan=False, default=str))
        if len(out) >= MAX_CHANGED or used > budget:
            return out, True
        out.append(entry)
    return out, False


def _apply_result(ic: Any, user_model: Any, before: dict, limits: dict, diff: bytes) -> dict:
    native = user_model.to_bytes()
    done = _finish(ic, native, limits)
    Path("out.diff").write_bytes(diff)
    changed, truncated = _changed(before, done["model"], int(limits["max_sheet_diff_bytes"]))
    return {
        "tabs": done["tabs"],
        "cell_count": done["cell_count"],
        "changed": changed,
        "changed_truncated": truncated,
    }


def _has_data_validation(path: str) -> bool:
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            name = info.filename.lstrip("/").lower()
            if not (name.startswith("xl/worksheets/") and name.endswith(".xml")):
                continue
            tail = b""
            with archive.open(info) as part:
                while chunk := part.read(1024 * 1024):
                    if _DATA_VALIDATION in tail + chunk:
                        return True
                    tail = chunk[-len(_DATA_VALIDATION) :]
    return False


def _load_xlsx(ic: Any, path: str) -> Any:
    try:
        return ic.load_from_xlsx(path, LOCALE, TIMEZONE, LANGUAGE)
    except ic.WorkbookError as exc:
        raise SheetInputError(INVALID_WORKBOOK, f"The workbook could not be read: {str(exc)[:200]}") from exc


def _load_native(ic: Any, cls: Any) -> Any:
    try:
        return cls(Path("in.native").read_bytes(), LANGUAGE)
    except ic.WorkbookError as exc:
        raise SheetInputError(INVALID_WORKBOOK, "The saved workbook could not be read by this engine.") from exc


def op_new(ic: Any, request: dict) -> dict:
    model = ic.create("workbook", LOCALE, TIMEZONE, LANGUAGE)
    done = _finish(ic, model.to_bytes(), request["limits"])
    return {"tabs": done["tabs"], "cell_count": done["cell_count"]}


def op_import(ic: Any, request: dict) -> dict:
    limits = request["limits"]
    data_validation = _has_data_validation("in.xlsx")
    model = _load_xlsx(ic, "in.xlsx")
    _check_shape(model, limits)
    model.evaluate()
    done = _finish(ic, model.to_bytes(), limits)
    names = [tab["name"] for tab in done["tabs"]]
    errors: list[dict] = []
    error_count = 0
    for sheet, row, column in model.get_all_cells():
        if model.get_cell_type(sheet, row, column) == ic.CellType.ErrorValue:
            error_count += 1
            if len(errors) < MAX_ERROR_CELLS:
                errors.append(
                    {
                        "sheet": names[sheet] if 0 <= sheet < len(names) else str(sheet),
                        "cell": cell_name(row, column),
                        "error": str(model.get_formatted_cell_value(sheet, row, column))[:32],
                    }
                )
    return {
        "tabs": done["tabs"],
        "cell_count": done["cell_count"],
        "data_validation": data_validation,
        "error_cells": errors,
        "error_cell_count": error_count,
    }


def op_rebuild(ic: Any, request: dict) -> dict:
    model = _load_xlsx(ic, "in.xlsx")
    _check_shape(model, request["limits"])
    model.evaluate()
    done = _finish(ic, model.to_bytes(), request["limits"])
    return {"tabs": done["tabs"], "cell_count": done["cell_count"]}


def op_apply_cells(ic: Any, request: dict) -> dict:
    limits = request["limits"]
    before_model = _load_native(ic, ic.load_from_bytes)
    before = _snapshot_values(before_model)
    names = _sheet_names(before_model)
    user_model = _load_native(ic, ic.UserModel.from_bytes)
    user_model.flush_send_queue()
    user_model.pause_evaluation()
    for cell in request["cells"]:
        sheet = _resolve_sheet(names, cell["sheet"])
        row, column = int(cell["row"]), int(cell["column"])
        if cell["input"] == "":
            user_model.range_clear_contents(sheet, row, column, row, column)
        else:
            user_model.set_user_input(sheet, row, column, cell["input"])
    user_model.resume_evaluation()
    user_model.evaluate()
    diff = user_model.flush_send_queue()
    return _apply_result(ic, user_model, before, limits, diff)


def op_apply_diffs(ic: Any, request: dict) -> dict:
    limits = request["limits"]
    before = _snapshot_values(_load_native(ic, ic.load_from_bytes))
    user_model = _load_native(ic, ic.UserModel.from_bytes)
    diff = Path("in.diff").read_bytes()
    try:
        user_model.apply_external_diffs(diff)
    except ic.WorkbookError as exc:
        raise SheetInputError(ENGINE_REJECTED, f"The change could not be applied: {str(exc)[:200]}") from exc
    return _apply_result(ic, user_model, before, limits, diff)


def op_read_range(ic: Any, request: dict) -> dict:
    limits = request["limits"]
    model = _load_native(ic, ic.load_from_bytes)
    names = _sheet_names(model)
    sheet = _resolve_sheet(names, request["sheet"])
    top, left, bottom, right = request["bounds"]
    budget = int(limits["max_sheet_workbook_bytes"])
    used = 0
    rows = []
    for row in range(top, bottom + 1):
        line = []
        for column in range(left, right + 1):
            entry = {
                "value": _finite(model.get_cell_value(sheet, row, column)),
                "formatted": model.get_formatted_cell_value(sheet, row, column),
                "formula": model.get_cell_formula(sheet, row, column),
            }
            used += len(json.dumps(entry, allow_nan=False, default=str))
            if used > budget:
                raise SheetInputError(
                    LIMIT, f"The range holds more than {budget} bytes of text.", limit="max_sheet_workbook_bytes"
                )
            line.append(entry)
        rows.append(line)
    span = (
        cell_name(top, left) if (top, left) == (bottom, right) else f"{cell_name(top, left)}:{cell_name(bottom, right)}"
    )
    return {"sheet": names[sheet], "range": span, "rows": rows}


def op_render(ic: Any, request: dict) -> dict:
    limits = request["limits"]
    model = _load_native(ic, ic.load_from_bytes)
    native = Path("in.native").read_bytes()
    resolver: dict[str, Any] = {}

    def resolve_color(colour: Any) -> Any:
        if "model" not in resolver:
            resolver["model"] = ic.UserModel.from_bytes(native, LANGUAGE)
        return resolver["model"].resolve_color(colour)

    document = render_html(model, str(request.get("title") or ""), int(limits["max_html_bytes"]), resolve_color)
    xlsx = _check_bytes(_strip_author(model.to_xlsx()), limits, "xlsx file")
    Path("out.html").write_text(document, encoding="utf-8")
    Path("out.xlsx").write_bytes(xlsx)
    return {}


OPS = {
    "new": op_new,
    "import": op_import,
    "rebuild": op_rebuild,
    "apply_cells": op_apply_cells,
    "apply_diffs": op_apply_diffs,
    "read_range": op_read_range,
    "render": op_render,
}


def main(argv: list[str]) -> int:
    op = argv[1] if len(argv) > 1 else ""
    request = json.loads(Path("request.json").read_text(encoding="utf-8"))
    try:
        limited = install_limits(request["rlimits"])
    except LimitNotInstalled as exc:
        sys.stderr.write(f"resource limits could not be installed: {exc}\n")
        _write_result({"ok": False, "code": ENGINE_UNAVAILABLE, "message": str(exc), "limit": exc.name})
        return EXIT_LIMITS
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.stderr.write(f"resource limits could not be installed: {exc}\n")
        return EXIT_LIMITS
    handler = OPS.get(op)
    if handler is None:
        sys.stderr.write(f"unknown operation {op!r}\n")
        return EXIT_NO_ENGINE
    try:
        import ironcalc as ic
    except ImportError as exc:
        sys.stderr.write(f"engine not installed: {exc}\n")
        return EXIT_NO_ENGINE
    try:
        result = handler(ic, request)
    except SheetInputError as exc:
        _write_result({"ok": False, "code": exc.code, "message": exc.message, "limit": exc.limit})
        return EXIT_INPUT
    except MemoryError:
        return EXIT_MEMORY
    except ic.WorkbookError as exc:
        _write_result({"ok": False, "code": ENGINE_REJECTED, "message": str(exc)[:300], "limit": None})
        return EXIT_INPUT
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException as exc:
        if type(exc).__name__ == "PanicException":
            _write_result(
                {"ok": False, "code": ENGINE_REJECTED, "message": "The engine refused the workbook.", "limit": None}
            )
            return EXIT_INPUT
        raise
    result["ok"] = True
    result["limited"] = limited
    _write_result(result)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv))
