from __future__ import annotations

import base64
import binascii
import json
import math
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from app.instance_config import get_value
from src import graph_document_status, graph_typed_values
from src.facts import typed_filters
from src.facts.typed_values import DATE, DATETIME, INTEGER, NUMBER, Declared
from src.graph_read_bounds import read_timeout_hint
from src.sharepoint_access.scope import ReadScope, Sql, gated_edges_select, merge_params, nodes_of_type_among
from src.source_anchors import without_source_node_keys

METRICS = ("count", "sum", "avg", "median", "min", "max")
RANGE_OPS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
FILTER_OPS = ("eq", *RANGE_OPS)
TYPED_FILTER_OPS = (*FILTER_OPS, *typed_filters.DATE_OPS, *typed_filters.LIST_OPS)
EDGE_SIDES = ("src", "dst", "edge")
VIA_SIDES = ("far", "via")
MAX_FILTERS = 5
MAX_ROW_ATTRIBUTES = 5
MAX_PAGE = 1000
DEFAULT_PAGE = 50
MAX_CONCURRENT_DEFAULT = 4
MAX_CONCURRENT_CEILING = 15
SCOPE_NOTE = (
    "Exact over what this caller can read and what the graph holds, not the company's true number: evidence this "
    "caller can't read isn't in the answer, facts extraction missed aren't either, and one thing recorded under "
    "several ids counts more than once. Nothing here says whether any of that happened."
)
VIA_NOTE = " `no_via` counts subjects with no second relationship this caller can read, not subjects that have none."
UNITS_NOTE = (
    " The values carry more than one unit, so `value` is empty: a sum or average across units means nothing."
    " `units` gives each unit's own count and value; a value with no unit stated is its own unit."
)
PLAIN_NUMBER = "^[+-]?[0-9]{1,30}([.][0-9]{1,30})?$"
_COUNTED, _CONFLICTED, _UNPARSED, _NO_VALUE, _PROVISIONAL, _NO_VIA, _FILTERED = range(7)


class AggregateBusy(RuntimeError):
    reason = "graph_aggregate_busy"


class AggregateUnavailable(RuntimeError):
    reason = "graph_aggregate_unavailable"


@dataclass(frozen=True)
class Period:
    attribute: str
    value: str


@dataclass(frozen=True)
class AttributeRef:
    name: str
    on: str = "node"
    period: Period | None = None


@dataclass(frozen=True)
class RangeFilter:
    attribute: AttributeRef
    op: str
    value: Any


@dataclass(frozen=True)
class GroupBy:
    attribute: AttributeRef | None = None
    node: str | None = None


@dataclass(frozen=True)
class Via:
    edge_type: str
    from_side: str = "dst"
    far_type: str | None = None
    far_id: str | None = None


@dataclass(frozen=True)
class AggregateSpec:
    metric: str
    node_type: str | None = None
    edge_type: str | None = None
    src_type: str | None = None
    dst_type: str | None = None
    src_id: str | None = None
    dst_id: str | None = None
    of: str = "node"
    attribute: str | None = None
    divided_by: str | None = None
    period: Period | None = None
    filters: tuple[RangeFilter, ...] = ()
    group_by: GroupBy | None = None
    via: Via | None = None
    row_attributes: tuple[str, ...] = ()
    limit: int = DEFAULT_PAGE
    rows_after: str | None = None
    groups_after: str | None = None
    include_provisional: bool = False


def validate(spec: AggregateSpec) -> None:
    if spec.metric not in METRICS:
        raise ValueError(f"metric must be one of {', '.join(METRICS)}")
    if bool(spec.node_type) == bool(spec.edge_type):
        raise ValueError("name exactly one of `type` (a node type) or `edge_type` (one hop)")
    sides: tuple[str, ...] = ("node",) if spec.node_type else EDGE_SIDES
    if spec.of not in sides:
        raise ValueError(f"`of` must be one of {', '.join(sides)} for this read")
    nodes: tuple[str, ...] = ("src", "dst")
    if spec.via is not None:
        if not spec.edge_type:
            raise ValueError("`via` follows a second relationship from a one-hop read; name `edge_type` too")
        if not spec.via.edge_type:
            raise ValueError("`via` needs an `edge_type`")
        if spec.via.from_side not in nodes:
            raise ValueError("`via.from` must be `src` or `dst`")
        pinned = spec.src_id if spec.via.from_side == "src" else spec.dst_id
        if pinned:
            raise ValueError(
                f"`via.from` is `{spec.via.from_side}`, the end `{spec.via.from_side}_id` already pins, so every subject "
                "shares that one node and the second hop doesn't depend on the subject. Start it from the other end, "
                "or read that node's relationships on their own."
            )
        sides = (*sides, *VIA_SIDES)
        nodes = (*nodes, "far")
    if spec.metric == "count" and spec.attribute:
        raise ValueError("`count` counts subjects and takes no `attribute`; use a filter to narrow them")
    if spec.metric != "count" and not spec.attribute:
        raise ValueError(f"`{spec.metric}` needs an `attribute`")
    if spec.divided_by and (not spec.attribute or spec.metric == "count"):
        raise ValueError("`divided_by` needs an `attribute` and a metric other than `count`")
    if spec.period is not None and not spec.attribute:
        raise ValueError("`period` applies to `attribute`; a filter or group-by names its own")
    if len(spec.row_attributes) > MAX_ROW_ATTRIBUTES:
        raise ValueError(f"too many row attributes (max {MAX_ROW_ATTRIBUTES})")
    if any(not name for name in spec.row_attributes):
        raise ValueError("a row attribute needs a name")
    if len(spec.filters) > MAX_FILTERS:
        raise ValueError(f"too many filters (max {MAX_FILTERS})")
    refs = [f.attribute for f in spec.filters]
    allowed = TYPED_FILTER_OPS if graph_typed_values.enabled() else FILTER_OPS
    for item in spec.filters:
        if item.op not in allowed:
            raise ValueError(f"filter op must be one of {', '.join(allowed)}")
        if item.op in RANGE_OPS and (isinstance(item.value, bool) or not isinstance(item.value, (int, float))):
            raise ValueError("a range filter compares against a plain number")
        if item.op in allowed and item.op not in FILTER_OPS:
            typed_filters.condition(item.op, item.value)
    if spec.group_by is not None:
        if bool(spec.group_by.attribute) == bool(spec.group_by.node):
            raise ValueError("group by exactly one of an attribute or an endpoint (`src` or `dst`)")
        if spec.group_by.node and (spec.node_type or spec.group_by.node not in nodes):
            raise ValueError(f"grouping by an endpoint needs `edge_type` and one of {', '.join(nodes)}")
        if spec.group_by.attribute:
            refs.append(spec.group_by.attribute)
    for ref in refs:
        if ref.on not in sides:
            raise ValueError(f"an attribute's `on` must be one of {', '.join(sides)} for this read")
    if not 1 <= spec.limit <= MAX_PAGE:
        raise ValueError(f"limit must be between 1 and {MAX_PAGE}")


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("graph_exact_answers"))


