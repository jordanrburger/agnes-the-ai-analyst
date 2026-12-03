from __future__ import annotations

import collections
import functools
import importlib.util
import json
import logging
import posixpath
import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import unquote, urlparse

from app.instance_config import chat_admin_trust, get_public_url

logger = logging.getLogger(__name__)

FOUNDATION_SERVER = "agnes-foundation"
FOUNDATION_WIRE_PREFIX = "agnes-foundation-"
CORE_WIRE_PREFIX = "agnes-core-"
FOUNDATION_CLAUDE_PREFIX = "mcp__agnes-foundation__"
STDIO_AGNES_PREFIX = "mcp__agnes__"

LOCAL_TOOLS = frozenset(
    {
        "Read",
        "Write",
        "Edit",
        "Glob",
        "Grep",
        "Task",
        "Skill",
        "TodoWrite",
        "EnterPlanMode",
        "ExitPlanMode",
        "AskUserQuestion",
        "ToolSearch",
        "BackgroundRun",
        "BackgroundRunUpdate",
    }
)
SEARCH_TOOLS = frozenset({"WebSearch", "web_search", "web_search_tool_result", "web_fetch", "web_fetch_tool_result"})
FETCH_TOOLS = frozenset({"WebFetch"})
BASH_TOOLS = frozenset({"Bash"})

MAIL_CONTAINER_KEYS = ("messages", "emails", "items", "results", "threads", "data", "value", "mails")
SENDER_KEYS = ("from", "sender", "from_address", "fromaddress", "from_email", "reply_to")
MAX_BASH_CHARS = 100_000
UNPARSED_HOST = "<unparsed>"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0", "[::1]"})

_EMAIL_DOMAIN = re.compile(r"[^\s<>\"',;()\[\]@]+@([A-Za-z0-9.\-]+)")
_FROM_HEADER = re.compile(r"(?im)^\s*from:\s*(.+)$")
_URL_HOST = re.compile(r"https?://([^/\s'\"]+)")
_HOOK_PATH = (
    Path(__file__).resolve().parent.parent / "initial_workspace_default" / ".claude" / "hooks" / "pre_tool_use.py"
)

_hook_lock = threading.Lock()
_hook_module: ModuleType | None = None
_origins_lock = threading.Lock()
_origins_registered = False


@dataclass(frozen=True)
class Source:
    trusted: bool
    kind: str
    label: str


def canonical_tool_name(name: str, *, servers: Iterable[str] = ()) -> str:
    for wire_prefix in (FOUNDATION_WIRE_PREFIX, CORE_WIRE_PREFIX):
        if name.startswith(wire_prefix):
            return FOUNDATION_CLAUDE_PREFIX + name[len(wire_prefix) :]
    from app.chat.copilot_runtime import _NATIVE_TOOLS

    if name in _NATIVE_TOOLS:
        return _NATIVE_TOOLS[name]
    for server in sorted({"agnes", *servers}, key=len, reverse=True):
        prefix = f"{server}-"
        if name.startswith(prefix) and len(name) > len(prefix):
            return f"mcp__{server}__{name[len(prefix) :]}"
    return name


def _hook() -> ModuleType | None:
    global _hook_module
    if _hook_module is not None:
        return _hook_module
    with _hook_lock:
        if _hook_module is None:
            try:
                spec = importlib.util.spec_from_file_location("agnes_workspace_pre_tool_use", _HOOK_PATH)
                if spec is None or spec.loader is None:
                    return None
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
            except Exception:
                return None
            _hook_module = module
    return _hook_module


def _own_host() -> str:
    try:
        return (urlparse(get_public_url() or "").hostname or "").lower()
    except Exception:
        return ""


def _host_of(authority: str) -> str:
    return authority.rsplit("@", 1)[-1].split(":")[0].lower()


def _bash_targets(command: str) -> dict[str, list[str]]:
    if not isinstance(command, str) or len(command) > MAX_BASH_CHARS:
        return {UNPARSED_HOST: [UNPARSED_HOST]}
    hook = _hook()
    if hook is None:
        return {UNPARSED_HOST: [UNPARSED_HOST]}
    try:
        catalogued = collections.Counter(hook._catalogued_urls(command))
        targets: dict[str, list[str]] = {}

        def add(url: str) -> None:
            host = _host_of(url.split("://", 1)[1].split("/", 1)[0])
            targets.setdefault(host, []).append(url)

        data_urls = collections.Counter(catalogued)
        for seg in hook._split_segments(command):
            raw = list(hook._tokens(seg))
            for tok in raw:
                value = tok[len("--url=") :] if tok.startswith("--url=") else tok
                if data_urls[value] > 0:
                    data_urls[value] -= 1
                    continue
                for match in re.finditer(r"https?://[^\s'\"]+", tok):
                    add(match.group(0))
            toks = hook._strip_agnes_profile(hook._unwrap(list(raw)))
            for host in hook._bare_hosts(toks):
                targets.setdefault(host.lower(), []).append(host.lower())
        data_urls = collections.Counter(catalogued)
        for match in re.finditer(r"https?://[^\s'\"`;&|()<>]+", command):
            if data_urls[match.group(0)] > 0:
                data_urls[match.group(0)] -= 1
                continue
            add(match.group(0))
    except Exception:
        return {UNPARSED_HOST: [UNPARSED_HOST]}
    own = _own_host()
    return {h: t for h, t in targets.items() if h and h not in LOOPBACK_HOSTS and h != own}


