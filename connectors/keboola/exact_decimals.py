from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pyarrow as pa

DECIMAL_KBC_TYPES = frozenset({"NUMBER", "NUMERIC", "DECIMAL"})
MAX_DECIMAL_PRECISION = 38

_LENGTH_RE = re.compile(r"^\s*(\d+)\s*(?:,\s*(\d+)\s*)?$")


def decimal_target(kbc_type: str, length: str | None) -> tuple[pa.DataType | None, str | None]:
    import pyarrow as pa

    if length is None:
        return None, "no precision declared"
    match = _LENGTH_RE.match(length)
    if match is None:
        return None, f"unparseable precision {length!r}"
    precision = int(match.group(1))
    scale = int(match.group(2)) if match.group(2) is not None else 0
    if not 1 <= precision <= MAX_DECIMAL_PRECISION:
        return None, f"precision {precision} outside 1..{MAX_DECIMAL_PRECISION}"
    if scale > precision:
        return None, f"scale {scale} larger than precision {precision}"
    return pa.decimal128(precision, scale), None


def decimal_layout_mismatch(stored: pa.Schema, target: pa.Schema) -> list[str]:
    import pyarrow as pa

    stored_types = {f.name: f.type for f in stored}
    mismatched: list[str] = []
    for field in target:
        current = stored_types.get(field.name)
        if current is None or current == field.type:
            continue
        if pa.types.is_decimal(current) or pa.types.is_decimal(field.type):
            mismatched.append(field.name)
    return mismatched


def has_decimal_column(schema: pa.Schema) -> bool:
    import pyarrow as pa

    return any(pa.types.is_decimal(f.type) for f in schema)
