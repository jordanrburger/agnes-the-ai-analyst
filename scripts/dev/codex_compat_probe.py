#!/usr/bin/env python3
"""Codex CLI compatibility probe for the Agnes client adapter (spec 2026-09-30).

Run by hand on every new Codex release; needs a Codex CLI binary (install one
into a scratch dir: `npm install --prefix <dir> @openai/codex`) and writes
only under the work directory you pass. Never touches ~/.codex or ~/.agents.

Every test builds its own throwaway HOME (so neither ~/.codex nor ~/.agents of
the real user is read or written) and asserts on structured output, not on
substring presence in a whole dump:

- skills     -> the `<skills_instructions>` developer block of `codex debug prompt-input`
- docs       -> the `# AGENTS.md instructions` user block
- hooks      -> files the hook command itself writes, plus app-server `hooks/list`
- plugins    -> `codex plugin list --json`
- mcp        -> `codex mcp list --json` / `get --json`

No model call succeeds: `codex exec` runs without credentials, the request
ends 401, and the lifecycle hooks (SessionStart, UserPromptSubmit, SessionEnd)
still fire — which is all the hook tests need.

Usage: probe.py <codex-binary> <workdir> [test-name-prefix ...]
"""

from __future__ import annotations

import json
import os
import select
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

CX = sys.argv[1]
WORK = Path(sys.argv[2]).resolve()
ONLY = sys.argv[3:]
RESULTS: list[dict] = []


def fresh(name: str) -> tuple[Path, Path]:
    """(home, base) — an empty HOME and a sibling dir for fixtures."""
    base = WORK / name
    if base.exists():
        shutil.rmtree(base)
    home = base / "home"
    (home / ".codex").mkdir(parents=True)
    return home, base


def env(home: Path) -> dict:
    e = {k: v for k, v in os.environ.items() if not k.startswith(("CODEX", "OPENAI", "CLAUDE"))}
    e["HOME"] = str(home)
    e["CODEX_HOME"] = str(home / ".codex")
    return e


def cx(args: list[str], home: Path, cwd: Path | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    p = subprocess.Popen(
        [CX, *args],
        cwd=str(cwd or home),
        env=env(home),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        out, err = p.communicate()
        err += "\n[probe] TIMEOUT"
    return subprocess.CompletedProcess(args, p.returncode, out, err)


def marker(tag: str) -> str:
    return f"{tag}-{uuid.uuid4().hex[:10]}"


def prompt_input(home: Path, cwd: Path) -> dict:
    """Structured view of what Codex would send to the model from `cwd`."""
    r = cx(["debug", "prompt-input"], home, cwd)
    try:
        items = json.loads(r.stdout)
    except json.JSONDecodeError:
        return {
            "error": (r.stdout + r.stderr)[-600:],
            "skills": "",
            "docs": "",
            "all": "",
        }
    skills = docs = ""
    texts = []
    for it in items:
        for c in it.get("content", []):
            t = c.get("text", "")
            texts.append(t)
            if t.startswith("<skills_instructions>"):
                skills = t
            if t.startswith("# AGENTS.md instructions"):
                docs = t
    entries = skills.split("### Available skills", 1)[-1] if "### Available skills" in skills else skills
    return {
        "skills": skills,
        "skill_entries": entries,
        "docs": docs,
        "all": "\n".join(texts),
    }


def hooks_list(home: Path, cwd: Path) -> list[dict]:
    p = subprocess.Popen(
        [CX, "app-server"],
        cwd=str(cwd),
        env=env(home),
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )

    def send(o):
        p.stdin.write(json.dumps(o) + "\n")
        p.stdin.flush()

    def recv(want_id, t=15):
        end = time.time() + t
        while time.time() < end:
            r, _, _ = select.select([p.stdout], [], [], 0.5)
            if r:
                line = p.stdout.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if msg.get("id") == want_id:
                    return msg
        return {}

    try:
        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "probe", "version": "0"}},
            }
        )
        recv(1)
        send({"jsonrpc": "2.0", "method": "initialized"})
        send(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "hooks/list",
                "params": {"cwds": [str(cwd)]},
            }
        )
        msg = recv(2)
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    data = (msg.get("result") or {}).get("data") or []
    return data[0]["hooks"] if data else []


def exec_session(
    home: Path, cwd: Path, extra: list[str] | None = None, timeout: int = 90
) -> subprocess.CompletedProcess:
    """One unauthenticated `codex exec`; hooks fire, the model call 401s."""
    return cx(
        ["exec", "--skip-git-repo-check", *(extra or []), "probe prompt"],
        home,
        cwd,
        timeout=timeout,
    )


def hook_cmd(out: Path) -> str:
    return f"/bin/sh -c 'cat > {out}'"


def write_hooks(path: Path, events: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"hooks": {ev: [{"hooks": [{"type": "command", "command": cmd}]}] for ev, cmd in events.items()}},
            indent=1,
        )
    )


