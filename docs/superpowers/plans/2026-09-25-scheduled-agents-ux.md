# Scheduled Agents UX (Plan) — Implementation Plan

> **Status (2026-09-29):** shipped as #3066, stacked on #3065. #3065 replaces #2512 and #3066 replaces #2931; both closed when their branches were renamed to `ek/…`. References to #2512 below mean #3065.

> **For agentic workers:** implement task by task, in order. Each task lists
> what the user sees, the files, the tests to write FIRST, and the regression
> guards it must keep green. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Someone who owns scheduled agents can see what went wrong, fix it,
and clear it in as few steps as the problem deserves. They can also set up,
change and test a schedule without leaving the page they are on, and nowhere in
the product disagrees about whether a schedule is healthy.

**Source:** the UX audit of `/agents/schedules`, the agent builder's Schedules
and Runs sections, and the rail badge, run on PR #2512's preview on
2026-09-25. Every audit finding maps to exactly one task below (the table at
the end is the checklist that proves nothing was dropped).

**Decisions already made (Evgeniia, 2026-09-25):**

- **D1: a later success clears earlier failures from the badge.** When a run
  of a schedule succeeds, every earlier unseen failure of the SAME schedule
  stops asking. It stays in the run history, labelled as cleared by the later
  run. This reverses the earlier "a failure a later success covered keeps
  asking" rule. The changelog says so.
- **D2: the rail badge keeps landing on `/agents`.** The single-destination
  rule stays. `/agents` gets back a notice that links straight to the
  waiting schedules, and each agent card with a problem says so.

**Decided in this plan (low-risk, reversible, stated so a reviewer can object):**

- **D3: Run now is allowed on a draft agent.** Run now is a person testing
  the schedule while they watch. The draft rule exists to stop *unattended*
  runs.
- **D4: "Run now" does not move the cadence.** It never touches
  `last_run_at`, so the next scheduled run happens when it would have anyway.
- **D5: a Run-now failure does not light the badge.** The person who clicked
  is looking at the result. It is recorded with `triggered_by_user_id` set,
  and the attention predicate excludes runs a person triggered.
- **D6: schedule names may be human text** ("Morning delivery check"). The
  slug rule is widened, not replaced, so every existing name stays valid.

**Out of scope (named so nobody assumes it is covered):**

- A time zone per schedule. The scheduler evaluates UTC, and moving that
  means DST semantics in `src/scheduler.py`'s `is_table_due`. This plan shows
  local time beside UTC (Task 9), which removes the mental arithmetic without
  changing when anything fires.
- Email or Slack delivery of failures. Task 12 does in-app notification only.
  Email or Slack is a separate product decision: who gets it, how often, and
  the opt-out.
- "Overdue" in the CLI and MCP output (raised on 2026-09-25, not taken up).

---

## Global constraints

- **One predicate, every surface** (`schedules-page-single-source-rule`).
  "Needs you" is defined once, by `ATTENTION_STATUSES` +
  `ATTENTION_TRIGGER_KINDS` + `acknowledged_at IS NULL` + "schedule still
  exists" in `src/repositories/agent_runs_pg.py` (`_ATTENTION_SQL`), and
  `needs_attention()` in `src/agent_runs.py` for a single row. The rail badge,
  the tab count, the Needs-you panel, the agent cards, the per-row dot, the
  filter counts, the API's `attention_total` and the CLI all read through it.
  No task may add a second definition. A task that changes what "needs you"
  means changes it in those two places and nowhere else.
- **PG-first ratchet (A3).** `agent_runs` is Postgres-only. New endpoints on
  it answer a typed `501` on the DuckDB backend, never a 500. The frozen
  `agent_schedules` pair keeps DuckDB and Postgres in step
  (`tests/db_pg/test_agent_schedules_contract.py`).
- **Every new endpoint trips the registries** (memory
  `new-endpoint-trips-three-registries`): smoke list, `docs/api-reference.md`,
  the REST × CLI × MCP triple-surface test, `src/audit_posture.py` (a
  cataloged action in `src/audit_events.py` for writes, a read posture for
  GETs), and `tests/snapshots/openapi.json` (`make update-openapi-snapshot`).
  The smoke registry only runs in the test-pg shard.
