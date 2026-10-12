# Connect your own tools

**In Agnes:** MCP connector, CLI, Claude Code, Codex

Use Agnes's data, definitions and skills from the AI tools you already work in, with your own permissions.

> **Status:** Available

**Requires:** an Agnes account with access to some data; for Claude Team or Enterprise workspaces, that workspace's admin adds the connector.

## Why it matters {#why}

Many people already have a favourite AI assistant. When company data lives
elsewhere, they paste exports into it or let it guess, and answers rest on
stale copies or the wrong definition of a metric.

Agnes connects to those tools rather than replacing them. You add one
connector to your assistant, or set up one folder for Claude Code or Codex,
and it gets the data, definitions, skills and knowledge you have in Agnes, with
your permissions. This page is about the tools you bring; asking Agnes in its
own web chat or in Slack is [Chat with Agnes](p01-ask-agnes).

**Scenario.** A product manager works in Claude Desktop. She adds the Agnes
connector once, signs in in her browser and asks "Use Agnes to show last
month's churn by plan" in the window where she writes her specs. Her analyst
colleague runs the `agnes` command-line tool, which copies the data he is
granted to his laptop, and analyses it in Claude Code with the official metric
SQL a command away.

## What you can do {#can-do}

**Connect your AI assistant with one address** · Available — Copy the
connector address from **How it works** → **Set up your tools**, add it to
Claude Desktop, Claude.ai, Claude Code, Cursor, VS Code, ChatGPT or Codex, and
sign in once in your browser.

**Use your data and definitions there** · Available — Your assistant can list
the tables you can access, look at columns and sample rows, run queries, look
up metric definitions and glossary terms, search company knowledge and your
Library, and read the Agnes user guide. Artifacts, data apps and agents are
there too where your instance has them on.

**Connect without browser sign-in** · Available — **Connect your editor**
gives you a personal token and ready-to-paste settings for Claude Code, Cursor
and VS Code. The token is shown once and lasts one year.

**Work on real data in Claude Code or Codex** · Available — The `agnes`
command-line tool sets up a workspace folder: it downloads the data you are
granted, installs your skills and plugins, and tells the assistant how to
query safely. Each session start quietly updates the tool, plugins and data,
and tells you when something needs attention, such as an expiring sign-in.

**Have Agnes in every project** · Available — One command makes your skills
and data tools available in every folder on your computer, not only the
workspace.

**Hosted tools in Claude Code everywhere** · Admin turns on — Adds Agnes's
server-side tools to Claude Code in every folder, next to the local data
tools. Codex gets them without this switch.

Telegram, email and Slack can deliver Agnes notifications to you; they are
channels, not AI tools you connect. See
[Governance, privacy and cost](p10-governance).

## How it looks {#looks}

```screenshot
path: /how-it-works#connect
state: Set up your tools section, "Connect your AI tool" tab active, connector URL with copy button, tool tabs with Claude Desktop selected
crop: the Set up your tools card only
caption: One connector address and a short guide per tool.
```

```screenshot
path: /how-it-works#cli
state: "Terminal & data agent" tab active, step 1 with the masked login command and Copy the command button
crop: the tabbed card only
caption: Setting up the command-line tool; the login token is never shown on screen.
```

```screenshot
path: (Claude Desktop, external)
state: a Claude Desktop chat where the user asked "What tables are available in Agnes?" and the Agnes connector returned a list
crop: the conversation only; no personal account details visible
caption: Once connected, your own assistant answers from Agnes with your permissions.
```

**Walkthrough: connect Claude Desktop.** In Agnes, open **How it works** →
**Set up your tools** and copy the connector address. In Claude Desktop open
Settings → Connectors → **Add custom connector** and paste it. Sign in to
Agnes in the browser window that opens and click **Allow**. Ask "What tables
are available in Agnes?"; a list means it works. On Claude Team or Enterprise
only the workspace admin can add a connector; **Copy request for your admin**
writes the message for you.

## Who controls it {#controls}

- **Your access.** The connector and the command-line tool act as you: you
  see what your groups are granted. A table you cannot open in Agnes does not
  appear in Claude, Cursor or the terminal either. An agent you call from
  your tool works within its owner's access, narrowed by its scope, while
  row-level rules still apply to you.
