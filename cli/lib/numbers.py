from __future__ import annotations

import json
import math

import typer


class FiniteFloat:
    def __init__(self, *, minimum: float | None = None, maximum: float | None = None) -> None:
        self.__name__ = "float" if minimum is None and maximum is None else "float range"
        self.minimum = minimum
        self.maximum = maximum

    def __call__(self, value: str | float) -> float:
        try:
            number = float(value)
        except ValueError:
            raise typer.BadParameter(f"{value!r} is not a number.") from None
        if not math.isfinite(number):
            raise typer.BadParameter(f"{value} is not a finite number.")
        if self.minimum is not None and number < self.minimum:
            raise typer.BadParameter(f"{value} is less than the minimum {self.minimum:g}.")
        if self.maximum is not None and number > self.maximum:
            raise typer.BadParameter(f"{value} is more than the maximum {self.maximum:g}.")
        return number


def require_finite(number: float, text: str, hint: str) -> float:
    if not math.isfinite(number):
        raise typer.BadParameter(f"{text!r} is not a finite number.", param_hint=hint)
    return number


class NonFiniteJSONNumber(ValueError):
    pass


def _refuse_constant(name: str) -> float:
    raise NonFiniteJSONNumber(f"{name} is not a finite number")


def _finite_json_float(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise NonFiniteJSONNumber(f"{text} is not a finite number")
    return number


def loads_finite_json(text: str):
    return json.loads(text, parse_constant=_refuse_constant, parse_float=_finite_json_float)
