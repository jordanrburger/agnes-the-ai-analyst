from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator

from src.workflows.dsl import MAX_EXPRESSION_DEPTH
from src.workflows.expressions import (
    REFERENCE_PATTERN,
    TOO_DEEP,
    ExpressionError,
    Reference,
    _tokens,
    parse_reference,
)
from src.workflows.shorthand import ShorthandError, compile_shorthand


class EvaluationError(ValueError):
    pass


_MISSING = object()


@dataclass
class Scope:
    bindings: Mapping[str, str] = field(default_factory=dict)
    run: Mapping[str, Any] = field(default_factory=dict)
    steps: dict[str, Any] = field(default_factory=dict)
    variables: dict[str, Any] = field(default_factory=dict)

    def child(self) -> Scope:
        return Scope(self.bindings, self.run, dict(self.steps), dict(self.variables))

    def lookup(self, ref: Reference) -> Any:
        if ref.root == "bindings":
            if not ref.path:
                return None
            return self.bindings.get(ref.path[0])
        if ref.root == "run":
            if not ref.path:
                return None
            return _walk(self.run.get(ref.path[0]), ref.path[1:])
        if ref.root in self.variables:
            return _walk(self.variables[ref.root], ref.path)
        if ref.root in self.steps:
            return _walk(self.steps[ref.root], ref.path)
        return None


def _walk(value: Any, path: tuple[str, ...]) -> Any:
    current = value
    for token in path:
        if isinstance(current, Mapping):
            current = current.get(token)
        elif isinstance(current, list) and token.isdigit():
            index = int(token)
            current = current[index] if index < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


TRUSTED_ROOTS = frozenset({"bindings", "run"})
UNTRUSTED_RUN_KEYS = frozenset({"input"})


def is_trusted(reference: Reference) -> bool:
    if reference.root not in TRUSTED_ROOTS:
        return False
    return not (reference.root == "run" and reference.path and reference.path[0] in UNTRUSTED_RUN_KEYS)


RESOLVED_LIMIT_CHARS = 8 * 1024 * 1024


class Expansion:
    def __init__(self, scope: Scope) -> None:
        self.scope = scope
        self.left = RESOLVED_LIMIT_CHARS
        self.texts: dict[str, str] = {}

    def spend(self, text: str) -> None:
        self.left -= len(text)
        if self.left < 0:
            raise EvaluationError(
                f"the references in this step expand to more than {RESOLVED_LIMIT_CHARS // (1024 * 1024)} MB of text"
            )

    def text(self, reference: str) -> str:
        found = self.texts.get(reference)
        if found is None:
            found = stringify(self.scope.lookup(parse_reference(reference)))
            self.texts[reference] = found
        self.spend(found)
        return found

    def value(self, reference: str) -> Any:
        found = self.scope.lookup(parse_reference(reference))
        if isinstance(found, str):
            self.spend(found)
            return found
        text = self.texts.get(reference)
        if text is None:
            text = self.texts[reference] = stringify(found)
        self.spend(text)
        return found


def resolve_untrusted(value: Any, scope: Scope, expansion: Expansion | None = None) -> tuple[Any, list[str]]:
    values: list[str] = []
    expansion = expansion or Expansion(scope)

    def place(match: re.Match[str]) -> str:
        reference = parse_reference(match.group(0))
        found = expansion.text(match.group(0))
        if is_trusted(reference):
            return found
        values.append(found)
        return f"[value {len(values)}]"

    def walk(item: Any) -> Any:
        if isinstance(item, str):
            return REFERENCE_PATTERN.sub(place, item)
        if isinstance(item, dict):
            return {key: walk(inner) for key, inner in item.items()}
        if isinstance(item, list):
            return [walk(inner) for inner in item]
        return item

    return walk(value), values


def resolve_template(text: str, scope: Scope) -> tuple[str, list[str]]:
    resolved, values = resolve_untrusted(text, scope)
    return resolved, values


def resolve(value: Any, scope: Scope, expansion: Expansion | None = None) -> Any:
    return _resolve(value, expansion or Expansion(scope))


def _resolve(value: Any, expansion: Expansion) -> Any:
    if isinstance(value, str):
        if REFERENCE_PATTERN.fullmatch(value) is not None:
            return expansion.value(value)
        return REFERENCE_PATTERN.sub(lambda m: expansion.text(m.group(0)), value)
    if isinstance(value, dict):
        return {k: _resolve(v, expansion) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, expansion) for v in value]
    return value


