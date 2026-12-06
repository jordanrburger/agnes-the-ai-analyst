---
title: "Admin guide: service workflows"
summary: Run one service app job on a schedule as the {{ brand }} identity, operated by admins, even while people do not see workflows.
section: For admins
order: 45
audience: admin
requires: agent_workflows_engine
---

A service workflow keeps the instance itself working, for example a
synchronization that a service app runs every few minutes. No person owns it:
it runs as the {{ brand }} identity, and admins operate it.

- **What it may do.** Start the one service app job you grant it, nothing
  else. Its definition holds only `app.run_job` steps, starts on a schedule or
  by an admin, and has no agent steps, people, approvals or connections.
  {{ brand }} refuses anything else when you save or activate it.
- **Whose rights the job has.** The job runs with its service account's
  rights at the moment it starts, never with yours.
- **Who operates it.** Every admin can activate, pause, resume and deactivate
  it, save new versions and settle a run whose result is not known. A person
  who is not an admin does not see it. Activating it checks its job grant,
  the job and the service account first.
- **What is recorded.** The workflow runs as {{ brand }}. Its activation records
  the admin who activated it, and the audit log records every admin who
  changed it later.
- **When it stops.** It keeps running when the admin who activated it leaves.
  Revoking its job grant, unbinding the app from its service account, or
  deactivating the service account stops new runs.
- **How a run waits for the job.** The step starts the job and waits until
  the job run ends; the job's result is the step's result. A run needs a time
  limit (`budget.minutes`): when it runs out, the job is stopped. Each run
  starts the job at most once, also when the server restarts in the middle:
  after a restart the run finds the job it started and keeps waiting for it.
  If it cannot match the step to its job run any more, the step fails and the
  workflow is paused, and admins are told.
- **Test runs** never start the job.

## The Service workflows page

Service workflows live in the admin area, under **Admin › Service
workflows**, not among people's workflows. The page lists everything that runs
for the whole instance, in two parts:

- **Service workflows**: the workflows that run for the instance, laid out
  like the **Workflows** page: cards or a table (switch under **Display**), a
  search, **Filter** by state, last run, trigger and owner, an ordering, and
  a side panel with a quick look. **New service workflow** sits above them. A service workflow's page opens in
  the admin area too, at `/admin/service-workflows/<id>`, with the same tabs as
  any workflow, and leads back here; an older link to `/workflows/<id>` opens
  it there. Its page and its run cards carry the service icon (a gear), so you
  can tell them apart where they appear beside people's workflows and runs.
- **Built-in jobs**: the jobs {{ brand }} runs on its own schedule, such as
  data refresh, knowledge packaging, the memory loop and the nightly prunes.
  It is a table below the workflows. The search above narrows it too, so the page has one search and one Filter; the section starts collapsed; its header says how many jobs there are and,
  when any last run failed, how many failed. Inside, the jobs are grouped by
  area; the Maintenance group (prunes, the health check, cleanups) comes last
  and starts collapsed.

Only admins see the page. Where workflows are off, it shows only **Built-in
jobs**. The **Workflows** page lists people's workflows only, and an old link
to `/workflows?view=service` opens this page.

