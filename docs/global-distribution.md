# Global distribution — Agnes in every repository

Make Agnes skills and data access available in **all** repositories on a
machine, not just the analyst workspace. Three audiences, three recipes.

## Engineer with the Agnes CLI (recommended)

Prerequisite: `agnes init` has run once on this machine (any workspace).

    agnes global enable

Idempotently converges five user-scope artifacts:

| Artifact | Where | What it does |
|---|---|---|
| Stack plugins | `claude plugin install <p>@agnes --scope user` | skills/commands from your stack load in every repo |
| MCP servers | `claude mcp add --scope user agnes -- <agnes> mcp` and, only when the server advertises `claude-http-mcp` (`features.claude_http_mcp`, off by default; see `docs/clients.md`), `claude mcp add-json --scope user agnes_server '{"type": "http", "url": "<server>/api/mcp/http", "headersHelper": "<agnes> mcp headers"}'` | the local-data tools (query, snapshots, pull) from the stdio server (first tools appear a few seconds into a fresh session — it has a short cold start), and every server-side tool from the hosted HTTP MCP, whose token comes from `agnes mcp headers` and is never written into Claude's config |
| Rails block | `~/.claude/CLAUDE.md` (marker-fenced) | the data-querying protocol in every session |
| SessionStart hooks | `~/.claude/settings.json` | a detached `agnes update --quiet` keeps data + plugins fresh from any repo, and `agnes statusline --session-start --user-scope` tells Claude when the last update failed (e.g. an expired token → `agnes auth login`), so it can tell you (skip both with `--no-hook`) |
| Config flag | `global_scope` in the CLI config | `agnes update` re-converges the layer on every run |

> The stdio server (`agnes mcp`) is internal wiring: `agnes global enable`
> registers it for you, and the hosted chat sandbox spawns its own. It is not
> a supported end-user command — do not add it to a client by hand. A machine
> without the CLI should use the remote HTTP transport below, which carries the
> full server-side tool set.

The second hook is the user-level copy of the workspace's own context hook.
It reads the report the background `agnes update` wrote in the analyst
workspace and prints nothing when that run was clean. In a session opened
inside the workspace both copies would run, so the user-level one stays silent
wherever the directory's own `.claude/settings.json` already carries the
workspace copy, and Claude gets the message once.

Check with `agnes global status` (add `--json` for scripting; the two hooks
are the `hook` and `context` rows); remove with
`agnes global disable` — it reverts exactly what enable wrote and never
touches your other marketplaces, MCP servers, or hooks.

The workspace stays the anchor. Enabling the global layer neither moves nor
changes it: the local-data tools in every other repository read the anchored
workspace's data (a folder that is itself an initialized workspace reads its
own), and `agnes update` from the user-level hook refreshes that workspace.
`agnes global enable` names the folder, and the `workspace` row of
`agnes global status` shows its path, `missing` before `agnes init` has run,
and `drifted` once the folder has been moved or deleted. A moved workspace
still carries its completed setup, so plain `agnes init` refuses it; re-anchor
it with `agnes init --force --server-url <server>` in its current folder (the
`enable` and `status` output print it with your server filled in), which
regenerates `CLAUDE.md` (keeping a backup) and leaves `CLAUDE.local.md` alone.

Privacy: session transcripts are uploaded ONLY from the anchored analyst
workspace and the git worktrees of its repository. Sessions in your other
repositories are never pushed, with or without the global layer.

## Codex

The same layer works for Codex. Register it alongside Claude Code (or alone):

    agnes global enable --client codex

`agnes update` then converges both clients. What Agnes writes for Codex:

- the stack plugins, through `codex plugin add <plugin>@agnes` against the
  existing marketplace clone (a plugin you disabled in Codex is never re-added;
  status shows it as `drifted: disabled by user`; a plugin whose `plugin.json`
  Codex refuses makes the `agnes update` row `drifted: Codex refused
  <plugin>@agnes: <reason>`, is listed as missing by status, and is tried
  again on the next run);
- the rails block in `$CODEX_HOME/AGENTS.md` (`~/.codex` by default), or in
  `AGENTS.override.md` when that file exists and is not empty;
- two tables in `$CODEX_HOME/config.toml`: `[mcp_servers.agnes]` (the stdio
  server, limited by `enabled_tools` to the local-data tools) and
  `[mcp_servers.agnes_server]` (the hosted HTTP MCP at
  `<server>/api/mcp/http`, with `http_headers_helper` set to `agnes mcp
  headers` so the token is read from Agnes's own store at run time); every
  other table and comment in the file is left as it is, and an unparsable file
  is reported, never rewritten;
- the session hooks, shipped as a small local plugin (`agnes-hooks`).

**Review the hooks once.** Codex runs a hook only after you trust it. After
the first `agnes global enable --client codex`, open Codex and run `/hooks` to
review the two Agnes hooks. `agnes global status` shows `awaiting_review` until
you do; Agnes never writes the trust state itself.

Options, remembered for later `agnes update` runs:

- `--mcp-required` marks the `agnes` MCP server `required`, so a Codex session
  fails to start when the server cannot (`--no-mcp-required` undoes it);
- `--cli-access` lets the `agnes` CLI reach the server from Codex's command
  sandbox from any folder, not only an Agnes workspace (`agnes init --client
  codex` writes the workspace-scoped block by default). It widens every command
  Codex runs, so it is opt-in. See [`clients.md`](clients.md).

Limits: the Codex IDE extension has no plugins and does not run hooks, so
there only the rails block and the MCP server apply. Plugin `agents/` are not
surfaced by Codex.

`agnes global disable --client codex` removes exactly what was written; the
marketplace registration stays.

## Machine without the CLI — remote MCP

    claude mcp add --scope user --transport http agnes https://<agnes-host>/api/mcp/http

Claude Code will report "Needs authentication" — open any session and run
`/mcp` to complete the OAuth consent in your browser (sign in with your
Agnes account). You get the full RBAC-filtered server-side tool set; no
local parquets, no CLI required.

## Operator — fleet-wide default

Managed settings (an MDM-deployed `managed-settings.json`, or server-managed
settings) can force the layer for every engineer:

    {
      "extraKnownMarketplaces": {
        "agnes": {"source": {"source": "git", "url": "https://<agnes-host>/marketplace.git"}}
      },
      "enabledPlugins": {"<plugin>@agnes": true},
      "strictKnownMarketplaces": false
    }

plus a managed MCP entry pointing at `https://<agnes-host>/api/mcp/http`.
Set `strictKnownMarketplaces: true` to lock plugin sources to the list
above. Consult the Claude Code managed-settings documentation for
deployment paths per OS.

Session telemetry (Claude Code and Codex sending their sessions to the
server) is a separate, per-person or per-fleet setting; see
[`session-telemetry-managed-machines.md`](session-telemetry-managed-machines.md).
