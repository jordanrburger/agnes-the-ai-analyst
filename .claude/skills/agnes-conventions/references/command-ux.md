# Command & search UX conventions (CLI × MCP × REST × web)

The user-facing command surface follows ONE mental model everywhere. This
playbook is the contract for any new command, MCP tool, search box, or flag —
and for any edit to an existing one. The sync-map rows "New CLI
search/discovery command" and "New MCP foundation tool" in `CONTRIBUTING.md`
point here; `/agnes-review` enforces them.

## The scope model

Every command/tool that *reads or finds* data answers "where does it look" the
same way:

1. **Default = everywhere / auto.** Search all sources; route queries to
   wherever the table lives. The user must never need to know in advance
   whether something is local, server-side, or remote (BigQuery).
2. **Origin is always labeled.** Results say where they came from — the
   `sources:` trailer on `agnes search`, the `[scope]` stderr note on
   `agnes query` auto-fallback, the type badge in the web global search,
   `source: "local"` + `note` in MCP offline fallbacks.
3. **Override is `--scope`.** Canonical values: `auto | local | server`.
   `--remote` and `--local` are frozen legacy shorthands — never introduce a
   NEW boolean scope flag, and never flip the default polarity of an existing
   command.
4. **Silent partial scope is forbidden.** If a run covers fewer sources than
   the default (offline mode, one marketplace tab, a client-side filter over a
   paginated list), the output must say so explicitly.

### Server-only reads (the only sanctioned `--scope` exemption)

A read command omits `--scope` only when there is nothing to scope: the data
lives exclusively in server app-state and no local copy can exist (`agnes
pull` mirrors table data, never app-state). Such a command must still label
its origin, must say in its help text that it is server-only and why (in a
paragraph after the summary, never in the summary itself — see "Help text"),
and must be listed here. Never grow a fake `--scope` whose `local` value cannot
work — that is worse than not having the flag.

