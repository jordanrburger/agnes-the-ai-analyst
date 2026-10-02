# Multi-client Codex Support Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. This plan is also decomposable by `/agnes-build` (task graph in "Dependency graph" below).

**Goal:** Full Codex support next to Claude Code — global layer, workspace, session upload — behind a client-adapter layer, with MCP↔CLI parity, so a third client is one adapter.

**Architecture:** One stdlib client definition (`src/clients.py`) feeds the web registry and a CLI adapter package (`cli/clients/`) whose `Client` protocol every converging command iterates. Claude Code moves behind the protocol unchanged; Codex is the second implementation (plugins via the Claude-format marketplace clone, MCP table written by a TOML-aware editor, hooks shipped in a generated local plugin, workspace `AGENTS.md` + `.agents/skills` + `.codex/config.toml`, rollout-file sessions). The stdio MCP server gains the local tools it lacks and proxies an allowlist of the server's foundation tools; the server converts Codex rollouts at its single transcript reader.

**Tech Stack:** Python 3.11+ (tomllib), Typer, FastMCP (`mcp` package), httpx, FastAPI server side, pytest (`shared_app`/`seeded_app` fixtures, `--lane impacted`).

**Spec:** `docs/superpowers/specs/2026-09-30-multi-client-codex-support-design.md`

## Global Constraints

- Nothing customer-specific in shipped files: no customer names, hostnames, project ids; placeholders only (`<agnes host>`, `example.com`).
- Claude Code behaviour does not change: every existing test in `tests/test_cli_global_scope.py`, `tests/test_cli_refresh_marketplace.py`, `tests/test_cli_push.py`, `tests/test_cli_init.py`, `tests/test_cli_update.py`, `tests/test_cli_update_workspace.py` passes **unchanged** (they are the behaviour capture).
- Nothing outside `cli/clients/` may name `~/.claude`, `~/.codex`, `claude plugin`, `codex plugin`, `codex mcp`, `.claude/settings.json`, `AGENTS.md` (guard `tests/test_client_adapter_boundary.py`, Task 3 sets its allowlist and Task 4 shrinks it).
- The stdio server's static tool set is exact: any new static tool is added to `tests/test_mcp_tool_parity.py::STDIO_TOOL_NAMES` in the same change; semantic tools are never *defined* on stdio (proxied only).
- Every new mutating/read route or tool declares audit posture in `src/audit_posture.py` and its action in `src/audit_events.py::CATALOG`; new audit writes go through `log_safe`.
- New app-state = Postgres-only (A3). This plan adds none.
- No new environment variables; any new setting is read at call time via `get_value(...)`/CLI config.
- `.agnes/workspace.json` never holds a token; `.codex/config.toml` written by Agnes never holds a secret.
- Codex config edits: read → `tomllib` parse → edit only the table Agnes owns (by name) → write temp → parse → atomic replace; an unparsable existing file is never rewritten.
- Local verification per task: `python3 scripts/verify_syncmap.py` and the task's own tests; then `.venv/bin/pytest tests/ connectors/ --lane impacted -n auto -q` (venv activated). Never the full suite locally — CI runs it.
- A CHANGELOG fragment `changelog.d/<slug>.md` per PR (format: `changelog.d/README.md`); never edit `CHANGELOG.md`.
- Commit messages: plain, one line subject; trailer `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`.

## Review Focus

1. A user whose `~/.codex/config.toml` already has `[mcp_servers.agnes]` written by hand (different command, extra keys) — expected: Agnes replaces only that table's contents, keeps every other table and comment outside it byte-identical. (Task 2 `_toml` tests.)
2. A user who disabled a plugin (`enabled = false`) — expected: never re-added, reported as `drifted: disabled by user`. (Task 6 reconcile tests.)
3. A workspace under `$HOME` where `~/.agnes/workspace.json` was created by mistake — expected: `agnes doctor` names the file and refuses to treat `$HOME` as a root; `agnes init` never writes it. (Task 9 doctor test.)
4. A Codex session started in the workspace and resumed from another directory — expected: skipped with an audit line, never uploaded. (Task 10 locator test.)
5. The first Codex turn after a cold start when the stdio server is still importing — expected: `initialize` answered in under 1 s because heavy imports are deferred; the rails tell the model to call `server_info` and retry. (Task 5 startup test.)

## Dependency graph (for /agnes-build)

```
T1 src/clients.py ──┐
T2 cli/clients base + _toml ──┐
                              ├─ T3 Claude adapter move + boundary guard ── T4 agnes hook + manifest
T5 stdio startup + local tools (B) ─┐
T6 foundation proxy (C) + parity guard ┘   (T5, T6 independent of T1–T4; T6 after T5 for the file)
T7 Codex global: plugins + instructions + MCP table   (needs T2, T3)
T8 Codex hooks plugin + status/doctor review state    (needs T4, T7)
T9 Codex workspace: AGENTS.md, .agents/skills, .codex/config.toml, root marker, doctor (needs T3, T4)
T10 Codex session locator + push                      (needs T3, T4)
T11 server: codex_rollout converter + usage + cost NULL + session_search (independent of CLI tasks)
T12 onboarding/web/docs                               (needs T1, T7, T9)
```

Merge order: T1, T2, T3, T4, T5, T6, T7, T8, T9, T10, T11, T12. T11 has no migration; nothing is serialized last for schema reasons.

---

### Task 1: One client definition (`src/clients.py`) and registry derivation

**Files:**
- Create: `src/clients.py`
- Modify: `app/web/agent_registry.py` (derive the `claude-code` and `codex` tiles from `CLIENTS`)
- Test: `tests/test_clients_definition.py`, extend `tests/test_agent_registry_single_source.py`

**Interfaces:**
- Produces:
  ```python
  # src/clients.py  (stdlib only — no app/, cli/, src.* imports)
  from dataclasses import dataclass, field
  from typing import Mapping
  CAPABILITIES = ("instructions", "mcp", "plugins", "hooks", "workspace", "sessions", "launch", "cli_access")
  STATES = ("supported", "degraded", "unsupported")
  @dataclass(frozen=True)
  class ClientDef:
      id: str; label: str; surfaces: tuple[str, ...]
      capabilities: Mapping[str, str]   # capability -> state
      notes: Mapping[str, str] = field(default_factory=dict)
  CLAUDE_CODE: ClientDef; CODEX: ClientDef
  CLIENTS: tuple[ClientDef, ...] = (CLAUDE_CODE, CODEX)
  def client(client_id: str) -> ClientDef      # KeyError on unknown id
  def client_ids() -> tuple[str, ...]
  ```
  Codex states: plugins `degraded` (note "IDE extension has no plugins; plugin agents/ are not surfaced"), hooks `degraded` (note "user reviews once with /hooks; not on the IDE extension"), cli_access `degraded` (note "workspace by default, global opt-in"), others `supported`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_clients_definition.py
import ast, pathlib
from src.clients import CAPABILITIES, CLIENTS, STATES, client, client_ids

def test_every_client_declares_every_capability_with_a_known_state():
    for c in CLIENTS:
        assert set(c.capabilities) == set(CAPABILITIES), c.id
        assert set(c.capabilities.values()) <= set(STATES), c.id
        for cap, state in c.capabilities.items():
            if state != "supported":
                assert c.notes.get(cap), f"{c.id}.{cap} is {state} without a note"

def test_ids_are_stable_and_lookup_works():
    assert client_ids() == ("claude-code", "codex")
    assert client("codex").label == "Codex"
    import pytest
    with pytest.raises(KeyError):
        client("cursor")