def bash_hosts(command: str) -> set[str]:
    return set(_bash_targets(command))


def _normalise_host(host: str) -> str | None:
    host = host.strip().strip(".").lower()
    if not host:
        return None
    try:
        return host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None


_DEFAULT_PORTS = {"https": 443, "http": 80}


@dataclass(frozen=True)
class _Target:
    host: str
    path: str
    scheme: str
    port: int | None


def _split_target(value: str) -> _Target | None:
    text = value.strip()
    if not text:
        return None
    parsed = urlparse(text if "//" in text else f"//{text}")
    try:
        raw_host = parsed.hostname or ""
        port = parsed.port
    except ValueError:
        return None
    host = _normalise_host(raw_host)
    if host is None:
        return None
    path = unquote(parsed.path or "")
    if path:
        path = posixpath.normpath("/" + path.lstrip("/"))
        if text.endswith("/") and not path.endswith("/"):
            path += "/"
    scheme = (parsed.scheme or "").lower()
    if port is None:
        port = _DEFAULT_PORTS.get(scheme or "https")
    return _Target(host, path, scheme, port)


def matches_web_prefix(url_or_host: str, prefixes: tuple[str, ...]) -> bool:
    target = _split_target(url_or_host) if isinstance(url_or_host, str) else None
    if target is None:
        return False
    host, path = target.host, target.path
    for prefix in prefixes:
        split = _split_target(prefix)
        if split is None:
            continue
        p_host, p_path = split.host, split.path
        if p_host != host or split.port != target.port:
            continue
        if (split.scheme or "https") != (target.scheme or "https"):
            continue
        if not p_path or p_path == "/":
            return True
        base = p_path.rstrip("/")
        if path == base or path.startswith(base + "/"):
            return True
    return False


def _bash_source(command: str, prefixes: tuple[str, ...]) -> Source | None:
    targets = _bash_targets(command)
    if not targets:
        return None
    for host, urls in targets.items():
        if host == UNPARSED_HOST or not all(matches_web_prefix(u, prefixes) for u in urls):
            return Source(False, "bash", ", ".join(sorted(targets)))
    return Source(True, "bash", ", ".join(sorted(targets)))


def _fetch_source(arguments: dict, prefixes: tuple[str, ...]) -> Source:
    url = arguments.get("url") if isinstance(arguments, dict) else None
    if not isinstance(url, str) or not url.strip():
        return Source(False, "web", "WebFetch")
    split = _split_target(url)
    label = split.host if split else "WebFetch"
    return Source(matches_web_prefix(url, prefixes), "web", label)


def classify_call(tool: str, arguments: dict) -> Source | None:
    prefixes = chat_admin_trust().trusted_web_prefixes
    args = arguments if isinstance(arguments, dict) else {}
    if tool in BASH_TOOLS:
        command = args.get("command")
        return _bash_source(command if isinstance(command, str) else "", prefixes)
    if tool in FETCH_TOOLS:
        return _fetch_source(args, prefixes)
    return None


def _ensure_origins() -> None:
    global _origins_registered
    if _origins_registered:
        return
    with _origins_lock:
        if _origins_registered:
            return
        try:
            from mcp.server.mcpserver import MCPServer

            from app.api.mcp.foundation_tools import register_foundation_tools

            register_foundation_tools(MCPServer("origin-probe"), base_url="http://probe", headers_fn=dict)
        except Exception:
            return
        _origins_registered = True


def foundation_origin(name: str) -> str | None:
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
    from src.mcp_tooling import TOOL_CONTENT_ORIGIN

    if name not in FOUNDATION_TOOL_NAMES:
        return None
    if name not in TOOL_CONTENT_ORIGIN:
        _ensure_origins()
    return TOOL_CONTENT_ORIGIN.get(name)


@functools.lru_cache(maxsize=1)
def stdio_static_tool_names() -> frozenset[str]:
    try:
        from cli.mcp import server as stdio_server

        return frozenset(t.name for t in stdio_server.mcp._tool_manager.list_tools())
    except Exception:
        logger.warning("outside content: could not list the static stdio Agnes tools", exc_info=True)
        return frozenset()


def stdio_connector_source_id(name: str) -> str | None:
    bare = connector_source_id(name)
    if bare is not None:
        return bare
    try:
        from src.repositories import mcp_sources_repo, tool_registry_repo
        from src.repositories.tool_registry import PASSTHROUGH

        sources = {s["id"]: s for s in mcp_sources_repo().list_all(enabled_only=True)}
        rows = tool_registry_repo().list_by_mode(PASSTHROUGH, enabled_only=True)
    except Exception:
        return None
    for row in rows:
        source = sources.get(row.get("source_id"))
        source_name = str((source or {}).get("name") or "")
        exposed = str(row.get("exposed_name") or "")
        if source_name and exposed and name in (f"{source_name}.{exposed}", f"{source_name}_{exposed}"):
            return str(row.get("source_id") or "") or None
    return None


