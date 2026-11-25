from __future__ import annotations

import json
import logging
import math
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from connectors.sharepoint import facts_coverage as coverage
from connectors.sharepoint import facts_locale as locale
from connectors.sharepoint.facts_quotes import fact_identity
from connectors.sharepoint.facts_quotes import node_key as _node_key
from src.facts.ontology_attrs import agnes_extension, field_type_label

if TYPE_CHECKING:
    from connectors.sharepoint.facts_extraction import _DocResult, _Report, _Work

logger = logging.getLogger(__name__)

SWITCH = "extraction_facts_coverage_second_pass"
PURPOSE = "facts_second_pass"
CAP_KEY = ("extraction", "facts", "coverage_second_pass_max_usd")
SENT_KINDS = ("table_row", "amount")
LEAD_CHARS = 1_500
OUTPUT_TOKENS_PER_CALL = 180
OUTPUT_TOKENS_PER_ROW = 380
OUTPUT_TOKENS_PER_UNIT = 90
MAX_LISTED_CLAIMS = 60
MAX_UNITS = 40
MAX_CALLS = 10
OUTPUT_BUDGET_SHARE = 0.75
CHARS_PER_TOKEN = 4

_CURRENCY = re.compile(
    rf"\b(?:{'|'.join(code.lower() for code in locale.CURRENCY_CODES)})\b|price|cost|budget|amount|revenue|sales|spend|fee"
    r"|value|salary|pay|currency|money|monetary",
    re.I,
)
_PERCENT = re.compile(r"percent|percentage|share|rate|ratio|margin|%", re.I)
_RATIO = re.compile(r"rating|score|out of|grade|rank", re.I)
_COUNT = re.compile(r"number of|count|headcount|quantity|size|weight|length|duration|hours|days|age", re.I)
_EDGE_ATTRIBUTES = re.compile(r"\battributes?\b", re.I)

NOTE = (
    "\n\nThis is a second look at a document whose facts were already extracted. The text above shows the "
    "document's opening, then only the lines where a statement may have been missed: a table row no kept fact "
    "ties to its cells, or an amount no kept attribute holds. Read every one of those lines and state each node, "
    "attribute value and relationship it gives that the kept claims below lack, such as a missing relationship or "
    "a missing attribute value, each quoting its line verbatim. Each table row states its own facts: go through the "
    "rows to the last one. Reuse a kept node's id exactly when you add an edge or an attribute to it, and repeat "
    "its type. Do not repeat a kept claim. Emit the two streams empty only when every fact the lines state is "
    "already kept.\n\n"
)
KEPT_HEADING = "Claims already kept for these lines:\n"
NONE_KEPT = "No claims are kept for these lines yet, so every fact they state is missing: state each one.\n"


@dataclass(frozen=True)
class Plan:
    units: tuple[int, ...]
    gaps: tuple[dict[str, Any], ...]


def chunk_units(chosen: Sequence[int], kinds: Sequence[str], max_output_tokens: int) -> list[tuple[int, ...]]:
    budget = int(max_output_tokens * OUTPUT_BUDGET_SHARE)
    calls: list[tuple[int, ...]] = []
    current: list[int] = []
    spent = OUTPUT_TOKENS_PER_CALL
    for index in chosen:
        cost = OUTPUT_TOKENS_PER_ROW if kinds[index] == "row" else OUTPUT_TOKENS_PER_UNIT
        if current and (len(current) >= MAX_UNITS or spent + cost > budget):
            calls.append(tuple(current))
            current, spent = [], OUTPUT_TOKENS_PER_CALL
        current.append(index)
        spent += cost
    if current:
        calls.append(tuple(current))
    return calls


@dataclass
class SpendCap:
    cap_usd: float
    spent_usd: float = 0.0
    reserved_usd: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def reserve(self, estimate: float) -> bool:
        with self._lock:
            if self.spent_usd + self.reserved_usd + estimate > self.cap_usd:
                return False
            self.reserved_usd += estimate
            return True

    def settle(self, estimate: float, actual: float) -> None:
        with self._lock:
            self.reserved_usd = max(0.0, self.reserved_usd - estimate)
            self.spent_usd += actual


