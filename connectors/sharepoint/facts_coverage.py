from __future__ import annotations

import bisect
import hashlib
import logging
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from connectors.sharepoint.facts_extraction import _DocResult, _Report, _Work

logger = logging.getLogger(__name__)
SWITCH = "extraction_facts_coverage_manifest"

FLAG_KINDS = ("table_row", "amount", "id", "person")
IDENTITY_ATTRS = frozenset({"id", "name", "title", "label"})
_SEPARATOR_CELL = re.compile(r":?-{2,}:?")
_SENTENCE_END = re.compile(r"[.!?](?=\s+[A-Z\"'(\[])")
_ABBREVIATION = re.compile(r"(?:^|\s)(?:[A-Z]|Inc|Ltd|Co|Corp|Mr|Mrs|Ms|Dr|No|St|vs|approx|e\.g|i\.e)$")
_PERSON = re.compile(r"(?<![\w.])(?:[A-Z]\.\s?[A-Z][a-z]+|[A-Z][a-z]+ [A-Z]\.)(?![\w])")
_PERSON_INVERTED = re.compile(r"(?<![\w.])([A-Z][a-z]+), ([A-Z][a-z]+)(?![\w])")
_ID = re.compile(r"(?<![\w-])[A-Z]{1,6}(?:-[A-Z0-9]+)*-\d{2,}[A-Z0-9-]*(?![\w-])")
_AMOUNT = re.compile(
    r"(?:(?:USD|EUR|GBP|CHF)\s?|(?<![A-Za-z$!])[$€£])\d[\d,]*(?:\.\d+)?\s?(?:k|K|m|M|bn|million|thousand)?(?![\w])"
    r"|\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|CHF)(?![\w])"
    r"|\d+(?:\.\d+)?\s?%"
    r"|\d+(?:\.\d+)?\s?out of\s?\d+"
    r"|\d[\d,]*(?:\.\d+)?\s?(?:kg|g|km|cm|mm|hours|days|weeks|months|years|people|employees|staff|units)(?![\w])"
)
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_DATE = re.compile(
    rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b(?:{_MONTHS})\s+\d{{1,2}},\s+\d{{4}}\b|\b\d{{1,2}}\s+(?:{_MONTHS})\s+\d{{4}}\b"
    r"|\bFY\s?\d{2,4}\b|\b[Ff]iscal(?: year)?\s+\d{4}\b"
)
_NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(thousand|million|k|m)?(?![\w])")
_SCALE = {"k": 1_000.0, "thousand": 1_000.0, "m": 1_000_000.0, "million": 1_000_000.0}
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_EMPTY_CELL = re.compile(r"(?i)(?:nan|none|null|n/?a|nat|-+|\\?\*)?")
EXPORT_MIN_ROWS = 20
EXPORT_DATA_SHARE = 0.5
_EXTRA_TRANSLITERATION = str.maketrans({"ř": "r", "Ř": "R", "ě": "e", "Ě": "E", "ů": "u", "Ů": "U"})


@dataclass(frozen=True)
class Unit:
    kind: str
    start: int
    end: int
    table: int | None = None
    cells: tuple[str, ...] = ()


@dataclass
class _Claim:
    slugs: frozenset[str]
    words: str
    numbers: tuple[float, ...]
    quotes: tuple[str, ...]
    is_fact: bool
    names: frozenset[str] = frozenset()
    spans: list[tuple[int, int]] = field(default_factory=list)


def normalise_text(text: Any) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


def slugify(name: str) -> str:
    folded = unicodedata.normalize("NFKD", name.translate(_EXTRA_TRANSLITERATION))
    lowered = "".join(c for c in folded if not unicodedata.combining(c)).lower().replace("&", "and")
    slug = re.sub(r"-{2,}", "-", _NON_ALNUM.sub("-", lowered).strip("-"))
    return slug or "x"


def numbers_in(text: str) -> list[float]:
    return [float(digits.replace(",", "")) * _SCALE.get(scale, 1.0) for digits, scale in _NUMBER.findall(text)]


