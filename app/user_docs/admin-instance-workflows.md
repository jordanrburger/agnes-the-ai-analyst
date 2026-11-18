---
title: "Admin guide: instance workflows"
summary: Run one service app job on a schedule as the Agnes identity, operated by admins, even while people do not see workflows.
section: For admins
order: 45
audience: admin
requires: agent_workflows_engine
---

An instance workflow keeps the instance itself working, for example a
synchronization that a service app runs every few minutes. No person owns it:
it runs as the Agnes identity, and admins operate it.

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
- **What is recorded.** The workflow runs as Agnes. Its activation records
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

3. Create it, grant its job and activate it:

   ```bash
   agnes workflow create data-sync.yaml --instance
   agnes workflow grant-job <workflow> data-sync sync
   agnes workflow activate <workflow>
   ```

`agnes workflow pause`, `resume`, `deactivate` and `revoke-job` work the same
way. On the workflow's page under **Workflows** an admin has the same
controls: **Activate**, **Run now**, **Start test run** on the Runs tab,
**Pause** and **Deactivate** in the header menu, and **Resume** on a paused
workflow. Granting and revoking its job stay in the CLI. With the
`agent_workflows_engine` switch off the page offers only Pause and Deactivate.
You cannot hand an instance workflow to a person, name deputies or lend
it a connection, and you cannot hand a person's workflow to Agnes: create a
new instance workflow instead.

## Showing workflows only to admins

With only the `agent_workflows_engine` switch on, workflows keep working but
the workflow pages, menu and tools are shown only to admins, and only for
instance workflows. If the instance already has people's own workflows, they
keep running while their owners no longer see them. Pause them first if they
should stop before you turn the full workflows switch off.
