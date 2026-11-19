# Can we analyse sessions from MCP clients? (Claude Desktop, Cowork, Cursor, Claude Code over MCP)

Investigation for TEAG-2201 (related: TEAG-113, TEAG-2083). Written 2026-11-19
against `main` at `31b202e31e`. Nothing here is built yet.

## Short answer

- **MCP alone cannot tell one conversation from another.** Agnes runs its
  streamable MCP server stateless (`stateless_http=True`). Current clients also
  speak MCP protocol `2026-07-28`, which has no `initialize` and no
  `mcp-session-id`. Measured locally, Claude Code 2.1.326 sends neither, even to
  a stateful server. Each tool call arrives as an independent request. It carries
  a credential, a user agent, the client's name in `_meta`, and a timestamp.
- **Grouping by user, client and idle gap gives "work sittings", not
  conversations.** It merges parallel chats, and with a single long-lived
  connector it merges every conversation a person has in that client.
- **A tool-call-only session holds almost nothing that session analysis
  values.** Agnes stores the tool name, an argument hash, the result class and
  the duration. It stores no arguments, no results, no prompt and no answer. That
  is enough for deterministic failure counts. It is not enough for facets, topics
  or memory: what people teach Agnes is in their prompts.
- **The real path is telemetry from the client, not reconstruction from MCP.**
  Cowork exports OpenTelemetry with a `session.id` and with `tool_use_id` on MCP
  calls, configured once by an org admin. Cursor hooks carry `conversation_id`,
  the prompt, the answer and MCP inputs and results. Claude Code already sends
  OTLP. Claude Desktop chat and claude.ai chat offer nothing beyond the MCP
  calls.
- **A bug found on the way:** `McpClientNameCapture` reads the client name only
  from `initialize`. `2026-07-28` clients never send `initialize`, so their
  calls are recorded without a client name. This needs confirming on dev; see
  §1.3.

## How this was checked

- **Code:** the MCP transports (`app/api/mcp_streamable.py`, `app/api/mcp_http.py`),
  `app/api/mcp/client_name_capture.py`, the tool-call audit
  (`app/api/mcp/tools_generator.py::install_tool_call_audit`),
  `src/product_events/client_names.py`, the brokered tokens
  (`app/api/kai.py`, `app/api/sandbox_foundation.py`,
  `app/api/agent_topics.py::_brokered_mcp_session_id`), the OTLP ingest
  (`app/api/otlp.py`, `src/session_telemetry/`), the session-analysis drivers and
  the sensitivity gate (`src/repositories/session_taxonomy_pg.py`).
- **Local traffic (verified):** two header-logging MCP servers built on the same
  SDK Agnes ships (`mcp` 2.3.0), one stateless and one stateful, plus a third
  that refuses `server/discover` to force the older protocol. A local stub
  model made Claude Code 2.1.326 (`claude -p`, isolated `HOME` and config)
  call an MCP tool, so no paid model calls were made. Runs covered two
  separate sessions, two tool servers in one session, and `--resume`.
- **Vendor documentation (read, not measured):** Anthropic's custom connector
  and Cowork monitoring pages, and Cursor's hooks page.
- **Not done:** no read of any instance's traffic, logs or audit rows. Every
  claim about claude.ai, Claude Desktop, Cowork and Cursor wire traffic below
  is marked *not verified*. A counts-only read of the dev instance was
  approved but could not run, because no read-only aggregate route reaches
  the data. See the measurement gap note in §7.

## 1. What reaches Agnes on each tool call

### 1.1 What Agnes keeps per call today (code)

Each `tools/call` on either transport writes one `mcp.tool_call` audit row and,
with product events on, one `tool.called` event. Each row holds:

| Field | Source |
|---|---|
| user id; `driven_by` for an agent acting for a person | the bearer credential |
| tool name, `args_hash`, result class (`success`, `error:<kind>`), `duration_ms`, time | the call |
| `client` (client name) | `client_names`, keyed by credential, written at `initialize` |
| `user_agent` (first 120 characters) | the request header (product event only) |
| `turn_id` | only for Agnes's own chat sandbox (a `chat_session_id` claim) |

