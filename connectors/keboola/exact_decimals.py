"""Exact-decimal policy for Keboola NUMBER / NUMERIC / DECIMAL columns.

Behind the ``keboola_exact_decimals`` rollout switch (issue 5723). A column
whose winning metadata provider declares a valid ``KBC.datatype.length``
becomes ``decimal128(p, s)``; everything else keeps its legacy mapping.
"""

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
    """Return ``(decimal128 type, None)`` or ``(None, reason)`` for an unusable length."""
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
