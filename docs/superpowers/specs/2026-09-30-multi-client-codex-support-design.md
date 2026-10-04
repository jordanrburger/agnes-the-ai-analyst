# Multi-client Agnes: full Codex support next to Claude Code

Date: 2026-09-30
Status: design approved in conversation; implementation starts from this
document. Companion plan: `docs/superpowers/plans/2026-09-30-multi-client-codex-support.md`.

## 1. Problem

Agnes reaches an analyst through one coding-agent client, Claude Code. The
CLI writes Claude's files (`CLAUDE.md`, `.claude/settings.json`, hooks, slash
commands), shells out to `claude` for plugins and MCP registration, finds
session transcripts only under `~/.claude/projects/`, and the server parses
uploaded transcripts as Claude Code JSONL. Forty-four CLI modules name a
Claude path or command directly.

A customer now runs analysts on OpenAI Codex as well as Claude Code and asked
for parity: the same global layer (skills, data, connections, review helpers),
the same workspace, the same session upload, the same onboarding — with
Claude Code untouched, and a third client one adapter away instead of another
pass over forty-four files.

This document fixes the architecture and every decision that was verified
against the real Codex CLI (0.159.2), an independent re-measurement, a review
by a Codex model, a CLI↔MCP gap audit of this repository, and a sandbox study.
Evidence is summarised in §9; the raw measurements ship as a repeatable
probe (§8.1).

Out of scope, each a separate design: a central data root outside the
workspace with per-instance profiles; client-side telemetry; the web
"verified connection" journey (per-client connection state, "Your
connections" page) from the client-onboarding proposal — this document adopts
only that proposal's contracts (one shared client definition, a workspace
manifest, per-client maintenance, macOS/Windows evaluations).

## 2. Terminology

- **Client** — the coding agent the analyst types into: Claude Code, Codex.
  (A customer document calls the analyst workspace a "harness"; this document
  never does.)
- **Surface** — a client's delivery form: `cli`, `desktop`, `ide`.
- **Global layer** — what `agnes global enable` converges for one user across
  every directory.
- **Workspace** — the folder `agnes init` creates and `workspace_root` anchors.
- **Capability** — one thing the CLI does for a client: `instructions`,
  `mcp`, `plugins`, `hooks`, `workspace`, `sessions`, `launch`, `cli_access`.
- **Capability state** — `ok`, `missing`, `drifted`, `awaiting_review`,
  `degraded`, `unsupported`, `unknown` — always visible, never silent.

## 3. Architecture

### 3.1 One client definition (`src/clients.py`)

A stdlib-only module, importable by the web app and the CLI without either
importing the other:

```python
@dataclass(frozen=True)
class ClientDef:
    id: str                      # "claude-code", "codex"
    label: str
    surfaces: tuple[str, ...]    # ("cli", "desktop", "ide")
    capabilities: Mapping[str, str]   # capability -> "supported" | "degraded" | "unsupported"
    notes: Mapping[str, str]     # capability -> one-line reason for degraded/unsupported

CLIENTS: tuple[ClientDef, ...]
def client(id: str) -> ClientDef
```

`app/web/agent_registry.py` keeps its `Agent` dataclass and public names but
derives the `commands`-capable tiles for Claude Code and Codex from
`CLIENTS`; the connector-only tiles (Claude Desktop, claude.ai, ChatGPT) stay
as they are. `tests/test_agent_registry_single_source.py` grows one assertion:
every `ClientDef` has a tile and every tile with a local adapter has a
`ClientDef`.

Declared states for Codex (from measurements, §9):

| capability | claude-code | codex | note |
|---|---|---|---|
| instructions | supported | supported | `~/.codex/AGENTS.md`, or `AGENTS.override.md` when non-empty |
| mcp | supported | supported | hosted HTTP MCP (PAT via headers helper / header) + local stdio `agnes mcp` (§4.3) |
| plugins | supported | supported (cli, desktop) / unsupported (ide) | Claude-format marketplace accepted; plugin `agents/` not surfaced |
| hooks | supported | supported after review (cli, desktop) / unsupported (ide) | user reviews once with `/hooks` |
| workspace | supported | supported | `AGENTS.md`, `.agents/skills`, `.codex/config.toml` |
| sessions | supported | supported | rollout files by cwd |
| launch | supported | supported | `codex` / `codex --cd` |
| cli_access | supported | supported (workspace) / opt-in (global) | sandbox widening, §4.5 |

