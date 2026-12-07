from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from cli.lib.client_launch import resolve_client
from cli.lib.launcher_quote import quote_launcher
from cli.lib.marketplace import clone_dir, marketplace_name
from cli.lib.terminal_text import terminal_plain
from src.clients import CODEX
from src.process_group import kill_group, popen_group_kwargs

from . import _codex_workspace, _toml
from ._codex_hooks_plugin import (
    HOOKS_CONTRACT_VERSION,
    HOOKS_MARKETPLACE_DIR,
    HOOKS_MARKETPLACE_NAME,
    HOOKS_PLUGIN_ID,
    render_hooks_marketplace,
)
from .base import ArtifactState, Installed, Report

MCP_TABLE = "mcp_servers.agnes"
MCP_SERVER_TABLE = "mcp_servers.agnes_server"
MCP_SERVER_PATH = "/api/mcp/http"
HEADERS_SUBCOMMAND = "mcp headers"
LOCAL_TOOLS = (
    "query",
    "query_local",
    "pull",
    "snapshot_create",
    "snapshot_list",
    "snapshot_drop",
    "disk_info",
    "skills_show",
    "server_info",
    "catalog",
    "schema",
    "describe",
)
_LOGIN_HINT = "agnes auth login"
RAILS_BEGIN = "<!-- agnes:begin -->"
RAILS_END = "<!-- agnes:end -->"
_PLUGIN_TIMEOUT_S = 60.0
_LIST_TIMEOUT_S = 30.0
_REFRESH_HINT = "agnes refresh-marketplace --bootstrap"


def CODEX_HOME() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _config_path() -> Path:
    return CODEX_HOME() / "config.toml"


def _app_bundled_codex() -> list[Path]:
    if sys.platform != "darwin":
        return []
    bundle = Path("ChatGPT.app") / "Contents" / "Resources" / "codex"
    return [Path("/Applications") / bundle, Path.home() / "Applications" / bundle]


def _codex_cmd() -> list[str] | None:
    found = resolve_client("codex")
    if found:
        return [found]
    for candidate in _app_bundled_codex():
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return [str(candidate)]
    return None


def _run(args: list[str], *, timeout: float = _PLUGIN_TIMEOUT_S) -> subprocess.CompletedProcess | None:
    base = _codex_cmd()
    if base is None:
        return None
    try:
        return subprocess.run(
            [*base, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None


def _mentions(output: str, name: str) -> bool:
    import re

    return re.search(rf"(?<![\w./-]){re.escape(name)}(?![\w/-])", output) is not None


def _marketplace_registered(name: str) -> bool | None:
    result = _run(["plugin", "marketplace", "list"], timeout=_LIST_TIMEOUT_S)
    if result is None or result.returncode != 0:
        return None
    return _mentions(result.stdout or "", name)


def _register_marketplace(name: str, directory: Path) -> str | None:
    registered = _marketplace_registered(name)
    if registered is None:
        return "`codex plugin marketplace list` did not answer"
    if registered:
        return None
    result = _run(["plugin", "marketplace", "add", str(directory)])
    if result is None or result.returncode != 0:
        return ((result.stderr or result.stdout) if result else "codex did not answer").strip()[:200]
    return None


def _plugin_state() -> dict[str, dict] | None:
    result = _run(["plugin", "list", "--json"], timeout=_LIST_TIMEOUT_S)
    if result is None or result.returncode != 0:
        return None
    try:
        payload = json.loads(result.stdout or "{}")
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    out: dict[str, dict] = {}
    for key in ("installed", "available"):
        for entry in payload.get(key) or []:
            if not isinstance(entry, dict) or not entry.get("pluginId") or not entry.get("installed"):
                continue
            out[entry["pluginId"]] = {
                "version": entry.get("version"),
                "enabled": entry.get("enabled", True) is not False,
                "installed": True,
            }
    return out


def _add_plugin(plugin_id: str) -> str | None:
    result = _run(["plugin", "add", plugin_id])
    if result is None or result.returncode != 0:
        return ((result.stderr or result.stdout) if result else "codex did not answer").strip()
    return None


def _remove_plugin(plugin_id: str) -> str | None:
    result = _run(["plugin", "remove", plugin_id])
    if result is None or result.returncode != 0:
        return ((result.stderr or result.stdout) if result else "codex did not answer").strip()[:200]
    return None


_APP_SERVER_TIMEOUT_S = 10.0


def _app_server_hooks(cwd: Path) -> list[dict] | None:
    import queue
    import threading
    import time

    from cli.main import _cli_version

    base = _codex_cmd()
    if base is None:
        return None
    try:
        proc = subprocess.Popen(
            [*base, "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            **popen_group_kwargs(),
        )
    except OSError:
        return None
    lines: queue.Queue = queue.Queue()

    def pump() -> None:
        try:
            for line in proc.stdout:
                lines.put(line)
        except (OSError, ValueError):
            pass
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    try:
        requests = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "agnes", "version": _cli_version()}},
            },
            {"jsonrpc": "2.0", "method": "initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "hooks/list", "params": {"cwds": [str(cwd)]}},
        ]
        proc.stdin.write("".join(json.dumps(r) + "\n" for r in requests))
        proc.stdin.flush()
        deadline = time.monotonic() + _APP_SERVER_TIMEOUT_S
        while True:
            try:
                line = lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                return None
            if line is None:
                return None
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == 2:
                data = (message.get("result") or {}).get("data")
                if not isinstance(data, list) or not data or not isinstance(data[0], dict):
                    return None
                hooks = data[0].get("hooks")
                return [h for h in hooks if isinstance(h, dict)] if isinstance(hooks, list) else None
    except (OSError, ValueError):
        return None
    finally:
        kill_group(proc)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass


