# Agent-less sessions through the `/api/v1/sessions/{id}` routes

**Date:** 2026-09-15 (revision 2, after external review)

**Status:** design; revision 2 folds in the GPT-6 Astra review (8 findings,
all accepted, see "Review log")

**Consumers:** `agnes chat --session <id>` (REPL and `--jsonl`), the desktop
client, any v1 API caller that resumes a conversation it created elsewhere.

## Problem

`require_session_principal` (`app/api/agent_sessions.py:188-190`) answers
`404 session_not_found` whenever `session.agent_id is None`, before any
ownership check runs. Such sessions exist: Slack DMs (`services/slack_bot/
commands.py:226-230`, `events.py:355-359, 685-691`), Slack threads without a
channel binding, `run_one_shot` callers without an agent
(`app/chat/headless.py:180-197`, which creates `Surface.API` sessions), web
rows created before `_resolve_agent_id` landed (2026-08-18), and
**co-sessions** (`app/chat/persistence.py:850` inserts them without
`agent_id`). The web itself no longer creates agent-less solo sessions:
`POST /api/chat/sessions` resolves a missing slug to the owner's default
agent row (`app/api/chat.py:152-193`). The CLI lists them
(`agnes chat sessions` shows `agent_id: null`) and cannot resume them.

## Decision

Accept a **solo** agent-less session on every `/api/v1/sessions/{id}*`
route when the caller is the session's creator. Co-sessions stay out
(404, unchanged). Nothing else changes: no default agent is substituted, no
persona or memories are materialized, the runtime keeps running exactly as
the web/Slack surface ran it.

### Auth (`require_session_principal`)

Order of checks, replacing lines 185-206:

1. restricted principal (`PRINCIPAL_TYPES`) → `404 session_not_found` (unchanged)
2. session missing → `404 session_not_found`
3. `session.agent_id is None`:
   - `session.is_co_session` → `404 session_not_found` (co-sessions are a
     separate authority model — the broker mints a participant-intersection
     JWT, `app/api/broker.py:398` — and are not in scope)
   - agent PAT present (`agent_id_from_request` not None) → `404
     session_not_found` (an agent credential must never drive a session
     outside its binding; `/api/v1/sessions/` is in
     `_AGENT_PAT_ALLOWED_PREFIXES`)
   - `session.user_email != user["email"]` → `404 session_not_found`
   - else `principal.agent = None`
4. `session.agent_id` set: unchanged (agent lookup, PAT match, owner-or-
   creator)
5. `can_access(CHAT)` re-check → `403 chat_access_denied` (unchanged)

`SessionRuntimePrincipal.agent` becomes `Optional[dict]`.

Status semantics, stated precisely: a missing session and a session the
caller may not drive return the same `404 session_not_found`, so existence
never leaks. An authorized caller can still receive `403` (CHAT grant
revoked) or `409` (memory write on an agent-less session), and an invalid
or revoked credential fails upstream with `401` regardless of the id.

### Authority: what this changes and what it does not

A turn on an agent-less session runs under a plain owner-identity JWT with
`scope="chat"` (`app/api/broker.py:433-437`); `pat_resolver` stamps that
credential `surface="stack"` (`app/auth/pat_resolver.py:448`), so the
admin table-read bypass is constrained while ordinary admin/resource
checks can still short-circuit for an admin owner. This is the runtime's
existing behavior for these sessions on the web, Slack and headless
surfaces; the change neither narrows nor widens it.

Reach for a credential: both `surface="all"` and `surface="stack"` user
PATs already pass `get_current_user` and this dependency, and a user PAT
with CHAT access can already drive an agent-less session today by minting
an owner WS ticket (`app/api/chat.py:593`) and sending `user_msg` over the
WebSocket (`app/api/chat.py:764`). The v1 routes add an SSE entry point to
sessions a stolen PAT could already drive; they confer no execution
authority the complete server surface does not already grant.

### Routes

| Route | Change |
|---|---|
| `POST /sessions/{id}/messages`, `/cancel`, `GET /sessions/{id}`, `GET …/artifacts*` | none: they never read `principal.agent` |
| `DELETE /sessions/{id}` | see "Harvest on delete" |
| `POST /sessions/{id}/memories` (`app/api/agent_memory.py`) | keep the calling-session mismatch check first (`:128`) with its audit `agent_id` made nullable; then, if `principal.agent is None`, `raise HTTPException(409, detail={"code": "no_agent", "hint": "this conversation runs without an agent profile; memories need one"})` before any `principal.agent[...]` dereference. New audit writes go through `log_safe` |

### Harvest on delete

`_harvest_before_kill` (`app/api/agent_sessions.py:401-428`) today reads
`agent["id"]` and `agent["owner_user_id"]`, uses `live.handle` directly and
applies full per-call caps. That is already inconsistent with the turn-end
harvest (`app/chat/manager.py:2779-2844`), which attributes artifacts to the
session's creator (`live.user_email`), adapts engine-backed handles
(`:2846-2889`) and subtracts what was already harvested
(`chat_session_budget`, `:2824-2829`).

