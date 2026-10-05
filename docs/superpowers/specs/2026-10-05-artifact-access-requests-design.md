# Artifact access requests — design

Date: 2026-10-05. Status: approved for planning.

## Problem

A signed-in user who opens an artifact link they have no role on lands on the
main origin's generic 404 ("This page doesn't exist"). Links are routinely
copy-pasted between colleagues, so recipients conclude the link is broken. The
404 is deliberate today (existence non-leak: `app/web/router.py`
`artifacts_handoff`, `app/artifacts/reader_auth.py`), and there is no way to
ask the owner for access.

## Outcome

The recipient sees "You need access to this artifact", can add an optional
message, and sends an access request. The owner is notified with the message,
approves (Reader) or declines in one step, and the requester is told the
result.

## Decisions (PM-approved)

1. **Existence disclosure is an explicit, accepted change.** Any eligible
   signed-in user holding the *current* share link learns that the artifact
   exists. Accepted trade-off: a revoked reader can confirm a document still
   exists. Share IDs are not guessable, so enumeration stays infeasible.
2. **No owner identity, title, preview or metadata** on the request page, in
   its HTML, hydration payload or errors.
3. **Owner and Admin decide.** Editors cannot (matches who may share today).
4. Copy says "You need access", never "shared with you" — holding a link does
   not prove it was shared with this person.

## Eligibility (all must hold, checked on render and on submit)

- Artifacts enabled; the `share_id` resolves to the artifact's **current**
  share link on this instance (the internal `/artifacts/{id}` route keeps
  returning 404 — internal IDs survive link rotation).
- Artifact not trashed or purged.
- Caller is an active, non-deactivated human account with a live
  instance-issued person credential (`require_person_credential`). Agent
  PATs, restricted/agent principals, service identities and view-as sessions
  are refused with the existing denial.
- Caller has no read access already (if they do, the normal reader opens).
- Anonymous callers keep the existing sign-in gate; after sign-in they reach
  this flow. `external_access=deny`, passwords and public-link rules are
  unchanged — eligibility to request never grants read access.

Everything else keeps today's 404.

## User experience

**Request page** (main origin, design-system page shell, `Cache-Control:
no-store`, `Referrer-Policy: no-referrer`):

- "You need access to this artifact."
- Signed in as `<name/email>` · switch account.
- Optional message, max 1000 characters.
- Note: "Your name, email and message will be visible to the owner and
  instance administrators."
- Button "Request access" (CSRF-protected POST; no mutation on GET).
- If a pending request exists: "Request sent on <date>" instead of the form.
- If declined within the cooldown: "Your request was declined" without the
  form.

**Owner notification:** email + Slack/Telegram DM (via
`src/artifacts/share_notify.py`) + in-app hint (`publish_notification`, best
effort). Contains requester name and email, the message (truncated to ~500
chars, escaped per channel: HTML-escaped in email, Slack mentions/links/
unfurls disabled), and a link to the review page. The request persists
regardless of delivery.

**Owner decision:** pending requests appear in an "Access requests" panel on
the artifact detail page (`/artifacts/{id}#access-requests`), which the
notification links to. Approve grants **Reader**;
Decline closes it. Requester notification: approval reuses the existing
"shared with you" notification; decline sends one neutral "Your access
request was declined" without reviewer identity or reason.

## Lifecycle

States: `pending` → `approved` | `declined` | `resolved` (access arrived by
another route — group, audience change, direct share) | `cancelled` (artifact
trashed/purged, requester deactivated). Withdrawal by the requester is out of scope for v1.

- One pending request per (artifact, requester); a repeat submit returns the
  existing one and sends nothing.
- Message is immutable once sent.
- After decline, a new request is allowed only after 7 days.
- Rate limits: 150 requests per requester per day; owner notifications capped
  at 20 per owner per day (further requests still persist and show in the
  dialog).
- Routing: always the **current** owner, resolved at notification and
  decision time (no stored recipient), so an ownership transfer moves pending
  requests with it. A missing/deactivated owner sends no push notification
  in v1; the request waits in the Admin queue (`GET
  /api/artifacts/access-requests`, Admin sees every pending request), never
  a broadcast to every Admin.
- On revisit and on decision, the service rechecks access; if the requester
  already reads the artifact, the request becomes `resolved`.

## Approval semantics

Approval adds **one** user grant (Reader) atomically and preserves every other
grant. It must not go through `replace_user_grants` with a one-element list.
A shared service operation, extracted from `app/api/sharing.py`, performs:
recheck decider authority (current owner or Admin), requester active,
artifact live, audience validation and the reach lock; add the grant; mark
the request `approved` — in one transaction. Notifications run after commit.
If the requester already has access, mark `resolved` and add nothing.

## Storage

New Postgres-only table `artifact_access_requests` (Alembic revision only; A3
ratchet; DuckDB backend returns the typed 501 `requires_postgres_backend`):

`id`, `artifact_id` (FK), `requester_user_id` (FK), `message`, `status`
(check constraint), `created_at`,
`decided_at`, `decided_by`, `granted_level`. Partial unique index on
(`artifact_id`, `requester_user_id`) where `status='pending'`. Transitions
are conditional updates from `pending`. Reached through an
`artifact_access_requests_repo()` factory entry (PG only). The existing
`share_requests` table is not reused: it models an owner asking Admin for a
group grant.

## Surfaces

- Web: request page, a React SPA page (`/artifacts-access?share=<share_id>`);
  "Access requests" panel with Approve/Decline on the artifact detail page,
  linked from notifications.
- REST: `POST /api/artifacts/access-requests` (by share id),
  `GET /api/artifacts/{id}/access-requests` (owner/Admin),
  `POST /api/artifacts/access-requests/{rid}/decision` with `{"decision": "approve"|"decline"}` (owner/Admin),
  `GET /api/artifacts/access-requests/mine?share_id=` (requester's page state).
  Request visibility: requester, current owner, Admin.
- CLI: `agnes artifact access-requests list|approve|decline`.
- MCP: list/approve/decline for qualifying person credentials only; creating
  a request is exempt (a human action).
- Audit events registered in `src/audit_events.py`:
  `artifact.access_request.create|approve|decline|list`.
  Message bodies are excluded from audit and telemetry.
- User documentation page under `app/user_docs/` and a `changelog.d/`
  fragment; `GLOSSARY.md` entry for "access request".

## Out of scope (later)

Role selection by requester or owner beyond Reader, editable messages,
reminders, notification digests, background reconciliation job, group-gated
eligibility.

## Testing

Eligibility matrix (anonymous, agent PAT, restricted principal, view-as,
deactivated user, trashed artifact, rotated link, internal ID route, existing
reader); no title/owner leak in the response body; duplicate submit;
cooldown; rate limits; approval preserves other grants; concurrent double
approval; ownership transfer and deactivated owner routing; resolved when
access arrives by group; notification failure leaves the request persisted;
Slack/email escaping of the message; DuckDB backend returns typed 501.
