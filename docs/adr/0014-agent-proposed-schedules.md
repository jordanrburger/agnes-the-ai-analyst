# ADR 0014: An agent may propose a schedule; only the owner's browser confirmation creates it

Status: accepted (2026-10-19, product owner decision on issue #4916)

## Context

An agent schedule is a standing grant of unattended runs on the owner's authority (`app/api/agent_schedules.py`). The owner CRUD routes refuse every non-interactive credential, so an agent could never schedule itself. Owners asked for the natural flow in a chat: "warn me every working day at 9:00".

An in-chat approval card was rejected as the confirmation. Credentials inside a sandbox can drive the session's approval endpoint, and a card delivered across gateways bypasses per-request checks, so a card click is not proof that a person pressed a button on the server.

## Decision

1. The agent calls `agent_schedule_propose`. It writes an inert row in `agent_schedule_proposals` and returns a link. The agent gives the owner the link and says the schedule exists only after the owner presses Create.
2. The propose route is admitted only for the agent's own owner in a live human turn on the web surface (an open turn whose message is the owner's own; not a scheduled, triggered, API, delegated or channel run). An MCP connector token without a chat session is refused. The agent must be ready, not paused and not a default agent.
3. Confirm and decline are browser-only: they require an interactive session and refuse any credential that carries a chat session, every PAT and every MCP connector token. They are not exposed as a CLI command or an MCP tool.
4. The proposal freezes the exact terms, including the resolved time zone (explicit argument, else the owner's, else the instance default). Confirming creates the schedule from those frozen terms in one transaction under the same per-agent lock the owner create path uses, so the 20-schedule cap holds across both. A proposal expires after 24 hours (evaluated on read), at most 5 are pending per agent and owner, and confirming twice returns the same schedule.
5. Audit records the schedule creation as the agent's action confirmed by the owner (`agent_schedules.create`, `client_kind` `agent`, `created_via` `agent_proposal`, `confirmed_by_user_id`); proposing and declining have their own actions.

## Consequences

- The invariant "an agent can never grant itself unattended runs" holds: the only path from a proposal to a schedule is the owner's browser click.
- Slack and Teams chats cannot propose in this version.
- Editing or deleting schedules from chat was out of scope in the original decision; the 2026-10-29 amendment below adds it.

## Amendment (2026-10-29): a card in the chat, rendered by the browser

The rejection above concerned the chat tool-approval channel, which sandbox credentials can drive. A confirmation card in the web chat is allowed as long as it does not use that channel:

- The card is rendered by the browser SPA, not through `app/chat/tool_approvals.py`; `agent_schedule_propose` stays auto-allowed and no approval request is created.
- From the tool result the card takes only the proposal id. Its content (agent, name, cadence, prompt, next runs, expiry, status) is read from `GET /api/v1/schedule-proposals/{id}`, which is owner-only and refuses chat-session credentials. Nothing the agent wrote in tool arguments or in its reply is shown as the terms.
- Its buttons call the unchanged `POST /api/v1/schedule-proposals/{id}/confirm` and `/decline`, which still require an interactive browser session and refuse every credential that carries a chat session, every PAT and every MCP connector token.

The path from a proposal to a schedule is therefore still only the owner's browser click. The card is gated by the rollout switch `autonomous_agent`; with it off the agent gives the link as in the decision.

## Amendment (2026-10-29): proposals can change and remove schedules

The owner can ask the agent in plain words to change, pause, resume or delete one of its schedules. The invariant is unchanged: the agent never changes a schedule; only the owner's interactive browser click on a proposal whose terms the server froze does, and confirm and decline still refuse chat-session credentials, PATs and MCP connector tokens.

- A proposal carries an `action` (`create`, `update`, `pause`, `resume`, `delete`), an explicit `target_schedule_id`, the schedule's `config_revision` at proposal time and a display-only `before` snapshot. The action is never reinterpreted at confirm: a `create` whose name already exists is refused at propose with `schedule_name_exists`, and the agent re-proposes an `update` of the schedule it names by id.
- The agent reads its own schedules and recent proposals through `agent_schedule_list` (`GET /api/v1/agent-schedule-proposals/schedules`), admitted exactly like propose (owner, live human web turn). It is read-only.
- Confirm applies the action in one transaction: it locks the proposal and the target schedule row, compares the revision and answers `409 schedule_changed` on a mismatch or a missing target, then mutates, bumps `config_revision` and marks the proposal `applied`. The browser CRUD routes use the same locking, name-uniqueness, cap and revision code. The scheduler's claim also requires the schedule to be enabled and unchanged since it was read, so a pause or edit cannot lose a race with a dispatch.
- A newer proposal for the same schedule supersedes older pending ones; confirming twice returns the recorded outcome.
- Everything but `create`, and the list route, require `autonomous_agent` at propose and at confirm; with the switch off an outstanding non-create proposal cannot be confirmed. `pause`, `delete` and the list are admitted for a paused agent so the owner can clean up; `create`, `update` and `resume` need a ready, not-paused agent.
- Delete stops future scheduling; queued and running runs continue and run history stays.
- Audit: the applied action is recorded as `agent_schedules.create`, `agent_schedules.update` (update, pause, resume) or `agent_schedules.delete` with `created_via` `agent_proposal` and `confirmed_by_user_id`.


## Amendment (2026-11-16, draft for sign-off): "Everything" lets schedules from chat apply at once

Status: proposed (TEAG-2106; needs the product owner's and the security reviewer's sign-off).

Since `agent_chat_setup`, an agent changes its own schedules through `agent_settings_update` (and `my_settings_update`, `my_schedule_set`) in the owner's live turn, and those changes applied at once with an Undo. That broke the invariant above. With the approval level deciding, the invariant becomes:

> An agent never grants itself unattended runs, unless the person chose "Everything" for that agent.

- The owner's approval level for the agent (`approval_level.effective_level`; with `approval_levels` off, everyone counts as "Everything except critical") decides. At "Always ask" and "Everything except critical", adding a schedule, changing its cadence or prompt, or turning it on is a critical settings change: it becomes a proposal. At "Everything" it applies at once with Undo, like every other change the person asks for in their live turn. Removing or turning off a schedule narrows and is never critical.
- A settings-change proposal that touches schedules is confirmed, and an applied one undone, only from the owner's interactive browser session: a personal token, the CLI login token, an MCP connector token and every chat-session credential get `403 schedule_needs_browser`, as decision 3 requires for schedule proposals.
- A scheduled, triggered, delegated or API run still only proposes, at every level.
- `agent_schedule_propose` and its browser-only confirm are unchanged.

Consequence: a person who chose "Everything" accepts that an agent may set up its own routines in their live chat, and sees each one with an Undo.

## Amendment (2026-11-27): the default agent may take a schedule from its chat

Status: accepted (TEAG-3001, product owner decision 2026-11-27).

Decision 2 refused a default agent without a reason of its own. The invariant does not depend on it: a default agent's schedule is still created only by the owner's browser click (or, at "Everything", applied in their live turn with Undo), exactly as for a named agent. What the refusal really prevented was a schedule nobody sees run: the default agent has no main conversation, so its scheduled runs landed nowhere in the chat.

- A schedule of a default agent remembers its home chat (`agent_schedules.home_session_id`), the owner's own web chat it was set up or last changed from: a confirmed proposal (the proposal's chat), `PUT /api/v1/own-schedules/{name}`, `PATCH /api/v1/own-settings` and an applied settings change or its undo (the change's chat). A change confirmed from an unattended run's session, or from a chat of another agent or person, never moves the home. In a full schedules list only new or changed schedules move.
- Each run records the home it was dispatched to (`agent_runs.home_session_id`), so its card stays in that chat after the schedule is edited, moved or deleted, and the chat lists its runs by that column.
- A schedule with no usable home when a run is dispatched (never set up from a chat, restored by an undo, or its chat permanently deleted) gets a new web chat named after it, opened by one assistant line saying its runs show up there. Permanently deleting a chat clears it as a home on schedules and runs, so the run-conversation lookup never answers a deleted chat.
- The refusal stays where that chat cannot show the runs: `default_agent` is still answered when chat background runs are unavailable (another engine than Copilot, or the DuckDB app-state backend).
- A scheduled run of the default agent no longer creates a main conversation for it.

## Amendment (2026-11-27): a routine the owner asks for in their live turn applies at once, with Undo

Status: accepted (TEAG-3027, product owner decision 2026-11-27).

When the owner asks in their own live web chat turn for a routine of the agent of that chat, or to change, pause, resume or delete one, the change applies at once and the chat shows it with Undo, at the approval levels "Everything" and "Everything except critical" (with `approval_levels` off everyone counts as "Everything except critical"). At "Always ask" it stays a proposal the owner confirms in the browser. The invariant becomes:

> An agent never grants itself unattended runs outside its owner's own live web chat turn, and in that turn only at a level that lets it act without asking; each such change is shown at once with an Undo that only the owner's browser can press.

- The path is the proposal path, not the settings full list. `agent_schedule_propose` stays the model's only way to the routines of the agent of its chat: targeted, by `schedule_id`, revision-checked. `agent_settings_update`'s `schedules` keeps its earlier behaviour and is for other agents and agents just created; a full replace-by-name list for the agent's own routines turned renames, stale lists and name swaps into lost routines.
- `POST /api/v1/agent-schedule-proposals` admits the request exactly as before (the owner, an open live human turn on the web surface). When the owner's level for the agent is "Everything" or "Everything except critical" and the `autonomous_agent` switch is on (it gates the card that shows the Undo), it records the proposal and applies it in one transaction with the same code as confirm: per-agent lock, 20-schedule cap, name uniqueness, revision check, resume re-anchoring and the schedule's own time zone. The proposal is `applied` with `applied_in_turn`, and the revision the change produced is kept on it. A refused apply records nothing. At "Always ask", or with the switch off, it stays a `pending` proposal.
- Undo (`POST /api/v1/schedule-proposals/{id}/undo`) is browser-only with the same credential rules as confirm. It applies the inverse in one transaction and first checks that the schedule is still at the revision the change left (`409 schedule_changed` otherwise): a created schedule is deleted, a change gets its earlier terms back, a pause is resumed and a resume paused. A deleted schedule is created again from the terms, response format and home chat it had, as a new row with a new id. A fresh id is the safe choice: an older pending proposal or anything else that still names the old id finds no schedule and is refused, instead of matching a reused id whose revision restarts at 1. The run history stays with the old id. The proposal becomes `undone`; undoing twice returns the recorded outcome. Undo works for any change applied from a proposal, confirmed or applied at once.
- Unattended runs (scheduled, triggered, delegated, API, Slack, Teams) are refused with `human_turn_required` as before, at every level.
- A default agent's routine applied at once remembers its home chat like a confirmed one (TEAG-3001); an undone delete brings its home back.
- Audit: the applied change is recorded as `agent_schedules.create|update|delete` with `created_via: agent_proposal` and `applied_by: live_turn`; the undo as `agent_schedule_proposals.undo`.

Security trade-off: a prompt injection that reaches the owner's live turn (a document, a web page or a tool result the agent reads in that turn) can now create or change a routine without a click. Mitigations: the change is visible at once in the chat under the agent's reply with Undo; a routine runs only on the owner's own access and the agent's scope; every routine is listed in the agent panel, where the owner can pause or delete it (TEAG-3028); and an owner who wants a click for every routine chooses "Always ask".