def make_marketplace(root: Path, m: dict[str, str], version: str = "1.0.0") -> Path:
    """A Claude-format marketplace shaped like the one Agnes serves."""
    mk = root / "agnes"
    full = mk / "plugins" / "agnes-x-full"
    lite = mk / "plugins" / "agnes-x-lite"
    for d in (
        mk / ".claude-plugin",
        full / ".claude-plugin",
        full / "skills" / "full-skill",
        full / "commands",
        full / "agents",
        full / "hooks",
        lite / ".claude-plugin",
        lite / "skills" / "lite-skill",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (mk / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "agnes",
                "owner": {"name": "Agnes"},
                "plugins": [
                    {
                        "name": "full",
                        "source": "./plugins/agnes-x-full",
                        "version": version,
                        "description": "full",
                    },
                    {
                        "name": "lite",
                        "source": "./plugins/agnes-x-lite",
                        "version": "1.0.0",
                        "description": "lite",
                    },
                ],
            },
            indent=1,
        )
    )
    (full / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "full", "version": version, "description": "full"})
    )
    (lite / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "lite", "version": "1.0.0", "description": "lite"})
    )
    (full / "skills" / "full-skill" / "SKILL.md").write_text(
        f"---\nname: full-skill\ndescription: {m['skill']} skill.\n---\nbody\n"
    )
    (lite / "skills" / "lite-skill" / "SKILL.md").write_text(
        f"---\nname: lite-skill\ndescription: {m['lite']} skill.\n---\nbody\n"
    )
    (full / "commands" / "full-cmd.md").write_text(f"---\ndescription: {m['command']} command\n---\nDo it.\n")
    (full / "agents" / "full-agent.md").write_text(
        f"---\nname: full-agent\ndescription: {m['agent']} agent\n---\nYou are.\n"
    )
    (full / "hooks" / "hooks.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "SessionStart": [
                        {
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": hook_cmd(root / "plugin-hook.json"),
                                }
                            ]
                        }
                    ]
                }
            }
        )
    )
    (full / ".mcp.json").write_text(json.dumps({"mcpServers": {m["mcp"]: {"command": "/bin/echo", "args": ["x"]}}}))
    return mk


def plugin_state(home: Path) -> dict[str, dict]:
    r = cx(["plugin", "list", "--json"], home)
    try:
        d = json.loads(r.stdout)
    except json.JSONDecodeError:
        return {}
    return {p["pluginId"]: p for p in d.get("installed", [])}


def record(name: str, claim: str, ok: bool | None, evidence: dict) -> None:
    status = {True: "PASS", False: "FAIL", None: "INFO"}[ok]
    RESULTS.append({"test": name, "claim": claim, "status": status, "evidence": evidence})
    print(f"[{status}] {name}: {claim}")
    for k, v in evidence.items():
        print(f"         {k} = {v}")
    sys.stdout.flush()


def test(fn):
    fn._is_test = True
    return fn


@test
def t01_marketplace_local_claude_format():
    home, base = fresh("t01")
    m = {k: marker(k.upper()) for k in ("skill", "lite", "command", "agent", "mcp")}
    mk = make_marketplace(base, m)
    a1 = cx(["plugin", "marketplace", "add", str(mk)], home)
    a2 = cx(["plugin", "marketplace", "add", str(mk)], home)
    cfg = (home / ".codex" / "config.toml").read_text()
    avail = json.loads(cx(["plugin", "list", "--json", "--available"], home).stdout or "{}")
    names = sorted(p["pluginId"] for p in avail.get("available", []))
    record(
        "t01a",
        "A local directory with only .claude-plugin/marketplace.json registers as marketplace `agnes`",
        a1.returncode == 0 and "[marketplaces.agnes]" in cfg and 'source_type = "local"' in cfg,
        {"rc": a1.returncode, "available": names},
    )
    record(
        "t01b",
        "Re-adding the same marketplace is idempotent (no error, one config entry)",
        a2.returncode == 0
        and cfg.count("[marketplaces.agnes]") == 1
        and (home / ".codex" / "config.toml").read_text().count("[marketplaces.agnes]") == 1,
        {"rc2": a2.returncode, "out2": (a2.stdout + a2.stderr).strip()[-160:]},
    )