### 3.2 Client adapters (`cli/clients/`)

```
cli/clients/
  __init__.py      # enabled_clients(), get(id), detect_all()
  base.py          # Client protocol + result dataclasses
  claude_code.py   # today's behaviour, moved behind the protocol
  codex.py         # new
  _toml.py         # atomic, parse-checked TOML edits (Codex config)
```

```python
class Client(Protocol):
    definition: ClientDef
    def detect(self) -> Installed | None                    # binary, version, config home
    def instructions(self) -> InstructionsTarget            # upsert/remove/state of the rails block
    def mcp(self) -> McpRegistrar                           # register/unregister/state
    def plugins(self) -> PluginManager                      # reconcile(manifest) / list / prune
    def hooks(self) -> HookInstaller                        # install/remove/state (incl. review state)
    def workspace(self) -> WorkspaceFiles                   # render/refresh/state of workspace files
    def sessions(self) -> SessionLocator                    # transcripts of one workspace
    def launch(self, workspace: Path) -> list[str]          # argv to open the client there
    def cli_access(self) -> CliAccess                       # sandbox widening (workspace / global)
```

Rules:

- Nothing outside `cli/clients/` names `~/.claude`, `~/.codex`, `claude plugin`,
  `codex plugin`, `CLAUDE.md`, `AGENTS.md` or a client's session directory.
  `tests/test_client_adapter_boundary.py` greps for it; the initial allowlist
  is the set of legacy modules the refactor has not yet moved, and shrinks to
  empty within this change.
- Every converging command (`global enable|disable|status`, `init`, `update`,
  `push`, `onboard`, `doctor`) iterates `enabled_clients()` and calls the same
  capability on each. A failure for one client is recorded in that client's
  report and never stops the loop.
- The Claude Code adapter is a move, not a rewrite: `cli/lib/user_scope.py`,
  `cli/lib/hooks.py`, `cli/lib/commands.py`, `cli/lib/session_paths.py` and
  the Claude branches of `refresh_marketplace.py` / `global_scope.py` are
  called from `claude_code.py`. Behaviour-capture tests (§8.2) pin the files
  written and commands issued before and after the move.

### 3.3 Enabled clients

- **Global layer:** `clients: [claude-code, codex]` in the CLI config
  (`~/.config/agnes/config.yaml`). First `agnes global enable` without
  `--client` fills it with the clients `detect_all()` finds; `--client` sets
  it explicitly. `global_scope`, `global_hook` keep their meaning per client.
- **Workspace:** `.agnes/workspace.json`:

  ```json
  {"schema_version": 1, "workspace_id": "<uuid4>", "server": "<origin>",
   "clients": ["claude-code", "codex"], "created_by": "<agnes version>"}
  ```

  Written by `agnes init`; a legacy workspace (sentinel `.claude/init-complete`,
  no manifest) is treated as `clients: ["claude-code"]` and gets a manifest on
  its next `agnes update`. The file holds references only, never a token.
  `is_workspace_shaped()` accepts the manifest as a fourth marker.

### 3.4 One hook entry point

`agnes hook <event> --client <id>` reads the client's payload from stdin and
does the client-neutral thing:

- `session-start`: prints the previous update's problem report as
  `additionalContext` (the logic of `agnes statusline --session-start`),
  then starts a detached `agnes update --quiet`. Returns in well under a
  second.
- `session-end`: starts a detached `agnes push --quiet` with stdio redirected
  and returns immediately (Codex kills the hook after 1–3 s; §9 E21).

The command string registered with a client never changes across Agnes
versions, so a client that hashes hook definitions (Codex) asks for review
once.

### 3.5 Server-side transcript converters

