# Agent credentials

An agent can hold credentials **of its own** — a bot token for an MCP source,
a token for a git host — so that an unattended run (a schedule, an inbound
trigger) acts under the agent's identity instead of borrowing its owner's.
Without one, an agent forwards every upstream call under its owner's
credential, exactly as before.

Design: `docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md` §A.
API reference: [`api-reference.md`](api-reference.md) → *agent credential vault*.

## Requirements

- **Postgres app-state.** The vault is Postgres-only; on the DuckDB app-state
  backend the routes answer `501 requires_postgres_backend` and forwards keep
  using the owner's credential.
- **`AGNES_VAULT_KEY`** set on the server. Values are Fernet-encrypted at rest
  with the same key as every other vault secret; without it a write is refused
  with `409 vault_key_not_configured`.

## Binding kinds

| kind | ref | config | used by |
|---|---|---|---|
| `mcp_source` | an MCP source id | none | passthrough MCP calls to that source |
| `git` | a git host alias — `github.com` only | `{"allowed_repos": ["org/repo", "org/*"]}` — each entry a literal repository or a whole owner | the git broker (a later work item) |

An `mcp_source` credential is accepted only for a source that authenticates
with `bearer` or `basic` (an OAuth source authenticates per user and is
refused), and only when the source is inside the agent's connection scope.

## Managing credentials

Only the agent's **owner**, from an **interactive session**, can store, rotate
or remove a credential. An admin may list another user's agent's bindings but
not change them; a user the agent is shared with cannot see them at all. No
PAT, no agent-session token, and no token a sandbox runs under is accepted —
and there is no MCP tool, by design: an agent must never be able to provision
or enumerate its own credentials.

```bash
agnes agent credential list coder
agnes agent credential set coder --mcp-source src_tickets          # value from stdin / hidden prompt
agnes agent credential set coder --git-host github.com \
    --allow-repo acme/app --allow-repo tools-org/*                 # repeat --allow-repo
agnes agent credential remove coder --mcp-source src_tickets --yes
```

The value is write-only: it is never returned (not even to the owner), never
logged, and never written to an audit row. Rotating is `set` again. Deleting
the agent deletes its credentials.

## What changes at call time

When a passthrough MCP call runs for an agent that holds an `mcp_source`
credential for the tool's source, the upstream sees **the agent's
credential** — regardless of the source's `scope`. For a `per_user` source
the agent's credential also counts as "connected", so the call is not refused
for a missing personal token. Every other gate is unchanged: tool grants,
`allow_mutating`, the agent's connection scope, rate limits, PII redaction.

This applies wherever the agent's calls are forwarded: the REST passthrough
(`POST /api/mcp/passthrough/tools/{tool_id}/call`, which the native chat
sandbox reaches through the secret broker) and the Streamable MCP transport
that the embedded engine's `/api/kai/mcp` bridge uses. The agent is resolved
from the calling token — a scope-limited agent's session token, or, for an
agent with every scope mode `all`, from the chat session the owner token was
minted for.

The `mcp.passthrough_call` audit row records which credential rode:
`credential: agent | user | shared | env | none`.

A stored value is bound to its own row (agent, kind, target) inside the
ciphertext: a value copied onto another row reads as no credential, and the
server logs an error naming the row.
