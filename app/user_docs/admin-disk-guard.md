---
title: "Admin guide: Disk guard"
summary: What the disk guard settings are for, and what turning the switch on does today.
section: For admins
order: 48
audience: admin
requires: disk_guard
---

The disk guard is meant to keep a table sync from filling the data disk. When
free space is low, a table waits and tries again by itself instead of failing
over and over, and you are told once.

## What this release does

This release adds the switch and the settings only. Turning the switch on does
not change how syncs behave yet, and nothing reads the settings. They are
there so a later release can start using them without a configuration change.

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