@test
def t02_plugin_lifecycle_and_content():
    home, base = fresh("t02")
    m = {k: marker(k.upper()) for k in ("skill", "lite", "command", "agent", "mcp")}
    mk = make_marketplace(base, m)
    cx(["plugin", "marketplace", "add", str(mk)], home)
    plain = base / "plain-dir"
    plain.mkdir()
    before = prompt_input(home, plain)
    add = cx(["plugin", "add", "full@agnes"], home)
    add2 = cx(["plugin", "add", "full@agnes"], home)
    st = plugin_state(home)
    after = prompt_input(home, plain)
    record(
        "t02a",
        "`codex plugin add` installs non-interactively and `plugin list --json` reports version + enabled",
        add.returncode == 0
        and st.get("full@agnes", {}).get("version") == "1.0.0"
        and st["full@agnes"].get("enabled") is True,
        {
            "rc": add.returncode,
            "state": {k: st.get("full@agnes", {}).get(k) for k in ("version", "installed", "enabled")},
            "re-add rc": add2.returncode,
        },
    )
    record(
        "t02b",
        "A plugin skill is listed in a plain directory (no git, no project files) only after install",
        m["skill"] not in before["skill_entries"] and m["skill"] in after["skill_entries"],
        {
            "before": m["skill"] in before["skill_entries"],
            "after": m["skill"] in after["skill_entries"],
        },
    )
    record(
        "t02c",
        "A Claude plugin `commands/*.md` becomes a skill in Codex",
        m["command"] in after["skill_entries"],
        {
            "in_skill_entries": m["command"] in after["skill_entries"],
            "migrated_dir": sorted(
                p.name
                for p in (home / ".codex/plugins/cache/agnes/full/1.0.0/.codex-plugin/migrated-command-skills").glob(
                    "*"
                )
            )
            if (home / ".codex/plugins/cache/agnes/full/1.0.0/.codex-plugin").exists()
            else None,
        },
    )
    mcp = json.loads(cx(["mcp", "list", "--json"], home).stdout or "[]")
    mcp_names = [s.get("name") for s in mcp] if isinstance(mcp, list) else list(mcp)
    record(
        "t02d",
        "A plugin's .mcp.json server is registered with Codex",
        m["mcp"] in mcp_names,
        {"mcp_servers": mcp_names},
    )
    record(
        "t02e",
        "A plugin's agents/*.md is NOT surfaced in the prompt (no Codex agent role created)",
        None,
        {
            "agent_marker_in_prompt": m["agent"] in after["all"],
            "codex_agents_dir": sorted(
                str(p.relative_to(home)) for p in (home / ".codex").rglob("*.toml") if "agents" in p.parts
            ),
        },
    )
    record(
        "t02f",
        "A marketplace plugin that was not installed contributes no skills",
        m["lite"] not in after["skill_entries"],
        {"lite_visible": m["lite"] in after["skill_entries"]},
    )


@test
def t03_plugin_update_prune_optout():
    home, base = fresh("t03")
    m = {k: marker(k.upper()) for k in ("skill", "lite", "command", "agent", "mcp")}
    mk = make_marketplace(base, m)
    cx(["plugin", "marketplace", "add", str(mk)], home)
    cx(["plugin", "add", "full@agnes"], home)
    cx(["plugin", "add", "lite@agnes"], home)
    plain = base / "plain-dir"
    plain.mkdir()
    m2 = dict(m, skill=marker("SKILLV2"))
    make_marketplace(base, m2, version="1.1.0")
    s_noop = plugin_state(home)["full@agnes"]["version"]
    p_noop = prompt_input(home, plain)
    up = cx(["plugin", "marketplace", "upgrade"], home)
    s_up = plugin_state(home)["full@agnes"]["version"]
    cx(["plugin", "add", "full@agnes"], home)
    s_add = plugin_state(home)["full@agnes"]["version"]
    p_add = prompt_input(home, plain)
    record(
        "t03a",
        "A version bump in the local marketplace is NOT picked up by itself nor by `marketplace upgrade`; re-running `plugin add` updates",
        s_noop == "1.0.0"
        and s_up == "1.0.0"
        and s_add == "1.1.0"
        and m["skill"] in p_noop["skill_entries"]
        and m2["skill"] in p_add["skill_entries"]
        and m["skill"] not in p_add["skill_entries"],
        {
            "after_bump": s_noop,
            "after_marketplace_upgrade": s_up,
            "upgrade_out": (up.stdout + up.stderr).strip()[-80:],
            "after_plugin_add": s_add,
        },
    )
    cfgp = home / ".codex" / "config.toml"
    cfg = cfgp.read_text()
    cfgp.write_text(
        cfg.replace(
            '[plugins."lite@agnes"]\nenabled = true',
            '[plugins."lite@agnes"]\nenabled = false',
        )
    )
    p_dis = prompt_input(home, plain)
    st_dis = plugin_state(home).get("lite@agnes", {})
    cx(["plugin", "add", "lite@agnes"], home)
    st_re = plugin_state(home).get("lite@agnes", {})
    record(
        "t03b",
        "`enabled = false` hides the plugin's skills; a later `plugin add` of the same plugin re-enables it (an opt-out does not survive a blind reconcile)",
        None,
        {
            "skills_hidden_when_disabled": m["lite"] not in p_dis["skill_entries"],
            "state_disabled": {k: st_dis.get(k) for k in ("installed", "enabled")},
            "state_after_re_add": {k: st_re.get(k) for k in ("installed", "enabled")},
        },
    )
    mj = mk / ".claude-plugin" / "marketplace.json"
    d = json.loads(mj.read_text())
    d["plugins"] = [p for p in d["plugins"] if p["name"] != "lite"]
    mj.write_text(json.dumps(d))
    shutil.rmtree(mk / "plugins" / "agnes-x-lite")
    rm = cx(["plugin", "remove", "lite@agnes"], home)
    st = plugin_state(home)
    record(
        "t03c",
        "`plugin remove` works for a plugin that no longer exists in the marketplace (prune)",
        rm.returncode == 0 and "lite@agnes" not in st and "lite@agnes" not in cfgp.read_text(),
        {
            "rc": rm.returncode,
            "out": (rm.stdout + rm.stderr).strip()[-120:],
            "installed_now": sorted(st),
        },
    )


