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
- Editing or deleting schedules from chat remains out of scope.

## Amendment (2026-10-29): a card in the chat, rendered by the browser

The rejection above concerned the chat tool-approval channel, which sandbox credentials can drive. A confirmation card in the web chat is allowed as long as it does not use that channel:

- The card is rendered by the browser SPA, not through `app/chat/tool_approvals.py`; `agent_schedule_propose` stays auto-allowed and no approval request is created.
- From the tool result the card takes only the proposal id. Its content (agent, name, cadence, prompt, next runs, expiry, status) is read from `GET /api/v1/schedule-proposals/{id}`, which is owner-only and refuses chat-session credentials. Nothing the agent wrote in tool arguments or in its reply is shown as the terms.
- Its buttons call the unchanged `POST /api/v1/schedule-proposals/{id}/confirm` and `/decline`, which still require an interactive browser session and refuse every credential that carries a chat session, every PAT and every MCP connector token.

The path from a proposal to a schedule is therefore still only the owner's browser click. The card is gated by the rollout switch `agent_schedule_chat_card`; with it off the agent gives the link as in the decision.