def document_mode_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("graph_exact_answers_document_mode"))


def _refuse_in_document_mode(scope: ReadScope) -> None:
    if not document_mode_enabled():
        raise AggregateUnavailable(
            "Exact answers aren't turned on while the SharePoint read model is `document`. "
            "Use `graph_search` or `graph_edges` for rows."
        )
    if scope.all_evidence:
        raise AggregateUnavailable(
            "Exact answers aren't available while the SharePoint read model is `document` and the graph visibility "
            "mode is `all_evidence`: that check can't finish in time. Use `graph_search` or `graph_edges` for rows."
        )


def _period(raw: Any) -> Period | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not raw.get("attribute") or raw.get("value") is None:
        raise ValueError("a period names an `attribute` and a `value`")
    return Period(str(raw["attribute"]), str(raw["value"]))


def _reference(raw: dict[str, Any], default_on: str) -> AttributeRef:
    if not raw.get("attribute"):
        raise ValueError("name an `attribute`")
    return AttributeRef(str(raw["attribute"]), str(raw.get("on") or default_on), _period(raw.get("period")))


def parse_spec(payload: dict[str, Any]) -> AggregateSpec:
    node_type = payload.get("type")
    default_on = "node" if node_type else "edge"
    filters = tuple(
        RangeFilter(_reference(item, default_on), str(item.get("op") or ""), item.get("value"))
        for item in payload.get("filters") or ()
    )
    raw_group = payload.get("group_by")
    group_by = None
    if raw_group is not None:
        group_by = GroupBy(
            attribute=_reference(raw_group, default_on) if raw_group.get("attribute") else None,
            node=raw_group.get("node"),
        )
    raw_via = payload.get("via")
    via = None
    if raw_via is not None:
        if not isinstance(raw_via, dict):
            raise ValueError("`via` names an `edge_type` and the side it starts `from`")
        via = Via(
            edge_type=str(raw_via.get("edge_type") or ""),
            from_side=str(raw_via.get("from") or "dst"),
            far_type=raw_via.get("far_type"),
            far_id=raw_via.get("far_id"),
        )
    return AggregateSpec(
        metric=str(payload.get("metric") or ""),
        node_type=node_type,
        edge_type=payload.get("edge_type"),
        src_type=payload.get("src_type"),
        dst_type=payload.get("dst_type"),
        src_id=payload.get("src_id"),
        dst_id=payload.get("dst_id"),
        of=str(payload.get("of") or default_on),
        attribute=payload.get("attribute"),
        divided_by=payload.get("divided_by"),
        period=_period(payload.get("period")),
        filters=filters,
        group_by=group_by,
        via=via,
        row_attributes=tuple(str(name) for name in payload.get("row_attributes") or ()),
        limit=int(payload.get("limit") or DEFAULT_PAGE),
        rows_after=payload.get("rows_after"),
        groups_after=payload.get("groups_after"),
        include_provisional=bool(payload.get("include_provisional")),
    )


_slots_lock = threading.Lock()
_slots_used = 0


def max_concurrent() -> int:
    configured = get_value("graph", "aggregate_max_concurrent", default=MAX_CONCURRENT_DEFAULT)
    if isinstance(configured, bool) or not isinstance(configured, int) or configured < 1:
        return MAX_CONCURRENT_DEFAULT
    return min(configured, MAX_CONCURRENT_CEILING)


@contextmanager
def _slot() -> Iterator[None]:
    global _slots_used
    allowed = max_concurrent()
    with _slots_lock:
        if _slots_used >= allowed:
            raise AggregateBusy(
                f"The server is already running {allowed} exact-answer reads, the most it runs at once. "
                "Nothing was computed. Retry in a few seconds."
            )
        _slots_used += 1
    try:
        yield
    finally:
        with _slots_lock:
            _slots_used -= 1


