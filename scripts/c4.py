from __future__ import annotations

import argparse
import os
import posixpath
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = "docs/c4/workspace.dsl"
CODEMAP_NAME = "CODEMAP.md"
DIAGRAMS_NAME = "DIAGRAMS.md"
GENERATE_HINT = "python3 scripts/c4.py generate"
DEFAULT_BASE = "origin/main"

ELEMENT_KINDS = ("person", "softwareSystem", "container", "component")
KIND_LABEL = {
    "person": "Person",
    "softwareSystem": "Software System",
    "container": "Container",
    "component": "Component",
}
ALLOWED_PARENT: dict[str, tuple[str | None, ...]] = {
    "person": (None,),
    "softwareSystem": (None,),
    "container": ("softwareSystem",),
    "component": ("container",),
}
VIEW_SCOPE_KIND = {"systemContext": "softwareSystem", "container": "softwareSystem", "component": "container"}
STAR_NEIGHBOUR_KINDS = {
    "systemContext": ("person", "softwareSystem"),
    "container": ("person", "softwareSystem"),
    "component": ("person", "softwareSystem", "container"),
}
TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|(->)|([{}=])|([^\s"{}=]+)')
EXPRESSION = re.compile(r"element\.(tag|group)==(.+)")
IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
GLOB_FORBIDDEN = frozenset("[]{}")
EDGE_LABEL_LIMIT = 80
MERMAID_CLASSES = {
    "person": "fill:#08427b,stroke:#052e56,color:#ffffff",
    "system": "fill:#1168bd,stroke:#0b4884,color:#ffffff",
    "external": "fill:#1a5c33,stroke:#0f3a20,color:#ffffff",
    "container": "fill:#438dd5,stroke:#2e6295,color:#ffffff",
    "component": "fill:#85bbf0,stroke:#5d82a8,color:#000000",
    "datastore": "fill:#4a6fa5,stroke:#33507a,color:#ffffff",
    "infra": "fill:#444444,stroke:#222222,color:#ffffff",
    "ephemeral": "fill:#6a1b9a,stroke:#4a126b,color:#ffffff,stroke-dasharray:5 4",
}

Reader = Callable[[str], str]


class DslError(Exception):
    pass


class MissingFile(DslError):
    pass


@dataclass
class Element:
    id: str
    kind: str
    name: str
    description: str
    technology: str
    parent: str | None
    group: str | None
    location: str
    tags: list[str] = field(default_factory=list)
    properties: dict[str, str] = field(default_factory=dict)

    @property
    def code(self) -> list[str]:
        return self.properties.get("code", "").split()

    @property
    def all_tags(self) -> set[str]:
        return {"Element", KIND_LABEL[self.kind], *self.tags}


@dataclass
class Relationship:
    source: str
    target: str
    label: str
    technology: str
    location: str

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.source, self.target, self.label)


@dataclass
class View:
    kind: str
    scope: str
    key: str
    description: str
    location: str
    direction: str = "TB"
    includes: list[str] = field(default_factory=list)
    excludes: list[str] = field(default_factory=list)


@dataclass
class Workspace:
    name: str = ""
    description: str = ""
    properties: dict[str, str] = field(default_factory=dict)
    elements: dict[str, Element] = field(default_factory=dict)
    relationships: list[Relationship] = field(default_factory=list)
    views: list[View] = field(default_factory=list)

    def children(self, parent: str | None, kind: str | None = None) -> list[Element]:
        return [e for e in self.elements.values() if e.parent == parent and (kind is None or e.kind == kind)]

    def outgoing(self, element_id: str) -> list[Relationship]:
        return [r for r in self.relationships if r.source == element_id]

    def incoming(self, element_id: str) -> list[Relationship]:
        return [r for r in self.relationships if r.target == element_id]

    def container_of(self, element: Element) -> Element | None:
        if element.kind == "component" and element.parent:
            return self.elements.get(element.parent)
        return None


def tokenize(line: str, location: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    position = 0
    for match in TOKEN.finditer(line):
        if line[position : match.start()].strip():
            raise DslError(f"{location}: cannot parse {line.strip()!r}")
        position = match.end()
        string, arrow, punctuation, word = match.groups()
        if string is not None:
            tokens.append(("str", string.replace('\\"', '"')))
        elif arrow:
            tokens.append(("->", arrow))
        elif punctuation:
            tokens.append((punctuation, punctuation))
        else:
            tokens.append(("word", word))
    if line[position:].strip():
        raise DslError(f"{location}: cannot parse {line.strip()!r}")
    return tokens


class Parser:
    def __init__(self, reader: Reader) -> None:
        self.reader = reader
        self.workspace = Workspace()
        self.stack: list[tuple[str, str]] = []
        self.skip_depth = 0
        self.chain: list[str] = []

    def parse(self, path: str) -> Workspace:
        self.parse_file(path)
        if self.stack:
            raise DslError(f"{path}: {len(self.stack)} block(s) never closed")
        return self.workspace

    def parse_file(self, path: str) -> None:
        if path in self.chain:
            raise DslError(f"{path}: !include cycle through {' -> '.join(self.chain)}")
        text = self.reader(path)
        self.chain.append(path)
        for number, raw in enumerate(text.splitlines(), 1):
            self.statement(f"{path}:{number}", raw)
        self.chain.pop()

    def statement(self, location: str, raw: str) -> None:
        line = raw.strip()
        if not line or line.startswith(("#", "//")):
            return
        if line.startswith("/*"):
            raise DslError(f"{location}: block comments are not supported, use '#'")
        tokens = tokenize(line, location)
        if self.skip_depth:
            self.skip_depth += sum(1 for kind, _ in tokens if kind == "{") - sum(1 for kind, _ in tokens if kind == "}")
            if self.skip_depth == 0:
                self.stack.pop()
            return
        if tokens == [("}", "}")]:
            if not self.stack:
                raise DslError(f"{location}: unbalanced closing brace")
            self.stack.pop()
            return
        opens = False
        if len(tokens) >= 2 and tokens[-2][0] == "{" and tokens[-1][0] == "}":
            tokens = tokens[:-2]
        elif tokens[-1][0] == "{":
            opens = True
            tokens = tokens[:-1]
        if not tokens or any(kind in ("{", "}") for kind, _ in tokens):
            raise DslError(f"{location}: one statement per line")
        context = self.stack[-1][0] if self.stack else None
        handler = {
            None: self.top_level,
            "workspace": self.in_workspace,
            "properties": self.in_properties,
            "model": self.in_model,
            "element": self.in_model,
            "group": self.in_model,
            "relationship": self.in_relationship,
            "views": self.in_views,
            "view": self.in_view,
        }[context]
        handler(tokens, opens, location)

    def word(self, tokens: list[tuple[str, str]], index: int = 0) -> str:
        if index < len(tokens) and tokens[index][0] == "word":
            return tokens[index][1]
        return ""

    def strings(self, tokens: list[tuple[str, str]], location: str) -> list[str]:
        if any(kind != "str" for kind, _ in tokens):
            raise DslError(f"{location}: expected only quoted strings")
        return [value for _, value in tokens]

    def top_level(self, tokens: list[tuple[str, str]], opens: bool, location: str) -> None:
        if self.word(tokens) != "workspace" or not opens:
            raise DslError(f'{location}: expected \'workspace "name" "description" {{\'')
        values = self.strings(tokens[1:], location)
        self.workspace.name = values[0] if values else ""
        self.workspace.description = values[1] if len(values) > 1 else ""
        self.stack.append(("workspace", ""))

    def in_workspace(self, tokens: list[tuple[str, str]], opens: bool, location: str) -> None:
        keyword = self.word(tokens)
        if keyword == "!include" and not opens:
            self.include(tokens, location)
        elif keyword in ("model", "views") and len(tokens) == 1 and opens:
            self.stack.append((keyword, ""))
        elif keyword == "properties" and len(tokens) == 1 and opens:
            self.stack.append(("properties", ""))
        else:
            raise DslError(f"{location}: unsupported in workspace: {' '.join(v for _, v in tokens)}")

    def in_properties(self, tokens: list[tuple[str, str]], opens: bool, location: str) -> None:
        values = self.strings(tokens, location)
        if opens or len(values) != 2:
            raise DslError(f'{location}: a property is \'"name" "value"\'')
        owner = self.stack[-1][1]
        target = self.workspace.elements[owner].properties if owner else self.workspace.properties
        target[values[0]] = values[1]

    def in_model(self, tokens: list[tuple[str, str]], opens: bool, location: str) -> None:
        context = self.stack[-1][0]
        keyword = self.word(tokens)
        if keyword == "!include" and not opens:
            self.include(tokens, location)
        elif keyword == "!impliedRelationships" and context == "model" and not opens:
            return
        elif keyword == "tags" and context == "element" and not opens:
            element = self.workspace.elements[self.stack[-1][1]]
            element.tags.extend(split_tags(self.strings(tokens[1:], location)))
        elif keyword == "properties" and context == "element" and len(tokens) == 1 and opens:
            self.stack.append(("properties", self.stack[-1][1]))
        elif keyword == "group" and opens:
            if context == "group":
                raise DslError(f"{location}: nested groups are not supported")
            values = self.strings(tokens[1:], location)
            if len(values) != 1:
                raise DslError(f"{location}: a group is 'group \"Name\" {{'")
            self.stack.append(("group", values[0]))
        elif len(tokens) >= 3 and tokens[1][0] == "=":
            self.element(tokens, opens, location)
        elif len(tokens) >= 3 and tokens[1][0] == "->":
            self.relationship(tokens, opens, location)
        else:
            raise DslError(f"{location}: unsupported statement: {' '.join(v for _, v in tokens)}")

    def in_relationship(self, tokens: list[tuple[str, str]], opens: bool, location: str) -> None:
        keyword = self.word(tokens)
        if keyword == "tags" and not opens:
            return
        if keyword == "properties" and opens:
            self.stack.append(("properties-ignored", ""))
            self.skip_depth = 1
            return
        raise DslError(f"{location}: unsupported in a relationship block")

    def in_views(self, tokens: list[tuple[str, str]], opens: bool, location: str) -> None:
        keyword = self.word(tokens)
        if keyword == "!include" and not opens:
            self.include(tokens, location)
        elif keyword in ("styles", "theme", "themes", "branding", "terminology") and opens:
            self.stack.append((keyword, ""))
            self.skip_depth = 1
        elif keyword in ("theme", "themes") and not opens:
            return
        elif keyword in VIEW_SCOPE_KIND and opens:
            scope = self.word(tokens, 1)
            values = self.strings(tokens[2:], location)
            if not scope or not values:
                raise DslError(f'{location}: a view is \'{keyword} <scope> "key" "description" {{\'')
            view = View(keyword, scope, values[0], values[1] if len(values) > 1 else "", location)
            self.workspace.views.append(view)
            self.stack.append(("view", str(len(self.workspace.views) - 1)))
        else:
            raise DslError(f"{location}: unsupported in views: {' '.join(v for _, v in tokens)}")

    def in_view(self, tokens: list[tuple[str, str]], opens: bool, location: str) -> None:
        view = self.workspace.views[int(self.stack[-1][1])]
        keyword = self.word(tokens)
        if opens:
            raise DslError(f"{location}: unsupported block in a view")
        if keyword in ("include", "exclude"):
            entries = [value for _, value in tokens[1:]]
            if not entries:
                raise DslError(f"{location}: '{keyword}' needs at least one element")
            (view.includes if keyword == "include" else view.excludes).extend(entries)
        elif keyword == "autoLayout":
            direction = self.word(tokens, 1).lower()
            view.direction = {"lr": "LR", "rl": "RL", "bt": "BT"}.get(direction, "TB")
        else:
            raise DslError(f"{location}: unsupported in a view: {' '.join(v for _, v in tokens)}")

    def include(self, tokens: list[tuple[str, str]], location: str) -> None:
        if len(tokens) != 2:
            raise DslError(f"{location}: '!include <relative path>'")
        current = location.rsplit(":", 1)[0]
        target = posixpath.normpath(posixpath.join(posixpath.dirname(current), tokens[1][1]))
        try:
            self.parse_file(target)
        except MissingFile as missing:
            raise DslError(f"{location}: !include target does not exist: {tokens[1][1]}") from missing

    def scope(self) -> tuple[str | None, str | None]:
        group = None
        for kind, ref in reversed(self.stack):
            if kind == "group" and group is None:
                group = ref
            if kind == "element":
                return ref, group
        return None, group

    def element(self, tokens: list[tuple[str, str]], opens: bool, location: str) -> None:
        identifier = self.word(tokens, 0)
        kind = self.word(tokens, 2)
        if not identifier or kind not in ELEMENT_KINDS:
            raise DslError(f"{location}: expected '<id> = {'|'.join(ELEMENT_KINDS)} \"name\" ...'")
        if identifier == "this" or not IDENTIFIER.fullmatch(identifier):
            raise DslError(
                f"{location}: '{identifier}' is not a valid identifier (a letter, then letters, digits, _ or -)"
            )
        values = self.strings(tokens[3:], location)
        if not values:
            raise DslError(f"{location}: {kind} '{identifier}' needs a name")
        has_technology = kind in ("container", "component")
        description = values[1] if len(values) > 1 else ""
        technology = values[2] if has_technology and len(values) > 2 else ""
        tag_index = 3 if has_technology else 2
        tags = split_tags(values[tag_index:])
        parent, group = self.scope()
        parent_kind = self.workspace.elements[parent].kind if parent else None
        if parent_kind not in ALLOWED_PARENT[kind]:
            raise DslError(f"{location}: a {kind} cannot be declared inside a {parent_kind or 'model'}")
        if identifier in self.workspace.elements:
            first = self.workspace.elements[identifier].location
            raise DslError(f"{location}: '{identifier}' redefined (first at {first})")
        self.workspace.elements[identifier] = Element(
            identifier, kind, values[0], description, technology, parent, group, location, tags
        )
        if opens:
            self.stack.append(("element", identifier))

    def relationship(self, tokens: list[tuple[str, str]], opens: bool, location: str) -> None:
        source = self.word(tokens, 0)
        target = self.word(tokens, 2)
        if not source or not target or source == "this" or target == "this":
            raise DslError(f'{location}: a relationship is \'<source> -> <target> "label" "technology"\'')
        values = self.strings(tokens[3:], location)
        label = values[0] if values else ""
        technology = values[1] if len(values) > 1 else ""
        self.workspace.relationships.append(Relationship(source, target, label, technology, location))
        if opens:
            self.stack.append(("relationship", ""))


def split_tags(values: Iterable[str]) -> list[str]:
    return [tag.strip() for value in values for tag in value.split(",") if tag.strip()]


def load_workspace(path: str, reader: Reader) -> Workspace:
    return Parser(reader).parse(path)


def file_reader(repo: Path) -> Reader:
    def read(path: str) -> str:
        target = repo / path
        if not target.is_file():
            raise MissingFile(f"{path}: file does not exist")
        return target.read_text(encoding="utf-8")

    return read


def git_reader(repo: Path, ref: str) -> Reader:
    def read(path: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(repo), "show", f"{ref}:{path}"], capture_output=True, text=True, check=False
        )
        if result.returncode != 0:
            raise MissingFile(f"{ref}:{path}: file does not exist")
        return result.stdout

    return read


def run_git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise DslError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def glob_problem(glob: str) -> str | None:
    if not glob or glob.startswith("/") or glob.endswith("/"):
        return "must be a repository-relative path"
    if ".." in glob.split("/"):
        return "must not contain '..'"
    if GLOB_FORBIDDEN & set(glob):
        return "character classes and braces are not supported; list the paths instead"
    return None


def glob_regex(glob: str) -> re.Pattern[str]:
    parts: list[str] = []
    index = 0
    while index < len(glob):
        if glob.startswith("**/", index):
            parts.append("(?:[^/]+/)*")
            index += 3
        elif glob.startswith("**", index):
            parts.append(".*")
            index += 2
        elif glob[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(glob[index]))
            index += 1
    return re.compile("".join(parts) + r"\Z")


def literal_head(glob: str) -> str:
    head = re.split(r"[*?]", glob, maxsplit=1)[0]
    return head.split("/", 1)[0] if "/" in head else ""


def specificity(glob: str) -> int:
    head = re.split(r"[*?]", glob, maxsplit=1)[0]
    return len(glob) + 1 if head == glob else len(head)


@dataclass
class CodeIndex:
    buckets: dict[str, list[tuple[str, str, re.Pattern[str]]]]

    @classmethod
    def build(cls, workspace: Workspace) -> CodeIndex:
        buckets: dict[str, list[tuple[str, str, re.Pattern[str]]]] = {}
        for element in workspace.elements.values():
            for glob in element.code:
                if glob_problem(glob) is None:
                    buckets.setdefault(literal_head(glob), []).append((element.id, glob, glob_regex(glob)))
        return cls(buckets)

    def winning(self, path: str) -> list[tuple[str, str]]:
        head = path.split("/", 1)[0] if "/" in path else ""
        candidates = [*self.buckets.get(head, []), *self.buckets.get("", [])]
        found = [(owner, glob) for owner, glob, regex in candidates if regex.match(path)]
        if not found:
            return []
        best = max(specificity(glob) for _, glob in found)
        return [(owner, glob) for owner, glob in found if specificity(glob) == best]

    def owners(self, path: str) -> list[str]:
        seen: list[str] = []
        for owner, _ in self.winning(path):
            if owner not in seen:
                seen.append(owner)
        return seen


def repository_files(repo: Path) -> list[str]:
    listing = run_git(repo, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    return sorted(
        path for path in set(listing.split("\0")) if path and ((repo / path).is_symlink() or (repo / path).is_file())
    )


def covered_files(workspace: Workspace, files: list[str]) -> list[str]:
    roots = workspace.properties.get("codeRoots", "").split()
    excludes = [glob_regex(glob) for glob in workspace.properties.get("codeExclude", "").split()]
    return [
        path
        for path in files
        if any(path == root or path.startswith(root.rstrip("/") + "/") for root in roots)
        and not any(regex.match(path) for regex in excludes)
    ]


def lint(workspace: Workspace) -> list[str]:
    problems: list[str] = []
    elements = workspace.elements
    first_seen: dict[tuple[str, str, str], str] = {}
    for relationship in workspace.relationships:
        for end in (relationship.source, relationship.target):
            if end not in elements:
                problems.append(f"{relationship.location}: relationship names undefined element '{end}'")
        if relationship.source == relationship.target:
            problems.append(f"{relationship.location}: '{relationship.source}' has a relationship with itself")
        if relationship.key in first_seen:
            problems.append(
                f"{relationship.location}: duplicate relationship {relationship.source} -> {relationship.target} "
                f'"{relationship.label}" (first at {first_seen[relationship.key]})'
            )
        first_seen.setdefault(relationship.key, relationship.location)
    tags = {tag for element in elements.values() for tag in element.all_tags}
    groups = {element.group for element in elements.values() if element.group}
    keys: dict[str, str] = {}
    for view in workspace.views:
        scope = elements.get(view.scope)
        if scope is None:
            problems.append(f"{view.location}: view is scoped to undefined element '{view.scope}'")
        elif scope.kind != VIEW_SCOPE_KIND[view.kind]:
            problems.append(f"{view.location}: a {view.kind} view needs a {VIEW_SCOPE_KIND[view.kind]} scope")
        if view.key in keys:
            problems.append(f"{view.location}: view key '{view.key}' reused (first at {keys[view.key]})")
        keys.setdefault(view.key, view.location)
        for entry in [*view.includes, *view.excludes]:
            problems.extend(view_entry_problems(entry, view.location, elements, tags, groups))
    if not workspace.properties.get("codeRoots", "").split():
        problems.append('workspace: properties must declare "codeRoots"')
    containers_with_components = {e.parent for e in elements.values() if e.kind == "component"}
    for element in elements.values():
        if element.kind == "container" and element.code and element.id in containers_with_components:
            problems.append(f"{element.location}: container '{element.id}' has components, so its code belongs to them")
        if element.kind == "component" and not element.code:
            problems.append(f"{element.location}: component '{element.id}' has no \"code\" property")
        if element.kind in ("person", "softwareSystem") and element.code:
            problems.append(f"{element.location}: a {element.kind} cannot own code")
        for glob in element.code:
            problem = glob_problem(glob)
            if problem:
                problems.append(f"{element.location}: glob '{glob}' {problem}")
    for glob in workspace.properties.get("codeExclude", "").split():
        problem = glob_problem(glob)
        if problem:
            problems.append(f"workspace: codeExclude glob '{glob}' {problem}")
    return problems


def view_entry_problems(
    entry: str, location: str, elements: dict[str, Element], tags: set[str], groups: set[str]
) -> list[str]:
    if entry == "*":
        return []
    match = EXPRESSION.fullmatch(entry)
    if match:
        attribute, value = match.groups()
        known = tags if attribute == "tag" else groups
        if value not in known:
            return [f"{location}: view filters on {attribute} '{value}' that no element carries"]
        return []
    if "=" in entry or "->" in entry:
        return [f"{location}: unsupported view expression '{entry}'"]
    if entry not in elements:
        return [f"{location}: view includes undefined element '{entry}'"]
    return []


def coverage(workspace: Workspace, repo: Path) -> list[str]:
    files = repository_files(repo)
    index = CodeIndex.build(workspace)
    problems: list[str] = []
    covered = set(covered_files(workspace, files))
    alive: set[tuple[str, str]] = set()
    for path in files:
        winners = index.winning(path)
        alive.update(winners)
        owners = list(dict.fromkeys(owner for owner, _ in winners))
        if len(owners) > 1:
            globs = ", ".join(f"'{glob}' ({owner})" for owner, glob in winners)
            problems.append(f"{path}: equally specific globs of several elements match it: {globs} — make one narrower")
        elif not owners and path in covered:
            problems.append(
                f'{path}: no element owns this file — add a glob to the "code" of the component it belongs to'
            )
    for element in workspace.elements.values():
        for glob in element.code:
            if glob_problem(glob) is None and (element.id, glob) not in alive:
                problems.append(
                    f"{element.location}: glob '{glob}' of '{element.id}' owns no file "
                    "(it matches nothing, or a more specific glob wins every file it matches)"
                )
    return problems


def generated_paths(workspace_path: str) -> tuple[str, str]:
    folder = posixpath.dirname(workspace_path)
    return posixpath.join(folder, CODEMAP_NAME), posixpath.join(folder, DIAGRAMS_NAME)


def freshness(workspace: Workspace, repo: Path, workspace_path: str) -> list[str]:
    problems: list[str] = []
    codemap, diagrams = generated_paths(workspace_path)
    for path, text in ((codemap, render_codemap(workspace)), (diagrams, render_diagrams(workspace))):
        target = repo / path
        if not target.is_file() or target.read_text(encoding="utf-8") != text:
            problems.append(f"{path}: out of date — run {GENERATE_HINT}")
    return problems


def check(repo: Path, workspace_path: str) -> list[str]:
    try:
        workspace = load_workspace(workspace_path, file_reader(repo))
    except DslError as error:
        return [str(error)]
    problems = lint(workspace)
    if problems:
        return problems
    return [*coverage(workspace, repo), *freshness(workspace, repo, workspace_path)]


def element_label(workspace: Workspace, element_id: str) -> str:
    element = workspace.elements.get(element_id)
    return f"`{element_id}` {element.name}" if element else f"`{element_id}`"


def relationship_text(relationship: Relationship) -> str:
    technology = f" [{relationship.technology}]" if relationship.technology else ""
    return f"{relationship.label}{technology}"


def describe(workspace: Workspace, element: Element) -> list[str]:
    kind = KIND_LABEL[element.kind] + (f" · {element.technology}" if element.technology else "")
    lines = [f"{element.id} — {element.name} ({kind})"]
    if element.parent:
        parent = workspace.elements[element.parent]
        place = f"{parent.name} (`{parent.id}`)"
        if parent.parent:
            place += f" in {workspace.elements[parent.parent].name}"
        if element.group:
            place += f" › {element.group}"
        lines.append(f"  in: {place}")
    elif element.group:
        lines.append(f"  group: {element.group}")
    if element.description:
        lines.append(f"  {element.description}")
    if element.code:
        lines.append(f"  code: {' '.join(element.code)}")
    outgoing = workspace.outgoing(element.id)
    incoming = workspace.incoming(element.id)
    if outgoing:
        lines.append("  uses:")
        lines.extend(f"    -> {element_label(workspace, r.target)}: {relationship_text(r)}" for r in outgoing)
    if incoming:
        lines.append("  used by:")
        lines.extend(f"    <- {element_label(workspace, r.source)}: {relationship_text(r)}" for r in incoming)
    return lines


def where(repo: Path, workspace: Workspace, queries: list[str]) -> list[str]:
    files = repository_files(repo)
    covered = set(covered_files(workspace, files))
    index = CodeIndex.build(workspace)
    output: list[str] = []
    root = repo.resolve()
    for query in queries:
        if output:
            output.append("")
        if query in workspace.elements:
            output.extend(describe(workspace, workspace.elements[query]))
            continue
        candidate = Path(query)
        normalized = Path(os.path.normpath(candidate if candidate.is_absolute() else root / candidate))
        try:
            path = normalized.relative_to(root).as_posix()
        except ValueError:
            output.append(f"{query}: outside the repository")
            continue
        if (repo / path).is_dir():
            output.extend(where_directory(workspace, index, files, covered, path))
        else:
            output.extend(where_file(workspace, index, files, covered, path))
    return output


def where_directory(
    workspace: Workspace, index: CodeIndex, files: list[str], covered: set[str], directory: str
) -> list[str]:
    prefix = "" if directory == "." else directory + "/"
    counts: dict[str, int] = {}
    unmapped = 0
    for path in files:
        if not path.startswith(prefix):
            continue
        owners = index.owners(path)
        for owner in owners:
            counts[owner] = counts.get(owner, 0) + 1
        if not owners and path in covered:
            unmapped += 1
    lines = [f"{directory}/"]
    for owner in sorted(counts, key=lambda o: list(workspace.elements).index(o)):
        element = workspace.elements[owner]
        lines.append(f"  {owner} — {element.name}: {counts[owner]} file(s)")
    if unmapped:
        lines.append(f"  {unmapped} file(s) owned by no element — run {sys.argv[0]} check")
    if not counts and not unmapped:
        lines.append("  no element owns a file here")
    return lines


def where_file(workspace: Workspace, index: CodeIndex, files: list[str], covered: set[str], path: str) -> list[str]:
    owners = index.owners(path)
    if owners:
        lines = [path]
        for owner in owners:
            lines.extend(f"  {line}" for line in describe(workspace, workspace.elements[owner]))
        return lines
    folder = posixpath.dirname(path)
    neighbours: list[str] = []
    for other in files:
        if posixpath.dirname(other) == folder:
            for owner in index.owners(other):
                if owner not in neighbours:
                    neighbours.append(owner)
    if path in covered or not (Path(path).exists() or path in files):
        reason = "no element owns this file"
    else:
        reason = "outside the coverage roots and owned by no element"
    lines = [f"{path}: {reason}"]
    if neighbours:
        lines.append(f"  files next to it belong to: {', '.join(neighbours)}")
        lines.append('  add a glob to the "code" property of the component it belongs to')
    return lines


def load_side(repo: Path, workspace_path: str, ref: str | None) -> Workspace:
    reader = file_reader(repo) if ref is None else git_reader(repo, ref)
    try:
        reader(workspace_path)
    except MissingFile:
        return Workspace()
    return load_workspace(workspace_path, reader)


def resolve_base(repo: Path, base: str, head: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), "merge-base", head, base], capture_output=True, text=True, check=False
    )
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else base


