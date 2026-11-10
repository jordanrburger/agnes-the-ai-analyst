from __future__ import annotations

import json
import random
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from scripts.eval.corpus_helpers.vocab import slugify

EVERYONE = "Everyone"
SEED = 20261105
FISCAL_YEARS = ("2022", "2023", "2024")
AS_OF = "2025-06-30"
MULTI_VALUED = frozenset({"certification"})
ENTITIES_FILE = "entities.jsonl"
FACTS_FILE = "facts.jsonl"

PLACES = [
    "Ashgrove",
    "Birchwick",
    "Cobblefen",
    "Dunmarsh",
    "Elmhollow",
    "Fernlow",
    "Gorsebrook",
    "Hazelmere",
    "Ivyford",
    "Juniper",
    "Kestrel",
    "Larchfield",
    "Marlowe",
    "Nettlebed",
    "Oakhaven",
    "Pinewick",
    "Quillmere",
    "Rowanby",
    "Sedgemoor",
    "Thornbury",
    "Umberfield",
    "Vetchley",
    "Willowbank",
    "Yarrowdale",
    "Alderton",
    "Bracken",
    "Cairnholm",
    "Dovecote",
    "Eskmere",
    "Foxglove",
    "Glenmore",
    "Heathrow",
    "Inglenook",
    "Jasperton",
    "Knotwood",
    "Lindenhurst",
    "Mossgate",
    "Northfell",
    "Ospreyton",
    "Primrose",
    "Quarryhill",
    "Ravenscar",
    "Silverbeck",
    "Tarnside",
    "Underwood",
    "Valewood",
    "Westerby",
    "Yewdale",
    "Amberley",
    "Bluewater",
    "Cedarhurst",
    "Driftwood",
    "Evergreen",
    "Fallowfield",
    "Greywether",
    "Hollowell",
    "Ironwood",
    "Kingsmead",
    "Lakemoor",
    "Meadowsweet",
    "Nightingale",
    "Orchardleigh",
    "Peregrine",
    "Redbrook",
    "Stonecrop",
    "Tamarisk",
    "Wrenfield",
    "Zephyrton",
]
SUPPLIER_TRADES = [
    "Textiles",
    "Alloys",
    "Webbing",
    "Mills",
    "Polymers",
    "Fasteners",
    "Coatings",
    "Foams",
    "Yarns",
    "Leatherworks",
    "Buckles",
    "Zippers",
    "Laminates",
    "Fibres",
]
SUPPLIER_SUFFIXES = (("Ltd", "Limited"), ("Inc", "Incorporated"), ("GmbH", "Gesellschaft"), ("Co", "Company"))
COUNTRIES = [
    "Portugal",
    "Vietnam",
    "Turkey",
    "Mexico",
    "Taiwan",
    "Romania",
    "Peru",
    "Morocco",
    "Estonia",
    "Tunisia",
    "Iceland",
    "Uruguay",
]
CATEGORIES = (
    "Rain Shell",
    "Trail Pack",
    "Base Layer",
    "Camp Stove",
    "Sleeping Bag",
    "Trekking Pole",
    "Dome Tent",
    "Approach Shoe",
    "Fleece Pullover",
    "Dry Bag",
    "Headlamp",
    "Climbing Harness",
    "Camp Chair",
    "Water Filter",
    "Sun Hoody",
    "Hip Belt",
    "Gaiter",
    "Bivy Sack",
    "Chalk Bag",
    "Crash Pad",
    "Tarp Shelter",
    "Pack Cover",
    "Bear Canister",
    "Snow Anchor",
    "Rope Bag",
    "Trail Sandal",
    "Compression Sock",
    "Insulated Mug",
    "Repair Kit",
    "Map Case",
)
PRODUCT_LINES = ["Trail", "Summit", "Ridge", "Valley", "Canyon", "Alpine", "Coastal", "Prairie", "Tundra", "Meadow"]
MATERIAL_FAMILIES = (
    "Recycled Nylon",
    "Ripstop Polyester",
    "Merino Blend",
    "Waxed Canvas",
    "Hydrophobic Down",
    "Aluminium Alloy",
    "Carbon Composite",
    "Silicone Coating",
    "Closed-Cell Foam",
    "Natural Latex",
    "Organic Cotton",
    "Bio-Based Resin",
)
MATERIAL_GRADES = ["70D", "140D", "210D", "420D", "Grade-A", "Grade-B", "Lite", "Heavy"]
TIERS = ("Tier 1", "Tier 2", "Tier 3")
TEAMS = (
    "Sourcing",
    "Product Design",
    "Quality",
    "Logistics",
    "Sustainability",
    "Merchandising",
    "Retail Operations",
    "Finance Partnering",
)
CERTIFICATIONS = (
    "Lean Sourcing",
    "Materials Testing",
    "Supplier Audit",
    "Packaging Compliance",
    "Textile Chemistry",
    "Life Cycle Assessment",
    "Trade Compliance",
    "Inventory Planning",
    "Category Management",
    "Safety Inspection",
    "Contract Negotiation",
    "Waterproofing Standards",
)
REGIONS = ("Northern", "Coastal", "Prairie", "Lakes", "Highland", "Delta", "Islands", "Far West")
REGION_STORES = (55, 25, 12, 8, 5, 3, 1, 1)
STREETS = ["Harbor", "Market", "Foundry", "Canal", "Station", "Orchard", "Mill", "Bridge", "Chapel", "Granary"]
STATUSES = ("active", "completed", "cancelled")
CANCEL_REASONS = (
    "the unit cost came in above the agreed ceiling",
    "the lab results did not meet the abrasion target",
    "the supplier could not commit to the required volumes",
    "the sourcing lead time moved past the season window",
    "a cheaper alternative passed testing first",
    "the sustainability audit found a gap in traceability",
)
COMPLETE_REASONS = (
    "the material went into the next season's range",
    "the review closed with the existing supplier retained",
    "the findings were handed to the category team",
)
DEFECTS = (
    "seam leakage",
    "buckle fracture",
    "coating delamination",
    "zip separation",
    "fabric pilling",
    "strap fraying",
    "valve sticking",
    "frame bending",
)
FIRST_NAMES = [
    "Asha",
    "Bram",
    "Cora",
    "Dmitri",
    "Elin",
    "Farid",
    "Greta",
    "Hugo",
    "Ines",
    "Jonas",
    "Kaia",
    "Luca",
    "Mira",
    "Nils",
    "Oona",
    "Pavel",
    "Quinn",
    "Rhea",
    "Stefan",
    "Tara",
    "Uma",
    "Viktor",
    "Wren",
    "Xenia",
    "Yusuf",
    "Zofia",
]
LAST_NAMES = [
    "Abara",
    "Bellini",
    "Castell",
    "Dragan",
    "Eriksen",
    "Fontaine",
    "Galanis",
    "Horvath",
    "Iyer",
    "Janssen",
    "Kovac",
    "Lindholm",
    "Moreau",
    "Nakamura",
    "Okoye",
    "Petrov",
    "Quintero",
    "Rasmussen",
    "Sandoval",
    "Tanaka",
    "Ueda",
    "Vasquez",
    "Whitlock",
    "Yilmaz",
    "Zeman",
]
PROJECT_KINDS = ("Material Review", "Supplier Trial", "Range Refresh", "Cost Study", "Durability Programme")
OWNER_AUDIENCES = ((EVERYONE, 55), ("Ops", 25), ("Sales", 10), ("Finance", 10))
PRODUCTS = 1300
SUPPLIERS = 420
PROJECTS = 650
STAFF = 180
INCIDENTS = 400
CONTRACTS = 900
MATERIALS = 80


