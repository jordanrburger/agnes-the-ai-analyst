# Running `chat.provider: kai-agent` locally

The kai-agent turn engine lives outside this repository, so for a long time
`chat.provider: kai-agent` was the one provider nobody could exercise on a
laptop. The unit tests fake the engine with an in-process httpx transport
(`tests/test_kai_engine_provider.py`), which pins the SSE→frame translation but
never touches the wire, the manager, the WebSocket or the renderer. Everything
downstream of the provider had to be checked by hand, and a whole class of
defect hid in that gap — issue #1504 (tool calls rendered after the answer
instead of at their position) was one of them, plus a failed tool that rendered
with a success tick because the error verdict was being dropped on the frame.

`services/kai_engine_stub` closes the gap: a development stand-in that speaks
the engine's HTTP surface with scripted turns. No model, no Anthropic key, no
database. It is a **protocol fixture**, not a simulator — a turn's shape is
chosen by keyword from your message, so "reproduce the interleaved-tool-call
bug" is a typed sentence rather than a hand-rolled JavaScript injection.

> **Never enable this in a deployed environment.** It answers every turn with a
> canned script. It is gated behind its own compose profile so it cannot appear
> in a stack that did not name it.

## Local processes (no Docker)

Two terminals. The shared `KAI_HOST_JWT_SECRET` must match: the stub verifies
the host-minted session JWT exactly as the real engine does, so a drifted
issuer or a secret with a trailing newline fails here instead of only in an
environment you cannot debug from a laptop.

Terminal 1 — the stub engine:

```bash
KAI_HOST_JWT_SECRET=local-dev-secret KAI_STUB_HOST=127.0.0.1 .venv/bin/python -m services.kai_engine_stub
```

Terminal 2 — Agnes, pointed at it:

```bash
LOCAL_DEV_MODE=1 TESTING=1 AGNES_CHAT_ENABLED=true AGNES_CHAT_PROVIDER=kai-agent AGNES_CHAT_KAI_AGENT_URL=http://127.0.0.1:3000 KAI_HOST_JWT_SECRET=local-dev-secret .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 9000
```

Then open `http://127.0.0.1:9000/chat`. Confirm the wiring in the app's startup
log before you debug anything else:

```
chat.enabled: ChatManager started (provider=kai-agent, engine=http://127.0.0.1:3000, ...)
```

`AGNES_CHAT_KAI_AGENT_URL` exists because the default `chat.kai_agent_url`
names a compose service (`http://kai-agent:3000`) that does not resolve outside
the compose network, and because the local-dev flow deliberately runs without
an `instance.yaml`. It is also how you select the stub over the real engine's
name inside compose (see below). It follows the same env > yaml > default precedence as
`AGNES_CHAT_PROVIDER`.

Both processes are also registered in `.claude/launch.json`
(`kai-engine-stub` and `agnes-dev-kai`) for anyone driving the app through the
Claude Code browser preview.

## Docker Compose

The stub answers to the hostname `kai-agent-stub`. The default
`chat.kai_agent_url` (`http://kai-agent:3000`) names the REAL engine's
service, so point the app at the stub explicitly:

```bash
KAI_HOST_JWT_SECRET=local-dev-secret \
AGNES_CHAT_KAI_AGENT_URL=http://kai-agent-stub:3000 \
  docker compose --profile kai-stub up
```

The stub deliberately does not take the `kai-agent` name: compose merges
same-named services across the files in `COMPOSE_FILE`, so a deployment
overlay defining the real engine would inherit this stub's `command` and run
the real image as the fixture.

Set `chat.provider: kai-agent` in `config/instance.yaml`, or pass
`AGNES_CHAT_PROVIDER=kai-agent` in the app's environment.

## Scenarios

The stub picks a turn shape by matching a keyword against your message
(`SCENARIOS` in `services/kai_engine_stub/api.py`). Anything unmatched gets the
default turn, which names the others.

