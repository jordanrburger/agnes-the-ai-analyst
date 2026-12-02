from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Any

from scripts.eval.lock import LockMismatch, load_lock, tree_digest
from scripts.eval.wide_company.collisions import KINDS, load_collisions
from scripts.eval.wide_company.world import MATERIAL_GRADES, Entity, load_truth
from src.facts.match_keys import WORDS, identity_from_mapping, match_keys
from src.facts.merge_plan import resolution_roots
from src.facts.resolution import GENERIC_TOKENS

TYPE_ALIAS = {"staff": "person"}
MIN_CORE_CHARS = 3
MAX_QUALIFIER_TOKENS = 3
MIN_SKU_DIGITS = 6
IDENTITY_ATTRS = frozenset({"sku", "project_code", "incident_id", "former_name", "name"})
EXAMPLES = 5
NAME = "name"
INITIAL_FORM = "initial_form"
INITIAL_FULL = "initial_full"
_TOKEN_SPLIT = re.compile(r"[^0-9a-z]+")
_PROJECT_CODE = re.compile(r"\((P-\d+)\)")
FIXTURE_IDENTITY = identity_from_mapping(
    {
        "product": {"sku": True},
        "project": {"project_code": True},
        "incident": {"incident_id": True},
        "supplier": {"former_name": "alias"},
        "person": {"name": "person_name"},
    }
)
SHIPPED_RESOLVER = "shipped resolver with the fixture's Identifying Attributes"

Key = tuple[str, str, str]


@dataclass(frozen=True)
class Node:
    id: str
    type: str
    words: tuple[str, ...]
    attrs: Mapping[str, Any]


def tokens(text: Any) -> list[str]:
    return [t for t in _TOKEN_SPLIT.split(str(text or "").lower()) if t]


def slug(text: Any) -> str:
    return "-".join(tokens(text))


def _core(words: Sequence[str], type_: str) -> tuple[str, ...]:
    kept = [t for t in words if t not in GENERIC_TOKENS]
    type_words = tokens(type_.replace("_", " "))
    if type_words and len(kept) > len(type_words) and kept[-len(type_words) :] == type_words:
        kept = kept[: -len(type_words)]
    return tuple(kept or words)


def _name(words: Sequence[str], type_: str) -> Key | None:
    core = _core(words, type_)
    if sum(len(t) for t in core) < MIN_CORE_CHARS:
        return None
    return (type_, NAME, "-".join(core))


def _values(node: Node, attr: str) -> list[Any]:
    value = node.attrs.get(attr)
    if isinstance(value, list):
        return [v for v in value if v not in (None, "")]
    return [] if value in (None, "") else [value]


def strict_name(node: Node) -> list[Key]:
    key = _name(node.words, node.type)
    return [key] if key else []


def qualifier_order(node: Node) -> list[Key]:
    out = []
    for attr in sorted(node.attrs):
        if attr in IDENTITY_ATTRS:
            continue
        for value in _values(node, attr):
            if not isinstance(value, (str, int, float)) or isinstance(value, bool):
                continue
            value_words = tokens(value)
            if not value_words or len(value_words) > MAX_QUALIFIER_TOKENS or len(node.words) <= len(value_words):
                continue
            if list(node.words[: len(value_words)]) == value_words:
                key = _name([*node.words[len(value_words) :], *value_words], node.type)
                if key:
                    out.append(key)
    return out


def _person_words(node: Node) -> list[str]:
    raw = str(next(iter(_values(node, "name")), " ".join(node.words))).strip()
    if "," in raw:
        last, _, first = raw.partition(",")
        raw = f"{first} {last}"
    return tokens(raw)


def _initial_keys(node: Node) -> list[Key]:
    if node.type != "person":
        return []
    words = _person_words(node)
    if len(words) < 2:
        return []
    given, last = words[:-1], words[-1]
    value = "-".join([*(t[0] for t in given), last])
    return [("person", INITIAL_FORM if len(given[0]) == 1 else INITIAL_FULL, value)]