- **Where your data goes.** Whatever your assistant reads from Agnes (query
  results, definitions, document text) becomes part of your conversation
  with that tool and is processed by the AI provider behind it, under your
  organization's agreement with that vendor. Agnes does not send data to
  that provider itself; it answers your tool's requests. With the
  command-line tool, the tables you are granted are copied to your laptop,
  and the rows the assistant reads still reach its provider. Assistants that
  run in their vendor's cloud, such as ChatGPT or Claude.ai, connect to Agnes
  from the internet, so an instance on a private network needs your operator
  to open a route for them.
- **Session uploads.** Claude Code and Codex sessions in the workspace are
  uploaded to Agnes when they end, including query results shown in them, so
  the team can learn from them. You see your own; admins see all. Type
  `/agnes-private` (Codex: `agnes mark-private`) to keep one off the record.
- **Sign-ins.** The command-line sign-in lasts 90 days; an editor token one
  year. Your profile lists all your tokens and lets you revoke any of them.
- **Admins** can hide the connector setup pages and decide which outside
  tools reach your assistant. Expensive warehouse queries hit a cost guard;
  the message suggests a smaller snapshot instead.

---

*Below: for builders*

## How it works {#how}

```diagram
title: Ways into Agnes from your own tools
kind: context
nodes: Claude / ChatGPT / Cursor / VS Code; Claude Code; Codex; agnes CLI; Local workspace (parquet + DuckDB); Agnes MCP server (/api/mcp/http); Agnes REST API; Access control (groups, grants, policies); Model provider of the user's tool
edges: Claude / ChatGPT / Cursor / VS Code -> Agnes MCP server (/api/mcp/http): remote MCP, OAuth sign-in; Claude Code -> agnes CLI: local data tools (agnes); Codex -> agnes CLI: local data tools (agnes); Codex -> Agnes MCP server (/api/mcp/http): hosted tools (agnes_server); agnes CLI -> Agnes REST API: pull, query, push; agnes CLI -> Local workspace (parquet + DuckDB): downloaded data; Agnes MCP server (/api/mcp/http) -> Access control (groups, grants, policies): every call as the user; Agnes REST API -> Access control (groups, grants, policies): every call as the user; Claude / ChatGPT / Cursor / VS Code -> Model provider of the user's tool: conversation including tool results; Claude Code -> Model provider of the user's tool: conversation including tool results
caption: Every route into Agnes ends at the same access check; what the tool reads then travels to the tool's own model provider, outside Agnes.
```

**The connector** is an MCP server (Model Context Protocol, the standard way
AI tools plug in outside services), served over Streamable HTTP at
`/api/mcp/http` with OAuth 2.1 sign-in. A personal access token also works as
a bearer token; `/api/mcp/sse` stays for older clients. The tools are defined
once (`app/api/mcp/foundation_tools.py`) and shared with the web chat.

**The CLI** talks to the Agnes REST API. `agnes pull` downloads the parquet
files of the tables you are granted (only changed ones) and builds local
DuckDB views. `agnes query` runs locally when the data is on your machine and
falls back to the server when it is not, saying where it ran. `remote` tables
stay in the warehouse; `agnes snapshot create` copies a filtered subset.
Server-only tables are never distributed as a shared file, though eligible
policy-protected ones may arrive as a caller-filtered snapshot.

**Claude Code and Codex.** The workspace registers the local `agnes` MCP
server (query, snapshots, pull). Codex also gets the hosted `agnes_server`,
whose token comes from `agnes mcp headers` at each start and is never written
into the client's configuration; Claude Code gets it in the user-scope layer
when the `claude_http_mcp` switch is on, or you add the connector with
`claude mcp add`. Workspace hooks run `agnes update` at session start and
`agnes push` at session end; Codex hooks must be reviewed once with `/hooks`.

**Outbound traffic.** On-prem *Appendix A — What leaves your network* lists
destinations Agnes itself calls. The user's tool calling its own model
provider is not in it: that traffic goes from the user's tool, not from Agnes.

## Build on it {#build}

**Complete example: query Agnes data from the terminal.**

Prerequisites: macOS or Linux and an Agnes account granted at least one
table.

