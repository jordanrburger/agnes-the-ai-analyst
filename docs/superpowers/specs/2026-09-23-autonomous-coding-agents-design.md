# Autonomous coding agents: vault, unattended approvals, triggers, execution profiles

**Status:** design
**Date:** 2026-09-23
**Epic:** see the GitHub epic "Autonomous coding agents" (links to every work item below)

## Problem

An agent profile today can answer a question on demand (`/responses`,
schedules, Slack), but it cannot do unattended engineering work: pick up a
ticket from a webhook, clone a repo, change code, open a pull request under
its own identity, and learn from how that went. The motivating workload is a
ticket-fixing bot (Linear ticket in → draft PR out, steered by comments over
several days) that currently runs as a separate Cloud Run service with its
own credentials, cron and state. Moving it onto Agnes should cost *no*
per-instance special-casing: everything below is a generic Agnes capability,
available on every instance, off or inert until an owner configures it.

What exists and is reused unchanged: agent profiles and `AgentPrincipal`
scope enforcement, the LLM secret broker (model pin, monthly budget), MCP
passthrough sources with `tool_grants.allow_mutating`, agent memory
(`memory_write_mode`), `agent_runs`, schedules, the `agent_response` job,
session analysis.

What is missing (each is a work item, §A–§I):

| # | Gap | Today |
|---|---|---|
| A | An agent has no credentials of its own | MCP passthrough forwards under the **owner's** credential (`app/api/mcp_passthrough.py`, "An agent forwards under its OWNER's credential — it holds none of its own") |
| B | Unattended runs cannot call any write tool | `ChatManager._resolve_if_unattended` answers every card on `Surface.API` with `UNATTENDED` → deny |
| C | Nothing can start an agent from outside | `trigger_kind="webhook"` is reserved in `src/agent_runs.py`; designed in `2026-09-09-agent-operations-surface-design.md` §6, never built |
| D | A sandbox cannot use git against GitHub | the only git broker is `data_apps_git_broker` (in-process, data apps only, 403 for scoped agents) |
| E | Sandbox image, egress, turn/time/USD limits are instance-wide | `chat.docker_image`, `KAI_SANDBOX_IMAGE`, engine constants |
| F | The kai engine has no per-chat profile input | engine reads template / network / limits from process env |
| G | No external outcome signal for session analysis | the reconcile ladder knows only human thumbs, errors, and the transcript |
| H | None of the above has UI | — |
| I | No end-to-end proof | e2e compose stack is DuckDB-only, no mock MCP server |

## Non-goals

- Keeping a sandbox paused for days per ticket. Continuity between runs is
  the pushed branch + a status note the agent writes in the ticket + agent
  memory for general learnings. A "session per external key" is a later,
  separate item only if the pilot shows it is needed.
- Per-agent network policy on the native docker provider. Agents that need
  GitHub reach it through the broker (§D) and MCP (§A); the sandbox needs no
  direct egress.
- Letting an agent mint or read its own credentials. Every credential write
  is human-witnessed (session token, never a PAT, never an MCP tool).

## Design principles

1. **Everything is generic.** No code path mentions a customer, a ticket
   system, or a repo. Linear and GitHub appear only as *signature verifier
   kinds* (§C) and as a *git host alias* (§D).
2. **The sandbox never holds a secret.** Credentials are resolved server-side
   at the broker / MCP-forward seam, keyed on the agent the session belongs
   to.
3. **Grants narrow, never widen.** A tool pre-approval (§B) skips the
   *interactive card*; it never bypasses `check_mutating`, `tool_grants`, the
   agent's `connections_mode` scope, or the file-hook `deny`.
4. **PG-only (A3).** Every new table is Postgres-only with an Alembic
   revision; on the DuckDB app-state backend every new route answers the
   typed `501 requires_postgres_backend`.
5. **Audit everything that acts.** Every new route declares posture; every
   credential use, auto-approval, trigger fire and git push writes an audit
   row without secret values or prompt content.

---

## A. Agent credential vault

### Storage

New PG-only table (Alembic `0148_agent_credentials`):

