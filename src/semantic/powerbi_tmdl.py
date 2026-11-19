from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from src.semantic.powerbi_tmsl import PowerBiModelError

DEFINITION_MARKER = "/definition/"
MODEL_FOLDER_SUFFIX = ".SemanticModel"
MAX_FILE_CHARS = 5_000_000
MAX_FILES = 5000
MAX_TOTAL_CHARS = 50_000_000
MEMBER_KINDS = {"column", "measure", "partition", "hierarchy", "level"}
OBJECT_BODY_INDENT = 2
PROPERTY_BODY_INDENT = 1
FENCE = "```"
PROPERTY = re.compile(r"^([A-Za-z_][\w]*)\s*:\s*(.*)$")
EXPRESSION_PROPERTY = re.compile(r"^([A-Za-z_][\w]*)\s*=\s*(.*)$")
BARE_WORD = re.compile(r"^[A-Za-z_][\w]*$")
BOOLEAN_TRUE = {"true", ""}
BOOLEAN_PROPERTIES = {
    "isHidden",
    "isKey",
    "isPrivate",
    "isActive",
    "isNameInferred",
    "isDataTypeInferred",
    "isAvailableInMdx",
    "showAsVariationsOnly",
}


@dataclass
class Node:
    kind: str
    name: str = ""
    value: str | None = None
    description: str = ""
    props: dict[str, Any] = field(default_factory=dict)
    children: list["Node"] = field(default_factory=list)


def _split_name(text: str) -> tuple[str, str]:
    text = text.lstrip()
    if text.startswith("'"):
        out: list[str] = []
        index = 1
        while index < len(text):
            char = text[index]
            if char == "'":
                if text[index + 1 : index + 2] == "'":
                    out.append("'")
                    index += 2
                    continue
                return "".join(out), text[index + 1 :]
            out.append(char)
            index += 1
        return "".join(out), ""
    match = re.match(r"([^\s=:]+)(.*)$", text)
    if not match:
        return "", text
    return match.group(1), match.group(2)


def _dedent(lines: list[str]) -> str:
    body = [line for line in lines]
    while body and not body[-1].strip():
        body.pop()
    while body and not body[0].strip():
        body.pop(0)
    indents = [len(line) - len(line.lstrip("\t ")) for line in body if line.strip()]
    margin = min(indents) if indents else 0
    return "\n".join(line[margin:] if line.strip() else "" for line in body)


def _space_unit(lines: list[str]) -> int:
    widths = [
        len(line) - len(line.lstrip(" "))
        for line in lines
        if line.strip() and not line.startswith("\t") and line.startswith(" ")
    ]
    return max(min(widths), 1) if widths else 4


def _indent_of(line: str, unit: int = 4) -> int:
    tabs = 0
    spaces = 0
    for char in line:
        if char == "\t":
            tabs += 1
        elif char == " ":
            spaces += 1
        else:
            break
    return tabs + spaces // unit


def _typed(key: str, raw: str) -> Any:
    value = raw.strip()
    if key in BOOLEAN_PROPERTIES:
        return value.lower() in BOOLEAN_TRUE
    return value


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _read_body(
    lines: list[str], start: int, indent: int, minimum: int, inline: str, unit: int = 4
) -> tuple[str, int]:
    first = inline.strip()
    if first.startswith(FENCE):
        collected: list[str] = []
        index = start
        while index < len(lines) and lines[index].strip() != FENCE:
            collected.append(lines[index])
            index += 1
        return _dedent(collected), index + 1
    body: list[str] = []
    index = start
    while index < len(lines):
        line = lines[index]
        if line.strip() and _indent_of(line, unit) < indent + minimum:
            break
        body.append(line)
        index += 1
    text = _dedent(body)
    if first and text:
        return f"{first}\n{text}", index
    return first or text, index


def parse_tmdl(text: str) -> list[Node]:
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    unit = _space_unit(lines)
    roots: list[Node] = []
    stack: list[tuple[int, Node]] = []
    pending: list[str] = []
    index = 0
    while index < len(lines):
        raw = lines[index]
        index += 1
        stripped = raw.strip()
        if not stripped:
            continue
        indent = _indent_of(raw, unit)
        if stripped.startswith("///"):
            pending.append(stripped[3:].strip())
            continue
        if stripped.startswith("//"):
            continue
        while stack and stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1] if stack else None

        prop = PROPERTY.match(stripped)
        if prop and parent is not None:
            parent.props[prop.group(1)] = _typed(prop.group(1), prop.group(2))
            pending.clear()
            continue
        expr = EXPRESSION_PROPERTY.match(stripped)
        if expr and parent is not None:
            body, index = _read_body(lines, index, indent, PROPERTY_BODY_INDENT, expr.group(2), unit)
            parent.props[expr.group(1)] = body
            pending.clear()
            continue
        if parent is not None and BARE_WORD.match(stripped) and stripped not in {"annotation"}:
            if stripped in BOOLEAN_PROPERTIES:
                parent.props[stripped] = True
                pending.clear()
                continue

        kind, rest = stripped.split(None, 1) if " " in stripped or "\t" in stripped else (stripped, "")
        name, tail = _split_name(rest) if rest else ("", "")
        tail = tail.strip()
        value: str | None = None
        if tail.startswith("="):
            inline = tail[1:]
            if kind in {"partition", "calculationGroup"} and not inline.strip().startswith(FENCE):
                value = inline.strip()
            else:
                value, index = _read_body(lines, index, indent, OBJECT_BODY_INDENT, inline, unit)
        node = Node(kind=kind, name=name, value=value, description="\n".join(pending))
        pending.clear()
        if parent is not None:
            parent.children.append(node)
        else:
            roots.append(node)
        stack.append((indent, node))
    return roots


