---
title: "Admin guide: Disk guard"
summary: What the disk guard settings are for, and what turning the switch on does.
section: For admins
order: 48
audience: admin
requires: disk_guard
---

The disk guard is meant to keep a table sync from filling the data disk. When
free space is low, a table waits and tries again by itself instead of failing
over and over, and you are told once.

## What happens with the switch on

Before a Keboola table sync or a materialized sync starts, {{ brand }} compares
the free space on the data disk with the floor (and does the same for the
scratch disk when it is a separate one). When there is less free space than the
floor, the tables of that run wait: they keep the data they have, other sources
still sync, and the table shows as skipped with the reason waiting for disk. Each further try that still finds too little space waits longer, following
the waits below, and never longer than the longest wait. Starting a sync of a
table by hand skips the waiting time but not the check. If the disk cannot be
read, the sync runs as it did before. The check compares free space with the
floor only; it does not yet look at how large the table is.

## Who is told

When the first table starts waiting, every admin gets one notice in the inbox
and, if an alert webhook is set under notifications, one message goes to it.
The notice lists the waiting tables and the reason, for example 12 tables wait
for disk with 1.4 GiB free against a floor of 2.0 GiB. A full disk makes every
table wait at once, so there is one notice for the whole instance, not one per
table. Tables that start waiting later are listed in the next reminder. While
any table still waits, the reminder repeats at the interval set below. When the
tables have synced again the notice is marked as handled. {{ brand }} also
records two entries in the audit log: when a table starts waiting and when a
table that was waiting syncs again.

## Where to see the disk and the waiting tables

- The health check lists the data disk: free space, total size, the floor and
  how many tables are waiting. It reads **warning** below twice the floor or
  while a table waits, and **error** below the floor. It shows the disk only
  while the switch is on, and reports its own status without changing the
  overall status of the health check. `agnes diagnose` and `agnes diagnose system` print
  that line and suggest freeing space or raising the disk, and `agnes doctor`
  reports the same free space and floor.
- `agnes admin list-tables` shows a waiting table as skipped with the reason
  and the line **waiting for disk until** the time of its next try. The same
  time is `last_sync_wait_until` in `agnes admin list-tables --json`.
- A data refresh that held tables back lists them in the job result:
  `agnes admin jobs show <job id>` prints them as **waiting for disk**, and the
  agent tools `admin_jobs_list` and `admin_job_get` return the same list in
  `payload.result.waiting_for_disk`.

Analysts and the catalog see no disk figures: a waiting table keeps serving the
data it has.

## Settings

In **Server config**, switch on **Hold syncs back while the disk is low**, then
set the values below. A change applies at once, without a restart.

- **Disk floor** (`floor_gib`) and **Disk floor as a share of the disk**
  (`floor_pct`): the least free space the data disk should keep. The larger of
  the two counts.
- **Waits between retries** (`transient_backoff_minutes`): minutes to wait
  before each successive retry after a disk shortage.
- **Longest wait for disk** (`max_wait_minutes`): no wait lasts longer than
  this. A waiting table is checked again at least this often.
- **Remind admins every** (`alert_reminder_hours`): hours between reminders to
  admins while a disk shortage lasts.