def element_changes(before: Element, after: Element) -> list[str]:
    changes: list[str] = []
    for label, old, new in (
        ("name", before.name, after.name),
        ("description", before.description, after.description),
        ("technology", before.technology, after.technology),
        ("container", before.parent or "", after.parent or ""),
        ("group", before.group or "", after.group or ""),
        ("kind", before.kind, after.kind),
    ):
        if old != new:
            changes.append(f'{label}: "{old}" → "{new}"')
    added_tags = [tag for tag in after.tags if tag not in before.tags]
    removed_tags = [tag for tag in before.tags if tag not in after.tags]
    if added_tags or removed_tags:
        changes.append("tags: " + " ".join([*(f"+{t}" for t in added_tags), *(f"−{t}" for t in removed_tags)]))
    added_code = [glob for glob in after.code if glob not in before.code]
    removed_code = [glob for glob in before.code if glob not in after.code]
    if added_code or removed_code:
        changes.append("code: " + " ".join([*(f"+`{g}`" for g in added_code), *(f"−`{g}`" for g in removed_code)]))
    return changes


def element_line(workspace: Workspace, element: Element) -> str:
    place = ""
    if element.parent:
        place = f" in `{element.parent}`" + (f" › {element.group}" if element.group else "")
    code = f" (code: {' '.join(f'`{g}`' for g in element.code)})" if element.code else ""
    description = f" — {element.description}" if element.description else ""
    return f"- `{element.id}` {KIND_LABEL[element.kind].lower()} **{element.name}**{place}{description}{code}"


