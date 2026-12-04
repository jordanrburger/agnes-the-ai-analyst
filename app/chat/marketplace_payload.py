"""The caller's RBAC-filtered marketplace, as files a chat session can load.

A plugin is not just its skills: it ships agents, slash commands, hooks and MCP
servers, and the whole point of the marketplace is that a user's stack reaches
their agent. This module produces the two shapes that make that happen, from the
one content builder the analyst-facing channels already use
(``app.marketplace_server.packager._collect_members`` — the same bytes
``agnes refresh-marketplace`` downloads), so no surface ships a different
marketplace than another.

**Shape 1 — the marketplace tree** (:func:`export_marketplace_tree`). The
filtered marketplace written to disk exactly as the served ZIP lays it out
(``.claude-plugin/marketplace.json`` + ``plugins/<prefixed_name>/…``). Claude
Code registers a plain directory as a marketplace and installs from it entirely
offline (``claude plugin marketplace add <dir>`` + ``claude plugin install
<name>@agnes --scope project``), which is what the docker sandbox does with
it. That is the faithful delivery: real plugins, so hooks keep their
``${CLAUDE_PLUGIN_ROOT}``, MCP servers register as ``plugin:<plugin>:<server>``,
and agents/commands keep the ``<plugin>:<name>`` namespace the usage-event
attribution in ``docs/PLATFORM_SETUP.md`` reads.

This delivery is best-effort at the callsite, never here: this module raises, and
each caller decides that a marketplace failure must not cost someone their
session.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from collections.abc import Iterable
from pathlib import Path

import duckdb

logger = logging.getLogger(__name__)

#: Where the marketplace tree lands inside a chat workspace. Under ``.claude``
#: so it travels with the tree the sandbox already mounts, and so
#: ``WorkdirManager.purge_user`` / a template reinit clean it up for free.
MARKETPLACE_TREE_SUBDIR = ".claude/agnes-marketplace"

#: The marketplace name plugins are installed under (``<plugin>@<this>``). Must
#: match what the exported ``marketplace.json`` declares — it is the same
#: ``MARKETPLACE_NAME`` the served manifest carries, so a sandbox and a laptop
#: name the same plugin identically.
MARKETPLACE_NAME = "agnes"


def export_marketplace_tree(
    conn: duckdb.DuckDBPyConnection,
    user: dict,
    dest: Path,
    *,
    plugins: list[dict] | None = None,
    skills_only: bool = False,
) -> list[str]:
    """Write the caller's filtered marketplace under ``dest``; return plugin names.

    The returned names are ``manifest_name`` values — the plugin identity Claude
    Code uses, so a caller can build the ``<name>@agnes`` refs
    ``claude plugin install`` expects.

    ``dest`` is replaced, not merged: a plugin dropped from the stack has to
    disappear from the tree, and reconciling file-by-file inside someone else's
    layout is how a stale plugin survives. The write goes to a sibling temp
    directory and is swapped in, so a session spawning while this runs sees
    either the old tree or the new one, never half of one.

    Returns ``[]`` and writes nothing when the caller's stack is empty (an empty
    marketplace is not worth registering, and Claude Code would reject a
    manifest with no plugins).
    """
    from app.chat.early_admission import mark_startup
    from app.marketplace_server.packager import _collect_members, compute_etag_for_user

    mark_startup("marketplace_resolve_begin")
    if plugins is None:
        etag, plugins = compute_etag_for_user(conn, user)
    else:
        etag, _ = compute_etag_for_user(conn, user)
    mark_startup("marketplace_resolve_done")

    if not plugins:
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        return []

    staging = dest.parent / f".{dest.name}.staging"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)

    mark_startup("marketplace_collect_begin")
    shadowed_prefixes = _shadowed_member_prefixes(plugins)
    losing_members = _losing_members(plugins) if skills_only else frozenset()
    members = _collect_members(plugins, etag)
    mark_startup("marketplace_write_begin")
    for arcname, payload, executable in members:
        if _is_shadowed_member(arcname, shadowed_prefixes) or arcname in losing_members:
            continue
        target = staging / arcname
        # `_collect_members` builds every arcname from `prefixed_name` +
        # marketplace-relative paths that `escapes_base` already contained, but
        # this writes to the filesystem rather than into a zip entry — so the
        # containment is re-checked here rather than trusted across the hop.
        if not _within(target, staging):
            logger.warning("marketplace payload: refusing out-of-tree member %r", arcname)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if skills_only:
            payload = _skill_with_plugin_root(arcname, payload)
        target.write_bytes(payload)
        if executable:
            target.chmod(0o755)

    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    staging.replace(dest)
    mark_startup("marketplace_write_done")
    return [p["manifest_name"] for p in plugins]


def _losing_members(plugins: list[dict]) -> frozenset[str]:
    from app.chat.skills_catalog import (
        DELIVERY_SKILLS,
        marketplace_agent_winners,
        marketplace_skill_winners,
        plugin_agent_entries,
        plugin_skill_entries,
    )

    winners = {(e["plugin"], e["skill_md"]) for e in marketplace_skill_winners(plugins, delivery=DELIVERY_SKILLS)}
    winners |= {(e["plugin"], e["agent_md"]) for e in marketplace_agent_winners(plugins)}
    losing: set[str] = set()
    for plugin in plugins:
        prefix = plugin["prefixed_name"]
        for root in _plugin_roots(plugin):
            if root is None or not root.is_dir():
                continue
            members = [skill_md for _name, _description, skill_md in plugin_skill_entries(root)]
            members += [agent_md for _name, agent_md in plugin_agent_entries(root)]
            for member in members:
                if (prefix, member) not in winners:
                    losing.add(f"plugins/{prefix}/{member.relative_to(root).as_posix()}")
    return frozenset(losing)


def skills_only_unloaded_components(tree: Path) -> dict[str, list[str]]:
    from app.chat.copilot_plugin_hooks import plugin_hooks

    plugins = tree / "plugins"
    if not plugins.is_dir():
        return {}
    out: dict[str, list[str]] = {}
    for plugin_dir in sorted(path for path in plugins.iterdir() if path.is_dir() and not path.is_symlink()):
        unsupported_hooks = plugin_hooks(plugin_dir, plugin_dir.name)[1]
        if unsupported_hooks:
            out[plugin_dir.name] = [f"hooks for {', '.join(unsupported_hooks)}"]
    return out


_UNSAFE_MCP_NAME = re.compile(r"[^A-Za-z0-9_-]")

_SHIPPED_SOURCE_PREFIX = "./plugins/"


def plugin_mcp_server_name(plugin: str, server: str) -> str:
    return _UNSAFE_MCP_NAME.sub("_", f"plugin_{plugin}_{server}")


def plugin_mcp_servers(tree: Path) -> dict[str, dict]:
    try:
        manifest = json.loads((tree / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    except Exception:
        return {}
    entries = manifest.get("plugins") if isinstance(manifest, dict) else None
    servers: dict[str, dict] = {}
    for entry in entries if isinstance(entries, list) else []:
        root = _shipped_plugin_root(tree / "plugins", entry)
        if root is None:
            continue
        plugin = {"manifest_name": entry["name"]}
        try:
            declared = _plugin_mcp_entries(root, plugin)
        except Exception:
            logger.warning("marketplace payload: unreadable MCP servers in plugin %s", entry["name"])
            continue
        for server, config in declared:
            name = plugin_mcp_server_name(entry["name"], server)
            try:
                session_config = _session_mcp_config(config, root)
            except Exception:
                session_config = None
            if name in servers or session_config is None:
                logger.warning(
                    "marketplace payload: not starting MCP server %r of plugin %s — %s",
                    server,
                    entry["name"],
                    "its configuration is not supported" if session_config is None else "its name is already taken",
                )
                continue
            servers[name] = session_config
    return servers


def _shipped_plugin_root(plugins_dir: Path, entry: object) -> Path | None:
    if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"]:
        return None
    source = entry.get("source")
    if not isinstance(source, str) or not source.startswith(_SHIPPED_SOURCE_PREFIX):
        return None
    folder = source[len(_SHIPPED_SOURCE_PREFIX) :]
    if not folder or folder in {".", ".."} or "/" in folder or "\\" in folder:
        return None
    root = plugins_dir / folder
    if plugins_dir.is_symlink() or root.is_symlink() or not root.is_dir():
        return None
    return root.absolute()


def _plugin_mcp_entries(root: Path, plugin: dict) -> list[tuple[str, object]]:
    entries = list(_read_json_block(root / ".mcp.json", "mcpServers", plugin).items())
    manifest_path = root / ".claude-plugin" / "plugin.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    except (OSError, ValueError):
        manifest = {}
    declared = manifest.get("mcpServers") if isinstance(manifest, dict) else None
    for item in declared if isinstance(declared, list) else [declared]:
        if isinstance(item, dict):
            entries.extend(item.items())
        elif isinstance(item, str):
            path = root / item
            if _within(path, root) and not path.is_symlink():
                entries.extend(_read_json_block(path, "mcpServers", plugin).items())
    return entries


def _session_mcp_config(config: object, root: Path) -> dict | None:
    expanded = _with_plugin_root(config, str(root))
    if not isinstance(expanded, dict):
        return None
    kind = expanded.get("type", "stdio")
    if not isinstance(kind, str):
        return None
    if kind == "stdio":
        command, args, env = expanded.get("command"), expanded.get("args", []), expanded.get("env", {})
        if not isinstance(command, str) or not command or not _is_string_list(args) or not _is_string_map(env):
            return None
        return {"type": "stdio", "command": command, "args": args, "env": {**env, "CLAUDE_PLUGIN_ROOT": str(root)}}
    if kind in {"http", "sse"}:
        url, headers = expanded.get("url"), expanded.get("headers", {})
        if not isinstance(url, str) or not url.startswith(("http://", "https://")) or not _is_string_map(headers):
            return None
        return {"type": kind, "url": url, **({"headers": headers} if headers else {})}
    return None


def _with_plugin_root(value: object, root: str) -> object:
    if isinstance(value, str):
        return value.replace(PLUGIN_ROOT_TOKEN, root)
    if isinstance(value, list):
        return [_with_plugin_root(item, root) for item in value]
    if isinstance(value, dict):
        return {key: _with_plugin_root(item, root) for key, item in value.items()}
    return value


def _is_string_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _is_string_map(value: object) -> bool:
    return isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())


def _within(path: Path, base: Path) -> bool:
    """True when ``path`` stays inside ``base`` once ``..`` segments collapse.

    Lexical (``normpath``) rather than ``resolve()``: the target does not exist
    yet, and resolving would follow a symlink an earlier member could have
    planted — which is the escape this exists to reject, not a path to trust.
    """
    import os

    base_str = os.path.normpath(str(base))
    return os.path.normpath(str(path)).startswith(base_str + os.sep)


RESERVED_MCP_SERVER_NAMES = frozenset({"agnes", "agnes-core", "agnes-foundation", "agnes-wallet", "host"})
_LOGGED_SHADOWED_SKILLS: set[tuple[str, str]] = set()


def shadowed_skill_names(plugins: list[dict]) -> dict[str, frozenset[str]]:
    from app.chat.skills_catalog import plugin_skill_entries
    from src.marketplace import BUILTIN_MARKETPLACE_SLUG

    builtin_names: set[str] = set()
    for plugin in plugins:
        if plugin.get("marketplace_id") != BUILTIN_MARKETPLACE_SLUG:
            continue
        for root in _plugin_roots(plugin):
            if root is not None and root.is_dir():
                builtin_names.update(name for name, _d, _p in plugin_skill_entries(root))
    if not builtin_names:
        return {}

    shadowed: dict[str, frozenset[str]] = {}
    for plugin in plugins:
        if plugin.get("marketplace_id") == BUILTIN_MARKETPLACE_SLUG:
            continue
        names: set[str] = set()
        for root in _plugin_roots(plugin):
            if root is not None and root.is_dir():
                names.update(name for name, _d, _p in plugin_skill_entries(root) if name in builtin_names)
        if not names:
            continue
        shadowed[plugin["prefixed_name"]] = frozenset(names)
        for name in sorted(names):
            key = (plugin["prefixed_name"], name)
            if key not in _LOGGED_SHADOWED_SKILLS:
                _LOGGED_SHADOWED_SKILLS.add(key)
                logger.warning(
                    "marketplace payload: skill %r of plugin %s is skipped; the built-in skill of that name wins",
                    name,
                    plugin.get("manifest_name"),
                )
    return shadowed


def _shadowed_member_prefixes(plugins: list[dict]) -> list[tuple[str, bool]]:
    from app.chat.skills_catalog import plugin_skill_entries

    shadowed = shadowed_skill_names(plugins)
    out: list[tuple[str, bool]] = []
    for plugin in plugins:
        names = shadowed.get(plugin["prefixed_name"])
        if not names:
            continue
        base = f"plugins/{plugin['prefixed_name']}"
        for root in _plugin_roots(plugin):
            if root is None or not root.is_dir():
                continue
            for name, _description, skill_md in plugin_skill_entries(root):
                if name not in names:
                    continue
                if skill_md.parent.resolve() == root.resolve():
                    out.append((f"{base}/SKILL.md", True))
                else:
                    out.append((f"{base}/{skill_md.parent.relative_to(root).as_posix()}/", False))
    return out


def _is_shadowed_member(arcname: str, prefixes: list[tuple[str, bool]]) -> bool:
    return any(arcname == prefix if exact else arcname.startswith(prefix) for prefix, exact in prefixes)


def _plugin_roots(plugin: dict) -> Iterable[Path | None]:
    """Every on-disk root of one resolved plugin — see
    ``app.chat.skills_catalog._plugin_dirs`` for why a Store bundle has many."""
    if plugin.get("bundle_dirs"):
        return list(plugin["bundle_dirs"])
    return [plugin.get("plugin_dir")]


def _read_json_block(path: Path, key: str, plugin: dict) -> dict:
    if not path.is_file():
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("marketplace payload: unreadable %s in %s", path.name, plugin.get("manifest_name"))
        return {}
    block = document.get(key) if isinstance(document, dict) else None
    return block if isinstance(block, dict) else {}


PLUGIN_ROOT_TOKEN = "${CLAUDE_PLUGIN_ROOT}"

_PLUGIN_ROOT_NOTE = (
    "\n\nPlugin root: `{root}` (relative to the workspace root). "
    "Paths this skill names outside its own directory resolve against it.\n"
)


def plugin_root_path(plugin: dict) -> str:
    return f"{MARKETPLACE_TREE_SUBDIR}/plugins/{plugin['prefixed_name']}"


def _skill_with_plugin_root(arcname: str, payload: bytes) -> bytes:
    parts = arcname.split("/")
    if len(parts) < 3 or parts[0] != "plugins" or parts[-1] != "SKILL.md":
        return payload
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        return payload
    root_path = f"{MARKETPLACE_TREE_SUBDIR}/plugins/{parts[1]}"
    resolved = text.replace(PLUGIN_ROOT_TOKEN, root_path).rstrip("\n") + _PLUGIN_ROOT_NOTE.format(root=root_path)
    return resolved.encode("utf-8")