def _description(node: Node) -> dict[str, Any]:
    return {"description": node.description} if node.description else {}


def _flag(node: Node, *keys: str) -> dict[str, Any]:
    return {key: node.props[key] for key in keys if key in node.props}


def _column(node: Node) -> dict[str, Any]:
    out: dict[str, Any] = {"name": node.name, **_description(node)}
    out.update(
        _flag(
            node,
            "dataType",
            "sourceColumn",
            "summarizeBy",
            "isHidden",
            "isKey",
            "formatString",
            "displayFolder",
            "sortByColumn",
            "dataCategory",
        )
    )
    if node.value is not None:
        out["type"] = "calculated"
        out["expression"] = node.value
    return out


def _measure(node: Node) -> dict[str, Any]:
    out: dict[str, Any] = {"name": node.name, "expression": node.value or "", **_description(node)}
    out.update(_flag(node, "dataType", "isHidden", "formatString", "displayFolder", "dataCategory"))
    kpi = next((child for child in node.children if child.kind == "kpi"), None)
    if kpi is not None:
        out["kpi"] = dict(kpi.props)
    return out


def _partition(node: Node) -> dict[str, Any]:
    kind = (node.value or "").strip()
    source_node = next((child for child in node.children if child.kind == "source"), None)
    source: dict[str, Any] = {"type": kind or "m"}
    expression = node.props.get("source")
    if isinstance(expression, str) and expression:
        source["expression"] = expression
    if source_node is not None:
        for key in ("entityName", "schemaName", "expressionSource"):
            if key in source_node.props:
                source[key] = source_node.props[key]
        if "expression" in source_node.props:
            source["expression"] = source_node.props["expression"]
    for key in ("entityName", "schemaName"):
        if key in node.props:
            source[key] = node.props[key]
    out: dict[str, Any] = {"name": node.name, "source": source}
    out.update(_flag(node, "mode"))
    return out


def _hierarchy(node: Node) -> dict[str, Any]:
    levels = [
        {"name": level.name, "column": level.props.get("column"), "ordinal": level.props.get("ordinal")}
        for level in node.children
        if level.kind == "level"
    ]
    return {"name": node.name, "levels": levels, **_flag(node, "isHidden")}


def _table(node: Node) -> dict[str, Any]:
    out: dict[str, Any] = {"name": node.name, **_description(node)}
    out.update(_flag(node, "isHidden", "isPrivate", "dataCategory"))
    out["columns"] = [_column(c) for c in node.children if c.kind == "column"]
    out["measures"] = [_measure(c) for c in node.children if c.kind == "measure"]
    partitions = [_partition(c) for c in node.children if c.kind == "partition"]
    policy = next((c for c in node.children if c.kind == "refreshPolicy"), None)
    if policy is not None:
        out["refreshPolicy"] = dict(policy.props)
        expression = policy.props.get("sourceExpression")
        if not partitions and isinstance(expression, str) and expression:
            partitions = [{"name": node.name, "source": {"type": "m", "expression": expression}}]
    if partitions:
        out["partitions"] = partitions
    hierarchies = [_hierarchy(c) for c in node.children if c.kind == "hierarchy"]
    if hierarchies:
        out["hierarchies"] = hierarchies
    if any(c.kind == "calculationGroup" for c in node.children):
        out["calculationGroup"] = {}
    return out


def _endpoint(text: str) -> tuple[str, str]:
    text = text.strip()
    table, rest = ("", "")
    if text.startswith("'"):
        table, rest = _split_name(text)
        rest = rest.lstrip(".")
    elif "." in text:
        table, rest = text.split(".", 1)
    else:
        return "", text
    column = rest.strip()
    if column.startswith("'"):
        column, _ = _split_name(column)
    return table, column


def _relationship(node: Node) -> dict[str, Any]:
    from_table, from_column = _endpoint(str(node.props.get("fromColumn") or ""))
    to_table, to_column = _endpoint(str(node.props.get("toColumn") or ""))
    out: dict[str, Any] = {
        "name": node.name,
        "fromTable": from_table,
        "fromColumn": from_column,
        "toTable": to_table,
        "toColumn": to_column,
        "fromCardinality": str(node.props.get("fromCardinality") or "many"),
        "toCardinality": str(node.props.get("toCardinality") or "one"),
    }
    out.update(_flag(node, "crossFilteringBehavior", "securityFilteringBehavior", "joinOnDateBehavior"))
    if str(node.props.get("isActive", "true")).lower() in {"false", "0"}:
        out["isActive"] = False
    return out


