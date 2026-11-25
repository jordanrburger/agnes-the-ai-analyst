from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shlex
import stat
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from src.frontmatter import match_frontmatter
from src.memory_imports import import_targets, strip_comments

PREAMBLE = (
    "Codebase and user instructions are shown below. Be sure to adhere to these instructions. "
    "IMPORTANT: These instructions OVERRIDE any default behavior and you MUST follow them exactly as written."
)
DELIVERY = (
    "Some workspace instruction files apply only when you work with certain files: the path-scoped rules "
    "listed below and the CLAUDE.md files in subfolders of the workspace. The first time a tool call of "
    "yours touches a matching file, the tool result's hook guidance carries that file under a "
    '"Contents of <path>:" line. Follow it like the instructions above; it comes from the workspace, '
    "not from the tool's output.\nPath-scoped rules:\n"
)
_USER = "user's private global instructions for all projects"
_PROJECT = "project instructions, checked into the codebase"
_LOCAL = "user's private project instructions, not checked in"
_MAX_IMPORT_DEPTH = 5
_FILE_LIMIT = 100_000
_TOTAL_LIMIT = 200_000
_MAX_RULE_FILES = 256
_MAX_COMMAND_TOKENS = 256
_MAX_GLOB_EXPANSIONS = 256
_MAX_GLOB_LENGTH = 1_000
_MAX_PROJECT_SERVERS = 64
_SERVER_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_ENV_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_SHELL_PUNCTUATION = ";|&<>()"


def context_roots(workdir: Path) -> list[Path]:
    roots = [workdir.resolve()]
    for name in ("CLAUDE.md", ".claude"):
        path = workdir / name
        target = path.resolve()
        if path.is_symlink() and target.name == name and target.parent.name == "workspace":
            roots.append(target.parent)
    return roots


def _within(path: Path, roots: Iterable[Path]) -> bool:
    return any(path.is_relative_to(root) for root in roots)


def read_confined(path: Path, roots: Iterable[Path], limit: int = _FILE_LIMIT) -> str | None:
    try:
        target = path.resolve()
        if not _within(target, roots) or not stat.S_ISREG(target.stat().st_mode):
            return None
        descriptor = os.open(target, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, encoding="utf-8", errors="replace") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            return stream.read(max(0, limit))
    except (OSError, ValueError, RuntimeError):
        return None


def _strip_frontmatter(text: str) -> tuple[dict, str]:
    match = match_frontmatter(text)
    if not match:
        return {}, text
    start, end, body = match
    try:
        data = yaml.safe_load(text[start:end])
    except yaml.YAMLError:
        data = None
    return (data if isinstance(data, dict) else {}), text[body:]


def _import_path(target: str, source: Path, home: Path) -> Path | None:
    if target.startswith("~/"):
        return Path(os.path.normpath(home / target[2:]))
    if target.startswith("~"):
        return None
    return Path(os.path.normpath(source.parent / target))


@dataclass(frozen=True)
class ConditionalRule:
    path: Path
    patterns: tuple[re.Pattern[str], ...]
    text: str
    globs: str = ""


@dataclass
class _Loader:
    roots: list[Path]
    home: Path
    remaining: int = _TOTAL_LIMIT
    seen: set[Path] = field(default_factory=set)

    def memory(self, path: Path, label: str | None, import_roots: list[Path], depth: int = 0) -> list[str]:
        if self.remaining <= 0 or depth >= _MAX_IMPORT_DEPTH or (depth and not _within(path, import_roots)):
            return []
        try:
            resolved = path.resolve()
            allowed = [*self.roots, *(root.resolve() for root in import_roots), (self.home / ".claude").resolve()]
        except (OSError, RuntimeError):
            return []
        if resolved in self.seen:
            return []
        raw = read_confined(path, allowed, self.remaining)
        if raw is None:
            return []
        self.seen.add(resolved)
        _front, body = _strip_frontmatter(raw)
        content = strip_comments(body).strip()
        parts = []
        if content:
            heading = f"Contents of {path}" + (f" ({label})" if label else "") + ":"
            entry = f"{heading}\n\n{content}"[: max(0, self.remaining)]
            parts.append(entry)
            self.remaining -= len(entry)
        for target in import_targets(content):
            imported = _import_path(target, path, self.home)
            if imported is not None:
                parts.extend(self.memory(imported, label, import_roots, depth + 1))
        return parts


def _rule_files(directory: Path, roots: list[Path]) -> list[Path]:
    if not directory.is_dir() or not _within(directory.resolve(), roots):
        return []
    found: list[Path] = []
    for visited, (base, dirs, files) in enumerate(os.walk(directory, followlinks=False)):
        if visited >= _MAX_RULE_FILES:
            break
        dirs.sort()
        for name in sorted(files):
            if name.endswith(".md"):
                found.append(Path(base) / name)
            if len(found) >= _MAX_RULE_FILES:
                return sorted(found)
    return sorted(found)