def relationship_line(relationship: Relationship) -> str:
    return f"- `{relationship.source}` → `{relationship.target}`: {relationship_text(relationship)}"


def diff_markdown(base: Workspace, head: Workspace, base_label: str, head_label: str) -> str:
    added = [e for e in head.elements.values() if e.id not in base.elements]
    removed = [e for e in base.elements.values() if e.id not in head.elements]
    changed = [
        (e, element_changes(base.elements[e.id], e))
        for e in head.elements.values()
        if e.id in base.elements and element_changes(base.elements[e.id], e)
    ]
    base_relationships = {r.key: r for r in base.relationships}
    head_relationships = {r.key: r for r in head.relationships}
    added_relationships = [r for r in head.relationships if r.key not in base_relationships]
    removed_relationships = [r for r in base.relationships if r.key not in head_relationships]
    retargeted = [
        (base_relationships[r.key], r)
        for r in head.relationships
        if r.key in base_relationships and base_relationships[r.key].technology != r.technology
    ]
    lines = [f"## Architecture delta (C4) — `{base_label}` → {head_label}", ""]
    if not (added or removed or changed or added_relationships or removed_relationships or retargeted):
        lines.append("No architectural change: the C4 model is identical.")
        return "\n".join(lines) + "\n"
    lines.append(
        f"**Elements:** +{len(added)} −{len(removed)} ~{len(changed)} · "
        f"**Relationships:** +{len(added_relationships)} −{len(removed_relationships)} ~{len(retargeted)}"
    )
    if added:
        lines += ["", "### Added elements", *(element_line(head, e) for e in added)]
    if removed:
        lines += ["", "### Removed elements", *(element_line(base, e) for e in removed)]
    if changed:
        lines += ["", "### Changed elements", *(f"- `{e.id}` — {'; '.join(c)}" for e, c in changed)]
    if added_relationships:
        lines += ["", "### Added relationships", *(relationship_line(r) for r in added_relationships)]
    if removed_relationships:
        lines += ["", "### Removed relationships", *(relationship_line(r) for r in removed_relationships)]
    if retargeted:
        lines += [
            "",
            "### Changed relationships",
            *(
                f'- `{new.source}` → `{new.target}` "{new.label}": technology "{old.technology}" → "{new.technology}"'
                for old, new in retargeted
            ),
        ]
    return "\n".join(lines) + "\n"


