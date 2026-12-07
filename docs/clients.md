# Local coding clients

Agnes converges its files onto a person's machine for each local coding client
they use. Two are supported: **Claude Code** and **Codex**. One definition
(`src/clients.py`, the `CLIENTS` tuple) says which clients exist and what each
supports; the web install picker, `agnes global`, `agnes init`, `agnes onboard`,
`agnes doctor` and `agnes push` all read it, and one adapter per client
(`cli/clients/<id>.py`) does the writing. Design:
[`superpowers/specs/2026-09-30-multi-client-codex-support-design.md`](superpowers/specs/2026-09-30-multi-client-codex-support-design.md).

A client is reached through the files and commands it documents (`codex plugin
add`, `config.toml`, `AGENTS.md`). Agnes never writes a client's trust state.

## Capability table

States come from `src/clients.py`: `supported`, `degraded` (works, with a
limit named in the notes below) or `unsupported`. The rows below are checked
against `CLIENTS` by `tests/test_clients_docs.py`, so they cannot drift.

| Client | Id | Surfaces | instructions | mcp | plugins | hooks | workspace | sessions | launch | cli_access |
|---|---|---|---|---|---|---|---|---|---|---|
| Claude Code | `claude-code` | cli | supported | supported | supported | supported | supported | supported | supported | supported |
| Codex | `codex` | cli, ide | supported | supported | degraded | degraded | supported | supported | supported | degraded |

What the capabilities mean: **instructions** are the data-access rails the
agent reads; **mcp** is the pair of MCP servers, `agnes` (local-data tools) and `agnes_server` (the hosted HTTP MCP, token from `agnes mcp headers`); **plugins** are the stack's
plugins from the Agnes marketplace; **hooks** are the session-start and
session-end hooks; **workspace** is the files `agnes init` writes into a
workspace folder; **sessions** is `agnes push` of conversation transcripts;
**launch** is how `agnes` opens the client in a workspace; **cli_access** is
whether `agnes …` shell commands run from inside the client's session.

Codex limits (the `degraded` cells):

- **plugins**: the Codex IDE extension has no plugins, and a plugin's `agents/`
  directory is not surfaced by Codex.
- **hooks**: the user reviews them once with `/hooks`, and the IDE extension
  does not run hooks.
- **cli_access**: the Codex command sandbox has no network and cannot write
  Agnes's config directories, so the CLI works from a Codex session only after
  a sandbox widening Agnes writes for the workspace (default) or for the user
  (opt-in). The stdio MCP server is started outside the sandbox and needs
  nothing. On Windows the widening is the writable roots only, without
  network, so an `agnes` command that calls the server from a Codex session
  there needs the user's approval (see the workspace block below).

What has actually been shown to work on each client, with the evidence, is
recorded in [`client-acceptance-matrix.md`](client-acceptance-matrix.md).

Codex also executes the hooks in a workspace's `.claude/settings.json`. Agnes's
Claude Code SessionEnd hook therefore names its client
(`agnes push --client claude-code`); a hook that should run in one client only
must not rely on being invisible to the other.

## What `agnes global enable` writes

`agnes global enable [--client <id>]…` is the user-level layer: Agnes in every
folder, not just an Agnes workspace. Clients are remembered in the CLI config;
`agnes update` converges each enabled one. The default is Claude Code.

| | Claude Code | Codex |
|---|---|---|
| Plugins | `claude plugin install <plugin>@agnes --scope user` | `codex plugin add <plugin>@agnes` from the same marketplace clone; a plugin you disabled is never re-added and shows as `drifted`; a plugin Codex refuses for its `plugin.json` (Codex reads `.codex-plugin/plugin.json` first, then `.claude-plugin/plugin.json`; before 0.142 it rejects an inline `mcpServers` object) is named in the `agnes update` row as `drifted: Codex refused <plugin>@agnes: <Codex's reason>` (status lists it as missing), keeps the global stage ok and is tried again on the next run; any other add failure stays `error`; the expected version comes from the manifest Codex reads |
| Instructions | rails block in `~/.claude/CLAUDE.md` | rails block in `$CODEX_HOME/AGENTS.md` (`~/.codex` by default), or in `AGENTS.override.md` when that file exists and is not empty |
| MCP | `claude mcp add --scope user agnes -- <agnes> mcp`, plus, only when the server advertises `claude-http-mcp` (`features.claude_http_mcp`, off by default), `claude mcp add-json --scope user agnes_server '{"type": "http", "url": "<server>/api/mcp/http", "headersHelper": "<agnes> mcp headers"}'` | two tables in `$CODEX_HOME/config.toml`: `[mcp_servers.agnes]` (stdio, `enabled_tools` limited to the local-data tools) and `[mcp_servers.agnes_server]` (`url` plus `http_headers_helper = "<agnes> mcp headers"`); every other table and comment is left alone, and an unparsable file is reported, never rewritten |
| Hooks | `SessionStart` update hook in `~/.claude/settings.json` | the `agnes-hooks` plugin (below) |

