from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pyarrow as pa

logger = logging.getLogger(__name__)

DECIMAL_KBC_TYPES = frozenset({"NUMBER", "NUMERIC", "DECIMAL"})
MAX_DECIMAL_PRECISION = 38

_LENGTH_RE = re.compile(r"^\s*(\d+)\s*(?:,\s*(\d+)\s*)?$")


def exact_decimals_enabled() -> bool:
    try:
        from app.switches import switch_value

        return bool(switch_value("keboola_exact_decimals"))
    except Exception as e:  # noqa: BLE001
        logger.warning("keboola_exact_decimals switch unreadable (%s); using the legacy numeric mapping", e)
        return False


def resolve_exact_decimals(table_config: dict) -> bool:
    captured = table_config.get("__exact_decimals__")
    if captured is None:
        return exact_decimals_enabled()
    return bool(captured)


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


INCREMENTAL_FINGERPRINT_MARKER = "incremental-2"


def fingerprint_marker(row: dict) -> object:
    if row.get("sync_strategy") == "incremental":
        return INCREMENTAL_FINGERPRINT_MARKER
    return True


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
