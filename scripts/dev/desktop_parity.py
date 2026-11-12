#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

try:
    from scripts.dev.feature_coverage import SPA_ROUTES_DIR, spa_route_path
except ImportError:
    try:
        from dev.feature_coverage import SPA_ROUTES_DIR, spa_route_path  # type: ignore[import-not-found,no-redef]
    except ImportError:
        from feature_coverage import SPA_ROUTES_DIR, spa_route_path  # type: ignore[import-not-found,no-redef]

REPO_ROOT = Path(__file__).resolve().parents[2]
LEDGER_PATH = "clients/macos/parity.json"
SCHEMA_VERSION = 1
CURRENT_STATES = ("native", "browser", "missing")
INTENTS = ("native", "browser", "out_of_scope")
DISPOSITIONS = ("open", "deferred", "blocked")
SOURCE_KINDS = ("routes", "rail", "cli", "switches", "docs", "openapi", "paths", "vocabulary", "keywords")
UNRESOLVED_KINDS = frozenset({"keywords"})
LEDGER_REQUIRED = ("version", "reviewed_through_sha", "features", "gaps")
LEDGER_OPTIONAL = ("notes",)
FEATURE_REQUIRED = ("id", "title", "current", "intent", "sources", "evidence")
FEATURE_OPTIONAL = ("note", "retired_sources")
GAP_REQUIRED = ("id", "feature", "origin", "disposition", "note")
ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*$")
SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")

PAGES_DIR = "web/pages"
RAIL_TEMPLATES = (
    "web/src/chrome/AppRail.tsx",
    "web/src/chrome/RailAccount.tsx",
    "web/src/chrome/RailCards.tsx",
    "web/src/chrome/RailFooter.tsx",
    "web/src/chrome/AdminRailNav.tsx",
    "web/src/chrome/history/RailAgents.tsx",
    "web/src/chrome/history/RailHistory.tsx",
    "app/web/templates/_app_rail_overlays.html",
)
CLI_MAIN = "cli/main.py"
CLI_COMMANDS = "cli/commands"
CLI_ROOT_VAR = "app"
NESTED_PREFIX = "<nested>"
SWITCHES_FILE = "app/switches.py"
DOC_GATES_FILE = "app/documentation.py"
DOC_GATES_NAME = "FEATURE_GATES"
USER_DOCS_DIR = "app/user_docs"
OPENAPI_SNAPSHOT = "tests/snapshots/openapi.json"
VOCABULARY_FILE = "clients/shared/vocabulary.json"
VOCABULARY_PATH_PREFIX = "paths."
FRAGMENTS_DIR = "changelog.d"
FRAGMENT_SKIP = frozenset({"changelog.d/README.md"})
PYPROJECT = "pyproject.toml"
DESKTOP_PREFIXES = ("clients/macos/", "clients/shared/")
SKIP_DIRS = frozenset({"node_modules", "__pycache__", ".venv", "dist", "build"})

ROUTE_FIELDS = (
    "spa",
    "chrome",
    "admin",
    "guard",
    "access",
    "public",
    "private",
    "redirect",
    "session_only",
    "title",
)
DESTINATION_KINDS = frozenset({"route", "rail", "vocabulary", "switch"})
CAPABILITY_KINDS = frozenset({"route", "rail", "switch", "cli", "openapi"})
ADMIN_PATH_PREFIXES = ("/admin", "/api/admin")
ADMIN_ROUTE_PREFIXES = ("admin", "_debug")
HTTP_METHODS = ("get", "put", "post", "delete", "patch", "head", "options", "trace")
OPERATION_FIELDS = ("parameters", "requestBody", "responses", "security", "deprecated")
SCHEMA_NOISE = frozenset({"description", "summary", "title", "example", "examples", "externalDocs", "tags"})
PROPERTY_MAPS = frozenset({"properties", "patternProperties"})
SCHEMA_REF_PREFIX = "#/components/schemas/"
INTERNAL_GROUP = "Internal"
BLOB_CACHE_LIMIT = 1 << 20

