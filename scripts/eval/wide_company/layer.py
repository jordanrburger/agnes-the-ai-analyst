from __future__ import annotations

import csv
import io
import json
import random
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean
from types import SimpleNamespace
from typing import Any

import yaml

from scripts.eval.corpus_gen import load_company
from scripts.eval.lock import Lock
from scripts.eval.wide_company.cases import all_audiences, cover, readable_by
from scripts.eval.wide_company.world import FISCAL_YEARS, View, World

LAYER_DIR = "generated/layer"
LAYER_FILES = {
    "layer_tables": f"{LAYER_DIR}/tables",
    "metrics": f"{LAYER_DIR}/metrics.yaml",
    "memory": f"{LAYER_DIR}/memory.yaml",
    "layer_evidence": f"{LAYER_DIR}/evidence.jsonl",
    "layer_cases": "layer_cases.yaml",
}
LAYER_TIER = "layer"
AUDIENCE_COLUMN = "audience"
FISCAL_START_MONTH = 2
CURRENT_YEAR = FISCAL_YEARS[-1]
MERGED_TEAM = "Quality"
ABSORBING_TEAM = "Product Design"
RENAME_STREETS = ("Quay", "Wharf", "Terrace", "Square", "Gate", "Arcade")
DISCONTINUED_SHARE = 0.07
RATING_BAR = 3.5
TOLERANCE = 1.0
TABLE_COLUMNS = {
    "store_sales": ("store", "region", "month", "channel", "gross_sales", "returns", AUDIENCE_COLUMN),
    "projects": ("project", "team", "lead", "budget", "status", "started", "closed", AUDIENCE_COLUMN),
    "products": ("product", "sku", "category", "status", "list_price", AUDIENCE_COLUMN),
}


def fiscal_months(year: str) -> list[str]:
    start = int(year)
    months = [(start, m) for m in range(FISCAL_START_MONTH, 13)]
    months += [(start + 1, m) for m in range(1, FISCAL_START_MONTH)]
    return [f"{y}-{m:02d}" for y, m in months]


def split_total(rng: random.Random, total: int, parts: int) -> list[int]:
    weights = [rng.uniform(0.7, 1.3) for _ in range(parts)]
    scale = total / sum(weights)
    out = [int(w * scale) for w in weights]
    out[-1] += total - sum(out)
    return out


@dataclass
class Layer:
    seed: int
    tables: dict[str, list[dict[str, Any]]]
    metrics: list[dict[str, Any]]
    memory: list[dict[str, Any]]
    twists: dict[str, Any]
    cases: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)


def _store_sales(world: World, rng: random.Random) -> list[dict[str, Any]]:
    view = View(world, all_audiences())
    rows: list[dict[str, Any]] = []
    for store in sorted(world.of_type("store"), key=lambda e: e.id):
        region = view.one("region", store.id)
        assert region is not None
        for year in FISCAL_YEARS:
            fact = view.in_period("sales", store.id, year)
            assert fact is not None
            months = fiscal_months(year)
            for month, gross in zip(months, split_total(rng, int(fact.value), len(months)), strict=True):
                online = round(gross * rng.uniform(0.05, 0.2))
                for channel, amount, low, high in (("store", gross, 0.01, 0.05), ("online", online, 0.04, 0.12)):
                    rows.append(
                        {
                            "store": store.name,
                            "region": region.value,
                            "month": month,
                            "channel": channel,
                            "gross_sales": amount,
                            "returns": round(amount * rng.uniform(low, high)),
                            AUDIENCE_COLUMN: fact.audience,
                        }
                    )
    return rows