class _Evaluator:
    def __init__(self, tokens: list[tuple[str, Any]], scope: Scope):
        self.tokens = tokens
        self.scope = scope
        self.index = 0
        self.depth = 0

    def peek(self) -> tuple[str, Any] | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def take(self) -> tuple[str, Any]:
        token = self.peek()
        if token is None:
            raise EvaluationError("the expression ends too early")
        self.index += 1
        return token

    def at_op(self, *ops: str) -> bool:
        token = self.peek()
        return token is not None and token[0] == "op" and token[1] in ops

    def run(self) -> Any:
        value = self.disjunction()
        if self.peek() is not None:
            raise EvaluationError("the expression has leftover text")
        return value

    def disjunction(self) -> Any:
        value = self.conjunction()
        while self.at_op("||"):
            self.take()
            right = self.conjunction()
            value = bool(value) or bool(right)
        return value

    def conjunction(self) -> Any:
        value = self.negation()
        while self.at_op("&&"):
            self.take()
            right = self.negation()
            value = bool(value) and bool(right)
        return value

    def negation(self) -> Any:
        flips = 0
        while self.at_op("!"):
            self.take()
            flips += 1
        value = self.comparison()
        if flips == 0:
            return value
        return not bool(value) if flips % 2 else bool(value)

    def comparison(self) -> Any:
        left = self.operand()
        if not self.at_op("==", "!=", "<", "<=", ">", ">="):
            return left
        op = self.take()[1]
        right = self.operand()
        return compare(op, left, right)

    def operand(self) -> Any:
        kind, value = self.take()
        if kind == "ref":
            return self.scope.lookup(value)
        if kind == "lit":
            return value
        if kind == "op" and value == "(":
            self.depth += 1
            if self.depth > MAX_EXPRESSION_DEPTH:
                raise EvaluationError(TOO_DEEP)
            inner = self.disjunction()
            if self.take() != ("op", ")"):
                raise EvaluationError("a parenthesis is not closed")
            self.depth -= 1
            return inner
        raise EvaluationError(f"unexpected {value!r}")


def compare(op: str, left: Any, right: Any) -> bool:
    if op == "==":
        return _same(left, right)
    if op == "!=":
        return not _same(left, right)
    numeric = (
        isinstance(left, (int, float))
        and isinstance(right, (int, float))
        and not isinstance(left, bool)
        and not isinstance(right, bool)
    )
    both_text = isinstance(left, str) and isinstance(right, str)
    if not (numeric or both_text):
        return False
    if op == "<":
        return left < right
    if op == "<=":
        return left <= right
    if op == ">":
        return left > right
    return left >= right


def _same(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    return left == right


def evaluate(expression: Any, scope: Scope) -> Any:
    if isinstance(expression, bool):
        return expression
    if not isinstance(expression, str):
        raise EvaluationError("an expression is a string or a boolean")
    try:
        tokens = _tokens(expression)
    except ExpressionError as exc:
        raise EvaluationError(str(exc)) from exc
    return _Evaluator(tokens, scope).run()


def truthy(expression: Any, scope: Scope) -> bool:
    return bool(evaluate(expression, scope))


def evaluates(expression: Any) -> bool:
    if isinstance(expression, bool):
        return True
    if not isinstance(expression, str):
        return False
    try:
        tokens = _tokens(expression)
        _Evaluator(tokens, Scope()).run()
    except (ExpressionError, EvaluationError):
        return False
    return True


MAX_STORED_BYTES = 1_048_576
NUL = "\x00"


def reject_unstorable(value: Any, path: str = "$") -> str | None:
    problem = _unstorable(value, path)
    if problem is None and path == "$":
        try:
            size = len(json.dumps(value, ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError):
            return f"{path} cannot be stored as JSON text"
        if size > MAX_STORED_BYTES:
            return f"{path} is {size} bytes, more than the {MAX_STORED_BYTES} bytes a step can store"
    return problem


def _unstorable(value: Any, path: str) -> str | None:
    if isinstance(value, float) and not math.isfinite(value):
        return f"{path} is not a finite number"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"{path} is binary"
    if isinstance(value, str) and NUL in value:
        return f"{path} contains a NUL character"
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                return f"{path} has a key that is not text"
            if NUL in key:
                return f"{path} has a key with a NUL character"
            problem = _unstorable(item, f"{path}.{key}")
            if problem:
                return problem
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            problem = _unstorable(item, f"{path}[{index}]")
            if problem:
                return problem
    elif value is not None and not isinstance(value, (str, int, float, bool)):
        return f"{path} is a {type(value).__name__}, not JSON"
    return None


def output_problems(shorthand: Any, output: Any) -> list[str]:
    try:
        schema = compile_shorthand(shorthand)
    except ShorthandError as exc:
        return [f"the output schema is not valid: {exc}"]
    validator = Draft202012Validator(schema)
    return [
        f"{'.'.join(str(p) for p in error.absolute_path) or '$'}: {error.message}"
        for error in sorted(validator.iter_errors(output), key=lambda e: list(e.absolute_path))
    ][:10]


def json_schema_problems(schema: Mapping[str, Any], output: Any) -> list[str]:
    validator = Draft202012Validator(dict(schema))
    return [
        f"{'.'.join(str(p) for p in error.absolute_path) or '$'}: {error.message}"
        for error in sorted(validator.iter_errors(output), key=lambda e: list(e.absolute_path))
    ][:10]
