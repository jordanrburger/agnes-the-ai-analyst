from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import Any

from src.facts.resolution import GENERIC_TOKENS

AUTOMATIC_GENERIC_TOKENS = GENERIC_TOKENS - {"group", "holding", "holdings"}

IDENTIFIER = "identifier"
ALIAS = "alias"
PERSON_NAME = "person_name"
IDENTITY_ROLES = frozenset({IDENTIFIER, ALIAS, PERSON_NAME})

NAME = "name"
IDENT = "ident"
PERSON = "person"
INITIAL_FORM = "person_initial"
INITIAL_INDEX = "person_initial_full"
WORDS = "words"
MERGE = "merge"

RULE_STRICT = "strict_name"
RULE_TYPE_WORD = "type_word"
RULE_IDENTIFIER = "identifier"
RULE_IDENTIFIER_SUFFIX = "identifier_suffix"
RULE_ALIAS = "stated_alias"
RULE_QUALIFIER = "qualifier_order"
RULE_WORD_ORDER = "word_order"
RULE_PERSON_ORDER = "person_name_order"
RULE_PERSON_INITIAL = "person_initial"
RULE_PERSON_INITIAL_AMBIGUOUS = "person_initial_ambiguous"
RULE_MERGE = "reviewed_merge"

_FOLDED_LETTERS = str.maketrans(
    {"ł": "l", "ø": "o", "đ": "d", "ð": "d", "ı": "i", "æ": "ae", "œ": "oe", "þ": "th", "ŧ": "t", "ħ": "h"}
)
_DROPPED_SYMBOLS = str.maketrans({"™": " ", "℠": " "})
_MARK_STRIPPED_SCRIPTS = ("LATIN", "GREEK")
_DENSE_SCRIPTS = ("CJK", "HIRAGANA", "KATAKANA", "HANGUL")
_DENSE_WEIGHT = 2
_MAX_QUALIFIER_TOKENS = 3
_MIN_ROTATED_WORDS = 3
_MIN_CORE_CHARS = 3
_AGNES_VENDOR = "agnes"


@dataclass(frozen=True)
class MatchKey:
    kind: str
    value: str
    rule: str
    automatic: bool = True


@dataclass(frozen=True)
class TypeIdentity:
    identifiers: frozenset[str] = frozenset()
    aliases: frozenset[str] = frozenset()
    person_names: frozenset[str] = frozenset()

    @property
    def empty(self) -> bool:
        return not (self.identifiers or self.aliases or self.person_names)


def _script_of(char: str) -> str:
    return unicodedata.name(char, "").split(" ", 1)[0]


def _fold(text: str, *, fold: bool = True) -> str:
    if not fold:
        return unicodedata.normalize("NFC", unicodedata.normalize("NFKD", text.translate(_DROPPED_SYMBOLS)).casefold())
    out: list[str] = []
    base_script = ""
    for char in unicodedata.normalize("NFKD", text.translate(_DROPPED_SYMBOLS)).casefold().translate(_FOLDED_LETTERS):
        if unicodedata.combining(char):
            if base_script in _MARK_STRIPPED_SCRIPTS:
                continue
        else:
            base_script = _script_of(char)
        out.append(char)
    return unicodedata.normalize("NFC", "".join(out))


def _is_word_char(char: str) -> bool:
    return char.isalnum() or unicodedata.category(char).startswith("M")


def tokens(text: Any, *, fold: bool = True) -> list[str]:
    folded = _fold(str(text or ""), fold=fold)
    return ["".join(group) for is_word, group in groupby(folded, _is_word_char) if is_word]


def _weight(word: str) -> int:
    return sum(_DENSE_WEIGHT if _script_of(c) in _DENSE_SCRIPTS else 1 for c in word)


def slug(text: Any) -> str:
    return "-".join(tokens(text))


def _core(words: Sequence[str], type_: str) -> tuple[str, ...]:
    kept = [t for t in words if t not in AUTOMATIC_GENERIC_TOKENS]
    type_words = tokens(type_.replace("_", " "))
    if type_words and len(kept) > len(type_words) and kept[-len(type_words) :] == type_words:
        kept = kept[: -len(type_words)]
    return tuple(kept or words)