@test
def t04_mcp_registration():
    home, base = fresh("t04")
    a1 = cx(["mcp", "add", "agnes", "--", "/opt/x/agnes", "mcp"], home)
    a2 = cx(["mcp", "add", "agnes", "--", "/opt/y/agnes", "mcp"], home)
    got = json.loads(cx(["mcp", "get", "agnes", "--json"], home).stdout or "{}")
    cfg = (home / ".codex" / "config.toml").read_text()
    rm = cx(["mcp", "remove", "agnes"], home)
    after = cx(["mcp", "get", "agnes", "--json"], home)
    record(
        "t04a",
        "`codex mcp add <name> -- <cmd>` registers a stdio server; re-adding the same name replaces it; `get --json` is machine-readable",
        a1.returncode == 0
        and a2.returncode == 0
        and got.get("transport", {}).get("command") == "/opt/y/agnes"
        and cfg.count("[mcp_servers.agnes]") == 1,
        {
            "rc": [a1.returncode, a2.returncode],
            "transport": got.get("transport"),
            "entries": cfg.count("[mcp_servers.agnes]"),
            "startup_timeout_sec": got.get("startup_timeout_sec"),
        },
    )
    record(
        "t04b",
        "`codex mcp remove` deletes the entry; `get` then fails",
        rm.returncode == 0
        and after.returncode != 0
        and "[mcp_servers.agnes]" not in (home / ".codex" / "config.toml").read_text(),
        {"rm_rc": rm.returncode, "get_rc_after": after.returncode},
    )


@test
def t05_global_instructions():
    home, base = fresh("t05")
    g, o = marker("GLOBAL"), marker("OVERRIDE")
    plain = base / "plain-dir"
    plain.mkdir()
    (home / ".codex" / "AGENTS.md").write_text(f"<!-- agnes:begin -->\n{g}\n<!-- agnes:end -->\n")
    p1 = prompt_input(home, plain)
    (home / ".codex" / "AGENTS.override.md").write_text(f"{o}\n")
    p2 = prompt_input(home, plain)
    (home / ".codex" / "AGENTS.override.md").write_text("")
    p3 = prompt_input(home, plain)
    record(
        "t05a",
        "~/.codex/AGENTS.md is loaded in a plain directory",
        g in p1["docs"],
        {"global_loaded": g in p1["docs"]},
    )
    record(
        "t05b",
        "A non-empty ~/.codex/AGENTS.override.md REPLACES AGENTS.md (a block written to AGENTS.md is then dead); an empty override does not",
        o in p2["docs"] and g not in p2["docs"] and g in p3["docs"],
        {
            "with_override": {"override": o in p2["docs"], "global": g in p2["docs"]},
            "empty_override_global": g in p3["docs"],
        },
    )


def _workspace(base: Path, m: dict[str, str]) -> Path:
    ws = base / "ws"
    (ws / ".agents" / "skills" / "ws-skill").mkdir(parents=True)
    (ws / ".agents" / "skills" / "ws-skill" / "SKILL.md").write_text(
        f"---\nname: ws-skill\ndescription: {m['wskill']} skill.\n---\nbody\n"
    )
    (ws / "AGENTS.md").write_text(m["wdoc"] + "\n")
    proj = ws / "projects" / "cat" / "proj"
    proj.mkdir(parents=True)
    (proj / "AGENTS.md").write_text(m["pdoc"] + "\n")
    return ws


def _view(home: Path, cwd: Path, m: dict[str, str]) -> dict:
    p = prompt_input(home, cwd)
    return {
        "root_doc": m["wdoc"] in p["docs"],
        "project_doc": m["pdoc"] in p["docs"],
        "root_skill": m["wskill"] in p["skill_entries"],
    }


