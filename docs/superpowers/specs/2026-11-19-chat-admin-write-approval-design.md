# Admin rights in a chat: delegation with server-side approval

Status: design, no product code. Tracker: Linear TEAG-2262 (item 1, the write
half). Builds on draft PR #7803 (`zs/teag-2262-admin-rights-in-chat`), which
adds `person_is_admin`, honest refusal wording, `chat_session_id` on
`mcp.tool_call` rows and admin reads behind the `chat_admin_reads` rollout
switch.

History. The first version of this design (19 November 2026) held every admin
write for the person's approval and kept a long list of things a chat could
never do. The owner read the planning follow-ups the same day and asked for a
rework: "we want security, but the admin must be able to delegate to an agent,
not just approve everything." His standing principle applies: operating Agnes
through your own AI agent is the core value, and restrictions on the agent
channel must be configurable, not hard-coded. This version is that rework. It
keeps the server-side mechanics of the first version for the cases that still
ask a person. The owner's answers to the rework's open questions, also from
19 November, are folded in, and all of them are listed in section 10.

## 1. Summary

An admin's chat acts with a **delegated** share of the admin's rights. Every
admin write the chat makes falls into one **category**, and each category
has a **policy**:

- `allow`: it runs at once, is audited with the chat session as the channel,
  and shows up in the conversation and in the person's notifications.
- `ask`: the server holds it and runs it only after the person clicks **Run
  it** on a server-rendered card, from their own browser session.
- `deny`: it is refused with a plain reason.

An admin configures the policy per category for the instance. These are live
`instance.yaml` settings with defaults:

- Routine, reversible work defaults to `allow`: data apps (including Build
  apps), table and registry metadata, jobs that only add or refresh,
  knowledge, semantic.
- Sensitive work defaults to `ask`: the authority graph, accounts, secrets and
  sign-in, instance configuration and switches, the audit trail, deletes and
  purges, ownership transfers, admin authority over other people's content.

A small **fixed deny core** that no policy can open sits below the categories:

- break-glass super-admin authority;
- routes that mint durable credentials;
- actions already reserved for a person (approving things, money);
- anything that would let a chat widen its own delegation or this feature's
  settings.

Outside content is handled by **where it came from**. Sources an admin marks
**trusted** do not taint: Agnes's own data and tools, the organization's own
connectors, and email from the organization's own domains. Reading
**untrusted** content taints the conversation: the public web, mail from
other domains, and anything not classified. From then on every `allow`
becomes `ask`, until the person clicks **I have checked the content** in
their own browser.

Independently, a **value check** sends a request to the card when it uses a
value that first appeared in untrusted content: an email address, a host, an
identifier.

In v2 an admin can also **delegate** categories to a specific agent they own,
optionally for a limited time, and narrow their own chat's share. The
instance policy is the ceiling, and a delegation can only match or narrow it.

Enforcement is on the server, at one choke point that every docker chat path
reaches: the `agnes` CLI through the broker, the `agnes-foundation` tools'
REST self-calls, and data-app authoring, on the Claude Code and Copilot
harnesses alike. The agent's own guardrails decide nothing. Kai engine chats
are out of scope (5.12).

**v1** contains:

- categories, and the configurable policy with defaults;
- the fixed deny core and the `ask` floor;
- trusted-source taint, the value check, and clearing it;
- `allow` with its visible trace;
- `ask` through the server card.

**v2** adds:

- agent and time-bound delegations;
- narrowing one's own chat;
- undo;
- unattended `ask`.

## 2. Background

### 2.1 What a chat can do today

| Path | Credential the API sees | Admin authority today |
|---|---|---|
| `agnes` CLI in the docker sandbox: relay `/agnes-api` → `POST /api/broker/agnes-api` → `broker._replay` (in-process ASGI) | a JWT minted per replay by `broker._mint_identity_jwt`: `scope=chat`, `chat_session_id`, `admin_gate_closed` (except on an admin-route read) | Admin-route GET/HEAD: yes (`chat_broker_admin_reads`). Admin-route writes: refused before replay (`admin_mutations_require_interactive_auth`). Ordinary routes: gate closed, so no god-mode |
| `agnes-foundation` tools: relay `/agnes-foundation` → `POST /api/broker/agnes-foundation` → `/api/mcp/http/`; each tool calls REST over HTTP (`foundation_tools._self_call_client`) | `sandbox_foundation._mint_mcp_access_token`: `typ=session`, `scope=chat`, `chat_session_id`, `admin_gate_closed`, OAuth client `NATIVE_SANDBOX_BROKER_CLIENT_ID` | None: `require_admin` refuses the claim, admin tools are hidden from `tools/list` |
| Data-app authoring: relay `/data-apps` → `broker.data_apps_broker` → `_replay` | same as the CLI | same as the CLI |
| Copilot harness (`chat.provider: docker`, `chat.harness: copilot`) | same relay, broker and foundation server | same as the CLI and tools |
| Agent sessions (scoped or shared agents), co-sessions, channel threads | `agent_session`, `co_session`, `channel_session` JWTs: no identity, a live intersection | Never |
| Kai engine tools (`/api/kai/mcp`) | `scope=mcp-oauth`, **no** `admin_gate_closed` (`run_identity._GATE_CLOSED_BY_TRANSPORT[KAI_ENGINE] = False`) | Full admin, writes included, with no card (out of scope) |

With `chat_admin_reads` on, PR #7803 lifts the closure for GET/HEAD in the
person's own single-person web chat (`admin_gate.chat_admin_reads_open`,
`is_own_web_chat`). Every write keeps the closure.

### 2.2 Why enforcement must be on the server

The in-chat approval card is raised by the runner's `ApprovalGate`
(`app/chat/runner.py`) inside the sandbox. For `Bash` it re-runs the
workspace hook (`app/initial_workspace_default/.claude/hooks/pre_tool_use.py`).
The hook allows by default, asks for only a few prefixes, and cannot see what
a script the agent wrote will send. The relay (`app/chat/relay.py`) serves
every process in the sandbox on loopback and attaches the ticket itself. A
script started from `Bash` therefore reaches `/agnes-api` and
`/agnes-foundation` without any card. Whatever the server lets a chat
credential do, content the agent reads (a web page, a CRM note, an email) can
make it do.

`app/auth/critical_actions.py` (`grant_person_ok` / `require_person_ok`) is
the only server-side consent mechanism today. It is a turn-scoped permit for
critical sharing, granted when the person approves an in-sandbox card. It is
not bound to a payload.

### 2.3 Why "approve everything" is not the answer

Holding every admin write for a click keeps the chat safe but makes it a
form-filler. The person has to read and click a card for every routine step
of work they asked for. That is approval fatigue, and it trains people to
click without reading, which is the opposite of safe. It also cannot serve an
agent that works while the person is away. The established pattern is to
delegate a scoped share of authority, ask a human only for the high-risk part,
and enforce all of it on the server (section 7).

### 2.4 Three facts that make server-side enforcement possible

1. **The sandbox never holds an API credential.** The CLI's identity JWT is
   minted per replay inside the broker. The foundation token is minted by the
   broker and used only by server-side tool code. Every chat request
   therefore enters the API through code the server controls, and through the
   full middleware stack: `_replay` dispatches to `request.app`, and the tools
   call `base_url` over HTTP.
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

- An admin can delegate admin work to their chat and, in v2, to an agent they
  own, by category, with `allow`, `ask` or `deny`, configurable and not
  hard-coded.
- Routine admin work runs without a card, and every such change is visible to
  the person afterwards.
- High-risk work asks the person on a server-rendered card, decided only from
  their own browser session, bound to the exact request.
- A small fixed core stays closed whatever the configuration, so a chat can
  never widen its own delegation.
- Untrusted content read by the conversation turns `allow` into `ask` until
  the person says they have checked it. A value taken from untrusted content
  always goes to the card. Trusted sources of the organization do not get in
  the way.
- One mechanism covers the CLI, scripts, the foundation tools, data-app
  authoring, and both docker harnesses. The agent's own guardrails are not
  part of enforcement.
- Full audit with the chat session (and, in v2, the agent) as the channel.

Non-goals:

- Kai engine chats (5.12).
- In v1, any session other than the admin's own single-person web chat
  (`is_own_web_chat`). Agent sessions join only through v2 delegations.
  Co-sessions, channel threads, Slack/Teams conversations driven by other
  people, and delegated child sessions never do.
- Holding reads. The read-then-leak risk from PR #7803 is unchanged (5.11).
- Approving from Slack buttons, the person's CLI login, or anywhere outside
  the web app.

## 4. Terms

These go into `GLOSSARY.md` in the implementing PR (rule 17).

- **Admin change**: a write a chat makes with its person's delegated admin
  rights. It is either run at once (`allow`), or held until the person runs
  it, declines it, or it expires (`ask`).
- **Admin change category**: the kind of admin work a write belongs to, such
  as `data_apps` or `authority_graph`. It is the unit an admin delegates.
- **Chat admin policy**: the instance's `allow` / `ask` / `deny` per category.
  It is the ceiling for every delegation.
- **Delegation** (v2): what one admin gives one target, either their own chat
  or one agent they own. It is per category, optionally time-bound, and never
  above the policy.
- **Trusted source**: a source whose content does not taint a conversation.
  Agnes's own data and tools always count. The connectors, email domains and
  web prefixes an admin lists in `chat_admin_trust` count as well.
- **Untrusted content**: content from any other source, including anything
  not classified. Reading it **taints** the conversation.
- **Outside value**: an email address, host or identifier that first appeared
  in untrusted content the conversation read.

## 5. Design

### 5.1 Interception point

**One choke point:** a new middleware,
`app/middleware/chat_admin_change.py::ChatAdminChangeMiddleware`. It is added
in `app/main.py` immediately before `AdminGateClosedMiddleware`, so it runs
just inside it: the gate state is already set, and `ViewAsReadOnlyMiddleware`
and routing are still ahead. All chat paths reach it:

- CLI and scripts: `broker._replay` → `httpx.ASGITransport(request.app)` → the
  full stack.
- Foundation tools: `_self_call_client` → HTTP to `base_url` → the full stack.
- Data apps: `broker.data_apps_broker` → `_replay` → the full stack.

The middleware passes cheaply unless the request is an **eligible chat
request**:

```text
chat_admin_change_eligible(payload, method):
  method not in {GET, HEAD, OPTIONS}
  payload: admin_gate_closed is True, scope == "chat", typ in (None, "session"),
           chat_session_id and sub present                  # v2 adds agent_session (5.6)
  switch_value("chat_admin_writes") and chat_admin_reads and chat_broker_admin_reads
  not data_apps.allow_same_origin
  use_pg() and secrets_vault.can_store_secrets()
  memoized is_own_web_chat(chat_session_id, sub)             # from PR #7803; v2: or a live delegation
  person_is_admin(sub)                                       # from PR #7803
```

The middleware matches the request to its route once, reusing the broker's
route introspection. That introspection moves from `app/api/broker.py` to a
shared `app/auth/admin_routes.py`: `_route_depends_on`,
`_route_requires_admin`, `_route_requires_session_token`. Results are cached
per `(method, route template)`. The classifier (5.2) then returns one of:

- **`fixed_deny(reason)`**: pass through with the closure. The route refuses,
  and the message says this cannot be done from a chat whatever the settings.
- **`admin(category)`**: an admin route (`require_admin` in the dependant
  tree, or a path under `/api/admin/`). The policy decides before the handler
  runs.
- **`admin_on_refusal(category)`**: an ordinary route that admin authority
  can unlock (for example `POST /api/data-apps` when Build apps comes only
  from the admin role). It is opt-in per route. The handler first runs with
  the gate closed, under a withheld-admin box (5.1.1). Only if the response
  is `403` **and** the box shows the closure flipped an admin answer about
  `sub` does the policy decide. The buffered request is then retried with
  admin rights (`allow`) or held (`ask`).
- **`pass`**: anything else. Unchanged.

#### 5.1.1 The withheld-admin signal

`app/auth/admin_gate.py` gains a per-request mutable box,
`open_withheld_box()` / `note_withheld(kind, detail)`. It is installed by the
middleware before any inner `BaseHTTPMiddleware` copies the context: the same
trap, and the same fix, as the audit write counter. The box is noted in two
places:

- `is_user_admin(user_id)`, when `is_admin_closed_subject(user_id)` is what
  made it return `False`.
- `elevation_paused(subject)`, when the closure, not the person's own pause or
  view-as, paused god-mode in `can_access`.

The person is an admin (an eligibility precondition), so a note means "with
admin rights this would have been yes". The signal is necessary but not
sufficient. For example, `can_access_table` asks `is_user_admin(...) and
surface == "all"`, and the chat's surface stays `stack` either way. That is
why ordinary routes are opt-in.

#### 5.1.2 Broker change

`broker._replay` refuses admin-route writes before minting any identity
(`admin_mutations_require_interactive_auth`). With `chat_admin_writes` on and
the ticket scope `main`, an admin-route write is replayed instead:

- The minted JWT for an admin-route write **must keep** `admin_gate_closed`.
  Today `_mint_identity_jwt(..., admin_gate_closed=not is_admin_route)` opens
  the gate for every admin route, which is safe only because writes never get
  there. The expression becomes "closed unless an admin-route GET/HEAD".
- `broker_admin_read_replayed` is logged for reads only.
- The `mcp` and `data_apps` scopes keep refusing admin-route writes, as
  today. Routes needing an interactive session stay refused before the
  replay.

### 5.2 Categories, defaults and the fixed core

`src/chat_admin_categories.py` sits beside `src/audit_posture.py`. It holds:

- the closed category set with each category's default policy;
- ordered route rules `(methods, path_template_glob, category |
  classify_fn)`, where `classify_fn` reads the JSON body for routes whose
  category depends on it (jobs, server configuration);