def _projects(world: World) -> list[dict[str, Any]]:
    view = View(world, all_audiences())
    rows = []
    for project in sorted(world.of_type("project"), key=lambda e: e.id):
        lead = view.one("lead", project.id)
        budget = view.one("budget", project.id)
        status = view.one("status", project.id)
        started = view.one("started", project.id)
        assert lead is not None and lead.object and budget and status and started
        team = view.latest("team", lead.object)
        closed = view.one("closed", project.id)
        rows.append(
            {
                "project": project.name,
                "team": team.value if team else "",
                "lead": world.name(lead.object),
                "budget": int(budget.value),
                "status": status.value,
                "started": started.value,
                "closed": closed.value if closed else "",
                AUDIENCE_COLUMN: budget.audience,
            }
        )
    return rows


def _products(world: World, rng: random.Random) -> tuple[list[dict[str, Any]], set[str]]:
    view = View(world, all_audiences())
    products = sorted(world.of_type("product"), key=lambda e: e.id)
    by_category: dict[str, list[str]] = defaultdict(list)
    for product in products:
        category = view.latest("category", product.id)
        assert category is not None
        by_category[str(category.value)].append(product.name)
    discontinued: set[str] = set()
    for names in by_category.values():
        count = min(len(names) - 2, round(len(names) * DISCONTINUED_SHARE))
        discontinued |= set(rng.sample(sorted(names), max(count, 0)))
    rows = []
    for product in products:
        category = view.latest("category", product.id)
        price = view.in_period("price", product.id, CURRENT_YEAR)
        assert category is not None and price is not None
        rows.append(
            {
                "product": product.name,
                "sku": product.aliases[1],
                "category": category.value,
                "status": "discontinued" if product.name in discontinued else "active",
                "list_price": int(price.value),
                AUDIENCE_COLUMN: price.audience,
            }
        )
    return rows, discontinued


def _metrics() -> list[dict[str, Any]]:
    return [
        {
            "id": "sales/net_sales",
            "name": "net_sales",
            "display_name": "Net sales",
            "category": "sales",
            "type": "sum",
            "unit": "USD",
            "table_name": "store_sales",
            "description": (
                "Net sales are gross sales minus returns, counting in-store sales only. Online orders are excluded, "
                "even when a store fulfils them. Sum over the months of the period asked for."
            ),
            "sql": "SELECT SUM(gross_sales - returns) AS net_sales FROM store_sales WHERE channel = 'store'",
        },
        {
            "id": "projects/average_active_budget",
            "name": "average_active_budget",
            "display_name": "Average active project budget",
            "category": "projects",
            "type": "average",
            "unit": "USD",
            "table_name": "projects",
            "description": (
                "The average budget of active projects only. Completed and cancelled projects are left out."
            ),
            "sql": "SELECT AVG(budget) AS average_active_budget FROM projects WHERE status = 'active'",
        },
        {
            "id": "products/average_list_price",
            "name": "average_list_price",
            "display_name": "Average list price",
            "category": "products",
            "type": "average",
            "unit": "USD",
            "table_name": "products",
            "description": "The average list price of active products only. Discontinued products are left out.",
            "sql": "SELECT AVG(list_price) AS average_list_price FROM products WHERE status = 'active'",
        },
    ]


def _twists(world: World, rng: random.Random, discontinued: set[str], products: list[dict[str, Any]]) -> dict[str, Any]:
    stores = sorted(world.of_type("store"), key=lambda e: e.id)
    taken = {e.name for e in world.entities.values()}
    store = rng.choice(stores)
    place = store.name.split()[0]
    new_name = next(
        f"{place} {street} Store"
        for street in rng.sample(RENAME_STREETS, len(RENAME_STREETS))
        if f"{place} {street} Store" not in taken
    )
    renamed = sorted((e for e in world.of_type("supplier") if e.former), key=lambda e: e.id)
    if not renamed:
        raise ValueError("no supplier has a former name to remember")
    supplier = rng.choice(renamed)
    by_name = {r["product"]: r for r in products}
    old = rng.choice(sorted(discontinued))
    successors = sorted(
        r["product"] for r in products if r["category"] == by_name[old]["category"] and r["status"] == "active"
    )
    return {
        "store_old": store.name,
        "store_new": new_name,
        "supplier": supplier.name,
        "supplier_former": supplier.former[0],
        "supplier_renamed_on": supplier.renamed_on,
        "discontinued": old,
        "successor": rng.choice(successors),
    }