@test
def t06_non_git_workspace_root_detection():
    home, base = fresh("t06")
    m = {k: marker(k.upper()) for k in ("wskill", "wdoc", "pdoc")}
    ws = _workspace(base, m)
    proj = ws / "projects" / "cat" / "proj"
    at_root = _view(home, ws, m)
    nested_default = _view(home, proj, m)
    record(
        "t06a",
        "In a non-git workspace, Codex started at the ROOT sees the root AGENTS.md and root .agents/skills",
        at_root["root_doc"] and at_root["root_skill"],
        at_root,
    )
    record(
        "t06b",
        "Started in a NESTED project folder (default config) it sees neither the root AGENTS.md nor the root skills",
        nested_default == {"root_doc": False, "project_doc": True, "root_skill": False},
        nested_default,
    )
    (ws / ".agnes").mkdir()
    (home / ".codex" / "config.toml").write_text('project_root_markers = [".git", ".agnes"]\n')
    nested_marker = _view(home, proj, m)
    record(
        "t06c",
        'With user-config `project_root_markers = [".git", ".agnes"]` and `.agnes/` at the root, the nested folder sees root doc + nested doc + root skills',
        nested_marker == {"root_doc": True, "project_doc": True, "root_skill": True},
        nested_marker,
    )
    repo = base / "repo"
    (repo / "sub").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    rdoc = marker("REPODOC")
    (repo / "AGENTS.md").write_text(rdoc + "\n")
    pr = prompt_input(home, repo / "sub")
    record(
        "t06d",
        "A normal git repository still resolves its root under the custom marker list",
        rdoc in pr["docs"],
        {"repo_root_doc_from_subdir": rdoc in pr["docs"]},
    )
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    nested_git = _view(home, proj, m)
    record(
        "t06e",
        "A project folder that is its own git repo inside the workspace stops at its own root (nearest marker wins): workspace doc/skills are not inherited",
        None,
        nested_git,
    )


@test
def t07_marker_collision_with_home_dot_agnes():
    """~/.agnes already exists on every Agnes machine (marketplace clone). If
    `.agnes` is a project-root marker, does $HOME become the project root of
    every non-git folder beneath it?"""
    home, base = fresh("t07")
    hdoc, hskill = marker("HOMEDOC"), marker("HOMEPROJSKILL")
    (home / ".agnes" / "marketplace").mkdir(parents=True)
    (home / "AGENTS.md").write_text(hdoc + "\n")
    (home / ".agents" / "skills" / "home-skill").mkdir(parents=True)
    (home / ".agents" / "skills" / "home-skill" / "SKILL.md").write_text(
        f"---\nname: home-skill\ndescription: {hskill} skill.\n---\nbody\n"
    )
    (home / ".codex" / "hooks.json").write_text("{}")
    rnd = home / "Documents" / "random-folder"
    rnd.mkdir(parents=True)
    (home / ".codex" / "config.toml").write_text('project_root_markers = [".git"]\n')
    base_view = prompt_input(home, rnd)
    (home / ".codex" / "config.toml").write_text('project_root_markers = [".git", ".agnes"]\n')
    dir_marker = prompt_input(home, rnd)
    record(
        "t07a",
        "HAZARD: with marker `.agnes`, an unrelated non-git folder under $HOME resolves $HOME as its project root (because ~/.agnes exists) and loads $HOME/AGENTS.md",
        None,
        {
            "home_doc_loaded_default_markers": hdoc in base_view["docs"],
            "home_doc_loaded_with_.agnes_marker": hdoc in dir_marker["docs"],
        },
    )
    out = {}
    for label, mk_value, create in (
        (
            "path-with-slash",
            ".agnes/workspace.json",
            lambda ws: (
                (ws / ".agnes").mkdir(exist_ok=True),
                (ws / ".agnes" / "workspace.json").write_text("{}"),
            ),
        ),
        (
            "distinct-file",
            ".agnes-workspace",
            lambda ws: (ws / ".agnes-workspace").write_text("{}"),
        ),
        (
            "distinct-dir",
            ".agnes-workspace.d",
            lambda ws: (ws / ".agnes-workspace.d").mkdir(exist_ok=True),
        ),
    ):
        h2, b2 = fresh(f"t07-{label}")
        (h2 / ".agnes" / "marketplace").mkdir(parents=True)
        (h2 / "AGENTS.md").write_text(hdoc + "\n")
        m = {k: marker(k.upper()) for k in ("wskill", "wdoc", "pdoc")}
        ws = _workspace(h2 / "Work", m)
        create(ws)
        r2 = h2 / "Documents" / "random-folder"
        r2.mkdir(parents=True)
        (h2 / ".codex" / "config.toml").write_text('project_root_markers = [".git", ' + json.dumps(mk_value) + "]\n")
        v = _view(h2, ws / "projects" / "cat" / "proj", m)
        out[label] = {
            "marker": mk_value,
            "nested_sees_root": v["root_doc"] and v["root_skill"],
            "home_doc_leaks_into_random_folder": hdoc in prompt_input(h2, r2)["docs"],
        }
    ok = [k for k, v in out.items() if v["nested_sees_root"] and not v["home_doc_leaks_into_random_folder"]]
    record(
        "t07b",
        "A marker that does not collide with ~/.agnes makes the nested folder see the workspace root without turning $HOME into a project root",
        bool(ok),
        {"candidates": out, "working": ok},
    )