Uploaded transcripts keep their native format on disk. The single reader every
processor and viewer uses (`services/session_pipeline/lib.py::parse_jsonl` /
`parse_jsonl_text`) detects the format from the first record and converts a
Codex rollout to the Claude-shaped record list the processors already consume
(`services/session_pipeline/codex_rollout.py`). `src/session_search.py`, the
one reader that parses lines itself, is switched to the shared reader.

## 4. The Codex adapter

Every item here was verified on Codex CLI 0.159.2 unless marked *unverified*.

### 4.1 Plugins

- Register the existing per-user clone: `codex plugin marketplace add
  ~/.agnes/marketplace` (marketplace name `agnes`, `source_type = "local"`;
  Claude-format `.claude-plugin/marketplace.json` is accepted as is).
- Reconcile against the served manifest with `codex plugin list --json`:
  `plugin add <p>@agnes` when missing or when the manifest version differs
  from the installed one; `plugin remove` when the plugin left the user's
  entitlement. The version comes from `plugin.json` only.
- A plugin whose config row says `enabled = false` is the user's opt-out: it
  is never re-added (a re-add flips it back on) and is reported as
  `drifted: disabled by user`.
- Plugin content on Codex: `skills/` load everywhere; `commands/*.md` become
  skills named `<plugin>:source-command-<cmd>`; `.mcp.json` servers are
  started per session; `agents/*.md` produce nothing (state `unsupported`,
  reported once in status, not per plugin); `hooks/hooks.json` are registered
  as plugin hooks that need review.
- A renamed or missing clone directory breaks `plugin list`/`plugin add`
  while sessions keep serving the cache; the adapter reports `unknown` with
  the repair hint (`agnes refresh-marketplace --bootstrap`).

### 4.2 Instructions

The rails block (marker-fenced, ≤ 2 KiB) is upserted into `$CODEX_HOME/AGENTS.md`,
or into `AGENTS.override.md` when that file exists and is non-empty (it
replaces `AGENTS.md` entirely). `$CODEX_HOME` defaults to `~/.codex`. The
block text is client-specific: `cli/templates/global_rails_codex.md` names
the MCP tools (`catalog`, `schema`, `describe`, `query`, `snapshot_create`,
…) where the Claude template names CLI commands; both follow the same
protocol and `tests/test_global_rails_parity.py` checks that every step in
one has its counterpart in the other.

### 4.3 MCP

One table, written by `cli/clients/_toml.py` (read → parse → edit the
`[mcp_servers.agnes]` table only → write to a temp file → parse the result →
atomic replace), under the CLI's convergence lock:

```toml
[mcp_servers.agnes]
command = "<absolute path of the agnes launcher>"
args = ["mcp"]
startup_timeout_sec = 30
```

- `codex mcp add` is not used: re-adding replaces the table (dropping
  `startup_timeout_sec`), the command rewrites every `[mcp_servers.*]`
  table and drops comments, and there is no locking (10 parallel adds → 1–3
  survive). The adapter identifies its table by name, never by comment
  markers, and never rewrites other tables.
- `required` stays unset: Codex does not wait for an optional server before
  the first turn (< 1 s grace); with `required = true` it waited (thread start
  1.9 s) but a failing Agnes would keep Codex from starting at all. The
  adapter accepts `agnes global enable --mcp-required` for installations that
  want that trade-off, and reports it in status.
- Consequence for the stdio server: its cold start (8.1 s measured cold, 1.4 s
  warm) is cut by deferring the heavy imports until the first tool call, with
  a target of `initialize` in under one second cold. `tests/test_mcp_stdio_startup.py`
  pins the import set of `cli/mcp/server.py` at module import.
- Tool approval: the adapter sets nothing; Codex's default (`auto`) prompts
  unless a tool declares `readOnlyHint`. Read-only stdio tools declare it.

**Parity with the CLI (decisions B + HTTP).** The audit found that of the 38
capabilities the instructions tell an agent to use, 26 are unreachable with
the stdio server alone and 13 with stdio + HTTP; snapshots have no MCP tool
anywhere. Two registrations per client close that, and #1707 decision 8
stands unamended:

