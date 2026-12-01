from __future__ import annotations

import types
import typing

import typer
from typer.main import get_command

from cli.main import app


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


_NON_FINITE = ("nan", "inf", "-inf")


def _probes(annotation) -> list[tuple[int | None, str]]:
    annotation = _without_optional(annotation)
    origin = typing.get_origin(annotation)
    if origin in (list, set, frozenset):
        annotation = _without_optional(typing.get_args(annotation)[0])
        origin = typing.get_origin(annotation)
    if annotation is float:
        return [(None, value) for value in _NON_FINITE]
    if origin is tuple:
        return [
            (index, value)
            for index, member in enumerate(typing.get_args(annotation))
            if _without_optional(member) is float
            for value in _NON_FINITE
        ]
    return []


def _accepts(param, command, slot: int | None, value: str) -> bool:
    context = command.context_class(command, info_name="agnes")
    converter = param.type if slot is None else param.type.types[slot]
    try:
        converter.convert(value, param, context)
    except typer.BadParameter:
        return False
    return True


def test_every_float_parameter_of_the_cli_refuses_nan_and_infinity_as_a_usage_error():
    checked, offenders = [], []
    for path, command in _command_tree(get_command(app)):
        callback = getattr(command, "callback", None)
        hints = typing.get_type_hints(callback) if callback is not None else {}
        for param in command.params:
            probes = _probes(hints.get(param.name))
            if not probes:
                continue
            name = f"agnes {' '.join(path)} {param.name}"
            checked.append(name)
            offenders += [
                f"{name}={value}" if slot is None else f"{name}[{slot}]={value}"
                for slot, value in probes
                if _accepts(param, command, slot, value)
            ]
    assert checked, "The walk over the CLI command tree found no float parameter, so it checked nothing."
    assert not offenders, (
        "A float parameter accepts a non-finite value, which reaches json.dumps or a timeout as an internal "
        "CLI error. Declare a scalar or repeated float with `parser=FiniteFloat(...)` from cli/lib/numbers.py; "
        "a tuple applies a parser to every slot, so check its float slot in the command instead: "
        + ", ".join(offenders)
    )