Arguments and results are not stored, by design: they can carry SQL, filter
values and secrets. There is no per-connection or per-conversation id.

The credential key is `oauth:<client_id>:<user>` for an OAuth connector, or
`pat:<sha256>` for a personal access token. With OAuth dynamic client
registration, each connector registration gets its own `client_id`. That
identifies *an installation of a connector*, not a conversation.

### 1.2 Per client

| Client | How it reaches Agnes | Credential | `mcp-session-id` | Client name | Conversation discriminator | Status |
|---|---|---|---|---|---|---|
| **Claude Code over MCP** (CLI, desktop Code tab) | streamable HTTP from the laptop | PAT header or OAuth | none: Agnes is stateless and the client speaks `2026-07-28` | `_meta["io.modelcontextprotocol/clientInfo"]` on every request (`claude-code`, version); UA `claude-code/<ver> (...)` | `_meta["claudecode/toolUseId"]` per call, equal to the tool-use id in Claude Code's own OTLP and transcript | **verified locally** (2.1.326) |
| Claude Code, older protocol (a server without `server/discover`) | same | same | one per process when the server is stateful. Same across all calls of one process; new on `--resume` (same conversation id, new MCP session) | `clientInfo` in `initialize` | the MCP session approximates the process, not the conversation | **verified locally** |
| **Claude Desktop chat, claude.ai** (custom connector) | streamable HTTP **from Anthropic's cloud**, not the user's machine | OAuth, one registration per connector | not sent today (Agnes is stateless). Unknown whether Anthropic's client would echo one per conversation if Agnes issued it | not verified: no read-only aggregate route on the instance; UA is presumably Anthropic's backend client | none known. Every conversation of that user through that connector shares one credential and one user agent | code + vendor docs; **wire traffic not verified** |
| **Cowork**, connector tools | the same org connectors, brokered from Anthropic's cloud | OAuth | as above | not verified: no read-only aggregate route on the instance | none on the MCP side. Cowork's own OTLP has `session.id` and `tool_use_id` (§4) | vendor docs; **not verified** |
| Cowork, Agnes setup bundle | the bundle's stdio proxy (`mcp_server.py`) or `agnes.py`, calling Agnes **REST**, not MCP | PAT | n/a | none (REST calls) | none | code |
| **Cursor** | HTTP/SSE from the laptop (`~/.cursor/mcp.json`) | PAT header or OAuth | not verified | not verified: no read-only aggregate route on the instance | none on the MCP side. Cursor hooks carry `conversation_id` and `generation_id` (§4) | vendor docs; **not verified** |
| Agnes web chat, Slack, agent runs (kai engine via `/api/kai/mcp`, sandbox foundation) | brokered by Agnes | session JWT with a `chat_session_id` claim | — | — | `chat_session_id` and `turn_id`: **already in the `chat` corpus** | code |
| Legacy SSE (`/api/mcp/sse`) | SSE | PAT or session JWT | the SDK's per-connection `session_id` query parameter, not recorded | from `initialize` | per connection, not recorded | code |

Timing is the same everywhere: a call's start time and its duration. Nothing
marks the start or end of a conversation.

### 1.3 Bug: client names from `2026-07-28` clients are not captured

`McpClientNameCapture._initialize_capture` returns early unless the request is
`initialize`. A `2026-07-28` client starts with `server/discover`, then lists and
calls tools, and puts `clientInfo` in each request's `_meta`. The local capture
shows Claude Code 2.1.326 doing exactly that against SDK 2.3.0. So the
credential's client name is never written for such clients. Their `mcp.tool_call`
rows get no `client`, and `tool.called` gets `client_name = null`. The
user-agent fallback inside the capture is also behind the `initialize` check.

