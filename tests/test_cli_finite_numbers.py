from __future__ import annotations

import types
import typing

import typer
from typer.main import get_command

from cli.main import app

_NON_FINITE = ("nan", "inf", "-inf")


def _command_tree(command, path=()):
    yield list(path), command
    if hasattr(command, "list_commands"):
        context = command.context_class(command, info_name="agnes")
        for name in command.list_commands(context):
            child = command.get_command(context, name)
            if child is not None:
                yield from _command_tree(child, (*path, name))


def _without_optional(annotation):
    if typing.get_origin(annotation) in (typing.Union, types.UnionType):
        members = [arg for arg in typing.get_args(annotation) if arg is not type(None)]
        if len(members) == 1:
            return members[0]
    return annotation


def _float_kind(annotation) -> str | None:
    annotation = _without_optional(annotation)
    if typing.get_origin(annotation) in (list, set, frozenset):
        annotation = _without_optional(typing.get_args(annotation)[0])
    if annotation is float:
        return "scalar"
    if typing.get_origin(annotation) is tuple and float in map(_without_optional, typing.get_args(annotation)):
        return "tuple"
    return None


def _is_float_type(param_type) -> bool:
    if getattr(param_type, "func", None) is float:
        return True
    return any(cls.__name__ == "FloatParamType" for cls in type(param_type).__mro__)


def _resolved_kind(param) -> str | None:
    if any(_is_float_type(member) for member in getattr(param.type, "types", ())):
        return "tuple"
    return "scalar" if _is_float_type(param.type) else None


def _accepts(param, command, value: str) -> bool:
    try:
        param.type.convert(value, param, command.context_class(command, info_name="agnes"))
    except typer.BadParameter:
        return False
    return True


def test_every_float_parameter_of_the_cli_refuses_nan_and_infinity_as_a_usage_error():
    checked, offenders = [], []
    for path, command in _command_tree(get_command(app)):
        callback = getattr(command, "callback", None)
        hints = typing.get_type_hints(callback) if callback is not None else {}
        for param in command.params:
            kind = _float_kind(hints.get(param.name)) or _resolved_kind(param)
            if kind is None:
                continue
            name = f"agnes {' '.join(path)} {param.name}"
            checked.append(name)
            if kind == "tuple":
                offenders.append(f"{name} (a tuple with a float slot)")
            else:
                offenders += [f"{name}={value}" for value in _NON_FINITE if _accepts(param, command, value)]
    assert checked, "The walk over the CLI command tree found no float parameter, so it checked nothing."
    assert not offenders, (
        "A float parameter accepts a non-finite value, which reaches json.dumps or a timeout as an internal "
        "CLI error. Declare it with `parser=FiniteFloat(...)` from cli/lib/numbers.py. A tuple cannot use it "
        "(Typer applies a parser to every slot), so split a tuple with a float slot into separate options: "
        + ", ".join(offenders)
    )