- **Hosted HTTP MCP, registered directly.** The client gets a second table,
  `[mcp_servers.agnes-server]`, pointing at `{server}/api/mcp/http` — every
  foundation tool, single-sourced, RBAC applied server-side per call, no
  cold-start race. Codex authenticates with `http_headers_helper =
  "agnes mcp headers"`: a local command that prints
  `{"Authorization": "Bearer <PAT>"}` from the CLI's stored token, re-run by
  Codex after a 401/403, so no second copy of the secret exists and rotation
  is free. Claude Code has no headers helper; its registration
  (`claude mcp add --scope user --transport http agnes-server <url> -H
  "Authorization: Bearer <PAT>"`) carries the PAT in Claude's own config and
  `agnes update` rewrites it on every convergence — the one documented
  trade-off, chosen over leaving Claude on the local server alone.
  A PAT carries scope `read` on the streamable mount; the non-admin write
  tools (library, stack, artifacts, queued semantic edits) are verified to
  work with it during the rebuild, or reported `unavailable` in the rails.
- **B — the stdio server gains the local tools it lacks:** `snapshot_create`
  (with `estimate=true`, `select`, `where`, `limit`, `as_name`, `ttl`),
  `snapshot_list`, `snapshot_drop`, `disk_info`, `skills_show`, and
  `query(scope="auto")` with the CLI's local-then-server fallback and
  `[scope]` note. These "genuinely need a local process", the criterion
  `STDIO_TOOL_NAMES` states. The Typer-free core lives in
  `cli/lib/snapshot.py`; the CLI and the tools call it.
- **The stdio registration exposes only local-data tools** to a client that
  also has the HTTP registration: `enabled_tools` on the stdio table lists
  `query`, `query_local`, `pull`, `snapshot_create`, `snapshot_list`,
  `snapshot_drop`, `disk_info`, `skills_show`, `server_info`, so a tool name
  that exists on both servers (`catalog`, `schema`, …) is offered once, from
  the server. The static stdio set is unchanged; the trimming is client
  configuration Agnes owns.
- `glossary_get` on the foundation surface closes the last server-side gap;
  `fetch_via` in the catalog payload and the query hints render tool names
  when the caller is an MCP surface.
- `tests/test_instruction_surface_parity.py` walks the rails templates and
  the built-in plugin skills, extracts every `agnes …` command, and asserts
  an MCP counterpart exists (stdio static, stdio local, or the foundation
  surface), with a short exemption list (`agnes init`, `agnes update`,
  `agnes push`, `agnes global`, `agnes auth`).

An earlier revision of this design proxied an allowlist of foundation tools
through the stdio server with the stored PAT. The decision owner (#1707
decision 8) asked for the direct HTTP registration instead; it is simpler,
needs no allowlist to keep in step, and keeps the stdio server the small
local-data server decision 8 describes. The proxy was built and reviewed on
the branch and is removed by the rebuild; its tests and allowlist go with it.

### 4.4 Hooks

Agnes's hooks are shipped in a plugin, not in `~/.codex/hooks.json`:

- The CLI generates a local marketplace `~/.agnes/codex-marketplace/`
  (`.claude-plugin/marketplace.json`, one plugin `agnes-hooks` with
  `hooks/hooks.json` holding SessionStart → `agnes hook session-start --client codex`
  and SessionEnd → `agnes hook session-end --client codex`, plus a
  SessionEnd `timeout: 3`). It is registered as marketplace `agnes-local`
  and installed with `plugin add agnes-hooks@agnes-local`.
- Why a plugin: a plugin hook's trust key is
  `agnes-hooks@agnes-local:hooks/hooks.json:<event>:0:0` — no absolute path,
  independent of the user's own `hooks.json` and of its ordering, and it
  survived a version bump and remove + add. A user-file hook's key is
  positional and path-bound: inserting a hook before it or moving `$HOME`
  drops trust.
- The plugin's version is the hook contract version; it changes only when a
  hook definition changes, which is what makes review a one-time step.
- Trust is the user's: the adapter never writes `hooks.state`. Status reads
  the app-server `hooks/list` method (with a 10 s cap; `unknown` on failure)
  and shows `awaiting_review` with the hint "run `/hooks` in Codex once".
  `agnes doctor` repeats it. Fleet operators can pre-trust through Codex's
  managed configuration (`requirements.toml`); the docs point there.
