from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scripts.eval.lock import LockMismatch, load_lock, tree_digest
from scripts.eval.wide_company.collisions import PLANT_PLACES, Collision, load_collisions
from scripts.eval.wide_company.false_merges import FIXTURE_IDENTITY, TYPE_ALIAS, entity_attrs, slug
from scripts.eval.wide_company.world import (
    MULTI_VALUED,
    SUPPLIER_SUFFIXES,
    SUPPLIER_TRADES,
    Entity,
    World,
    load_truth,
)
from scripts.facts_quality_report import wilson_interval
from src.facts.match_keys import TypeIdentity
from src.facts.merge_plan import resolution_roots
from src.organisation_list import MIN_CORE_CHARS, OrganisationIndex, core_of

PLAIN = "plain"
TWO_NAMESAKES = "two_namesakes"
SAME_CORE = "same_exact_core"
CROSS_TYPE = "cross_type_same_core"
KINDS = (PLAIN, TWO_NAMESAKES, SAME_CORE, CROSS_TYPE)
LIST_ROW = "list_row"
PEOPLE = frozenset({"person"})
EXAMPLES = 6
RULE_EXAMPLES = 20
BEFORE = "shipped resolver, list rows as nodes"
AFTER = "list lookup first, then the shipped resolver"
SMALL_N = "small n; pairs we planted, not a sample of real names"

LIST_ATTACH = "list"
NAME_RULE = "name_rule"
REVIEW = "review"


@dataclass(frozen=True)
class Form:
    surface: str
    node_id: str
    attrs: Mapping[str, Any]


@dataclass(frozen=True)
class Probe:
    kind: str
    collision: str
    on_list: str
    probed: str
    as_type: str
    off_list: frozenset[str]


@dataclass
class Outcome:
    false_merge: bool = False
    by_list: bool = False
    by_name_rule: bool = False
    review: bool = False
    right_row: bool = False
    unplanted: set[str] = field(default_factory=set)
    forms: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Registry:
    world: World
    row_of: Mapping[str, str]
    entity_of: Mapping[str, str]
    by_type: Mapping[str, Sequence[str]]
    identity: Mapping[str, TypeIdentity]


def node_type(entity: Entity) -> str:
    return TYPE_ALIAS.get(entity.type, entity.type)


def with_row_identifier(identity: Mapping[str, TypeIdentity], types: Iterable[str]) -> dict[str, TypeIdentity]:
    out = dict(identity)
    for type_ in types:
        base = out.get(type_) or TypeIdentity()
        out[type_] = TypeIdentity(
            identifiers=base.identifiers | {LIST_ROW},
            aliases=base.aliases,
            person_names=base.person_names,
        )
    return out


def build_registry(world: World) -> Registry:
    row_of: dict[str, str] = {}
    entity_of: dict[str, str] = {}
    by_type: dict[str, list[str]] = defaultdict(list)
    for number, entity in enumerate(sorted(world.entities.values(), key=lambda e: e.id), start=1):
        row_id = f"row-{number:05d}"
        row_of[entity.id] = row_id
        entity_of[row_id] = entity.id
        by_type[node_type(entity)].append(entity.id)
    identity = with_row_identifier(FIXTURE_IDENTITY, by_type)
    return Registry(world, row_of, entity_of, dict(by_type), identity)


def forms_of(entity: Entity, as_type: str) -> list[Form]:
    base = entity_attrs(entity)
    out: dict[str, Form] = {}
    for surface in [entity.name, *entity.aliases, *entity.former]:
        node_id = f"{as_type}:{slug(surface)}"
        attrs = base | ({"name": surface} if as_type in PEOPLE else {})
        out.setdefault(node_id, Form(surface, node_id, attrs))
    return list(out.values())


def row_fact(as_type: str, row_id: str) -> str:
    return f"{as_type}:{row_id}"


def _row_attrs(entity: Entity, row_id: str, as_type: str) -> dict[str, Any]:
    return {LIST_ROW: row_id} | ({"name": entity.name} if as_type in PEOPLE else {})


def list_rows(registry: Registry, as_type: str, off_list: frozenset[str]) -> list[tuple[str, str]]:
    world = registry.world
    return [
        (registry.row_of[eid], world.entities[eid].name)
        for eid in registry.by_type.get(as_type, ())
        if eid not in off_list
    ]


