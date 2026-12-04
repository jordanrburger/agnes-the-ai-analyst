from __future__ import annotations

import os
import re
import textwrap
from dataclasses import dataclass


@dataclass(frozen=True)
class Diagram:
    title: str
    kind: str
    nodes: tuple[str, ...]
    edges: tuple[tuple[str, str, str], ...]
    caption: str


def parse_fields(body: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    key = None
    for line in body.split("\n"):
        m = re.match(r"^([a-z_]+):\s*(.*)$", line)
        if m:
            key = m.group(1)
            fields[key] = m.group(2).strip()
        elif key and line.strip():
            fields[key] += " " + line.strip()
    return fields


PRODUCT_NODE_NAMES = frozenset({"agnes", "{{ brand }}"})


def short_name(name: str) -> str:
    return re.sub(r"\s*\(.*\)\s*$", "", name).strip().lower()


def is_product_node(name: str) -> bool:
    return short_name(name) in PRODUCT_NODE_NAMES


def parse_diagram(fields: dict[str, str]) -> tuple[Diagram, list[str]]:
    nodes = [n.strip() for n in fields.get("nodes", "").split(";") if n.strip()]
    edges: list[tuple[str, str, str]] = []
    issues: list[str] = []
    lookup = {n.lower(): n for n in nodes}
    shorts: dict[str, str] = {}
    for n in nodes:
        shorts.setdefault(short_name(n), n)

    def resolve(ref: str) -> str:
        r = ref.strip()
        if r.lower() in lookup:
            return lookup[r.lower()]
        if r.lower() in shorts:
            return shorts[r.lower()]
        cands = [n for n in nodes if n.lower().startswith(r.lower())]
        if len(cands) == 1:
            return cands[0]
        scored = sorted(
            ((len(os.path.commonprefix([n.lower(), r.lower()])), n) for n in nodes),
            reverse=True,
        )
        if scored and scored[0][0] >= max(10, int(0.6 * len(r))) and (len(scored) == 1 or scored[1][0] < scored[0][0]):
            issues.append(f"edge endpoint '{r}' not in nodes; matched to '{scored[0][1]}' by prefix")
            return scored[0][1]
        issues.append(f"edge endpoint '{r}' not in nodes; added as its own node")
        nodes.append(r)
        lookup[r.lower()] = r
        return r

    for raw in fields.get("edges", "").split(";"):
        raw = raw.strip()
        if not raw:
            continue
        if "->" not in raw:
            issues.append(f"edge '{raw}' has no '->'")
            continue
        a, rest = re.split(r"\s*->\s*", raw, maxsplit=1)
        if ": " in rest:
            b, label = rest.split(": ", 1)
        else:
            b, label = rest, ""
        edges.append((resolve(a), resolve(b), label.strip()))
    diagram = Diagram(
        title=fields.get("title", ""),
        kind=fields.get("kind", "flow").strip(),
        nodes=tuple(nodes),
        edges=tuple(edges),
        caption=fields.get("caption", ""),
    )
    return diagram, issues


def mm_text(s: str) -> str:
    return s.replace('"', "#quot;").replace("#", "#35;").replace("#35;quot;", "#quot;").replace(";", ",")


NATURAL_WIDTH_INIT = '%%{init: {"flowchart": {"useMaxWidth": false}, "sequence": {"useMaxWidth": false}}}%%'
WIDE_FLOW_NODES = 6


def mermaid_source(d: Diagram) -> str:
    return NATURAL_WIDTH_INIT + "\n" + _mermaid_body(d)


DETAIL_WIDTH = 26


def _wrap_detail(label: str) -> str:
    head, sep, rest = label.partition(" (")
    if not sep:
        return label
    lines = textwrap.wrap("(" + rest, DETAIL_WIDTH, break_long_words=False)
    return "<br/>".join([head, *lines])


def _mermaid_body(d: Diagram) -> str:
    ids = {n: f"n{i + 1}" for i, n in enumerate(d.nodes)}
    if d.kind == "sequence":
        out = ["sequenceDiagram"]
        for n in d.nodes:
            out.append(f"    participant {ids[n]} as {mm_text(n)}")
        for a, b, label in d.edges:
            out.append(f"    {ids[a]}->>{ids[b]}: {mm_text(label) or ' '}")
        return "\n".join(out)
    direction = "TB" if d.kind == "layers" or len(d.nodes) > WIDE_FLOW_NODES else "LR"
    out = [f"flowchart {direction}"]
    for n in d.nodes:
        label = mm_text(n)
        label = _wrap_detail(label)
        shape = ('(["', '"])') if is_product_node(n) else ('["', '"]')
        out.append(f"    {ids[n]}{shape[0]}{label}{shape[1]}")
    for a, b, label in d.edges:
        if label:
            quoted = '"' + mm_text(label) + '"'
            out.append(f"    {ids[a]} -->|{quoted}| {ids[b]}")
        else:
            out.append(f"    {ids[a]} --> {ids[b]}")
    agnes = [ids[n] for n in d.nodes if is_product_node(n)]
    if agnes:
        out.append("    classDef agnes stroke-width:3px")
        out.append(f"    class {','.join(agnes)} agnes")
    return "\n".join(out)