- **Red means a run failed** (2026-09-25 rule). Warnings use warn ink,
  unseen-ness uses the unread colour, and error sentences use body ink.
- **Web conventions:** `--ds-*` tokens only, CSRF on state-changing web
  POSTs, `textContent` for any model or error text, no inline body CSS.
- **Changelog:** one `changelog.d/<slug>.md` fragment per PR, never
  `CHANGELOG.md`.
- **Test lanes:** `--lane impacted` after each task and `--lane fast` before
  each push, with `connectors/` included and the venv activated.
- **Preview verification per task:** the Postgres preview on port 8512, with
  the seed extended in Task 0. Each task names the state to look at, and the
  screenshot goes in the PR.
- **PRs stay draft** until Evgeniia reads them. Never arm auto-merge (main is
  prod).

---

## Delivery shape

Four PRs, stacked in order, each small enough to review in one sitting. Each
one is based on the previous branch and restacked with merges, never rebases.
PR 1 bases on PR #2512's branch until #2512 lands.

| PR | Theme | Tasks |
|---|---|---|
| 1 | Clearing what went wrong | 0, 1, 2, 3, 4, 5, 13 |
| 2 | Changing and testing a schedule | 6, 7, 8 |
| 3 | One truth and a way to fix it | 9, 10, 11 |
| 4 | Reaching the owner | 12 |

PR 3's Fix links offer Run now (Task 8), so PR 2 must land first.

---

## Task 0: Preview seed covers every state this plan touches

The current seed has one failure per schedule and no repeats, so the audit's
worst case (an hourly schedule failing every hour) cannot be seen.

- [ ] Extend `scratchpad/seed_2512.py` (kept outside the repo, like the
      other preview seeds) with these cases:
  - an hourly schedule with **7 consecutive failures**, same error;
  - a schedule whose failure is followed by a success, to show D1;
  - a `needs_attention` run (auto-denied tool call);
  - a schedule on an agent with a `not_connected` source;
  - a person-triggered failure, to show D5;
  - a draft agent with a schedule;
  - a human-named schedule and a slug-named one.
- [ ] Record the reset recipe (un-acknowledge, re-seed) in the PR #2512
      memory note, so each task's verification starts from the same state.

## PR 1: Clearing what went wrong

### Task 1: A later success clears earlier failures (D1)

**User sees:** a schedule that failed Monday and succeeded Tuesday no longer
has a dot or "1 earlier needs you", and it is not in the badge. Opening the
row still shows Monday's failure, marked "Cleared by a later successful run".

**Approach: write-time, not read-time.** When a schedule run closes
`succeeded`, stamp `acknowledged_at` on that schedule's earlier unseen
attention runs, with `acknowledged_by = 'system:superseded'`. Every reader
already honours `acknowledged_at`, so the badge, rows, filters, API and CLI
agree with no query changes. That is the reason to choose this over widening
`_ATTENTION_SQL`, which would need the same change mirrored in
`needs_attention()` and risk the two drifting.

- [ ] Tests first (`tests/db_pg/test_agent_runs_pg.py`):
  - a succeeded close clears older unseen runs of the same
    `(trigger_kind, trigger_ref)`;
  - it does not clear runs of another schedule;
  - it does not clear runs that started AFTER the succeeded run (an
    overlapping later failure keeps asking);
  - it does not clear on a `needs_attention` or `failed` close;
  - it does not overwrite an existing human acknowledgement
    (`acknowledged_by` keeps the person);
  - `count_attention_for_owner` drops accordingly.
- [ ] `src/repositories/agent_runs_pg.py`, INSIDE `close_run`'s own
      `with self._engine.begin() as conn:` block (`close_run` ~line 195):
      - the close `UPDATE` gains
        `RETURNING trigger_kind, trigger_ref, started_at`;
      - when the new status is `succeeded` and the trigger kind is in
        `ATTENTION_TRIGGER_KINDS`, a second `UPDATE` on the SAME `conn` stamps
        the earlier unseen attention runs of that trigger.
      Do NOT add it as a separate repo method with its own `engine.begin()`:
      every method here opens its own transaction, and following that pattern
      silently makes this two transactions. The real close path is
      `app/chat/agent_run_close.py` (`close_run_with_outcome_fallback(
      repo.close_by_job_id, …)`) → `close_by_job_id` → `close_run`, so
      hooking `close_run` covers it and the API-side closes in
      `app/api/agent_runtime.py`. A test drives the job-close path end to
      end, not only the repo method.
