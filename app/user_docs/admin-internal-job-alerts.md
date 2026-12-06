---
title: "Admin guide: built-in jobs"
summary: The jobs {{ brand }} runs on its own schedule, where admins see their last runs, and which ones alert in the Inbox when they fail.
section: For admins
order: 56
audience: admin
---

{{ brand }} runs built-in jobs that keep its knowledge and memory up to date.
When one of these jobs fails, every admin gets one item in the Inbox. The item
closes by itself on the job's next successful run.

## The list of built-in jobs

Each row shows the job's name (hover it for the scheduler's id), its schedule
in your own clock and when it last ran; pointing at the last run shows its last
failure with the start of its error. A row whose last run failed is marked **Failed**. When the job told
the admins about the failure in the Inbox (see the alerts below), the row
links to your Inbox item. A job whose feature is turned off on this
server, such as the app jobs while apps are off, reads **Turned off** rather
than failed. Filter by **Area** or by **Last run** to find the failing ones.

The list is read-only: a built-in job's schedule is set by the server's
configuration, and you cannot pause or start one here.

How the list is filled: the scheduler writes what it runs and how each call
ended to its status file in the server's data folder, at start, every minute
and after each run. For a job that queues work, the result is the newest
finished run of that job, whoever started it: the schedule, an admin or a
workflow. So a run an admin starts by hand after a failure shows as the
job's last result. A call that finds the previous run still going is not a
failure, and a job that reports its feature is off reads **Turned off**. A job
that has waited in the queue for more than an hour with no worker to pick it up
reads as failed, with the time it became due, rather than its last finished run. If the section says the scheduler has not reported, the scheduler is
not running yet or does not share the data folder with the app. If the page
says the scheduler last reported more than five minutes ago, check that the
scheduler is running; an admin can restart it from the server settings.

Admins see the list on every server, as the **Built-in jobs** section of
[Admin › Service workflows](/admin/service-workflows); where workflows are
off, that page shows only **Built-in jobs**. The same list is
`agnes admin jobs scheduled` on the command line.

## Which jobs alert

- Knowledge packaging (every 15 minutes)
- Knowledge digests (every 30 minutes)
- Memory improvement, memory checks and memory rechecks
- Memory questions to people (daily)
- Knowledge repository relabel sweep (every 15 minutes)
- Collection embedding backfill (every 15 minutes)
- Knowledge graph record reconcile (hourly)
- Document source sync (checked every 5 minutes; each Google Drive connection runs on its own schedule)

## What counts as a failure

- **The last run failed.** The job stopped with an error, or its worker was
  lost on the last attempt. A job that retries alerts only when its last
  attempt fails. The item shows the start of the error.
- **The last run finished with errors.** The job ended, but reported errors
  for part of its work. The item lists them. These count:
  - a collection that could not be packaged;
  - a digest that could not be regenerated or came back empty;
  - a record kind of the knowledge graph whose source could not be read, or
    that stopped early;
  - a conversation memory improvement could not process;
  - a proposal check that could not run;
  - a check that could not be drafted.

These do not count:
- A digest deferred to the next pass because the pass ran out of time or
  budget.
- A memory item that fails its check. That is a result about the item, not a
  failure of the job.
- A run skipped because another run of the same job is busy. It changes
  nothing: an open item stays open.

A job that fails in a different way on its next run keeps the same item, with
the new details.

## How it behaves

- One item per job, however often it fails, until a run succeeds.
- When a run succeeds, the item is marked resolved for every admin.
- If an alert webhook is set for service problems, a new item is also posted
  there once.
- A run that ends while {{ brand }} is restarting is not reported, whether it
  failed or succeeded. A job that keeps failing is reported by its next
  scheduled run. That is minutes later for most jobs, an hour for the hourly
  ones, and up to a day for memory questions to people.

Postgres only.