def _hooks_state() -> ArtifactState:
    installed = _plugin_state()
    if installed is None:
        return ArtifactState("codex", "hooks", "unknown", "`codex plugin list --json` did not answer")
    if HOOKS_PLUGIN_ID not in installed:
        return ArtifactState("codex", "hooks", "missing", "hooks plugin not installed")
    if not installed[HOOKS_PLUGIN_ID].get("enabled", True):
        return ArtifactState("codex", "hooks", "drifted", "hooks plugin disabled by user")
    hooks = _app_server_hooks(Path.home())
    if hooks is None:
        return ArtifactState("codex", "hooks", "unknown", "`codex app-server hooks/list` did not answer")
    ours = [h for h in hooks if h.get("pluginId") == HOOKS_PLUGIN_ID]
    if not ours:
        return ArtifactState("codex", "hooks", "unknown", "Codex reports no hooks for the Agnes plugin")
    pending = [h for h in ours if h.get("trustStatus") != "trusted"]
    if not pending:
        return ArtifactState("codex", "hooks", "ok", f"{len(ours)} hooks trusted")
    modified = any(h.get("trustStatus") == "modified" for h in pending)
    return ArtifactState(
        "codex",
        "hooks",
        "awaiting_review",
        f"{len(pending)} of {len(ours)} hooks not trusted" + (" (changed since reviewed)" if modified else ""),
        "run /hooks in Codex once",
    )


def _converge_hooks_plugin() -> ArtifactState:
    root = HOOKS_MARKETPLACE_DIR()
    render_hooks_marketplace(root)
    err = _register_marketplace(HOOKS_MARKETPLACE_NAME, root)
    if err:
        return ArtifactState("codex", "hooks", "unknown", f"hooks marketplace not registered: {err}")
    installed = _plugin_state()
    if installed is None:
        return ArtifactState("codex", "hooks", "unknown", "`codex plugin list --json` did not answer")
    info = installed.get(HOOKS_PLUGIN_ID)
    if info is not None and not info.get("enabled", True):
        return ArtifactState("codex", "hooks", "drifted", "hooks plugin disabled by user (not re-added)")
    if info is None or info.get("version") != HOOKS_CONTRACT_VERSION:
        err = _add_plugin(HOOKS_PLUGIN_ID)
        if err:
            return ArtifactState("codex", "hooks", "error", err[:200])
    return _hooks_state()


def _plugins_plan(manifest: dict[str, str], installed: dict[str, dict]) -> tuple[list[str], list[str], list[str]]:
    suffix = f"@{marketplace_name()}"
    to_add: list[str] = []
    disabled: list[str] = []
    for name, version in sorted(manifest.items()):
        pid = f"{name}{suffix}"
        info = installed.get(pid)
        if info is None or info.get("version") != version:
            if info is not None and not info.get("enabled", True):
                disabled.append(pid)
            else:
                to_add.append(pid)
        elif not info.get("enabled", True):
            disabled.append(pid)
    served = {f"{n}{suffix}" for n in manifest}
    to_remove = sorted(p for p in installed if p.endswith(suffix) and p not in served)
    return to_add, to_remove, disabled


