# `agnes library` — the unified Library from the CLI

`agnes library` is a façade: it reads and writes the SAME server model the
web `/library` page renders, over `GET/POST/DELETE /api/library*`
(`app.library_model.build_library_model`). It is not a replacement for the
specialist commands — `agnes stack`, `agnes marketplace`, `agnes my-stack`
and `agnes catalog` are unchanged and remain the deeper, kind-specific tools.
Reach for `agnes library` when you want one list across everything (governed
data, documents, memory, recipes, hosted apps, skills, plugins, agent
templates) or when an agent (via the `library_list`/`library_show`/
`library_add`/`library_remove` MCP tools) needs to answer "what can I draw
on" without knowing which of four registries a row lives in.

`build_library_model` is the single derivation behind the `/library` page,
`GET /api/library*` and `agnes library list|show|add|remove|upload`, so a
row's name, owner, sharing and access state cannot disagree between surfaces.
Design: [desktop-web IA parity §5.1–§5.2](superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md).

## `agnes library list`

```
agnes library list [TERM] [--query TEXT] [--tab knowledge|capabilities]
                    [--section KEY] [--filter kind=<k>|not_added|yours|shared]
                    [--sort KEY] [--in-stack] [--limit N] [--cursor TOKEN]
                    [--json]
```

Lists your Library — Knowledge and Capabilities, exactly as the web groups
them, paged with an opaque `--cursor` token (from a previous page's
`next_cursor`; the human output prints the next command to run). The token
is a position inside that exact list, so it must be used with the SAME
flags — which is why the printed continuation repeats them; changing a
filter, the sort or the search term answers `invalid_cursor` rather than
paging a different list — as does a token that has been truncated or
edited, which is never silently treated as "start again".

- `TERM` / `--query` searches server-side over the caller's own rows the way
  the Library page's search box does: every word must appear, in any order, in
  a row's name, description, type, owner, tags or match terms (a data
  package's table names and ids), ignoring case and accents. For a stored file
  listed directly in the Library, use its raw name or the readable name without
  the date, for example `agnes library list "Image uploaded"`.
- `--tab` narrows to `knowledge` or `capabilities`; omit for both.
- `--section` narrows to one section key (e.g. `data_package`, `plugin`,
  `recipe`).
- `--filter` is repeatable: `kind=<k>` (one row kind), `not_added` (rows your
  agents don't use yet), `yours` (rows you own), `shared` (rows shared with
  you) — the same four the web's filter menu offers.
- `--sort` takes the same eight sort keys the web's Library table header
  offers: `recently_added`, `oldest_first`, `name_asc`, `name_desc`,
  `owner_asc`, `owner_desc`, `sharing_asc`, `sharing_desc`. Any other value
  answers a typed `400 invalid_query`.
- `--in-stack` restricts to rows already in what your agents use.
- The search term is POSITIONAL (`agnes library list plugin`); `--query` is
  the same thing in option form, and the positional wins when both are given.