class _Builder:
    def __init__(self, scope: ReadScope, spec: AggregateSpec) -> None:
        self.scope = scope
        self.spec = spec
        self.params: dict[str, Any] = {}
        self.ctes: list[str] = []
        self.joins: list[str] = []
        self.conflicted: list[str] = []
        self.unparsed: list[str] = []
        self.missing: list[str] = []
        self.failed: list[str] = []
        self.provisional: list[str] = []
        self.status_on = graph_document_status.enabled()
        self.typed_on = graph_typed_values.enabled()
        self.measure_unit: str | None = None
        self.count = 0

    def _column(self, on: str) -> str:
        return {
            "node": "p.unit",
            "src": "p.src",
            "dst": "p.dst",
            "edge": "p.edge_id",
            "unit": "p.unit",
            "far": "p.far",
            "via": "p.via_id",
        }[on]

    def _bind(self, value: Any, prefix: str) -> str:
        name = f"ag_{prefix}{len(self.params)}"
        self.params[name] = value
        return name

    def _declared(self, ref: AttributeRef) -> Declared | None:
        if not self.typed_on:
            return None
        spec = self.spec
        if ref.on in ("edge", "via"):
            edge_type = spec.edge_type if ref.on == "edge" else (spec.via.edge_type if spec.via else None)
            return graph_typed_values.declared_for("edge", edge_type, ref.name)
        node_type = {
            "node": spec.node_type,
            "src": spec.src_type,
            "dst": spec.dst_type,
            "far": spec.via.far_type if spec.via else None,
        }.get(ref.on)
        return graph_typed_values.declared_for("fact", node_type, ref.name)

    def _value_cte(self, ref: AttributeRef, contains: str | None = None) -> str:
        alias = f"v{self.count}"
        self.count += 1
        attr_bind = self._bind(ref.name, "attr")
        period_clause = ""
        if ref.period is not None:
            period_attr = self._bind(ref.period.attribute, "pa")
            period_value = self._bind(str(ref.period.value), "pv")
            period_clause = f" AND c.attrs ->> :{period_attr} = :{period_value}"
        kind = "edge" if ref.on in ("edge", "via") else "fact"
        column = {"node": "unit", "src": "src", "dst": "dst", "edge": "edge_id", "far": "far", "via": "via_id"}[ref.on]
        claims = self.scope.attribute_claims(
            kind=kind,
            subjects=f"SELECT DISTINCT {column} AS subject_id FROM population",
            attr_bind=attr_bind,
            period_clause=period_clause,
            provisional=graph_document_status.provisional_sql("c") if self.status_on else None,
            with_claim_id=self._declared(ref) is not None,
        )
        self.params.update(claims.params)
        self.ctes.append(f"{alias}_claims AS MATERIALIZED ({claims})")
        status_column = ", provisional" if self.status_on else ""
        declared = self._declared(ref)
        typed = declared is not None
        if declared is None:
            self.ctes.append(
                f"""{alias}_parsed AS MATERIALIZED (
                SELECT subject_id, val{status_column}, {_numeric_sql("val")} AS num
                FROM {alias}_claims
            )"""
            )
        else:
            parsed = _typed_parsed_sql(alias, attr_bind, declared, contains, self.status_on)
            self.ctes.append(f"{alias}_parsed AS MATERIALIZED ({parsed})")
        values = f"{alias}_parsed"
        status_aggregate = ""
        if self.status_on:
            values = f"{alias}_kept"
            status_aggregate = ", bool_and(provisional) AS provisional"
            self.ctes.append(
                f"""{alias}_kept AS MATERIALIZED (
                    SELECT k.* FROM (
                        SELECT p.*, bool_and(p.provisional) OVER (PARTITION BY p.subject_id) AS only_provisional
                        FROM {alias}_parsed p
                    ) k
                    WHERE NOT k.provisional OR k.only_provisional
                )"""
            )
            self.provisional.append(f"COALESCE({alias}.provisional, FALSE)")
        typed_aggregates = (
            ", MIN(unit) AS unit, MIN(day) AS day, MIN(at) AS at, bool_or(hit) AS hit, bool_and(listed) AS listed"
            if typed
            else ""
        )
        distinct = "canon_typed" if typed else _canonical_sql("val", "num")
        self.ctes.append(
            f"""{alias} AS MATERIALIZED (
                SELECT subject_id,
                       COUNT(DISTINCT {distinct}) AS n,
                       MIN({_canonical_sql("val", "num")}) AS canon,
                       MIN(num) AS num{typed_aggregates}{status_aggregate}
                FROM {values}
                GROUP BY subject_id
            )"""
        )
        self.joins.append(f"LEFT JOIN {alias} ON {alias}.subject_id = {self._column(ref.on)}")
        self.conflicted.append(f"{alias}.n > 1")
        return alias

    def _population(self, edge_gate: Callable[..., Sql]) -> None:
        spec = self.spec
        if spec.node_type:
            self.params["ag_node_type"] = spec.node_type
            candidates = self.scope.nodes_of_type_candidates("ag_node_type")
            visible = self.scope.node_visible("x.id")
            self.params.update(merge_params(candidates, visible))
            self.ctes.append(f"typed_nodes AS MATERIALIZED ({candidates})")
            self.ctes.append(f"population AS MATERIALIZED (SELECT x.id AS unit FROM typed_nodes x WHERE {visible})")
            return
        if spec.via is not None:
            self._population_via(edge_gate, spec.via)
            return
        gate = edge_gate(
            self.scope,
            all_collections=True,
            materialized=True,
            pin=self.scope.edges_of_type_candidates(spec.edge_type or "", spec.src_id, spec.dst_id),
        )
        selected = gated_edges_select(spec.src_type, spec.dst_type)
        endpoint = self.scope.node_visible("x.id")
        self.params.update(merge_params(gate, selected, endpoint))
        unit = {"edge": "ge.id", "src": "ge.src", "dst": "ge.dst"}[spec.of]
        self.ctes.append(str(gate).strip())
        self.ctes.append(f"gated AS MATERIALIZED ({selected})")
        self.ctes.append("endpoints AS MATERIALIZED (SELECT src AS id FROM gated UNION SELECT dst FROM gated)")
        self.ctes.append(f"visible_endpoints AS MATERIALIZED (SELECT x.id FROM endpoints x WHERE {endpoint})")
        self.ctes.append(
            f"""population AS MATERIALIZED (
                SELECT {unit} AS unit, ge.id AS edge_id, ge.src, ge.dst
                FROM gated ge
                JOIN visible_endpoints vs ON vs.id = ge.src
                JOIN visible_endpoints vd ON vd.id = ge.dst
            )"""
        )

    def _population_via(self, edge_gate: Callable[..., Sql], via: Via) -> None:
        spec = self.spec
        gate = edge_gate(
            self.scope,
            all_collections=True,
            materialized=True,
            pin=self.scope.edges_with_second_hop_candidates(
                spec.edge_type or "",
                spec.src_id,
                spec.dst_id,
                via_type=via.edge_type,
                from_side=via.from_side,
                far_id=via.far_id,
            ),
        )
        self.params["ag_edge_type"] = spec.edge_type
        self.params["ag_via_type"] = via.edge_type
        selected = gated_edges_select(spec.src_type, spec.dst_type, type_bind="ag_edge_type")
        selected_via = gated_edges_select(None, None, type_bind="ag_via_type")
        endpoint = self.scope.node_visible("x.id")
        self.params.update(merge_params(gate, selected, selected_via, endpoint))
        unit = {"edge": "ge.id", "src": "ge.src", "dst": "ge.dst"}[spec.of]
        reach: list[str] = []
        if via.far_id:
            self.params["ag_far_id"] = via.far_id
            reach.append("h.far = :ag_far_id")
        if via.far_type:
            self.params["ag_far_type"] = via.far_type
            reach.append(f"h.far IN ({nodes_of_type_among('SELECT far FROM hops', 'ag_far_type')})")
        self.ctes.append(str(gate).strip())
        self.ctes.append(f"gated AS MATERIALIZED ({selected})")
        self.ctes.append(f"gated_via AS MATERIALIZED ({selected_via})")
        self.ctes.append("first_ends AS MATERIALIZED (SELECT src AS id FROM gated UNION SELECT dst FROM gated)")
        self.ctes.append(f"first_visible AS MATERIALIZED (SELECT x.id FROM first_ends x WHERE {endpoint})")
        self.ctes.append(
            f"""first_hop AS MATERIALIZED (
                SELECT {unit} AS unit, ge.id AS edge_id, ge.src, ge.dst, ge.{via.from_side} AS near
                FROM gated ge
                JOIN first_visible vs ON vs.id = ge.src
                JOIN first_visible vd ON vd.id = ge.dst
            )"""
        )
        self.ctes.append(
            """hops AS MATERIALIZED (
                SELECT f.edge_id, gv.id AS via_id, gv.dst AS far
                FROM first_hop f JOIN gated_via gv ON gv.src = f.near
                WHERE gv.id <> f.edge_id
                UNION ALL
                SELECT f.edge_id, gv.id, gv.src
                FROM first_hop f JOIN gated_via gv ON gv.dst = f.near
                WHERE gv.id <> f.edge_id AND gv.src <> f.near
            )"""
        )
        self.ctes.append(
            f"""reached AS MATERIALIZED (
                SELECT h.edge_id, h.via_id, h.far FROM hops h WHERE {" AND ".join(reach) or "TRUE"}
            )"""
        )
        self.ctes.append(
            """far_ends AS MATERIALIZED (
                SELECT DISTINCT far AS id FROM reached WHERE far NOT IN (SELECT id FROM first_ends)
            )"""
        )
        self.ctes.append(
            f"""far_visible AS MATERIALIZED (
                SELECT id FROM first_visible
                UNION ALL
                SELECT x.id FROM far_ends x WHERE {endpoint}
            )"""
        )
        self.ctes.append(
            """population AS MATERIALIZED (
                SELECT f.unit, f.edge_id, f.src, f.dst, r.via_id, r.far
                FROM first_hop f
                LEFT JOIN (reached r JOIN far_visible fv ON fv.id = r.far) ON r.edge_id = f.edge_id
            )"""
        )

    def _row_attributes(self) -> str:
        if not self.spec.row_attributes:
            return "NULL::jsonb"
        kind = "edge" if self.spec.of == "edge" else "fact"
        pairs = []
        for index, name in enumerate(self.spec.row_attributes):
            attr_bind = self._bind(name, "ra")
            claims = self.scope.attribute_claims(
                kind=kind,
                subjects="SELECT DISTINCT unit AS subject_id FROM row_page",
                attr_bind=attr_bind,
                period_clause="",
                provisional=graph_document_status.provisional_sql("c") if self.status_on else None,
            )
            self.params.update(claims.params)
            self.ctes.append(f"ra{index}_claims AS MATERIALIZED ({claims})")
            values = f"ra{index}_claims"
            if self.status_on:
                values = f"ra{index}_kept"
                self.ctes.append(
                    f"""ra{index}_kept AS MATERIALIZED (
                        SELECT k.* FROM (
                            SELECT c.*, bool_and(c.provisional) OVER (PARTITION BY c.subject_id) AS only_provisional
                            FROM ra{index}_claims c
                        ) k
                        WHERE NOT k.provisional OR k.only_provisional
                    )"""
                )
            self.ctes.append(
                f"""ra{index} AS MATERIALIZED (
                    SELECT subject_id,
                           CASE WHEN COUNT(DISTINCT COALESCE(trim_scale({_numeric_sql("val")})::text, val::text)) > 1
                                THEN jsonb_build_object('conflicted', TRUE)
                                ELSE (array_agg(val ORDER BY jsonb_typeof(val) = 'number' DESC))[1] END AS val
                    FROM {values} GROUP BY subject_id
                )"""
            )
            pairs.append(
                f"CAST(:{attr_bind} AS text), (SELECT ra{index}.val FROM ra{index} WHERE ra{index}.subject_id = rp.unit)"
            )
        return f"jsonb_strip_nulls(jsonb_build_object({', '.join(pairs)}))"

    def _filter(self, item: RangeFilter) -> None:
        if item.op not in FILTER_OPS:
            self._typed_filter(item)
            return
        alias = self._value_cte(item.attribute)
        self.missing.append(f"{alias}.subject_id IS NULL")
        bind = self._bind(item.value, "fv")
        if item.op in RANGE_OPS:
            self.unparsed.append(f"{alias}.num IS NULL")
            self.failed.append(f"({alias}.n = 1 AND NOT ({alias}.num {RANGE_OPS[item.op]} CAST(:{bind} AS numeric)))")
        elif isinstance(item.value, (int, float)) and not isinstance(item.value, bool):
            self.failed.append(f"({alias}.n = 1 AND {alias}.num IS DISTINCT FROM CAST(:{bind} AS numeric))")
        else:
            self.params[bind] = str(item.value).lower() if isinstance(item.value, bool) else str(item.value)
            self.failed.append(f"({alias}.n = 1 AND {alias}.canon <> :{bind})")

    def _typed_filter(self, item: RangeFilter) -> None:
        condition = typed_filters.condition(item.op, item.value)
        declared = self._declared(item.attribute)
        if declared is None or not condition.fits(declared):
            where = f"for this read's `{item.attribute.on}`"
            raise ValueError(typed_filters.misfit(condition, item.attribute.name, declared, where))
        bind = self._bind(condition.param(declared), "fv")
        alias = self._value_cte(item.attribute, contains=bind if item.op in typed_filters.LIST_OPS else None)
        self.missing.append(f"{alias}.subject_id IS NULL")
        if item.op in typed_filters.LIST_OPS:
            self.unparsed.append(f"NOT COALESCE({alias}.listed, FALSE)")
            self.failed.append(f"({alias}.n = 1 AND {alias}.listed AND NOT COALESCE({alias}.hit, FALSE))")
            return
        column = "num" if item.op in typed_filters.NUMBER_OPS else ("day" if declared.kind == DATE else "at")
        self.unparsed.append(f"{alias}.{column} IS NULL")
        self.failed.append(f"({alias}.n = 1 AND NOT ({condition.sql(alias, bind, declared)}))")

    def _presence_cte(self) -> None:
        kind, column = ("fact", "unit") if self.spec.node_type else ("edge", "edge_id")
        claims = self.scope.attribute_claims(
            kind=kind,
            subjects=f"SELECT DISTINCT {column} AS subject_id FROM population",
            attr_bind=None,
            period_clause="",
            provisional=graph_document_status.provisional_sql("c"),
        )
        self.params.update(claims.params)
        self.ctes.append(
            f"presence AS MATERIALIZED (SELECT subject_id, bool_and(provisional) AS provisional FROM ({claims}) pc "
            "GROUP BY subject_id)"
        )
        self.joins.append(f"LEFT JOIN presence ON presence.subject_id = p.{column}")
        self.provisional.append("COALESCE(presence.provisional, FALSE)")
        if self.spec.via is None:
            return
        via_claims = self.scope.attribute_claims(
            kind="edge",
            subjects="SELECT DISTINCT via_id AS subject_id FROM population WHERE via_id IS NOT NULL",
            attr_bind=None,
            period_clause="",
            provisional=graph_document_status.provisional_sql("c"),
        )
        self.params.update(via_claims.params)
        self.ctes.append(
            f"via_presence AS MATERIALIZED (SELECT subject_id, bool_and(provisional) AS provisional "
            f"FROM ({via_claims}) vc GROUP BY subject_id)"
        )
        self.joins.append("LEFT JOIN via_presence ON via_presence.subject_id = p.via_id")
        self.provisional.append("COALESCE(via_presence.provisional, FALSE)")

    def build(self, edge_gate: Callable[..., Sql]) -> sa.TextClause:
        spec = self.spec
        self._population(edge_gate)
        if self.status_on:
            self._presence_cte()
        measure = "NULL::numeric"
        if spec.attribute:
            on = "node" if spec.node_type else spec.of
            ref = AttributeRef(spec.attribute, on, spec.period)
            alias = self._value_cte(ref)
            self.missing.append(f"{alias}.subject_id IS NULL")
            self.unparsed.append(f"{alias}.num IS NULL")
            measure = f"{alias}.num"
            units = [f"{alias}.unit"] if self._declared(ref) is not None else []
            if spec.divided_by:
                divisor_ref = AttributeRef(spec.divided_by, on, spec.period)
                divisor = self._value_cte(divisor_ref)
                self.missing.append(f"{divisor}.subject_id IS NULL")
                self.unparsed.extend((f"{divisor}.num IS NULL", f"{divisor}.num = 0"))
                measure = f"{alias}.num / NULLIF({divisor}.num, 0)"
                if self._declared(divisor_ref) is not None:
                    units = [units[0] if units else "NULL::text", f"{divisor}.unit"]
            if len(units) == 2:
                self.measure_unit = f"CASE WHEN {units[0]} IS NULL AND {units[1]} IS NULL THEN NULL ELSE COALESCE({units[0]}, '?') || '/' || COALESCE({units[1]}, '?') END"
            elif units:
                self.measure_unit = units[0]
        for item in spec.filters:
            self._filter(item)
        group = "NULL::text"
        if spec.group_by is not None and spec.group_by.attribute is not None:
            group = f"{self._value_cte(spec.group_by.attribute)}.canon"
        elif spec.group_by is not None:
            group = self._column(spec.group_by.node or "")

        def any_of(clauses: list[str]) -> str:
            return " OR ".join(clauses) or "FALSE"

        no_via = "p.via_id IS NULL" if spec.via is not None else "FALSE"
        if spec.via is not None and spec.via.far_id:
            self.failed.append(no_via)
        src_dst = (
            "p.edge_id, p.src, p.dst"
            if spec.edge_type
            else "NULL::text AS edge_id, NULL::text AS src, NULL::text AS dst"
        )
        mu_select = f", {self.measure_unit} AS mu" if self.measure_unit else ""
        mu_carry = f", MIN(mu) FILTER (WHERE status = {_COUNTED}) AS mu" if self.measure_unit else ""
        provisional = any_of(self.provisional)
        leave_out = provisional if self.status_on and not spec.include_provisional else "FALSE"
        self.ctes.append(
            f"""classified AS MATERIALIZED (
                SELECT p.unit, {group} AS grp, {measure} AS value{mu_select}, {src_dst}, ({provisional}) AS prov,
                       CASE
                         WHEN {any_of(self.failed)} THEN {_FILTERED}
                         WHEN {no_via} THEN {_NO_VIA}
                         WHEN {any_of(self.missing)} THEN {_NO_VALUE}
                         WHEN {leave_out} THEN {_PROVISIONAL}
                         WHEN {any_of(self.conflicted)} THEN {_CONFLICTED}
                         WHEN {any_of(self.unparsed)} THEN {_UNPARSED}
                         ELSE {_COUNTED}
                       END AS status
                FROM population p
                {" ".join(self.joins)}
            )"""
        )
        self.ctes.append(
            f"""facts AS MATERIALIZED (
                SELECT unit, grp, MIN(status) AS status, MIN(value) FILTER (WHERE status = {_COUNTED}) AS value{mu_carry},
                       MIN(edge_id) AS edge_id, MIN(src) AS src, MIN(dst) AS dst,
                       COALESCE(bool_and(prov) FILTER (WHERE status IN ({_COUNTED}, {_PROVISIONAL})), FALSE) AS prov
                FROM classified GROUP BY unit, grp
            )"""
        )
        self.ctes.append(
            f"""units AS MATERIALIZED (
                SELECT unit, MIN(status) AS status, MIN(value) AS value{", MIN(mu) AS mu" if self.measure_unit else ""},
                       COALESCE(bool_and(prov) FILTER (WHERE status IN ({_COUNTED}, {_PROVISIONAL})), FALSE) AS prov
                FROM facts GROUP BY unit
            )"""
        )
        provisional_count = f"(status = {_PROVISIONAL} OR (status = {_COUNTED} AND prov))"
        metric = _metric_sql(spec.metric)
        value_sql = f"trim_scale(({metric})::numeric)::text"
        group_value = f"{value_sql} AS value"
        unit_select = ""
        if self.measure_unit:
            mixed = (
                f"(COUNT(DISTINCT mu) FILTER (WHERE status = {_COUNTED})"
                f" + MAX(CASE WHEN status = {_COUNTED} AND mu IS NULL THEN 1 ELSE 0 END)) > 1"
            )
            self.ctes.append(
                f"""unit_stats AS (
                    SELECT mu, COUNT(*) AS counted, trim_scale(({metric})::numeric)::text AS value
                    FROM units WHERE status = {_COUNTED} GROUP BY mu
                )"""
            )
            unit_select = (
                "\n              (SELECT COALESCE(jsonb_agg(jsonb_build_object('unit', us.mu, 'counted', us.counted, 'value', us.value)"
                " ORDER BY us.mu NULLS FIRST), '[]'::jsonb) FROM unit_stats us) AS units,"
            )
            value_sql = f"CASE WHEN {mixed} THEN NULL ELSE {value_sql} END"
            group_value = f"{mixed} AS mixed_units, {value_sql} AS value"
        self.params["ag_page"] = spec.limit + 1
        group_after = _decode_cursor(spec.groups_after) if spec.groups_after else None
        self.params["ag_groups_paged"] = spec.groups_after is not None
        self.params["ag_groups_after_set"] = group_after is not None
        self.params["ag_groups_after"] = group_after or ""
        unit_after, row_group_after = _decode_cursor(spec.rows_after) if spec.rows_after else (None, None)
        self.params["ag_rows_after_unit"] = unit_after
        self.params["ag_rows_after_group_set"] = row_group_after is not None
        self.params["ag_rows_after_group"] = row_group_after or ""
        self.ctes.append(
            f"""group_stats AS (
                SELECT grp,
                       COUNT(*) FILTER (WHERE status = {_COUNTED}) AS counted,
                       COUNT(*) FILTER (WHERE status = {_CONFLICTED}) AS conflicted,
                       COUNT(*) FILTER (WHERE status = {_UNPARSED}) AS unparsed,
                       COUNT(*) FILTER (WHERE status = {_NO_VALUE}) AS no_value,
                       COUNT(*) FILTER (WHERE status = {_NO_VIA}) AS no_via,
                       COUNT(*) FILTER (WHERE {provisional_count}) AS provisional,
                       {group_value}
                FROM facts WHERE status <> {_FILTERED} GROUP BY grp
            )"""
        )
        self.ctes.append(
            """group_page AS (
                SELECT * FROM group_stats
                WHERE NOT CAST(:ag_groups_paged AS boolean)
                   OR (grp IS NOT NULL, COALESCE(grp, ''))
                      > (CAST(:ag_groups_after_set AS boolean), CAST(:ag_groups_after AS text))
                ORDER BY grp IS NOT NULL, COALESCE(grp, '')
                LIMIT :ag_page
            )"""
        )
        self.ctes.append(
            f"""row_page AS (
                SELECT unit, grp, trim_scale(value)::text AS value, edge_id, src, dst, prov{", mu" if self.measure_unit else ""}
                FROM facts
                WHERE status = {_COUNTED}
                  AND (CAST(:ag_rows_after_unit AS text) IS NULL
                       OR (unit, grp IS NOT NULL, COALESCE(grp, ''))
                          > (CAST(:ag_rows_after_unit AS text), CAST(:ag_rows_after_group_set AS boolean),
                             CAST(:ag_rows_after_group AS text)))
                ORDER BY unit, grp IS NOT NULL, COALESCE(grp, '')
                LIMIT :ag_page
            )"""
        )
        row_unit = ", 'unit', rp.mu" if self.measure_unit else ""
        group_units = ", 'mixed_units', gp.mixed_units" if self.measure_unit else ""
        names = self.scope.readable_alias_names("rp.unit") if spec.of != "edge" else Sql("NULL::jsonb")
        self.params.update(names.params)
        attributes = self._row_attributes()
        row_json = (
            f"jsonb_build_object('id', rp.unit, 'group', rp.grp, 'value', rp.value, "
            f"'src', rp.src, 'dst', rp.dst, 'aliases', {names}, 'attributes', {attributes}, 'provisional', rp.prov"
            f"{row_unit})"
        )
        group_no_via = ", 'no_via', gp.no_via" if spec.via is not None else ""
        group_json = (
            "jsonb_build_object('group', gp.grp, 'value', gp.value, 'counted', gp.counted, "
            "'conflicted', gp.conflicted, 'unparsed', gp.unparsed, 'no_value', gp.no_value, "
            f"'provisional', gp.provisional{group_no_via}{group_units})"
        )
        return sa.text(
            f"""WITH {", ".join(self.ctes)}
            SELECT
              (SELECT COUNT(*) FROM units WHERE status = {_COUNTED}) AS counted,
              (SELECT COUNT(*) FROM units WHERE status = {_CONFLICTED}) AS conflicted,
              (SELECT COUNT(*) FROM units WHERE status = {_UNPARSED}) AS unparsed,
              (SELECT COUNT(*) FROM units WHERE status = {_NO_VALUE}) AS no_value,
              (SELECT COUNT(*) FROM units WHERE status = {_NO_VIA}) AS no_via,
              (SELECT COUNT(*) FROM units WHERE {provisional_count}) AS provisional,
              (SELECT {value_sql} FROM units) AS value,{unit_select}
              (SELECT COUNT(*) FROM group_stats) AS group_count,
              (SELECT COALESCE(jsonb_agg({group_json} ORDER BY gp.grp IS NOT NULL, COALESCE(gp.grp, '')), '[]'::jsonb) FROM group_page gp) AS groups,
              (SELECT COALESCE(jsonb_agg({row_json} ORDER BY rp.unit, rp.grp IS NOT NULL, COALESCE(rp.grp, '')), '[]'::jsonb) FROM row_page rp) AS rows
            """
        )