def internal_systems(workspace: Workspace) -> list[Element]:
    return [e for e in workspace.children(None, "softwareSystem") if workspace.children(e.id)]


def external_systems(workspace: Workspace) -> list[Element]:
    return [e for e in workspace.children(None, "softwareSystem") if not workspace.children(e.id)]


def groups_of(elements: list[Element]) -> list[tuple[str | None, list[Element]]]:
    order: list[str | None] = []
    for element in elements:
        if element.group not in order:
            order.append(element.group)
    order.sort(key=lambda group: group is not None)
    return [(group, [e for e in elements if e.group == group]) for group in order]


def codemap_relationships(workspace: Workspace, element: Element) -> list[str]:
    lines: list[str] = []
    outgoing = workspace.outgoing(element.id)
    incoming = workspace.incoming(element.id)
    if outgoing:
        lines.append("- Uses:")
        lines.extend(f"  - → {element_label(workspace, r.target)} — {relationship_text(r)}" for r in outgoing)
    if incoming:
        lines.append("- Used by:")
        lines.extend(f"  - ← {element_label(workspace, r.source)} — {relationship_text(r)}" for r in incoming)
    return lines


def codemap_entry(workspace: Workspace, element: Element, heading: str) -> list[str]:
    technology = f" · {element.technology}" if element.technology else ""
    lines = [f"{heading} {element.name} — `{element.id}`", "", f"*{KIND_LABEL[element.kind]}{technology}*", ""]
    if element.description:
        lines += [element.description, ""]
    details: list[str] = []
    if element.code:
        details.append("- Code: " + " ".join(f"`{glob}`" for glob in element.code))
    details += codemap_relationships(workspace, element)
    if details:
        lines += [*details, ""]
    return lines


