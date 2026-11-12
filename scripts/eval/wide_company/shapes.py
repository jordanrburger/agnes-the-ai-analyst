from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from statistics import median
from typing import Any

from scripts.eval.corpus_helpers.vocab import slugify
from scripts.eval.wide_company.world import (
    CATEGORIES,
    CERTIFICATIONS,
    COUNTRIES,
    FISCAL_YEARS,
    REGIONS,
    TEAMS,
    Fact,
    View,
    World,
)

LIST_CAP = 100
BUDGET_RANGES = ((50_000, 500_000), (100_000, 800_000), (200_000, 1_000_000))
PRICE_RANGES = ((50, 300), (100, 500), (200, 700))
COST_RANGES = ((10_000, 200_000), (50_000, 300_000))
TOP_TIER = "Tier 1"
SLICE_1_SHAPES = frozenset({1, 3, 4, 5, 6, 7, 9})


@dataclass(frozen=True)
class Result:
    question: str
    answer: dict[str, Any]
    facts: tuple[Fact, ...]


@dataclass(frozen=True)
class Shape:
    number: int
    name: str
    description: str
    must_read: tuple[str, ...]
    candidates: Callable[[World], list[list[Any]]]
    compute: Callable[[View, list[Any]], Result | None]


def _objects(facts: Iterable[Fact]) -> list[str]:
    return sorted({str(f.object) for f in facts})


def _subjects(facts: Iterable[Fact]) -> list[str]:
    return sorted({f.subject for f in facts})


def _money(value: float) -> str:
    return f"${value:,.2f}"


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 2)


def _result(question: str, answer: dict[str, Any], facts: Iterable[Fact]) -> Result | None:
    rows = tuple(sorted({f.id: f for f in facts}.values(), key=lambda f: f.id))
    return Result(question, answer, rows) if rows else None


def count_answer(value: int) -> dict[str, Any]:
    return {"kind": "count", "value": value}


def number_answer(value: float, tolerance: float) -> dict[str, Any]:
    return {"kind": "number", "value": value, "tolerance": tolerance}


def _materials(world: World) -> list[list[Any]]:
    return [[m.id] for m in world.of_type("material")]


def _material_pairs(world: World) -> list[list[Any]]:
    ids = sorted(m.id for m in world.of_type("material"))
    return [[a, b] for i, a in enumerate(ids) for b in ids[i + 1 :]]


def _material_years(world: World) -> list[list[Any]]:
    return [[m.id, year] for m in world.of_type("material") for year in FISCAL_YEARS]


def shape_count(view: View, params: list[Any]) -> Result | None:
    material = params[0]
    uses = view.to("uses", material)
    if not uses:
        return None
    name = view.world.name(material)
    return _result(f"How many products use {name}?", count_answer(len(_subjects(uses))), uses)


def shape_union(view: View, params: list[Any]) -> Result | None:
    first, second = params
    uses = [*view.to("uses", first), *view.to("uses", second)]
    if not view.to("uses", first) or not view.to("uses", second):
        return None
    names = [view.world.name(first), view.world.name(second)]
    return _result(f"How many products use {names[0]} or {names[1]}?", count_answer(len(_subjects(uses))), uses)


def shape_node_average(view: View, params: list[Any]) -> Result | None:
    material = params[0]
    supplies = view.to("supplies", material)
    facts = list(supplies)
    values = []
    for supplier in _subjects(supplies):
        headcount = view.one("employees", supplier)
        if headcount is None:
            return None
        facts.append(headcount)
        values.append(float(headcount.value))
    if not values:
        return None
    name = view.world.name(material)
    question = f"What is the average headcount of the suppliers of {name}?"
    return _result(question, number_answer(_mean(values), 0.5), facts)


def shape_project_average(view: View, params: list[Any]) -> Result | None:
    material = params[0]
    evaluated = view.to("evaluated_material", material)
    facts = list(evaluated)
    values = []
    for project in _subjects(evaluated):
        budget = view.one("budget", project)
        if budget is None:
            return None
        facts.append(budget)
        values.append(float(budget.value))
    if not values:
        return None
    name = view.world.name(material)
    return _result(
        f"What is the average budget of the projects that evaluated {name}?",
        number_answer(_mean(values), 1.0),
        facts,
    )