| command | why no `--scope` |
|---|---|
| `agnes collections document-counts` | The visible Collection inventory, revision checks and prepared file contents live on the server. |
| `agnes auth token setup-bundle list` | The server tracks which Cowork setup bundles are still exchangeable. Text output ends with `source: server` and JSON labels `origin: server`. |
| `agnes monitoring sets list\|show`, `selection`, `brief`, `evaluation` and `findings list` | indicator sets, personal selection and saved assessments are server app-state, never pulled locally; text output labels `source: server` and JSON labels `origin: server`. |
| `agnes brain-score sets list\|show` | Brain Score sets live only on the server; text output ends with `source: server` and JSON labels `origin: server`. |
| `agnes brain-score runs list\|show`, `agnes brain-score compare` | Brain Score runs, their answers and comparisons live only on the server; text output ends with `source: server` and JSON labels `origin: server`. |
| `agnes brain overview` | the overview is counted on the server from company memory, notes, the semantic layer, Brain pages and review assignments in the caller's reach, all server app-state never pulled locally; text output ends with `source: server` and JSON labels `origin: server`. |
| `agnes agent flag list\|show` | Agent flags (findings and actions agents raised for a person) are server app-state, never pulled locally; text output ends with `source: server` and JSON labels `origin: server`. |
| `agnes memory waiting` | Review assignments (questions asked of you, proposals you may decide, decision requests for your domains) are server app-state, never pulled locally; text output ends with `source: server` and JSON labels `origin: server`. |
| `agnes admin user daily-budget show` | One person's daily AI budget, today's extra budget and today's spend are server app-state and in-memory counters, never pulled locally; text output ends with `source: server` and JSON labels `origin: server`. |
| `agnes admin jobs scheduled` | The scheduler's rows, their runs and failures are the server's own state, never pulled locally; text output ends with `source: server` and JSON labels `origin: server`. |
| `agnes admin sharepoint labels summary\|items\|probe` | Sensitivity-label readings of SharePoint files are server app-state and the probe runs on the server with the connection's credentials; neither is ever pulled locally. Text output ends with `source: server` and JSON labels `origin: server`. |
| `agnes app code ls\|show\|diff` | An app's code lives in its repository on the server and is never pulled locally; text output ends with `source: server`. |
| `agnes admin service-account policy-tables list` | Writer allowances are server app-state, never pulled locally; text output labels `source: server`. |
| `agnes artifact page list\|show\|read\|versions\|links\|outline\|section\|section-update` | Pages, version history and stored page links live on the server; output labels server origin. |
| `agnes artifact outline` | an artifact version's stored page lives only on the server and is never pulled locally; text output ends with `source: server`. |
| `agnes artifact part` | the parts of a composed artifact version are stored only on the server and are never pulled locally; output ends with `source: server`. |
| `agnes artifact guests list` | Guest invitations are per-artifact server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes artifact transfer list` | Ownership offers are per-person server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes artifact sheet show\|read\|changes\|export` | A Sheet draft and its change log live only on the server and are never pulled locally; text output ends with `source: server`. |
| `agnes artifact space members\|parents` | Space membership is server app-state, never pulled locally; output labels server origin. |
| `agnes artifact space map` | Space membership, Pages and effective reader roles live on the server and are never pulled locally; output labels server origin. |
| `agnes artifact agent-access list` | Agent content grants are server app-state; output labels server origin. |
| `agnes certified-query run` | the query runs on the server under the caller's identity, and its inputs call MCP tools with the caller's own sign-in, which only the server holds; there is no local copy to run against. Text output ends with `source: server` on stderr. |
| `agnes chat sessions` | conversations are server app-state, never pulled locally; output ends with `source: server`. |
| `agnes library list` | Library rows are grants, stack membership and registry state — server app-state, never pulled locally. |
| `agnes chat admin-change wait <id>` | an admin change a chat asked to make is server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes workflow list` | workflows are server app-state, never pulled locally; `--query`, `--active`/`--not-active` and `--mine` narrow it on the server, and text output ends with `source: server`. |
| `agnes chat sessions model <chat_id>` | the models an admin allows people to choose and a conversation's choice are server app-state, never pulled locally; the list ends with `source: server`. |
| `agnes marketplace skill read` | a skill is read from the marketplace clones on the server under the caller's access, never from a local copy; the instructions go to stdout and `source: server` with the plugin goes to stderr. |
| `agnes app alerts [show] <slug>` and `agnes app alerts log <slug>` | an app's alert settings, destinations and delivery log are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes directory person\|unit\|units\|search\|capabilities\|groups\|group` | the directory is imported by an admin and its people, units, Responsibilities and Capabilities are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes directory reporting-lines` | the reporting lines are built on the server from the imported directory, the accounts and the agents the caller may see, never pulled locally; text output ends with `source: server`. |
| `agnes directory resolve` and `agnes directory changes` | role holders are derived on the server from the directory and Job Descriptions, and the change log is written by the server's import and edits; neither is pulled locally; text output ends with `source: server`. |
| `agnes directory route` | the answer is built on the server from the directory, Responsibilities, Capabilities and the agents the caller may run, never pulled locally; text output ends with `source: server`. |
| `agnes admin semantic source preview` | the server reads the source upstream with its stored settings and credentials, and a source's models are never pulled locally; text output ends with `source: server` and JSON labels `origin: server`. |
| `agnes help-records list` | Help Records are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes capabilities list\|evidence` and `agnes directory job-description show` | Capabilities, the work awaiting confirmation and a Job Description are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin directory corrections\|orphans` and `agnes admin directory sync status` | correction reports, orphaned agents and directory sync state are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin directory differences` | admin edits and the imported directory sources are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin directory main-source show\|preview`, `only-in-provider`, `provider-notices` | the main source, its preview and the Review lists are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes app labels` | the caller's private labels on apps are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes artifact list` | artifacts, their readership and the caller's tags are server app-state, never pulled locally; output ends with `source: server`. |
| `agnes artifact nearby` | the section index it compares lives on the server and is built from artifacts, their Pages and their access rules, all server app-state never pulled locally; text output ends with `source: server`. |
| `agnes artifact data-status` | the state and timing of an artifact's live-data queries are server app-state, never pulled locally; text output ends with `source: server` and JSON labels `origin: server`. |
| `agnes artifact review` | artifacts, their links, readership and Space membership are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes artifact knowledge` | the bundle is assembled on the server from an artifact's versions, decisions, comments and links, all server app-state never pulled locally; text output ends with `source: server`. |
| `agnes artifact import` and `agnes artifact import-status` | the import runs on the server and its operation record, progress and report are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes artifact export` | the archive is assembled on the server from an artifact's versions, Pages, comments and decisions, all server app-state never pulled locally; text output ends with `source: server`. |
| `agnes artifact follow list\|settings` and `agnes artifact events` | follows, the personal agent settings and the event feed are per-user server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes artifact recent [retention]` | a person's Recently opened history and its retention setting are per-user server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes docs list` | the user documentation ships inside the server image (`app/user_docs/`) and is filtered by which features that instance has on; there is no local copy. Output ends with `source: server`. |
| `agnes changelog` | the product changelog is the server's own shipped `CHANGELOG.md` + pending fragments, never pulled locally; output ends with `source: server`. |
| `agnes notifications list\|count` | the notification inbox is per-user server app-state, never pulled locally; output ends with `source: server`. |
| `agnes chat conversations` | agent conversations, their topics and read marks are per-user server app-state, never pulled locally; output ends with `source: server`. |
| `agnes chat conversation [show] <agent>` | your one conversation with an agent is per-user server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes wallet discover` | the x402 discovery catalog is mirrored into server app-state on a schedule and searched there, never pulled locally; output names the server searched and the snapshot's refresh time, warns on stderr when the snapshot is stale, and ends with `source: server`. |
| `agnes admin artifacts deactivated-owners` and `agnes admin artifacts owned-by` | who owns which artifacts, and which owners are deactivated, is server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin artifacts inventory` | every artifact's owner, sharing, reads and versions are server app-state, never pulled locally; text output ends with `source: server`, and `--csv` writes `source: server` to stderr. |
| `agnes admin service-account show` | a service account, its groups, grants and tokens are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin apps usage` | apps, their usage and the service accounts they run as are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin issue connector list\|show` | Issue Connectors, their settings and health are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin teams-secret status` | whether the Teams app password is stored and which Teams settings are filled are server state (the vault and `instance.yaml`), never pulled locally; text output ends with `source: server`. |
| `agnes admin wallet catalog status\|refresh` | the catalog copy and its sync state are server app-state and the refresh is a server job; `status` ends with `source: server`. |
| `agnes admin memory questions show` | open knowledge questions, their history and their paraphrase groups are corporate memory app-state on the server, never pulled locally; text output ends with `source: server`. |
| `agnes admin memory gaps list` | source gaps, their status, domain and linked questions are corporate memory app-state on the server, never pulled locally; text output ends with `source: server`. |
| `agnes admin memory improvements` | the Improvement Summary is built from company decisions, memory proposals and open questions, all corporate memory app-state on the server, never pulled locally; text output ends with `source: server`. |
| `agnes admin memory use-report` | memory usage rows, session analysis facets and the chat answers it reads are app-state on the server, never pulled locally; text output ends with `source: server`. |
| `agnes admin memory use-judge\|use-judge-result` | the judge is a server job over memory usage, session analysis facets and chat answers, and its result is that job's app-state, never pulled locally; text output ends with `source: server`. |
| `agnes app jobs list\|runs\|show` | an app's jobs and their runs are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes app views list\|read` | an app's declared views are read from its deployed version and run on the server against governed data, never locally; text output ends with `source: server`. |
| `agnes admin product-events status\|export` | the product-event outbox, its delivery state and the presence of the receiver's credentials are server app-state, never pulled locally; `status` output ends with `source: server`. |
| `agnes agent approval-level show` | a person's approval levels are per-user server app-state, never pulled locally; text output ends with `source: server`, `--json` carries `"source": "server"`. |
| `agnes agent settings-change list\|show` | settings changes made from chat are per-user server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes agent connection list` | connections and their state for the person are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes computer list\|show\|files\|services` | computers, their state, their files and their containers are server app-state and live on the server's runner, never pulled locally; text output ends with `source: server`. |
| `agnes agent computer [show] <agent>` | the computer an agent works on, its state and its source are server app-state on the server's runner, never pulled locally; text output ends with `source: server`. |
| `agnes agent revisions list\|show` | an agent's Instruction Revisions are server app-state, written in the same transaction as the agent's instructions and never pulled locally; `list` text output ends with `source: server`. |
| `agnes knowledge-repo search\|read\|links` | the index of a person's Personal Knowledge Repository is owner-only server app-state; the laptop vault is the person's own and is not Agnes's to search. Every hit is labelled "your repository"; text output ends with `source: server`. |
| `agnes knowledge-repo shared [search\|read]` | notes other people share with you live only in their owners' repositories in Agnes, never on your computer; every hit is labelled with its owner's repository and who else it is shared with; text output ends with `source: server`. |
| `agnes admin wallet overview\|purchases\|purchase\|reconciliation\|ledger\|exposure\|mandates\|mandate show\|funding-users\|people\|agents\|allowance list\|merchants\|trend\|top\|notice show\|notice-settings` | Agent Wallet records, ledger and controls are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin session-analysis status` | the schedule, the analysed rows and the waiting sessions are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin session-analysis history` and `snapshots list\|show\|compare\|export` | the analysed conversations and the saved snapshots are server app-state, never pulled locally; text output ends with `source: server` (export writes the file and nothing else). |
| `agnes admin graph merges` | past Knowledge Graph merges are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin graph organisations review` | the Entity List review is computed on the server from the graph and the list table, never pulled locally; text output ends with `source: server`. |
| `agnes admin telemetry shadow-runs` | shadow runs and their judge verdicts are recorded by the server's own background runs as server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin telemetry llm-route-preview` | the LLM call ledger it prices is server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin telemetry route-compare` | the stored answers it replays, the LLM call ledger it prices and the run results are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin telemetry worker-load` | the per-route, event-loop and database pool numbers are recorded by the server's own processes as server app-state, never pulled locally; text output ends with `source: server` and JSON carries `origin: server`. |
| `agnes admin cards report` | how chat approvals and questions were answered is recorded by the server as server app-state, never pulled locally; text output ends with `source: server` and JSON carries `origin: server`. |
| `agnes admin telemetry identities` | client identities and their session counts are server app-state, never pulled locally; text output ends with `source: server`. |
| `agnes admin telemetry claims` | the telemetry batches it decodes are stored only on the server and are never pulled locally; text output ends with `source: server`. |