def _numeric_sql(val: str) -> str:
    text = f"({val} #>> ARRAY[]::text[])"
    return (
        f"CASE WHEN jsonb_typeof({val}) = 'number' THEN {text}::numeric "
        f"WHEN jsonb_typeof({val}) = 'string' AND {text} ~ '{PLAIN_NUMBER}' THEN {text}::numeric END"
    )


def _canonical_sql(val: str, num: str) -> str:
    return f"COALESCE(trim_scale({num})::text, {val} #>> ARRAY[]::text[])"


def _typed_parsed_sql(alias: str, attr_bind: str, declared: Declared, contains: str | None, status_on: bool) -> str:
    scalar = not declared.is_list
    number = scalar and declared.kind in (NUMBER, INTEGER)
    num = "cv.num" if number else "NULL::numeric"
    unit = "cv.unit" if number else "NULL::text"
    day = "cv.day" if scalar and declared.kind == DATE else "NULL::date"
    at = "cv.at" if scalar and declared.kind == DATETIME else "NULL::timestamptz"
    hit = "NULL::boolean"
    listed = "jsonb_typeof(k.val) = 'array'"
    if contains is not None:
        items = f"SELECT 1 FROM claim_values ci WHERE ci.claim_id = k.claim_id AND ci.key = :{attr_bind}"
        hit = f"EXISTS ({items} AND ci.item = :{contains})"
        listed = (
            f"CASE WHEN {listed} THEN jsonb_array_length(k.val) = 0 OR EXISTS ({items} AND ci.item IS NOT NULL)"
            " ELSE FALSE END"
        )
    parsed = "COALESCE(trim_scale(cv.num)::text || ' ' || COALESCE(cv.unit, ''), cv.day::text, cv.at::text)"
    canon = f"COALESCE({parsed}, k.val #>> ARRAY[]::text[])" if scalar else "k.val::text"
    status = ", k.provisional" if status_on else ""
    return (
        f"SELECT k.subject_id, k.val{status}, {num} AS num, {unit} AS unit, {day} AS day, {at} AS at, {hit} AS hit,"
        f" {listed} AS listed, {canon} AS canon_typed"
        f" FROM {alias}_claims k"
        f" LEFT JOIN claim_values cv ON cv.claim_id = k.claim_id AND cv.key = :{attr_bind} AND cv.ord = 0"
    )