How the list is filled and what each column means: [Admin guide: built-in
jobs](/documentation/admin-internal-job-alerts#the-list-of-built-in-jobs).

## Set one up in the web

1. Bind the service app to its service account and deploy it, so its job
   exists.
2. Under **Admin › Service workflows**, press **New service workflow**, say
   what it should do and when, and press **Start**. An empty service workflow
   opens in the diagram, and the designer adds the app job step from what you
   wrote and saves it as a version.
3. Grant the workflow that job under **Settings → Job grant**, then press
   **Activate**. Nothing runs before that.

Where people's workflows are off (only `agent_workflows_engine` on), there is
no designer, and **New service workflow** opens a form instead: pick the app
and its job, say whether it starts on a schedule or when an admin starts it,
and set its time limit in minutes. The form shows the definition it saves. A
job that still runs on its own schedule is shown but cannot be picked: set its
`schedule` to `manual` first, as described below. **Create workflow** saves
version 1 and grants the workflow that job; then press **Activate** on its
page.

The line under the workflow's name says which job it starts ("runs
broken-sync of Workflow demo sync"), and links to its grant. The job grant is
under **Settings → Job grant** on the workflow's page: what
app and job it may start, the service account the job runs as, and who
granted it when. An admin changes the job there with **Change job** or
removes it with **Revoke**. While no job is granted, or the granted job is
not the one the definition starts, the page says so at the top, and its
**Change job** opens the same dialog.

### Switching to another job

A workflow is granted one job, and the active version starts it. When you
save a new version that starts another job, the active version still needs
the old one. So the **Change job** dialog says when the active version starts
another job than the one you pick: granting only would make its next run fail
at once and pause the workflow. When the newest saved version starts the job
you pick, the dialog offers **Grant and activate version N**: it grants the
job and activates that version in one step, after the same readiness check as
**Activate**. Nothing changes when the check fails. From a terminal:
`agnes workflow activate <workflow> --version N --grant-job <app>/<job>`.

### When a run fails

A run that cannot start its job says why in one sentence that names the app
and the job and what an admin does about it, for example that the workflow is
granted another job and which one. The same sentence is in the admin alert.
Under **Code for support** the run and the step keep the error code
(`job_not_granted`, `job_has_schedule`, `service_account_changed`,
`service_account_inactive`, `app_not_runnable`, `job_not_found`). When a run
fails or is blocked and the workflow pauses itself, the page shows the pause
without a reload.

The step of a run says what the job did in one line, such as "Job sync of
Data sync succeeded: synced 42 records", with **Open the job run**, which
opens that run on the app's page. The raw step output is under **Show the
step output**.

On the app's page, a job run started by the workflow shows the workflow's
name under **Started by**, linked to its run, for readers who may open that
run; anyone else sees "A workflow". The next scheduled run of a job is in
your own time and says so; the schedule itself is in UTC.

A service workflow's page has no note about what waits for you and no **Consents**
under Settings: it has no steps for a person, nothing waits for an approval,
and it runs as {{ brand }}, so nobody lends it a connection.

## Set one up (technical)

1. Bind the service app to its service account and deploy it, so its job
   exists. Set the job's `schedule` to `manual` in the app's
   `agnes-config/jobs.json` first: the workflow is now what starts it, and
   {{ brand }} refuses to grant, or start, a job that also runs on its own
   schedule, because it would run twice.
2. Write the definition, for example:

   ```yaml
   workflow: data-sync
   goal: Start the nightly data sync
   trigger:
     schedule: every 15m
   budget:
     usd: 1
     minutes: 9
   do:
     - sync:
         call: app.run_job
         approval: none
         input:
           app: data-sync
           job: sync
   ```

   When the job declares [params](/documentation/data-apps#params), the step
   passes them under `params`, for example `params: {mode: delta, dry_run: true}`.
   {{ brand }} refuses to save a step whose params the job does not declare or
   are of the wrong type. A missing required param is only a warning when you
   save, so **New service workflow** can create the workflow first; readiness then
   refuses to activate it until the param is set. Everything is checked again
   right before each start, so a deploy that renamed a param pauses the workflow
   instead of starting the job without it. Saving also warns when no deployed app
   declares the job you named, and readiness stays red while the app is not
   deployed and running, so a stopped app is caught before you activate rather
   than on the first run. A test run only simulates the job, so it works while the
   app is stopped. In the diagram
   editor the step's panel shows one field per param of the job you pick.

3. Create it, grant its job and activate it:

   ```bash
   agnes workflow create data-sync.yaml --instance
   agnes workflow grant-job <workflow> data-sync sync
   agnes workflow activate <workflow>
   ```

These commands need a credential with the full data-read surface. The token
`agnes auth login` stores is narrower and is filtered like an analyst's, so with
it {{ brand }} says so instead of showing the workflow; run `agnes auth elevate` first,
or use a personal access token you create on your profile page. `validate --instance`
warns when `budget.usd` is missing, because readiness refuses to activate a
workflow without it.

The same is possible from an MCP client: `workflow_dsl`, `workflow_validate`
and `workflow_create` take `instance`, and `workflow_grant_job` and
`workflow_revoke_job` grant and revoke the job. Use a personal access token
with the full data-read surface for that client; a connector signed in through
the browser has the narrower surface and is refused.

`agnes workflow pause`, `resume`, `deactivate` and `revoke-job` work the same
way. Without a job grant, or with one for another job, starting a run is refused
with the reason, before anything runs. On the workflow's page, opened from **Admin › Service workflows**, an admin has the same
controls: **Activate**, **Run now**, **Start test run** on the Runs tab and
**Run from this step** in a finished run (a test run from that step, offered
while the workflow is not paused),
**Pause** and **Deactivate** in the header menu, **Resume** on a paused
workflow, and **Grant job**, **Change job** and **Revoke** under
**Settings → Job grant**. With the `agent_workflows_engine` switch off the
page offers only Pause and Deactivate.
You cannot hand a service workflow to a person, name deputies or lend
it a connection, and you cannot hand a person's workflow to {{ brand }}: create a
new service workflow instead.

## Showing workflows only to admins

With only the `agent_workflows_engine` switch on, workflows keep working but
the workflow pages, menu and tools are shown only to admins, and only for
service workflows. If the instance already has people's own workflows, they
keep running while their owners no longer see them. Pause them first if they
should stop before you turn the full workflows switch off.