- Claude Code does not receive this plugin (its hooks stay in
  `.claude/settings.json` / `~/.claude/settings.json`), so no hook runs twice.
- SessionEnd is best-effort (1–3 s budget, not fired on SIGTERM/SIGHUP): the
  next session-start update uploads whatever was missed, as today.

### 4.5 CLI access from a Codex session

Measured: a command the model runs in Codex's default sandbox can write the
workspace and read anything, has no network, and cannot write
`~/.config/agnes` or `~/.agnes`. So `agnes catalog`, `agnes query --remote`,
`agnes pull` and `agnes snapshot create` fail from the model's shell, with
no prompt and no retry, while the stdio MCP server (started by Codex, outside
the sandbox) works. MCP is therefore the primary path on Codex (§4.3), and
the CLI is made usable in two scopes:

- **Workspace (default, parity with Claude Code):** `agnes init` writes to
  `<workspace>/.codex/config.toml` the narrowest widening that makes the CLI
  work, mirroring the `Bash(agnes:*)` allow rules Agnes already writes into
  the workspace's `.claude/settings.json`:

  ```toml
  [sandbox_workspace_write]
  writable_roots = ["~/.config/agnes", "~/.agnes"]
  network_access = true

  [features.network_proxy]
  enabled = true
  domains = { "<agnes host>" = "allow" }
  ```

  The proxy limits every command's network to the listed host (a second host
  got `403 blocked-by-allowlist`); `network_access = true` alone would open
  all hosts and is never written without the proxy table. The clone
  directory itself is never a writable root (its `.git` would stay
  read-only). Codex applies a project's `.codex/config.toml` once the folder
  is trusted, which it asks on first use. Writes are TOML-aware merges: an
  existing `domains` map gets the host added, an existing `writable_roots`
  list gets the two paths appended.
- **Global (opt-in):** `agnes global enable --cli-access` writes the same
  block to the user config, for people who run Agnes commands outside the
  workspace. Not a default: it widens every command the model runs in every
  folder.
- **Not written by the adapter:** an exec-policy allow rule for `agnes`. It
  runs the command fully unsandboxed, matches by basename unless pinned with
  `host_executable`, and covers only plain invocations (`agnes … | jq` falls
  back to the sandbox). If the user accepts Codex's own escalation prompt,
  Codex writes an unpinned rule; the docs say so.
- Status shows `cli_access` per scope; `agnes global disable` and
  `agnes init --remove-client codex` remove exactly what was written.
- The proxy feature is marked experimental by Codex; the compatibility probe
  (§8.1) re-measures it on every Codex release.

### 4.6 Workspace files

When `codex` is among the workspace's clients:

- `AGENTS.md` is the canonical instruction file. Default mode: `agnes init`
  renders the same server content into `AGENTS.md` and writes `CLAUDE.md`
  as `@AGENTS.md` plus the Claude-only tail (the `@.claude/CLAUDE.local.md`
  import). Override mode (customer template): the template ships
  `AGENTS.md`; when it does not, Agnes generates one from the template's
  `CLAUDE.md` (drops `@`-imports, adds a "generated from CLAUDE.md" header)
  and regenerates it on every template update; it is an Agnes-owned file in
  the update baseline.
- Workspaces whose clients are only `claude-code` are not touched: their
  `CLAUDE.md` rendering does not change.
- Skills live once: for every `.claude/skills/<n>` a symlink
  `.agents/skills/<n>` (relative), created on init and refreshed on update;
  dangling links are removed. Codex reads `.agents/skills` from the project
  root; Claude ignores that directory.
- No `.codex/hooks.json` in the workspace (hooks come from the plugin, §4.4);
  `.codex/config.toml` carries only the CLI-access block (§4.5).