def shape_edge_average(view: View, params: list[Any]) -> Result | None:
    material, year = params
    supplies = view.to("supplies", material)
    facts = list(supplies)
    values = []
    for supplier in _subjects(supplies):
        cost = view.in_period("yearly_cost", supplier, year, material)
        if cost is None:
            return None
        facts.append(cost)
        values.append(float(cost.value))
    if not values:
        return None
    name = view.world.name(material)
    return _result(
        f"What was the average yearly contract cost for {name} in FY{year}, across its suppliers?",
        number_answer(_mean(values), 1.0),
        facts,
    )


def shape_list(view: View, params: list[Any]) -> Result | None:
    material = params[0]
    uses = view.to("uses", material)
    if not uses or len(uses) > LIST_CAP:
        return None
    items = sorted(view.world.name(f.subject) for f in uses)
    name = view.world.name(material)
    return _result(f"List every product that uses {name}.", {"kind": "list", "items": items}, uses)


def _region_years(_: World) -> list[list[Any]]:
    return [[region, year] for region in REGIONS for year in FISCAL_YEARS]


def shape_period_benchmark(view: View, params: list[Any]) -> Result | None:
    region, year = params
    rows = view.valued("region", region)
    facts = list(rows)
    total = 0.0
    for store in _subjects(rows):
        sales = view.in_period("sales", store, year)
        if sales is None:
            return None
        facts.append(sales)
        total += float(sales.value)
    if not rows:
        return None
    return _result(
        f"What were total sales across the stores in the {region} region in FY{year}?",
        number_answer(total, 1.0),
        facts,
    )


def _cert_countries(_: World) -> list[list[Any]]:
    return [[cert, country] for cert in CERTIFICATIONS for country in COUNTRIES]


def shape_intersection(view: View, params: list[Any]) -> Result | None:
    cert, country = params
    based = view.valued("country", country)
    facts = list(based)
    people: set[str] = set()
    for supplier in _subjects(based):
        for evaluated in view.to("evaluated_supplier", supplier):
            facts.append(evaluated)
            for link in [*view.of("lead", evaluated.subject), *view.of("member", evaluated.subject)]:
                facts.append(link)
                people.add(str(link.object))
    holders = 0
    for person in sorted(people):
        certifications = view.of("certification", person)
        facts.extend(certifications)
        holders += any(c.value == cert for c in certifications)
    if not holders:
        return None
    return _result(
        f"How many staff hold the {cert} certification and have worked on a project that evaluated a supplier "
        f"based in {country}?",
        count_answer(holders),
        facts,
    )


def shape_filter_relationship(view: View, params: list[Any]) -> Result | None:
    material = params[0]
    supplies = view.to("supplies", material)
    facts = list(supplies)
    matches = 0
    for supplier in _subjects(supplies):
        tier = view.latest("tier", supplier)
        if tier is None:
            return None
        facts.append(tier)
        matches += tier.value == TOP_TIER
    if not matches:
        return None
    name = view.world.name(material)
    return _result(f"How many suppliers currently rated {TOP_TIER} supply {name}?", count_answer(matches), facts)


def shape_group_by(view: View, params: list[Any]) -> Result | None:
    material = params[0]
    supplies = view.to("supplies", material)
    facts = list(supplies)
    groups: Counter[str] = Counter()
    for supplier in _subjects(supplies):
        country = view.one("country", supplier)
        if country is None:
            return None
        facts.append(country)
        groups[str(country.value)] += 1
    if not groups:
        return None
    name = view.world.name(material)
    return _result(
        f"How many suppliers of {name} are based in each country?",
        {"kind": "groups", "groups": dict(sorted(groups.items()))},
        facts,
    )


def _material_team_ranges(world: World) -> list[list[Any]]:
    return [[m.id, team, *budget] for m in world.of_type("material") for team in TEAMS for budget in BUDGET_RANGES]


