from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import duckdb
import pyarrow as pa

logger = logging.getLogger(__name__)

INPUTS_NOT_LOCAL = "inputs_not_local"
INPUT_NAME_COLLISION = "input_name_collision"
ARROW_TYPES = {
    "VARCHAR": pa.string(),
    "BIGINT": pa.int64(),
    "DOUBLE": pa.float64(),
    "BOOLEAN": pa.bool_(),
    "DATE": pa.date32(),
    "TIMESTAMP": pa.timestamp("us"),
    "JSON": pa.json_(),
}


def arrow_type(column_type: str) -> pa.DataType:
    from src.artifacts.queries import decimal_type

    shape = decimal_type(column_type)
    return pa.decimal128(*shape) if shape is not None else ARROW_TYPES[column_type]


@dataclass(frozen=True)
class InputRelation:
    columns: tuple[tuple[str, str], ...]
    rows: tuple[tuple[Any, ...], ...]

    def arrow(self) -> pa.Table:
        return pa.table(
            {
                name: pa.array([row[position] for row in self.rows], type=arrow_type(column_type))
                for position, (name, column_type) in enumerate(self.columns)
            }
        )


def input_refusal(detail: Any) -> dict[str, Any] | None:
    if isinstance(detail, dict) and detail.get("error") in (INPUTS_NOT_LOCAL, INPUT_NAME_COLLISION):
        return detail
    return None


def names(inputs: Mapping[str, InputRelation] | None) -> frozenset[str]:
    return frozenset(name.lower() for name in inputs or ())


def register(conn: Any, inputs: Mapping[str, InputRelation]) -> list[str]:
    loaded: list[str] = []
    try:
        for name, relation in inputs.items():
            conn.register(name, relation.arrow())
            loaded.append(name)
    except BaseException:
        unregister(conn, loaded)
        raise
    return loaded


def unregister(conn: Any, loaded: Iterable[str]) -> None:
    for name in loaded:
        try:
            conn.unregister(name)
        except duckdb.Error:
            logger.warning("could not remove input relation %s from its connection", name, exc_info=True)
