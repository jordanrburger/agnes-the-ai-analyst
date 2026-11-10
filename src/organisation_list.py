from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from src.facts.resolution import GENERIC_TOKENS, LEGAL_FORM_TOKENS

logger = logging.getLogger(__name__)

ORGANISATION = "organisation"
MENTIONS = "mentions"
MAX_LIST_ROWS = 50_000
MIN_CORE_CHARS = 4
DEFAULT_ID_COLUMN = "id"
DEFAULT_NAME_COLUMN = "name"
_WORD = re.compile(r"[^\W_]+")
_JOINS_A_NAME = re.compile(r"[ \t]+|[ \t]*[&+][ \t]*|-")
_INNER_CAPITAL = re.compile(r"[a-z\d][A-Z]")
_SPELLED_SRO = re.compile(r"(?<![^\W_])(?:spol\.?[ \t]*)?s(?:\.[ \t]?|[ \t]+)r\.[ \t]?o(?![^\W_])\.?", re.IGNORECASE)
_DOTTED_LETTERS = re.compile(r"(?<![^\W_])[^\W\d_](?:\.[ \t]?[^\W\d_])+(?![^\W_])\.?")


class OrganisationListUnreadable(RuntimeError):
    pass


class CallerCannotReadOrganisationList(PermissionError):
    pass


@dataclass(frozen=True)
class ListConfig:
    table: str
    id_column: str
    name_column: str


def organisations_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("graph_record_organisations"))


def list_config() -> ListConfig | None:
    from app.instance_config import get_value

    table = str(get_value("graph", "organisation_list_table", default="") or "").strip()
    if not table:
        return None
    return ListConfig(
        table=table,
        id_column=str(get_value("graph", "organisation_list_id_column", default="") or DEFAULT_ID_COLUMN).strip(),
        name_column=str(get_value("graph", "organisation_list_name_column", default="") or DEFAULT_NAME_COLUMN).strip(),
    )


def list_table_refusal(table_id: str, row: dict[str, Any] | None) -> str | None:
    from connectors.internal.access import is_internal_table

    if is_internal_table(table_id) or (row is not None and row.get("source_type") == "internal"):
        return "internal_table"
    if row is None:
        return "not_registered"
    if row.get("access_policy_sql"):
        return "access_policy_attached"
    return None


def _registry_row(table_id: str) -> dict[str, Any] | None:
    from src.repositories import table_registry_repo

    return table_registry_repo().get(table_id)


def usable_list() -> ListConfig | None:
    config = list_config()
    if config is None or not organisations_enabled():
        return None
    if list_table_refusal(config.table, _registry_row(config.table)) is not None:
        return None
    return config


def may_read_table(principal: Any, table: str) -> bool:
    from src.rbac import get_accessible_tables

    tables = get_accessible_tables(principal)
    return tables is None or table in tables


def list_readable_by(principal: Any) -> bool:
    config = usable_list()
    return config is not None and may_read_table(principal, config.table)


def list_rows(config: ListConfig) -> list[tuple[str, str]]:
    from src.access_policy import policied_relation
    from src.db import get_analytics_db_readonly
    from src.sql_ident import quote_ident

    refusal = list_table_refusal(config.table, _registry_row(config.table))
    if refusal is not None:
        raise OrganisationListUnreadable(refusal)
    relation = policied_relation(config.table, None)
    if relation.policied:
        raise OrganisationListUnreadable("access_policy_attached")
    query = (
        f"SELECT CAST({quote_ident(config.id_column)} AS VARCHAR), CAST({quote_ident(config.name_column)} AS VARCHAR) "
        f"FROM ({relation.relation_sql}) AS organisation_list LIMIT {MAX_LIST_ROWS + 1}"
    )
    conn = get_analytics_db_readonly()
    try:
        rows = conn.execute(query, relation.params).fetchall()
    finally:
        conn.close()
    if len(rows) > MAX_LIST_ROWS:
        raise OrganisationListUnreadable(f"more than {MAX_LIST_ROWS} rows")
    return [(str(row_id).strip(), str(name or "").strip()) for row_id, name in rows if row_id is not None]


def tokens_of(text: str) -> tuple[str, ...]:
    return tuple(word.casefold() for word in _WORD.findall(text))


def _letters_of(form: str) -> str:
    return "".join(_WORD.findall(form)).casefold()


def _is_dotted_legal_form(form: str) -> bool:
    return _letters_of(form) in LEGAL_FORM_TOKENS


def _dotted_form_end(text: str, start: int) -> int | None:
    spelled = _SPELLED_SRO.match(text, start)
    if spelled is not None:
        return spelled.end()
    dotted = _DOTTED_LETTERS.match(text, start)
    return dotted.end() if dotted is not None and _is_dotted_legal_form(dotted.group()) else None


def _joined_form(match: re.Match[str]) -> str:
    return _letters_of(match.group()) if _is_dotted_legal_form(match.group()) else match.group()


def core_of(name: str) -> tuple[str, ...]:
    undotted = _DOTTED_LETTERS.sub(_joined_form, _SPELLED_SRO.sub("sro", name))
    tokens = tokens_of(undotted)
    core = tuple(t for t in tokens if t not in GENERIC_TOKENS)
    return core or tokens


def _starts_lower(text: str) -> bool:
    return text[:1].islower()


def _name_shaped(word: str) -> bool:
    return bool(_INNER_CAPITAL.search(word))