def initials(node: Node) -> list[Key]:
    return _initial_keys(node)


def initials_unguarded(node: Node) -> list[Key]:
    return [("person", "initial_any", value) for _, _, value in _initial_keys(node)]


def person_name_order(node: Node) -> list[Key]:
    words = _person_words(node) if node.type == "person" else []
    if len(words) < 2 or len(words[0]) == 1:
        return []
    return [("person", "person", "-".join(words))]


def sku_digits(node: Node) -> list[Key]:
    if node.type != "product":
        return []
    out = []
    for value in [" ".join(node.words), *_values(node, "sku")]:
        digits = [t for t in tokens(value) if t.isdigit() and len(t) >= MIN_SKU_DIGITS]
        if digits:
            out.append(("product", "sku_digits", digits[-1]))
    return out


def _sorted(node: Node) -> list[Key]:
    core = sorted(t for t in node.words if t not in GENERIC_TOKENS)
    return [(node.type, "sorted", "-".join(core))] if sum(len(t) for t in core) >= MIN_CORE_CHARS else []


def word_order(node: Node) -> list[Key]:
    return _sorted(node)


def word_order_material(node: Node) -> list[Key]:
    return _sorted(node) if node.type == "material" else []


def word_order_rotation(node: Node) -> list[Key]:
    keys = match_keys(
        f"{node.type}:{'-'.join(node.words)}", node.type, node.attrs, FIXTURE_IDENTITY.get(node.type), word_order=True
    )
    return [(node.type, key.kind, key.value) for key in keys if key.kind == WORDS]


def supplier_store_core(node: Node) -> list[Key]:
    if node.type not in ("supplier", "store"):
        return []
    core = [t for t in node.words if t not in GENERIC_TOKENS and t != "store"]
    return [("supplier|store", "core", "-".join(core))] if core else []


def identifier(type_: str, attr: str) -> Callable[[Node], list[Key]]:
    def keys(node: Node) -> list[Key]:
        if node.type != type_:
            return []
        out: list[Key] = [(type_, "ident", "-".join(node.words))]
        for value in _values(node, attr):
            value_words = tokens(value)
            if not value_words:
                continue
            out.append((type_, "ident", "-".join(value_words)))
            if len(node.words) > len(value_words) and list(node.words[-len(value_words) :]) == value_words:
                key = _name(node.words[: -len(value_words)], type_)
                if key:
                    out.append(key)
        return out

    return keys


def alias(type_: str, attr: str) -> Callable[[Node], list[Key]]:
    def keys(node: Node) -> list[Key]:
        if node.type != type_:
            return []
        found = [_name(tokens(value), type_) for value in _values(node, attr)]
        return [k for k in found if k]

    return keys


RULES: dict[str, Callable[[Node], list[Key]]] = {
    "strict_name": strict_name,
    "initials": initials,
    "initials_unguarded": initials_unguarded,
    "person_name_order": person_name_order,
    "qualifier_order": qualifier_order,
    "sku_digits": sku_digits,
    "word_order": word_order,
    "word_order_material": word_order_material,
    "word_order_rotation": word_order_rotation,
    "supplier_store_core": supplier_store_core,
    "identifier product.sku": identifier("product", "sku"),
    "identifier project.project_code": identifier("project", "project_code"),
    "identifier incident.incident_id": identifier("incident", "incident_id"),
    "identifier supplier.former_name": identifier("supplier", "former_name"),
    "alias supplier.former_name": alias("supplier", "former_name"),
}
SUGGESTED_7212 = (
    "strict_name",
    "qualifier_order",
    "person_name_order",
    "initials",
    "identifier product.sku",
    "identifier project.project_code",
    "identifier incident.incident_id",
    "alias supplier.former_name",
)
CONFIGS: tuple[tuple[str, tuple[str, ...]], ...] = (
    *((name, (name,)) for name in RULES if name != "initials"),
    ("initials", ("person_name_order", "initials")),
    ("#7212 with its five suggested Identifying Attributes", SUGGESTED_7212),
    ("every rule", tuple(name for name in RULES if name != "initials_unguarded")),
    (SHIPPED_RESOLVER, ()),
)