This is verified from the code and from the local capture of Claude Code
2.1.326. It is **not verified** on an instance, because no read-only aggregate
route reaches the data (§7). The check comes after the fix instead: client
names should then appear on dev's `mcp.tool_call` rows for current clients. The
fix (§6, slice 0) is small: read
`_meta` clientInfo, or the user agent, on any request. It also matters on its
own, because product-event client reports depend on it.

## 2. Can the tool calls of one conversation be grouped?

Matyáš's proposal: open a session on the first tool call, then attach later
calls with the same MCP session id, client and user until an idle gap.

- **MCP session id:** not available (§1.2). Making Agnes stateful would bring it
  back only for clients on the older protocol, and even then it tracks a
  connection, not a conversation. Stateful mode also needs sticky routing or a
  shared session store across workers. **Not recommended.**
- **Credential + client name + user agent + idle gap:** this is the only key
  available. How well it works depends on the client:

| Situation | What grouping produces | Severity | Status |
|---|---|---|---|
| One person, one chat at a time, breaks between chats longer than the gap | right | — | inferred |
| Two Claude Code sessions in parallel on one PAT | one merged session, calls interleaved. The two processes send identical headers and `_meta` apart from the random per-call `toolUseId`, and on the current protocol no session id | high | **verified, Claude Code 2.1.326**: two `claude -p` runs sent identical request headers and no session id |
| Two parallel chats in one Claude Desktop window, or two claude.ai tabs | one merged session, calls interleaved (see below) | high: common for heavy users | inferred from code and vendor docs; **not verified on the wire** |
| Two parallel Cursor chats | one merged session on the MCP side; Cursor's hooks would separate them by `conversation_id` | high | inferred from vendor docs |
| A long-lived connector reused across conversations (claude.ai, Desktop, Cowork: one OAuth registration per user) | back-to-back conversations become one session. Any gap value is a guess | high | inferred from code (credential key `oauth:<client_id>:<user>`) |
| One conversation with a long pause (person reads a result, comes back after 40 min) | split in two | medium | inferred |
| A conversation that uses no Agnes tool for a while | invisible to Agnes; looks like a pause | medium | inferred |
| Reconnects, token refresh, `--resume`, app restart | harmless with an idle-gap key (no connection id is used). With the older protocol's MCP session id it would split | low | **verified, Claude Code 2.1.326**: `--resume` kept the conversation id and got a new MCP session id |
| Claude Desktop, claude.ai and the phone app on one connector registration | merged: all show as the same credential | medium | inferred from vendor docs (connectors are per account, brokered from Anthropic's cloud) |
| Several people sharing one PAT or service account | merged across people | high, but rare | inferred from code |
| Agnes's own chat sandbox and agent runs | must be **excluded**: already the `chat` corpus (`chat_session_id` claim) | must handle | code |

### Two parallel chats in one Claude Desktop window

This case decides whether the idle-gap idea works for Claude Desktop, and it
could not be measured here. Anthropic's docs say a custom connector is called
from Anthropic's cloud, not from the user's machine. A connector pointed at a
`localhost` capture server therefore can't be reached, and a public tunnel to
this machine was out of scope without Jordan's OK. So no Desktop connector test
was run; that is a finding in itself.

From the code and the docs, both chats reach Agnes as stateless `tools/call`
POSTs:

- the same OAuth access token, so the same credential key
  `oauth:<client_id>:<user>`;
- the same user agent, Anthropic's backend client;
- the same client name;
- no `mcp-session-id`, because Agnes issues none.

The calls of the two chats interleave in time, and nothing Agnes records or
receives separates them. An idle-gap grouping would therefore merge the two
chats, and Matyáš's idea does not work for Desktop or claude.ai unless
Anthropic's client sends something per conversation.

That is the one unknown. It would show up as:

- a per-conversation value in `_meta` or in a header, which a capture on a
  deployed test instance would reveal;
- or a different `mcp-session-id` per chat, if Agnes were stateful.

Settling it needs a capture endpoint reachable from Anthropic's cloud (a test
deployment, or a tunnel Jordan approves), with Jordan running two chats side by
side.

