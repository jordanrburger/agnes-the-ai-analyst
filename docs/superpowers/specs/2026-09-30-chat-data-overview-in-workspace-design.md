# "Your data" in the chat workspace — design

Date: 2026-09-30 (revised 2026-10-02 after review)
Status: approved; implementation in #3340 (draft, not merged)

## Problem

On an instance running `chat.provider: kai-agent`, the agent starts every
conversation knowing nothing concrete about the data. It is told that tables,
metrics and a semantic model exist, and told to discover them with tools.

Measured on one production instance (engine sandbox on a remote sandbox
service, 23 web-chat turns over two weeks, timing and tool names only):

| | first turn of a conversation | later turns |
|---|---|---|
| LLM calls (median) | 12 | 3.5 |
| discovery tool calls (`catalog`, `schema`, `get_semantic_context`, `metric_get`, `glossary_search`, `metrics_list`, `semantic_model_get`) | about 8 per turn | about 0.5 per turn |
| wall clock to the answer (median) | 108 s | 90 s |

`catalog` was called in every first turn. Each discovery call is a full round
trip through a context of 85 000–126 000 tokens. The instance had 42
registered tables, 31 metrics whose SQL averages 106 characters, and three
semantic models.

Three things in the repository produce this:

1. `src/claude_md.py` puts `tables` into the render context, and the shipped
   template (`config/claude_md_template.txt`) never iterates over it. The
   header comment lists the variable; no `{% for %}` uses it.
2. The template forbids the shortcut on purpose: "Always re-discover from the
   live server, never from this file". That rule was written for a laptop
   workspace whose `CLAUDE.md` is rendered once at `agnes init` and then goes
   stale. The engine workspace is rendered on every `GET /api/kai/workspace`,
   at the start of the conversation.
3. The semantic-layer section has no `has_cli` branch. It tells the engine's
   agent to read `semantic/<slug>/` files that only `agnes pull` writes. The
   engine archive (`app/api/kai.py::_build_workspace_archive`) never contains
   them, so the instruction points at nothing.

## Goal

The agent opens a conversation already holding a current, caller-specific
picture of the data — ordered by what this person actually uses — and spends
its first calls on the question instead of on orientation.

Acceptance, on the same instance, same measurement:

- median discovery calls in a first turn: from about 8 to at most 2;
- median LLM calls in a first turn: from 12 to at most 7;
- a fixed set of ten questions, asked before and after through the web chat,
  gives no answer that is wrong after and right before;
- `GET /api/kai/workspace` p50 grows by less than 200 ms.

The expected gain in wall clock is modest and is not the acceptance bar: the
measured gap between a first and a later turn is 18 s, and most of a turn is
the model writing its answer. Fewer round trips also mean fewer reads of the
whole context, which is where most of a turn's cost sits.

## Non-goals

- The docker/native provider and the laptop workspace. Both have the CLI and
  local files; their rule stays "re-discover".
- Any new store of per-user state. Usage is derived, not recorded.
- Replacing `metric_get`, `schema` or `catalog`. They remain the authority
  for anything the overview does not show or that has changed since it was
  rendered.
- Showing anyone what another person queried. The instance-wide fallback in
  §3 is a count per table, restricted to tables the caller can already see.

## Design

### 0. Behind a feature switch, off at first

Everything below is gated by one `Switch` in `app/switches.py`,
`features.chat_data_overview`, runtime-editable in `/admin/server-config`,
default **off** — the repository's convention for a new feature, and here
also the instrument for the measurement. Off: the archive and the rules are
byte-for-byte today's. On: the rule file (§1–§3), the semantic files (§5)
and the engine-branch rule text (§4) all apply together; the template reads
the switch through its render context, so the rule can never be told to an
agent that was not given the overview.

Rollout: turn it on for one instance, run the before/after from the
acceptance list on that instance, then make on the default in a later
release. The switch stays afterwards as the way to turn it off.

### 1. A generated rule file, not more template

A new file in the engine archive: `.claude/rules/agnes_data.md`.

`.claude/rules/` is the directory the engine's SDK loads as project rules,
and it is where the corporate-memory items already arrive
(`.claude/rules/km_*.md`, `app/chat/memory_rules.py`). A separate,
server-managed file rather than a template section, because:

- an admin may replace the whole template at `/admin/workspace-prompt`; a
  section inside it would silently vanish on every instance that did;