def _memory(twists: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "id": "fiscal-year",
            "title": "The fiscal year starts in February",
            "statement": (
                "Example Outfitters' fiscal year runs from 1 February to 31 January and is named for the calendar "
                "year it starts in: fiscal 2024 is February 2024 to January 2025."
            ),
        },
        {
            "id": "store-renamed",
            "title": f"{twists['store_old']} is now {twists['store_new']}",
            "statement": (
                f"The {twists['store_old']} was renamed the {twists['store_new']} on 3 March 2025. Documents and "
                "tables from before then still use the old name."
            ),
        },
        {
            "id": "supplier-former-name",
            "title": f"{twists['supplier']} was {twists['supplier_former']}",
            "statement": (
                f"{twists['supplier']} traded as {twists['supplier_former']} until {twists['supplier_renamed_on']}. "
                "Both names are the same supplier."
            ),
        },
        {
            "id": "price-list",
            "title": "The fiscal 2024 price list replaced the old one",
            "statement": (
                "The list_price in the products table is the fiscal 2024 price list, which superseded the earlier "
                "prices some documents still quote."
            ),
        },
        {
            "id": "product-replaced",
            "title": f"{twists['discontinued']} was replaced",
            "statement": (
                f"The {twists['discontinued']} was discontinued on 31 January 2025. Its replacement is the "
                f"{twists['successor']}."
            ),
        },
        {
            "id": "team-merger",
            "title": f"{MERGED_TEAM} merged into {ABSORBING_TEAM}",
            "statement": (
                f"On 1 March 2025 the {MERGED_TEAM} team merged into the {ABSORBING_TEAM} team. Projects the tables "
                f"still list under {MERGED_TEAM} now belong to {ABSORBING_TEAM}."
            ),
        },
    ]


def build_layer(world: World) -> Layer:
    rng = random.Random(f"test-a-layer:{world.seed}")
    store_sales = _store_sales(world, random.Random(f"{rng.random()}:store-sales"))
    products, discontinued = _products(world, random.Random(f"{rng.random()}:products"))
    twists = _twists(world, random.Random(f"{rng.random()}:twists"), discontinued, products)
    return Layer(
        seed=world.seed,
        tables={"store_sales": store_sales, "projects": _projects(world), "products": products},
        metrics=_metrics(),
        memory=_memory(twists),
        twists=twists,
    )


def visible_rows(rows: Sequence[Mapping[str, Any]], readable: frozenset[str]) -> list[Mapping[str, Any]]:
    return [r for r in rows if r[AUDIENCE_COLUMN] in readable]


def _net(rows: Sequence[Mapping[str, Any]], stores: set[str], year: str) -> int:
    months = set(fiscal_months(year))
    return sum(
        int(r["gross_sales"]) - int(r["returns"])
        for r in rows
        if r["store"] in stores and r["channel"] == "store" and r["month"] in months
    )


def _active_average(
    rows: Sequence[Mapping[str, Any]], key: str, keep: Callable[[Mapping[str, Any]], bool]
) -> float | None:
    values = [float(r[key]) for r in rows if r["status"] == "active" and keep(r)]
    return round(mean(values), 2) if values else None


@dataclass(frozen=True)
class Pick:
    question: str
    compute: Callable[[Mapping[str, list[Mapping[str, Any]]], View], tuple[float | None, list[str]]]
    must_read: tuple[str, ...]
    needs: dict[str, list[str]]


