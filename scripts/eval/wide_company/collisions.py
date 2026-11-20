from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass
from pathlib import Path

from scripts.eval.corpus_helpers.vocab import slugify
from scripts.eval.wide_company.world import (
    CERTIFICATIONS,
    COUNTRIES,
    FISCAL_YEARS,
    MATERIAL_GRADES,
    REGIONS,
    STREETS,
    SUPPLIER_SUFFIXES,
    SUPPLIER_TRADES,
    TEAMS,
    TIERS,
    Entity,
    World,
    date_in,
)

COLLISIONS_FILE = "collisions.jsonl"
PAIRS_PER_KIND = 3

INITIAL_SURNAME = "initial_surname"
INITIAL_ONLY = "initial_surname_one_by_initial_only"
MATERIAL_PERMUTATION = "material_permutation"
SKU_DIGITS = "sku_digits"
SUPPLIER_STORE = "supplier_store_core_name"
REUSED_FORMER_NAME = "reused_former_name"
LEGAL_FORM_ONLY = "legal_form_only"
SHARED_ACRONYM = "shared_acronym"
REVERSED_PERSON = "reversed_person_name"
REVERSED_ORGANISATION = "reversed_organisation_name"
REVERSED_PLACE = "reversed_place_name"
ROTATED_PRODUCT = "rotated_product_name_other_sku"
ROTATED_ORGANISATION = "rotated_organisation_name"
KINDS = (
    INITIAL_SURNAME,
    INITIAL_ONLY,
    MATERIAL_PERMUTATION,
    SKU_DIGITS,
    SUPPLIER_STORE,
    REUSED_FORMER_NAME,
    LEGAL_FORM_ONLY,
    SHARED_ACRONYM,
    REVERSED_PERSON,
    REVERSED_ORGANISATION,
    REVERSED_PLACE,
    ROTATED_PRODUCT,
    ROTATED_ORGANISATION,
)

PLANT_PLACES = (
    "Halsey",
    "Hartmoor",
    "Brockley",
    "Bramwell",
    "Calder",
    "Corrin",
    "Drayford",
    "Dunholm",
    "Fenwick",
    "Fairlow",
    "Garrow",
    "Gilsland",
    "Lowick",
    "Lanridge",
    "Morwen",
    "Merrow",
    "Selby",
    "Stanwick",
    "Talford",
    "Tremayne",
    "Wexley",
    "Wardlow",
)
PLANT_SURNAMES = ("Brennan", "Calloway", "Duarte", "Hale", "Moretti", "Navarro", "Okafor", "Sorensen")
PLANT_GIVEN_PAIRS = (
    ("Marta", "Milan"),
    ("Teo", "Tomas"),
    ("Ada", "Anton"),
    ("Lena", "Lukas"),
    ("Rosa", "Rafael"),
    ("Elsa", "Emil"),
)
PLANT_MATERIAL_WORDS = (("Cork", "Rubber"), ("Glass", "Fibre"), ("Mesh", "Nylon"), ("Wool", "Felt"))
ACRONYM_SHAPES = (
    (("Canyon", "Coastal"), ("Camp Stove", "Compression Sock")),
    (("Coastal", "Canyon"), ("Trail Pack", "Trekking Pole")),
    (("Tundra", "Trail"), ("Trail Sandal", "Tarp Shelter")),
)
SKU_SHAPES = (("Summit", "Rain Shell"), ("Ridge", "Base Layer"), ("Valley", "Dome Tent"), ("Alpine", "Headlamp"))
PLANT_SWAPPABLE_NAMES = (("Ellis", "Morgan"), ("Grant", "Hayes"), ("Rowan", "Blake"), ("Lowry", "Pierce"))
PLANT_ORGANISATION_WORDS = (("Quarry", "Ashcombe"), ("Ropeworks", "Dunmere"), ("Tannery", "Kelloway"))
PLANT_PLACE_PAIRS = (("Ashcombe", "Kelloway"), ("Dunmere", "Pellbury"), ("Rookhurst", "Wendlow"))
PLANT_ROTATED_ORGANISATIONS = (
    ("Corrow", "Union", "Bank"),
    ("Thistlebank", "Federal", "Looms"),
    ("Marrick", "Mutual", "Trust"),
)
PLANT_ROTATED_PRODUCTS = (("Pellbury", "Approach Shoe"), ("Rookhurst", "Water Filter"), ("Wendlow", "Camp Chair"))