def _core_value(words: Sequence[str], type_: str) -> str | None:
    core = _core(words, type_)
    if sum(_weight(t) for t in core) < _MIN_CORE_CHARS:
        return None
    return "-".join(core)


def _name_key(words: Sequence[str], type_: str, rule: str) -> MatchKey | None:
    value = _core_value(words, type_)
    return MatchKey(NAME, value, rule) if value else None


def _rotation_key(words: Sequence[str]) -> MatchKey | None:
    if len(words) < _MIN_ROTATED_WORDS or any(t.isdigit() for t in words):
        return None
    turns = (tuple(words[i:]) + tuple(words[:i]) for i in range(len(words)))
    return MatchKey(WORDS, "-".join(min(turns)), RULE_WORD_ORDER)


def _word_order_keys(words: Sequence[str], type_: str) -> list[MatchKey | None]:
    if _core_value(words, type_) is None:
        return []
    plain = tuple(t for t in words if t not in AUTOMATIC_GENERIC_TOKENS) or tuple(words)
    return [_rotation_key(_core(words, type_)), _rotation_key(plain)]


def _names_something(words: Sequence[str], attr: str, type_: str) -> bool:
    label = set(tokens(attr.replace("_", " "))) | set(tokens(type_.replace("_", " ")))
    return any(t not in label for t in words)


def _person_tokens(raw: Any) -> list[str]:
    text = str(raw or "").strip()
    if "," in text:
        last, _, first = text.partition(",")
        text = f"{first} {last}"
    return tokens(text)


def _person_keys(raw: Any) -> list[MatchKey]:
    words = _person_tokens(raw)
    if len(words) < 2:
        return []
    if any(_weight(t) > len(t) for t in words):
        return [MatchKey(PERSON, "-".join(words), RULE_PERSON_ORDER)]
    given, last = words[:-1], words[-1]
    initials = "-".join([*(t[0] for t in given), last])
    if len(given[0]) == 1:
        return [MatchKey(INITIAL_FORM, initials, RULE_PERSON_INITIAL)]
    return [
        MatchKey(PERSON, "-".join(words), RULE_PERSON_ORDER),
        MatchKey(INITIAL_INDEX, initials, RULE_PERSON_INITIAL),
    ]


def _values(attrs: Mapping[str, Any], names: Iterable[str]) -> list[Any]:
    out: list[Any] = []
    for name in sorted(names):
        value = attrs.get(name)
        if isinstance(value, list):
            out.extend(v for v in value if v not in (None, ""))
        elif value not in (None, ""):
            out.append(value)
    return out


def identifier_value(attr: str, words: Sequence[str]) -> str:
    return f"{attr}={'-'.join(words)}"


def identifier_values(attrs: Mapping[str, Any], attr: str) -> frozenset[str]:
    return frozenset("-".join(w) for w in (tokens(v, fold=False) for v in _values(attrs, [attr])) if w)


def held_identifier_values(attrs: Mapping[str, Any], names: Iterable[str]) -> dict[str, frozenset[str]]:
    held = {name: identifier_values(attrs, name) for name in names}
    return {name: values for name, values in held.items() if values}


def clashing_identifier(left: Mapping[str, frozenset[str]], right: Mapping[str, frozenset[str]]) -> str | None:
    return next((name for name, values in sorted(left.items()) if name in right and not values & right[name]), None)


def identifiers_clash(left: Mapping[str, frozenset[str]], right: Mapping[str, frozenset[str]]) -> bool:
    return clashing_identifier(left, right) is not None