def render_codemap(workspace: Workspace) -> str:
    title = workspace.name or "Workspace"
    lines = [
        f"# {title} code map",
        "",
        f"Generated from the C4 model in this folder by `{GENERATE_HINT}` — do not edit by hand.",
        "Find the element that owns a file with `python3 scripts/c4.py where <path>`, and what a",
        "change does to the model with `python3 scripts/c4.py diff`. The model, its rules and the",
        "commands are described in [README.md](README.md).",
        "",
    ]
    people = workspace.children(None, "person")
    if people:
        lines += ["## People", ""]
        lines += [f"- **{p.name}** — `{p.id}`: {p.description}" for p in people]
        lines.append("")
    for system in internal_systems(workspace):
        lines += [f"## {system.name} — `{system.id}`", ""]
        if system.description:
            lines += [system.description, ""]
        lines += codemap_relationships(workspace, system)
        if workspace.outgoing(system.id) or workspace.incoming(system.id):
            lines.append("")
        for container in workspace.children(system.id, "container"):
            lines += codemap_entry(workspace, container, "###")
            for group, members in groups_of(workspace.children(container.id, "component")):
                lines += [f"#### {group or 'Components'}", ""]
                for component in members:
                    lines += codemap_entry(workspace, component, "#####")
    externals = external_systems(workspace)
    if externals:
        lines += ["## External systems", ""]
        for system in externals:
            users = sorted(
                {r.source for r in workspace.incoming(system.id)} | {r.target for r in workspace.outgoing(system.id)}
            )
            linked = f" Linked to: {', '.join(f'`{u}`' for u in users)}." if users else ""
            lines.append(f"- **{system.name}** — `{system.id}`: {system.description}{linked}")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def mermaid_text(text: str) -> str:
    return (
        text.replace("#", "#35;")
        .replace('"', "#quot;")
        .replace("<", "#lt;")
        .replace(">", "#gt;")
        .replace("|", "#124;")
        .replace("`", "#96;")
    )


