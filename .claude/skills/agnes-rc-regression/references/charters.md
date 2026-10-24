# Charter templates (C1–C8, W2A–W2C)

A template lists the **kinds** of checks a charter owns. For each run the lead
turns it into `$RUN/scope/must_check_C<n>.md` by walking the scope
(`scope.md`, `changelog.md`, `prs.tsv`): every changelog bullet, BREAKING
change, migration and new switch lands in exactly one charter as one or more
lines of the form

```
- [ ] <action on a named route/page/command as a named persona> → <expected status/body/UI state> (#PR)
```

A line must be executable and falsifiable: it names the surface, the persona
and the expected result. "Artifacts work" is not a check; "`POST
/api/artifacts/{id}/versions` as a Reader → 403" is.

Personas (create only those the scope needs): **admin**, **analyst** (plain
member with the chat grant), **analyst_b** (a second member, for isolation),
**viewer**, **agent-owner**, **svc** (service account), **agent-session** (a
credential minted for a chat sandbox or agent session), **mcp** (an MCP
connector OAuth token), **cli** (the `agnes` CLI with a PAT), **anon**.

Every charter file starts with its personas, surfaces and preconditions
(flags that must be on or off, backend, replica topology). A section whose
precondition the instance cannot meet is recorded once as
`n/a: <flag/topology> on <rc-instance>`, not silently dropped.

## C1 — Route and page sweep

- Every page in `web/pages/` and every Jinja route renders for each
  persona that should see it (200, page chrome present, no console error, no
  endless loading), and returns the same refusal as `<prev>` for those that
  should not.
- React pages and their `/_legacy` twins show the same data as the API they read.
- New pages from the changelog: reachable from their entry points, correct empty states.
- Pages of disabled features are not listed and not reachable.
- SPA assets: hashed names, immutable caching, hard reload works.
- An unauthenticated GET sweep of every route in `/openapi.json` (status only)
  against the previous release's statuses.

## C2 — RBAC across surfaces

- Each access rule changed in scope, on every surface it has: REST, UI, CLI, MCP.
  The same persona gets the same effective access everywhere.
- Grants through groups, data packages and direct shares; revocation takes effect.
- Refusal codes: 403 vs 404 vs 422 as documented; no existence leak through error text.
- Admin-only endpoints refuse members, service accounts and agent credentials.
- Feature flags that gate a resource: flag off → the whole surface is gone
  (tools/list, skills, API, pages, menus), not just the page.

## C3 — Auth and tokens

- Session-only routes refuse PATs, agent-session JWTs and MCP connector tokens.
- Token policy changes (lifetime caps, scopes) on REST, UI and CLI; pre-existing
  tokens still authenticate.
- Forced password change, reset and invite flows: no session, PAT or token in
  a URL, redirect `Location` or log line.
- Post-login redirects stay on the instance (no open redirect).
- Agent authority: owner-only writes refuse agent credentials.

## C4 — Chat and agents

- The shared chat path: first answer streams, sources render, the answer
  persists after reload, a long answer arrives complete.
- Streaming painter and composer behaviour after the changes in scope.
- Per-user caps and their messages; approvals, question cards and timeouts.
- Uploads: scoping per chat, attach, type rejection with a plain message.
- Agent API sessions, delegation limits and budgets.

## C5 — Concurrency (formal-model invariants)

For each TLA+ model or concurrency fix in scope (`formal/`, the fix PRs), one
scenario that exercises the invariant:

- Concurrent writes to one resource, judged by the operation's contract: a unique create, an idempotency key, a lease or a version precondition → exactly one success and 409s (or the idempotent answer); an unconditional or idempotent update, or a create that makes independent objects → every request succeeds; nothing half-written, never a 500.
- Lease and cancel semantics: a stopped turn produces no more output; a queued
  one runs afterwards with its own completion.
- Job queues: duplicate enqueues are deduplicated; orphan claims are recovered.
- Record the topology (replicas, coordination backend, runner version); scenarios
  that need more than the instance has are `n/a`.

## C6 — Query, catalog, CLI

- Query guards: metadata tables (`information_schema`, `duckdb_*` and every other system catalog),
  file paths in `FROM`, error text that echoes un-granted names.
- Catalog fields and refresh modes after renames or new defaults; aliases for
  renamed paths still answer.
- CLI parity with REST for every new or changed command; hidden aliases still resolve.
- MCP foundation tools: names, arguments and refusals match the REST behaviour.

## C7 — Admin, flags, observability

- Migration head, `/readyz` on every role, renamed tables with preserved counts.
- The switch registry: new switches with their documented defaults, locked
  switches cannot be saved, a live switch takes effect without restart, retired
  keys are refused or ignored as documented.
- Server-config safety: dangerous leaves need confirmation; the audit row names them.
- Retention and cleanup jobs changed in scope: what the first run after upgrade deletes.
- Audit actions for the new routes appear in `/api/admin/activity`.

## C8 — Medium-risk breadth

- New features that are on by default: the core lifecycle once, end to end.
- Marketplace, Library, memory, semantic layer, session analysis,
  notifications: the changed behaviour per changelog bullet.
- ReDoS or input-size hardening in scope: a pathological input returns fast.

## W2A — Boundary values and decision tables

- For each numeric limit in scope (TTL caps, size caps, per-user caps): n−1, n, n+1.
- A decision table persona × resource × surface for the RBAC rules in scope;
  every cell is one case in `W2A/evidence/cases.jsonl` with expected and actual.
- Empty, maximal and malformed inputs on the new write endpoints.

## W2B — Accessibility, compatibility, usability

- axe (WCAG 2.2 AA) on the new and changed pages; keyboard-only paths through
  the main flows; focus visible; names on controls.
- Chromium, WebKit and Firefox at 1280 px and 768 px. Phone widths are out of scope until the mobile interface is supported.
- A short heuristic usability pass on the new flows: wording, empty states, errors.

## W2C — Performance

- p50/p95 of the hot routes (catalog, query, chat first token, page loads)
  against the same measurement on `<prev>` if available.
- A small concurrent load (tens of requests) on the routes changed in scope.
- Pathological inputs (huge payload, unclosed markup, long whitespace) do not stall the server.