- Library reads are server-only — these rows are grants, stack membership and
  registry state, never something `agnes pull` mirrors locally — so there is
  no `--scope` (see the command-UX playbook's "Server-only reads" table).
- When a page has more rows, the printed continuation command repeats every
  option that shaped it (term, `--tab`, `--section`, each `--filter`,
  `--sort`, `--in-stack`, `--limit`) alongside `--cursor`: the cursor is a
  position inside THAT result set, so running it with the flags dropped
  would page a different list. `agnes chat sessions` prints its
  `--archived`/`--all`/`--limit` the same way.
- `--limit` caps rows per page; omitted, the server picks its own default —
  the CLI never hardcodes that number so a server-side change reaches every
  caller automatically. The server also caps it at 200 (`LIBRARY_MAX_PAGE_SIZE`)
  — a higher value answers the same typed `400 invalid_query`.
- `--json` prints the server body verbatim: `{generated_for, definitions,
  counts, tabs, next_cursor, load_errors}`.

An agent-scoped PAT (`agent_pat`) is refused on every `/api/library*` route
(`401 agent_pat_wrong_surface`) — an agent turn reaches the Library only
through the `library_list`/`library_show`/`library_add`/`library_remove`
MCP tools, which call these routes with the CALLER's own credential, never
the agent's.

A response with a non-empty `load_errors` (one or more backing sections
failed to enumerate) prints a `Warning: ... could not be loaded` line per
entry before the table — the rest of the listing is still genuinely usable,
just possibly short.

## `agnes library show <kind> <item_id>`

```
agnes library show <kind> <item_id> [--json]
```

`kind` is one of `data_package | data_app_table | memory_domain | files | data_app | recipe |
skill | plugin | mcp_source` — the row's own `kind` field from
`agnes library list`. `item_id` is the row's `id`; a plugin's id is
`<marketplace_id>/<plugin_name>` (a literal `/`), every other kind's id has
none.

Prints the row's name, description, owner, sharing and access state, plus
its kind-specific detail fields (a plugin's version and inner skills/agents,
a data package's tables and sync state, a hosted app's URL, and so on).
For a data package (`data_package`) it lists each table by the name the
catalog shows, with its id when the two differ (for example a table made from
an uploaded file) and its sync state. In `--json` that name is each table's `display_name`.
For an app table (`data_app_table`, a table a hosted app declares and fills; the id is its catalog view name `app_<slug>_<table>`) it lists the columns with their types and the detail carries an example `agnes query`; the row is visible only to the app's owner, collaborators and admins, and `add`/`remove` answer `unsupported_kind`.
For a connection (`mcp_source`) it lists every tool by name, marked
`read-only` or `changes data` (with `not allowed for your groups` when an
admin has not allowed writes for you), and says where to sign in when the
connection runs on your own sign-in and you have not signed in yet.
`--json` prints `{row, detail, access}` verbatim — `access.actions` is what
tells you whether `library add`/`library remove` would work on this row, and
why not when they wouldn't.

An unknown `kind`, an unknown `item_id`, and an id you cannot see all answer
the same `not_found` — Library existence is never leaked through a
different error for a hidden row.

`detail` is `null` when the caller is a restricted principal (a live
agent-scoped run reaching the Library through the `library_show` MCP tool):
the kind's detail builder is owner-oriented and would answer on the agent
OWNER's authority, so the detail model is withheld rather than widened. The
row and its access block still answer in full, from the agent's own scope.

## `agnes library add` / `agnes library remove`

```
agnes library add    <kind> <item_id> [--json]
agnes library remove <kind> <item_id> [--json]
```

Add or remove a row from what your agents can use. Both dispatch to the SAME
underlying service the specialist page already uses for that kind (data
packages/memory domains via `agnes stack`'s subscribe/unsubscribe, skills/
plugins via the store or curated marketplace install) —
never a second, independent decision. Both are idempotent: adding an
already-member row, or removing an already-non-member row, succeeds and
returns the row unchanged. Both print the row's freshly re-read,
authoritative state, never an optimistic guess.

An action the row's own `access.actions` does not offer answers a typed
refusal instead of doing nothing silently. The `reason` (also in the
`--json` body) is one of:

| Reason | Meaning |
|---|---|
| `already_member` | (not a refusal — `add` on a row you already use returns it unchanged) |
| `not_member` | (not a refusal — `remove` on a row not in your stack returns it unchanged) |
| `admin_only` | Only an admin can add or remove this row. `remove` on an optional grant to your group answers this reason, with the label `Granted to your group`: you cannot drop it, but it is not required. |
| `required_by_admin` | An admin grant makes this row required; it cannot be dropped by you. Only a required grant answers this reason, with the label `Required by your admin`. |
| `unsupported_kind` | This row's kind does not support the action at all (e.g. `add`/`remove` on a `data_app` or a `data_app_table` — a hosted app and its tables have no membership action — or on an `mcp_source`, which an admin grants and nobody adds; a `recipe` row IS stack-subscribable, and its actual refusals are `already_member`/`admin_only`/`required_by_admin`, never this one). |
| `interactive_session_required` | The calling principal cannot perform this mutation at all — a restricted, non-dict principal (an agent-scoped run) rather than an ordinary session/PAT credential. Never returned to the CLI directly (an agent-scoped run cannot call `agnes library` itself); surfaces to a caller that reaches this route through something other than its own credential. |

A built-in plugin whose feature is switched off is hidden from the Library, so
`agnes library remove plugin <id>` answers `not_found` for it, by design. Take
it out of your stack with `agnes marketplace remove agnes-builtin/<plugin>`
instead (a required plugin answers 409 there and stays). Because `not_found`
also covers a mistyped id, `agnes library remove plugin` prints that command
as a hint on every `not_found`, on its own line, and as `hint` under `--json`.

## `agnes library upload <path>`

```
agnes library upload <path> [--as NAME] [--json]
```

The CLI leg of the web's Library "Add → Upload files" dialog — distinct
from the chat composer's "Attach a file" (`agnes chat upload`), which puts a
file into one conversation's workspace instead of your own searchable
Library. Uploads `path` as a file in your Library, where your agents can
search it and a CSV or Excel file also becomes a table. No new endpoint:
composes `POST /api/collections`
+ `POST /api/collections/{id}/files` (the same calls `agnes collections
create`/`upload` already exercise) and reads the resulting row back through
`agnes library show`, so `--json` prints the exact `{row, detail, access}`
envelope that command does.

The file is streamed from disk into the request rather than read into
memory first, so uploading a large artifact costs no more memory than a
small one.

The Library row's name defaults to the file's own name with its last
extension stripped (`notes.md` → `notes`), matching the web modal's default;
`--as` overrides the name without changing what's actually uploaded. A file
the server rejects (wrong type, over the size cap) still leaves the
collection in place — same as the web — and the command prints the
rejection reason; any OTHER failure of the second call cleans up the
just-created collection best-effort before reporting the error.

## Conversation management — `agnes chat ...`

`agnes chat sessions` and its subcommands manage your conversations from the
terminal — the CLI leg of the web's chat history rail (spec §5.3).

```
agnes chat sessions [--archived] [--all] [--limit N] [--cursor TOKEN] [--json]
agnes chat sessions pin        <chat_id> [--json]
agnes chat sessions unpin      <chat_id> [--json]
agnes chat sessions rename     <chat_id> <title> [--json]
agnes chat sessions model      <chat_id> [<model> | --auto] [--json]
agnes chat sessions archive    <chat_id> [--json]
agnes chat sessions unarchive  <chat_id> [--json]
agnes chat sessions delete     <chat_id> [--permanent] [--yes] [--json]
agnes chat sessions files            <chat_id> [--json]
agnes chat sessions files download   <chat_id> <file_id> [--to PATH] [--force] [--json]
agnes chat transcript          <chat_id> [--json]
agnes chat suggestions         [--json]
```

- Bare `agnes chat sessions` lists your conversations, pinned first then by
  last message. `--json` with none of `--archived`/`--all`/`--limit`/
  `--cursor` keeps the historical bare-array response shape for backward
  compatibility; passing any of them opts into the paged envelope
  `{"sessions": [...], "next_cursor": ...}`. Every row carries `pinned` and
  `archived`.
- `pin`/`unpin`/`rename`/`archive`/`unarchive` act on one conversation.
  `archive` is reversible (`unarchive` undoes it); nothing is deleted.
- `delete` without `--permanent` is the web's soft delete (archives the
  conversation, reversible with `unarchive`). `--permanent` is the web's
  "Delete permanently" — only for an ALREADY-archived conversation,
  irreversible, and asks for confirmation outside `--json` (skip with
  `--yes`). The "already archived" rule is enforced by the
  SERVER (`require_archived=true`, answering a typed `not_archived` refusal),
  not only by the local check that produces the early message — so a
  conversation restored from another client between the two is refused
  rather than erased.