@dataclass
class _Word:
    token: str
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class Ambiguity:
    core: tuple[str, ...]
    name: str
    row_ids: tuple[str, ...]


@dataclass
class OrganisationIndex:
    rows: dict[tuple[str, ...], set[str]] = field(default_factory=dict)
    names: dict[tuple[str, ...], str] = field(default_factory=dict)
    lower_ok: set[tuple[str, ...]] = field(default_factory=set)
    capitals: dict[tuple[str, ...], tuple[bool, ...]] = field(default_factory=dict)
    by_first: dict[str, list[tuple[str, ...]]] = field(default_factory=dict)
    too_short: int = 0

    @classmethod
    def from_rows(cls, rows: Iterable[tuple[str, str]]) -> OrganisationIndex:
        index = cls()
        for row_id, name in rows:
            index.add(row_id, name)
        return index

    def add(self, row_id: str, name: str) -> None:
        core = core_of(name)
        if sum(len(t) for t in core) < MIN_CORE_CHARS:
            self.too_short += 1
            return
        if core not in self.rows:
            self.rows[core] = set()
            self.names[core] = name
            self.capitals[core] = tuple(word[:1].isupper() for word in _WORD.findall(name) if word.casefold() in core)
            self.by_first.setdefault(core[0], []).append(core)
            self.by_first[core[0]].sort(key=len, reverse=True)
        self.rows[core].add(row_id)
        if _starts_lower(name):
            self.lower_ok.add(core)

    def ambiguity(self, core: tuple[str, ...]) -> Ambiguity:
        return Ambiguity(core, self.names[core], tuple(sorted(self.rows[core])))

    def _resolve(self, core: tuple[str, ...], linked: set[str], ambiguous: set[tuple[str, ...]]) -> None:
        ids = self.rows.get(core)
        if not ids:
            return
        if len(ids) == 1:
            linked.update(ids)
        else:
            ambiguous.add(core)

    def in_entities(self, entities: Iterable[object]) -> tuple[set[str], set[tuple[str, ...]]]:
        linked: set[str] = set()
        ambiguous: set[tuple[str, ...]] = set()
        for entity in entities:
            name = str(entity or "").strip()
            if name:
                self._resolve(core_of(name), linked, ambiguous)
        return linked, ambiguous

    def in_text(self, text: str) -> tuple[set[str], set[tuple[str, ...]]]:
        linked: set[str] = set()
        ambiguous: set[tuple[str, ...]] = set()
        if not self.rows:
            return linked, ambiguous
        words = [_Word(m.group().casefold(), m.start(), m.end(), m.group()) for m in _WORD.finditer(text)]
        tokens = [w.token for w in words]
        i = 0
        while i < len(words):
            match = self._match_at(text, words, tokens, i)
            if match is None:
                i += 1
                continue
            core, i = match
            self._resolve(core, linked, ambiguous)
        return linked, ambiguous

    def _match_at(self, text: str, words: list[_Word], tokens: list[str], i: int) -> tuple[tuple[str, ...], int] | None:
        for core in self.by_first.get(tokens[i], ()):
            j = i + len(core)
            if tuple(tokens[i:j]) != core or not self._joined(text, words, i, j):
                continue
            if core not in self.lower_ok and not self._capitalised_as_named(core, words[i : i + len(core)]):
                continue
            while j < len(words) and (after := self._after_legal_form(text, words, j)) is not None:
                j = after
            if len(core) == 1 and j == i + 1 and not _name_shaped(words[i].text):
                continue
            if self._continues(text, words, i - 1, i) or self._continues(text, words, j, j - 1):
                continue
            return core, j
        return None

    def _capitalised_as_named(self, core: tuple[str, ...], matched: list[_Word]) -> bool:
        wanted = self.capitals.get(core, ())
        return all(not upper or word.text[:1].isupper() for upper, word in zip(wanted, matched))

    def _after_legal_form(self, text: str, words: list[_Word], j: int) -> int | None:
        if not self._adjacent(text, words, j):
            return None
        word = words[j]
        form_end = _dotted_form_end(text, word.start)
        if form_end is not None:
            return next((k for k in range(j + 1, len(words)) if words[k].start >= form_end), len(words))
        return j + 1 if word.token in LEGAL_FORM_TOKENS and word.text[:1].isupper() else None

    @staticmethod
    def _gap(text: str, words: list[_Word], left: int, right: int) -> str:
        return text[words[left].end : words[right].start]

    def _adjacent(self, text: str, words: list[_Word], j: int) -> bool:
        return bool(
            _JOINS_A_NAME.fullmatch(self._gap(text, words, j - 1, j)) or self._gap(text, words, j - 1, j) == ", "
        )

    def _joined(self, text: str, words: list[_Word], i: int, j: int) -> bool:
        return all(_JOINS_A_NAME.fullmatch(self._gap(text, words, k - 1, k)) for k in range(i + 1, j))

    def _continues(self, text: str, words: list[_Word], neighbour: int, edge: int) -> bool:
        if neighbour < 0 or neighbour >= len(words):
            return False
        left, right = sorted((neighbour, edge))
        if not _JOINS_A_NAME.fullmatch(self._gap(text, words, left, right)):
            return False
        word = words[neighbour].text
        return word[:1].isupper() or word[:1].isdigit()


def load_index() -> OrganisationIndex | None:
    config = usable_list()
    if config is None:
        return None
    return OrganisationIndex.from_rows(list_rows(config))