def _spaced(text: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text).replace("_", " ")


def attribute_holders(models: Sequence[Mapping[str, Any]]) -> dict[str, tuple[str, ...]]:
    holders: dict[str, list[str]] = {}
    for entry in models:
        for dataset in (entry.get("model") or {}).get("datasets") or []:
            if not isinstance(dataset, dict) or not str(dataset.get("source") or "").startswith("ontology_node_type:"):
                continue
            fields = [f for f in dataset.get("fields") or [] if isinstance(f, dict) and f.get("name")]
            holders.setdefault(str(dataset.get("name")), []).extend(
                _spaced(f"{f['name']} {f.get('description') or ''} {field_type_label(f, agnes_extension(f)) or ''}")
                for f in fields
            )
        for relationship in (entry.get("model") or {}).get("relationships") or []:
            if not isinstance(relationship, dict):
                continue
            edge_attrs = agnes_extension(relationship).get("edge_attrs")
            edge_attrs = edge_attrs if isinstance(edge_attrs, dict) else {}
            if not edge_attrs and not _EDGE_ATTRIBUTES.search(str(relationship.get("ai_context") or "")):
                continue
            typed = " ".join(
                f"{name} {spec.get('description') or ''} {spec.get('type') or ''}"
                for name, spec in ((n, s if isinstance(s, dict) else {}) for n, s in edge_attrs.items())
            )
            text = _spaced(f"{relationship.get('name') or ''} {relationship.get('ai_context') or ''} {typed}")
            for end in {str(relationship.get("from") or ""), str(relationship.get("to") or "")} - {""}:
                holders.setdefault(end, []).append(text)
    return {name: tuple(texts) for name, texts in holders.items()}


def _amount_pattern(token: str) -> re.Pattern[str]:
    if "%" in token:
        return _PERCENT
    if "out of" in token.lower():
        return _RATIO
    if locale.CURRENCY_TOKEN.search(token):
        return _CURRENCY
    return _COUNT


