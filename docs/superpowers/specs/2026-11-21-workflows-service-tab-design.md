# Workflows v2, idea A: the Service workflows tab

> Superseded in part by TEAG-2507 (2026-11-23): the Service workflows tab moved to **Admin › Service workflows** (`/admin/service-workflows`); `/workflows` lists only people's workflows. Frontend decision D91 has the current answer.

Linear: TEAG-2429 (parent TEAG-2414). PRD: the workflows v2 page, idea A.

## Why

Admins cannot see the automation that runs on their instance. Instance
workflows sit in the same list as people's workflows, told apart only by the
owner. The scheduler fires 30 to 70 rows (about 500 job runs a day on
Keboola's prod, T4), and no page shows them. Since #7967 a failing brain job
opens a service problem in the Inbox, but nothing lists what runs, when it
last ran and how it ended.

Goal: one place where an admin sees all of it. Non-goals: pausing, editing or
starting a built-in job (idea G); moving jobs into workflows.

## What people see

- **Admins** get two view tabs on `/workflows`, `?view=service` for the second:
  - **Workflows**: people's workflows, as today, without the instance workflows.
  - **Service workflows**: two sections under one search.
    - *Service workflows*: the instance workflows, with the list's columns and
      **New service workflow** as the page's primary action on this tab.
    - *Built-in jobs*: one read-only row per scheduler row: name (the row's
      id on hover), area, schedule in words, last run, last result, last
      failure. Settled rows carry no mark (`StatusMark` `quiet`); a row whose
      last result failed shows Failed, and an open Inbox problem from #7967
      links to that item. A footer line says when the scheduler last reported.
- **Not an admin:** no tabs, the list as today. They never saw instance
  workflows; `?view=service` falls back to Workflows. The API answers 403.
  With workflows off the page is not found for them, as before.
- **Icon:** a service workflow's page header and its runs carry one service
  icon; its row in the Service workflows list does not, since the tab says
  what it is.

Archetype: `IndexPage` with `views` (`ViewTabs`); the service view passes
`sections` of two `IndexSection`s. Nothing bespoke, no new pattern.

## Where the data comes from

- **Rows and HTTP outcomes:** the scheduler sidecar is the only process that
  knows its rows. It has no database by design and already keeps
  `DATA_DIR/state/scheduler_last_run.json` on the volume it shares with the
  app. It now also writes `scheduler_status.json` beside it: its rows (name,
  schedule, endpoint, method, job kind for enqueue rows), `seen_at`, and per
  row the last call's outcome and the last failed call (time, HTTP status,
  first 300 characters of the error). Written atomically at start, on every
  reconcile (each minute) and after each call. A write failure is logged and
  ignored, as for the last-run file.
- **Queued rows:** for a row that enqueues a job (`/api/jobs`, or an admin
  route that enqueues, such as packaging), the last result and last failure
  come from the `jobs` table by kind: the newest finished job and the newest
  failed one.
- **Open problems:** `open_by_event_prefix` for source `internal-job:<kind>`,
  the admin's own item linked.
- **Names and areas:** a catalogue in the app maps each row id to a label and
  an area (Data, Knowledge, Memory, Agents and workflows, Apps, Maintenance).
  A row it does not know shows its id as the name under Other, so a new row
  is never hidden.

## API

`GET /api/admin/scheduler/jobs`, `require_admin`, read posture
`exempt:ui_support` (a list backing an admin page; the error text is what
`jobs.error` already shows admins). Offloaded from the event loop. Returns
`seen_at`, `rows[]` and `note` when the scheduler has not reported (no file,
or older than 5 minutes). `GET /api/workflows` items gain `instance: bool`.
CLI `agnes admin jobs scheduled` and MCP `admin_scheduled_jobs` read the same
route, per the sync map.

## Limits

The status file needs the shared `DATA_DIR`, as `scheduler_last_run.json`
does. Where the app and the scheduler do not share it, the tab says the
scheduler has not reported.

## Approaches considered

1. **Scheduler writes a status file (chosen).** Shows what the scheduler
   really runs, including HTTP outcomes; no table, no migration.
2. App calls `build_jobs()` itself: no scheduler change, but the app's
   environment and switches can differ from the sidecar's, and it gives no
   HTTP outcomes.
3. Scheduler posts its state to a new admin route stored in Postgres: works
   without a shared volume, but adds a table, a write route for the scheduler
   token and a migration for a read-only first step.

## Decided by Zdeněk, 22 Nov 2026

- **The word:** Service workflow. The web UI, the user docs and `GLOSSARY.md`
  rename Instance Workflow to Service Workflow; CLI and MCP keep `instance` in
  their command, flag and tool names, which are machine names.
- **Rows:** every row the scheduler runs, each with a readable name and an
  area. Knowledge, Memory, Data and Apps come first; prunes, the health check
  and the reapers sit in a Maintenance group, last and collapsed. It opens by
  itself while the list is searched or filtered, or when one of its jobs
  failed. A row not in the catalogue shows under Other.
- **Icon:** one new drawing in the Agnes icon set (a gear), on a service
  workflow's page header and on its run card, not in the list (Zdeněk,
  2026-11-23: the Workflows list has no icons, so the tab alone says it).
  Zdeněk confirmed the new icon over the Service app's one in this session
  after the coordinator relayed the other choice.
- **Workflows off:** admins see the built-in jobs on every instance. With
  `agent_workflows` off the page `/workflows` (new page guard
  `workflows_page`: workflows on, or an admin) shows only **Built-in jobs**,
  titled so, without tabs, the Service workflows section or any workflow
  call. The Workflows menu entry stays hidden; admins reach the page from the
  built-in job alerts guide and by its address. With only the engine on, the
  service view shows without tabs.