Claude Code is the exception with a reliable key: `claudecode/toolUseId` joins
each MCP call to the Claude Code session that made it, *when that session also
sends OTLP*. No grouping guesswork is needed there.

**Reliability, in words:** for Claude Code the idle-gap key gives approximately
one session per terminal sitting. For claude.ai, Desktop and Cowork it gives one
session per person per stretch of activity. It does not give conversations, and
nothing in the traffic can make it give them. How often real gaps fall in the
ambiguous 5–60 minute range is **not verified**: no read-only aggregate route
reaches the data (§7). Slice 4 can measure it from its own grouped activity
before the idle gap is fixed.

## 3. What a tool-call-only session would contain

**What it has:** an ordered list of `(tool, args_hash, success or error class,
duration)`. It also has the user, the client, and the start and end times. It
could additionally store tool arguments and (truncated) results, but that is a
new retention decision; see §5.

| Consumer | Without stored arguments | With stored arguments and results |
|---|---|---|
| **Facets** (task category, outcome, success) | task category only from tool names (`query`, `describe`, `search_knowledge`…). Outcome only "tool errors happened". No success verdict: the reconcile rules need user feedback or the transcript | a weak category and an outcome from the call sequence. No user goal or satisfaction, so `task_succeeded` would be a guess |
| **Topics** (embeddings of distilled facet text) | nothing useful | topics from the tables and queries touched; no intent |
| **Failure reports and signatures** | **yes:** repeated tool errors per tool, client and version. Possible today from the audit rows, no grouping needed | richer: the failing argument shape |
| **Memory capture** (corrections, teachings) | **nothing:** corrections and teachings are in the user's words, which MCP never carries | almost nothing; an `answer` tool call is not a teaching |
| **Unanswered questions (TEAG-2083)** | only a proxy: a knowledge or catalog search returning zero results, followed by no data call | the same proxy, plus the search text |

**Conclusion:** grouping MCP calls feeds failure analysis and usage reporting,
deterministically and without a model. It does not feed facets, topics or
memory. Running the LLM facet pipeline on tool-call-only sessions would spend
money to produce low-confidence rows that would dilute the analyst and chat
corpora.

## 4. Can these clients send more than tool calls?

| Client | OTLP | Hooks | Transcript upload | What it would add |
|---|---|---|---|---|
| **Claude Code** (CLI, Code tab) | yes, ingested today (`claude-code`, `claude-code-desktop`) | yes: SessionStart and others; `agnes-hooks` exists | yes: `agnes push` | the full session. MCP calls join to it by `tool_use_id` |
| **Cowork** | **yes.** Org admin: Organization settings → Data and privacy → Monitoring. Fields: endpoint, `http/json` or `http/protobuf`, headers (bearer), resource attributes. `service.name = cowork`; `session.id`, `prompt.id`, `user.email`, `tool_use_id`; MCP calls as `tool_result` and `tool_decision` with `mcp_server_name` and `mcp_tool_name`. Content capture is off by default and set per device (`otlpContentCapture`: `userPrompts`, `assistantResponses`, `toolDetails`). Team and Enterprise plans, Claude desktop ≥ 1.1.4173 | not documented | no | a full Cowork session through the existing ingest. **Agnes drops it today:** the ingest only accepts Claude Code's service names, `claude-code` and `claude-code-desktop` (`src/session_telemetry/claude_code.py::SERVICES`), and Codex's. `cowork` is neither |
| **Cursor** | no native export | **yes:** user or project `hooks.json`. Every event has `conversation_id` (stable per chat), `generation_id` (per prompt), `user_email`, `model`, `transcript_path`. `beforeSubmitPrompt` has the prompt, `afterAgentResponse` the answer, `afterMCPExecution` the tool name, input, `result_json` and duration, plus `sessionStart`, `sessionEnd` and `stop`. Reported gaps: prompt and response hooks are missing in CLI and headless mode, and the identity block is sometimes empty on tool events. A hook config already exists on this laptop, but loading was not verified | `transcript_path` points to a local transcript | a conversation-shaped transcript through a hook, similar to `agnes-hooks` for Codex |
| **Claude Desktop chat, claude.ai chat** | no (Cowork monitoring explicitly excludes non-Cowork chat) | no | no (export is per account, manual) | nothing. MCP tool calls are all Agnes will ever see |
| Codex | yes (ingested) | yes | yes | already covered |