@test
def t08_instruction_size_budget():
    home, base = fresh("t08")
    ws = base / "ws"
    ws.mkdir()
    g_head, g_tail = marker("GHEAD"), marker("GTAIL")
    w_head, w_mid, w_tail = marker("WHEAD"), marker("WMID"), marker("WTAIL")
    (home / ".codex" / "AGENTS.md").write_text(g_head + "\n" + "g" * 2000 + "\n" + g_tail + "\n")
    (ws / "AGENTS.md").write_text(
        w_head + "\n" + ("x" * 99 + "\n") * 180 + w_mid + "\n" + ("y" * 99 + "\n") * 220 + w_tail + "\n"
    )
    p = prompt_input(home, ws)
    record(
        "t08",
        "Instruction files share one byte budget (default 32 KiB): content past it is silently cut",
        None,
        {
            "global_head": g_head in p["docs"],
            "global_tail": g_tail in p["docs"],
            "ws_head": w_head in p["docs"],
            "ws_at_18KiB": w_mid in p["docs"],
            "ws_tail_at_40KiB": w_tail in p["docs"],
            "docs_block_bytes": len(p["docs"].encode()),
        },
    )


@test
def t09_user_hooks_trust_gate_and_payload():
    home, base = fresh("t09")
    ws = base / "ws"
    ws.mkdir()
    out = {ev: base / f"{ev}.json" for ev in ("SessionStart", "UserPromptSubmit", "SessionEnd", "Stop")}
    write_hooks(home / ".codex" / "hooks.json", {ev: hook_cmd(p) for ev, p in out.items()})
    listed = hooks_list(home, ws)
    exec_session(home, ws)
    fired_untrusted = sorted(ev for ev, p in out.items() if p.exists())
    record(
        "t09a",
        "Un-reviewed user hooks in ~/.codex/hooks.json do NOT run, and nothing on stdout/stderr says so",
        fired_untrusted == [] and all(h["trustStatus"] == "untrusted" for h in listed),
        {
            "fired": fired_untrusted,
            "hooks_list": [(h["eventName"], h["trustStatus"], h["timeoutSec"]) for h in listed],
        },
    )
    r = exec_session(home, ws, ["--dangerously-bypass-hook-trust"])
    fired = sorted(ev for ev, p in out.items() if p.exists())
    payloads = {ev: json.loads(p.read_text()) for ev, p in out.items() if p.exists()}
    record(
        "t09b",
        "With trust bypassed, SessionStart / UserPromptSubmit / SessionEnd fire even though the model call fails (no credentials)",
        {"SessionStart", "UserPromptSubmit", "SessionEnd"} <= set(fired),
        {"fired": fired, "exec_tail": (r.stdout + r.stderr).strip()[-110:]},
    )
    keys = {ev: sorted(p) for ev, p in payloads.items()}
    tp = payloads.get("SessionEnd", {}).get("transcript_path", "")
    usage_like = sorted(
        {k for p in payloads.values() for k in p if "token" in k.lower() or "usage" in k.lower() or "cost" in k.lower()}
    )
    record(
        "t09c",
        "SessionEnd payload carries session_id, cwd and a transcript_path that exists under $CODEX_HOME/sessions; no payload carries token usage",
        bool(tp)
        and Path(tp).exists()
        and str(home / ".codex" / "sessions") in tp
        and not usage_like
        and payloads["SessionEnd"].get("cwd") == str(ws),
        {
            "payload_keys": keys,
            "transcript_exists": Path(tp).exists() if tp else None,
            "transcript_rel": tp.replace(str(home), "~") if tp else None,
            "usage_like_keys": usage_like,
        },
    )
    if tp and Path(tp).exists():
        first = json.loads(Path(tp).read_text().splitlines()[0])
        pl = first.get("payload", {})
        record(
            "t09d",
            "The rollout's first record is session_meta with id == hook session_id and cwd == the session folder",
            first.get("type") == "session_meta"
            and pl.get("id") == payloads["SessionEnd"]["session_id"]
            and pl.get("cwd") == str(ws),
            {
                "type": first.get("type"),
                "id_matches": pl.get("id") == payloads["SessionEnd"]["session_id"],
                "cwd_matches": pl.get("cwd") == str(ws),
                "originator": pl.get("originator"),
                "cli_version": pl.get("cli_version"),
            },
        )