_CODEX_MANIFEST_DIRS = (".codex-plugin", ".claude-plugin")
_REFUSED_HINT = "update Codex, or ask the plugin's curator to fix its plugin.json"


_MANIFEST_REFUSALS = (
    "missing or invalid plugin.json",
    "missing plugin.json",
    "failed to parse plugin.json",
    "invalid plugin version in plugin.json",
    "does not match marketplace plugin name",
)


def _is_manifest_refusal(err: str) -> bool:
    return any(marker in err for marker in _MANIFEST_REFUSALS)


def _refusal_reason(err: str) -> str:
    lines = [line.strip() for line in err.splitlines() if line.strip()]
    return terminal_plain(lines[-1] if lines else err)[:200]


def _expected_versions(served: dict[str, str]) -> dict[str, str]:
    root = clone_dir()
    manifest_path = root / ".claude-plugin" / "marketplace.json"
    try:
        entries = json.loads(manifest_path.read_text(encoding="utf-8")).get("plugins", [])
    except (OSError, ValueError, AttributeError):
        return dict(served)
    sources = {e.get("name"): e.get("source") for e in entries if isinstance(e, dict)}
    expected = dict(served)
    root_resolved = str(root.resolve())
    for name in served:
        source = sources.get(name)
        if not isinstance(source, str):
            continue
        candidates = (root / source / folder / "plugin.json" for folder in _CODEX_MANIFEST_DIRS)
        found = next((p for p in candidates if p.is_file()), None)
        if found is None:
            continue
        plugin_json = found.resolve()
        if not str(plugin_json).startswith(root_resolved):
            continue
        try:
            version = json.loads(plugin_json.read_text(encoding="utf-8")).get("version")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(version, str) and version:
            expected[name] = version
    return expected


def _reconcile_plugins(manifest: dict[str, str]) -> Report:
    installed = _plugin_state()
    if installed is None:
        return Report(
            rows=[
                ArtifactState("codex", "plugins", "unknown", "`codex plugin list --json` did not answer", _REFRESH_HINT)
            ]
        )
    to_add, to_remove, disabled = _plugins_plan(manifest, installed)
    failures: list[str] = []
    refused: list[str] = []
    for pid in to_add:
        err = _add_plugin(pid)
        if not err:
            continue
        if _is_manifest_refusal(err):
            refused.append(f"{pid}: {_refusal_reason(err)}")
        else:
            failures.append(f"{pid}: {terminal_plain(err)[:200]}")
    for pid in to_remove:
        err = _remove_plugin(pid)
        if err:
            failures.append(f"{pid}: {terminal_plain(err)}")
    refused_note = [f"Codex refused {'; '.join(refused)}"] if refused else []
    if failures:
        return Report(rows=[ArtifactState("codex", "plugins", "error", "; ".join(failures + refused_note))])
    notes = refused_note
    if disabled:
        notes = [f"disabled by user: {', '.join(disabled)} (not re-added)", *refused_note]
    if notes:
        hint = _REFUSED_HINT if refused else ""
        return Report(rows=[ArtifactState("codex", "plugins", "drifted", "; ".join(notes), hint)])
    detail = f"{len(manifest)} served; added {len(to_add)}, removed {len(to_remove)}"
    return Report(rows=[ArtifactState("codex", "plugins", "ok", detail)])


def _instructions_target() -> Path:
    override = CODEX_HOME() / "AGENTS.override.md"
    try:
        if override.read_text(encoding="utf-8").strip():
            return override
    except OSError:
        pass
    return CODEX_HOME() / "AGENTS.md"


def _upsert_rails(path: Path, content: str) -> str:
    from cli.lib.user_scope import upsert_rails_block

    return upsert_rails_block(path, content, RAILS_BEGIN, RAILS_END)


def _remove_rails(path: Path) -> str:
    from cli.lib.user_scope import remove_rails_block

    return remove_rails_block(path, RAILS_BEGIN, RAILS_END)