class _Cases:
    def __init__(self, world: World, layer: Layer, statements: Mapping[str, Sequence[Any]]) -> None:
        self.world = world
        self.layer = layer
        self.statements = statements
        self.users = sorted(load_company()["users"], key=lambda u: u["email"])
        self.rng = random.Random(f"test-a-layer-cases:{world.seed}")
        self.views: dict[frozenset[str], View] = {}

    def view(self, readable: frozenset[str]) -> View:
        if readable not in self.views:
            self.views[readable] = View(self.world, readable)
        return self.views[readable]

    def tables(self, readable: frozenset[str]) -> dict[str, list[Mapping[str, Any]]]:
        return {name: visible_rows(rows, readable) for name, rows in self.layer.tables.items()}

    def make(self, number: int, kind: str, pick: Pick) -> None:
        pool = [u for u in self.users if set(pick.must_read) <= set(u.get("groups") or [])]
        self.rng.shuffle(pool)
        for user in pool:
            readable = readable_by(user)
            value, facts = pick.compute(self.tables(readable), self.view(readable))
            if value is None:
                continue
            docs = cover(facts, self.statements, readable) if facts else []
            if docs is None:
                continue
            company, _ = pick.compute(self.tables(all_audiences()), self.view(all_audiences()))
            case_id = f"{self.world.seed}/layer/{number:02d}-{kind}"
            case: dict[str, Any] = {
                "id": case_id,
                "shape": None,
                "shape_name": kind,
                "covered_by_slice_1": False,
                "tier": LAYER_TIER,
                "documents_needed": len(docs),
                "asker": user["email"],
                "question": pick.question,
                "params": [],
                "answer": {"kind": "number", "value": value, "tolerance": TOLERANCE},
            }
            if company is not None and company != value:
                case["company_answer"] = {"kind": "number", "value": company, "tolerance": TOLERANCE}
            self.layer.cases.append(case)
            self.layer.evidence.append(
                {"case_id": case_id, "required_facts": sorted(facts), "source_docs": docs, **pick.needs}
            )
            return
        raise ValueError(f"no asker can answer layer case {kind}")


def _pick_store(world: World, rng: random.Random, avoid: str) -> str:
    return rng.choice(sorted(e.name for e in world.of_type("store") if e.name != avoid))


def _regions(layer: Layer) -> dict[str, list[str]]:
    out: dict[str, set[str]] = defaultdict(set)
    for row in layer.tables["store_sales"]:
        out[str(row["region"])].add(str(row["store"]))
    return {region: sorted(stores) for region, stores in sorted(out.items())}