def shorten(text: str, limit: int = EDGE_LABEL_LIMIT) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:—-") + "…"


def mermaid_class(element: Element) -> str:
    if "Vendor" in element.tags:
        return "external"
    if "Datastore" in element.tags:
        return "datastore"
    if "Ephemeral" in element.tags:
        return "ephemeral"
    if "Infrastructure" in element.tags:
        return "infra"
    return {"person": "person", "softwareSystem": "system", "container": "container", "component": "component"}[
        element.kind
    ]


def mermaid_node(element: Element, place: str = "") -> str:
    technology = f": {element.technology}" if element.technology else ""
    where_it_is = f" in {place}" if place else ""
    label = f"{mermaid_text(element.name)}<br/>[{KIND_LABEL[element.kind]}{mermaid_text(where_it_is + technology)}]"
    if element.kind == "person":
        return f'e_{element.id}(["{label}"])'
    if "Datastore" in element.tags:
        return f'e_{element.id}[("{label}")]'
    return f'e_{element.id}["{label}"]'


def mermaid(
    workspace: Workspace,
    node_ids: list[str],
    edges: list[Relationship],
    direction: str,
    nested: set[str] | None = None,
) -> str:
    tree: dict[tuple[str, ...], list[str]] = {}
    boundaries: dict[str, str] = {}
    flat_places: dict[str, str] = {}
    for node_id in node_ids:
        element = workspace.elements[node_id]
        if nested is not None and node_id not in nested:
            holder = workspace.elements.get(element.parent) if element.parent else None
            flat_places[node_id] = holder.name if holder else ""
            tree.setdefault((), []).append(node_id)
            continue
        path: list[str] = []
        parent = element.parent
        while parent and parent not in node_ids:
            path.insert(0, parent)
            boundaries[parent] = workspace.elements[parent].name
            parent = workspace.elements[parent].parent
        if element.group:
            group_key = f"{element.parent or 'model'}::{element.group}"
            boundaries[group_key] = element.group
            path.append(group_key)
        tree.setdefault(tuple(path), []).append(node_id)
    subgraph_ids: dict[str, str] = {}
    for key in boundaries:
        subgraph_ids[key] = f"b{len(subgraph_ids) + 1}"
    lines = [f"flowchart {direction}"]

    def emit(prefix: tuple[str, ...], depth: int) -> None:
        indent = "  " * depth
        for node_id in tree.get(prefix, []):
            lines.append(indent + mermaid_node(workspace.elements[node_id], flat_places.get(node_id, "")))
        children: list[str] = []
        for path in tree:
            if len(path) > len(prefix) and path[: len(prefix)] == prefix and path[len(prefix)] not in children:
                children.append(path[len(prefix)])
        for child in children:
            lines.append(f'{indent}subgraph {subgraph_ids[child]}["{mermaid_text(boundaries[child])}"]')
            emit((*prefix, child), depth + 1)
            lines.append(f"{indent}end")

    emit((), 1)
    for relationship in edges:
        label = mermaid_text(shorten(relationship_text(relationship)))
        lines.append(f'  e_{relationship.source} -->|"{label}"| e_{relationship.target}')
    used = sorted({mermaid_class(workspace.elements[n]) for n in node_ids})
    for name in used:
        lines.append(f"  classDef {name} {MERMAID_CLASSES[name]}")
    for name in used:
        members = [f"e_{n}" for n in node_ids if mermaid_class(workspace.elements[n]) == name]
        lines.append(f"  class {','.join(members)} {name}")
    return "\n".join(lines)