def _resolve(
    registry: Registry,
    as_type: str,
    rows: Sequence[tuple[str, str]],
    forms: Sequence[Form],
    attached: Mapping[str, str],
    held: set[str],
) -> dict[str, str]:
    world = registry.world
    aliases: dict[str, list[str]] = {}
    attrs: dict[str, Mapping[str, Any]] = {}
    for row_id, _ in rows:
        fact = row_fact(as_type, row_id)
        entity = world.entities[registry.entity_of[row_id]]
        aliases[fact] = [fact, f"{as_type}:{slug(entity.name)}"]
        attrs[fact] = _row_attrs(entity, row_id, as_type)
    for form in forms:
        if form.node_id in held:
            continue
        if form.node_id in attached:
            aliases[row_fact(as_type, attached[form.node_id])].append(form.node_id)
            continue
        aliases.setdefault(form.node_id, [form.node_id])
        attrs.setdefault(form.node_id, form.attrs)
    types = dict.fromkeys(aliases, as_type)
    return resolution_roots(aliases, types, attrs, registry.identity, word_order=True)


def _landing(roots: Mapping[str, str], as_type: str, form: Form, attached: Mapping[str, str]) -> str:
    if form.node_id in attached:
        return roots[row_fact(as_type, attached[form.node_id])]
    return roots[form.node_id]


def run_probe(registry: Registry, probe: Probe, registry_first: bool) -> Outcome:
    world = registry.world
    rows = list_rows(registry, probe.as_type, probe.off_list)
    forms = forms_of(world.entities[probe.probed], probe.as_type)
    attached: dict[str, str] = {}
    held: set[str] = set()
    if registry_first:
        index = OrganisationIndex.from_rows(rows)
        for form in forms:
            linked, ambiguous = index.in_entities([form.surface])
            if ambiguous:
                held.add(form.node_id)
            elif linked:
                attached[form.node_id] = next(iter(linked))
    roots = _resolve(registry, probe.as_type, rows, forms, attached, held)
    row_root = {roots[row_fact(probe.as_type, rid)]: registry.entity_of[rid] for rid, _ in rows}
    outcome = Outcome()
    for form in forms:
        if form.node_id in held:
            outcome.review = True
            outcome.forms[form.surface] = REVIEW
            continue
        owner = row_root.get(_landing(roots, probe.as_type, form, attached))
        linked_to = registry.entity_of.get(attached.get(form.node_id, ""))
        how = LIST_ATTACH if linked_to is not None and linked_to == owner else NAME_RULE
        if owner is None:
            outcome.forms[form.surface] = "unlinked"
        elif owner == probe.probed:
            outcome.right_row = True
            outcome.forms[form.surface] = f"right row by {how}"
        elif owner == probe.on_list:
            outcome.false_merge = True
            outcome.by_list = outcome.by_list or how == LIST_ATTACH
            outcome.by_name_rule = outcome.by_name_rule or how == NAME_RULE
            outcome.forms[form.surface] = f"namesake's row by {how}"
        else:
            outcome.unplanted.add(owner)
            outcome.forms[form.surface] = f"other row {owner} by {how}"
    return outcome


def shares_core(world: World, on_list: str, probed: str) -> bool:
    row_core = core_of(world.entities[on_list].name)
    return any(core_of(form.surface) == row_core for form in forms_of(world.entities[probed], "x"))


def probes(world: World, collisions: Sequence[Collision]) -> list[Probe]:
    out: list[Probe] = []
    for c in sorted(collisions, key=lambda c: (c.kind, c.a)):
        for a, b in ((c.a, c.b), (c.b, c.a)):
            ea, eb = world.entities[a], world.entities[b]
            if node_type(ea) != node_type(eb):
                if shares_core(world, a, b):
                    out.append(Probe(CROSS_TYPE, c.kind, a, b, node_type(ea), frozenset()))
                continue
            as_type = node_type(eb)
            out.append(Probe(PLAIN, c.kind, a, b, as_type, frozenset({b})))
            out.append(Probe(TWO_NAMESAKES, c.kind, a, b, as_type, frozenset()))
            if shares_core(world, a, b):
                out.append(Probe(SAME_CORE, c.kind, a, b, as_type, frozenset({b})))
    return out


def _rate(hits: int, total: int) -> dict[str, Any]:
    interval = wilson_interval(hits, total)
    return {
        "false_merges": hits,
        "pairs": total,
        "rate": round(hits / total, 4) if total else None,
        "wilson_95": [round(x, 4) for x in interval] if interval else None,
        "interval_note": SMALL_N,
    }


def _summary(rows: Sequence[tuple[Probe, Outcome]], registry_first: bool) -> dict[str, Any]:
    total = len(rows)
    out = _rate(sum(o.false_merge for _, o in rows), total)
    out["linked_by_list"] = sum(o.by_list for _, o in rows)
    out["merged_by_name_rule_into_a_row"] = sum(o.by_name_rule for _, o in rows)
    out["sent_to_review"] = sum(o.review for _, o in rows)
    out["reached_own_row"] = sum(o.right_row for _, o in rows)
    out["landed_on_an_unplanted_row"] = sum(bool(o.unplanted) for _, o in rows)
    if not registry_first:
        out.pop("linked_by_list")
        out.pop("sent_to_review")
    return out