def _rails_state(path: Path, content: str) -> str:
    from cli.lib.user_scope import rails_block_state

    return rails_block_state(path, content, RAILS_BEGIN, RAILS_END)


def _launcher() -> str:
    from cli.commands.global_scope import _NO_LAUNCHER, _agnes_binary

    launcher = _agnes_binary()
    if launcher is None:
        raise RuntimeError(_NO_LAUNCHER)
    return launcher


def _mcp_body(*, required: bool) -> str:
    body = (
        f"command = {json.dumps(_launcher())}\n"
        'args = ["mcp"]\n'
        "startup_timeout_sec = 30\n"
        f"enabled_tools = {json.dumps(list(LOCAL_TOOLS))}\n"
    )
    return body + ("required = true\n" if required else "")


def _server_url() -> str | None:
    from cli.config import resolve_server_url

    origin = resolve_server_url()
    return f"{origin}{MCP_SERVER_PATH}" if origin else None


def _headers_helper() -> str:
    return f"{quote_launcher(_launcher())} {HEADERS_SUBCOMMAND}"


def _server_body(url: str) -> str:
    return f"url = {json.dumps(url)}\nhttp_headers_helper = {json.dumps(_headers_helper())}\nstartup_timeout_sec = 30\n"


def _server_is_ours(entry: dict) -> bool:
    helper = entry.get("http_headers_helper")
    return isinstance(helper, str) and helper.endswith(f" {HEADERS_SUBCOMMAND}")


def _is_plain_connector(entry: dict, url: str) -> bool:
    return set(entry) == {"url"} and entry.get("url") == url


def _write_mcp_table(required: bool) -> None:
    _toml.replace_table(_config_path(), MCP_TABLE, _mcp_body(required=required))


def _is_ours(entry: dict) -> bool:
    command = entry.get("command")
    if not isinstance(command, str) or entry.get("args") != ["mcp"]:
        return False
    from cli.commands.global_scope import is_agnes_mcp_command

    return is_agnes_mcp_command(command)


def _mcp_state(required: bool = False) -> ArtifactState:
    try:
        entry = _toml.table(_config_path(), MCP_TABLE)
    except _toml.TomlEditError as exc:
        return ArtifactState("codex", "mcp", "unknown", f"cannot parse {_config_path()}: {exc}")
    if entry is None:
        return ArtifactState("codex", "mcp", "missing", f"no [{MCP_TABLE}] in {_config_path()}")
    if not _is_ours(entry):
        return ArtifactState("codex", "mcp", "drifted", f"[{MCP_TABLE}] is not the agnes launcher")
    from cli.commands.global_scope import _agnes_binary, stale_registration

    command = entry["command"]
    if stale := stale_registration(command):
        return ArtifactState("codex", "mcp", "drifted", f"{stale}: {command}")
    if (
        entry.get("command") != _agnes_binary()
        or bool(entry.get("required", False)) != required
        or entry.get("enabled_tools") != list(LOCAL_TOOLS)
    ):
        return ArtifactState("codex", "mcp", "drifted", f"[{MCP_TABLE}] differs from what `agnes global enable` writes")
    return ArtifactState("codex", "mcp", "ok", f"[{MCP_TABLE}] in {_config_path()}")


def _converge_mcp(*, required: bool, force: bool) -> ArtifactState:
    path = _config_path()
    try:
        entry = _toml.table(path, MCP_TABLE)
    except _toml.TomlEditError as exc:
        return ArtifactState("codex", "mcp", "unknown", f"cannot parse {path}: {exc} — left untouched")
    if entry is not None and not _is_ours(entry) and not force:
        return ArtifactState(
            "codex",
            "mcp",
            "drifted",
            f"a [{MCP_TABLE}] table exists and is not ours; re-run with --force to replace",
        )
    before = _mcp_state(required)
    if before.state == "ok":
        return ArtifactState("codex", "mcp", "ok", "unchanged")
    from cli.commands.global_scope import _NO_LAUNCHER, _agnes_binary

    if _agnes_binary() is None:
        return ArtifactState("codex", "mcp", "error", f"{_NO_LAUNCHER}; [{MCP_TABLE}] left untouched")
    _write_mcp_table(required)
    return ArtifactState("codex", "mcp", "ok", "added" if entry is None else "updated")


