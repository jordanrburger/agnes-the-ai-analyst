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
| `git` | a git host alias — `github.com` only | `{"allowed_repos": ["org/repo", "org/*"]}` — each entry a literal repository or a whole owner; optionally `"github_app": {"app_id", "installation_id"}` (see [GitHub App credential](#github-app-credential)) | the [git broker](#git-broker) |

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
agnes agent credential set coder --git-host github.com --allow-repo acme/app \
    --github-app-id 123456 --github-app-installation-id 789 \
    --private-key-file app.private-key.pem                         # a GitHub App, not a token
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
The agent's credential decides what the upstream sees, never who may call: when
someone other than the owner drives the agent, the call also needs that
person's own tool grant, and their own `allow_mutating` grant for a tool that
changes data.

An OAuth source is the exception. It is always called with a person's own
sign-in, so an agent uses its owner's there and an agent credential is never
sent.

An agent's credential belongs to the address and the sign-in method it was
stored for. When an admin changes the URL an http or sse source is called at
(a stdio source turned http or sse included), switches the source to or from
OAuth, or deletes it, every agent's credential for that source is removed. On
an update the removal commits in the same Postgres transaction as the source
row, together with the removal of the source's shared secret, personal tokens
and OAuth sign-ins, so no call sees the new address with an old credential.
Saving a personal token or the shared secret is ordered against the change in
the same way as saving an agent's credential. Storing a
credential holds a shared lock on the source row while it checks the source
and writes: a credential committed before such a change is removed by it, and
a save that was in flight during the change is refused with
`409 mcp_source_changed`, because the address or sign-in method is no longer
the one the save was checked against. The `mcp_source.update` audit row lists
`agent_credentials` in `purged_kinds` when any were removed.

On any other source the agent's credential is sent even when its owner holds
a credential of their own for it. When the upstream refuses it (HTTP 401 or
403, or a Slack authentication error inside a tool result), the call fails
with a message that names the agent's own credential, not the owner's
sign-in: reconnecting a sign-in cannot help while the agent's credential
exists. The message gives the owner the command that removes it
(`agnes agent credential remove <agent> --mcp-source <source id>`), after which
the next call uses the source's usual credential, and
`agnes agent credential set` to replace it. Someone the agent is shared with
sees neither the binding nor the commands, only that the credential the agent
uses was rejected and that the agent's owner should check it.

This applies wherever the agent's calls are forwarded: the REST passthrough
(`POST /api/mcp/passthrough/tools/{tool_id}/call`, which the chat
sandbox reaches through the secret broker) and the Streamable MCP transport
behind the foundation bridge. The agent is resolved
from the calling token — a scope-limited agent's session token, or, for an
agent with every scope mode `all`, from the chat session the owner token was
minted for.

The `mcp.passthrough_call` audit row records which credential rode:
`credential: agent | user | shared | env | none`.

A stored value is bound to its own row (agent, kind, target) inside the
ciphertext: a value copied onto another row reads as no credential, and the
server logs an error naming the row.

## Git broker

An agent that holds a `git` credential can clone, fetch and push over HTTPS
from its sandbox **without the token ever entering the sandbox**. Git
smart-HTTP goes to the Agnes server's broker, which attaches the agent's
credential server-side and forwards to the host.

Design: `docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md` §D.

**Route.** `GET|POST /api/broker/git/{host}/{owner}/{repo}/{path}` — `repo`
with or without a `.git` suffix; `path` is one of `info/refs` (GET, with
`service=git-upload-pack` or `service=git-receive-pack`), `git-upload-pack`
(POST) or `git-receive-pack` (POST). Nothing else is reachable — no dumb
protocol, no LFS, no REST API. `host` is `github.com` only; a new host is a
code change, never configuration.

**Who may use it.** The request carries a broker ticket, never a user token:
scope `git`. The ticket's
chat session must run a **live agent** that holds a `git` credential for the
host, and `owner/repo` must match the binding's `allowed_repos` (a literal
`owner/repo`, or `owner/*` for a whole owner; case-insensitive). Refusals:

| Status | `detail` | Meaning |
|---|---|---|
| 401 | `ticket_scope_mismatch` | a ticket of another scope (`main`, `mcp`, …) |
| 403 | `git_credential_missing` | no agent on the session, a deleted agent, or no `git` credential for the host (always the answer on the DuckDB app-state backend) |
| 403 | `git_repo_not_allowed` | the repository is outside `allowed_repos` |
| 403 | `git_github_app_disabled` | the credential is a GitHub App and `features.agent_git_github_app` is off |
| 413 | `git_request_too_large` | the request body passed the broker's cap (512 MiB) |
| 502 | `git_app_auth_failed` | GitHub refused the App's ID and key (the key was revoked, or belongs to another App) |
| 502 | `git_app_not_installed` | the installation no longer exists (the App was uninstalled from the owner) |
| 502 | `git_app_repo_not_installed` | the repository is not among the installation's selected repositories |
| 502 | `git_app_unavailable` / `git_app_rejected` | GitHub could not be reached, or refused the token request for another reason |
| 502 | `git_upstream_auth_failed` / `git_upstream_redirect` / `git_upstream_unreachable` | the host refused the token, redirected, or could not be reached |

**What the host sees.** `Authorization: Basic base64("x-access-token:<token>")`
— the form GitHub accepts for both fine-grained and installation tokens —
plus only `Content-Type`, `Accept`, `Git-Protocol` and `Content-Encoding` from
the sandbox's request and a fixed `User-Agent: agnes-git-broker`. Redirects are
not followed. Both directions are streamed, so a large clone or push is never
held in memory. The token is never logged, never put in a URL, and never
returned — an upstream `401` reaches git as a `502` without its
`WWW-Authenticate`.

**Audit.** Every call (and every refusal after the ticket resolved) writes one
row: `agent.git.fetch` for `upload-pack` (clone, fetch, pull) and
`agent.git.push` for `receive-pack`, with `{agent_id, host, repo, status}` —
never the token, never a ref or pack content. A call made with a GitHub App
credential adds `auth: github_app`.

### GitHub App credential

A `git` credential can be a GitHub App instead of a token. Behind the rollout
switch `features.agent_git_github_app` (off by default; with it off a write is
refused with `409 github_app_credentials_disabled`).

**Install the App first.** A GitHub App does nothing until it is installed on
the organization (or user) that owns the repositories: open
`https://github.com/apps/<app-slug>/installations/new`, pick the owner, and
either all repositories or the ones the agent should reach. Creating the App,
or being its owner, is not an installation. This is the step most often
missed, so `credential set` checks it.

The value is the App's PEM private key, and the config names the App and its
installation on the repository owner:

```json
{"allowed_repos": ["acme/app"], "github_app": {"app_id": "123456", "installation_id": 789}}
```

`app_id` is the App's numeric ID or its client ID; the installation ID is the
number at the end of the installation's settings URL
(`github.com/organizations/<org>/settings/installations/<id>`). The key must be
an unencrypted RSA key, as GitHub generates it.

Before storing it, the server asks GitHub about the App and the installation
with the key, and refuses:

| Status | `code` | Meaning |
|---|---|---|
| 409 | `github_app_credentials_disabled` | `features.agent_git_github_app` is off |
| 422 | `invalid_config` | the value is not an RSA PEM key, or the IDs are malformed |
| 422 | `github_app_auth_failed` | GitHub refused the App ID and key: they belong to different Apps |
| 422 | `github_app_not_installed` | no installation with that ID; the message carries the App's install link |
| 422 | `github_app_owner_mismatch` | an `allowed_repos` owner is not the installation's owner (one credential holds one installation) |
| 502 | `github_unavailable` / `github_app_check_failed` | GitHub could not be reached, or refused the check |

Repositories the installation does not include are not checked here (an
`owner/*` entry has nothing to compare against); the broker refuses them with
`git_app_repo_not_installed`.

For each request the broker signs a JWT with the key (valid 10 minutes) and
asks `POST https://api.github.com/app/installations/{id}/access_tokens` for an
installation token limited to the one repository of the request and to
`contents: write`, whatever else the App may do. The token is kept in memory
until five minutes before it expires and is then minted again; a rotated key
starts a new one. The host then sees the installation token in the same
`x-access-token` form as a stored token.

Why an App rather than a personal or machine-user token: nothing long-lived is
stored (the key never leaves the server, the token lasts an hour), no person's
account or seat is involved, and pushes are attributed to the App (`<app>[bot]`).

### Native chat sandbox

When the session's agent holds a git credential, the manager mints a `git`
ticket alongside the sandbox's other tickets and spawns the runner with
`AGNES_GIT_BROKER=1`. The runner then points git at its loopback relay:

- `AGNES_GIT_BASE=http://127.0.0.1:<port>/git`
- `GIT_CONFIG_COUNT` / `GIT_CONFIG_KEY_n` / `GIT_CONFIG_VALUE_n` setting
  `url.$AGNES_GIT_BASE/github.com/.insteadOf=https://github.com/` (an existing
  `GIT_CONFIG_COUNT` is extended, not replaced)
- `GIT_TERMINAL_PROMPT=0`, so a refused call fails instead of prompting

so an ordinary `git clone https://github.com/org/repo` goes through the relay's
`/git` leg (which swaps in the ticket) to the broker. The in-sandbox egress
hook admits the rewritten host for the same reason. Sessions whose agent holds
no git credential get none of this — no ticket, no env, no rewrite.