Reference implementations: `cli/commands/query.py` (`--scope auto` with
local→server fallback), `cli/commands/search.py` (`--scope auto` with the
mirror fallback — server first, because only the server holds the knowledge
base/catalog/metrics/glossary, and the workspace's own documents when the
server cannot be REACHED; an HTTP status is an answer, not an outage, so a
401 fails rather than degrading), `app/web/static/js/global_search.js`
(origin badges).

## Flag vocabulary

New commands MUST use the canonical column. Legacy aliases stay where they
already exist but are never added to new commands.

| Concept | Canonical | Frozen legacy aliases |
|---|---|---|
| search term | positional argument | `-q` / `--query` (option form) |
| result count | `--limit` | `--k` (search, collections search) |
| machine output | `--json` | — |
| execution/search scope | `--scope auto\|local\|server` | `--remote`, `--local` |

Dependent flags must not be silently ignored — either make the implied flag
implicit (`catalog --show` implies `--metrics`) or error loudly.

## Help text

`agnes <group> --help` lists every subcommand with its **summary**: the first
paragraph of the command's help (its docstring, or `help=` on a
`typer.Typer`). That list is what a person scans to find the right command,
so the summary is held to a fixed shape. Everything else — flags, caveats, why
a command is server-only, which sign-in it needs, the REST route behind it —
goes in later paragraphs, which only the command's own `--help` shows.

