# Server-side approval of admin writes from a chat

Status: design, no product code. Tracker: Linear TEAG-2262 (item 1, the write
half). Builds on draft PR #7803 (`zs/teag-2262-admin-rights-in-chat`), which
adds `person_is_admin`, honest refusal wording, `chat_session_id` on
`mcp.tool_call` rows and admin reads behind the `chat_admin_reads` rollout
switch. Date: 19 November 2026.

## 1. Summary

An admin's own web chat may ask for a change that needs the person's admin
rights. The server, not the sandbox, catches that request, stores it, and shows
the person a card in the conversation with the exact request. It runs the
stored request with the person's admin rights only after the person clicks
**Run it** in their own browser session. A decline, no answer before expiry,
or any mismatch means nothing runs.

The choke point is one ASGI middleware next to `AdminGateClosedMiddleware`.
Every chat path reaches the API there: the `agnes` CLI replayed by the broker,
the `agnes-foundation` tools' REST self-calls, and the data-apps broker. This
holds for the Claude Code and Copilot harnesses alike, because the sandbox
never holds an API credential. It holds broker tickets, and the server mints a
credential for every request. The approved request is replayed in-process
under a single-use credential bound to the request's digest. The chat waits on
the request id and then gets the real response.

Kai engine chats are out of scope. Section 5.9 describes how they could join.

## 2. Background

### 2.1 What a chat can do today

| Path | Credential the API sees | Admin authority today |
|---|---|---|
| `agnes` CLI in the docker sandbox: relay `/agnes-api` → `POST /api/broker/agnes-api` → `broker._replay` (in-process ASGI) | a JWT minted per replay by `broker._mint_identity_jwt`: `scope=chat`, `chat_session_id`, `admin_gate_closed` (except on an admin-route read) | Admin-route GET/HEAD: yes (`chat_broker_admin_reads`). Admin-route writes: refused by the broker before replay (`admin_mutations_require_interactive_auth`). Ordinary routes: gate closed, so no god-mode |
| `agnes-foundation` tools: relay `/agnes-foundation` → `POST /api/broker/agnes-foundation` → `/api/mcp/http/`; each tool calls REST over HTTP (`foundation_tools._self_call_client`) | `sandbox_foundation._mint_mcp_access_token`: `typ=session`, `scope=chat`, `chat_session_id`, `admin_gate_closed`, OAuth client `NATIVE_SANDBOX_BROKER_CLIENT_ID` | None: `require_admin` refuses the claim, admin tools are hidden from `tools/list` |
| Data-app authoring: relay `/data-apps` → `broker.data_apps_broker` → `_replay` | same as the CLI | same as the CLI |
| Copilot harness (`chat.provider: docker`, `chat.harness: copilot`) | same relay, broker and foundation server as above | same as the CLI and tools |
| Kai engine tools (`/api/kai/mcp`) | `scope=mcp-oauth`, **no** `admin_gate_closed` (`run_identity._GATE_CLOSED_BY_TRANSPORT[KAI_ENGINE] = False`) | Full admin, writes included, with no server-side card (out of scope here) |

With `chat_admin_reads` on, PR #7803 lifts the closure for GET/HEAD in the
person's own single-person web chat (`admin_gate.chat_admin_reads_open`,
`is_own_web_chat`). Every write keeps the closure.

### 2.2 Why the in-sandbox card is not enough

The in-chat approval card is raised by the runner's `ApprovalGate`
(`app/chat/runner.py`) from inside the sandbox. For `Bash` it re-runs the
workspace hook (`app/initial_workspace_default/.claude/hooks/pre_tool_use.py`).
The hook allows by default, asks only for a few prefixes such as
`agnes admin grant|group|user`, and cannot see what a script the agent wrote
will send. The relay (`app/chat/relay.py`) serves every process in the sandbox
on loopback and attaches the ticket itself. A `curl` or Python script started
from `Bash` therefore reaches `/agnes-api` and `/agnes-foundation` with no
card. If the server let a chat credential make admin writes, content the agent
reads could drive one: a web page, a CRM note or an email.

The one server-side consent mechanism that exists today,
`app/auth/critical_actions.py` (`grant_person_ok` / `require_person_ok`), does
not fill this gap. The manager grants a turn-scoped permit when the person
approves an in-sandbox card for a critical sharing call. The permit is not
bound to a payload, and any request in that turn may use it.

### 2.3 Three facts that make a server-side hold possible

1. **The sandbox never holds an API credential.** The CLI's identity JWT is
   minted per replay inside the broker. The foundation token is minted by the
   broker and used only by server-side tool code. Every chat request therefore
   enters the API through code the server controls, and through the full
   middleware stack: `_replay` dispatches to `request.app`, and the tools call
   `base_url` over HTTP.
2. **Every such credential carries `admin_gate_closed`, `scope=chat` and
   `chat_session_id`.** `AdminGateClosedMiddleware` already decides the gate
   state from them for every request.
3. **The answers that matter all pass through two functions.**
   `is_user_admin` underlies `require_admin`, `is_admin_session` and the
   inline checks. `elevation_paused` covers the god-mode branch of
   `can_access`. Both consult `admin_gate.is_admin_closed_subject`, so the
   server can tell when the closure flipped an answer about the chat's person.

## 3. Goals and non-goals

Goals:

- An admin write from an eligible chat runs only after the person approves the
  exact request on a card, from their own interactive browser session.
- One mechanism covers the CLI, scripts, the foundation tools, data-app
  authoring, and both docker harnesses.
- No answer means refused. Nothing the chat can do counts as approval.
- Full audit with the chat session as the channel.

Non-goals (v1):

