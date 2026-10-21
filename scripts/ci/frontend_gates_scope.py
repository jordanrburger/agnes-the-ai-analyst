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
FILE_ROUTE = re.compile(r"""createFileRoute\(\s*['"]([^'"]*)['"]\s*\)""")
JS_SPECIAL = re.compile(r"[.*+?^${}()|\[\]\\/]")
QUOTES = "'\"`"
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

    def resolve(self, importer: str, specifier: str) -> str | None:
        if not specifier.startswith("."):
            return None
        specifier = specifier.split("?", 1)[0]
        base = (Path(importer).parent / specifier).as_posix()
        parts: list[str] = []
        for part in base.split("/"):
            if part == "..":
                if parts:
                    parts.pop()
            elif part and part != ".":
                parts.append(part)
        target = "/".join(parts)
        for candidate in (target, f"{target}.ts", f"{target}.tsx", f"{target}/index.ts", f"{target}/index.tsx"):
            if (self.root / candidate).is_file():
                return candidate
        return None

    @cached_property
    def all_importers(self) -> dict[str, set[str]]:
        reverse: dict[str, set[str]] = {}
        for rel, text in self.all_sources.items():
            for specifier in IMPORT_SPECIFIER.findall(text):
                target = self.resolve(rel, specifier)
                if target:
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

    def pages_for_route(self, route: str) -> set[str]:
        page, exact = route_path_to_page(route)
        pages = {p for p in self.universe if p == page or (not exact and p.startswith(page.rstrip("/") + "/"))}
        if not pages:
            raise Everything(f"route {route} maps to no page in the gate manifest")
        return pages

    def pages_for_web_file(self, rel: str) -> set[str]:
        if matches_any(rel, self.config["everything"]):
            raise Everything(f"{rel} is on a path that runs every gate")
        if rel not in self.sources and not (self.root / rel).is_file():
            route = self.route_of(rel, self.base_text(rel))
            return self.pages_for_route(route) if route else set()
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
                pages |= self.pages_for_route(route)
                continue
            importers = self.importers.get(current, set())
            if not importers:
                island = self.pages_for_island(current)
                if island is not None:
                    pages |= island
                elif current not in self.all_importers:
                    dead_ends.append(current)
            for importer in importers:
                if importer not in seen:
                    seen.add(importer)
                    queue.append(importer)
        if dead_ends:
            raise Everything(f"{rel} reaches {dead_ends[0]}, which no file route, island or test imports")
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
        routes: dict[str, set[str]] = {}
        for text in self.app_python.values():
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            prefixes = {name: prefix for name, prefix in router_prefixes(tree).items() if prefix is not None}
            functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
            rendered = {node.name: templates_in(node) for node in functions}
            calls = {node.name: referenced_names(node) & set(rendered) for node in functions}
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
                    for callee in calls.get(pending.pop(), set()) - reached:
                        reached.add(callee)
                        pending.append(callee)
                for name in reached:
                    for template in rendered[name]:
                        routes.setdefault(template, set()).update(paths)
        return routes

    def gated(self, route_paths: set[str]) -> set[str]:
        prefix = self.config["legacy_prefix"]
        return {
            path.removeprefix(prefix) if path.startswith(prefix + "/") else path for path in route_paths
        } & self.universe

    def referencing(self, needle: str, rel: str) -> list[str]:
        return [other for other, text in self.jinja_files.items() if other != rel and needle in text]

    def pages_for_jinja_file(self, rel: str, seen: set[str] | None = None) -> set[str]:
        seen = set() if seen is None else seen
        if rel in seen:
            return set()
        seen.add(rel)
        templates = self.config["jinja_tree"] + "/templates/"
        static = self.config["jinja_tree"] + "/static/"
        if rel.startswith(templates) and rel.endswith(TEMPLATE_SUFFIXES):
            name = rel[len(templates) :]
            served = self.template_routes.get(name, set())
            pages = self.gated(served)
            for path in served:
                if not self.gated({path}):
                    pages |= self.pages_for_api(path, seen)
            quoted = re.compile("[" + re.escape(QUOTES) + "]" + re.escape(name) + "[" + re.escape(QUOTES) + "]")
            includers = [
                other
                for other, text in self.jinja_files.items()
                if other != rel and other.endswith(TEMPLATE_SUFFIXES) and quoted.search(text)
            ]
            if name not in self.template_routes and not includers:
                raise Everything(f"{rel} is rendered by no route this scan can see")
            for includer in includers:
                pages |= self.pages_for_jinja_file(includer, seen)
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
                pages |= self.pages_for_jinja_file(user, seen)
            return pages & self.universe
        raise Everything(f"{rel} is a server-rendered file this scan cannot map")

    def pages_for_island(self, rel: str) -> set[str] | None:
        entry = rel.removeprefix("web/")
        users = self.referencing(entry, rel)
        if not users:
            return None
        return {page for user in users for page in self.pages_for_jinja_file(user)}

    def pages_for_api(self, api_path: str, seen: set[str] | None = None) -> set[str]:
        seen = set() if seen is None else seen
        if f"api:{api_path}" in seen:
            return set()
        seen.add(f"api:{api_path}")
        pattern = self.api_literal(api_path)
        pages: set[str] = set()
        for rel, text in self.sources.items():
            if pattern.search(text):
                pages |= self.pages_for_web_file(rel)
        for rel, text in self.jinja_files.items():
            if pattern.search(text):
                pages |= self.pages_for_jinja_file(rel, seen)
        return pages

    def router_paths(self, rel: str) -> list[str]:
        text = self.head_text(rel) or self.base_text(rel)
        if text is None:
            raise Everything(f"{rel} could not be read")
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            raise Everything(f"{rel} does not parse") from exc
        prefixes = router_prefixes(tree)
        if None in prefixes.values():
            raise Everything(f"{rel} builds a router prefix at runtime")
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
        if not paths:
            raise Everything(f"{rel} declares no route, so every importer is a candidate")
        return paths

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
            reasons.append(f"{rel}: {len(found)} page(s)")
            pages |= found
    except Everything as why:
        return Decision("all", reasons=[str(why)])
    if not pages:
        return Decision("none", reasons=[*reasons, "no gated page depends on the change"])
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


def page_selection(rel: str, repo: Repo) -> set[str]:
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
        return {page for path in repo.changed_operations() for page in repo.pages_for_api(path)}
    for glob, api_paths in config["api_users"].items():
        if glob_pattern(glob).match(rel):
            return {page for path in api_paths for page in repo.pages_for_api(path)}
    if matches_any(rel, [config["api_routers"]]):
        return {page for path in repo.router_paths(rel) for page in repo.pages_for_api(path)}
    raise Everything(f"{rel} is a gate input no rule maps to pages")


def grep_for(pages: set[str], config: dict) -> str:
    specs = [spec for spec, used in config["spec_pages"].items() if pages & set(used)]
    alternatives = [
        "(?:^| )(?:" + "|".join(js_escape(page) for page in sorted(pages)) + ")(?: |$)",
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
        f"pages={len(decision.pages)}",
    ]
    lines += [f"# reason: {reason}" for reason in decision.reasons]
    lines += [f"# page: {page}" for page in sorted(decision.pages)]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Choose which frontend gates a diff runs.")
    parser.add_argument("--event", required=True)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("base", nargs="?")
    parser.add_argument("head", nargs="?")
    args = parser.parse_args(argv)
    config = load_config()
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