def _metric_sql(metric: str) -> str:
    counted = f"status = {_COUNTED}"
    if metric == "count":
        return f"COUNT(*) FILTER (WHERE {counted})"
    if metric == "median":
        ordered = f"array_agg(value ORDER BY value) FILTER (WHERE {counted})"
        n = f"COUNT(*) FILTER (WHERE {counted})"
        return f"(({ordered})[(({n} + 1) / 2)::int] + ({ordered})[(({n} + 2) / 2)::int]) / 2"
    return f"{metric.upper()}(value) FILTER (WHERE {counted})"


def _encode_cursor(value: Any) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode()


def _decode_cursor(cursor: str) -> Any:
    try:
        return json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except (binascii.Error, ValueError) as exc:
        raise ValueError("that paging cursor isn't valid; use the one from the last answer") from exc


def row_cursor(row: dict[str, Any]) -> str:
    return _encode_cursor([row["id"], row.get("group")])


def group_cursor(group: dict[str, Any]) -> str:
    return _encode_cursor(group.get("group"))


def _number(text: str | None) -> int | float | str | None:
    if text is None:
        return None
    value = Decimal(text)
    if value == value.to_integral_value():
        return int(value)
    as_float = float(value)
    return as_float if math.isfinite(as_float) else text


def _clean_row(row: dict[str, Any], *, edge_unit: bool, status_on: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"id": row["id"]}
    if status_on and row.get("provisional"):
        out["provisional"] = True
    if row.get("value") is not None:
        out["value"] = _number(row["value"])
    if row.get("unit") is not None:
        out["unit"] = row["unit"]
    if row.get("group") is not None:
        out["group"] = row["group"]
    if edge_unit:
        out["src"], out["dst"] = row.get("src"), row.get("dst")
    elif row.get("aliases") is not None:
        out["aliases"] = without_source_node_keys(row["aliases"] or [])
    if row.get("attributes") is not None:
        out["attributes"] = row["attributes"]
    return out


