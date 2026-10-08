# Running the real kai-agent engine locally

The scripted stub engine ([`kai-agent-local-dev.md`](kai-agent-local-dev.md))
proves the protocol; it cannot prove the round trip. When you need a real model
loop — tickets, the workspace fetch, the brokered LLM and MCP calls, a sandbox
actually running tools — run the engine itself from its source tree
(`apps/kai-agent` in the private `keboola/ui` repository) against your local
Agnes. Reach for it when a stub result is not enough; it does not replace the
stub.

## Topology

| Piece | Where | Port | Notes |
|---|---|---|---|
| Agnes | this checkout, `uvicorn` | 8000 | env below; `--host 0.0.0.0` |
| kai-agent engine | `apps/kai-agent`, run with `tsx` | 3000 | `HOST_MODULE=jwt`; the engine's own dev default is 3001, so set `PORT=3000` |
| Engine Postgres | `pnpm db:up` in `apps/kai-agent` (compose, container `kai-agent-postgres`) | 5433 | db `kai_agent_db`, user and password `postgres` |
| Sandboxes | hosted E2B | — | the engine's `e2b` backend |
| Tunnel | `ngrok http 8000` | 4040 (inspector API) | an E2B sandbox runs on the internet and must reach the broker and `/api/kai/mcp` |