- Kai engine chats (5.9).
- Slack, Teams, channel threads, co-sessions, agent sessions other than the
  person's own unrestricted agent, delegated, action-mode and workflow-step
  sessions. These never become eligible (`is_own_web_chat`).
- Holding reads. The read-then-leak risk from PR #7803 is unchanged; see 5.8.
- Approving from Slack buttons, the person's CLI login, or anywhere outside
  the web app.
- Multipart or other non-JSON request bodies.

## 4. Terms

- **Admin change request**: a write that a chat asked to make with the
  person's admin rights. The server holds it until the person runs it,
  declines it, or it expires. Add this to `GLOSSARY.md` (rule 17) in the
  implementing PR. It is not an "approval", which the glossary reserves for
  other concepts.
- **Hold**: the server's act of storing the request and answering the chat
  with `202` instead of running it.
- **Eligible chat request**: a non-GET/HEAD/OPTIONS request whose bearer is a
  chat credential that carries the closure, for which all of these hold: the
  switches are on, `is_own_web_chat(session, sub)` is true, and
  `person_is_admin(sub)` is true.

## 5. Design

### 5.1 Interception point and the definition of "admin write"

**One choke point:** a new middleware,
`app/middleware/chat_admin_change.py::ChatAdminChangeMiddleware`. It is added
in `app/main.py` immediately before `AdminGateClosedMiddleware`, so it runs
just inside that middleware: the gate state is already set, and
`ViewAsReadOnlyMiddleware` and routing are still ahead. All three chat paths
reach it:

- CLI and scripts: `broker._replay` → `httpx.ASGITransport(request.app)` → the
  full stack.
- Foundation tools: a tool's `_self_call_client` → HTTP to `base_url` → the
  full stack.
- Data apps: `broker.data_apps_broker` → `_replay` → the full stack.

The middleware does nothing (a cheap pass) unless the request is an eligible
chat request (section 4). The eligibility predicate is a sibling of
`chat_admin_reads_open` in `app/auth/admin_gate.py`:

```text
chat_admin_change_eligible(payload, method):
  method not in {GET, HEAD, OPTIONS}
  payload: admin_gate_closed is True, scope == "chat", typ in (None, "session"),
           chat_session_id and sub present
  switch_value("chat_admin_writes") and chat_admin_reads and chat_broker_admin_reads
  use_pg() and secrets_vault.can_store_secrets()
  memoized is_own_web_chat(chat_session_id, sub)      # from PR #7803
  person_is_admin(sub)                                # from PR #7803
```

**What counts as an admin write.** The middleware matches the request to its
route once. Matching reuses the broker's route introspection, moved from
`app/api/broker.py` to a shared `app/auth/admin_routes.py`: `_route_depends_on`,
`_route_requires_admin` and `_route_requires_session_token`. Results are
cached per `(method, route template)`. The route then falls into exactly one
class:

| Class | How it is recognized | What happens |
|---|---|---|
| `never` | The route depends on one of these: `require_session_token`, `refuse_agent_surface_credential` (directly or through `require_admin_not_agent_token`), `require_human_credential`, `require_admin_all_surface`, or any of `SUPER_ADMIN_GATES`. **Or** a `never` rule in the posture table (5.2) matches | Passes through with the closure. The route refuses with #7803's wording plus "This cannot be done from a chat, even with your approval." Audit `chat.admin_change.refuse` (reason `never:<reason>`). No card |
| `hold` (admin route) | `require_admin` (or a super-admin gate, but those are `never`) in the dependant tree, or path under `/api/admin/`, and a `hold` rule matches | Held **before** the handler runs: no side effect, nothing reaches the route |
| `hold_on_admin_refusal` (admin authority inside an ordinary route) | Not an admin route, and a `hold_on_admin_refusal` rule matches (opt-in per route, for example `POST /api/data-apps` for Build apps) | The handler runs with the gate closed. The middleware installs a withheld-admin box (5.1.1). If the response is `403` **and** the box shows the closure flipped an admin answer about `sub`, the response is swallowed and the request is held |
| `pass` | Everything else | Unchanged (today's behavior) |

Admin routes classify fail-closed: an admin write route that matches no rule is
`never` at runtime, and a guard test makes that a CI failure (5.2).

#### 5.1.1 The withheld-admin signal

`app/auth/admin_gate.py` gains a per-request mutable box,
`open_withheld_box()` / `note_withheld(kind, detail)`. It is installed by the
middleware before any inner `BaseHTTPMiddleware` copies the context. This is
the same trap and the same fix as the audit write counter in
`.claude/skills/agnes-conventions/references/audit.md`. The box is noted in
two places:

- `is_user_admin(user_id)`, when `is_admin_closed_subject(user_id)` is what
  made it return `False`.
- `elevation_paused(subject)`, when the closure (not the person's own pause or
  view-as) is what paused god-mode, as reached from `can_access`.

The person is known to be an admin (an eligibility precondition), so a note
means "with the person's admin rights this answer would have been yes". The
box records the kind (`require_admin`, `god_mode:<resource_type>`,
`is_user_admin`) for the card and for audit. The opt-in list for
`hold_on_admin_refusal` exists because the signal is necessary but not
sufficient. `can_access_table` asks `is_user_admin(...) and surface == "all"`,
so a refused query would note the box although an open gate would not change
the outcome: the chat's surface stays `stack`. Holding such a request would
show a card for something that cannot succeed.

#### 5.1.2 Broker change

`broker._replay` refuses admin-route writes today
(`admin_mutations_require_interactive_auth`), before any identity is minted.
With `chat_admin_writes` on and the ticket scope `main`, an admin-route write
is replayed instead, and the change is easy to get wrong:

- The minted JWT for an admin-route write **must keep** `admin_gate_closed`.
  Today `_mint_identity_jwt(..., admin_gate_closed=not is_admin_route)` opens
  the gate for every admin route, which is correct only for reads. The
  expression becomes "closed unless an admin-route GET/HEAD".
- `broker_admin_read_replayed` is logged only for reads. Held writes are
  audited by the middleware.
- The `mcp` and `data_apps` scopes keep refusing admin-route writes (least
  privilege, as today). Routes that need an interactive session keep being
  refused (`interactive_session_required`) before the replay.

The foundation path needs no broker change. Its REST self-calls already carry
the closed claim.

### 5.2 Posture table

A new `src/chat_admin_change_posture.py` sits beside `src/audit_posture.py`.
It holds ordered rules `(methods, path_template_glob, posture, reason,
describe)`, and the first match wins:

- `posture` is one of `hold`, `hold_on_admin_refusal` or `never`.
- `reason` is required for `never`, from a closed vocabulary:
  `accounts`, `secrets`, `instance_config`, `audit_trail`, `authority_graph`,
  `bulk_delete`.
- `describe` is optional. It turns the held request into a plain-language
  sentence with names resolved on the server (5.4).

A whole-surface guard, `tests/test_chat_admin_change_posture.py` (exception 5,
a sweep), checks four things:

1. Every admin-gated mutating route matches exactly one rule, so the table is
   total and a new admin route fails CI until someone classifies it.
2. No `hold*` rule matches a route that has a by-construction `never`
   dependency.
3. Every rule matches at least one live route.
4. Every `hold_on_admin_refusal` route takes a JSON body.

**Never, even with approval (the argument).** The card shows the exact
request, but a person deciding in the flow of a conversation is the weakest
link against a well-crafted injection. These categories either have an
instance-wide, lasting blast radius, or would put a value on the card that the
person cannot check:

- **Authority graph** (grants, group membership, Admin or super-admin
  designation). Most of these are already refused by construction through
  `require_admin_not_agent_token`, and the replay keeps `scope=chat`, so the
  refusal stands after approval. One approved "add X to group Y" from injected
  content can open everything to an outsider, and the admin UI shows the
  context (members, what the group reaches) that a card cannot.
- **Accounts**: create, invite, activate, deactivate or delete people, and
  service accounts. Same reasoning, and the effect outlives the chat.
- **Secrets and credentials**: vault and connection secrets, OAuth clients,
  sign-in and SSO configuration, MCP source credentials. The value would come
  from the model's context, and the card masks it, so the person approves
  something they cannot see.
- **Instance configuration and switches**: `admin config`, switch writes,
  including this feature's own switches. These can point the LLM or data
  traffic at another host or turn guards off.
- **Audit trail**: retention, purge and export settings.
- **Bulk deletes** in v1 (`admin_*_gc`): irreversible, and the card cannot
  show what would be lost.
- Everything that is `never` by construction: token minting, password,
  setup codes, super-admin break-glass, raw-data `require_admin_all_surface`
  routes.

Ownership transfers (agents, artifacts, data apps) are deliberately not on
the `never` list. They are classic admin work, and the card can name the new
owner from the server. Open question 2 asks whether v1 holds them or leaves
them for later.

### 5.3 The pending record

This is new app state, so it is Postgres-only (rule 4). It needs an Alembic
revision (the next free number; 0587 at the time of writing, and the renumber
bot handles conflicts), the repository
`src/repositories/chat_admin_change_requests_pg.py`, and the factory
`chat_admin_change_requests_repo()`. The DuckDB backend has no holds: the
predicate checks `use_pg()`.

Table `chat_admin_change_requests`:

| Column | Notes |
|---|---|
| `id` text PK | uuid4 hex |
| `chat_session_id` text, `user_id` text | the conversation and the person; indexed together |
| `turn_id` text null | the open turn at hold time (`turn_context.read_turn`), used to place the card in the transcript |
| `initiator` text | `command` for a broker replay (the `agnes` CLI or any process in the sandbox), `tool` for a foundation self-call. Derived from the credential, never from a header the sandbox sets: a replay runs under `broker_replay(session_id)`, and a foundation token is registered to `NATIVE_SANDBOX_BROKER_CLIENT_ID` |
| `tool_name` text null | Set by server-side tool code through a header that `_self_call_client` adds from a contextvar set in `install_tool_call_audit`. It is trusted only together with a foundation token, which only server code holds |
| `hold_kind` text | `admin_route` or `admin_authority:<kind>` (from the withheld box) |
| `method`, `path`, `route_template` text | `path` is `scope["path"]`, exactly what routing sees |
| `content_type` text | |
| `request_digest` text | `sha256:` over the canonical JSON of `{method, path, raw_query, content_type, body_sha256}` (the same `digest_of` style as `src/workflows/actions/common.py`) |
| `request_encrypted` bytea | `secrets_vault.encrypt_secret` of `{raw_query, body_b64}`. Nulled at any terminal state |
| `preview` jsonb | the server-rendered card (5.4), secrets masked, bounded |
| `state` text, check | `pending`, `approved`, `executed`, `failed`, `declined`, `expired` |
| `state_reason` text null | e.g. `integrity`, `outcome_unknown`, `no_longer_admin`, `feature_off`, `session_closed` |
| `created_at`, `expires_at` timestamptz | `expires_at = created_at + chat.approval_timeout_seconds` (the existing key, 300 s by default; no new setting) |
| `decided_at`, `decided_by_user_id` | the browser session's user, always equal to `user_id` |
| `execution_jti` text unique null | the one replay credential allowed to run it |
| `execution_started_at`, `executed_at` | `execution_started_at` set atomically when that credential is used |
| `result_status` int, `result_content_type` text, `result_encrypted` bytea | the response, capped at 1 MiB (with a truncation flag) and encrypted. Purged one hour after the terminal state |

The table has a partial unique index on `(chat_session_id, request_digest)
WHERE state = 'pending'`, so an identical repeat returns the existing id
instead of a second card. There are also indexes on `(user_id, state)` and
`(state, expires_at)`.

**State machine.** Every transition is a conditional `UPDATE ... WHERE state =
<from> RETURNING`, as in `agent_settings_changes_repo().transition`:

```text
pending --decide(run, digest ok)--> approved --replay answered--> executed   (any HTTP status)
                                       |------ no answer / integrity / crash ---> failed
pending --decide(decline)--> declined
pending --now > expires_at | session closed | switch off--> expired
```

A request can be used once: only `pending → approved` starts an execution,
and the replay credential is consumed by `execution_started_at IS NULL`. An
`approved` row older than five minutes with no result is reaped to `failed`
with `outcome_unknown`, like `STALE_APPLYING` in
`app/api/agent_settings_changes.py`, and is never retried: admin writes are
not assumed idempotent. Expiry is computed lazily on every read (the
`effective_state` pattern from `src/workflows/approvals.py`). A periodic sweep
in the existing scheduler maintenance pass persists it and purges the
encrypted columns.

**Limits** (constants; no new settings):

- At most three pending requests per conversation and ten per person.
- At most 20 holds per conversation per hour.
- A request whose digest was declined in the last ten minutes is refused
  without a card (`admin_change_recently_declined`).
- After three declines in a conversation, new holds there are refused for 30
  minutes (`admin_change_declined_repeatedly`).
- Request bodies are capped at 64 KiB and must be JSON or empty. Anything else
  is not held, and the chat is told to ask the person to do it in the web app.

### 5.4 The card

**Frames.** A new server frame pair in `app/chat/frames.py`:
`AdminChangeRequestFrame` (`type: "admin_change_request"`, `request_id`,
`digest`, `expires_at`, `preview`, `turn_id`) and `AdminChangeResolvedFrame`
(`state`, `result_status`). Reusing `approval_request` was considered and
rejected. Every manager path for that frame type assumes a runner-side
`ApprovalGate`: `_allow_without_prompt`, approval-level grants, action-mode
admission, `_deliver_local_approval` to the runner's stdin, and the `by_person`
decision over the WebSocket. A server hold must be unreachable from all of
those.

**Delivery.** The process that holds the request may not own the live
session, so it calls `app.chat.inbound.publish_control(chat_id,
"admin_change", extra={"request_id": ...})`. The owning gateway's inbound
consumer loads the record and broadcasts the frame (`ChatManager._broadcast`).
On attach and reconnect, `_replay_pending_approvals_to` also loads the
session's pending records from Postgres. The record, not process memory, is
the source of truth, so a gateway restart loses no card. When nobody has the
conversation open, the hold also sends
`app.notifications.publish_notification(user_id, {kind:
"admin_change_request", url: "/chat?session=<id>"})`. That reaches the
in-app notification inbox and, where configured, the person's notification
channels. It carries only the link, never a button that decides.

**What the person sees** (server-rendered, every string a text node, no text
from the model):

```text
┌ Your chat asks to make an admin change ────────────────────────────┐
│ Create the data app "Churn explorer" (churn-explorer).             │  ← describe(), names resolved on the server
│ This needs your admin rights (Build apps comes from your admin     │  ← from hold_kind
│ role). Nothing changes until you run it. Expires at 14:05.         │
│ Asked by: the chat's data_app_create tool                          │  ← initiator / tool_name
│                                                                    │
│ POST /api/data-apps                                                │
│ ▸ Request body (3 fields, 0 hidden)                                │  ← masked, pretty JSON, wrapped
│ ▸ Technical details: digest sha256:3f9a…, route POST /api/data-apps│
│                                                                    │
│ [ Run it ]   [ Don't run ]                                         │
└────────────────────────────────────────────────────────────────────┘
```

- Without a `describe`, the summary is "Make an admin change:
  `<METHOD> <route summary>`". The facts list method, path, query and body.
- Masking reuses the rules behind `approval_actions.mask_secret_arguments` and
  `src/secret_masking.py`. A credential-named key or query parameter shows as
  "(hidden)", and the count is shown. The digest still covers the real value.
- There is no "allow for this conversation" button. Approval levels
  (`approval_level`) never skip the card. Keyboard quick-approve is off for
  this card (`useQuickCardFocus` does not arm it). Approving takes a click.
- On resolution the card turns into the outcome: "Ran: 201 Created", "Ran:
  refused (409 changed_since)", "You declined", "Expired, nothing changed", or
  "Outcome unknown".
- Web: `web/src/features/chat/AdminChangeCard.tsx` composes
  `QuickApprovalFrame` (without `sessionLabel` or the change field),
  `ApprovalDecisionView` and `CodeBlock`. Resolved cards are placed by
  `turn_id`, because approval cards are not part of the persisted turn buffer
  (`manager._record_approval_on_tool_call`). On load, the web chat reads
  `GET /api/chat/sessions/{id}/admin-changes`.
- Mobile: the same card primitives already render on narrow screens. The body
  sits behind a disclosure with wrapping, and the buttons stack. The decision
  is an ordinary authenticated request from the mobile browser.

**Where and how the person approves.** Only through `POST
/api/chat/admin-changes/{id}/decision` with `{"decision": "run" | "decline",
"digest": "<shown digest>"}`. Never through the WebSocket's
`approval_decision`: that path counts a ticket minted with a personal PAT as
`by_person` (`is_person_credential`). The route requires:

- `require_session_token`: the person's own interactive browser session. A
  chat credential, a PAT, a connector token or any principal gets 403. The
  broker also refuses the route before replay
  (`_route_requires_session_token`), so the chat cannot even reach it.
- The browser user equals `record.user_id`. Otherwise the answer is 404, which
  does not reveal that the record exists.
- A JSON body, so other origins need a CORS preflight, which fails, plus an
  `Origin` equal to the app's public origin. This keeps the separate artifact
  and data-app subdomain origins out.
- Read-only view-as is already blocked for writes by
  `ViewAsReadOnlyMiddleware`.
- `digest` equals `record.request_digest`. Otherwise `409
  admin_change_digest_mismatch` (the `PayloadConflict` pattern from
  `src/workflows/approvals.decide_by_person`).
- For `run`, all of these are rechecked: `person_is_admin` still true,
  `is_own_web_chat` still true, switches still on, not expired.

### 5.5 Execution and what the chat receives

**At hold time** the chat gets `202 Accepted` with the header
`X-Agnes-Admin-Change: <id>` and this body:

```json
{"status": "admin_change_pending", "request_id": "…", "expires_at": "…",
 "wait": "/api/chat/admin-changes/<id>?wait=25",
 "message": "This admin change waits for the person to run or decline it on a card in the chat. Do not retry it or look for another way to make it."}
```

The header, not the status code, is the discriminator: some routes return 202
on their own.

**Waiting.** `GET /api/chat/admin-changes/{id}?wait=N` (N ≤ 25) is a long
poll. It is readable by the same chat credential (same `chat_session_id` and
`sub`) and by the person's browser session, and by nobody else. It wakes on a
coordination message `admin-change:<id>`, the subscribe pattern from
`app/chat/agent_jobs.py`, and falls back to a 1-second Postgres poll.

- While the request is pending, it answers `200 {"state": "pending", ...}`.
- When `executed`, it answers with the stored response: the original status,
  content type and body, plus the header. To the caller, the real result looks
  like the response to the original call.
- When `declined`, it answers `403 {"code": "admin_change_declined", ...}`
  ("The person declined. Do not ask again unless they ask you to.").
- When `expired`, it answers `410 admin_change_expired`. When `failed`, it
  answers `502 admin_change_failed` with the reason.

**Clients** wait transparently and up to a bound:

- `cli/client.py::_request` (the in-sandbox `agnes` CLI) recognizes the header.
  It prints "Waiting for you to run or decline this admin change in the chat
  (expires 14:05)…", long-polls for up to 100 seconds (under the Claude Code
  harness's two-minute default `Bash` timeout), then returns the final
  response to the command. If the request is still pending after that, it
  prints how to keep waiting: `agnes chat admin-change wait <id>`, which is
  new. An older CLI in an older sandbox image just prints the JSON. That is
  honest and harmless.
- `foundation_tools._self_call_client()` gets an httpx transport that does the
  same, for up to 240 seconds. Each poll has its own timeout, so a tool's
  `timeout=30` does not cut the wait short. A new read-only foundation tool,
  `admin_change_wait(request_id)`, lets the model keep waiting after a turn
  boundary or a timeout.
- A script gets the `202` JSON and can poll the `wait` URL through the relay.

**On `run`.** The decision route moves `pending → approved` and sets a fresh
`execution_jti`. It writes `chat.admin_change.approve`, starts the execution
as a tracked background task in that process, and answers `202 {"state":
"approved"}`. The card then shows "Running…" until `admin_change_resolved`
arrives. The execution:

1. Decrypts the request and recomputes the digest. On a mismatch it moves to
   `failed` with `integrity` and runs nothing.
2. Mints the replay credential with `create_access_token(user_id, email,
   expires_delta=60 s, token_id=execution_jti, extra_claims={"scope": "chat",
   "chat_session_id": sid, "admin_change_request": id})`. There is **no**
   `admin_gate_closed`, and the credential is still a chat credential.
3. Replays it in-process with `httpx.ASGITransport(app)` under
   `audit_context.broker_replay(session_id)`, carrying only `Authorization`,
   `Content-Type` and the stored body. The broker replay carries no other
   headers either.
4. In `ChatAdminChangeMiddleware`, a request carrying `admin_change_request`
   is accepted only if all of these hold:
   - the record is `approved`;
   - `execution_jti` equals the token's `jti`;
   - method, path, raw query, content type and body digest equal the record;
   - the conditional `UPDATE ... SET execution_started_at = now() WHERE
     execution_started_at IS NULL` succeeds.

   The middleware then marks `scope["state"]` with the verified id and lets
   the request through with the gate open. `resolve_token_to_user` refuses
   (401) any token carrying `admin_change_request` without that mark, so the
   credential is useless anywhere else, including a second use.
5. Stores status, content type and body (capped and encrypted), moves to
   `executed` (any status) or `failed` (an exception, or no response within
   120 seconds), writes `chat.admin_change.run`, publishes `admin-change:<id>`,
   and publishes control `admin_change` so the card updates.

The replay keeps `scope=chat`, so it faces every check the original faced
except the admin closure:

- `_refuse_sandbox` and `require_human_credential` still refuse.
- `refuse_agent_surface_credential` still refuses.
- The data surface stays `stack`, so there is no unfiltered-data bypass.
- `critical_actions.require_person_ok` should accept a verified admin change
  replay as the person's OK for that one request, because the server-held
  approval is strictly stronger than the turn-scoped permit.

**Execution after the turn ended** is allowed and intended. Running happens on
the server, so an approval given after the CLI or tool stopped waiting still
runs exactly what the card showed. The chat reads the result later with
`admin_change_wait` or `agnes chat admin-change wait`. Open question 3 asks
about the expiry window.

**Idempotency.** An identical pending request is deduplicated. After
execution, a repeated request is a new intent and gets a new card. If an
identical request ran in this conversation in the last ten minutes, the card
warns "An identical change ran at 14:03". The chat's own retries (for example
after a network error) therefore cannot run a change twice without a second
click.