- it is derived state with its own size budget and its own tests;
- the archive builder already treats server-managed names in that directory
  as its own namespace and drops a vendored file that collides.

The file is built only for the engine archive (`has_cli=False`), only while
the switch in §0 is on, in the same thread as the rest of
`_build_workspace_archive`.

### 2. What the file contains

Rendered for the caller, through the same access checks the tools apply.
Hard budget: 24 000 characters for the whole file. Sections are filled in
this order and each stops at its own cap; what did not fit is counted, never
silently dropped.

1. **Header.** That it shows the server as of the start of this
   conversation (the session's `started_at`, never the render time, which
   would change the bytes on every refetch), for whom, and the rule in §4.
2. **Tables you use.** Up to 8 tables, most used first (see §3). For each:
   id, `query_mode`, SQL flavor, the registry description in full, and its
   columns — name, type and the semantic-layer column description.
3. **Other tables you can query.** Every remaining accessible table as one
   line: id, `query_mode`, first sentence of the description. Up to 60 lines,
   then "and N more — call `catalog`".
4. **Metrics.** Every metric the caller may see, grouped by category: id,
   one-line description and the canonical SQL when it is at most 600
   characters; a longer one, or one with `sql_variants`, is listed with
   "call `metric_get`". Up to 40 metrics, most recently updated first.
5. **Semantic models.** Slug, description, and the path of the shipped files
   from §5.

Column lists are taken only where they cost nothing external: a
`local`/`materialized` table's parquet, or an internal table. A `remote`
table, whose schema would need a warehouse round trip, is listed without
columns and marked "call `schema`". The schema cache is deliberately not
consulted for it: content that depends on what happens to be cached would
change the file's bytes between two refetches of the same conversation.
A table with an access policy goes through the same per-identity path the
`schema` tool uses, so a masked column is never shown.

### 3. "Tables you use": derived from the audit log

Every query already writes an audit row — `query.local` / `query.remote`,
with the caller's `user_id` and `resource = "table:<id>"` — including queries
the agent runs through the MCP `query` tool on the user's behalf. On the
measured instance 134 of 135 such rows in 30 days carried the table.

The repository already folds these rows onto registry ids for the admin
query-telemetry view (`usage_repo().summary_query_telemetry`): the audit row
carries the path as the SQL spelled it, and the fold resolves every spelling
a registered table can appear under. The overview reuses that fold with a
user filter and an upper time bound, and counts successful queries, so a
table that only ever failed is not one the caller "uses".

The ranking is one indexed aggregate: rows for this `user_id`, those two
actions, **in the 90 days before the session's `started_at`**, grouped by
`resource`, ordered by count then recency.

- No new table, no write on the query path, no migration, both app-state
  backends.
- Bounded by the session start so the ranking cannot move while the
  conversation runs. The workspace route promises stable bytes — the engine
  refetches on every SDK respawn and rewrites the sandbox tree when they
  differ — and already pins the template's clock to `started_at` for that
  reason. The rest of the file changes only when the registry itself does,
  the way the memory rule files do.
- Known limit: the row names the first table of a statement, so the second
  table of a join is under-counted. Accepted for a ranking; if it turns out
  to matter, `resolve_table_dependencies` (`app/api/query.py`) can supply all
  of them at write time.
- A caller with fewer than three ranked tables of their own is topped up
  from the instance: the same aggregate without the `user_id` filter,
  restricted to tables the caller can access, their own tables first. The
  section is then headed "Tables most used here" instead of "Tables you
  use". It reveals which of the caller's accessible tables are popular and
  nothing about who asked what. An instance with no query history at all
  falls back to alphabetical one-line entries.

### 4. The rule changes for the engine branch only

In `config/claude_md_template.txt`, inside `{% if not has_cli %}` and only
when the render context says the overview was shipped (§0):

- "For the canonical table list: the `catalog` tool" becomes: the overview in
  `.claude/rules/agnes_data.md` was rendered from the live server when this
  conversation started — plan from it; call `catalog` or `schema` for a table
  it does not show, when a query fails on a missing table or column, or when
  the conversation has run long enough that the data may have changed.
- The metrics workflow keeps "never invent metric calculations" and gains:
  the SQL shown in the overview IS the canonical definition as of the start
  of this conversation; call `metric_get` for a metric listed without SQL,
  or for its notes and variants.