def match_keys(
    natural_key: str,
    type_: str,
    attrs: Mapping[str, Any] | None,
    identity: TypeIdentity | None,
    *,
    word_order: bool = False,
) -> list[MatchKey]:
    _, sep, raw_slug = str(natural_key or "").partition(":")
    if not sep or not raw_slug:
        return []
    attrs = attrs or {}
    identity = identity or TypeIdentity()
    words = tokens(raw_slug)
    if not words:
        return []
    exact_words = tokens(raw_slug, fold=False)
    keys: list[MatchKey] = []

    def add(key: MatchKey | None) -> None:
        if key is not None and key not in keys:
            keys.append(key)

    plain = tuple(t for t in words if t not in AUTOMATIC_GENERIC_TOKENS) or tuple(words)
    core = _core(words, type_)
    add(_name_key(words, type_, RULE_TYPE_WORD if core != plain else RULE_STRICT))

    if identity.identifiers:
        only = next(iter(identity.identifiers)) if len(identity.identifiers) == 1 else ""
        add(MatchKey(IDENT, identifier_value(only, exact_words), RULE_IDENTIFIER))
        for attr in sorted(identity.identifiers):
            for value in _values(attrs, [attr]):
                value_words = tokens(value)
                if not value_words:
                    continue
                add(MatchKey(IDENT, identifier_value(attr, tokens(value, fold=False)), RULE_IDENTIFIER))
                stem = words[: -len(value_words)]
                if stem and words[-len(value_words) :] == value_words and _names_something(stem, attr, type_):
                    add(_name_key(stem, type_, RULE_IDENTIFIER_SUFFIX))

    for value in _values(attrs, identity.aliases):
        add(_name_key(tokens(value), type_, RULE_ALIAS))

    excluded = identity.identifiers | identity.aliases | identity.person_names | {"name"}
    for attr, value in sorted(attrs.items()):
        if attr in excluded or not isinstance(value, (str, int, float)) or isinstance(value, bool):
            continue
        value_words = tokens(value)
        if not value_words or len(value_words) > _MAX_QUALIFIER_TOKENS or len(words) <= len(value_words):
            continue
        if words[: len(value_words)] == value_words:
            add(_name_key(words[len(value_words) :] + value_words, type_, RULE_QUALIFIER))

    if word_order and not identity.person_names:
        for key in _word_order_keys(words, type_):
            add(key)

    if identity.person_names:
        named = _values(attrs, identity.person_names)
        for raw in named or [raw_slug.replace("-", " ")]:
            for key in _person_keys(raw):
                add(key)
    return keys


def _extension_payloads(node: Mapping[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ext in node.get("custom_extensions") or []:
        if not isinstance(ext, Mapping) or str(ext.get("vendor_name") or "").lower() != _AGNES_VENDOR:
            continue
        data = ext.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                continue
        if isinstance(data, Mapping):
            out.append(dict(data))
    return out


def identity_role(value: Any) -> str | None:
    if value is True:
        return IDENTIFIER
    if isinstance(value, str) and value.strip().lower() in IDENTITY_ROLES:
        return value.strip().lower()
    return None


def identity_from_models(models: Sequence[Mapping[str, Any]]) -> dict[str, TypeIdentity]:
    found: dict[str, dict[str, set[str]]] = {}
    for entry in models:
        model = entry.get("model") if isinstance(entry.get("model"), Mapping) else entry
        for dataset in (model or {}).get("datasets") or []:
            if not isinstance(dataset, Mapping) or not str(dataset.get("source") or "").startswith(
                "ontology_node_type:"
            ):
                continue
            type_name = str(dataset.get("name") or "")
            for field in dataset.get("fields") or []:
                if not isinstance(field, Mapping) or not field.get("name"):
                    continue
                for payload in _extension_payloads(field):
                    role = identity_role(payload.get("identity"))
                    if role:
                        found.setdefault(type_name, {}).setdefault(role, set()).add(str(field["name"]))
    return {
        type_name: TypeIdentity(
            identifiers=frozenset(roles.get(IDENTIFIER, ())),
            aliases=frozenset(roles.get(ALIAS, ())),
            person_names=frozenset(roles.get(PERSON_NAME, ())),
        )
        for type_name, roles in found.items()
    }


def identity_from_mapping(raw: Mapping[str, Mapping[str, Any]]) -> dict[str, TypeIdentity]:
    out: dict[str, TypeIdentity] = {}
    for type_name, attrs in raw.items():
        roles: dict[str, set[str]] = {}
        for attr, value in (attrs or {}).items():
            role = identity_role(value)
            if role:
                roles.setdefault(role, set()).add(str(attr))
        out[str(type_name)] = TypeIdentity(
            identifiers=frozenset(roles.get(IDENTIFIER, ())),
            aliases=frozenset(roles.get(ALIAS, ())),
            person_names=frozenset(roles.get(PERSON_NAME, ())),
        )
    return out