def shape_median_range(view: View, params: list[Any]) -> Result | None:
    material, team, low, high = params
    evaluated = view.to("evaluated_material", material)
    facts = list(evaluated)
    values = []
    for project in _subjects(evaluated):
        budget = view.one("budget", project)
        lead = view.one("lead", project)
        if budget is None or lead is None:
            return None
        membership = view.one("team", str(lead.object))
        if membership is None:
            return None
        facts += [budget, lead, membership]
        if membership.value == team and low <= budget.value <= high:
            values.append(float(budget.value))
    if not values:
        return None
    name = view.world.name(material)
    return _result(
        f"What is the median budget of projects that evaluated {name}, led by someone in the {team} team, "
        f"with a budget between {_money(low)} and {_money(high)}?",
        number_answer(round(float(median(values)), 2), 1.0),
        facts,
    )


def _supplier_price_ranges(world: World) -> list[list[Any]]:
    return [
        [s.id, year, *prices] for s in world.of_type("supplier") for year in FISCAL_YEARS for prices in PRICE_RANGES
    ]


def shape_range_join(view: View, params: list[Any]) -> Result | None:
    supplier, year, low, high = params
    supplies = view.of("supplies", supplier)
    facts = list(supplies)
    products: set[str] = set()
    for material in _objects(supplies):
        uses = view.to("uses", material)
        facts.extend(uses)
        products.update(f.subject for f in uses)
    matches = 0
    for product in sorted(products):
        price = view.in_period("price", product, year)
        if price is None:
            return None
        facts.append(price)
        matches += low <= price.value <= high
    if not matches:
        return None
    name = view.world.name(supplier)
    return _result(
        f"How many products priced between {_money(low)} and {_money(high)} in FY{year} use a material supplied "
        f"by {name}?",
        count_answer(matches),
        facts,
    )


def _pairs_and_costs(world: World) -> list[list[Any]]:
    return [pair + list(cost) for pair in _material_pairs(world) for cost in COST_RANGES]


def shape_latest_or_range(view: View, params: list[Any]) -> Result | None:
    first, second, low, high = params
    uses = [*view.to("uses", first), *view.to("uses", second)]
    facts = list(uses)
    candidates: list[tuple[str, str, str]] = []
    for product in _subjects(uses):
        for link in view.to("incident_product", product):
            when = view.one("incident_date", link.subject)
            cost = view.one("incident_cost", link.subject)
            if when is None or cost is None:
                return None
            facts += [link, when, cost]
            if low <= cost.value <= high:
                candidates.append((str(when.value), link.subject, product))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
        return None
    when_text, incident, product = candidates[0]
    names = [view.world.name(first), view.world.name(second)]
    return _result(
        f"What is the most recent incident costing between {_money(low)} and {_money(high)} on a product that "
        f"uses {names[0]} or {names[1]}? Give the incident, the product and the date.",
        {
            "kind": "record",
            "fields": {"incident": view.world.name(incident), "product": view.world.name(product), "date": when_text},
        },
        facts,
    )


def _products(world: World) -> list[list[Any]]:
    return [[p.id] for p in world.of_type("product")]


def project_document(world: World, project: str) -> str:
    return f"{slugify(f'Project brief: {world.name(project)}')}.md"


def shape_latest_three_hops(view: View, params: list[Any]) -> Result | None:
    product = params[0]
    uses = view.of("uses", product)
    facts = list(uses)
    candidates: list[tuple[str, str]] = []
    for material in _objects(uses):
        supplies = view.to("supplies", material)
        facts.extend(supplies)
        for supplier in _subjects(supplies):
            for evaluated in view.to("evaluated_supplier", supplier):
                started = view.one("started", evaluated.subject)
                if started is None:
                    return None
                facts += [evaluated, started]
                candidates.append((str(started.value), evaluated.subject))
    if not candidates:
        return None
    ordered = sorted(set(candidates), reverse=True)
    if len(ordered) > 1 and ordered[0][0] == ordered[1][0]:
        return None
    project = ordered[0][1]
    lead = view.one("lead", project)
    if lead is None:
        return None
    team = view.one("team", str(lead.object))
    if team is None:
        return None
    facts += [lead, team]
    name = view.world.name(product)
    return _result(
        f"Of the projects that evaluated a supplier of any material used by the {name}, which started most "
        "recently? Give the project, the team of its lead and the name of its brief document.",
        {
            "kind": "record",
            "fields": {
                "project": view.world.name(project),
                "team": str(team.value),
                "document": project_document(view.world, project),
            },
        },
        facts,
    )