def _examples(world: World, rows: Sequence[tuple[Probe, Outcome]]) -> list[dict[str, Any]]:
    found = [(p, o) for p, o in rows if o.false_merge or o.unplanted]
    return [
        {
            "collision": p.collision,
            "on_list": world.entities[p.on_list].name,
            "probed": world.entities[p.probed].name,
            "forms": dict(sorted(o.forms.items())),
        }
        for p, o in found[:EXAMPLES]
    ]


def _by_collision(rows: Sequence[tuple[Probe, Outcome]], after: Mapping[int, Outcome]) -> dict[str, str]:
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for position, (probe, outcome) in enumerate(rows):
        counts[probe.collision][0] += outcome.false_merge
        counts[probe.collision][1] += after[position].false_merge
        counts[probe.collision][2] += 1
    return {kind: f"before {b} of {n}, after {a} of {n}" for kind, (b, a, n) in sorted(counts.items())}


def scalar_conflicts(world: World, a: str, b: str) -> list[str]:
    def values(entity_id: str) -> dict[tuple[str, str | None], Any]:
        return {
            (f.relation, f.period): f.value
            for f in world.facts.values()
            if f.subject == entity_id and f.object is None and f.value is not None and f.relation not in MULTI_VALUED
        }

    left, right = values(a), values(b)
    return sorted(
        {relation for (relation, period), value in left.items() if right.get((relation, period), value) != value}
    )


def score_kind(registry: Registry, kind_probes: Sequence[Probe]) -> dict[str, Any]:
    world = registry.world
    before = [(p, run_probe(registry, p, registry_first=False)) for p in kind_probes]
    after = [(p, run_probe(registry, p, registry_first=True)) for p in kind_probes]
    people = [i for i, (p, _) in enumerate(after) if p.as_type in PEOPLE]
    others = [i for i in range(len(after)) if i not in set(people)]
    merged = [(p, o) for p, o in after if o.false_merge]
    conflicting = [(p, scalar_conflicts(world, p.on_list, p.probed)) for p, _ in merged]
    return {
        "pairs": len(kind_probes),
        "before": _summary(before, registry_first=False),
        "after": _summary(after, registry_first=True),
        "after_without_people": _summary([after[i] for i in others], registry_first=True),
        "after_people_only": _summary([after[i] for i in people], registry_first=True),
        "by_collision_kind": _by_collision(before, {i: o for i, (_, o) in enumerate(after)}),
        "examples_after": _examples(world, after),
        "merged_pairs_with_conflicting_values": {
            "pairs": sum(bool(c) for _, c in conflicting),
            "of_merged": len(merged),
            "attributes": sorted({r for _, c in conflicting for r in c}),
        },
    }


def core_collisions(rows: Iterable[tuple[str, str]]) -> dict[str, int]:
    listed = list(rows)
    index = OrganisationIndex.from_rows(listed)
    shared = [ids for ids in index.rows.values() if len(ids) > 1]
    return {
        "rows": len(listed),
        "too_short_to_index": index.too_short,
        "distinct_cores": len(index.rows),
        "cores_with_two_or_more_rows": len(shared),
        "names_sharing_a_core": sum(len(ids) for ids in shared),
    }


Transform = Callable[[random.Random], tuple[str, str]]


def _pick_place(rng: random.Random) -> str:
    return rng.choice(PLANT_PLACES)


def _trade(rng: random.Random) -> str:
    return rng.choice(SUPPLIER_TRADES)


def _legal_forms(rng: random.Random) -> tuple[str, str]:
    first, second = rng.sample(SUPPLIER_SUFFIXES, 2)
    return rng.choice(first), rng.choice(second)


def _legal_form_swap(rng: random.Random) -> tuple[str, str]:
    stem = f"{_pick_place(rng)} {_trade(rng)}"
    one, two = _legal_forms(rng)
    return f"{stem} {one}", f"{stem} {two}"


def _group_holdings(rng: random.Random) -> tuple[str, str]:
    stem = f"{_pick_place(rng)} {_trade(rng)}"
    return stem, f"{stem} {rng.choice(('Group', 'Holdings', 'Holding'))}"


def _ampersand_and(rng: random.Random) -> tuple[str, str]:
    place, trade = _pick_place(rng), _trade(rng)
    return f"{place} & {trade} Partners", f"{place} and {trade} Partners"