def _remove_mcp() -> tuple[ArtifactState, str | None]:
    path = _config_path()
    try:
        entry = _toml.table(path, MCP_TABLE)
        if entry is None:
            return ArtifactState("codex", "mcp", "ok", "no entry"), None
        if not _is_ours(entry):
            return ArtifactState("codex", "mcp", "skipped", f"[{MCP_TABLE}] is not ours — left in place"), None
        _toml.remove_table(path, MCP_TABLE)
    except _toml.TomlEditError as exc:
        return ArtifactState("codex", "mcp", "error", f"cannot parse {path}: {exc}"), "mcp: config not parsable"
    return ArtifactState("codex", "mcp", "removed", f"[{MCP_TABLE}] removed"), None


def _no_server_row() -> ArtifactState:
    return ArtifactState("codex", "mcp_server", "missing", "no Agnes server configured", _LOGIN_HINT)


def _mcp_server_state() -> ArtifactState:
    url = _server_url()
    if url is None:
        return _no_server_row()
    try:
        entry = _toml.table(_config_path(), MCP_SERVER_TABLE)
    except _toml.TomlEditError as exc:
        return ArtifactState("codex", "mcp_server", "unknown", f"cannot parse {_config_path()}: {exc}")
    if entry is None:
        return ArtifactState("codex", "mcp_server", "missing", f"no [{MCP_SERVER_TABLE}] in {_config_path()}")
    if not _server_is_ours(entry):
        return ArtifactState("codex", "mcp_server", "drifted", f"[{MCP_SERVER_TABLE}] is not the agnes headers helper")
    if entry.get("url") != url or entry.get("http_headers_helper") != _headers_helper():
        return ArtifactState(
            "codex", "mcp_server", "drifted", f"[{MCP_SERVER_TABLE}] differs from what `agnes global enable` writes"
        )
    return ArtifactState("codex", "mcp_server", "ok", f"[{MCP_SERVER_TABLE}] in {_config_path()}")


def _converge_mcp_server(*, force: bool) -> ArtifactState:
    url = _server_url()
    if url is None:
        return _no_server_row()
    path = _config_path()
    try:
        entry = _toml.table(path, MCP_SERVER_TABLE)
    except _toml.TomlEditError as exc:
        return ArtifactState("codex", "mcp_server", "unknown", f"cannot parse {path}: {exc} — left untouched")
    if entry is not None and not _server_is_ours(entry) and not _is_plain_connector(entry, url) and not force:
        return ArtifactState(
            "codex",
            "mcp_server",
            "drifted",
            f"a [{MCP_SERVER_TABLE}] table exists and is not ours; re-run with --force to replace",
        )
    if _mcp_server_state().state == "ok":
        return ArtifactState("codex", "mcp_server", "ok", "unchanged")
    _toml.replace_table(path, MCP_SERVER_TABLE, _server_body(url))
    return ArtifactState("codex", "mcp_server", "ok", "added" if entry is None else "updated")


def _remove_mcp_server() -> tuple[ArtifactState, str | None]:
    path = _config_path()
    try:
        entry = _toml.table(path, MCP_SERVER_TABLE)
        if entry is None:
            return ArtifactState("codex", "mcp_server", "ok", "no entry"), None
        if not _server_is_ours(entry):
            return (
                ArtifactState("codex", "mcp_server", "skipped", f"[{MCP_SERVER_TABLE}] is not ours — left in place"),
                None,
            )
        _toml.remove_table(path, MCP_SERVER_TABLE)
    except _toml.TomlEditError as exc:
        return (
            ArtifactState("codex", "mcp_server", "error", f"cannot parse {path}: {exc}"),
            "mcp_server: config not parsable",
        )
    return ArtifactState("codex", "mcp_server", "removed", f"[{MCP_SERVER_TABLE}] removed"), None


def _guarded(capability: str, fn) -> list[ArtifactState]:
    try:
        out = fn()
    except Exception as exc:  # noqa: BLE001 — convergence must not abort
        return [ArtifactState("codex", capability, "unknown", str(exc))]
    return out if isinstance(out, list) else [out]