def shape_filtered_list(view: View, params: list[Any]) -> Result | None:
    material, year = params
    evaluated = view.to("evaluated_material", material)
    facts = list(evaluated)
    reasons: dict[str, str] = {}
    for project in _subjects(evaluated):
        status = view.one("status", project)
        if status is None:
            return None
        facts.append(status)
        if status.value != "cancelled":
            continue
        closed = view.one("closed", project)
        reason = view.one("reason", project)
        if closed is None or reason is None:
            return None
        facts += [closed, reason]
        if str(closed.value).startswith(year):
            reasons[view.world.name(project)] = str(reason.value)
    if not reasons or len(reasons) > LIST_CAP:
        return None
    name = view.world.name(material)
    return _result(
        f"List the projects that evaluated {name} and were cancelled in {year}, each with the reason it ended.",
        {"kind": "list", "items": sorted(reasons), "reasons": dict(sorted(reasons.items()))},
        facts,
    )


def _category_materials(world: World) -> list[list[Any]]:
    return [[category, m.id] for category in CATEGORIES for m in world.of_type("material")]


def shape_negation(view: View, params: list[Any]) -> Result | None:
    category, material = params
    rows = view.valued("category", category)
    facts = list(rows)
    without = 0
    for product in _subjects(rows):
        uses = view.of("uses", product)
        facts.extend(uses)
        without += not any(f.object == material for f in uses)
    if not rows or without in (0, len(_subjects(rows))):
        return None
    name = view.world.name(material)
    return _result(f"How many products in the {category} category do not use {name}?", count_answer(without), facts)


SHAPES: dict[int, Shape] = {
    shape.number: shape
    for shape in (
        Shape(1, "count", "Count the things linked to one thing", (), _materials, shape_count),
        Shape(2, "count-union", "Count across a union of two things", (), _material_pairs, shape_union),
        Shape(
            3,
            "node-average",
            "Average of an attribute through a relationship",
            ("Finance",),
            _materials,
            shape_node_average,
        ),
        Shape(
            4,
            "project-average",
            "Average of a number on the things linked to one thing",
            (),
            _materials,
            shape_project_average,
        ),
        Shape(
            5,
            "edge-average",
            "Average of a number on a relationship, for one period",
            ("Finance",),
            _material_years,
            shape_edge_average,
        ),
        Shape(6, "complete-list", "A complete list of the things linked to one thing", (), _materials, shape_list),
        Shape(
            7,
            "period-benchmark",
            "A total for one period across a group",
            ("Ops",),
            _region_years,
            shape_period_benchmark,
        ),
        Shape(
            8,
            "intersection",
            "People with one attribute who also connect to another through work",
            (),
            _cert_countries,
            shape_intersection,
        ),
        Shape(
            9,
            "filter-relationship",
            "A filter on an attribute plus a relationship",
            ("Finance",),
            _materials,
            shape_filter_relationship,
        ),
        Shape(10, "group-by", "A count broken down by an attribute", ("Finance",), _materials, shape_group_by),
        Shape(
            11,
            "median-range",
            "A median with a range filter through a join",
            (),
            _material_team_ranges,
            shape_median_range,
        ),
        Shape(
            12,
            "range-join",
            "A count with a range filter through a join",
            ("Finance",),
            _supplier_price_ranges,
            shape_range_join,
        ),
        Shape(
            13,
            "latest-or-range",
            "The latest item, with an or and a range",
            ("Support",),
            _pairs_and_costs,
            shape_latest_or_range,
        ),
        Shape(
            14,
            "latest-three-hops",
            "The latest item across three hops, then its team and document",
            ("Finance",),
            _products,
            shape_latest_three_hops,
        ),
        Shape(15, "filtered-list", "A filtered list with a reason for each", (), _material_years, shape_filtered_list),
        Shape(16, "negation", "A count of what does not have a relationship", (), _category_materials, shape_negation),
    )
}