- **One line, at most 80 characters, a sentence ending with a period.**
  Start with a capital letter, usually the verb: "List your agents.",
  "Create a personal access token for an agent."
- **The user's language.** No API paths or HTTP verbs, no spec references,
  no backticks, no internal words (`app-state`, `server-only`, `PAT` — say
  "personal access token"). Use the terms in `GLOSSARY.md`.
- **A group with more than 12 visible subcommands is split into named
  sections** with `rich_help_panel=` on each `@app.command(...)` and
  `add_typer(...)`, the way `agnes --help` and `agnes agent --help` are. Name
  the sections by what a user wants to do ("Runs & results", "Sharing &
  access"), define them once as module constants, and put every visible
  subcommand in one.
- **No Rich markup in help text.** Typer renders help with Rich, so a
  bracketed word such as `[default: auto]` in a command's help, epilog or an
  option's help is read as a style tag and disappears. Write a literal bracket
  as `\[` (`"\\["` in Python source).

`scripts/cli_help_lint.py` walks the whole command tree and checks these
rules; `tests/test_cli_help_panels.py` fails on a command that breaks one.
Commands that broke them before the rule existed are frozen in
`tests/snapshots/cli_help_violations.txt`. The list only shrinks: fix the
help text and run `python scripts/cli_help_lint.py --write`; never add a line
to it. `python scripts/cli_help_lint.py --group "agnes admin"` prints what is
left under one group.

## `--json` list shapes

Existing `--json` list shapes are a compatibility promise and do not change:
some commands print the server body verbatim (a bare array, `{"data": …}`,
`{"sessions": …, "next_cursor"}`), some unwrap an envelope to a bare array,
and some build their own (`{"items", "count"}`, `{"allowances", "total",
"complete"}`). Scripts read them with `jq '.[]'` or `.items`, so unifying them
would break those scripts.

- A **new** REST list contract returns the standard envelope
  `{"data": [...], "has_more": bool, "next_cursor": str | null}` (the shape of
  `AgentRunListOut` in `app/api/agent_runtime.py`), and a new CLI list
  command's `--json` passes that body through unchanged.
- Changing an existing shape is a deliberate `**BREAKING**` changelog entry,
  never a side effect of another change.
- Adding a field to an existing row is not a shape change. A row that names
  something the web app can open carries a relative `url` (conversations and
  agent runs: `/chat?session=<id>`, `null` when there is none); `--json`
  keeps it relative and human output prints the absolute link
  (`cli.config.conversation_link`).

## Error hints ("not found" must point forward)

A discovery/query command that fails to resolve a name must tell the user the
next correct step, not just echo the server error:

- Local table miss → the shared helper `cli/query_hints.py`
  (`missing_table()` + `remote_table_hint()`). Both `agnes query` and the
  stdio MCP `query_local` tool use it — do not re-derive the regex or the
  wording.
- Registry 404 (`schema` / `describe`) → hint at `agnes catalog` and
  `agnes search`.
- MCP tools mirror the same hints with tool-appropriate wording
  (`surface="mcp"` points at the auto-routing `query` tool).
- Before a destructive call the CLI resolves a name to a live object only and
  refuses an ambiguous match, listing the candidates.

## Bad input is a usage error, never an internal error

A parameter value the command cannot use is a usage error (exit 2) that names
the parameter: a declared float while the arguments are parsed, a non-finite
number in a value whose type comes from a server schema after that schema is
read and before the command's own request (other malformed schema-typed values
may still go to the server, which validates them). Command-specific refusals keep their documented exit
code. `Error: internal CLI error` is reserved for bugs.