Verification: the Claude Code rows are verified (here and in the
`real-client-hook-facts` measurements). The Cowork and Cursor rows come from
vendor documentation only.

## 5. Cost, privacy and sensitivity

**Model spend per grouped session.** The facet call is estimated at about 3,000
input and 2,000 output tokens: 3,500 or 6,500 input with memory capture, and the
transcript is capped at 6,000 characters (`admin_session_analysis.py`
`_EST_*`). At list prices that is about $0.026–0.033 per session on Sonnet 5.5
and $0.0013–0.0017 on Haiku 5.5. The sensitivity rating adds one call per
category per chunk; three categories with the built-in provider. Tool-call-only
sessions are short, so expect the low end, but they are numerous: one per
sitting per person per client. **I do not recommend this spend for tool-call-only
sessions** (§3). For Cowork and Cursor sessions ingested as telemetry, the cost
is the same as a Claude Code session today.

**Storage.** Grouping metadata alone is one row per group plus a link to the
existing audit rows: negligible. Storing arguments and results is not
negligible. It needs a per-call cap, for example 4 KB, and a retention period.
It is also a new class of sensitive data: SQL text, filter values and result
rows.

**Privacy and the sensitivity gate.**

- The gate is **fail-open for a new source.** `not_held_sql` lets through any
  `source` other than `analyst` and `chat`. `not_private_only_sql` only checks
  private marks for `chat` and for `analyst` sessions whose client is
  `claude_code` or `codex`. A new `source = 'mcp'`, or a new `client` such as
  `cowork` or `cursor` in `client_sessions`, would be visible to other people
  unrated and with private marks ignored. Each slice that adds a source or a
  client must extend both SQL fragments in the same PR, with a leak test,
  before any content reaches a reader.
- Content capture is a choice made by the client's admin (Cowork's
  `otlpContentCapture`) or by the hook author (Cursor). Agnes must handle
  "metadata only" sessions the way it handles Claude Code with prompt logging
  off: no text means no LLM call.
- Owner attribution: Cowork sends `user.email`. A shared org-level token
  therefore gives `claimed` owners, and those feed facets but no organization
  memory (the existing rule). Cursor hooks send `user_email`; an Agnes-minted
  per-person token would be `verified`.
- Tell people before rollout, the same way as for managed-machine telemetry
  (`docs/session-telemetry-managed-machines.md`): Cowork monitoring is
  configured org-wide by a Claude admin, not by each person.
- Cowork's exporter runs on the user's device. With restricted egress, Cowork
  adds the collector host to the session allowlist itself. The Agnes OTLP
  endpoint must be reachable from those devices.

## 6. Build proposal

The order is chosen so that each slice is useful on its own. The REVIEW.md §6
switch is named per slice.

