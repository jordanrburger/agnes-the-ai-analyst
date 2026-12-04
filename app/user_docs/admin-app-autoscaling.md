---
title: "Admin guide: Autoscaling Apps"
summary: Let {{ brand }} review your Apps on a schedule and keep their size right, and how to read what it decided.
section: For admins
order: 45
audience: admin
requires: data_app_autoscaling
---

Autoscaling reviews every running App on a schedule and decides whether its
size fits. It reads how much memory and CPU the App uses, whether it restarted
or ran out of memory, what its log says and how often people opened it.

## Turn it on

In **Server config**, switch on **data_app_autoscaling_enabled**. It starts in
**Dry run**: it records what it would change and tells you, and changes
nothing. Choose the mode in **data_app_autoscaling_mode**:

- **dry_run**: records each decision.
- **notify_only**: also sends every Admin a notification in {{ brand }}.
- **auto**: also changes the App's size by one step and redeploys it. If the
  redeploy fails, the size is restored and the decision shows as not applied
  with the reason `redeploy_failed`; the notification says the App could not be
  scaled. If the App starts but the {{ brand }} runner reports that it does not answer
  within about 90 seconds, the old size is put back, the reason is
  `app_failed_to_start` or `app_not_serving`, and the notification says the
  size was put back. If restoring the size fails too, the reason is
  `rollback_failed` and the App needs a person to look at it. When the runner
  cannot be reached for the whole 90 seconds, or the App does not report ready
  in time, the new size is kept, the reason
  is `resize_unverified_runner_unreachable` and the notification says the check
  could not be made. A later run asks the runner again, also for an App that has since been marked
  as failed, and only in `auto` mode: if the App answers the
  decision is closed as `resize_verified`, if it does not answer the old size is
  put back, and if you changed the size in the meantime nothing is touched
  (`resize_superseded`).

It runs once a day by default. Change **data_app_autoscaling_interval_minutes**
(5 to 1440) to run it more often. **data_app_autoscaling_cooldown_minutes**
leaves an App alone after a change, and **data_app_autoscaling_daily_cap**
limits the changes to one App per day.

## How criticality changes the decision

An App's owner or an Admin sets its criticality, 1 to 3, in the App's settings
(`agnes app set <app> --criticality 1`).

| Criticality | Grows | Largest size it grows to |
|---|---|---|
| 1 | on the first sign of trouble | large |
| 2 | after two runs in a row | medium |
| 3 (default) | after three runs in a row | small |

An App that runs out of memory, or whose process was killed inside the running
container (its log says `terminated by SIGKILL`), is grown at once, whatever its criticality, as
far as its largest size allows. An App that keeps far below its memory and CPU
limits is made one step smaller in `auto` mode. A crash that is not about
resources is reported to you and the size stays as it is. An App with a custom
size, or one that is being deployed, is skipped.

## Read the decisions

```bash
agnes admin apps autoscaling
agnes admin apps autoscaling --app sales-dashboard --json
```

Each decision shows the App, the mode, what Autoscaling did or would do, the
sizes, the reason and whether it was applied. The same list is available to
agents as the `admin_data_app_scaling_decisions` tool.