@test
def t10_hook_trust_record_and_stability():
    """Where trust lives, what it is keyed on, and what invalidates it."""
    home, base = fresh("t10")
    ws = base / "ws"
    ws.mkdir()
    script = base / "agnes-hook.sh"
    out = base / "fired.txt"
    script.write_text(f"#!/bin/sh\necho v1 >> {out}\n")
    script.chmod(0o755)
    hooks_path = home / ".codex" / "hooks.json"
    write_hooks(hooks_path, {"SessionStart": str(script)})
    h = hooks_list(home, ws)[0]
    cfg = home / ".codex" / "config.toml"
    cfg.write_text("[hooks.state." + json.dumps(h["key"]) + "]\ntrusted_hash = " + json.dumps(h["currentHash"]) + "\n")
    h2 = hooks_list(home, ws)[0]
    exec_session(home, ws)
    ran_trusted = out.exists() and out.read_text().count("v1") == 1
    record(
        "t10a",
        'Trust is a `[hooks.state."<key>"] trusted_hash` row in config.toml; with the row present the hook runs without any prompt',
        h2["trustStatus"] == "trusted" and ran_trusted,
        {
            "key_shape": h["key"].replace(str(home), "~"),
            "status_after_row": h2["trustStatus"],
            "ran": ran_trusted,
        },
    )
    script.write_text(f"#!/bin/sh\necho v2 >> {out}\n")
    h3 = hooks_list(home, ws)[0]
    exec_session(home, ws)
    record(
        "t10b",
        "Changing the SCRIPT behind an unchanged command string keeps the hook trusted (hash covers the definition, not the target)",
        h3["trustStatus"] == "trusted" and h3["currentHash"] == h["currentHash"] and "v2" in out.read_text(),
        {
            "status": h3["trustStatus"],
            "hash_same": h3["currentHash"] == h["currentHash"],
            "v2_ran": "v2" in out.read_text(),
        },
    )
    write_hooks(hooks_path, {"SessionStart": f"{script} --flag"})
    h4 = hooks_list(home, ws)[0]
    record(
        "t10c",
        "Changing the command string invalidates trust",
        h4["trustStatus"] != "trusted" and h4["currentHash"] != h["currentHash"],
        {
            "status": h4["trustStatus"],
            "hash_same": h4["currentHash"] == h["currentHash"],
        },
    )
    hooks_path.write_text(
        json.dumps(
            {
                "hooks": {
                    "SessionStart": [
                        {"hooks": [{"type": "command", "command": "/usr/bin/true"}]},
                        {"hooks": [{"type": "command", "command": str(script)}]},
                    ]
                }
            }
        )
    )
    hs = hooks_list(home, ws)
    ours = [x for x in hs if x["command"] == str(script)][0]
    record(
        "t10d",
        "The trust key is positional (`<file>:<event>:<group>:<index>`): inserting another hook before ours changes the key and drops trust although our definition is unchanged",
        None,
        {
            "our_key": ours["key"].replace(str(home), "~"),
            "status": ours["trustStatus"],
            "hash_same": ours["currentHash"] == h["currentHash"],
        },
    )
    hooks_path.write_text(
        json.dumps(
            {
                "hooks": {
                    "SessionStart": [
                        {"hooks": [{"type": "command", "command": str(script)}]},
                        {"hooks": [{"type": "command", "command": "/usr/bin/true"}]},
                    ]
                }
            }
        )
    )
    hs = hooks_list(home, ws)
    ours = [x for x in hs if x["command"] == str(script)][0]
    record(
        "t10e",
        "Appending another hook AFTER ours leaves our key and trust intact",
        ours["trustStatus"] == "trusted",
        {"our_key": ours["key"].replace(str(home), "~"), "status": ours["trustStatus"]},
    )


@test
def t11_session_end_budget_and_detach():
    home, base = fresh("t11")
    ws = base / "ws"
    ws.mkdir()
    slow_done, det_done, started = (
        base / "slow-done",
        base / "detached-done",
        base / "started",
    )
    slow = base / "slow.sh"
    slow.write_text(f"#!/bin/sh\ntouch {started}\nsleep 6\ntouch {slow_done}\n")
    det = base / "detached.sh"
    det.write_text(f"#!/bin/sh\n( nohup /bin/sh -c 'sleep 6; touch {det_done}' </dev/null >/dev/null 2>&1 & ) ; true\n")
    for s in (slow, det):
        s.chmod(0o755)
    (home / ".codex" / "hooks.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "SessionEnd": [
                        {"hooks": [{"type": "command", "command": str(slow)}]},
                        {"hooks": [{"type": "command", "command": str(det)}]},
                    ]
                }
            }
        )
    )
    exec_session(home, ws, ["--dangerously-bypass-hook-trust"])
    time.sleep(9)
    record(
        "t11",
        "SessionEnd has a ~1 s budget: a synchronous 6 s hook is killed, a detached (`nohup … &`) child still finishes",
        started.exists() and not slow_done.exists() and det_done.exists(),
        {
            "slow_started": started.exists(),
            "slow_finished": slow_done.exists(),
            "detached_finished": det_done.exists(),
        },
    )