- Project root for non-git workspaces: the user config gets
  `project_root_markers = [".git", …existing…, ".agnes/workspace.json"]`.
  A bare `.agnes` marker is unusable — `~/.agnes` exists on every Agnes
  machine and would make `$HOME` the project root of every non-git folder.
  The marker path must never exist in `$HOME` or above a workspace;
  `agnes init` already refuses `$HOME`, and `agnes doctor` checks the
  ancestors. Nearest marker wins: a project folder that is its own git
  repository stops inheriting the workspace root; the docs say so.
- Instruction budget: Codex cuts project docs at 32,768 bytes summed
  root-first, silently, dropping a nested file entirely when the root fills
  the budget. `agnes doctor` warns when the root `AGENTS.md` leaves less
  than 8 KiB. The limit is not raised globally. It is raised per workspace:
  when the root `AGENTS.md` leaves less than 8 KiB, `agnes init --client
  codex` and `agnes update` write `project_doc_max_bytes = 65536` into the
  workspace `.codex/config.toml` and record it in
  `.agnes/instruction-limit.json`; removal takes back only that value, and a
  limit the user set in the workspace is never overwritten (amended
  2026-10-03 after a deployed workspace template measured 42 KB).
- `agnes init --client codex` on a workspace that already has Claude adds
  Codex without touching Claude's files; `--remove-client` reverses it.

### 4.7 Sessions

- Locator: rollout files under `$CODEX_HOME/sessions/**/rollout-*.jsonl` and
  `$CODEX_HOME/archived_sessions/*.jsonl`. The first record is `session_meta`
  with `id` and `cwd`; a session belongs to the workspace when
  `realpath(cwd) == realpath(workspace_root)` **and** every `turn_context.cwd`
  in the file is inside the workspace (a session resumed from another
  directory appends to the same file; such a session is skipped and logged
  like a private one, never partially uploaded). Symlinked paths are
  compared as realpaths. Files are the source of truth; the SQLite thread
  index is not read.
- Parity with Claude Code: only sessions started at the workspace root are
  uploaded; sessions started in project subfolders are not (open question
  for both clients, unchanged here).
- Upload: the raw rollout, filename `codex-<session_id>.jsonl`, through the
  existing `/api/upload/sessions` (gzip capability as today), de-duplicated
  by session id + byte size in the existing ledger, skipped when the id is on
  the private list (`/agnes-private` works by id for both clients), with the
  same token redaction. `agnes hook session-end --client codex` passes
  `transcript_path` so the common case needs no scan.
- Server: `codex_rollout.py` converts to the Claude-shaped records: one
  `user` record per `UserPromptSubmit`/user message, `assistant` records with
  `usage` derived from `event_msg/token_count` — per turn as the delta of
  `total_token_usage` (never a sum of `last_token_usage` snapshots; cached
  input is a subset of input; reasoning output is a breakdown of output),
  tool calls and outputs mapped to tool-use blocks, `cwd`, `model`,
  `session_id`, `cli_version` carried. Unknown record types are ignored, and
  the converter records `codex_cli_version` so a format change is diagnosable.
  Fixtures: one rollout per Codex version the probe was run on.
- Cost: `src/llm_pricing.py` has no OpenAI models; usage rows from Codex
  sessions carry `cost_usd = NULL` and the usage views label it "unknown
  (no price table)". No fallback to the most-expensive tier for reporting.

### 4.8 Onboarding, web, docs

- `agnes init --client <id>[,<id>]`, `agnes onboard --client`, `agnes update`
  and `agnes doctor` take the client list from the manifest / config; the
  install prompt (`app/api/llms_txt.py`) renders the Codex variant (install
  the CLI, `agnes onboard --client codex`, restart Codex, review hooks with
  `/hooks`) when the picker's client is Codex. `onboard` no longer requires
  `claude` on PATH when Codex is the chosen client.
- `agnes global status` and `agnes doctor` print one block per client.
- Docs: `docs/global-distribution.md` gains a Codex section;
  `docs/clients.md` (new) holds the capability table, the review step, the
  CLI-access scopes, the non-git root marker, the session rules;
  `app/user_docs/` gets a "Using Agnes from Codex" page; CHANGELOG fragment.

## 5. What does not change

- Claude Code behaviour, file by file: the behaviour-capture tests (§8.2)
  fail on any difference.