The local sandbox gateway (the `docker` backend under
[`cloud-chat.md` → *Sandbox backend: E2B or local Docker*](cloud-chat.md#sandbox-backend-e2b-or-local-docker)) would remove the E2B
account and the tunnel, but it needs a `kai-sandbox` image built from the
private `kai-sandbox-image` repository; hosted E2B is the quicker route for a
one-off session.

Hosted E2B does not force a port: the sandbox reaches Agnes only through the
tunnel, and the engine reaches it on loopback. Whatever port Agnes listens on,
the tunnel target and the engine's two loopback URLs (below) must all name it.
The examples use 8000; if your normal dev server already holds it, stop that
first or pick another port everywhere.

## Engine environment

Start the tunnel **before** writing this file: the engine reads its env once at
boot, and ngrok's free tier gives the tunnel a new hostname on every restart —
a restarted tunnel means editing both broker URLs and restarting the engine.

> **Before you run `ngrok`:** a `LOCAL_DEV_MODE=1` Agnes signs in every visitor
> as admin, and the tunnel puts that server on the public internet for as long
> as it runs — see *Pitfalls* below before you start it.

Keep the engine env in a separate file, e.g. `apps/kai-agent/.env.agnes` — the engine's
existing `.env` configures the Keboola host and should stay as it is. The
non-secret lines:

```bash
HOST_MODULE=jwt
PORT=3000
POSTGRES_URL=postgresql://postgres:postgres@localhost:5433/kai_agent_db
HOST_JWT_ISSUER=agnes
HOST_JWT_AUDIENCE=kai-agent
HOST_AGENT_IDENTITY=Agnes local dev
HOST_BROKER_TICKET_URL=http://127.0.0.1:8000/api/kai/tickets
HOST_WORKSPACE_URL=http://127.0.0.1:8000/api/kai/workspace
HOST_BROKER_LLM_URL=<tunnel>/api/broker/anthropic
HOST_BROKER_MCP_URL=<tunnel>/api/kai/mcp
CLOUD_LLM_PROVIDER=anthropic
ANTHROPIC_UPSTREAM_URL=https://api.anthropic.com
SANDBOX_BACKEND_DEFAULT=e2b
```

The ticket and workspace URLs are called by the engine itself, so loopback is
fine; the broker URLs are handed to the sandbox, so they take the tunnel
origin. Read that from the ngrok inspector:
`curl -s http://127.0.0.1:4040/api/tunnels | jq -r '.tunnels[0].public_url'`.

The three secrets, appended by redirection so no value is ever printed:

- `HOST_JWT_SECRET` — generate one (`openssl rand -hex 32`) and keep it in a
  file. The engine requires at least 32 characters, so the stub's
  `local-dev-secret` is refused. The same value goes to Agnes as
  `KAI_HOST_JWT_SECRET`.
- `ANTHROPIC_UPSTREAM_API_KEY` — your Agnes `ANTHROPIC_API_KEY` under the
  engine's name:
  `sed -n 's/^ANTHROPIC_API_KEY=/ANTHROPIC_UPSTREAM_API_KEY=/p' <agnes>/.env >> .env.agnes`.
  The engine uses it only for chat titles; the model loop goes through the
  Agnes broker.
- `E2B_API_KEY` — the engine's own `.env` usually holds the team key:
  `grep '^E2B_API_KEY=' .env >> .env.agnes`.

Then, in `apps/kai-agent`:

```bash
pnpm db:up
node --import tsx --env-file=.env.agnes src/db/migrate.ts   # "already exists, skipping" notices are fine
pnpm exec tsx --env-file=.env.agnes src/index.ts            # background it, log to a file
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/health   # 200
```

Boot fails fast and names any variable it is missing. Use `/health`, not
`/api/health` (that one needs auth and answers 401). Run `tsx` without `watch`
(unlike `pnpm dev`): an edit anywhere in the monorepo would otherwise restart
the engine mid-turn.

## Agnes environment

Add these to the process environment of your usual `uvicorn` command (see
[`local-development.md`](local-development.md)). Explicit process env wins over
`--env-file` and over `chat.provider` in `instance.yaml`, so nothing on disk
needs editing:

```bash
AGNES_CHAT_ENABLED=true \
AGNES_CHAT_PROVIDER=kai-agent \
AGNES_CHAT_KAI_AGENT_URL=http://127.0.0.1:3000 \
KAI_HOST_JWT_SECRET="$(cat <path-to-jwt-secret>)" \
KAI_BROKER_MCP_ENABLED=true \
  .venv/bin/uvicorn app.main:app --env-file .env --host 0.0.0.0 --port 8000
```

`AGNES_CHAT_ENABLED` is required explicitly: `chat.enabled` defaults to
`false`, and the shipped `config/instance.yaml.example` sets it that way too
(`chat: enabled: false`). Without the env override the provider is selected
but `ChatManager` never starts and `/chat` stays unavailable — the env wins
over whatever `instance.yaml` says, so it works whether or not you've edited
the example's `chat:` block.

Not needed on this route: `KAI_TENANT_ID` (its default is fine), a
`SERVER_URL` override for `/api/kai/mcp`, the apps-runner sidecar (only the
`docker` sandbox backend uses it), and `E2B_EGRESS_ALLOW_OUT` on the engine
(unset, it only logs a boot warning). `KAI_BROKER_MCP_ENABLED=true` plus the
tunnelled `HOST_BROKER_MCP_URL` is what puts `mcp__host__whoami` in the
agent's tool list — a quick check that the MCP leg works. Confirm the wiring in the startup log:
`ChatManager started (provider=kai-agent, engine=http://127.0.0.1:3000, ...)`.

`AGNES_MCP_INTERNAL_URL` is the origin Agnes calls for its own MCP self-calls,
and it defaults to `http://localhost:8000`. When another Agnes holds port 8000
on the machine, those calls reach the wrong instance and fail with `401`. Set
it to this dev server's own origin, for example
`AGNES_MCP_INTERNAL_URL=http://127.0.0.1:8001` when it listens on 8001. Set it in
the process environment of the `uvicorn` command above, before the server
starts: the MCP routes read it at import, and it is not an `instance.yaml` key.

Running this from a second worktree against a Postgres the main checkout also
uses? Check that the two agree on `migrations/` first
(`git diff --name-only <main-checkout-HEAD> HEAD -- migrations/` is empty) —
booting runs the Alembic upgrade on the shared database. A worktree has no
`config/instance.yaml` of its own either, so point `CONFIG_DIR` at the main
checkout's `config/`.

## Pitfalls

- **The tunnel exposes your dev server.** A `LOCAL_DEV_MODE=1` server signs
  every visitor in as an admin, and ngrok publishes it at a public URL for as
  long as it runs. Keep sessions short and stop the tunnel first when you are
  done.
- **Chat settings come from the writable overlay, not from `CONFIG_DIR`.**
  The chat settings that `load_chat_config` resolves — the provider, the
  engine URL, `enabled` and the memory limits among them — are read from
  `${STATE_DIR:-$DATA_DIR/state}/instance.yaml`, the overlay
  `/admin/server-config` writes, and never from the static
  `config/instance.yaml` that `CONFIG_DIR` points at. A `chat:` block edited in
  the static file, or in the main checkout's `config/` when `CONFIG_DIR` points
  there from a worktree, changes none of them. The exception is
  `chat.concurrency_per_user`, which is read at session creation from the
  merged static and overlay configuration. Use the process environment shown
  above (`AGNES_CHAT_*`, which wins over both files), or write the overlay.
- **A worktree shares the main checkout's overlay unless you separate it.**
  `scripts/dev/worktree-link-shared.sh` links `data/` back to the main
  checkout, so with the default `STATE_DIR` both use the same
  `data/state/instance.yaml`, and a chat setting written in one changes the
  other. Give the worktree its own `STATE_DIR` (or `DATA_DIR`) before writing
  its overlay.
- **The two providers name the HTTP foundation tools differently.** Here they
  are `mcp__host__<tool>` (`whoami`, …); under `provider: docker` the same
  surface is the `agnes-foundation` server, `mcp__agnes-foundation__<tool>`,
  next to the stdio `agnes` server whose tool set stays frozen (#1707,
  decision 8; [ADR 0012](adr/0012-native-sandbox-foundation-mcp.md)). On the
  docker provider `admin_*` tools answer `403 Admin access required` even for
  an admin.

## Teardown

1. Stop ngrok — first, for the reason above.
2. Stop the engine; `pnpm db:down` if you want its Postgres gone too.
3. Stop the Agnes server started with the kai-agent env and start your normal
   one again.
4. Sandboxes the engine left running on E2B: the key is the **team** key, so
   `e2b sandbox list` shows every developer's `kai-agent` sandboxes, and a
   kill filtered by template takes theirs down with yours. The engine stamps
   each sandbox with `userId`, `projectId` and `chatId` (the Metadata column
   of the listing). The engine pauses idle sandboxes and the listing shows
   only running ones by default, so ask for both states. List yours, check
   that every row's `projectId` is this stack's (`agnes` in the setup above),
   and kill those ids one by one — never pipe a listing into `kill`:

   ```bash
   e2b sandbox list -s running,paused -m userId=<your-email>
   e2b sandbox kill <sandbox-id>
   ```
