# Workflow schedule picker, time zone and workflow settings (TEAG-2490)

## Problem

In the diagram editor the first card, Starts, held the trigger, a schedule typed
as text in UTC (`every 3h`, `cron 0 8 * * 1-5`), the run limits, the failure
pause and the bindings. People could not tell how to write a schedule, a daily
07:00 moved by an hour at every clock change, and the limits and bindings looked
like part of how a run starts.

## What changes

1. **Starts is only the trigger:** by hand, on a schedule, or when another system
   calls it.
2. **A schedule picker.** The agent builder's `CadenceEditor` moves to
   `web/src/patterns/` with its model (`patterns/cadence.ts`); the agent builder
   and the workflow editor render the same component. A workflow adds the kind
   *After the previous run* and a time zone picker. Every day, weekdays, chosen
   days and monthly are written as `cron`; every few hours as `every <N>h`;
   *after* as `after <N>m` (at least 15 minutes, 1 for an instance workflow).
   A schedule the picker cannot show (for example `every 30m` or
   `cron */20 8-17 * * 1-5`) opens as Custom, as written. The picker shows the
   schedule in words and the next three runs in the reader's own clock.
3. **A time zone on the schedule trigger.**

   ```yaml
   trigger:
     schedule: cron 0 7 * * 1-5
     timezone: Europe/Prague
   ```

   `timezone` is an optional IANA name, allowed only next to a `cron` schedule:
   `every` and `after` count from activation or from the previous run, so a
   clock has no say in them, and the validator refuses the pair. Without it a
   schedule means UTC, as before. A new schedule made in the picker takes the
   browser's time zone.
4. **Workflow settings outside the diagram.** A line above the diagram sums up
   the limits ("Budget $2.00 · 50K tokens · 30 min · Pauses after 3 failed
   runs") with **Workflow settings**, which opens the same side panel the steps
   use, with About (goal, description), Limits and **Used values** (the
   bindings, each with "Used by N steps"). Problems in those fields are listed
   above the diagram with **Open settings**, not on the Starts card.

   Why the editor and not the Settings tab: the limits and the bindings are part
   of the definition. They are changed in the editor's unsaved copy, checked as
   they change, undone with the rest and saved as a new version. The Settings
   tab holds the record's own settings, which apply the moment they change
   (D69); putting definition values there would mix two ways of saving.

## Next runs

The edit preview (`POST /api/workflows/{id}/edits/preview`, the MCP tool and the
CLI that use it) returns `next_runs`, the next three start times of a cron
schedule computed by the same code the scheduler runs. An `every` or `after`
schedule returns none, because it counts from activation or from the previous
run. The workflow's own next run (`next_schedule`) honours the time zone too.

## Daylight-saving time

A zoned schedule keeps its clock time: "weekdays at 07:00 Europe/Prague" runs at
05:00 UTC in summer and 06:00 UTC in winter. It reuses the agent scheduler's
conversion (`src/scheduler.py`, `_zoned_slots`):

- a time that does not exist on the day the clocks go forward (02:30 in Prague
  on the last Sunday of March) runs at the first minute after the gap, 03:00;
  when that minute is also one of the schedule's own times (`cron 0 2,3 * * *`),
  the two fall together and run once that night, as agent schedules do;
- a time that happens twice on the day the clocks go back runs once, at the
  first of the two;
- a run is identified by its UTC start (`trigger_key`), so the repeated hour
  never starts a second run.

The 15-minute minimum is checked on the cron fields, in the schedule's own
clock, as before. On the night the clocks go forward two times either side of
the gap come closer in real time (01:59 and 03:00 are one minute apart in
Prague that night); a workflow runs one live run at a time, so the later one
starts once the first has finished.

## Digest

The digest is the SHA-256 of the normalized definition. The validator copies
`timezone` into the normalized trigger only when it is written, and never adds
a default, so every existing definition normalizes to the same bytes and keeps
its digest and its activation. Adding, changing or removing a time zone is a
change of the definition, like any other: it makes a new version and asks for a
new activation.