def layer_cases(world: World, layer: Layer, statements: Mapping[str, Sequence[Any]]) -> Layer:
    rng = random.Random(f"test-a-layer-picks:{world.seed}")
    twists = layer.twists
    regions = _regions(layer)
    store_ids = {e.name: e.id for e in world.of_type("store")}
    builder = _Cases(world, layer, statements)
    net_sales = {"tables": ["store_sales"], "metrics": ["sales/net_sales"], "memory": ["fiscal-year"]}
    active_budget = {"tables": ["projects"], "metrics": ["projects/average_active_budget"], "memory": []}
    list_price = {"tables": ["products"], "metrics": ["products/average_list_price"], "memory": ["price-list"]}

    store = _pick_store(world, rng, twists["store_old"])
    builder.make(
        1,
        "store-net-sales",
        Pick(
            f"What were the {store}'s net sales in fiscal 2023?",
            lambda t, v: (_net(t["store_sales"], {store}, "2023") or None, []),
            ("Ops",),
            net_sales,
        ),
    )
    region = rng.choice([r for r, stores in regions.items() if 3 <= len(stores) <= 30])
    builder.make(
        2,
        "region-net-sales",
        Pick(
            f"What were the net sales of the {region} region's stores in fiscal {CURRENT_YEAR}?",
            lambda t, v: (_net(t["store_sales"], set(regions[region]), CURRENT_YEAR) or None, []),
            ("Ops",),
            net_sales,
        ),
    )
    teams = sorted({str(r["team"]) for r in layer.tables["projects"]} - {MERGED_TEAM, ABSORBING_TEAM, ""})
    team = rng.choice(teams)
    builder.make(
        3,
        "team-active-budget",
        Pick(
            f"What is the average budget of the {team} team's active projects?",
            lambda t, v: (_active_average(t["projects"], "budget", lambda r: r["team"] == team), []),
            (),
            active_budget,
        ),
    )
    categories = sorted({str(r["category"]) for r in layer.tables["products"] if r["status"] == "discontinued"})
    category = rng.choice(categories)
    builder.make(
        4,
        "category-list-price",
        Pick(
            f"What is the average list price of the active {category} products?",
            lambda t, v: (_active_average(t["products"], "list_price", lambda r: r["category"] == category), []),
            (),
            list_price,
        ),
    )
    builder.make(
        5,
        "renamed-store-net-sales",
        Pick(
            f"What were the {twists['store_new']}'s net sales in fiscal {CURRENT_YEAR}?",
            lambda t, v: (_net(t["store_sales"], {twists["store_old"]}, CURRENT_YEAR) or None, []),
            ("Ops",),
            {**net_sales, "memory": ["fiscal-year", "store-renamed"]},
        ),
    )
    builder.make(
        6,
        "merged-team-active-budget",
        Pick(
            f"What is the average budget of the {ABSORBING_TEAM} team's active projects?",
            lambda t, v: (
                _active_average(t["projects"], "budget", lambda r: r["team"] in (MERGED_TEAM, ABSORBING_TEAM)),
                [],
            ),
            (),
            {**active_budget, "memory": ["team-merger"]},
        ),
    )
    by_product = {str(r["product"]): r for r in layer.tables["products"]}
    builder.make(
        7,
        "replacement-price",
        Pick(
            f"What is the list price of the product that replaced the {twists['discontinued']}?",
            lambda t, v: (float(by_product[twists["successor"]]["list_price"]), []),
            (),
            {"tables": ["products"], "metrics": [], "memory": ["product-replaced", "price-list"]},
        ),
    )
    suppliers = sorted(world.of_type("supplier"), key=lambda e: e.id)
    rng.shuffle(suppliers)

    def evaluated(
        supplier_id: str,
    ) -> Callable[[Mapping[str, list[Mapping[str, Any]]], View], tuple[float | None, list[str]]]:
        def compute(t: Mapping[str, list[Mapping[str, Any]]], v: View) -> tuple[float | None, list[str]]:
            facts = v.to("evaluated_supplier", supplier_id)
            names = {world.name(f.subject) for f in facts}
            active = [r for r in t["projects"] if r["project"] in names and r["status"] == "active"]
            if len(active) < 2:
                return None, []
            return _active_average(active, "budget", lambda r: True), [f.id for f in facts]

        return compute

    supplier = next(
        s for s in suppliers if evaluated(s.id)(builder.tables(all_audiences()), builder.view(all_audiences()))[0]
    )
    builder.make(
        8,
        "supplier-projects-active-budget",
        Pick(
            f"What is the average budget of the active projects that evaluated {supplier.name}?",
            evaluated(supplier.id),
            (),
            {**active_budget, "documents": ["evaluated_supplier"]},
        ),
    )
    low_regions = [r for r, stores in regions.items() if 3 <= len(stores) <= 12]
    rated_region = rng.choice(low_regions)

    def low_rated(t: Mapping[str, list[Mapping[str, Any]]], v: View) -> tuple[float | None, list[str]]:
        facts = [v.in_period("rating", store_ids[s], CURRENT_YEAR) for s in regions[rated_region]]
        if any(f is None for f in facts):
            return None, []
        low = {s for s, f in zip(regions[rated_region], facts, strict=True) if f and float(f.value) < RATING_BAR}
        if not low:
            return None, []
        return float(_net(t["store_sales"], low, CURRENT_YEAR)), [f.id for f in facts if f]

    builder.make(
        9,
        "low-rated-stores-net-sales",
        Pick(
            f"What were the combined net sales in fiscal {CURRENT_YEAR} of the {rated_region} region's stores rated "
            f"below {RATING_BAR} in fiscal {CURRENT_YEAR}?",
            low_rated,
            ("Ops",),
            {**net_sales, "documents": ["rating"]},
        ),
    )
    materials = sorted(world.of_type("material"), key=lambda e: e.id)
    rng.shuffle(materials)

    def using(
        material_id: str,
    ) -> Callable[[Mapping[str, list[Mapping[str, Any]]], View], tuple[float | None, list[str]]]:
        def compute(t: Mapping[str, list[Mapping[str, Any]]], v: View) -> tuple[float | None, list[str]]:
            facts = v.to("uses", material_id)
            names = {world.name(f.subject) for f in facts}
            rows = [r for r in t["products"] if r["product"] in names]
            if not 2 <= sum(r["status"] == "active" for r in rows) <= 15 or all(r["status"] == "active" for r in rows):
                return None, []
            return _active_average(rows, "list_price", lambda r: True), [f.id for f in facts]

        return compute

    material = next(
        m for m in materials if using(m.id)(builder.tables(all_audiences()), builder.view(all_audiences()))[0]
    )
    builder.make(
        10,
        "material-products-list-price",
        Pick(
            f"What is the average list price of the active products that use {material.name}?",
            using(material.id),
            (),
            {**list_price, "documents": ["uses"]},
        ),
    )
    return layer