def test_module_is_stdlib_only():
    tree = ast.parse(pathlib.Path("src/clients.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mod = (node.module if isinstance(node, ast.ImportFrom) else node.names[0].name) or ""
            assert not mod.startswith(("app", "cli", "src")), mod
```

```python
# tests/test_agent_registry_single_source.py  (append)
def test_local_adapter_tiles_come_from_src_clients():
    from src.clients import CLIENTS
    from app.web.agent_registry import AGENTS
    tiles = {a.id: a for a in AGENTS}
    for c in CLIENTS:
        assert c.id in tiles, c.id
        assert tiles[c.id].label == c.label
        assert tiles[c.id].capability == "commands"
```

- [ ] **Step 2: Run them, expect ImportError / AssertionError**

Run: `.venv/bin/pytest tests/test_clients_definition.py tests/test_agent_registry_single_source.py -q`

- [ ] **Step 3: Implement `src/clients.py`** (dataclasses above, two definitions, the three helpers) and in `app/web/agent_registry.py` replace the two hard-coded `Agent(...)` entries for `claude-code` and `codex` with a loop over `CLIENTS` that keeps the existing `hint`, icon, `connect_guide` and `token_snippet` values (a small dict keyed by id for the tile-only fields). Order of `AGENTS` stays as today.

- [ ] **Step 4: Run tests, expect PASS**; also `.venv/bin/pytest tests/test_agent_registry_single_source.py tests/test_web_*home* -q -k agent` (whatever selects the /home tile tests).

- [ ] **Step 5: Commit** — `git add src/clients.py app/web/agent_registry.py tests/test_clients_definition.py tests/test_agent_registry_single_source.py && git commit -m "clients: one client definition for web and CLI"`

---

### Task 2: Adapter protocol, registry and the TOML table editor

**Files:**
- Create: `cli/clients/__init__.py`, `cli/clients/base.py`, `cli/clients/_toml.py`
- Test: `tests/test_client_toml_editor.py`, `tests/test_clients_registry.py`

**Interfaces:**
- Produces (`cli/clients/base.py`):
  ```python
  from dataclasses import dataclass, field
  from pathlib import Path
  from typing import Protocol, Optional
  from src.clients import ClientDef

  @dataclass(frozen=True)
  class Installed:            # detect() result
      binary: str; version: str; config_home: Path

  @dataclass
  class ArtifactState:        # one status row
      client: str; capability: str; state: str   # ok|missing|drifted|awaiting_review|degraded|unsupported|unknown
      detail: str = ""; hint: str = ""

  @dataclass
  class Report:               # what a converge step returns; appended to the caller's report list
      rows: list[ArtifactState] = field(default_factory=list)
      errors: list[str] = field(default_factory=list)

  class Client(Protocol):
      definition: ClientDef
      def detect(self) -> Optional[Installed]: ...
      def converge_global(self, *, want_hook: bool, cli_access: bool, mcp_required: bool, force: bool) -> Report: ...
      def remove_global(self) -> Report: ...
      def status_global(self) -> list[ArtifactState]: ...
      def converge_workspace(self, workspace: Path, *, server_url: str) -> Report: ...
      def remove_workspace(self, workspace: Path) -> Report: ...
      def status_workspace(self, workspace: Path) -> list[ArtifactState]: ...
      def session_files(self, workspace: Path) -> list[Path]: ...
      def launch_argv(self, workspace: Path) -> list[str]: ...
  ```
- Produces (`cli/clients/__init__.py`):
  ```python
  def get(client_id: str) -> Client                     # KeyError on unknown id
  def all_clients() -> list[Client]
  def detect_all() -> list[str]                          # ids whose detect() is not None
  def enabled_clients() -> list[str]                     # CLI config `clients:`; default ["claude-code"] when absent
  def set_enabled_clients(ids: list[str]) -> None        # validates ids, writes CLI config via cli.config.save_config
  def workspace_clients(workspace: Path) -> list[str]    # from .agnes/workspace.json; ["claude-code"] for a legacy workspace
  ```
  (`get`/`all_clients` import adapters lazily: `claude_code` from Task 3, `codex` from Task 7; until those exist the registry maps `claude-code` to a placeholder that raises `NotImplementedError` — Task 3 replaces it.)
- Produces (`cli/clients/_toml.py`):
  ```python
  class TomlEditError(Exception): ...
  def read_toml(path: Path) -> dict                      # {} when missing; TomlEditError when unparsable
  def replace_table(path: Path, header: str, body: str) -> None
      # header e.g. "mcp_servers.agnes"; body = key/value lines WITHOUT the header.
      # Text-level: find `[<header>]` line, replace up to the next `[` header line or EOF;
      # append at end if absent. Everything outside the table is byte-identical.
      # Validate: tomllib.loads(original) must succeed (else TomlEditError, no write);
      # tomllib.loads(new) must succeed and parsed[header path] == tomllib.loads("[h]\n"+body)[...]
      # Write temp in same dir, fsync, os.replace.
  def remove_table(path: Path, header: str) -> bool     # True when it existed
  def table(path: Path, header: str) -> dict | None      # parsed table or None
  def append_list_values(path: Path, header: str, key: str, values: list[str]) -> None
      # re-renders ONLY that table from its parsed values with `values` appended (deduped, order kept);
      # comments inside that table are lost (documented), everything else byte-identical
  def merge_inline_map(path: Path, header: str, key: str, items: dict[str, str]) -> None  # same, for `domains = {...}`
  def render_table(header: str, values: dict) -> str     # deterministic TOML for str/int/bool/list[str]/dict[str,str]
  ```

- [ ] **Step 1: Write failing tests for `_toml`**

```python
# tests/test_client_toml_editor.py
import tomllib, pytest
from cli.clients import _toml as T

BASE = '# top comment\nmodel = "x"\n\n[mcp_servers.other]\ncommand = "/bin/echo"  # keep me\n\n[marketplaces.keep]\nsource_type = "local"\nsource = "/nowhere"\n'

def test_replace_table_appends_when_absent_and_keeps_rest_byte_identical(tmp_path):
    p = tmp_path / "config.toml"; p.write_text(BASE)
    T.replace_table(p, "mcp_servers.agnes", 'command = "/a/agnes"\nargs = ["mcp"]\nstartup_timeout_sec = 30\n')
    new = p.read_text()
    assert new.startswith(BASE)
    assert tomllib.loads(new)["mcp_servers"]["agnes"] == {"command": "/a/agnes", "args": ["mcp"], "startup_timeout_sec": 30}
    assert "# keep me" in new and "# top comment" in new

def test_replace_table_replaces_only_that_table(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(BASE + '\n[mcp_servers.agnes]\ncommand = "/old"\nextra = 1\n\n[after]\nk = 1\n')
    T.replace_table(p, "mcp_servers.agnes", 'command = "/new"\nargs = ["mcp"]\n')
    d = tomllib.loads(p.read_text())
    assert d["mcp_servers"]["agnes"] == {"command": "/new", "args": ["mcp"]}
    assert d["after"] == {"k": 1} and d["mcp_servers"]["other"]["command"] == "/bin/echo"

def test_unparsable_file_is_never_rewritten(tmp_path):
    p = tmp_path / "config.toml"; p.write_text("[broken\n")
    with pytest.raises(T.TomlEditError):
        T.replace_table(p, "mcp_servers.agnes", 'command = "/a"\n')
    assert p.read_text() == "[broken\n"

def test_append_list_values_dedupes_and_keeps_other_tables(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[sandbox_workspace_write]\nwritable_roots = ["~/x"]\nnetwork_access = true\n\n[other]\na = 1\n')
    T.append_list_values(p, "sandbox_workspace_write", "writable_roots", ["~/.config/agnes", "~/x", "~/.agnes"])
    d = tomllib.loads(p.read_text())
    assert d["sandbox_workspace_write"] == {"writable_roots": ["~/x", "~/.config/agnes", "~/.agnes"], "network_access": True}
    assert d["other"] == {"a": 1}

def test_merge_inline_map_adds_host(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[features.network_proxy]\nenabled = true\ndomains = { "a.example" = "allow" }\n')
    T.merge_inline_map(p, "features.network_proxy", "domains", {"b.example": "allow"})
    assert tomllib.loads(p.read_text())["features"]["network_proxy"]["domains"] == {"a.example": "allow", "b.example": "allow"}

def test_remove_table(tmp_path):
    p = tmp_path / "config.toml"; p.write_text(BASE + '\n[mcp_servers.agnes]\ncommand = "/a"\n')
    assert T.remove_table(p, "mcp_servers.agnes") is True
    assert p.read_text() == BASE.rstrip("\n") + "\n" or "mcp_servers.agnes" not in p.read_text()
    assert T.remove_table(p, "mcp_servers.agnes") is False
```

- [ ] **Step 2: Run, expect ModuleNotFoundError.** `.venv/bin/pytest tests/test_client_toml_editor.py -q`

- [ ] **Step 3: Implement `_toml.py`** (text-level scanning: a header line is `^\s*\[[^\[].*\]\s*(#.*)?$` — note `[[array]]` headers also end a table; render lists as `["a", "b"]`, strings with `json.dumps`, bools `true/false`, inline maps as `{ "k" = "v", ... }`). Implement `base.py` and `__init__.py` as specified (config key `clients`, validated against `src.clients.client_ids()`).

- [ ] **Step 4: Write registry tests**

```python
# tests/test_clients_registry.py
def test_enabled_clients_default_and_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli import clients
    assert clients.enabled_clients() == ["claude-code"]
    clients.set_enabled_clients(["codex", "claude-code"])
    assert clients.enabled_clients() == ["codex", "claude-code"]
    import pytest
    with pytest.raises(ValueError):
        clients.set_enabled_clients(["cursor"])

def test_workspace_clients_legacy_and_manifest(tmp_path):
    from cli import clients
    (tmp_path / ".claude").mkdir(); (tmp_path / ".claude" / "init-complete").write_text("")
    assert clients.workspace_clients(tmp_path) == ["claude-code"]
    (tmp_path / ".agnes").mkdir()
    (tmp_path / ".agnes" / "workspace.json").write_text('{"schema_version": 1, "workspace_id": "x", "server": "https://a.example", "clients": ["claude-code", "codex"], "created_by": "1.0"}')
    assert clients.workspace_clients(tmp_path) == ["claude-code", "codex"]
```

- [ ] **Step 5: Run all Task 2 tests, expect PASS.** Then `python3 scripts/verify_syncmap.py`.

- [ ] **Step 6: Commit** — `git add cli/clients tests/test_client_toml_editor.py tests/test_clients_registry.py && git commit -m "clients: adapter protocol, registry and TOML table editor"`

---

### Task 3: Move Claude Code behind the adapter; boundary guard

**Files:**
- Create: `cli/clients/claude_code.py`, `tests/test_client_adapter_boundary.py`
- Modify: `cli/commands/global_scope.py` (`run_convergence`, `enable`, `disable`, `status` iterate `enabled_clients()`), `cli/commands/update.py::_step_global` (passes through), `cli/commands/init.py` (workspace step calls `get("claude-code").converge_workspace` for the parts that are Claude files: settings.json hooks, permissions, slash commands, CLAUDE.local.md stub), `cli/commands/push.py` (session listing through `get(...).session_files(workspace)`), `cli/commands/statusline.py` (unchanged behaviour; only imports).
- Test: existing `tests/test_cli_global_scope.py`, `tests/test_cli_init.py`, `tests/test_cli_push.py`, `tests/test_cli_update.py` must pass **unchanged**; new `tests/test_client_claude_code.py`.

**Interfaces:**
- Consumes: Task 2 `Client`, `Report`, `ArtifactState`; Task 1 `CLAUDE_CODE`.
- Produces: `cli/clients/claude_code.py::ClaudeCode` implementing `Client` by delegating to the existing functions (`cli.lib.user_scope.*`, `cli.lib.hooks.install_claude_hooks`, `cli.lib.commands.install_claude_commands`, `cli.lib.session_paths.list_session_files`, `cli.commands.refresh_marketplace._reconcile_with_manifest(target="user")`, the MCP add/remove/probe helpers currently inline in `global_scope.py` — moved into the adapter as private functions). `global_scope.run_convergence(want_hook, force, report, *, clients=None)` keeps its signature for `update.py` and appends `report` dicts in today's exact shape for `claude-code` (the tests pin them) and the same shape prefixed with the client id for other clients (`{"artifact": "codex/plugins", ...}`).

- [ ] **Step 1: Write the boundary guard first (it fails until the move is complete; the allowlist makes it pass now and Task 4/7 shrink it)**

```python
# tests/test_client_adapter_boundary.py
import pathlib, re
PATTERNS = [r"~/\.claude", r"~/\.codex", r"claude plugin", r"codex plugin", r"codex mcp", r"\.claude/settings\.json", r"\bAGENTS\.md\b", r"\.codex/config\.toml"]
ALLOWED = {  # legacy modules still to be moved; each entry names the task that removes it
    "cli/lib/user_scope.py", "cli/lib/hooks.py", "cli/lib/commands.py", "cli/lib/session_paths.py",
    "cli/lib/initial_workspace.py", "cli/commands/init.py", "cli/commands/onboard.py", "cli/commands/statusline.py",
    "cli/commands/refresh_marketplace.py", "cli/commands/marketplace.py", "cli/commands/mark_private.py",
    "cli/commands/doctor.py", "cli/commands/self_upgrade.py", "cli/commands/update_workspace.py", "cli/lib/upload_log.py",
}
def test_only_adapters_name_client_paths():
    offenders = []
    for path in pathlib.Path("cli").rglob("*.py"):
        rel = str(path)
        if rel.startswith("cli/clients/") or rel in ALLOWED or "/templates/" in rel:
            continue
        text = path.read_text(encoding="utf-8")
        for pat in PATTERNS:
            if re.search(pat, text):
                offenders.append((rel, pat))
    assert not offenders, offenders
```
Adjust `ALLOWED` to exactly the set that fails at this commit (run once, paste the offenders), and commit that list with a comment naming the task that will remove each entry.

- [ ] **Step 2: Write adapter tests**

```python
# tests/test_client_claude_code.py
def test_claude_code_adapter_is_registered_and_delegates_status(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli import clients
    c = clients.get("claude-code")
    assert c.definition.id == "claude-code"
    rows = c.status_global()          # no `claude` on PATH in tests -> every row 'unknown' or 'missing', never raises
    assert {r.capability for r in rows} >= {"plugins", "mcp", "instructions", "hooks"}
    assert all(r.client == "claude-code" for r in rows)
```

- [ ] **Step 3: Implement `ClaudeCode`** by moving code, not rewriting: `converge_global` = today's `run_convergence` body for the Claude artifacts; `status_global` = today's `status` row builder; `remove_global` = today's `disable` body; `converge_workspace` = `install_claude_hooks` + `install_claude_commands` + the CLAUDE.local.md stub (from `init.py` steps 5–6); `session_files` = `list_session_files`. Then make `global_scope.run_convergence` loop: `for cid in clients or enabled_clients(): rep = get(cid).converge_global(...)`; translate `ArtifactState` rows to the dict shape the existing tests expect for `claude-code`.

- [ ] **Step 4: Run the behaviour capture** — `.venv/bin/pytest tests/test_cli_global_scope.py tests/test_cli_init.py tests/test_cli_push.py tests/test_cli_update.py tests/test_cli_refresh_marketplace.py tests/test_client_claude_code.py tests/test_client_adapter_boundary.py -q` — all PASS with the existing files untouched (`git diff --stat tests/test_cli_*.py` is empty).

- [ ] **Step 5: `--lane impacted`**, then commit — `git commit -m "clients: Claude Code behind the adapter, boundary guard"`

---

### Task 4: `agnes hook` entry point and the workspace manifest

**Files:**
- Create: `cli/commands/hook.py`, `cli/lib/workspace_manifest.py`
- Modify: `cli/main.py` (register `hook`, hidden from top-level help like `mcp serve`), `cli/commands/init.py` (write the manifest at the end of a successful init), `cli/commands/update.py` (backfill a manifest for a legacy workspace in `_step_workspace`), `cli/lib/workspace_resolve.py::is_workspace_shaped` (manifest is a fourth marker)
- Test: `tests/test_cli_hook.py`, `tests/test_workspace_manifest.py`

**Interfaces:**
- Produces:
  ```python
  # cli/lib/workspace_manifest.py
  MANIFEST_REL = Path(".agnes/workspace.json")
  @dataclass
  class Manifest: schema_version: int; workspace_id: str; server: str; clients: list[str]; created_by: str
  def read_manifest(workspace: Path) -> Manifest | None        # None when absent; ValueError when unparsable
  def write_manifest(workspace: Path, m: Manifest) -> None     # atomic; refuses when workspace == Path.home() (ValueError)
  def ensure_manifest(workspace: Path, *, server: str, clients: list[str], version: str) -> Manifest  # create or return
  def add_client(workspace: Path, client_id: str) -> Manifest
  def remove_client(workspace: Path, client_id: str) -> Manifest
  ```
  ```
  agnes hook session-start --client <id>   # stdin: client payload JSON (may be empty)
  agnes hook session-end   --client <id>
  ```
  `session-start` prints the same text `agnes statusline --session-start --user-scope` prints (reuse `cli.commands.statusline._session_start_context` and `_update_report_workspace`) — for `codex` wrapped as `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "<text>"}}` on stdout, nothing when there is no problem — and then spawns `( nohup agnes update --quiet </dev/null >/dev/null 2>&1 & )` via `subprocess.Popen(..., start_new_session=True, stdin/stdout/stderr=DEVNULL)`. `session-end` spawns `agnes push --quiet` the same way, passing `--transcript <transcript_path>` when the payload has one (Task 10 adds the flag; until then ignored). Both exit 0 within 200 ms even when `agnes` cannot be found (they print nothing and log to stderr).

- [ ] **Step 1: Failing tests**

```python
# tests/test_cli_hook.py
import json, subprocess
from typer.testing import CliRunner
from cli.main import app

def test_session_start_codex_emits_context_json_and_spawns_update(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("cli.commands.hook._problem_context", lambda workspace: "token expired — run agnes auth login")
    spawned = []
    monkeypatch.setattr("cli.commands.hook._spawn_detached", lambda argv: spawned.append(argv))
    r = CliRunner().invoke(app, ["hook", "session-start", "--client", "codex"], input=json.dumps({"session_id": "s", "cwd": str(tmp_path)}))
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert out["hookSpecificOutput"]["additionalContext"].startswith("token expired")
    assert spawned and spawned[0][:3] == ["agnes", "update", "--quiet"]

def test_session_start_prints_nothing_when_no_problem(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("cli.commands.hook._problem_context", lambda workspace: None)
    monkeypatch.setattr("cli.commands.hook._spawn_detached", lambda argv: None)
    r = CliRunner().invoke(app, ["hook", "session-start", "--client", "codex"], input="{}")
    assert r.exit_code == 0 and r.output == ""

def test_session_end_spawns_push_with_transcript(monkeypatch, tmp_path):
    spawned = []
    monkeypatch.setattr("cli.commands.hook._spawn_detached", lambda argv: spawned.append(argv))
    r = CliRunner().invoke(app, ["hook", "session-end", "--client", "codex"], input=json.dumps({"transcript_path": "/x/rollout.jsonl"}))
    assert r.exit_code == 0
    assert spawned[0] == ["agnes", "push", "--quiet", "--client", "codex", "--transcript", "/x/rollout.jsonl"]

def test_unknown_client_is_rejected():
    r = CliRunner().invoke(app, ["hook", "session-end", "--client", "cursor"], input="{}")
    assert r.exit_code != 0
```

```python
# tests/test_workspace_manifest.py
from pathlib import Path
import pytest
from cli.lib import workspace_manifest as WM

def test_ensure_add_remove_roundtrip(tmp_path):
    m = WM.ensure_manifest(tmp_path, server="https://a.example", clients=["claude-code"], version="1.0")
    assert (tmp_path / ".agnes/workspace.json").exists() and m.schema_version == 1 and len(m.workspace_id) >= 32
    assert WM.add_client(tmp_path, "codex").clients == ["claude-code", "codex"]
    assert WM.add_client(tmp_path, "codex").clients == ["claude-code", "codex"]      # idempotent
    assert WM.remove_client(tmp_path, "codex").clients == ["claude-code"]
    assert WM.ensure_manifest(tmp_path, server="x", clients=["codex"], version="2").clients == ["claude-code"]  # existing wins

def test_manifest_never_written_to_home(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    with pytest.raises(ValueError):
        WM.write_manifest(tmp_path, WM.Manifest(1, "id", "s", ["codex"], "v"))

def test_manifest_is_a_workspace_marker(tmp_path):
    from cli.lib.workspace_resolve import is_workspace_shaped
    assert not is_workspace_shaped(tmp_path)
    WM.ensure_manifest(tmp_path, server="s", clients=["codex"], version="v")
    assert is_workspace_shaped(tmp_path)
```

- [ ] **Step 2: Run, expect failures.** `.venv/bin/pytest tests/test_cli_hook.py tests/test_workspace_manifest.py -q`

- [ ] **Step 3: Implement** `workspace_manifest.py`, `hook.py` (Typer app `hook` with `session-start` / `session-end`, `--client` validated with `src.clients.client_ids()`), register in `cli/main.py` (hidden), write the manifest in `init.py` after the sentinel is written (`ensure_manifest(workspace, server=server_url, clients=[<selected client ids, default ["claude-code"]>], version=<cli version>)`), backfill in `update.py::_step_workspace` when `read_manifest(workspace) is None`, add the marker to `is_workspace_shaped`. Update `tests/test_workspace_resolve.py` only if it asserts the exact marker set.

- [ ] **Step 4: Run Task 4 tests + `tests/test_cli_init.py tests/test_cli_update.py tests/test_workspace_resolve.py` — PASS.** `--lane impacted`.

- [ ] **Step 5: Audit posture:** `agnes hook` is a CLI command, no route — nothing to declare. Commit — `git commit -m "cli: agnes hook entry point and workspace manifest"`

---

### Task 5: stdio server — fast start and the missing local tools (decision B)

**Files:**
- Create: `cli/lib/snapshot.py` (Typer-free core extracted from `cli/commands/snapshot.py::_create_snapshot` + `cli/snapshot_meta.py` helpers), `tests/test_mcp_stdio_startup.py`, `tests/test_mcp_stdio_local_tools.py`
- Modify: `cli/mcp/server.py` (defer heavy imports; add tools), `cli/commands/snapshot.py` (call the core), `cli/query_hints.py` (`surface="mcp"` renders tool names: `snapshot_create`), `tests/test_mcp_tool_parity.py::STDIO_TOOL_NAMES` (+ `snapshot_create`, `snapshot_list`, `snapshot_drop`, `disk_info`, `skills_show`), `src/audit_posture.py` / `src/audit_events.py` (actions `snapshot.create`, `snapshot.drop` if not already cataloged — check first with `git grep "snapshot\." src/audit_events.py`).

**Interfaces:**
- Produces (`cli/lib/snapshot.py`):
  ```python
  @dataclass
  class SnapshotResult: name: str; rows: int; bytes_local: int; estimated_scan_bytes: int | None; created: bool; warnings: list[str]
  class SnapshotError(Exception): code: str; hint: str
  def create_snapshot(table_id: str, *, select: list[str] | None, where: str | None, limit: int | None,
                      as_name: str | None, ttl: str | None, estimate: bool, workspace: Path) -> SnapshotResult
  def list_snapshots(workspace: Path) -> list[dict]      # name, table_id, rows, bytes, created_at, expires_at
  def drop_snapshot(workspace: Path, name: str) -> bool
  ```
- Produces (stdio tools; all resolve the workspace via `resolve_data_workspace()` and raise the same `FileNotFoundError` message `query_local` raises when none):
  ```python
  @tool()                 def snapshot_create(table_id: str, select: list[str] | None = None, where: str | None = None, limit: int | None = None, as_name: str | None = None, ttl: str | None = None, estimate: bool = False) -> dict
  @tool(read_only=True)   def snapshot_list() -> dict
  @tool()                 def snapshot_drop(name: str) -> dict
  @tool(read_only=True)   def disk_info() -> dict
  @tool(read_only=True)   def skills_show(name: str) -> dict        # bundled cli/skills/<name>.md text; ValueError on unknown
  # existing `query` gains: scope: Literal["auto","local","server"] = "auto"
  ```
  `query(scope="auto")`: try local when a local view exists (reuse `cli.commands.query._query_auto`'s decision, extracted to `cli/lib/query_scope.py::decide_scope(sql, workspace) -> "local"|"server"` with the same rules), else server; the result dict gains `"scope": "local"|"server"` and `"note": "[scope] …"` exactly as the CLI prints.

- [ ] **Step 1: Startup test (fails today at ~8 s cold / 1.4 s warm)**

```python
# tests/test_mcp_stdio_startup.py
import ast, pathlib
HEAVY = {"duckdb", "pandas", "pyarrow", "numpy", "src.duckdb_conn", "cli.lib.pull", "cli.lib.pull_sync", "src.search.local", "sqlalchemy"}
def test_server_module_has_no_heavy_top_level_imports():
    tree = ast.parse(pathlib.Path("cli/mcp/server.py").read_text())
    top = []
    for node in tree.body:
        if isinstance(node, ast.Import): top += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom): top.append(node.module or "")
    bad = [m for m in top if m.split(".")[0] in {h.split(".")[0] for h in HEAVY} or m in HEAVY]
    assert not bad, f"move into the tool bodies: {bad}"

def test_initialize_answers_quickly(tmp_path):
    """Subprocess `agnes mcp` cold in a fresh interpreter: initialize under 2 s on CI (target <1 s on a laptop)."""
    import json, os, select, subprocess, sys, time
    p = subprocess.Popen([sys.executable, "-m", "cli.main", "mcp", "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env={**os.environ, "AGNES_CONFIG_DIR": str(tmp_path)})
    t = time.time()
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}) + "\n"); p.stdin.flush()
    r, _, _ = select.select([p.stdout], [], [], 10)
    took = time.time() - t
    p.kill()
    assert r, "no initialize response within 10 s"
    assert took < 2.0, took
```
(Verify the exact `mcp serve` spelling in `cli/commands/mcp.py` before writing the test.)

- [ ] **Step 2: Local-tools tests** (workspace fixture with a parquet + `user/duckdb/analytics.duckdb` built the way `tests/test_cli_snapshot*.py` builds one — reuse its helper; server calls monkeypatched at `cli.v2_client.api_post_arrow_with_headers` and `cli.client.api_get`):

```python
# tests/test_mcp_stdio_local_tools.py
def test_snapshot_estimate_then_create_then_list_then_drop(workspace_with_remote_table, monkeypatch):
    from cli.mcp import server as S
    est = S.snapshot_create("web_sessions", select=["d", "c"], where="d >= DATE '2026-01-01'", estimate=True)
    assert est["estimated_scan_bytes"] > 0 and est["created"] is False
    res = S.snapshot_create("web_sessions", select=["d", "c"], where="d >= DATE '2026-01-01'", as_name="cz_recent")
    assert res["created"] is True and res["name"] == "cz_recent"
    assert any(s["name"] == "cz_recent" for s in S.snapshot_list()["snapshots"])
    assert S.snapshot_drop("cz_recent")["dropped"] is True

def test_query_auto_scope_falls_back_to_server(workspace_with_local_table, monkeypatch):
    from cli.mcp import server as S
    monkeypatch.setattr(S, "_post_query", lambda sql, **kw: {"rows": [{"n": 1}], "columns": ["n"]})
    local = S.query("SELECT COUNT(*) AS n FROM local_table", scope="auto")
    assert local["scope"] == "local"
    remote = S.query("SELECT COUNT(*) AS n FROM not_local", scope="auto")
    assert remote["scope"] == "server" and remote["note"].startswith("[scope]")

def test_disk_info_and_skills_show(workspace_with_local_table):
    from cli.mcp import server as S
    assert S.disk_info()["total_bytes"] >= 0
    assert "Discovery first" in S.skills_show("agnes-data-querying")["text"]
    import pytest
    with pytest.raises(ValueError):
        S.skills_show("../../etc/passwd")
```

- [ ] **Step 3: Run, expect failures.**

- [ ] **Step 4: Implement:** extract `cli/lib/snapshot.py` (move the body of `_create_snapshot`; replace `typer.echo` with collected `warnings`, `typer.Exit` with `SnapshotError(code, hint)`); make `cli/commands/snapshot.py` a thin wrapper printing the result; add the tools; defer heavy imports in `server.py` into the tool bodies (`import duckdb` inside `query_local`, etc.); update `STDIO_TOOL_NAMES`; `skills_show` validates `name` against `^[a-z0-9-]+$` and resolves inside `cli/skills/` (realpath-contained); `query_hints.policied_table_snapshot_hint(surface="mcp")` names `snapshot_create`.

- [ ] **Step 5: Run** `tests/test_mcp_stdio_startup.py tests/test_mcp_stdio_local_tools.py tests/test_mcp_tool_parity.py tests/test_cli_snapshot*.py tests/test_query_hints*.py tests/test_audit_catalog.py tests/test_audit_route_posture.py -q` → PASS. `--lane impacted`.

- [ ] **Step 6: Commit** — `git commit -m "mcp: fast stdio start, snapshot/disk/skills tools, query scope auto"`

---

### Task 6: Foundation proxy (decision C), `glossary_get`, parity guards

> **Superseded 2026-10-02 (decision owner's review on the PR):** the foundation proxy is replaced by a direct hosted-HTTP MCP registration per client (spec §4.3). Keep from this task: `glossary_get`, the parity guards, the Codex rails text. The rebuild task: add `agnes mcp headers` (prints `{"Authorization": "Bearer <PAT>"}` from the stored token), a second MCP table `agnes-server` in the Codex adapter (`url`, `http_headers_helper`) and in the Claude adapter (`claude mcp add --transport http … -H`), `enabled_tools` on the stdio table limited to the local-data tools, remove `cli/mcp/_foundation_proxy.py`, `cli/mcp/foundation_allowlist.py` and their tests, restore the original decision-8 guard wording, and point `tests/test_instruction_surface_parity.py` at `FOUNDATION_TOOL_NAMES`.

**Files:**
- Create: `cli/mcp/_foundation_proxy.py`, `cli/mcp/foundation_allowlist.py`, `tests/test_mcp_foundation_proxy.py`, `tests/test_instruction_surface_parity.py`, `tests/test_global_rails_parity.py`, `cli/templates/global_rails_codex.md`
- Modify: `cli/mcp/server.py::run()` (register proxies after passthrough), `app/api/mcp/foundation_tools.py` (+ `glossary_get(term_id)`), `app/api/v2_catalog.py` (`fetch_via` tool phrasing when `surface == "mcp"` — the stdio `catalog` tool passes `?surface=mcp`), `tests/test_mcp_tool_parity.py` (amend `test_semantic_tools_are_remote_only_by_design` → `test_semantic_tools_are_never_defined_on_stdio`, keep the static-set pin, add the proxy assertion), `tests/test_documentation_api_triple_surface.py` (cohort entry for `glossary_get`), CLI `agnes glossary show` already exists — nothing to add there.

**Interfaces:**
- Produces:
  ```python
  # cli/mcp/foundation_allowlist.py
  FOUNDATION_ALLOWLIST: frozenset[str] = frozenset({
      "metrics_list", "metric_get", "glossary_search", "glossary_get", "get_semantic_context", "get_semantic_schema",
      "validate_semantic_query", "apply_semantic_model", "semantic_model_search", "semantic_model_get",
      "documentation_search", "documentation_get", "documentation_api", "skills", "library_list", "library_show",
      "library_add", "library_remove", "stack_browse", "stack_subscribe", "stack_unsubscribe", "marketplace_search",
      "marketplace_detail", "marketplace_add", "marketplace_remove", "whoami", "effective_access",
      "artifact_list", "artifact_get", "artifact_create", "artifact_update", "graph_search", "graph_neighbors",
  })
  # cli/mcp/_foundation_proxy.py
  def register_foundation_proxies(mcp, *, server_url: str, token: str, allowlist=FOUNDATION_ALLOWLIST, timeout: float = 20.0) -> list[str]
      # opens a streamable-HTTP MCP client session to f"{server_url}/api/mcp/http" with `Authorization: Bearer {token}`,
      # calls tools/list, and for each listed tool whose name is in allowlist registers a FastMCP tool with the SAME
      # name/description/inputSchema/annotations that forwards tools/call. Returns the registered names; [] on any error (one stderr line).
  ```
  Uses `mcp.client.streamable_http` from the already-installed `mcp` package; the session is opened lazily per call (no long-lived connection), token read via `cli.config.get_token()` at call time (rotation-safe).

- [ ] **Step 1: Failing tests**

```python
# tests/test_mcp_foundation_proxy.py
import pytest
from mcp.server.fastmcp import FastMCP

def test_registers_only_allowlisted_tools_with_upstream_schema(monkeypatch):
    from cli.mcp import _foundation_proxy as P
    listed = [{"name": "metrics_list", "description": "Metrics", "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
              {"name": "admin_register_table", "description": "x", "inputSchema": {"type": "object"}}]
    monkeypatch.setattr(P, "_list_upstream_tools", lambda url, token, timeout: listed)
    m = FastMCP("t")
    names = P.register_foundation_proxies(m, server_url="https://a.example", token="pat")
    assert names == ["metrics_list"]

def test_call_forwards_and_returns_upstream_text(monkeypatch):
    from cli.mcp import _foundation_proxy as P
    monkeypatch.setattr(P, "_list_upstream_tools", lambda url, token, timeout: [{"name": "metric_get", "description": "d", "inputSchema": {"type": "object", "properties": {"metric_id": {"type": "string"}}, "required": ["metric_id"]}}])
    calls = []
    monkeypatch.setattr(P, "_call_upstream", lambda url, token, name, args, timeout: (calls.append((name, args)) or {"content": [{"type": "text", "text": "{\"id\": \"revenue/mrr\"}"}]}))
    m = FastMCP("t")
    P.register_foundation_proxies(m, server_url="https://a.example", token="pat")
    import anyio
    out = anyio.run(m.call_tool, "metric_get", {"metric_id": "revenue/mrr"})
    assert calls == [("metric_get", {"metric_id": "revenue/mrr"})]
    assert "revenue/mrr" in str(out)

def test_unreachable_server_registers_nothing_and_does_not_raise(monkeypatch, capsys):
    from cli.mcp import _foundation_proxy as P
    def boom(url, token, timeout): raise ConnectionError("down")
    monkeypatch.setattr(P, "_list_upstream_tools", boom)
    assert P.register_foundation_proxies(FastMCP("t"), server_url="https://a.example", token="pat") == []
    assert "foundation proxy" in capsys.readouterr().err
```

```python
# tests/test_instruction_surface_parity.py
"""Every `agnes …` command the instructions tell an agent to run has an MCP counterpart."""
import re, pathlib
from tests.test_mcp_tool_parity import STDIO_TOOL_NAMES
from cli.mcp.foundation_allowlist import FOUNDATION_ALLOWLIST
SOURCES = ["cli/templates/global_rails.md", "cli/templates/global_rails_codex.md", "config/claude_md_template.txt", "cli/skills/agnes-data-querying.md", *map(str, pathlib.Path("src/_builtin_marketplace").rglob("SKILL.md"))]
EXEMPT = {"init", "update", "push", "global", "auth", "onboard", "self-upgrade", "statusline", "mark-private", "refresh-marketplace", "update-workspace", "status", "config"}
COUNTERPART = {  # CLI verb -> MCP tool(s) that cover it
    "catalog": {"catalog", "metrics_list", "metric_get"}, "schema": {"schema"}, "describe": {"describe"}, "query": {"query", "query_local"},
    "snapshot": {"snapshot_create", "snapshot_list", "snapshot_drop"}, "pull": {"pull"}, "disk-info": {"disk_info"},
    "semantic-model": {"get_semantic_context", "validate_semantic_query", "get_semantic_schema", "apply_semantic_model"},
    "glossary": {"glossary_search", "glossary_get"}, "skills": {"skills_show", "skills"}, "search": {"knowledge_search"},
    "collections": {"collections_search", "collections_list"}, "docs": {"documentation_search", "documentation_get"},
    "library": {"library_list"}, "stack": {"stack_browse"}, "marketplace": {"marketplace_search"}, "app": {"data_apps_list"}, "issue": {"report_issue"},
}
def test_every_instructed_command_has_an_mcp_counterpart():
    verbs = set()
    for src in SOURCES:
        text = pathlib.Path(src).read_text(encoding="utf-8")
        verbs |= set(re.findall(r"`agnes ([a-z-]+)", text))
    available = set(STDIO_TOOL_NAMES) | FOUNDATION_ALLOWLIST
    missing = {v for v in verbs - EXEMPT if not (COUNTERPART.get(v, set()) & available)}
    assert not missing, f"instructed commands without an MCP tool: {sorted(missing)}"
```

```python
# tests/test_global_rails_parity.py
import re, pathlib
def _steps(path): return re.findall(r"^\d+\. \*\*(.+?)\*\*", pathlib.Path(path).read_text(), re.M)
def test_codex_rails_mirror_claude_rails_step_for_step():
    assert _steps("cli/templates/global_rails.md") == _steps("cli/templates/global_rails_codex.md")
def test_codex_rails_name_tools_not_commands():
    text = pathlib.Path("cli/templates/global_rails_codex.md").read_text()
    assert "`agnes " not in text.split("Full protocol")[0]
    for tool in ("catalog", "schema", "describe", "query", "snapshot_create", "metrics_list", "get_semantic_context", "server_info"):
        assert f"`{tool}`" in text
```

- [ ] **Step 2: Run, expect failures.**

- [ ] **Step 3: Implement** the proxy module (`_list_upstream_tools` / `_call_upstream` as module-level functions using `mcp.client.streamable_http.streamablehttp_client` + `ClientSession`, run with `anyio.run` from the sync registration path and awaited inside the tool body), the allowlist, `run()` wiring after the passthrough block (token from `get_token()`, server from `get_server_url()`), `global_rails_codex.md` (same five steps, tool names, plus the line "If the Agnes tools are not listed yet, call `server_info` and try again — the server may still be starting"), `glossary_get` on the foundation surface (mirrors `GET /api/glossary/{id}`; posture read/exempt like `glossary_search`), `fetch_via` phrasing, and the amended stdio guard:

```python
def test_semantic_tools_are_never_defined_on_stdio():
    """Static stdio tools never include a semantic tool; anything else registered is a proxy to the foundation surface (#1707 decision 8, amended 2026-09-30)."""
    from cli.mcp import server as stdio_server
    from cli.mcp.foundation_allowlist import FOUNDATION_ALLOWLIST
    static = _tool_names(stdio_server.mcp)
    assert not (static & SEMANTIC_TOOL_NAMES)
    assert static == set(STDIO_TOOL_NAMES)
    assert SEMANTIC_TOOL_NAMES <= FOUNDATION_ALLOWLIST | (FOUNDATION_TOOL_NAMES - SEMANTIC_TOOL_NAMES)  # proxied, never copied
```

- [ ] **Step 4: Run** the four test files + `tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py tests/test_audit_*.py -q` → PASS; `--lane impacted`.

- [ ] **Step 5: Commit** — `git commit -m "mcp: proxy analyst foundation tools on stdio, glossary_get, parity guards"` and add to the PR description the decision-8 amendment paragraph from the spec §4.3 for the decision's owner.

---

### Task 7: Codex adapter — detect, plugins, instructions, MCP table, status

**Files:**
- Create: `cli/clients/codex.py`, `tests/test_client_codex.py`, `tests/helpers/codex_shim.py` (a fake `codex` executable written to a temp dir: answers `--version`, `plugin marketplace add|list`, `plugin add|remove`, `plugin list --json` from a JSON state file, `mcp get --json`; records every argv to `argv.log`)
- Modify: `cli/clients/__init__.py` (register `codex`), `cli/commands/global_scope.py` (`--client` option on enable/disable/status; `--cli-access`, `--mcp-required` flags stored in CLI config as `codex_cli_access`, `codex_mcp_required`), `docs/global-distribution.md` (Codex section), `changelog.d/multi-client-codex.md` (created here, extended by later tasks)
- Test: shrink `ALLOWED` in `tests/test_client_adapter_boundary.py` for anything moved.

**Interfaces:**
- Consumes: Task 2 (`Client`, `_toml`), Task 3 (`ClaudeCode` shape as the model), Task 6 (rails file).
- Produces `cli/clients/codex.py::Codex` with:
  ```python
  CODEX_HOME = lambda: Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
  MARKETPLACE_NAME = "agnes"; MCP_TABLE = "mcp_servers.agnes"; RAILS_BEGIN = "<!-- agnes:begin -->"; RAILS_END = "<!-- agnes:end -->"
  def _codex_cmd() -> list[str] | None                                  # shutil.which("codex")
  def _plugin_state() -> dict[str, dict] | None                         # `codex plugin list --json` -> {pluginId: {version, enabled, installed}}
  def _reconcile_plugins(manifest: dict[str, str]) -> Report            # rules in spec §4.1; `enabled == False` -> drifted 'disabled by user', never re-added
  def _instructions_target() -> Path                                    # AGENTS.override.md when non-empty else AGENTS.md
  def _upsert_rails(path: Path, content: str) -> str                    # reuse cli.lib.user_scope._split_on_block/_render_block logic (same markers)
  def _mcp_body(*, required: bool) -> str                               # 'command = "<abs launcher>"\nargs = ["mcp"]\nstartup_timeout_sec = 30\n' + ('required = true\n' if required else '')
  def _write_mcp_table(required: bool) -> None                          # _toml.replace_table(config, MCP_TABLE, body)
  def _mcp_state() -> ArtifactState                                     # table present & command == launcher -> ok; present other -> drifted; absent -> missing
  ```
  `converge_global` order: detect → marketplace registered (`codex plugin marketplace list` contains `agnes` else `marketplace add <clone>`) → plugins reconcile (manifest via `cli.commands.refresh_marketplace._read_marketplace_plugin_versions()`) → instructions → MCP table → hooks (Task 8; until then a row `hooks: missing`) → cli_access when the flag is set (Task 9 provides `_write_cli_access(config_path, host)`; until then `unsupported`). Each step wrapped so an exception becomes a row with `state="unknown"` and the message.

- [ ] **Step 1: Write the shim** (`tests/helpers/codex_shim.py` writes an executable script `codex` into a temp dir; state file path via env `CODEX_SHIM_STATE`; supports the subcommands above; `plugin add` sets `installed=True, enabled=True, version=<from marketplace.json of the registered dir>`; `plugin remove` deletes; `plugin list --json` prints `{"installed": [...], "available": [...]}` in the real shape (`pluginId`, `name`, `marketplaceName`, `version`, `installed`, `enabled`)).

- [ ] **Step 2: Failing tests**

```python
# tests/test_client_codex.py
import json, tomllib
from pathlib import Path
import pytest
from tests.helpers.codex_shim import install_shim   # -> (bin_dir, state_path)

@pytest.fixture
def codex_env(tmp_path, monkeypatch):
    home = tmp_path / "home"; (home / ".codex").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home)); monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "cfg"))
    bin_dir, state = install_shim(tmp_path)
    monkeypatch.setenv("PATH", f"{bin_dir}:{Path('/usr/bin')}")
    clone = tmp_path / "clone"; (clone / ".claude-plugin").mkdir(parents=True)
    (clone / ".claude-plugin" / "marketplace.json").write_text(json.dumps({"name": "agnes", "plugins": [{"name": "agnes-analyst", "source": "./plugins/a", "version": "1.0.0"}, {"name": "extra", "source": "./plugins/b", "version": "2.0.0"}]}))
    monkeypatch.setattr("cli.lib.marketplace.CLONE_DIR", clone)
    monkeypatch.setattr("cli.commands.refresh_marketplace._read_marketplace_plugin_versions", lambda: {"agnes-analyst": "1.0.0", "extra": "2.0.0"})
    return home, state, clone

def _argv(state): return [json.loads(l) for l in (Path(state).parent / "argv.log").read_text().splitlines()]

def test_converge_installs_missing_plugins_registers_marketplace_and_writes_mcp_and_rails(codex_env):
    home, state, clone = codex_env
    from cli import clients
    rep = clients.get("codex").converge_global(want_hook=False, cli_access=False, mcp_required=False, force=False)
    argv = _argv(state)
    assert ["plugin", "marketplace", "add", str(clone)] in [a[1:] for a in argv]
    assert ["plugin", "add", "agnes-analyst@agnes"] in [a[1:] for a in argv] and ["plugin", "add", "extra@agnes"] in [a[1:] for a in argv]
    cfg = tomllib.loads((home / ".codex/config.toml").read_text())
    assert cfg["mcp_servers"]["agnes"]["args"] == ["mcp"] and cfg["mcp_servers"]["agnes"]["startup_timeout_sec"] == 30 and "required" not in cfg["mcp_servers"]["agnes"]
    text = (home / ".codex/AGENTS.md").read_text()
    assert "<!-- agnes:begin -->" in text and "`snapshot_create`" in text
    assert {r.capability: r.state for r in rep.rows} >= {"plugins": "ok", "mcp": "ok", "instructions": "ok"}

def test_disabled_plugin_is_never_re_added(codex_env):
    home, state, clone = codex_env
    from cli import clients
    clients.get("codex").converge_global(want_hook=False, cli_access=False, mcp_required=False, force=False)
    s = json.loads(Path(state).read_text()); s["installed"]["extra@agnes"]["enabled"] = False; Path(state).write_text(json.dumps(s))
    before = len(_argv(state))
    rep = clients.get("codex").converge_global(want_hook=False, cli_access=False, mcp_required=False, force=False)
    assert ["plugin", "add", "extra@agnes"] not in [a[1:] for a in _argv(state)[before:]]
    assert any(r.capability == "plugins" and r.state == "drifted" and "disabled by user" in r.detail for r in rep.rows)

def test_stale_plugin_is_re_added_and_prune_removes(codex_env, monkeypatch):
    home, state, clone = codex_env
    from cli import clients
    clients.get("codex").converge_global(want_hook=False, cli_access=False, mcp_required=False, force=False)
    monkeypatch.setattr("cli.commands.refresh_marketplace._read_marketplace_plugin_versions", lambda: {"agnes-analyst": "1.1.0"})
    before = len(_argv(state))
    clients.get("codex").converge_global(want_hook=False, cli_access=False, mcp_required=False, force=False)
    tail = [a[1:] for a in _argv(state)[before:]]
    assert ["plugin", "add", "agnes-analyst@agnes"] in tail and ["plugin", "remove", "extra@agnes"] in tail

def test_override_file_wins_and_other_tables_survive(codex_env):
    home, state, clone = codex_env
    (home / ".codex/AGENTS.override.md").write_text("mine\n")
    (home / ".codex/config.toml").write_text('# keep\n[mcp_servers.other]\ncommand = "/x"\n')
    from cli import clients
    clients.get("codex").converge_global(want_hook=False, cli_access=False, mcp_required=True, force=False)
    assert "<!-- agnes:begin -->" in (home / ".codex/AGENTS.override.md").read_text()
    assert not (home / ".codex/AGENTS.md").exists() or "<!-- agnes:begin -->" not in (home / ".codex/AGENTS.md").read_text()
    text = (home / ".codex/config.toml").read_text()
    assert text.startswith("# keep\n[mcp_servers.other]") and tomllib.loads(text)["mcp_servers"]["agnes"]["required"] is True

def test_unparsable_config_is_reported_not_rewritten(codex_env):
    home, state, clone = codex_env
    (home / ".codex/config.toml").write_text("[broken\n")
    from cli import clients
    rep = clients.get("codex").converge_global(want_hook=False, cli_access=False, mcp_required=False, force=False)
    assert (home / ".codex/config.toml").read_text() == "[broken\n"
    assert any(r.capability == "mcp" and r.state == "unknown" and "parse" in r.detail for r in rep.rows)

def test_remove_global_reverts_exactly(codex_env):
    home, state, clone = codex_env
    from cli import clients
    clients.get("codex").converge_global(want_hook=False, cli_access=False, mcp_required=False, force=False)
    clients.get("codex").remove_global()
    assert "<!-- agnes:begin -->" not in (home / ".codex/AGENTS.md").read_text()
    assert "mcp_servers.agnes" not in (home / ".codex/config.toml").read_text()
    assert ["plugin", "marketplace", "remove", "agnes"] not in [a[1:] for a in _argv(state)]   # marketplace registration is left, like Claude

def test_codex_not_installed_is_one_missing_row(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent"); monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli import clients
    rows = clients.get("codex").status_global()
    assert rows and rows[0].state == "missing" and "not detected" in rows[0].detail
```

- [ ] **Step 3: Run, expect failures.** Implement `codex.py`; add `--client` to `enable|disable|status` (repeatable; without it `enabled_clients()`; `enable --client codex` adds codex to the enabled list) and the two flags; `status` prints one block per client (`== codex ==` header when more than one client); `docs/global-distribution.md` gets "Codex" (register, review hooks, `--cli-access`, `--mcp-required`, IDE limits); fragment.

- [ ] **Step 4: Run** `tests/test_client_codex.py tests/test_cli_global_scope.py tests/test_client_adapter_boundary.py -q` → PASS; `--lane impacted`.

- [ ] **Step 5: Commit** — `git commit -m "clients: Codex adapter — plugins, instructions, MCP table, status"`

---

### Task 8: Codex hooks plugin and review-state reporting

**Files:**
- Modify: `cli/clients/codex.py` (hooks), `cli/commands/doctor.py` (per-client rows incl. `awaiting_review`), `tests/test_client_codex.py` (+ hook tests), `tests/helpers/codex_shim.py` (+ `app-server` answering `hooks/list` from the state file)
- Create: `cli/clients/_codex_hooks_plugin.py` (renders the local marketplace)

**Interfaces:**
- Produces:
  ```python
  # cli/clients/_codex_hooks_plugin.py
  HOOKS_MARKETPLACE_DIR = lambda: Path.home() / ".agnes" / "codex-marketplace"
  HOOKS_MARKETPLACE_NAME = "agnes-local"; HOOKS_PLUGIN = "agnes-hooks"; HOOKS_CONTRACT_VERSION = "1.0.0"
  def render_hooks_marketplace(root: Path) -> None
      # root/.claude-plugin/marketplace.json  {"name": "agnes-local", "plugins": [{"name": "agnes-hooks", "source": "./plugins/agnes-hooks", "version": HOOKS_CONTRACT_VERSION}]}
      # root/plugins/agnes-hooks/.claude-plugin/plugin.json  {"name": "agnes-hooks", "version": HOOKS_CONTRACT_VERSION, "description": "Agnes session hooks for Codex"}
      # root/plugins/agnes-hooks/hooks/hooks.json:
      #   {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "agnes hook session-start --client codex", "statusMessage": "Agnes"}]}],
      #              "SessionEnd":   [{"hooks": [{"type": "command", "command": "agnes hook session-end --client codex", "timeout": 3}]}]}}
      # idempotent: rewrites only when content differs (so the plugin's hash never changes for no reason)
  # cli/clients/codex.py
  def _hooks_state() -> ArtifactState   # via `codex app-server` JSON-RPC hooks/list (10 s cap): every agnes-hooks hook trusted -> ok;
                                        # any untrusted/modified -> awaiting_review (hint "run /hooks in Codex once"); plugin not installed -> missing; app-server failure -> unknown
  ```
  `converge_global(want_hook=True)`: render → `plugin marketplace add <root>` when `agnes-local` is not registered → `plugin add agnes-hooks@agnes-local` when missing or version differs → row from `_hooks_state()`. `remove_global`: `plugin remove agnes-hooks@agnes-local`, leave the marketplace registration.

- [ ] **Step 1: Failing tests** (append to `tests/test_client_codex.py`)

```python
def test_hooks_plugin_is_rendered_installed_and_reported_awaiting_review(codex_env):
    home, state, clone = codex_env
    from cli import clients
    rep = clients.get("codex").converge_global(want_hook=True, cli_access=False, mcp_required=False, force=False)
    root = home / ".agnes/codex-marketplace"
    hooks = json.loads((root / "plugins/agnes-hooks/hooks/hooks.json").read_text())
    assert hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"] == "agnes hook session-start --client codex"
    assert hooks["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"] == 3
    assert ["plugin", "add", "agnes-hooks@agnes-local"] in [a[1:] for a in _argv(state)]
    row = next(r for r in rep.rows if r.capability == "hooks")
    assert row.state == "awaiting_review" and "/hooks" in row.hint

def test_hooks_reported_ok_once_trusted(codex_env):
    home, state, clone = codex_env
    from cli import clients
    clients.get("codex").converge_global(want_hook=True, cli_access=False, mcp_required=False, force=False)
    s = json.loads(Path(state).read_text()); s["hooks_trust"] = "trusted"; Path(state).write_text(json.dumps(s))
    assert next(r for r in clients.get("codex").status_global() if r.capability == "hooks").state == "ok"

def test_rendering_is_idempotent_so_the_hook_hash_is_stable(codex_env):
    home, state, clone = codex_env
    from cli.clients._codex_hooks_plugin import render_hooks_marketplace
    root = home / ".agnes/codex-marketplace"
    render_hooks_marketplace(root); m1 = (root / "plugins/agnes-hooks/hooks/hooks.json").stat().st_mtime_ns
    render_hooks_marketplace(root); assert (root / "plugins/agnes-hooks/hooks/hooks.json").stat().st_mtime_ns == m1
```

- [ ] **Step 2: Run, expect failures; implement; run** `tests/test_client_codex.py tests/test_cli_doctor*.py -q`; `--lane impacted`.

- [ ] **Step 3: Commit** — `git commit -m "clients: Codex hooks shipped as a local plugin, review state in status/doctor"`

---

### Task 9: Codex workspace files, root marker, CLI access, doctor checks

**Files:**
- Modify: `cli/clients/codex.py` (`converge_workspace`, `remove_workspace`, `status_workspace`, `_write_cli_access`, `_ensure_root_marker`), `cli/commands/init.py` (`--client` repeatable option; `--remove-client`; when `codex` selected: manifest clients, `AGENTS.md`/`CLAUDE.md` split, symlinks, `.codex/config.toml`, root marker), `cli/commands/update.py::_step_workspace` (refresh symlinks + regenerate generated `AGENTS.md` in override mode), `cli/commands/doctor.py` (root-marker hazard check, instruction budget check), `src/initial_workspace.py` (generated `AGENTS.md` is Agnes-owned in the update baseline)
- Create: `cli/clients/_codex_workspace.py`, `tests/test_client_codex_workspace.py`

**Interfaces:**
- Produces (`cli/clients/_codex_workspace.py`):
  ```python
  ROOT_MARKER = ".agnes/workspace.json"
  def split_instructions(claude_md_text: str) -> tuple[str, str]
      # -> (agents_md_text, claude_md_text): AGENTS.md = original minus lines starting with "@"; CLAUDE.md = "@AGENTS.md\n" + the "@…" import lines
  def generate_agents_md_from_template(claude_md_text: str) -> str
      # header "<!-- generated by agnes from CLAUDE.md; edit CLAUDE.md -->\n" + text minus "@" lines
  def link_skills(workspace: Path) -> list[str]          # .agents/skills/<n> -> ../../.claude/skills/<n>; removes dangling; returns names
  def cli_access_body(host: str) -> tuple[str, str, str]  # bodies for [sandbox_workspace_write], [features.network_proxy]; used with _toml.append_list_values / merge_inline_map
  def write_cli_access(config_path: Path, host: str) -> None
  def remove_cli_access(config_path: Path, host: str) -> None   # removes the two roots and the host; drops tables when empty
  def ensure_root_marker(user_config: Path) -> None       # append ROOT_MARKER to project_root_markers (create ['.git', ROOT_MARKER] when absent)
  def instruction_budget_left(workspace: Path) -> int     # 32768 - len(AGENTS.md bytes)
  def marker_hazard(workspace: Path) -> Path | None       # first ancestor (incl. $HOME) holding ROOT_MARKER
  ```

- [ ] **Step 1: Failing tests**

```python
# tests/test_client_codex_workspace.py
import json, os, tomllib
from pathlib import Path
from cli.clients import _codex_workspace as W

def test_split_instructions_keeps_imports_in_claude_md():
    a, c = W.split_instructions("# Agnes\n\nbody\n\n@.claude/CLAUDE.local.md\n")
    assert a == "# Agnes\n\nbody\n\n" and c == "@AGENTS.md\n@.claude/CLAUDE.local.md\n"

def test_link_skills_creates_relative_links_and_prunes(tmp_path):
    (tmp_path / ".claude/skills/one").mkdir(parents=True); (tmp_path / ".agents/skills").mkdir(parents=True)
    os.symlink("../../.claude/skills/gone", tmp_path / ".agents/skills/gone")
    assert W.link_skills(tmp_path) == ["one"]
    assert os.readlink(tmp_path / ".agents/skills/one") == "../../.claude/skills/one" and not (tmp_path / ".agents/skills/gone").exists()

def test_cli_access_merge_and_remove(tmp_path):
    p = tmp_path / "config.toml"; p.write_text('[sandbox_workspace_write]\nwritable_roots = ["~/x"]\n\n[features.network_proxy]\nenabled = true\ndomains = { "a.example" = "allow" }\n')
    W.write_cli_access(p, "agnes.example.com")
    d = tomllib.loads(p.read_text())
    assert d["sandbox_workspace_write"]["writable_roots"] == ["~/x", "~/.config/agnes", "~/.agnes"] and d["sandbox_workspace_write"]["network_access"] is True
    assert d["features"]["network_proxy"]["domains"] == {"a.example": "allow", "agnes.example.com": "allow"}
    W.remove_cli_access(p, "agnes.example.com")
    d = tomllib.loads(p.read_text())
    assert d["sandbox_workspace_write"]["writable_roots"] == ["~/x"] and d["features"]["network_proxy"]["domains"] == {"a.example": "allow"}

def test_network_access_true_is_never_written_without_the_proxy_table(tmp_path):
    p = tmp_path / "config.toml"; W.write_cli_access(p, "h.example")
    d = tomllib.loads(p.read_text())
    assert d["features"]["network_proxy"]["enabled"] is True and d["features"]["network_proxy"]["domains"] == {"h.example": "allow"}

def test_root_marker_appended_once(tmp_path):
    p = tmp_path / "config.toml"; p.write_text('project_root_markers = [".git", ".hg"]\n')
    W.ensure_root_marker(p); W.ensure_root_marker(p)
    assert tomllib.loads(p.read_text())["project_root_markers"] == [".git", ".hg", ".agnes/workspace.json"]
    q = tmp_path / "empty.toml"; W.ensure_root_marker(q)
    assert tomllib.loads(q.read_text())["project_root_markers"] == [".git", ".agnes/workspace.json"]

def test_marker_hazard_finds_home_marker(tmp_path, monkeypatch):
    home = tmp_path / "home"; ws = home / "Work/ws"; ws.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    assert W.marker_hazard(ws) is None
    (home / ".agnes").mkdir(); (home / ".agnes/workspace.json").write_text("{}")
    assert W.marker_hazard(ws) == home / ".agnes/workspace.json"

def test_init_with_codex_writes_workspace_files(init_workspace_default_mode):   # fixture from tests/test_cli_init.py (reuse its helper that runs `agnes init` with the server mocked)
    ws = init_workspace_default_mode(extra_args=["--client", "claude-code", "--client", "codex"])
    assert (ws / "AGENTS.md").exists() and (ws / "CLAUDE.md").read_text().startswith("@AGENTS.md")
    assert json.loads((ws / ".agnes/workspace.json").read_text())["clients"] == ["claude-code", "codex"]
    assert (ws / ".codex/config.toml").exists() and (ws / ".agents/skills").is_dir()

def test_init_claude_only_leaves_claude_md_unchanged(init_workspace_default_mode):
    ws = init_workspace_default_mode(extra_args=[])
    assert not (ws / "AGENTS.md").exists() and not (ws / ".codex").exists() and not (ws / "CLAUDE.md").read_text().startswith("@AGENTS.md")
```

- [ ] **Step 2: Run, expect failures; implement; doctor adds rows** `codex/root-marker` (`hazard: <path> exists above the workspace`), `codex/instruction-budget` (warn when `instruction_budget_left < 8192`), `codex/hooks` (from Task 8). Override mode: when the template zip has no `AGENTS.md`, write `generate_agents_md_from_template(CLAUDE.md)` and register it in the baseline so updates regenerate it.

- [ ] **Step 3: Run** `tests/test_client_codex_workspace.py tests/test_cli_init.py tests/test_cli_init_override.py tests/test_cli_update.py tests/test_cli_update_workspace.py tests/test_cli_doctor*.py -q` → PASS (existing files unchanged); `--lane impacted`.

- [ ] **Step 4: Commit** — `git commit -m "clients: Codex workspace files, root marker, CLI access, doctor checks"`

---

### Task 10: Codex session locator and push

**Files:**
- Create: `cli/clients/_codex_sessions.py`, `tests/test_client_codex_sessions.py`, fixture `tests/fixtures/codex/rollout-simple.jsonl` (a real rollout from the probe run, cwd rewritten to `/WS`, no secrets), `tests/fixtures/codex/rollout-resumed-elsewhere.jsonl`
- Modify: `cli/clients/codex.py::session_files`, `cli/commands/push.py` (`--client` option, `--transcript` option; iterate `enabled clients of the workspace` and upload `client.session_files(workspace)`; filename `codex-<id>.jsonl` for Codex; ledger, private list and redaction unchanged), `cli/lib/private_list.py` (no change if it is id-based; verify), `cli/lib/upload_log.py` (no change; keyed by filename stem).

**Interfaces:**
- Produces:
  ```python
  # cli/clients/_codex_sessions.py
  @dataclass(frozen=True)
  class Rollout: path: Path; session_id: str; cwd: str; turn_cwds: tuple[str, ...]
  def read_rollout_meta(path: Path) -> Rollout | None       # None when the first record is not session_meta
  def belongs_to(r: Rollout, workspace: Path) -> tuple[bool, str]   # (True, "") | (False, reason) reason in {"other_cwd", "resumed_elsewhere"}
  def session_files(workspace: Path, codex_home: Path) -> list[Path]   # sessions/**/rollout-*.jsonl + archived_sessions/*.jsonl that belong
  def skipped(workspace: Path, codex_home: Path) -> list[tuple[Path, str]]  # for the audit line
  ```

- [ ] **Step 1: Failing tests**

```python
# tests/test_client_codex_sessions.py
import json, os
from pathlib import Path
from cli.clients import _codex_sessions as S

def _write(path: Path, cwd: str, turn_cwds: list[str], sid="01a0"):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [{"ordinal": 0, "timestamp": "t", "type": "session_meta", "payload": {"id": sid, "cwd": cwd, "originator": "codex_cli", "cli_version": "0.159.2"}}]
    for c in turn_cwds:
        lines.append({"ordinal": len(lines), "timestamp": "t", "type": "turn_context", "payload": {"cwd": c, "model": "m"}})
    path.write_text("\n".join(json.dumps(l) for l in lines) + "\n")

def test_locator_picks_root_sessions_including_archived_and_realpaths(tmp_path):
    ws = tmp_path / "ws"; ws.mkdir(); link = tmp_path / "link"; os.symlink(ws, link)
    home = tmp_path / ".codex"
    _write(home / "sessions/2026/09/30/rollout-a.jsonl", str(ws), [str(ws)], "a")
    _write(home / "archived_sessions/rollout-b.jsonl", str(link), [str(link)], "b")
    _write(home / "sessions/2026/09/30/rollout-c.jsonl", str(ws / "projects/p"), [str(ws / "projects/p")], "c")   # subfolder: not uploaded (parity)
    _write(home / "sessions/2026/09/30/rollout-d.jsonl", str(tmp_path / "other"), [str(tmp_path / "other")], "d")
    names = sorted(p.name for p in S.session_files(ws, home))
    assert names == ["rollout-a.jsonl", "rollout-b.jsonl"]

def test_resumed_elsewhere_is_skipped_with_reason(tmp_path):
    ws = tmp_path / "ws"; ws.mkdir(); home = tmp_path / ".codex"
    _write(home / "sessions/2026/09/30/rollout-e.jsonl", str(ws), [str(ws), str(tmp_path / "elsewhere")], "e")
    assert S.session_files(ws, home) == []
    assert S.skipped(ws, home) == [(home / "sessions/2026/09/30/rollout-e.jsonl", "resumed_elsewhere")]

def test_push_uploads_codex_rollout_under_client_prefixed_name(push_env, tmp_path):   # push_env from tests/test_cli_push.py: workspace anchored, uploads recorded
    ws, uploads = push_env
    home = tmp_path / ".codex"; os.environ["CODEX_HOME"] = str(home)
    _write(home / "sessions/2026/09/30/rollout-f.jsonl", str(ws), [str(ws)], "f")
    from cli.lib import workspace_manifest as WM; WM.add_client(ws, "codex")
    from typer.testing import CliRunner; from cli.main import app
    r = CliRunner().invoke(app, ["push", "--quiet"]); assert r.exit_code == 0, r.output
    assert any(name == "codex-f.jsonl" for name, _ in uploads)

def test_push_transcript_flag_uploads_that_file_only(push_env, tmp_path):
    ws, uploads = push_env
    f = tmp_path / "rollout-g.jsonl"; _write(f, str(ws), [str(ws)], "g")
    from typer.testing import CliRunner; from cli.main import app
    r = CliRunner().invoke(app, ["push", "--quiet", "--client", "codex", "--transcript", str(f)]); assert r.exit_code == 0, r.output
    assert [n for n, _ in uploads] == ["codex-g.jsonl"]
```

- [ ] **Step 2: Run, expect failures; implement.** In `push.py` keep the Claude path exactly as is (tests unchanged) and add the Codex branch; the audit line for skipped sessions goes to the existing `agnes-sessions-private-skipped.txt` writer with reason `resumed_elsewhere`.

- [ ] **Step 3: Run** `tests/test_client_codex_sessions.py tests/test_cli_push.py tests/test_cli_hook.py -q` → PASS; `--lane impacted`.

- [ ] **Step 4: Commit** — `git commit -m "clients: Codex session locator and push"`

---

### Task 11: Server — Codex rollout converter, usage, cost labelling, search

**Files:**
- Create: `services/session_pipeline/codex_rollout.py`, `tests/test_codex_rollout_converter.py`, fixtures `tests/fixtures/codex/rollout-turns.jsonl` (two turns with `token_count` records; from the probe run, scrubbed)
- Modify: `services/session_pipeline/lib.py::parse_jsonl` / `parse_jsonl_text` (detect `session_meta` first record → convert), `services/session_processors/usage.py` (no change expected; verify `iter_turn_usage` works on converted records), `src/session_search.py::_texts` (Codex `response_item` message payloads), `app/api/admin_sessions.py` (viewer shows `client: codex` badge from the converted records' `client` field — small), usage views/CLI that print cost: label `NULL` cost as "unknown (no price table)" (`app/api/me_stats.py`, `app/services/usage_stats.py` — find the cost rendering with `git grep cost_usd app/`), `src/llm_pricing.py` (`price_for(model)` returns `None` for `codex` client usage rows instead of the most-expensive tier: add `known_model(model) -> bool` and have the usage processor write `cost_usd = NULL` when the session client is `codex` and the model is unknown).

**Interfaces:**
- Produces:
  ```python
  # services/session_pipeline/codex_rollout.py
  def is_codex_rollout(first_record: dict) -> bool                 # type == "session_meta"
  def convert(records: list[dict]) -> list[dict]
      # -> Claude-shaped records:
      #  user:      {"type": "user", "uuid": f"{sid}:{ordinal}", "parentUuid": prev, "timestamp": ts, "sessionId": sid, "cwd": cwd, "client": "codex",
      #              "message": {"role": "user", "content": [{"type": "text", "text": ...}]}}
      #  assistant: {"type": "assistant", "uuid": ..., "parentUuid": ..., "timestamp": ts, "sessionId": sid, "cwd": turn_cwd, "client": "codex",
      #              "message": {"role": "assistant", "model": model, "content": [text blocks + {"type": "tool_use", "id", "name", "input"}],
      #                          "usage": {"input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"}}}
      #  tool results -> {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id", "content"}]}}
      # usage per turn = delta of consecutive event_msg/token_count.info.total_token_usage
      #   input_tokens = Δinput_tokens - Δcached_input_tokens ; cache_read_input_tokens = Δcached_input_tokens ;
      #   cache_creation_input_tokens = Δcache_write_input_tokens ; output_tokens = Δoutput_tokens (reasoning is inside output)
      # the first assistant record of a turn carries the turn's usage; others carry none
      # unknown record types ignored; `codex_cli_version` from session_meta on every record
  ```

- [ ] **Step 1: Failing tests**

```python
# tests/test_codex_rollout_converter.py
import json, pathlib
from services.session_pipeline import codex_rollout as C
from services.session_pipeline.lib import parse_jsonl
from services.session_processors.usage_lib import iter_turn_usage

FIX = pathlib.Path("tests/fixtures/codex/rollout-turns.jsonl")

def test_detect_and_convert_shapes():
    records = [json.loads(l) for l in FIX.read_text().splitlines()]
    assert C.is_codex_rollout(records[0])
    out = C.convert(records)
    assert out[0]["type"] == "user" and out[0]["client"] == "codex" and out[0]["sessionId"]
    assistants = [r for r in out if r["type"] == "assistant"]
    assert assistants and all(r["message"]["role"] == "assistant" for r in assistants)

def test_usage_is_a_delta_of_cumulative_totals_not_a_sum_of_snapshots():
    records = [json.loads(l) for l in FIX.read_text().splitlines()]
    totals = [r["payload"]["info"]["total_token_usage"] for r in records if r["type"] == "event_msg" and r["payload"].get("type") == "token_count"]
    turns = list(iter_turn_usage(C.convert(records)))
    assert sum(t["output_tokens"] for t in turns) == totals[-1]["output_tokens"]
    assert sum(t["input_tokens"] + t["cache_read_tokens"] for t in turns) == totals[-1]["input_tokens"]

def test_shared_reader_converts_transparently(tmp_path):
    p = tmp_path / "codex-x.jsonl"; p.write_text(FIX.read_text())
    turns = parse_jsonl(p)
    assert turns[0]["type"] in ("user", "assistant") and turns[0].get("client") == "codex"

def test_session_search_finds_text_in_a_rollout(tmp_path):
    from src.session_search import search_transcripts   # use the module's public entry; adjust the name to the real one
    p = tmp_path / "codex-x.jsonl"; p.write_text(FIX.read_text())
    needle = json.loads(FIX.read_text().splitlines()[3])["payload"]["content"][0]["text"][:12]
    res = search_transcripts([p], needle, max_files=5, max_bytes=10**6)
    assert res.hits
```

- [ ] **Step 2: Run, expect failures; implement; run** `tests/test_codex_rollout_converter.py tests/test_session_pipeline*.py tests/test_usage*.py tests/test_session_search*.py -q`; `--lane impacted`.

- [ ] **Step 3: Cost labelling test** (append):

```python
def test_codex_session_with_unknown_model_gets_null_cost(seeded_app, tmp_path, monkeypatch):
    # run the usage processor on the fixture as user 1, then read usage rows: cost_usd is None and the API labels it
    ...
```
Write it against the real processor entry (`services/session_processors/usage.py::process_single_session` or the processor class) and the `GET /api/me/stats` shape — copy the pattern from `tests/test_usage_processor*.py`.

- [ ] **Step 4: Commit** — `git commit -m "sessions: convert Codex rollouts at the shared reader; usage deltas; cost unknown"`

---

### Task 12: Onboarding, install prompt, docs

**Files:**
- Modify: `cli/commands/onboard.py` (`--client`; `claude` on PATH required only when `claude-code` is selected; Codex branch: `codex` on PATH, then `agnes global enable --client codex` + `agnes init --client codex`), `app/api/llms_txt.py` + `app/web/setup_instructions.py` (Codex variant of the paste-in prompt: install CLI, `agnes onboard --server-url … --client codex`, restart Codex, run `/hooks` once), `app/web/templates/_agent_setup.jinja` (no change if the tile loop already passes the client id), `docs/clients.md` (new: capability table from `src/clients.py`, review step, CLI access scopes, root marker, session rules, IDE limits), `docs/README.md` (link), `app/user_docs/using-agnes-from-codex.md` (front matter per `docs/user-documentation.md`), `changelog.d/multi-client-codex.md` (final wording), `CONTRIBUTING.md` sync-map (row: a new client adapter must add `src/clients.py` entry, `cli/clients/<id>.py`, shim tests, docs/clients.md row, probe run).
- Test: `tests/test_cli_onboard*.py` (Codex branch with the shim), `tests/test_llms_txt*.py` (Codex variant renders and never contains `claude` commands), `tests/test_user_docs*.py` (new page validates), `tests/test_document_links.py`.

- [ ] **Step 1: Failing tests** — onboard with `--client codex` and no `claude` on PATH exits 0 and calls `global enable --client codex` then `init --client codex` (record via monkeypatched `subprocess.run`); `GET /llms.txt?agent=codex` contains `agnes onboard` with `--client codex` and `/hooks`, not `claude`; the user-docs page lists `requires:` nothing and renders.

- [ ] **Step 2: Implement; run** the tests + `python3 scripts/verify_syncmap.py` + `tests/test_changelog_integrity.py tests/test_document_links.py tests/test_contributing_sync_map.py -q`; `--lane impacted`.

- [ ] **Step 3: Commit** — `git commit -m "onboarding and docs for Codex"`

---

## Self-review notes

- Spec coverage: §3.1→T1, §3.2→T2/T3, §3.3→T2/T4, §3.4→T4, §3.5→T11, §4.1→T7, §4.2→T7 (+T6 rails file), §4.3→T5/T6/T7, §4.4→T8, §4.5→T9 (+T7 flag), §4.6→T9, §4.7→T10/T11, §4.8→T12, §8.1 probe → already committed with the spec, §8.2 guards → T3/T5/T6, §8.3 → manual, not a task.
- Type consistency: `Report`/`ArtifactState` (T2) used by T3/T7/T8/T9; `_toml` API (T2) used by T7/T9; `register_foundation_proxies` (T6) called from `server.py::run()`; `session_files` (T10) called from `push.py`; `Manifest` (T4) used by T9/T10.
- Review Focus 1–5 are pinned in T2, T7, T9, T10, T5 respectively.
