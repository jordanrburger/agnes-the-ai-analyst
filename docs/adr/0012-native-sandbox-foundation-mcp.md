---
status: accepted
---

# The docker sandbox reaches the HTTP foundation MCP tools through the relay, on a ticket scope only that route accepts

The HTTP foundation MCP surface (`app/api/mcp/foundation_tools.py`, served on
`/api/mcp/http`) is where agent-facing tools are added, and the stdio
`agnes mcp` server stays closed ([#1707](https://github.com/keboola/agnes-the-ai-analyst/issues/1707)
decision 8, pinned by `STDIO_TOOL_NAMES`). The embedded `kai-agent` engine
reaches the HTTP surface through `/api/kai/mcp` on its own `kai_mcp` ticket
scope; a native `docker` sandbox held no credential the HTTP transport
accepts, so its agent never saw `whoami` or any tool added since the stdio set
froze ([#2900](https://github.com/keboola/agnes-the-ai-analyst/issues/2900)).

The docker sandbox now gets the same surface. The relay's `/agnes-foundation`
prefix carries a fifth ticket, scope `foundation_mcp`, to
`POST /api/broker/agnes-foundation`, which accepts that scope and no other,
and which no other broker or kai route accepts. The route forwards the
Streamable-HTTP request over the same streamed self-call `/api/kai/mcp` uses.
The runner registers it as a second SDK server, `agnes-foundation`, beside the
stdio `agnes` server, which keeps its local tools and its tool set unchanged.
Codex goes direct to the hosted HTTP MCP ([#3141](https://github.com/keboola/agnes-the-ai-analyst/pull/3141)),
so the stdio server is not extended for either client and decision 8 stands.

The forwarded request runs as the chat's own user, with the identity the
`agnes-api` replay already gives it (`scope=chat`, stack data surface): a
scope-limited agent session or an all-`'all'` agent whose session user is not
its owner runs as the live `AgentPrincipal`. One
thing differs from the kai path: the brokered token carries no admin
authority at all. The native broker has never replayed an admin mutation for
a sandbox, whoever the user is; the tools call REST directly and would
otherwise reach admin-gated routes, admin checks inside ordinary routes, and
the Admin group's god-mode on grants under an admin's own identity. The
closure is a claim on the minted token. A middleware reads it at the start of
every request that carries the token and narrows the two choke points every
admin check is built from, `is_user_admin` and `elevation_paused`, for that
token's subject only, the same way a read-only view-as narrows them.
`require_admin` also refuses the claim directly.

## Considered Options

- **Keep the freeze and document it as a provider difference** (option (b) of
  the issue), with `agnes whoami --json` over Bash as the docker answer. Not
  taken: it leaves the sandbox as the one surface without agent-facing tools
  and tells every new tool's author to keep a Bash fallback.
- **Reuse `/api/kai/mcp` and the `kai_mcp` scope for the sandbox.** Rejected:
  that route is gated by the engine switch and deployment secret, and the
  split from the native `mcp` scope exists so no ticket of one provider opens
  the other's surface.
- **Accept the native `mcp` ticket on the foundation route.** Rejected: `mcp`
  already authenticates `/api/broker/agnes-mcp`, a replay of the whole
  non-admin `/api/*` surface. Giving it a second, different door repeats the
  confusion the `kai_mcp` split removed.
- **Refuse the `admin_*` tool names at the route.** Rejected: admin-gated
  tools do not share a prefix, and a name list fails open when a tool is
  added.
- **Serve the foundation tools through the replay envelope.** Rejected: the
  Streamable transport answers as an event stream, which the envelope
  buffers.

## Consequences

- Native tickets are now `main`, `mcp`, `data_apps`, `git` and
  `foundation_mcp`; the ticket TTL, the session sweep and the resume path
  treat the new scope like the others.
- The runner's approval gate keys on the server name. The `agnes-foundation`
  name is reserved against workspace shadowing, and a tool runs unasked only if
  it is on `_READ_ONLY_FOUNDATION_MCP_TOOLS`, a copy of the foundation tools'
  `readOnlyHint` annotations pinned equal by a test. Admin and open-world tools
  are left off it, so they ask.
  Amended 2026-11-30 (TEAG-3166): admin tools annotated read-only are on it
  too, so an admin read runs without a card. They were left off while the chat
  token kept every admin route closed (the card stood in front of a 403). Since
  admin tools can be on for an admin's own agent, the server holds the line: a
  read reaches an admin route only in a conversation with admin tools on, and
  every admin write is held per `chat_admin_policy` whatever the tool's
  annotation, so a wrongly annotated tool opens nothing. The same reads already
  ran without a card through the sandbox CLI. Open-world tools stay off.
  Amended 2026-11-20 (#7171): the gate still asks for every connected-service
  (passthrough) tool on either server, but the chat manager answers that
  request `allow` without a card when the name maps to exactly one tool whose
  registry row an admin marked read-only (`mutating = false`,
  `admin_read_only = true`). The decision is on the server and reads the
  registry per request, so the gate's static lists stay unchanged and an
  admin's change applies to the next call. Amended 2026-12-01 (TEAG-1461): the
  rollout switch that gated this is removed; the behaviour is always on.
- A docker agent sees most tools twice, as `mcp__agnes__<tool>` and
  `mcp__agnes-foundation__<tool>`. The stdio copy is the older and stays; the
  duplication is not removed here.
- The `agnes-api`, `agnes-mcp` and data-apps replays mint the same closed
  token for a solo session's own user, so the CLI path cannot reach the admin
  checks the foundation path closes. The one opening is a read-only admin
  route that `chat.broker_admin_reads` lets through: its replay token stays
  open, and the route's own `require_admin` decides as before.
- An admin's docker chat agent acts as a non-admin: `admin_*` tools answer
  `403 Admin access required`, `whoami` reports no admin, and resources reach
  it only through the admin's other groups' grants. An admin acts through the
  web UI or the CLI outside the sandbox. Since TEAG-2262 `whoami` and
  `server_info` also report `person_is_admin`, and the refusal says the chat
  acts without the person's admin rights. The `chat_admin_reads` rollout
  switch lifts the closure for GET and HEAD in the person's own single-person
  web chat only. Writes keep the closure unless the `chat_admin_writes` rollout
  switch is on: then a write in that same chat is classified by the server into
  a category and run, held for a card the person decides in their browser, or
  refused, as the instance policy says. The runner's in-sandbox card stays no
  guarantee, so the server decides
  ([ADR 0019](0019-chat-admin-delegation.md),
  [`RBAC.md`](../RBAC.md#admin-rights-in-a-chat)).
- The surface was first behind a default-on kill switch,
  `chat.foundation_mcp_enabled`. The switch was removed in the 2026-11 switch
  cleanup: the surface is always on.
- The wallet's reported transport (`X-Agnes-Transport`) labels this client
  `native`, as it does the runner's own wallet tools.
