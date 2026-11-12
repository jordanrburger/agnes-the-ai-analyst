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
still sync, and the table shows as waiting for disk with the time of its next
try. Each further try that still finds too little space waits longer, following
the waits below, and never longer than the longest wait. Starting a sync of a
table by hand skips the waiting time but not the check. If the disk cannot be
read, the sync runs as it did before. The check compares free space with the
floor only; it does not yet look at how large the table is.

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