- Session upload policy: from the anchored workspace, private list applies,
  catch-up on the next update. (A customer asked for "update never uploads";
  that is a separate decision affecting both clients and is not taken here.)
- The stack model: the global layer installs the user's stack, not "all
  plugins" (a customer's wording; the product decision is separate).
- RBAC, audit posture, the A3 PG-first ratchet, the REST×CLI×MCP sync-map.

## 6. Failure model

| situation | what the user sees |
|---|---|
| `codex` not installed | client `codex: missing (not detected)`; other clients converge |
| hooks not yet reviewed | `hooks: awaiting_review — run /hooks in Codex once`; update/push do not run from Codex until then, the next `agnes update` from anywhere still converges |
| Agnes server unreachable | the HTTP registration's tools fail per call with the server's error; the local stdio tools keep working; `server_info` says so |
| cold stdio start slower than the first turn | tools absent in that turn; the rails tell the model to call `server_info` and retry; acceptance test tracks the cold-start target |
| `config.toml` unparsable | adapter refuses to write, reports `unknown: config.toml does not parse`, never "fixes" a user's file |
| session resumed outside the workspace | skipped with an audit line, never partially uploaded |
| unknown model in a Codex session | tokens counted, cost `NULL`, labelled |

## 7. Security notes

- The adapter writes only tables/blocks/files it owns and recognises by
  name; it never touches other MCP servers, marketplaces, hooks or rules.