### 5.6 Tool listing and the in-sandbox card

- `tools_generator._foundation_hidden` / `install_passthrough`: when
  `chat_admin_writes` makes the session eligible, the admin write tools are
  listed too, where #7803 hides them under reads-only. Their descriptions gain
  one sentence: "In a chat this waits for the person to run it on a card."
- Before adding them, sweep `ADMIN_TOOL_NAMES` write tools for admin decisions
  made in-process inside the MCP request rather than in a REST self-call. Such
  a decision would end as a tool error, never a hold. Every admin write tool
  inspected so far is a thin REST wrapper (`admin_register_table`,
  `semantic_source_add`, `admin_agents_transfer`, `admin_job_enqueue`). Any
  exception stays unlisted.
- **No double card for tools.** A foundation admin write tool is not
  read-only, so the runner's `ApprovalGate` would ask first, and the server
  card would follow. In an eligible session, `ChatManager._allow_without_prompt`
  allows the in-sandbox card for `mcp__agnes-foundation__<admin write tool>`
  without prompting, and writes `chat.approval_auto_allowed` with `grant_key
  server_held_admin_change`. The server card is the one that binds. For
  `Bash`, the workspace hook asks only for `agnes admin grant|group|user`,
  which are `never` routes, so no double card arises.

### 5.7 Exclusions