@test
def t12_session_start_context_and_plugin_hooks():
    home, base = fresh("t12")
    ws = base / "ws"
    ws.mkdir()
    ctx = marker("STARTCTX")
    emit = base / "emit.sh"
    emit.write_text(
        "#!/bin/sh\ncat <<'EOF'\n"
        + json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": ctx,
                }
            }
        )
        + "\nEOF\n"
    )
    emit.chmod(0o755)
    end_out = base / "end.json"
    write_hooks(
        home / ".codex" / "hooks.json",
        {"SessionStart": str(emit), "SessionEnd": hook_cmd(end_out)},
    )
    m = {k: marker(k.upper()) for k in ("skill", "lite", "command", "agent", "mcp")}
    mk = make_marketplace(base, m)
    cx(["plugin", "marketplace", "add", str(mk)], home)
    cx(["plugin", "add", "full@agnes"], home)
    listed = hooks_list(home, ws)
    plug = [h for h in listed if h.get("pluginId")]
    exec_session(home, ws, ["--dangerously-bypass-hook-trust"])
    tp = json.loads(end_out.read_text())["transcript_path"] if end_out.exists() else ""
    in_rollout = bool(tp) and ctx in Path(tp).read_text()
    record(
        "t12a",
        "SessionStart `additionalContext` printed by a hook is injected into the session (found in the rollout)",
        in_rollout,
        {"context_in_rollout": in_rollout},
    )
    record(
        "t12b",
        "A Claude plugin's hooks/hooks.json is registered as a plugin hook (source=plugin) and is subject to the same trust review",
        None,
        {
            "plugin_hooks": [(h["eventName"], h["source"], h["trustStatus"]) for h in plug],
            "plugin_hook_fired_with_bypass": (base / "plugin-hook.json").exists(),
        },
    )


@test
def t13_project_layer_needs_trust():
    home, base = fresh("t13")
    ws = base / "ws"
    (ws / ".codex").mkdir(parents=True)
    out = base / "project-hook.json"
    write_hooks(ws / ".codex" / "hooks.json", {"SessionStart": hook_cmd(out)})
    srv = marker("projmcp").lower()
    (ws / ".codex" / "config.toml").write_text(f'[mcp_servers.{srv}]\ncommand = "/bin/echo"\nargs = ["x"]\n')
    l_untrusted = hooks_list(home, ws)
    mcp_untrusted = cx(["mcp", "list", "--json"], home, ws).stdout
    exec_session(home, ws, ["--dangerously-bypass-hook-trust"])
    fired_untrusted = out.exists()
    (home / ".codex" / "config.toml").write_text("[projects." + json.dumps(str(ws)) + ']\ntrust_level = "trusted"\n')
    l_trusted = hooks_list(home, ws)
    mcp_trusted = cx(["mcp", "list", "--json"], home, ws).stdout
    exec_session(home, ws, ["--dangerously-bypass-hook-trust"])
    record(
        "t13",
        'Workspace-level `.codex/hooks.json` and `.codex/config.toml` are ignored until the folder is trusted in the USER config (`[projects."<path>"] trust_level`)',
        (not l_untrusted)
        and (not fired_untrusted)
        and srv not in mcp_untrusted
        and bool(l_trusted)
        and out.exists()
        and srv in mcp_trusted,
        {
            "untrusted": {
                "hooks_listed": len(l_untrusted),
                "hook_fired": fired_untrusted,
                "project_mcp": srv in mcp_untrusted,
            },
            "trusted": {
                "hooks_listed": len(l_trusted),
                "hook_fired": out.exists(),
                "project_mcp": srv in mcp_trusted,
            },
        },
    )


@test
def t14_rollout_cwd_filtering():
    """Can Agnes find 'the sessions of this workspace' from rollout files alone?"""
    home, base = fresh("t14")
    ws = base / "ws"
    proj = ws / "projects" / "p1"
    other = base / "other"
    for d in (proj, other):
        d.mkdir(parents=True)
    for d in (ws, proj, other):
        exec_session(home, d)
    rows = []
    for f in sorted((home / ".codex" / "sessions").rglob("rollout-*.jsonl")):
        meta = json.loads(f.read_text().splitlines()[0])["payload"]
        rows.append(
            {
                "rel": str(f.relative_to(home / ".codex" / "sessions")).split("rollout-")[0] + "rollout-…",
                "cwd": meta.get("cwd", "").replace(str(base), "<base>"),
            }
        )
    cwds = sorted(r["cwd"] for r in rows)
    record(
        "t14",
        "Rollouts are stored by DATE (not by project); each file's session_meta.cwd identifies the folder, so a workspace's sessions are found by cwd prefix",
        cwds == sorted(["<base>/ws", "<base>/ws/projects/p1", "<base>/other"]),
        {"files": rows},
    )


def main() -> None:
    ver = subprocess.run([CX, "--version"], capture_output=True, text=True).stdout.strip()
    print(f"codex: {ver}\nwork:  {WORK}\n")
    WORK.mkdir(parents=True, exist_ok=True)
    tests = [v for k, v in sorted(globals().items()) if getattr(v, "_is_test", False)]
    for t in tests:
        if ONLY and not any(t.__name__.startswith(p) for p in ONLY):
            continue
        try:
            t()
        except Exception as exc:
            record(t.__name__, "test crashed", False, {"error": repr(exc)[:400]})
    (WORK / "results.json").write_text(json.dumps({"codex": ver, "results": RESULTS}, indent=1))
    n = {s: sum(1 for r in RESULTS if r["status"] == s) for s in ("PASS", "FAIL", "INFO")}
    print(f"\nsummary: {n}")


if __name__ == "__main__":
    main()