| Type this          | You get                                                        |
| ------------------ | -------------------------------------------------------------- |
| `everything`       | EVERY renderable shape in one turn — a lone step, a group with failures in it, all four result renderers, both language arg panels, the full markdown vocabulary, and the sources / next_actions trailers. Start here when eyeballing the chat surface as a whole. (`approval` and `deliverable` stay separate: one blocks on a human decision, the other needs the sandbox file store.) |
| `interleaved`      | text → tool → text → tool → text; an MCP envelope and a 6-row table. The #1504 shape. |
| `wall`             | six CONSECUTIVE calls, three failing, before the first sentence — the #1974 shape: the tool-call group, the failure diagnosis on the header line, and an internal endpoint that must stay text |
| `table`            | a 400-row result, to see the preview cap and the "show all rows" route |
| `fail`             | a tool that fails with `tool-output-error` — red card, its error on the header line |
| `approval`         | a `tool-approval-request`; the turn blocks until you Allow or Deny |
| `askuser`          | an `AskUserQuestion` round-trip — the engine parks it on the approval channel and the provider must draw a QUESTION card, not an approval card (#2151); the turn resumes on your answer and ends with a `builder_patch` trailer |
| `builder`          | the agent builder's turn shape: prose, then the `builder_patch` trailer, then `next_actions`, split across deltas — type it on `/agents` to watch the configuration panel fill in from a streamed reply |
| `propose`          | the builder's PRIMARY channel: two `agent_builder_propose` tool calls (the second correcting the first) whose arguments the `/agents` page reads off the `tool_call` frames — the panel fills while the turn is still running |
| `error`            | a mid-turn engine `error` event after partial text             |
| `markdown`         | a tool returning a markdown table, rendered as a real table    |
| `tabular`          | a table the MODEL writes, streamed a few characters per delta — the header row must not flash as raw pipes and the table must be styled while it grows (TCRD-288) |
| `nextactions`      | the production tail: prose, then the `next_actions` and `sources` trailers — for the withheld-fence window, the mid-stream chips and the strip; its three `assumption:` lines cover a stated origin + rationale, an `origin: judgment`, and a legacy line with neither (the "origin not stated" badge) |
| `console`          | a rich box-drawing table, the shape `agnes query`/`agnes catalog` actually print — for the `<pre>` route that keeps its column alignment |
| `doc`              | a DOCUMENT-shaped answer — h1/h2/h3, numbered steps, fenced code, a bullet list, a table, a rule, a quote. Nothing to do with tool calls: it is the message body's own markdown rhythm, only judgeable on a real document |
| `preview`          | text → data-app preview tool → text → credentials tool → text, each result a render directive inside an MCP envelope — the split-pane / shareable-URL path. No card for either call, so the prose must still break at them, and neither may render as "Preview unavailable." |
| `deliverable`      | a turn that registers `outputs/report.docx` + `outputs/deck.pptx` in the stub's sandbox file store — for the **Files** overlay |
| `longanswer`       | thirty headed sections, comfortably over `COLLAPSE_THRESHOLD_PX` — the #2497 shape: does the "Show more" toggle actually reach the end of a clipped answer |
| `manysteps`        | twenty-two consecutive tool calls before the answer — the other #2497 shape: does a long run fold into one collapsed group instead of burying the answer under a wall of expanded cards |

Knobs: `KAI_STUB_STEP_DELAY` (seconds between SSE records, default `0.35` so
the interleaving is visible to a human), `KAI_STUB_APPROVAL_TIMEOUT`,
`KAI_STUB_REQUIRE_AUTH=0` to accept any bearer while debugging the transport
itself, `KAI_STUB_FILES_ROUTES=0` to make the sandbox file routes answer 404
(an engine build that predates them — the chat's Files overlay must show the
"engine doesn't expose session files" notice instead of erroring).

### Verify the Files overlay

Type `deliverable`, then open **Files** in the thread header: the two rendered
documents must list (proxied from the stub's sandbox store, not from any host
directory) and download with `Content-Disposition: attachment`. Restart the
stub with `KAI_STUB_FILES_ROUTES=0` and the same overlay must degrade to the
honest unsupported notice.

## The real engine, from source

The stub proves the protocol; it cannot prove the round trip. When you need a
real model loop — tickets, the workspace fetch, the brokered LLM and MCP calls,
a sandbox actually running tools — run the engine itself from its source tree
(`apps/kai-agent` in the private `keboola/ui` repository) against your local
Agnes. This is the counterpart of the stub section above, not a replacement:
reach for it when a stub result is not enough.

### Topology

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

### Engine environment

Start the tunnel **before** writing this file: the engine reads its env once at
boot, and ngrok's free tier gives the tunnel a new hostname on every restart —
a restarted tunnel means editing both broker URLs and restarting the engine.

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

### Agnes environment

Add these to the process environment of your usual `uvicorn` command (see
[`local-development.md`](local-development.md)). Explicit process env wins over
`--env-file` and over `chat.provider` in `instance.yaml`, so nothing on disk
needs editing:

```bash
AGNES_CHAT_PROVIDER=kai-agent \
AGNES_CHAT_KAI_AGENT_URL=http://127.0.0.1:3000 \
KAI_HOST_JWT_SECRET="$(cat <path-to-jwt-secret>)" \
KAI_BROKER_MCP_ENABLED=true \
  .venv/bin/uvicorn app.main:app --env-file .env --host 0.0.0.0 --port 8000
```

Not needed on this route: `KAI_TENANT_ID` (its default is fine), a
`SERVER_URL` override for `/api/kai/mcp`, the apps-runner sidecar (only the
`docker` sandbox backend uses it), and `E2B_EGRESS_ALLOW_OUT` on the engine
(unset, it only logs a boot warning). `KAI_BROKER_MCP_ENABLED=true` plus the
tunnelled `HOST_BROKER_MCP_URL` is what puts `mcp__host__whoami` in the
agent's tool list — a quick check that the MCP leg works. Confirm the wiring in the startup log, as with the stub:
`ChatManager started (provider=kai-agent, engine=http://127.0.0.1:3000, ...)`.

Running this from a second worktree against a Postgres the main checkout also
uses? Check that the two agree on `migrations/` first
(`git diff --name-only <main-checkout-HEAD> HEAD -- migrations/` is empty) —
booting runs the Alembic upgrade on the shared database. A worktree has no
`config/instance.yaml` of its own either, so point `CONFIG_DIR` at the main
checkout's `config/`.

### Pitfalls

- **The tunnel exposes your dev server.** A `LOCAL_DEV_MODE=1` server signs
  every visitor in as an admin, and ngrok publishes it at a public URL for as
  long as it runs. Keep sessions short and stop the tunnel first when you are
  done.
- **`whoami` exists only on this provider.** The HTTP foundation MCP tools
  are served to the kai-agent provider; the docker provider's stdio tool set
  is frozen (#1707, decision 8). A tool missing under `provider: docker` is
  not a configuration problem.

### Teardown

1. Stop ngrok — first, for the reason above.
2. Stop the engine; `pnpm db:down` if you want its Postgres gone too.
3. Stop the Agnes server started with the kai-agent env and start your normal
   one again.

## Automated coverage

`tests/test_kai_engine_stub.py` drives the stub through the real
`KaiEngineProvider` over a real socket (uvicorn in a thread — `ASGITransport`
buffers the response body, so a turn that blocks mid-stream on an approval
deadlocks under it). It pins the frame ORDER of an interleaved turn, the
approval round trip, the `is_error` verdict on a failed tool, and that the MCP
envelope reaches the client unflattened.

What it does not cover is the browser: the renderer is still verified by
opening the page. When you change `app/web/static/js/chat.js`, drive at least
the `interleaved` and `fail` scenarios by hand and check that text and cards
alternate in wire order, and that the failed card is red and open. Then
**reload the page** and check the transcript is unchanged — the turn's shape
is persisted as `chat_messages.parts`, so a reload that differs from the live
render is a bug in one of the two paths.

## Fidelity limits

Worth knowing before you trust a local result:

- **Scripted turns.** The stub never calls a model and never runs a tool, so it
  cannot tell you anything about prompt behaviour or tool semantics.
- **No transcript store.** The real engine keeps its own conversation history
  in Postgres and serves multi-turn context from it; the stub treats every turn
  independently. Agnes's own `chat_messages` persistence is unaffected and does
  work locally.
- **No tickets, no workspace fetch.** The stub does not call back to
  `/api/kai/tickets` or `GET /api/kai/workspace`, so the broker scope split and
  the workspace tarball path are not exercised — `tests/test_kai_host.py`
  covers those from the host side.
- **A model-written title still needs a real key.** Auto-title asks Haiku
  directly, and without `ANTHROPIC_API_KEY` or a WIF configuration that call is
  skipped. The session is titled all the same — with a cut of your own first
  sentence (the deterministic fallback, TCRD-290) — so a sidebar title that
  merely echoes your message in local dev is expected, not a bug.
