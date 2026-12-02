from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from src.workflows.dsl import MAX_EXPRESSION_CHARS, MAX_EXPRESSION_DEPTH

REFERENCE_PATTERN = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)((?:\.[A-Za-z0-9_\-]+|\[\d+\])*)")

_TOKEN = re.compile(
    r"""\s*(?:
    (?P<ref>\$[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_\-]+|\[\d+\])*)
    |(?P<num>-?\d+(?:\.\d+)?)
    |(?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
    |(?P<op>==|!=|<=|>=|&&|\|\||<|>|!|\(|\))
    |(?P<word>[A-Za-z_][A-Za-z0-9_]*)
    )""",
    re.VERBOSE,
)

_WORD_OPERATORS = {"and": "&&", "or": "||", "not": "!"}
_LITERAL_WORDS = {"true": True, "false": False, "null": None}
TOO_DEEP = f"the expression nests more than {MAX_EXPRESSION_DEPTH} parentheses deep"


class ExpressionError(ValueError):
    pass


@dataclass(frozen=True)
class Reference:
    root: str
    path: tuple[str, ...]
    text: str


def parse_reference(text: str) -> Reference:
    match = REFERENCE_PATTERN.fullmatch(text)
    if match is None:
        raise ExpressionError(f"{text!r} is not a reference")
    path = tuple(p for p in re.split(r"\.|\[|\]", match.group(2)) if p)
    return Reference(match.group(1), path, text)


def references_in(value: Any) -> list[Reference]:
    found: list[Reference] = []
    _collect(value, found)
    return found


def _collect(value: Any, found: list[Reference]) -> None:
    if isinstance(value, str):
        for match in REFERENCE_PATTERN.finditer(value):
            found.append(parse_reference(match.group(0)))
    elif isinstance(value, dict):
        for item in value.values():
            _collect(item, found)
    elif isinstance(value, list):
        for item in value:
            _collect(item, found)


def _tokens(text: str) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    position = 0
    text = text.rstrip()
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None or match.end() == position:
            raise ExpressionError(f"unexpected character at position {position}: {text[position : position + 12]!r}")
        position = match.end()
        kind = match.lastgroup
        raw = match.group(kind) if kind else ""
        if kind == "ref":
            out.append(("ref", parse_reference(raw)))
        elif kind == "num":
            out.append(("lit", float(raw) if "." in raw else int(raw)))
        elif kind == "str":
            out.append(("lit", raw[1:-1].replace("\\" + raw[0], raw[0]).replace("\\\\", "\\")))
        elif kind == "op":
            out.append(("op", raw))
        else:
            if raw in _WORD_OPERATORS:
                out.append(("op", _WORD_OPERATORS[raw]))
            elif raw in _LITERAL_WORDS:
                out.append(("lit", _LITERAL_WORDS[raw]))
            else:
                raise ExpressionError(f"unknown word {raw!r}; references start with $")
    return out


class _Parser:
    def __init__(self, tokens: list[tuple[str, Any]]):
        self.tokens = tokens
        self.index = 0
        self.refs: list[Reference] = []

    def peek(self) -> tuple[str, Any] | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def take(self) -> tuple[str, Any]:
        token = self.peek()
        if token is None:
            raise ExpressionError("the expression ends too early")
        self.index += 1
        return token

    def at_op(self, *ops: str) -> bool:
        token = self.peek()
        return token is not None and token[0] == "op" and token[1] in ops

    def parse(self) -> None:
        self.disjunction(0)
        leftover = self.peek()
        if leftover is not None:
            raise ExpressionError(f"unexpected {leftover[1]!r}")

    def disjunction(self, depth: int) -> None:
        self.conjunction(depth)
        while self.at_op("||"):
            self.take()
            self.conjunction(depth)

    def conjunction(self, depth: int) -> None:
        self.negation(depth)
        while self.at_op("&&"):
            self.take()
            self.negation(depth)

    def negation(self, depth: int) -> None:
        while self.at_op("!"):
            self.take()
        self.comparison(depth)

    def comparison(self, depth: int) -> None:
        self.operand(depth)
        if self.at_op("==", "!=", "<", "<=", ">", ">="):
            self.take()
            self.operand(depth)

    def operand(self, depth: int) -> None:
        if depth > MAX_EXPRESSION_DEPTH:
            raise ExpressionError(TOO_DEEP)
        kind, value = self.take()
        if kind == "ref":
            self.refs.append(value)
            return
        if kind == "lit":
            return
        if kind == "op" and value == "(":
            self.disjunction(depth + 1)
            closing = self.take()
            if closing != ("op", ")"):
                raise ExpressionError("a parenthesis is not closed")
            return
        raise ExpressionError(f"unexpected {value!r}")


def nests_too_deeply(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        tokens = _tokens(value)
    except ExpressionError:
        return False
    depth = 0
    for kind, token in tokens:
        if kind == "op" and token == "(":
            depth += 1
            if depth > MAX_EXPRESSION_DEPTH:
                return True
        elif kind == "op" and token == ")":
            depth -= 1
    return False


def parse_expression(value: Any, max_chars: int | None = MAX_EXPRESSION_CHARS) -> list[Reference]:
    if isinstance(value, bool):
        return []
    if not isinstance(value, str):
        raise ExpressionError("an expression is a string")
    if max_chars is not None and len(value) > max_chars:
        raise ExpressionError(f"an expression is at most {MAX_EXPRESSION_CHARS} characters")
    parser = _Parser(_tokens(value))
    parser.parse()
    return parser.refs