- A float parameter (scalar or repeated) is declared with
  `parser=FiniteFloat(minimum=..., maximum=...)` from `cli/lib/numbers.py`,
  never a plain `float` with Typer's `min`/`max`: `nan` passes a `<= 0` or
  range check and infinity passes a minimum, and both then fail later (in
  `json.dumps`, a timeout). The parser does not render a range in `--help`, so
  put the bounds in the help text (the metavar reads `FLOAT RANGE` when a
  bound is set). Typer applies a parser to every slot of a
  tuple, so a float goes in its own option, never in a tuple.
  `tests/test_cli_finite_numbers.py` walks the whole command tree and fails on
  a float parameter that accepts `nan`, `inf` or `-inf`, and on a tuple with a
  float slot.
- A number parsed from text inside a command (a `float:` filter value, a
  `--param` typed by a query or job schema) goes through `require_finite`
  from `cli/lib/numbers.py`, which raises `typer.BadParameter` naming the
  option and key, and JSON a user supplies goes through `loads_finite_json`
  (it refuses `NaN`, `Infinity` and an overflowing `1e309`); the tree guard
  cannot see either.
- A file is read through `cli/lib/user_input.py` (`read_user_text`), which
  accepts UTF-8 and BOM-marked UTF-16 and, for other bytes, names the file and
  the byte and exits 1 (`not_utf8`); `-` for stdin goes through
  `read_user_text_or_stdin`, which decodes with the stream's own encoding and
  names stdin on a decode error. The fallback in
  `cli/main.py` covers an uncaught decode error and an encode error from an
  argument byte that is not UTF-8 (it exits 1 naming the byte); any other
  encode error is still an internal error, so a new input path reads text
  through the helper instead of relying on the fallback.