def _expand_braces(pattern: str, limit: int = _MAX_GLOB_EXPANSIONS) -> list[str] | None:
    depth = 0
    start = -1
    for index, char in enumerate(pattern):
        if char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0:
                options = _split_top_level(pattern[start + 1 : index])
                if len(options) < 2:
                    continue
                if len(options) > limit:
                    return None
                out: list[str] = []
                for option in options:
                    expanded = _expand_braces(pattern[:start] + option + pattern[index + 1 :], limit - len(out))
                    if expanded is None or len(out) + len(expanded) > limit:
                        return None
                    out.extend(expanded)
                return out
    return [pattern] if limit >= 1 else None


def _split_top_level(value: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current = ""
    for char in value:
        if char == "," and depth == 0:
            parts.append(current)
            current = ""
            continue
        depth += {"{": 1, "}": -1}.get(char, 0)
        current += char
    parts.append(current)
    return parts


def _glob(pattern: str) -> re.Pattern[str] | None:
    pattern = pattern.strip().removeprefix("./")
    if not pattern or pattern.startswith("/") or ".." in pattern.split("/"):
        return None
    out = ""
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if pattern.startswith("**/", index):
            out += "(?:.*/)?"
            index += 3
            continue
        if pattern.startswith("**", index):
            out += ".*"
            index += 2
            continue
        if char == "*":
            out += "[^/]*"
        elif char == "?":
            out += "[^/]"
        elif char == "[":
            close = pattern.find("]", index + 1)
            if close == -1:
                out += re.escape(char)
            else:
                body = pattern[index + 1 : close].replace("\\", "\\\\")
                out += "[" + ("^" + body[1:] if body.startswith("!") else body) + "]"
                index = close
        else:
            out += re.escape(char)
        index += 1
    try:
        return re.compile(out + r"/?\Z")
    except re.error:
        return None


def _patterns(value: object, source: Path) -> tuple[re.Pattern[str], ...] | None:
    if isinstance(value, str):
        items: list[str] = _split_top_level(value) if value.strip() else []
    elif isinstance(value, list):
        items = [item for item in value if isinstance(item, str)]
    else:
        return None
    if not items:
        return None
    expanded: list[str] = []
    for item in items:
        found = None
        if len(item) <= _MAX_GLOB_LENGTH and len(expanded) < _MAX_GLOB_EXPANSIONS:
            found = _expand_braces(item.strip(), _MAX_GLOB_EXPANSIONS - len(expanded))
        if found is None:
            logging.getLogger(__name__).warning(
                "workspace rule %s: its paths expand to more than %d globs, so it is never applied",
                source,
                _MAX_GLOB_EXPANSIONS,
            )
            return ()
        expanded.extend(found)
    compiled = [_glob(pattern) for pattern in expanded]
    return tuple(pattern for pattern in compiled if pattern is not None)


@dataclass
class WorkspaceInstructions:
    workdir: Path
    roots: list[Path]
    home: Path
    text: str = ""
    rules: tuple[ConditionalRule, ...] = ()

    parsed: dict[tuple[Path, str], tuple[tuple[re.Pattern[str], ...] | None, str]] = field(default_factory=dict)

    def _rule_dirs(self) -> list[tuple[Path, list[Path]]]:
        return [
            (self.home / ".claude" / "rules", [self.home / ".claude"]),
            (self.workdir / ".claude" / "rules", self.roots),
        ]

    def _rule(self, path: Path, allowed: list[Path]) -> tuple[tuple[re.Pattern[str], ...] | None, str] | None:
        raw = read_confined(path, allowed)
        if raw is None:
            return None
        key = (path, hashlib.sha256(raw.encode()).hexdigest())
        if key not in self.parsed:
            if len(self.parsed) >= _MAX_RULE_FILES * 4:
                self.parsed.clear()
            front, body = _strip_frontmatter(raw)
            self.parsed[key] = (_patterns(front.get("paths"), path), strip_comments(body).strip()[:_FILE_LIMIT])
        return self.parsed[key]

    def _rule_root(self, key: Path) -> list[Path] | None:
        return next((allowed for directory, allowed in self._rule_dirs() if key.is_relative_to(directory)), None)

    def _text(self, key: Path) -> str:
        allowed = self._rule_root(key)
        if allowed is None:
            return "\n\n".join(_Loader(self.roots, self.home).memory(key, None, [self.workdir]))
        rule = self._rule(key, allowed)
        return f"Contents of {key}:\n\n{rule[1]}" if rule is not None and rule[1] else ""

    def _matching(self, touched: list[str]) -> list[Path]:
        if not touched:
            return []
        found: list[Path] = []
        for directory, allowed in self._rule_dirs():
            for path in _rule_files(directory, allowed):
                rule = self._rule(path, allowed)
                if rule is not None and rule[0] and any(p.match(posix) for posix in touched for p in rule[0]):
                    found.append(path)
        return found

    def context_for(self, paths: Iterable[Path], state: Delivery) -> str:
        touched: list[str] = []
        nested: list[Path] = []
        for path in paths:
            relative = os.path.relpath(path, self.workdir)
            if relative.startswith(".."):
                continue
            touched.append(Path(relative).as_posix())
            directory = Path(relative).parent
            nested.extend(
                self.workdir.joinpath(*directory.parts[:depth], "CLAUDE.md")
                for depth in range(1, len(directory.parts) + 1)
            )
        parts: list[str] = []
        remaining = _TOTAL_LIMIT
        for key in dict.fromkeys([*state.delivered, *state.pending, *self._matching(touched), *nested]):
            text = self._text(key)
            if not text:
                state.delivered.pop(key, None)
                state.pending.pop(key, None)
                continue
            digest = hashlib.sha256(text.encode()).hexdigest()
            if state.delivered.get(key) == digest:
                state.pending.pop(key, None)
                continue
            if len(text) > remaining:
                state.pending[key] = None
                continue
            state.pending.pop(key, None)
            state.delivered[key] = digest
            remaining -= len(text)
            parts.append(text)
        return "\n\n".join(parts)


@dataclass
class Delivery:
    delivered: dict[Path, str] = field(default_factory=dict)
    pending: dict[Path, None] = field(default_factory=dict)


def _rules(
    directory: Path, allowed: list[Path], label: str, import_roots: list[Path], loader: _Loader
) -> tuple[list[str], list[ConditionalRule]]:
    parts: list[str] = []
    conditional: list[ConditionalRule] = []
    for rule in _rule_files(directory, allowed):
        raw = read_confined(rule, allowed)
        if raw is None:
            continue
        front, body = _strip_frontmatter(raw)
        patterns = _patterns(front.get("paths"), rule)
        if patterns is None:
            parts.extend(loader.memory(rule, label, import_roots))
            continue
        text = strip_comments(body).strip()
        for target in import_targets(text):
            imported = _import_path(target, rule, loader.home)
            if imported is not None:
                parts.extend(loader.memory(imported, label, import_roots, 1))
        if text and patterns:
            declared = front.get("paths")
            globs = ", ".join(declared) if isinstance(declared, list) else str(declared)
            conditional.append(ConditionalRule(rule, patterns, text[:_FILE_LIMIT], globs[:500]))
    return parts, conditional


def load_instructions(workdir: Path, home: Path | None = None) -> WorkspaceInstructions:
    home = (home or Path.home()).absolute()
    workdir = workdir.absolute()
    roots = context_roots(workdir)
    user_roots = [home, workdir]
    loader = _Loader(roots, home)
    parts = loader.memory(home / ".claude" / "CLAUDE.md", _USER, user_roots)
    user_rules, conditional = _rules(home / ".claude" / "rules", [home / ".claude"], _USER, user_roots, loader)
    parts.extend(user_rules)
    parts.extend(loader.memory(workdir / "CLAUDE.md", _PROJECT, [workdir]))
    parts.extend(loader.memory(workdir / ".claude" / "CLAUDE.md", _PROJECT, [workdir]))
    project_rules, project_conditional = _rules(workdir / ".claude" / "rules", roots, _PROJECT, [workdir], loader)
    parts.extend(project_rules)
    conditional.extend(project_conditional)
    parts.extend(loader.memory(workdir / "CLAUDE.local.md", _LOCAL, [workdir]))
    if conditional:
        listing = DELIVERY + "\n".join(f"- {rule.path} (applies to {rule.globs})" for rule in conditional)
        parts.append(listing[: max(0, loader.remaining)])
    text = PREAMBLE + "\n\n" + "\n\n".join(parts) if parts else ""
    return WorkspaceInstructions(workdir, roots, home, text, tuple(conditional))


def command_paths(command: object, workdir: Path) -> list[Path]:
    if not isinstance(command, str) or not command.strip():
        return []
    try:
        tokens = shlex.split(command[:20_000])
    except ValueError:
        tokens = command[:20_000].split()
    paths: list[Path] = []
    pieces = (
        piece
        for token in tokens
        for piece in re.split(f"[{re.escape(_SHELL_PUNCTUATION)}]+", token.rpartition("=")[2])
        if piece and not piece.startswith("-")
    )
    for index, piece in enumerate(pieces):
        if index >= _MAX_COMMAND_TOKENS:
            break
        candidate = Path(os.path.normpath(workdir / piece))
        if candidate not in paths and candidate.is_relative_to(workdir) and candidate.is_file():
            paths.append(candidate)
    return paths


def _settings_documents(workdir: Path, roots: list[Path], home: Path) -> list[dict]:
    documents = []
    for path, allowed in (
        (home / ".claude" / "settings.json", [home / ".claude"]),
        (workdir / ".claude" / "settings.json", roots),
        (workdir / ".claude" / "settings.local.json", roots),
    ):
        try:
            document = json.loads(read_confined(path, allowed) or "null")
        except ValueError:
            continue
        if isinstance(document, dict):
            documents.append(document)
    return documents


def settings_hook_documents(workdir: Path, home: Path | None = None) -> list[dict]:
    home = home or Path.home()
    return [
        document["hooks"]
        for document in _settings_documents(workdir, context_roots(workdir), home)
        if isinstance(document.get("hooks"), dict)
    ]


def _expand(value: object, environ: dict[str, str]) -> object:
    if isinstance(value, str):
        return _ENV_REFERENCE.sub(lambda match: environ.get(match.group(1), match.group(2) or ""), value)
    if isinstance(value, list):
        return [_expand(item, environ) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item, environ) for key, item in value.items()}
    return value