MERGE_PR = re.compile(r"Merge pull request #(\d+)")
SQUASH_PR = re.compile(r"\(#(\d+)\)\s*$")
SPA_IMPORT = re.compile(r"""(?:from|import)\s+['"](\.{1,2}/[^'"]+)['"]""")
SPA_FEATURES_DIR = "web/src/features"
RAIL_ID = re.compile(r'\bid="([A-Za-z][\w-]*)"')
RAIL_HREF = re.compile(r'\bhref="(/[^"{}\s]*)"')
RAIL_HREF_ANY = re.compile(r'\bhref="([^"]*)"')
RAIL_TOKEN = re.compile(
    r"\{%-?\s*(?P<statement>(?:if|elif|else|endif)\b.*?)-?%\}"
    r"|<(?P<tag>a|button|section)\b(?P<attrs>(?:\{%.*?%\}|\{\{.*?\}\}|[^>])*)>",
    re.DOTALL,
)
JSX_ROW_START = re.compile(r"<(?P<tag>[A-Z][\w.]*)\b")
JSX_LABEL = re.compile(r'\blabel=(?:"([^"]*)"|\{)')
JSX_GATE = re.compile(r"(?:^|[=({:]|return)\s*(?P<gate>[^=\n]*?\S)\s*(?:\?|&&)\s*\(?\s*$")
JINJA_BLOCK = re.compile(r"\{%.*?%\}|\{#.*?#\}", re.DOTALL)
RAIL_TAG = re.compile(r"<[^>]*>")
RAIL_LABEL_LIMIT = 120
VERSION_LINE = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)
FRAGMENT_HEADING = re.compile(r"^###\s+(\S.*?)\s*$")
FRAGMENT_BULLET = re.compile(r"^[-*]\s+(.*)$")
REMOTE_URL = re.compile(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$")

EXIT_OK = 0
EXIT_INVALID = 1
EXIT_LEDGER = 2
EXIT_HISTORY = 3
EXIT_COLLECTOR = 4

NEEDS_REVIEW = "needs_review"
UNMAPPED = "unmapped"
IGNORED = "ignored"
STATUS_ORDER = (NEEDS_REVIEW, UNMAPPED, IGNORED)
DETAIL_LIMIT = 12
TEXT_LIMIT = 240


class GitError(Exception):
    pass


class LedgerError(Exception):
    pass


COLLECTOR_ERRORS = (GitError, OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError)


class Git:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._batch: subprocess.Popen[bytes] | None = None
        self._texts: dict[str, str] = {}
        self._listings: dict[tuple[str, str], dict[str, str]] = {}

    def run(self, *args: str, stdin: str | None = None) -> str:
        proc = subprocess.run(
            ["git", "-C", str(self.root), *args],
            capture_output=True,
            text=True,
            input=stdin,
            check=False,
        )
        if proc.returncode != 0:
            raise GitError(f"git {' '.join(args)}: {proc.stderr.strip() or f'exit {proc.returncode}'}")
        return proc.stdout

    def succeeds(self, *args: str) -> bool:
        try:
            self.run(*args)
        except GitError:
            return False
        return True

    def text(self, sha: str) -> str:
        cached = self._texts.get(sha)
        if cached is not None:
            return cached
        if self._batch is None:
            self._batch = subprocess.Popen(
                ["git", "-C", str(self.root), "cat-file", "--batch"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            )
        assert self._batch.stdin is not None and self._batch.stdout is not None
        self._batch.stdin.write(f"{sha}\n".encode())
        self._batch.stdin.flush()
        header = self._batch.stdout.readline().decode().split()
        if len(header) < 3 or header[1] == "missing":
            raise GitError(f"object {sha} is missing from the repository")
        size = int(header[2])
        data = self._batch.stdout.read(size)
        self._batch.stdout.read(1)
        value = data.decode("utf-8", errors="replace")
        if size <= BLOB_CACHE_LIMIT:
            self._texts[sha] = value
        return value

    def listing(self, rev: str, prefix: str) -> dict[str, str]:
        key = (rev, prefix)
        if key not in self._listings:
            entries: dict[str, str] = {}
            for record in self.run("ls-tree", "-r", "-z", rev, "--", prefix).split("\0"):
                if not record:
                    continue
                meta, _, path = record.partition("\t")
                parts = meta.split()
                if len(parts) == 3 and parts[1] == "blob":
                    entries[path] = parts[2]
            self._listings[key] = entries
        return self._listings[key]

    def close(self) -> None:
        if self._batch is not None:
            if self._batch.stdin is not None:
                self._batch.stdin.close()
            self._batch.wait()
            self._batch = None


class Tree:
    def files(self, prefix: str) -> dict[str, str]:
        raise NotImplementedError

    def key(self, path: str) -> str | None:
        return None

    def read(self, path: str) -> str | None:
        raise NotImplementedError


class GitTree(Tree):
    def __init__(self, git: Git, rev: str) -> None:
        self.git = git
        self.rev = rev

    def files(self, prefix: str) -> dict[str, str]:
        return self.git.listing(self.rev, prefix)

    def key(self, path: str) -> str | None:
        return self.git.listing(self.rev, path).get(path)

    def read(self, path: str) -> str | None:
        sha = self.key(path)
        return None if sha is None else self.git.text(sha)


class WorkTree(Tree):
    def __init__(self, root: Path) -> None:
        self.root = root

    def files(self, prefix: str) -> dict[str, str]:
        base = self.root / prefix
        if base.is_file():
            return {prefix: prefix}
        found: dict[str, str] = {}
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for name in sorted(filenames):
                rel = (Path(dirpath) / name).relative_to(self.root).as_posix()
                found[rel] = rel
        return found

    def read(self, path: str) -> str | None:
        target = self.root / path
        if not target.is_file():
            return None
        return target.read_text(encoding="utf-8", errors="replace")


class Memo:
    def __init__(self) -> None:
        self._values: dict[tuple[str, Any], Any] = {}

    def get(self, kind: str, key: Any, compute: Callable[[], Any]) -> Any:
        if key is None:
            return compute()
        slot = (kind, key)
        if slot not in self._values:
            self._values[slot] = compute()
        return self._values[slot]


def const_str(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def keyword(call: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def call_name(func: ast.AST) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def module_file(module: str, paths: set[str]) -> str | None:
    base = module.replace(".", "/")
    for candidate in (f"{base}.py", f"{base}/__init__.py"):
        if candidate in paths:
            return candidate
    return None


def parse_python(text: str | None) -> ast.Module | None:
    if text is None:
        return None
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError):
        return None


def cli_option_flags(func: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    args = func.args
    positional = [*args.posonlyargs, *args.args]
    pairs: list[tuple[ast.arg, ast.expr | None]] = [(arg, None) for arg in positional]
    for offset, given in enumerate(args.defaults):
        index = len(positional) - len(args.defaults) + offset
        pairs[index] = (positional[index], given)
    pairs += list(zip(args.kwonlyargs, args.kw_defaults, strict=True))
    flags: set[str] = set()
    for arg, value in pairs:
        call = option_call(value, arg.annotation)
        if call is None:
            continue
        literal = [s for s in (const_str(a) for a in call.args) if s and s.startswith("-")]
        long_flags = {part for s in literal for part in s.split("/") if part.startswith("--")}
        flags |= long_flags or {"--" + arg.arg.replace("_", "-")}
    return flags


def option_call(value: ast.expr | None, annotation: ast.expr | None) -> ast.Call | None:
    if isinstance(value, ast.Call) and call_name(value.func) == "Option":
        return value
    if isinstance(annotation, ast.Subscript) and call_name(annotation.value) == "Annotated":
        inner = annotation.slice
        elements = inner.elts if isinstance(inner, ast.Tuple) else [inner]
        return next((e for e in elements if isinstance(e, ast.Call) and call_name(e.func) == "Option"), None)
    return None


Ref = tuple[str, str]


@dataclass(frozen=True)
class ModuleSummary:
    imports: dict[str, tuple[str, str]]
    flags: dict[str, tuple[str, ...]]
    groups: tuple[tuple[str, str, str], ...]
    commands: tuple[tuple[str, str | None, str], ...]


def command_name(call: ast.Call, fallback: str) -> str:
    return (const_str(call.args[0]) if call.args else None) or const_str(keyword(call, "name")) or fallback


def decorated_commands(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[tuple[str, str]]:
    found = []
    for decorator in node.decorator_list:
        if not (
            isinstance(decorator, ast.Call)
            and isinstance(decorator.func, ast.Attribute)
            and isinstance(decorator.func.value, ast.Name)
        ):
            continue
        if decorator.func.attr == "command":
            found.append((decorator.func.value.id, command_name(decorator, node.name.replace("_", "-"))))
        elif decorator.func.attr == "callback":
            found.append((decorator.func.value.id, ""))
    return found


def summarize_module(tree: ast.Module) -> ModuleSummary:
    imports: dict[str, tuple[str, str]] = {}
    flags: dict[str, tuple[str, ...]] = {}
    groups: list[tuple[str, str, str]] = []
    commands: list[tuple[str, str | None, str]] = []
    for statement in tree.body:
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            flags[statement.name] = tuple(sorted(cli_option_flags(statement)))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level and (node.module or "").startswith("cli."):
            for alias in node.names:
                imports[alias.asname or alias.name] = (node.module or "", alias.name)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            for owner, label in decorated_commands(node):
                local = node.name if node in tree.body else NESTED_PREFIX + node.name
                flags.setdefault(local, tuple(sorted(cli_option_flags(node))))
                commands.append((owner, label, local))
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Name):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "add_typer" and isinstance(func.value, ast.Name):
                group = const_str(keyword(node, "name"))
                if group:
                    groups.append((func.value.id, node.args[0].id, group))
            elif (
                isinstance(func, ast.Call)
                and isinstance(func.func, ast.Attribute)
                and func.func.attr == "command"
                and isinstance(func.func.value, ast.Name)
            ):
                handler = node.args[0].id
                explicit = (const_str(func.args[0]) if func.args else None) or const_str(keyword(func, "name"))
                commands.append((func.func.value.id, explicit, handler))
    return ModuleSummary(imports, flags, tuple(groups), tuple(commands))


def resolve_cli(summaries: dict[str, ModuleSummary]) -> dict[str, tuple[str, ...]]:
    paths = set(summaries)
    imports: dict[str, dict[str, Ref]] = {}
    for path, summary in summaries.items():
        table: dict[str, Ref] = {}
        for local, (module, name) in summary.imports.items():
            found = module_file(module, paths)
            if found is not None:
                table[local] = (found, name)
        imports[path] = table

    def ref(path: str, name: str) -> Ref:
        current: Ref = (path, name)
        seen: set[Ref] = set()
        while current not in seen:
            seen.add(current)
            following = imports.get(current[0], {}).get(current[1])
            if following is None:
                break
            current = following
        return current

    groups = [(ref(p, a), ref(p, b), g) for p, s in summaries.items() for a, b, g in s.groups]
    commands: list[tuple[Ref, str, tuple[str, ...]]] = []
    for path, summary in summaries.items():
        for owner, label, handler in summary.commands:
            target = (path, handler) if handler.startswith(NESTED_PREFIX) else ref(path, handler)
            name = target[1].replace("_", "-") if label is None else label
            flags = summaries[target[0]].flags.get(target[1], ()) if target[0] in summaries else ()
            commands.append((ref(path, owner), name, flags))

    prefixes: dict[Ref, set[str]] = {(CLI_MAIN, CLI_ROOT_VAR): {""}}
    grew = True
    while grew:
        grew = False
        for parent, child, group in groups:
            for prefix in sorted(prefixes.get(parent, set())):
                full = f"{prefix} {group}".strip()
                if full not in prefixes.setdefault(child, set()) and len(full.split()) <= 8:
                    prefixes[child].add(full)
                    grew = True
    inventory: dict[str, set[str]] = {}
    for parent, label, flags in commands:
        for prefix in prefixes.get(parent, set()):
            full = f"{prefix} {label}".strip()
            if full:
                inventory.setdefault(full, set()).update(flags)
    return {command: tuple(sorted(flags)) for command, flags in sorted(inventory.items())}


def summary_for(tree: Tree, path: str) -> Callable[[], ModuleSummary | None]:
    def compute() -> ModuleSummary | None:
        parsed = parse_python(tree.read(path))
        return None if parsed is None else summarize_module(parsed)

    return compute


def cli_inventory(tree: Tree, memo: Memo) -> dict[str, tuple[str, ...]]:
    files = {**tree.files(CLI_MAIN), **tree.files(CLI_COMMANDS)}
    files = {p: k for p, k in files.items() if p.endswith(".py")}
    cached = isinstance(tree, GitTree)

    def compute() -> dict[str, tuple[str, ...]]:
        summaries: dict[str, ModuleSummary] = {}
        for path, key in files.items():
            summary = memo.get("cli-module", key if cached else None, summary_for(tree, path))
            if summary is not None:
                summaries[path] = summary
        return resolve_cli(summaries)

    return memo.get("cli", tuple(sorted(files.items())) if cached else None, compute)


def switch_inventory(text: str | None) -> dict[str, dict[str, str]]:
    tree = parse_python(text)
    if tree is None:
        return {}
    found: dict[str, dict[str, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and call_name(node.func) == "Switch":
            name = const_str(keyword(node, "name"))
            if name is None:
                continue
            default = keyword(node, "default")
            found[name] = {
                "default": ast.unparse(default) if default is not None else "",
                "category": const_str(keyword(node, "category")) or "",
            }
    return found


def gate_inventory(text: str | None) -> set[str]:
    tree = parse_python(text)
    if tree is None:
        return set()
    for node in tree.body:
        target: ast.expr | None = None
        if isinstance(node, ast.AnnAssign):
            target = node.target
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        value = getattr(node, "value", None)
        if isinstance(target, ast.Name) and target.id == DOC_GATES_NAME and isinstance(value, ast.Dict):
            return {k for k in (const_str(key) for key in value.keys) if k}
    return set()


def front_matter(text: str | None) -> dict[str, str]:
    if not text or not text.startswith("---"):
        return {}
    meta: dict[str, str] = {}
    for line in text.splitlines()[1:]:
        if line.strip() == "---":
            break
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.split(" #", 1)[0].strip()
    return meta


def doc_slug(path: str) -> str | None:
    if not path.startswith(USER_DOCS_DIR + "/") or not path.endswith(".md"):
        return None
    rest = path[len(USER_DOCS_DIR) + 1 :]
    return None if "/" in rest else rest[:-3]


def route_name(path: str) -> str | None:
    if not path.startswith(PAGES_DIR + "/") or not path.endswith(".json"):
        return None
    rest = path[len(PAGES_DIR) + 1 :]
    return None if "/" in rest else rest[:-5]


def load_json(text: str | None) -> Any:
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def route_projection(record: Any) -> dict[str, Any] | None:
    if not isinstance(record, dict):
        return None
    route: dict[str, Any] = record["route"] if isinstance(record.get("route"), dict) else {}
    projection: dict[str, Any] = {"path": record.get("path")}
    for name in ROUTE_FIELDS:
        if name in route:
            projection[name] = route[name]
    return projection


def route_key(path: str) -> str:
    segments = [
        "{}" if segment.startswith(("{", "$")) else segment for segment in path.strip("/").split("/") if segment
    ]
    return "/" + "/".join(segments)


def feature_folders(route_file: str, text: str | None) -> set[str]:
    folders: set[str] = set()
    for spec in SPA_IMPORT.findall(text or ""):
        resolved = posixpath.normpath(posixpath.join(posixpath.dirname(route_file), spec))
        parts = resolved.split("/")
        if resolved.startswith(SPA_FEATURES_DIR + "/") and len(parts) > 4:
            folders.add("/".join(parts[:4]) + "/")
    return folders


def spa_implementation(tree: Tree) -> dict[str, list[str]]:
    found: dict[str, set[str]] = {}
    for rel in tree.files(SPA_ROUTES_DIR):
        route = spa_route_path(rel[len(SPA_ROUTES_DIR) + 1 :])
        if route is None:
            continue
        found.setdefault(route, set()).update({rel, *feature_folders(rel, tree.read(rel))})
    return {route: sorted(paths) for route, paths in found.items()}


def implementation_paths(records: dict[str, Any], tree: Tree) -> dict[str, list[str]]:
    spa = spa_implementation(tree)
    paths: dict[str, list[str]] = {}
    for name, record in records.items():
        route_path = record.get("path") if isinstance(record, dict) else None
        discovered = spa.get(route_key(route_path), []) if isinstance(route_path, str) else []
        paths[name] = sorted(set(discovered))
    return paths


def is_admin_route(name: str, projection: dict[str, Any] | None) -> bool:
    if name.startswith(ADMIN_ROUTE_PREFIXES):
        return True
    if not projection:
        return False
    return projection.get("admin") is True or str(projection.get("path") or "").startswith(ADMIN_PATH_PREFIXES)


def rail_anchors(text: str | None) -> set[str]:
    if not text:
        return set()
    return set(RAIL_ID.findall(text)) | set(RAIL_HREF.findall(text))


def plain_text(fragment: str) -> str:
    text = RAIL_TAG.sub(" ", JINJA_BLOCK.sub(" ", fragment))
    return " ".join(text.split())[:RAIL_LABEL_LIMIT]


def rail_rows(text: str | None) -> dict[str, tuple[str, ...]]:
    if not text:
        return {}
    gates: list[str] = []
    rows: dict[str, set[str]] = {}
    for token in RAIL_TOKEN.finditer(text):
        statement = token.group("statement")
        if statement is not None:
            word, _, condition = statement.strip().partition(" ")
            if word == "if":
                gates.append(condition.strip())
            elif word in ("elif", "else") and gates:
                gates[-1] = f"not ({gates[-1]})" + (f" and {condition.strip()}" if word == "elif" else "")
            elif word == "endif" and gates:
                gates.pop()
            continue
        attributes = token.group("attrs")
        ident = RAIL_ID.search(attributes)
        href = RAIL_HREF_ANY.search(attributes)
        anchor = ident.group(1) if ident else href.group(1) if href and href.group(1).startswith("/") else None
        if anchor is None:
            continue
        close = text.find(f"</{token.group('tag')}>", token.end())
        label = plain_text(text[token.end() : close if close != -1 else token.end()])
        destination = href.group(1) if href else ""
        rows.setdefault(anchor, set()).add(f"href={destination}; label={label}; gate={' and '.join(gates) or '-'}")
    for anchor, row in jsx_rail_rows(text):
        rows.setdefault(anchor, set()).add(row)
    return {anchor: tuple(sorted(values)) for anchor, values in rows.items()}


def jsx_balanced_end(text: str, start: int, opener: str, closer: str) -> int:
    depth, quote, i = 0, "", start
    while i < len(text):
        char = text[i]
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'`":
            quote = char
        elif char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


def jsx_opening_tag_end(text: str, start: int) -> int:
    i = start
    while i < len(text):
        char = text[i]
        if char == "{":
            i = jsx_balanced_end(text, i, "{", "}")
        elif char == '"':
            close = text.find('"', i + 1)
            i = close if close != -1 else len(text)
        elif char == ">":
            return i
        i += 1
    return len(text)


def jsx_gate(text: str, start: int) -> str:
    line = text[text.rfind("\n", 0, start) + 1 : start]
    if not line.strip():
        previous = text.rfind("\n", 0, max(text.rfind("\n", 0, start), 0))
        line = text[previous + 1 : text.rfind("\n", 0, start)]
    match = JSX_GATE.search(line)
    return " ".join(match.group("gate").lstrip("{( ").split()) if match else "-"


def jsx_child_text(text: str, start: int) -> str:
    parts: list[str] = []
    depth, i = 0, start
    while i < len(text):
        char = text[i]
        if char == "{":
            i = jsx_balanced_end(text, i, "{", "}")
        elif char == "<" and text.startswith("</", i):
            if depth == 0:
                break
            depth -= 1
            close = text.find(">", i)
            i = close if close != -1 else len(text)
        elif char == "<":
            i = jsx_opening_tag_end(text, i + 1)
            depth += 0 if text[i - 1 : i] == "/" else 1
        else:
            parts.append(char)
            i += 1
            continue
        parts.append(" ")
        i += 1
    return " ".join("".join(parts).split())


def jsx_rail_rows(text: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for start in JSX_ROW_START.finditer(text):
        tag_end = jsx_opening_tag_end(text, start.end())
        attributes = text[start.end() : tag_end]
        ident = RAIL_ID.search(attributes)
        href = RAIL_HREF_ANY.search(attributes)
        anchor = ident.group(1) if ident else href.group(1) if href and href.group(1).startswith("/") else None
        if anchor is None:
            continue
        label_match = JSX_LABEL.search(attributes)
        if label_match is None:
            label = "" if attributes.rstrip().endswith("/") else jsx_child_text(text, tag_end + 1)
        elif label_match.group(1) is not None:
            label = label_match.group(1)
        else:
            brace = label_match.end() - 1
            label = " ".join(attributes[brace : jsx_balanced_end(attributes, brace, "{", "}") + 1].split())
        destination = href.group(1) if href else ""
        row = f"href={destination}; label={label[:RAIL_LABEL_LIMIT]}; gate={jsx_gate(text, start.start())}"
        found.append((anchor, row))
    return found


def strip_schema(node: Any, in_properties: bool = False) -> Any:
    if isinstance(node, dict):
        return {
            k: strip_schema(v, not in_properties and k in PROPERTY_MAPS)
            for k, v in node.items()
            if in_properties or (k not in SCHEMA_NOISE and not k.startswith("x-"))
        }
    if isinstance(node, list):
        return [strip_schema(v) for v in node]
    return node


def schema_refs(node: Any) -> set[str]:
    found: set[str] = set()
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            ref = item.get("$ref")
            if isinstance(ref, str) and ref.startswith(SCHEMA_REF_PREFIX):
                found.add(ref[len(SCHEMA_REF_PREFIX) :])
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return found


def openapi_operations(text: str | None) -> dict[str, dict[str, str]]:
    doc = load_json(text)
    if not isinstance(doc, dict):
        return {}
    schemas = (doc.get("components") or {}).get("schemas") or {}
    normalized: dict[str, str] = {}
    direct: dict[str, set[str]] = {}

    def norm(name: str) -> str:
        if name not in normalized:
            normalized[name] = json.dumps(strip_schema(schemas.get(name)), sort_keys=True)
            direct[name] = schema_refs(schemas.get(name))
        return normalized[name]

    def closure(roots: set[str]) -> list[str]:
        seen: set[str] = set()
        stack = list(roots)
        while stack:
            name = stack.pop()
            if name in seen:
                continue
            seen.add(name)
            norm(name)
            stack.extend(direct[name] - seen)
        return sorted(seen)

    operations: dict[str, dict[str, str]] = {}
    for path, item in (doc.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        shared = item.get("parameters") or []
        for method in HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            core = strip_schema({k: op[k] for k in OPERATION_FIELDS if k in op})
            core["path_parameters"] = strip_schema(shared)
            deps = closure(schema_refs(core))
            digest = hashlib.sha256(
                json.dumps({"op": core, "schemas": [normalized[d] for d in deps]}, sort_keys=True).encode()
            ).hexdigest()
            operations[f"{method.upper()} {path}"] = {
                "operation_id": str(op.get("operationId") or ""),
                "digest": digest,
            }
    return operations


def vocabulary_inventory(text: str | None, *, desktop_only: bool = True) -> dict[str, str]:
    doc = load_json(text)
    if not isinstance(doc, dict):
        return {}
    entries: dict[str, str] = {}
    for section in ("keys", "desktop_only") if desktop_only else ("keys",):
        for key, value in (doc.get(section) or {}).items():
            entries[key] = json.dumps(value, sort_keys=True)
    for key, value in (doc.get("paths") or {}).items():
        entries[VOCABULARY_PATH_PREFIX + key] = json.dumps(value, sort_keys=True)
    return entries


def fragment_bullets(text: str | None) -> list[tuple[str, str]]:
    if not text:
        return []
    bullets: list[tuple[str, str]] = []
    group = ""
    current: list[str] | None = None
    for line in text.splitlines():
        heading = FRAGMENT_HEADING.match(line)
        bullet = FRAGMENT_BULLET.match(line)
        if heading:
            group = heading.group(1)
            current = None
        elif bullet:
            current = [bullet.group(1).strip()]
            bullets.append((group, ""))
        elif current is not None and line.strip():
            current.append(line.strip())
        else:
            current = None
        if current is not None:
            bullets[-1] = (group, " ".join(current))
    return bullets


@dataclass
class Inventory:
    routes: set[str]
    route_heads: dict[str, list[str]]
    rail: set[str]
    cli: dict[str, tuple[str, ...]]
    switches: set[str]
    docs: set[str]
    operations: dict[str, str]
    operation_ids: set[str]
    vocabulary: set[str]
    tree: Tree


def build_inventory(tree: Tree, memo: Memo) -> Inventory:
    records = {name: load_json(tree.read(path)) for path in tree.files(PAGES_DIR) if (name := route_name(path))}
    operations = memo.get(
        "openapi", tree.key(OPENAPI_SNAPSHOT), lambda: openapi_operations(tree.read(OPENAPI_SNAPSHOT))
    )
    return Inventory(
        routes=set(records),
        route_heads=implementation_paths(records, tree),
        rail=rail_anchors(_rail_source(tree)),
        cli=cli_inventory(tree, memo),
        switches=set(switch_inventory(tree.read(SWITCHES_FILE))) | gate_inventory(tree.read(DOC_GATES_FILE)),
        docs={slug for path in tree.files(USER_DOCS_DIR) if (slug := doc_slug(path))},
        operations={key: value["operation_id"] for key, value in operations.items()},
        operation_ids={value["operation_id"] for value in operations.values() if value["operation_id"]},
        vocabulary=set(vocabulary_inventory(tree.read(VOCABULARY_FILE))),
        tree=tree,
    )


def split_cli_ref(ref: str) -> tuple[str, list[str]]:
    words = ref.split()
    return " ".join(w for w in words if not w.startswith("-")), [w for w in words if w.startswith("--")]


def path_entry_matches(entry: str, path: str) -> bool:
    if any(ch in entry for ch in "*?["):
        return fnmatch.fnmatchcase(path, entry)
    if entry.endswith("/"):
        return path.startswith(entry)
    return path == entry


def openapi_entry_matches(entry: str, operation: str, operation_id: str) -> bool:
    if entry.endswith("*"):
        stem = entry[:-1]
        return operation.startswith(stem) or operation.split(" ", 1)[-1].startswith(stem)
    return entry in (operation, operation_id)


def vocabulary_entry_matches(entry: str, key: str) -> bool:
    if entry.endswith("*"):
        return key.startswith(entry[:-1])
    return key.startswith(entry) if entry.endswith(".") else key == entry


def reference_resolves(kind: str, ref: str, inventory: Inventory) -> bool:
    if kind == "routes":
        return ref in inventory.routes
    if kind == "rail":
        return ref in inventory.rail
    if kind == "cli":
        command, flags = split_cli_ref(ref)
        if command in inventory.cli:
            return all(flag in inventory.cli[command] for flag in flags)
        return not flags and any(c.startswith(command + " ") for c in inventory.cli)
    if kind == "switches":
        return ref in inventory.switches
    if kind == "docs":
        return ref in inventory.docs
    if kind == "openapi":
        return any(openapi_entry_matches(ref, op, op_id) for op, op_id in inventory.operations.items())
    if kind == "paths":
        if any(ch in ref for ch in "*?["):
            top = re.split(r"[*?\[]", ref, maxsplit=1)[0].rsplit("/", 1)[0]
            return any(fnmatch.fnmatchcase(p, ref) for p in inventory.tree.files(top or "."))
        return bool(inventory.tree.files(ref.rstrip("/")))
    if kind == "vocabulary":
        return any(vocabulary_entry_matches(ref, key) for key in inventory.vocabulary)
    return True


def load_ledger(text: str) -> dict[str, Any]:
    try:
        ledger = json.loads(text)
    except ValueError as exc:
        raise LedgerError(f"{LEDGER_PATH} is not valid JSON: {exc}") from exc
    if not isinstance(ledger, dict):
        raise LedgerError(f"{LEDGER_PATH} must hold a JSON object")
    return ledger


def source_errors(owner: str, label: str, sources: Any) -> list[str]:
    if not isinstance(sources, dict):
        return [f"{owner}: {label} must be an object keyed by {', '.join(SOURCE_KINDS)}"]
    errors = [f"{owner}: {label} has unknown kind '{k}'" for k in sources if k not in SOURCE_KINDS]
    for kind, refs in sources.items():
        if not isinstance(refs, list) or not all(isinstance(r, str) and r.strip() for r in refs):
            errors.append(f"{owner}: {label}.{kind} must be a list of non-empty strings")
        elif len(set(refs)) != len(refs):
            errors.append(f"{owner}: {label}.{kind} repeats an entry")
    return errors


def structural_errors(ledger: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for key in LEDGER_REQUIRED:
        if key not in ledger:
            errors.append(f"ledger: missing '{key}'")
    for key in ledger:
        if key not in LEDGER_REQUIRED + LEDGER_OPTIONAL:
            errors.append(f"ledger: unknown key '{key}'")
    if ledger.get("version") != SCHEMA_VERSION:
        errors.append(f"ledger: version must be {SCHEMA_VERSION}")
    if not SHA_PATTERN.match(str(ledger.get("reviewed_through_sha", ""))):
        errors.append("ledger: reviewed_through_sha must be a full 40-character commit SHA")
    features = ledger.get("features")
    gaps = ledger.get("gaps")
    if not isinstance(features, list):
        return [*errors, "ledger: features must be a list"]
    if not isinstance(gaps, list):
        return [*errors, "ledger: gaps must be a list"]
    seen: set[str] = set()
    for index, feature in enumerate(features):
        owner = f"features[{index}]"
        if not isinstance(feature, dict):
            errors.append(f"{owner}: must be an object")
            continue
        fid = feature.get("id")
        owner = f"feature {fid}" if isinstance(fid, str) else owner
        errors += [f"{owner}: missing '{k}'" for k in FEATURE_REQUIRED if k not in feature]
        errors += [f"{owner}: unknown key '{k}'" for k in feature if k not in FEATURE_REQUIRED + FEATURE_OPTIONAL]
        if not isinstance(fid, str) or not ID_PATTERN.match(fid):
            errors.append(f"{owner}: id must match {ID_PATTERN.pattern}")
        elif fid in seen:
            errors.append(f"{owner}: duplicate id")
        else:
            seen.add(fid)
        if feature.get("current") not in CURRENT_STATES:
            errors.append(f"{owner}: current must be one of {', '.join(CURRENT_STATES)}")
        if feature.get("intent") not in INTENTS:
            errors.append(f"{owner}: intent must be one of {', '.join(INTENTS)}")
        for text_key in ("title", "evidence"):
            if not isinstance(feature.get(text_key), str) or not feature.get(text_key, "").strip():
                errors.append(f"{owner}: {text_key} must be a non-empty string")
        if "note" in feature and not isinstance(feature["note"], str):
            errors.append(f"{owner}: note must be a string")
        errors += source_errors(owner, "sources", feature.get("sources"))
        if isinstance(feature.get("sources"), dict) and not any(feature["sources"].values()):
            errors.append(f"{owner}: sources must name at least one reference")
        if "retired_sources" in feature:
            errors += source_errors(owner, "retired_sources", feature["retired_sources"])
    gap_ids: set[str] = set()
    for index, gap in enumerate(gaps):
        owner = f"gaps[{index}]"
        if not isinstance(gap, dict):
            errors.append(f"{owner}: must be an object")
            continue
        gid = gap.get("id")
        owner = f"gap {gid}" if isinstance(gid, str) else owner
        errors += [f"{owner}: missing '{k}'" for k in GAP_REQUIRED if k not in gap]
        errors += [f"{owner}: unknown key '{k}'" for k in gap if k not in GAP_REQUIRED]
        if not isinstance(gid, str) or not ID_PATTERN.match(gid):
            errors.append(f"{owner}: id must match {ID_PATTERN.pattern}")
        elif gid in gap_ids:
            errors.append(f"{owner}: duplicate id")
        else:
            gap_ids.add(gid)
        if gap.get("feature") not in seen:
            errors.append(f"{owner}: feature '{gap.get('feature')}' is not a ledger feature")
        if gap.get("disposition") not in DISPOSITIONS:
            errors.append(f"{owner}: disposition must be one of {', '.join(DISPOSITIONS)}")
        for text_key in ("origin", "note"):
            if not isinstance(gap.get(text_key), str) or not gap.get(text_key, "").strip():
                errors.append(f"{owner}: {text_key} must be a non-empty string")
    if errors:
        return errors
    with_gap = {gap["feature"] for gap in gaps}
    for feature in features:
        differs = feature["intent"] != "out_of_scope" and feature["current"] != feature["intent"]
        if differs and feature["id"] not in with_gap:
            errors.append(
                f"feature {feature['id']}: current is {feature['current']} but intent is "
                f"{feature['intent']}, and no gap records the difference"
            )
        if not differs and feature["id"] in with_gap:
            errors.append(
                f"feature {feature['id']}: a gap is still listed although current matches intent "
                f"({feature['current']}); remove the resolved gap"
            )
    return errors


def implementation_of(feature: dict[str, Any], inventory: Inventory) -> list[str]:
    explicit = [p for p in feature["sources"].get("paths", []) if reference_resolves("paths", p, inventory)]
    discovered = [p for route in feature["sources"].get("routes", []) for p in inventory.route_heads.get(route, [])]
    return sorted({*explicit, *discovered})


def reference_problems(ledger: dict[str, Any], inventory: Inventory) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    for feature in ledger["features"]:
        tracked = feature["intent"] != "out_of_scope" and feature["current"] != "missing"
        if tracked and not implementation_of(feature, inventory):
            problems.append(
                {
                    "feature": feature["id"],
                    "kind": "paths",
                    "ref": "(none)",
                    "problem": "has no implementation path; add sources.paths or a route whose page is discoverable",
                }
            )
        for kind, refs in feature["sources"].items():
            if kind in UNRESOLVED_KINDS:
                continue
            for ref in refs:
                if not reference_resolves(kind, ref, inventory):
                    problems.append(
                        {
                            "feature": feature["id"],
                            "kind": kind,
                            "ref": ref,
                            "problem": "no longer exists; replace it or move it to retired_sources",
                        }
                    )
        for kind, refs in (feature.get("retired_sources") or {}).items():
            if kind in UNRESOLVED_KINDS:
                continue
            for ref in refs:
                if reference_resolves(kind, ref, inventory):
                    problems.append(
                        {
                            "feature": feature["id"],
                            "kind": kind,
                            "ref": ref,
                            "problem": "is marked retired but still exists; move it back to sources",
                        }
                    )
    return problems


def render_problem(problem: dict[str, str]) -> str:
    return f"feature {problem['feature']}: {problem['kind']} '{problem['ref']}' {problem['problem']}"


def ledger_problems(root: Path = REPO_ROOT) -> tuple[list[str], list[str]] | None:
    tree = WorkTree(root)
    text = tree.read(LEDGER_PATH)
    if text is None:
        return None
    try:
        ledger = load_ledger(text)
    except LedgerError as exc:
        return [str(exc)], []
    errors = structural_errors(ledger)
    if errors:
        return errors, []
    inventory = build_inventory(tree, Memo())
    return [], [render_problem(p) for p in reference_problems(ledger, inventory)]


@dataclass
class Candidate:
    kind: str
    ref: str
    change: str
    detail: str = ""
    user_facing: bool = False
    group: str = ""
    extra: dict[str, str] = field(default_factory=dict)
    features: list[str] = field(default_factory=list)


@dataclass
class CommitReport:
    sha: str
    date: str
    subject: str
    pr: str | None
    release: str | None
    queues: list[str]
    features: list[str]
    review_features: list[str]
    candidates: list[Candidate]


class FeatureIndex:
    def __init__(self, ledger: dict[str, Any], heads: dict[str, list[str]]) -> None:
        self.features = {f["id"]: f for f in ledger["features"]}
        self.refs: dict[str, dict[str, list[str]]] = {}
        for fid, feature in self.features.items():
            merged: dict[str, list[str]] = {kind: [] for kind in SOURCE_KINDS}
            for block in (feature["sources"], feature.get("retired_sources") or {}):
                for kind, refs in block.items():
                    merged[kind] += refs
            for route in merged["routes"]:
                merged["paths"] += heads.get(route, [])
            self.refs[fid] = merged

    def match(self, candidate: Candidate) -> list[str]:
        return sorted(fid for fid, refs in self.refs.items() if self._matches(candidate, refs))

    def _matches(self, candidate: Candidate, refs: dict[str, list[str]]) -> bool:
        kind, ref, extra = candidate.kind, candidate.ref, candidate.extra
        if kind == "route":
            return ref in refs["routes"]
        if kind == "rail":
            return ref in refs["rail"]
        if kind == "cli":
            return any(ref == c or ref.startswith(c + " ") for c in (split_cli_ref(e)[0] for e in refs["cli"]))
        if kind == "openapi":
            ids = [extra.get("operation_id", ""), extra.get("previous_operation_id", "")]
            return any(openapi_entry_matches(e, ref, op_id) for e in refs["openapi"] for op_id in ids)
        if kind == "switch":
            return ref in refs["switches"]
        if kind == "docs":
            return ref in refs["docs"] or extra.get("requires", "") in refs["switches"]
        if kind == "vocabulary":
            return any(vocabulary_entry_matches(e, ref) for e in refs["vocabulary"])
        if kind == "path":
            return any(path_entry_matches(e, ref) for e in refs["paths"])
        if kind == "changelog":
            if candidate.group == INTERNAL_GROUP:
                return False
            return any(
                re.search(
                    rf"(?<![\w-]){re.escape(word)}(?![\w-])",
                    candidate.detail,
                    0 if word != word.lower() else re.IGNORECASE,
                )
                for word in refs["keywords"]
            )
        return False


@dataclass
class Change:
    status: str
    old: str | None
    new: str | None

    @property
    def paths(self) -> list[str]:
        return sorted({p for p in (self.old, self.new) if p})


def name_status(git: Git, parent: str, commit: str) -> list[Change]:
    tokens = git.run("diff", "--name-status", "-z", "-M", "--no-ext-diff", parent, commit).split("\0")
    changes: list[Change] = []
    index = 0
    while index < len(tokens) and tokens[index]:
        status = tokens[index]
        if status[0] in "RC":
            changes.append(Change(status[0], tokens[index + 1], tokens[index + 2]))
            index += 3
        else:
            path = tokens[index + 1]
            changes.append(Change(status[0], None if status[0] == "A" else path, None if status[0] == "D" else path))
            index += 2
    return changes


@dataclass
class CommitContext:
    git: Git
    memo: Memo
    before: GitTree
    after: GitTree
    changes: list[Change]

    def touched(self, predicate: Callable[[str], bool]) -> bool:
        return any(predicate(p) for c in self.changes for p in c.paths)


def collect_changelog(ctx: CommitContext) -> list[Candidate]:
    found: list[Candidate] = []
    for change in ctx.changes:
        path = change.new
        if path is None or not path.startswith(FRAGMENTS_DIR + "/") or path in FRAGMENT_SKIP:
            continue
        if not path.endswith(".md"):
            continue
        new = fragment_bullets(ctx.after.read(path))
        old = set(fragment_bullets(ctx.before.read(change.old))) if change.old else set()
        verb = "added" if change.status == "A" else "edited"
        for group, text in new:
            if (group, text) not in old:
                user_facing = group != INTERNAL_GROUP
                found.append(Candidate("changelog", path, verb, text, user_facing=user_facing, group=group))
    return found


def collect_docs(ctx: CommitContext) -> list[Candidate]:
    found: list[Candidate] = []
    for change in ctx.changes:
        for side in {change.old, change.new} - {None}:
            slug = doc_slug(side or "")
            if slug is None:
                continue
            if change.status in "RC" and side == change.old:
                verb = "removed"
            elif change.status in "RC":
                verb = "added"
            else:
                verb = {"A": "added", "D": "removed"}.get(change.status, "changed")
            tree = ctx.before if verb == "removed" else ctx.after
            meta = front_matter(tree.read(side or ""))
            details = [f"{k}: {meta[k]}" for k in ("title", "requires", "audience") if meta.get(k)]
            requires = {"requires": meta["requires"]} if meta.get("requires") else {}
            audience = meta.get("audience") != "admin"
            found.append(Candidate("docs", slug, verb, "; ".join(details), user_facing=audience, extra=requires))
    return found


def describe_route_change(before: dict[str, Any] | None, after: dict[str, Any] | None) -> str:
    if before is None:
        return f"path {after.get('path') if after else '?'}"
    if after is None:
        return f"was {before.get('path')}"
    keys = sorted(set(before) | set(after))
    return "; ".join(f"{k}: {before.get(k)!r} -> {after.get(k)!r}" for k in keys if before.get(k) != after.get(k))


def collect_routes(ctx: CommitContext) -> list[Candidate]:
    found: list[Candidate] = []
    names: dict[str, tuple[str | None, str | None]] = {}
    for change in ctx.changes:
        if change.old and (name := route_name(change.old)):
            names[name] = (change.old, names.get(name, (None, None))[1])
        if change.new and (name := route_name(change.new)):
            names[name] = (names.get(name, (None, None))[0], change.new)
    for name, (old, new) in sorted(names.items()):
        before = route_projection(load_json(ctx.before.read(old))) if old else None
        after = route_projection(load_json(ctx.after.read(new))) if new else None
        if before == after:
            continue
        verb = "added" if before is None else "removed" if after is None else "changed"
        admin = is_admin_route(name, after or before)
        found.append(Candidate("route", name, verb, describe_route_change(before, after), user_facing=not admin))
    return found


def rail_changes(before_text: str | None, after_text: str | None) -> list[Candidate]:
    before, after = rail_anchors(before_text), rail_anchors(after_text)
    found = [Candidate("rail", a, "added", user_facing="admin" not in a) for a in sorted(after - before)]
    found += [Candidate("rail", a, "removed") for a in sorted(before - after)]
    old_rows, new_rows = rail_rows(before_text), rail_rows(after_text)
    for anchor in sorted((before & after) & (set(old_rows) | set(new_rows))):
        old, new = old_rows.get(anchor, ()), new_rows.get(anchor, ())
        if old != new:
            detail = f"{' | '.join(old) or '(no row)'} -> {' | '.join(new) or '(no row)'}"
            found.append(Candidate("rail", anchor, "changed", detail, user_facing="admin" not in anchor))
    return found


def _rail_source(tree: Tree) -> str | None:
    parts = [text for text in (tree.read(path) for path in RAIL_TEMPLATES) if text is not None]
    return "\n".join(parts) if parts else None


def collect_rail(ctx: CommitContext) -> list[Candidate]:
    if not ctx.touched(lambda p: p in RAIL_TEMPLATES):
        return []
    return rail_changes(_rail_source(ctx.before), _rail_source(ctx.after))


def collect_cli(ctx: CommitContext) -> list[Candidate]:
    if not ctx.touched(lambda p: p.startswith("cli/") and p.endswith(".py")):
        return []
    before = cli_inventory(ctx.before, ctx.memo)
    after = cli_inventory(ctx.after, ctx.memo)
    found: list[Candidate] = []
    for command in sorted(set(before) | set(after)):
        if command not in before:
            found.append(Candidate("cli", command, "added", " ".join(after[command])))
        elif command not in after:
            found.append(Candidate("cli", command, "removed"))
        elif before[command] != after[command]:
            gained = sorted(set(after[command]) - set(before[command]))
            lost = sorted(set(before[command]) - set(after[command]))
            parts = [f"+{f}" for f in gained] + [f"-{f}" for f in lost]
            found.append(Candidate("cli", command, "options", " ".join(parts)))
    return found


def collect_openapi(ctx: CommitContext) -> list[Candidate]:
    if not ctx.touched(lambda p: p == OPENAPI_SNAPSHOT):
        return []
    before = ctx.memo.get(
        "openapi", ctx.before.key(OPENAPI_SNAPSHOT), lambda: openapi_operations(ctx.before.read(OPENAPI_SNAPSHOT))
    )
    after = ctx.memo.get(
        "openapi", ctx.after.key(OPENAPI_SNAPSHOT), lambda: openapi_operations(ctx.after.read(OPENAPI_SNAPSHOT))
    )
    return openapi_changes(before, after)


def openapi_changes(before: dict[str, dict[str, str]], after: dict[str, dict[str, str]]) -> list[Candidate]:
    found: list[Candidate] = []
    for op in sorted(set(before) | set(after)):
        old, new = before.get(op), after.get(op)
        if old and new and old == new:
            continue
        verb = "added" if old is None else "removed" if new is None else "changed"
        ids = {"operation_id": (new or old or {}).get("operation_id", "")}
        if old and new and old["operation_id"] != new["operation_id"]:
            ids["previous_operation_id"] = old["operation_id"]
        detail = f"operationId {ids['previous_operation_id']} -> {ids['operation_id']}" if len(ids) > 1 else ""
        found.append(Candidate("openapi", op, verb, detail, extra=ids))
    return found


def collect_switches(ctx: CommitContext) -> list[Candidate]:
    if not ctx.touched(lambda p: p == SWITCHES_FILE):
        return []
    before = switch_inventory(ctx.before.read(SWITCHES_FILE))
    after = switch_inventory(ctx.after.read(SWITCHES_FILE))
    found: list[Candidate] = []
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name), after.get(name)
        if old == new:
            continue
        product = (new or old or {}).get("category") == "product"
        if old is None and new is not None:
            found.append(Candidate("switch", name, "added", f"default {new['default']}", user_facing=product))
        elif new is None or old is None:
            found.append(Candidate("switch", name, "removed"))
        else:
            detail = "; ".join(f"{k}: {old[k]} -> {new[k]}" for k in sorted(new) if old.get(k) != new[k])
            found.append(Candidate("switch", name, "changed", detail, user_facing=product))
    return found


def collect_vocabulary(ctx: CommitContext) -> list[Candidate]:
    if not ctx.touched(lambda p: p == VOCABULARY_FILE):
        return []
    before = vocabulary_inventory(ctx.before.read(VOCABULARY_FILE), desktop_only=False)
    after = vocabulary_inventory(ctx.after.read(VOCABULARY_FILE), desktop_only=False)
    found: list[Candidate] = []
    for key in sorted(set(before) | set(after)):
        if before.get(key) == after.get(key):
            continue
        verb = "added" if key not in before else "removed" if key not in after else "changed"
        found.append(Candidate("vocabulary", key, verb, user_facing=True))
    return found


def collect_paths(ctx: CommitContext) -> list[Candidate]:
    found: list[Candidate] = []
    for change in ctx.changes:
        for path in change.paths:
            if not path.startswith(DESKTOP_PREFIXES):
                found.append(Candidate("path", path, change.status))
    return found


COLLECTORS: tuple[tuple[str, Callable[[CommitContext], list[Candidate]]], ...] = (
    ("changelog", collect_changelog),
    ("docs", collect_docs),
    ("routes", collect_routes),
    ("rail", collect_rail),
    ("cli", collect_cli),
    ("switches", collect_switches),
    ("vocabulary", collect_vocabulary),
    ("openapi", collect_openapi),
)


def release_version(ctx: CommitContext) -> str | None:
    if not ctx.touched(lambda p: p == PYPROJECT):
        return None
    before = VERSION_LINE.search(ctx.before.read(PYPROJECT) or "")
    after = VERSION_LINE.search(ctx.after.read(PYPROJECT) or "")
    if after and (before is None or before.group(1) != after.group(1)):
        return after.group(1)
    return None


def relevant(candidate: Candidate, feature: dict[str, Any]) -> bool:
    if feature["intent"] == "out_of_scope":
        return False
    if feature["current"] != feature["intent"]:
        return candidate.kind in CAPABILITY_KINDS
    if feature["intent"] == "browser":
        return candidate.kind in DESTINATION_KINDS
    return True


def classify(candidates: list[Candidate], index: FeatureIndex) -> tuple[list[str], list[str], list[str]]:
    features = sorted({f for c in candidates for f in c.features})
    review = sorted({f for c in candidates for f in c.features if relevant(c, index.features[f])})
    queues = [NEEDS_REVIEW] if review else []
    if any(c.user_facing and not c.features for c in candidates):
        queues.append(UNMAPPED)
    return queues or [IGNORED], features, review


def attribute_bullets(candidates: list[Candidate], index: FeatureIndex) -> None:
    out_of_scope = sorted(
        {
            fid
            for c in candidates
            if c.kind != "changelog"
            for fid in c.features
            if index.features[fid]["intent"] == "out_of_scope"
        }
    )
    if not out_of_scope:
        return
    for candidate in candidates:
        if candidate.kind == "changelog" and candidate.user_facing and not candidate.features:
            candidate.features = out_of_scope
            candidate.extra["attributed_by"] = "commit paths"


def pr_number(subject: str) -> str | None:
    found = MERGE_PR.search(subject) or SQUASH_PR.search(subject)
    return found.group(1) if found else None


def analyse_commit(
    git: Git, memo: Memo, index: FeatureIndex, sha: str, parent: str, date: str, subject: str
) -> tuple[CommitReport | None, list[str]]:
    ctx = CommitContext(git, memo, GitTree(git, parent), GitTree(git, sha), name_status(git, parent, sha))
    failures: list[str] = []
    candidates: list[Candidate] = []
    for name, collector in COLLECTORS:
        try:
            candidates += collector(ctx)
        except COLLECTOR_ERRORS as exc:
            failures.append(f"collector '{name}' failed at {sha[:12]}: {exc}")
    for candidate in candidates:
        candidate.features = index.match(candidate)
    for candidate in collect_paths(ctx):
        candidate.features = index.match(candidate)
        if candidate.features:
            candidates.append(candidate)
    attribute_bullets(candidates, index)
    release = None
    try:
        release = release_version(ctx)
    except COLLECTOR_ERRORS as exc:
        failures.append(f"collector 'release' failed at {sha[:12]}: {exc}")
    if not candidates and release is None:
        return None, failures
    queues, features, review = classify(candidates, index)
    report = CommitReport(sha, date, subject, pr_number(subject), release, queues, features, review, candidates)
    return report, failures


@dataclass
class CheckResult:
    baseline: str
    baseline_date: str
    target: str
    target_date: str
    commits_scanned: int
    commits: list[CommitReport]
    gaps: list[dict[str, Any]]
    reference_problems: list[dict[str, str]]
    failures: list[str]
    blocked: str | None
    repository: str | None
    gap_activity: dict[str, list[str]] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return self.blocked is None and not self.failures


def repository_slug(git: Git) -> str | None:
    try:
        url = git.run("remote", "get-url", "origin").strip()
    except GitError:
        return None
    found = REMOTE_URL.search(url)
    return found.group(1) if found else None


def blocked_result(baseline: str, target: str, reason: str, gaps: list[dict[str, Any]]) -> CheckResult:
    return CheckResult(baseline, "", target, "", 0, [], gaps, [], [], reason, None)


def history_problem(git: Git, baseline: str, target: str) -> str | None:
    shallow = git.run("rev-parse", "--is-shallow-repository").strip() == "true"
    hint = (
        " The clone is shallow: fetch the full history (fetch-depth: 0, or git fetch --unshallow)." if shallow else ""
    )
    if not git.succeeds("cat-file", "-e", f"{baseline}^{{commit}}"):
        return f"checkpoint {baseline} is not in this clone.{hint}"
    if not git.succeeds("merge-base", "--is-ancestor", baseline, target):
        return f"checkpoint {baseline} is not an ancestor of the target {target}.{hint}"
    return None


def run_check(root: Path, target_ref: str, ledger: dict[str, Any], since: str | None = None) -> CheckResult:
    git = Git(root)
    try:
        baseline = (
            ledger["reviewed_through_sha"]
            if since is None
            else git.run("rev-parse", "--verify", f"{since}^{{commit}}").strip()
        )
        open_gaps = [g for g in ledger["gaps"] if g["disposition"] in DISPOSITIONS]
        try:
            target = git.run("rev-parse", "--verify", f"{target_ref}^{{commit}}").strip()
        except GitError as exc:
            return blocked_result(baseline, target_ref, f"target {target_ref} cannot be resolved: {exc}", open_gaps)
        problem = history_problem(git, baseline, target)
        if problem:
            return blocked_result(baseline, target, problem, open_gaps)
        memo = Memo()
        inventory = build_inventory(GitTree(git, target), memo)
        index = FeatureIndex(ledger, inventory.route_heads)
        log = git.run("log", "--first-parent", "--reverse", "--format=%H%x1f%P%x1f%cI%x1f%s", f"{baseline}..{target}")
        commits: list[CommitReport] = []
        failures: list[str] = []
        scanned = 0
        for line in log.splitlines():
            sha, parents, date, subject = line.split("\x1f", 3)
            parent = parents.split()[0] if parents.split() else None
            if parent is None:
                failures.append(f"{sha[:12]} has no parent to compare with")
                continue
            scanned += 1
            report, problems = analyse_commit(git, memo, index, sha, parent, date, subject)
            failures += problems
            if report is not None:
                commits.append(report)
        dates = git.run("show", "-s", "--format=%cI", baseline, target).split()
        return CheckResult(
            baseline=baseline,
            baseline_date=dates[0] if dates else "",
            target=target,
            target_date=dates[-1] if dates else "",
            commits_scanned=scanned,
            commits=commits,
            gaps=open_gaps,
            reference_problems=reference_problems(ledger, inventory),
            failures=failures,
            blocked=None,
            repository=repository_slug(git),
            gap_activity={
                gap["feature"]: [c.pr or c.sha[:12] for c in commits if gap["feature"] in c.features]
                for gap in open_gaps
            },
        )
    finally:
        git.close()


def commit_link(result: CheckResult, report: CommitReport) -> str:
    if report.pr and result.repository:
        return f"[#{report.pr}](https://github.com/{result.repository}/pull/{report.pr})"
    if report.pr:
        return f"#{report.pr}"
    return f"`{report.sha[:12]}`"


def render_candidate_lines(report: CommitReport) -> list[str]:
    lines: list[str] = []
    paths = [c for c in report.candidates if c.kind == "path"]
    for candidate in report.candidates:
        if candidate.kind == "path":
            continue
        label = candidate.ref if candidate.kind != "changelog" else f"[{candidate.group or '?'}]"
        text = f"{candidate.kind} {label} {candidate.change}"
        if candidate.detail:
            detail = candidate.detail
            text += f": {detail[: TEXT_LIMIT - 1]}…" if len(detail) > TEXT_LIMIT else f": {detail}"
        if candidate.features:
            text += f" -> {', '.join(candidate.features)}"
        lines.append(text)
    if paths:
        shown = ", ".join(c.ref for c in paths[:3])
        more = f" and {len(paths) - 3} more" if len(paths) > 3 else ""
        mapped = sorted({f for c in paths for f in c.features})
        lines.append(f"implementation paths: {shown}{more} -> {', '.join(mapped)}")
    if len(lines) > DETAIL_LIMIT:
        lines = [*lines[:DETAIL_LIMIT], f"... {len(lines) - DETAIL_LIMIT} more (see --json)"]
    return lines


def render_markdown(result: CheckResult, ledger: dict[str, Any]) -> str:
    out = ["# Desktop parity check", ""]
    if result.blocked:
        out += [f"**Blocked:** {result.blocked}", ""]
    out.append(f"- Reviewed through: `{result.baseline[:12]}` {result.baseline_date}")
    out.append(f"- Target: `{result.target[:12]}` {result.target_date}")
    if not result.blocked:
        out.append(f"- Commits on main's first-parent line scanned: {result.commits_scanned}")
    counts = {status: [c for c in result.commits if status in c.queues] for status in STATUS_ORDER}
    releases = [c.release for c in result.commits if c.release]
    if releases:
        out.append(f"- Release cuts in range: {', '.join(releases)}")
    if result.failures:
        out.append(f"- **Incomplete:** {len(result.failures)} collector failure(s), listed below")
    out.append("")
    if not result.blocked:
        if not result.commits:
            out.append("No desktop-relevant change detected since the checkpoint.")
        else:
            out.append(
                f"Changes since the checkpoint: {len(counts[NEEDS_REVIEW])} need review, "
                f"{len(counts[UNMAPPED])} unmapped, {len(counts[IGNORED])} ignored."
            )
    out.append(f"Unresolved parity gaps in the ledger: {len(result.gaps)}.")
    out.append("")
    per_feature: dict[str, list[CommitReport]] = {}
    for report in counts[NEEDS_REVIEW]:
        for fid in report.review_features:
            per_feature.setdefault(fid, []).append(report)
    if per_feature:
        known = {f["id"]: f for f in ledger.get("features", [])}
        out += ["## Review by feature", "", "| feature | current → intent | commits |", "|---|---|---|"]
        for fid, reports in sorted(per_feature.items(), key=lambda item: (-len(item[1]), item[0])):
            feature = known.get(fid, {})
            out.append(f"| {fid} | {feature.get('current', '?')} → {feature.get('intent', '?')} | {len(reports)} |")
        out.append("")
    titles = {
        NEEDS_REVIEW: "Needs review (a mapped feature's sources changed)",
        UNMAPPED: "Unmapped (an end-user surface no ledger feature names)",
    }
    for status in (NEEDS_REVIEW, UNMAPPED):
        if not counts[status]:
            continue
        out += [f"## {titles[status]}", ""]
        for report in counts[status]:
            named = report.review_features or report.features
            features = f" — features: {', '.join(named)}" if named else ""
            context = sorted(set(report.features) - set(named))
            out.append(f"### {commit_link(result, report)} {report.subject} ({report.date[:10]}){features}")
            if context:
                out.append(f"- also touches (no review needed): {', '.join(context)}")
            out += [f"- {line}" for line in render_candidate_lines(report)]
            out.append("")
    by_id = {f["id"]: f for f in ledger.get("features", [])}
    out += ["## Open gaps (from the ledger)", ""]
    if result.gaps:
        out += [
            "| gap | feature | current → intent | disposition | origin | changes in range | note |",
            "|---|---|---|---|---|---|---|",
        ]
        for gap in result.gaps:
            feature = by_id.get(gap["feature"], {})
            activity = result.gap_activity.get(gap["feature"], [])
            shown = ", ".join(f"#{a}" if a.isdigit() else a for a in activity[:3])
            changes = f"{len(activity)} ({shown}{', …' if len(activity) > 3 else ''})" if activity else "0"
            out.append(
                f"| {gap['id']} | {gap['feature']} | {feature.get('current', '?')} → {feature.get('intent', '?')} "
                f"| {gap['disposition']} | {gap['origin']} | {changes} | {gap['note']} |"
            )
    else:
        out.append("None.")
    out.append("")
    if result.reference_problems:
        out += ["## Broken ledger references at the target", ""]
        out += [f"- {render_problem(p)}" for p in result.reference_problems]
        out.append("")
    if result.failures:
        out += ["## Collector failures (the report is incomplete)", ""]
        out += [f"- {failure}" for failure in result.failures]
        out.append("")
    if counts[IGNORED]:
        out += ["## Ignored", "", f"<details><summary>{len(counts[IGNORED])} commits</summary>", ""]
        for report in counts[IGNORED]:
            kinds = sorted({c.kind for c in report.candidates})
            release = f" release {report.release}" if report.release else ""
            out.append(
                f"- {commit_link(result, report)} {report.subject} ({', '.join(kinds) or 'no candidates'}){release}"
            )
        out += ["", "</details>", ""]
    return "\n".join(out)


def result_json(result: CheckResult) -> str:
    payload = asdict(result)
    payload["complete"] = result.complete
    return json.dumps(payload, indent=2)


def read_ledger(root: Path) -> tuple[dict[str, Any] | None, list[str]]:
    text = WorkTree(root).read(LEDGER_PATH)
    if text is None:
        return None, [f"{LEDGER_PATH} does not exist"]
    try:
        ledger = load_ledger(text)
    except LedgerError as exc:
        return None, [str(exc)]
    errors = structural_errors(ledger)
    return (None, errors) if errors else (ledger, [])


def command_validate(root: Path) -> int:
    ledger, errors = read_ledger(root)
    if ledger is None:
        for error in errors:
            print(f"desktop-parity: {error}", file=sys.stderr)
        return EXIT_INVALID
    inventory = build_inventory(WorkTree(root), Memo())
    problems = [render_problem(p) for p in reference_problems(ledger, inventory)]
    for problem in problems:
        print(f"desktop-parity: {problem}", file=sys.stderr)
    if problems:
        return EXIT_INVALID
    print(f"desktop-parity: {LEDGER_PATH} is valid ({len(ledger['features'])} features, {len(ledger['gaps'])} gaps)")
    return EXIT_OK


def default_target(root: Path) -> str:
    git = Git(root)
    for candidate in ("origin/main", "main"):
        if git.succeeds("rev-parse", "--verify", "-q", f"{candidate}^{{commit}}"):
            return candidate
    return "HEAD"


def command_check(root: Path, target: str | None, as_json: bool, since: str | None = None) -> int:
    ledger, errors = read_ledger(root)
    if ledger is None:
        for error in errors:
            print(f"desktop-parity: ledger invalid: {error}", file=sys.stderr)
        print(
            "desktop-parity: run `python3 scripts/dev/desktop_parity.py validate` and fix the ledger first",
            file=sys.stderr,
        )
        return EXIT_LEDGER
    try:
        result = run_check(root, target or default_target(root), ledger, since)
    except GitError as exc:
        print(f"desktop-parity: blocked: {exc}", file=sys.stderr)
        return EXIT_HISTORY
    print(result_json(result) if as_json else render_markdown(result, ledger))
    if result.blocked:
        print(f"desktop-parity: blocked: {result.blocked}", file=sys.stderr)
        return EXIT_HISTORY
    if result.failures:
        print(f"desktop-parity: incomplete: {len(result.failures)} collector failure(s)", file=sys.stderr)
        return EXIT_COLLECTOR
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Keep the macOS desktop app at parity with the Agnes web app: validate the ledger, or list what changed since its checkpoint."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="Report web changes since reviewed_through_sha and every open gap.")
    check.add_argument("--target", default=None, help="Commit to review up to (default: origin/main).")
    check.add_argument(
        "--since", default=None, help="Start after this commit instead of the ledger's reviewed_through_sha."
    )
    check.add_argument("--json", action="store_true", help="Machine-readable output.")
    sub.add_parser("validate", help="Check the ledger's schema, ids, enum values and references.")
    args = parser.parse_args(argv)
    if args.command == "validate":
        return command_validate(REPO_ROOT)
    return command_check(REPO_ROOT, args.target, args.json, args.since)


if __name__ == "__main__":
    raise SystemExit(main())