```
agent_credentials
  id              text PK (uuid4 hex)
  agent_id        text NOT NULL  FK agents.id ON DELETE CASCADE
  binding_kind    text NOT NULL  CHECK in ('mcp_source','git')
  binding_ref     text NOT NULL  -- mcp_sources.id | git host alias ('github.com')
  secret_value_enc bytea NOT NULL
  config_json     text NOT NULL DEFAULT '{}'   -- git: {"allowed_repos": ["org/repo","org/*"]}
  created_by      text NOT NULL  -- users.id
  created_at, updated_at timestamptz
  UNIQUE (agent_id, binding_kind, binding_ref)
```

**Row binding.** Fernet has no associated data, so the plaintext is an
envelope `{"v":1,"agent":<agent_id>,"kind":<kind>,"ref":<ref>,"secret":<value>}`.
On read the repo decrypts and verifies `agent/kind/ref` equal the row's
columns; a mismatch (ciphertext copied between rows) is treated as *no
credential* and logged at ERROR. Uses `app.secrets_vault.encrypt_secret` /
`decrypt_optional`.

Repo `src/repositories/agent_credentials_pg.py`, registered PG-only as
`agent_credentials` with factory `agent_credentials_repo()`:
`upsert(agent_id, kind, ref, value, *, config, actor_id)`,
`get_secret(agent_id, kind, ref) -> str|None`,
`get(agent_id, kind, ref) -> dict|None` (metadata + config, never the value),
`list_for_agent(agent_id) -> list[dict]` (no values),
`delete(agent_id, kind, ref) -> bool`, `delete_for_agent(agent_id)`.
Added to `_cascade_delete_agent_resources` (tolerating
`RequiresPostgresBackend` like `agent_runs`).

### API (`app/api/agent_credentials.py`, prefix `/api/v1/agents`)

| Route | Auth | Notes |
|---|---|---|
| `GET /{agent_id}/credentials` | owner or admin (`require_session_or_user_pat`, `_load_agent(require_owner=False, allow_grantee=False)`) | metadata only: kind, ref, label, config, updated_at, updated_by |
| `PUT /{agent_id}/credentials/{kind}/{ref}` | owner, `require_session_token` | body `{value, config?}`; 204 |
| `DELETE /{agent_id}/credentials/{kind}/{ref}` | owner, `require_session_token` | 204 / 404 |

Validation: `kind=mcp_source` → the source exists, its `auth_method` is
`bearer` or `basic` (OAuth sources are refused `409 oauth_source_not_supported`),
and the source is reachable by the agent's connection scope.
`kind=git` → `ref` is a known host alias (only `github.com` initially, §D),
`config.allowed_repos` is a non-empty list of `owner/repo` or `owner/*`.
Vault key missing → `409 vault_key_not_configured` (existing convention).
Audit actions `agent.credential.set`, `agent.credential.delete`,
`agent.credential.read` (the list). Triple-surface: REST + CLI; MCP is
exempt by design ("credential provisioning stays human-witnessed").

CLI: `agnes agent credential list <slug>`,
`agnes agent credential set <slug> --mcp-source <id> [--value …|stdin]`,
`agnes agent credential set <slug> --git-host github.com --allow-repo org/repo …`,
`agnes agent credential remove <slug> (--mcp-source <id> | --git-host <h>)`.

### Resolution (the behavioural change)

`connectors/mcp/client.py`: `call_tool_async`, `call_tool`, `list_tools(_async)`
gain `caller_agent_id: Optional[str] = None`, threaded to
`_lookup_secret_for_source(source, *, caller_user_id, caller_agent_id)`.
New first rule: **if `caller_agent_id` is set and
`agent_credentials_repo().get_secret(agent_id, 'mcp_source', source.id)`
returns a value, use it** — regardless of the source's `scope`. Otherwise the
existing chain runs unchanged. `enforce_per_user_credential(source, user_id,
agent_id=None)` treats an agent credential as satisfying a `per_user` source.