def _clusters(nodes: Sequence[Node], rules: Sequence[str]) -> dict[str, str]:
    parent = {n.id: n.id for n in nodes}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    buckets: dict[Key, set[str]] = defaultdict(set)
    touched: set[Key] = set()
    for node in nodes:
        for key in strict_name(node):
            buckets[key].add(node.id)
        for rule in rules:
            for key in RULES[rule](node):
                buckets[key].add(node.id)
                touched.add(key)
    for key in sorted(touched):
        if key[1] in (INITIAL_FORM, INITIAL_FULL):
            continue
        members = sorted(buckets[key])
        for other in members[1:]:
            union(members[0], other)
    for key in sorted(k for k in touched if k[1] == INITIAL_FORM):
        holders = {find(m) for m in buckets.get((key[0], INITIAL_FULL, key[2]), ())}
        if len(holders) == 1:
            target = next(iter(holders))
            for member in sorted(buckets[key]):
                union(member, target)
    return {n.id: find(n.id) for n in nodes}


def _shipped_clusters(nodes: Sequence[Node]) -> dict[str, str]:
    return resolution_roots(
        {n.id: [n.id] for n in nodes},
        {n.id: n.type for n in nodes},
        {n.id: {k: v[0] if isinstance(v, list) and len(v) == 1 else v for k, v in n.attrs.items()} for n in nodes},
        FIXTURE_IDENTITY,
        word_order=True,
    )


def merged_pairs(
    nodes: Sequence[Node], labels: Mapping[str, str], rules: Sequence[str], shipped: bool = False
) -> set[tuple[str, str]]:
    cluster = _shipped_clusters(nodes) if shipped else _clusters(nodes, rules)
    entities: dict[str, set[str]] = defaultdict(set)
    for node_id, root in cluster.items():
        if node_id in labels:
            entities[root].add(labels[node_id])
    return {pair for found in entities.values() for pair in combinations(sorted(found), 2)}


def entity_attrs(entity: Entity) -> dict[str, Any]:
    if entity.type == "product" and len(entity.aliases) > 1:
        return {"sku": entity.aliases[1]}
    if entity.type == "project":
        codes = [m.group(1) for a in entity.aliases if (m := _PROJECT_CODE.search(a))]
        return {"project_code": codes[0]} if codes else {}
    if entity.type == "incident":
        return {"incident_id": entity.name}
    if entity.type == "supplier" and entity.former:
        return {"former_name": entity.former[0]}
    if entity.type == "material" and entity.name.split()[-1] in MATERIAL_GRADES:
        return {"variant": entity.name.split()[-1]}
    return {}


def written_forms(entities: Iterable[Entity]) -> dict[str, dict[str, Any]]:
    forms: dict[str, dict[str, Any]] = {}
    for entity in sorted(entities, key=lambda e: e.id):
        type_ = TYPE_ALIAS.get(entity.type, entity.type)
        base = entity_attrs(entity)
        for form in [entity.id.split(":", 1)[1], entity.name, *entity.aliases, *entity.former]:
            node_id = f"{type_}:{slug(form)}"
            row = forms.setdefault(node_id, {"type": type_, "entities": set(), "attrs": {}})
            row["entities"].add(entity.id)
            attrs = base | ({"name": form} if type_ == "person" else {})
            for key, value in attrs.items():
                row["attrs"].setdefault(key, value)
    return forms


def _node(node_id: str, type_: str, attrs: Mapping[str, Any]) -> Node:
    return Node(id=node_id, type=type_, words=tuple(tokens(node_id.split(":", 1)[1])), attrs=attrs)