| # | Slice | What | Switch | Notes |
|---|---|---|---|---|
| 0 | **Client name for `2026-07-28` clients** | `McpClientNameCapture` (or the tool-call audit) reads `_meta["io.modelcontextprotocol/clientInfo"]`, falling back to the user agent, on any MCP request, not only `initialize` | none: a bug fix to existing behavior | verify after merge: client names appear on dev's `mcp.tool_call` rows. Could also add the client name to `usage_events` or an admin count by client (§7) |
| 1 | **Cowork telemetry ingest** | accept `service.name = cowork` in the OTLP ingest as client `cowork`, mapping `user_prompt`, `assistant_response`, `tool_result`, `tool_decision` and `api_request` like Claude Code. Extend `not_held_sql` and `not_private_only_sql` to the new client. Admin docs for Claude admin console settings (endpoint, bearer header with a service-account telemetry token, `agnes.user` resource attribute) | **rollout switch** `cowork_telemetry_ingest`, off, issue + introduced date | the largest gain: full Cowork conversations, MCP calls included. Needs one real Cowork export to a test collector before merge (Team or Enterprise org) |
| 2 | **Cursor hook capture** | an `agnes` Cursor hooks bundle (`sessionStart`, `beforeSubmitPrompt`, `afterAgentResponse`, `afterMCPExecution`, `stop`) posting to an Agnes ingest endpoint. Stored as `client_sessions` client `cursor`, keyed by `conversation_id`. Gate extension as slice 1. `agnes telemetry enable --client cursor` | **rollout switch** `cursor_session_capture`, off | a new route needs RBAC, audit posture, CLI and MCP parity; the endpoint can reuse the telemetry token scope |
| 3 | **Join Claude Code MCP calls to their OTLP session** | store `claudecode/toolUseId` (and the `_meta` client name) on the `tool.called` event; link to the `client_sessions` row by `tool_use_id`. Session views then show which Agnes tools a Claude Code session used | none if it only adds an attribute to an existing event; **kill switch** only if it grows a new job | removes double counting once slice 4 exists |
| 4 | **MCP activity groups, deterministic** | first, capture the grouping inputs per call, because today's `mcp.tool_call` row has none of them: a hashed credential key, the user agent, the brokered `chat_session_id`, the slice 3 tool-use id, and a result count for search tools. Store them on the `tool.called` event, which already carries the user agent and turn id, or on the audit row. Then a PG-only job groups calls by credential key + client + user agent with a 30-min idle gap. Agnes-brokered calls and calls already joined in slice 3 are excluded. Outputs feed failure signatures (repeated errors per tool, client and version) and a zero-result-search proxy for TEAG-2083. No LLM, no arguments stored | **rollout switch** `mcp_activity_groups`, off | covers claude.ai and Desktop chat, which offer nothing more. Label these as "activity", never as "conversations" |
| 5 | *(only on an explicit ruling)* content-bearing MCP groups | store capped arguments and results per call and run facets on groups | rollout switch, plus the sensitivity gate as a new `source`, plus a retention period | not recommended: low value (§3), new sensitive data class |

Slices 0, 1 and 4 are independent. Slice 3 should land before slice 4 so Claude
Code calls are not counted twice.

## 7. Open questions and what would close them

**Measurement gap.** Jordan approved a counts-only read of dev's MCP traffic:
calls by client, gaps between calls, and near-simultaneous calls. It could not
run, for three reasons:

- No admin endpoint aggregates `mcp.tool_call` by client. The
  `/api/admin/telemetry/*` endpoints read `usage_events`, which has no client
  name.
- The read-only debug login (`agnes_debug`) has no view on `audit_log` or
  `product_events`.
- Per-call credential kind (OAuth or PAT) is not recorded anywhere.

The only other routes are shell access to the VM as the app role, or a
raw-row export. Neither fits a counts-only approval, so neither was used. The
cells that depended on the read are marked **not verified: no read-only
aggregate route on the instance**. Slice 0 could close part of the gap by
adding the client name to `usage_events`, or by adding an admin count of tool
calls by client.

1. Real client traffic for claude.ai, Desktop, Cowork and Cursor: client names,
   user agents, gaps between calls. Not verified: no read-only aggregate route
   on the instance. It becomes measurable after slice 0 (client names) and
   slice 4 (grouped activity).
2. Does Anthropic's connector client send anything per conversation, such as a
   `_meta` value, a header, or one `mcp-session-id` per chat if Agnes issued
   one? This decides Matyáš's idea for Desktop and claude.ai (§2). It needs a
   capture endpoint reachable from Anthropic's cloud (a deployed test instance,
   or a tunnel Jordan approves), and two chats run side by side. The local
   capture logs mask `Authorization` and cookie headers and stay in the
   session scratchpad.
3. A real Cowork export (slice 1's acceptance test) needs a Team or Enterprise
   Claude org whose admin points monitoring at a test collector.