class Codex:
    definition = CODEX

    def detect(self) -> Installed | None:
        cmd = _codex_cmd()
        if cmd is None:
            return None
        result = _run(["--version"], timeout=_LIST_TIMEOUT_S)
        version = ""
        if result is not None and result.returncode == 0:
            version = (result.stdout or "").strip().rsplit(" ", 1)[-1]
        return Installed(binary=cmd[0], version=version, config_home=CODEX_HOME())

    @staticmethod
    def _not_detected() -> ArtifactState:
        return ArtifactState("codex", "client", "missing", "codex not found on PATH or in the ChatGPT app")

    def _manifest(self) -> dict[str, str] | None:
        from cli.commands import refresh_marketplace

        served = refresh_marketplace._read_marketplace_plugin_versions()
        return None if served is None else _expected_versions(served)

    def _converge_plugins(self) -> list[ArtifactState]:
        from cli.lib import marketplace

        manifest = self._manifest()
        if manifest is None:
            return [
                ArtifactState(
                    "codex",
                    "plugins",
                    "unknown",
                    f"no readable marketplace clone at {marketplace.clone_dir()}",
                    _REFRESH_HINT,
                )
            ]
        err = _register_marketplace(marketplace_name(), marketplace.clone_dir())
        if err:
            return [ArtifactState("codex", "plugins", "unknown", f"marketplace not registered: {err}", _REFRESH_HINT)]
        return _reconcile_plugins(manifest).rows

    def _converge_instructions(self) -> ArtifactState:
        from cli.lib.user_scope import load_global_rails_codex

        path = _instructions_target()
        outcome = _upsert_rails(path, load_global_rails_codex())
        state = "unknown" if outcome == "skipped_malformed" else "ok"
        return ArtifactState("codex", "instructions", state, f"{outcome}: {path}")

    def converge_global(self, *, want_hook: bool, cli_access: bool, mcp_required: bool, force: bool) -> Report:
        if self.detect() is None:
            return Report(rows=[self._not_detected()])
        rows: list[ArtifactState] = []
        rows += _guarded("plugins", self._converge_plugins)
        rows += _guarded("instructions", self._converge_instructions)
        rows += _guarded("mcp", lambda: _converge_mcp(required=mcp_required, force=force))
        rows += _guarded("mcp_server", lambda: _converge_mcp_server(force=force))
        rows += _guarded("hooks", lambda: self._converge_hooks(want_hook))
        rows += _guarded("cli_access", lambda: self._converge_cli_access(cli_access))
        return Report(rows=rows)

    @staticmethod
    def _converge_cli_access(wanted: bool) -> list[ArtifactState]:
        if wanted:
            return [_codex_workspace.global_cli_access(_config_path())]
        row = _codex_workspace.remove_global_cli_access(_config_path())
        return [] if row is None else [row]

    def _converge_hooks(self, want_hook: bool) -> ArtifactState:
        if want_hook:
            return _converge_hooks_plugin()
        installed = _plugin_state()
        if installed is not None and HOOKS_PLUGIN_ID in installed:
            err = _remove_plugin(HOOKS_PLUGIN_ID)
            if err:
                return ArtifactState("codex", "hooks", "error", err)
            return ArtifactState("codex", "hooks", "ok", "--no-hook: removed the previously installed hooks plugin")
        return ArtifactState("codex", "hooks", "disabled", "--no-hook / global_hook=false")

    def remove_global(self) -> Report:
        rows: list[ArtifactState] = []
        errors: list[str] = []

        instruction_rows: list[ArtifactState] = []
        for path in (CODEX_HOME() / "AGENTS.override.md", CODEX_HOME() / "AGENTS.md"):
            outcome = _remove_rails(path)
            if outcome == "skipped_malformed":
                errors.append(f"instructions: block left in {path}")
            if outcome != "absent":
                instruction_rows.append(
                    ArtifactState(
                        "codex",
                        "instructions",
                        "error" if outcome == "skipped_malformed" else "ok",
                        f"{outcome}: {path}",
                    )
                )
        rows.extend(instruction_rows or [ArtifactState("codex", "instructions", "ok", "absent")])

        row, err = _remove_mcp()
        rows.append(row)
        if err:
            errors.append(err)

        row, err = _remove_mcp_server()
        rows.append(row)
        if err:
            errors.append(err)

        try:
            access = _codex_workspace.remove_global_cli_access(_config_path())
        except Exception as exc:  # noqa: BLE001
            access = ArtifactState("codex", "cli_access", "error", f"{type(exc).__name__}: {exc}")
        if access is not None:
            rows.append(access)
            if access.state == "error":
                errors.append(f"cli_access: {access.detail}")

        marker = _codex_workspace.remove_root_marker(_config_path())
        rows.append(marker)
        if marker.state == "error":
            errors.append(f"project-root-markers: {marker.detail}")

        rows.extend(self._remove_plugins(errors))
        return Report(rows=rows, errors=errors)

    def _removable_plugin_ids(self, installed: dict[str, dict]) -> list[str]:
        return sorted(p for p in installed if p.endswith(f"@{marketplace_name()}") or p == HOOKS_PLUGIN_ID)

    def _remove_plugins(self, errors: list[str]) -> list[ArtifactState]:
        if _codex_cmd() is None:
            return [ArtifactState("codex", "plugins", "ok", "codex not on PATH — nothing removed through its CLI")]
        installed = _plugin_state()
        if installed is None:
            errors.append("plugins: could not be listed")
            return [ArtifactState("codex", "plugins", "unknown", "`codex plugin list --json` did not answer")]
        failed = []
        removed = []
        for pid in self._removable_plugin_ids(installed):
            err = _remove_plugin(pid)
            (failed if err else removed).append(pid)
        if failed:
            errors.append(f"plugins: {', '.join(failed)}")
            return [ArtifactState("codex", "plugins", "error", f"FAILED {', '.join(failed)}")]
        return [
            ArtifactState("codex", "plugins", "removed" if removed else "ok", ", ".join(removed) or "none installed")
        ]

    def status_global(self) -> list[ArtifactState]:
        from cli.config import load_config

        if self.detect() is None:
            return [self._not_detected()]
        cfg = load_config()
        rows: list[ArtifactState] = []
        rows += _guarded("plugins", self._status_plugins)
        rows += _guarded("instructions", self._status_instructions)
        rows += _guarded("mcp", lambda: _mcp_state(bool(cfg.get("codex_mcp_required", False))))
        rows += _guarded("mcp_server", _mcp_server_state)
        rows += _guarded("hooks", lambda: self._status_hooks(cfg))
        rows += _guarded(
            "cli_access",
            lambda: _codex_workspace.global_cli_access_state(
                _config_path(), wanted=bool(cfg.get("codex_cli_access", False))
            ),
        )
        return rows

    def _status_plugins(self) -> ArtifactState:
        manifest = self._manifest()
        installed = _plugin_state()
        if manifest is None or installed is None:
            return ArtifactState(
                "codex", "plugins", "unknown", "marketplace clone or `codex` CLI unavailable", _REFRESH_HINT
            )
        to_add, to_remove, disabled = _plugins_plan(manifest, installed)
        if disabled:
            return ArtifactState("codex", "plugins", "drifted", f"disabled by user: {', '.join(disabled)}")
        if to_add or to_remove:
            return ArtifactState(
                "codex", "plugins", "drifted", f"missing/stale: {to_add or '—'}; extra: {to_remove or '—'}"
            )
        return ArtifactState("codex", "plugins", "ok", f"{len(manifest)} served plugins current")

    def _status_instructions(self) -> ArtifactState:
        from cli.lib.user_scope import load_global_rails_codex

        path = _instructions_target()
        return ArtifactState("codex", "instructions", _rails_state(path, load_global_rails_codex()), str(path))

    def _status_hooks(self, cfg: dict) -> ArtifactState:
        row = _hooks_state()
        if row.state == "missing" and not cfg.get("global_hook", False):
            return ArtifactState("codex", "hooks", "disabled", "--no-hook / global_hook=false")
        return row

    def converge_workspace(self, workspace: Path, *, server_url: str) -> Report:
        return _codex_workspace.converge_files(workspace, server_url=server_url, user_config=_config_path())

    def remove_workspace(self, workspace: Path) -> Report:
        return _codex_workspace.remove_files(workspace)

    def status_workspace(self, workspace: Path) -> list[ArtifactState]:
        return _codex_workspace.status_files(workspace, user_config=_config_path())

    def session_files(self, workspace: Path) -> list[Path]:
        from . import _codex_sessions

        return _codex_sessions.session_files(workspace, CODEX_HOME())

    def launch_argv(self, workspace: Path) -> list[str]:
        return ["codex"]