```bash
curl -fsSL https://<your-agnes>/cli/install.sh | bash
agnes auth login --server https://<your-agnes>     # browser sign-in, 90-day token
agnes onboard --server-url https://<your-agnes> --workspace .
agnes catalog                                      # tables and how each is queried
agnes schema <table>
agnes query "SELECT region, COUNT(*) FROM <table> GROUP BY 1"
```

Expected result: `agnes catalog` lists your tables with their query mode, and
the query prints a small result table plus a `[scope]` note when it ran on the
server rather than locally. An empty catalog is a healthy result: you have no
tables granted yet.

Typical error: a query on a large BigQuery `remote` table refused with
`remote_scan_too_large`. Narrow it with a snapshot:

```bash
agnes snapshot create <table> --select a,b --where "<predicate>" --estimate
agnes snapshot create <table> --select a,b --where "<predicate>" --as recent
agnes query "SELECT COUNT(*) FROM recent"
```

Add the connector to a client:

```bash
claude mcp add --scope user --transport http agnes https://<your-agnes>/api/mcp/http
codex mcp add agnes_server --url https://<your-agnes>/api/mcp/http
```

Reference:

- Codex workspace: `agnes onboard --server-url https://<your-agnes> --workspace . --client codex`.
- Everywhere on the machine: `agnes global enable` (`--client codex`),
  `agnes global status`, `agnes doctor`.
- Sign-in state: `agnes auth status`. User guide in the terminal:
  `agnes docs list`, `agnes docs show <slug>`.
- Metrics: `agnes catalog --metrics --show revenue/mrr`.
- Live session upload: `agnes telemetry enable`.
- Claude Cowork: **How it works** → **Advanced & reference** offers your
  plugins as packages to upload as personal plugins.
- Selected MCP tools: `catalog`, `schema`, `describe`, `query`,
  `metrics_list`, `metric_get`, `glossary_search`, `knowledge_search`,
  `skills`, `documentation_search`, `documentation_get`, `whoami`.

## Extend it {#extend}

- **MCP sources.** An admin registers outside MCP servers; their tools appear
  in every connected assistant, gated by grants. See
  [Skills and plugins](p08-skills-and-plugins).
- **Plugins and skills** travel into Claude Code, Codex and Cowork through your
  stack. See [Skills and plugins](p08-skills-and-plugins).
- **Scripting.** Most CLI commands take `--json`; `agnes chat <slug> --jsonl`
  runs a machine-readable conversation. See [Agents that work for you](p05-agents).
- **New local clients.** Claude Code and Codex are the supported local
  clients; the client list is defined in one place (`cli/clients/`).

## What's next {#next}

No designed-but-unshipped work for this page is listed here.

## Learn more {#more}

- User guide: *Connecting your AI tools*, *The Agnes CLI and Claude Code*,
  *Using Agnes from Codex*, *Privacy and your data* (under `/documentation`),
  and **How it works** for setup.
- Related pages: [Chat with Agnes](p01-ask-agnes),
  [Company data and access](p02-trusted-data),
  [Metrics and business definitions](p03-trusted-numbers),
  [Skills and plugins](p08-skills-and-plugins),
  [Governance, privacy and cost](p10-governance),
  [Technical deep dive](t-technical-deep-dive).

<!-- sources: docs/product/product-pages/REVISION-1.md; docs/product/product-pages/research/astra-review-1.md; app/user_docs/connect-your-tools.md (one-year token, Cowork, admin request); app/user_docs/cli-and-claude-code.md; app/user_docs/using-agnes-from-codex.md (/hooks); app/user_docs/privacy-and-your-data.md (transcripts include printed query results; data files not uploaded; organization chooses the model provider); app/user_docs/notifications.md (Telegram, email, Slack channels); docs/on-prem-deployment.md (Phase 7: Claude Code reaches its own model provider; Private-network-only instances: cloud-hosted AI clients; Appendix A); app/web/templates/how_it_works.html (#privacy, #connect); app/switches.py (mcp_connector_ui default on, claude_http_mcp default off, Codex unaffected); cli/commands/global_scope.py; cli/clients/codex.py (agnes_server); cli/commands/auth.py (login, status); cli/commands/onboard.py (--server-url, --workspace, --client); cli/lib/pull.py (caller-filtered snapshots); app/api/query.py (remote_scan_too_large); app/main.py (/api/mcp/http); app/api/mcp/foundation_tools.py; docs/global-distribution.md -->