- the `admin_on_refusal` opt-in list;
- optional per-route `describe` (the card's plain sentence) and, in v2,
  `undo` (5.8).

**Category table (defaults):**

| Category | Covers | Default |
|---|---|---|
| `data_apps` | create, update, deploy, restart, configure (non-secret) data apps, including creating one when Build apps comes only from the admin role | `allow` |
| `tables` | register a table, update table and registry metadata, sync one table; no deletes | `allow` |
| `jobs_routine` | job kinds that only add or refresh: data refresh, marketplace sync, session collection, issue-tracker refresh, packaging and analysis runs | `allow` |
| `knowledge` | knowledge digests, curated knowledge and memory admin edits, store lint dismissals, issue triage | `allow` |
| `semantic` | semantic sources, dataset links, coverage tags, check mutes, feedback resolution | `allow` |
| `other_peoples_content` | admin authority over another person's artifacts, apps, agents or conversations (god-mode in ordinary routes) | `ask` |
| `ownership_transfers` | move an agent, artifact or data app to another person | `ask` |
| `authority_graph` | grants, group membership, Admin designation | `ask` |
| `accounts` | create, invite, activate, deactivate or delete people; service accounts | `ask` |
| `secrets_and_sign_in` | vault, connection and MCP source secrets, OAuth clients, sign-in and SSO configuration | `ask` |
| `instance_config` | server configuration and switches, except the protected keys in the fixed core | `ask` |
| `audit_trail` | audit retention, export and access settings | `ask` |
| `deletes_and_purges` | bulk deletes, garbage collection, purge and cleanup job kinds, and any hard delete the route cannot undo | `ask` |
| `other_admin` | an admin write explicitly assigned here because no other category fits | `ask` |

**Jobs are split by kind.** `POST /api/jobs` is classified by its body's
`kind`. `JobKind` in `app/worker/registry.py` gains a `chat_category`
(`jobs_routine` or `deletes_and_purges`), and a guard requires every
registered kind to declare one. An unregistered kind is refused by the route
anyway.

**The fixed deny core** cannot be opened by any policy or delegation. Each
member is argued:

1. **Break-glass super-admin authority.** This means every route behind
   `require_transcript_access` or `require_audit_log_access`, and
   `require_super_admin` while super-admin mode is on. Super-admin mode
   exists so that even admins do not routinely reach private content. It has
   its own elevation flow, and a chat holding it would put every person's
   private conversations one injection away. When the mode is off,
   `require_super_admin` falls back to `require_admin`, and the route is
   categorized like any other admin route (server configuration is
   `instance_config`).
2. **Durable credentials and interactive-only routes:** every route behind
   `require_session_token`, such as PAT and agent-PAT minting, passwords and
   setup codes. Their result is a long-lived credential handed back to the
   model. It would outlive the chat, the delegation and any approval, and
   could leave the instance in the transcript.
3. **Actions reserved for a person by an existing decision:** every route
   behind `require_human_credential` or `require_own_person_credential`. That
   covers confirming agent-settings proposals, schedule proposals, agent
   questions and exchanges, wallet mandates and finance, standing
   instructions and agent pause. It also covers this feature's own person
   decisions: the card's decision route and the **I have checked the
   content** route. Each was made human-only because an agent must not do it
   for itself. Approving one's own request is no approval, a chat vouching
   for content it read is no check, and money is not admin work. Opening one
   of them is a separate, per-route decision, not something a delegation
   setting should do silently.
4. **No self-escalation.** A chat must never widen its own delegation. That
   means writes to:
   - this feature's policy (`chat_admin_policy.*`), its trust list
     (`chat_admin_trust.*`) and delegations;
   - the switches it depends on: `chat_admin_writes`, `chat_admin_reads`,
     `chat_broker_admin_reads`;
   - `data_apps.allow_same_origin` (turning it on lets app code act in the
     person's browser session, where it could approve its own cards);
   - in v2, the calling agent's own definition, scope, tools, connections and
     delegation.

   For `POST /api/admin/server-config`, the classifier reads the patch's
   section names. The config service also refuses a chat credential touching
   a protected section, so the rule holds even if a classifier is wrong.

Not part of admin delegation, so unchanged: `require_admin_all_surface`
routes stay refused, because the chat's data surface is `stack`, a property
of the credential and not of admin rights.

**Fixed `ask` floor.** Three things can never be `allow`, whatever the
configuration:

- any change while the conversation is tainted (5.4);
- a change that uses an outside value (5.4);
- a change that widens what the calling chat itself can reach: a grant to a
  group the person belongs to, adding the person to a group, or, in v2,
  widening the calling agent's scope.

The person can still run these on a card.

**Guard** (`tests/test_chat_admin_categories.py`, a whole-surface sweep). It
checks six things:

1. Every admin-gated mutating route resolves to exactly one category or the
   fixed core, so a new admin route fails CI until someone categorizes it.
2. No route with a fixed-core dependency maps to a category.
3. Every registered job kind declares `chat_category`.
4. Every rule matches a live route.
5. Every `admin_on_refusal` route takes a JSON body.
6. Every foundation tool declares its content origin (5.4), so a new tool
   that brings in outside content cannot slip in as Agnes's own.

### 5.3 Policy storage and evaluation

**The instance policy is configuration**, so it lives in `instance.yaml`
(rule 5: a live setting, no environment variable). Each category is one
`Switch(purpose="config", kind="select", options=("allow", "ask", "deny"),
default=<table default>, config_keys=("chat_admin_policy", "<category>"),
effect="live", editable=True)`. The policy therefore appears in the existing
server settings layout (`app/api/server_config_layout.py`) next to the
rollout switch, without a new page. It is read live with `switch_value`, and
changed through the existing `POST /api/admin/server-config` with its
existing audit.

Whoever may edit server settings today may edit the policy and the trust list
(5.4). That is any admin, or only super admins while super-admin mode is on.
No new rule is added. A chat can never edit either: both sections are in the
fixed core.

Postgres was considered for the policy and rejected. The policy is one value
per category for the whole instance, which is exactly what config is: it is
exported and applied with the rest of `instance.yaml`, and it is diffable and
reviewable. Delegations (5.6) are different. They are records with an owner,
a target, an expiry and a revocation, so they are app state and live in
Postgres (rule 4).

**Evaluation** follows the deny → ask → allow order known from Claude Code
permission rules: the most restrictive answer from any layer wins.

```text
effective(request):
  if not eligible: unchanged (closure)
  if fixed_deny(request): DENY(fixed)
  c        = category(request)
  ceiling  = instance policy[c]                                  # live
  share    = delegation(person, target)[c]                       # v1: own chat → ceiling
                                                                 # v2: own chat may be narrowed;
                                                                 #     an agent needs an explicit grant, else deny
  p        = min(ceiling, share)                                 # deny < ask < allow
  if p == deny: DENY(policy, c)
  if p == allow and (tainted(conversation)                       # untrusted content read, not cleared
                     or outside_values(conversation, request)    # value check
                     or widens_own_reach(request)): p = ask
  return p
```

The refusal wording names the reason without suggesting a workaround:

- `fixed`: "This cannot be done from a chat. Make the change yourself in the
  web app."
- `policy`: "Your administrator does not let a chat make `<category>`
  changes. Make the change yourself in the web app."

### 5.4 Outside content: trusted sources, taint and the value check

The owner's question was: "can't we tell where a message came from and work
with that?" We can. Everything the model reads arrives either as the person's
own message or as the result of a tool call, and the server can name the
origin of each. Each origin is classified as trusted or untrusted. Reading
untrusted content taints the conversation, and values from untrusted content
are remembered for the value check. Trusted sources of the organization never
get in the way.

#### 5.4.1 The trust list

The trust list is a live `instance.yaml` section, `chat_admin_trust`, next to
`chat_admin_policy`:

- It is read on every call through an accessor in `app/instance_config.py`.
- It is documented in `docs/CONFIGURATION.md`.
- It is edited in the same server-settings section, with connectors picked
  from the registered MCP sources.
- It is in the fixed core: a chat can never edit it.

| Key | Meaning | Default |
|---|---|---|
| `trusted_connectors` | MCP source ids whose tool results are trusted: the organization's own CRM, Jira, Confluence and so on | `[]`: every connector is untrusted until an admin marks it |
| `mail_connectors` | MCP source ids that return mail. Each message is classified by its sender's domain; the connector as a whole is never trusted | `[]`: mail through an unlisted connector is untrusted |
| `trusted_email_domains` | sender domains whose mail is trusted | the instance's sign-in domains (`auth.allowed_domain`, `get_allowed_domains()`) |
| `trusted_web_prefixes` | hosts or host/path prefixes whose pages and repositories are trusted, for example an intranet or `github.com/<org>/` | `[]` |

Agnes's own data and tools are trusted by construction and need no entry:

- foundation tools whose content origin is `agnes`;
- the `agnes` CLI through the relay, and the stdio `agnes` MCP;
- the knowledge-repository leg;
- the person's own messages and uploads.

#### 5.4.2 Classifying what the model reads

Every piece of content the model reads reaches it inside a completion request
that passes the broker: `anthropic_proxy` for the Claude harness, and the
OpenAI-compatible leg for Copilot. The broker is the one server-side point
that sees exactly what the model sees, and sees it before the model can act
on it.

On each completion request, the observer in `app/chat/outside_content.py`:

1. takes the tool results it has not seen yet in this conversation (tracked
   by `tool_use_id`, in both request formats);
2. pairs each with the tool call that produced it;
3. classifies it by the rules below.

| Tool call | Classification |
|---|---|
| A foundation tool (`mcp__agnes-foundation__…`) with content origin `agnes` | trusted |
| A foundation tool with content origin `web` (`wallet_paid_fetch`, agent-computer browsing) or `exchange` (answers from other people's agents, whose own sources this conversation cannot see) | untrusted |
| A connector tool (a passthrough tool; its name maps to an MCP source id through the passthrough catalog) | trusted if the source id is in `trusted_connectors`. Results of a `mail_connectors` source are classified per message (next row). Anything else is untrusted |
| A mail message | trusted only if every sender domain extracted from it (`from`, `sender`, a `From:` header) is in `trusted_email_domains`. If no sender is found, it is untrusted |
| `WebFetch`, or Copilot's fetch tool | trusted if the URL matches `trusted_web_prefixes`, otherwise untrusted |
| `WebSearch`, or Anthropic's `web_search` / `web_fetch` server-tool result blocks | untrusted: results aggregate the public web |
| `Bash` | untrusted if the command names any host other than the local relay (by the workspace hook's own host parser), unless the host matches `trusted_web_prefixes`. Otherwise trusted |
| The git broker leg | by repository URL against `trusted_web_prefixes` |
| Agnes's local tools: `Read`, `Write`, `Edit`, `Glob`, `Grep`, `Task`, `Skill`, `TodoWrite`, the plan and question tools, the stdio `agnes` MCP | trusted |
| Anything else, such as a plugin's own MCP server or an unknown tool | untrusted (fail closed) |

The model boundary misses one case: a `Bash` or `WebFetch` call whose script
both reads outside content and acts on it in one invocation. The manager
therefore also classifies the runner's `tool_call` frames for those two
tools as it relays them, before the call runs, with the same rules.

A foundation tool declares its content origin through the tool decorator
(`progressive_tool`). The default is `agnes`. The guard (5.2, check 6) fails
when a tool from an outside-content family is declared `agnes`: fetch,
computer, exchanges, connector passthrough.

A run started by an external trigger (`src/agent_triggers.py`,
`untrusted_external_content`) is tainted from its start. This matters for v2
agent runs.

#### 5.4.3 Taint

Reading untrusted content writes a mark, stored Postgres-only:
`chat_outside_content(session_id, source_kind, source_label, first_seen_at,
turn_id, cleared_at, cleared_by_user_id)`.

While an uncleared mark exists, every `allow` becomes `ask`. That lasts for
the rest of the conversation, not only the turn, because the injected text
stays in the model's context. Otherwise "after the person's next message, do
X" would succeed one turn later. Trusted reads never taint.

The conversation shows a banner naming the sources, for example "This
conversation read content from outside Agnes: a web page on example.com at
14:02. Changes your administrator allows will wait for you", with the button
**I have checked the content**.

#### 5.4.4 The value check

Taint asks whether the conversation has read anything untrusted. The value
check asks whether this request uses something that came from there. It
applies even when the conversation is not tainted: after the person cleared
the taint, or when the value came from content read before the clearing.

**What is recorded.** From each untrusted tool result (the first 256 KiB of
its text), the observer extracts:

- email addresses;
- hosts, from URLs and from bare host names;
- identifiers: tokens of 6 to 200 characters made of letters, digits, `_`,
  `.`, `-`, `:` and `/` that contain at least one non-letter (ids, slugs,
  `schema.table`, paths);
- UUIDs.

**Normalization.** Everything is lowercased and URL-decoded once. Then, by
kind:

- emails: strip `mailto:`, and convert the domain to IDNA (punycode);
- hosts: IDNA, no trailing dot, no default port, no leading `www.`;
- identifiers: trim surrounding punctuation and quotes.

**Storage.** Only 8-byte truncated SHA-256 hashes are stored, never the text,
in `chat_outside_values(session_id, value_hash, kind, source_kind,
first_seen_at)`. The primary key is `(session_id, value_hash)`. A
conversation holds at most 20,000 rows. Reaching the cap fails closed: from
then on, every request in that conversation with any extracted value goes to
the card.

**Matching.** The evaluation extracts the same kinds of value from the admin
request: path parameters, query values and JSON string leaves. Free-text
fields such as names and descriptions are not checked. Each value is
normalized and its hash looked up. A hit is an **outside value** unless the
person wrote that value in their own messages in this conversation, because
then it is the person's own intent. That check is a bounded search of the
person's messages for at most 50 candidate values.

**On the card**, for example: "These values first appeared in content from
outside Agnes: `dana@outside.example` (web page, 14:02)". The value shown is
the request's own; the source and the time come from the record.

**Limits, stated plainly.**

- A paraphrased or re-encoded value evades the check: "dana at outside dot
  example", base64, a shortened URL, a value split across lines, or a
  lookalike character that IDNA does not fold.
- Some values are never recorded: a value the model assembles from pieces,
  or text read from an image (or a PDF rendered as one).
- Values shorter than six characters, and free text, are not checked.
- Content a script reads without passing it to the model is not seen.
  Call-time taint covers the commands that name a host.

The value check catches the common case, an injected address, link or id
reused verbatim. It does not stop a determined attacker. That is why the
sensitive categories default to `ask` and untrusted reads taint.

#### 5.4.5 Clearing

**I have checked the content** is a person decision, like the card. It is
`POST /api/chat/sessions/{id}/outside-content/clear`, with the same
requirements as the card's decision route:

- `require_session_token`;
- the browser user is the conversation's person;
- a JSON body and an `Origin` check;
- an audit row, `chat.outside_content.clear`.

What clearing does:

- It clears the taint for everything read up to that moment (`cleared_at`).
  A later untrusted read taints again.
- It does not clear the value records. The value check keeps sending to the
  card any request that uses an outside value, which is exactly when a second
  look is needed.
- A chat can never clear it. This is fixed core 3: the route is browser-only,
  and the broker refuses it before replay.
- The person clearing the conversation's context (`clear_context`) also
  clears the taint and the values, because the content leaves the model's
  context. Automatic compaction does not, because a summary can carry
  injected text.

**Limits of the source classification**, stated plainly:

- "Agnes's own data" includes synced tables whose rows came from outside, for
  example a CRM note quoting a customer's email. The owner chose to trust
  them: counting them would taint nearly every analysis, and the value check
  does not read them either.
- `Bash` is classified by the hosts its command names. A script that hides
  its host can read outside content without tainting, within whatever network
  egress the sandbox allows.
- The person's uploads are trusted, because the person chose them.

### 5.5 The `allow` path

- **Own chat (v1).** The middleware opens the gate for this one request
  (`open_for_request()`) and records the decision in
  `scope["state"]["admin_change"] = {id, category, policy: "allow"}`. Its
  consumers read that mark, never re-deriving it:
  - `resolve_token_to_user` does not stamp `admin_gate_closed`;
  - `refuse_agent_surface_credential` lets through a verified admin change
    whose category is not in the fixed core, so `authority_graph` is
    configurable rather than hard-wired;
  - `critical_actions.require_person_ok` does **not** treat an `allow` as the
    person's OK. Only a clicked `ask` counts.

  The request runs in place, and the chat gets the real response. For an
  `admin_on_refusal` route, the buffered request is retried in-process with
  the gate open.
- **Agent sessions (v2).** The credential is an `AgentPrincipal`, which has
  no identity to open. The buffered request is re-dispatched in-process under
  the single-use owner credential described in 5.7, which also carries
  `acting_agent_id`.
- **Visible trace** (decision 7). Every `allow` writes a
  `chat_admin_changes` row (state `executed` or `failed`, no stored body). It
  writes `chat.admin_change.run` with `policy=allow` and `category`, and adds
  `params.admin_change_id` and `params.chat_session_id` to the domain rows
  the route writes, through `apply_broker_replay_attribution`. The person
  sees it in three places:
  - an `admin_change_done` frame, a compact row in the conversation:
    "Changed with your admin rights: created data app *Churn explorer* ·
    details";
  - one notification per turn that made such changes ("Your chat made 2
    admin changes");
  - the person's list of admin changes by their chats, which that
    notification links to, next to the audit log.
- **Undo** where the route has an inverse is v2 (5.8).

### 5.6 Delegations (v2)

The table `chat_admin_delegations` is Postgres-only:

| Column | Notes |
|---|---|
| `id`, `owner_user_id` | the admin who delegates |
| `target` | `own_chat` or `agent` |
| `agent_id` null | an agent the owner owns; managed copies excluded |
| `categories` jsonb | `{category: allow, ask or deny}`. A missing key means the ceiling for `own_chat` and `deny` for an agent |
| `expires_at` null | presets of 1 hour, 8 hours, 24 hours or 7 days, or until revoked |
| `ask_wait_minutes` | how long an agent's `ask` waits for the owner: 5 to 60, default 5. Ignored for `own_chat` |
| `created_at`, `revoked_at`, `revoked_by_user_id`, `note` | |

A partial unique index allows one active row per `(owner_user_id, target,
agent_id)`.

**Composition.** The instance policy is the ceiling, and a delegation is what
the target actually gets. The effective value is `min(ceiling, delegation)`,
computed at every request, so tightening the instance policy narrows every
delegation at once. Loosening it later never widens a delegation beyond what
its owner chose. Every evaluation also needs `person_is_admin(owner)` to be
true live, so a delegation never exceeds the owner's own admin rights and
goes inert the moment they stop being an admin. The owner's own chat with no
row gets the instance policy, which is the v1 behavior. An agent with no row
gets nothing, which is today's behavior.

**Who may change it:**

- Creating or changing a delegation needs the owner's browser session
  (`require_session_token`, owner equals the current user, the agent owned by
  them). A chat can never create or change one (fixed core 4).
- Revoking is always allowed for the owner and for any admin from the Admin
  view. Narrowing is always safe.
- Everything is audited: `chat.admin_delegation.create`, `update`, `revoke`
  and `expire`.

**Where it is visible:**

- Admin: a "Delegations" view in the existing admin pages lists every active
  delegation, with owner, target, categories and expiry, and a Revoke button.
- The agent page has a section "Admin rights this agent has".
- The person's own settings let them narrow their own chat.

**Which agent sessions become eligible:** sessions of agent A that run on
behalf of A's owner. That includes the owner's web chat with A, and scheduled
and triggered runs of A whose session user is the owner. It excludes sessions
where someone else drives A (a shared agent used by another person, a channel
mention by others), co-sessions, channel threads and delegated child
sessions. A triggered run is tainted from its start (5.4), so its `allow`
becomes `ask`.

**Unattended `ask`** works asynchronously, the way client-initiated
backchannel authentication does. The card waits in A's conversation, and a
notification takes the owner to it from any device. Its expiry is set per
agent delegation (`ask_wait_minutes`, from 5 up to 60; decision 9), because
five minutes fits a person at the screen, not an agent working while its
owner is away. The owner's own chat stays at five minutes
(`chat.approval_timeout_seconds`).

### 5.7 The `ask` path: pending record, card and execution

These mechanics carry over from the first version.

**Record.** The table `chat_admin_changes` is Postgres-only, with an Alembic
revision (the next free number) and the repository
`src/repositories/chat_admin_changes_pg.py`. One row per admin change, for
`allow` and `ask` alike:

| Column | Notes |
|---|---|
| `id`, `chat_session_id`, `user_id`, `turn_id` | |
| `acting_agent_id` null | v2 |
| `category`, `policy` | `policy` is `allow` or `ask` |
| `ask_reason` | why it asks: `policy`, `taint` (with the sources), `outside_values` (with the matched values' kinds and sources) or `own_reach` |
| `initiator`, `tool_name` | `command` for a broker replay, `tool` for a foundation self-call. Derived from the credential (`broker_replay` context or the foundation OAuth client), never from a header the sandbox sets. `tool_name` comes from a server-set header that `_self_call_client` adds from a contextvar set in `install_tool_call_audit` |
| `method`, `path`, `route_template`, `content_type` | |
| `request_digest` | `sha256:` over canonical `{method, path, raw_query, content_type, body_sha256}` (`digest_of` style) |
| `request_encrypted` | `ask` only: `secrets_vault.encrypt_secret` of `{raw_query, body_b64}`, nulled at the terminal state |
| `preview` jsonb | the server-rendered summary, secrets masked |
| `state`, `state_reason` | `pending`, `approved`, `executed`, `failed`, `declined`, `expired` |
| `created_at`, `expires_at` | `expires_at` is creation plus `chat.approval_timeout_seconds` (5 minutes), or the agent delegation's `ask_wait_minutes` in v2 |
| `decided_at`, `decided_by_user_id` | |
| `execution_jti`, `execution_started_at`, `executed_at` | |
| `result_status`, `result_content_type`, `result_encrypted` | `ask` only, capped at 1 MiB, purged an hour after the terminal state |

The table has a partial unique index on `(chat_session_id, request_digest)
WHERE state = 'pending'` to dedupe repeats, and indexes on `(user_id,
created_at)` and `(state, expires_at)`.

```text
ask:   pending --run + digest ok--> approved --replay answered--> executed   (any HTTP status)
                                       |---- no answer / integrity / crash ---> failed
       pending --decline--> declined
       pending --expiry | context closed | switch off | policy now deny--> expired
allow: executed | failed   (written once the request has run)
```

Every transition is a conditional `UPDATE ... WHERE state = <from>`. A stale
`approved` row is reaped to `failed` with `outcome_unknown` after five
minutes and never retried. Expiry is computed lazily and swept periodically.

**Limits** (constants):

- at most three pending per conversation and ten per person;
- at most 20 cards per conversation per hour;
- a digest declined in the last ten minutes is refused without a card;
- after three declines in a conversation, `ask` is refused there for 30
  minutes;
- bodies up to 64 KiB, JSON or empty only. Anything else gets the policy
  refusal wording.

**Card.** A server frame pair `admin_change_request` / `admin_change_resolved`
(`app/chat/frames.py`), not the runner's `approval_request`. Every manager
path for that frame type assumes a runner-side gate (`_allow_without_prompt`,
approval levels, `_deliver_local_approval`, the WebSocket `by_person`
decision). Delivery goes through `inbound.publish_control(chat_id,
"admin_change", ...)` to the owning gateway, is replayed on attach from
Postgres, and is accompanied by a notification when nobody has the
conversation open. Everything shown is rendered on the server as text nodes,
with no model text:

```text
┌ Your chat asks to make an admin change ─────────────────────────────┐
│ Move the agent "Pipeline watcher" to Dana Novak (dana@…).           │  ← describe(), names resolved on the server
│ Category: ownership transfers. Your administrator asks for          │  ← category and why it asks (ask_reason)
│ confirmation for this kind of change.                               │
│ ⚠ dana@outside.example first appeared in content from outside       │  ← value check (5.4.4)
│   Agnes (web page, 14:02).                                          │
│ ⚠ This conversation read content from outside Agnes: a web page on  │  ← taint warning, until the person clears it
│   example.com.                                                      │
│ Asked by: the chat's admin_agents_transfer tool · Expires 14:05     │
│ POST /api/admin/agents/…/transfer-ownership                         │
│ ▸ Request body (1 field, 0 hidden)   ▸ Technical details (digest)   │
│ [ Run it ]   [ Don't run ]                                          │
└─────────────────────────────────────────────────────────────────────┘
```

- Masking follows `approval_actions.mask_secret_arguments` and
  `src/secret_masking.py`.
- There is no "allow for this conversation" button, and no keyboard
  quick-approve.
- Approval levels never skip the card.
- Resolved cards are placed by `turn_id`. On load, the web chat reads `GET
  /api/chat/sessions/{id}/admin-changes`.
- The web component is `web/src/features/chat/AdminChangeCard.tsx`, composed
  from `QuickApprovalFrame`, `ApprovalDecisionView` and `CodeBlock`. It works
  at phone width.

**Decision** goes only through `POST /api/chat/admin-changes/{id}/decision
{"decision": "run" | "decline", "digest": "<shown digest>"}`. It requires:

- `require_session_token` (the person's browser session; the broker also
  refuses the route before replay);
- the browser user equal to `record.user_id` (otherwise 404);
- a JSON body and an `Origin` equal to the app's origin;
- a matching `digest` (otherwise `409`, the `PayloadConflict` pattern from
  `src/workflows/approvals.decide_by_person`);
- for `run`, a live recheck of admin status, eligibility, switches, expiry
  and the current policy.

A category set to `deny` since the card appeared expires it.

**What the chat receives.** An `ask` answers `202` with the header
`X-Agnes-Admin-Change: <id>` and a body that says it waits for the person and
must not be retried or worked around. `GET
/api/chat/admin-changes/{id}?wait=25` is a long poll for the same chat
credential and the person's browser. It wakes on the coordination message
`admin-change:<id>`, the pattern in `app/chat/agent_jobs.py`. It answers:

- the stored real response when `executed`;
- `403 admin_change_declined` when declined;
- `410 admin_change_expired` when expired;
- `502 admin_change_failed` when failed.

`cli/client.py::_request` waits up to 100 seconds (under the two-minute
default `Bash` timeout), then names `agnes chat admin-change wait <id>`.
`_self_call_client` gets a waiting transport (up to 240 seconds), and a
read-only tool, `admin_change_wait`, lets the model continue later.

**Execution after `run`:**

1. The route moves `pending → approved` with a fresh `execution_jti`, writes
   `chat.admin_change.approve`, and starts a tracked background task.
2. The task decrypts the request and re-verifies the digest.
3. It mints `create_access_token(owner, expires_delta=60 s,
   token_id=execution_jti, extra_claims={"scope": "chat", "chat_session_id":
   sid, "admin_change": id})`, plus `acting_agent_id` in v2. The credential
   has no `admin_gate_closed`.
4. It replays the stored bytes in-process under `broker_replay(session_id)`.
5. The middleware accepts that credential only if the record is `approved`,
   the `jti` matches, the method, path, query, content type and body digest
   match, and the conditional `UPDATE ... SET execution_started_at = now()
   WHERE execution_started_at IS NULL` succeeds. It then sets the same
   `admin_change` mark as `allow`, with `policy: "ask", approved: true`.
   `resolve_token_to_user` refuses (401) a token carrying `admin_change`
   without that mark.
6. The task stores the result, moves to `executed` or `failed`, writes
   `chat.admin_change.run` with `policy=ask`, wakes the waiters, and updates
   the card.

An approval given after the client stopped waiting still runs exactly what
was shown.

**Idempotency.** Identical pending requests are deduped. A repeat after
execution is a new card, which warns "An identical change ran at 14:03".

### 5.8 Undo (v2)

A category rule may name an `undo` builder. It reads the original request and
response and returns the inverse request, for example deleting the data app a
create made, or unregistering a table. The person's browser runs the inverse
as an ordinary browser request, so the chat is not involved. It is offered
on the `admin_change_done` row and in the list while the inverse still
applies. Routes without an inverse show "No undo: open it in Admin".

### 5.9 Tool listing and the in-sandbox card

- `tools_generator._foundation_hidden` / `install_passthrough` list an admin
  write tool for an eligible session unless every category it can reach is
  `deny`. Descriptions say that some changes wait for the person on a card.
- Before listing, sweep `ADMIN_TOOL_NAMES` write tools for admin decisions
  made in-process rather than in a REST self-call. Those would be refused,
  not classified. The ones inspected so far are thin REST wrappers
  (`admin_register_table`, `semantic_source_add`, `admin_agents_transfer`,
  `admin_job_enqueue`).
- In an eligible session, `ChatManager._allow_without_prompt` lets the
  runner's in-sandbox card for `mcp__agnes-foundation__<admin write tool>`
  through without prompting (`chat.approval_auto_allowed`, `grant_key
  server_admin_policy`). The server policy is what binds, and a second card
  on top of it would only teach people to click. The workspace hook's asks
  for `agnes admin grant|group|user` stay. They are the authority graph,
  `ask` by default, so a person who keeps the hook gets two cards for those.
  That is acceptable for the riskiest category, and it is fixed by editing
  the template's hook.

### 5.10 Exclusions

- v1 eligibility is `is_own_web_chat` only. That excludes co-sessions,
  channel threads, delegated children, action-mode and workflow-step
  sessions, other surfaces, other users' sessions, and agents other than the
  owner's unrestricted one.
- v2 adds the owner-driven sessions of agents with a live delegation (5.6).
- A non-admin is unaffected.

### 5.11 Safety

| Threat | Containment |
|---|---|
| Injected content drives an admin write from a script | Every chat request passes the server choke point. Routine work runs only within the admin's configured categories. Untrusted content turns it into `ask` until the person has checked it, and an outside value always goes to the card |
| The chat vouches for its own content | Clearing the taint is a browser-only person decision (fixed core 3). The trust list is in fixed core 4 |
| Silent drift through many small `allow`s | A visible trace: a row in the conversation, a per-turn notification, the list, full audit |
| Self-escalation | Fixed core 4, the `ask` floor for widening the chat's own reach, and delegations editable only from the owner's browser |
| The card misdescribes the change | Rendered on the server from the held bytes, names resolved on the server, no model text |
| TOCTOU, replay | The digest is echoed on the decision and re-verified at execution; a single-use `jti`, 60-second TTL; the resolver refuses an unverified claim |
| The chat approves its own card | `require_session_token`, the broker's pre-replay refusal, the decision route in fixed core 3, no WebSocket decision |
| Card flooding and fatigue | Routine work no longer asks. Caps, decline cooldown and dedupe cover the rest |
| Stale authority | Admin status, eligibility, policy and delegation are evaluated live on every request; delegations expire and are revocable |
| Secrets at rest | Only `ask` stores bodies, encrypted and short-lived; previews masked; audit carries ids and digests |

**Audit** (new `src/audit_events.py` actions):

- `chat.admin_change.run`: params `policy`, `category`, `status`,
  `ask_reason`, `session_id`, `request_id`, `initiator`, `tool`, and
  `acting_agent_id` in v2.
- `chat.admin_change.request` (`ask` held), `approve`, `decline`, `expire`.
- `chat.admin_change.refuse`: params `fixed:<reason>`, `policy:<category>`,
  `rate_limited`, `body_not_holdable`.
- `chat.outside_content.taint`, once per conversation and source: the source
  kind and label, never content.
- `chat.outside_content.clear`.
- `chat.admin_delegation.create`, `update`, `revoke`, `expire` (v2).

The route's own rows carry `client_kind` `broker`, `broker_session_id` and
`admin_change_id`. Posture entries: the decision route is `POSTURE` and
writes its own row; the wait route is `READ_SELF_AUDITING`; the lists are
`exempt:self`.

**Residual risks:**

- **Read-then-leak is unchanged.** Reads are not delegated or held.
- **`allow` is trust.** An admin who sets `authority_graph` to `allow` lets a
  chat change grants without asking. Taint, the value check, the self-reach
  floor and the visible trace reduce the risk; they do not remove it. The
  defaults keep every sensitive category at `ask`.
- **A trusted source can still carry injected text.** A CRM note or a Jira
  comment written from an outsider's email is trusted once the admin trusts
  the connector. The trust list is the admin's statement about whose content
  is safe enough for `allow`.
- **The value check evades easily** (5.4.4), and the source classification
  of `Bash` is best-effort (5.4.5).
- **A first run of an `admin_on_refusal` route may have side effects.** It
  runs once with the gate closed, so a handler that writes before its access
  check leaves a partial write, as for any non-admin today.

### 5.12 Kai later

Kai tool tokens carry no closure today
(`_GATE_CLOSED_BY_TRANSPORT[KAI_ENGINE] = False`), so a Kai chat makes every
admin write with no card. To join:

1. Close the transport, and mint Kai's MCP token with `scope=chat`,
   `chat_session_id` and the claim. That is a behavior change with its own
   rollout switch.
2. Accept Kai's surface in the eligibility rule.
3. Pass the `admin_change_*` frames through `kai_engine_provider`.

4. Feed Kai's completions to the outside-content observer. Kai's model calls
   go through the `llm` ticket on the same broker leg.

Categories, policy, delegations, the trust list, the card and the audit stay
unchanged.

## 6. Rollout

- **Rollout switch** in `app/switches.py`:

  ```text
  Switch(name="chat_admin_writes", purpose="rollout", default=False,
  issue=<implementing PR>, introduced=<merge date>,
  config_keys=("features", "chat_admin_writes"), env_var="", kind="bool",
  effect="live", category="product", editable=True)
  ```

  - It requires `chat_admin_reads` (which requires `chat_broker_admin_reads`).
  - It is locked with a plain `lock_reason` while
    `data_apps.allow_same_origin` is on, and a request arriving while both
    are on is refused.
  - Off: no `allow`, no new cards, pending decisions refused (`feature_off`),
    unstarted executions refused.
  - It stays out of the remote sweep, like `chat_admin_reads`.
- **Policy switches:** 14 `chat_admin_policy.<category>` select switches
  (`purpose="config"`, defaults from the table, live, editable), in a "Chat
  admin rights" section of the server settings layout. They are themselves
  in the fixed core for chats.
- **Trust list:** the `chat_admin_trust` section (5.4.1), in the same
  settings section, with the defaults from that table. It is also in the
  fixed core for chats.
- **No environment variables.** The `ask` expiry reuses
  `chat.approval_timeout_seconds`, and the limits are constants.
- **v2 is not behind a second rollout switch.** Delegations only narrow or
  extend within the ceiling, and they need a person to create them in the
  browser.
- **Docs** in the same PR:
  - A new ADR, `docs/adr/0019-chat-admin-delegation.md` (the next free
    number), and an amended ADR 0012 consequence.
  - `docs/RBAC.md#admin-rights-in-a-chat`: categories, the fixed core,
    evaluation, trusted sources, taint, the value check, delegations.
  - `docs/cloud-chat.md` → *Security model*: server policy versus the
    runner's gate, and the broker paragraph.
  - `docs/feature-flags.md`: the new rows, and the `chat_broker_admin_reads`
    row's "Admin MUTATIONS are always refused" corrected.
  - `docs/CONFIGURATION.md`: the `chat_admin_policy` and `chat_admin_trust`
    sections.
  - `docs/api-reference.md`: the new routes.
  - `docs/agents.md`: agent delegations (v2).
  - No C4 change.
- **User docs:** `app/user_docs/admin-access.md` covers:
  - what your chat may do with your admin rights, and the categories;
  - the card, the trace, and what never works;
  - which sources count as trusted, what the outside-content banner means,
    and what **I have checked the content** does.

  A new section covers delegating to an agent (v2).
- **Glossary:** the terms in section 4.
- **Changelog:** `changelog.d/teag-2262-chat-admin-delegation.md` under
  "Added", naming the switch and the defaults.
- **Surfaces:** `tests/snapshots/openapi.json` and the triple-surface test.
  The decision route, the clearing route and delegation create/update are
  `_EXEMPT` as browser-only. The wait route maps to `agnes chat admin-change wait` and
  `admin_change_wait`. Delegation list and revoke map to `agnes admin
  delegations list|revoke` and matching read-only and revoke tools, because
  revoking is safe from anywhere.

## 7. Approaches and prior art

**The model.**

| Option | Verdict |
|---|---|
| M1. Approve every admin write (the 19 November version) | Rejected by the owner as too closed. Approval fatigue makes the click meaningless, and an agent working unattended cannot be served |
| **M2. Delegation by category with `allow` / `ask` / `deny`, a fixed core, trusted-source taint with a value check, and server enforcement (this design)** | Chosen |
| M3. A policy per route | Too fine to configure; an admin thinks in kinds of work. Kept internally as the route-to-category table, and could later allow per-route overrides |
| M4. The agent as its own standing admin account (a service account in the Admin group) | Rejected. It is standing authority with no person behind each act, it does not narrow by category, it does not end when the person stops being an admin, and it cannot be tainted. Its good part, a separate identity in audit, is kept as the chat session and `acting_agent_id` |
| M5. Time-bound full admin on request (just-in-time elevation only) | Too broad as the only mechanism, because eight hours of full admin is more than any category set. Adopted as the optional expiry of a delegation |

**Prior art and what was taken from each:**

- **An agent with its own scoped identity** (Microsoft Entra Agent ID;
  Salesforce Agentforce's agent user with permission sets). The chat or agent
  acts with an explicit, inspectable share of authority, distinct from the
  person's, and audit names it. Here the share is the delegation, and the
  identity is the chat session plus, in v2, `acting_agent_id`. Agnes keeps the
  person as the principal so that the share can never exceed the person's own
  rights and ends with them.
- **Allow, ask and deny rules evaluated deny → ask → allow** (Claude Code
  permissions). This gives the three policy values, the evaluation order, and
  a fixed deny that rules cannot override.
- **Human approval only for high-risk actions** (Salesforce approval processes
  for mass updates, exports and entitlement changes). This gives routine
  categories `allow` and the authority graph, deletes, secrets and transfers
  `ask` by default.
- **Asynchronous approval through a notification** (Okta and Auth0
  client-initiated backchannel authentication). The requester does not
  approve; the person approves on their own authenticated device, decoupled
  from the requesting client. That is the card, decided only from the
  person's browser and reachable through a notification, and in v2 the
  unattended agent run.
- **Time-bound elevation** (Azure Privileged Identity Management,
  just-in-time). This gives a delegation's optional expiry with presets, and
  revocation.
- **Enforcement on the server, never in the agent's own guardrails.** This
  gives the single middleware choke point. The in-sandbox card and hook are
  conveniences, not boundaries (2.2).

**Outside content: from a blanket taint to sources and values, and where it
should go next.**

| Option | Verdict |
|---|---|
| T1. Taint on any outside read | Rejected by the owner. The organization's own CRM, Jira and mail would turn every `allow` into `ask`, which defeats delegation |
| **T2. Trusted sources plus a value check (5.4)** | Chosen for v1. It works with today's chat runtime: one observer at the broker's model leg, one classification table, two small Postgres tables |
| T3. Capability and information-flow control: **CaMeL** (Google DeepMind and ETH Zurich, arXiv 2503.18813) and **FIDES** (Microsoft, arXiv 2505.23643) | The future direction |

How the two papers relate to T2:

- **CaMeL** splits the agent into a privileged planner that sees only the
  person's request and writes the plan as code, and a quarantined model that
  reads untrusted data but cannot call tools. Every value carries its
  provenance, and policies run at each tool call: "this address came from an
  untrusted email, so sending to it needs approval". It solved 77% of
  AgentDojo tasks with provable security, against 84% for the undefended
  agent.
- **FIDES** applies information-flow control with typed confidentiality and
  integrity labels that propagate through the agent's steps. A policy checks
  the labels at each action.

Both enforce, at the point of action, exactly what T2 approximates: whether
this value or this decision depends on untrusted input. T2's value check is a
coarse, evadable stand-in for CaMeL's provenance-tagged values, and its taint
is a one-bit version of FIDES's labels.

They are not v1 because both need a different chat runtime. The planner and
quarantine split, or label propagation through every step, replaces the
Claude Code and Copilot harnesses' single loop over tools, Bash and scripts.
A script in the sandbox has no labels at all. Agnes would have to own the
agent loop and its interpreter, and accept the task-success cost. T2 keeps
the server-side contract that a later runtime with real provenance can feed
more precisely: the trust list, the categories, the card, and the person's
decision.

**The `ask` mechanism** (unchanged from the first version):

- **A. Hold the exact request on the server and replay it on approval:**
  chosen.
- **B. A typed admin-action catalogue:** rejected because it duplicates the
  admin API. Its per-route `describe` (and now `undo`) are kept.
- **C. A step-up grant with re-submission by the client:** rejected because
  approval after the client gave up is wasted and every client must keep
  bytes. Its digest echo and single-use credential are kept.

Also rejected: reusing the turn-scoped person-OK permit (not
payload-bound), and enforcement at the relay (it runs in the sandbox).

## 8. Test plan

This follows CONTRIBUTING's "Tests are the exception". Extend
`tests/test_native_foundation_mcp.py` and `tests/test_broker_routes.py` where
possible, and the PR names the exception for each test.

v1 basic coverage (new feature):

1. **`allow`:** an admin's own web chat without the Build apps grant creates
   a data app through the CLI path. Expect `201` at once, a record, a
   `chat.admin_change.run` row with `policy=allow`, and an
   `admin_change_done` frame.
2. **`ask`:** an ownership transfer through the foundation tool path. Expect
   `202`, a card, a browser decision with the digest, then the real result
   through the wait route.
3. **Configured `deny`:** a category set to `deny` gives `403` with the policy
   wording and no record. Flipping it back takes effect on the next request,
   without a restart.
4. **Trusted and untrusted sources:** after a tool call to a connector listed
   in `trusted_connectors`, a `data_apps` request runs at once. After an
   untrusted web read (a completion through the broker carrying a `WebFetch`
   result), the same request is held with the taint warning. After the
   person clears it from the browser, it runs at once again.
5. **Value check:** in a conversation the person has cleared, a request whose
   body carries an email address that appeared in an earlier untrusted web
   result goes to the card naming it. The same address typed by the person in
   their own message does not.

Security and adversarial properties (exception 2):

6. **The fixed core holds with every category set to `allow`.** These are all
   refused, with no card:
   - PAT minting;
   - a `require_human_credential` route;
   - a `chat_admin_policy` or `chat_admin_trust` patch to server config;
   - a transcript-access route with super-admin mode on.
7. **Self-reach floor:** with `authority_graph=allow`, a grant to a group the
   person is in gives a card, not a change.
8. **The decision route and the clearing route** refuse the chat credential,
   a foundation token, a PAT and another person's browser (403, 403, 403,
   404). A digest mismatch gives `409`. A reused or altered replay credential
   is refused, and so is a token carrying `admin_change` outside the verified
   request.
9. **An unclassified tool taints** (fail closed). So does a mail message
   whose sender is outside `trusted_email_domains`, or which has no sender.
10. **`refuse_agent_surface_credential`** lets through only a request carrying
    the middleware's verified mark.
11. **Not eligible** means today's 403 and no record: switch off,
    same-origin on, a non-admin, a co-session, a scoped agent without a
    delegation.

Concurrency (exception 3):

12. Two concurrent `run` decisions run the request once.

Non-obvious logic (exception 3):

13. Value extraction and normalization: an email with a mixed-case IDN
    domain, a URL host with port and trailing dot, and a `schema.table`
    identifier each match their request-side form.

Guards (exception 5):

14. `tests/test_chat_admin_categories.py`: the six checks in 5.2.

v2:

15. A delegation is clamped to the ceiling.
16. An agent without a delegation gets no admin rights. An expired or revoked
    delegation, or an owner who is no longer an admin, makes it inert
    immediately.
17. Creating or widening a delegation from a chat credential is refused.
18. An agent delegation's `ask` waits its `ask_wait_minutes`, and the
    owner's own chat waits five minutes.
19. Undo of an `allow` runs the inverse from the browser.

Migrations are covered by the existing migration tests. There are no copy or
markup assertions. Live proof uses `verify-agnes-app` in a real docker chat on
both harnesses:

- an `allow` (data app);
- an `ask` (transfer);
- a trusted connector read with no taint;
- taint after a web fetch, and clearing it;
- an outside email reused in a request;
- a `curl` from `Bash`;
- decline and expiry;
- phone width.

## 9. Phasing and tasks

Sizes: S is up to half a day, M one to two days, L three to four days.

**v1: useful alone.** v1 contains:

- categories, and the configurable policy with its defaults;
- the fixed deny core and the `ask` floor;
- trusted-source taint, the value check, and clearing;
- `allow` with its visible trace;
- `ask` through the server card.

With that, an admin's own chat does routine admin work at once and reads the
organization's own sources freely. Sensitive work, work after untrusted
reads, and work with outside values wait on a server card. It refuses what
the admin set to `deny`, and it never touches the fixed core.

| # | Task | Main files | Size |
|---|---|---|---|
| 1 | Categories, route rules, job-kind categories, fixed-core detection, guard | `src/chat_admin_categories.py`, `app/auth/admin_routes.py`, `app/worker/registry.py`, guard test | L |
| 2 | Policy switches, the `chat_admin_trust` section and accessor, settings section, same-origin lock, protected-section refusal in the config service | `app/switches.py`, `app/instance_config.py`, `app/api/server_config_layout.py`, `app/api/admin.py` | M |
| 3 | Migration and repositories: `chat_admin_changes`, `chat_outside_content`, `chat_outside_values` | `migrations/versions/…`, `src/repositories/chat_admin_changes_pg.py`, `src/repositories/chat_outside_content_pg.py` | M |
| 4 | Withheld-admin box | `app/auth/admin_gate.py`, `app/auth/access.py`, `app/auth/elevation.py` | S |
| 5 | Source classification: the classification table, the content origin on foundation tools, connector and mail classification, web prefixes | `app/chat/outside_content.py`, `app/api/mcp/foundation_tools.py` (decorator), `app/api/mcp/tools_generator.py` | M |
| 6 | Model-boundary observer (Anthropic and OpenAI-compatible request formats, new tool results by `tool_use_id`), call-time classification of `Bash` and `WebFetch` frames, taint marks, trigger-origin taint | `app/api/broker.py` (model legs), `app/chat/manager.py`, `app/chat/outside_content.py` | L |
| 7 | Value check: extraction and normalization on both sides, hashed storage with the cap, lookup, the person's-own-message exemption | `app/chat/outside_values.py` | M |
| 8 | Clearing route and banner state; the context-clear reset | `app/api/chat_outside_content.py`, `app/chat/manager.py` | S |
| 9 | Middleware: eligibility, evaluation (policy, taint, values, floor), `allow` in place and retry, `ask` hold, replay verification; mark consumers (resolver, `refuse_agent_surface_credential`, `require_person_ok`) | `app/middleware/chat_admin_change.py`, `app/main.py`, `app/auth/pat_resolver.py`, `app/auth/dependencies.py`, `app/auth/critical_actions.py` | L |
| 10 | Broker: admin-route writes on `main` replayed closed | `app/api/broker.py` | S |
| 11 | Decide-and-execute service: replay, reaper, expiry sweep, wake, notifications | `app/chat/admin_changes.py` | L |
| 12 | API routes, audit catalog and posture, OpenAPI, API reference | `app/api/chat_admin_changes.py`, `src/audit_events.py`, `src/audit_posture.py` | M |
| 13 | Manager frames (card, done row), control delivery, attach replay, auto-allow of the in-sandbox tool card, per-turn notification | `app/chat/frames.py`, `app/chat/manager.py` | M |
| 14 | Web: card, done row, outside-content banner with **I have checked the content**, the list of admin changes | `web/src/features/chat/…` | M |
| 15 | Clients: CLI wait, tool wait transport, `admin_change_wait`, tool listing | `cli/client.py`, `app/api/mcp/…` | M |
| 16 | Docs, user docs, glossary, ADR, changelog | section 6 | M |
| 17 | Tests 1–14 and live verification | section 8 | M |

That is about four weeks for one developer, a week more than before because
of the source and value work (tasks 5–8). With tasks 4–15 in parallel after
1–3, it is about two weeks.

**v2: delegation to agents.** v2 contains agent and time-bound delegations,
narrowing one's own chat, undo, and unattended `ask`.

| # | Task | Size |
|---|---|---|
| 18 | `chat_admin_delegations` migration, repository and API (browser-only create and update; revoke from anywhere; `ask_wait_minutes`), audit | M |
| 19 | Evaluation with delegations; owner-driven agent sessions eligible; `AgentPrincipal` re-dispatch under the owner credential with `acting_agent_id` | L |
| 20 | Admin "Delegations" view, agent-page section, narrowing of one's own chat in settings | M |
| 21 | Undo builders for routes with an inverse | M |
| 22 | Unattended `ask`: per-delegation expiry, notification wording and deep links for agent runs | S |
| 23 | Tests 15–19 | M |

That is about two weeks.

## 10. Decisions

All questions are answered. These bind the build.

**From 19 November 2026, still valid:**

1. `ask` in a person's own chat expires after five minutes
   (`chat.approval_timeout_seconds`).
2. The card shows the outside-content warning. Untrusted content also turns
   `allow` into `ask` (5.4).
3. `chat_admin_writes` refuses to turn on while `data_apps.allow_same_origin`
   is on, and a request arriving while both are on is refused. The
   same-origin key is also in the fixed core.
4. Kai engine chats stay out of scope.
5. Ownership transfers are in v1, as a category that defaults to `ask`
   (instead of never).

**Superseded by the delegation rework:**

- The confirmed `never` list (old decision 1) is replaced by categories that
  default to `ask`, plus the fixed core.
- "Hold every other admin write" (old decision 2) is replaced by routine
  categories that default to `allow`.

**Owner's answers on the delegation design (19 November 2026):**

6. **Outside content is handled by trusted sources plus a value check, not a
   blanket taint** (5.4).
   - Sources an admin marks trusted do not taint: Agnes's own data and tools,
     the organization's own connectors, and mail from the organization's own
     domains.
   - Untrusted content means the public web, mail from other domains, and
     anything not classified. Reading it taints the conversation until the
     person clears it from their browser.
   - Independently, a value that first appeared in untrusted content sends
     the request to the card.
   - CaMeL and FIDES are the future direction (section 7).
7. **`allow` is visible** as a row in the conversation, one notification per
   turn that made changes, the list of admin changes, and the audit (5.5).
8. **Whoever edits server settings today edits the policy and the trust
   list.** A chat never can (5.3).
9. **(v2) Unattended `ask` waits up to 60 minutes per agent delegation**
   (`ask_wait_minutes`). The person's own chat stays at five minutes (5.6).