@dataclass(frozen=True)
class Collision:
    kind: str
    a: str
    b: str
    shared: str

    def to_row(self) -> dict[str, str]:
        return asdict(self)


class _Planter:
    def __init__(self, world: World, seed: int) -> None:
        self.world = world
        self.rng = random.Random(f"wide-collisions:{seed}")
        self.places: list[str] = list(PLANT_PLACES)
        self.rng.shuffle(self.places)
        self.surnames = list(PLANT_SURNAMES)
        self.rng.shuffle(self.surnames)
        self.given = list(PLANT_GIVEN_PAIRS)
        self.rng.shuffle(self.given)
        self.used_digits = {a.split("-")[-1] for e in world.of_type("product") for a in e.aliases[1:2]}
        self.planted_materials: list[str] = []
        self.pairs: list[Collision] = []

    def place(self, initial: str | None = None) -> str:
        for index, place in enumerate(self.places):
            if initial is None or place[0] == initial:
                return self.places.pop(index)
        raise ValueError(f"no planted place left starting with {initial}")

    def place_pair(self) -> tuple[str, str]:
        for first in list(self.places):
            partner = [p for p in self.places if p != first and p[0] == first[0]]
            if partner:
                self.places.remove(first)
                self.places.remove(partner[0])
                return first, partner[0]
        raise ValueError("no two planted places left that share an initial")

    def digits(self) -> str:
        while True:
            value = f"{self.rng.randint(1000, 9999)}{self.rng.randint(0, 999):03d}"
            if value not in self.used_digits:
                self.used_digits.add(value)
                return value

    def add(self, entity: Entity) -> Entity:
        return self.world.add_entity(entity)

    def staff(self, name: str, aliases: tuple[str, ...]) -> Entity:
        entity = self.add(Entity(id=f"staff:{slugify(name)}", type="staff", name=name, aliases=aliases))
        self.world.add_fact("team", entity.id, value=self.rng.choice(TEAMS), valid_from="2021-01-15")
        self.world.add_fact("certification", entity.id, value=self.rng.choice(CERTIFICATIONS), valid_from="2021-01-15")
        return entity

    def supplier(
        self, name: str, aliases: tuple[str, ...], former: tuple[str, ...] = (), renamed_on: str | None = None
    ) -> Entity:
        entity = self.add(
            Entity(
                id=f"supplier:{slugify(name)}",
                type="supplier",
                name=name,
                aliases=aliases,
                former=former,
                renamed_on=renamed_on,
            )
        )
        self.world.add_fact("country", entity.id, value=self.rng.choice(COUNTRIES), valid_from="2021-01-15")
        self.world.add_fact("employees", entity.id, value=self.rng.randrange(40, 4000, 10), valid_from="2021-01-15")
        self.world.add_fact("tier", entity.id, value=self.rng.choice(TIERS), valid_from=date_in(self.rng, 2021, 2021))
        return entity

    def product(self, name: str, category: str, sku: str, acronym: str | None = None) -> Entity:
        aliases = (name, sku, acronym) if acronym else (name, sku)
        entity = self.add(Entity(id=f"product:{slugify(name)}", type="product", name=name, aliases=aliases))
        launch = date_in(self.rng, 2020, 2021)
        self.world.add_fact("category", entity.id, value=category, valid_from=launch)
        materials = sorted(e.id for e in self.world.of_type("material") if e.id not in self.planted_materials)
        uses = [self.planted_materials.pop(0)] if self.planted_materials else []
        uses.append(self.rng.choice(materials))
        for material in uses:
            self.world.add_fact("uses", entity.id, target=material, valid_from=launch)
        price = self.rng.randrange(20, 900, 5)
        for year in FISCAL_YEARS:
            self.world.add_fact("price", entity.id, value=price, period=year)
            price += self.rng.randrange(0, 40, 5)
        return entity

    def pair(self, kind: str, a: Entity, b: Entity, shared: str) -> None:
        self.pairs.append(Collision(kind=kind, a=a.id, b=b.id, shared=shared))

    def people(self) -> None:
        for kind in (INITIAL_SURNAME, INITIAL_ONLY):
            for _ in range(PAIRS_PER_KIND):
                last = self.surnames.pop()
                first, other = self.given.pop()
                initial_form = f"{first[0]}. {last}"
                if kind == INITIAL_SURNAME:
                    a = self.staff(f"{first} {last}", (f"{first} {last}", initial_form, f"{last}, {first}"))
                    b = self.staff(f"{other} {last}", (f"{other} {last}", f"{last}, {other}"))
                else:
                    a = self.staff(f"{first} {last}", (f"{first} {last}", f"{last}, {first}"))
                    b = self.staff(initial_form, (initial_form, f"{last}, {first[0]}."))
                self.pair(kind, a, b, initial_form)

    def materials(self) -> None:
        words = list(PLANT_MATERIAL_WORDS)
        self.rng.shuffle(words)
        for first, second in words[:PAIRS_PER_KIND]:
            grade = self.rng.choice(MATERIAL_GRADES)
            made = []
            for family in (f"{first} {second}", f"{second} {first}"):
                name = f"{family} {grade}"
                made.append(
                    self.add(
                        Entity(
                            id=f"material:{slugify(name)}",
                            type="material",
                            name=name,
                            aliases=(name, f"{grade} {family}", f"{family} ({grade})"),
                        )
                    )
                )
            self.planted_materials += [made[0].id, made[1].id]
            self.pair(MATERIAL_PERMUTATION, made[0], made[1], f"{first} {second} {grade}")

    def skus(self) -> None:
        shapes = list(SKU_SHAPES)
        self.rng.shuffle(shapes)
        for _ in range(PAIRS_PER_KIND):
            digits = self.digits()
            made = []
            for line, category in (shapes[0], shapes[1]):
                name = f"{self.place()} {line} {category}"
                prefix = "".join(w[0] for w in name.split()).upper()
                made.append(self.product(name, category, f"{prefix}-{digits}"))
            shapes = shapes[2:] + shapes[:2]
            self.pair(SKU_DIGITS, made[0], made[1], digits)

    def acronyms(self) -> None:
        shapes = list(ACRONYM_SHAPES)
        self.rng.shuffle(shapes)
        for lines, categories in shapes[:PAIRS_PER_KIND]:
            places = self.place_pair()
            made = []
            for place, line, category in zip(places, lines, categories, strict=True):
                name = f"{place} {line} {category}"
                acronym = "".join(w[0] for w in name.split()).upper()
                made.append(self.product(name, category, f"{acronym}-{self.digits()}", acronym))
            self.pair(SHARED_ACRONYM, made[0], made[1], str(made[0].aliases[2]))

    def suppliers(self) -> None:
        for _ in range(PAIRS_PER_KIND):
            place, street = self.place(), self.rng.choice(STREETS)
            short, long = self.rng.choice(SUPPLIER_SUFFIXES)
            stem = f"{place} {street}"
            supplier = self.supplier(f"{stem} {short}", (f"{stem} {short}", stem, f"{stem} {long}"))
            store = self.add(
                Entity(
                    id=f"store:{slugify(stem + ' Store')}",
                    type="store",
                    name=f"{stem} Store",
                    aliases=(f"{stem} Store", stem),
                )
            )
            self.world.add_fact("region", store.id, value=self.rng.choice(REGIONS), audience="Ops")
            sales = self.rng.randrange(400_000, 9_000_000, 500)
            for year in FISCAL_YEARS:
                self.world.add_fact("sales", store.id, value=sales, period=year, audience="Ops")
                self.world.add_fact(
                    "rating", store.id, value=self.rng.randrange(30, 50) / 10, period=year, audience="Ops"
                )
                sales += self.rng.randrange(-200_000, 500_000, 500)
            self.pair(SUPPLIER_STORE, supplier, store, stem)
        trades = list(SUPPLIER_TRADES)
        self.rng.shuffle(trades)
        for _ in range(PAIRS_PER_KIND):
            place, trade = self.place(), trades.pop()
            stem = f"{place} {trade}"
            former = f"{place} & {trade} Partners"
            short, long = self.rng.choice(SUPPLIER_SUFFIXES)
            renamed = self.supplier(
                f"{stem} {short}",
                (f"{stem} {short}", stem, f"{stem} {long}"),
                former=(former,),
                renamed_on=date_in(self.rng, 2022, 2024),
            )
            other_short, other_long = self.rng.choice([s for s in SUPPLIER_SUFFIXES if s[0] != short])
            reused = self.supplier(
                f"{former} {other_short}",
                (f"{former} {other_short}", f"{place} and {trade} Partners {other_long}"),
            )
            self.pair(REUSED_FORMER_NAME, renamed, reused, former)
        for _ in range(PAIRS_PER_KIND):
            place, trade = self.place(), trades.pop()
            stem = f"{place} {trade}"
            forms = self.rng.sample(SUPPLIER_SUFFIXES, 2)
            made = [self.supplier(f"{stem} {short}", (f"{stem} {short}", f"{stem} {long}")) for short, long in forms]
            self.pair(LEGAL_FORM_ONLY, made[0], made[1], stem)

    def store(self, stem: str) -> Entity:
        store = self.add(
            Entity(
                id=f"store:{slugify(stem + ' Store')}", type="store", name=f"{stem} Store", aliases=(f"{stem} Store",)
            )
        )
        self.world.add_fact("region", store.id, value=self.rng.choice(REGIONS), audience="Ops")
        sales = self.rng.randrange(400_000, 9_000_000, 500)
        for year in FISCAL_YEARS:
            self.world.add_fact("sales", store.id, value=sales, period=year, audience="Ops")
            self.world.add_fact("rating", store.id, value=self.rng.randrange(30, 50) / 10, period=year, audience="Ops")
            sales += self.rng.randrange(-200_000, 500_000, 500)
        return store

    def reversed_names(self) -> None:
        names = list(PLANT_SWAPPABLE_NAMES)
        self.rng.shuffle(names)
        for first, second in names[:PAIRS_PER_KIND]:
            a = self.staff(f"{first} {second}", (f"{first} {second}", f"{second}, {first}"))
            b = self.staff(f"{second} {first}", (f"{second} {first}", f"{first}, {second}"))
            self.pair(REVERSED_PERSON, a, b, f"{first} {second}")
        for trade, place in PLANT_ORGANISATION_WORDS:
            short, long = self.rng.choice(SUPPLIER_SUFFIXES)
            a = self.supplier(f"{trade} of {place} {short}", (f"{trade} of {place} {short}", f"{trade} of {place}"))
            b = self.supplier(f"{place} {trade} {long}", (f"{place} {trade} {long}", f"{place} {trade}"))
            self.pair(REVERSED_ORGANISATION, a, b, f"{place} {trade}")
        for first, second in PLANT_PLACE_PAIRS:
            self.pair(REVERSED_PLACE, self.store(f"{first} {second}"), self.store(f"{second} {first}"), first)
        for place, line in PLANT_ROTATED_PRODUCTS:
            made = []
            for name in (f"{place} {line}", f"{line} {place}"):
                prefix = "".join(w[0] for w in name.split()).upper()
                made.append(self.product(name, line, f"{prefix}-{self.digits()}"))
            self.pair(ROTATED_PRODUCT, made[0], made[1], f"{place} {line}")
        for place, word, trade in PLANT_ROTATED_ORGANISATIONS:
            forms = self.rng.sample(SUPPLIER_SUFFIXES, 2)
            made = [
                self.supplier(f"{name} {short}", (f"{name} {short}", name, f"{name} {long}"))
                for name, (short, long) in zip(
                    (f"{place} {word} {trade}", f"{word} {trade} {place}"), forms, strict=True
                )
            ]
            self.pair(ROTATED_ORGANISATION, made[0], made[1], f"{place} {word} {trade}")


def plant_collisions(world: World, seed: int) -> list[Collision]:
    planter = _Planter(world, seed)
    planter.people()
    planter.materials()
    planter.acronyms()
    planter.skus()
    planter.suppliers()
    planter.reversed_names()
    return planter.pairs


def write_collisions(pairs: list[Collision], out: Path) -> None:
    lines = "".join(json.dumps(p.to_row(), sort_keys=True) + "\n" for p in sorted(pairs, key=lambda p: (p.kind, p.a)))
    (out / COLLISIONS_FILE).write_text(lines, encoding="utf-8")


def load_collisions(truth: Path) -> list[Collision]:
    path = truth / COLLISIONS_FILE
    if not path.exists():
        return []
    return [Collision(**json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines() if line]