def read(engine: Engine, scope: ReadScope, spec: AggregateSpec, *, edge_gate: Callable[..., Sql]) -> dict[str, Any]:
    from src.repositories.graph_pg import _STATEMENT_TIMEOUT_MS

    validate(spec)
    if scope.sp_enforced:
        _refuse_in_document_mode(scope)
    builder = _Builder(scope, spec)
    statement = builder.build(edge_gate)
    with _slot(), read_timeout_hint("aggregate read", "graph_aggregate_timeout"), engine.begin() as conn:
        conn.execute(sa.text(f"SET LOCAL statement_timeout = {_STATEMENT_TIMEOUT_MS}"))
        conn.execute(sa.text("SET LOCAL plan_cache_mode = force_custom_plan"))
        row = conn.execute(statement, builder.params).mappings().one()
    return _result(spec, row, status_on=builder.status_on)


def _decoded(value: Any) -> list[dict[str, Any]]:
    return json.loads(value) if isinstance(value, str) else list(value)


def _clean_group(group: dict[str, Any], *, status_on: bool) -> dict[str, Any]:
    out = {**group, "value": _number(group.get("value"))}
    if not out.get("mixed_units"):
        out.pop("mixed_units", None)
    if not status_on:
        out.pop("provisional", None)
    return out