- The PAT reaches only the configured instance origin: Codex asks
  `agnes mcp headers` for it per request (nothing stored in Codex's config),
  Claude's registration carries it as a header in Claude's own config and
  `agnes update` rewrites it; the CLI-access block never lists a secret, the
  manifest holds references only.
- The CLI-access widening is workspace-scoped by default and opt-in
  globally; no `network_access = true` without the domain allow-list; no
  exec-policy rule written.
- Hook trust stays with the user (`/hooks`) or the fleet's managed config.
- Codex-format uploads pass the same redaction as Claude transcripts.

## 8. Testing

### 8.1 Compatibility probe (real Codex, manual)

`scripts/dev/codex_compat_probe.py` is the measured probe from this design
(37 checks: marketplace, plugin lifecycle, MCP registration, instructions,
root markers and the `~/.agnes` hazard, doc budget, hook trust/payload/timing,
sessions) plus the sandbox matrix. It installs nothing globally, runs in a
throwaway `HOME` outside `/tmp`, and prints PASS/FAIL/INFO with evidence.
It is run by hand on every new Codex release and before each Codex-touching
release of Agnes; its results file is attached to the PR.

### 8.2 CI (no Codex binary)

- **Behaviour capture for Claude Code:** before the refactor, a test records
  for `global enable|disable|status`, `init`, `update`, `push` the files
  written and the `claude …` argv issued (with `claude` shimmed); after the
  refactor the same test must pass unchanged.
- **Codex adapter contract tests** with a `codex` shim: a script that answers
  `--version`, `plugin marketplace add|list`, `plugin add|remove|list --json`,
  `mcp get --json`, `app-server` `hooks/list` from a JSON fixture and records
  argv. Covers reconcile (missing / stale / disabled / prune), TOML edits
  (existing tables preserved, comments outside our table preserved,
  unparsable file refused), instructions (AGENTS.md vs override), hooks plugin
  generation and review-state reporting, root-marker merge, CLI-access merge,
  session locator (cwd / realpath / resumed-elsewhere / archived).
- **Parity guards:** `test_instruction_surface_parity.py`,
  `test_global_rails_parity.py`, the amended stdio guard, the adapter
  boundary grep.
- **Server:** converter fixtures (a real rollout per Codex version, secrets
  scrubbed), usage delta semantics, `cost_usd NULL` labelling,
  `session_search` through the shared reader.
- **Existing lanes:** `tests/test_mcp_tool_parity.py`, audit posture and
  catalog tests for the new tools, the REST×CLI×MCP triple-surface guard for
  `glossary_get`, smoke coverage on both backends.

### 8.3 Acceptance with real clients (before calling the port done)

Codex CLI and desktop: install → refresh → disable → remove a plugin; review
hooks once and see update/push run; first turn after a machine restart sees
the Agnes tools; `catalog`/`query`/`snapshot_create` through MCP; the same
through the CLI in a workspace (`.codex/config.toml`) and, with `--cli-access`,
outside it; a non-git workspace opened in a project subfolder loads the root
instructions and skills; a session uploaded and visible in the transcript
viewer with usage; private session skipped. IDE extension: MCP and
instructions only, plugins reported unsupported. Windows: the macOS/Windows
evaluation from the onboarding proposal extended with the Codex init path.

## 9. Evidence summary (Codex CLI 0.159.2, macOS)

Measured by the author's probe, re-measured by an independent validator with
its own fixtures and channels (request body to a fake Responses API,
app-server `skills/list` / `hooks/list` / `thread/start.instructionSources`,
files on disk), reviewed by a Codex model against the official docs, and
completed by a sandbox study. Key facts, numbered as in the probe:

- E1–E8 plugins: local Claude-format marketplace accepted; add/remove/list
  non-interactive; version from `plugin.json` only; nothing but `plugin add`
  refreshes a local plugin; a re-add re-enables a disabled plugin; remove
  works after the plugin vanished.
- E9–E11 MCP: `mcp add` rewrites all MCP tables and drops comments; no
  locking; default startup timeout 10 s vs `agnes mcp` 8.1 s cold / 1.4 s
  warm; Codex waits < 1 s for an optional server before the first turn,
  `required = true` makes it wait.
- E12–E15 instructions: global `AGENTS.md` everywhere, non-empty override
  replaces it; nested folder of a non-git tree loads neither root doc nor
  root skills; `project_root_markers` (user config only) fixes it, nearest
  marker wins, search does not stop at `$HOME`, `.agnes` collides with
  `~/.agnes`; project docs cut at exactly 32,768 bytes, silently.
- E16–E23 hooks: untrusted hooks skipped silently; trust = `hooks.state`
  rows keyed positionally for user files and by plugin id for plugin hooks;
  hash covers the definition, not the script; SessionEnd 1 s (max 3),
  SIGKILL, not fired on SIGTERM/SIGHUP; `additionalContext` injected
  (~10 KB); project `.codex/*` needs project trust and per-hook trust; hooks
  fire without credentials.
- E24–E26 sessions: rollouts by date, `session_meta.cwd`, `turn_context.cwd`
  per turn, `token_count` cumulative + last; archive moves files; resume
  appends; fork is a new file.
- Sandbox: default workspace-write = no network, no writes outside the
  workspace, reads open; MCP servers unsandboxed; `writable_roots` +
  `network_access` + `features.network_proxy` domains = one-host access;
  exec-policy rules match by basename and cover plain invocations only.
- Live: the real `agnes mcp` under Codex answered `catalog` with the
  instance's tables through the stored PAT; a turn started immediately after
  session start had no Agnes tools, a turn after `required = true` had them.

## 10. Delivery

Independent PRs, each with its own tests and fragment, in this order:

1. **Foundation** — `src/clients.py`, `cli/clients/` with the Claude Code
   adapter moved behind it, behaviour-capture tests, adapter boundary guard,
   `agnes hook`, workspace manifest, compatibility probe in `scripts/dev/`.
   No user-visible change.
2. **MCP parity (B + HTTP)** — stdio local tools, direct hosted-HTTP MCP
   registration with `agnes mcp headers`, `glossary_get`, `skills_show`,
   MCP-aware hints, parity guard, faster stdio start. Benefits Claude Code too.
3. **Codex global layer** — plugins, instructions, MCP table, hooks plugin,
   status/doctor, `global enable --client codex [--cli-access] [--mcp-required]`.
4. **Codex workspace** — `AGENTS.md`/`CLAUDE.md`, `.agents/skills`,
   `.codex/config.toml`, root marker, doctor checks, `init --client`.
5. **Sessions** — locator, upload, server converter, usage, cost labelling,
   transcript viewer.
6. **Onboarding, web, docs** — registry derivation, install prompt, `onboard`
   without `claude`, user docs.

Then the real-client acceptance (§8.3).
