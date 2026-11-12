# Session telemetry health: a dashboard that proves nothing is lost

Status: for approval · 2026-10-27 · reviewed by a builder check · phases decided with the product owner

## Why

Customers now evaluate people by what Agnes counts from their coding-agent sessions: how many sessions, tokens, activity. A session or an event that never reached Agnes understates a real person's work, and nobody notices. Between 20 and 23 October one production instance silently lost 7.8 % of its OTLP export requests (14.7 % on the worst day, 85 % in the worst hour). Admins had no way to see it. It was found only by reading the reverse proxy's access log by hand. The loss came from the receiver's busy answer (`503` + `Retry-After: 5`), which never fitted the exporter's 10 s deadline (fixed in #5695).

Admins need to answer three questions at any moment, without shell access and without a reverse-proxy log:

1. **Is anything being lost right now, and how much was lost in a given period?**
2. **Is the server keeping up, and is it close to its limit?**
3. **Are the numbers in the reports complete for a given person and day?**

The dashboard must not be a black box. Every number says where it comes from. What Agnes cannot see is stated on the page, so a green page never claims more than Agnes knows.

## Goals

- Count every OTLP request the receiver answers, by outcome. Accepted, refused because busy, refused on a database error, client gone, too large, undecodable and unauthorized are all counted, per minute, per signal, kept in Postgres, so a past incident can still be read a week later.
- Measure event completeness from the client's own numbering (see "Event completeness"), so loss that happened before a request reached Agnes becomes visible as missing events.
- Show headroom: how busy the ingest slots are, how long requests wait for one and how long ingest takes, against the limit where requests start being refused.
- Show whether the reports are up to date: sessions received but not yet projected into the usage tables, and the oldest of them.
- Show coverage: people expected to send telemetry (Required Telemetry) who sent today, who never sent, and who went quiet.
- Show completeness per person and day: sessions counted, how many of them have gaps, how many are confirmed by an uploaded transcript.
- Give one verdict at the top in plain words, with the evidence behind it. The verdict is one of `refusing` (the receiver refused requests in the period), `missing_events` (event numbers are missing), `near_limit` (headroom is running out) or `ok`. Beside it is a separate `loss_measured` flag. The enum is fixed from the first release, so a later phase adds evidence but never changes what a value means. REST, CLI, MCP and the alerting all read the same values.
  - While `loss_measured` is false (phase 1), `ok` reads "Nothing refused in this period. Missing events are not measured yet." The page never says "nothing lost" on the strength of the ledger alone.
- The same answers through REST, CLI and MCP, because admins and their agents ask from all three (rule 8).

## Non-goals

- A general server monitoring tool. Prometheus `/metrics` and the operator's own monitoring stay where they are; this page covers session telemetry only.
- Recovering lost data. The exporter keeps nothing to re-send, and the page reports loss without repairing it.
- Changing how sessions are counted for evaluation. The page shows how complete the counts are and leaves the counting alone.
- Reading the reverse proxy's log. Agnes counts outcomes itself, so the page works on every deployment, including on-prem without Caddy (rule 1).

## Anti-goals: it fails even if it works when

- It shows green while data is missing. Every "nothing lost" statement must say what it covers ("of requests that reached Agnes") and list the blind spots.
- It adds load that makes the problem worse.
  - The outcome ledger adds no database write per OTLP request.
  - Event-number recording (part 2) writes inside the ingest transaction it belongs to. See there.
- It needs a restart or an environment variable to tune (rule 5).
- Its numbers disagree with each other. One period on the page means the same minutes in every tile.

## What Agnes can and cannot see

| Loss | Visible to Agnes? | How |
|---|---|---|
| Receiver refused a request (busy, database error, too large, undecodable) | Yes, exactly | Outcome ledger |
| Client gave up while Agnes was still working on the request | Yes, exactly | Outcome ledger (`client_gone`); the batch may still have been stored, see below |
| Batch dropped by the client and never sent (laptop asleep, network down, exporter queue full, exit flush cut short) | Yes, as missing event numbers (Claude Code only) | Event completeness |
| The last batch of a session lost | Not from numbering alone | Transcript upload, if the person uploads; otherwise a blind spot |
| A whole session lost (every batch) | No | Blind spot. Coverage shows people who stopped sending, not single lost sessions |
| Codex events lost | No | Codex sends no counter; shown as not measurable |
| A person whose client is not configured or not sending | Yes | Coverage (Required Telemetry, Quiet Telemetry, new senders) |
| A client that keeps sending with a token the server refuses (expired, revoked, wrong kind) | Yes, as `unauthorized` | Coverage lists rejected tokens by owner where the token is known, so an admin can tell who needs a new one |
| Requests the reverse proxy answered itself while the app was down or restarting (`502`/`504`) | No | The exporter retries these within its 10 s, so a short restart loses nothing; a longer outage shows as missing event numbers (Claude Code) |
| An accepted batch lost because Postgres crashed before its asynchronous commit reached disk | Yes, as missing event numbers | Event completeness (numbers are written in the same transaction) |
| Data arrived but counts toward nobody | Yes | Coverage (Unassigned Sessions, Client Identities) |

The page carries this table in short form as a "What this page cannot see" section.

A refused request is not always a lost batch. Since #5695 a busy answer is retried by the exporter, often successfully. So the ledger reports refused requests, and the page derives loss from event completeness, not from refusals alone. A `client_gone` after the body was read may still have been stored. The ledger records whether ingest completed before the client left (`client_gone_stored`) or not (`client_gone_lost`). This matters in practice. On 2026-10-27 about 1 % of OTLP requests ended with the client gone after ~10 s. In the same 20 minutes the api log showed only 3 bodies that never arrived out of about 50 such requests, so most of them were stored. Counting every give-up as a loss overstates it.

## Parts

### 1. Outcome ledger (receiver side, exact)

The OTLP receiver (`app/api/otlp.py`) records each answered request in in-memory counters per process, keyed by `(minute, signal, outcome)`. It also keeps per-minute sums for slot wait time, ingest time and slot busy time, and their maxima. A background task in each process writes the counters to a Postgres table every few seconds, keyed by `(minute, replica, signal, outcome)`. A process that dies loses at most the counters of its last flush interval. The page states this.

The write is idempotent:
- A row belongs to exactly one process lifetime: `replica` is the host and process id plus an id drawn at random when the process starts. A restarted container can reuse its hostname and pid, so those two alone would let a new process overwrite the minute its predecessor wrote. The process writes the minute's running total as an absolute value, never an increment.
- It keeps each minute in memory until the minute has closed and been written once more after closing.
- A flush whose commit succeeded but whose caller saw an error (a connection dropped after `COMMIT`) is then simply written again with the same values, instead of being counted twice. Every per-minute table that more than one process writes to (rejected tokens included) has `replica` in its key for the same reason.

The ledger is built on the store-first receiver (`2026-10-27-otlp-store-first-ingest-design.md`), which lands first. There, `accepted` means the batch is stored in the inbox, and processing has its own outcomes: `processed`, `undecodable`, `failed`.

Outcomes: `accepted`, `busy` (no slot in time), `db_unavailable` (transient database error on auth or ingest), `client_gone_stored`, `client_gone_lost`, `too_large`, `undecodable`, `unauthorized`, `unknown_signal`, `unsupported_media_type`.

Builder's call: the table name and shape (a new Postgres-only repository and an Alembic revision, rule 4), the flush interval (seconds, not minutes), how `replica` is named (reuse `app/observability/metrics.py:replica_id`), retention (at least 30 days per minute; an hourly roll-up for longer if needed).

Constraints:
- No database write in the request path. The request only bumps an in-memory counter.
- A failed flush keeps the counters for the next one and never raises into the request path.
- Counting does not change any answer the receiver gives.

### 2. Event completeness (client numbering)

What Claude Code does (read from the 2.1.309 binary):
- Every log event carries `event.sequence`, taken from a counter that belongs to the **process**, not the session.
- The number is assigned before export, so an event the client drops still uses up its number. The client drops events when no event logger is initialised yet, when its export queue is full, when a flush gives up, and in the 2 s exit flush.
- Subagents share their parent process's counter.
- `/clear` and an in-process resume give the session a new id but keep the counter going.
- `--resume` and `--continue` start a new process, so the counter restarts at 0 on an existing session id.
- Codex has no such counter.

Why today's stored numbers look full of holes even on good days:
- `src/session_telemetry/claude_code.py` keeps five event kinds and drops about twenty others before anything is stored, so their numbers never reach the database. The dropped kinds include `tool_decision`, the hook events, `skill_activated`, `subagent_completed` and `internal_error`. A batch with nothing to keep is thrown away whole (`ingest.py:55-56`).
- Tool rows built from traces get seq 0, and `api_error` is stored without a seq.
- Captured real sessions (the test fixtures) show unbroken numbering once every kind is counted.

The signal: record, for every received Claude Code log record **of any kind**, its session id and `event.sequence`, before the mapping drops anything.
- Within one session, split the numbers into runs wherever the number goes backwards while time moves on (a `--resume`).
- Subagent events carry the parent session's id in the captured sessions: the `claude_rich` fixture numbers its subagent's events contiguously inside the parent session. If a Claude Code version sends a subagent's events under a session id of their own, the shared counter shows gaps in both sessions. The builder checks this against the client versions in use. A gap is never explained away by matching numbers in another session, because two processes of one person count independently and their numbers coincide. Sessions from a client version known to split its subagents into their own session ids are marked "cannot be checked" instead.
- Within a run, numbers missing between the lowest and the highest received number are lost events. This catches loss anywhere between the client and the database, including batches the client dropped and never sent.
- The ledger cannot see this. It is the one signal that turns "nothing was refused" into "nothing is missing".

Constraints for the builder:
- Duplicates are normal: a retried batch may already have been stored after the client gave up (`client_gone_stored`). Counting must be by distinct number.
- A gap is judged only once it has settled. With store-first ingest a later batch can be processed before an earlier one that is still waiting in the inbox, so a number is not missing while any inbox row received before its run's later neighbour is pending. The verdict uses gaps older than the oldest pending inbox row, with a short margin, and the page says how far back completeness is settled.
- Batches arrive out of order.
- The extra write must stay small next to `client_session_events`. One row per received number duplicates the event volume. Ranges or a compact set per session and run, merged on write, do not.
- The numbers are written **in the same transaction as the events**.
  - A batch that rolls back, or an accepted batch lost to the asynchronous commit (`synchronous_commit = off`, `ingest.py:73`), then shows as missing numbers instead of disappearing silently.
  - A batch with nothing to store still records its numbers, as one small statement. Buffering the numbers in memory was rejected: a killed process would show false gaps.
- Recording runs only while the `telemetry_health` switch is on, so the extra write reaches an instance only when it opts in. The ledger counts regardless of the switch.
- The encoding keeps the event time next to each run of numbers, so a restart (`--resume`) and two interleaved processes can be told apart.
- The table, encoding and merge strategy are the builder's call within these constraints.

Blind spots, shown on the page:
- **The tail.** The last batch of a session is lost without a trace, because nothing higher arrives after it.
- **The head.** The first numbers of a process run (0 and 1 never appear in captured sessions) are not evidence of loss.
- **Two processes on one session id** interleave and cannot be told apart, because there is no process id in the resource. Such runs are marked "cannot be checked" instead of being counted as complete or incomplete.
- **A `/clear`** continues the counter into the next session id. A run that starts high is not missing its beginning, so a run's first number is never read as a gap.
- **A whole lost session** leaves nothing behind. Only an independent channel can catch it: an uploaded transcript, or, as a later phase, a SessionStart hook beacon from `agnes` on machines that have it.
- **Codex** has no counter, so its completeness shows as "not measurable".

### 3. Headroom

From the ledger: slot utilisation (busy time over capacity) per minute, the 95th percentile and the maximum slot wait and ingest time, the share of `busy` answers, and the request rate. Plus the 7-day peak of each, so "today is 80 % of the worst minute of the week" can be read. The page marks "close to the limit" when slot utilisation or wait time stays above a fixed threshold for several minutes (builder picks the values from the receiver's 8 slots and 4 s wait; no new setting).

### 4. Report freshness

Sessions whose `projected_revision` is behind `revision` (received but not yet in the usage tables): how many, and the oldest by `last_received_at`. Failed `client-session-projection` jobs in the period. The page says "Reports include everything received until <time>".

On 2026-10-27 this was the first part to fall behind. Projections run in the worker's light lane, two at a time and shared with every other light job, at about 3.8 s each. With about 100 active people, reports were more than three minutes behind and the gap was growing. So the section also shows projection throughput against arrivals, and the verdict treats a growing backlog as "close to the limit".

### 5. Coverage

Re-use what exists: Required Telemetry members (sent today, never sent, stale) and Quiet Telemetry. The rollout of new people shows here: "12 of 40 required people have not sent anything yet".

Required Telemetry only knows who is expected when the instance names groups with members in them. On the production instance measured on 2026-10-27 the configured group had no members, so "who has not sent yet" had no answer during a rollout. The section therefore also shows two signals that need no configuration:
- **New senders**: people whose first session arrived in the period.
- **Sessions without an account**: Unassigned Sessions and new Client Identities. Sessions sent with a shared token count toward nobody until an admin assigns the identity, so during a rollout they are lost to evaluation even though the data arrived. Each one links to the identity assignment.

When no Required Telemetry group has members, the section says so and names the setting (`session_telemetry.required_for_groups`), instead of showing an empty "everyone sent" list.

Every figure in this section uses the page's period: sent in the period, never sent, new senders, sessions without an account. These are new queries that take the period. The existing Required Telemetry view (with its own `stale_after_days`) and Quiet Telemetry (its own window and `quiet_telemetry` switch) are linked from the section, not embedded, so one period means the same minutes in every tile.

### 6. Per-person completeness

For a person and a day (or period): sessions counted, sessions with missing events (and how many events), sessions confirmed by an uploaded transcript, and sessions that cannot be checked.
- A transcript confirms a session only when it covers the session's last received telemetry event. `agnes push` uploads again whenever a transcript grows, so an upload can be a snapshot taken mid-session.
- The per-person API takes any date range.
- Completeness records are kept as long as the session they describe. This is the view an evaluator needs: "the numbers for this person are complete" or "3 of 41 sessions have gaps, 0.4 % of events missing".

Session counts are not all alike. On 2026-10-26/27 a handful of client identities sent over 1,700 sessions in a few hours: headless runs with a median of 5 events lasting under a second. They are unassigned, so today they count toward nobody. If an admin assigns such an identity to a person, that person's session count jumps by hundreds. The per-person view therefore separates very short sessions (few events, seconds long) from the rest. The builder picks the rule and states it on the page; whether evaluation should count them at all is the customer's decision, not the dashboard's.

## Where it lives

Builder's call within these lines (my call, not decided with the product owner):
- A page in the admin area beside `/admin/telemetry`, dashboard archetype: `DetailPage` `wide` with `KpiTiles` and `Chart` sections (patterns catalogue → "Headline numbers and charts of one subject"). Sections in the order of the three questions: verdict, loss, headroom, report freshness, coverage, per person, what this page cannot see.
- A period picker (last hour, 24 h, 7 d, 30 d), one period for every section.
- Charts per minute for the last hour and per hour for longer periods: requests by outcome (stacked), missing events, slot utilisation with the busy threshold.
- REST: `GET /api/admin/telemetry/health?window=…`, and `GET /api/admin/telemetry/health/people?…` for the per-person view. `require_admin`, audited read posture.
- CLI: `agnes admin telemetry health` (verdict plus the numbers, `--json`). MCP: `admin_telemetry_health`.
- User docs: the admin page in `app/user_docs/session-telemetry.md`. Glossary: new terms for the outcome kinds and "event completeness" (rule 17).
- Rollout switch `telemetry_health` (`purpose="rollout"`, `default=False`), rule 19. The outcome ledger counts from the first deploy whatever the switch says, so history exists when the page is turned on (builder confirms this is acceptable for a write path; else the switch gates the page only).

## Alerting (phase 3)

When the verdict turns to "losing data" or "close to the limit" for more than a few minutes, admins get a notification through the existing notification channel. Out of scope for phases 1 and 2, but the verdict's logic lives in one place so the alert reuses it.

## Phases

Decided with the product owner on 2026-10-27.

1. **Refusals and headroom.** The outcome ledger, headroom, report freshness, coverage (including sessions without an account) and the verdict, on REST, CLI, MCP and the page. `loss_measured` stays false, so the page says "nothing refused", never "nothing missing". It adds no database write on the ingest path.
2. **Event completeness.** Recording every event number in the ingest transaction, the `missing_events` verdict, and the per-person completeness view, on the admin page only.
3. **Alerting.**

## Decided with the product owner

- The first release is phase 1. Event completeness follows as phase 2, in its own change.
- Per-person completeness lives on the admin page and in the admin REST, CLI and MCP surfaces only. It does not appear in the usage views or the activity leaderboard.

## Calls made by the author (check these)

- Phase 1's verdict never says "nothing lost": `ok` means nothing refused, with `loss_measured` false until event completeness exists.
- Event numbers are written in the ingest transaction, gated by the `telemetry_health` switch. The ledger counts always.
- Coverage computes everything for the page's period and links to the existing Required Telemetry and Quiet Telemetry views instead of embedding their own windows.
- A transcript confirms a session only if it covers the session's last telemetry event.
- The per-person view takes any date range, so the evaluation period is the reader's choice.
- Phase 2 events that cannot be checked (two processes on one session id) are shown as their own group, never folded into complete or incomplete.
- The page's place in the admin area and its layout (dashboard archetype) are proposals, not decided with the product owner.
- Very short sessions are shown separately; whether they count for evaluation is the customer's decision.