- "Discovering tables — never enumerate from memory" is kept verbatim for the
  CLI branch and gets the engine wording above for the other.

An instance with an overridden template keeps its own rule text and still
receives the file. Its agent then has the overview and an instruction to
re-discover anyway: no worse than today, and the file's own header states
the rule.

### 5. Ship the semantic files the prompt already points to

`src/semantic/cache_render.py::render_semantic_cache` is a pure function from
RBAC-filtered `semantic_models` rows to `{relpath: content}`; `agnes pull` is
its only caller. `_build_workspace_archive` calls it with the rows the caller
may read and adds the result under `semantic/<slug>/` — `_brief.md`,
`tables/*.yml`, `metrics/*.yml`, `glossary.md`.

The template's semantic section gets its missing branch: without the CLI it
says the files are in the workspace, and that `get_semantic_context` is for
what they do not answer. These are files on disk, read on demand; they add
nothing to the context until the agent opens one.

Output is memoized per model on `content_hash`, since access is decided per
model and the render does not depend on the caller.

### 6. Failure behaviour

Every part is best-effort and independent. A failed ranking falls back to
package order; a failed schema lookup drops that table's columns; a failed
render of the whole file omits it and logs once. None of them may fail the
archive — a workspace without the overview is today's workspace.

## Surfaces that must move together

- `app/api/kai.py` (`_build_workspace_archive`: the rule file and the
  semantic members; the archive-namespace filter that today protects `km_*`).
- A new module for the overview render, pure over its inputs (tables,
  schemas, metrics, ranking), so it is testable without a database.
- `config/claude_md_template.txt` and `docs/agent-workspace-prompt.md`.
- `src/claude_md.py`: nothing new in the context; the header comment that
  lists `tables` is corrected to say where they are rendered.
- `docs/cloud-chat.md` (what the engine workspace contains),
  `docs/semantic-layer.md` (the files now reach the engine too).
- A `changelog.d/` fragment.

- `app/switches.py` (the switch) and `docs/feature-flags.md`.

No REST route, CLI command, MCP tool or schema change is added. The one new
configuration value is the switch.

## Testing

- The render module: budget and per-section caps hold; overflow is counted in
  the text; ordering follows the ranking; a policy-masked column never
  appears; identical inputs give identical bytes.
- The ranking: only the caller's rows, only before `started_at`, both
  backends (existing `audit_log` contract test extended).
- The archive: contains `.claude/rules/agnes_data.md` and `semantic/<slug>/`
  for the engine, neither for the CLI-bearing providers; a caller with no
  access to a model gets none of its files; a vendored file of the same name
  in an override repo is dropped.
- The template: with the switch on, the engine branch carries the new rule;
  with it off, and for the CLI branch always, the render is byte-identical
  to today.
- The instance fallback: a caller with no history sees only tables they can
  access, ordered by instance usage; no other user's id or query text can
  reach the file.
- Live, before and after, on a dev instance with the real engine: the ten
  questions and the two medians from the acceptance list. A prompt change is
  only proven by running it.

## Risks

| Risk | Mitigation |
|---|---|
| The agent trusts a snapshot that has gone stale within a long conversation | the rule sends it back to `schema`/`catalog` on any failed query; the existing query error hints already name the tool |
| A larger prefix makes every call dearer | the file is capped at 24 000 characters (about 6 000 tokens) against a context already 85 000+; it is cached after the first call; and it removes round trips that each reread the whole context |
| Inlined metric SQL drifts from the registry mid-conversation | rendered at conversation start from the registry itself; notes and variants still come from `metric_get` |
| Leaking a table, column or metric the caller cannot see | built through the same access functions as the tools, never from raw registry rows; tested with a non-admin caller and a policied table |
| The ranking query is slow on a large `audit_log` | `user_id`, `action` and `timestamp` are indexed on Postgres; bounded to 90 days; part of the workspace-fetch measurement in the acceptance list |

## Order of work

0. The switch, off.
1. The render module with its tests.
2. The ranking query, with the instance fallback.
3. Archive wiring for the rule file; measure the workspace fetch.
4. The semantic files in the archive and the template's missing branch.
5. The rule change in the template.
6. Live before/after on a dev instance, then on one production instance
   with the switch on.
7. In a later release, once the numbers hold: on by default.

Steps 1–4 change what the agent has; step 5 changes what it is told. Landing
5 last means the overview can be inspected on a live workspace before any
agent is asked to rely on it.