def statements_from_files(document_index: Path, facts: Path) -> dict[str, list[Any]]:
    docs = {
        str(row["id"]): SimpleNamespace(id=str(row["id"]), audience=str(row["audience"]), status=str(row["status"]))
        for row in (json.loads(line) for line in document_index.read_text(encoding="utf-8").splitlines() if line)
    }
    out: dict[str, list[Any]] = {}
    for line in facts.read_text(encoding="utf-8").splitlines():
        if line:
            row = json.loads(line)
            out[str(row["id"])] = [docs[d] for d in row["docs"]]
    return out


def table_csv(rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(columns), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def write_layer(out: Path, layer: Layer) -> None:
    tables = out / LAYER_FILES["layer_tables"]
    tables.mkdir(parents=True, exist_ok=True)
    for name, columns in TABLE_COLUMNS.items():
        (tables / f"{name}.csv").write_text(table_csv(layer.tables[name], columns), encoding="utf-8")
    dump = {"sort_keys": False, "allow_unicode": True, "width": 120}
    (out / LAYER_FILES["metrics"]).write_text(yaml.safe_dump(layer.metrics, **dump), encoding="utf-8")
    (out / LAYER_FILES["memory"]).write_text(yaml.safe_dump(layer.memory, **dump), encoding="utf-8")
    (out / LAYER_FILES["layer_evidence"]).write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in layer.evidence), encoding="utf-8"
    )
    (out / LAYER_FILES["layer_cases"]).write_text(yaml.safe_dump(layer.cases, **dump), encoding="utf-8")


def has_layer(lock: Lock) -> bool:
    return "layer_cases" in (lock.raw.get("files") or {})


def lock_cases(lock: Lock) -> list[dict[str, Any]]:
    rows = list(yaml.safe_load(lock.file("cases").read_text(encoding="utf-8")) or [])
    if has_layer(lock):
        rows += list(yaml.safe_load(lock.file("layer_cases").read_text(encoding="utf-8")) or [])
    return rows


def memory_markdown(items: Sequence[Mapping[str, Any]]) -> str:
    lines = ["# Approved company knowledge", ""]
    for item in items:
        lines += [f"## {item['title']}", "", str(item["statement"]), ""]
    return "\n".join(lines)


def layer_tables(lock: Lock) -> dict[str, list[dict[str, Any]]]:
    root = lock.file("layer_tables")
    return {
        path.stem: list(csv.DictReader(path.read_text(encoding="utf-8").splitlines()))
        for path in sorted(root.glob("*.csv"))
    }