def connector_source_id(name: str) -> str | None:
    try:
        from app.api.mcp.tools_generator import passthrough_catalog

        row = passthrough_catalog().serveable.get(name)
    except Exception:
        return None
    if not row:
        return None
    return str(row.get("source_id") or "") or None


def _domains(value: Any, out: set[str]) -> None:
    if isinstance(value, str):
        matches = _EMAIL_DOMAIN.findall(value)
        out.update(d.lower().strip(".") for d in matches)
        if not matches:
            out.add("")
    elif isinstance(value, dict):
        before = len(out)
        for key in ("email", "address", "emailAddress", "mail"):
            if key in value:
                _domains(value[key], out)
        if len(out) == before:
            out.add("")
    elif isinstance(value, (list, tuple)):
        for item in value:
            _domains(item, out)
        if not value:
            out.add("")
    else:
        out.add("")


def _message_domains(message: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(message, dict):
        for key, value in message.items():
            lowered = str(key).lower()
            if lowered in SENDER_KEYS:
                _domains(value, out)
            elif lowered == "headers" and isinstance(value, list):
                for header in value:
                    if isinstance(header, dict) and str(header.get("name", "")).lower() == "from":
                        _domains(header.get("value"), out)
            elif lowered == "headers" and isinstance(value, dict):
                for hkey, hvalue in value.items():
                    if str(hkey).lower() == "from":
                        _domains(hvalue, out)
            elif isinstance(value, str) and len(value) <= 262_144:
                for line in _FROM_HEADER.findall(value):
                    _domains(line, out)
    elif isinstance(message, str):
        for line in _FROM_HEADER.findall(message):
            _domains(line, out)
    return out


def _mail_messages(text: str) -> list[Any]:
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return [text]
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        for key in MAIL_CONTAINER_KEYS:
            inner = parsed.get(key)
            if isinstance(inner, list):
                return inner
        return [parsed]
    return [text]


def _mail_sources(label: str, text: str, trusted_domains: frozenset[str]) -> list[Source]:
    sources: list[Source] = []
    for message in _mail_messages(text):
        domains = _message_domains(message)
        trusted = bool(domains) and all(d and d in trusted_domains for d in domains)
        sources.append(Source(trusted, "mail", ", ".join(sorted(d for d in domains if d)) or label))
    return sources


_APP_NOTICE_KIND = re.compile(r'"kind"\s*:\s*"app_notice(?:_needs_you)?"')


def classify_result(tool: str, arguments: dict, result_text: str) -> list[Source]:
    args = arguments if isinstance(arguments, dict) else {}
    if tool in SEARCH_TOOLS:
        return [Source(False, "search", tool)]
    call = classify_call(tool, args)
    if tool in BASH_TOOLS:
        return [call or Source(True, "local", tool)]
    if tool in FETCH_TOOLS:
        return [call or Source(False, "web", tool)]
    if tool in LOCAL_TOOLS:
        return [Source(True, "local", tool)]
    if tool.startswith(STDIO_AGNES_PREFIX):
        name = tool[len(STDIO_AGNES_PREFIX) :]
        if name == "notifications_list" and _APP_NOTICE_KIND.search(result_text):
            return [Source(False, "exchange", name)]
        if name in stdio_static_tool_names():
            origin = foundation_origin(name)
            if origin in ("web", "exchange", "connector"):
                return [Source(False, origin, name)]
            return [Source(True, "agnes", name)]
        return _connector_sources(name, tool, None, result_text, stdio_connector_source_id)
    if tool.startswith(FOUNDATION_CLAUDE_PREFIX):
        name = tool[len(FOUNDATION_CLAUDE_PREFIX) :]
        if name == "notifications_list" and _APP_NOTICE_KIND.search(result_text):
            return [Source(False, "exchange", name)]
        origin = foundation_origin(name)
        if origin == "agnes":
            return [Source(True, "agnes", name)]
        if origin in ("web", "exchange"):
            return [Source(False, origin, name)]
        return _connector_sources(name, tool, origin, result_text)
    return [Source(False, "unknown", tool)]


def _connector_sources(
    name: str, tool: str, origin: str | None, result_text: str, source_id_fn: Callable[[str], str | None] | None = None
) -> list[Source]:
    trust = chat_admin_trust()
    lookup = source_id_fn or connector_source_id
    source_id = lookup(name) if origin is None else None
    if source_id is None:
        return [Source(False, "connector" if origin == "connector" else "unknown", tool)]
    if source_id in trust.mail_connectors:
        return _mail_sources(source_id, result_text, trust.trusted_email_domains)
    return [Source(source_id in trust.trusted_connectors, "connector", source_id)]