## Show what the server left out

A command that prints a server response also prints every field in which the
server says something was left out, hidden, refused or cut: lists such as
`omitted_keys`, `hidden_invalid_keys`, `hidden_unknown_keys` or `skipped`, and
flags such as `truncated`. A CLI command names them on stderr in human output
(or in a header comment of an exported file, which must still parse) and keeps
them in `--json` where its documented shape has room (a bare-array shape
reports them on stderr instead); an MCP tool keeps them in its structured
result. A
changelog fragment or a doc that promises such a listing is verified by
running the command against a response that has the field set.

## MCP tool parity (one definition, every transport)

- Server-side foundation tools are defined ONCE in
  `app/api/mcp/foundation_tools.py` (`register_foundation_tools(...)`). Add
  the tool there and append its name to `FOUNDATION_TOOL_NAMES` — never
  hand-add a tool to `app/api/mcp_http.py` or `app/api/mcp_streamable.py`
  directly. `tests/test_mcp_tool_parity.py` fails if any transport misses a
  foundation tool.
- The stdio server (`cli/mcp/server.py`) is intentionally separate (offline
  filesystem access). When a tool exists on both sides, cross-link the
  docstrings and keep parameter names/defaults identical.
- A write that changes who is in a shared directory may stay CLI and web
  only when the preview tool says so in its docstring: `agnes admin directory
  main-source set` and `agnes admin directory source add` are not MCP tools,
  and the read and preview tools point the admin to them.
- Tool docstrings are the agent-facing UX: state the default scope, the
  routing behavior, and the sibling tool to use when scope is wrong.
- A tool that reads a document or other growing text returns, while a positive
  output budget is set, bounded parts with
  an explicit continuation while another part can be read (and says the result
  is incomplete when the source is cut beyond its read window), each within the
  tool-output cap after serialization
  (a typed error when the cap cannot hold one part);
  its description says how to continue and how the end is marked. Verify by
  reading a multi-part document inside the read window to its end, and, where
  a source can exceed the window, that its last part says it is incomplete and
  offers no continuation.

## Web search surfaces

- Global cross-source search = the header box backed by
  `GET /api/knowledge/search` (documents + knowledge + catalog, RBAC-filtered).
  New "find anything" needs extend that endpoint rather than adding parallel
  search endpoints.
- A page-local search box must either search the full server-side set or
  visibly state its narrower scope. Scope selectors default to
  everything-checked (see marketplace).

## Checklist for review

- [ ] New read/find command defaults to auto/everywhere; `--scope` is the only
      new scope flag — or it is server-only, says so in its help text, and is
      listed under "Server-only reads" above.
- [ ] Output labels result origin; degraded scope prints a warning.
- [ ] Help text: a one-line summary in the user's language, details in later
      paragraphs; a group past 12 subcommands is split into sections; no Rich
      markup in command or option help (a literal bracket is `\[`).
- [ ] Flags: positional term, `--limit`, `--json`; no new `--k`/`--q`/boolean
      scope flags.
- [ ] A new list contract uses the `{"data", "has_more", "next_cursor"}`
      envelope; no existing `--json` shape changed without a `**BREAKING**`
      changelog entry.
- [ ] "Not found" paths hint the next step (shared helpers where they exist).
- [ ] An invalid parameter value is a usage error naming the parameter; float
      parameters use `FiniteFloat`, state their bounds in the help text and
      never sit in a tuple.
- [ ] Every "left out" field of the server response (hidden, omitted,
      skipped, truncated) reaches the human output and `--json` (on stderr
      when `--json` is a bare array), or the MCP tool's structured result.
- [ ] MCP: foundation tool added via `foundation_tools.py` +
      `FOUNDATION_TOOL_NAMES`; parity test green; docstring documents scope.
