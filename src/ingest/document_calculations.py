from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from src.ingest.exhaustive import MAX_WHERE_VALUES, ExhaustiveQuery, WhereValue

CalculationName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
_Revision = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ApprovedCalculationSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    calculation_id: CalculationName
    calculation_revision: _Revision
    where_values: Annotated[list[WhereValue], Field(min_length=1, max_length=MAX_WHERE_VALUES)] | None = None


class ApprovedCalculationQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    operation: Literal["list", "sum", "join"]
    table: CalculationName
    key: CalculationName
    field: CalculationName
    unit: Annotated[str, StringConstraints(min_length=1, max_length=32)] | None = None
    unit_field: CalculationName | None = None
    version_field: CalculationName | None = None
    join_table: CalculationName | None = None
    join_key: CalculationName | None = None
    join_field: CalculationName | None = None
    where_field: CalculationName | None = None

    def exact_query(self, where_values: tuple[str, ...] | None = None) -> ExhaustiveQuery:
        return ExhaustiveQuery(**self.model_dump(), where_values=where_values)