@dataclass(frozen=True)
class Entity:
    id: str
    type: str
    name: str
    aliases: tuple[str, ...]
    former: tuple[str, ...] = ()
    renamed_on: str | None = None


@dataclass(frozen=True)
class Fact:
    id: str
    relation: str
    subject: str
    object: str | None
    value: Any
    period: str | None
    valid_from: str | None
    qualifier: str | None
    audience: str

    def to_row(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class World:
    seed: int
    entities: dict[str, Entity] = field(default_factory=dict)
    facts: dict[str, Fact] = field(default_factory=dict)

    def add_entity(self, entity: Entity) -> Entity:
        if entity.id in self.entities:
            raise ValueError(f"duplicate entity {entity.id}")
        self.entities[entity.id] = entity
        return entity

    def add_fact(
        self,
        relation: str,
        subject: str,
        *,
        target: str | None = None,
        value: Any = None,
        period: str | None = None,
        valid_from: str | None = None,
        qualifier: str | None = None,
        audience: str = EVERYONE,
    ) -> Fact:
        parts = [relation, subject, target or "", qualifier or "", period or "", valid_from or ""]
        if relation in MULTI_VALUED:
            parts.append(str(value))
        fact = Fact(
            id="|".join(parts),
            relation=relation,
            subject=subject,
            object=target,
            value=value,
            period=period,
            valid_from=valid_from,
            qualifier=qualifier,
            audience=audience,
        )
        if fact.id in self.facts:
            raise ValueError(f"duplicate fact {fact.id}")
        self.facts[fact.id] = fact
        return fact

    def of_type(self, kind: str) -> list[Entity]:
        return [e for e in self.entities.values() if e.type == kind]

    def name(self, entity_id: str) -> str:
        return self.entities[entity_id].name


def zipf_weights(count: int, exponent: float) -> list[float]:
    return [1.0 / (rank**exponent) for rank in range(1, count + 1)]


def weighted_distinct(rng: random.Random, items: list[Any], weights: list[float], count: int) -> list[Any]:
    chosen: list[Any] = []
    seen: set[int] = set()
    while len(chosen) < min(count, len(items)):
        index = rng.choices(range(len(items)), weights=weights)[0]
        if index not in seen:
            seen.add(index)
            chosen.append(items[index])
    return chosen


def date_in(rng: random.Random, start: int, end: int) -> str:
    return f"{rng.randint(start, end)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"


def _money(rng: random.Random, low: int, high: int, step: int) -> int:
    return rng.randrange(low, high, step)


def _suppliers(world: World, rng: random.Random) -> list[Entity]:
    names = [f"{place} {trade}" for place in PLACES for trade in SUPPLIER_TRADES]
    rng.shuffle(names)
    country_weights = zipf_weights(len(COUNTRIES), 1.2)
    out: list[Entity] = []
    for stem in names[:SUPPLIERS]:
        short, long = rng.choice(SUPPLIER_SUFFIXES)
        former: tuple[str, ...] = ()
        renamed_on = None
        if rng.random() < 0.06:
            former = (f"{stem.split()[0]} & {stem.split()[1]} Partners",)
            renamed_on = date_in(rng, 2022, 2024)
        entity = world.add_entity(
            Entity(
                id=f"supplier:{slugify(stem)}",
                type="supplier",
                name=f"{stem} {short}",
                aliases=(f"{stem} {short}", stem, f"{stem} {long}"),
                former=former,
                renamed_on=renamed_on,
            )
        )
        out.append(entity)
        world.add_fact(
            "country", entity.id, value=rng.choices(COUNTRIES, weights=country_weights)[0], valid_from="2021-01-15"
        )
        world.add_fact("employees", entity.id, value=rng.randrange(40, 4000, 10), valid_from="2021-01-15")
        founded = date_in(rng, 2021, 2021)
        tier = rng.choice(TIERS)
        world.add_fact("tier", entity.id, value=tier, valid_from=founded)
        if rng.random() < 0.5:
            changed = rng.choice([t for t in TIERS if t != tier])
            world.add_fact("tier", entity.id, value=changed, valid_from=date_in(rng, 2022, 2024))
    return out


def _materials(world: World, rng: random.Random) -> list[Entity]:
    names = [(family, grade) for family in MATERIAL_FAMILIES for grade in MATERIAL_GRADES]
    rng.shuffle(names)
    out = []
    for family, grade in names[:MATERIALS]:
        name = f"{family} {grade}"
        entity = world.add_entity(
            Entity(
                id=f"material:{slugify(name)}",
                type="material",
                name=name,
                aliases=(name, f"{grade} {family}", f"{family} ({grade})"),
            )
        )
        out.append(entity)
    return out


def _category_sizes() -> list[int]:
    weights = zipf_weights(len(CATEGORIES), 1.6)
    scale = PRODUCTS / sum(weights)
    sizes = [max(2, int(weight * scale)) for weight in weights]
    sizes[0] += PRODUCTS - sum(sizes)
    return sizes


def _products(world: World, rng: random.Random, materials: list[Entity]) -> list[Entity]:
    weights = zipf_weights(len(materials), 1.6)
    out: list[Entity] = []
    for category, size in zip(CATEGORIES, _category_sizes(), strict=True):
        pairs = [(place, line) for place in PLACES for line in PRODUCT_LINES]
        rng.shuffle(pairs)
        for number, (place, line) in enumerate(pairs[:size]):
            name = f"{place} {line} {category}"
            sku = f"{''.join(w[0] for w in name.split()).upper()}-{rng.randint(1000, 9999)}{number:03d}"
            entity = world.add_entity(
                Entity(id=f"product:{slugify(name)}", type="product", name=name, aliases=(name, sku))
            )
            out.append(entity)
            launch = date_in(rng, 2020, 2021)
            world.add_fact("category", entity.id, value=category, valid_from=launch)
            for material in weighted_distinct(rng, materials, weights, rng.randint(2, 4)):
                world.add_fact("uses", entity.id, target=material.id, valid_from=launch)
            price = _money(rng, 20, 900, 5)
            for year in FISCAL_YEARS:
                world.add_fact("price", entity.id, value=price, period=year)
                price += rng.randrange(0, 40, 5)
    return out


def _contracts(world: World, rng: random.Random, suppliers: list[Entity], materials: list[Entity]) -> None:
    weights = zipf_weights(len(materials), 1.2)
    pairs: set[tuple[str, str]] = set()
    while len(pairs) < CONTRACTS:
        supplier = rng.choice(suppliers)
        material = rng.choices(materials, weights=weights)[0]
        pairs.add((supplier.id, material.id))
    for supplier_id, material_id in sorted(pairs):
        start = date_in(rng, 2021, 2021)
        world.add_fact("supplies", supplier_id, target=material_id, valid_from=start, audience="Finance")
        cost = _money(rng, 50_000, 4_000_000, 500)
        for year in FISCAL_YEARS:
            world.add_fact(
                "yearly_cost",
                supplier_id,
                value=cost,
                period=year,
                qualifier=material_id,
                valid_from=f"{int(year) - 1}-11-15",
                audience="Finance",
            )
            cost += rng.randrange(-20_000, 90_000, 500)
            cost = max(cost, 25_000)
        if rng.random() < 0.17:
            amended = cost + rng.randrange(5_000, 200_000, 500)
            world.add_fact(
                "yearly_cost",
                supplier_id,
                value=amended,
                period=FISCAL_YEARS[-1],
                qualifier=material_id,
                valid_from=date_in(rng, 2024, 2024),
                audience="Finance",
            )


def _staff(world: World, rng: random.Random) -> list[Entity]:
    names = [(first, last) for first in FIRST_NAMES for last in LAST_NAMES]
    rng.shuffle(names)
    team_weights = zipf_weights(len(TEAMS), 0.8)
    cert_weights = zipf_weights(len(CERTIFICATIONS), 1.3)
    out = []
    for first, last in names[:STAFF]:
        name = f"{first} {last}"
        entity = world.add_entity(
            Entity(
                id=f"staff:{slugify(name)}",
                type="staff",
                name=name,
                aliases=(name, f"{first[0]}. {last}", f"{last}, {first}"),
            )
        )
        out.append(entity)
        world.add_fact("team", entity.id, value=rng.choices(TEAMS, weights=team_weights)[0], valid_from="2021-01-15")
        for cert in weighted_distinct(rng, list(CERTIFICATIONS), cert_weights, rng.randint(1, 3)):
            world.add_fact("certification", entity.id, value=cert, valid_from="2021-01-15")
    return out


def _projects(
    world: World, rng: random.Random, materials: list[Entity], suppliers: list[Entity], staff: list[Entity]
) -> None:
    material_weights = zipf_weights(len(materials), 1.4)
    supplier_weights = zipf_weights(len(suppliers), 0.9)
    names = [(place, line, kind) for place in PLACES for line in PRODUCT_LINES for kind in PROJECT_KINDS]
    rng.shuffle(names)
    audiences = [a for a, _ in OWNER_AUDIENCES]
    shares = [s for _, s in OWNER_AUDIENCES]
    for number, (place, line, kind) in enumerate(names[:PROJECTS]):
        name = f"{place} {line} {kind}"
        entity = world.add_entity(
            Entity(id=f"project:{slugify(name)}", type="project", name=name, aliases=(name, f"{name} (P-{number:04d})"))
        )
        audience = rng.choices(audiences, weights=shares)[0]
        started = date_in(rng, 2021, 2024)
        status = rng.choices(STATUSES, weights=(20, 55, 25))[0]
        world.add_fact("started", entity.id, value=started, audience=audience)
        world.add_fact("budget", entity.id, value=_money(rng, 20_000, 1_500_000, 1_000), audience=audience)
        world.add_fact("status", entity.id, value=status, audience=audience)
        if status != "active":
            closed = (
                f"{max(int(started[:4]), rng.randint(2022, 2024))}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
            )
            closed = max(closed, started)
            reasons = CANCEL_REASONS if status == "cancelled" else COMPLETE_REASONS
            world.add_fact("closed", entity.id, value=closed, audience=audience)
            world.add_fact("reason", entity.id, value=rng.choice(reasons), audience=audience)
        world.add_fact("lead", entity.id, target=rng.choice(staff).id, audience=audience)
        for member in rng.sample(staff, rng.randint(2, 5)):
            world.add_fact("member", entity.id, target=member.id, audience=audience)
        for material in weighted_distinct(rng, materials, material_weights, rng.randint(1, 3)):
            world.add_fact("evaluated_material", entity.id, target=material.id, audience=audience)
        for supplier in weighted_distinct(rng, suppliers, supplier_weights, rng.randint(1, 3)):
            world.add_fact("evaluated_supplier", entity.id, target=supplier.id, audience=audience)


def _stores(world: World, rng: random.Random) -> None:
    pairs = [(place, street) for place in PLACES for street in STREETS]
    rng.shuffle(pairs)
    pool = iter(pairs)
    for region, count in zip(REGIONS, REGION_STORES, strict=True):
        for _ in range(count):
            place, street = next(pool)
            name = f"{place} {street} Store"
            entity = world.add_entity(
                Entity(id=f"store:{slugify(name)}", type="store", name=name, aliases=(name, f"{place} {street}"))
            )
            world.add_fact("region", entity.id, value=region, audience="Ops")
            sales = _money(rng, 400_000, 9_000_000, 500)
            for year in FISCAL_YEARS:
                world.add_fact("sales", entity.id, value=sales, period=year, audience="Ops")
                world.add_fact("rating", entity.id, value=rng.randrange(30, 50) / 10, period=year, audience="Ops")
                sales += rng.randrange(-200_000, 500_000, 500)
                sales = max(sales, 100_000)


def _incidents(world: World, rng: random.Random, products: list[Entity]) -> None:
    weights = zipf_weights(len(products), 0.7)
    for number in range(INCIDENTS):
        product = rng.choices(products, weights=weights)[0]
        when = date_in(rng, 2021, 2025)
        name = f"IR-{when[:4]}-{number:04d}"
        entity = world.add_entity(Entity(id=f"incident:{slugify(name)}", type="incident", name=name, aliases=(name,)))
        world.add_fact("incident_product", entity.id, target=product.id, audience="Support")
        world.add_fact("incident_date", entity.id, value=when, audience="Support")
        world.add_fact("incident_cost", entity.id, value=_money(rng, 500, 400_000, 500), audience="Support")
        world.add_fact("incident_defect", entity.id, value=rng.choice(DEFECTS), audience="Support")


def build_world(seed: int = SEED) -> World:
    world = World(seed=seed)
    rng = random.Random(f"wide-company:{seed}")
    suppliers = _suppliers(world, random.Random(f"{rng.random()}:suppliers"))
    materials = _materials(world, random.Random(f"{rng.random()}:materials"))
    products = _products(world, random.Random(f"{rng.random()}:products"), materials)
    _contracts(world, random.Random(f"{rng.random()}:contracts"), suppliers, materials)
    staff = _staff(world, random.Random(f"{rng.random()}:staff"))
    _projects(world, random.Random(f"{rng.random()}:projects"), materials, suppliers, staff)
    _stores(world, random.Random(f"{rng.random()}:stores"))
    _incidents(world, random.Random(f"{rng.random()}:incidents"), products)
    return world


def write_truth(world: World, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    entities = [asdict(e) for e in sorted(world.entities.values(), key=lambda e: e.id)]
    facts = [f.to_row() for f in sorted(world.facts.values(), key=lambda f: f.id)]
    for name, rows in ((ENTITIES_FILE, entities), (FACTS_FILE, facts)):
        lines = "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows)
        (out / name).write_text(lines, encoding="utf-8")


def load_truth(path: Path, seed: int) -> World:
    world = World(seed=seed)
    for line in (path / ENTITIES_FILE).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        world.entities[row["id"]] = Entity(
            id=row["id"],
            type=row["type"],
            name=row["name"],
            aliases=tuple(row["aliases"]),
            former=tuple(row["former"]),
            renamed_on=row["renamed_on"],
        )
    for line in (path / FACTS_FILE).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        world.facts[row["id"]] = Fact(**row)
    return world


class View:
    def __init__(self, world: World, readable: frozenset[str]) -> None:
        self.world = world
        self.readable = readable
        self.by_subject: dict[tuple[str, str], list[Fact]] = defaultdict(list)
        self.by_object: dict[tuple[str, str], list[Fact]] = defaultdict(list)
        self.by_value: dict[tuple[str, Any], list[Fact]] = defaultdict(list)
        for fact in world.facts.values():
            if fact.audience not in readable:
                continue
            self.by_subject[(fact.relation, fact.subject)].append(fact)
            if fact.object:
                self.by_object[(fact.relation, fact.object)].append(fact)
            else:
                self.by_value[(fact.relation, fact.value)].append(fact)

    def of(self, relation: str, subject: str) -> list[Fact]:
        return self.by_subject.get((relation, subject), [])

    def to(self, relation: str, target: str) -> list[Fact]:
        return self.by_object.get((relation, target), [])

    def valued(self, relation: str, value: Any) -> list[Fact]:
        return self.by_value.get((relation, value), [])

    def one(self, relation: str, subject: str) -> Fact | None:
        rows = self.of(relation, subject)
        return rows[0] if rows else None

    def latest(self, relation: str, subject: str) -> Fact | None:
        rows = self.of(relation, subject)
        return max(rows, key=lambda f: f.valid_from or "") if rows else None

    def in_period(self, relation: str, subject: str, period: str, qualifier: str | None = None) -> Fact | None:
        rows = [f for f in self.of(relation, subject) if f.period == period and f.qualifier == qualifier]
        return max(rows, key=lambda f: f.valid_from or "") if rows else None