Agent id must reach the forward on every path:
- REST passthrough (`app/api/mcp_passthrough.py`): `authority.agent_id`
  when the caller is an `AgentPrincipal`; **plus** the passthrough-agent case
  (an agent with all four modes `'all'` gets a plain owner JWT from the
  broker's `_mint_identity_jwt`): resolve the agent from the token's
  `chat_session_id` → `chat_sessions.agent_id`. Implement once, in
  `caller_authority()` or a sibling helper, so both routes agree.
- Kai engine MCP (`app/api/kai.py` `/api/kai/mcp`): same helper.
- The SSE / Streamable MCP transports refuse restricted principals today;
  unchanged.

Audit: the existing `mcp.passthrough_call` row gains
`credential: "agent"|"user"|"shared"|"env"|"none"` (never the value).

---

## B. Unattended tool approvals

### Storage

PG-only table (Alembic `0149_agent_tool_approvals`):

```
agent_tool_approvals
  agent_id   text NOT NULL FK agents.id ON DELETE CASCADE
  grant_key  text NOT NULL
  created_by text NOT NULL
  created_at timestamptz
  PRIMARY KEY (agent_id, grant_key)
```

`grant_key` grammar (validated on write):
- `tool:<tool_registry.tool_id>` — one passthrough tool,
- `source:<mcp_sources.id>` — every passthrough tool of that source,
- `agnes:<foundation_tool_name>` — an Agnes foundation MCP tool that is not
  already read-only.

Name the table/feature **approvals**, never "grants" — `tool_grants` already
exists and means group authorization.

### API

`GET /api/v1/agents/{agent_id}/tool-approvals` (owner/admin) →
`{approvals: [...keys], available: [{key, label, source, mutating}]}` where
`available` lists the tools the agent can reach under its scope.
`PUT /api/v1/agents/{agent_id}/tool-approvals` (owner, session token) body
`{approvals: [...]}` replaces the set. Audit `agent.tool_approvals.update`.
CLI `agnes agent approvals list|set|add|remove <slug> …`.

### Enforcement

Single insertion point for both chat providers:
`ChatManager._resolve_if_unattended` (`app/chat/manager.py`), after the
existing `Surface.API` / `request_id` / `handle` guards, before the
`UNATTENDED` delivery:

1. Skip plan cards (`frame.plan` / ExitPlanMode) and question frames — never
   auto-approvable.
2. `agent_id` from a new `LiveSession.agent_id` field set in `_spawn_live`.
3. `keys = tool_approval_keys_for_frame(frame["tool"], agent_id)` in a new
   module `app/chat/tool_approvals.py`, which maps the sandbox-facing name
   back to candidate grant keys:
   - native runner: `mcp__agnes__<source_name>.<exposed_name>` (passthrough)
     and `mcp__agnes__<tool>` (foundation);
   - kai engine: whatever `/api/kai/mcp` exposes (raw `exposed_name`) under
     the one server the engine's sandbox registers for the host,
     `mcp__host__<name>` — any other server prefix (a plugin's, the engine's
     own) never inherits an approval; **refuse on ambiguity** (two sources
     exposing the same name → no auto-approval).
4. If any key is approved: audit `chat.approval_auto_allowed`
   `{session_id, request_id, agent_id, tool, grant_key}`, deliver `"allow"`
   through `_deliver_local_approval`, return.
5. Otherwise the existing `UNATTENDED` path.

Attended API sessions (an interactive streaming sink) never reach this
method, so approvals apply only to genuinely unattended runs. The
server-side `check_mutating` still refuses a mutating call whose owner groups
lack `allow_mutating`; the UI must say so next to each mutating tool.

---

## C. Inbound triggers

Supersedes `2026-09-09-agent-operations-surface-design.md` §6 on two points:
the secret is stored **encrypted, not hashed** (an HMAC verifier needs the
key), and the fire URL is keyed on the **trigger id**, not the slug (slugs are
unique per owner only).

### Storage (Alembic `0150_agent_triggers`)

```
agent_triggers
  id                  text PK (uuid4 hex, unguessable)
  agent_id            text NOT NULL FK agents.id ON DELETE CASCADE
  name                text NOT NULL
  verifier            text NOT NULL CHECK in ('agnes','github','linear')
  secret_enc          bytea NOT NULL
  event_filter        text NOT NULL DEFAULT '[]'  -- JSON list of accepted event types; [] = all
  prompt_template     text NOT NULL
  enabled             boolean NOT NULL DEFAULT true
  rate_limit_per_hour integer NOT NULL DEFAULT 60
  last_fired_at, last_status, created_at, updated_at timestamptz / text
  created_by          text NOT NULL
  UNIQUE (agent_id, name)
agent_trigger_deliveries          -- dedupe + history, pruned after 30 days
  trigger_id, delivery_id, received_at, status, run_id
  PRIMARY KEY (trigger_id, delivery_id)
```

### Verifiers

| verifier | signature | timestamp | delivery id | event type |
|---|---|---|---|---|
| `agnes` | `X-Agnes-Signature: sha256=hex(HMAC(secret, f"{ts}.{raw_body}"))` | `X-Agnes-Timestamp` (unix s, ±300 s) | `X-Agnes-Delivery` (optional; else body sha256) | `X-Agnes-Event` |
| `github` | `X-Hub-Signature-256: sha256=hex(HMAC(secret, raw_body))` | — | `X-GitHub-Delivery` | `X-GitHub-Event` + `.action` → `issue_comment.created` |
| `linear` | `Linear-Signature: hex(HMAC(secret, raw_body))` | body `webhookTimestamp` (ms, ±300 s) | `Linear-Delivery` | body `type` + `.action` → `Comment.create` |

Constant-time compare on **bytes** (`hmac.compare_digest(a.encode(), b.encode())`,
the SharePoint lesson). Body read with a 1 MiB cap → 413.

### Routes

Management (owner, session token; list also PAT), under
`/api/v1/agents/{slug}/triggers`: `GET`, `POST` (body `{name, verifier,
prompt_template, event_filter?, rate_limit_per_hour?, secret?}` — `secret`
may be supplied for `github`/`linear` where the provider generates it;
otherwise Agnes generates one and returns it **once**), `PATCH /{id}`,
`DELETE /{id}`, `POST /{id}/rotate-secret`, `GET /{id}/deliveries`.

Public: **`POST /api/v1/triggers/{trigger_id}/fire`** — no session auth, only
the feature flag. Order: flag → trigger exists & enabled (else 404) → body
cap → signature (401 `bad_signature`, audit `agent_trigger.rejected`) →
timestamp window → event filter (non-matching → `202 {"status":"ignored"}`) →
dedupe on delivery id (duplicate → `202 {"status":"duplicate","run_id"}`) →
per-trigger rate limit (429) → render prompt → enqueue → `202 {"status":
"accepted","run_id"}`. Never returns the answer.

Prompt rendering: Jinja2 `SandboxedEnvironment`, variables `payload`
(parsed JSON), `event`, `delivery_id`, `trigger` (name); rendered size cap
32 KiB. The rendered prompt wraps the payload-derived text in an explicit
"untrusted external content" fence so the agent's system prompt can refer to
it.

Dispatch mirrors schedules: enqueue `agent_response` as the **agent owner**
(`owner_user_id`, `owner_email`), `metadata {trigger:"agent_trigger",
trigger_id, delivery_id, event}`, `idempotency_key =
f"agent-trigger:{trigger_id}:{delivery_id}"`, then `open_run(trigger_kind=
"webhook", trigger_ref=trigger_id)` and `reconcile_run_with_job`.

Gate: `agents.inbound_triggers.enabled` (instance config, default `false`;
env `AGNES_AGENT_INBOUND_TRIGGERS_ENABLED`). Public-route ratchets:
`tests/test_route_auth_guard.py` `_EXEMPT`, `app/main.py`
`_PUBLIC_API_PATHS`, `tests/test_api_design_rules.py`. Audit
`agent_trigger.create|update|delete|rotate_secret|fire|rejected`.
CLI `agnes agent trigger list|create|delete|rotate|deliveries`.

---

## D. Git broker for agents

A sandbox reaches GitHub over smart-HTTP through the broker, with the agent's
`git` credential injected server-side.

- Route: `GET|POST /api/broker/git/{host}/{owner}/{repo}.git/{path}` where
  `path ∈ {info/refs, git-upload-pack, git-receive-pack}` and
  `host ∈ GIT_HOSTS = {"github.com": "https://github.com"}` (a constant map;
  new hosts are a code change, never config).
- Ticket scope `git` (native relay) and `kai_git` (kai engine tickets).
- Identity: the ticket's session **must** belong to an agent with a
  `git/<host>` credential; `owner/repo` must match `config.allowed_repos`
  (fnmatch on `owner/*`). Otherwise 403 `git_repo_not_allowed` /
  `git_credential_missing`. A co-session is refused.
- Upstream auth: `Authorization: Basic base64("x-access-token:<secret>")`.
  Only `Content-Type`, `Accept`, `Git-Protocol`, `Content-Encoding` forwarded.
  **Streamed** both ways (`httpx` stream, no full buffering). No redirects.
- Audit `agent.git.fetch` (upload-pack) and `agent.git.push` (receive-pack)
  with `{agent_id, host, repo}`.
- Native runner: relay prefix `/git` (transparent, streamed) → scope `git`;
  runner sets `AGNES_GIT_BASE=http://127.0.0.1:{port}/git` and
  `GIT_CONFIG_*` env so `https://github.com/` rewrites to
  `$AGNES_GIT_BASE/github.com/`; the `git` ticket is minted only for agent
  sessions with a git credential.
- Kai engine: `/api/kai/tickets` additionally returns `git` (scope
  `kai_git`) under the same condition; the engine side is §F.

---

## E. Agent execution profile (Agnes side)

PG-only table (Alembic `0151_agent_execution_profiles`):

```
agent_execution_profiles
  agent_id        text PK FK agents.id ON DELETE CASCADE
  sandbox_template text NULL      -- must be in agents.execution.allowed_templates
  egress_allow    text NOT NULL DEFAULT '[]'  -- JSON host list, each must match agents.execution.allowed_egress_hosts
  max_turns       integer NULL
  tool_timeout_s  integer NULL
  run_budget_usd  numeric NULL
  updated_by, updated_at
```

Admin policy in `instance.yaml` `agents.execution`: `allowed_templates`
(list of names; each maps to an image/E2B template via the engine or
`chat.docker_images`), `allowed_egress_hosts` (glob patterns),
`max_turns_ceiling` (default 200), `tool_timeout_s_ceiling` (default 3600),
`run_budget_usd_ceiling` (default 50). Values above a ceiling are refused
`422`.

API `GET|PUT /api/v1/agents/{agent_id}/execution-profile` (owner; admin may
read). CLI `agnes agent profile show|set <slug> --max-turns …`.

Enforcement:
- `run_budget_usd` — at the broker (`anthropic_proxy`, next to
  `check_budget`): sum of `llm_calls.cost_usd` for this chat session ≥ cap →
  `429 run_budget_exhausted` (provider-agnostic; both native and kai go
  through the broker).
- `max_turns`, `tool_timeout_s` — native runner via env
  (`AGNES_MAX_TURNS`, per-agent override of `per_tool_call_seconds`); kai via
  the engine JWT claim (§F).
- `sandbox_template`, `egress_allow` — kai via the engine claim;
  `services/apps_runner/kai_sandbox_gateway.py` maps `templateID` to an image
  from `KAI_SANDBOX_IMAGES` (JSON name→image, allowlist) instead of ignoring
  it; native docker provider picks `chat.docker_images[template]` when set.
  `egress_allow` on the native provider is documented as unsupported.
- `mint_engine_session_token` adds claim
  `sandbox_profile: {template, allow_out, max_turns, tool_timeout_ms,
  turn_budget_usd}` (omitted when the agent has no profile).

---

## F. Kai engine (keboola/ui `apps/kai-agent`)

Minimal changes, all behind the new optional claim so an old Agnes keeps
working:
1. JWT `claimsSchema` accepts `sandbox_profile`; thread it into
   `handlePostChat` / `handlePrepareChat` as `ChatHandlerOptions.sandboxProfile`.
2. `GetOrCreateOptions.template` — `profile.template ?? backend.template`,
   checked against `SANDBOX_TEMPLATE_ALLOWLIST`; persisted on the chat row so
   reconnect uses the same template.
3. `buildSandboxNetwork(profile)` — per-chat `allowOut` merged with the
   broker host, e2b backend only; the keboola/gateway backend keeps
   `allowPublicTraffic:false`.
4. `SDK_MAX_TURNS`, tool timeout (`BASH_DEFAULT_TIMEOUT_MS`,
   `BASH_MAX_TIMEOUT_MS`, `MCP_TOOL_TIMEOUT`) from the profile via the
   sandbox env; per-turn spend fuse from `turn_budget_usd`.
5. Egress scope `git`: `EGRESS_SCOPES` + jwt `ticketResponseSchema.git` +
   upstream `HOST_BROKER_GIT_URL`; the sandbox gets `GIT_BROKER_BASE` and the
   same `insteadOf` rewrite as the native runner.

---

## G. External outcomes for session analysis (retrospective loop)

- Alembic `0152_feedback_external_outcome`: `chat_message_feedback` gains
  `source text NOT NULL DEFAULT 'user'` (`'user'|'external_outcome'`) and
  `external_ref text NULL`.
- `SUCCESS_SIGNAL_SOURCES` gains `external_outcome`; reconcile ladder becomes
  explicit human feedback → **external outcome** → recorded error → abrupt
  termination → long engaged → LLM verdict. Human thumbs still win.
- `POST /api/v1/agents/{agent_id}/runs/{run_id}/outcome` body `{result:
  "success"|"failure", kind: "pr_merged"|"pr_closed"|"reverted"|"reopened"|
  "custom", url?, note?}` — owner session/PAT or that agent's own PAT.
  Writes a feedback row on the run's session's last turn with
  `user_id="external:<run_id>:<kind>"`, `source='external_outcome'`, and merges
  `{external_outcome: …}` into `agent_runs.outcome_json`. Idempotent per
  `(run_id, kind)`. Audit `agent.run_outcome.record`.
- MCP foundation tool `agent_run_report_outcome` + CLI
  `agnes agent run outcome <run_id> …`, so a retrospective agent (a schedule
  on the same or a sibling agent) can close the loop.
- The existing late-feedback sweep picks the row up with no LLM call.
- `docs/session-analysis.md` + a retrospective recipe in the agents docs:
  daily schedule "review PRs closed since yesterday, report outcomes,
  propose memories (`memory_write_mode=propose`)", weekly "summarize
  recurring failures, propose skill/prompt changes".

---

## H. UI (`/agents` builder)

New builder sections, same `section(...)` / `BuilderShell` pattern as
Schedules, owner-only (hidden for shared agents), design-system tokens only:

1. **Credentials** — list bindings (kind, target, updated), add/replace with a
   password field (write-only; never re-displayed), remove; git bindings edit
   `allowed_repos`.
2. **Unattended approvals** — inside Capabilities: per reachable tool a toggle
   "Run without asking in unattended runs", mutating tools flagged, with the
   `allow_mutating` caveat.
3. **Triggers** — list, create (verifier select, prompt template editor with
   variable hints, event filter), secret shown once with copy button, fire URL
   copy, enable/disable, rotate, recent deliveries.
4. **Execution** — template select (from allowlist), egress hosts, max turns,
   tool timeout, run budget, with ceilings shown.
5. **Runs** — recent `agent_runs` for the agent (status, trigger, cost,
   started, link to the session transcript), the "see what it is doing" gap.

---

## I. End-to-end test

`tests/e2e/test_autonomous_agent_flow.py`, gated `AGNES_E2E=1` +
`AGNES_E2E_FAKE_AGENT=1`, on a compose variant with Postgres
(`docker-compose.e2e.pg.yml`, pattern from `docker-compose.postgres.yml`) and
a mock MCP server (`tests/e2e/mock_github_mcp.py`, FastMCP streamable-HTTP,
records calls and the bearer token it saw). The fake agent loop gains a
scripted `__mcp_call__:<tool>:<json>` trigger. Flow:

1. admin registers the mock MCP source (bearer), grants the tool to a group
   with `allow_mutating`;
2. owner creates an agent, stores an agent credential for the source,
   approves the tool for unattended runs, creates an `agnes`-verifier trigger;
3. the test POSTs a signed webhook → 202 with `run_id`;
4. the run completes; the mock server saw **the agent's token, not the
   owner's**; an unsigned or replayed delivery is refused/deduped;
5. without the approval the same call is denied (unattended);
6. `POST …/outcome` records `pr_merged`; `agent_runs.outcome_json` carries it;
7. Playwright smoke: the five builder sections render for the owner.

Plus a real-LLM variant behind `AGNES_E2E_ANTHROPIC=1` (manual).

---

## Delivery plan

Wave 1 (parallel, independent): A, B, C, E, G (Agnes) and F (engine, separate
repo). Migrations are pre-numbered 0148–0152 (renumbered after main took 0145–0147); each builder writes
`down_revision="0144_session_saved_views"` and the integrator re-chains them
in number order.
Wave 2: D (needs A), H (needs A, B, C, E, G).
Wave 3: I, docs, Devin/`/agnes-review`.
