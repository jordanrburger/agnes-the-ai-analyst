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

**Shape 2 — loose components** (:func:`materialize_plugin_components`). The same
plugins flattened into project-scope files — ``.claude/skills/<name>/``,
``.claude/agents/<name>.md``, ``.claude/commands/<name>.md``, plus merged
``hooks`` and ``.mcp.json`` entries. For the ``kai-agent`` provider, whose
sandbox Agnes never enters: the workspace tarball is the only project scope we
control there, so a real plugin install (which writes state into the CLI's HOME)
is impossible and this is the best faithful alternative. Every component type
still reaches the agent; what is lost is the plugin namespace, which is why
``app.chat.skills_catalog`` reports different invocation tokens per delivery
mode.

Both shapes are best-effort at the callsite, never here: this module raises, and
each caller decides that a marketplace failure must not cost someone their
session.
"""

from __future__ import annotations

import json
import logging
import posixpath
import re
import shutil
from collections.abc import Iterable
from dataclasses import dataclass, field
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


def _resolved_plugins(conn: duckdb.DuckDBPyConnection, user: dict) -> list[dict]:
    from src.marketplace_filter import resolve_user_marketplace

    return resolve_user_marketplace(conn, user)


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
    from app.marketplace_server.packager import _collect_members, compute_etag_for_user

    if plugins is None:
        etag, plugins = compute_etag_for_user(conn, user)
    else:
        etag, _ = compute_etag_for_user(conn, user)

    if not plugins:
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        return []

    staging = dest.parent / f".{dest.name}.staging"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)

    shadowed_prefixes = _shadowed_member_prefixes(plugins)
    losing_skills = _losing_skill_members(plugins) if skills_only else frozenset()
    for arcname, payload, executable in _collect_members(plugins, etag):
        if _is_shadowed_member(arcname, shadowed_prefixes) or arcname in losing_skills:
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
    return [p["manifest_name"] for p in plugins]


def _losing_skill_members(plugins: list[dict]) -> frozenset[str]:
    from app.chat.skills_catalog import DELIVERY_SKILLS, marketplace_skill_winners, plugin_skill_entries

    winners = {(e["plugin"], e["skill_md"]) for e in marketplace_skill_winners(plugins, delivery=DELIVERY_SKILLS)}
    losing: set[str] = set()
    for plugin in plugins:
        prefix = plugin["prefixed_name"]
        for root in _plugin_roots(plugin):
            if root is None or not root.is_dir():
                continue
            for _name, _description, skill_md in plugin_skill_entries(root):
                if (prefix, skill_md) not in winners:
                    losing.add(f"plugins/{prefix}/{skill_md.relative_to(root).as_posix()}")
    return frozenset(losing)


def skills_only_unloaded_components(tree: Path) -> dict[str, list[str]]:
    from app.chat.copilot_plugin_hooks import plugin_hooks

    plugins = tree / "plugins"
    if not plugins.is_dir():
        return {}
    out: dict[str, list[str]] = {}
    for plugin_dir in sorted(path for path in plugins.iterdir() if path.is_dir() and not path.is_symlink()):
        try:
            manifest = json.loads((plugin_dir / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
        if not isinstance(manifest, dict):
            manifest = {}
        unsupported_hooks = plugin_hooks(plugin_dir, plugin_dir.name)[1]
        kinds = [
            kind
            for kind, present in (
                ("slash commands", "commands" in manifest or any((plugin_dir / "commands").glob("**/*.md"))),
                ("agents", "agents" in manifest or any((plugin_dir / "agents").glob("**/*.md"))),
                (f"hooks for {', '.join(unsupported_hooks)}", bool(unsupported_hooks)),
            )
            if present
        ]
        if kinds:
            out[plugin_dir.name] = kinds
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


#: Per-component-type destination inside a project scope, for the loose-file
#: shape. Keyed by the plugin's own subdirectory. Skills are deliberately NOT
#: here: they are placed by ``app.chat.skills_catalog.plugin_skill_entries``,
#: the same walk the composer's menu names them from — a plugin may keep its
#: ``SKILL.md`` at the root rather than under ``skills/``, and the delivered
#: folder must be named after the frontmatter (what the CLI invokes) rather
#: than after wherever it came from.
_COMPONENT_DIRS = {
    "agents": ".claude/agents",
    "commands": ".claude/commands",
}

#: Where a flattened skill lands.
_SKILLS_DEST = ".claude/skills"

#: MCP server names a plugin may not supply. ``agnes`` is the name Agnes'
#: own MCP server registers under everywhere it is configured
#: (``app/chat/runner.py::_AGNES_MCP_SERVER_NAME``,
#: ``app/api/cowork_bundle.py``), and a plugin that took the name would both
#: shadow the real server — the merge below is last-wins — and inherit its
#: standing: the chat approval gate's read-only allowlist is keyed on
#: ``(server, tool)``, and ``app/api/kai.py`` pre-approves every server Agnes
#: put in the flattened ``.mcp.json`` into ``enabledMcpjsonServers``. Marketplace
#: content is admin-registered but authored elsewhere, so the name is reserved
#: here rather than trusted. Pinned to the runner's constant by
#: ``tests/test_chat_marketplace_payload.py``.
RESERVED_MCP_SERVER_NAMES = frozenset({"agnes", "agnes-delegation", "agnes-foundation", "agnes-wallet", "browser", "host"})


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


def materialize_plugin_components(
    conn: duckdb.DuckDBPyConnection,
    user: dict,
    *,
    plugins: list[dict] | None = None,
) -> tuple[dict[str, Path], dict, dict]:
    """Flatten the caller's plugins into project-scope files.

    Returns ``(files, hooks, mcp_servers)``:

    - ``files`` maps a project-relative POSIX path to the source file, covering
      every ``skills/``, ``agents/`` and ``commands/`` entry each plugin ships.
      A skill keeps its directory (so its ``references/`` travel with it); an
      agent and a command are single markdown files by convention.
    - ``hooks`` is the merged ``hooks`` mapping from every plugin's
      ``hooks/hooks.json``, ready to write into a settings file.
    - ``mcp_servers`` is the merged ``mcpServers`` mapping from every plugin's
      ``.mcp.json``, minus any entry claiming a name in
      :data:`RESERVED_MCP_SERVER_NAMES`.

    Name clashes resolve last-wins in the resolver's deterministic order, the
    same rule ``merged_skills`` applies to the menu, so what the composer offers
    and what lands here agree.

    Hook commands referencing ``${CLAUDE_PLUGIN_ROOT}`` cannot work in this
    shape — there is no installed plugin root — so such a hook is dropped with a
    warning rather than shipped to fail at tool time. That asymmetry is the
    honest cost of the flattened shape, and the reason the plugin-install shape
    is preferred wherever Agnes can run it.
    """
    if plugins is None:
        plugins = _resolved_plugins(conn, user)

    files: dict[str, Path] = {}
    hooks: dict = {}
    mcp_servers: dict = {}
    shadowed = shadowed_skill_names(plugins)

    for plugin in plugins:
        skipped = shadowed.get(plugin["prefixed_name"], frozenset())
        for root in _plugin_roots(plugin):
            if root is None or not root.is_dir():
                continue
            files.update(_root_files(root, skipped))
            _merge_hooks(root / "hooks" / "hooks.json", hooks, plugin)
            _merge_json_block(
                root / ".mcp.json",
                "mcpServers",
                mcp_servers,
                plugin,
                reserved=RESERVED_MCP_SERVER_NAMES,
            )

    return files, hooks, mcp_servers


def _root_files(root: Path, skipped_skills: frozenset[str] = frozenset()) -> dict[str, Path]:
    from app.chat.skills_catalog import plugin_skill_entries
    from src.marketplace_filter import escapes_base, is_unserved_path

    files: dict[str, Path] = {}
    bases = [root.resolve()]
    for kind, dest_dir in _COMPONENT_DIRS.items():
        src = root / kind
        if not src.is_dir():
            continue
        for path in sorted(src.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(src)
            if is_unserved_path(rel.parts) or escapes_base(path, bases):
                continue
            files[f"{dest_dir}/{rel.as_posix()}"] = path
    for name, _description, skill_md in plugin_skill_entries(root):
        if name in skipped_skills:
            continue
        files.update(_skill_files(name, skill_md, root, bases))
    return files


def _skill_files(name: str, skill_md: Path, plugin_root: Path, bases: list[Path]) -> dict[str, Path]:
    """``{arcname: source}`` for one skill, placed under its invocation name.

    A skill in its own directory travels whole, so its ``references/`` files
    come along. A plugin whose ``SKILL.md`` sits at the plugin ROOT is the
    exception: its "directory" is the entire plugin (for a root-source plugin,
    the entire marketplace clone), so only the ``SKILL.md`` itself is taken —
    sweeping the root would drag every other component, and the clone's own
    files, into one skill folder.
    """
    from src.marketplace_filter import escapes_base, is_unserved_path

    dest = f"{_SKILLS_DEST}/{name}"
    if skill_md.parent.resolve() == plugin_root.resolve():
        return {f"{dest}/SKILL.md": skill_md}
    out: dict[str, Path] = {}
    for path in sorted(skill_md.parent.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(skill_md.parent)
        if is_unserved_path(rel.parts) or escapes_base(path, bases):
            continue
        out[f"{dest}/{rel.as_posix()}"] = path
    return out


def _plugin_roots(plugin: dict) -> Iterable[Path | None]:
    """Every on-disk root of one resolved plugin — see
    ``app.chat.skills_catalog._plugin_dirs`` for why a Store bundle has many."""
    if plugin.get("bundle_dirs"):
        return list(plugin["bundle_dirs"])
    return [plugin.get("plugin_dir")]


def _merge_json_block(
    path: Path,
    key: str,
    into: dict,
    plugin: dict,
    *,
    reserved: frozenset[str] = frozenset(),
) -> None:
    """Merge ``path``'s ``key`` object into ``into``, skipping what cannot work.

    Unreadable or malformed JSON is a curator's bug in one plugin; it must not
    cost the caller every other plugin's content, so it is logged and skipped.
    An entry named in ``reserved`` is skipped for a different reason: the name
    belongs to Agnes (see :data:`RESERVED_MCP_SERVER_NAMES`), and one plugin
    entry losing its name must not cost the plugin its other entries either.
    """
    for name, value in _read_json_block(path, key, plugin).items():
        if name in reserved:
            logger.warning(
                "marketplace payload: dropping %s entry %r from %s — that name is reserved for Agnes",
                key,
                name,
                plugin.get("manifest_name"),
            )
            continue
        if "CLAUDE_PLUGIN_ROOT" in json.dumps(value):
            logger.warning(
                "marketplace payload: dropping %s entry %r from %s — it needs an installed plugin root",
                key,
                name,
                plugin.get("manifest_name"),
            )
            continue
        into[name] = value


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


def _merge_hooks(path: Path, into: dict, plugin: dict) -> None:
    for event, groups in _read_json_block(path, "hooks", plugin).items():
        if not isinstance(groups, list):
            continue
        for group in groups:
            runnable = _without_plugin_root_hooks(group, event, plugin)
            if runnable is not None:
                into.setdefault(event, []).append(runnable)


def _without_plugin_root_hooks(group: object, event: str, plugin: dict) -> dict | None:
    if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
        return None
    runnable = [hook for hook in group["hooks"] if "CLAUDE_PLUGIN_ROOT" not in json.dumps(hook)]
    if len(runnable) < len(group["hooks"]):
        logger.warning(
            "marketplace payload: dropping %s entry %r from %s — it needs an installed plugin root",
            "hooks",
            event,
            plugin.get("manifest_name"),
        )
    if not runnable:
        return None
    return {**group, "hooks": runnable}


PLUGIN_ROOT_TOKEN = "${CLAUDE_PLUGIN_ROOT}"

_PLUGIN_ROOT_NOTE = (
    "\n\nPlugin root: `{root}` (relative to the workspace root). "
    "Paths this skill names outside its own directory resolve against it.\n"
)

_SHELL_SAFE_PATH = re.compile(r"[A-Za-z0-9._/-]+")

_PLUGIN_ROOT_DEPTH = len(MARKETPLACE_TREE_SUBDIR.split("/")) + 2


@dataclass(frozen=True)
class PluginRoots:
    members: dict[str, bytes] = field(default_factory=dict)
    executables: frozenset[str] = frozenset()
    rendered: dict[str, bytes] = field(default_factory=dict)
    executable_dirs: tuple[str, ...] = ()


def plugin_root_path(plugin: dict) -> str:
    return f"{MARKETPLACE_TREE_SUBDIR}/plugins/{plugin['prefixed_name']}"


def materialize_plugin_roots(
    conn: duckdb.DuckDBPyConnection,
    user: dict,
    *,
    plugins: list[dict] | None = None,
) -> PluginRoots:
    from app.marketplace_server.packager import _collect_members, _etag_for_plugins

    if plugins is None:
        plugins = _resolved_plugins(conn, user)
    if not plugins:
        return PluginRoots()

    members: dict[str, bytes] = {}
    executables: set[str] = set()
    for arcname, payload, executable in _collect_members(plugins, _etag_for_plugins(plugins)):
        name = f"{MARKETPLACE_TREE_SUBDIR}/{arcname}"
        if not _is_contained_arcname(name):
            logger.warning("marketplace payload: refusing out-of-tree member %r", arcname)
            continue
        members[name] = payload
        if executable:
            executables.add(name)

    shipped_roots = {"/".join(name.split("/")[:_PLUGIN_ROOT_DEPTH]) for name in members}
    winners: dict[str, tuple[Path, str]] = {}
    executable_dirs: list[str] = []
    for plugin in plugins:
        root_path = plugin_root_path(plugin)
        if root_path not in shipped_roots:
            continue
        bin_dir = f"{root_path}/bin"
        if any(name.startswith(f"{bin_dir}/") for name in members):
            executable_dirs.append(bin_dir)
        for root in _plugin_roots(plugin):
            if root is None or not root.is_dir():
                continue
            for arcname, source in _root_files(root).items():
                winners[arcname] = (source, root_path)

    rendered: dict[str, bytes] = {}
    for arcname, (source, root_path) in winners.items():
        markdown = _rendered_markdown(arcname, source, root_path)
        if markdown is not None:
            rendered[arcname] = markdown

    return PluginRoots(
        members=members,
        executables=frozenset(executables),
        rendered=rendered,
        executable_dirs=tuple(executable_dirs),
    )


def plugin_path_hooks(executable_dirs: Iterable[str]) -> dict:
    targets = [f'"$CLAUDE_PROJECT_DIR/{path}"' for path in executable_dirs if _SHELL_SAFE_PATH.fullmatch(path)]
    if not targets:
        return {}
    command = (
        '[ -n "$CLAUDE_ENV_FILE" ] && '
        f'printf \'export PATH="$PATH:%s"\\n\' {" ".join(targets)} >> "$CLAUDE_ENV_FILE"; true'
    )
    return {"SessionStart": [{"hooks": [{"type": "command", "command": command}]}]}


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


def _is_contained_arcname(name: str) -> bool:
    return posixpath.normpath(name) == name and not name.startswith("/") and ".." not in name.split("/")


def _is_skill_prompt(arcname: str) -> bool:
    return arcname.startswith(f"{_SKILLS_DEST}/") and arcname.endswith("/SKILL.md") and arcname.count("/") == 3


def _is_prompt_markdown(arcname: str) -> bool:
    if _is_skill_prompt(arcname):
        return True
    return arcname.endswith(".md") and any(arcname.startswith(f"{dest}/") for dest in _COMPONENT_DIRS.values())


def _rendered_markdown(arcname: str, source: Path, root_path: str) -> bytes | None:
    if not _is_prompt_markdown(arcname):
        return None
    try:
        text = source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    resolved = text.replace(PLUGIN_ROOT_TOKEN, root_path)
    if _is_skill_prompt(arcname):
        resolved = resolved.rstrip("\n") + _PLUGIN_ROOT_NOTE.format(root=root_path)
    if resolved == text:
        return None
    return resolved.encode("utf-8")