`agnes global disable --client <id>` removes exactly what was written. The
marketplace registration stays. `agnes global status` prints one block per
enabled client, one row per capability.

## What `agnes telemetry enable` writes

`agnes telemetry enable [--client <id>]…` sends live sessions to the server and
is independent of `agnes global enable`. It writes the same kind of grant,
removed exactly by `agnes telemetry disable`; `agnes update` converges it, and
turns it on in the first place when the server requires session telemetry for
one of the person's groups (`session_telemetry.required_for_groups`; `GET
/api/me` → `telemetry.required`).

| | Claude Code | Codex |
|---|---|---|
| Endpoint | `OTEL_EXPORTER_OTLP_ENDPOINT=<server>/api/otlp` in the `env` of `~/.claude/settings.json` | `endpoint = "<server>/api/otlp/v1/logs"` in `[otel.exporter.otlp-http]` of `$CODEX_HOME/config.toml` |
| Token | `otelHeadersHelper` = the profile's `telemetry-headers.sh` (`.cmd` on Windows), which prints `telemetry-headers.json` (mode 0600) beside it without starting `agnes`, plus an `X-Agnes-Folder` fingerprint of the session's folder from the `.sh`; no token in the file | `headers = { Authorization = "Bearer <token>" }` in the same table, file mode 0600 |
| Content | `OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_ASSISTANT_RESPONSES`, `OTEL_LOG_TOOL_DETAILS`, `OTEL_LOG_TOOL_CONTENT` set to `1` | `log_user_prompt` and `log_agent_responses` in `[otel]` |
| Delivery | `OTEL_EXPORTER_OTLP_TIMEOUT=25000` (time for retries) and `CLAUDE_CODE_OTEL_SHUTDOWN_TIMEOUT_MS=10000` (time to send the last batches on exit) | the exporter's defaults |

Machine-wide variants for fleets:
[`session-telemetry-managed-machines.md`](session-telemetry-managed-machines.md).

### Reviewing the Codex hooks (`/hooks`)

Codex runs a hook only after the person trusts it. Agnes ships its two hooks
(`agnes hook session-start --client codex`, `agnes hook session-end --client
codex`) as a small local plugin, `agnes-hooks@agnes-local`, generated under
`~/.agnes/codex-marketplace/`. A plugin hook's trust key holds no absolute path,
so the review survives Agnes upgrades; the plugin version changes only when a
hook definition changes.

After the first `agnes global enable --client codex` (which `agnes onboard
--client codex` runs), open Codex and run `/hooks` once to review the two
hooks. Until then `agnes global status` and `agnes doctor` show
`awaiting_review`. Agnes never writes the trust state itself. Fleet operators
can pre-trust through Codex's managed configuration (`requirements.toml`).

When the server advertises `telemetry-honours-content-export`, the session-start
hook also marks the session private when its workspace's export policy is off
(see [the export policy and live telemetry](session-analysis.md#workspace-export-policy-and-live-telemetry)).
It reads the session id from the hook payload; Codex does not set `CODEX_THREAD_ID`
in a hook. Until the person trusts the hook, nothing is marked. The hook definition
is unchanged, so an earlier review still holds.

The session-end hook is best effort (a 1–3 second budget, not fired when Codex
is killed); the next session-end push uploads whatever was missed. Claude
Code does not receive this plugin, so no hook runs twice.

### Options

Both are remembered for later `agnes update` runs and apply to Codex only.

- `--cli-access` writes the CLI-access block below into the **user** config
  (`$CODEX_HOME/config.toml`). It widens every command Codex runs, in every
  folder, so it is opt-in. It is for people who run `agnes …` commands from
  Codex outside the workspace. Agnes records exactly which values it added
  (`codex_cli_access_grant` in its own config), and `--no-cli-access` or
  `agnes global disable` take back those and nothing else — a writable root,
  an allowed domain or `network_access` that was there before stays. After a
  server change the old host is removed and the new one allowed.
  `agnes global status` reports the grant and its drift.
- `--mcp-required` (`--no-mcp-required` undoes it) marks the `agnes` MCP server
  `required`, so a Codex session fails to start when the server cannot start,
  instead of running without the data tools.

## Workspace files (`agnes init --client codex`)

`agnes init --client codex` (repeatable; the default is `claude-code`) records
the workspace's clients in `.agnes/workspace.json` and, for Codex, writes:

- **`AGENTS.md`**, the instruction file Codex reads. In the default template
  mode the server-rendered content goes into `AGENTS.md` and `CLAUDE.md` shrinks
  to `@AGENTS.md` plus the Claude-only imports, so both clients read the same
  text. With a customer template that owns `CLAUDE.md`, Agnes generates
  `AGENTS.md` from it (the `@` imports dropped, a "generated from CLAUDE.md"
  header added) and regenerates it on every update; a template that ships its
  own `AGENTS.md` is left as it is. A workspace whose only client is Claude
  Code is not touched. When Agnes makes the split it leaves a marker,
  `.agnes/instructions-split`, holding the `CLAUDE.md` text it split (refreshed
  whenever Agnes rewrites `AGENTS.md`), so removal can put that file back byte for
  byte; a workspace where `CLAUDE.md` already imported
  an `AGENTS.md` before Agnes came has no marker, and Agnes neither refreshes
  nor removes those two files.
- **`.agents/skills/<name>`**, a relative symlink to `../../.claude/skills/<name>`
  for every workspace skill, so skills live once. Dangling links are removed on
  update.
- **`.codex/config.toml`**, the CLI-access block, which lets `agnes …` commands
  reach the server from a Codex session. Exactly:

  ```toml
  [sandbox_workspace_write]
  writable_roots = ["~/.config/agnes", "~/.agnes"]
  network_access = true

  [features.network_proxy]
  enabled = true
  domains = { "<agnes host>" = "allow" }
  ```

  What Agnes added to an existing file is recorded in
  `.agnes/cli-access-grant.json`; removal and a server change take back those
  values only, so a root, a domain or `network_access` that was already there
  stays. A file Agnes never granted into is not touched.

  The proxy limits every command's network to the listed host;
  `network_access = true` is never written without it. Writes are TOML-aware
  merges: an existing `domains` map gets the host added and an existing
  `writable_roots` list gets the two paths appended. Codex applies a project's
  `.codex/config.toml` once the folder is trusted, which it asks on first use.
  The Codex feature behind the proxy is marked experimental, so
  `scripts/dev/codex_compat_probe.py` re-measures it on every Codex release.

  **On Windows** the block is `writable_roots` only: no `[features.network_proxy]`
  and no `network_access`. With the proxy enabled, Codex on a Windows account
  without administrator rights refused every sandboxed command, even reading a
  file, and without the proxy Agnes does not open the sandbox's network. An
  `agnes` command that calls the server from a Codex session on Windows
  therefore asks for approval, and `agnes doctor` and `agnes global status`
  report `cli_access` as `degraded` with that hint. Agnes never writes
  `windows.sandbox`: how Codex sandboxes on Windows is the user's or the
  administrator's choice. On Windows, `agnes update` and `agnes global enable`
  take back the proxy and `network_access` values an earlier Agnes version
  recorded in its grant; values that were there before Agnes stay, and
  `enabled` stays while the user's own `domains` remain. A proxy that is still
  enabled there (set by hand, kept for the user's own domains, or written by a
  build that kept no grant record) is reported as `drifted` with the line to
  remove, and left as it is. A `network_access = true` set outside Agnes is
  reported as `ok`: commands then have open network.
  The same applies to the user-level block written by `--cli-access`.
- No `.codex/hooks.json`: hooks come from the plugin above.

Adding Codex to an existing Claude workspace does not touch Claude's files:
`agnes onboard --client codex` from that folder adds the Codex files to the
workspace, runs `agnes global enable --client codex` and converges the rest.
`agnes init --remove-client codex` removes exactly the files above
(`CLAUDE.md` is restored from an `@AGENTS.md` split Agnes made — exactly as it was
when neither file was edited since, otherwise the current `AGENTS.md` followed by
the imports — generated `AGENTS.md` and the skill links are deleted, the
CLI-access block is taken out).

An exec-policy allow rule for `agnes` is deliberately not written: it runs the
command fully unsandboxed. If you accept Codex's own escalation prompt, Codex
writes such a rule itself, unpinned to a path.

### The root marker and its hazard

A workspace that is not a git repository has no project root for Codex. Agnes
adds `.agnes/workspace.json` to `project_root_markers` in the Codex user config
(`[".git", …, ".agnes/workspace.json"]`) and records that it did in
`$CODEX_HOME/agnes-root-marker.json`, beside the config it edited, so every CLI
profile sees the same record. A marker that was already there (set by hand, or by
an Agnes version from before the record existed) is never claimed. It is shared by
every Codex workspace, so removing Codex from one workspace leaves it;
`agnes global disable --client codex` takes it back only when Agnes added it, and
drops `project_root_markers` only when Agnes created the key and `.git` alone
would remain. The next `agnes update` in a remaining Codex workspace adds it back. A bare `.agnes` marker would not work:
`~/.agnes` exists on every Agnes machine and would make the home directory the
project root of every non-git folder.

The hazard: a `.agnes/workspace.json` file in `$HOME` or in a folder **above** a
workspace makes Codex treat that folder as the project root. `agnes init`
refuses `$HOME`, and `agnes doctor` reports such a file as `drifted` with the
path to remove. The nearest marker wins, so a project folder that is its own git
repository stops inheriting the workspace root.

### Instruction budget

Codex cuts project documentation at 32,768 bytes summed root first, silently,
and drops a nested file entirely when the root fills the budget. `agnes doctor`
warns (`instruction-budget`) when the root `AGENTS.md` leaves less than 8 KiB.

## Sessions

`agnes push` uploads the transcripts of the workspace's clients
(`--client <id>` narrows it; `--transcript <path>` uploads one file, which is how
`agnes hook session-end` avoids a scan). The workspace is the one `agnes init` set
up last, unless `--workspace <folder>` names a folder inside another workspace: the
SessionEnd hook of both clients passes the session's folder (Codex from the hook
payload's `cwd`, Claude Code as `.`, the folder the hook runs in), so a session uploads to
its own workspace even after a second workspace was set up. A moved workspace is
not followed: its profile binding records the old path and refuses a marker found
elsewhere (the copied-marker protection). Bind it again with the command the
refusal prints (`agnes --profile <name> init --force --server-url <server>`, run
in the new location), then run `agnes onboard` there; `agnes onboard` alone is
refused the same way.

Codex sessions are the rollout files under `$CODEX_HOME/sessions/**/rollout-*.jsonl`
and `$CODEX_HOME/archived_sessions/*.jsonl`. The rules:

- **Root only.** A rollout belongs to the workspace when the directory it started
  in is the workspace root. Sessions started in a subfolder are not uploaded, the
  same as for Claude Code.
- **Resumed elsewhere is skipped.** A session resumed from another directory
  appends to the same file. When any turn ran outside the workspace, the whole
  file is skipped and logged like a private session, never partially uploaded,
  because a partial upload would leak another project's conversation.
- **Private list.** A session id on the private list is never uploaded, for
  either client; the skip is audit-logged locally. The list is the workspace's
  `.claude/agnes-sessions-private.txt` plus the user-wide
  `~/.config/agnes/agnes-sessions-private.txt` (`$AGNES_CONFIG_DIR` when set),
  which `agnes mark-private` also writes and `agnes push` folds the pushed
  workspace's list into, so a mark holds whichever workspace the push scans.
  Push and its dry run also honour the default workspace's list. The
  server refuses an upload of a session its uploader marked private and answers
  `"skipped": "private"`; push then records the id on the list. Every push
  also tells the server of each mark on either list it has not told it of from
  that workspace yet. `agnes mark-private` takes
  the id from `CLAUDE_CODE_SESSION_ID` (the `/agnes-private` command in Claude
  Code), from `CODEX_THREAD_ID` (run by Codex in the session), or from
  `--session <id>`.
- **Only Codex's own session folders.** `--transcript` and the scan accept a
  file only when its real path lies under `$CODEX_HOME/sessions` or
  `$CODEX_HOME/archived_sessions`; a symlink pointing elsewhere is ignored.
- Files are uploaded as `codex-<session_id>.jsonl` through the existing session
  upload, de-duplicated by id and size, with the same token redaction. The
  server converts the rollout to the shape it reads for Claude transcripts.
  Token usage is recorded under the `codex` surface, once per turn and when
  the turn has ended (`task_complete`, `turn_aborted`, or the next turn
  starting), on the turn's last reply — so re-uploading a rollout that has
  grown never counts a turn twice. A turn still running at upload time is
  counted by the upload that follows its end.

## IDE extension limits

The Codex IDE extension uses the same `~/.codex/config.toml` but has no plugins
and does not run hooks. There only the rails block in `AGENTS.md` and the
`agnes` MCP server apply; sessions are not uploaded automatically (run
`agnes push` by hand).

## Adding a third client

A new client is one definition, one adapter and its tests. Checklist:

1. **Definition.** Add a `ClientDef` to `CLIENTS` in `src/clients.py` with its
   surfaces, a state for every capability and a note for every `degraded` one.
   Stdlib only.
2. **Adapter.** Add `cli/clients/<id>.py` implementing the `Client` protocol in
   `cli/clients/base.py` (`detect`, `converge_global`, `remove_global`,
   `status_global`, `converge_workspace`, `remove_workspace`,
   `status_workspace`, `session_files`, `launch_argv`) and register it in
   `_ADAPTERS` in `cli/clients/__init__.py`. Shared code never imports an
   adapter directly (`tests/test_client_adapter_boundary.py`).
3. **Binary and onboarding.** Add the binary to `_CLIENT_BINARY` and an install
   hint in `cli/commands/onboard.py`, and a Codex-style variant of the install
   prompt if the client needs different steps (`app/web/setup_instructions.py`).
4. **Web picker.** Add the tile fields in `app/web/agent_registry.py`.
5. **Sessions.** If its transcript format differs, add a locator and a
   server-side converter under `services/session_pipeline/`, with a fixture per
   client version.
6. **Tests.** A shim-based contract test next to `tests/test_client_codex.py`
   using `tests/helpers/codex_shim.py` as the model (no real binary in CI), plus
   the registry and docs guards that enumerate `CLIENTS`.
7. **Probe.** Extend `scripts/dev/codex_compat_probe.py`, or add a sibling, so the
   behaviour the adapter depends on is re-measured against the real client on
   every release.
8. **Docs.** Add the row to the capability table above, a section in
   `docs/global-distribution.md`, a page in `app/user_docs/` and a
   `changelog.d/` fragment.

## Switches that gate client behaviour

Two server switches in `/admin/server-config`, both off by default, decide
what the CLI does on a machine. The server advertises them as tokens of the
`X-Agnes-Accepts` response header; `agnes update` and `agnes global enable`
read the header once per run and keep the result in the CLI config key
`server_features`.

| Switch | Token | Effect when on |
|---|---|---|
| `features.claude_http_mcp` | `claude-http-mcp` | `agnes global enable` registers the hosted HTTP MCP (`agnes_server`) in Claude Code next to the local stdio server. Off, Claude Code keeps the stdio server only, and an `agnes_server` entry the CLI wrote earlier is removed. Codex is not gated. |
| `features.mcp_fast_start_windows` | `mcp-fast-start-windows` | `agnes mcp` on Windows starts the stdio server before the rest of the CLI loads. macOS and Linux always do. |

The workspace manifest `.agnes/workspace.json` exists only in a workspace set
up for a client besides Claude Code. A Claude-only workspace has none, and
removing Codex from a workspace deletes it again. The stdio `query` tool runs
server-side unless it is called with `scope="auto"` or `scope="local"`.