def truth_surface(entities: Iterable[Entity]) -> tuple[list[Node], dict[str, str], int]:
    forms = written_forms(entities)
    nodes, labels, ambiguous = [], {}, 0
    for node_id, row in sorted(forms.items()):
        if len(row["entities"]) > 1:
            ambiguous += 1
            continue
        nodes.append(_node(node_id, row["type"], row["attrs"]))
        labels[node_id] = next(iter(row["entities"]))
    return nodes, labels, ambiguous


def build_replay(entities: Iterable[Entity], extracted: Path) -> tuple[list[Node], dict[str, str], int]:
    forms = written_forms(entities)
    attrs: dict[str, dict[str, Any]] = {}
    with extracted.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            for node in row.get("nodes") or []:
                found = attrs.setdefault(str(node["id"]), {})
                for key, value in (node.get("attrs") or {}).items():
                    seen = found.setdefault(key, [])
                    for item in value if isinstance(value, list) else [value]:
                        if item not in (None, "") and item not in seen:
                            seen.append(item)
            for edge in row.get("edges") or []:
                for side in ("src", "dst"):
                    if edge.get(side):
                        attrs.setdefault(str(edge[side]), {})
    nodes, labels, ambiguous = [], {}, 0
    for node_id, found in sorted(attrs.items()):
        type_, sep, rest = node_id.partition(":")
        if not sep or not tokens(rest):
            continue
        type_ = TYPE_ALIAS.get(type_, type_)
        hit = forms.get(f"{type_}:{slug(rest)}", {}).get("entities", set())
        if len(hit) > 1:
            ambiguous += 1
            continue
        nodes.append(_node(f"{type_}:{slug(rest)}", type_, found))
        if hit:
            labels[nodes[-1].id] = next(iter(hit))
    unique = {n.id: n for n in nodes}
    return list(unique.values()), labels, ambiguous


def score(
    nodes: Sequence[Node], labels: Mapping[str, str], ambiguous: int, planted: Mapping[tuple[str, str], str]
) -> dict[str, Any]:
    totals = {kind: sum(1 for k in planted.values() if k == kind) for kind in KINDS}
    rows = []
    for name, rules in CONFIGS:
        pairs = merged_pairs(nodes, labels, rules, shipped=name == SHIPPED_RESOLVER)
        hit = {kind: 0 for kind in KINDS if totals[kind]}
        for pair in pairs:
            if pair in planted:
                hit[planted[pair]] += 1
        unplanted = sorted(p for p in pairs if p not in planted)
        rows.append(
            {
                "rule": name,
                "false_merges": len(pairs),
                "planted": {kind: f"{count} of {totals[kind]}" for kind, count in hit.items()},
                "unplanted": len(unplanted),
                "unplanted_examples": [list(p) for p in unplanted[:EXAMPLES]],
            }
        )
    return {"nodes": len(nodes), "labelled": len(labels), "ambiguous_forms_left_out": ambiguous, "rules": rows}


def score_lock(lock_path: Path, build: Path | None = None) -> dict[str, Any]:
    lock = load_lock(lock_path)
    truth = lock.file("truth")
    if not truth.exists() or tree_digest(truth) != lock.raw["files"]["truth"]["sha256"]:
        raise LockMismatch(f"the truth tables differ from {lock.path.name}; rebuild them with generate")
    world = load_truth(truth, int(lock.raw["seed"]))
    collisions = load_collisions(truth)
    planted: dict[tuple[str, str], str] = {(min(c.a, c.b), max(c.a, c.b)): c.kind for c in collisions}
    shared_form = sorted(
        c.kind
        for c in collisions
        if set(written_forms([world.entities[c.a]])) & set(written_forms([world.entities[c.b]]))
    )
    report: dict[str, Any] = {
        "lock": lock.path.name,
        "version": lock.raw.get("version"),
        "planted_pairs": len(collisions),
        "planted_pairs_sharing_a_written_form": shared_form,
        "truth": score(*truth_surface(world.entities.values()), planted),
    }
    if build is not None:
        report["build"] = {
            "path": str(build),
            **score(*build_replay(world.entities.values(), build / "extracted.jsonl"), planted),
        }
    return report