def _role(node: Node) -> dict[str, Any]:
    permissions = [
        {"name": child.name, "filterExpression": (child.value or "").strip()}
        for child in node.children
        if child.kind == "tablePermission"
    ]
    out: dict[str, Any] = {"name": node.name, **_description(node), **_flag(node, "modelPermission")}
    if permissions:
        out["tablePermissions"] = permissions
    return out


def _perspective(node: Node) -> dict[str, Any]:
    tables = []
    for table in node.children:
        if table.kind != "perspectiveTable":
            continue
        tables.append(
            {
                "name": table.name,
                "columns": [{"name": c.name} for c in table.children if c.kind == "perspectiveColumn"],
                "measures": [{"name": c.name} for c in table.children if c.kind == "perspectiveMeasure"],
                "hierarchies": [{"name": c.name} for c in table.children if c.kind == "perspectiveHierarchy"],
            }
        )
    return {"name": node.name, "tables": tables}


def _expression(node: Node) -> dict[str, Any]:
    out: dict[str, Any] = {"name": node.name, "kind": "m", "expression": (node.value or "").strip()}
    out.update(_description(node))
    return out


def tmdl_nodes_to_tmsl(nodes: Iterable[Node], fallback_name: str) -> dict[str, Any]:
    model: dict[str, Any] = {"tables": [], "relationships": [], "roles": [], "perspectives": [], "expressions": []}
    cultures: list[dict[str, Any]] = []
    name = fallback_name
    for node in nodes:
        if node.kind == "database":
            name = node.name or name
        elif node.kind == "model":
            model.update({k: v for k, v in node.props.items() if isinstance(v, (str, bool))})
            if node.description:
                model["description"] = node.description
        elif node.kind == "table":
            model["tables"].append(_table(node))
        elif node.kind == "relationship":
            model["relationships"].append(_relationship(node))
        elif node.kind == "role":
            model["roles"].append(_role(node))
        elif node.kind == "perspective":
            model["perspectives"].append(_perspective(node))
        elif node.kind == "expression":
            model["expressions"].append(_expression(node))
        elif node.kind == "cultureInfo":
            cultures.append({"name": node.name})
    if cultures:
        model["cultures"] = cultures
    for key in ("relationships", "roles", "perspectives", "expressions"):
        if not model[key]:
            del model[key]
    return {"name": name, "model": model}


@dataclass
class TmdlModel:
    folder: str
    name: str
    tmsl: dict[str, Any]


def _group_key(path: str) -> str:
    normalised = "/" + path.replace("\\", "/").lstrip("/")
    cut = normalised.rfind(DEFINITION_MARKER)
    return normalised[1:cut] if cut >= 0 else ""


def _model_name(folder: str) -> str:
    leaf = folder.rsplit("/", 1)[-1] if folder else ""
    return leaf[: -len(MODEL_FOLDER_SUFFIX)] if leaf.endswith(MODEL_FOLDER_SUFFIX) else leaf


def group_tmdl_files(files: Iterable[tuple[str, str]]) -> dict[str, list[tuple[str, str]]]:
    groups: dict[str, list[tuple[str, str]]] = {}
    count = 0
    total = 0
    for path, text in files:
        if not str(path).lower().endswith(".tmdl"):
            continue
        count += 1
        total += len(text)
        if count > MAX_FILES or total > MAX_TOTAL_CHARS:
            raise PowerBiModelError(f"the project is larger than {MAX_FILES} files or {MAX_TOTAL_CHARS} characters")
        if len(text) > MAX_FILE_CHARS:
            raise PowerBiModelError(f"{path}: the file is larger than {MAX_FILE_CHARS} characters")
        groups.setdefault(_group_key(str(path)), []).append((str(path), text))
    return groups


def tmdl_models(files: Iterable[tuple[str, str]]) -> list[TmdlModel]:
    models: list[TmdlModel] = []
    taken: set[str] = set()
    for folder, members in sorted(group_tmdl_files(files).items()):
        nodes: list[Node] = []
        for path, text in sorted(members):
            parsed = parse_tmdl(text)
            stray = next((node for node in parsed if node.kind in MEMBER_KINDS), None)
            if stray is not None:
                raise PowerBiModelError(
                    f"{path}: {stray.kind} {stray.name!r} is not nested under a table; check the indentation"
                )
            nodes.extend(parsed)
        base = _model_name(folder) or "powerbi_model"
        tmsl = tmdl_nodes_to_tmsl(nodes, base)
        if not tmsl["model"]["tables"]:
            continue
        name = base
        if name in taken:
            name = (folder or base).replace("/", "_")
        taken.add(name)
        tmsl["name"] = name
        models.append(TmdlModel(folder=folder, name=name, tmsl=tmsl))
    return models