- `is_own_web_chat` (PR #7803) is the only eligibility rule. It excludes
  co-sessions, channel threads, delegated sessions (`delegated_from`,
  `delegation_depth`), action-mode and workflow-step sessions, any surface but
  `web`, sessions whose user is not the token's subject or is inactive, and
  agents other than the person's own all-`'all'` agent. Those sessions never
  carry a plain identity token or the eligibility, so they keep today's 403.
- A Copilot background run that acts in the same web session is eligible like
  any other request of that session. Its holds wait for the person within the
  expiry.
- A non-admin is unaffected: `person_is_admin` is false, so nothing is held.

### 5.8 Safety

| Threat | Containment |
|---|---|
| Injected content drives an admin write from a script | Every chat request enters through the middleware, whatever process sent it. Only a browser click runs it |
| The card misdescribes the change | The card is rendered on the server from the held bytes, and names are resolved on the server. No model text appears on it |
| TOCTOU between what was shown and what runs | The decision echoes the digest. Execution recomputes the digest from the stored bytes and runs those bytes, not a re-submission |
| Replay of an approval | One `execution_jti`, consumed atomically, with a 60-second TTL. The resolver refuses the claim without the middleware's mark |
| The chat approves its own request | The decision route needs `require_session_token`. The broker refuses it before replay. Foundation and replay credentials are chat credentials. The WebSocket decision path is not used |
| Card flooding and approval fatigue | Per-conversation and per-person caps, a decline cooldown, dedupe of identical requests, no "allow for this conversation", a short expiry |
| High blast radius | The `never` table and the by-construction refusals (5.2) |
| Stale approval | Expiry; recheck of admin status, eligibility and switches at decision time; the switch is read live |
| Secrets at rest | Request and result encrypted with the vault key, purged at the terminal state or within an hour; previews masked; audit rows carry identifiers and digests only |

**Audit** (new `src/audit_events.py` actions, `domain.object.verb`):

- `chat.admin_change.request`: client kind `broker`. Params: `session_id`,
  `request_id`, `method`, `route`, `digest`, `initiator`, `tool`, `hold_kind`.
- `chat.admin_change.refuse`: client kind `broker`. Params: `session_id`,
  `route`, `reason` (`never:*`, `rate_limited`, `declined_recently`,
  `body_not_holdable`, `no_vault_key`).
- `chat.admin_change.approve` and `chat.admin_change.decline`: client kind
  `web`, written by the decision route.
- `chat.admin_change.expire`: system.
- `chat.admin_change.run`: client kind `broker`, result success or failure.
  Params: `status`, `request_id`, `session_id`.

The route the replay reaches writes its own domain row with `client_kind`
`broker`, `params.broker_session_id`, and a new
`params.admin_change_request_id`, through
`apply_broker_replay_attribution`, which reads a second contextvar. A hold
writes its own row, so `AuditFallbackMiddleware` stays silent for the held
request. `src/audit_posture.py` declares the new routes:

- The decision route is `POSTURE` and writes its own row.
- The wait/read route is `READ_SELF_AUDITING` and writes
  `chat.admin_change.read` once, when it first delivers a terminal result.
- The session list is `exempt:self`.

**Residual risks** (stated plainly):

- **Read-then-leak is unchanged.** Admin reads are not held, so injected
  content can still make the chat read admin data and write it somewhere
  ordinary (#7803's risk list).
- **The approval is only as strong as the browser origin.** With
  `data_apps.allow_same_origin` on, app JavaScript runs in the viewer's
  session on the main origin and could call the decision route, or any admin
  route, directly. That is an existing exposure of that setting, which the
  docs already scope to "every app author is trusted with every viewer's
  session". The decision route cannot be stronger than the session. Open
  question 5.
- **A person may approve an injected change.** This design makes the change
  exact, visible and single, and it keeps the riskiest categories off the
  card. It cannot make the person read it.
- **A first run of an opt-in ordinary route may have side effects.** Under
  `hold_on_admin_refusal` the route runs once with the gate closed. A handler
  that writes before its access check would leave a partial write, as it
  already does for any non-admin today. The opt-in list is where to check
  that.

### 5.9 Kai later

Kai tool tokens carry no closure today (`_GATE_CLOSED_BY_TRANSPORT[KAI_ENGINE]
= False`), so a Kai chat makes admin writes with no card at all. To join:

1. Set the transport to closed, and mint Kai's MCP token with `scope=chat`,
   `chat_session_id` and the claim. That is a behavior change for Kai users and
   needs its own rollout switch.
2. Accept Kai's surface in `is_own_web_chat`.
3. Teach `kai_engine_provider` to pass the server frames
   `admin_change_request` and `admin_change_resolved` through to the browser.

The hold point, record, card route, execution and audit stay unchanged,
because Kai's tools also reach the API through REST self-calls.

## 6. Rollout

- **Switch** in `app/switches.py`:

  ```text
  Switch(name="chat_admin_writes", purpose="rollout", default=False,
  issue=<the implementing PR or issue number>, introduced=<merge date>,
  config_keys=("features", "chat_admin_writes"), env_var="", kind="bool",
  effect="live", category="product", editable=True)
  ```

  It is read on every request: by the middleware, the decision route and the
  execution. It **requires `chat_admin_reads`** (which requires
  `chat_broker_admin_reads`). Reads before writes is one ladder: a chat that
  cannot read admin state should not be asked to change it, and every
  combination doubles the cases to verify. Turning it off stops new holds at
  once, refuses pending decisions (`feature_off`), refuses executions that
  have not started, and lets pending requests expire. Add it to the server
  settings layout and keep it out of the remote sweep, as #7803 did for
  `chat_admin_reads`.
- **No new settings or environment variables** (rule 5). Expiry reuses
  `chat.approval_timeout_seconds`, and the limits are constants.
- **Docs**, in the same PR:
  - A new ADR, `docs/adr/0019-server-held-admin-changes-from-chat.md` (the
    next free number), and an amended consequence in ADR 0012.
  - `docs/RBAC.md#admin-rights-in-a-chat`: the write half, the classes and the
    `never` categories.
  - `docs/cloud-chat.md` → *Security model* → *Approval gate*: server holds
    are not the runner's gate. Also the broker paragraph: admin writes on the
    `main` ticket are held, not refused, with the switch on.
  - `docs/feature-flags.md`: a new row, and amend the `chat_broker_admin_reads`
    row's "Admin MUTATIONS are always refused".
  - `docs/api-reference.md`: three routes.
  - `docs/agents.md`: one line saying agent sessions are never eligible.
  - The analyst prompt template rows, if the tool descriptions prove
    insufficient.
  - No C4 change: no new process, datastore or outside system.
- **User docs:** `app/user_docs/admin-access.md` (admin changes from your
  chat: what the card shows, what is never possible, expiry), and the chat
  page that explains cards.
- **Glossary:** "Admin change request" (section 4).
- **Changelog:** `changelog.d/teag-2262-chat-admin-writes.md` under "Added",
  naming the switch.
- **Surfaces:** the routes need entries in `tests/snapshots/openapi.json`
  (regenerated) and in the triple-surface test. The decision route is
  `_EXEMPT` with the reason "browser-only by design". The wait route maps to
  `agnes chat admin-change wait` and `admin_change_wait`.

## 7. Approaches considered

**A. Hold and replay the exact request on the server (recommended).** This is
the design above.

- Pros:
  - The server holds the write, as decided.
  - One choke point covers every chat path and harness without changing what
    any client sends.
  - What runs is byte-for-byte what the card showed.
  - An approval given after the client stopped waiting still runs.
  - The result can be shown on the card.
- Cons:
  - Request bodies are stored (encrypted and short-lived).
  - An in-process replay path and a reaper for crashes.
  - Clients must learn to wait (one place each in the CLI and the tool
    transport).

**B. A typed admin-action catalogue.** Each admin change is a typed kind with
a parameter schema, a preview and an executor, proposed through one endpoint,
like `agent_settings_changes`.

- Pros:
  - The best previews, with names, before and after, and undo.
  - An allowlist by construction.
  - No arbitrary bytes stored.
- Cons:
  - It duplicates hundreds of admin routes' validation and behavior, and every
    new admin feature must add a kind (rule 8 drift).
  - `agnes admin ...` commands and existing tools do not work unchanged.
  - Admin authority inside ordinary routes (Build apps) needs a kind per case.
- Taken from it: the optional per-rule `describe`, for previews only, never
  for execution.

**C. A step-up grant minted on approval, with re-submission.** The server
answers `428 approval_required`, stores only the digest and preview, and on
approval mints a single-use grant bound to the session and digest. The client
re-sends the identical request with the grant.

- Pros:
  - No body at rest.
  - The response streams naturally to the caller.
- Cons:
  - The chat must still be alive and waiting, so an approval after a timeout
    or turn end is wasted.
  - Every client (CLI, tool transport, scripts) must keep and re-send
    identical bytes.
  - The server holds the decision, not the write.
- Taken from it: the digest echo on the decision, and the single-use
  credential bound to the digest, which A uses for its own replay.

Also rejected:

- **D. Reuse the turn-scoped person-OK permit** (`critical_actions`). It is
  not bound to a payload, and anything in the turn can spend it.
- **E. Enforce at the relay.** The relay runs in the sandbox, which the agent
  controls.
- **#7803's option 2** (a god-mode carve-out for whole-feature grants such as
  Build apps). This is still a valid interim if A slips, but it covers no
  admin-route writes and has no card.

## 8. Test plan

This follows CONTRIBUTING's "Tests are the exception": basic coverage, then
only the named exceptions. Extend `tests/test_native_foundation_mcp.py` and
`tests/test_broker_routes.py` rather than adding files where possible. The PR
names the exception for each test.

Basic coverage (new feature):

1. **Main use case, CLI path:** an admin's own web chat, switches on, a
   broker `agnes-api` replay of an admin-route POST classified `hold`. Expect
   `202` with the header, a record, and an `admin_change_request` frame. A
   browser session then decides `run` with the digest. Expect the wait route
   to return the real status and body, and the route's audit row to carry
   `broker_session_id` and `admin_change_request_id`.
2. **Same through the foundation tool path** (live foundation stack): proves
   both paths converge on one hold.
3. **Admin authority in an ordinary route:** `POST /api/data-apps` by an admin
   without the Build apps grant gives `202`, then `201` after `run`. A person
   who holds the grant gets `201` at once, with no record.
4. **Boundary:** an expired request refuses the decision with `410` and runs
   nothing.

Security and adversarial properties (exception 2):

5. The decision route refuses the chat's replay credential, a foundation
   token, a PAT and another person's browser session. Refusals are
   403/403/403/404.
6. A digest mismatch gives `409` and nothing runs. A replay credential reused,
   or used with a changed body or query, is refused. A token carrying
   `admin_change_request` is refused by the resolver outside the verified
   request.
7. Not eligible means today's 403 and no record: switch off, a non-admin, a
   co-session, an agent session, and a grant or group-membership route
   (by-construction `never`).

Concurrency and atomicity (exception 3):

8. Two concurrent `run` decisions run the request once.

Guard (exception 5):

9. `tests/test_chat_admin_change_posture.py`: the posture table is total over
   admin-gated mutating routes, never holds a by-construction `never` route,
   and has no dead rules.

The migration's round trip is covered by the existing migration and schema
tests. Web: no new test unless the card's decision call needs one; no copy or
markup assertions. Live proof with `verify-agnes-app` in a real docker chat on
both harnesses, without new tests:

- an `agnes admin register-table` through the CLI;
- a `curl` from `Bash` to the relay (it gets a card, not a write);
- `data_app_create` as an admin without the grant;
- decline and expiry;
- a phone-width browser.

## 9. Task breakdown

Sizes: S is up to half a day, M one to two days, L three to four days. Tasks
1–3 come first; 4–10 parallelize over disjoint files.

| # | Task | Files | Size | Per-task review |
|---|---|---|---|---|
| 1 | Shared route classifier and posture table with the guard | `app/auth/admin_routes.py`, `src/chat_admin_change_posture.py`, `app/api/broker.py` (import only), test 9 | M | yes (authority) |
| 2 | Migration and repository (states, conditional transitions, encryption, limits queries) | `migrations/versions/0587_*`, `src/repositories/chat_admin_change_requests_pg.py`, factory | M | yes (migration) |
| 3 | Withheld-admin box | `app/auth/admin_gate.py`, `app/auth/access.py`, `app/auth/elevation.py` | S | yes |
| 4 | Middleware: eligibility, hold, conversion, replay-credential verification; resolver refusal of an unverified claim | `app/middleware/chat_admin_change.py`, `app/main.py`, `app/auth/pat_resolver.py` | L | yes |
| 5 | Broker: replay admin-route writes on `main` closed when the switch is on | `app/api/broker.py` | S | yes |
| 6 | Decide and execute service: in-process replay, reaper, expiry sweep, notifications, coordination wake | `app/chat/admin_change_requests.py`, scheduler maintenance hook | L | yes |
| 7 | API routes, audit catalog and posture, OpenAPI, API reference | `app/api/chat_admin_changes.py`, `src/audit_events.py`, `src/audit_posture.py`, `docs/api-reference.md` | M | yes |
| 8 | Manager frames: control delivery, replay on attach, auto-allow of the in-sandbox tool card | `app/chat/frames.py`, `app/chat/manager.py`, `app/chat/inbound.py` | M | yes |
| 9 | Web card and session list | `web/src/features/chat/AdminChangeCard.tsx`, API hook | M | final review |
| 10 | Clients: CLI wait plus `agnes chat admin-change wait`; tool transport plus `admin_change_wait`; listing admin write tools | `cli/client.py`, `cli/commands/…`, `app/api/mcp/foundation_tools.py`, `app/api/mcp/tools_generator.py` | M | final review |
| 11 | Switch, ADR, RBAC, cloud-chat, feature-flags, user docs, glossary, changelog | as listed in 6 | M | final review |
| 12 | Tests 1–8 and the live verification | as listed in 8 | M | — |

Roughly two weeks for one developer, or about one week with tasks 4–10 in
parallel after 1–3.

## 10. Decisions by the owner (Zdeněk Šrotýř, 19 Nov 2026)

The design is approved for building. The open questions were answered as
follows, and they bind the build:

1. **The `never` list is confirmed in full.** The authority graph, accounts,
   secrets and sign-in, instance configuration and switches (this feature's
   own included), the audit trail, bulk deletes, and everything `never` by
   construction stay impossible from a chat, even with approval.
2. **Scope of v1:** hold every other admin-route write. Ownership transfers
   come later, not in v1, so they are `never` in v1 with a note to revisit.
3. **Expiry:** the existing five minutes (`chat.approval_timeout_seconds`).
4. **Outside-content warning:** yes, in v1. The card shows "This chat read
   content from outside Agnes in this turn" when the turn used web fetch,
   search, a connector or a mailbox tool.
5. **Same-origin data apps:** `chat_admin_writes` refuses to turn on while
   `data_apps.allow_same_origin` is on. The setting change answers with a
   plain reason, and a request held while both are on is refused.

Kai engine chats stay out of scope ("Kai zatím neřešíme").