- `files` lists the conversation's workspace files (uploaded and
  generated); `files download` streams one straight to disk (never through
  an in-memory buffer), defaulting the local filename to the file's own
  basename. The download is atomic: it lands beside the
  destination and replaces it only once the whole file arrived, so a failed
  or interrupted `--force` overwrite leaves the existing file untouched.
- `agnes chat transcript` prints the whole thread — never capped at one
  page — in the same markdown layout the web's "Copy transcript" button
  produces (header, per-message headings, tool-call `<details>` blocks).
  `--json` emits `{"messages": [...]}` only, with no title lookup.
- `agnes chat suggestions` prints the chat empty state's "Suggested for
  you" starter prompts, scoped to your own reach — the same list
  `GET /api/chat/suggestions` and the `chat_suggestions` MCP tool serve.

## Account commands — `agnes whoami` / `agnes auth ...`

```
agnes whoami [--json]
agnes auth status [--json]
agnes auth login
agnes auth logout [--json]
```

- `agnes whoami` is a top-level alias of `agnes auth whoami` (same command,
  two names, like `self-upgrade`/`self-update`). It composes your identity
  (account id, name, email, admin/elevation state, credential kind), this
  instance's feature flags, brand and `web_url`, and your onboarding
  journey progress — the same read `GET /api/me` and the `whoami` MCP
  foundation tool answer. `--json`'s body carries `"source": "server"` on
  the normal path, or `"source": "cached_token"` when it falls back to the
  locally-stored token because the server could not be reached (never when
  a reachable server rejects the credential — that is the typed
  `not_signed_in` / `credential_expired` error instead).
- `agnes auth status` is a narrower, never-failing read of whether this
  machine is signed in, as which account, until when — exit code 0 either
  way, including "signed out". Reach for `whoami` when you need the fuller
  identity payload or want a non-zero exit on a rejected credential.
- `agnes auth login` / `agnes auth logout` sign in/out interactively.
  `logout --json` reports `{"signed_out": true, "server_token_revoked":
  <bool>}` — the local token is always cleared first, so an interrupted or
  offline revoke never leaves the machine still signed in locally.

Every command above shares one typed credential-error vocabulary
(`cli/auth_errors.py`): `not_signed_in`, `credential_expired` (re-sign in and
retry; the message names the server's reason, such as a revoked or an expired
token), and `credential_rejected` (a structural refusal — e.g. an agent PAT
used against a surface it cannot reach — whose message is shown verbatim
rather than a generic "expired" claim that re-signing in cannot fix).

## Related commands

- `agnes stack browse|subscribe|unsubscribe` — the specialist view for data
  packages and memory domains, with per-resource sync/download detail
  `agnes library` doesn't surface.
- `agnes marketplace ...` — curated marketplace plugin discovery, install
  and per-plugin detail.
- `agnes my-stack` — your own stack subscriptions view.
- `agnes catalog` — the data/metrics catalog (tables, metrics, glossary) —
  separate from the Library's `definitions` summary, which only counts and
  links to it.

Each specialist command's own `--help` links back to `agnes library` for the
unified view, and `agnes library --help` links back to each of these for the
deeper, kind-specific tools.
