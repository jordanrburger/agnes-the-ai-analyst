"""A fake ``codex`` executable for adapter tests.

``install_shim(tmp_path)`` writes an executable script named ``codex`` into a
temp dir and returns ``(bin_dir, state_path)``. The state file path is baked
into the script text, so nothing leaks through the test process environment.
Every invocation's argv is appended (as JSON) to ``argv.log`` beside the state
file. The shim models only what the adapter uses, deterministically.
"""

from __future__ import annotations

import stat
import sys
from pathlib import Path

_SCRIPT = r"""#!{python}
import json, os, sys, tomllib
from pathlib import Path

STATE = Path({state!r})
ARGV_LOG = STATE.parent / "argv.log"
args = sys.argv[1:]
with ARGV_LOG.open("a") as fh:
    fh.write(json.dumps([sys.argv[0], *args]) + "\n")


def load():
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {{"marketplaces": {{}}, "installed": {{}}}}


def save(state):
    STATE.write_text(json.dumps(state))


def marketplace_name(directory):
    return json.loads((Path(directory) / ".claude-plugin" / "marketplace.json").read_text())["name"]


def plugin_version(directory, name):
    root = Path(directory)
    data = json.loads((root / ".claude-plugin" / "marketplace.json").read_text())
    for entry in data.get("plugins", []):
        if entry.get("name") == name:
            manifest = root / entry.get("source", "") / ".claude-plugin" / "plugin.json"
            if manifest.exists():
                return json.loads(manifest.read_text()).get("version", "")
            return entry.get("version", "")
    return None


state = load()
if args[:1] == ["--version"]:
    print("codex-cli 0.159.2")
elif args[:3] == ["plugin", "marketplace", "add"]:
    state["marketplaces"][marketplace_name(args[3])] = args[3]
    save(state)
elif args[:3] == ["plugin", "marketplace", "list"]:
    for name, directory in state["marketplaces"].items():
        print(name + "  " + directory)
elif args[:2] == ["plugin", "add"]:
    plugin, _, market = args[2].partition("@")
    directory = state["marketplaces"].get(market)
    version = plugin_version(directory, plugin) if directory else None
    if version is None:
        print("plugin not found: " + args[2], file=sys.stderr)
        sys.exit(1)
    state["installed"][args[2]] = {{"version": version, "installed": True, "enabled": True}}
    save(state)
elif args[:2] == ["plugin", "remove"]:
    state["installed"].pop(args[2], None)
    save(state)
elif args[:2] == ["plugin", "list"]:
    rows = []
    for pid, info in state["installed"].items():
        name, _, market = pid.partition("@")
        rows.append({{"pluginId": pid, "name": name, "marketplaceName": market, **info}})
    print(json.dumps({{"installed": rows, "available": []}}))
elif args[:2] == ["mcp", "get"]:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        table = tomllib.loads((home / "config.toml").read_text()).get("mcp_servers", {{}}).get(args[2])
    except OSError:
        table = None
    if table is None:
        print("No MCP server named " + args[2], file=sys.stderr)
        sys.exit(1)
    print(json.dumps({{"name": args[2], **table}}))
elif args[:1] == ["app-server"]:
    trust = state.get("hooks_trust", "untrusted")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        if msg.get("method") == "initialize":
            print(json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": {{"userAgent": "codex-shim"}}}}), flush=True)
        elif msg.get("method") == "hooks/list":
            hooks = []
            if "agnes-hooks@agnes-local" in state["installed"]:
                for event in ("session_start", "session_end"):
                    hooks.append({{
                        "key": "agnes-hooks@agnes-local:hooks/hooks.json:" + event + ":0:0",
                        "pluginId": "agnes-hooks@agnes-local",
                        "eventName": event,
                        "trustStatus": trust,
                        "currentHash": "sha256:shim",
                    }})
            reply = {{"jsonrpc": "2.0", "id": msg["id"], "result": {{"data": [{{"cwd": "", "hooks": hooks}}]}}}}
            print(json.dumps(reply), flush=True)
else:
    print("shim: unsupported: " + " ".join(args), file=sys.stderr)
    sys.exit(2)
"""


def install_shim(tmp_path: Path) -> tuple[Path, Path]:
    bin_dir = Path(tmp_path) / "shim-bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    state = Path(tmp_path) / "shim-state" / "state.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "codex"
    script.write_text(_SCRIPT.format(python=sys.executable, state=str(state)))
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return bin_dir, state
