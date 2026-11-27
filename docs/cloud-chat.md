# Cloud-hosted Claude Code (`/chat` + Slack)

This page documents the cloud chat surface — what end users see, how
admins enable it, and what to know about cost / isolation.

## What it is

A zero-install web chat at `/chat` and a Slack DM bot, both backed by a
per-session agent sandbox. Users get the full Agnes harness (skills,
marketplace, slash commands, `agnes` CLI, sub-agents) without installing
anything locally.

Two chat providers, one web/Slack surface:

- **`kai-agent`** (default) — sessions run on the **embedded kai-agent turn
  engine** (the same integration `/api/kai/*` hosts, `docs/api-reference.md`).
  The engine owns the agent loop, the conversation transcript and the remote
  execution sandbox; Agnes spawns nothing per session. See
  [kai-agent provider (embedded turn engine)](#kai-agent-provider-embedded-turn-engine).
- **`docker`** — a local container per session on the host's own Docker
  daemon, running the native `claude-agent-sdk` Python runner, with the
  user's workspace bind-mounted. See
  [Docker provider (self-hosted)](#docker-provider-self-hosted).

Both providers own workspace delivery themselves: the docker provider
bind-mounts the user's workspace into the container, and the kai-agent
engine fetches the instance workspace tarball from `GET /api/kai/workspace`.
There is no manager-side workspace upload.

Not sure which to run? See [Choosing a provider](#choosing-a-provider).

## Enabling on an instance

Default is **off**. The provider defaults to `kai-agent`; resolution is
`AGNES_CHAT_PROVIDER` env > `chat.provider` in `instance.yaml` >
`kai-agent`. To enable with the default provider (for the self-hosted
container provider, jump to
[Docker provider (self-hosted)](#docker-provider-self-hosted)):

1. **Deploy the embedded kai-agent engine.** In a normal deployment the
   `customer-instance` Terraform module's engine overlay runs it as the
   `kai-agent` compose service next to Agnes. For local development there
   is a scripted stand-in engine — see
   [`docs/kai-agent-local-dev.md`](kai-agent-local-dev.md) — and a recipe
   for the real engine from source,
   [`docs/kai-agent-real-engine-local.md`](kai-agent-real-engine-local.md).
2. **Edit `${DATA_DIR}/state/instance.yaml`:**

   ```yaml
   chat:
     enabled: true
     provider: kai-agent                      # the default — may be omitted
     # kai_agent_url: "http://kai-agent:3000" # default; override if the
     #                                        # engine lives elsewhere
   ```
3. **Set environment variables on the Agnes server:**

   - `ANTHROPIC_API_KEY` — required; the engine's LLM traffic rides the
     server-side broker (`/api/broker/anthropic`), so the key never leaves
     the Agnes host.
   - `KAI_HOST_JWT_SECRET` — required; the shared secret that turns on the
     `/api/kai/*` host surface and signs the per-session engine JWTs.
   - `JWT_SECRET_KEY` — 32+ bytes; mints session JWTs the in-sandbox
     `agnes` CLI uses to auth back to the Agnes REST API.

4. **Restart the Agnes server.** Watch the log for
   `ChatManager started (provider=kai-agent, engine=...)`.
5. **Visit `/chat` while logged in.**

If any of the gates fail (keys missing, engine URL malformed, provider
backing absent), the manager refuses to start with a fatal log line and
all chat endpoints return 503 `chat_disabled`.

## Removed: the `e2b` provider

The E2B cloud-microVM provider was **removed in 0.89.0**. An instance
whose config still says `provider: e2b` boots with chat disabled and
logs:

> chat.provider=e2b is no longer supported — the E2B provider was removed
> in 0.89.0. Set chat.provider in instance.yaml (or AGNES_CHAT_PROVIDER /
> the customer-instance module's chat_provider field) to 'kai-agent' (the
> embedded turn engine) or 'docker' (self-hosted containers via the
> apps-runner sidecar; see docs/cloud-chat.md), then restart. Chat stays
> disabled until then.

Migration checklist:

- Set `chat.provider` to `kai-agent` or `docker` (or just delete the key —
  `kai-agent` is the default), then restart.
- Remove the E2B-only config keys; they are gone, not deprecated:
  `chat.e2b_template_id`, `chat.egress_allow_out`,
  `chat.e2b_workspace_max_bytes`, `chat.e2b_kill_on_ws_disconnect`. The
  last one no longer implies `on_detach: kill` — a stale config gets the
  `pause` default, with a warn-and-ignore log; set `chat.on_detach: kill`
  explicitly if you want kill-on-disconnect.
- Remove `E2B_API_KEY` from the Agnes server environment — the app no
  longer reads it.

## Host requirements

- **`kai-agent`**: Agnes spawns nothing per session, so the Agnes host
  only needs RAM/CPU for the FastAPI app, ChatManager state, the
  chat_repo and any open WebSockets. The engine sidecar (and whatever
  sandbox infrastructure it manages) is sized and provisioned by the
  deployment, not by Agnes.
- **`docker`**: sandboxes run on the Agnes host's own Docker daemon and
  contend with the gateway for resources. Per-sandbox bounds
  (`chat.docker_mem_limit`, `chat.docker_cpus`, `chat.docker_pids_limit`)
  are always applied, and `chat.docker_max_total_sandboxes` (default 10)
  caps the host-wide total.

**Multi-worker / multi-replica** (opt-in multi-process shapes only; a default instance runs chat in its one app process with the in-memory backend). ChatManager state must be shared across
processes for chat to run on `UVICORN_WORKERS > 1` or a role-split
topology — that requires `coordination.backend: redis` (see
`docs/DEPLOYMENT.md` → *Multi-replica chat HA*). With the default
in-memory coordination backend the server refuses to enable chat on a
multi-worker topology, with a fatal log line.

## Slack install

1. At api.slack.com/apps → Create New App → From manifest, paste
   `services/slack_bot/manifest.yaml` (replace `YOUR-AGNES-HOST` with
   your server's public hostname).
2. Install to your workspace; save the Bot User OAuth Token as
   `SLACK_BOT_TOKEN` and the Signing Secret as `SLACK_SIGNING_SECRET`
   in `/admin/server-config` → Slack bot (stored in the vault).
3. Slack users DM the bot to receive a 6-digit verification code,
   which they paste at `/setup` while logged into Agnes.

### Slash commands

The manifest also registers three slash commands, all pointed at
`https://YOUR-AGNES-HOST/api/slack/commands` (a separate Request URL
from the Events endpoint):

| Command | What it does |
|---|---|
| `/agnes <question>` | Asks Agnes; runs on your persistent DM session, so the answer also appears on web `/chat`. |
| `/agnes-new` | Archives your current Agnes DM session so the next `/agnes` starts fresh. |
| `/agnes-status` | Shows your active session count vs. the per-user cap, plus a `/chat` deep link. |
| `/agnes help` | Lists these commands (answered inline, no async work). |

Each command acks within Slack's 3 s budget and delivers its answer
asynchronously (ephemerally) via the command's `response_url`. Under
Socket Mode the commands arrive over the socket instead of the HTTP
Request URL — no manifest `url:` is needed in that mode.

### Manifest stanzas: HTTP vs Socket Mode

Two transports, two manifest shapes. Pick the one matching your
`chat.slack.transport` setting. Replace `<your-host>` with your public
Agnes hostname.

**HTTP (default).** Slack delivers events, slash commands and interactivity
over HTTPS to your public endpoints:

```yaml
settings:
  event_subscriptions:
    request_url: "https://<your-host>/api/slack/events"
    bot_events: [app_mention, message.im]
  interactivity:
    is_enabled: true
    request_url: "https://<your-host>/api/slack/interactivity"
  socket_mode_enabled: false
```

**Socket Mode (optional).** All three event classes arrive over one
WebSocket; no public `request_url` is needed — interactivity routes through
the same `dispatch_interaction`:

```yaml
settings:
  event_subscriptions:
    bot_events: [app_mention, message.im]
  interactivity:
    is_enabled: true
  socket_mode_enabled: true
```

## Teams chat

With the bot set up (`/documentation/admin-teams`),
a linked Teams user writes to the bot in their personal chat and `/api/teams/messages`
runs it like a Slack DM: the same chat access check, message limits and audit
(`teams.message`). A person has one active `teams_dm` session; sending `new` kills
and archives it so the next message starts a new one. `TeamsSinkBridge`
(`services/teams_bot/sink.py`) posts an answer that has a table, a chart or
suggested questions as an Adaptive Card (schema 1.5, built by
`services/teams_bot/cards.py`): a native `Table` (at most 30 rows and 8 columns,
numeric columns right-aligned, signed change columns coloured, a note for what
was cut), each chart as a native Adaptive Card chart drawn by the Teams client
(bar as `Chart.VerticalBar`, or `Chart.VerticalBar.Grouped` for several series,
line as `Chart.Line`, pie as `Chart.Pie`, with explicit `categorical*` colours and
the chart's text rendering as the element `fallback`), an area chart, which Teams
cannot draw, as an inline PNG (`app/chat/chart_image.py` at zoom 1, quantised to
32 colours, sent as a `data:` URL of at most 18,000 bytes, else the text
rendering), code in a `CodeBlock` with a monospace fallback for
mobile, the answer card (`sources.card` of the `assistant_message` frame, present
only with the `answer_card` switch on) as an emphasis `Container` with the
label and period, the value in `ExtraLarge` and the change, placed after the
headline sentence, with the "Based on" line as a subtle note at the end, the suggested questions as `messageBack` buttons that send the question
back as an ordinary message, and an "Open in web chat" button. A button's data carries
`agnes_prompt` with the session ID, so a click counts as addressed to the bot (in a
channel it has no mention) and is refused privately when the clicker's current session
in that conversation is a different one (someone else's thread, or a session `new`
replaced), as the Slack bot refuses a foreign or stale prompt. A text answer links to
the web chat once per turn. One card stays
under 26,000 bytes of UTF-8 JSON including the image and 38,000 bytes of UTF-16
without it, below the 28 KB webhook limit and the 40 KB bot figure Microsoft
gives; a longer answer is split across several cards by element, and the
buttons go on the last one. If a card cannot be built or Teams refuses it, the
rest of the answer goes as text. Any other answer is posted in markdown chunks
of at most 4000 characters. The sink keeps the typing indicator alive during a turn; Teams draws no typing in a
channel, so a mention in a channel is acknowledged the way the Slack bot's :eyes: reaction does it
(a Teams bot cannot add reactions): once every gate has passed, before the session starts,
`events.py` posts one "working on it" note, the sink takes it over and replaces it with the first
message of the answer, and the note is deleted if no answer follows. A redelivered activity posts no
second note (a `teams:ack:` lease on its ID). When the session is owned by another gateway, the
message is forwarded and the note deleted, so that answer arrives without one. A message that waits for its
session to start waits up to two minutes (`LIVE_WAIT_SECONDS`) for the bot's own sink to be
seated on the session, and gives up early when `attach()` ends without seating it; the question
is sent only once the sink is seated, so an early answer cannot miss it. Sink setup is
serialized per chat, and a sink that never seated is closed so a late seat posts nothing.
It sends one
nudge with a link to the chat on the web when a tool approval, a question or the
tool-call budget needs an answer (the sink takes no part in approvals): the nudge
names the command, the plan or the change preview and the questions, as the Slack
bot's does, and the outcome is reported in words once decided. In a channel or a
group chat the budget nudge asks for a mention with `continue`, since a plain reply
does not reach the bot. A sender-limit refusal of a message the bot is sending is
explained by the handler in a private note, so the sink drops that error frame while the
send runs (`explaining_limits`); a refusal outside it still reaches the conversation. `stop` (or `/stop`) cancels the
running turn through `ChatManager.cancel`, which forwards to the owning gateway; the sink
answers the `cancelled` frame with "(stopped)" and the turn's web link, and drops the
partial `assistant_message` (`interrupted_reason: stopped_by_user`) that follows it, which
would otherwise land below "(stopped)". When `attach()` fails with a refusal
(`SessionRuntimeUnavailable`, `ConcurrencyCapHit`, `ChatShuttingDown`), the user gets that
refusal, as a failed send would give, instead of the "still starting up" reply kept for a
sink that is not seated in time.
On `done`, files the run produced are posted as signed download links in a personal
chat (`app/chat/session_file_delivery.py`, surface `teams`), and only counted with a
link to the web chat in a shared one; a `teams:file:` lease per conversation and file
keeps a re-attached sink from announcing them again. When the
webhook lands on a gateway that does not own the session, the message is
forwarded with a `reply_origin` (`{"kind": "teams", "service_url", "conversation_id"}`);
the owner builds the sink through `app/chat/reply_origins.py`, which maps a
registered origin kind to a sink factory. An api-role replica has no chat manager and
answers that chat is unavailable.

In a channel or a group chat (manifest scopes `team` and `groupChat`) the bot sees only
messages that @mention it, strips the mention, and answers only where the Everyone
group holds a `teams_channel` grant on the place's ID (the channel ID from
`channelData.channel.id`, or the group chat's conversation ID; default-deny, like
`slack_channel`). The session is a `teams_thread` one (origin `teams_thread`): a public
audience, so it reads with its starter's chat access but is refused reads under a
person's own source identity, keeps no personal memory and gets the public standing
instructions, as a Slack channel thread does. The Postgres-only `teams_threads` table maps
a Teams conversation ID to its sessions: a channel thread's ID carries `;messageid=` and
belongs to the first person who mentioned the bot (another person is told privately to
start their own post); a group chat holds one session per person, and `new` restarts it.
Notices for one person (the link code, no access, not enabled, limits) go to a 1:1 chat
the bot opens with `POST /v3/conversations`; when Teams refuses that, the code is
replaced in the thread by a request to message the bot directly.

## Cost & limits

Per-user defaults (the three per-sender limits are editable under
"Chat access" in `/admin/server-config`; the spend cap and the message rate
are read once at startup, so a save of those applies after the app process
restarts, while `chat.concurrency_per_user` applies to the next new
conversation — see below). A person sees their own standing against the
concurrency limit as `conversations: {running, limit}` on `GET /api/me`, as
the `Conversations: 2/5 running` line of `agnes status`, and in the structured
`429 concurrency_cap` body (`open`, `cap`, `sessions`) every surface answers
with — web chat, `POST /api/v1/agents/{slug}/sessions`, `/responses` and
`POST /api/v1/sessions/{id}/messages` alike. The cap has no reset clock, so
that 429 carries no `Retry-After`; a slot frees when one of the counted
conversations finishes its turn or is deleted:

| Setting | Default |
|---|---|
| Concurrent sessions per user (`chat.concurrency_per_user`) | 3 |
| Idle TTL | 30 min |
| LLM spend cap per person, per UTC day (`chat.daily_anthropic_spend_usd`); the memory check runner is capped by `corporate_memory_v2.check_daily_budget_usd` instead | $20 / day (`0` disables) |
| Tokens billed per conversation, cumulative (`chat.max_session_tokens`) | 2 M (`0` disables) |
| Messages per sender per hour (`chat.rate_messages_per_hour`) | 100 |
| Per-tool-call wall clock | 90 s |
| BigQuery scan per session | 20 GiB |
| Sandbox pause after disconnect linger | 60 s (`chat.detach_linger_seconds`) |
| Paused sandbox GC TTL | 7 days (`chat.paused_ttl_seconds`) |
| On-detach policy | `pause` (`chat.on_detach`) |

Token-derived caps (the spend cap and per-conversation token budget) are
metered on both providers. The kai-agent engine's stream carries no usage
numbers, so engine turns are metered from broker-observed usage instead: the
broker accumulates each session's provider-reported usage and the manager
folds it into the turn at persist (see the provider notes below).
Message-rate and concurrency caps apply everywhere. `0` disables either
token-derived cap.

**`chat.concurrency_per_user` is the one limit here that applies without a
restart.** It is admin-editable in the same "Chat access" section, and every
process resolves it per new conversation from the merged config, so a save
reaches a gateway nobody bounced. That is deliberate: the operator raising it
has somebody being refused a conversation right now, and restarting the app to
apply a limit would kill every conversation already running. It caps LIVE
sessions (states `NEW`/`ACTIVE`/`IDLE`, counted across gateways via the
`chat:{id}` routing leases) that are also actually doing something: a
conversation that has finished its turn, or is waiting on a question card, does
not hold a slot (TEAG-214 / #2833) — it need not wait for
`chat.idle_ttl_seconds` or a tab disconnect to stop counting, only a card
waiting on a write-tool approval still does. A queued (`pending`) durable turn
holds its slot from admission until a gateway claims it or it is settled. A
claimed turn holds its slot only
while a gateway holds its conversation's owner lease at the turn's generation:
a turn left `delivered` by a restart or a replaced sandbox stops counting once
that lease expires, even though it is only settled when the conversation is
next resumed. Reaching the cap refuses the NEXT
new conversation with `429 concurrency_cap` and never cuts a running one short. A
value below 1 is ignored with a warning and refused by the panel — turning chat
off is `chat.enabled: false`. Raising it also raises how many of one person's
agents write the same workspace directory at once (see *Workspace:
bind-mounted, and durable*), and on the docker provider the host-wide
`chat.docker_max_total_sandboxes` ceiling still applies on top.

**`chat.max_session_tokens` is a budget, not a context window.** It sums
the tokens *billed* over a conversation's whole life — input, output and
cache writes of every LLM call, across every turn (cache reads are
excluded). An agentic turn re-sends the conversation to the model on every
tool call, so a single turn with a dozen tool calls bills several hundred
thousand tokens while the context itself stays far below the model's limit.
Compaction is the engine's job and bounds that context; it cannot lower a
cumulative sum. Set this knob near a context window (the old 200 k default)
and it trips a few turns into any real conversation with a refusal that
reads as "compaction does not work". The default is sized as a
runaway-conversation guard — ten context windows of re-sent input; the
per-sender daily spend cap is the cost control. When it trips, the user is
told the conversation has reached its token budget and to start a new one;
the reason string surfaces to operators as `max_session_tokens_exhausted`.

**Session lifecycle.** What a session holds depends on the provider:
under `docker` it is a per-session container; under `kai-agent` it is a
connection to the engine, which owns the sandbox. When the last WebSocket
disconnects, Agnes waits for any in-flight turn to finish (so the answer
is never lost), then holds the session alive for a linger window
(`chat.detach_linger_seconds`, default 60 s). If no client reconnects
during the linger window, the session is **paused** — `docker pause`
(SIGSTOP, process memory preserved while the daemon lives) under the
docker provider; bookkeeping only under kai-agent, where the engine keeps
the transcript and parks its own sandbox. The exception is an API session
(an agent run, a schedule, `agnes chat <slug>`): pausing, killing or destroying it
asks the engine to end its sandbox (`DELETE /api/chat/{id}/sandbox`), so a
batch of one-shot runs does not hold a paused sandbox each for the
retention window. A later turn on that session gets a fresh sandbox; the
transcript stays in the engine.

When the user reconnects (web or Slack), Agnes **resumes** the paused
session — unpause + reattach under docker, a fresh engine connection by
chat id under kai-agent — and any in-progress turn output is replayed to
the new WebSocket so mid-turn reconnects are seamless.

A durable session renews its exact gateway and owner generation before
checking the paused runner's protocol or choosing a replacement. An expired
lease can be renewed while that owner still holds the row. A successor
owner fences the local session; a database failure or cancellation leaves
the existing runner references intact. Cancellation settles the owned
database operation before releasing the resume lock.

**Silent sockets.** A socket can stay `OPEN` in the browser after the path to
the server has gone (a half-open TCP connection after a network change or a
laptop sleep), so no `close` event ever starts that reconnect. The page sends
`{type: "ping"}` when the socket opens and every 20 s; both conversation
routes answer that socket with an unsequenced
`{type: "pong", turn_in_flight}` from `ChatManager.is_turn_in_flight`. A ping
left unanswered for 45 s (90 s while a turn is in flight and the socket has
not delivered a frame yet) means the socket is dead. Two pongs in a row saying
no turn is in flight, while the page still shows one running and has no send
waiting for its `user_message_ack`, mean the socket is alive but the page
missed the turn's end. Either way the page drops the socket and runs the
ordinary reconnect, whose ticket, `ready` frame and history check bring the
transcript and the working state back in line.

Temporary ticket failures (network errors and HTTP 502/503/504), deferred
ownership takeover and repeated abnormal socket closes use the bounded
two-minute recovery window. A `ready` frame or heartbeat response resets the
retry budget. Recovery never replays accepted questions. Late engine errors
are associated with the active turn, so a connection error after completion
cannot turn a saved successful answer into a failed answer.

**Active-time cap.** `chat.max_session_seconds` counts only time the
session is ACTIVE (not the wall-clock including paused intervals), so
pausing does not burn the session's allotted active time.

**Paused-TTL GC.** Sessions that have been paused for longer than
`chat.paused_ttl_seconds` (default 7 days) are garbage-collected by the
reaper: the sandbox (if any) is destroyed and the session row is cleared.
The session history remains in the DB for the user to browse.

**Crash-net for mid-turn kills.** If a session is force-killed while a
turn is in flight (e.g. an admin kill or idle-TTL expiry during streaming),
the partial token output accumulated so far is persisted as an interrupted
assistant message so the conversation history is never silently truncated.

**Crash respawn.** When a native runner exits mid-turn, the manager respawns it
up to twice (a third crash ends the session). The work the crashed sandbox had
done in that turn is saved first, as an assistant message marked interrupted
with reason `subprocess_crashed`, carrying its tool calls. A run's transcript
therefore keeps every sandbox lifetime's tool calls. The unanswered request is
then redelivered to the fresh runner with a note saying that the sandbox was
restarted and listing the tool calls already made, so the agent continues the
work instead of starting it again. The run record counts the restarts in
`end_detail.sandbox_restarts`. The server log has a warning for each crash,
with the runner's exit code and the container state the apps-runner reported:
`absent` means something outside this gateway removed the container.

**Kill-on-disconnect.** Set `chat.on_detach: kill` to hard-kill the
sandbox when the last WS disconnects instead of pausing. (The removed
`chat.e2b_kill_on_ws_disconnect` key no longer maps to this — see
[Removed: the `e2b` provider](#removed-the-e2b-provider).)

**Graceful shutdown.** On SIGTERM the app drains live sessions before it
tears anything else down. Under `chat.on_detach: pause` each ACTIVE session
is paused, so its sandbox — and any turn running inside it — survives the
restart and the next attach resumes it; a session the linger task had
already paused is left exactly as it is, since that is the state the restart
is meant to preserve. Under `kill`, a session whose turn was in flight first
receives a `server_restarting` notice plus a `done` frame, so the composer
unwedges and the user can resend instead of watching the answer stop
mid-generation with no explanation.

A runner exit while the manager is shutting down is a restart, not a crash:
the interrupted answer is saved with reason `server_restarting` (the next turn
still gets the continuation note) and `crash_count` is not incremented. When
the sandbox runner sidecar becomes unreachable while the gateway stays up
(`DockerSandboxHandle.wait()` returns `RUNNER_UNREACHABLE_RC`), the session
takes the ordinary crash respawn, including durable-turn recovery, with two
differences: the persisted reason and the broadcast kind are
`server_restarting`, and the exit counts toward a separate `restart_count`
capped at three, like `crash_count`. The third such exit gives up exactly as a
third crash does and broadcasts `subprocess_crashed`, which replaces the
"restarting" notice in the browser. The web client shows an info notice and,
after a socket drop, keeps reconnecting for up to two minutes. `app` depends on
`apps-runner` (`required: false`, since the service is profile-gated) so a
compose recreate stops the app first.

The drain is bounded by what is left of the shared shutdown budget
(`AGNES_DRAIN_TIMEOUT_S`, default 10 s, shared with the other teardown
drains). The deadline starts before owned workspace preparation is settled.
Shutdown first refuses new preparation and cancels its waiters. It waits
for started preparation workers only within the remaining budget. A synchronous
worker cannot be forcibly cancelled: an unfinished worker retains its task and
workspace lock until it exits, and shutdown reports that it could not settle
within the deadline. This does not promise that a blocked thread has stopped
writing or using repositories. Session draining then uses only the time
remaining. Pausing N sandboxes is N round-trips, and overrunning the
container's `stop_grace_period` earns a SIGKILL that drains nothing at all.
Sessions the budget does not reach are left exactly as a hard stop would
leave them — a pause-mode row still carries its sandbox refs, so the next
attach resumes from them, and an unkilled sandbox is reclaimed by the
successor's startup orphan sweep. An operator who sees the
"drain budget exhausted" warning on every restart should raise
`AGNES_DRAIN_TIMEOUT_S`, staying under the grace period their orchestrator
gives the container. Only a process running the gateway role holds sessions,
so api/worker replicas have nothing to drain.

Starting the drain also closes the process to new chat work: creating a
session, attaching to one, or delivering a message is refused from that
moment (HTTP `503 chat_shutting_down`, with `Retry-After`), so nothing —
including a background agent job still finishing its own turn — can leave a
session with a running sandbox behind the drain.

## Agent harness

The engine driving the in-sandbox session is selected through the
`AgentHarness` seam (`app/chat/harness.py` — the same pattern as the
`SandboxProvider` protocol): `chat.harness` in `instance.yaml`, validated
against `APPROVED_HARNESSES` at boot (unknown explicit values refuse
chat), passed to the runner as `AGNES_HARNESS`, and resolved there
against the runner's own id→loop registry (an *inherited* unknown id —
version-skewed sandbox — degrades to the default with a stderr warning
instead of crashing). `claude-code` uses the Claude Agent SDK. The optional
`copilot` adapter uses the pinned GitHub Copilot SDK and its native runtime,
with model requests still passing through the Agnes broker. Select
`chat.provider: docker` and `chat.harness: copilot`, enable the default-off
`copilot_conversations` rollout and the existing independent durable-turn,
durable-agent-job and run-cancellation switches. Saved questions during startup,
preparation, model routing and background work belong to this one rollout. Copilot
requires Postgres with its durable-turn and agent-job schema, plus sandbox
contract `10` or newer; startup refuses an unsupported or incomplete selection. See
[the sandbox image contract](#keep-the-sandbox-image-fresh-docker-provider).
The seam governs the native sandbox runner on the `docker` provider; the
kai-agent engine owns its own agent loop.

Questions to the person behave the same on both harnesses. The `copilot`
adapter replaces the Copilot SDK's built-in `ask_user` (one question with
plain choices) with its own `ask_user` tool that takes the
`AskUserQuestion` shape: one to four `questions`, each with a `header`,
`multiSelect` and two to four `options` carrying a `label` and a
`description`. Its handler runs the same `QuestionGate` (*Question gate* below),
so the web card, the answers and the model-facing texts for a dismissal,
an unattended session and a timeout are the Claude harness's. A dismissal
lets the turn continue; a timeout ends it through the gate as it does
there. Action-mode sessions get no question tool on either harness.

Plan mode behaves the same on both harnesses too. Copilot gets two custom
tools named like Claude's, `EnterPlanMode` and `ExitPlanMode`, with
descriptions that tell the agent when to plan, and both pass through the
same `ApprovalGate`: entering is free while approvals work and refused when
they do not, and `ExitPlanMode` carries the plan on the same plan card with
the same frames and copy. On Copilot the plan card waits like any other card,
without a timeout (see durable approvals below). A change typed on the card comes back to
the agent as `plan_change_message`, and the agent stays in plan mode to
revise the plan. A plain deny (**Cancel the plan**, or Esc) is a rejection: on
Copilot it ends plan mode and the agent is told the plan was cancelled and
must not be carried out, so a later request (a background run, say) is not
refused as planning. The bridge recognises the rejection by the gate's deny
reason being exactly the plan copy's plain `denied` text; a change, a timeout
or an unattended refusal keeps plan mode. On the Claude harness the CLI keeps
plan mode after any deny, so the agent asks what to change. The SDK's own plan mode is not used: there the client
switches the mode (`agent_mode`) and the plan lives in a `plan.md` file,
while on the Claude harness the agent decides to plan. Differences: Claude
Code also blocks its own file edit tools in plan mode, which Copilot does not
have; on Copilot plan mode refuses background runs, and every other call
still goes through the approval gate. Plan mode lasts, across turns, until
the plan is approved or rejected or the runner restarts. Subagents, in fast and routed conversations
alike, can neither enter or leave plan mode nor start or change a background
run: the gate refuses those calls from a child, and the plan tools' handlers
act only for the conversation's own session.

Approvals on Copilot do not expire (TEAG-2774). Outside action mode the
gate does not wait inside the pre-tool hook: `ApprovalGate.defer` turns a
card into the hook's `ask`, the SDK raises a permission request of kind
`hook`, and `CopilotBridge.permission` answers it with `PermissionNoResult`,
so the request stays pending in the SDK session. Its card carries the SDK
request id as `request_id` and `durable: true`, and `Bash` is gated in the
hook too (its handler no longer asks). The bridge keeps each pending card in
`.agnes-runtime/copilot/parked-approvals.json`, and the session is resumed
with `continue_pending_work=True`, so the request survives a runner restart:
on resume the bridge reconciles that file with
`session.rpc.permissions.pending_requests()` and fails any external tool call
left mid-run. When a person could answer (a web session, attended or not),
the manager sends `approval_park`, the runner ends the turn (`local_cause`
`awaiting_approval`) and the card is stored in `chat_card_facts.parked_frame`.
Every new runner reloads the open ones into `pending_approvals`, so a handle
swap, a pause or a kill no longer retires them, and the Inbox row lives 30
days. An answer to a parked card starts a resume turn: `user_msg` with
`approval_resume` and no visible message, for which the runner calls
`handle_pending_permission_request` instead of sending text; a sharing grant
for a critical card is given to that new turn. Any other new message
supersedes the parked cards: the manager resolves them as `superseded`, and
the runner aborts the pending work and prefixes the message with a note that
names the action and asks the agent to request it again at the end of its
answer if it is still needed. The agent API, channel seats and action mode
keep the immediate unattended deny and the timeout. A session with a streaming
client attached (interactive `agnes chat`, an agent-API stream) is not
parked: its card stays in the turn and the manager answers it `timeout` after
`chat.approval_timeout_seconds`, because that client stops reading at the end
of the turn. The runner removes a pending card from its file and announces the
resolution only after the SDK has accepted the answer, so a runner that dies
in between leaves the card answerable, and a pending SDK request missing from
the file is rebuilt from the request itself. A parked conversation with no turn
running does not hold a concurrency-cap slot (`waits_only_on_parked_cards`),
and permanently deleting a conversation clears its stored card payloads. The Claude harness keeps
`chat.approval_timeout_seconds`.

Copilot has no Read tool, so its sessions get a custom `view_image` tool
(`app/chat/copilot_view_image.py`, audited as `Read`) that returns a workspace
image as a binary tool result: the path must resolve, after symlinks, to a
regular file inside the session workspace, the bytes must sniff as PNG, JPEG,
GIF or WebP (at most 20 MB), and an image over 1568 px or 3.75 MB is
downscaled with Pillow before it is sent. The session declares vision support
through `model_capabilities`, because the Copilot runtime drops tool images
for a model whose vision limits it does not know. Every Claude model on the
Anthropic wire sees images; a named provider's model does when its id starts
with a known vision family (`gpt-4o`, `gpt-4.1`, `gpt-5`, `o3`, `o4`,
`gemini`, `claude`), and any other model gets a tool failure that tells the
agent to say it cannot see the image. The runtime rewrites "the Read tool" to
`view_image` in the system prompt and in each user message it sends, so the
upload lines and the artifact selection instruction name the tool that
exists; the stored message keeps its original text. Action mode offers
neither tool.

Provider and harness selection require a restart. A running manager keeps
its loaded `ChatConfig` until restart, even when an admin has saved another
selection. Workers without a local manager load the same writable overlay;
coordinate gateway and worker adoption. Model pins, caller authority,
protocol readiness and budgets remain current at their existing boundaries.

The former `copilot_harness`, `copilot_model_routing`,
`copilot_fast_conversation`, `copilot_conversation_prewarm` and
`copilot_conversation_background_runs` rollout settings are retired and
ignored. The new `copilot_conversations` rollout requires the existing
`chat_durable_turns`, `agent_job_durable_runs` and `agent_run_cancel` switches
without overriding any of them. It adds no separate early-admission or scheduled
result-posting switch. The foundation tool-delivery setting remains independent
and is never enabled by selecting Copilot. Use the [single activation
save](CONFIGURATION.md#copilot-model-routing) after deploying compatible gateway,
worker and sidecar images.

Historical experimental gateway references (`copilot-gateway:` or protocol
`5`) remain protected records. The active foreground experiment is removed;
these references cannot be resumed as Docker sandboxes or cleared to select
another runtime without proof that their original executor stopped. Resolve
such a reference through verified retirement before replacing it.

### Marketplace plugins in a chat session

A plugin in the user's stack reaches their chat session whole — skills, agents,
slash commands, hooks and MCP servers — not just its skills. Agnes ships the
caller's RBAC-filtered marketplace from the server (same content builder as the
served ZIP an analyst's `agnes refresh-marketplace` downloads, so a sandbox and
a laptop get byte-identical plugins), in one of two shapes:

| Provider | Shape | How |
|---|---|---|
| `docker` | **real plugins** | the marketplace is written into the workspace as a directory (`.claude/agnes-marketplace/`) and the sandbox's own CLI installs from it *offline* — `claude plugin marketplace add <dir>` + `claude plugin install <name>@agnes --scope user` (`app/chat/runner.py::_register_workspace_marketplace`) |
| `kai-agent` | **flattened components** | Agnes never enters that provider's sandbox, and a plugin install writes the CLI's own HOME registry — out of reach. The components ride the workspace tarball as project files instead (`app/api/kai.py`) |

Both shapes deliver every component type. What differs is the invocation token,
because Claude Code namespaces a plugin's components but not a project's —
verified against the CLI's init handshake, not assumed:

| Component | Installed as a plugin | Flattened to project |
|---|---|---|
| skill | `/keboola-cli` | `/keboola-cli` |
| slash command | `/kbl:kbl-ship` | `/kbl-ship` |
| agent (Task tool) | `kbl:kbl-reviewer` | `kbl-reviewer` |
| MCP server | `plugin:kbl:probe-mcp` | `probe-mcp` |

`GET /api/chat/skills` reports the token for the running provider, which is what
keeps the composer's slash menu honest.

**On the Copilot engine** (`chat.provider: docker`, `chat.harness: copilot`) the
same tree is written into the workspace, but no Claude Code plugin is installed:
`marketplace_delivery()` answers `skills`, and the plugins' skills, slash
commands, agents and MCP servers are what reach the session.
`app/chat/copilot_runtime._session_context_files` hands every directory in
`.claude/agnes-marketplace/plugins/` that holds a `SKILL.md` to the Copilot SDK
as an explicit skill root, ahead of the bundled `.claude/skills`, so a skill
keeps its bare name and a marketplace skill wins a name clash, as in the menu.
An explicit root per skill, not the `plugins/` folder, because the SDK's own
scan stops at the first `SKILL.md` on a path and skips hidden folders; and a
`SKILL.md` with no frontmatter block is not loaded at all, so the menu leaves
those out too. When two plugins in a stack ship a skill of the same name, one
rule picks the winner for both sides (`marketplace_skill_winners` in
`app/chat/skills_catalog.py`: the built-in plugin first, otherwise the last
plugin in the marketplace resolver's order), and the export drops every other
copy's `SKILL.md`, so the skill the menu describes is the one the session runs. Nothing resolves `${CLAUDE_PLUGIN_ROOT}` there, so each exported
`SKILL.md` has it rewritten to its plugin's path relative to the workspace, plus
a line naming that root. Agents load as subagents (see *Subagents on Copilot*
below). Per kind:

| Component | On Copilot | Why |
|---|---|---|
| skill | loaded, `/<name>` | `skill_directories` takes discovery-only roots with no filesystem grant; the skill runs through the same bash tool and approvals as every turn |
| slash command | expanded by Agnes, `/<plugin>:<command>` | the SDK has no loader for Claude Code commands, so the server expands the command itself (below) |
| agent | loaded, `<plugin>:<agent>` | Agnes builds each `custom_agents` entry itself from the plugin's `agents/*.md`; the subagent's tool calls pass the same pre-tool policy and approvals as the main agent's |
| hook | `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `UserPromptSubmit`, `SessionStart` run; other events are not loaded | Agnes runs them from its own SDK hook handlers, never through the SDK's file hooks (see *Plugin hooks on Copilot* below) |
| MCP server | loaded, `plugin_<plugin>_<server>` | Agnes reads each shipped plugin's servers itself (below) and adds them to the session's `mcp_servers`, never through the SDK's `plugin_directories`, which would start them outside that list and the MCP gate |

**Plugin MCP servers on Copilot.** When a session opens,
`app/chat/copilot_runtime._plugin_servers` reads, for every plugin in the
shipped `marketplace.json` (the plugins Claude Code would install, from the same
`./plugins/<folder>`), the `mcpServers` of its `.mcp.json` and of its
`plugin.json` (`app/chat/marketplace_payload.plugin_mcp_servers`).
`${CLAUDE_PLUGIN_ROOT}` expands to the plugin's folder in the workspace and is
also set in a stdio server's environment. A server is named as Claude Code names
it, `plugin_<plugin>_<server>` with any character outside `[A-Za-z0-9_-]`
replaced by `_`, so its tools are `mcp__plugin_<plugin>_<server>__<tool>` on
both engines and the `plugin_` prefix keeps it from shadowing `agnes`,
`agnes-foundation` or `browser`. A second server with the same name, or one
that is not a `stdio` command or an `http`/`sse` URL, is skipped with a warning.
The servers are read once per runner, before the first turn, so a file the
agent writes into the tree later starts nothing. A stdio server runs inside the
sandbox as the sandbox user, like the agent's own shell commands, with no
credential beyond what that shell already has. Fast and routed conversations
both keep them (only `agnes` and `agnes-foundation` give way to the lazy
foundation tools), action mode drops them, and every tool goes through the MCP
gate and `ApprovalGate.check` as on Claude Code: no plugin tool is on a
read-only list, so each call asks first, and a server that is not in the
session's configuration is still denied.

**Plugin hooks on Copilot** (`app/chat/copilot_plugin_hooks.py`). The session
keeps `enable_file_hooks: false` and `hook_directories: []`, so the SDK never
runs a plugin's hooks on its own. Agnes reads each plugin's `hooks/hooks.json`
plus what its `plugin.json` `hooks` names (a hooks file or folder, an inline
hooks object, or a list mixing both, in the listed order) in the
marketplace manifest's order, which is the resolver's order the Claude harness
installs in, and runs the matching commands itself from its SDK hook handlers:

| Claude Code event | Copilot hook it runs from | Effect on Copilot |
|---|---|---|
| `PreToolUse` | `on_pre_tool_use` | exit 2, `permissionDecision: deny`, legacy `decision: block` or `continue: false` refuses the call with the hook's message; `additionalContext` reaches the model; `allow` and `ask` are no opinion |
| `PostToolUse` | `on_post_tool_use` | runs after the call; exit 2 stderr, `decision: block` reason and `additionalContext` reach the model |
| `PostToolUseFailure` | `on_post_tool_use_failure` | as `PostToolUse`, for a failed call |
| `UserPromptSubmit` | `on_user_prompt_submitted` | exit 2 or `decision: block` refuses the message, no model turn runs and the hook's message is the answer; plain stdout or `additionalContext` is added as context |
| `SessionStart` | `on_session_start` | plain stdout or `additionalContext` is added as context; the matcher sees `startup` or `resume`; what the hook appends to `$CLAUDE_ENV_FILE` is sourced before every later bash command of the session |

Every other event (`Stop`, `SubagentStop`, `Notification`, `PreCompact`,
`SessionEnd`, …) and every hook whose `type` is not `command` is skipped and
named in the server warning. Input JSON, matchers and exit codes follow Claude
Code: the hook gets `session_id`, `cwd`, `hook_event_name`,
`permission_mode` and the event's fields on stdin, with tool names translated to
the Claude names hooks match on (`bash` is `Bash`, an MCP tool is
`mcp__<server>__<tool>`); a matcher of letters, digits, `_` and `|` is an exact
list, anything else a regular expression; matching hooks run in parallel,
identical commands once. Each command runs with `bash -c` in the workspace, as
the session user, with `CLAUDE_PROJECT_DIR` and `CLAUDE_PLUGIN_ROOT` set; its
`timeout` (seconds, default 600) kills its process group, and a timed-out or
failing hook (exit code other than 0 and 2) has no effect. A hook still running
when its turn is cancelled or the session's processes are cleaned up is killed
the same way and reaped in the background.

`CLAUDE_ENV_FILE` is set for `SessionStart` hooks only, as in Claude Code. It is
`.agnes-runtime/copilot/hook-env.sh` in the workspace (directory `0700`),
emptied when a new session starts and kept on resume. The bash tool sources it
in front of each command it runs, after the approval gate has ruled on the
command as written; the runner's own process, the gate and the other hooks
never read it.

Where the hooks sit relative to the approval gate: in `CopilotBridge.pre_tool`
they run after Agnes's own refusals (stopped turn, unknown tool, action mode,
tool budget) and, for an MCP tool, after the call is paired with its registered
execution, so a hook matches the exact `mcp__<server>__<tool>` name, including
a plugin server's; then the gate runs. A hook refusal ends the call without a card.
Anything else falls through to the gate unchanged, so a hook `allow` never
approves a call that the gate refuses or asks about, and a call needing approval
still raises the card. `updatedInput` from a hook is ignored on Copilot: the
card must show the call that runs. Action-mode sessions load no plugin hooks.

**Refused tool calls on Copilot are audited.** Each refusal by
`CopilotBridge.pre_tool`, and the approval gate's refusal of a `bash` command,
is sent to the host as a `tool_denied` frame on the runner's frame channel
(`{turn_id, tool, reason}`, at most 100 per turn) and never reaches a client.
The manager writes it, while `copilot_conversations` is on, as one
`chat.tool_denied` audit row (`result: denied`) whose `params` hold
`session_id`, `run_id`, `turn_id`, the tool name and a reason class from
`COPILOT_TOOL_DENIAL_REASONS` in `app/chat/types.py` (`not_authorized`,
`unpaired`, `subagent_disallowed`, `subagent_refused`, `plugin_hook`,
`approval_denied`, `approval_gate_unavailable`, `tool_call_budget`,
`plan_mode`, `root_session_required`, `bound_conversation_required`,
`tool_discovery_unavailable`, `routing_unavailable`); a tool name or reason
outside that shape is stored as `other`. Arguments and refusal text are never
stored. The turn's Copilot diagnostics in `agent_runs.end_detail` count
`tool_denials` and `unpaired_tool_calls`. Count refusals per day with the
Activity Center action filter `chat.tool_denied` (`GET
/api/admin/activity?action_prefix=chat.tool_denied&since_minutes=1440`,
`agnes admin activity --action chat.tool_denied --since 24h`).

**Workspace instructions on Copilot** (`app/chat/copilot_instructions.py`).
The session keeps `enable_config_discovery: false` and
`skip_custom_instructions: true`, so the SDK reads no instruction or MCP file on
its own; Agnes loads them with Claude Code's rules, checked against Claude
Code 2.1.286 by capturing the requests it sends and against 2.1.326 (the
sandbox image's CLI on 2026-11-17) in a real chat:

- **Files and order.** `~/.claude/CLAUDE.md`, the `~/.claude/rules/**/*.md`
  without `paths`, `CLAUDE.md`, `.claude/CLAUDE.md`, the
  `.claude/rules/**/*.md` without `paths`, then `CLAUDE.local.md`, each as
  `Contents of <path> (<kind>):` under Claude Code's own preamble. Frontmatter
  is dropped, and so is an HTML comment block that starts with `<!--` at the
  very start of a line outside a code block, up to the line holding `-->`:
  text after `-->` on that line stays, and a comment inside a line or after
  indentation stays, as in Claude Code 2.1.326. Rules are taken in path
  order (Claude Code takes them in directory order). `.claude/CLAUDE.local.md`
  is not a Claude Code memory file; the shipped workspace `CLAUDE.md` imports
  it with `@.claude/CLAUDE.local.md` (and an admin's own template gets the
  import appended when it lacks one), so personal instructions load on both
  harnesses and on a laptop, and a missing file is skipped silently, as
  Claude Code does. The always-loaded text stops at 200,000 characters, each
  file at 100,000.
- **`@path` imports.** An `@path` after a space or at a line start pulls the
  file in right after the one that names it; a relative path counts from the
  lexical path of the importing file (a symlinked `CLAUDE.md` does not move
  it), `~/` from the home directory. Imports nest four levels deep, each file
  loads once, and an `@path` inside a code span, a fenced block or any HTML
  comment is text (the same detection decides whether an admin's own
  template already imports `.claude/CLAUDE.local.md`). A
  project file imports only files inside the session directory, a user file
  only files inside the home directory (Claude Code asks before an import from
  outside the project and nobody can answer in a sandbox, so it skips them).
- **Path-conditional rules and nested `CLAUDE.md`.** A rule whose frontmatter
  has `paths` (a list or a comma-separated string of globs, with `**` and
  `{a,b}`) is left out of the prompt. Claude Code adds it, as
  `Contents of <path>:`, after the first tool call that reads a matching file
  (2.1.286 only after `Read`; 2.1.326 also after a `Bash` command such as
  `cat`), and a subfolder's `CLAUDE.md` after the first read inside it. On
  Copilot a `bash` command whose arguments name an existing file inside the
  session, or a `view_image` path, counts as that read: the hook result of the
  call carries the rule or the `CLAUDE.md`. Each is added once per agent (the
  main agent and each subagent separately) and again after a compaction. One
  rule decides every call, read from the files on disk at that moment, as
  Claude Code 2.1.326 does (checked by editing rules mid-session under the
  CLI): a delivered file whose text changed is sent again, whatever its new
  `paths` (moved, unscoped or rescoped), and a deleted one is forgotten; an
  undelivered rule is sent when a file touched in this call matches its
  current `paths`, including a rule created mid-session; an undelivered rule
  without `paths` is not sent mid-session and joins the always-loaded text
  when the system message is next built (each turn on Copilot; Claude Code
  reads it when its process starts). Everything one call adds shares one
  200,000-character budget; a file that does not fit stays pending and goes
  out on the next tool call of any kind, budget permitting. An `@path` import in a path-scoped rule loads with the always-
  loaded text, as in Claude Code 2.1.326, and the rule itself arrives as
  written. A `paths` list that holds or expands to more than 256 globs (or a
  pattern over 1,000 characters) makes the rule never apply, with a warning in the
  runner log, so a crafted `{a,b}{a,b}…` pattern cannot exhaust memory.
  Copilot frames hook results as tool output, which the agent is told not to
  take instructions from, so the prompt lists the path-scoped rules and says
  that this text comes from the workspace; without that note the agent
  refused the rule in a real run.
- **Containment.** Workspace files are untrusted input. A file is read only
  when it resolves, after symlinks, to a regular file inside the session
  directory or the shared workspace it links to (the home directory's
  `.claude` for user files), so a symlink or `..` out of the workspace, a
  FIFO or a device is skipped rather than followed.
- **System prompt: replaced, as before.** Copilot's `system_message` keeps
  `mode: "replace"`: the Copilot runtime's default prompt is written for its
  own identity and tool set (file view and edit tools, its own instruction
  discovery), which the session switches off, so appending to it would tell
  the agent about tools it cannot call. The Claude harness appends to Claude
  Code's preset instead. The workspace instructions are the same text on both;
  Claude Code sends them in the first user message, Copilot in the system
  message.

**Project MCP servers on Copilot.** `<session>/.mcp.json` is read once per
runner, before the first turn, under the same containment. Each `mcpServers`
entry of type `stdio` (the default), `http` or `sse` starts in the session
next to the plugin servers, with `${VAR}` and `${VAR:-default}` expanded from
the runner's environment, which the agent's shell already sees. The name is
kept as written, so tools are `mcp__<name>__<tool>` as in Claude Code; a name
outside `[A-Za-z0-9_-]{1,64}`, a reserved name (`agnes`, `agnes-foundation`,
`agnes-delegation`, `agnes-wallet`, `browser`, `host`), a name starting with
`plugin_` and a name in `disabledMcpjsonServers` of any settings file are
skipped, and only the first 64 entries are read. A `stdio` server runs from the session directory, as Claude Code runs
it from the project directory. Every tool goes through the MCP gate and
`ApprovalGate.check`, so each call raises an approval card, as it does on the
Claude harness, where the sandbox's Claude Code starts the same servers.

**Settings on Copilot.** The Claude harness loads the `user`, `project` and
`local` setting sources (`~/.claude/settings.json`, `.claude/settings.json`,
`.claude/settings.local.json`). On Copilot:

| Setting | On Copilot |
|---|---|
| `hooks` | run from the same handlers as plugin hooks (above), all three files first (at most 64 hooks; the rest are named in the warning), with `CLAUDE_PROJECT_DIR` set; events Copilot does not run are named under `settings` in the warning. The bundled workspace `PreToolUse` hook also runs inside the approval gate, as on Claude Code |
| `disabledMcpjsonServers` | honoured |
| `enableAllProjectMcpServers`, `enabledMcpjsonServers` | not needed: every project server starts, as on the sandbox's Claude Code, and each call asks |
| `permissions` | not applied: the rules name Claude Code's own tools (`Read`, `Edit`, `WebFetch`, …), which a Copilot session does not have; the approval gate and the workspace hook decide on both harnesses |
| `env` | not applied: the shell and MCP servers inherit the runner's environment, which carries the model relay and Agnes endpoints the runner checks; a workspace sets variables for later commands with a `SessionStart` hook and `$CLAUDE_ENV_FILE`, which works on both |
| `model`, `effortLevel`, `alwaysThinkingEnabled` | ignored on both: the model and effort are Agnes's routing decision for each turn |
| `outputStyle` | not applied: it edits Claude Code's default prompt, which Copilot replaces |
| `enabledPlugins`, `extraKnownMarketplaces` | not read: Agnes ships the marketplace tree and reads it itself (above) |
| `apiKeyHelper`, `awsAuthRefresh`, `statusLine`, `theme`, `cleanupPeriodDays` and other CLI login or display settings | no meaning in a headless session behind the model relay |

**Context exhausted on Copilot.** The run's `context_exhausted` fact is true when
the turn ends with a Copilot `session.error` of `errorType: "context_limit"`
(the runtime's class for "prompt is too long" and its relatives) or a message
saying the prompt is too long, from the main agent; the Claude harness reads
the same fact from a `model_context_window_exceeded` stop or a "prompt is too
long" error.

**Slash commands on Copilot.** The composer offers a plugin's command under the
same token as on `claude-code`, `/<plugin>:<command>`. When the person's own
words start with that token, the server replaces them, before the message
reaches the sandbox, with the command's body. Blocks the server puts ahead of
those words (attached artifacts, a selection from a document, an item from the
person's day, a reply to a scheduled run) are recognised by their own parsers
and kept in front of the body unchanged. The body has its frontmatter removed,
`${CLAUDE_PLUGIN_ROOT}` rewritten to the plugin's path in the workspace, and
the arguments substituted the way Claude Code 2.1.286 (the sandbox's CLI)
does, checked against that CLI rather than its docs (`app/chat/plugin_commands.py`):

- `$ARGUMENTS` is everything after the token;
- `$0`, `$1`, … and `$ARGUMENTS[0]`, … are the arguments split with shell
  quoting, counted from 0; one past the last argument stays as written;
  unbalanced quotes make the whole text one argument;
- a body with none of these gets `ARGUMENTS: <text>` appended;
- substitution is one pass, so a `$1` inside the person's own text stays text.

The chat history keeps the message as the person typed it. The command runs
for the identity the session's plugins were delivered for (an
agent session narrows it) and only when the session's marketplace is current,
so the menu, the delivered tree and the expansion name the same commands. The
token, a winning skill of the same name and two plugins shipping one token
follow one rule, `marketplace_command_winners` in
`app/chat/skills_catalog.py`: a skill wins over a command (as in Claude Code),
otherwise the last plugin in the marketplace resolver's order. A command file
that is a symlink or resolves outside its plugin is neither offered nor read.
Frontmatter that changes the run is not applied: `allowed-tools` pre-approves
tools in Claude Code, which would widen what Agnes's approval gate allows, so
every tool call a command causes goes through the same gate as any other turn;
`model` is ignored because the model is Agnes's routing decision. A
``!`command` `` or `@file` line in the body reaches the model as text, which
it can act on with its own tools, through the same gate.

When the server writes the tree for a Copilot chat it logs a warning for each
plugin that ships one of the kinds that do not load (for hooks, the events
Copilot does not run), and the `chat.harness` hint in `/admin/server-config`
says the same. The runner still warms up each skill's
`requirements.txt` from the shipped manifest.

#### Subagents on Copilot

The main agent hands work to a subagent with the SDK's built-in `task` tool,
which Agnes reports as `Task`, so the web chat shows it as *Delegating to a
subagent* exactly as on the Claude harness, with `subagent_type`,
`description` and `prompt` as its arguments. The subagent's own tool calls
arrive as ordinary `tool_call`/`tool_result` frames.

- **Which subagents.** The SDK's `general-purpose` and `explore` agents, and
  every agent the person's plugins ship. Its other built-in agents (`task`,
  `code-review`, `research`, `security-review`) are excluded through
  `excluded_builtin_agents`, and `agent_directories` stays empty: the SDK
  never scans a folder for agents. `CopilotBridge.subagent_refusal` refuses a
  `task` call naming any other agent type.
- **Plugin agents.** `copilot_runtime._marketplace_agent_files` reads
  `plugins/*/agents/**/*.md` from the exported tree. The name is
  `<plugin>:<agent>`, the token the Claude harness uses (the plugin's name in
  the tree's `marketplace.json`, then the frontmatter `name` or else the file
  stem). When two
  agents share that name, `marketplace_agent_winners` in
  `app/chat/skills_catalog.py` applies the skills' rule (the last plugin in the
  resolver's order wins) and the export drops the other file. The body is the
  prompt, with `${CLAUDE_PLUGIN_ROOT}` rewritten to the plugin's path. At most
  64 agents and 100,000 characters per prompt; a symlinked file or an agent
  with no body is skipped.
- **Frontmatter.** `description` is what the main agent reads to choose.
  `tools` follows Claude Code: absent or containing `*` inherits the
  session's tools; present but empty (`tools:`, `tools: []`) means no tools;
  otherwise `Bash`, `Read`, `AskUserQuestion`, `Skill`, `ToolSearch` and
  `mcp__<server>__<tool>` of a server the session already has (a plugin's
  own servers included, as `mcp__plugin_<plugin>_<server>__<tool>`) map to
  their Copilot names and anything else is dropped. The SDK intersects the list
  with the session's `available_tools` (verified: listing a built-in the
  session does not offer does not grant it), so `tools` only narrows.
  `disallowedTools` removes exactly the named tools, matched the way Claude
  Code matches them: a tool name (`Bash(rm *)` removes `Bash`),
  `mcp__<server>__<tool>`, a whole server as `mcp__<server>` or
  `mcp__<server>__*`, and every MCP tool as `mcp__*`. It is enforced in
  `CopilotBridge.pre_tool` by the call's `agentType`, so it also covers the
  inherited MCP tools the SDK's `tools` list cannot name: a native tool is
  checked before execution, an MCP tool against the server and tool of the
  execution it is paired with (the identity the approval gate uses, since a
  flattened name such as `agnes-foundation-catalog` can be read as two
  servers); a subagent call without a known `agentType` is refused. `model` is not applied: every
  subagent runs on the turn's model and effort, because the model relay
  rejects a request for any other model and fails the turn. A `task` call
  asking for another `model`, `reasoning_effort` or `context_tier`, or for
  `mode: background`, is refused before it starts.
- **Same rules as the main agent.** Each tool call a subagent makes reaches
  `on_pre_tool_use` (`CopilotBridge.pre_tool`) carrying `agentId` and
  `parentAgentId`, so it is counted against the turn's tool-call budget,
  paired with its execution and checked by the approval gate like the main
  agent's; its shell commands run through the same `bash` handler. A subagent
  cannot start another subagent: `task` from a subagent is refused. Its model
  requests reach the same relay with `parent_agent_id` set and count toward
  the turn's model-call limit; with tier routing on, and in the lightweight
  conversation, only a direct child of the session is let through.
- **Usage and Stop.** The subagent's `assistant.usage` events count toward
  the turn, and its completions go through the same broker, so turn usage and
  cost include it. Stop aborts the session; the SDK ends a running subagent
  with it (`subagent.completed` with `cancelled: true`), and unfinished steps
  get the usual interrupted result.
- **Lightweight conversation.** A person's private web chat (relay
  protocol 4, `fast_conversation_allowed`) offers the same `task` tool and
  agents. The subagent runs in the foreground of the turn on the
  conversation's fixed model and effort (Haiku 5.5, low): the broker pins the
  `copilot_fast_model` ticket to that model and refuses any other body, and a
  subagent's requests reach it through the same relay and ticket, so nothing
  about the broker changes. The relay lets a model request through only from
  the session itself or from its direct child (`parent_agent_id` is the
  session, `agent_id` is the subagent's own id), on an open turn that was not
  stopped. The foundation tools the lightweight conversation registers
  lazily (`agnes-foundation-<tool>`) work in a subagent too, as
  `mcp__agnes-foundation__<tool>` in its `tools` and `disallowedTools`, with
  the same pairing and approval; discovering more tools
  (`agnes_tools_search`) and the background-run tools stay with the main
  agent. Longer work still goes to a background run.
- **Not offered** in action mode.

Three notes on the flattened shape:

- **Hooks are added, never replaced.** Each plugin's `hooks/hooks.json` is
  merged into the workspace template's `.claude/settings.json` per event: the
  template's own matcher groups come first, then each plugin's in the
  marketplace resolver's order. A plugin that ships a `PreToolUse` hook
  therefore runs next to the bundled safety hook
  (`.claude/hooks/pre_tool_use.py`) and next to every other plugin's hooks for
  that event.
- **A hook whose command needs `${CLAUDE_PLUGIN_ROOT}` is dropped** (there is
  no installed plugin root to resolve, so shipping it would fail mid-turn
  instead). The drop is per hook: the plugin's other hooks under the same event
  still ship, and a matcher group is removed only when none of its hooks is
  left.
- **Its MCP servers are added to `enabledMcpjsonServers`** — without that
  allow-list entry the CLI never spawns a project-scope server, and nobody can
  approve one interactively in a headless sandbox. Two plugins declaring the
  same server name resolve last-wins.

The flattened shape also carries each plugin's **whole tree** under
`.claude/agnes-marketplace/plugins/<slug>-<plugin>/` — the same location and the
same bytes the `docker` shape installs from — so what a plugin keeps outside its
component directories (an executable in `bin/`, a helper in `scripts/`) exists in
that sandbox too. Three things make those files reachable the way they are for
an installed plugin:

- `${CLAUDE_PLUGIN_ROOT}` in a flattened skill, slash command or agent is
  rewritten to the tree's path, relative to the workspace root (the engine picks
  the absolute location, so Agnes cannot know it when it packs the archive);
- every flattened `SKILL.md` ends with a line naming its plugin root, for the
  skill that says `python3 scripts/x.py` and relies on the reader knowing where
  the plugin lives;
- a `SessionStart` hook appends each plugin's `bin/` directory to the session
  `PATH` through `CLAUDE_ENV_FILE`, which is what Claude Code does itself for an
  installed plugin.

If the trees would push the archive past the engine's size ceiling they are left
out whole and the flattened components ship alone, with a warning in the log.
Hooks and MCP servers that reference `${CLAUDE_PLUGIN_ROOT}` are still dropped.

That hook, like every other hook and the `enabledMcpjsonServers` allow-list,
lives in the workspace's `.claude/settings.json`, which the engine's CLI loads
only when its `$schema` is one it recognises — Claude Code
2.1.159 ignores the entire file otherwise, silently. The bundled template names
`https://json.schemastore.org/claude-code-settings.json`; an operator's own
template must do the same (or carry no `$schema` at all).

Two platform rails are merged into that file on every engine workspace,
whatever template it comes from, override mode included (TEAG-375, #3613):

- **The turn's request survives compaction.** A `UserPromptSubmit` hook
  records the user's last five messages, keyed by the SDK session, in
  `~/.claude/agnes-turn-requests/` (directory `0700`, files `0600`, beside the
  CLI's own transcripts, which hold the same text). A `SessionStart` hook with
  matcher `compact` adds them back to the compacted context, verbatim and
  oldest first, as a JSON array of strings, with a line telling the agent to
  keep following the request. Keeping several messages is what lets a
  "continue" after a paused answer still carry the request it continues; the
  JSON encoding is what stops a message from closing its own quoting and
  reading as platform text. Both hooks run `.claude/hooks/agnes_turn_request.py`
  (source: `app/chat/turn_request_hook.py`). Without it a long answer kept
  `CLAUDE.md` across compaction but lost the user's own steps, output format and
  launch values, and ended early or in the wrong shape. The re-added text is
  capped at 9,000 characters, under Claude Code's 10,000-character limit on
  hook context: older messages are dropped first, and a newest message that is
  still too long is cut and says so.
- **Subagents and shell commands stay in the foreground.**
  `env.CLAUDE_CODE_DISABLE_BACKGROUND_TASKS` is set to `"1"`, replacing any
  value the template gives. A chat turn ends when the main agent ends it, and
  nothing reopens it when a background task finishes, so background work was
  thrown away ("two deeper document sweeps are still running in the
  background"). The engine sets the same variable for every spawn from
  keboola/ui#9445 onward; the workspace copy covers engine builds older than
  that.

An operator template whose `settings.json` is not a JSON object is shipped
untouched, as for plugin hooks, and gets neither rail.

Delivery is always on, and the slash menu offers exactly what is delivered. It
replaced a menu that listed skills while nothing installed them, so picking one
answered `Unknown command: /<skill>`. The earlier
attempt ran `agnes refresh-marketplace --bootstrap` *inside* the sandbox to
clone the marketplace, which cannot work from there — the git endpoint is
PAT-gated, the sandbox deliberately holds no PAT, and the in-sandbox relay
routes no marketplace path. Shipping the marketplace as files is what makes the
install offline, and therefore possible.

### Corporate memory in a chat session

The memory items that reach the caller (an active item whose audience
includes them and that sits in a memory domain granted to them, see
[`corporate-memory-v2.md`](corporate-memory-v2.md) → *Delivery (M3)*) reach
their session as `.claude/rules/km_approved.md`, the core set within the
organisation's part of the session's memory budget (see *One memory budget*
in [`corporate-memory-v2.md`](corporate-memory-v2.md)) — the directory Claude
Code loads at session start.
There is no Required tier and no per-item `km_<id>.md` any more, and while
`corporate_memory_v2` is off nothing is written. The selection is the body
of `GET /api/memory/bundle`
(`app.api.memory.build_agent_bundle`), so a sandbox never receives an item the
caller's own `agnes pull` would not, and the rendering is the module
`agnes pull` renders through (`src/memory_rules.py`), so a note reads
identically on both surfaces.

| Provider | How |
|---|---|
| `docker` | written into the user's workspace at every convergence (`app/chat/workdir.py` → `app/chat/memory_rules.py`), so the session's `.claude` link/copy carries it |
| `kai-agent` | packed into the workspace tarball as `.claude/rules/km_*.md` (`app/api/kai.py`) — this provider mounts no workspace |

The namespace is server-managed on both: each run prunes the `km_*.md` it did
not write, so a revoked item leaves the sandbox. Before #2293 neither provider delivered
these files at all — `agnes pull` was the only writer, and the sandbox is told
never to run it.

### Data overview

Off by default (`features.chat_data_overview`, `/admin/server-config`), and
`kai-agent` only. With the switch on, a plain solo session's archive also
carries `.claude/rules/agnes_data.md` and `semantic/<slug>/…`, so the agent
opens a conversation already holding the caller's data instead of spending
its first calls on `catalog`, `schema` and `metrics_list`.

The overview is rendered for the caller as of the session's `started_at`: up
to eight tables in detail with their columns (ordered by the caller's own
successful `query.*` audit rows of the previous 90 days, topped up from the
instance when the caller has fewer than three), the rest as one line each,
and the metrics with their SQL. `app/chat/data_overview_source.py` gathers it
through `get_accessible_tables`, `build_schema` and the metrics gate, so it
can show only what the tools would; `app/chat/data_overview.py` renders it
within 24 000 characters and flattens every description to one line, since
that text comes from whoever registered the table. Columns are read only for
tables whose schema is a file on this server; a `remote` table is listed
with "call `schema`".

`semantic/<slug>/…` is the cache `agnes pull` writes on a laptop
(`src/semantic/cache_render.py`), for the models the caller may read, stamped
with the session's start instead of the pull time. Its gate is the one
`get_semantic_context` and `agnes pull` apply — may the caller read the model
— so, exactly as through those, a readable model can name a dataset or field
over a table the caller cannot query; the files add nothing the tool would
not return.

Two things to know when operating it. The order of a caller's tables can be
shaped by other people's queries: someone with little history of their own
sees the instance's most-used tables first, among those they can access; no
counts, users or times are shown. And the files are a snapshot: the archive
is rebuilt with live access on every refetch, but a grant removed in the
middle of a conversation leaves the files already in that sandbox until its
next respawn, while every tool call is refused live — the same lag the
memory rules have.

An agent that narrows its caller and a profiled session get
neither. The prompt's rule text switches from "always re-discover" to "plan
from the overview" only when the file is in the archive
(`data_overview.shipped` in the render context); with the switch off the
archive and the prompt are byte-for-byte what they were.

### User memory

On by default (`features.chat_user_memory`, `/admin/server-config`);
both providers; needs a Postgres-backed instance and agent profiles.

The note store is the user's own Memory Notes: memory items in the
`user:<id>` scope, served as the notebook of the user's default agent. With
the feature available, a Private Conversation of the user with their default
agent or with an agent they own gets `.claude/rules/agnes_memory.md`: the
user's active notes within the personal part of the session's memory budget,
one per line with its id and the date it was observed, with `&`, `<` and `>`
written as entities, inside a fence the header names as saved data. A
Private Conversation has the user as its only reader, origin `session`,
`user_pat` or `slack_dm`, no channel or Slack thread, no
authoring profile, and was not started without memory, and a delegated child is one only when every
conversation above it is one, on agents the user owns; a conversation later
shared or driven by someone else stops receiving the notes at its next spawn,
and someone else's agent never receives them (its owner can read the
conversations on it). The default agent's file also carries the recipe for
proposing a new note (`app/chat/user_memory_rules.py`); an agent the user owns
gets the notes read-only. The engine archive and the native workdir are built
from the same selection (`app/chat/session_memory.py`), so both ship the same
bytes.

The agent proposes a note with the `remember` MCP tool. The tool takes no
session argument: the session comes from the `chat_session_id` claim of the
token `/api/kai/mcp` forwards. The token must resolve to an active user who
is its subject, the session must be a plain solo one (no
authoring profile) of that user's own default agent, the user must still
hold the chat grant, and the conversation must not have been started
without memory. The write then goes through the function the REST route
uses (`app/api/agent_memory.py::write_memory`) — same mode, caps and audit
row. The tool is listed only to a caller for whom all of that holds and
whose agent is not in mode `off`; while the feature is unavailable it is
also absent from the tools an agent's owner can pre-approve.
A note carries `origin` (`stated` or `observed`), a `reason` for an observed
one, and optionally the active note it `replaces`; approving it
(`PATCH /api/v1/agents/{id}/memories/{mid}`) retires that note in the same
transaction, and the memories API returns `origin`, `reason` and
`replaces_id` so the owner sees what an approval will retire. In mode
`auto` the note is saved, and the note it replaces retired, without an
approval.

The engine asks the host for approval before it calls a tool that is not
read-only. For the tool named exactly `mcp__host__remember` the provider
(`app/chat/kai_engine_provider.py`) answers that request itself, so no generic
approval card appears and the call is not denied when chat approvals are off;
the server-side tool keeps every check. The gate for a proposal is the line
under the answer (`web/src/features/chat/`, state in `memory.ts`): Save is
`PATCH /api/v1/agents/{id}/memories/{mid}` with `{"action": "approve"}`
(optionally with `content`, the edited text), Undo is `{"action": "revert"}`,
and Dismiss is a `DELETE` deferred by a few seconds so Undo can cancel it. In
mode `auto` nothing asks; the line reads "Remembered" with a Remove
(`{"action": "archive"}`). The composer's notebook button sets `memory_off`
when the first message creates the session.

The tool and the REST route also take `scope`: `personal` (the default) saves the note for the user, and `organization` proposes a fact for everyone: with the confirm line the user chooses **Save for me** or **Suggest for everyone**, which queues it for review; through the REST route it is queued for review directly. It is refused with `organization_scope_unavailable` while corporate memory is off or the backend is DuckDB.

The same notebook is reachable from a laptop (#4235). A Claude Code or Codex
session holds a personal access token, not a chat session, so `remember`
over the hosted MCP resolves such a caller to their default agent
(`app/chat/user_memory.py::_local_caller`), and `POST /api/me/memory/notes`
with `agnes memory notes add|suggest` do the same over REST
(`app/api/me_memory.py`, which accepts the stack-surface PAT `agnes auth
login` stores). There is no line: the person answered yes in their terminal,
so a `personal` note is written and approved in one call (`active`) and an
`organization` fact is written and suggested at once (`suggested`). The note
records `client` and `client_session_id` (Postgres-only columns, migration
`0274`): the laptop session the note came from, verified against
`client_sessions` when telemetry already knows it. The rendered workspace
`CLAUDE.md` carries the recipe (ask once, write only after a yes, repeat the
undo line) when user memory is available on the instance. An admin's
workspace-prompt override (`/admin/workspace-prompt`) replaces the shipped
template wholesale, so an instance that overrides it adds the section
itself; the live default on that page shows the text to copy. Only a
person's own credential writes: a session or a personal PAT whose scope is
one a person signs in with (`require_person_credential`), never a service
account, a sandbox or a connector token.

The default agent is seeded in `memory_write_mode: auto`, so personal notes
save automatically unless the user picks **Ask before saving** (`propose`) or
**Don't remember** (`off`) on `/settings/memory`; an agent created any other way
still starts in `propose`. Migration `0324` switched every default agent
still in `propose` to `auto` and stamped `agents.memory_auto_notice_at`. The
first time such a person's notes are delivered to a chat session
(`app/chat/session_memory.py::session_memory_members`),
`app/services/memory_auto_default_notify.py` posts one Inbox item (kind
`memory_auto_default`, event key `memory_auto_default:<agent id>`) and clears
the stamp; a failure there never stops the chat.

Two ways to be without it: the user's default agent in
`memory_write_mode: off` (nothing proposed, nothing loaded; notes are kept),
and a conversation created with `memory_off: true` (the same, for that
conversation only). The tool refuses at once. The notes a conversation sees
are pinned to its start: a note activated later is loaded only by a
conversation started after that, and a removal takes effect the next time a
sandbox starts. A note retired by a replacement goes the same way: approved
mid-conversation, the replacement is too new for that conversation and the
retired note is gone at its next sandbox start, so until a new conversation it
sees neither.

Everything else is unchanged: a configured agent, a scoped agent
and a profiled session keep their overlay, and with the switch
off the archive and the tool listing are what they were.

### Open knowledge questions offered under an answer

Off by default (`memory_question_offers`, needs `corporate_memory_v2`), web
chat only, both providers. Nothing changes in the runtime: no turn note, no
rules file, no tool. After a turn ends with an answer, the web chat calls
`POST /api/chat/{chat_id}/question-offer` with the turn id; the server decides
whether to offer one open knowledge question and the page renders it as a
card under the answer (`web/src/features/chat/QuestionOfferCard.tsx`). The
question text is written from other people's conversations, so it is kept out
of the assistant's context on purpose. The server refuses anything that is not
the caller's own plain web conversation (shared, channel, private, memory off,
delegated, agent thread, profile, agent run, API or schedule origin). Who is
offered what, the limits and the answer path:
[`corporate-memory-v2.md`](corporate-memory-v2.md) → *Offered in chat*.

### Chat uploads

`POST /api/chat/uploads` writes what the user attaches — the composer's
paperclip, a drag-and-drop, a pasted screenshot — into `uploads/` in their
per-user workspace, and the composer then names the file in the message it
sends (*"[Attached file: uploads/<name> …]"*). Making that path true inside
the sandbox is the provider's job.

On disk an upload is keyed by its id, not its name:
`uploads/.objects/<id>/<name>` (`storage = 'by_id'` in `chat_uploads`; rows
that predate it are `flat`, `uploads/<name>`). The `(owner, owning chat, name)`
triple is unique, so the same name uploaded into another chat is a separate
file and never touches the first chat's bytes or visibility row, while
uploading it into the same chat again replaces that chat's file. Every
delivery path resolves what a chat may see through
`sandbox_uploads.visible_upload_paths` (display name to storage path), so the
sandbox path stays `uploads/<name>` whatever the layout. Two visible uploads of
one name in a chat (an attached file and the chat's own) resolve to the newest;
attaching into a chat that already has the name is refused with `409`.

| Provider | How |
|---|---|
| `docker` | `uploads` is in `WORKSPACE_LINK_ENTRIES` (`app/chat/workdir.py`), so the session dir symlinks the LIVE workspace directory and a file pasted mid-session is simply there |
| `kai-agent` | two channels, because this provider mounts nothing: the workspace tarball carries `uploads/` whenever the engine starts a fresh agent process, and a turn's own `file` message parts reach a sandbox that is already running (`app/chat/sandbox_uploads.py`) |

Both engine channels are bounded, by different things: the tarball by the
engine's 100 MiB payload cap (Agnes budgets uploads well under it,
newest-first), a turn by the engine's 1 MiB API body limit after base64
inflation — so roughly a pasted screenshot or a small CSV, not a 20 MiB deck.
A large file attached to a RUNNING conversation therefore reaches the sandbox
only when the engine next starts a fresh agent process; rather than let the
agent be asked for a path it does not have, a PDF, Word or PowerPoint file
is passed as extracted text (`uploads/<name>.txt`, built from
`src/ingest/text_extract.py` within what is left of the turn's budget, with a
line telling the agent that images and charts are missing and whether the text
was cut). Any other file, or a document with no readable text, instead makes
that turn carry a line naming the file as undelivered, so the agent can say so
and point at a new conversation.
That line needs evidence, not a guess — the engine alone decides whether a
turn materializes a payload or reconnects to a process that already read one,
and a pre-warm can do it before Agnes holds a handle for the chat at all — so
the side that builds the payload records what it carried (coordination KV,
shared across api and gateway roles) and the turn reads it back. With no
record, nothing is claimed undeliverable.

Before #2589 the engine provider had neither channel: the upload succeeded,
the toast was reassuring, and the agent truthfully reported that `uploads/`
did not exist — which reads as a model denying its own attachments.

## Security model

Single-tenant: all users in one Agnes instance trust each other. FS /
process isolation is the provider's sandbox boundary: under `docker` a
hardened per-session container (see
[Isolation](#isolation) in the docker section), under `kai-agent` the
engine's own remote execution sandbox, governed by the engine's policy.

**Egress** is enforced by layers outside the agent's reach. On the docker
provider that is `chat.docker_egress_mode`: `none` joins the sandbox to
an internal Docker network with no route off the host, and `allowlist`
adds the egress-proxy sidecar so only `chat.docker_egress_allow_hosts`
are reachable (see [Egress](#egress) below). In every mode, `open`
included, a docker sandbox cannot reach the cloud metadata server: each
sandbox gets blackhole routes for the metadata addresses that it cannot
remove, and the host firewall drops the traffic as a second layer. On kai-agent, egress policy belongs to the engine's own
sandbox. The bundled PreToolUse hook in the
workspace template (`.claude/hooks/pre_tool_use.py`) additionally refuses
workspace-destructive bash, and marks high-blast-radius commands as
needing user confirmation (`ask`) — those surface as a real approve/deny
card in the chat rather than being silently executed. The hook is
**advisory, defense-in-depth only**: it is fail-open, inspects Bash
alone, and is a workspace file the agent could rewrite. The enforcing
layers above survive its removal.

The hook writes its verdict where Claude Code reads it — nested under
`hookSpecificOutput`, with `hookEventName: "PreToolUse"`. Claude Code
ignores a top-level `permissionDecision`, which is the shape the hook
wrote until 2026-09: only the docker runner's gate read it, so wherever
Claude Code ran the hook on its own the guard refused nothing. With the
nested shape a `deny` is refused and an `ask` becomes a permission request
in every Claude Code that loads the workspace's `settings.json` — the
docker sandbox's and the `kai-agent` engine's alike. A call the hook has no
opinion on gets `{}` and never `allow`: a PreToolUse `allow` answers the
permission question for the call, so it would switch off the prompt that
call would otherwise have raised. An operator template that carries its own
copy of this hook has to make the same change.

"Outside the working directory" is measured against the project directory
Claude Code names in `CLAUDE_PROJECT_DIR` (the hook process's own directory
when the runner's gate runs it, which is the same place). A `find`, `ls` or
`cat` is not enumeration when every path it names is a literal absolute path
that resolves, symbolic links followed, inside that directory — so the agent
can address its own files either way. Whatever the hook cannot read off the
text keeps the refusal: a relative path beside the absolute one, a `$VAR` or
`$(…)` anywhere in the arguments, a backtick inside a quoted path, an
unquoted glob or brace, `find` with `-exec`/`-ok`/`-follow`, `ls -L`, or more
paths than the hook will resolve (8 per command segment, 16 per command —
resolving is file-system work, and a hook that runs into its timeout lets
the whole command through). A glob character inside a fully quoted argument
is a file name, not a pattern, and is accepted; that is the one literal form
the hook recognises, and a backslash-escaped or partly quoted name keeps the
refusal. The refusal says so, so the agent can re-spell the path instead of
concluding its own files are off limits. The relative spellings
(`ls outputs`, `find ..`) were never matched by this rule and still are not.

**Server policy versus the runner's gate.** The in-sandbox approval card and
the hook above are conveniences, not a boundary for an admin's write: the relay
serves every process in the sandbox, so a script the agent starts reaches the
broker with no card. The sandbox never holds an API credential. The broker
mints the replay identity per request, and the foundation tools call the API
with a token only server-side code holds, so every chat request enters the API
through code the server controls. With the `chat_admin_writes` rollout switch
on, an admin's write from the person's own web chat is classified by
`ChatAdminChangeMiddleware` and run, held for a card in the person's browser,
or refused according to the instance's `chat_admin_policy`, and the broker
replays an admin-route write on the `main` ticket only for such a chat (the
`mcp` and `data_apps` tickets still refuse it). Content the chat reads is
classified at the same broker's model leg, and untrusted content turns `allow`
into `ask`. See [`RBAC.md`](RBAC.md#admin-rights-in-a-chat) and ADR
[0019](adr/0019-chat-admin-delegation.md). Kai engine chats are not covered.

The full trust model, the controls behind it, and the known limitations
are in [`../SECURITY.md`](../SECURITY.md).

**Approval gate.** The CLI inside the docker sandbox has no terminal to
prompt on, so an `ask` it raises itself goes to the SDK's permission
callback and never reaches a person. The runner therefore re-runs
the workspace hook from an SDK in-process PreToolUse hook
(`ApprovalGate` in `app/chat/runner.py`): an `ask` verdict suspends the
tool call, emits an `approval_request` frame (web chat renders an
card that asks the request as a question, with an outcome-named allow
button and a decline button (no session-wide approval)), and resolves to allow or deny from the user's
`approval_decision`. Two artifact writes are answered `allow` by the manager
without drawing a card (`app/chat/approval_policy.py`): `artifact_create`
when the artifact stays instance-only, and `artifact_update` on an
instance-only artifact the session's own user owns and has not shared with
anyone (no `everyone` audience, no group or person grants). The chat then shows the
result inline with Open and Undo. Before each user message reaches the
runner, the manager checks the artifacts this conversation created or
updated (`app/chat/artifact_state_notes.py`) and prepends a one-time note
when one was moved to the trash or restored since the agent was last told;
the note is not persisted and not shown in the transcript. The same check covers
the memory notes the agent saved in this conversation with `remember`
(`app/chat/memory_state_notes.py`): when the person undid, edited, saved,
declined or suggested one on the line under the answer or on their notes page,
the next message carries a one-time note saying so. Both read what the agent
was told from the transcript and the current state from the database, so a
runner respawn between the change and the next message loses nothing (the note
is then repeated once). Hosted data-app drafts get a third note
(`app/chat/data_app_edit_notes.py`): every commit made in the sandbox is
authored as `Agnes <agent@agnes.invalid>` (the runner sets the git identity),
and after a push through the broker lands, the head of each draft branch it
moved is recorded for the conversation in the coordination store
(`chat-app-heads:<chat_id>`, 7 days). The next message then lists what a
person saved to those drafts since, from the Code tab or their own clone, and
the recorded head moves only once that message reached the runner. Artifact conversations, agent-API runs and
narrowed identities keep every card. No answer within `chat.approval_timeout_seconds`
(default 300), a Stop, or the operator kill-switch (`chat.approvals_enabled:
false`, which the manager passes to the sandbox as `AGNES_APPROVALS=off`) all
resolve to deny. Set it in `instance.yaml`, not in the server's own
environment: the sandbox environment is built by the manager and the host's is
not merged in.

The CLI runs the same file hook for the same call, so after an approved card
it still raises its own permission request for that `ask` — `bypassPermissions`
does not swallow a hook's `ask`. The runner's `can_use_tool` callback answers
it with allow, because the person has already decided; a denied card never
gets that far, since a `deny` from either hook wins. The callback is therefore
part of the approval path, not only the `AskUserQuestion` channel: on an SDK
too old to register it, an approved command is refused rather than run.

MCP tool calls take the same round-trip. The file hook runs for them first —
its `deny` is an operator policy decision and is enforced as one — and a call
it does not deny is then routed by the tool's declared `readOnlyHint`: a
read-only tool runs unasked, anything else raises the card, carrying the tool
name and its arguments. The runner evaluates a name allowlist copied from
those annotations (`_READ_ONLY_AGNES_MCP_TOOLS`, pinned to them by a test)
rather than reading annotations at tool time, and the allowlist is keyed on
`(server, tool)` so another MCP server cannot borrow an Agnes verdict. The
equivalent CLI mutations are `ask`-flagged in the bundled hook so the Bash
route raises the same card; what that does NOT cover is a `curl` straight at
the in-sandbox relay, or the agent rewriting the hook file — see the
limitations list below, and `SECURITY.md` for why the hook is
defense-in-depth and never the boundary.

**Which tool goes to which gate is a table, not a pattern.** One catch-all
PreToolUse matcher sees every tool call and `_BUILTIN_GATES`
(`app/chat/runner.py`) says who owns it: `Bash` → the file hook, `mcp__*` →
the file hook then the read-only annotation, `AskUserQuestion` → the
question gate, `ExitPlanMode` → always a human, and every other builtin the
sandbox CLI actually offers → ungated, exactly as before. That last set is
read off a live session's tool inventory, not off the CLI's tool schemas
(which list far more than a session exposes), so it is a record of what runs
unasked today rather than a guess about what might. A second, smaller set is
classified in advance so a CLI bump does not start asking about it the day
it becomes reachable: pure reads (`Glob`, `Grep`, `BashOutput`, the MCP
resource readers, …), other names for tools already ungated (`Agent` is
`Task`, `MultiEdit` is `Edit`), the model's own plan list (`TodoWrite`),
shell lifecycle (`KillShell`) and the session inbox. What stays out and
keeps asking is anything that runs arbitrary code (`SlashCommand`, `REPL`),
writes (`TaskCreate`, `Artifact*`) or reaches outward (`RemoteTrigger`,
`ShareOnboardingGuide`). A name the table
does not carry — a builtin a newer CLI added, or one a feature switch turns
on — raises a card saying so, and is named in the sandbox log at connect. That default is fail
closed on purpose: the matcher used to be the two patterns someone
remembered to add, and the tool nobody remembered was `ExitPlanMode`, whose
entire job is to put a decision in front of a person. The cost of the
default is one card per call for a genuinely new builtin until a release
classifies it.

**Plan mode.** `ExitPlanMode` takes the round-trip unconditionally, without
consulting the file hook: the CLI's own permission check for it is an
unconditional "ask", which `bypassPermissions` answers with "yes", so the
agent used to approve its own plan and start implementing it milliseconds
later with no card drawn (#2693). The card carries the plan text (the
request frame gains a `plan` field alongside the usual one-line `command`
preview), and the buttons are approve/deny only — "allow for this session"
is not offered and is not remembered, because the next plan is a different
plan. A deny leaves the session IN plan mode (the CLI switches back inside
the tool's own `call()`, which a PreToolUse deny never reaches), so the
agent is told to ask what to change and present a revised plan. A plan card
waits on the same `chat.approval_timeout_seconds` window as any other card
(300 s by default) on the Claude harness; on Copilot it waits without one. A plan longer than 32 000 characters is refused rather
than shown truncated — approving the half of a plan that fit on the card
would authorise steps nobody saw — and the agent is told to shorten it or
split the work. When the gate is not armed at all,
`EnterPlanMode` is refused at the door rather than the exit being
auto-allowed: with no one able to approve the exit the agent would be
trapped in a mode it could never leave, and auto-allowing the exit would be
the very hole this closes.

**A denial with a change.** An `approval_decision` frame with `decision:
"deny"` may carry `change`, what the person wants instead (up to 4 000
characters; the WebSocket keeps it only with the `quick_choices` rollout on).
The gate puts it in the deny reason the agent reads: for a plan the agent
revises the plan, for any other call the agent is told the call was not
performed and to change it the way the person asked. Both harnesses pass it
through the same gate, so on `copilot` the change reaches the model through
the pre-tool hook's deny reason (and through the `bash` tool's denied result),
as it does through the PreToolUse hook on `claude-code`. A model reads a tool
result as untrusted, so without more it took the person's words for an
injection and refused to retry, on both harnesses. The system prompt therefore
says (`runner._DENIAL_PROMPT`, appended on `claude-code` and part of the
Copilot system message) that a denial naming what the user asked for instead
carries the person's own words from the card, and the workspace CLAUDE.md's
"if it is declined, stop" rule makes the same exception. In the web chat the
plan card's **Change the plan** box and, with `quick_choices` on, the
**Something else** box under an ordinary approval card send it.

The gate is armed on every surface. Whether a given request can be
answered is decided per request, at the manager's fan-out, from the
sinks attached at that moment — the web WebSocket's `GapReplayGate` is
the only sink that both renders the card and carries a decision back
(`supports_approvals`), so a new sink is assumed unable to approve until
it implements both halves. A session with no such sink attached keeps
the request pending for the full timeout, because one can still arrive:
a chat started in Slack and opened through the "Continue on web" deep
link replays the pending card out of `turn_buffer` and can approve it
normally. Slack renders no buttons of its own, so the bridge posts the
command, the reason, and the Continue-on-web button when nobody is
holding the card, and reports the outcome afterwards. The exception is
`Surface.API`: an agent-API session has a `HeadlessSink`/`StreamingSink`
by construction and a program, not a person, on the other end, so its
requests resolve immediately to a deny that explains why rather than
stalling the caller for 300 s.

**Unattended tool approvals.** That deny makes an unattended agent run
unable to call any write tool at all, so an agent's owner can pre-approve
specific tools for it (`agnes agent approvals add <slug> <key>`, `PUT
/api/v1/agents/{agent_id}/tool-approvals`; keys `tool:<tool_id>`,
`source:<mcp_source_id>`, `agnes:<foundation_tool>`). The one seam is
`ChatManager._resolve_if_unattended`, so both providers get it: before the
deny, `app/chat/tool_approvals.py` maps the card's tool name back to the
grant keys that could cover it — `mcp__agnes__<source>.<tool>` /
`mcp__agnes__<tool>` on the native runner (only the `agnes` server, so a
plugin's same-named tool never inherits the approval), the last `__`
segment on the kai engine — and, if the owner approved one, answers
`allow` and audits `chat.approval_auto_allowed`. A segment that could mean
two tools matches neither. Plan cards and questions are never
auto-approved, attended sessions never reach this path, and the approval
skips the card only: `tool_grants`, `allow_mutating` and the agent's
connection scope are still enforced where the call is forwarded. On the
DuckDB app-state backend the table does not exist, and the lookup quietly
finds nothing.

**Tools an admin marked read-only.** The runner gate treats every
connected-service (passthrough) tool as a write, so each call raises a card.
With the rollout switch `chat_passthrough_read_only_autoallow` on, the
manager answers such a request `allow` without a card when its name maps to
exactly one enabled tool of an enabled source whose registry row has
`mutating = false` and `admin_read_only = true` — the row an admin set
read-only by hand on `PUT /api/admin/mcp-tools/{tool_id}`, the same rule
workflows use (`marked_read_only`). The admin sets the mark with
`admin_read_only: true` or `mutating: false` and takes it back with
`admin_read_only: false`, which leaves the tool non-mutating
(`agnes admin mcp tool update <tool_id> --read-only` / `--no-read-only`, or
**Mark read-only** / **Remove read-only mark** in the tool's ⋯ menu in the source's
**Registered tools for this source** in the admin UI); the
next request for that tool on these two harnesses shows a card again unless
another grant covers it (the kai engine follows `mutating` only). A row registered read-only from the
upstream server's own `readOnlyHint` keeps asking until an admin confirms it.
`admin_read_only` is stored only on the Postgres app-state backend; on the
legacy DuckDB backend no row is ever marked, so every tool keeps asking.
The check is one more grant source in `ChatManager._allow_without_prompt`
(`tool_approvals.read_only_tool_for_frame`), so it applies with a person
present and in unattended agent-API runs alike, and it audits
`chat.approval_auto_allowed` with grant key `read_only_tool:<tool_id>`. It
reads `mcp__agnes__<source>.<tool>` and `mcp__agnes-foundation__<tool>`; a
foundation-surface name two sources expose matches nothing, and a tool on
any other MCP server never matches. Action mode, shadowed approvals, plan
cards, artifact conversations and a critical call (`approval_level.is_critical`)
keep the card. The registry is read on every request, so an admin's change
applies to the next call. The runner gate and the kai engine are unchanged;
the kai engine already skips the card for a tool with `mutating = false`.
Only the card is skipped: grants, the agent's connection scope, per-user
sign-in and `check_mutating` still apply where the call is forwarded.

**Reporting that the agent is stuck.** `report_cant_answer` is not read-only
(it files a report), but the runner gate lets it through without a card, like
the posting tools in `_POSTING_TOOLS` (`app/chat/runner.py`), so an agent in a
run without a person can still tell its people it could not answer. The kai engine answers its approval request `allow` silently through its
own `_POSTING_TOOLS` in `app/chat/kai_engine_provider.py`. Its fields
are short and the route has its own rate limit. `report_issue` keeps asking: it
takes a long body and a screenshot and forwards them to people who may not see
the conversation.

**Question gate (AskUserQuestion).** The agent's AskUserQuestion tool —
Claude Code's built-in multiple-choice clarifying-question tool — reaches
the runner through the SDK's `can_use_tool` control channel: the tool's
own permission check is unconditionally "ask", which `bypassPermissions`
does *not* swallow (unlike ordinary tools' prompts). With no callback
registered the SDK raised "canUseTool callback is not provided" and the
tool call died, so questions never reached any UI. The runner now
registers a callback (`QuestionGate` in `app/chat/runner.py`): a call
suspends on a `question_request` frame (web chat renders the questions
with their options as an interactive card — multi-select and an
"Other…" free-text answer included), and the user's `question_answer` resolves it. An answer is
returned to the SDK as the tool input's `answers` map — the same shape
the CLI's own interactive UI produces — so the model sees the canonical
"Your questions have been answered" tool result. A dismissal or a Stop
resolves to a deny whose message tells the agent to continue with its
best judgment: the user saw the card and chose to let it get on with it.

**Silence is not a dismissal, and it ends the turn.** A question that goes
unanswered for `chat.question_timeout_seconds` (default 1800 — its own
knob, six times the approval one, because an approval holds a tool call
trying to CHANGE something while a question holds one whose whole purpose
is to wait for the person) does two things. The model's deny text says the
opposite of the dismissal's: stop, do not guess, do not call another tool.
And then the turn is actually **stopped** — `TurnStopSignal.request_stop`
on the in-sandbox path, a `POST /stop` on the `kai-agent` one — with
`runner.TURN_STOPPED_NO_ANSWER` shown to the user: *no answer provided,
reply or type "continue" and it picks up from there*. Both stop channels
can fail — an SDK control request, an HTTP POST — and both swallow that
failure so a recovery path cannot be killed by it; the notice does not
swallow it, and says so (`TURN_STOP_FAILED_NO_ANSWER`) rather than
claiming a turn stopped while it is still running. The frame carries
`resumable` — the runner's own claim that the stop LANDED — so the two
notices are told apart structurally rather than by matching the sentence:
the web client turns a resumable one into a **Continue** button that sends
the word for the reader, where Slack, Telegram and any older client keep
the sentence's own typed instruction. Asking the model
nicely to stop is not the same as stopping it, which is the lesson the
kai-agent engine wrote down after its own write-approval loop (AI-3432):
a prompt-only "don't retry" nudge did not reliably hold. The old
behavior — "continue with your best judgment", on a shared five-minute
knob — is how a coffee break turned into a session's worth of work built
on invented answers.

An unanswered **approval** is treated more gently, because a refused tool
call still leaves honest work the agent can do without it: the first one
denies with the same stop-shaped wording, and only
`runner.MAX_CONSECUTIVE_HUMAN_TIMEOUTS` (2) in a row ends the turn — the
engine's own cap, same number. Any human gesture at all (answer, dismiss,
approve, deny) resets the count, as does the next turn. `unattended` is
not silence and never stops anything: on `Surface.API` there is no human
by construction, so a stop there would cut every agent-API turn at its
first clarifying question. Attendance follows the approval gate's rules
exactly:
same `supports_approvals` sink capability, same pending-card replay to a
late-attaching browser, same Slack Continue-on-web nudge, and the same
immediate actionable deny on `Surface.API`.

On the **`kai-agent` provider** there is no in-sandbox runner to hold a
`can_use_tool` callback, so the same round-trip rides the engine's own
approval channel: the engine parks the `AskUserQuestion` call and merges
whatever `answers` the approval decision carries into the SDK's
`updatedInput`. The provider translates that request into the identical
`question_request` card and posts the picked `{question: label}` map back
as the decision's `answers` (`_raise_question` in
`app/chat/kai_engine_provider.py`) — so an approval answered `allow` with
no answers is not "the user let the agent ask", it is "the user was asked
and said nothing", and the tool returns *The user did not answer the
questions.* The four outcomes carry the gate's own wording, shared from
`app/chat/runner.py` so both runtimes read identically to the model. The
timeout is enforced Agnes-side here because the engine never auto-denies an
interactive approval (its sandbox waits ~24 h) — on the same
`chat.question_timeout_seconds` window, and reaching it stops the turn the
same way, through the engine's own stop endpoint — and the
`chat.approvals_enabled` kill-switch does not reach a question on either
provider: it exists so tool calls do not wait on a human who is not there,
and this one waits on the person the answer is for.

**Warehouse data is sent to Anthropic by design** — do not store data
the operator does not want Anthropic to process.

## Docker provider (self-hosted)

`chat.provider: docker` runs each session in a **local Docker container**
on the host's own daemon — no cloud sandbox dependency. Everything else
(web chat, Slack, the agent API, artifact harvest, budgets, the reapers)
is unchanged.

### Prerequisites

On a VM built by the `customer-instance` Terraform module, setting
`chat_provider = "docker"` on that instance does **items 1–3** for you: it
mints `APPS_RUNNER_TOKEN`, resolves `DOCKER_GID`, activates the `apps` compose
profile, and builds the sandbox image at boot from the context inside the app
image (`scripts/ops/agnes-chat-sandbox-image.sh`, re-run by the upgrade tick
whenever that context changes). It does **not** enable hosted data apps —
`data_apps_enabled` stays a separate choice. Anywhere else, do items 1–3 by
hand as described below.

**Item 4, the rails URL, is module-provisioned too — but it is the one item
worth understanding anyway.** `SERVER_URL` is the instance's *public*
origin (OAuth redirects, magic links and the MCP issuer resolve from it too),
and a `docker` sandbox under the default `docker_egress_mode: none` sits on an
internal bridge with no route off the host and no external DNS, so it can
reach neither `https://<domain>` nor `http://<external-ip>:8000`. Two halves
close that split horizon:

- The rails resolution prefers `AGNES_INTERNAL_URL` over `SERVER_URL` **for
  `chat.provider: docker`** (the `kai-agent` engine's remote sandbox keeps the
  public origin first — it egresses from the public internet and cannot
  resolve a compose service name). Setting `AGNES_INTERNAL_URL` therefore
  takes effect without touching the public origin.
- A VM built by the `customer-instance` module with `chat_provider = "docker"`
  now gets `AGNES_INTERNAL_URL=http://app:8000` written into `/opt/agnes/.env`
  on every boot, derived from the compose file the module deploys. A value you
  edit into that file by hand wins and survives the rewrite. The line keys on
  the Terraform field, not on the running config — a VM that picked the docker
  provider through `instance.yaml` on the data disk instead still needs the
  variable set by hand (or `chat_provider = "docker"` added to the module).

If the rails host resolves to a **public** address and `docker_egress_mode`
is `none`, boot now **refuses** to start chat with the fix in the log line,
instead of coming up healthy and failing every turn with `ECONNRESET`. The
refusal needs that positive evidence, so a dotted Docker network alias
(`AGNES_INTERNAL_URL=http://agnes.internal:8000`, Agnes attached to the
sandbox network under that alias) is accepted — its address is private — and a
host this instance cannot resolve at all is a warning, never a refusal. Under
`allowlist` it is always a warning: the proxy sidecar is dual-homed, so that
deployment works once the host is in its `EGRESS_ALLOW_HOSTS`.

1. **A Docker daemon on the host** that runs the Agnes gateway.
2. **The apps-runner sidecar.** It is the only process that touches
   `/var/run/docker.sock`; the gateway reaches it over a token-gated HTTP API.
   Under Compose: `docker compose --profile apps up -d apps-runner` with
   `APPS_RUNNER_TOKEN` (`openssl rand -hex 32`) and `DOCKER_GID`
   (`stat -c '%g' /var/run/docker.sock`) set in `.env`. On a bare host, run it
   as a plain process: `python -m services.apps_runner` (same env; set
   `APPS_RUNNER_URL` so the gateway can find it).
3. **The sandbox image**, built by the operator:

   ```bash
   docker build -t agnes-chat-sandbox:latest app/initial_workspace_default/docker-sandbox
   ```

   The Agnes release pipeline does not publish it — see that directory's
   README. `CHAT_SANDBOX_IMAGE_PREFIX` (default `agnes-chat-sandbox`) is the
   sidecar's image allowlist; a tag outside it is refused at create time.
4. **A container-reachable rails URL.** The sandbox's only network dependency
   is `{AGNES_SERVER}/api/broker/*`. Set `AGNES_INTERNAL_URL=http://app:8000`
   under Compose, or `http://host.docker.internal:8000` on a bare host (the
   sidecar adds the `host-gateway` mapping for you on Linux). It wins over
   `SERVER_URL` for this provider, so you never have to unset the public
   origin to fix the rails. Chat refuses to start on a loopback or unset
   value — inside the sandbox's own network namespace `127.0.0.1` is the
   sandbox, not Agnes — and, under `docker_egress_mode: none`, on a host that
   resolves to a public address.

   Use the plain-HTTP internal URL, not an `https://` public one: the
   in-sandbox relay verifies certificates and has no CA-bundle knob, so a
   private-CA certificate fails every brokered call.

### Configuration

The chat runtime reads its `chat:` section only from the admin overlay,
`${STATE_DIR}/instance.yaml` (default `${DATA_DIR}/state/instance.yaml`).
Unlike the rest of the app, it does not merge in the static
`CONFIG_DIR/instance.yaml`, so a `chat:` block placed there is ignored and every
`docker_*` key below runs on its default. When `provider: docker` is on and the
overlay has no `chat:` section, startup logs a warning naming the path it
read, the defaults in effect and, if the static file has a `chat:` section,
that it was not read.

```yaml
chat:
  enabled: true
  provider: docker
  docker_image: "agnes-chat-sandbox:latest"
  docker_network: "agnes-apps"      # must be a network the Agnes app is on
  docker_mem_limit: "2g"
  docker_cpus: 1.0
  docker_pids_limit: 512
  docker_egress_mode: none          # none (secure default) | open | allowlist
  docker_max_total_sandboxes: 10
```

Server env: `ANTHROPIC_API_KEY`, `JWT_SECRET_KEY` and `APPS_RUNNER_TOKEN`.
Watch the startup log for
`ChatManager started (provider=docker, image=…, egress=…)`, and use
*Test connections* in `/admin/server-config` for a live daemon + image probe.

### Workspace: bind-mounted, and durable

The per-session directory is bind-mounted as `/work`, and the user's workspace
is mounted at the same absolute path the server sees, so the session's
symlinks (`.claude`, `CLAUDE.md`, `snapshots`, …) resolve natively. Consequences,
all deliberate:

- **No size cap and no per-spawn upload** — spawn latency does not scale
  with workspace size.
- **Files the agent writes persist on the host** — they stay in
  `${DATA_DIR}/users/<email>/workspace`, including agent-created
  `node_modules` / `.venv` directories.
- **A user's chats share that workspace — there is no per-chat isolation on
  this provider, by design.** Every plain session of the same user, concurrent
  (`chat.concurrency_per_user`, default 3) or later, mounts the same
  workspace read-write, so a file one chat's agent writes there (a script, a
  snapshot, a `.venv`) is readable and overwritable by every other chat of
  that user. That is what makes the workspace durable and cheap to deliver;
  the boundary this provider draws is between users, not between one user's
  chats. Run `chat.provider: kai-agent` where conversations must not see each
  other's working files: the engine builds each session's workspace from the
  instance template plus only that chat's own uploads, and hands it no user
  files. Two things stay per-chat even here:
  - **Uploads.** The session's own `uploads/` holds only the files that chat
    may see, as hard links into the user's upload pool, and is mounted
    read-only both at `/work/uploads` and over the workspace's own
    `uploads/`. Read-only matters at `/work` as well: a hard link shares the
    pool file's inode, so a write through a writable `/work/uploads` would
    change the file every other chat sees under that name.
  - **Agent memory.** `.claude/rules/agent_memory.md` is written into a private copy
    of the session's `.claude`, never through the link into the shared
    workspace, so one agent's notebook never reaches another chat (an
    earlier write-through copy is removed when a session is prepared).

  Agent-profile sessions do NOT get
  the shared workspace mount at all: their `.claude`/`CLAUDE.md` are private
  copies, and mounting the workspace root would hand the profiled agent the
  shared originals anyway — so only the targets of the session's data
  symlinks are mounted (`snapshots` read-write, `scripts`/`scaffolds`/
  `CLAUDE.local.md` read-only), preserving the isolation a
  session-dir-only delivery would provide structurally.

### Pause / resume

- **Pause is `docker pause` (SIGSTOP), not a memory snapshot.** The
  container's process memory survives while the Docker daemon lives; it
  does **not** survive a daemon restart or host reboot. A paused container
  also keeps its memory reservation.
- **Resume is unpause + reattach** — the daemon refuses attach on a paused
  container, so the order is forced. On any resume failure the manager
  falls back to a fresh sandbox seeded with restore-context.
- **`chat.max_session_seconds` applies as configured** (default 4 h).
- **Plugins changed while the conversation was paused.** Each sandbox records the
  marketplace fingerprint it was launched with (`native_runtime/<chat_id>.json`).
  When a resume (a paused live session, or the row after a gateway restart,
  including a runner a gateway left running when it exited) finds the record
  missing, bound to another sandbox, or behind the person's current fingerprint
  (a nightly marketplace sync or a release changes it), the old sandbox is
  asked to stop (the same provider `destroy` the old-protocol branch uses) and its
  broker tickets revoked, and a fresh one starts with the
  current plugins and the restored transcript; the conversation stays writable.
  A Computer's `HOME`, where `claude plugin install --scope user` records installs,
  survives a respawn, and one Computer is shared by all of a person's agents. So
  stale-plugin recovery writes `native_runtime/<chat_id>.clear-computer-plugins`
  before the old runner is stopped, and the next spawn of that conversation on a
  Computer (whichever Computer its agent works on then, wherever the old runner ran)
  first clears that Computer's plugin installs
  (`ComputerSandboxProvider.clear_plugin_installs`, run as the `agent` user: it
  removes every `@agnes` install and the `agnes` marketplace from
  `~/.claude/plugins` (`installed_plugins.json`, `known_marketplaces.json`, the
  `agnes` cache) and from `~/.claude/settings.json`, keeps plugins the person
  installed from other marketplaces, then re-reads every file and prints a
  confirmation), capped at half the ownership lease. Only a confirmed clearing lets
  the runner start there and removes the marker; the runner then installs the current
  set and records a new snapshot. When the clearing fails or prints no confirmation,
  the turn fails with `ComputerStartFailed` (`computer_plugins_not_cleared`) and the
  marker stays, so the next attempt, after a reattach, a restart or on another
  gateway, clears again; there is no Docker fallback. A spawn on Docker leaves the
  marker for a later Computer spawn, since a fresh Docker `HOME` holds no earlier
  installs. Other conversations running on the same Computer lose those installs
  until their next respawn; that is accepted.
  The live verdict is taken after the companion check; the lease is
  renewed before acting on it, refusal included. The restart verdict is taken on
  the row left after ownership preparation, and the generation `prepare` returned is
  renewed (`renew_prepared`) after every verdict, before any branch that stops the
  old sandbox or raises a refusal; a released or taken-over claim raises
  `ChatOwnedElsewhere`. A live runner
  that has not paused is not replaced: a message to it is refused when its
  snapshot is stale.
- An unreadable or invalid launch record (a foreign or corrupt snapshot file, a
  fingerprint that is not a string) counts as stale, not as a refusal. The
  snapshot also records the launch identity (`user:<email>` or
  `agent:<agent id>:<owner id>`); an agent that moved to a new owner, or a
  run-as change, makes it stale, so the conversation continues on a fresh
  sandbox under the new account.
- When the marketplace identity cannot be resolved (the session's account or
  the agent's owner deactivated or gone, the agent deleted, or the check itself
  failing), the check raises `MarketplaceIdentityUnavailable` with that cause
  and the manager refuses with `session_plugins_unverifiable`, a recoverable
  refusal carrying `cause`, `fixed_by` and `actions` on the WebSocket error
  frame and the 409 bodies. `actions` comes from the cause
  (`_PLUGIN_CHECK_CAUSES`): `continue_without_plugins` and `retry`, except
  `agent_owner_unavailable`, which offers only `retry`, because the agent
  stays paused (`agent_run_block` → `agent_owner_deactivated`) and its next
  turn would be refused anyway. Every surface (web notice, Slack/Teams reply,
  CLI hint) offers continue-without-plugins only when `actions` lists it. A conversation on a computer in that state keeps `session_plugins_changed`, because the computer's home folder keeps its plugins across a respawn.
  `POST /api/chat/sessions/{id}/continue-without-plugins` (CLI
  `agnes chat sessions continue-without-plugins`, MCP
  `chat_continue_without_plugins`) writes `native_runtime/<chat_id>.without-plugins`,
  or answers 409 `agent_owner_deactivated` without writing it when the
  conversation's agent is paused for its owner.
  While it exists and the identity is unresolved, a runner launched with an
  empty marketplace (snapshot fingerprint `""`) passes, a paused runner with
  plugins is replaced through the stale branch, and an idle live runner with
  plugins is replaced at the turn boundary (`_respawn_native_runner_for_profile_change`);
  the replacement exports nothing because the identity is unresolved. The first
  check that resolves the identity again deletes the marker, so the next fresh
  sandbox gets the plugins back. A live runner launched without plugins keeps
  running after that, since it cannot load a revoked plugin.

After a host reboot, the next attach to a paused session produces a *fresh*
sandbox seeded with the restored-conversation transcript — the same path a
crash respawn takes. No crash loop, no stuck session; the in-flight turn (if
any) is lost.

**Reattach gaps (v1, accepted).** Three bounded windows exist where runner
output reaches only the container log, not the gateway:

- *Gateway restart while the container keeps running.* The post-restart resume
  reattaches without replay — there is no offset-tracking in the attach API,
  so replaying would re-deliver every frame since session start. Whatever the
  runner emitted while no gateway was attached (typically the tail of a turn
  that was in flight when the gateway died) is not delivered or persisted.
- *Detach → pause.* `pause()` closes the attach before the daemon pauses the
  container, so a frame emitted in that sub-second window is likewise only in
  the container log.
- *Unpause → reattach.* The mirror image on wake-up. The order cannot be
  inverted: the daemon refuses `attach` on a paused container (409, "unpause
  the container before attach"), so the attach necessarily opens a beat after
  execution resumes. An idle runner emits nothing spontaneously — the window
  only matters for a session that was paused mid-turn.

In all cases the session self-heals on the next message — the runner is idle
and answers normally; what's lost is the rendering of the missed frames, not
agent state. If this ever bites in practice, the known follow-up is
replay-with-dedup (tail the container log with `since=` and drop
already-delivered frames).

### Egress

The **secure default is `none`** — a sandbox has no route to the internet
unless an operator explicitly opts into `open` or `allowlist`. The chat agent
runs with `permission_mode="bypassPermissions"` over a read-write bind-mounted
workspace, so unrestricted egress is an exfiltration surface (any workspace file
or tool output could be POSTed to an arbitrary external host); `none` closes it
by construction. Set `docker_egress_mode: open` only when the sandbox genuinely
needs unrestricted internet access and you accept that trade-off; prefer
`allowlist` when you need specific hosts (e.g. PyPI) but not the whole internet.

| Mode | Behavior |
|---|---|
| `none` (default) | the sandbox joins an `internal` Docker network (`<docker_network>-internal`) with no route off the host. The Agnes app must also be attached to that network for the rails to work, and in-sandbox package installs stop working. This is the secure default. |
| `open` | normal bridge — the sandbox can reach the internet, so in-sandbox `pip install` / `npm install` work. **Unrestricted egress; explicit operator opt-in only.** |
| `allowlist` | the `none` internal network **plus** the `services/egress_proxy` sidecar dual-homed onto it (compose profile `chat-docker-egress`). Sandboxes get `HTTP(S)_PROXY` pointed at the proxy and may reach exactly `chat.docker_egress_allow_hosts` (exact names or `*.suffix` wildcards) — each connection is re-checked **after DNS resolution** against link-local/metadata/private ranges and connects to the vetted address, closing the DNS-rebinding gap; cloud metadata endpoints stay blocked even if listed. The proxy env is cooperative, but ignoring it is not a bypass: the internal network has no other route out. **Requires the rails URL to be internally reachable** — the sandbox's `NO_PROXY` carries whatever host `AGNES_SERVER` resolves to, so a public origin would be forced onto a direct connection the no-route-out network cannot make. Set `AGNES_INTERNAL_URL` (e.g. `http://app:8000` under compose), which wins over `SERVER_URL` for this provider; boot warns when it resolves to a host the internal network cannot reach. |

A curated skill's own `requirements.txt` is subject to the same rule: under
`none` it can never install at runtime — there is no route to PyPI, at spawn
or mid-turn. Its packages must be baked into the sandbox image (the
Dockerfile's hand-maintained pip list) or shipped some other way. Under
`open`/`allowlist` (with `chat.docker_egress_allow_hosts` covering
`pypi.org`/`*.pypi.org`/`files.pythonhosted.org`), the runner best-effort
warms up any skill `requirements.txt` it finds in one detached `pip install
-r` right after installing the caller's marketplace plugins — fire-and-forget,
so a slow or failed install never delays `runner_ready` or surfaces to the
user; it is a convenience, not a guarantee, and it is skipped outright (one
debug log) under `none`.

To enable `allowlist` mode under Compose: set `chat.docker_egress_mode:
allowlist` + `chat.docker_egress_allow_hosts` in `instance.yaml`, export
`EGRESS_ALLOW_HOSTS` (the same list, comma-separated — the compose-owned
proxy env is the enforcing copy), and start the stack with
`--profile chat-docker-egress`. The `app` service already joins
`agnes-apps-internal`, so the rails URL
(`AGNES_INTERNAL_URL=http://app:8000`) keeps working — the provider adds
it to `NO_PROXY` automatically.

**The mode and the proxy are coupled, not independent.** A dead or unstarted
proxy is fail-closed (the sandbox network has no other route out), but it used
to be *silent*: sessions came up with no egress at all, and with the profile
inactive `docker compose up -d` did not even manage the container, so one that
had exited stayed exited and unnoticed (#1250). So:

- **Agnes refuses to start chat** when the mode is `allowlist` and nothing
  answers on `chat.docker_egress_proxy_url` — every `/chat` route returns 503
  `chat_disabled`, and the log line carries the `docker compose --profile
  chat-docker-egress up -d egress-proxy` command that fixes it. Start the
  proxy (or point `chat.docker_egress_proxy_url` at an address the Agnes
  process itself can reach) and restart. `open` and the `none` default never
  probe anything.
- **A provisioned VM derives the profile from the mode.** The
  `customer-instance` module's boot script and its 5-minute `agnes-auto-upgrade`
  tick both read `chat.docker_egress_mode` from the same `instance.yaml` the app
  reads, activate `--profile chat-docker-egress`, and restart the proxy on any
  tick it is found down — no per-VM Terraform flag to keep in sync, and no
  hand-run compose command that a VM recreate would forget. Switching a live VM
  to `allowlist` (an `instance.yaml` edit, which needs a restart anyway) brings
  the sidecar up within one tick; `docker compose --profile chat-docker-egress
  up -d egress-proxy` does it immediately.
- **The list itself is still the sidecar's `EGRESS_ALLOW_HOSTS`** — only the
  profile is derived, not the hosts. Set it in the deployment's env file next to
  `chat.docker_egress_allow_hosts`; a proxy that starts with an empty list is
  reachable but denies every request (`allowlist: <empty — deny all>` in its
  startup log), which is `none` with extra steps.

**No mode reaches the cloud metadata server.** Under `open` the sandbox sits
on a plain bridge, so without a firewall rule it could reach the metadata
server (`169.254.169.254`, and `fd00:ec2::254` / `fd20:ce::254` over IPv6) and
read the VM's service-account token. Two layers close that on every
deployment; the second does not depend on the first:

- **The host blocks it.** `scripts/ops/agnes-metadata-harden.sh` installs a
  `DOCKER-USER` DROP from the sandbox network's subnets to the metadata
  addresses, IPv4 through `iptables` and IPv6 through `ip6tables`, for
  `agnes-apps` and for the configured `chat.docker_network` when it differs
  (read from `instance.yaml` by `agnes_chat_docker_network` in
  `scripts/ops/agnes-compose-file.sh`, which needs host `python3-yaml` and
  warns and falls back to `agnes-apps` alone when it cannot read the setting).
  The `customer-instance` boot script
  has long blocked `agnes-apps` this way when data apps are on; it now runs
  the helper for the chat sandbox network whatever `data_apps_enabled` is, and
  every `agnes-auto-upgrade` tick extracts the current helper from the image
  and runs it again, so a recreated network is covered within one tick on any
  host that runs the tick. The rule is source-scoped: the Agnes app keeps its
  own metadata access (BigQuery GCE-metadata auth) because its gateway network
  is pinned to `default`. On a host without the tick, run it yourself after
  `compose up`:

  ```bash
  sudo scripts/ops/agnes-metadata-harden.sh <chat.docker_network> "chat sandbox"
  ```

- **Every sandbox blackholes it before its runner starts.** apps-runner
  starts the sandbox behind a gate: its entrypoint is
  `python3 -I -S -c <services/apps_runner/metadata_guard.py> gate`, followed by
  the runner argv, with the image's healthcheck disabled. The gate
  reads nothing from `/work` or site-packages and waits on an abstract
  Unix socket in the sandbox's network namespace. A short-lived guard
  container from the sandbox image then joins that namespace
  (`network_mode: container:<id>`, root, only `NET_ADMIN`,
  `no-new-privileges`), adds a blackhole route for each metadata address over
  netlink, checks that a TCP connection to each one fails, and only then
  releases the gate, which `exec`s the runner. No agent-written file is read
  before the routes exist. The sandbox has no `NET_ADMIN`, so agent code cannot
  remove the routes, and a firewall reload on the host does not touch them. If
  the guard cannot install the routes, a metadata address still connects, or
  the gate is not released, apps-runner removes the sandbox and the create
  fails with `503 sandbox_metadata_guard_failed` or
  `503 sandbox_metadata_reachable`. For every guarded sandbox apps-runner
  records its container id and start time under
  `${STATE_DIR}/chat-sandbox-guards/`. A sandbox without a matching record
  (created before this guard existed), or one that was started again after its
  first start (a manual `docker restart` or `docker start` gives it a fresh
  network namespace without the routes and a new start time), is reported as
  `metadata_guarded: false`. apps-runner refuses to resume it, attach to it
  or write to its stdin (`409 sandbox_metadata_unguarded`), the gateway respawns it fresh
  with restore-context, and the orphan sweep removes such a sandbox (by its
  exact container id) even while a session still points at it. The sweep
  skips sandboxes younger than two minutes and chats the gateway is serving
  right now, so a sandbox left running from before the upgrade goes at the
  first reaper tick after both no longer apply. The gateway also refuses to
  start docker chat against an apps-runner that does not report
  `metadata_guard_protocol: 1`. Agnes itself never restarts a sandbox. A
  manually restarted guarded sandbox starts its gate again, which never
  releases without a guard and exits; but the gate is launched through the
  container's own `python3`, which agent code inside that container could
  have replaced, so after a manual restart only the host layer above is a
  guarantee. Do not restart sandbox containers by hand. The guard needs
  `python3` in the sandbox image, which every supported image has because the
  runner is Python. This holds in every egress mode and whatever the
  deployment's own infrastructure does. On a host without a metadata server
  (on-prem) the routes are harmless and nothing is refused.

**Workflow agent steps** do not use the mode above at all: each step's sandbox gets its own `internal` network
`<sandbox>-net` and a proxy container `<sandbox>-egress` the apps-runner starts
from the sandbox image, which lets through only the hosts the step declares
(ports 80 and 443) and the Agnes server. Both are removed with the sandbox.
See [`workflows.md` → Step network](workflows.md#step-network).

The in-workspace PreToolUse hook still applies in all modes as
defense-in-depth (advisory only — see the Security model above).

### Isolation

`runner.py` runs the agent with `permission_mode=bypassPermissions`, justified
by the sandbox boundary — and a container is a weaker boundary than a microVM.
The compensating controls, all applied by the sidecar on every create: non-root
user, `cap_drop: ALL`, `no-new-privileges`, a pids limit, memory + CPU limits,
exactly two bind mounts (never an operator-supplied path), no Docker socket
inside the sandbox, an image-prefix allowlist, and a container-name confinement
(`agnes-chatsbx-*`) that keeps this API away from every other container on the
host. No secret enters the container's environment: the Anthropic key stays
server-side behind the broker, and per-session tickets arrive over stdin.

### Limitations

- **Single-gateway only.** Cross-gateway takeover assumes any gateway can
  destroy any sandbox, which is false when each host runs its own daemon.
  Multi-gateway (`mtier`) with the docker provider is unsupported in v1.
- **Sandboxes contend with the gateway for host resources.**
  `chat.docker_max_total_sandboxes` (default 10) is the host-wide ceiling on top
  of `chat.concurrency_per_user`; a spawn past it fails rather than
  oversubscribing the host.
- Leftover containers from a crashed gateway are reconciled by ownership label
  at gateway start and on the reaper tick. The sweep removes only containers
  this instance spawned: every sandbox carries an `agnes.instance` label with
  the instance id (`instance.id`, else `AGNES_INSTANCE_ID`, else the id
  persisted in `${STATE_DIR}/.instance_id`), and only containers on this
  instance's `chat.docker_network` (or its internal sibling) are considered.
  Two instances on one Docker daemon, even on the same `docker_network`,
  therefore never sweep each other's sandboxes, though they share the
  `docker_max_total_sandboxes` count for that network. A stack on an older
  release still destroys the other stacks' sandboxes on its network (any
  stack older than the network check does so on every network), so give such
  stacks different networks until all of them are upgraded. A container
  without the label, from a release before it existed, is never swept; remove
  such leftovers with `docker rm`. The id is read once per process, so a
  changed `instance.id` takes effect at the next restart, and the sandboxes
  spawned under the old id are then unsweepable in the same way.

## kai-agent provider (embedded turn engine)

`chat.provider: kai-agent` — the default — routes every web/Slack chat session
through the **embedded kai-agent turn engine** — the integration whose host
wiring lives at `/api/kai/*` (sessions, per-turn broker tickets, the LLM
broker, the workspace tarball; see `docs/api-reference.md`). The engine owns
the agent loop, the conversation transcript (its own Postgres) and the remote
execution sandbox, so Agnes spawns nothing per session: the provider
(`app/chat/kai_engine_provider.py`) translates the engine's SSE turn stream
into the same runner frame protocol the native provider speaks, and the web
client renders it over the existing WebSocket — history, mid-turn reconnect
replay, message-rate limits and the per-user concurrency cap all behave as
with the native provider. The one frame only this provider sends is `activity`,
described under *Which engine events reach the client* below. (Token-derived caps
apply too, metered from broker-observed usage — see the limitations below.)

```yaml
chat:
  enabled: true
  provider: kai-agent
  kai_agent_url: "http://kai-agent:3000"   # default; the engine's compose service
```

The default needs no override in a normal deployment: `kai-agent` is the
service name the `customer-instance` module's engine overlay uses. Override it
with `AGNES_CHAT_KAI_AGENT_URL` (env > `instance.yaml` > default) when the
engine lives somewhere else — including local development, where the stand-in
engine runs as `kai-agent-stub` (see
[`docs/kai-agent-local-dev.md`](kai-agent-local-dev.md)).

Requirements and semantics:

- **`KAI_HOST_JWT_SECRET` must be set** (the same shared secret that turns on
  `/api/kai/*`). The boot gate refuses the manager without it. Each session
  authenticates to the engine with a host-minted session JWT
  (`mint_engine_session_token`, the `POST /api/kai/sessions` claim contract),
  re-minted automatically as it nears expiry.
- **The engine's own env decides the rest** — LLM provider/upstream, its
  sandbox infrastructure and credentials, `HOST_BROKER_MCP_URL` for the
  instance's MCP tool surface (paired with `kai.broker_mcp_enabled`, see
  `docs/feature-flags.md`). `ANTHROPIC_API_KEY` on the Agnes server is still
  required: the engine's LLM traffic rides `/api/broker/anthropic`. The chat
  model is the engine's `LLM_MODEL_NAME` (Agnes ships `claude-opus-5-5`; the
  `customer-instance` module writes it from `kai_agent_model`, and an
  `LLM_MODEL_NAME` entry in `kai_agent_env` overrides it). Unset, the engine's
  own older default wins; the `/admin/server-config` overview shows the model
  the last chat turn ran on and warns when it is outside
  `connectors/llm/factory.py::CURRENT_CLAUDE_MODELS`.
- **`HOST_BROKER_GIT_URL=<server>/api/broker/git`** is the engine's `git`
  egress upstream (the git broker for agents — see
  [`agent-credentials.md`](agent-credentials.md#git-broker)). The
  `customer-instance` module sets it unconditionally; it is inert until an
  agent holds a `git` credential, because only then does `/api/kai/tickets`
  return a `git` ticket (broker scope `kai_git`) and the session JWT's
  `sandbox_profile` claim carry `git: true` — the flag the engine gates its
  `https://github.com/` rewrite on.
- **Session ids are UUIDs.** The engine stores the chat id in a uuid column,
  so engine-backed sessions are created with uuid ids (both the web path and
  the Slack producer path). A conversation created under the docker provider
  (`chat_<hex>` id) reaches the engine through a generation-specific UUID
  alias while Agnes retains its original ID. See the provider-switching
  section for workspace preparation and compatibility limits.
- **Tool approvals round-trip.** The engine raises approval-requiring tool
  calls as events; they render as the normal web approval card, and the
  decision is delivered to the engine's approval endpoint. Which calls ask is
  the engine's rule: its sandbox auto-approves an MCP tool whose `tools/list`
  entry carries `annotations.readOnlyHint: true` and asks for everything
  else. Foundation tools get the hint from `@tool(read_only=…)`; passthrough
  tools (admin-registered MCP sources) get it from `tool_registry.mutating` —
  a read-only row runs unasked, a mutating one asks — so an admin who wants a
  passthrough tool gated marks it mutating (which also puts it behind the
  `allow_mutating` grant). The card's reason line says exactly that ("not
  marked read-only"), so a reader can tell a search from a write.
  `allow_session` is honoured by the provider, not the engine (whose
  endpoint knows only allow/deny per call): the handle remembers the approved
  call — tool **and** arguments, the same key the native gate uses — for the
  life of the live session on this gateway and answers the engine's next
  request for that identical call itself, with no card; a pause/resume or a
  respawn starts over. The decision (allowed, allowed for the session,
  denied, timed out) is also recorded on the tool line it gated and
  persisted with the message — including on the later calls the session
  grant let through, which would otherwise look ungated — so a reloaded
  transcript still shows which calls a human let through; the approval card
  itself is never persisted. `chat.approvals_enabled: false`
  auto-denies each request instantly — the same kill-switch semantics as the
  native gate.
- **Pause/resume is bookkeeping only.** There is no Agnes-side sandbox to
  snapshot; a paused session simply drops its engine connection and a resume
  re-attaches by chat id — the transcript and agent state live in the engine.
- **Not per-conversation.** The provider is an instance-level choice; native
  sandbox chat and engine chat do not run side by side on one instance.
- **Pin it in infrastructure, not by hand.** `AGNES_CHAT_PROVIDER` in the
  server env overrides `chat.provider` in `instance.yaml` (env > yaml >
  `kai-agent` default, the standard precedence). The `customer-instance`
  module's per-VM `chat_provider` field writes it, so the choice lives in
  code-reviewed Terraform and survives a fresh data disk — a hand-edited
  `instance.yaml` overlay survives reboots and VM recreates but not that,
  and is invisible in review.

Limitations specific to this provider (each also noted in the module
docstring):

- **Token metering is broker-observed, not stream-reported.** The engine's
  stream still carries no usage numbers; Agnes meters engine sessions from
  the usage the broker itself observed while forwarding the turn's LLM
  calls. `chat.daily_anthropic_spend_usd` and `chat.max_session_tokens`
  apply, per-turn rows land in `usage_turns`, and the admin spend view
  counts engine sessions. Precision caveats: a completion finishing exactly
  at a turn boundary attributes to the adjacent turn (session totals are
  always conserved), and a multi-model turn is recorded under its last
  model. Transcripts of turns from before this feature still show
  **Model: — / Tokens: —**.
- **Agent profiles and memories DO reach the engine.** A session bound to an agent gets the agent overlay in its workspace
  tarball — the persona `CLAUDE.md` (data-access rails appended), the
  identity skill, and the active memories at `.claude/rules/agent_memory.md` —
  exactly what the native workdir seam materializes
  (`app/api/kai.py::_agent_workspace_members`). A **chat profile** (Discuss
  in Agnes, the agent and data-package builders, the Studio authors) outranks
  the agent persona on both providers: its `CLAUDE.md` (with the session's
  own context appended) and its one skill replace the persona, the identity
  skill, the Workspace Prompt and the workspace's bundled skills, while
  memories and the caller's marketplace skills stay
  (`app/api/kai.py::_profile_workspace_members`). Both paths resolve the
  profile through one helper,
  `app/chat/profile_context.py::resolve_session_profile`, from the session
  row and the shared coordination KV. A scope-limited agent's tool
  calls resolve to the same live `AgentPrincipal` the native broker mints
  (`_mint_mcp_access_token` registers an `agent_session` token; owner-grants
  ∩ agent-scope is rebuilt per request), and its flattened marketplace
  overlay is intersection-filtered the same way. Two agent gaps remain: the
  memory **write** side has no engine channel (the remember endpoint is
  unreachable from the engine sandbox, so `memory_write_mode` is effectively
  read-only there), and per-user-credential passthrough MCP tools fail
  closed for agent sessions, as they do for every restricted principal.
- **`chat.per_tool_call_seconds` and `chat.tool_calls_per_turn_budget` are
  inert** — the engine enforces its own tool policies.
- **Single-gateway deployments only** (like the docker provider): the
  cross-gateway takeover path assumes a destroyable remote sandbox, which
  this provider does not have.
- **Session files are served from the engine, when the engine exposes
  them.** The chat's **Files** button lists the engine sandbox's files by
  proxying the engine's own file browser with the session JWT (wire
  contract below); an engine build without those routes degrades to an
  in-UI "the engine doesn't expose session files yet" notice — never to the
  host session dir, which under this provider holds only workspace-template
  symlinks, not session output. Note the engine's browser deliberately
  hides dotfile trees (`.claude`, `.git`, …), so a skill must write
  deliverables to the workspace root or an `outputs/` directory to make
  them downloadable.

### Which engine events reach the client

The provider translates each engine SSE event into at most one runner frame.

| engine event | runner frame |
|---|---|
| (turn accepted, before the `POST /api/chat`) | `activity`, `kind: "starting"` |
| `start` | `activity`, `kind: "thinking"` |
| `text-delta` | `token`; the engine's own compaction status lines are phases instead: `*Compacting conversation...*` is `activity`, `kind: "compacting"`, and `*Conversation compacted.*` is `activity`, `kind: "thinking"` |
| `tool-input-start` | `activity`, `kind: "tool_input"`, `tool`, `tool_use_id`; nothing when the event names no tool |
| `tool-input-available` | `tool_call` |
| `tool-approval-request` | `approval_request`, or `question_request` for `AskUserQuestion` |
| `tool-output-available`, `tool-output-error` | `tool_result` |
| `error` | `error` |
| `message-metadata` with `pausedReason: "turn-budget"` | nothing at once; when the turn ends, its `assistant_message` carries `interrupted_reason: "turn_paused"` and `interrupted_message` (and is sent even when the turn said nothing), followed by an `error` frame `{kind: "turn_paused", message, resumable: true}` and then `done`; on a session whose agent's execution profile sets a `run_budget_usd` at or below the engine's own per-turn spend fuse ($15), an `error` frame `{kind: "run_budget_exhausted", message}` instead (see below) |

**A turn the engine paused for spend.** The engine's per-turn spend fuse
stops a turn that has used an unusually large amount of AI in one go: the
calls still in flight come back as `tool-output-error` "Paused to prevent
runaway spend", it sends `message-metadata` with `pausedReason:
"turn-budget"`, retires the SDK process (which also stops any compaction and
background subagents it had running) and closes the stream with no `error`
event. The next message to the chat resumes the turn. The provider ends such
a turn on a `turn_paused` error frame, so it is the last thing every surface
shows: the web chat renders it as a warning with a **Continue** button, Slack
as a `:warning:` reply, the AG-UI stream as a terminal `RUN_ERROR` with
`code: "turn_paused"`. The manager reads `interrupted_reason` off the answer
frame before it closes the turn, so the turn span, the turn outcome and an
agent run all record the turn as failed with `turn_paused` rather than as a
success. It persists the answer as the turn's one assistant row, under the
executing turn's id, with the `{interrupted: true, reason: "turn_paused"}`
marker ahead of its tool calls, even when the answer is empty; a reload
renders the notice under the answer. A turn bound to an agent job writes that
row through the job protocol like any answer, with an `error` outcome of kind
`turn_paused` whose message is `interrupted_message`. Any other
`message-metadata` is ignored.

**A turn the engine paused at the agent's run budget.** An agent whose
execution profile sets `run_budget_usd` reaches the engine as the
`sandbox_profile` claim's `turn_budget_usd`. The engine pauses a turn with
`turn-budget` once its cost passes the lower of that claim and its own
per-turn spend fuse ($15, `ENGINE_TURN_SPEND_FUSE_USD` in
`app/agent_execution_policy.py` mirrors it), usually before the broker's own
`run_budget_exhausted` refusal can fire. When the paused turn's session
belongs to an agent whose run budget is at or below that fuse, the pause is
taken to mean the run reached its budget (by the engine's own cost estimate,
which can be a little ahead of the recorded spend), and the provider ends it
as a run-budget refusal rather than a pause. A larger run budget leaves the
pause as `turn_paused`: it was the engine's own fuse, and the run budget is
enforced by the broker's refusal and the pre-turn check. For a run-budget
refusal the provider posts a best-effort stop to the engine (whether that clears
the engine's paused state is the engine's behaviour; once the recorded spend
reaches the budget, the pre-turn budget check refuses the next message
anyway), then sends an `error` frame `{kind: "run_budget_exhausted", message}`
with the run-budget message and no `resumable`, then an `assistant_message`
without `interrupted_reason` when the turn wrote text or called a tool, then
`run_end` with `local_cause: "run_budget_exhausted"` and `done`. The manager
stores that answer with the `{interrupted: true, reason: "turn_failed",
error_kind, error_message}` marker even when it has text (for either budget
refusal kind), so a reload shows the run-budget notice under the partial
answer; like any failed turn's row, it is finalized as interrupted and sends
no away-reply notification. What a caller of
`POST /api/v1/agents/{slug}/responses` gets follows the
effective durable-job policy (`agent_job_durable_runs` or selected
Docker/Copilot). With it on, every agent run (synchronous or `background: true`) is a durable `agent_run` job whose turn is bound to the
job, and a budget-refused turn fails with `run_budget_exhausted` and no
answer, text or not: a synchronous call answers
`502 {code: "run_budget_exhausted"}`. Without durable jobs (the default for
other harnesses), the turn is collected by `run_one_shot`, and a turn that wrote no text fails with
`run_budget_exhausted` (a synchronous call answers `502`, the run is
`failed`) while a turn that wrote text first returns that text as its answer
(`200`, the run `succeeded`), as for every failed turn that wrote text on that
path. The same holds for a `background: true` run (the legacy
`agent_response` job ends `done` with the text or `failed`) and for the
continue job behind a synchronous call that returned `202`, which reads the
stored row when another replica owns the session; its result arrives through
`GET /api/v1/jobs/{id}`, never as a `502`. The pause keeps the `turn_paused` ending when the profile
lookup fails, when the turn already failed on an engine `error` event, and when
a Stop or another local cause (a question or approval timeout) ended it first;
a turn that already failed on a broker budget refusal keeps that refusal and
sends no `turn_paused` frames.

Dropped on purpose:

| engine event | why |
|---|---|
| `data-status` | it only ever carries `requesting`, which the thinking dots already say |
| `data-usage` | usage is metered from the broker, see the limitations above |
| `data-chat` | engine-side session bookkeeping |
| `step-start`, `start-step`, `finish-step` | step boundaries; the frames already follow them |
| `text-start`, `text-end` | text segments are derived from the deltas' part ids |
| `reasoning-*` | folded into `thinking`; the reasoning text is not shown |
| `tool-input-delta` | the arguments arrive whole on `tool_call` |
| `finish` | the stream ending already ends the turn |

**The `activity` frame** says which phase the agent is in during a turn. Its
`kind` is a closed vocabulary, declared once as `ACTIVITY_KINDS` in
`app/chat/kai_engine_provider.py` and pinned against both web surfaces by
`tests/test_activity_frame_vocabulary.py`:

| kind | means | `/chat` label | preview pane label |
|---|---|---|---|
| `starting` | the turn is handed to the engine, the agent is not running it yet (a cold session's sandbox boot, or the engine's turn preparation) | "Getting the agent ready…" | "Getting the agent ready…" |
| `thinking` | the agent or the model is working | "Thinking…" | "Thinking…" |
| `tool_input` | the model is writing a tool call's arguments; `tool` names the tool | the tool card's generic headline, such as "Running a command…"; "Thinking…" for a call that never becomes a card (`AskUserQuestion`, the data-app preview tools) | "Running *tool*…" |
| `compacting` | the engine is compacting the conversation's context | "Compacting the conversation…" | "Compacting the conversation…" |

On `/chat` the label sits beside the waiting dots and fades in only when the
wait outlasts about a second. A `tool_input` frame also seals a streaming text
bubble, so the dots and the label show under the finished text.

A phase lasts until the next `activity` frame or until a frame that ends the
wait: `token`, `tool_call`, `tool_result`, `assistant_message`, `done`,
`error`, `cancelled`, `approval_request`, `question_request` or
`confirmation_required`. There is no "clear" frame. The manager holds the
live turn's latest `activity` frame beside its turn buffer and replays it,
after the buffered frames, to a client that attaches mid-turn; the same frames
retire it. The AG-UI stream and the Slack sink drop it.

This provider sends no `runner_ready`: there is no Agnes-side runner to boot,
and the frame used to fire before the engine's sandbox existed. The `/chat`
page ends its socket-open "starting" state on the manager's `ready` frame,
which every provider sends; the builder preview pane ends it on the turn's
`activity` frame instead.

### Sandbox backend: E2B or local Docker

The engine runs every chat in a sandbox, and since keboola/ui#8516 it lets the
deployment choose **where** that sandbox lives without touching the engine's
code: its `e2b` SDK is pointed at any origin that speaks E2B's control plane.
Agnes ships such an origin inside the apps-runner sidecar
(`services/apps_runner/kai_sandbox_gateway.py`, mounted at
`http://apps-runner:8600/e2b`), backed by plain Docker containers of the kai
sandbox image on the Agnes host. Two backends, one engine:

| Backend | Where the sandbox runs | Needs |
|---|---|---|
| `e2b` (engine default) | an E2B microVM, rented per chat | `E2B_API_KEY`, a public origin the sandbox can reach |
| `docker` (this section) | a container of `KAI_SANDBOX_IMAGE` on this host, driven through `apps-runner` | `--profile apps`, the sandbox image, a shared gateway key |

**The `e2b` backend needs the engine's sandbox template in the key's team.**
E2B templates are private to a team, and the engine image names the one it was
built against (`E2B_TEMPLATE_ALIAS`, `kai-agent:` plus a hash of its
`template.ts`); a team without that tag answers the first sandbox turn with
`404: template 'kai-agent' not found`. On a `customer-instance` VM whose
`kai_sandbox_backend` is `e2b`, the startup script pulls the engine image and
runs its own `npm run e2b:build:prod` in a one-off engine container, with the
engine's env, before it starts the engine. Every boot -- a new engine image, a
reboot after the key changed -- so builds the tag the image asks for against
the team of the engine's `E2B_API_KEY` and `E2B_DOMAIN`; on a new VM that
happens before the engine serves its first chat, while on a reboot Docker has
already restarted the previous engine container, which serves until the script
recreates it. The build skips a tag that already exists, delays the engine by
a few minutes when it does build, and only warns on failure, as it does when
the key is not an `e2b_` key yet: the engine starts either way. Keboola's
Kubernetes chart runs the same script as a pre-upgrade hook. On a hand-run
compose deployment, run it in the engine container whenever its image changes.

**The E2B key lives in the Agnes vault, not in Secret Manager.** An admin
enters it in Server config under **Chat sandboxes — E2B API key**; Agnes stores
it in its secrets vault (`kai/e2b_api_key`) and never returns it. Every boot of
a `customer-instance` VM reads it from the vault with
`/opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh boot` and writes it into the engine's env before the
engine image is pulled, so the template build above runs against it. After
entering or changing the key, the operator applies it with
`sudo /opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh apply` (or reboots the
VM): it rebuilds the template unless the engine env sets `SANDBOX_BACKEND_DEFAULT=keboola` (the docker sandbox backend) and recreates only the
engine container. When that template build fails, `apply` exits 1 with
`the E2B sandbox template build failed; the engine was not recreated — fix the
cause and run apply again` and leaves the running engine untouched; the env
file already holds the new key and domain, so a reboot would start the engine
with them. The recreate interrupts the turns in flight: Docker stops the
engine after 10 s, so a long turn ends without the engine's restart notice.
The same panel holds the **E2B domain** (`kai.e2b_domain` in the writable
instance config overlay, not the vault). The whole E2B handoff, key and
domain alike, needs the Postgres app-state backend: on DuckDB both saves answer
`501 requires_postgres_backend`. The boot and `apply` write the domain as
`E2B_DOMAIN` into the same managed block, which the boot appends after the
deployment's `kai_agent_env`, so it wins over an `E2B_DOMAIN` set there. The
domain is one of the two E2B endpoints, `e2b.dev` or `e2b-juliett.dev` (EU);
any other value is refused, because the engine sends the key to that host.
"Not set here" (empty) leaves the deployment's `E2B_DOMAIN` in place, else
E2B's default `e2b.dev`. The key must belong to a team on that domain;
otherwise the first sandbox turn answers 401.
Change the key outside working hours. A key from a different E2B team cannot
reach the sandboxes created under the old one, so chats whose sandbox lives in
the old team lose it. Without a key, the boot writes the placeholder
`E2B_API_KEY=not-configured`: the engine starts and chat works, but every E2B
sandbox turn fails until a key is entered and applied. The boot writes the same
placeholder when it cannot read the vault or the image has no sync helper; if
E2B sandbox turns fail after a reboot while Server config shows the key as set,
run the apply command again. The vault key requires the Postgres app-state
backend (the module's `postgres_image`): on a DuckDB-backed instance the
in-container CLI cannot open the database while the app holds it, so `apply` and
the boot read fail and the engine runs with the placeholder. The
`kai_agent_e2b_key_secret`
module input is retired; a non-empty value fails the plan. An existing VM keeps
its startup script (`ignore_changes` on `metadata_startup_script`) and loses
access to the Secret Manager secret on this module version, so moving an
instance to it must replace the VM in the same apply (bump `vm_revision`).

Why bother: no third-party cloud in the loop (single-tenant deployments), no
per-call internet hop between engine and sandbox, and a container start
instead of a microVM boot. It is the same design Keboola's own stack runs on
Kubernetes; this is the single-host version of it, on the sidecar that already
holds the Docker socket for data apps and the docker chat provider.

**Enabling it — `customer-instance` module (the normal way).** Set per VM:

```hcl
kai_agent_enabled   = true
kai_sandbox_backend = "docker"          # default "e2b"
kai_agent_image     = "<registry>/kai-agent:<a build at or after ui#8516>"  # per-VM override, optional
```

and on the module `kai_sandbox_image = "<registry>/kai-sandbox:<tag>"` (the
image built from the operator's `kai-sandbox-image` repository, mirrored into
a registry the VM can pull). The startup script then mints one gateway key
(`e2b_<40 hex>`, persisted in `/opt/agnes/.env` like `APPS_RUNNER_TOKEN`),
writes it to both halves, enables `--profile apps`, and pre-pulls the image;
`agnes-auto-upgrade` keeps the profile on because the key is in `.env`.

**Enabling it by hand (compose).** The engine env gets:

```bash
SANDBOX_BACKEND_DEFAULT=keboola          # the engine's name for "the gateway backend"
SANDBOX_KEBOOLA_API_URL=http://apps-runner:8600/e2b
SANDBOX_KEBOOLA_SANDBOX_URL=http://apps-runner:8600/e2b
SANDBOX_KEBOOLA_API_KEY=e2b_<40 hex>     # any value matching ^e2b_[0-9a-f]+$
SANDBOX_KEBOOLA_TEMPLATE=kai             # a label; never selects an image
```

and the Agnes `.env` gets `KAI_SANDBOX_GATEWAY_KEY` (the same value) and
`KAI_SANDBOX_IMAGE`; run compose with `--profile apps`. `E2B_API_KEY` is
optional on the `keboola` backend: without it hosted E2B is simply disabled.

**What the gateway does.** Five control-plane routes (`POST /sandboxes`,
`connect`, `timeout`, `GET`, `DELETE`, all under `X-API-KEY`) plus a streaming
reverse proxy for everything else — `files.*`, `commands.*` and `isRunning()`
— routed by `E2b-Sandbox-Id` and an HMAC-derived `X-Access-Token` that is
swapped for the container's own envd token. Each container gets its own TLS
keypair and random tokens at create (the image refuses to start without
them), and the proxy trusts nothing but that certificate for that container.
Containers are named `agnes-kaisbx-<id>` on the `agnes-kai-sandbox` bridge;
per-sandbox ceilings come from `KAI_SANDBOX_MEM_LIMIT` (1g), `KAI_SANDBOX_CPUS`
(1.0) and `KAI_SANDBOX_PIDS_LIMIT` (512).

**Lifecycle.** The engine arms a deadline after every turn (its 60 s idle
grace) and re-arms the full TTL when a turn starts; at the deadline the
gateway runs `docker pause`, and the next `connect` unpauses — the container
and its `/home/kai` stay on disk, so there is no snapshot/restore step and no
object storage. A paused container keeps its memory, so after
`chat.kai_stop_paused_after_s` seconds (default 3600, `0` keeps it paused,
read from the admin overlay like the cap below) the reaper unpauses and stops
it (`docker stop`, 10 s grace): a stopped container holds no memory, keeps
its filesystem, id and env, and the next `connect` runs `docker start` and
answers `201` like a resume. The engine's access token is an HMAC over the
sandbox id and the container id, so it stays valid. `/tmp` is a tmpfs and
does not survive the stop. The record says `stopped`, and the API reports the
sandbox as `paused`, since the engine knows no other parked state. The same
rule keeps a paused sandbox that a Docker daemon restart or a host reboot left
`exited`: it is no longer removed, and it is started on its next `connect`
(design §8 of `docs/superpowers/specs/2026-09-12-kai-sandbox-home-survival-design.md`).
A start that fails removes the container and answers `404`. A paused or
stopped sandbox older than `KAI_SANDBOX_PAUSED_MAX_AGE_S` (14 days) is
removed, and so is a running sandbox whose envd exited. Both
answer the engine's next `connect` with 404, the one signal its gateway
backend accepts as "build a fresh sandbox" (the conversation's files are gone;
the transcript, in the engine's Postgres, is not). State survives sidecar
restarts: one JSON per sandbox under `KAI_SANDBOX_STATE_DIR`
(`/data/kai-sandbox`) plus the container labels; credentials live only in the
container.

**Instance-wide cap.** The gateway bounds how many sandboxes it keeps:
`chat.kai_max_total_sandboxes` (default 20, running, paused and stopped
together, `0` disables) in `/admin/server-config`. A create past
the limit removes the least-recently-paused sandbox first, paused or stopped,
oldest `paused_at` first, and logs `kai-sandbox <id>: evicted to stay within <N> sandboxes`; a
running sandbox is never removed, so when all of them are running the create
answers `503` naming the limit and nothing is evicted. The reaper also trims
the surplus after the limit is lowered, one pass every few seconds. The
sidecar has no database and no app imports, so it reads the key straight from
the admin overlay `instance.yaml` under `STATE_DIR` (default `/data/state`),
re-reading when the file changes: no restart, but also no static
`config/instance.yaml` (the sidecar does not mount it) and no flat-mount
`/data-state` layout without that mount in the `apps-runner` service, where
the default applies. An evicted sandbox's `/home/kai` is gone; the chat's
transcript lives in the engine and the files the agent put in `outputs/` were
already harvested into the Files panel, but neither is copied back into the
fresh sandbox the next turn builds from the workspace template. This is why
`KAI_SANDBOX_PAUSED_MAX_AGE_S` stays at 14 days: shortening it would lose the
same files with no memory pressure to justify it, and the stop above already
releases the memory. API sessions do not wait for it: Agnes ends their
sandbox when it pauses the session (see *Session lifecycle*). The cap is not a memory budget: up to an hour after their
last turn, 20 paused sandboxes at `KAI_SANDBOX_MEM_LIMIT=1g` can still hold
20 GB, so size it against the host.

`curl -s http://apps-runner:8600/e2b/readyz` carries
`"sandboxes": {"running", "paused", "stopped", "spares", "max_total"}`, and `agnes doctor` prints
the same counts under *Local chat sandboxes* (a warning at the limit).

**Network.** The bridge is not `internal`: the sandbox reaches the LLM broker
over the deployment's public origin exactly as an E2B sandbox does, and
in-sandbox package installs need the internet. Per-sandbox egress rules the
SDK could request (`allowOut`, `denyOut`, `allowPublicTraffic: true`) are
refused with 400, never silently dropped, mirroring the operator gateway.

**Existing chats keep their backend.** A chat that already has an E2B
sandbox stays on E2B for life; only chats created after the switch use the
local backend. That is the engine's rule (a chat's persisted backend wins),
not a gateway limitation. `SANDBOX_BACKEND_FORCE=keboola` on the engine
overrides it for every chat at the cost of each chat's current sandbox.

**Rolling back without stranding chats.** The same rule cuts the other way:
a chat whose sandbox is a local container stays on the gateway for life. The
module therefore separates the *gateway* from the *default*:
`kai_sandbox_gateway_enabled` (tri-state, `null` = follows the backend) keeps
the sidecar, the key and the engine's `SANDBOX_KEBOOLA_*` URLs configured,
while `kai_sandbox_backend` only decides what NEW chats get. To roll back,
set `kai_sandbox_backend = "e2b"` **and** `kai_sandbox_gateway_enabled =
true`; drop the gateway only once no chat lives on it (`docker ps --filter
label=agnes.kai-sandbox=1` lists nothing but pool spares — see the warm-pool
section for telling the two apart, and set `KAI_SANDBOX_WARM_POOL=0` to drain
those first, since nothing removes them once the gateway is gone). `"docker"` with an explicit `false` is
refused at plan time. By hand, the equivalent is removing
`SANDBOX_BACKEND_DEFAULT=keboola` from the engine env and leaving the rest.

**Cloud metadata is blocked.** The bridge is not internal, so a sandbox could
otherwise reach the cloud metadata server (`169.254.169.254`) and read the
VM's service-account token. The startup script installs a source-scoped
`DOCKER-USER` DROP for the `agnes-kai-sandbox` subnet through
`scripts/ops/agnes-metadata-harden.sh` (the hosted data apps' bridge gets the
same treatment), and `agnes-auto-upgrade` re-applies it every tick, so a
network recreated in between is covered again within minutes. On a bare
compose host run the helper yourself after `compose up`:

```bash
sudo scripts/ops/agnes-metadata-harden.sh agnes-kai-sandbox "kai sandbox"
```

Several compose stacks on one daemon each get their own gateway key, and
every container carries a scope label derived from that key, so one stack's
reconcile never removes another's sandboxes.

**Checking it works.**

```bash
curl -s http://apps-runner:8600/e2b/readyz    # from the app container: {"ready": true, "checks": {...}}
docker ps --filter label=agnes.kai-sandbox=1                                  # one agnes-kaisbx-* per live chat
docker logs agnes-apps-runner-1 | grep kai-sandbox                            # the create/pause/reap trail
```

Each create logs how it was served and how long it took: `kai-sandbox <id>:
created (adopted from the pool, … ms, container …)` or `created (cold start,
… ms, …)`.

`/readyz` answers 503 and names the failing check (key format, image,
sandbox bridge) when a create could not succeed; `/healthz` is liveness only.
The engine log line `Created new sandbox` carries `backend: "keboola"` for a
chat on the local backend and `"e2b"` otherwise. Gateway settings are read
from the sidecar's process environment: a `.env` change lands when the
apps-runner container is recreated (the next auto-upgrade tick), not before —
and only for the variables `docker-compose.yml` names in the apps-runner
service, which has no `env_file` of its own.

The sidecar logs through the same setup as every other Agnes process
(`services/apps_runner/__main__.py`): one JSON object per line in a
deployment, the rich text handler under `DEBUG=1`, `LOG_LEVEL` either way. One
create is one line per sandbox: `kai-sandbox <id>: created`, then `paused at
deadline`, `deleted`, or `removed after N days paused`.

**Warm pool (`KAI_SANDBOX_WARM_POOL`, default 0 = off).** A create otherwise
costs a container start plus envd's TLS boot, and that whole wait sits in front
of a user who has just sent their first message. Set the knob to N and the
sidecar keeps N pre-started containers around; a create then adopts one and the
wait collapses to a `docker rename`. Docker cannot re-label a running
container, so unlike the Kubernetes operator's Pod adoption the rename is the
whole mechanism: a spare is minted with the sandbox id it will keep (so its
`agnes.kai-sandbox.id` label and `KAI_SANDBOX_ID` are right from the start) and
is named `agnes-kaisbx-spare-<id>` until a create renames it to
`agnes-kaisbx-<id>`.

Sizing is a memory question — a spare holds its `KAI_SANDBOX_MEM_LIMIT` share
whether or not anyone chats — so the default is off. The pool starts at most
one container per 5 s tick (an N-spare pool fills over N ticks rather than
pulling N copies of a ~1.2 GB image into memory at once), replaces a spare
older than `KAI_SANDBOX_SPARE_MAX_AGE_S` (6 h), and never hands out one whose
envd does not answer — that one is removed and the create falls back to a cold
start. A spare is also retired the moment it no longer matches the image
`KAI_SANDBOX_IMAGE` resolves to, compared by image **id** so a re-pulled
mutable tag counts: without that, a deploy would look applied while chats kept
adopting sandboxes built from the previous image. To drain a pool, set the knob to 0: it reaches the process on the next
container recreate, and the sidecar's reconcile removes the leftovers at that
start.

```bash
docker ps --filter label=agnes.kai-sandbox=1 --format '{{.Names}}' | grep -- -spare-   # the pool
docker ps --filter label=agnes.kai-sandbox=1 --format '{{.Names}}' | grep -v -- -spare- # live chats
```

**Per-agent sandbox templates (`KAI_SANDBOX_IMAGES`).** An agent's execution
profile may name a `sandbox_template` (one of `agents.execution.allowed_templates`
— see [Agent execution profiles](#agent-execution-profiles) below); the engine
sends it as `templateID`. Without `KAI_SANDBOX_IMAGES` every `templateID` is a
label and every sandbox runs `KAI_SANDBOX_IMAGE`, as before. With it — a JSON
object of template name to image, e.g.
`KAI_SANDBOX_IMAGES={"python-heavy":"<registry>/kai-sandbox-heavy:<tag>"}` — it
becomes an allowlist: a mapped template runs its image; the default labels
(empty, `kai-sandbox`, and `KAI_SANDBOX_DEFAULT_TEMPLATE`, default `kai` — set
it to whatever your engine's `SANDBOX_KEBOOLA_TEMPLATE` is) run
`KAI_SANDBOX_IMAGE`; anything else is refused `400` before a container starts.
Warm-pool spares are always `KAI_SANDBOX_IMAGE` containers, so only a
default-image create adopts one — a mapped template always cold-starts. Every
image in the map must already be pulled on the host (nothing here pulls it).

**Not in this version:** any persistence beyond the container's own filesystem
(a host rebuild loses paused sandboxes; the engine recreates them empty).

### Agent execution profiles

An agent's owner can narrow how that agent's runs execute —
`GET|PUT /api/v1/agents/{agent_id}/execution-profile`,
`agnes agent profile show|set <slug>` — inside bounds the operator sets in
`instance.yaml`:

```yaml
agents:
  execution:
    allowed_templates: [python-heavy]     # names an owner may pick
    allowed_egress_hosts: ["github.com", "*.github.com"]  # globs
    max_turns_ceiling: 200
    tool_timeout_s_ceiling: 3600
    run_budget_usd_ceiling: 50
```

A value above a ceiling is refused `422` when saved; a ceiling lowered later
clamps saved profiles at the next run. How each field lands per provider:

| Field | docker provider | kai-agent provider |
|---|---|---|
| `run_budget_usd` | broker: `429 run_budget_exhausted` once the chat session's priced spend reaches it | same — the engine's LLM calls go through the same broker; the turn's error frame is `run_budget_exhausted` |
| `max_turns` | runner env `AGNES_MAX_TURNS` → SDK `max_turns` | JWT claim `sandbox_profile.max_turns` |
| `tool_timeout_s` | runner env `AGNES_PER_TOOL_CALL_SECONDS` (overrides `chat.per_tool_call_seconds`) | `sandbox_profile.tool_timeout_ms` |
| `sandbox_template` | image from `chat.docker_images` (unmapped → `chat.docker_image`) | `sandbox_profile.template` → `KAI_SANDBOX_IMAGES` on the local gateway, or an E2B template |
| `egress_allow` | **not supported** — the sandbox's network is `chat.docker_egress_mode`, instance-wide | `sandbox_profile.allow_out` (E2B backend only) |
| `max_run_minutes` | how long the `agent_response` job waits for the run, in place of the default 30 minutes; needs `scout_runtime` | same |

`chat.docker_images` is a mapping like `docker_image` itself
(`{python-heavy: agnes-chat-sandbox:heavy}`); the apps-runner's
`CHAT_SANDBOX_IMAGE_PREFIX` allowlist applies to every entry. The engine
claim is `{template?, allow_out, max_turns?, tool_timeout_ms?, turn_budget_usd?}`
— unset limits are omitted, and the whole claim is absent when the agent has
no profile, so an engine that predates it sees the token it always did. The
profile table is Postgres-only; on the DuckDB app-state backend the routes
answer `501` and every enforcement point runs with the instance defaults.

`max_run_minutes` is bounded by `agents.execution.max_run_minutes_ceiling`
(default 30, so nothing changes until an operator raises it; 60 is the
recommendation for Scout Runs). It sets how long one agent API, schedule or
trigger run waits on the `agent_response` job path, and only while
`scout_runtime` is on; with the switch off a saved value is kept but ignored. A durable `agent_run`
(`agent_job_durable_runs`) has no wall-clock limit
of its own, so the setting does not shorten it. Three other clocks still apply to a long run and
are not changed by it: the runner's per-turn idle limit
(`AGNES_TURN_IDLE_SECONDS`, 300 s without any agent activity, so a long step
should print progress), the per-turn tool-call budget
(`chat.tool_calls_per_turn_budget`, 50; it counts the agent's own tool calls,
not those of the subagents it starts, and reaching it interrupts the turn, so the
user's next message starts a new one), and the session's active-time cap
(`chat.max_session_seconds`, four hours).

### Sandbox templates

A template is a second image an agent's profile may pick. The repository
ships one, `scout`, for Scout Runs: `Dockerfile.scout` next to the chat
sandbox `Dockerfile` builds on that image and adds the Scout engine's runtime
dependencies (`jinja2`, `python-ulid`, `watchdog`, `requests`, the `hatchling`
build backend), `uv` and the GitHub CLI `gh`. It carries no Scout code: the
engine comes from the Scout plugin the marketplace installs per session, and
installs offline over these packages, so a Scout Run works under
`docker_egress_mode: none`.

```bash
docker build -t agnes-chat-sandbox:latest app/initial_workspace_default/docker-sandbox
docker build -f app/initial_workspace_default/docker-sandbox/Dockerfile.scout \
  --build-arg BASE_IMAGE=agnes-chat-sandbox:latest \
  -t agnes-chat-sandbox:scout app/initial_workspace_default/docker-sandbox
```

```yaml
chat:
  docker_images: {scout: "agnes-chat-sandbox:scout"}
agents:
  execution:
    allowed_templates: [scout]
    max_run_minutes_ceiling: 60
```

Rebuild the `scout` image whenever you rebuild the base image. On-prem builds
the same two images.

### The sandbox repository route

With `scout_runtime` and `knowledge_repository` on, a sandbox of an agent its
starter owns gets `AGNES_KNOWLEDGE_REPOSITORY_URL`, the relay's
`/knowledge-repository` leg, and clones and pushes the owner's Personal
Knowledge Repository there with plain `git`. The relay forwards it on the
session's `main` ticket to `/api/broker/knowledge-repository`, which serves the
repository in-process through the same receive checks as
`/knowledge-repository.git`; no credential enters the sandbox and nothing
leaves the server. The first use makes the conversation private. A push takes
the Repository Writer Lease for the run (`agnes:<run id>`), or for the
conversation when there is no run; the chat manager renews it every minute
while the sandbox is live and frees it as soon as the run ends, and the TTL
(`knowledge_repository.lease_ttl_minutes`) covers a gateway that died. A
conversation's lease (`agnes:<session id>`) is not tied to a run: it lapses at
the TTL once the sandbox stops, unless the conversation gives it back with
`DELETE $AGNES_KNOWLEDGE_REPOSITORY_URL/lease`. A Slack DM conversation, which
may read only non-private notes, is refused
`knowledge_repository_private_notes_excluded`: a clone cannot leave notes out. A run
that holds the lease is not respawned after a sandbox crash. `POST
$AGNES_KNOWLEDGE_REPOSITORY_URL/lease` takes the lease before a clone, which is
what a run that will write should do first. Reference:
[api-reference.md](api-reference.md) → `/api/broker/knowledge-repository`.

### Refused turns — named frames

A refusal the engine answers on `POST /api/chat` is passed to the chat by name where its cause is known, and every other refusal stays an `error` frame of kind `engine_error`:

| Engine answer | Frame |
|---|---|
| `429` with `type: rate_limit` (the per-person burst limit) | `{kind: "rate_limited", message, retry_after_seconds}` — the delay is the `Retry-After` header, else the largest number of seconds the body's top-level `message` names (a range such as "18-20 seconds" counts as its upper bound); the field is absent when the engine gave none. The web chat renders it as a wait ("Wait 18 seconds and try again"), not a failure |
| `429` naming `run_budget_exhausted` or `budget_exhausted` | `{kind: "run_budget_exhausted" \| "budget_exhausted", message}` |
| anything else | `{kind: "engine_error", message}` — one fixed sentence naming the HTTP status; the engine's response body goes to the server log only, never to the reader |

Before it sends a turn to the engine, the provider checks the session's agent against the same two budgets the broker enforces (`app/api/broker_agent_policy.py::session_budget_refusal`): an agent past its `token_budget_monthly` or a session past its `run_budget_usd` fails the turn at once with `budget_exhausted` or `run_budget_exhausted`, and the engine never receives the message. Without this the engine kept retrying the broker's refusal for about two minutes and then reported a generic failure. A failed check is logged and the turn goes ahead, because the broker still refuses every completion.

A turn the engine accepted and later fails with a generic stream `error` event is `engine_error`, unless the LLM broker refused a completion of that chat session for its run budget or its agent's monthly token budget in the preceding five minutes, in which case the frame is `run_budget_exhausted` or `budget_exhausted`. Both broker refusals carry `x-should-retry: false`. The broker records that refusal in the coordination backend (`agent-run-budget-refused:<session id>`) and the engine provider consumes it when the turn's error arrives, so the marker works across replicas and never leaves the instance. Every turn clears any marker left from before it started (a refused turn that was cancelled, or ended without an error event), so a stale marker can never name a later turn's unrelated failure.

A Stop on an engine turn belongs to that turn: repeated Stops merge into one engine stop, and the turn does not end, so the next queued message does not start, until that stop has landed or its 5-second budget has run out (a stop that overruns is cancelled). This holds for a turn that ends without ever being submitted as well, so a stop can never reach the next message in the ordinary case. A stop already on the wire when its 5-second budget runs out cannot be recalled, so a very slow engine can still process it late. A Stop pressed while the previous turn's stop is still landing is ignored, so a double press never cancels the next queued message.

### Pre-warm — engine wire contract

Most of the wait before a first answer on this provider is work that does not
depend on what the user asked: the sandbox container, the workspace
materialization, the in-sandbox agent process booting, and the MCP connects it
blocks on (`alwaysLoad` servers hold turn 1 until they are connected).
Measured on a dev instance, a turn that had to spawn a sandbox reached its
first frame in 970–5191 ms and then spent seconds more inside it, while a turn
that reconnected to a process already running reached it in 530–646 ms with no
boot at all.

So Agnes asks for that work as soon as it has an honest signal a message is
coming — the composer taking focus, the same moment Claude Code's own composer
uses:

```
POST {kai_agent_url}/api/chat/{chat_id}/prepare
    Auth: Authorization: Bearer <session JWT>   (HS256, KAI_HOST_JWT_SECRET,
          the same iss/aud/scope_id contract every other engine call uses)
    2xx → the engine accepted the pre-warm
    404 → an engine build without the route — folded into "not pre-warmed",
          never an error, exactly as the session-files routes are
    409 → a turn is already in flight, so the sandbox this would have built
          is already there
```

The browser calls Agnes's own `POST /api/chat/sessions/{id}/prepare` (202,
`{"started": bool}`), which is owner-scoped like ticket re-issue and 404s on an
unknown or someone else's session. Everything past that gate is best-effort by
construction: the call is started and left running (a cold pre-warm can take
most of a minute), nothing reports its outcome to the user, and a failure just
means the next message pays what it pays today.

**The dedupe is the server's, not the browser's.** Focus is something a user
produces many times a minute, so `ChatManager.prepare_session` keeps one
in-flight pre-warm per chat and a 30 s cooldown after one starts — shorter than
the engine's own 60 s idle grace, so a user who wanders off and comes back
re-warms rather than finding the bet already spent. Only the branch that
actually starts one writes an audit row (`chat.session.prepare`).

**Providers that do not pre-warm answer `False`.** `SandboxProvider.prepare` is
optional in effect: the docker provider returns `False` because the manager
already spawns its runner on WebSocket attach. With the selected Docker/Copilot
engine and the `copilot_conversations` rollout, the manager starts the runner
itself instead (see *Conversation preparation and background work*): a fresh
lightweight conversation through its fixed executor, and any other own web
conversation (routed, pinned model, or one whose sandbox is gone) through the
same resume-or-spawn path a WebSocket attach takes. Both share the in-flight
limit (`docker_max_total_sandboxes`), the cooldown and the owner-lease check.

### Session files — engine wire contract

What Agnes calls (`app/chat/kai_engine_files.py`; the stub in
`services/kai_engine_stub` is the executable form of this contract):

```
GET {kai_agent_url}/api/chat/{chat_id}/sandbox/files?path=<rel dir>
    Auth: Authorization: Bearer <session JWT>   (HS256, KAI_HOST_JWT_SECRET,
          same iss/aud as every engine call; the engine binds the token's
          scope_id claim to the chat id for host-JWT callers)
    200 → {"entries": [{"name", "path", "type": "file"|"dir", "size"?}]}
          (one directory level per call, engine-side filtered)
    404 → unknown chat, or an engine build without the routes — Agnes
          deliberately collapses both into supported:false, no body sniffing
    400 → the id cannot key a chat at all — the engine's chat table is a
          Postgres uuid column, so a session minted before this instance's
          chat.provider was switched TO kai-agent (the older chat_<hex>
          shape) fails at the DB layer before an existence check ever runs.
          Agnes folds this into the same supported:false answer a 404
          gets, not an outage — no retry, no traceback.

GET {kai_agent_url}/api/chat/{chat_id}/sandbox/file/download?path=<rel path>
    Auth: same.
    200 → raw bytes. The engine's Content-Type/-Disposition are advisory:
          Agnes re-derives the media type from the filename (active content
          pinned to application/octet-stream) and always serves
          attachment + nosniff.
    404 → unknown chat or path.
    400 → same id-cannot-be-served case as the listing above; maps to a
          plain 404 here (no harvested-fallback distinction to make).
```

## Native runtime: invariants for code changes

- **Everything native is gated on the provider shape** —
  `provides_own_credentials is not True` in `ChatManager`,
  `native_session_context` in `WorkdirManager` — so an instance that keeps
  `kai-agent` runs exactly the code it ran before the native runtime existed.
  A change to the native path keeps that gate.
- **Provider handoff preserves the conversation ID and the persisted
  transcript** (`app/chat/runtime_handoff.py`). Durable per-chat state tracks
  runtime generations; a new engine UUID prevents an earlier Kai process from
  resuming stale context after another native period. Full paginated history,
  including message parts and tool calls, accompanies a bounded prompt
  excerpt. Shared and channel workspaces retain user files during handoff, and
  native mode never contacts Kai to recover files.
- **Enabling `docker` is deployment work**: the `customer-instance` module's
  per-VM `chat_provider` provisions apps-runner, the sandbox image and
  `AGNES_INTERNAL_URL`; saving the switch alone on a default VM fails the boot
  gates loudly. `chat.llm.model` is resolved per turn and a pinned agent model
  wins.

## Choosing a provider

Both providers serve the same web/Slack surface; the trade is where the
agent loop and the sandbox live.

| | `kai-agent` (default) | `docker` |
|---|---|---|
| Agent loop | the embedded engine's own | native `claude-agent-sdk` runner in the sandbox |
| Spawned per session | nothing — Agnes holds a connection | one container on the host daemon |
| Workspace delivery | engine fetches a per-session tarball (`GET /api/kai/workspace`: rendered prompt + marketplace overlay + agent overlay, or the chat profile's persona and skill) | user's own workspace bind-mounted, writes persist |
| Agent profiles / memories | persona, identity skill and memories ride the tarball; scoped tools enforced live; memory writes have no channel | fully supported (incl. memory writes) |
| Agnes MCP tools | the HTTP foundation surface (`whoami`, …) through `/api/kai/mcp` (needs `KAI_BROKER_MCP_ENABLED`) | the same HTTP foundation surface as server `agnes-foundation` through the relay's `/agnes-foundation` prefix and the `foundation_mcp` ticket, beside the stdio `agnes mcp` server's local tools (server `agnes`); its credential carries no admin authority, so for an admin's chat `admin_*` tools answer `403 Admin access required` and the Admin group's god-mode over grants does not apply |
| Token spend metering (`daily_anthropic_spend_usd`, `max_session_tokens`) | metered (broker-observed usage) | metered |
| Per-tool knobs (`per_tool_call_seconds`, `tool_calls_per_turn_budget`) | inert (engine's own policies) | enforced |
| Pause | bookkeeping (engine keeps transcript + sandbox) | `docker pause`; lost on daemon restart/reboot |
| Egress control | the engine's own sandbox policy | `docker_egress_mode: open / none / allowlist` |
| Host prerequisites | engine sidecar + `KAI_HOST_JWT_SECRET` | Docker daemon + apps-runner sidecar + operator-built image |
| Marketplace delivery | flattened project components plus each plugin's tree | real Claude Code plugins |
| Chat uploads (paperclip / paste) | workspace tarball on every fresh agent process + the turn's own file parts for anything pasted mid-conversation (1 MiB/turn) | symlinked at the live workspace dir — there the moment it lands, any size |
| Session files ("Files" button) | proxied from the engine's sandbox file browser (degrades honestly on an engine without the routes) | host session dir |
| Multi-gateway | single-gateway only | single-gateway only |

Rules of thumb: run the default `kai-agent` when the deployment already
provisions the engine (the `customer-instance` module does) and you want
nothing spawned on the Agnes host per session. Run `docker` when you need
the native runner's full feature surface — per-user durable workspaces,
agent memory writes, Agnes-side token
metering, operator-controlled egress — and are prepared to operate the
daemon, sidecar and sandbox image yourself.

## Switching the provider: prepare existing workspaces first

`chat.provider` is a restart-effect switch. Handoff retains the Agnes chat ID,
messages, uploads and artifact objects. Durable per-chat state tracks runtime
generations even after a sandbox reference is cleared.

- **kai-agent → docker.** Before cutover, stop source writers and import a complete
  workspace archive using the [workspace-transfer runbook](native-runtime-workspace-transfer.md).
  Native mode performs no Kai recovery requests. A missing, stale or invalid
  snapshot blocks the chat. When no snapshot was imported at all, the person gets
  the `session_awaiting_import` error, which turns the conversation read-only and
  tells them to start a new one, and the app log names the reason
  (`runtime handoff: <chat id> is not imported yet: …`); a stale or invalid
  snapshot, or a restore that fails, keeps `session_runtime_unavailable` with
  the transfer reason.
  Restoration verifies checksums, replaces user files
  and keeps previous host files for recovery. The runner receives a bounded prompt
  excerpt plus the full persisted transcript at `/tmp/agnes-history.md`, including
  message parts and tool-call records.
- **docker → kai-agent.** Handoff first stops the old native writer through
  apps-runner; failure blocks the transition. The engine uses a generation-specific
  UUID in routes, request bodies and token scope while Agnes retains its chat ID.
  The first engine turn receives a history excerpt, the full transcript at
  `.agnes/history.md` and supported user workspace files, including `outputs/`,
  empty directories and Git metadata. The history seed remains pending until an
  engine answer arrives. Shared and channel workspaces use the same preservation
  rules. Unsupported user links, missing source directories or archive limits
  block transfer instead of producing a partial workspace.

Every subsequent Kai-to-native switch requires a fresh complete export. Kai's
file-browser API omits hidden/internal files and refuses some downloads, so it
cannot prove a complete export. An operator must obtain the archive through the
sandbox provider's administrative export facility. Managed roots are preserved
in the private source archive but regenerated in the active workspace; custom
skills or changes to managed scripts require explicit migration. Fully automatic
switching with complete functional parity is not supported by this release.

## LLM provider: Google Vertex AI

Independent of the sandbox provider above, `chat.llm.provider` selects which
LLM platform the broker forwards chat traffic to. The default (`anthropic`)
is the first-party Anthropic API; `vertex` runs Claude through Google
Vertex AI with **no Anthropic credential at all**:

```yaml
chat:
  llm:
    provider: vertex
    vertex:
      project_id: my-gcp-project
      region: europe-west1   # or "global"
```

How it works:

- **Docker provider:** the sandbox CLI switches to Claude Code's native
  Vertex gateway mode (`CLAUDE_CODE_USE_VERTEX=1` +
  `CLAUDE_CODE_SKIP_VERTEX_AUTH=1`, with `ANTHROPIC_VERTEX_BASE_URL` pointed
  at the in-sandbox loopback relay). The CLI emits native Vertex request
  shapes but sends no credentials; traffic egresses through the relay to the
  broker exactly as before.
- **Broker:** validates that the request's project/location equal the
  instance config (the sandbox's env values are routing hints only —
  tampering earns a 403, never redirected spend), signs the upstream request
  with a Google OAuth token from Application Default Credentials
  (`GOOGLE_APPLICATION_CREDENTIALS` → gcloud ADC → GCE/GKE attached service
  account), and forwards to `…aiplatform.googleapis.com`. Model pinning,
  monthly token budgets, and the usage ledger all keep working. Unknown
  subpaths are refused (fail closed).
- **kai-agent provider:** needs no change — the engine keeps speaking the
  first-party Messages format and the broker rewrites those calls into the
  Vertex shape (model moves from body to URL, `anthropic_version` injected).
- **Agent-as-API runtime:** `POST /api/v1/agents/{slug}/responses` needs no
  separate Vertex support either — it spawns a headless chat session through
  `app/chat/headless.py` → the same `ChatManager`/broker path above, so the
  per-agent model allowlist and monthly token budget
  (`app/api/broker_agent_policy.py`) already enforce against a Vertex-shaped
  model path (`vertex_target.model`, not the request body).
- **`anthropic-beta` filtering:** Vertex validates that header and refuses
  the whole request on any value it does not recognize, while first-party
  clients (the engine's SDK included) freely send first-party-only betas.
  The broker filters the header in vertex mode to the values Vertex accepts
  (renaming where its spelling differs), logs what it drops, and omits the
  header when nothing survives — an unknown future beta degrades one
  optional feature instead of 400-ing every turn.
- **No session-title call:** the runner starts the CLI with a session name
  (`--name`), so the CLI never asks a model for a session title of its own;
  Agnes titles chats itself. Without a name, the CLI makes that call on its
  background model, which on Vertex is the latest Haiku unless
  `chat.vertex_background_model` names another; without that setting the CLI
  would use `claude-sonnet-4-5@20250929`, which a project that has not enabled
  that model refuses twice on every turn.

Operator prerequisites:

- Enable the Claude models in **Vertex AI Model Garden** for the project and
  region.
- Grant the server's identity **`roles/aiplatform.user`** on the project
  (Terraform automation of this grant is a deployment concern, not shipped
  here).
- Do not combine with `chat.llm.auth: workload_identity` or
  `LLM_DISPATCHER_URL` — boot refuses both combinations with an explicit
  message.
- `project_id` and `region` are held to the Google resource-id character set
  (`region` must be lowercase letters, digits and dashes). Both are
  interpolated into the outbound Vertex URL — the region becomes part of the
  hostname — so boot refuses anything else rather than signing a request to a
  host that is not Google's. `ai.vertex.*` is validated the same way.

Model ids: operators may write either spelling of a dated snapshot —
`claude-…-YYYYMMDD` (first-party) or `claude-…@YYYYMMDD` (Vertex) — in
`agents.model` and `chat.agent_api_utility_models`; the broker compares them
canonically. Cost note: `daily_anthropic_spend_usd` prices each turn with the
price table in `src/llm_pricing.py` at the turn's own model, and at the most
expensive general-purpose tier when a turn carries no model; under Vertex it
uses the same table as on the first-party API.

## LLM provider: your own gateway

`chat.llm.provider: gateway` forwards chat traffic to an Anthropic-compatible
endpoint the instance's owner runs (a LiteLLM proxy, a corporate AI gateway)
instead of Anthropic or Vertex. Selecting it is the opt-in, and it replaces
`LLM_DISPATCHER_URL`:

```yaml
chat:
  llm:
    provider: gateway
    gateway:
      base_url: https://llm-gateway.example.internal:4000
```

- **Docker and kai-agent providers:** need no change. The sandbox CLI stays
  in first-party mode and the engine keeps sending Messages calls; the broker
  forwards `POST /v1/messages` and `POST /v1/messages/count_tokens` to the
  gateway with the gateway's own key (from the vault row
  `chat/llm_gateway/api_key`, sent as `Authorization: Bearer` and `x-api-key`)
  and refuses every other path with `404 gateway_path_not_supported`. The
  sandbox never sees the key or the address.
- **No fallback:** with no key, or the host off
  `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, the broker answers `503` with a code
  naming the cause, and nothing goes to Anthropic. Model pinning, budgets and
  the `llm_calls` ledger (upstream `gateway`) work as on the other upstreams.
- **Also through the gateway:** auto-titles, **Test chat** on
  `/admin/server-config`, agent runs on the tools runtime, and the other
  server calls that use the chat credentials.
- **One gateway, both formats:** a gateway that takes OpenAI-format and
  Anthropic-format calls is one named provider. Declare it as an
  `openai_compat` entry in `ai.providers` with `anthropic_base_url` (the
  address before `/v1/messages`), then set `chat.llm.gateway.provider` to its
  name next to `chat.llm.provider: gateway`. Chat's Claude calls go to that
  address with the provider's key (`ai/providers/<name>/api_key`);
  `chat.llm.gateway.base_url` and the chat gateway key are not used. The
  provider list shows one row for it, used by "Chat's Claude calls", and no
  separate chat row. Without `chat.llm.gateway.provider` the gateway works as
  before.

Setup, the save-time refusals and moving off `LLM_DISPATCHER_URL`:
[`llm-routing.md`](llm-routing.md#chat-through-an-llm-gateway).

## LLM provider: the main provider

`chat.llm.provider: main` sends chat's Claude calls to the instance's main AI
provider, the one the `ai:` section describes and Agnes's own AI calls use, so
an admin sets up one provider and one key instead of two:

```yaml
ai:
  provider: anthropic        # or vertex
chat:
  llm:
    provider: main
```

- **Main provider Anthropic:** the broker forwards to the first-party API with
  the main AI key, resolved the way Agnes's own calls resolve it (the key saved
  on `/admin/server-config` or with `agnes admin ai-key set`, else
  `ai.api_key`), read on every call, so a new main key applies from chat's next
  call. The chat key (`ANTHROPIC_API_KEY`) is never used and may stay stored.
  The sandbox CLI stays in first-party mode.
- **Main provider Vertex:** chat runs in Vertex mode exactly as
  `chat.llm.provider: vertex` does (see above), with `ai.vertex.project_id` and
  `ai.vertex.region` in place of `chat.llm.vertex.*`, resolved as for Agnes's
  own calls (`ANTHROPIC_VERTEX_PROJECT_ID` and `CLOUD_ML_REGION` when they are
  unset, region `global` last), signed with the server's Google credentials.
- **Any other main provider** (`openai_compat`, `openai`, `google`) serves no
  Claude model over the Anthropic Messages format every chat engine needs, so
  it is refused: on save (`422 chat_main_provider_not_claude`, also when a save
  changes `ai.provider` away from Claude while chat follows it) and at boot,
  where chat does not start. There is no fallback to another credential.
- **Also refused:** beside `chat.llm.auth: workload_identity`
  (`chat_main_provider_workload_identity`) or a set `LLM_DISPATCHER_URL`
  (`chat_main_provider_dispatcher`), on save and at boot. A main provider
  with no key (Anthropic) or no Google Cloud project (Vertex) keeps chat from
  starting; while chat is running, a call without a main key answers
  `503 chat_main_provider_no_key` and nothing goes upstream.
- **Rollout:** setting `main` through `POST /api/admin/server-config` or
  `agnes admin config apply` needs the `ai_settings_redesign` switch on
  (`422 chat_main_provider_switch_off`). With the switch off chat does not
  start on `main`: turning the switch off while `chat.llm.provider` is `main`
  is refused with the same code (give chat its own provider first). An
  instance file that has `main` with the switch off does not start chat.
  Unset still means `anthropic` with the chat key; no default changed.
- **No restart:** `chat.llm` is read on every call, in every process, so
  choosing or leaving `main`, and a change of `ai.provider` or `ai.vertex.*`
  while chat follows the main provider, apply from chat's next call: the
  broker, the sandbox started next, auto-titles, **Test chat**, the readiness
  card and the server calls that share chat's credential all read it then. A
  save that would leave chat unable to call its provider is refused (see
  *A change of chat's provider* below). On the Claude Code engine a
  conversation whose sandbox started in Vertex mode keeps sending Vertex-shaped
  calls; after chat leaves Vertex they answer `409 chat_provider_changed` and
  the person starts a new conversation.
- **Everything that uses chat's credential follows it:** auto-titles, **Test
  chat**, the readiness card (`follows_main: true`, a `main_ai_key` entry
  instead of `anthropic_api_key`), and the server calls that use the chat
  credentials (`src/llm_client_select.py`). The `llm_calls` ledger records
  the real upstream (`anthropic` or `vertex`). Saving `main` asks for no
  subprocessor acknowledgement: the instance already sends data to its main
  provider.

In the AI area of `/admin/server-config` (with `ai_settings_redesign` on),
**Use the main provider…** on the **Chat's provider** card switches chat over,
and **Give chat its own provider…** on the **Main provider** card switches it
back to unset. The overview's `ai_chat_main` says whether chat follows the main
provider and, when it can't, why.

## A change of chat's provider

`chat.llm` (`provider`, `auth`, `vertex.*`, `gateway.*`) is read on every
call, so a saved change applies from chat's next call without a restart. What
the server checks once at start still runs at start (chat does not start on a
configuration it refuses there), and `POST /api/admin/server-config` refuses
the same configurations before they are saved, so a running chat is never
moved onto a provider it can't call:

- an unknown `chat.llm.provider` (`422 chat_llm_provider_invalid`);
- Vertex AI without `chat.llm.vertex.project_id` or `region`, or with a
  malformed one (`422 chat_llm_vertex_unconfigured`), beside
  `chat.llm.auth: workload_identity` or a set `LLM_DISPATCHER_URL`
  (`422 chat_llm_vertex_conflict`), or on a server without Google Cloud
  credentials (`422 chat_llm_vertex_no_credentials`);
- Anthropic while chat needs Claude and has no Claude credential: no chat key,
  or workload identity without its federation settings
  (`422 chat_llm_no_credential`);
- the gateway and the main provider keep their own checks (above).

A save that changes nothing about chat's route is never refused by these
checks. The settings say a change applies from the next message.

## LLM provider: a named provider's model (Copilot engine)

On the Copilot engine (`chat.provider: docker`, `chat.harness: copilot`) a
conversation can run on a model that is not Claude, with no translating
gateway: an agent that pins such a model, or every conversation with no pinned
model once the instance names one. It needs `llm_model_routing`, which manages
named providers:

```yaml
features:
  llm_model_routing_enabled: true
ai:
  providers:
    local:
      provider: openai_compat
      base_url: https://llm.example.internal/v1
      models: [qwen-3-coder]
      reasoning_effort: low    # optional
    openai:
      provider: openai         # needs features.inprocess_llm_runtime_enabled
      models: [gpt-5-mini]
    gcp:
      provider: vertex         # no key: the server's Google credentials
      vertex:
        project_id: my-project
        region: global
      models: [gemini-3-flash-preview]
chat:
  copilot:
    conversation:
      model: qwen-3-coder      # optional: interactive conversations with no pinned model
    work:
      model: qwen-3-coder      # optional: unattended and delegated runs with no pinned model
```

- **Which conversations.** An agent whose pinned model (`agents.model`) a
  named provider of kind `openai_compat`, `openai` or `vertex` lists. The
  agent's conversations and its agent API runs then go to that provider. A
  `vertex` provider serves chat its models that are not Claude; Claude stays
  on `chat.llm.provider`.
- **A model for every conversation with no pinned model.** Set
  `chat.copilot.conversation.model` to such a model and every interactive
  conversation whose agent pins no model runs on it; `chat.copilot.work.model`
  does the same for agent API runs and delegated work. Set both and chat needs
  no Claude provider. Such a conversation runs as one fixed model, exactly
  like an agent that pins it: no automatic model tiers, no fast replies and no
  background runs. An agent's pinned model still wins. Left on a Claude model
  (the default), the two settings change nothing and automatic model tiers
  choose the model. Both are read at each turn, with no restart: a
  conversation that is already open moves to the model with its next message,
  and back to automatic model tiers once the setting names a Claude model
  again.
- **Automatic model tiers on named providers' models.** The three tiers,
  `chat.copilot.routing.light.model`, `standard.model` and `heavy.model`, take
  such a model too. A conversation with no pinned model whose kind has no
  fixed model (the two settings above left on a Claude model) then runs on
  the tiers exactly as it does on Claude: it starts on the light tier, the
  model asks for a higher tier before harder work, and the broker picks the
  tier's model for each call, ties the call to the conversation's active turn
  and counts tier changes against `chat.copilot.routing.max_changes`. The
  three tiers are all Claude models or all named providers' models that speak
  one wire: `openai_compat` and `vertex` providers share Chat Completions and
  can be combined, an `openai` provider (Responses) only with itself. A tier's
  `reasoning_effort` (`low`, `medium` or `high`) is sent with that tier's
  calls; without it the provider's own `reasoning_effort` applies, and with
  neither the call carries no effort. The Copilot runtime builds every
  request for the light tier's model and the broker changes only the model
  and the effort, so choose tiers whose models take the same request, such
  as models of one family (`gpt-5.4-mini` with `gpt-5.4`,
  `gemini-3-flash-preview` with `gemini-3.1-pro-preview`). The light model
  must itself accept what the runtime sends: OpenAI refuses `gpt-5.4-nano`
  there (`400`, a tool the model lacks). A sandbox reaches a tier's model
  only through its tier: on the provider route the request must name the
  light tier's model and carry the tier (`403 model_not_allowed` without it),
  a tier sent on a route of another wire is `403 copilot_routing_unavailable`,
  and the Claude path refuses such a conversation (`403 model_not_allowed`).
- **What stays on Claude.** Fast replies and background runs, through
  `chat.llm.provider`; both are off while the tiers are not Claude models. So
  does a pinned Claude model the engine serves itself, even when a named
  provider lists the same id, and a model two providers list is served by
  neither.
- **The wire.** It follows the provider's kind; an admin does not choose it.
  An `openai_compat` provider is spoken to with the OpenAI Chat Completions
  API: the in-sandbox Copilot runtime sends `POST /chat/completions` to the
  loopback relay's `/openai` prefix, the relay adds the session's `main`
  ticket and the broker route `POST /api/broker/openai/chat/completions`
  forwards the call to the provider's `base_url` + `/chat/completions`. An
  `openai` provider is spoken to with the OpenAI Responses API: the runtime
  sends `POST /responses` to the same prefix and the broker route
  `POST /api/broker/openai/responses` forwards the call to OpenAI's own
  address, `https://api.openai.com/v1/responses`; such a provider has no
  `base_url`. A `vertex` provider is spoken to with Chat Completions as well,
  at Vertex AI's OpenAI-compatible endpoint of the provider's project and
  region
  (`/v1/projects/<project_id>/locations/<region>/endpoints/openapi/chat/completions`
  on the region's Vertex host). That endpoint wants `<publisher>/<model>`, so
  the broker sends a listed id with no publisher as `google/<id>` and leaves
  an id that names one (`meta/...`) as it is; the conversation and the ledger
  keep the listed id. Each route serves only the models of its own wire
  (`403 model_not_allowed` for the other's), and no other path exists under
  that prefix.
- **The key.** The provider's own vault row, `ai/providers/<name>/api_key`
  (`agnes admin ai-key set --provider <name>` or the provider's card), read by
  the broker on every call and sent as a bearer token. The sandbox holds a
  placeholder key only. Only `Content-Type`, `Accept` and the key go upstream.
  A `vertex` provider has no key: the broker signs each call with a Google
  access token from the server's Application Default Credentials, the ones
  `chat.llm.provider: vertex` uses, so they need access to Vertex AI in the
  provider's project.
- **What the broker checks.** The ticket is the session's `main` ticket of a
  Copilot session; the request's model is exactly the agent's pinned model or,
  for an agent with no pinned model, the model the instance names for that
  kind of conversation, anything else is `403 model_not_allowed`; the agent's
  monthly token budget and run budget, as on the Claude path. A conversation
  held to a named provider's model is also refused on the Claude path
  (`403 model_not_allowed`), so it cannot reach another provider. The broker
  turns on `stream_options.include_usage` for a streamed Chat Completions
  call, so the tokens are always reported. On the Responses route it sets
  `store: false` on every call, so OpenAI keeps no copy of the response for
  later retrieval; the Copilot runtime sends the whole conversation with each
  call and needs none. For a Gemini model on a `vertex` provider it adds a
  placeholder thought signature to a tool call in the history that carries
  none, as in a conversation that moved there from another model; Vertex AI
  refuses such a call otherwise (`400`).
- **Reasoning effort.** `reasoning_effort` on the provider (`low`, `medium` or
  `high`) is sent with every call for its models. Leave it out for a model
  that takes no reasoning effort; the call then carries a temperature instead.
  A model that requires one of the two refuses the other, and the provider's
  refusal reaches the chat as the turn's error. For a model id it knows, the
  Copilot runtime asks for reasoning even with the setting left out: a
  reasoning summary on the Responses API, a default effort on Chat
  Completions. OpenAI refuses that (`400`) for its models without reasoning,
  such as the GPT-4.1 family, on either kind of provider, so list OpenAI's
  reasoning models.
- **No fallback.** With either switch off, no key, a `base_url` whose host is
  not on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, `verify_ssl: false` on the
  provider, an `openai` provider while `inprocess_llm_runtime` is off, or a
  `vertex` provider while the server has no usable Google credentials, the
  broker answers `503` with a code naming the cause
  (`copilot_model_providers_disabled`, `chat_provider_key_missing`,
  `chat_provider_host_not_allowed`, `chat_provider_tls_verification_required`,
  `chat_provider_runtime_off`, `chat_provider_credentials_unavailable`) and
  nothing goes to another provider. What Vertex AI itself refuses comes back
  with its own status: `403` when the credentials may not use Vertex AI in
  that project, `404` for a model the project or region does not serve.
- **What is recorded.** One `llm_calls` row per call with the provider's kind
  in `provider` (`openai_compat`, `openai` or `vertex`) and the provider's
  name in `upstream`, priced with `ai.prices` or the bundled price snapshot; a
  model neither knows is priced at the most expensive tier. Cached input the
  provider reports is recorded as cache reads, and reasoning tokens a provider
  reports apart from its completion tokens, as Vertex AI does, are counted as
  output. The call counts in the turn's usage and the agent's budgets.
- **Context window.** The Copilot runtime assumes 128,000 prompt tokens for a
  model it does not know and compacts the conversation before that. For a
  Claude model whose window Agnes knows (`src/llm_context_windows.py`, the
  table the LLM routing warnings use) the session's provider gets that window
  as `max_prompt_tokens`; Copilot ignores a `ModelLimitsOverride` for a BYOK
  provider, so the provider setting is the one that takes effect.
- **A full context.** A Copilot turn ends with `context_exhausted` in its end
  detail, and the chat gets an `error` frame of kind `context_exhausted`, when
  the turn fails after Copilot reported a static context larger than the
  budget (`session.warning` `compaction_static_context_blocked`), a prompt over
  the budget (`session.usage_info` with `currentTokens` above `tokenLimit`) or
  the provider's "prompt is too long" (`model.call_failure`). The Claude
  harness sends the same frame for its own "prompt is too long" result, and
  the web chat explains it without a Try again.
- **Rollout.** The sandbox image must be of the same release as the server: an
  older image refuses the turn. With the switch off, a turn of an agent that
  pins a model that is not Claude fails to start (the agent API answers
  `502 outcome_unknown`), and chat still starts after a restart. Removing a model from a provider while a sandbox agent still pins it
  is refused on save (`ai_provider_model_still_pinned`).
- **Saving the model for conversations with no pinned model.** A save is
  refused when it would leave `chat.copilot.conversation.model` or
  `chat.copilot.work.model` on a named provider's model that chat cannot use:
  with `llm_model_routing` off
  (`copilot_model_providers_required`), with `inprocess_llm_runtime` off
  while the model comes from an `openai` provider (the same code), on a model
  no provider lists, or with tiers that mix Claude and named providers'
  models or two wires
  (`copilot_policy_invalid`), or by removing the model from its provider
  (`ai_provider_model_still_default`). An instance file edited by hand into
  that state still starts chat, and every turn with no pinned model then fails
  to start until the setting or the switch is corrected.

### Where an admin sets these

Without the `ai_settings_redesign` rollout switch, the settings above are
free-text fields in the **Chat** group of **Server & operations** in
`/admin/server-config`. With it on, they are pickers in the AI area, under the
list of AI providers: `chat.copilot.conversation.model` is **Model for chat**
among the essentials, with *Automatic* as its first option (any Claude model,
so automatic model tiers choose), and the rest sit in the **Chat models**
group (**Model for agent runs**, the three tiers, the efforts,
`chat.copilot.choice.models`). The options come from `chat_models` in
`app/api/server_config_ai_providers.py`, returned as `ai_chat` by
`GET /api/admin/server-config/overview`: the Claude models the engine serves
and each named provider's model, with a reason in place of the ones a save
would refuse now (`chat_model_block` in `app/chat/copilot_providers.py`, the
check `_validate_copilot_activation` makes). On the `kai-agent` and
`claude-code` engines the AI area shows one read-only line instead, since
those engines take no model setting from Agnes.

### Chat with no Claude provider

Behind the `ai_settings_redesign` rollout switch, chat starts on an instance
that has no Claude credential at all (no `ANTHROPIC_API_KEY`, no complete
workload-identity federation, `chat.llm.provider` neither `vertex`,
`gateway` nor `main` on an Anthropic main provider with its key), as long as
chat needs no Claude. One function decides it, `claude_needs` in
`app/chat/copilot_providers.py`; the boot gate, the save check, the settings
overview, the readiness card and the model pickers all ask it. Chat needs no
Claude only when all of these hold:

- the engine is Copilot (`chat.provider: docker`, `chat.harness: copilot`);
  `kai-agent` and `claude-code` always need Claude;
- `ai_settings_redesign` and `llm_model_routing` are on;
- every model chat picks without a person choosing it is a named provider's
  model that can run now (`chat_model_block`, so an `openai` provider also
  needs `inprocess_llm_runtime`): `chat.copilot.conversation.model` and
  `chat.copilot.work.model`, and, for each of the two left on a Claude model
  (*Automatic*), the three tier models it then runs on.

What changes when that holds and no Claude credential exists:

- **Start-up.** The `ANTHROPIC_API_KEY` gate lets chat start. Every other
  gate is unchanged, and `chat.llm.provider: main` with a main provider that
  is not Claude is still refused, since it only says where chat's Claude calls
  go and there are none.
- **Saves.** A save that would make chat need Claude again is refused with
  `422 chat_no_claude_provider` on the field that does it: a Claude model in
  one of the settings above (or *Automatic* on Claude tiers), one of the three
  switches off, or another engine. A save that leaves chat needing Claude when
  it already did, or with chat off, is not refused.
- **Pickers.** The Claude models in every chat model picker, **Models people
  can choose** included, are unavailable with the reason
  (`blocked: chat_no_claude_provider` in `ai_chat`).
- **Readiness.** `GET /api/admin/chat/readiness` returns
  `runs_without_claude: true` and does not list the chat key as needed;
  **Test chat** checks the sandbox only. The settings overview raises no
  missing-key item. Readiness lists `chat_provider_keys` as missing while a
  named provider those models come from has no key, so chat does not read as
  ready when its first turn would be refused.
- **Overview while chat still needs Claude.** On the Copilot engine with the
  switch on and no Claude credential, the `chat_no_key` item names both ways
  out (the chat key, or a named provider's model for each setting still on
  Claude, or the switch to turn on) and, when a named provider's model can
  serve chat now, opens that chat model setting in the AI area instead of the
  chat key card.
- **Restart after the last model moves.** The start-up gate runs once, so
  each time it decides on the Claude credential it writes an audit row
  (`chat.start.refused` or `chat.start.allowed`). The overview of every
  process, a split role that never ran the gate included, reads the latest
  row: when the last start was refused and chat now needs no Claude, it raises
  `chat_start_restart` and shows the chat area as "On after restart". The next
  start writes `chat.start.allowed`, which clears it. Audit retention removes
  old rows, and an instance without a row reads as not refused.
- **Saves that pin a Claude model.** **Models people can choose**
  (`chat.copilot.choice.models`) refuses a Claude model added while chat has
  no Claude provider, with `422 chat_no_claude_provider` on that field. An
  agent create or a change of its `model` to a Claude model is refused with the
  same code and reason; the agent builder has no model picker, so the refusal
  is the only place this shows. `claude_model_refusal` in
  `app/api/server_config_ai_providers.py` decides it.
- **Provider list.** The AI provider list drops chat's own Anthropic row
  ("Chat's Claude calls") while chat has no Claude credential and needs none.
- **Claude calls that still arrive.** A model a person picked, an agent's
  own Claude model or a stale conversation can still send a Claude call: the
  broker answers `503 chat_no_claude_provider` instead of forwarding an empty
  key, and the same under `chat.llm.auth: workload_identity` with incomplete
  federation settings. Fast replies and background runs never start, since they need Claude
  tiers. Auto-titles fall back to the first sentence of the message, as on any
  instance without a Claude credential.

The Copilot model settings are read on every call while the start-up gate
runs once, which is why the save check exists: without it, a later save could
point a running chat at Claude with no credential behind it. With the switch
off, start-up, saves and pickers behave as before.

## A person's model choice (Copilot engine)

On the Copilot engine a person holds one of their web conversations to a model
an admin allowed:

```yaml
chat:
  copilot:
    choice:
      models: [claude-opus-5-5, claude-sonnet-5-5, gemini-3-flash-preview]
```

- **What can be chosen.** The entries of `chat.copilot.choice.models` the
  engine can serve now: the Claude models it serves itself and the models
  [named providers serve to chat](#llm-provider-a-named-providers-model-copilot-engine).
  `GET /api/chat/models` lists them. An entry no provider serves is refused
  on save (`copilot_policy_invalid`); one whose provider is removed later, or
  whose switch is turned off, is left out of the list.
- **Setting it.** `PUT /api/chat/sessions/{chat_id}/model` with `{model}`
  sets the choice and `{model: null}` clears it; `POST /api/chat/sessions`
  takes `model` for a new conversation; `agnes chat sessions model <chat_id>
  [<model> | --auto]` does the same from a terminal. The choice is stored on
  the conversation (`chat_sessions.model`).
- **What it does.** The conversation runs on the chosen model as one fixed
  model, exactly like an agent that pins it: no automatic model tiers, no fast
  replies and no background runs, and the broker refuses its model calls for
  any other model on every model path. It is read at each turn, so a change
  applies to the next message; the runtime keeps the conversation and moves
  it to the new model, reopening its session when the new model speaks
  another wire. Cleared, the conversation goes back to what the instance
  decides: the automatic tiers or the fixed model for its kind.
- **What wins.** An agent's pinned model. The choice is refused for such an
  agent (`409 model_choice_locked`), and the conversation list reports the
  pinned model as `agent_model`.
- **What can be chosen is what can run.** A model of an `openai` named
  provider is offered only while `inprocess_llm_runtime` is on, and a save
  that lists one with that switch off, or any named provider's model with
  `llm_model_routing` off, is refused
  (`copilot_model_providers_required`).
- **Refusals.** Setting a model: `409 model_choice_unavailable` while the
  Copilot engine is off, nothing is listed, or the conversation is not a web
  conversation with an agent; `422 model_not_allowed` for a model that is
  not listed. Clearing is accepted in all of those. A change and a clear
  both answer `409 turn_in_progress` while a reply is running, because the
  broker would refuse the rest of that reply.
- **A stored choice that no longer applies** (the Copilot engine turned off, the
  model taken off the list) is ignored, not refused: the conversation runs as
  if none were set, and the list reports `model: null`.
- **The cache.** A provider keeps a conversation's prefix cached for a few
  minutes after a reply, and another model cannot use that cache: the first
  message after a change resends the whole conversation at full price.
  `GET /api/chat/models` reports the window as `cache_seconds` (300), so a
  client can warn before a change inside it.
- **In the web chat.** The composer shows the model next to Send
  (`web/src/features/chat/ModelPicker.tsx`): the listed models and
  *Automatic*. A choice made before the first message is set on the
  conversation right after it is created and before that message is sent;
  if that is refused, the message is not sent and stays in the composer. A
  change while the last reply is younger than `cache_seconds` asks first,
  with the cost in the dialog. The control is disabled while a reply is
  running, and for an agent that pins a model it shows that model with no
  choice (`GET /api/v1/agents?view=picker` carries the pinned `model`).
- Slack, Telegram and agent API conversations take no choice.

## Operator setup details

### Rolling out an engine upgrade (kai-agent provider)

The engine is not part of this repository or its release train, so a feature
that spans both sides (the session-files download route is the canonical
example) is **two independent rollouts**:

- **Agnes half** rides the normal release process — release cut → tag →
  instance auto-upgrade. Nothing manual.
- **Engine half, per deployment.** The canonical image is built by the
  engine repository's own CI into its own registry, which Agnes VMs cannot
  pull from. Each deployment's infra repo **mirrors the pinned tag** into a
  registry the VM's service account can read and pins the full image ref via
  the `customer-instance` module's `kai_agent_image`. Upgrading =
  `docker pull` the new tag from the canonical registry, retag + push into
  the deployment's mirror (keep the upstream tag name for traceability),
  bump the pin, `terraform apply`. **Immutable pins only** — the VM's
  auto-upgrade tick re-pulls every cycle, so a floating tag makes rollouts
  non-reproducible.
- Deployments where the engine also serves other hosts (a platform
  assistant) are owned by the engine repository's own CI/CD and need nothing
  from here.
- **Version skew between the two halves is expected and safe by design**:
  Agnes features degrade when the engine predates a route (session-file
  downloads 404, the listing reports `supported: false`), so the merge and
  rollout order of the two repositories does not matter.

### Keep the sandbox image fresh (docker provider)

**A stale image silently loses features, it does not fail.** The sandbox
image ships `matplotlib` so the agent can draw a chart, and `python-pptx` /
`python-docx` / `openpyxl` so a curated skill can author a deck, document or
workbook (#1977); an image built before one of those was added has no way to
obtain it at runtime (`docker_egress_mode: none`, or an allowlist without
PyPI, puts package installs out of reach), so the agent either falls back to
prose or a markdown table, or the skill simply fails, with nothing in the
logs to say why. Since contract `4` the image also pins `mcp` below 2.0: an
older image resolved `mcp` 2.x through `claude-agent-sdk`'s floor-only
requirement, the `agnes` stdio MCP server the runner registers failed to
import, and the agent ran with no Agnes foundation or passthrough tools at
all. The runner now writes a `mcp server 'agnes' did not connect` line to
the sandbox log when that happens. Since contract `5` the image also carries
`jq`: the workspace `CLAUDE.md` tells the agent to read one catalog row with
`agnes catalog --json | jq '.tables[] | select(.id=="<id>")'`, and on an
older image that pipe dies with `jq: command not found` — the turn carries on
down a worse discovery path, with that one line in the transcript as the only
trace (#2691). Since contract `6` the image also carries `libreoffice-impress`
and `poppler-utils`: the workspace `CLAUDE.md` teaches the agent to render a
`.pptx` it authored to PNG (`soffice --headless --convert-to pdf` then
`pdftoppm -png`) and look at it before delivering, and on an older image
`soffice: command not found` silently skips that self-review step. Since
contract `7` the image also carries `libreoffice-writer` and
`libreoffice-calc`: the same `soffice` conversion now also has the components
needed to convert a `.docx`/`.xlsx` the agent authored, where an older image
only had the Impress component installed for `.pptx`. Since contract `8` the
image installs `mcp` 2.x (and `claude-agent-sdk` 0.2.140 or newer, the first
release that accepts it): the `agnes mcp` stdio server is written against the
2.x SDK, so on an older image it fails to import and the agent again runs
without any Agnes tool. Contract `9` requires `claude-agent-sdk` 0.2.163 or
newer (the runner relies on its hooks and task-stop API) and a Node.js release
the pinned Claude CLI accepts. Contract `10` adds the pinned Copilot SDK
and its verified native runtime, downloaded while building the image so a
chat's first message needs no runtime download. Select it with
`chat.harness: copilot` on the Docker provider together with the
`copilot_conversations` rollout and its existing prerequisites. The broker,
approval and question gates remain in control; executor history stays on
the session mount and independent SDK memory and cross-session search are
disabled. Model and reasoning-effort settings under `chat.copilot` remain
live. An agent's pinned model takes precedence over automatic model choice.

With Docker/Copilot selected, an unpinned adaptive task starts on the light
Model Tier and can request standard or heavy before harder reasoning, then
return to light for routine work. The internal `request_model_tier` tool
selects a tier for the next provider request within the same native turn;
it neither starts another user turn nor repeats a completed business tool.
It adds no separate classifier inference. The default tier settings under
`chat.copilot.routing` are Haiku 5.5/low, Sonnet 5.5/medium and Opus 5.5/high;
the tiers can be named providers' models instead, see
[a named provider's model](#llm-provider-a-named-providers-model-copilot-engine).
All requests retain adaptive thinking and the native message history,
including opaque signed thinking blocks. An explicit agent model disables
automatic choice. The maximum number of accepted tier requests is eight
per turn by default; requests from the same provider round choose the
strongest tier, and a later round can downgrade. Routing state resets on
the next turn and Stop.

The model-selection instructions follow workspace and restore context.
They require heavy/verification before general invariants, proofs,
counterexamples, edge-case validity or independent correctness review,
even for small read-only tasks. The stronger response must deliver its
public conclusion and limitations before returning to light/routine for
mechanical queries or formatting. Ordinary lookups and regional totals
remain light. An unavailable escalation leaves the critical conclusion
unverified. These are model instructions, not a deterministic classifier;
actual selection and response records establish which model performed a
step. They do not change scope, pins or approval requirements.

Automatic routing requires Postgres, durable turns and a confirmed
generation-3 Copilot runner. Routing hints grant no authority: the broker
checks the current session, runner references, owner generation, live agent
pin, pause and budgets before dispatch. Interactive turns use their durable
turn; unattended turns use their actual agent-job claim in its dispatch or
running phase, including lease, cancellation and outcome checks. Each
physical inference attempt commits a `copilot.model_selected` audit intent
with its own call ID before dispatch; an audit failure refuses the call.
The request body is fenced against owner or runner replacement while it is
sent, with a bounded write timeout; those locks are released before waiting
for provider response headers. Cancellation waits for owned database work
to settle before releasing the corresponding local lock.

The broker reads tier settings and authority afresh on each attempt.
Changing the selected harness requires coordinated restart and retains the
existing executor retirement and continuity checks. Earlier work is not
resent. Cost readouts join the actual call ledger by
session and turn and never price mixed-model totals at the last model.
Missing intents, calls or prices are reported as partial or unavailable;
see [chat cost](observability.md#chat-cost--measured-not-modelled).

Copilot preserves monthly and run-budget refusals through a broker-owned
diagnostic response header before the native runtime reduces them to a
generic HTTP error. Only a marked refusal for the same active root request
can name the budget; ordinary rate limits retain their original error. The refusal
is reset with the turn, and a later confirmed Stop keeps its stopped outcome.
Successful SSE responses remain streamed without inspection or buffering.

A fresh native Copilot Web runner prepares its SDK session and MCP tool
metadata while it waits for the first question. This happens after scoped
broker tickets and an actual runner readiness report. The bridge remains
inactive: model requests, business tools and user-input requests are denied
until a validated user message begins a turn. API and unattended turns
initialize the executor for their actual turn. Preparation overlaps time spent composing;
it does not guarantee an immediate answer when Send follows page opening.
The staged local CLI wheel installs without consulting a package index or
checking for a newer pip release; dependency installation remains disabled.

Sandbox contract `11` can include the exact application wheel at image build.
Both image builders bind its bytes to their build identity. For a Copilot
spawn, the gateway selects one wheel snapshot for the runner's expected hash
and the ordinary upload. The runner skips installation only when the
read-only installed-artifact record, distribution, entry point and installed
file hashes agree. Login shells retain the isolated CLI path only when that
verified environment is active. The baked package stays isolated from legacy
and unmatched startup paths. Missing or mismatched identity keeps the bounded offline
installer; an expected-hash startup refuses absent or incorrect wheel bytes
and failed reinstallation instead of importing a stale package. Upload and
context staging still complete before dispatch;
preinstallation grants no earlier model or tool access. Manual dependency-only
images remain supported, and the bundle verifier retains older contracts.

Selected fixed lightweight Copilot Docker starts can mount their captured
CLI wheel as one read-only file instead of uploading the full package for
each sandbox. The gateway verifies its bytes and original filename and
publishes it atomically beneath `DATA_DIR/native_runtime/cli_wheels`.
The Docker handle records the exact mounted identity; without a matching
receipt the ordinary upload remains in use. Current conversation history
and context are still staged before `.ready`. The runner independently
checks the installed package and retains its hash-checked offline fallback.
This cache contains package bytes, never workspace data or permissions.

Each distinct wheel digest and filename remains on disk, about 24 MB for
the current package; there is no automatic pruning or total cache bound.
Unsafe cache permissions retain the upload path. Wheel capture, hashing,
verification and first publication occur before `provider_spawn_begin`:
include them in total cold-start timing. A shorter boot-file interval
alone does not establish a faster start.

With Artifact Registry delivery configured, application releases verify the
sandbox's immutable Python base in the private registry before publication.
Host upgrades refresh both sandbox image helpers
from that same application image before comparing build context fingerprints.
An application upgrade alone does not replace already running sandbox containers;
new containers must use the rebuilt image and pass the installed-artifact check.

Internal Copilot diagnostics retain bounded numeric startup timings and
request-envelope sizes. Startup measurements available at the runner's
readiness report accompany its existing audit; later executor preparation
measurements remain in private run end details. Model-selection audits record
serialized JSON byte counts and item counts, without storing request content.
These measurements are not billed token counts, first public text, or an
additional readiness attestation. Gateway preparation timings use the existing
chat timing trace; intervals without a recorded boundary remain unknown.

With Postgres early admission enabled on native Copilot sessions, personal
workspace preparation runs in owned workers so the gateway can receive a
question while files and context are being prepared. A per-user gate
serializes materialization across interactive and unattended sessions;
inline preparation also waits on it after the switch is turned off. Profile,
context and preview inputs are captured before the worker starts. The
worker returns prepared paths and metadata; sandbox creation, tickets and
publication stay on the event loop after shutdown and ownership checks.
On a row-based resume, marketplace validation and workspace preparation
finish before acquiring the resumed handle. Cancellation keeps ownership
until started preparation has settled and does not start a runner afterward.
This ownership covers these preparation bundles, not every older
asynchronous staging callback in the sandbox lifecycle.

For a fresh managed single-user Web session using the Docker Copilot harness,
this gated path can omit the unused personal marketplace export. The session
receives its own current scoped marketplace, with a mandatory refresh and
fingerprint check before spawn. Workspace initialization, feature skills and
corporate memory still reconcile; other workspace callers keep their existing
export behavior. Bounded startup trace points distinguish these steps.

Each actual question revalidates the live model pin, agent context and scope,
and current workspace instructions before activation. A changed pin uses the
SDK's model-selection API; changed instructions or scope reopen the session
with current options. Resuming a native journal always disables continuation
of unfinished work. Stop and EOF remain effective while preparation is
blocked; cancelled questions cannot activate after readiness. The existing
sandbox pause and shutdown lifecycle releases an idle executor.

Native root-idle and automatic history maintenance have separate settlement
boundaries. Public tokens can stream while maintenance runs; final answer and
run frames wait for observed completion or confirmed cleanup. Maintenance
failure preserves completed answer text and is recorded separately. Stop and
shutdown drain this work under fixed deadlines. An uncertain executor is
closed before finalization and replaced before queued questions can execute;
resuming its journal never continues unfinished work. Unconfirmed cleanup
prevents further dispatch through that executor.

When the logical model has a long-prompt pricing threshold, economic history
maintenance can lower the native background trigger without shrinking its
prompt, output or combined context limits. Current Haiku 5.5 targets 64,000
tokens, including automatic sessions during stronger routed steps. The
fraction comes from actual session metadata; missing metadata or fixed
instructions and tools already above the target retain the native default.
Initial preparation may need one additional full resume to apply the fraction.
Fresh sessions receive their stable session ID as a name so the native runtime
persists them before the first turn and can reopen them during preparation.
Unrelated pinned models explicitly restore the default trigger. This is a
steady-state cost policy, not a hard billing ceiling: legacy catch-up and
failed maintenance can incur long-prompt calls, and native and billed token
counts differ.

The persisted `chat_sessions.relay_protocol_version` is the native runner
compatibility generation, including control frames and terminal-result
semantics. Generation `2` covers idle preparation and explicit stopped-turn
outcomes; generation `3` adds the internal model-choice tool and routing
capability. Saving sandbox references does not prove the loaded version: only
an actual runner readiness report confirms the exact current handle. Fresh
replacement resets proof even when the container name and PID are reused;
ordinary reuse preserves confirmed proof. Postgres confirmation also checks
the current durable gateway owner and generation. Unknown or generation-1
native runners are retired and recreated through normal recovery, preserving
the session workspace, saved messages, output and native journal. A
generation-2 runner is also recreated before automatic routing can use it.
A confirmed current-generation runner can resume across an ordinary
application restart.

With Docker/Copilot selected, a new eligible private Agent Topic
owned by the agent's owner can select fixed Haiku 5.5/low execution. Explicit
model pins and shared, delegated or unattended contexts are excluded. Selection
requires Postgres durable turns and early admission; an already saved first
pending question does not make the Topic ineligible. The executor keeps the
same policy for later questions, ticket renewal and history maintenance.
It cannot request inline model tiers; demanding work can use the separately
bounded background path described below. Selection makes no first-response
latency guarantee.

When foundation HTTP is available, the fixed executor starts with nine core
tool definitions generated from the foundation registry and a metadata-search
tool. It opens its existing scoped MCP relay connection only when needed.
Discovery fetches the current permitted catalog and registers concrete tools;
each action retains its canonical name, original invocation, approval and
limits. Metadata search does not grant permission to invoke its results.
Cold resume refreshes the catalog rather than trusting workspace schemas.
The transport has one owned lifetime and closes before Stop or retirement
can report a settled final boundary. Ordinary executors and configurations
without foundation HTTP retain their existing MCP setup. The fixed executor
keeps every other MCP server the session is configured with, such as the
computer's `browser` server, as a direct MCP server, because foundation does
not reach those.

The Copilot gate (`CopilotBridge.pre_tool` in `app/chat/copilot_runtime.py`)
recognises the MCP servers the session was configured with
(`CopilotBridge.known_servers()`: the servers handed to the SDK session, plus
`agnes-foundation` while its tools are reached lazily), not a fixed list. A
tool of any other server is denied with "Tool is not authorized for this
session". A recognised tool takes the same `ApprovalGate.check` decision as on
the Claude Agent SDK harness, so the `browser` server's read tools run without
a card and its other tools ask for approval. The SDK reports a tool as
`<server>-<tool>`; the longest configured server name wins, and the call must
still pair with an execution the SDK attributed to that same server, so a
misread name is denied as unpaired.

The Claude harness's in-process servers `agnes-delegation` and `agnes-wallet`
reach Copilot as custom tools (`app/chat/copilot_native_tools.py`) named
`agnes-delegation-delegate_to_agent`, `agnes-wallet-paid_fetch`,
`agnes-wallet-wallet_status`, `agnes-wallet-wallet_discover` and the Purchased
Access tools (`agnes-wallet-wallet_buy_access`, `agnes-wallet-wallet_access_*`
and the adapter tools such as `agnes-wallet-apify_call_actor`). Both server
names count as known servers, so each tool resolves to the same canonical
`mcp__agnes-delegation__…` or `mcp__agnes-wallet__…` name as on the Claude
harness and takes the same `ApprovalGate.check` decision: `delegate_to_agent`
asks for approval, and the wallet tools the Spending Mandate covers run without
a card. The handlers are the Claude harness's own (`_call_delegation_endpoint`,
`_paid_fetch`, `_wallet_discover`, `_access_tool_specs` in `app/chat/runner.py`),
so they call the same relay-routed endpoints under the session's own identity,
and every limit (depth-1, one delegation per turn, the caller binding, the
Spending Mandate) stays server-side. They are offered in every Copilot session
except action mode, as on the Claude harness. In a Channel Thread the tools are
present but the session's `channel_session` ticket reaches only the read
allowlist in `src/chat_channels/capabilities.py`, so the delegate and wallet
routes are refused on both harnesses. A handler runs
only for the root session's current, paired and approved call; a subagent's call
is denied.

The packaged core definitions are checked with
`python3 scripts/generate_copilot_core_tools.py --root . --output app/chat/copilot_core_tools.json --check`. Generation runs
during development or building, without importing the server inside a chat.
The check compares the filtered core definitions: unrelated changes to other
foundation tools do not invalidate the catalog, while changes to a core
definition still fail the check.

This path negotiates protocol `4`. Stored value `0` means that this contract
was selected and its exact initial sandbox references were published atomically
under the current owner and generation, but readiness is still unconfirmed.
It never authorizes a model request. Only the actual matching protocol-4
readiness report, confirmed under the current owner, generation and non-quiescing
executor references, makes the dedicated model ticket usable. Ordinary model
tickets cannot authorize a pending or confirmed fixed-policy executor. Ordinary
API and MCP tickets are released on the same ordered stdin stream before
preparation and question delivery; they are separate from the model ticket.

Native requests retain their adaptive format. After validating the original
body and current authority, the broker changes only the physical thinking mode
to disabled. It preserves messages, tool results, instructions, output limits,
temperature and effort. Unknown thinking directives, historical thinking blocks
and per-message output overrides are refused. Every paid dispatch retains the
owner, reference, Stop, pin, access and budget checks and records the actual
model and usage.

Changing an incompatible pin, flag or scope cannot switch that executor's
physical policy in place. Pending and confirmed protocol-4 references require
verified termination before replacement, including recovery and takeover.
Retirement commits an ownership- and reference-matched quiesce intent before
remote teardown and removes the captured immutable container identity.
Timeout or cancellation retains that intent, so neither a successor nor a late
readiness frame can revive the old executor while removal is uncertain.
Successful retirement continues in the same Topic with its saved history;
it does not require the user to create a new Topic. Cold segment renewal uses
the same ownership and exact-reference retirement fence.
Unconfirmed cleanup preserves the references and refuses another role. A
candidate that was never published can dispose only its own immutable container
identity. Ordinary legacy unknown references and confirmed protocol-2/3 behavior
retain their existing lifecycle.
Providers that own their executor and credentials use their existing
lifecycle rather than this native compatibility generation. Readiness
attestation fields are internal and are removed before client broadcast.

Fresh native installation keeps a returned handle owned until its conditional
reference write commits, including while waiting for the local protocol lock.
Cancellation waits for owned cleanup and any reference write to settle;
cleanup clears only references that installation wrote. Tracked tasks participate in
the existing shutdown drain. Durable Postgres ownership remains locked across
installation and cleanup, so a previous gateway cannot remove a candidate
already adopted by a successor. A released or expired owner row permits the
legacy lifecycle; a live owner still requires its exact gateway and generation.

The Docker sidecar returns an immutable `container_id` from the existing
sandbox `up` and `status` operations. Handles capture it, and handle cleanup
addresses `rm` by that immutable ID, with the expected sandbox name in the
body; the sidecar verifies name confinement and removes that ID. Older
sidecars reject the ID address instead of ignoring an unknown body field.
Reusing a conversation's container name therefore cannot make
an old handle remove its replacement. For every Docker harness, startup
requires `/sandboxes/probe` to report integer `container_identity_protocol: 1`;
a missing or incompatible capability refuses ChatManager before the first chat.
Missing identity never enables destructive name-based handle cleanup.

The ordinary upgrade helper builds the required sandbox, updates `apps-runner`
and probes this capability from the candidate application image before its
pre-migration and gateway adoption. A failed build or sidecar probe aborts
adoption; it does not select an arbitrary cached sandbox. The production compose
overlay pins application and sidecar to the same image repository and tag. A
sidecar image override must provide the same capability; update it before
adopting the gateway.

An older standard installed updater that receives the shared compose resolver
first installs the current upgrade driver and ends its tick before migration
or service adoption. The next allowed tick runs the preparation checks. The
serving release and applied markers stay unchanged during this handoff, and a
failed driver installation holds the upgrade.

For a source-less ordinary release, run the matching
`agnes-chat-sandbox-image.sh` from the image's host bundle; the [on-prem
instructions](on-prem-deployment.md#chat)
cover private-base credentials and an explicit private-base override. For a
source build, use
`docker build -t agnes-chat-sandbox:latest app/initial_workspace_default/docker-sandbox`.
Confirm the resulting contract with
`docker inspect -f '{{ index .Config.Labels "agnes.chat-sandbox.contract" }}' agnes-chat-sandbox:latest`;
After building, confirm the contract label reads `11`. Keep the matching
application, sidecar and sandbox release together.

### Per-user workspace size

Workspaces live on the Agnes host at
`${DATA_DIR}/users/<email>/workspace`. Under the docker provider the
workspace is bind-mounted — no size cap and no per-spawn upload. Under
kai-agent, per-user workspace FILES do not reach the engine: it materializes
the tarball served by `GET /api/kai/workspace`, which is built from the
instance workspace template plus the per-session overlays (rendered
Workspace Prompt, RBAC-filtered marketplace components, the agent
persona/memories when the session is bound to an agent, and the chat
profile's persona and skill when it has one) — never from the
user's on-host workspace tree.

## Saved questions during startup

Saved questions during startup are part of the selected Docker/Copilot engine,
not a separate rollout. They require Postgres, `copilot_conversations` and its
existing durable-turn, durable-agent-job and cancellation prerequisites. Other
engines retain their ordinary send path. A compatible Web client can save its
question before the runner is ready. The canonical user message and pending turn
commit together; the private acknowledgement means saved and queued, with the
same message and turn IDs used for execution. A legacy duplicate is saved
history and never creates new work.

The gateway performs a bounded startup scan to recover existing pending work,
even when the rollout is off. While admission is enabled or accepted work remains,
local wakes, inbound hints and a bounded two-second fallback poll drive dispatch.
The disabled, empty path stops polling. At most eight chat
bootstraps run concurrently. Scans page through at most 100 pending rows at a
time using the pending index, retain each page until its chat IDs have been
visited, then advance rather than retrying a blocked prefix. A sweep keeps a
fixed time boundary so new arrivals cannot prevent it wrapping fairly.
Hints contain no question or dispatch authority. Only the current durable
owner may claim pending turns, in sequence, after current actor, resource,
profile, plugin and execution-policy checks. Startup may be retried only
while the question is still pending and before its persisted start deadline.
Once reserved, a question is never returned to pending or automatically
replayed after an uncertain write.

An exact Stop that wins before the dispatch claim records verified
`not_submitted` and sends no user frame to the runner. Expired startup or
withdrawn access keeps the saved question and records a terminal outcome.
Pending and proven-not-submitted questions are excluded from restore seeds;
ledger-managed questions bypass legacy unanswered-question redelivery.
History remains visible to the person. Claim commits remain owned through
cancellation, and startup/dispatch tasks participate in the gateway drain.

When the rollout or one of its prerequisites is disabled live, new admissions
are refused and undispatched accepted questions settle with `admission_disabled`
without starting a runner. Their saved text, IDs and exact status/Stop receipts
remain available. A reserved or uncertain write is never returned to pending for
automatic replay. An already dispatched provider request may finish; subsequent
model attempts recheck the live controls. Use Stop when execution must be stopped
and wait for its confirmation.

After a gateway or VM restart, an eligible pending question can be claimed only
under a current durable owner and before its saved deadline. Expired or disabled
questions settle without submission. Work with an uncertain dispatch follows
verified retirement and interrupted-turn recovery; a restart never authorizes
blind replay. Persisted history, background bindings and delivery receipts survive
restart. A paused container may need replacement after a Docker daemon restart,
so an open conversation can require a fresh runner and restored context.

Deploy the pending-aware repository, gateway ingress, lifecycle and client
together before enabling the rollout. Before an older-schema rollback, drain or
settle accepted work and follow the [schema and receipt
procedure](migrations.md#copilot-upgrade-and-rollback); disabling a flag does not
remove the schema or retire its receipts.

## Durable turns

`features.chat_durable_turns` (default on since 2026-11-05, Postgres only, live) makes a web
chat turn a recorded thing instead of an in-memory one. See
[`feature-flags.md`](feature-flags.md).

- **Ownership.** `chat_owner` holds, per chat, the gateway that may run it, an
  ownership generation that only grows, a lease, and the quiesce flag. A
  gateway acquires ownership when it makes a session live; acquisition is
  refused while another gateway's lease is live (`503 chat_owned_elsewhere`),
  and every acquisition bumps the generation. The lease (`chat.durable_turn_lease_seconds`, default 120) is renewed on the
  reaper tick and by every dispatch; finished turn records are deleted after
  `chat.durable_turn_retention_days` (default 30) by an hourly sweep. A gateway whose renewal finds another
  generation is fenced: it stops its session locally and every later write of
  its is refused by the generation check.
- **Turns.** `chat_turns` has three independent groups per delivered user
  message. Execution (`reserved`, `delivered`, `ambiguous`, `ended`,
  `quiesced`) advances to `ended` only at that turn's own `done`, so an answer
  persisted before `done` leaves the turn `delivered`. The outcome
  (`completed`, `failed`, `interrupted`, `not_answered`) is set once, in the
  same transaction as its transcript row. Evidence (`unknown`, `unverified`,
  `verified`) only ever rises. Sequence numbers are reserved under the
  session's stdin lock immediately before the write, so they follow stdin
  order. Turns that belong to an agent job keep their own bookkeeping and get
  no row.
- **Recovery.** A new owner (or the same gateway when it shuts down) recovers
  turns that no longer have a live runner in three steps, holding and renewing
  ownership throughout. Quiesce: set `quiesce_generation` and
  `quiesce_sandbox_id`, which makes every gateway refuse dispatch. Stop: destroy
  exactly that sandbox by id and verify (the K1 teardown, so it also covers a
  session that was already paused and has no live handle). Recover: a separate
  transaction authorized for the new owner, matching the old generation and
  that sandbox, marks every non-ended turn `quiesced` with `verified` evidence,
  writes an `interrupted` outcome plus a transcript row only for turns that
  have no outcome, and clears the quiesce flag and the session's sandbox
  reference. The reference is kept until the stop is verified. When the stop
  cannot be verified the conversation answers `503 chat_turn_quiescing` and the
  next attach starts over from the persisted sandbox id.
- **Fencing.** Every turn write takes a shared lock on the ownership row and
  checks owner and generation under it; dispatch extends the lease under the
  exclusive lock, and recovery additionally needs a live lease. A renewal that
  keeps failing past the lease fences the session. A database failure while
  recording an outcome drops the write instead of falling back to an unfenced
  transcript append, and a crash respawn interrupts the unfinished turn
  through the same recovery instead of redelivering it. The session cleanup
  (reference clearing) runs before ownership is released.
- **kai-agent.** The provider cannot verify termination. It declares
  `isolates_turns_on_new_handle` (proven by a test that a fresh handle never
  yields frames of a message the previous handle started), and only then does
  recovery proceed after an unverified stop: turns are `quiesced` with
  `unverified` evidence and the next turn runs on a fresh handle.
- **Shutdown.** With the switch on, a deploy does not pause a session that has
  an unfinished turn. The quiesce flag is set first, then the runner is stopped
  and the sandbox verified gone, and only then is the turn closed with its
  partial output as the interrupted answer; nothing is replayed.
  Idle sessions and sessions parked with no unfinished turn keep today's pause.
  If the drain budget runs out first, the quiesce flag and the sandbox
  reference stay and the next owner finishes the recovery.
- **Stop.** `POST /api/chat/sessions/{chat_id}/turns/cancel` is a thin adapter
  onto the same verified-stop machinery as the agent-run cancel, not a second
  lifecycle. It records a stop request on each named turn (and flags the turn's
  chat `agent_runs` row in the same transaction), then signals the executing
  turn with its turn id through a signal-only path: one targeted cancel frame to the runner, no `cancelled` broadcast and no transcript row, so retries repeat nothing and the page keeps showing the answer as running until proof. The request is `requested` and stays so until the turn's
  evidence reaches `verified` after the request: its `done` with executor-end
  proof, a dispatch refused before the write, or a verified termination of its
  sandbox. Confirmation is its own write-once timestamp and never rewrites the
  outcome, so an answer persisted before `done` stays `completed` and the stop is
  confirmed later. A provider that cannot verify termination (kai-agent) never
  confirms from a teardown; only an engine-reported executor end does. The
  scheduled sweep re-signals an unconfirmed request three times with backoff and
  then escalates, only through the quiesce barrier: in one transaction it checks
  that the request is unresolved, that the target is the executing turn by
  execution state, that this gateway owns the chat (or acquires it when the lease
  lapsed), and that the session's sandbox is the one recorded when the turn was
  dispatched. A teardown that could not be verified leaves the session dead but protected from cleanup, and the next sweep resumes the same pending quiesce for that sandbox and turn without a browser reconnect; the session is removed under the same lock that ran the teardown. Turn-end harvesting is quiesced and outputs are harvested before the sandbox is destroyed, as for a session delete. The budget is bounded: an in-flight harvest gets the larger share, and if it still has not finished it is cancelled (its gate released) with a warning, so files it had not uploaded yet are lost by design rather than letting a slow harvest delay the teardown. Known limitation: after a stop is exhausted without proof that the sandbox stopped, the reaper does nothing to that session. It stays registered and protected with its sandbox, one warning is logged per session, and the sandbox remains until the user reconnects (the pending quiesce is processed first) or the gateway restarts; reclaiming it from the reaper needs a fenced sandbox-identity design and is tracked as a follow-up. After a verified teardown the handle is released without a second provider call. A request that nothing could act on for an hour reports `unconfirmed` too, and an explicit new Stop on a turn that is still executing starts a fresh bounded cycle. The sweep is bounded (six attempts that actually delivered a signal or escalation: three signals, then escalation attempts; a sweep that could not resolve the owner spends none), after which the request reports `unconfirmed` ("Stop not confirmed"), keeps the outcome and can still be confirmed by later verified evidence; an ended turn is never escalated into a sandbox that may be idle or reused. A pending quiesce for the same sandbox is adopted by whichever owner holds the chat now, after the target and sandbox are re-checked. Late `done` frames that name an already-ended turn upgrade its evidence by turn id; such a frame is always consumed, never counted as the executing turn's completion, and its write is retried a few times in the background. Any check failing leaves the request `requested` and destroys
  nothing, so a delayed escalation can never reach a later turn or a replacement
  sandbox. A queued target is never escalated; the runner drops it unstarted.
  Turns of the destroyed sandbox that were delivered behind the target end as
  `interrupted` (`stopped_with_previous`), turns never written to the runner as
  `not_answered`, and the target as `stopped` unless it already has an outcome.
- **Reading.** `GET /api/chat/sessions/{chat_id}/status?turn_ids=a,b` returns,
  next to the running indicator, every pending turn and the turns asked for,
  so a page can learn how a turn it showed ended.
- **Stop without durable turns.** A conversation durable turns do not track
  stops over its socket: `{type: "cancel"}` cancels whatever turn runs, and the
  server answers that socket with an unsequenced `cancel_result` frame naming
  `ChatManager.cancel`'s outcome (`delivered`, `published`, `no_runner`, …).
  Both web Stops pass `running_only`: a session whose runner owes no `done`
  answers `not_running` and gets no `cancelled` frame or transcript row.
  When the socket is not open, or neither `cancel_result` nor the turn's end
  arrives within five seconds, the page posts `turns/cancel` with an empty
  `turn_ids`, which sends the same untargeted cancel from the server and reports
  its `signal`. The page always shows the result: "Stop sent", "Nothing is
  running to stop" or "Stop not confirmed".

## Known limitations (v1)

- No cloud↔local workspace sync. A user with local Claude Code and
  cloud chat has two independent workspaces.
- Slack: DM only. Channel `@agnes` mentions land in a follow-up PR.
- Multi-worker / multi-replica topologies require the redis coordination
  backend (see § Host requirements); without it chat refuses to start on
  `UVICORN_WORKERS > 1`.
- **Bundled workspace ships no sub-agents.** `app/initial_workspace_default/.claude/agents/` is empty. Sub-agent dispatch (Task tool) requires the operator to install marketplace plugins that ship `agnes-*.md` agent definitions; without them the chat agent will answer directly without sub-agent delegation. The E2E test `tests/e2e/test_sub_agent_dispatch.py::F.9` auto-skips when no agents are present in the workspace.
- **Startup gates refuse chat with a clear log line on any missing prerequisite.** `ANTHROPIC_API_KEY` (unless chat needs no Claude, see *Chat with no Claude provider*) + `JWT_SECRET_KEY` always; `KAI_HOST_JWT_SECRET` + a well-formed `chat.kai_agent_url` under `provider: kai-agent`; a non-loopback rails URL + a reachable sidecar with the sandbox image present under `provider: docker`.
- **A "Continue on web" click that lands on another replica loses the pending approval.** `attach()` resolves a session owned by a different gateway through a claim-then-respawn takeover, and a fresh runner has no memory of the suspended tool call — the old sandbox's gate dies with it. The user sees the turn restart rather than the card. Single-replica deployments are unaffected; on a multi-replica one, answer from a browser attached to the owning gateway (or just re-ask).
- **Slash-command sessions get no approval nudge of their own.** `EphemeralCommandSink` posts to a `response_url` and carries no `chat_id`/`web_base` to build a deep link from, so it stays silent on `approval_request`. In practice those sessions also carry a `SlackSinkBridge`, which does post the nudge.
- **The approval gate sees every tool call, under the `docker` provider only.** One catch-all PreToolUse matcher routes each call through `app/chat/runner.py::_BUILTIN_GATES`. `Bash` goes to the workspace file hook, unchanged. MCP tools follow the `readOnlyHint` annotation each tool declares, but the rule the runner evaluates at tool time is a name allowlist copied from those annotations and pinned to them by a test (`app/chat/runner.py::_READ_ONLY_AGNES_MCP_TOOLS` for the stdio `agnes` server, `_READ_ONLY_FOUNDATION_MCP_TOOLS` for the HTTP `agnes-foundation` server) — the runner cannot read annotations from a server it does not import. A listed tool runs unasked; anything else — including a tool the allowlist does not know (a per-caller passthrough tool, or one from a workspace-configured MCP server) — takes the approve/deny round-trip. The workspace file hook runs first for MCP calls too, so an operator `deny` is enforced rather than downgraded to a card; its `allow` is not a decision (the bundled hook has no opinion on any non-Bash tool). `ExitPlanMode` always asks and never consults the file hook. The rest of the CLI's builtins (`Read`/`Write`/`Edit`/`WebFetch`/…) are classified UNGATED and still run unasked: the bundled workspace hook has no opinion on any non-Bash tool, so no policy is lost as shipped, and an operator override that adds `ask` rules for them would still find them inert in cloud chat — a deliberate scope choice (gating every `Read`/`Write` through a per-call file-hook subprocess adds real latency). A builtin the table does not classify at all asks rather than runs. The `kai-agent` provider does not use this gate at all — the engine raises its own `tool-approval-request` events, which land on the same web card.
- **A Bash `ask` on the `kai-agent` provider has not been exercised end to end.** The bundled hook's `ask` makes the engine's Claude Code send its host a permission request for the `Bash` call, carrying the hook's reason (measured against the engine's CLI version and flags). What the engine does with that request — raise a `tool-approval-request`, which lands on the web card, answer it itself, or fail the call — is the engine's behaviour and has not been observed from Agnes. A `deny` needs no such round-trip and is refused by the CLI on its own.
- **The gate is fail-closed only where it is armed.** On the no-timeout SDK path (a `HookMatcher` that takes no `timeout`) the catch-all matcher stays registered with the gate disabled, so ask-flagged commands, mutating MCP tools and plan exits are DENIED rather than run unasked, and an internal error inside the gate denies too — except for a call the table says nobody was going to be asked about, which still runs (a broken gate must not take `Read` down with it). `EnterPlanMode` is refused on this path, so the agent is never trapped in a plan mode whose exit is denied. But on an SDK with no PreToolUse hook support at all (`ClaudeAgentOptions` without `hooks`, or no `HookMatcher`) there is nothing to register: the gate logs loudly and **everything runs unasked**, plan exits included. The sandbox image's SDK is outside the wheel's pin, so treat that log line as an operational alarm.
- **The gate covers tool calls, not every route to the same mutation.** The CLI mutations that mirror gated MCP tools are `ask`-flagged in the bundled workspace hook (`agnes admin grant|group|user`, `agnes app create|link|deploy|stop|delete|draft …|git-credential|set-description`), so they raise the same card through Bash. Two gaps remain by construction: the agent can reach the in-sandbox relay directly with `curl` and its scoped ticket, bypassing the CLI and its hook entirely; and the hook is a file inside the workspace the agent can rewrite. Both are the same defense-in-depth caveat `SECURITY.md` already states — the enforcing boundary is the sandbox and the server's own RBAC, never the hook.
- **`audit_log.user_id` for chat rows holds the user email, not the user UUID.** Joining `audit_log` to `users` for chat events requires `audit_log.user_id = users.email` for `action LIKE 'chat.%'` and the usual `audit_log.user_id = users.id` for everything else. Documented in `app/chat/audit.py::write_audit`.
- **`_real_agent_loop` enforces a turn-level wall-clock cap, not per-tool.** `claude-agent-sdk` 0.2.x doesn't expose per-tool dispatch hooks; the runner enforces `tool_calls_per_turn_budget` and a turn-level timeout instead of per-tool granularity. Revisit when the SDK ships per-tool hooks.
- **No runtime failover between providers.** The provider is a restart-scoped
  configuration choice, not a hot standby: if the configured provider's
  backing (the engine sidecar, or the Docker daemon/sidecar) is down, chat
  returns 503 until it recovers.

### Bundled native runtime releases

For an existing instance, follow the [manual native runtime migration
runbook](native-runtime-migration.md), including complete workspace transfer,
shared host capacity, backup verification and managed boot reconciliation.

The manually dispatched **Native runtime release variant** workflow takes a
published application digest and its full revision. It builds the sandbox from
that image's own context and publishes a separate `native-runtime-<run>-<attempt>`
application variant containing the sandbox archive and checksum manifest. It
never moves `stable`, `rapid`, `daily` or another release channel.

Use manual upgrades for this opt-in deployment: older automatic upgraders do not
refresh the bundle helper or enforce its refusal status. Pin the variant by
digest and set the existing `chat.docker_image` to the
`sandbox_tag` from `deployment-release.json`. For the managed Terraform module,
set its existing `image_tag` to the manifest's `managed_image_tag`, which is
`native-runtime-<run>-<attempt>@sha256:<digest>`. The existing repository-plus-colon
construction then produces the valid immutable Docker reference
`repository:tag@sha256:<digest>`; do not place a bare digest or full repository
reference in that field. An explicitly requested sandbox tag must match the
manifest or the helper refuses it. The host image helper verifies the
archive, application revision, sandbox configuration and filesystem layers before
loading it. A corrupted bundle fails deployment; it never falls back to rebuilding
from dependency ranges. An ordinary image with no bundle retains the existing
build behavior. The same helper works on-premises with Docker and Python, without
any cloud service; copy its adjacent Python helper when installing host scripts.

The bundle adds the compressed sandbox archive to the application image, so allow
additional registry transfer and host disk space. SDK import checks in the build
are not a workload or migration rehearsal. Deploy the same digest through those
checks before changing an instance's provider, and retain that compatible image
when handing conversations back to the previous provider.

### Conversation preparation and background work

The selected Docker/Copilot lightweight policy covers genuinely fresh ordinary
chats and main agent conversations, alongside topics. Existing adaptive sessions
are not converted into a fixed role. Ownership, privacy, model-pin,
audience, profile and durable-turn checks still apply on every turn.
A conversation on this policy leaves it when it gets one fixed model or the
tiers stop being Claude models: its agent is given a pinned model,
`chat.copilot.conversation.model` names a
[named provider's model](#llm-provider-a-named-providers-model-copilot-engine),
or the automatic model tiers are set to named providers' models. Its executor
is then retired and replaced before the next turn, and the conversation
continues on that model or those tiers.

Eligible selected Copilot conversations can create one owned empty
conversation on deliberate opening and prepare its Docker executor
before Send. Preparation is tracked and deduplicated, admits no model turn
and never delays saving a question. Agent and personal-memory choices stay
editable until Send; changing them or leaving cleans up unused empty work.
A failed executor preparation retains the owned conversation for normal Send.
Preparation also starts routed and pinned-model conversations and own
conversations whose sandbox is gone, so `prepare` is useful without a
WebSocket. Home's ask bar uses that: the first keystroke creates and prepares
one conversation, Send opens `/chat?session=<id>` and sends the question into
it, and leaving Home or 50 seconds without Send releases it. The Ask palette
does the same from the moment it opens. An unused preparation that no socket
attached to follows `chat.on_detach` after `min(60 s, idle_grace_seconds)`:
it is paused, or killed under `on_detach: kill`.
The browser also establishes its governed WebSocket before Send and adopts
that exact connection on the first question. Until then, its frames stay
hidden and only heartbeat traffic is sent. A failed handshake uses a fresh
ticket on Send. Unused preparation expires after 50 seconds, closing the
socket before releasing the empty conversation; agent or memory changes
invalidate the candidate immediately, including a late creation response.
Verified retirement remains mandatory before replacing a fixed executor.
Conversation preparation and ordinary runner startup use a thin pulsing
outline on the message field, without a banner, glow, prefix slot or layout
shift. Only typed startup progress moves into the outline; reconnect notices,
errors and actionable messages remain visible. The preparation request clears
on Send, release or settlement; a `202` response is not evidence that the native
executor has finished preparing. Reduced motion uses a static outline, hidden
tabs pause its pulse, and preparation does not disable the composer.

The selected Copilot background-work path requires Postgres durable turns
and durable agent jobs. A confirmed fixed conversation, or a routed one (an
agent with a pinned model, a chosen model or automatic tiers), can
admit one same-profile background run per initiating turn, with at most one
nonterminal run per conversation and no child recursion. The native
`agnes_background_run` and `agnes_background_update` tools accept only a
task instruction. Their invocation and captured turn identities are added
outside model arguments; the internal `/api/broker/copilot-background`
route derives the actor, profile, parent, destination and authority from
the current main-scoped ticket and stored rows.

Both kinds of parent pass the same identity check
(`background_parent_allowed`): a web conversation of the person who owns
both the conversation and its agent, who runs the initiating turn, may use
chat and may read the conversation. A fixed conversation adds its fast-only
conditions on top. Shared chats (channel threads), delegated
chats, authoring-profile and artifact-companion conversations, and agents
the person does not own have no background runs: the worker is a fresh
durable job that runs as the person and the agent, so it would lose a
delegation chain's depth and budget, a profile's or companion's binding, or
post the person's results to people with other access. The worker refuses
every step that needs approval, as before, and the agent is told to do such
steps in the conversation.

The worker uses the existing durable agent-job queue and a fixed model at high
reasoning effort before API automatic-light or tools-runtime dispatch. The
model is the agent's pinned model when it has one (which must be a Claude
model), otherwise the live `chat.copilot.background_run_model` (default
`claude-opus-5-5`), chosen at admission and kept for the run. A PG-only
lineage receipt preserves admission deduplication after terminal cleanup,
retains retry-session identities for cost floors and binds result delivery.
Permanent chat or account deletion scrubs identifying bindings and update
text in the deletion transaction. A non-executable anonymous tombstone preserves
deduplication and child classification without retaining the deleted text.
Authority-bearing operations reload the binding under the same privacy/root
locks, so a stale result cannot post after deletion. Missing or deleted parents
refuse dispatch and later model calls instead of letting a retained child fall
back to an ordinary worker. Retained spend totals are not rewritten, and results
have no replacement destination.
The live `chat.copilot.background_run_budget_usd` default is USD 1.00;
smaller admitted, profile, remaining root and instance limits win. A later
increase cannot enlarge an admitted run. The deadline is the live
`chat.copilot.background_run_time_limit_seconds` (default 600, 60 to 3600)
or the stricter existing job limit, fixed at admission. These are observed-spend
limits, not advance invoice reservations; delayed or incomplete usage
retains its uncertainty. Physical calls carry their validated job ID.

Root conversation locks precede child runner/job claims. Parent Stop
durably selects its original child before signalling cancellation, and
confirmation waits for verified child teardown. Normal foreground
completion leaves the worker running. Direct run Stop keeps the original
run identity and cannot select a newer foreground turn.

Task updates persist before wake-up. Queued updates join the dispatch
snapshot; active updates use the existing runtime transport under a
separate bound-job authority check. The public human-turn gate is not
relaxed. Delivery attempts are claimed before writing; uncertain writes
are not blindly replayed. Requested, delivered, rejected and unconfirmed
states remain readable after reload. Delivery confirms receipt, not that
the model applied the instruction.

The terminal outbox uses one stable canonical-result key and the original
private ordinary/main/topic destination. This bound append does not grant
public posting permission. Closed or ineligible destinations are not
redirected. Result posts carry no duplicate token accounting and can merge
into the transcript during another active answer without changing its
Stop target. Run details retain update receipts after canonical delivery;
unscheduled runs have no Run again action. Disabling the rollout or an execution
prerequisite defers an otherwise valid result delivery and refunds its delivery
attempt; re-enabling resumes the same canonical append without rerunning model
work. Deleted, revoked or otherwise invalid destinations are permanent refusals.
Existing legacy scheduled-result jobs have a bounded drain path, but new
scheduled-result publication is not part of this rollout.

After terminal commit, an eligible background job immediately enqueues the
existing delivery worker with a per-job active idempotency key. The minute
sweep still recovers missed wakeups. After the canonical append commits,
the worker rechecks the active owner and current audience and publishes a
content-free `background_result_ready` notice on the owner's existing
status stream. The browser reconciles only the currently open conversation
and invalidates its run cards. During an answer this uses the canonical-post
merge, preserving the active answer and Stop target. A missed notice falls
back to existing history/run polling; it never creates a model turn.

Fast model admission emits numeric `chat_timing_v1` records with
`kind="copilot_broker"`: ticket verification, route/body, budget, credential,
planned authority and physical authority phases. These contain identifiers
and bounded monotonic durations, without prompts, bodies, headers or tokens.
Use them with end-to-end Send/DOM timing; they do not measure user-visible
meaningfulness or establish first-response latency on their own.

Fixed conversations also emit gateway `copilot_pending_dispatch` and
`copilot_delivery` records for queued dispatch, locks, current authority,
context preparation and stdin delivery. Their native `copilot_turn` records
cover session options, conditional revalidation, SDK Send and request-handler
entry. Collect the latter from the exact owned executor's stderr alongside
gateway logs, joining by chat and turn identifiers. Native tracking retains
at most 32 turns and 32 stage points. Request-handler counters count entries,
including token-count requests, rather than paid model calls; reconcile usage
through the physical ledger. Missing boundaries remain unknown.

Protocol 4 runtime confirmation also emits `copilot_runner_ready` records
for protocol-lock waits, database confirmation, full ticket publication,
policy reload and executor preparation writes. Each confirmation retains at
most 32 numeric stage points and emits at most two snapshots, without request
content or credentials. These records distinguish work inside confirmation
from time spent waiting to receive the readiness frame. They preserve the
existing startup and authority ordering; a preparation block finishing does
not by itself prove that an executor was prepared.

### Applying the Copilot schema

The schema applies when the application is upgraded, even with
`copilot_conversations` and all prerequisites off. Revisions
`0497_chat_early_admission` and `0498_copilot_background_runs` validate existing
rows and build indexes under write-blocking table locks; admission constraint
validation can also block reads. Their statements use a five-second lock timeout
and a 120-second statement timeout. These bounds do not make the upgrade
zero-downtime. The published `0499_copilot_gateway_foreground` schema remains for
historical references despite removal of the active executor, and
`0500_llm_call_intents` creates an empty table without a historical backfill.

Before upgrading any affected instance, drain active chat work, back up Postgres
and apply the exact candidate migrations to a restored copy. Record elapsed time
and final revision, and schedule a maintenance window for larger instances. The
normal pre-migration guard uses the actual instance database before switching the
serving image; it is not a disposable-database dry run. A timeout requires
investigation and a planned retry, rather than removing constraints or indexes.
Use the [schema-aware rollback procedure](migrations.md#copilot-upgrade-and-rollback);
flag-off and a tag change do not reverse DDL.