def _sentences(body: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    for match in _SENTENCE_END.finditer(body):
        if _ABBREVIATION.search(body[start : match.start()]):
            continue
        spans.append((start, match.end()))
        start = match.end()
    spans.append((start, len(body)))
    out = []
    for begin, end in spans:
        while begin < end and body[begin].isspace():
            begin += 1
        if begin < end:
            out.append((begin, end))
    return out


def segment(text: str) -> list[Unit]:
    units: list[Unit] = []
    table = -1
    in_table = False
    position = 0
    for line in text.splitlines(keepends=True):
        start = position
        position += len(line)
        body = line.rstrip("\r\n")
        stripped = body.strip()
        if not stripped:
            in_table = False
            continue
        if stripped.startswith("#"):
            in_table = False
            units.append(Unit("heading", start, start + len(body)))
            continue
        if stripped.startswith("|"):
            cells = tuple(cell.strip() for cell in stripped.strip("|").split("|"))
            if all(_SEPARATOR_CELL.fullmatch(cell) for cell in cells if cell):
                continue
            if not in_table:
                table += 1
                in_table = True
                units.append(Unit("header", start, start + len(body), table, cells))
                continue
            units.append(Unit("row", start, start + len(body), table, cells))
            continue
        in_table = False
        units.extend(Unit("sentence", start + b, start + e) for b, e in _sentences(body))
    return units


def _slug(entity_id: Any) -> str:
    return str(entity_id or "").split(":", 1)[-1]


def _numbers(values: Iterable[Any]) -> tuple[float, ...]:
    out: list[float] = []
    for value in values:
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            out.append(float(value))
        else:
            out.extend(numbers_in(normalise_text(str(value))))
    return tuple(out)


def _claim(kind: str, raw: Mapping[str, Any]) -> _Claim:
    attrs = raw.get("attrs") or {}
    ids = [raw.get("id")] if kind == "node" else [raw.get("src"), raw.get("dst")]
    values = [v for v in attrs.values() if v not in (None, "", [], {})]
    slugs = {_slug(i) for i in ids if i} | {slugify(str(v)) for v in values}
    words = " ".join([*(_slug(i).replace("-", " ") for i in ids if i), *(normalise_text(str(v)) for v in values)])
    quotes = tuple(str(e.get("quote") or "") for e in raw.get("evidence") or [] if isinstance(e, Mapping))
    is_fact = kind == "edge" or any(a not in IDENTITY_ATTRS for a in attrs if attrs[a] not in (None, "", [], {}))
    names: set[str] = set()
    if kind == "node":
        names = {_slug(raw.get("id"))} | {slugify(str(attrs[a])) for a in IDENTITY_ATTRS if attrs.get(a)}
    return _Claim(
        frozenset(s for s in slugs if s and s != "x"),
        words,
        _numbers(values),
        quotes,
        is_fact,
        frozenset(n for n in names if n and n != "x"),
    )


def _quote_spans(text: str, quote: str) -> list[tuple[int, int]]:
    trimmed = quote.strip().lstrip("|#> ").strip()
    if len(trimmed) < 3:
        return []
    found = [(m.start(), m.end()) for m in re.finditer(re.escape(trimmed), text)]
    if found:
        return found
    flexible = r"\s+".join(re.escape(token) for token in trimmed.split())
    return [(m.start(), m.end()) for m in re.finditer(flexible, text, flags=re.IGNORECASE)]


def _overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _cell_named(cell: str, claim: _Claim) -> bool:
    slug = slugify(cell)
    if slug and slug != "x" and len(slug) >= 2:
        for name in claim.slugs:
            if slug == name or (len(name) >= 3 and (name in slug or slug in name)):
                return True
    return any(abs(n - c) < 1e-6 for n in numbers_in(normalise_text(cell)) for c in claim.numbers)


def _ties(row: Unit, claim: _Claim) -> bool:
    cells = [cell for cell in row.cells if cell]
    if not cells:
        return True
    return sum(1 for cell in cells if _cell_named(cell, claim)) >= min(2, len(cells))


def _covered(
    token: str, kind: str, kept_text: str, value_text: str, slugs: frozenset[str], numbers: Sequence[float]
) -> bool:
    norm = normalise_text(token)
    if slugify(token) in slugs:
        return True
    if kind in ("amount", "id"):
        if norm and norm in value_text:
            return True
        values = numbers_in(norm) if kind == "amount" else []
        return bool(values) and all(any(abs(v - n) < 1e-6 for n in numbers) for v in values)
    return bool(norm) and norm in kept_text


def _tokens(body: str, name_words: frozenset[str] = frozenset()) -> list[tuple[str, str, int, int]]:
    tokens = [("id", m.group(0), m.start(), m.end()) for m in _ID.finditer(body)]
    tokens += [("amount", m.group(0), m.start(), m.end()) for m in _AMOUNT.finditer(body)]
    dates = [(m.start(), m.end()) for m in _DATE.finditer(body)]
    taken = [(s, e) for _, _, s, e in tokens] + dates
    people = [m for m in _PERSON.finditer(body)]
    people += [m for m in _PERSON_INVERTED.finditer(body) if {slugify(m.group(1)), slugify(m.group(2))} & name_words]
    tokens += [
        ("person", m.group(0), m.start(), m.end())
        for m in sorted(people, key=lambda m: m.start())
        if not any(_overlaps((m.start(), m.end()), t) for t in taken)
    ]
    return tokens


def _empty_row(row: Unit) -> bool:
    return all(_EMPTY_CELL.fullmatch(cell.strip()) for cell in row.cells)


def _numeric(cell: str) -> bool:
    stripped = cell.strip().replace(",", "").replace("$", "").replace("%", "")
    return bool(stripped) and bool(re.fullmatch(r"[-+(]?\d[\d.]*\)?", stripped))


def export_tables(units: Sequence[Unit]) -> frozenset[int]:
    rows_of: dict[int, list[Unit]] = defaultdict(list)
    for unit in units:
        if unit.kind == "row":
            rows_of[unit.table or 0].append(unit)
    out = set()
    for table, rows in rows_of.items():
        cells = [cell for row in rows for cell in row.cells]
        data = sum(1 for cell in cells if _EMPTY_CELL.fullmatch(cell.strip()) or _numeric(cell))
        if len(rows) >= EXPORT_MIN_ROWS and cells and data >= EXPORT_DATA_SHARE * len(cells):
            out.add(table)
    return frozenset(out)


def _names_cell(cell: str, names: frozenset[str]) -> bool:
    slug = slugify(cell)
    if slug == "x" or len(slug) < 3:
        return False
    return slug in names or any(len(n) >= 6 and (slug.startswith(n + "-") or n.startswith(slug + "-")) for n in names)


def _named_row(row: Unit, names: frozenset[str], claims: Sequence[_Claim]) -> bool:
    words = [cell for cell in row.cells if not _EMPTY_CELL.fullmatch(cell.strip()) and not _numeric(cell)]
    named = [cell for cell in words if _names_cell(cell, names)]
    if len(named) != 1 or any(len(cell.strip()) > 3 for cell in words if cell not in named):
        return False
    matched = frozenset(n for n in names if _names_cell(named[0], frozenset({n})))
    owned = [n for c in claims if c.slugs & matched or c.names & matched for n in c.numbers]
    values = [n for cell in row.cells for n in numbers_in(normalise_text(cell)) if n >= 100 or n != int(n)]
    return all(any(abs(v - n) < 1e-6 for n in owned) for v in values)


def _part_of_rows(parts: Sequence[Sequence[str]], rows: Sequence[tuple[str, bool]]) -> list[dict[str, int]]:
    remaining = [Counter(part) for part in parts]
    stats = [{"part": index, "rows": 0, "rows_tied": 0} for index in range(len(parts))]
    cursor = 0
    for line, tied in rows:
        for index in range(cursor, len(remaining)):
            if remaining[index][line] > 0:
                remaining[index][line] -= 1
                stats[index]["rows"] += 1
                stats[index]["rows_tied"] += int(tied)
                cursor = index
                break
    return stats


def coverage_manifest(
    text: str,
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
    *,
    parts: Sequence[Sequence[str]] = (),
) -> dict[str, Any]:
    units = segment(text)
    claims = [_claim("node", n) for n in nodes] + [_claim("edge", e) for e in edges]
    unlocated = 0
    for claim in claims:
        for quote in claim.quotes:
            spans = _quote_spans(text, quote)
            unlocated += 0 if spans else 1
            claim.spans.extend(spans)
    unit_ends = [unit.end for unit in units]
    quoting_of: dict[int, set[int]] = defaultdict(set)
    for number, claim in enumerate(claims):
        for start, end in claim.spans:
            index = bisect.bisect_right(unit_ends, start)
            while index < len(units) and units[index].start < end:
                quoting_of[index].add(number)
                index += 1
    unit_claims = {index: [claims[n] for n in sorted(found)] for index, found in quoting_of.items()}
    kept_text = normalise_text(" ".join([*(q for c in claims for q in c.quotes), *(c.words for c in claims)]))
    value_text = normalise_text(" ".join(c.words for c in claims))
    slugs = frozenset(s for c in claims for s in c.slugs)
    numbers = tuple(n for c in claims for n in c.numbers)
    names = frozenset(n for c in claims for n in c.names)
    name_words = frozenset(w for n in names for w in n.split("-") if len(w) >= 3)
    exports = export_tables(units)
    rows_skipped = 0
    flags: list[dict[str, Any]] = []

    def flag(kind: str, index: int, start: int, end: int) -> None:
        unit = units[index]
        flags.append(
            {
                "kind": kind,
                "start": start,
                "end": end,
                "unit": index,
                "unit_start": unit.start,
                "unit_end": unit.end,
                "table": unit.table,
            }
        )

    tables: dict[int, dict[str, Any]] = defaultdict(lambda: {"rows": 0, "rows_quoted": 0, "rows_tied": 0})
    row_lines: list[tuple[str, bool]] = []
    for index, unit in enumerate(units):
        if unit.kind == "header":
            header = "|".join(normalise_text(cell) for cell in unit.cells)
            tables[unit.table or 0]["columns"] = len(unit.cells)
            tables[unit.table or 0]["layout"] = hashlib.sha256(f"{len(unit.cells)}|{header}".encode()).hexdigest()[:12]
        if unit.kind != "row":
            continue
        stats = tables[unit.table or 0]
        stats["rows"] += 1
        quoting = unit_claims.get(index, [])
        stats["rows_quoted"] += int(bool(quoting))
        tied = any(c.is_fact and _ties(unit, c) for c in quoting) or _named_row(unit, names, claims)
        stats["rows_tied"] += int(tied)
        row_lines.append((text[unit.start : unit.end].strip(), tied))
        if tied:
            continue
        if unit.table in exports or _empty_row(unit):
            rows_skipped += 1
            continue
        flag("table_row", index, unit.start, unit.end)
    for index, unit in enumerate(units):
        if unit.kind not in ("sentence", "row", "heading"):
            continue
        for kind, token, s, e in _tokens(text[unit.start : unit.end], name_words):
            if not _covered(token, kind, kept_text, value_text, slugs, numbers):
                flag(kind, index, unit.start + s, unit.start + e)
    flagged = {(f["unit_start"], f["unit_end"]) for f in flags}
    rows = sum(t["rows"] for t in tables.values())
    rows_tied = sum(t["rows_tied"] for t in tables.values())
    return {
        "chars": len(text),
        "units": len(units),
        "claims": len(claims),
        "facts": sum(1 for c in claims if c.is_fact),
        "quotes": sum(len(c.quotes) for c in claims),
        "quotes_unlocated": unlocated,
        "units_quoted": len(unit_claims),
        "rows": rows,
        "rows_quoted": sum(t["rows_quoted"] for t in tables.values()),
        "rows_tied": rows_tied,
        "rows_untied": rows - rows_tied,
        "rows_skipped": rows_skipped,
        "tabular_export": bool(exports),
        "export_tables": len(exports),
        "flag_counts": {kind: n for kind, n in sorted(Counter(str(f["kind"]) for f in flags).items())},
        "flagged_units": len(flagged),
        "flagged_chars": sum(int(end) - int(start) for start, end in flagged),
        "flags": flags,
        "tables": [{"table": t, **stats} for t, stats in sorted(tables.items())],
        "parts": _part_of_rows(parts, row_lines) if parts else [],
    }


def untied_parts(manifest: Mapping[str, Any]) -> int:
    return sum(1 for part in manifest.get("parts") or () if part["rows"] and not part["rows_tied"])


@dataclass
class CoverageCounters:
    enabled: bool = False
    docs: int = 0
    docs_flagged: int = 0
    rows_untied: int = 0
    parts_untied: int = 0
    failures: int = 0
    flags_by_kind: Counter[str] = field(default_factory=Counter)

    def add(self, summary: Mapping[str, Any], sign: int = 1) -> None:
        self.docs += sign
        self.docs_flagged += sign * int(summary["flagged_units"] > 0)
        self.rows_untied += sign * int(summary["rows_untied"])
        self.parts_untied += sign * int(summary["parts_untied"])
        self.flags_by_kind.update({kind: sign * n for kind, n in summary["flag_counts"].items()})

    def render(self) -> dict[str, Any]:
        if not self.enabled:
            return {
                "coverage_docs": None,
                "coverage_docs_flagged": None,
                "coverage_rows_untied": None,
                "coverage_parts_untied": None,
                "coverage_flags_by_kind": None,
                "coverage_failures": None,
            }
        return {
            "coverage_docs": self.docs,
            "coverage_docs_flagged": self.docs_flagged,
            "coverage_rows_untied": self.rows_untied,
            "coverage_parts_untied": self.parts_untied,
            "coverage_flags_by_kind": {kind: self.flags_by_kind.get(kind, 0) for kind in FLAG_KINDS},
            "coverage_failures": self.failures,
        }


def counters(report: _Report) -> CoverageCounters:
    found = report.__dict__.get("coverage_counters")
    if found is None:
        found = report.__dict__["coverage_counters"] = CoverageCounters()
    return found


def render(report: _Report) -> dict[str, Any]:
    from connectors.sharepoint import facts_second_pass

    return {**counters(report).render(), **facts_second_pass.render(report)}


def manifest_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def document_text(work: _Work) -> str:
    from src.repositories.graph_pg import CHUNK_JOIN_SEPARATOR

    joined = CHUNK_JOIN_SEPARATOR.join(work.chunk_texts)
    return joined[: work.sent_chars] if work.sent_chars > 0 else joined


def _store(report: _Report, work: _Work, manifest: Mapping[str, Any]) -> str | None:
    from src.observability.llm_context import current_llm_context
    from src.repositories import extraction_coverage_repo

    try:
        return extraction_coverage_repo().record(
            connection_id=report.connection_id,
            file_id=work.file_id,
            content_sha256=work.sha256,
            job_id=current_llm_context().job_id or "",
            manifest=manifest,
        )
    except Exception:
        counters(report).failures += 1
        logger.warning("facts extraction: document %s — coverage manifest not stored", work.file_id, exc_info=True)
        return None


def note_coverage(
    report: _Report,
    work: _Work,
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
    entry: dict[str, Any],
) -> dict[str, Any] | None:
    if not manifest_enabled():
        return None
    counters(report).enabled = True
    parts = [request.part.rows for request in work.parts or () if request.part is not None]
    try:
        manifest = coverage_manifest(document_text(work), nodes, edges, parts=parts)
    except Exception:
        counters(report).failures += 1
        logger.warning("facts extraction: document %s — coverage manifest not computed", work.file_id, exc_info=True)
        return None
    summary = {
        "id": _store(report, work, manifest),
        "flagged_units": manifest["flagged_units"],
        "rows_untied": manifest["rows_untied"],
        "parts_untied": untied_parts(manifest),
        "flag_counts": dict(manifest["flag_counts"]),
    }
    counters(report).add(summary)
    entry["coverage"] = summary
    return manifest


def discard(report: _Report, file_id: str, entry: Mapping[str, Any]) -> None:
    from src.repositories import extraction_coverage_repo

    summary = entry.get("coverage")
    if not isinstance(summary, Mapping):
        return
    if summary.get("id"):
        try:
            extraction_coverage_repo().delete(str(summary["id"]))
        except Exception:
            counters(report).failures += 1
            logger.warning(
                "facts extraction: document %s — refused coverage manifest not removed", file_id, exc_info=True
            )
            return
    counters(report).add(summary, sign=-1)


def note_done(report: _Report, work: _Work, result: _DocResult, entry: dict[str, Any]) -> None:
    from connectors.sharepoint import facts_second_pass, facts_table_parts

    facts_table_parts.note_done(report, work, entry)
    note_coverage(report, work, result.nodes, result.edges, entry)
    facts_second_pass.note_done(report, result, entry)