- [ ] `src/agent_runs.py`: export the `'system:superseded'` constant. The
      run serializer adds `cleared_by: "person" | "later_success" | null`,
      derived from `acknowledged_by`. The raw user id stays off the wire.
- [ ] Opened-row UI (`agent_schedules.js` `runRow`): a failed run with
      `cleared_by == "later_success"` shows "Cleared by a later run" in muted
      text where Dismiss would be.
- [ ] No backfill migration. Existing stale failures clear on their
      schedule's next success. The PR states this.
- [ ] Docs: the attention paragraph in `docs/api-reference.md`, the
      `cleared_by` field, and the changelog noting the reversed rule.
- **Guards:** `tests/test_web_agents_schedules.py` (badge = number of rows
  with a dot), `tests/db_pg/test_agent_runs_pg.py`, the attention trail tests.

### Task 2: Dismiss many at once, in one request

**User sees:** "Dismiss all" on the Needs-you panel (Task 3). The row menu's
Dismiss becomes one request instead of one per run, so a half-dismissed row
after a network blip can no longer happen.

- [ ] Endpoint: `POST /api/v1/agent-runs/attention/acknowledge`, body
      `{schedule_id?: str}`, returning `200 {acknowledged: int, count: int}`.
      `count` is the same name, and the same number, as the sibling
      `GET /api/v1/agent-runs/attention` returns
      (`app/api/agent_runtime.py` ~1426). It is owner-scoped and session-only (an agent
      PAT gets `403 session_required`, like `/agent-runs/attention`). It only
      touches runs the attention predicate currently matches, so it cannot
      clear what the page does not show. It returns a typed `501` on DuckDB.
- [ ] Repo: `acknowledge_attention_for_owner(owner_user_id, user_id, *,
      trigger_ref=None) -> int` reuses `_ATTENTION_STATUSES_SQL` and
      `_ATTENTION_SQL` verbatim.
- [ ] Tests first:
  - owner-only;
  - `schedule_id` narrows to that schedule;
  - other owners are untouched;
  - acknowledged runs stay failed;
  - the response `count` equals a fresh `count_attention_for_owner`;
  - DuckDB answers `501`;
  - an agent PAT gets `403`.
- [ ] Registries: `agent.run.acknowledge_bulk` in the audit catalog, route
      posture, smoke list, api-reference, openapi snapshot.
