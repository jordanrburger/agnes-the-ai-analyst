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
  it and save new versions. A person who is not an admin does not see it.
- **What is recorded.** The workflow runs as Agnes. Its activation records
  the admin who activated it, and the audit log records every admin who
  changed it later.
- **When it stops.** It keeps running when the admin who activated it leaves.
  Revoking its job grant, unbinding the app from its service account, or
  deactivating the service account stops new runs.

## Set one up (technical)

1. Bind the service app to its service account and deploy it, so its job
   exists.
2. Write the definition, for example:

   ```yaml
   workflow: pbi-sync
   goal: Start the Power BI row rule sync
   trigger:
     schedule: every 15m
   budget:
     usd: 1
   do:
     - sync:
         call: app.run_job
         approval: none
         input:
           app: pbi-sync
           job: sync
   ```

3. Create it, grant its job and activate it:

   ```bash
   agnes workflow create pbi-sync.yaml --instance
   agnes workflow grant-job <workflow> pbi-sync sync
   agnes workflow activate <workflow>
   ```

`agnes workflow pause`, `resume`, `deactivate` and `revoke-job` work the same
way. You cannot hand an instance workflow to a person, name deputies or lend
it a connection, and you cannot hand a person's workflow to Agnes: create a
new instance workflow instead.

## Showing workflows only to admins

With only the `agent_workflows_engine` switch on, workflows keep working but
the workflow pages, menu and tools are shown only to admins, and only for
instance workflows. If the instance already has people's own workflows, they
keep running while their owners no longer see them. Pause them first if they
should stop before you turn the full workflows switch off.