def star(workspace: Workspace, view: View) -> set[str]:
    if view.kind == "systemContext":
        core = {view.scope}
    else:
        core = {e.id for e in workspace.children(view.scope, "container" if view.kind == "container" else "component")}
    selected = set(core)
    allowed = STAR_NEIGHBOUR_KINDS[view.kind]
    for relationship in workspace.relationships:
        for near, far in ((relationship.source, relationship.target), (relationship.target, relationship.source)):
            if near in core and far in workspace.elements and workspace.elements[far].kind in allowed:
                selected.add(far)
    return selected


def matching(workspace: Workspace, entry: str) -> set[str]:
    match = EXPRESSION.fullmatch(entry)
    if match:
        attribute, value = match.groups()
        if attribute == "tag":
            return {e.id for e in workspace.elements.values() if value in e.all_tags}
        return {e.id for e in workspace.elements.values() if e.group == value}
    return {entry} if entry in workspace.elements else set()


def evaluate(workspace: Workspace, view: View) -> list[str]:
    selected: set[str] = set()
    for entry in view.includes:
        selected |= star(workspace, view) if entry == "*" else matching(workspace, entry)
    for entry in view.excludes:
        selected -= matching(workspace, entry)
    return [element_id for element_id in workspace.elements if element_id in selected]