def _spans(text: str, fact: Mapping[str, Any]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for entry in fact.get("evidence") or []:
        if isinstance(entry, Mapping):
            spans.extend(coverage._quote_spans(text, str(entry.get("quote") or "")))
    return spans


def plan_units(
    text: str,
    manifest: Mapping[str, Any],
    nodes: Sequence[Mapping[str, Any]],
    holders: Mapping[str, Sequence[str]],
) -> Plan:
    node_spans = [(str(node.get("type") or ""), _spans(text, node)) for node in nodes]
    send: set[int] = set()
    gaps: list[dict[str, Any]] = []
    for flag in manifest.get("flags") or ():
        if flag["kind"] == "table_row":
            send.add(int(flag["unit"]))
            continue
        if flag["kind"] != "amount":
            continue
        box = (int(flag["unit_start"]), int(flag["unit_end"]))
        line = text[box[0] : box[1]].casefold()
        types = sorted(
            {t for t, spans in node_spans if t and any(coverage._overlaps(box, s) for s in spans)}
            | {str(node.get("type") or "") for node in nodes if node.get("type") and _named_in(node, line)}
        )
        pattern = _amount_pattern(text[int(flag["start"]) : int(flag["end"])])
        if types and not any(pattern.search(attr) for t in types for attr in holders.get(t, ())):
            gaps.append({"kind": "amount", "start": int(flag["start"]), "end": int(flag["end"]), "types": types})
            continue
        send.add(int(flag["unit"]))
    return Plan(units=tuple(sorted(send)), gaps=tuple(gaps))


def _named_in(node: Mapping[str, Any], line: str) -> bool:
    name = str((node.get("attrs") or {}).get("name") or "").strip().casefold()
    return len(name) >= 3 and name in line


def _opening(text: str) -> str:
    if len(text) <= LEAD_CHARS:
        return text.strip()
    cut = text[:LEAD_CHARS]
    newline = cut.rfind("\n")
    return (cut[:newline] if newline > 0 else cut).strip()


def excerpt(text: str, units: Sequence[coverage.Unit], chosen: Sequence[int]) -> str:
    opening = _opening(text)
    lines: list[str] = [opening, "", "[…]", ""]
    headers = {unit.table: unit for unit in units if unit.kind == "header"}
    current_table: int | None = None
    for index in chosen:
        unit = units[index]
        line = text[unit.start : unit.end].strip()
        if unit.kind == "row":
            if unit.table != current_table:
                header = headers.get(unit.table)
                if current_table is not None or lines[-1]:
                    lines.append("")
                if header is not None:
                    lines.append(text[header.start : header.end].strip())
                    lines.append("|" + "|".join(" --- " for _ in header.cells) + "|")
                current_table = unit.table
            lines.append(line)
            continue
        current_table = None
        lines.extend(["", line])
    return "\n".join(lines).strip()


def _listed(fact: Mapping[str, Any]) -> dict[str, Any]:
    if "src" in fact and "dst" in fact:
        return {k: fact.get(k) for k in ("src", "type", "dst", "attrs") if fact.get(k) not in (None, {}, [])}
    return {k: fact.get(k) for k in ("id", "type", "attrs") if fact.get(k) not in (None, {}, [])}


def kept_listing(
    text: str,
    units: Sequence[coverage.Unit],
    chosen: Sequence[int],
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    boxes = [(units[i].start, units[i].end) for i in chosen]
    cells = {coverage.slugify(cell) for i in chosen for cell in units[i].cells if cell}
    listed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for fact in [*nodes, *edges]:
        quoted = any(coverage._overlaps(box, span) for box in boxes for span in _spans(text, fact))
        named = "id" in fact and str(fact.get("id") or "").split(":", 1)[-1] in cells
        key = fact_identity(dict(fact))
        if (quoted or named) and key not in seen:
            seen.add(key)
            listed.append(_listed(fact))
        if len(listed) >= MAX_LISTED_CLAIMS:
            break
    return listed


def request_message(
    work: _Work,
    text: str,
    chosen: Sequence[int],
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
) -> str:
    from connectors.sharepoint.facts_extraction import build_user_message

    units = coverage.segment(text)
    metadata = {"doc_id": work.doc_id, "name": work.filename, "path": work.path, "pass": "coverage second pass"}
    listing = kept_listing(text, units, chosen, nodes, edges)
    body = "\n".join(json.dumps(claim, sort_keys=True, ensure_ascii=False) for claim in listing)
    return (
        build_user_message(metadata, excerpt(text, units, chosen)) + NOTE + (KEPT_HEADING + body if body else NONE_KEPT)
    )


def output_tokens_estimate(rows: int, others: int, ceiling: int) -> int:
    return min(ceiling, OUTPUT_TOKENS_PER_CALL + rows * OUTPUT_TOKENS_PER_ROW + others * OUTPUT_TOKENS_PER_UNIT)


def input_tokens_estimate(system_prompt: str, message: str) -> int:
    return (len(system_prompt) + len(message)) // CHARS_PER_TOKEN


def input_tokens_ceiling(system_prompt: str, message: str) -> int:
    from connectors.sharepoint.facts_extraction import _approx_tokens

    return _approx_tokens(system_prompt) + _approx_tokens(message, tabular=True)


def call_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    from src.llm_pricing import call_cost_usd

    return call_cost_usd(model=model, input_tokens=input_tokens, output_tokens=output_tokens)


def _usage_cost(model: str, usage: Any) -> tuple[float, dict[str, int]]:
    from src.anonymization_ner import _usage_value
    from src.llm_pricing import call_cost_usd

    fields = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    values = {name: _usage_value(usage, name) for name in fields}
    cost = call_cost_usd(
        model=model,
        input_tokens=values["input_tokens"],
        output_tokens=values["output_tokens"],
        cache_read_tokens=values["cache_read_input_tokens"],
        cache_creation_tokens=values["cache_creation_input_tokens"],
    )
    return cost, values


def send(extractor: Any, message: str, *, subject_id: str) -> tuple[str, Any, bool]:
    from src.anonymization_ner import _is_retryable, _reply_text
    from src.observability import llm_context

    attempts = max(1, int(getattr(extractor, "max_attempts", 1)))
    for attempt in range(attempts):
        try:
            with llm_context(purpose=PURPOSE):
                response = extractor._create(message, subject_id=subject_id)
        except Exception as exc:
            if attempt + 1 >= attempts or not _is_retryable(exc):
                raise
            extractor._sleep(float(getattr(extractor, "backoff_s", 0.0)) * (2**attempt))
            continue
        extractor._record(response)
        truncated = getattr(response, "stop_reason", None) == "max_tokens"
        return _reply_text(response), getattr(response, "usage", None), truncated
    raise RuntimeError("unreachable")


def gate_reply(work: _Work, reply: str) -> tuple[list[dict], list[dict], int, int, int]:
    from connectors.sharepoint.facts_extraction import (
        _normalize_evidence_doc_ids,
        parse_streams,
        repair_verbatim_failures,
        verbatim_failures,
    )
    from src.repositories.graph_pg import CHUNK_JOIN_SEPARATOR

    nodes, edges, parse_errors = parse_streams(reply)
    _normalize_evidence_doc_ids(nodes, edges, work.doc_id)

    def gate() -> list[tuple[dict, str]]:
        return verbatim_failures([*nodes, *edges], chunk_texts=work.chunk_texts, filename=work.filename, path=work.path)

    failures = gate()
    repaired = 0
    if failures:
        repaired = repair_verbatim_failures(failures, document_text=CHUNK_JOIN_SEPARATOR.join(work.chunk_texts))
        failures = gate() if repaired else failures
    bad = {_node_key(fact) for fact, _ in failures}
    nodes = [n for n in nodes if _node_key(n) not in bad]
    edges = [e for e in edges if _node_key(e) not in bad]
    return nodes, edges, len(failures), repaired, parse_errors


def _attrs(fact: Mapping[str, Any]) -> dict[str, Any]:
    attrs = fact.get("attrs")
    return attrs if isinstance(attrs, dict) else {}


def merge(kept: list[dict], added: Sequence[dict]) -> tuple[list[dict], int, int]:
    from connectors.sharepoint.facts_quotes import merged_fact

    out = list(kept)
    positions: dict[str, list[int]] = {}
    for position, fact in enumerate(out):
        positions.setdefault(fact_identity(fact), []).append(position)
    new = 0
    enriched = 0
    for fact in added:
        attrs = _attrs(fact)
        fitting = [
            p
            for p in positions.get(fact_identity(fact), [])
            if all(_attrs(out[p]).get(key, value) == value for key, value in attrs.items())
        ]
        if not fitting:
            positions.setdefault(fact_identity(fact), []).append(len(out))
            out.append(fact)
            new += 1
            continue
        prior = out[fitting[0]]
        enriched += int(any(key not in _attrs(prior) for key in attrs))
        out[fitting[0]] = merged_fact(prior, fact)
    return out, new, enriched


def _max_output_tokens(extractor: Any) -> int:
    from connectors.sharepoint.facts_extraction import DEFAULT_MAX_OUTPUT_TOKENS

    return int(getattr(extractor, "max_output_tokens", 0) or DEFAULT_MAX_OUTPUT_TOKENS)


@dataclass
class Call:
    units: tuple[int, ...]
    message: str
    estimate_usd: float
    input_tokens: int
    output_tokens: int
    input_ceiling: int = 0


@dataclass
class Prepared:
    state: dict[str, Any]
    calls: list[Call] = field(default_factory=list)
    offsets: list[list[int]] = field(default_factory=list)

    @property
    def estimate_usd(self) -> float:
        return sum(call.estimate_usd for call in self.calls)


@dataclass
class SecondPass:
    model: str
    system_prompt: str
    holders: Mapping[str, Sequence[str]]
    cap: SpendCap

    def prepare(self, result: _DocResult) -> Prepared:
        from connectors.sharepoint.facts_prompt import prompt_fingerprint

        work = result.work
        text = coverage.document_text(work)
        manifest = coverage.coverage_manifest(text, result.nodes, result.edges)
        plan = plan_units(text, manifest, result.nodes, self.holders)
        units = coverage.segment(text)
        offsets = [[units[i].start, units[i].end] for i in range(len(units))]
        chunks = chunk_units(plan.units, [unit.kind for unit in units], _max_output_tokens(None))
        over_limit = [i for chunk in chunks[MAX_CALLS:] for i in chunk]
        state: dict[str, Any] = {
            "status": "not_needed",
            "prompt_fingerprint": prompt_fingerprint(self.system_prompt),
            "units": len(plan.units) - len(over_limit),
            "units_sent": 0,
            "calls": 0,
            "calls_done": 0,
            "unit_offsets": [],
            "unsent": [{"start": offsets[i][0], "end": offsets[i][1], "reason": "call_limit"} for i in over_limit],
            "gap_candidates": list(plan.gaps),
            "cost_usd": 0.0,
            "nodes_added": 0,
            "edges_added": 0,
            "facts_enriched": 0,
            "quotes_dropped": 0,
            "quotes_repaired": 0,
            "parse_errors": 0,
            "usage": {},
        }
        calls: list[Call] = []
        for chosen in chunks[:MAX_CALLS]:
            message = request_message(work, text, chosen, result.nodes, result.edges)
            rows = sum(1 for i in chosen if units[i].kind == "row")
            input_tokens = input_tokens_estimate(self.system_prompt, message)
            output_tokens = output_tokens_estimate(rows, len(chosen) - rows, _max_output_tokens(None))
            calls.append(
                Call(
                    chosen,
                    message,
                    call_usd(self.model, input_tokens, output_tokens),
                    input_tokens,
                    output_tokens,
                    input_tokens_ceiling(self.system_prompt, message),
                )
            )
        state["calls"] = len(calls)
        return Prepared(state, calls, offsets)

    def run(
        self, extractor: Any, result: _DocResult, *, deadline: Any = None, sender: Callable[..., Any] = send
    ) -> dict[str, Any]:
        from connectors.sharepoint.facts_extraction import _deadline_expired

        prepared = self.prepare(result)
        state = result.__dict__["second_pass"] = prepared.state
        outcomes: list[str] = []
        for call in prepared.calls:
            outcome = self._call(extractor, result, prepared, call, deadline, sender, _deadline_expired)
            outcomes.append(outcome)
            if outcome != "done":
                state["unsent"].extend(
                    {"start": prepared.offsets[i][0], "end": prepared.offsets[i][1], "reason": outcome}
                    for i in call.units
                )
        if outcomes:
            state["status"] = "done" if "done" in outcomes else outcomes[0]
        return state

    def _call(
        self,
        extractor: Any,
        result: _DocResult,
        prepared: Prepared,
        call: Call,
        deadline: Any,
        sender: Callable[..., Any],
        expired: Callable[[Any], bool],
    ) -> str:
        work = result.work
        state = prepared.state
        if expired(deadline):
            return "skipped_deadline"
        ceiling = call_usd(self.model, call.input_ceiling, _max_output_tokens(extractor))
        if not self.cap.reserve(ceiling):
            return "skipped_cap"
        try:
            reply, response_usage, truncated = sender(extractor, call.message, subject_id=work.file_id)
        except Exception as exc:
            self.cap.settle(ceiling, 0.0)
            state["failed_calls"] = int(state.get("failed_calls") or 0) + 1
            state["reason"] = type(exc).__name__
            logger.warning(
                "facts extraction: document %s — a coverage second-pass call failed (%s); the first pass's facts stand",
                work.file_id,
                type(exc).__name__,
            )
            return "failed"
        cost, usage = _usage_cost(getattr(extractor, "model", self.model), response_usage)
        self.cap.settle(ceiling, cost)
        nodes, edges, dropped, repaired, parse_errors = gate_reply(work, reply)
        result.nodes, nodes_added, nodes_enriched = merge(result.nodes, nodes)
        result.edges, edges_added, edges_enriched = merge(result.edges, edges)
        reached = call.units
        if truncated:
            text = coverage.document_text(work)
            spans = [span for fact in [*nodes, *edges] for span in _spans(text, fact)]
            boxes = {i: (prepared.offsets[i][0], prepared.offsets[i][1]) for i in call.units}
            reached = tuple(i for i in call.units if any(coverage._overlaps(boxes[i], span) for span in spans))
            state["unsent"].extend(
                {"start": prepared.offsets[i][0], "end": prepared.offsets[i][1], "reason": "truncated"}
                for i in call.units
                if i not in reached
            )
        state["unit_offsets"].extend(prepared.offsets[i] for i in reached)
        state["units_sent"] += len(reached)
        state["calls_done"] += 1
        state["cost_usd"] = round(state["cost_usd"] + cost, 6)
        state["usage"] = {k: int(state["usage"].get(k, 0)) + int(v) for k, v in usage.items()}
        state.setdefault("call_usage", []).append(usage)
        state["truncated"] = bool(state.get("truncated")) or truncated
        for name, value in (
            ("nodes_added", nodes_added),
            ("edges_added", edges_added),
            ("facts_enriched", nodes_enriched + edges_enriched),
            ("quotes_dropped", dropped),
            ("quotes_repaired", repaired),
            ("parse_errors", parse_errors),
        ):
            state[name] += value
        return "done"


def resolve_cap() -> tuple[str, float | None]:
    from app.instance_config import get_value

    raw = get_value(*CAP_KEY, default=None)
    try:
        cap = float(raw) if raw not in (None, "") else 0.0
    except (TypeError, ValueError):
        cap = math.nan
    if not math.isfinite(cap) or cap < 0:
        return "unreadable", None
    if cap == 0:
        return "no_cap_set", None
    return "on", cap


def resolve(report: _Report, *, setup: Callable[[], tuple[str, str]]) -> SecondPass | None:
    from app.switches import switch_value
    from connectors.sharepoint.facts_extraction import _ontology_models

    totals = counters(report)
    if totals.resolved:
        return totals.second
    totals.resolved = True
    if not switch_value(SWITCH):
        return None
    status, cap = resolve_cap()
    totals.status = status
    totals.cap_usd = cap
    if cap is None:
        logger.warning(
            "facts extraction: the coverage second pass is on but %s is %s, so no second pass runs",
            ".".join(CAP_KEY),
            "not a usable amount" if status == "unreadable" else "not set",
        )
        return None
    model, system_prompt = setup()
    holders = attribute_holders(_ontology_models())
    totals.second = SecondPass(model=model, system_prompt=system_prompt, holders=holders, cap=SpendCap(cap))
    return totals.second


def wrap(
    extract_one: Callable[..., _DocResult], extractor: Any, report: _Report, deadline: Any
) -> Callable[..., _DocResult]:
    second = resolve(report, setup=lambda: (str(extractor.model), str(extractor.system_prompt)))
    if second is None:
        return extract_one

    def extract(extractor: Any, work: _Work, **kwargs: Any) -> _DocResult:
        result = extract_one(extractor, work, **kwargs)
        if result.empty_reply != "still_empty":
            second.run(extractor, result, deadline=deadline)
        return result

    return extract


def before_batch_fold(
    report: _Report,
    result: _DocResult,
    client: Any,
    model: str,
    system_prompt: str,
    deadline: Any,
    record_usage: Callable[[str, Any], None],
) -> None:
    from connectors.sharepoint.facts_extraction import _Extractor

    second = resolve(report, setup=lambda: (model, system_prompt))
    if second is None or result.empty_reply == "still_empty":
        return
    totals = counters(report)
    if totals.batch_extractor is None:
        totals.batch_extractor = _Extractor(system_prompt=system_prompt, model=model, client=client)
    state = second.run(totals.batch_extractor, result, deadline=deadline)
    for usage in state.get("call_usage") or ():
        record_usage("sync", usage)


@dataclass
class SecondPassCounters:
    status: str = "off"
    cap_usd: float | None = None
    resolved: bool = False
    second: SecondPass | None = None
    batch_extractor: Any = None
    by_status: dict[str, int] = field(default_factory=dict)
    units_sent: int = 0
    units_unsent: int = 0
    failed_calls: int = 0
    nodes_added: int = 0
    edges_added: int = 0
    facts_enriched: int = 0
    quotes_dropped: int = 0
    gap_candidates: int = 0
    store_failures: int = 0

    def add(self, state: Mapping[str, Any]) -> None:
        status = str(state.get("status"))
        self.by_status[status] = self.by_status.get(status, 0) + 1
        self.units_sent += int(state.get("units_sent") or 0)
        self.units_unsent += len(state.get("unsent") or ())
        self.failed_calls += int(state.get("failed_calls") or 0)
        for name in ("nodes_added", "edges_added", "facts_enriched", "quotes_dropped"):
            setattr(self, name, getattr(self, name) + int(state.get(name) or 0))
        self.gap_candidates += len(state.get("gap_candidates") or ())

    def render(self) -> dict[str, Any]:
        if self.status == "off":
            return {"coverage_second_pass": None}
        spent = self.second.cap.spent_usd if self.second is not None else 0.0
        return {
            "coverage_second_pass": {
                "status": self.status,
                "cap_usd": self.cap_usd,
                "spent_usd": round(spent, 6),
                "docs_by_status": dict(sorted(self.by_status.items())),
                "units_sent": self.units_sent,
                "units_unsent": self.units_unsent,
                "failed_calls": self.failed_calls,
                "nodes_added": self.nodes_added,
                "edges_added": self.edges_added,
                "facts_enriched": self.facts_enriched,
                "quotes_dropped": self.quotes_dropped,
                "ontology_gap_candidates": self.gap_candidates,
                "store_failures": self.store_failures,
            }
        }


def counters(report: _Report) -> SecondPassCounters:
    found = report.__dict__.get("second_pass_counters")
    if found is None:
        found = report.__dict__["second_pass_counters"] = SecondPassCounters()
    return found


def render(report: _Report) -> dict[str, Any]:
    return counters(report).render()


def stored_state(state: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in state.items() if key not in ("usage", "call_usage")}


def note_done(report: _Report, result: _DocResult, entry: dict[str, Any]) -> None:
    from src.repositories import extraction_coverage_repo

    state = getattr(result, "second_pass", None)
    if not state:
        return
    counters(report).add(state)
    entry["second_pass"] = {
        "status": state["status"],
        "units": state["units"],
        "cost_usd": state["cost_usd"],
        "nodes_added": state["nodes_added"],
        "edges_added": state["edges_added"],
    }
    coverage_id = (entry.get("coverage") or {}).get("id")
    if not coverage_id:
        return
    try:
        extraction_coverage_repo().record_second_pass(coverage_id, stored_state(state))
    except Exception:
        counters(report).store_failures += 1
        logger.warning(
            "facts extraction: document %s — coverage second-pass state not stored", result.work.file_id, exc_info=True
        )