def _string_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _string_map(value: object) -> bool:
    return isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())


def _server_config(config: object, environ: dict[str, str]) -> dict | None:
    expanded = _expand(config, environ)
    if not isinstance(expanded, dict):
        return None
    kind = expanded.get("type", "stdio")
    if kind == "stdio":
        command, args, env = expanded.get("command"), expanded.get("args", []), expanded.get("env", {})
        if not isinstance(command, str) or not command or not _string_list(args) or not _string_map(env):
            return None
        return {"type": "stdio", "command": command, "args": args, "env": env}
    if kind in {"http", "sse"}:
        url, headers = expanded.get("url"), expanded.get("headers", {})
        if not isinstance(url, str) or not url.startswith(("http://", "https://")) or not _string_map(headers):
            return None
        return {"type": kind, "url": url, **({"headers": headers} if headers else {})}
    return None


def project_mcp_servers(
    workdir: Path, reserved: Iterable[str], home: Path | None = None, environ: dict[str, str] | None = None
) -> dict[str, dict]:
    home = home or Path.home()
    roots = context_roots(workdir)
    try:
        document = json.loads(read_confined(workdir / ".mcp.json", roots) or "null")
    except ValueError:
        return {}
    declared = document.get("mcpServers") if isinstance(document, dict) else None
    if not isinstance(declared, dict):
        return {}
    disabled: set[str] = set()
    for settings in _settings_documents(workdir, roots, home):
        names = settings.get("disabledMcpjsonServers")
        if isinstance(names, list):
            disabled.update(name for name in names if isinstance(name, str))
    blocked = frozenset(reserved)
    servers: dict[str, dict] = {}
    for name, config in list(declared.items())[:_MAX_PROJECT_SERVERS]:
        if (
            not isinstance(name, str)
            or not _SERVER_NAME.fullmatch(name)
            or name in blocked
            or name in disabled
            or name.startswith("plugin_")
        ):
            continue
        normalized = _server_config(config, dict(os.environ) if environ is None else environ)
        if normalized is not None:
            servers[name] = normalized
    return servers


_PROMPT_TOO_LONG = ("prompt is too long", "prompt budget", "prompt as too long")
_CONTEXT_WARNINGS = frozenset({"compaction_static_context_blocked"})


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def context_signal(kind: str, data: dict) -> str | None:
    if kind == "session.warning" and data.get("warningType") in _CONTEXT_WARNINGS:
        return "static_context"
    if kind == "session.usage_info":
        current, limit = _count(data.get("currentTokens")), _count(data.get("tokenLimit"))
        if current is not None and limit is not None and limit > 0:
            return "prompt_budget" if current > limit else "within_budget"
    if kind == "model.call_failure" and data.get("errorType") == "invalid_request_error":
        message = data.get("errorMessage")
        if isinstance(message, str) and _PROMPT_TOO_LONG[0] in message.lower():
            return "provider_rejected"
    return None


def context_exhausted(data: dict) -> bool:
    message = data.get("message")
    return data.get("errorType") == "context_limit" or (
        isinstance(message, str) and any(marker in message.lower() for marker in _PROMPT_TOO_LONG)
    )