def _result(spec: AggregateSpec, row: Any, *, status_on: bool = False) -> dict[str, Any]:
    edge_unit = spec.of == "edge"
    raw_rows = _decoded(row["rows"])
    page, more_rows = raw_rows[: spec.limit], len(raw_rows) > spec.limit
    rows = [_clean_row(r, edge_unit=edge_unit, status_on=status_on) for r in page]
    result: dict[str, Any] = {
        "metric": spec.metric,
        "value": _number(row["value"]),
        "counted": int(row["counted"]),
        "conflicted": int(row["conflicted"]),
        "unparsed": int(row["unparsed"]),
        "no_value": int(row["no_value"]),
        "exact_over": "caller_readable",
        "scope_note": SCOPE_NOTE,
        "rows": rows,
        "rows_truncated": more_rows,
        "next_rows_after": row_cursor(rows[-1]) if more_rows and rows else None,
    }
    if status_on:
        result.update(provisional=int(row["provisional"]), provisional_included=spec.include_provisional)
    units = row["units"] if "units" in row.keys() else None
    if units is not None:
        result["units"] = [{**u, "value": _number(u.get("value"))} for u in _decoded(units)]
        if len(result["units"]) > 1 and spec.metric != "count":
            result["scope_note"] = result["scope_note"] + UNITS_NOTE
    if spec.via is not None:
        result["no_via"] = int(row["no_via"])
        result["scope_note"] = SCOPE_NOTE + VIA_NOTE
    if spec.group_by is not None:
        raw_groups = _decoded(row["groups"])
        groups = [_clean_group(g, status_on=status_on) for g in raw_groups[: spec.limit]]
        more_groups = len(raw_groups) > spec.limit
        result.update(
            group_count=int(row["group_count"]),
            groups=groups,
            groups_truncated=more_groups,
            next_groups_after=group_cursor(groups[-1]) if more_groups and groups else None,
        )
        if _groups_overlap(spec):
            result["groups_overlap"] = True
    return result


def _groups_overlap(spec: AggregateSpec) -> bool:
    group = spec.group_by
    if spec.via is None or group is None:
        return False
    return group.node == "far" or (group.attribute is not None and group.attribute.on in VIA_SIDES)