Change: `DELETE` delegates to one shared manager helper
(`ChatManager.harvest_session_now(session_id) -> HarvestSummary`, extracted
from `_harvest_turn_artifacts` so both paths run the same code), awaited
before `kill()`. Owner attribution comes from the **session**:
`users_repo().get_by_email(session.user_email)`; if that lookup fails, the
harvest is skipped and logged, never attributed to the deleting actor.
`agent_id` is `session.agent_id` (nullable). The deleting principal remains
the audit actor. This fixes the existing agent-bound inconsistency (Alice
owns the agent, Bob created the session, Alice deletes it: files belonged to
Bob at turn end and must stay Bob's) as well as the new agent-less case.

### Audit

No new action. `agent.session.message`, `.cancel`, `.delete` gain
`params["agent_id"] = principal.session.agent_id` (nullable), `.message`
keeps `chars`. Audit-write failure tolerance is unchanged (`log_safe`).

### Approvals on such sessions (deferred to the approvals spec, stated here)

Attended-ness is derived from attached sinks (`app/chat/manager.py:546-556`)
and `StreamingSink` advertises no approval support, so over the v1 SSE
route today:

- an agent-less session whose stored surface is `API` (headless origin)
  gets an immediate unattended **deny**;
- a `WEB`/`SLACK_DM` origin session parks the request until the approval
  timeout (configurable, default 300 s) and then **denies**, unless a
  capable web client is attached and answers it;
- questions follow the same two paths.

Both outcomes are denials, so deferring interactive support to the
approvals spec is safe. The SSE idle timeout and the approval timeout
start and reset independently; which fires first is not defined here.

### Consumers

- CLI: `_resume_session` already handles a 200 with `agent_id: null`. Remove
  the "web conversation without an agent cannot be resumed" sentences from
  `docs/cli-chat-jsonl.md`, `clients/macos/README.md` and the CLI `--session`
  404 hint.
- Desktop: rows with `agent_id: null` stop being read-only.

## Tests

`tests/test_agent_sessions_api.py`. The existing `env` fixture supplies
session JWTs and its `FakeManager` lacks `list_live`, so the real harvest
returns early; the new cases need **registered user PATs for both surfaces**
and a manager fake (or spy) that records harvest calls.

Matrix, for each of `POST /messages`, `GET`, `/cancel`, `DELETE`,
`POST /memories`, `GET /artifacts`, `GET /artifacts/{id}` (+ `?redirect=1`):

- solo agent-less session, creator with a `surface="all"` PAT and with a
  `surface="stack"` PAT → success (messages: stream; GET: `agent_id: null`;
  cancel 202; delete 204; memories **409 `no_agent`**; artifacts 200/404
  as today);
- the same session, a different user, an unrelated admin, a same-owner
  agent PAT and any other agent PAT, a valid restricted principal → the
  **same status and body** as a nonexistent id, on every route; assert no
  `attach`, no harvest, no object-store access and no memory write happened;
- creator whose CHAT grant was revoked → 403;
- co-session with `agent_id IS NULL`, its creator → 404 on every route;
- agent-bound sessions: missing / deleted agent / wrong-agent PAT / foreign
  caller → unchanged 404s (regression);
- harvest: DELETE by the creator of an agent-less session → helper called
  with `agent_id=None` and the creator's user id; DELETE by the agent owner
  of a session another grantee created → attributed to the creator; creator
  email with no user row → harvest skipped, delete still 204; an
  engine-backed handle (no `.files`) harvests through the adapter; a session
  already at its artifact cap harvests nothing more;
- memories: session-mismatch precedence (a broker JWT for session A
  targeting agent-less session B → the mismatch denial and its audit, with
  `agent_id: null`, never a 500);
- audit: `.message`, `.cancel`, `.delete` params carry `agent_id` null and
  non-null; an audit write failure does not fail the mutation.

`tests/test_documentation_api_triple_surface.py`: no route added; fix the
stale `_AGENT_SESSION_REASON` sentence that claims `GET /sessions/{id}` is
CLI-unreached (`_resume_session` reaches it since #2486).

Run: `--lane impacted`, then `--lane fast` before push. The parity sweep
skips parameterized paths.

## Out of scope

- Co-sessions through the v1 routes.
- Restoring an archived session; agent-less `remember`.
- The approval attended-ness change (approvals spec).

## Review log (GPT-6 Astra, 2026-09-15)

| # | Finding | Decision |
|---|---|---|
| 1 | PAT/authority claims imprecise: JWT carries `scope="chat"` → `surface="stack"`; both PAT surfaces already pass; a stolen PAT can already drive agent-less sessions over the WS ticket | accepted: "Authority" section rewritten around the existing credential-accessible path |
| 2 | co-sessions are agent-less rows with a different broker model | accepted: excluded with 404 in the new branch |
| 3 | harvest owner must be the session creator, not the deleting actor (agent-bound case already inconsistent) | accepted: `users_repo().get_by_email(session.user_email)`, skip on miss |
| 4 | nullable args do not make DELETE mirror turn harvesting (engine handle, remaining budget) | accepted: one shared manager helper, awaited before kill |
| 5 | memory route: mismatch check dereferences `agent["id"]` first; envelope shape; "every failure is 404" overstated | accepted: precedence preserved, nullable audit id, `detail={...}` envelope, status semantics restated |
| 6 | approvals: API-origin agent-less sessions deny immediately; non-API park; timeout claim wrong | accepted: section rewritten, "idle fires first" removed |
| 7 | test matrix too thin (session JWTs, FakeManager without `list_live`) | accepted: PATs for both surfaces, denial-side effect assertions, harvest spies, co-session, precedence |
| 8 | audit params on all three events from `session.agent_id`, tested null/non-null | accepted |