def _dots_and_case(rng: random.Random) -> tuple[str, str]:
    place, trade = _pick_place(rng), _trade(rng)
    return f"{place} {trade} Inc", f"{place.upper()} {trade.upper()} I.N.C."


def _subset(rng: random.Random) -> tuple[str, str]:
    place = _pick_place(rng)
    return place, f"{place} {_trade(rng)}"


def _word_order_two(rng: random.Random) -> tuple[str, str]:
    place, trade = _pick_place(rng), _trade(rng)
    return f"{place} {trade} Co", f"{trade} {place} Co"


def _word_order_rotated(rng: random.Random) -> tuple[str, str]:
    first, second = rng.sample(PLANT_PLACES, 2)
    trade = _trade(rng)
    return f"{first} {second} {trade} Ltd", f"{second} {trade} {first} Ltd"


def _plural(rng: random.Random) -> tuple[str, str]:
    place, trade = _pick_place(rng), _trade(rng)
    other = trade[:-1] if trade.endswith("s") else f"{trade}s"
    return f"{place} {trade}", f"{place} {other}"


def _one_letter(rng: random.Random) -> tuple[str, str]:
    place, trade = _pick_place(rng), _trade(rng)
    at = rng.randrange(1, len(place))
    letter = rng.choice([c for c in "aeiourstn" if c != place[at].lower()])
    return f"{place} {trade}", f"{place[:at]}{letter}{place[at + 1 :]} {trade}"


def _short_core(rng: random.Random) -> tuple[str, str]:
    letters = "BCDFGKLMNPRSTVZ"
    word = rng.choice(letters) + rng.choice("aeiou") + rng.choice(letters).lower()
    one, two = _legal_forms(rng)
    return f"{word} {one}", f"{word} {two}"


TRANSFORMS: tuple[tuple[str, Transform], ...] = (
    ("legal_form_swap", _legal_form_swap),
    ("group_or_holdings_added", _group_holdings),
    ("ampersand_and", _ampersand_and),
    ("dots_and_case", _dots_and_case),
    ("subset", _subset),
    ("word_order_two_words", _word_order_two),
    ("word_order_rotated_three_words", _word_order_rotated),
    ("plural", _plural),
    ("one_letter", _one_letter),
    (f"core_under_{MIN_CORE_CHARS}_chars", _short_core),
)


def _name_rules_join(row: str, probe: str) -> bool:
    left, right = f"supplier:{slug(row)}", f"supplier:{slug(probe)}"
    if left == right:
        return True
    roots = resolution_roots(
        {left: [left], right: [right]}, {left: "supplier", right: "supplier"}, {}, FIXTURE_IDENTITY, word_order=True
    )
    return roots[left] == roots[right]


def rule_table(seed: int) -> list[dict[str, Any]]:
    out = []
    for name, transform in TRANSFORMS:
        rng = random.Random(f"registry-namesakes:{seed}:{name}")
        pairs = [transform(rng) for _ in range(RULE_EXAMPLES)]
        listed = []
        for row, probe in pairs:
            index = OrganisationIndex.from_rows([("row", row)])
            listed.append(bool(index.in_entities([probe])[0]))
        out.append(
            {
                "transformation": name,
                "example": list(pairs[0]),
                "core_of_collapses": f"{sum(core_of(a) == core_of(b) for a, b in pairs)} of {RULE_EXAMPLES}",
                "list_links_on_a_one_row_list": f"{sum(listed)} of {RULE_EXAMPLES}",
                "name_rules_collapse": f"{sum(_name_rules_join(a, b) for a, b in pairs)} of {RULE_EXAMPLES}",
            }
        )
    return out


def score_lock(lock_path: Path) -> dict[str, Any]:
    lock = load_lock(lock_path)
    truth = lock.file("truth")
    if not truth.exists() or tree_digest(truth) != lock.raw["files"]["truth"]["sha256"]:
        raise LockMismatch(f"the truth tables differ from {lock.path.name}; rebuild them with generate")
    seed = int(lock.raw["seed"])
    world = load_truth(truth, seed)
    collisions = load_collisions(truth)
    registry = build_registry(world)
    planned = probes(world, collisions)
    return {
        "lock": lock.path.name,
        "version": lock.raw.get("version"),
        "before": BEFORE,
        "after": AFTER,
        "planted_pairs": len(collisions),
        "kinds": {kind: score_kind(registry, [p for p in planned if p.kind == kind]) for kind in KINDS},
        "rules": rule_table(seed),
        "core_collisions_on_the_synthetic_lists": {
            type_: core_collisions(list_rows(registry, type_, frozenset())) for type_ in sorted(registry.by_type)
        },
    }