- [x] ~~CLI and MCP surfaces~~ — dropped during implementation: the per-run
      acknowledge is deliberately REST+UI only (`_AGENT_RUN_ACK_REASON` in
      `tests/test_documentation_api_triple_surface.py`: a tool an agent can
      call would let it silence its owner's failure notices), and "dismiss
      all" is the same gesture over every run at once. The route is exempt
      with that reason and requires an interactive session
      (`require_session_token`).
- [ ] `agent_schedules.js` `dismissRow` calls the bulk endpoint with the
      row's `schedule_id` and deletes the sequential loop.

### Task 3: The Needs-you panel

**User sees:** above the table, only when something is waiting, one card
that lists each schedule that needs you:

> **3 schedules need you** · Dismiss all
> ● Hourly pulse (Delivery Health): failed 7 times since Mon 09:00. "The
>   agent asked for a table it isn't scoped to." · Fix → · Dismiss
> ● …

It is one line per schedule, never per run. The badge already counts
schedules, and this matches it by construction.

- [ ] Server: `owner_schedules` (`app/services/agent_activity.py`) adds
      `attention_summary` per row: `{count, first_at, last_at,
      last_error_code, last_error_message}`. It is computed from the same
      attention run set that `attention_run_ids` already uses, and costs one
      grouped query, not one per row.
- [ ] Template `agents_schedules.html`: the panel is rendered from rows with
      `attention_count > 0`, sorted newest first, capped at 5 lines with
      "and N more" wired to the Needs-you filter. The line's Fix → slot
      stays empty until Task 11 fills it.
- [ ] JS: Dismiss on a line calls Task 2 with that `schedule_id`. Dismiss
      all calls it with no body. Both update the panel, the row dot, the tab
      count, the rail badge and the filter counts through the existing
      `noteRowDismissed` and `setAttentionTotal`, with no second counting
      path. When the last line goes, the panel collapses and the list of
      schedules is unchanged.
- [ ] Dismiss all asks once for confirmation ("Dismiss 3 schedules? Their
      runs stay in the history."). A single line's Dismiss does not ask.
- [ ] The row menu's item is relabelled "Dismiss all runs of this schedule",
      so it says what it does.
- [ ] Tests:
  - the panel appears only when `attention_total > 0`;
  - line count equals the number of rows with a dot equals the badge;
  - "failed 7 times" matches the seeded count;
  - error text is escaped;
  - Dismiss all empties the panel and zeroes the badge (node-run JS test in
    the `test_agents_page_card_parity.py` harness style).
- [ ] Preview: the 7-failure schedule reads as one line. Dismiss all leaves
      the badge at 0 and the rows intact.

### Task 4: The badge leads somewhere (D2)

**User sees:** clicking the rail's "3" lands on `/agents`, where a notice
reads "3 schedules need you · Review →". Review opens Schedules already
filtered to Needs you. Delivery Health's card says "2 schedules need you".

- [ ] `agents.html`: a notice slot above the cards, rendered when
      `agent_attention_count > 0`. It gets its own slot beside "Chat is not
      running", so one notice never hides the other.
- [ ] Agent cards: `attention_by_agent` is derived from
      `count_attention_by_schedule` joined to the owner's schedules, in one
      query. It uses the same predicate, and a test asserts the per-agent sum
      equals the badge.
- [ ] `/agents/schedules?show=attention`: the page reads `show` into the
      filter. A URL wins over the remembered view, and the remembered view
      still applies when there is no `show`.
- [ ] Fix the stale comment in `_app_rail.html` that promises the old notice.
- [ ] Tests: notice present and absent; the Review href; card counts sum to
      the badge; `?show=attention` preselects the filter; a sessionStorage
      view does not override the URL.

### Task 5: Last run is always visible at desktop widths

- [ ] At 1280 and 1440 with the rail open and collapsed, the table's
      `scrollWidth <= clientWidth`. Below 1400 the agent name moves under the
      schedule name. The cadence column keeps its existing phone rule.
- [ ] Verified by a Playwright measurement in the preview, attached to the
      PR. There is no pixel test, because the parity gate covers stability.

### Task 13: PR 1 closing

- [ ] Changelog fragment.
- [ ] api-reference updated.
- [ ] `--lane fast` green.
- [ ] `/agnes-review`.
- [ ] One independent UX-reviewer agent given only the problem statement and
      the preview (not the diff), asked "how many clicks to clear a morning
      of failures, and what confused you". Fix what it finds.

## PR 2: Changing and testing a schedule

### Task 6: Edit a schedule

**User sees:** each schedule row in the builder has **Edit**, which opens the
same form prefilled, with Save and Cancel. The Schedules tab's "Edit
schedule" opens that form directly for that schedule. The API has always
supported this: `PATCH /api/v1/agents/{slug}/schedules/{id}`.

- [ ] Builder (`agents.html` `scheduleRows` / `scheduleFormHtml`): an edit
      mode keyed by schedule id. It reuses the add form's fields and
      `SCHED_ERR` messages. Save sends only the changed fields.
- [ ] Deep link: `/agents?open=<agent>&section=schedules&schedule=<id>` opens
      the section with that schedule in edit mode. `agent_schedules.js`'s
      "Edit schedule" and the agent link use it.
- [ ] **Required fix, not optional:** a cadence change via PATCH fires an
      unwanted catch-up run today. `_is_daily_due` (`src/scheduler.py`
      ~305) fires when `now >= today_target and last_sync < today_target`,
      so editing "every 1h" to "daily 07:00" at 08:00 with `last_run_at`
      06:00 runs on the very next sweep tick. The same happens widening
      daily to weekly.
      - Fix: when PATCH changes `schedule`, re-anchor `last_run_at` to now,
        in both backends of the frozen pair plus the contract test. That is
        the rule a NEW schedule already follows ("doesn't fire immediately").
      - Consequence to handle: the builder's "Last fired <last_run_at>" would
        then show the edit time. Task 10 moves that line to the real last run
        from `agent_runs`. Until then, show "Last fired" only from
        `last_status` + `last_job_id`, never from a re-anchored timestamp.
      - Tests: hourly→daily after today's slot does not fire; daily→hourly
        next fires an hour after the edit; editing only the prompt does not
        re-anchor.
- [ ] Run history survives an edit, because runs are keyed by schedule id. A
      test pins it, since delete-and-recreate was the old workaround and lost
      the history.
- [ ] CLI: `agnes agent schedule edit <slug> <name> [--name] [--schedule]
      [--prompt]` resolves the name the way `remove` does. Docs and the
      triple-surface test are updated. The schedules CRUD stays without MCP,
      per `_AGENT_SCHEDULES_REASON`.
- [ ] Tests:
  - PATCH round trip on both backends (contract test);
  - builder edit renders prefilled;
  - the error mapping shows a clear message for invalid cadence and a taken
    name;
  - the deep link opens edit mode.

### Task 7: Human schedule names (D6) and "New schedule" from the Schedules tab

- [ ] Validation (`app/api/agent_schedules.py`): a name is 1–64 characters
      after trimming, with no control characters, still unique per agent.
      Every slug stays valid. Update `invalid_name`'s message and the
      builder's placeholder ("e.g. Morning briefing").
- [ ] CLI accepts quoted names. A test covers spaces and non-Latin text (the
      preview already has 每日营收).
- [ ] Schedules toolbar: a **New schedule** button.
  - Several agents: it opens an agent picker (`ds_dropdown`, drafts marked
    "(draft)").
  - One agent: it goes straight there.
  - No agents: it is hidden (the empty state already handles that).
  - The picker deep-links to `?open=<id>&section=schedules&new_schedule=1`,
    which focuses the name field.
- [ ] Tests: name validation matrix; the button's three states; the deep link
      focuses the form.

### Task 8: Run now (D3, D4, D5)

**User sees:** **Run now** in the row menu and on each builder schedule row.
The row shows "Running…". When it finishes, the result lands in that
schedule's history marked "Run by you". The next scheduled time does not
move.

- [ ] Refactor first, with no behaviour change, as its own commit. This is a
      real refactor, not a function pull: `_dispatch_if_due`
      (`app/api/agent_schedules.py` ~346–467) interleaves the due-check, the
      "previous run still queued" backlog guard (`prev_job_id` /
      `jobs_repo().get`), `claim_for_run` (which advances `last_run_at`) and
      the enqueue tail, sharing locals (`prompt`, `response_format`,
      `idempotency_key`).
      - Extract only the tail (build the job payload, enqueue with an
        idempotency key, `_open_run_for_schedule`) as
        `_enqueue_schedule_run(row, agent, now, *, idempotency_key,
        triggered_by_user_id=None)`.
      - Due-check, backlog guard and claim stay in `_dispatch_if_due`. Run
        now uses none of them (D4).
      - The existing sweep tests must stay green untouched. Add one test
        asserting the sweep's enqueued payload is byte-identical before and
        after the refactor.
- [ ] Endpoint: `POST /api/v1/agents/{slug}/schedules/{id}/runs` (a noun: creating a run — the API style guard refuses a verb path) returns
      `202 {run_id, job_id}`.
  - Owner only, like the other schedule writes.
  - `409 run_in_progress` while a run of this schedule is queued or running.
  - It works on a disabled schedule and on a draft agent. The prompt and
    `response_format` are the schedule's own.
  - It never calls `claim_for_run` and never writes `last_run_at` or
    `last_status`.
  - Idempotency key `agent-schedule-manual:<id>:<unix_minute>`.
- [ ] Attention predicate (the single place): exclude
      `trigger_kind = 'schedule' AND triggered_by_user_id IS NOT NULL` from
      `_ATTENTION_SQL` and `needs_attention()` together. It is scoped to
      schedule runs on purpose. The sweep opens its runs with no
      `triggered_by_user_id` (`app/api/agent_schedules.py`
      `_open_run_for_schedule`, not the similarly named `_open_run` in
      `watch_delivery.py`), but
      artifact-watch webhook runs DO set it while nobody is watching
      (`app/artifacts/watch_delivery.py`). A blanket "person-triggered"
      exclusion would silently mute them the day `webhook` joins
      `ATTENTION_TRIGGER_KINDS`. Tests:
      - a Run-now failure lights nothing;
      - a sweep failure still does;
      - sweep runs have `triggered_by_user_id` NULL (pinned, since this rule
        rests on it).
- [ ] Registries: audit `agent.schedule.run_now`, posture, smoke,
      api-reference, openapi. CLI `agnes agent schedule run <slug> <name>`.
      MCP stays none, per the schedules CRUD reason.
- [ ] UI: the row menu item, the builder button, and polling the one run via
      `GET /agents/{slug}/runs/{run_id}` until it is terminal. The
      Schedules row's Last run updates from that response.
- [ ] Tests:
  - 202 then history shows `triggered_by`;
  - the cadence anchor is unchanged;
  - a second call while running gets 409;
  - a draft agent is allowed;
  - another owner gets 404;
  - DuckDB gets 501.

## PR 3: One truth, and a way to fix it

### Task 9: Cadence people can read, with local time

- [ ] `src/scheduler.py`: `describe_schedule(schedule) -> str` reads:
  - "Every hour", "Every 30 minutes";
  - "Every day at 07:30", "Every day at 07:00 and 19:00";
  - "Weekdays at 06:00", "Mondays at 09:00";
  - anything else falls back to the raw expression.
  It is pure and table-tested against the forms `is_valid_schedule` accepts.
- [ ] Surfaces: the Schedules table shows the description with the raw
      expression as its tooltip; builder rows and `agnes agent schedule list`
      show it too. The API adds `schedule_label` as an additive field on
      both schedule listings.
- [ ] Local time: a JS helper appends "· 09:30 your time" when the browser's
      zone is not UTC, next to any time of day in a cadence and on Next run
      tooltips. Server output stays UTC.
- [ ] Builder form: cadence presets (Every N hours / Every day at / Weekdays
      at / Weekly on) generate the syntax, and **Custom** keeps the free-text
      field and its format hint. Editing a schedule that fits a preset opens
      on that preset.
- [ ] Tests: `describe_schedule` table; the preset produces the exact string
      the server accepts; a custom value round-trips.

### Task 10: The builder tells the same truth as the Schedules tab

**User sees:** a failing schedule reads Failed in the builder too, with "N
need you" and a link to its history on the Schedules tab. The builder's Runs
section gets Dismiss on runs that need you.

- [ ] `GET /api/v1/agents/{slug}/schedules` adds `last_run`,
      `attention_count` and `schedule_label`, additively. They come from the
      SAME `app.services.agent_activity` assembly the Schedules tab uses, not
      a second computation. A test compares one schedule's fields across the
      two endpoints.
- [ ] `agents.html` `scheduleRows`: the outcome badge (the same TONE map as
      `agent_schedules.js`, lifted into one shared JS module both import),
      "N need you", and "See runs →"
      (`/agents/schedules?show=all#schedule-<id>`). "Hasn't fired yet" shows
      only when there is no run and no dispatch.
- [ ] `agents_autonomy.js` Runs section: Dismiss on runs where
      `needs_attention`, via the per-run acknowledge endpoint. It updates the
      rail badge through the same `setAttentionTotal` path, which moves to
      the shared module.
- [ ] Tests: a parity test (same schedule, same outcome word on both pages);
      Dismiss in Runs lowers the badge.

### Task 11: Every failure says what fixes it

**User sees:** each Needs-you line and each failed run has one next step.
Examples:

| Error | Next step |
|---|---|
| not scoped | Add data → (builder, Data & resources) |
| budget exhausted | Raise the budget → (builder, Execution) |
| connection | Reconnect → |
| transient (restart, rate limit) | Will retry at the next run · Run now |
| unknown | Open transcript → if one exists, else Open agent → |

- [ ] Research, recorded in the PR: list the `error_code` values `agent_runs`
      rows actually get. The codes are `app/chat/agent_run_close.py`'s own,
      plus the turn error kinds it passes through (open set: `daily_budget`,
      `max_session_tokens`, `rate_limit`, `server_restarting`,
      `turn_idle_timeout`, `subprocess_crashed`, `engine_*`,
      `schema_validation_failed`, `wait_exhausted`, `job_failed`, and the
      scope and credential refusals, if they surface as codes). Confirm
      which reach a run row on the preview by forcing each one where
      practical.
- [ ] `src/agent_runs.py`: `FIX_ACTIONS: dict[str, FixAction]` maps a code
      to `(label, section_or_href, owner_fixable)`, with an explicit
      fallback. The run serializer adds `fix: {label, href}`. The instance
      daily budget is not owner-fixable, so it gets "Ask an admin" text, no
      link.
- [ ] Builder deep links reuse `?open=&section=` (Task 6) for `data`,
      `execution` and `credentials`.
- [ ] Reconnect auto-clear, only if the research finds a code that
      identifies a lapsed per-user connection: reconnecting clears the
      failures that code produced. If no such code exists, say so in the PR
      and leave it out rather than guess from message text.
- [ ] Tests: every code the research found has a mapping or is deliberately
      a fallback (the table is pinned); hrefs resolve to real sections; a
      non-owner-fixable code has no link.

## PR 4: Reaching the owner

### Task 12: An in-app notification on the first failure of a problem

- [ ] Research first: what the web app does today with a `publish_notification`
      payload. It goes to the WS consumer `app/api/notifications_ws.py`, then
      to the browser or desktop client. Does the web app render anything, or
      only the desktop app? If the web renders nothing, this task is
      desktop-only, and the PR says so up front.
- [ ] On a scheduled run closing into attention, notify the owner ONLY when
      that schedule had no other unseen attention run. That means the first
      failure of a problem, never the seventh repeat. Payload: title "Hourly
      pulse failed", the body is the first line of the error, and the link
      is `/agents/schedules?show=attention`.
- [ ] Never raises into the close path, since `publish_notification` already
      logs and continues. It is off for Run-now runs (D5).
- [ ] Tests: first failure notifies; a repeat does not; a failure after a
      Dismiss notifies again; a Run-now failure does not.

---

## Audit finding → task (the checklist)

| # | Finding | Task |
|---|---|---|
| — | Dismiss one by one, no Dismiss all, repeat failures come back | 1, 2, 3 |
| — | Reconnecting / a later success doesn't clear anything | 1, 11 |
| 1 | Can't edit a schedule; "Edit schedule" is a dead end | 6 |
| 2 | Errors don't link to their fix | 11 |
| 3 | No Run now | 8 |
| 4 | Can't create from the Schedules tab | 7 |
| 5 | Builder says Queued while Schedules says Failed; builder Runs has no Dismiss | 10 |
| 6 | Badge lands on a page with no sign of the problem | 4 |
| 7 | Name must be a machine label | 7 |
| 8 | Raw cron, UTC only | 9 (time zone per schedule: out of scope) |
| 9 | No notification outside the page | 12 (email/Slack: out of scope) |
| 10 | Table too wide at 1280 | 5 |

## Regression net (run on every PR, not only at the end)

- `tests/test_web_agents_schedules.py`, `tests/test_agents_schedules_panel.py`,
  `tests/test_agent_schedules_api.py`, `tests/test_agent_runs_endpoint.py`,
  `tests/test_agent_runs_write_path.py`, `tests/test_agent_runs_chat_turns.py`,
  `tests/db_pg/test_agent_runs_pg.py`,
  `tests/db_pg/test_agent_schedules_contract.py`,
  `tests/test_agents_page_card_parity.py`, `tests/test_mcp_http.py`,
  `tests/test_documentation_api_triple_surface.py`,
  `tests/test_web_pages_manifest.py`, `tests/test_vocabulary_catalog.py`,
  `tests/test_design_system_contract.py`.
- The single-source invariant, as one test added in Task 3 and extended by
  each later task: for the seeded owner, badge = tab count = Needs-you lines =
  rows with a dot = sum of agent-card counts = API `attention_total` = CLI
  `--attention` distinct schedules.
- Exact-string JS guards (`tests/test_chat_open_renders_once.py`,
  `tests/test_web_chats_page.py`) if `chat.js` or the rail history is
  touched, which Task 8 must not need.
- Preview walk at the end of each PR: the audit's flows, with click counts
  recorded in the PR. Targets: clear a morning of failures in ≤ 2 clicks; go
  from a failure to its fix in 1; edit a prompt in 3.