def code_map_slices(workspace: Workspace) -> list[tuple[Element, str | None, list[Element]]]:
    slices: list[tuple[Element, str | None, list[Element]]] = []
    for system in internal_systems(workspace):
        for container in workspace.children(system.id, "container"):
            components = workspace.children(container.id, "component")
            if not components:
                continue
            grouped = groups_of(components)
            if len(grouped) == 1 or all(group is None for group, _ in grouped):
                slices.append((container, None, components))
            else:
                slices.extend((container, group, members) for group, members in grouped)
    return slices


def code_map_diagram(workspace: Workspace, core: list[Element]) -> str:
    core_ids = {e.id for e in core}
    edges = [r for r in workspace.relationships if r.source in core_ids or r.target in core_ids]
    nodes = core_ids | {r.source for r in edges} | {r.target for r in edges}
    ordered = [element_id for element_id in workspace.elements if element_id in nodes]
    return mermaid(workspace, ordered, edges, "LR", nested=core_ids)


def render_diagrams(workspace: Workspace) -> str:
    title = workspace.name or "Workspace"
    lines = [
        f"# {title} diagrams",
        "",
        f"Generated from the C4 model in this folder by `{GENERATE_HINT}` — do not edit by hand.",
        "GitHub renders the Mermaid blocks below, so a pull request that changes the model shows",
        "the change here. The figures are the views declared in `views/views.dsl`; the code map",
        "has one diagram per container, or per group of a grouped container, with every element",
        "its components have a relationship with.",
        "",
        "## Figures",
        "",
    ]
    for view in workspace.views:
        nodes = evaluate(workspace, view)
        node_set = set(nodes)
        edges = [r for r in workspace.relationships if r.source in node_set and r.target in node_set]
        lines += [f"### {view.key}", ""]
        if view.description:
            lines += [view.description, ""]
        lines += ["```mermaid", mermaid(workspace, nodes, edges, view.direction), "```", ""]
    lines += ["## Code map", ""]
    for container, group, members in code_map_slices(workspace):
        heading = container.name + (f" › {group}" if group else "")
        lines += [f"### {heading}", ""]
        lines += [f"Components of `{container.id}`" + (f" in the group {group}" if group else "") + ".", ""]
        lines += ["```mermaid", code_map_diagram(workspace, members), "```", ""]
    return "\n".join(lines).rstrip("\n") + "\n"


def write(repo: Path, path: str, text: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def command_check(repo: Path, workspace_path: str) -> int:
    problems = check(repo, workspace_path)
    if problems:
        print(f"c4: {len(problems)} problem(s)")
        for problem in problems:
            print(f"  {problem}")
        return 1
    workspace = load_workspace(workspace_path, file_reader(repo))
    files = covered_files(workspace, repository_files(repo))
    components = sum(1 for e in workspace.elements.values() if e.kind == "component")
    print(
        f"c4: clean — {len(workspace.elements)} elements ({components} components), "
        f"{len(workspace.relationships)} relationships, {len(files)} source files each owned by one element"
    )
    return 0


def command_generate(repo: Path, workspace_path: str) -> int:
    workspace = load_workspace(workspace_path, file_reader(repo))
    problems = lint(workspace)
    if problems:
        print(f"c4: {len(problems)} problem(s) — fix them before generating")
        for problem in problems:
            print(f"  {problem}")
        return 1
    codemap, diagrams = generated_paths(workspace_path)
    write(repo, codemap, render_codemap(workspace))
    write(repo, diagrams, render_diagrams(workspace))
    print(f"c4: wrote {codemap} and {diagrams}")
    return 0


def command_where(repo: Path, workspace_path: str, queries: list[str]) -> int:
    workspace = load_workspace(workspace_path, file_reader(repo))
    print("\n".join(where(repo, workspace, queries)))
    return 0


def require_commit(repo: Path, ref: str) -> None:
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise DslError(f"'{ref}' is not a commit in {repo}")


def command_diff(repo: Path, workspace_path: str, base: str, head: str | None) -> int:
    require_commit(repo, base)
    if head is not None:
        require_commit(repo, head)
    base_ref = resolve_base(repo, base, head or "HEAD")
    before = load_side(repo, workspace_path, base_ref)
    after = load_side(repo, workspace_path, head)
    head_label = f"`{head}`" if head else "working tree"
    print(diff_markdown(before, after, base, head_label), end="")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="scripts/c4.py",
        description=(
            "Check, query and render the C4 model in docs/c4/. The model maps every source file to the "
            "component that owns it; see docs/c4/README.md."
        ),
    )
    parser.add_argument("--repo", type=Path, default=REPO, help="repository root (default: this checkout)")
    parser.add_argument(
        "--workspace", default=WORKSPACE, help=f"workspace file, relative to the repo (default: {WORKSPACE})"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "check",
        help="lint the model, check that every source file has exactly one owner, and that CODEMAP/DIAGRAMS are fresh",
    )
    where_parser = commands.add_parser(
        "where", help="show the element that owns a file or directory, or describe an element id"
    )
    where_parser.add_argument("queries", nargs="+", metavar="PATH_OR_ID")
    diff_parser = commands.add_parser("diff", help="print the architecture delta against a base ref as Markdown")
    diff_parser.add_argument(
        "--base", default=DEFAULT_BASE, help=f"base ref; its merge-base with the head is used (default: {DEFAULT_BASE})"
    )
    diff_parser.add_argument("--head", default=None, help="head ref (default: the working tree)")
    commands.add_parser("generate", help="write CODEMAP.md and DIAGRAMS.md next to the workspace")
    arguments = parser.parse_args(argv)
    repo = arguments.repo.resolve()
    try:
        if arguments.command == "check":
            return command_check(repo, arguments.workspace)
        if arguments.command == "generate":
            return command_generate(repo, arguments.workspace)
        if arguments.command == "where":
            return command_where(repo, arguments.workspace, arguments.queries)
        return command_diff(repo, arguments.workspace, arguments.base, arguments.head)
    except DslError as error:
        print(f"c4: {error}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
