from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from scripts.ci.selection_rules import glob_pattern, matches_any

CONFIG_FILE = Path(__file__).resolve().parent / "frontend_gates_scope.json"
ROUTE_VERBS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "websocket", "api_route"})
SOURCE_SUFFIXES = (".ts", ".tsx")
IMPORT_SPECIFIER = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(\s*|\bimport\s+)['"]([^'"]+)['"]""",
)
DYNAMIC_IMPORT = re.compile(r"""\bimport\(\s*(?!['"\s]|/\*\s*@vite-ignore\s*\*/\s*[^'"\s])|\brequire\(\s*(?!['"\s])""")
META_GLOB = re.compile(r"""import\.meta\.glob(?:Eager)?\(\s*(\[[^\]]*\]|['"][^'"]+['"])""")
MODULE_ID = re.compile(r"^[\w@~/$.#-][\w@~/$.#:+-]*$")
JINJA_LOAD = re.compile(r"\{%-?\s*(?:include|extends|import|from)\s+([^%]*?)-?%\}")
LITERAL_JINJA_ARGS = re.compile(
    r"""^(?:\[\s*)?(['"][^'"]+['"]\s*,?\s*)+\]?(?:\s+(?:import|ignore|with|without|as)\b.*)?$""", re.DOTALL
)
FILE_ROUTE = re.compile(r"""createFileRoute\(\s*['"]([^'"]*)['"]\s*\)""")
JS_SPECIAL = re.compile(r"[.*+?^${}()|\[\]\\/]")
QUOTES = "'\"`"
PAGE_BEFORE = r"(?:^|[\s\"'(\[])"
PAGE_AFTER = r"(?=$|[\s\"'),:;\]])"
MIN_API_PREFIX = len("/api/x/")
JINJA_SUFFIXES = (".html", ".jinja", ".js", ".mjs", ".css")
TEMPLATE_SUFFIXES = (".html", ".jinja")


@dataclass
class Decision:
    mode: str
    pages: set[str] = field(default_factory=set)
    reasons: list[str] = field(default_factory=list)


class Everything(Exception):
    pass


def js_escape(text: str) -> str:
    return JS_SPECIAL.sub(lambda match: "\\" + match.group(0), text)


def load_config(path: Path = CONFIG_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def git_reader(repo: Path, ref: str) -> Callable[[str], str | None]:
    def read(rel: str) -> str | None:
        try:
            return git(repo, "show", f"{ref}:{rel}")
        except subprocess.CalledProcessError:
            return None

    return read


def changed_paths(repo: Path, base: str, head: str) -> list[str]:
    out = git(repo, "diff", "--no-renames", "--name-only", f"{base}...{head}", "--")
    return [line for line in out.splitlines() if line]


def route_path_to_page(route: str) -> tuple[str, bool]:
    exact = route.endswith("/") and route != "/"
    segments = []
    for segment in route.strip("/").split("/"):
        if segment == "$":
            exact = False
            break
        if not segment or segment.startswith("_"):
            continue
        segment = segment.rstrip("_")
        segments.append("{" + segment[1:] + "}" if segment.startswith("$") and len(segment) > 1 else segment)
    return "/" + "/".join(segments), exact or route == "/"


def literal_text(node: ast.expr) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value for part in node.values if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
    return ""


def templates_in(node: ast.AST) -> set[str]:
    return {
        constant.value
        for constant in ast.walk(node)
        if isinstance(constant, ast.Constant)
        and isinstance(constant.value, str)
        and constant.value.endswith(TEMPLATE_SUFFIXES)
    }


def computed_template_prefixes(tree: ast.AST) -> set[str]:
    prefixes: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr) and any(isinstance(part, ast.FormattedValue) for part in node.values):
            last = node.values[-1]
            if (
                isinstance(last, ast.Constant)
                and isinstance(last.value, str)
                and last.value.endswith(TEMPLATE_SUFFIXES)
            ):
                lead = []
                for part in node.values:
                    if not (isinstance(part, ast.Constant) and isinstance(part.value, str)):
                        break
                    lead.append(part.value)
                prefixes.add("".join(lead))
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            right = node.right
            if (
                isinstance(right, ast.Constant)
                and isinstance(right.value, str)
                and right.value.endswith(TEMPLATE_SUFFIXES)
            ):
                left = node.left
                while isinstance(left, ast.BinOp):
                    left = left.left
                prefixes.add(left.value if isinstance(left, ast.Constant) and isinstance(left.value, str) else "")
    return prefixes


def referenced_names(node: ast.AST) -> set[str]:
    return {name.id for name in ast.walk(node) if isinstance(name, ast.Name)}


def router_prefixes(tree: ast.Module) -> dict[str, str | None]:
    prefixes: dict[str, str | None] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and getattr(node.value.func, "id", None) == "APIRouter"
        ):
            prefix: str | None = ""
            for keyword in node.value.keywords:
                if keyword.arg == "prefix":
                    value = keyword.value
                    prefix = value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None
            for target in node.targets:
                if isinstance(target, ast.Name):
                    prefixes[target.id] = prefix
    return prefixes


def route_calls(tree: ast.Module) -> list[ast.Call]:
    routers = set(router_prefixes(tree))
    decorators = {
        id(decorator)
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        for decorator in node.decorator_list
    }
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ROUTE_VERBS
        and (id(node) in decorators or isinstance(node.func.value, ast.Name) and node.func.value.id in routers)
    ]


class Repo:
    def __init__(self, root: Path, config: dict, base_text: Callable[[str], str | None]) -> None:
        self.root = root
        self.config = config
        self.base_text = base_text

    def head_text(self, rel: str) -> str | None:
        path = self.root / rel
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None

    def inert(self, rel: str) -> bool:
        return matches_any(rel, self.config["inert"])

    @cached_property
    def fragments(self) -> list[dict]:
        pages_dir = self.root / self.config["pages_dir"]
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(pages_dir.glob("*.json"))]

    @cached_property
    def universe(self) -> set[str]:
        return {f["path"] for f in self.fragments if "gate" in f}

    @cached_property
    def all_sources(self) -> dict[str, str]:
        web_src = self.root / self.config["web_src"]
        return {
            path.relative_to(self.root).as_posix(): path.read_text(encoding="utf-8", errors="replace")
            for path in web_src.rglob("*")
            if path.suffix in SOURCE_SUFFIXES and path.is_file()
        }

    @cached_property
    def sources(self) -> dict[str, str]:
        return {rel: text for rel, text in self.all_sources.items() if not self.inert(rel)}

    @cached_property
    def web_root(self) -> str:
        return self.config["web_src"].rsplit("/", 1)[0]

    @cached_property
    def aliases(self) -> dict[str, list[str]]:
        tsconfig = self.root / self.web_root / "tsconfig.json"
        options = (
            json.loads(tsconfig.read_text(encoding="utf-8")).get("compilerOptions", {}) if tsconfig.is_file() else {}
        )
        base = (Path(self.web_root) / options.get("baseUrl", ".")).as_posix()
        return {
            pattern.removesuffix("*"): [f"{base}/{target.removesuffix('*')}" for target in targets]
            for pattern, targets in options.get("paths", {}).items()
        }

    @cached_property
    def packages(self) -> set[str]:
        manifest = self.root / self.web_root / "package.json"
        if not manifest.is_file():
            return set()
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return {
            name
            for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
            for name in data.get(key, {})
        }

    @cached_property
    def vite_aliases(self) -> bool:
        return any(
            "alias" in path.read_text(encoding="utf-8", errors="replace")
            for path in (self.root / self.web_root).glob("vite.config.*")
        )

    def external(self, specifier: str) -> bool:
        if specifier.startswith(("node:", "virtual:", "data:", "http:", "https:")):
            return True
        parts = specifier.split("/")
        name = "/".join(parts[:2]) if specifier.startswith("@") else parts[0]
        return name in self.packages

    def resolve(self, importer: str, specifier: str) -> str | None:
        specifier = specifier.split("?", 1)[0]
        for prefix, targets in self.aliases.items():
            if specifier == prefix.rstrip("/") or specifier.startswith(prefix):
                for target in targets:
                    found = self.existing(target + specifier[len(prefix) :])
                    if found:
                        return found
        if not specifier.startswith("."):
            return None
        return self.existing((Path(importer).parent / specifier).as_posix())

    def existing(self, base: str) -> str | None:
        parts: list[str] = []
        for part in base.split("/"):
            if part == "..":
                if parts:
                    parts.pop()
            elif part and part != ".":
                parts.append(part)
        target = "/".join(parts)
        stem = target.removesuffix(".js")
        candidates = (target, f"{target}.ts", f"{target}.tsx", f"{target}.d.ts", f"{stem}.ts", f"{stem}.tsx")
        for candidate in (*candidates, f"{target}/index.ts", f"{target}/index.tsx"):
            if (self.root / candidate).is_file() or candidate in self.config["generated"]:
                return candidate
        return None

    def glob_targets(self, importer: str, argument: str) -> set[str]:
        found: set[str] = set()
        for pattern in re.findall(r"""['"]([^'"]+)['"]""", argument):
            if pattern.startswith("!"):
                continue
            if not pattern.startswith("."):
                raise Everything(f"{importer} globs {pattern!r}, which this scan cannot resolve")
            base = (Path(importer).parent / pattern).as_posix()
            parts: list[str] = []
            for part in base.split("/"):
                if part == "..":
                    if parts:
                        parts.pop()
                elif part and part != ".":
                    parts.append(part)
            matcher = glob_pattern("/".join(parts))
            found |= {rel for rel in self.all_files if matcher.match(rel)}
        return found

    @cached_property
    def all_files(self) -> list[str]:
        web_src = self.root / self.config["web_src"]
        return [p.relative_to(self.root).as_posix() for p in web_src.rglob("*") if p.is_file()]

    @cached_property
    def all_importers(self) -> dict[str, set[str]]:
        reverse: dict[str, set[str]] = {}
        for rel, text in self.all_sources.items():
            targets: set[str] = set()
            for specifier in IMPORT_SPECIFIER.findall(text):
                target = self.resolve(rel, specifier)
                if target:
                    targets.add(target)
                elif self.inert(rel) or self.external(specifier) or not MODULE_ID.match(specifier):
                    continue
                elif specifier.startswith(".") or not self.vite_aliases:
                    raise Everything(f"{rel} imports {specifier!r}, which resolves to no file or package")
                else:
                    raise Everything(f"{rel} imports {specifier!r} through an alias this scan does not read")
            for argument in META_GLOB.findall(text):
                targets |= self.glob_targets(rel, argument)
            if not self.inert(rel) and (
                DYNAMIC_IMPORT.search(text) or "import.meta.glob" in text and not META_GLOB.search(text)
            ):
                raise Everything(f"{rel} imports a module whose name is computed at runtime")
            for target in targets:
                reverse.setdefault(target, set()).add(rel)
        return reverse

    @cached_property
    def importers(self) -> dict[str, set[str]]:
        return {
            target: live
            for target, users in self.all_importers.items()
            if (live := {user for user in users if not self.inert(user)})
        }

    def route_of(self, rel: str, text: str | None) -> str | None:
        if text is None or not rel.startswith(self.config["routes_dir"] + "/"):
            return None
        match = FILE_ROUTE.search(text)
        return match.group(1) if match else None

    def pages_for_route(self, route: str, gated_only: bool = False) -> set[str]:
        page, exact = route_path_to_page(route)
        pages = {p for p in self.universe if p == page or (not exact and p.startswith(page.rstrip("/") + "/"))}
        if not pages and not gated_only:
            raise Everything(f"route {route} maps to no page in the gate manifest")
        return pages

    def pages_for_web_file(self, rel: str, gated_only: bool = False) -> set[str]:
        if matches_any(rel, self.config["everything"]):
            raise Everything(f"{rel} is on a path that runs every gate")
        if not (self.root / rel).is_file():
            route = self.route_of(rel, self.base_text(rel))
            if route is None:
                raise Everything(f"{rel} was deleted, and its former importers cannot be read from this tree")
            return self.pages_for_route(route)
        pages: set[str] = set()
        seen = {rel}
        queue = deque([rel])
        dead_ends: list[str] = []
        while queue:
            current = queue.popleft()
            if matches_any(current, self.config["everything"]):
                raise Everything(f"{rel} reaches {current}, which every page loads")
            route = self.route_of(current, self.sources.get(current))
            if route is not None:
                pages |= self.pages_for_route(route, gated_only)
                continue
            importers = self.importers.get(current, set())
            if not importers:
                island = self.pages_for_island(current, required=not gated_only)
                if island:
                    pages |= island
                else:
                    dead_ends.append(current)
            for importer in importers:
                if importer not in seen:
                    seen.add(importer)
                    queue.append(importer)
        if dead_ends and not gated_only:
            raise Everything(f"{rel} reaches {dead_ends[0]}, which no file route or island loads")
        return pages

    def api_literal(self, api_path: str) -> re.Pattern[str]:
        static = api_path.split("{", 1)[0]
        if len(static) < MIN_API_PREFIX:
            raise Everything(f"{api_path} is too short to search for")
        tail = "" if "{" in api_path else r"(?=[" + re.escape(QUOTES) + r"?/#$])"
        return re.compile("[" + re.escape(QUOTES) + "]" + re.escape(static) + tail)

    @cached_property
    def jinja_files(self) -> dict[str, str]:
        tree = self.root / self.config["jinja_tree"]
        return {
            p.relative_to(self.root).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in tree.rglob("*")
            if p.is_file() and p.suffix in JINJA_SUFFIXES
        }

    @cached_property
    def app_python(self) -> dict[str, str]:
        return {
            p.relative_to(self.root).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in (self.root / "app").rglob("*.py")
        }

    @cached_property
    def python_strings(self) -> list[str]:
        found = []
        for text in self.app_python.values():
            try:
                tree = ast.parse(text)
            except SyntaxError:
                found.append(text)
                continue
            docstrings = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
            found += [
                node.value
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
            ]
        return found

    @cached_property
    def template_routes(self) -> dict[str, set[str]]:
        return self.template_scan[0]

    @cached_property
    def unrouted_templates(self) -> set[str]:
        return self.template_scan[1]

    @cached_property
    def computed_templates(self) -> set[str]:
        return self.template_scan[2]

    @cached_property
    def template_scan(self) -> tuple[dict[str, set[str]], set[str], set[str]]:
        routes: dict[str, set[str]] = {}
        unrouted: set[str] = set()
        computed: set[str] = set()
        for rel, text in self.app_python.items():
            try:
                tree = ast.parse(text)
            except SyntaxError as exc:
                raise Everything(f"{rel} does not parse, so the routes rendering a template cannot be read") from exc
            prefixes = {name: prefix for name, prefix in router_prefixes(tree).items() if prefix is not None}
            functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
            rendered: dict[str, set[str]] = {}
            calls: dict[str, set[str]] = {}
            for node in functions:
                rendered.setdefault(node.name, set()).update(templates_in(node))
                calls.setdefault(node.name, set()).update(referenced_names(node))
            covered: set[str] = set()
            for node in functions:
                paths = {
                    prefixes[decorator.func.value.id] + literal_text(decorator.args[0])
                    for decorator in node.decorator_list
                    if isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr in ROUTE_VERBS
                    and isinstance(decorator.func.value, ast.Name)
                    and decorator.func.value.id in prefixes
                    and decorator.args
                }
                if not paths:
                    continue
                reached = {node.name}
                pending = [node.name]
                while pending:
                    for callee in (calls.get(pending.pop(), set()) & set(rendered)) - reached:
                        reached.add(callee)
                        pending.append(callee)
                covered |= reached
                for name in reached:
                    for template in rendered[name]:
                        routes.setdefault(template, set()).update(paths)
            computed |= computed_template_prefixes(tree)
            in_functions = {template for templates in rendered.values() for template in templates}
            unrouted |= templates_in(tree) - in_functions
            unrouted |= {
                template for name, templates in rendered.items() if name not in covered for template in templates
            }
        return routes, unrouted, computed

    def gated(self, route_paths: set[str]) -> set[str]:
        prefix = self.config["legacy_prefix"]
        return {
            path.removeprefix(prefix) if path.startswith(prefix + "/") else path for path in route_paths
        } & self.universe

    def referencing(self, needle: str, rel: str) -> list[str]:
        return [other for other, text in self.jinja_files.items() if other != rel and needle in text]

    def pages_for_jinja_file(self, rel: str, seen: set[str] | None = None, required: bool = True) -> set[str]:
        seen = set() if seen is None else seen
        if rel in seen:
            return set()
        seen.add(rel)
        templates = self.config["jinja_tree"] + "/templates/"
        static = self.config["jinja_tree"] + "/static/"
        if rel.startswith(templates) and rel.endswith(TEMPLATE_SUFFIXES):
            name = rel[len(templates) :]
            computed = next((prefix for prefix in self.computed_templates if name.startswith(prefix)), None)
            if computed is not None:
                raise Everything(f"{rel} may be rendered by a name Python computes from {computed!r}")
            if name in self.unrouted_templates:
                raise Everything(f"{rel} is also rendered outside any route this scan can follow")
            served = self.template_routes.get(name, set())
            pages = self.gated(served)
            for path in served:
                if not self.gated({path}):
                    pages |= self.pages_for_api(path, seen, required)
            quoted = re.compile("[" + re.escape(QUOTES) + "]" + re.escape(name) + "[" + re.escape(QUOTES) + "]")
            includers = [
                other
                for other, text in self.jinja_files.items()
                if other != rel
                and other.endswith(TEMPLATE_SUFFIXES)
                and any(quoted.search(args) for args in JINJA_LOAD.findall(text))
            ]
            if name not in self.template_routes and not includers:
                raise Everything(f"{rel} is rendered by no route this scan can see")
            for includer in [*includers, *self.dynamic_includers]:
                if includer != rel:
                    pages |= self.pages_for_jinja_file(includer, seen, required)
            return pages
        if rel.startswith(static):
            name = rel.rsplit("/", 1)[-1]
            if any(name in text for text in self.python_strings):
                raise Everything(f"{rel} is named from Python, which this scan cannot follow")
            pages = {
                f["path"]
                for f in self.fragments
                if any(name in sheet for sheet in (f.get("route") or {}).get("stylesheets", []))
            }
            users = self.referencing(name, rel)
            if not users and not pages:
                raise Everything(f"{rel} is referenced by nothing this scan can see")
            for user in users:
                pages |= self.pages_for_jinja_file(user, seen, required)
            return pages & self.universe
        raise Everything(f"{rel} is a server-rendered file this scan cannot map")

    @cached_property
    def dynamic_includers(self) -> list[str]:
        return [
            rel
            for rel, text in self.jinja_files.items()
            if rel.endswith(TEMPLATE_SUFFIXES)
            and any(not LITERAL_JINJA_ARGS.match(args.strip()) for args in JINJA_LOAD.findall(text) if args.strip())
        ]

    def pages_for_island(self, rel: str, required: bool = True) -> set[str] | None:
        entry = rel.removeprefix("web/")
        users = self.referencing(entry, rel)
        if not users:
            return None
        return {page for user in users for page in self.pages_for_jinja_file(user, required=required)}

    def pages_for_api(self, api_path: str, seen: set[str] | None = None, required: bool = True) -> set[str]:
        seen = set() if seen is None else seen
        if f"api:{api_path}" in seen:
            return set()
        seen.add(f"api:{api_path}")
        pattern = self.api_literal(api_path)
        pages: set[str] = set()
        callers = 0
        for rel, text in self.sources.items():
            if pattern.search(text):
                callers += 1
                pages |= self.pages_for_web_file(rel, gated_only=not required)
        for rel, text in self.jinja_files.items():
            if pattern.search(text):
                callers += 1
                pages |= self.pages_for_jinja_file(rel, seen, required)
        if not callers and required:
            raise Everything(f"{api_path} has no caller this scan can find by its literal path")
        return pages

    def router_paths(self, rel: str) -> list[str]:
        sides = [text for text in (self.head_text(rel), self.base_text(rel)) if text is not None]
        if not sides:
            raise Everything(f"{rel} could not be read")
        return sorted({path for text in sides for path in self.declared_paths(rel, text)})

    def declared_paths(self, rel: str, text: str) -> list[str]:
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            raise Everything(f"{rel} does not parse") from exc
        prefixes = router_prefixes(tree)
        if None in prefixes.values():
            raise Everything(f"{rel} builds a router prefix at runtime")
        decorated = {
            id(decorator)
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            for decorator in node.decorator_list
        }
        if any(id(call) not in decorated for call in route_calls(tree)):
            raise Everything(f"{rel} registers a route outside a decorator")
        paths = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr in ROUTE_VERBS
                ):
                    continue
                owner = decorator.func.value
                if not (isinstance(owner, ast.Name) and owner.id in prefixes):
                    raise Everything(f"{rel} declares a route on a router this scan cannot see")
                if not (
                    decorator.args
                    and isinstance(decorator.args[0], ast.Constant)
                    and isinstance(decorator.args[0].value, str)
                ):
                    raise Everything(f"{rel} declares a route whose path is computed")
                paths.append(f"{prefixes[owner.id]}{decorator.args[0].value}")
        return paths

    @cached_property
    def static_names(self) -> set[str]:
        static = self.root / self.config["jinja_tree"] / "static"
        return {path.name for path in static.rglob("*") if path.is_file()}

    def sides(self, rel: str) -> list[ast.Module]:
        texts = [text for text in (self.head_text(rel), self.base_text(rel)) if text is not None]
        if not texts:
            raise Everything(f"{rel} could not be read")
        try:
            return [ast.parse(text) for text in texts]
        except SyntaxError as exc:
            raise Everything(f"{rel} does not parse") from exc

    def names_page_assets(self, rel: str) -> bool:
        suffixes = tuple(self.config["page_asset_suffixes"])
        markers = self.config["page_asset_markers"]
        prefixes = tuple(self.config["page_asset_prefixes"])
        for tree in self.sides(rel):
            if computed_template_prefixes(tree) or self.identifiers(tree) & set(self.config["page_rendering"]):
                return True
            docstrings = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Constant) and isinstance(node.value, str)) or id(node) in docstrings:
                    continue
                text = node.value
                if (
                    text.lower().endswith(suffixes)
                    or text.startswith(prefixes)
                    or any(marker in text for marker in markers)
                    or any(name in text for name in self.static_names)
                ):
                    return True
        return False

    @staticmethod
    def identifiers(tree: ast.AST) -> set[str]:
        found: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                found.add(node.id)
            elif isinstance(node, ast.Attribute):
                found.add(node.attr)
            elif isinstance(node, ast.alias):
                found.add((node.asname or node.name).rsplit(".", 1)[-1])
        return found

    def wires_routes(self, rel: str) -> bool:
        return any(self.identifiers(tree) & set(self.config["route_wiring"]) for tree in self.sides(rel))

    def declares_routes(self, rel: str) -> bool:
        return any(route_calls(tree) for tree in self.sides(rel))

    def backend_only(self, rel: str) -> bool:
        return (
            matches_any(rel, self.config["backend_python"])
            and not self.names_page_assets(rel)
            and not self.wires_routes(rel)
            and not self.declares_routes(rel)
        )

    def changed_operations(self) -> set[str]:
        rel = self.config["openapi_snapshot"]
        try:
            before = json.loads(self.base_text(rel) or "{}")
            after = json.loads(self.head_text(rel) or "{}")
        except json.JSONDecodeError as exc:
            raise Everything(f"{rel} is not valid JSON on one side") from exc
        if not before or not after:
            raise Everything(f"{rel} is missing on one side")
        components_before = dict(before.get("components", {}))
        components_after = dict(after.get("components", {}))
        schemas_before = components_before.pop("schemas", {})
        schemas_after = components_after.pop("schemas", {})
        if components_before != components_after:
            raise Everything(f"{rel} changed a component other than a schema")
        changed = {n for n in set(schemas_before) | set(schemas_after) if schemas_before.get(n) != schemas_after.get(n)}
        refs = {name: self.schema_refs(body) for name, body in schemas_after.items()}
        grew = True
        while grew:
            grew = False
            for name, used in refs.items():
                if name not in changed and used & changed:
                    changed.add(name)
                    grew = True
        paths_before = before.get("paths", {})
        paths_after = after.get("paths", {})
        return {
            path
            for path in set(paths_before) | set(paths_after)
            if paths_before.get(path) != paths_after.get(path) or self.schema_refs(paths_after.get(path, {})) & changed
        }

    @staticmethod
    def schema_refs(body: object) -> set[str]:
        prefix = "#/components/schemas/"
        return {
            ref[len(prefix) :] for ref in re.findall(r'"\$ref": "([^"]+)"', json.dumps(body)) if ref.startswith(prefix)
        }


def select(event: str, changed: list[str], repo: Repo) -> Decision:
    config = repo.config
    inputs = [rel for rel in changed if matches_any(rel, config["inputs"])]
    if event in ("pull_request", "merge_group") and not inputs:
        return Decision("none", reasons=["no gate input changed"])
    if event != "pull_request":
        return Decision("all", reasons=[f"a {event} run always runs every gate"])
    live = [rel for rel in inputs if not repo.inert(rel)]
    if not live:
        return Decision("none", reasons=["only tests, stories or generated types changed"])
    pages: set[str] = set()
    reasons: list[str] = []
    try:
        for rel in live:
            found = page_selection(rel, repo)
            if found is None:
                reasons.append(f"{rel}: no page reads it")
                continue
            if not found:
                raise Everything(f"{rel} is a gate input that maps to no gated page")
            reasons.append(f"{rel}: {len(found)} page(s)")
            pages |= found
    except Everything as why:
        return Decision("all", reasons=[str(why)])
    if not pages:
        return Decision("none", reasons=reasons)
    share = len(pages) / max(len(repo.universe), 1)
    if share > config["max_selected_share"]:
        return Decision(
            "all",
            reasons=[
                *reasons,
                f"{len(pages)} of {len(repo.universe)} pages selected, past the share that runs everything",
            ],
        )
    return Decision("selected", pages=pages, reasons=reasons)


def page_selection(rel: str, repo: Repo) -> set[str] | None:
    config = repo.config
    if matches_any(rel, config["everything"]):
        raise Everything(f"{rel} is on a path that runs every gate")
    if rel.startswith(config["pages_dir"] + "/") and rel.endswith(".json"):
        found = set()
        for text in (repo.head_text(rel), repo.base_text(rel)):
            if text:
                found.add(json.loads(text)["path"])
        if not found <= repo.universe:
            raise Everything(f"{rel} names a page the gate manifest does not hold")
        return found
    if rel.startswith(config["web_src"] + "/"):
        return repo.pages_for_web_file(rel)
    if rel.startswith(config["jinja_tree"] + "/"):
        return repo.pages_for_jinja_file(rel)
    if rel == config["openapi_snapshot"]:
        return {page for path in repo.changed_operations() for page in repo.pages_for_api(path, required=False)} or None
    for glob, api_paths in config["api_users"].items():
        if glob_pattern(glob).match(rel):
            return {page for path in api_paths for page in repo.pages_for_api(path)}
    if matches_any(rel, [config["api_routers"], *config["backend_python"]]) and repo.declares_routes(rel):
        if repo.wires_routes(rel):
            raise Everything(f"{rel} registers routes or app wiring this scan does not read")
        required = repo.names_page_assets(rel)
        paths = repo.router_paths(rel)
        served = repo.gated(set(paths))
        return served | {page for path in paths for page in repo.pages_for_api(path, required=required)} or None
    if repo.backend_only(rel):
        return None
    if matches_any(rel, config["backend_python"]):
        raise Everything(f"{rel} names a page asset or wires routes, templates or middleware")
    raise Everything(f"{rel} is a gate input no rule maps to pages")


def page_token(pages: set[str]) -> str:
    return PAGE_BEFORE + "(?:" + "|".join(js_escape(page) for page in sorted(pages)) + ")" + PAGE_AFTER


def missing_pages(pages: set[str], listing: str, config: dict) -> list[str]:
    always = re.compile("|".join(config["selected_always"]))
    titles = [line for line in listing.splitlines() if "›" in line and not always.search(line)]
    return sorted(page for page in pages if not any(re.search(page_token({page}), title) for title in titles))


def grep_for(pages: set[str], config: dict) -> str:
    specs = [spec for spec, used in config["spec_pages"].items() if pages & set(used)]
    alternatives = [
        page_token(pages),
        *(js_escape(spec) for spec in specs),
        *config["selected_always"],
    ]
    return "|".join(alternatives)


def outputs(decision: Decision, config: dict) -> list[str]:
    total = config["selected_shards"] if decision.mode == "selected" else config["full_shards"]
    lines = [
        f"mode={decision.mode}",
        f"total={total}",
        f"shards={json.dumps(list(range(1, total + 1)))}",
        f"grep={grep_for(decision.pages, config) if decision.mode == 'selected' else ''}",
        f"pages={json.dumps(sorted(decision.pages))}",
    ]
    lines += [f"# reason: {reason}" for reason in decision.reasons]
    lines += [f"# page: {page}" for page in sorted(decision.pages)]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Choose which frontend gates a diff runs.")
    parser.add_argument("--event", required=True)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--verify-listing", type=Path)
    parser.add_argument("--pages")
    parser.add_argument("base", nargs="?")
    parser.add_argument("head", nargs="?")
    args = parser.parse_args(argv)
    config = load_config()
    if args.verify_listing:
        missing = missing_pages(
            set(json.loads(args.pages or "[]")), args.verify_listing.read_text(encoding="utf-8"), config
        )
        for page in missing:
            print(f"no per-page test is selected for {page}")
        return 1 if missing else 0
    if not (args.base and args.head):
        decision = Decision("all", reasons=[f"a {args.event} run always runs every gate"])
    else:
        base_ref = git(args.repo, "merge-base", args.base, args.head).strip()
        repo = Repo(args.repo, config, git_reader(args.repo, base_ref))
        decision = select(args.event, changed_paths(args.repo, args.base, args.head), repo)
    print("\n".join(outputs(decision, config)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
